import http.cookiejar
import io
import json
import time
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
        assert response.status_code == 200
        await client.get("/next")
    assert sent == [
        ("https://a.example.com/orders", "A"),
        ("https://a.example.com/orders", "A"),
        ("https://b.example.com/next", "B"),
    ]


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


@pytest.mark.parametrize("mode", ["stream", "send"])
@pytest.mark.parametrize("uncached", [False, True], ids=["bytes", "uncached"])
@pytest.mark.asyncio
async def test_retry_async_client_stream_and_send(waits: list[float], mode: str, uncached: bool) -> None:
    sent: list[bytes] = []

    async def body_stream() -> typing.AsyncIterator[bytes]:
        yield b"payload"

    class StreamingTransport(httpx.AsyncBaseTransport):
        @typing.override
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            assert isinstance(request.stream, httpx.AsyncByteStream)
            sent.append(b"".join([chunk async for chunk in request.stream]))
            status = 429 if len(sent) == 1 else 200
            return httpx.Response(status, headers={"Retry-After": "0"}, content=b"ok")

    content: bytes | typing.AsyncIterator[bytes] = body_stream() if uncached else b"payload"
    url = "https://example.com/upload"
    async with pytilpack.httpx.RetryAsyncClient(transport=StreamingTransport(), max_retries=2) as client:
        if mode == "stream":
            async with client.stream("POST", url, content=content) as response:
                status = response.status_code
                text = await response.aread()
        else:
            request = client.build_request("POST", url, content=content)
            response = await client.send(request)
            status = response.status_code
            text = response.content

    if uncached:
        assert status == 429
        assert sent == [b"payload"]
        assert not waits
    else:
        assert status == 200
        assert text == b"ok"
        assert sent == [b"payload", b"payload"]
        assert waits == pytest.approx([0.0])


@pytest.mark.parametrize("mode", ["request", "stream", "send", "direct"])
@pytest.mark.asyncio
async def test_retry_propagates_set_cookie_from_429(waits: list[float], mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + sum(waits))
    seen_cookies: list[str | None] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen_cookies.append(request.headers.get("cookie"))
        if len(seen_cookies) == 1:
            return httpx.Response(
                429,
                headers=[
                    ("Retry-After", "0"),
                    ("Set-Cookie", "session=abc; Path=/"),
                    ("Set-Cookie", "sid=1; Max-Age=1; Path=/"),
                ],
            )
        if len(seen_cookies) == 2:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200, content=b"done")

    url = "https://example.com/items"
    if mode == "direct":
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            response = await pytilpack.httpx.arequest_with_retry(client, "GET", url, max_retries=3)
            status = response.status_code
    else:
        async with pytilpack.httpx.RetryAsyncClient(transport=httpx.MockTransport(respond), max_retries=3) as retry_client:
            if mode == "request":
                response = await retry_client.get(url)
                status = response.status_code
            elif mode == "stream":
                async with retry_client.stream("GET", url) as response:
                    status = response.status_code
            else:
                response = await retry_client.send(retry_client.build_request("GET", url))
                status = response.status_code

    assert status == 200
    assert seen_cookies == [None, "session=abc; sid=1", "session=abc"]
    assert waits == pytest.approx([0.0, 2.0])


class _OneShotAsyncIter:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._done = False

    def __aiter__(self) -> typing.AsyncIterator[bytes]:
        return self

    async def __anext__(self) -> bytes:
        if self._done:
            raise StopAsyncIteration
        self._done = True
        return self._data


class _NonSeekableFile:
    def __init__(self, data: bytes) -> None:
        self._buf = io.BytesIO(data)

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def seekable(self) -> bool:
        return False


@pytest.mark.parametrize("mode", ["request", "stream", "send", "direct"])
@pytest.mark.parametrize("kind", ["async-iter", "non-seekable-file", "seekable-file"])
@pytest.mark.asyncio
async def test_retry_non_replayable_and_seekable_bodies(waits: list[float], mode: str, kind: str) -> None:
    sent: list[bytes] = []

    class StreamingTransport(httpx.AsyncBaseTransport):
        @typing.override
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            assert isinstance(request.stream, httpx.AsyncByteStream)
            sent.append(b"".join([chunk async for chunk in request.stream]))
            return httpx.Response(429 if len(sent) == 1 else 200, headers={"Retry-After": "0"})

    url = "https://example.com/upload"
    kwargs: dict[str, typing.Any]
    if kind == "async-iter":
        kwargs = {"content": _OneShotAsyncIter(b"abcdef")}
    elif kind == "non-seekable-file":
        kwargs = {"files": {"file": ("a.txt", _NonSeekableFile(b"abcdef"))}}
    else:
        kwargs = {"files": {"file": ("a.txt", io.BytesIO(b"abcdef"))}}

    if mode == "direct":
        async with httpx.AsyncClient(transport=StreamingTransport()) as client:
            response = await pytilpack.httpx.arequest_with_retry(client, "POST", url, max_retries=2, **kwargs)
            status = response.status_code
    else:
        async with pytilpack.httpx.RetryAsyncClient(transport=StreamingTransport(), max_retries=2) as retry_client:
            if mode == "request":
                response = await retry_client.post(url, **kwargs)
                status = response.status_code
            elif mode == "stream":
                async with retry_client.stream("POST", url, **kwargs) as response:
                    status = response.status_code
            else:
                response = await retry_client.send(retry_client.build_request("POST", url, **kwargs))
                status = response.status_code

    if kind == "seekable-file":
        assert status == 200
        assert len(sent) == 2
        assert sent[0] == sent[1]
        assert b"abcdef" in sent[0]
        assert waits == pytest.approx([0.0])
    else:
        assert status == 429
        assert len(sent) == 1
        assert b"abcdef" in sent[0]
        assert not waits


