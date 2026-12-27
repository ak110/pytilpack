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
    async def request(self, method: str, url: httpx.URL | str, **kwargs) -> httpx.Response:
        override = _active_retry.get()
        settings = (
            override
            if override is not None
            else _RetrySettings(self.max_retries, self.initial_delay, self.exponential_base, self.max_delay, self.max_jitter)
        )
        return await _request_with_retry(
            self,
            method,
            url,
            max_retries=settings.max_retries,
            initial_delay=settings.initial_delay,
            exponential_base=settings.exponential_base,
            max_delay=settings.max_delay,
            max_jitter=settings.max_jitter,
            use_client_request=False,
            **kwargs,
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
    if isinstance(client, RetryAsyncClient):
        token = _active_retry.set(_RetrySettings(max_retries, initial_delay, exponential_base, max_delay, max_jitter))
        try:
            return await client.request(method, url, **kwargs)
        finally:
            _active_retry.reset(token)
    return await _request_with_retry(
        client,
        method,
        url,
        max_retries=max_retries,
        initial_delay=initial_delay,
        exponential_base=exponential_base,
        max_delay=max_delay,
        max_jitter=max_jitter,
        use_client_request=True,
        **kwargs,
    )


async def _request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: httpx.URL | str,
    *,
    max_retries: int,
    initial_delay: float,
    exponential_base: float,
    max_delay: float,
    max_jitter: float,
    use_client_request: bool,
    **kwargs,
) -> httpx.Response:
    backoff = _retry.Backoff(initial_delay, exponential_base, max_delay, max_jitter)
    send_options = {key: kwargs.pop(key) for key in ("auth", "follow_redirects") if key in kwargs}
    if kwargs.get("headers") is not None:
        kwargs["headers"] = httpx.Headers(kwargs["headers"])
    replayable_files = _replayable_files(kwargs)
    original_base_url = client.base_url
    if use_client_request:
        resp = await client.request(method, url, **kwargs, **send_options)
        first_request = resp.history[0].request if resp.history else resp.request
        original_url = first_request.url
        kwargs["headers"] = httpx.Headers(first_request.headers)
        kwargs.pop("params", None)
    else:
        request = client.build_request(method, url, **kwargs)
        original_url = request.url
        kwargs.pop("params", None)
        resp = await client.send(request, **send_options)
    attempt = 1
    while True:
        if resp.status_code != 429 or attempt >= max_retries:
            return resp
        if attempt == 1 and not await _prepare_replay(resp, kwargs, replayable_files):
            return resp
        retry_after = pytilpack.http.get_retry_after(resp.headers.get("Retry-After"))
        wait = backoff.wait(retry_after)
        if retry_after is None:
            backoff.advance()
        logger.info(
            "arequest_with_retry: HTTP 429 (retry %d/%d)",
            attempt,
            max_retries,
        )
        await asyncio.sleep(wait)
        if client.base_url != original_base_url:
            return resp
        request = client.build_request(method, original_url, **kwargs)
        request.url = original_url
        resp = await client.send(request, **send_options)
        attempt += 1


def _replayable_files(kwargs: dict[str, typing.Any]) -> bool:
    files = kwargs.get("files")
    if not isinstance(files, (typing.Mapping, typing.Sequence)) or not files or kwargs.get("content") is not None:
        return False
    if kwargs.get("data") is not None and not isinstance(kwargs["data"], typing.Mapping):
        return False
    items = files.items() if isinstance(files, typing.Mapping) else files
    return all(isinstance(value[1] if isinstance(value, tuple) else value, (bytes, str)) for _, value in items)


async def _prepare_replay(response: httpx.Response, kwargs: dict[str, typing.Any], replayable_files: bool) -> bool:
    if isinstance(kwargs.get("content"), (bytes, str, type(None))) and all(
        kwargs.get(key) is None for key in ("data", "json", "files")
    ):
        return True
    request = response.history[0].request if response.history else response.request
    if request is not response.request and not response.history[0].is_redirect:
        return False
    try:
        kwargs["content"] = request.content
    except httpx.RequestNotRead:
        if not replayable_files:
            return False
        kwargs["content"] = await request.aread()
    for key in ("data", "json", "files"):
        kwargs.pop(key, None)
    if "Content-Type" in request.headers:
        headers = httpx.Headers(kwargs.get("headers"))
        headers["Content-Type"] = request.headers["Content-Type"]
        kwargs["headers"] = headers
    return True
