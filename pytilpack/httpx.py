__lazy_modules__ = ["asyncio", "httpx", "logging", "pytilpack", "pytilpack.http", "typing"]

import asyncio
import logging
import typing

import httpx

import pytilpack.http
from pytilpack import _retry

logger = logging.getLogger(__name__)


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
        return await _request_with_retry(
            super().request,
            method,
            url,
            max_retries=self.max_retries,
            initial_delay=self.initial_delay,
            exponential_base=self.exponential_base,
            max_delay=self.max_delay,
            max_jitter=self.max_jitter,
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
    return await _request_with_retry(
        client.request,
        method,
        url,
        max_retries=max_retries,
        initial_delay=initial_delay,
        exponential_base=exponential_base,
        max_delay=max_delay,
        max_jitter=max_jitter,
        **kwargs,
    )


async def _request_with_retry(
    request: typing.Callable[..., typing.Awaitable[httpx.Response]],
    method: str,
    url: httpx.URL | str,
    *,
    max_retries: int,
    initial_delay: float,
    exponential_base: float,
    max_delay: float,
    max_jitter: float,
    **kwargs,
) -> httpx.Response:
    last_response: httpx.Response | None = None
    backoff = _retry.Backoff(initial_delay, exponential_base, max_delay, max_jitter)
    for attempt in range(1, max_retries + 1):
        resp = await request(method, url, **kwargs)
        last_response = resp
        if resp.status_code != 429:
            break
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
    assert last_response is not None
    return last_response