@pytest.mark.parametrize("mode", ["request", "stream", "send", "direct"])
@pytest.mark.parametrize("via", ["headers", "cookies"])
@pytest.mark.parametrize(
    ("set_cookie", "expected"),
    [
        ("s=1; Path=/", "s=1; auth=x"),
        ("auth=1; Path=/other", "auth=x"),
        ("auth=1; Path=/api; Max-Age=abc", "auth=x"),
        ("auth=; Max-Age=0; Path=/other", "auth=x"),
        ("auth=1; Path=/api", "auth=1"),
        ("auth=; Max-Age=0; Path=/api", ""),
        ("auth=; Expires=Thu, 01 Jan 1970 00:00:00 GMT; Path=/", ""),
    ],
)
@pytest.mark.asyncio
async def test_retry_request_cookies_with_set_cookie(
    waits: list[float], mode: str, via: str, set_cookie: str, expected: str
) -> None:
    seen: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("cookie", ""))
        if len(seen) == 1:
            return httpx.Response(429, headers={"Retry-After": "0", "Set-Cookie": set_cookie})
        return httpx.Response(200)

    url = "https://example.com/api"
    kwargs: dict[str, typing.Any] = {"headers": {"Cookie": "auth=x"}} if via == "headers" else {"cookies": {"auth": "x"}}
    if mode == "direct":
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            response = await pytilpack.httpx.arequest_with_retry(client, "GET", url, max_retries=2, **kwargs)
            status = response.status_code
    else:
        async with pytilpack.httpx.RetryAsyncClient(transport=httpx.MockTransport(respond), max_retries=2) as retry_client:
            if mode == "request":
                response = await retry_client.get(url, **kwargs)
                status = response.status_code
            elif mode == "stream":
                async with retry_client.stream("GET", url, **kwargs) as response:
                    status = response.status_code
            else:
                response = await retry_client.send(retry_client.build_request("GET", url, **kwargs))
                status = response.status_code

    assert status == 200
    assert seen == ["auth=x", expected]
    assert waits == pytest.approx([0.0])


@pytest.mark.parametrize("direct", [False, True])
@pytest.mark.parametrize(
    ("set_cookie", "blocked", "expected"),
    [
        ("b=1; Path=/api", False, "b=1; a=x"),
        ("a=; Max-Age=0; Path=/api", False, "b=x"),
        ("a=1; Path=/api", True, "b=x; a=x"),
    ],
)
@pytest.mark.asyncio
async def test_retry_multiple_cookie_headers(direct: bool, set_cookie: str, blocked: bool, expected: str) -> None:
    seen: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append("; ".join(request.headers.get_list("cookie")))
        if len(seen) == 1:
            return httpx.Response(429, headers={"Retry-After": "0", "Set-Cookie": set_cookie})
        return httpx.Response(200)

    url = "https://example.com/api"
    headers = [("Cookie", "b=x"), ("Cookie", "a=x")]
    client_type = httpx.AsyncClient if direct else pytilpack.httpx.RetryAsyncClient
    async with client_type(transport=httpx.MockTransport(respond)) as client:
        if blocked:
            client.cookies.jar.set_policy(http.cookiejar.DefaultCookiePolicy(blocked_domains=["example.com"]))
        if direct:
            await pytilpack.httpx.arequest_with_retry(client, "GET", url, headers=headers)
        else:
            await client.get(url, headers=headers)
    assert seen == ["b=x; a=x", expected]


@pytest.mark.asyncio
async def test_retry_cookie_scope_after_redirect(waits: list[float]) -> None:
    seen: list[str | None] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("cookie"))
        if len(seen) == 1:
            return httpx.Response(302, headers={"Location": "/other/login", "Set-Cookie": "s=1; Path=/api"})
        if len(seen) == 2:
            return httpx.Response(429, headers={"Retry-After": "0", "Set-Cookie": "auth=; Max-Age=0"})
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=True) as client:
        client.cookies.set("auth", "default", domain="example.com")
        response = await pytilpack.httpx.arequest_with_retry(
            client, "GET", "https://example.com/api", headers={"Cookie": "auth=x"}
        )
    assert response.status_code == 200
    assert seen == ["auth=x", "auth=default", "s=1; auth=x"]
    assert waits == pytest.approx([0.0])


