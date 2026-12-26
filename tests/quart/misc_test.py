import asyncio
import pathlib
import socket
import types

import httpx
import pytest
import quart

import pytilpack.quart
import pytilpack.quart.misc


@pytest.mark.parametrize(("query", "expected"), [(b"a=\xff", "/page?a=\ufffd"), ("a=あ".encode(), "/page?a=あ")])
@pytest.mark.asyncio
async def test_get_next_url(query: bytes, expected: str) -> None:
    app = quart.Quart(__name__)

    @app.get("/page")
    async def page() -> str:
        # pyfltr: allow-comment Quartはルーティング時にもUTF-8でデコードするため、ビューで入力を設定する。
        quart.request.query_string = query
        return pytilpack.quart.get_next_url()

    response = await app.test_client().get("/page")
    assert response.status_code == 200
    assert await response.get_data(as_text=True) == expected


@pytest.mark.asyncio
async def test_run_sync():

    @pytilpack.quart.run_sync
    def sync_function(x: int, y: int) -> int:
        return x + y

    result = await sync_function(3, 5)
    assert result == 8

    result = await sync_function(x=10, y=20)
    assert result == 30


@pytest.mark.asyncio
async def test_static_url_for(tmp_path):
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    test_file = static_dir / "test.css"
    test_file.write_text("body { color: red; }")
    static_dir_str = str(static_dir)

    app = quart.Quart(__name__, static_folder=static_dir_str)
    async with app.test_request_context("/"):
        url = pytilpack.quart.static_url_for("test.css")
        assert url.startswith("/static/test.css?v=")
        mtime = int(test_file.stat().st_mtime)
        assert f"v={mtime}" in url

        url = pytilpack.quart.static_url_for("test.css", cache_busting=False)
        assert url == "/static/test.css"

        url = pytilpack.quart.static_url_for("notexist.css")
        assert url == "/static/notexist.css"


@pytest.mark.asyncio
async def test_run(tmp_path: pathlib.Path) -> None:
    (tmp_path / "hello.html").write_text("<p>Hello, {{ name }}!</p>\n")

    app = quart.Quart(__name__, template_folder=str(tmp_path))

    @app.route("/hello")
    def index():
        return "Hello, World!"

    async with pytilpack.quart.run(app, port=0) as port:
        assert port > 0
        response = httpx.get(f"http://localhost:{port}/hello", timeout=5)
        assert response.read() == b"Hello, World!"
        assert response.status_code == 200

    with socket.socket() as client:
        client.settimeout(0.2)
        assert client.connect_ex(("localhost", port)) != 0


@pytest.mark.asyncio
async def test_run_bind_failure() -> None:
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        with pytest.raises(RuntimeError, match="起動に失敗"):
            async with pytilpack.quart.run(quart.Quart(__name__), host="127.0.0.1", port=occupied.getsockname()[1]):
                pytest.fail("使用中のポートで起動した")


@pytest.mark.asyncio
async def test_run_startup_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter((0.0, 11.0))
    monkeypatch.setattr(pytilpack.quart.misc, "time", types.SimpleNamespace(monotonic=lambda: next(ticks)))
    with pytest.raises(TimeoutError, match="10秒"):
        async with pytilpack.quart.run(quart.Quart(__name__), host="127.0.0.1", port=0):
            pytest.fail("上限を超えて起動した")


@pytest.mark.asyncio
async def test_get_routes() -> None:
    # arid: disable
    app = quart.Quart(__name__)

    @app.route("/")
    async def index():
        return "Home"

    @app.route("/users")
    async def users_list():
        return "Users"

    @app.route("/users/<int:user_id>")
    async def user_detail(user_id: int):
        return f"User {user_id}"

    @app.route("/users/<int:user_id>/posts/<post_id>")
    async def user_post(user_id: int, post_id: str):
        return f"User {user_id} Post {post_id}"

    @app.route("/api/v1/items/<item_id>")
    async def api_item(item_id: str):
        return f"Item {item_id}"

    async with app.test_request_context("/"):
        routes = pytilpack.quart.misc.get_routes(app)

        assert len(routes[0].arg_names) >= len(routes[-1].arg_names)

        route_dict = {r.endpoint: r for r in routes}

        index_route = route_dict["index"]
        assert index_route.url_parts == ["/"]
        assert index_route.arg_names == []

        users_route = route_dict["users_list"]
        assert users_route.url_parts == ["/users"]
        assert users_route.arg_names == []

        user_detail_route = route_dict["user_detail"]
        assert user_detail_route.url_parts == ["/users/", ""]
        assert user_detail_route.arg_names == ["user_id"]

        user_post_route = route_dict["user_post"]
        assert user_post_route.url_parts == ["/users/", "/posts/", ""]
        assert user_post_route.arg_names == ["user_id", "post_id"]

        api_item_route = route_dict["api_item"]
        assert api_item_route.url_parts == ["/api/v1/items/", ""]
        assert api_item_route.arg_names == ["item_id"]
    # arid: enable


