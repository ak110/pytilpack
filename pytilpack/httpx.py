__lazy_modules__ = [
    "asyncio",
    "contextvars",
    "dataclasses",
    "httpx",
    "httpx._multipart",
    "logging",
    "pytilpack",
    "pytilpack.http",
    "typing",
]

import asyncio
import contextvars
import dataclasses
import logging
import typing

import httpx
import httpx._multipart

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


@dataclasses.dataclass
class _RequestSnapshot:
    method: str
    url: httpx.URL
    headers: httpx.Headers
    extensions: dict[str, typing.Any]


_active_retry: contextvars.ContextVar[dict[int, _RetrySettings] | None] = contextvars.ContextVar("_active_retry", default=None)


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
        overrides = _active_retry.get()
        settings = overrides.get(id(self)) if overrides is not None else None
        if settings is None:
            settings = _RetrySettings(
                self.max_retries, self.initial_delay, self.exponential_base, self.max_delay, self.max_jitter
            )
        initial_snapshot = _snapshot_request(request)
        super_send = super().send
        return await _retry_loop(
            lambda: super_send(request, stream=stream, auth=auth, follow_redirects=follow_redirects),
            lambda replay: super_send(replay, stream=stream, auth=auth, follow_redirects=follow_redirects),
            self.cookies,
            settings,
            initial_request=request,
            initial_snapshot=initial_snapshot,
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
        current = _active_retry.get() or {}
        token = _active_retry.set({**current, id(client): settings})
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
    *,
    initial_request: httpx.Request | None = None,
    initial_snapshot: _RequestSnapshot | None = None,
) -> httpx.Response:
    backoff = _retry.Backoff(settings.initial_delay, settings.exponential_base, settings.max_delay, settings.max_jitter)
    resp = await send_first()
    attempt = 1
    snapshot = initial_snapshot
    body: bytes | None = None
    while resp.status_code == 429 and attempt < settings.max_retries:
        if body is None:
            source_request = initial_request if initial_request is not None else _first_request(resp)
            if snapshot is None:
                snapshot = _snapshot_request(source_request)
            body = await _read_replay_body(source_request)
            if body is None:
                return resp
        assert snapshot is not None
        retry_after = pytilpack.http.get_retry_after(resp.headers.get("Retry-After"))
        wait = backoff.wait(retry_after)
        if retry_after is None:
            backoff.advance()
        logger.info("arequest_with_retry: HTTP 429 (retry %d/%d)", attempt, settings.max_retries)
        set_cookie_headers = [value for r in (*resp.history, resp) for value in r.headers.get_list("set-cookie")]
        updated_cookie_names = {header.partition("=")[0].strip() for header in set_cookie_headers if "=" in header}
        await resp.aclose()
        await asyncio.sleep(wait)
        replay = _copy_request(snapshot, body, cookies, bool(set_cookie_headers), updated_cookie_names)
        if set_cookie_headers:
            snapshot = _RequestSnapshot(snapshot.method, snapshot.url, httpx.Headers(replay.headers), snapshot.extensions)
        resp = await send_replay(replay)
        attempt += 1
    return resp


def _snapshot_request(request: httpx.Request) -> _RequestSnapshot:
    return _RequestSnapshot(
        method=request.method,
        url=request.url,
        headers=httpx.Headers(request.headers),
        extensions=dict(request.extensions),
    )


def _first_request(response: httpx.Response) -> httpx.Request:
    request = response.request
    for prev in reversed(response.history):
        if not prev.is_redirect:
            break
        request = prev.request
    return request


def _is_replayable_multipart(stream: httpx._multipart.MultipartStream) -> bool:  # pylint: disable=protected-access
    for field in stream.fields:
        if isinstance(field, httpx._multipart.FileField):  # pylint: disable=protected-access
            fileobj = field.file
            if not isinstance(fileobj, (bytes, str)) and not (hasattr(fileobj, "seekable") and fileobj.seekable()):
                return False
    return True


async def _read_replay_body(request: httpx.Request) -> bytes | None:
    try:
        return request.content
    except httpx.RequestNotRead:
        pass
    if isinstance(request.stream, httpx._multipart.MultipartStream) and _is_replayable_multipart(  # pylint: disable=protected-access
        request.stream
    ):
        return await request.aread()
    return None


def _merge_cookie_header(
    existing_cookie: str | None,
    client_cookie: str | None,
    updated_cookie_names: set[str],
) -> str | None:
    if not existing_cookie:
        return client_cookie
    drop_names = set(updated_cookie_names)
    if client_cookie:
        drop_names.update(part.partition("=")[0].strip() for part in client_cookie.split(";") if "=" in part)
    kept = [
        part.strip() for part in existing_cookie.split(";") if part.strip() and part.partition("=")[0].strip() not in drop_names
    ]
    parts = [part for part in (client_cookie, *kept) if part]
    return "; ".join(parts) if parts else None


def _copy_request(
    snapshot: _RequestSnapshot,
    body: bytes,
    cookies: httpx.Cookies,
    update_cookies: bool,
    updated_cookie_names: set[str],
) -> httpx.Request:
    headers = httpx.Headers(snapshot.headers)
    headers.pop("transfer-encoding", None)
    if update_cookies:
        existing_cookie = headers.pop("cookie", None)
        probe = httpx.Request(snapshot.method, snapshot.url)
        cookies.set_cookie_header(probe)
        merged = _merge_cookie_header(existing_cookie, probe.headers.get("cookie"), updated_cookie_names)
        if merged is not None:
            headers["cookie"] = merged
    return httpx.Request(
        snapshot.method,
        snapshot.url,
        headers=headers,
        content=body,
        extensions=dict(snapshot.extensions),
    )
