import asyncio
import logging
import typing

import pytest
import quart
import quart_auth

import pytilpack.quart.proxy_fix

_DummyReceive = typing.Callable[[], typing.Awaitable[typing.Any]]
_DummySend = typing.Callable[[typing.Any], typing.Awaitable[None]]


async def _noop_receive() -> typing.Any:
    await asyncio.sleep(0)
    return {}


async def _noop_send(msg: typing.Any) -> None:
    del msg


def _make_app(proxy_fix_kwargs: dict | None = None) -> tuple[quart.Quart, pytilpack.quart.proxy_fix.ProxyFix]:
    app = quart.Quart(__name__)

    @app.route("/test")
    async def test_endpoint():
        return "OK"

    kwargs = proxy_fix_kwargs or {}
    middleware = pytilpack.quart.proxy_fix.ProxyFix(app, **kwargs)
    return app, middleware


def _make_scope(headers: list[tuple[bytes, bytes]] | None = None) -> dict:
    return {
        "type": "http",
        "method": "GET",
        "path": "/test",
        "root_path": "",
        "query_string": b"",
        "headers": headers or [],
        "server": ("localhost", 80),
        "client": ("127.0.0.1", 12345),
        "scheme": "http",
    }


@pytest.mark.asyncio
async def test_static_prefix_sets_config_at_init():
    app, _ = _make_app({"static_prefix": "/myapp"})

    assert app.config["APPLICATION_ROOT"] == "/myapp"
    assert app.config["SESSION_COOKIE_PATH"] == "/myapp"
    assert app.config["QUART_AUTH_COOKIE_PATH"] == "/myapp"


@pytest.mark.asyncio
async def test_static_prefix_sets_quart_auth_cookie_path():
    app = quart.Quart(__name__)

    @app.route("/test")
    async def test_endpoint():
        return "OK"

    quart_auth_ext = quart_auth.QuartAuth(app)
    pytilpack.quart.proxy_fix.ProxyFix(app, static_prefix="/myapp")

    assert quart_auth_ext.cookie_path == "/myapp"


@pytest.mark.asyncio
async def test_static_prefix_invalid_raises_value_error():
    app = quart.Quart(__name__)

    with pytest.raises(ValueError):
        pytilpack.quart.proxy_fix.ProxyFix(app, static_prefix="//evil.com")

    with pytest.raises(ValueError):
        pytilpack.quart.proxy_fix.ProxyFix(app, static_prefix="noprefix")

    with pytest.raises(ValueError):
        pytilpack.quart.proxy_fix.ProxyFix(app, static_prefix="/bad\x0dprefix")


def _make_session_app(proxy_fix_kwargs: dict | None = None) -> quart.Quart:
    app = quart.Quart(__name__)
    app.secret_key = "test-secret-key"
    app.config["QUART_AUTH_COOKIE_SECURE"] = False
    quart_auth.QuartAuth(app)

    @app.route("/login")
    async def login():
        quart.session["user"] = "alice"
        quart_auth.login_user(quart_auth.AuthUser("alice"))
        return "OK"

    @app.route("/x")
    async def x():
        return quart.url_for("x")

    @app.route("/le")
    async def le():
        return "le"

    app.asgi_app = pytilpack.quart.proxy_fix.ProxyFix(app, **(proxy_fix_kwargs or {}))  # type: ignore[method-assign]
    return app


def _cookie_paths(response: typing.Any) -> list[str]:
    return [
        part.split("=", 1)[1]
        for set_cookie in response.headers.getlist("Set-Cookie")
        for part in set_cookie.split("; ")
        if part.startswith("Path=")
    ]


@pytest.mark.asyncio
async def test_forged_prefix_does_not_change_cookie_path_of_others():
    app = _make_session_app()

    forged = await app.test_client().get("/evil/login", headers={"X-Forwarded-Prefix": "/evil"})
    assert forged.status_code == 200

    others = await app.test_client().get("/login")
    assert _cookie_paths(others) == ["/", "/"]
    assert app.config["APPLICATION_ROOT"] == "/"


