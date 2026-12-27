__lazy_modules__ = ["asyncio", "contextvars", "dataclasses", "httpx", "logging", "pytilpack", "pytilpack.http", "typing"]

import asyncio
import contextvars
import dataclasses
import logging
import typing

import httpx

import pytilpack.http
from pytilpack import _retry

logger = logging.getLogger(__name__)


@dataclasses.dataclass(frozen=True)
class _RetrySettings:
    max_retries: int
    initial_delay: float
    exponential_base: float
    max_delay: float
    max_jitter: float


_active_retry: contextvars.ContextVar[_RetrySettings | None] = contextvars.ContextVar("_active_retry", default=None)


class RetryAsyncClient(httpx.AsyncClient):
    def __init__(
        self,
        *,
        max_retries: int = 5,
        initial_delay: float = 1.0,
        exponential_base: float = 2.0,
        max_delay: float = 30.0,
        max_jitter: float = 0.5,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.max_retries = max_retries
        self.initial_delay = initial_delay
        self.exponential_base = exponential_base
        self.max_delay = max_delay
        self.max_jitter = max_jitter

    @typing.override
    async def send(
        self,
        request: httpx.Request,
        *,
        stream: bool = False,
        auth: typing.Any = httpx.USE_CLIENT_DEFAULT,
        follow_redirects: typing.Any = httpx.USE_CLIENT_DEFAULT,
    ) -> httpx.Response:
        override = _active_retry.get()
        settings = (
            override
            if override is not None
            else _RetrySettings(self.max_retries, self.initial_delay, self.exponential_base, self.max_delay, self.max_jitter)
        )
        super_send = super().send
        return await _retry_loop(
            lambda: super_send(request, stream=stream, auth=auth, follow_redirects=follow_redirects),
            lambda replay: super_send(replay, stream=stream, auth=auth, follow_redirects=follow_redirects),
            self.cookies,
            settings,
        )


async def arequest_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: httpx.URL | str,
    *,
    max_retries: int = 5,
    initial_delay: float = 1.0,
    exponential_base: float = 2.0,
    max_delay: float = 30.0,
    max_jitter: float = 0.5,
    **kwargs,
) -> httpx.Response:
    settings = _RetrySettings(max_retries, initial_delay, exponential_base, max_delay, max_jitter)
    if isinstance(client, RetryAsyncClient):
        token = _active_retry.set(settings)
        try:
            return await client.request(method, url, **kwargs)
        finally:
            _active_retry.reset(token)
    send_options = {key: kwargs[key] for key in ("auth", "follow_redirects") if key in kwargs}
    return await _retry_loop(
        lambda: client.request(method, url, **kwargs),
        lambda replay: client.send(replay, **send_options),
        client.cookies,
        settings,
    )


async def _retry_loop(
    send_first: typing.Callable[[], typing.Awaitable[httpx.Response]],
    send_replay: typing.Callable[[httpx.Request], typing.Awaitable[httpx.Response]],
    cookies: httpx.Cookies,
    settings: _RetrySettings,
) -> httpx.Response:
    backoff = _retry.Backoff(settings.initial_delay, settings.exponential_base, settings.max_delay, settings.max_jitter)
    resp = await send_first()
    attempt = 1
    original_request: httpx.Request | None = None
    body: bytes | None = None
    while resp.status_code == 429 and attempt < settings.max_retries:
        if original_request is None:
            original_request = _first_request(resp)
            if original_request is None:
                return resp
            body = await _read_replay_body(original_request)
            if body is None:
                return resp
        assert body is not None
        retry_after = pytilpack.http.get_retry_after(resp.headers.get("Retry-After"))
        wait = backoff.wait(retry_after)
        if retry_after is None:
            backoff.advance()
        logger.info("arequest_with_retry: HTTP 429 (retry %d/%d)", attempt, settings.max_retries)
        update_cookies = any(r.cookies for r in (*resp.history, resp))
        await resp.aclose()
        await asyncio.sleep(wait)
        replay = _copy_request(original_request, body, cookies, update_cookies)
        if update_cookies:
            original_request = replay
        resp = await send_replay(replay)
        attempt += 1
    return resp


def _first_request(response: httpx.Response) -> httpx.Request | None:
    if not response.history:
        return response.request
    first = response.history[0]
    if first.request is response.request or first.is_redirect:
        return first.request
    return None


async def _read_replay_body(request: httpx.Request) -> bytes | None:
    try:
        return request.content
    except httpx.RequestNotRead:
        pass
    try:
        return await request.aread()
    except httpx.StreamConsumed:
        return None


def _copy_request(
    request: httpx.Request,
    body: bytes,
    cookies: httpx.Cookies,
    update_cookies: bool,
) -> httpx.Request:
    headers = httpx.Headers(request.headers)
    headers.pop("transfer-encoding", None)
    if update_cookies:
        headers.pop("cookie", None)
    copied = httpx.Request(
        request.method,
        request.url,
        headers=headers,
        content=body,
        extensions=dict(request.extensions),
    )
    if update_cookies:
        cookies.set_cookie_header(copied)
    return copied