@pytest.mark.asyncio
async def test_get_routes_application_root() -> None:
    app = quart.Quart(__name__)
    app.config["APPLICATION_ROOT"] = "/myapp"

    @app.route("/test")
    async def test_endpoint():
        return "Test"

    async with app.test_request_context("/"):
        routes = pytilpack.quart.misc.get_routes(app)
        route_dict = {r.endpoint: r for r in routes}

        test_endpoint_route = route_dict["test_endpoint"]
        assert test_endpoint_route.url_parts == ["/myapp/test"]
        assert test_endpoint_route.arg_names == []


def test_set_max_concurrency_invalid_limit() -> None:
    with pytest.raises(ValueError):
        pytilpack.quart.set_max_concurrency(quart.Quart(__name__), 0)


@pytest.mark.asyncio
async def test_set_max_concurrency() -> None:
    app = quart.Quart(__name__)
    entered = [asyncio.Event(), asyncio.Event()]
    release = asyncio.Event()

    @app.route("/hold/<int:index>")
    async def hold(index: int) -> str:
        entered[index].set()
        await release.wait()
        return "OK"

    @app.route("/ready")
    async def ready() -> str:
        return "OK"

    pytilpack.quart.set_max_concurrency(app, 2, timeout=0.5)
    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        requests = [tasks.create_task(app.test_client().get(f"/hold/{i}")) for i in range(2)]
        try:
            for event in entered:
                await event.wait()
            assert (await app.test_client().get("/ready")).status_code == 503
        finally:
            release.set()
    assert [request.result().status_code for request in requests] == [200, 200]
    async with asyncio.timeout(5):
        assert (await app.test_client().get("/ready")).status_code == 200


@pytest.mark.asyncio
async def test_set_max_concurrency_no_timeout() -> None:
    app = quart.Quart(__name__)
    first_entered = asyncio.Event()
    second_started = asyncio.Event()
    second_entered = asyncio.Event()
    release = asyncio.Event()

    @app.before_request
    async def observe_request() -> None:
        if quart.request.path == "/second":
            second_started.set()

    @app.route("/first")
    async def first() -> str:
        first_entered.set()
        await release.wait()
        return "OK"

    @app.route("/second")
    async def second() -> str:
        second_entered.set()
        return "OK"

    pytilpack.quart.set_max_concurrency(app, 1, timeout=None)
    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        first_request = tasks.create_task(app.test_client().get("/first"))
        try:
            await first_entered.wait()
            second_request = tasks.create_task(app.test_client().get("/second"))
            await second_started.wait()
            assert not second_entered.is_set()
            assert not second_request.done()
        finally:
            release.set()
    assert first_request.result().status_code == 200
    assert second_request.result().status_code == 200
    assert second_entered.is_set()


@pytest.mark.asyncio
async def test_exhaust_concurrency() -> None:
    app = quart.Quart(__name__)

    @app.route("/test")
    async def test_endpoint():
        return "OK"

    pytilpack.quart.set_max_concurrency(app, 2, timeout=1.0)

    client = app.test_client()
    assert (await client.get("/test")).status_code == 200

    async with pytilpack.quart.exhaust_concurrency(app):
        assert (await client.get("/test")).status_code == 503

    for _ in range(3):
        assert (await client.get("/test")).status_code == 200


@pytest.mark.asyncio
async def test_set_max_concurrency_duplicate() -> None:
    app = quart.Quart(__name__)
    pytilpack.quart.set_max_concurrency(app, 2)
    with pytest.raises(RuntimeError, match="already configured"):
        pytilpack.quart.set_max_concurrency(app, 1)


