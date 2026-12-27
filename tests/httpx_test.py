import json
import types
import typing

import httpx
import pytest

import pytilpack.httpx


@pytest.mark.parametrize("direct", [False, True])
@pytest.mark.parametrize("body", ["bytes", "generator", "uncached"])
@pytest.mark.asyncio
async def test_retry_body(direct: bool, body: str) -> None:
    sent: list[bytes] = []

    async def stream() -> typing.AsyncIterator[bytes]:
        yield b"order=42"

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        return httpx.Response(429 if len(sent) == 1 else 200, headers={"Retry-After": "0"})

    class StreamingTransport(httpx.AsyncBaseTransport):
        @typing.override
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            assert isinstance(request.stream, httpx.AsyncByteStream)
            sent.append(b"".join([chunk async for chunk in request.stream]))
            return httpx.Response(429, headers={"Retry-After": "0"})

    transport = StreamingTransport() if body == "uncached" else httpx.MockTransport(respond)
    content = b"order=42" if body == "bytes" else stream()
    url = "https://example.com/orders"
    if direct:
        async with httpx.AsyncClient(transport=transport) as client:
            response = await pytilpack.httpx.arequest_with_retry(client, "POST", url, max_retries=2, content=content)
    else:
        async with pytilpack.httpx.RetryAsyncClient(transport=transport, max_retries=2) as retry_client:
            response = await retry_client.post(url, content=content)

    if body == "uncached":
        assert sent == [b"order=42"]
        assert response.status_code == 429
    else:
        assert sent == [b"order=42", b"order=42"]
        assert response.status_code == 200