@pytest.mark.asyncio
async def test_static_prefix_sets_cookie_path(caplog: pytest.LogCaptureFixture):
    app = _make_session_app({"static_prefix": "/app"})

    with caplog.at_level(logging.WARNING, logger="pytilpack.quart.proxy_fix"):
        same = await app.test_client().get("/login", headers={"X-Forwarded-Prefix": "/app/"})
        assert _cookie_paths(same) == ["/app", "/app"]
        assert not [r for r in caplog.records if "pin済みの値と異なります" in r.message]

        response = await app.test_client().get("/login", headers={"X-Forwarded-Prefix": "/evil"})

    assert _cookie_paths(response) == ["/app", "/app"]
    assert any("pin済みの値と異なります" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_no_static_prefix_does_not_warn_on_different_prefixes(caplog: pytest.LogCaptureFixture):
    app = _make_session_app()

    with caplog.at_level(logging.WARNING, logger="pytilpack.quart.proxy_fix"):
        await app.test_client().get("/x", headers={"X-Forwarded-Prefix": "/app1"})
        await app.test_client().get("/x", headers={"X-Forwarded-Prefix": "/app2"})

    assert not [r for r in caplog.records if "pin済みの値と異なります" in r.message]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/x", "/app/x"])
async def test_prefix_routes_stripped_and_unstripped(path: str):
    app = _make_session_app()

    response = await app.test_client().get(path, headers={"X-Forwarded-Prefix": "/app"})

    assert response.status_code == 200
    assert await response.get_data(as_text=True) == "/app/x"


@pytest.mark.asyncio
async def test_forwarded_client_and_scheme() -> None:
    app = quart.Quart(__name__)

    @app.route("/")
    async def index() -> dict[str, str | None]:
        return {"client": quart.request.remote_addr, "url": quart.request.url}

    app.asgi_app = pytilpack.quart.proxy_fix.ProxyFix(app)  # type: ignore[method-assign]
    response = await app.test_client().get(
        "/",
        headers={"Host": "example.com", "X-Forwarded-For": "192.0.2.1, 192.0.2.2", "X-Forwarded-Proto": "http, https"},
        scope_base={"client": ("127.0.0.1", 12345)},
    )

    assert await response.get_json() == {"client": "192.0.2.2", "url": "https://example.com/"}


@pytest.mark.asyncio
async def test_prefix_requires_path_boundary():
    app = _make_session_app()

    response = await app.test_client().get("/apple", headers={"X-Forwarded-Prefix": "/app"})

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_invalid_prefix_is_rejected(caplog):
    _, middleware = _make_app({"x_prefix": 1})

    received_scopes: list[dict] = []

    async def fake_asgi(scope: typing.Any, receive: typing.Any, send: typing.Any) -> None:
        del receive, send
        received_scopes.append(scope)

    middleware.asgi_app = fake_asgi

    with caplog.at_level(logging.WARNING, logger="pytilpack.quart.proxy_fix"):
        scope = _make_scope([(b"x-forwarded-prefix", b"//evil.com")])
        await middleware(scope, _noop_receive, _noop_send)  # type: ignore[arg-type]

    assert middleware.quartapp.config.get("APPLICATION_ROOT", "/") == "/"
    assert received_scopes[0].get("root_path", "") == ""
    assert any("不正な値" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_crlf_prefix_is_rejected(caplog):
    app, middleware = _make_app({"x_prefix": 1})

    received_scopes: list[dict] = []

    async def fake_asgi(scope: typing.Any, receive: typing.Any, send: typing.Any) -> None:
        del receive, send
        received_scopes.append(scope)

    middleware.asgi_app = fake_asgi

    with caplog.at_level(logging.WARNING, logger="pytilpack.quart.proxy_fix"):
        scope = _make_scope([(b"x-forwarded-prefix", b"/app\r\nX-Injected: evil")])
        await middleware(scope, _noop_receive, _noop_send)  # type: ignore[arg-type]

    assert app.config.get("APPLICATION_ROOT", "/") == "/"
    assert received_scopes[0].get("root_path", "") == ""
    assert any("不正な値" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_forwarded_host_trusted_hosts_allowed():
    _, middleware = _make_app({"x_host": 1, "trusted_hosts": ["allowed.example.com"]})

    received_scopes: list[dict] = []

    async def fake_asgi(scope: typing.Any, receive: typing.Any, send: typing.Any) -> None:
        del receive, send
        received_scopes.append(scope)

    middleware.asgi_app = fake_asgi

    scope = _make_scope([(b"host", b"localhost"), (b"x-forwarded-host", b"allowed.example.com")])
    await middleware(scope, _noop_receive, _noop_send)  # type: ignore[arg-type]

    assert received_scopes[0]["server"] == ("allowed.example.com", 80)
    assert [value for name, value in received_scopes[0]["headers"] if name == b"host"] == [b"allowed.example.com"]


@pytest.mark.asyncio
async def test_forwarded_host_trusted_hosts_rejected(caplog):
    _, middleware = _make_app({"x_host": 1, "trusted_hosts": ["allowed.example.com"]})

    received_scopes: list[dict] = []

    async def fake_asgi(scope: typing.Any, receive: typing.Any, send: typing.Any) -> None:
        del receive, send
        received_scopes.append(scope)

    middleware.asgi_app = fake_asgi

    with caplog.at_level(logging.WARNING, logger="pytilpack.quart.proxy_fix"):
        scope = _make_scope([(b"host", b"localhost"), (b"x-forwarded-host", b"evil.example.com")])
        await middleware(scope, _noop_receive, _noop_send)  # type: ignore[arg-type]

    assert received_scopes[0]["server"] == ("localhost", 80)
    assert [value for name, value in received_scopes[0]["headers"] if name == b"host"] == [b"localhost"]
    assert any("許可リスト外" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_forwarded_host_crlf_rejected(caplog):
    _, middleware = _make_app({"x_host": 1})

    received_scopes: list[dict] = []

    async def fake_asgi(scope: typing.Any, receive: typing.Any, send: typing.Any) -> None:
        del receive, send
        received_scopes.append(scope)

    middleware.asgi_app = fake_asgi

    with caplog.at_level(logging.WARNING, logger="pytilpack.quart.proxy_fix"):
        scope = _make_scope([(b"host", b"localhost"), (b"x-forwarded-host", b"evil.com\r\nX-Injected: bad")])
        await middleware(scope, _noop_receive, _noop_send)  # type: ignore[arg-type]

    assert received_scopes[0]["server"] == ("localhost", 80)
    assert [value for name, value in received_scopes[0]["headers"] if name == b"host"] == [b"localhost"]
    assert any("不正な値" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_static_prefix_scope_root_path_is_set():
    app, middleware = _make_app({"static_prefix": "/myapp", "x_prefix": 1})
    assert app.config["APPLICATION_ROOT"] == "/myapp"

    received_scopes: list[dict] = []

    async def fake_asgi(scope: typing.Any, receive: typing.Any, send: typing.Any) -> None:
        del receive, send
        received_scopes.append(scope)

    middleware.asgi_app = fake_asgi

    scope = _make_scope([(b"x-forwarded-prefix", b"/other")])
    await middleware(scope, _noop_receive, _noop_send)  # type: ignore[arg-type]

    assert received_scopes[0]["root_path"] == "/other"
    assert app.config["APPLICATION_ROOT"] == "/myapp"


@pytest.mark.asyncio
@pytest.mark.parametrize(("hops", "expected"), [(0, ""), (1, "/last"), (2, "/app,part"), (3, "/first"), (4, "")])
async def test_quoted_prefix_across_header_lines(hops: int, expected: str) -> None:
    _, middleware = _make_app({"x_prefix": hops})
    captured: list[dict] = []

    async def capture(scope: typing.Any, receive: typing.Any, send: typing.Any) -> None:
        del receive, send
        captured.append(scope)

    middleware.asgi_app = capture
    scope = _make_scope([(b"x-forwarded-prefix", b"/first"), (b"x-forwarded-prefix", b'"/app,part", /last')])
    await middleware(scope, _noop_receive, _noop_send)  # type: ignore[arg-type]
    assert captured[0]["root_path"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("server", "headers", "expected_server", "expected_host"),
    [
        (("localhost", 5000), {b"x-forwarded-host": b"[::1]:8443"}, ("::1", 8443), [b"[::1]:8443"]),
        (("localhost", 5000), {b"x-forwarded-host": b"[::1]"}, ("::1", 5000), [b"[::1]"]),
        (("localhost", 5000), {b"x-forwarded-host": b"example.com:8443"}, ("example.com", 8443), [b"example.com:8443"]),
        (None, {b"x-forwarded-host": b"[::1]:8443", b"x-forwarded-port": b"443"}, ("::1", 443), [b"[::1]:443"]),
        (("::1", 5000), {b"x-forwarded-port": b"443"}, ("::1", 443), [b"[::1]:443"]),
        (
            ("127.0.0.1", 5000),
            {b"host": b"example.com", b"x-forwarded-port": b"443"},
            ("example.com", 443),
            [b"example.com:443"],
        ),
        (None, {b"host": b"example.com:5000", b"x-forwarded-port": b"443"}, ("example.com", 443), [b"example.com:443"]),
        (None, {b"host": b"[::1]:5000", b"x-forwarded-port": b"443"}, ("::1", 443), [b"[::1]:443"]),
        (None, {b"x-forwarded-port": b"443"}, None, []),
    ],
)
async def test_forwarded_host_and_port(
    server: tuple[str, int] | None,
    headers: dict[bytes, bytes],
    expected_server: tuple[str, int] | None,
    expected_host: list[bytes],
) -> None:
    _, middleware = _make_app({"x_host": 1, "x_port": 1})
    captured: list[dict] = []

    async def capture(scope: typing.Any, receive: typing.Any, send: typing.Any) -> None:
        del receive, send
        captured.append(scope)

    middleware.asgi_app = capture
    scope = _make_scope(list(headers.items())) | {"server": server}
    await middleware(scope, _noop_receive, _noop_send)  # type: ignore[arg-type]

    assert captured[0]["server"] == expected_server
    assert [value for name, value in captured[0]["headers"] if name == b"host"] == expected_host