@pytest.mark.asyncio
async def test_set_max_concurrency_cancel_releases_semaphore(monkeypatch: pytest.MonkeyPatch) -> None:
    app = quart.Quart(__name__)
    pytilpack.quart.set_max_concurrency(app, 1, timeout=None)
    state: pytilpack.quart.misc.ConcurrencyState = app.extensions["pytilpack_concurrency"]

    class CancelOnToken:
        def __setattr__(self, name: str, value: object) -> None:
            del value
            assert name == "quart__concurrency_token"
            assert state.semaphore.locked()
            raise asyncio.CancelledError

    async with app.test_request_context("/") as request_context:
        with monkeypatch.context() as patch:
            patch.setattr(quart, "g", CancelOnToken())
            with pytest.raises(asyncio.CancelledError):
                await app.preprocess_request(request_context)
        assert not state.semaphore.locked()


@pytest.mark.asyncio
async def test_prefer_markdown() -> None:
    app = quart.Quart(__name__)

    async with app.test_request_context(
        "/",
        headers={"Accept": "text/markdown;q=0.9, text/html;q=0.8, */*;q=0.7"},
    ):
        assert pytilpack.quart.prefer_markdown() is True

    async with app.test_request_context(
        "/",
        headers={"Accept": "text/html;q=0.9, */*;q=0.8"},
    ):
        assert pytilpack.quart.prefer_markdown() is False

    async with app.test_request_context(
        "/",
        headers={"Accept": "text/html;q=0.8, */*;q=0.8"},
    ):
        assert pytilpack.quart.prefer_markdown() is False

    async with app.test_request_context(
        "/",
        headers={"Accept": "text/plain;q=0.7, */*;q=0.6"},
    ):
        assert pytilpack.quart.prefer_markdown() is True


@pytest.mark.asyncio
async def test_run_closes_socket_on_thread_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    sockets: list[socket.socket] = []

    class Listener(socket.socket):
        def bind(self, address) -> None:
            super().bind(address)
            sockets.append(self)

    def fail_start(self) -> None:
        raise RuntimeError("thread unavailable")

    monkeypatch.setattr(socket, "socket", Listener)
    monkeypatch.setattr(pytilpack.quart.misc.threading.Thread, "start", fail_start)
    with pytest.raises(RuntimeError, match="thread unavailable"):
        async with pytilpack.quart.run(quart.Quart(__name__), host="127.0.0.1", port=0):
            pytest.fail("起動失敗を見落とした")
    assert [sock.fileno() for sock in sockets] == [-1]


@pytest.mark.parametrize("fail", [False, True])
@pytest.mark.asyncio
async def test_request_ends_during_exhaust_concurrency(fail: bool) -> None:
    app = quart.Quart(__name__)
    pytilpack.quart.set_max_concurrency(app, 1, timeout=1)
    started = asyncio.Event()
    release = asyncio.Event()

    @app.route("/first")
    async def first():
        started.set()
        await release.wait()
        if fail:
            raise ValueError("first")
        return "ok"

    @app.route("/")
    async def index():
        return "ok"

    client = app.test_client()
    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        request = group.create_task(client.get("/first"))
        await started.wait()
        async with pytilpack.quart.exhaust_concurrency(app):
            release.set()
            assert (await request).status_code == (500 if fail else 200)
            assert (await client.get("/")).status_code == 503
        assert (await client.get("/")).status_code == 200


@pytest.mark.parametrize("first_exit", [0, 1])
@pytest.mark.asyncio
async def test_overlapping_exhaust_concurrency(first_exit: int) -> None:
    app = quart.Quart(__name__)
    pytilpack.quart.set_max_concurrency(app, 1, timeout=1)
    entered = [asyncio.Event(), asyncio.Event()]
    release = [asyncio.Event(), asyncio.Event()]

    @app.route("/")
    async def index():
        return "ok"

    async def exhaust(i: int) -> None:
        async with pytilpack.quart.exhaust_concurrency(app):
            entered[i].set()
            await release[i].wait()

    client = app.test_client()
    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        tasks = []
        for i in range(2):
            tasks.append(group.create_task(exhaust(i)))
            await entered[i].wait()
        assert (await client.get("/")).status_code == 503
        release[first_exit].set()
        await tasks[first_exit]
        assert (await client.get("/")).status_code == 503
        release[1 - first_exit].set()
    assert (await client.get("/")).status_code == 200