@pytest.mark.parametrize("mode", ["request", "stream", "send", "direct"])
@pytest.mark.asyncio
async def test_retry_with_token_fetching_auth(waits: list[float], mode: str) -> None:
    paths: list[str] = []

    class TokenAuth(httpx.Auth):
        @typing.override
        def auth_flow(self, request: httpx.Request) -> typing.Generator[httpx.Request, httpx.Response, None]:
            token_resp = yield httpx.Request("POST", "https://example.com/token")
            request.headers["Authorization"] = f"Bearer {token_resp.text}"
            yield request

    def respond(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/token":
            return httpx.Response(200, text="tok")
        assert request.headers["Authorization"] == "Bearer tok"
        return httpx.Response(429 if paths.count("/data") == 1 else 200, headers={"Retry-After": "0"})

    url = "https://example.com/data"
    auth = TokenAuth()
    if mode == "direct":
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            response = await pytilpack.httpx.arequest_with_retry(client, "POST", url, max_retries=2, auth=auth)
            status = response.status_code
    else:
        async with pytilpack.httpx.RetryAsyncClient(transport=httpx.MockTransport(respond), max_retries=2) as retry_client:
            if mode == "request":
                response = await retry_client.post(url, auth=auth)
                status = response.status_code
            elif mode == "stream":
                async with retry_client.stream("POST", url, auth=auth) as response:
                    status = response.status_code
            else:
                response = await retry_client.send(retry_client.build_request("POST", url), auth=auth)
                status = response.status_code

    assert status == 200
    assert paths == ["/token", "/data", "/token", "/data"]
    assert waits == pytest.approx([0.0])


@pytest.mark.asyncio
async def test_arequest_with_retry_does_not_leak_override_to_other_client(waits: list[float]) -> None:
    inner_calls = 0
    outer_calls = 0

    def inner_respond(_request: httpx.Request) -> httpx.Response:
        nonlocal inner_calls
        inner_calls += 1
        return httpx.Response(429 if inner_calls < 3 else 200, headers={"Retry-After": "0"})

    def outer_respond(_request: httpx.Request) -> httpx.Response:
        nonlocal outer_calls
        outer_calls += 1
        return httpx.Response(429, headers={"Retry-After": "0"})

    async with pytilpack.httpx.RetryAsyncClient(transport=httpx.MockTransport(inner_respond), max_retries=3) as inner_client:

        class OuterClient(pytilpack.httpx.RetryAsyncClient):
            @typing.override
            async def request(self, method: str, url: httpx.URL | str, **kwargs: typing.Any) -> httpx.Response:
                nested = await inner_client.get("https://example.com/nested")
                assert nested.status_code == 200
                return await super().request(method, url, **kwargs)

        async with OuterClient(transport=httpx.MockTransport(outer_respond), max_retries=5) as outer_client:
            response = await pytilpack.httpx.arequest_with_retry(
                outer_client, "GET", "https://example.com/outer", max_retries=1
            )

    assert response.status_code == 429
    assert inner_calls == 3
    assert outer_calls == 1
    assert waits == pytest.approx([0.0, 0.0])


@pytest.mark.parametrize("with_other_update", [False, True], ids=["delete-only", "delete-and-set"])
@pytest.mark.parametrize("mode", ["request", "stream", "send", "direct"])
@pytest.mark.asyncio
async def test_retry_drops_deleted_cookie_and_keeps_request_cookie(
    waits: list[float], with_other_update: bool, mode: str
) -> None:
    seen: list[str | None] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("cookie"))
        if len(seen) == 1:
            headers: list[tuple[str, str]] = [("Retry-After", "0"), ("Set-Cookie", "sess=; Max-Age=0; Path=/")]
            if with_other_update:
                headers.append(("Set-Cookie", "fresh=1; Path=/"))
            return httpx.Response(429, headers=headers)
        return httpx.Response(200)

    url = "https://example.com/logout"
    req_kwargs: dict[str, typing.Any] = {"cookies": {"auth": "x"}} if with_other_update else {}
    client_cls = httpx.AsyncClient if mode == "direct" else pytilpack.httpx.RetryAsyncClient
    client_kwargs: dict[str, typing.Any] = {"transport": httpx.MockTransport(respond)}
    if mode != "direct":
        client_kwargs["max_retries"] = 2
    async with client_cls(**client_kwargs) as client:
        client.cookies.set("sess", "old", domain="example.com")
        if mode == "direct":
            response = await pytilpack.httpx.arequest_with_retry(client, "GET", url, max_retries=2, **req_kwargs)
            status = response.status_code
        elif mode == "request":
            response = await client.get(url, **req_kwargs)
            status = response.status_code
        elif mode == "stream":
            async with client.stream("GET", url, **req_kwargs) as response:
                status = response.status_code
        else:
            response = await client.send(client.build_request("GET", url, **req_kwargs))
            status = response.status_code

    assert status == 200
    assert len(seen) == 2
    assert seen[0] is not None and "sess=old" in seen[0]
    if with_other_update:
        assert seen[1] is not None
        assert "sess=" not in seen[1]
        assert "fresh=1" in seen[1]
        assert "auth=x" in seen[1]
    else:
        assert seen[1] is None
    assert waits == pytest.approx([0.0])