@pytest.mark.parametrize("direct", [False, True])
@pytest.mark.asyncio
async def test_retry_keeps_original_request(direct: bool) -> None:
    order = {"order": 42}
    tags = ["b", "a"]
    params: dict[str, int | list[str]] = {"order": 42, "tag": tags}
    headers = {"Idempotency-Key": "first"}
    sent: list[tuple[bytes, str, str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://example.com/orders?order=42&tag=b&tag=a"
        sent.append((request.content, request.headers["Content-Type"], request.headers["Idempotency-Key"]))
        params["order"] = 43
        tags.clear()
        headers["Idempotency-Key"] = "next"
        order.clear()
        return httpx.Response(429 if len(sent) == 1 else 200, headers={"Retry-After": "0"})

    transport = httpx.MockTransport(respond)
    url = "https://example.com/orders"
    if direct:
        async with httpx.AsyncClient(transport=transport) as client:
            response = await pytilpack.httpx.arequest_with_retry(
                client, "POST", url, params=params, json=order, headers=headers
            )
    else:
        async with pytilpack.httpx.RetryAsyncClient(transport=transport) as retry_client:
            response = await retry_client.post(url, params=params, json=order, headers=headers)
    assert response.status_code == 200
    assert len(sent) == 2
    assert sent[0] == sent[1]
    assert json.loads(sent[0][0]) == {"order": 42}
    assert sent[0][1] == "application/json"
    assert sent[0][2] == "first"


@pytest.mark.parametrize("direct", [False, True])
@pytest.mark.parametrize("with_tags", [False, True])
@pytest.mark.asyncio
async def test_retry_keeps_client_query(direct: bool, with_tags: bool) -> None:
    sent: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        if len(sent) == 1:
            client.params = httpx.QueryParams(order=43, added=1)
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200)

    url = "https://example.com/orders"
    params = {"tag": ["b", "a"]} if with_tags else None
    client_type = httpx.AsyncClient if direct else pytilpack.httpx.RetryAsyncClient
    async with client_type(transport=httpx.MockTransport(respond), params={"order": 42, "old": 1}) as client:
        if direct:
            response = await pytilpack.httpx.arequest_with_retry(client, "GET", url, params=params)
        else:
            response = await client.get(url, params=params)
        assert response.status_code == 200
        await client.get(url)
    original = url + "?order=42&old=1" + ("&tag=b&tag=a" if with_tags else "")
    assert sent == [original, original, url + "?order=43&added=1"]


@pytest.mark.asyncio
async def test_retry_stops_when_base_url_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[str, str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append((str(request.url), request.headers["Authorization"]))
        return httpx.Response(429 if len(sent) == 1 else 200, headers={"Retry-After": "0"})

    async def switch_client(_delay: float) -> None:
        client.base_url = "https://b.example.com"
        client.headers["Authorization"] = "B"

    monkeypatch.setattr(pytilpack.httpx, "asyncio", types.SimpleNamespace(sleep=switch_client))
    async with pytilpack.httpx.RetryAsyncClient(
        transport=httpx.MockTransport(respond), base_url="https://a.example.com", headers={"Authorization": "A"}
    ) as client:
        response = await client.post("/orders")
        assert response.status_code == 429
        await client.get("/next")
    assert sent == [("https://a.example.com/orders", "A"), ("https://b.example.com/next", "B")]


@pytest.mark.parametrize("direct", [False, True])
@pytest.mark.parametrize("multipart", [False, True])
@pytest.mark.asyncio
async def test_retry_reproducible_body(direct: bool, multipart: bool) -> None:
    sent: list[bytes] = []

    class Transport(httpx.AsyncBaseTransport):
        @typing.override
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            assert isinstance(request.stream, httpx.AsyncByteStream)
            sent.append(b"".join([chunk async for chunk in request.stream]))
            if not multipart and len(sent) == 1:
                challenge = 'Digest realm="test", nonce="example", qop="auth"'
                return httpx.Response(401, headers={"WWW-Authenticate": challenge})
            return httpx.Response(200 if len(sent) == (2 if multipart else 3) else 429, headers={"Retry-After": "0"})

    url = "https://example.com/orders"
    kwargs: dict[str, typing.Any]
    if multipart:
        kwargs = {"files": {"file": ("x.txt", b"order=42")}, "headers": {"Content-Type": "multipart/form-data; boundary=test"}}
    else:
        kwargs = {"json": {"order": 42}, "auth": httpx.DigestAuth("user", "test")}
    if direct:
        async with httpx.AsyncClient(transport=Transport()) as client:
            response = await pytilpack.httpx.arequest_with_retry(client, "POST", url, max_retries=2, **kwargs)
    else:
        async with pytilpack.httpx.RetryAsyncClient(transport=Transport(), max_retries=2) as retry_client:
            response = await retry_client.post(url, **kwargs)
    assert response.status_code == 200
    assert b"42" in sent[0]
    assert sent == [sent[0]] * (2 if multipart else 3)


@pytest.fixture(name="waits")
def _waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    delays: list[float] = []

    async def record_sleep(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr(pytilpack.httpx, "asyncio", types.SimpleNamespace(sleep=record_sleep))
    return delays


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "statuses,retry_after,attempts,expected_status,expected_waits",
    [
        ([200], None, 3, 200, []),
        ([429, 429, 200], "0.07", 3, 200, [0.07, 0.07]),
        ([429, 429, 200], None, 3, 200, [0.01, 0.02]),
        ([429, 429], "0.01", 2, 429, [0.01]),
        ([429], "0.2", 1, 429, []),
        ([429], "0.2", 0, 429, []),
        ([200], None, 0, 200, []),
        ([500], None, 3, 500, []),
    ],
)
async def test_retry_async_client(
    waits: list[float],
    monkeypatch: pytest.MonkeyPatch,
    statuses: list[int],
    retry_after: str | None,
    attempts: int,
    expected_status: int,
    expected_waits: list[float],
) -> None:
    sent: list[tuple[str, int]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        status = statuses[min(len(sent), len(statuses) - 1)]
        assert request.headers["X-Client"] == "configured"
        sent.append((str(request.url), len(waits)))
        headers = {"Retry-After": retry_after} if status == 429 and retry_after is not None else {}
        return httpx.Response(status, headers=headers, json={"status": status})

    url = "https://example.com/test?mode=retry"
    created: list[object] = []
    original_init = httpx.AsyncClient.__init__

    def counting_init(self: httpx.AsyncClient, *args: typing.Any, **kwargs: typing.Any) -> None:
        created.append(self)
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", counting_init)
    async with pytilpack.httpx.RetryAsyncClient(
        transport=httpx.MockTransport(respond),
        base_url="https://example.com",
        headers={"X-Client": "configured"},
        max_retries=attempts,
        initial_delay=0.01,
        max_jitter=0,
    ) as client:
        response = await client.get("/test", params={"mode": "retry"})

    assert len(created) == 1
    assert response.status_code == expected_status
    assert response.json() == {"status": expected_status}
    assert sent == [(url, completed_waits) for completed_waits in range(len(statuses))]
    assert waits == pytest.approx(expected_waits)


@pytest.mark.asyncio
async def test_arequest_with_retry_direct(waits: list[float]) -> None:
    sent: list[tuple[str, str]] = []
    statuses = iter((429, 429, 200))

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append((request.method, request.url.path))
        return httpx.Response(next(statuses), json={"message": "success"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        response = await pytilpack.httpx.arequest_with_retry(
            client, "GET", "https://example.com/test", max_retries=3, initial_delay=0.01, max_jitter=0
        )

    assert response.status_code == 200
    assert response.json() == {"message": "success"}
    assert sent == [("GET", "/test")] * 3
    assert waits == pytest.approx([0.01, 0.02])


@pytest.mark.parametrize("use_retry_client", [False, True], ids=["async-client", "retry-client"])
@pytest.mark.asyncio
async def test_arequest_with_retry_runs_subclass_request_and_no_double_retry(
    waits: list[float], use_retry_client: bool
) -> None:
    sent: list[str] = []
    recorded: list[tuple[str, str]] = []

    class CustomAsyncClient(httpx.AsyncClient):
        @typing.override
        async def request(self, method: str, url: httpx.URL | str, **kwargs: typing.Any) -> httpx.Response:
            recorded.append((method, str(url)))
            headers = httpx.Headers(kwargs.get("headers"))
            headers["X-From-Subclass"] = "yes"
            kwargs["headers"] = headers
            return await super().request(method, url, **kwargs)

    class CustomRetryClient(pytilpack.httpx.RetryAsyncClient):
        @typing.override
        async def request(self, method: str, url: httpx.URL | str, **kwargs: typing.Any) -> httpx.Response:
            recorded.append((method, str(url)))
            headers = httpx.Headers(kwargs.get("headers"))
            headers["X-From-Subclass"] = "yes"
            kwargs["headers"] = headers
            return await super().request(method, url, **kwargs)

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers["X-From-Subclass"])
        return httpx.Response(429, headers={"Retry-After": "0"})

    transport = httpx.MockTransport(respond)
    client: httpx.AsyncClient = (
        CustomRetryClient(transport=transport, max_retries=3) if use_retry_client else CustomAsyncClient(transport=transport)
    )
    async with client:
        response = await pytilpack.httpx.arequest_with_retry(client, "GET", "https://example.com/custom", max_retries=3)

    assert response.status_code == 429
    assert sent == ["yes", "yes", "yes"]
    assert recorded == [("GET", "https://example.com/custom")]
    assert waits == pytest.approx([0.0, 0.0])
