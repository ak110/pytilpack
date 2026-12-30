import asyncio
import concurrent.futures
import functools
import typing

import pytest
import pytest_asyncio
import quart
import quart.typing
import quart_auth
import werkzeug.exceptions

import pytilpack.quart
import pytilpack.quart_auth


class User(pytilpack.quart_auth.UserMixin):
    def __init__(self, name: str, is_admin: bool = False) -> None:
        self.name = name
        self.is_admin = is_admin


def _add_admin_routes(app: quart.Quart) -> None:

    @app.route("/admin")
    @pytilpack.quart_auth.admin_only
    async def admin():
        return "admin page"

    @app.route("/admin-sync")
    @pytilpack.quart_auth.admin_only
    def admin_sync():
        return "admin sync page"

    def decorate(func: typing.Callable[[], str]) -> typing.Callable[[], str]:
        @functools.wraps(func)
        def wrapper() -> str:
            return func() + "!"

        return wrapper

    @app.get("/admin-wrapped")
    @decorate
    @pytilpack.quart_auth.admin_only
    def admin_wrapped() -> str:
        return "admin"

    @app.route("/login_admin")
    async def login_admin():
        pytilpack.quart_auth.login_user("admin1")
        return "admin logged in"


@pytest.fixture(name="app", scope="module")
def _app() -> quart.Quart:
    app = quart.Quart(__name__)
    app.secret_key = "secret"

    auth_manager = pytilpack.quart_auth.QuartAuth[User]()
    app.config["QUART_AUTH_COOKIE_SECURE"] = False
    auth_manager.init_app(app)

    users = {"user1": User("test user"), "admin1": User("admin user", is_admin=True)}

    @auth_manager.user_loader
    def load_user(user_id: str) -> User | None:
        return users.get(user_id)

    assert auth_manager.user_loader_func is not None

    @app.route("/public")
    async def public():
        return "public page"

    @app.route("/login")
    async def login():
        pytilpack.quart_auth.login_user("user1", remember="session_only" not in quart.request.args)
        return "logged in"

    @app.route("/logout")
    async def logout():
        pytilpack.quart_auth.logout_user()
        return "logged out"

    @app.route("/private")
    @quart_auth.login_required
    async def private():
        return "private page"

    @app.route("/user")
    async def user():
        return await quart.render_template_string(
            "User: {{ current_user.name if current_user.is_authenticated else '<anonymous>' }}"
        )

    _add_admin_routes(app)

    @app.route("/login_no_cookie")
    async def login_no_cookie():
        pytilpack.quart_auth.login_user("user1", set_cookie=False)
        assert pytilpack.quart_auth.is_authenticated(), "直後はログイン済みにはなる"
        _ = await pytilpack.quart_auth.acurrent_user()
        return "logged in without cookie"

    # arid: disable
    @app.route("/auser")
    async def auser():
        user = await pytilpack.quart_auth.acurrent_user()
        if user.is_authenticated:
            assert isinstance(user, User)
            return f"async user: {user.name}"
        return "async user: anonymous"

    @app.route("/ais_admin")
    async def ais_admin_route():
        result = await pytilpack.quart_auth.ais_admin()
        return f"is_admin: {result}"

    # arid: enable
    return app


@pytest_asyncio.fixture(name="client", scope="function")
async def _client(
    app: quart.Quart,
) -> typing.AsyncGenerator[quart.typing.TestClientProtocol, None]:
    async with app.test_client() as client:
        yield client


@pytest.mark.asyncio
async def test_public_access(client: quart.typing.TestClientProtocol) -> None:
    response = await client.get("/public")
    assert response.status_code == 200
    assert await response.get_data(as_text=True) == "public page"


@pytest.mark.asyncio
async def test_private_access_unauthorized(
    client: quart.typing.TestClientProtocol,
) -> None:
    response = await client.get("/private")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_private_access_authorized(
    client: quart.typing.TestClientProtocol,
) -> None:
    async with client.session_transaction():
        response = await client.get("/login")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "logged in"

        response = await client.get("/private")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "private page"


@pytest.mark.asyncio
async def test_current_user_anonymous(client: quart.typing.TestClientProtocol) -> None:
    response = await client.get("/user")
    text = await response.get_data(as_text=True)
    assert text == "User: &lt;anonymous&gt;"


@pytest.mark.asyncio
async def test_current_user_authenticated(
    client: quart.typing.TestClientProtocol,
) -> None:
    async with client.session_transaction():
        response = await client.get("/login")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "logged in"

        response = await client.get("/user")
        text = await response.get_data(as_text=True)
        assert text == "User: test user"


@pytest.mark.asyncio
@pytest.mark.parametrize(("path", "remembered"), [("/login", True), ("/login?session_only", False)])
async def test_login_remember(client: quart.typing.TestClientProtocol, path: str, remembered: bool) -> None:
    response = await client.get(path)
    assert ("Max-Age=" in response.headers["Set-Cookie"]) == remembered


@pytest.mark.asyncio
async def test_logout(client: quart.typing.TestClientProtocol) -> None:
    async with client.session_transaction():
        response = await client.get("/login")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "logged in"

        response = await client.get("/logout")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "logged out"

        response = await client.get("/user")
        text = await response.get_data(as_text=True)
        assert text == "User: &lt;anonymous&gt;"


@pytest.mark.asyncio
async def test_logout_clears_user_in_same_request(app: quart.Quart) -> None:
    async with app.test_request_context("/"):
        pytilpack.quart_auth.login_user("admin1")
        assert (await pytilpack.quart_auth.acurrent_user()).is_authenticated
        assert await pytilpack.quart_auth.ais_admin()

        pytilpack.quart_auth.logout_user()
        assert isinstance(await pytilpack.quart_auth.acurrent_user(), pytilpack.quart_auth.AnonymousUser)
        assert not await pytilpack.quart_auth.ais_admin()


@pytest.mark.asyncio
async def test_logout_with_async_loader_allows_sync_current_user(app_async: quart.Quart) -> None:
    async with app_async.test_request_context("/"):
        pytilpack.quart_auth.login_user("user1")
        assert not pytilpack.quart_auth.is_authenticated()
        assert (await pytilpack.quart_auth.acurrent_user()).is_authenticated
        assert pytilpack.quart_auth.is_authenticated()
        pytilpack.quart_auth.logout_user()
        with pytest.warns(DeprecationWarning):
            assert not pytilpack.quart_auth.current_user().is_authenticated


@pytest.mark.asyncio
async def test_admin_only(client: quart.typing.TestClientProtocol) -> None:
    response = await client.get("/admin")
    assert response.status_code == 401

    response = await client.get("/admin-sync")
    assert response.status_code == 401

    async with client.session_transaction():
        response = await client.get("/login")
        assert response.status_code == 200

        response = await client.get("/admin")
        assert response.status_code == 403

        response = await client.get("/admin-sync")
        assert response.status_code == 403

    async with client.session_transaction():
        response = await client.get("/login_admin")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "admin logged in"

        response = await client.get("/admin")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "admin page"

        response = await client.get("/admin-sync")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "admin sync page"

    @pytilpack.quart_auth.admin_only
    async def test_async_function() -> str:
        """非同期テスト関数。"""
        return "test"

    @pytilpack.quart_auth.admin_only
    def test_sync_function() -> str:
        """同期テスト関数。"""
        return "test"

    assert test_async_function.__name__ == "test_async_function"
    assert test_async_function.__doc__ == "非同期テスト関数。"

    assert test_sync_function.__name__ == "test_sync_function"
    assert test_sync_function.__doc__ == "同期テスト関数。"


@pytest.mark.asyncio
async def test_login_user_set_cookie_false(
    client: quart.typing.TestClientProtocol,
) -> None:
    response = await client.get("/login_no_cookie")
    assert response.status_code == 200
    assert await response.get_data(as_text=True) == "logged in without cookie"
    assert "Set-Cookie" not in response.headers

    response = await client.get("/user")
    text = await response.get_data(as_text=True)
    assert text == "User: &lt;anonymous&gt;"

    response = await client.get("/private")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_acurrent_user(client: quart.typing.TestClientProtocol) -> None:
    response = await client.get("/auser")
    assert response.status_code == 200
    assert await response.get_data(as_text=True) == "async user: anonymous"

    async with client.session_transaction():
        response = await client.get("/login")
        assert response.status_code == 200

        response = await client.get("/auser")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "async user: test user"


@pytest.mark.asyncio
async def test_ais_admin(client: quart.typing.TestClientProtocol) -> None:
    response = await client.get("/ais_admin")
    assert await response.get_data(as_text=True) == "is_admin: False"

    async with client.session_transaction():
        await client.get("/login")
        response = await client.get("/ais_admin")
        assert await response.get_data(as_text=True) == "is_admin: False"

    async with client.session_transaction():
        await client.get("/login_admin")
        response = await client.get("/ais_admin")
        assert await response.get_data(as_text=True) == "is_admin: True"

    async with client.session_transaction():
        await client.get("/login_admin")
        response = await client.get("/admin")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "admin page"


@pytest.fixture(name="app_async", scope="module")
def _app_async() -> quart.Quart:
    app = quart.Quart(__name__)
    app.secret_key = "secret"

    auth_manager = pytilpack.quart_auth.QuartAuth[User]()
    app.config["QUART_AUTH_COOKIE_SECURE"] = False
    auth_manager.init_app(app)

    users = {"user1": User("async test user"), "admin1": User("async admin user", is_admin=True)}

    @auth_manager.user_loader
    async def load_user(user_id: str) -> User | None:
        await asyncio.sleep(0.01)
        return users.get(user_id)

    assert auth_manager.auser_loader_func is not None

    @app.before_request
    async def before_request() -> None:
        await pytilpack.quart_auth.ensure_user_loaded()

    @app.route("/public")
    async def public():
        return "public page"

    @app.route("/login")
    async def login():
        pytilpack.quart_auth.login_user("user1")
        return "logged in"

    @app.route("/user")
    async def user():
        return await quart.render_template_string(
            "User: {{ current_user.name if current_user.is_authenticated else '<anonymous>' }}"
        )

    @app.route("/private")
    @quart_auth.login_required
    async def private():
        return "private page"

    _add_admin_routes(app)

    @app.route("/login_no_cookie")
    async def login_no_cookie():
        pytilpack.quart_auth.login_user("user1", set_cookie=False)
        await pytilpack.quart_auth.ensure_user_loaded()
        return "logged in without cookie"

    # arid: disable
    @app.route("/auser")
    async def auser():
        user = await pytilpack.quart_auth.acurrent_user()
        if user.is_authenticated:
            assert isinstance(user, User)
            return f"async user: {user.name}"
        return "async user: anonymous"

    @app.route("/ais_admin")
    async def ais_admin_route():
        result = await pytilpack.quart_auth.ais_admin()
        return f"is_admin: {result}"

    # arid: enable
    return app


@pytest_asyncio.fixture(name="client_async", scope="function")
async def _client_async(
    app_async: quart.Quart,
) -> typing.AsyncGenerator[quart.typing.TestClientProtocol, None]:
    async with app_async.test_client() as client:
        yield client


@pytest.mark.asyncio
async def test_async_user_loader_anonymous(client_async: quart.typing.TestClientProtocol) -> None:
    response = await client_async.get("/user")
    text = await response.get_data(as_text=True)
    assert text == "User: &lt;anonymous&gt;"


@pytest.mark.asyncio
async def test_async_user_loader_authenticated(
    client_async: quart.typing.TestClientProtocol,
) -> None:
    async with client_async.session_transaction():
        response = await client_async.get("/login")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "logged in"

        response = await client_async.get("/user")
        text = await response.get_data(as_text=True)
        assert text == "User: async test user"


@pytest.mark.asyncio
async def test_async_user_loader_private_access(
    client_async: quart.typing.TestClientProtocol,
) -> None:
    async with client_async.session_transaction():
        response = await client_async.get("/login")
        assert response.status_code == 200

        response = await client_async.get("/private")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "private page"


@pytest.mark.asyncio
async def test_async_login_no_cookie_no_set_cookie(client_async: quart.typing.TestClientProtocol) -> None:
    response = await client_async.get("/login_no_cookie")
    assert response.status_code == 200
    assert await response.get_data(as_text=True) == "logged in without cookie"
    followup = await client_async.get("/auser")
    assert followup.status_code == 200
    assert await followup.get_data(as_text=True) == "async user: anonymous"
    assert "Set-Cookie" not in response.headers


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["/admin", "/admin-sync"])
async def test_async_user_loader_admin_only(client_async: quart.typing.TestClientProtocol, route: str) -> None:
    response = await client_async.get(route)
    assert response.status_code == 401

    async with client_async.session_transaction():
        await client_async.get("/login")
        response = await client_async.get(route)
        assert response.status_code == 403

    async with client_async.session_transaction():
        response = await client_async.get("/login_admin")
        assert response.status_code == 200

        response = await client_async.get(route)
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == ("admin page" if route == "/admin" else "admin sync page")


@pytest.mark.asyncio
async def test_async_acurrent_user(client_async: quart.typing.TestClientProtocol) -> None:
    response = await client_async.get("/auser")
    assert response.status_code == 200
    assert await response.get_data(as_text=True) == "async user: anonymous"

    async with client_async.session_transaction():
        await client_async.get("/login")
        response = await client_async.get("/auser")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "async user: async test user"


@pytest.mark.asyncio
async def test_async_ais_admin(client_async: quart.typing.TestClientProtocol) -> None:
    response = await client_async.get("/ais_admin")
    assert await response.get_data(as_text=True) == "is_admin: False"

    async with client_async.session_transaction():
        await client_async.get("/login_admin")
        response = await client_async.get("/ais_admin")
        assert await response.get_data(as_text=True) == "is_admin: True"


@pytest.mark.asyncio
async def test_template_context_fallback_without_before_request() -> None:
    app = quart.Quart(__name__)
    app.secret_key = "secret"

    auth_manager = pytilpack.quart_auth.QuartAuth[User]()
    auth_manager.init_app(app)

    @auth_manager.user_loader
    async def load_user(user_id: str) -> User | None:
        del user_id  # noqa
        return None

    @app.route("/test")
    async def test_page():
        if hasattr(quart.g, "quart_auth_current_user"):
            delattr(quart.g, "quart_auth_current_user")
        return await quart.render_template_string(
            "User: {{ current_user.name if current_user.is_authenticated else '<anonymous>' }}"
        )

    async with app.test_client() as client:
        response = await client.get("/test")
        assert response.status_code == 200
        text = await response.get_data(as_text=True)
        assert text == "User: &lt;anonymous&gt;"


@pytest.mark.asyncio
async def test_template_context_fallback_on_loader_error() -> None:
    app = quart.Quart(__name__)
    app.secret_key = "secret"
    auth_manager = pytilpack.quart_auth.QuartAuth[User](cookie_secure=False)
    auth_manager.init_app(app)
    calls: list[str] = []

    @auth_manager.user_loader
    async def load_user(user_id: str) -> User | None:
        calls.append(user_id)
        raise RuntimeError("user lookup failed")

    @app.get("/login")
    async def login() -> str:
        pytilpack.quart_auth.login_user("known-user")
        return "logged in"

    @app.get("/page")
    async def page() -> str:
        return await quart.render_template_string("{{ current_user.name if current_user.is_authenticated else 'anonymous' }}")

    async with app.test_client() as client:
        assert (await client.get("/login")).status_code == 200
        response = await client.get("/page")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "anonymous"
    assert calls == ["known-user"]


@pytest.mark.parametrize("route", ["/admin", "/admin-sync", "/admin-wrapped"])
@pytest.mark.parametrize("init_first", [True, False])
@pytest.mark.asyncio
async def test_admin_without_preload(route: str, init_first: bool) -> None:
    app = quart.Quart(__name__)
    app.secret_key = "secret"
    auth = pytilpack.quart_auth.QuartAuth[User](cookie_secure=False)
    if init_first:
        auth.init_app(app)
    _add_admin_routes(app)
    users = {"admin1": User("admin", is_admin=True)}

    @auth.user_loader
    async def load_user(user_id: str) -> User | None:
        return users.get(user_id)

    @app.before_request
    async def reset() -> None:
        if "reset" in quart.request.args:
            pytilpack.quart_auth.reset_user(User("replacement", is_admin=True))
            assert pytilpack.quart_auth.is_authenticated()
        elif "anonymous" in quart.request.args:
            pytilpack.quart_auth.reset_user(pytilpack.quart_auth.AnonymousUser())
            assert not pytilpack.quart_auth.is_authenticated()
        elif "login" in quart.request.args:
            pytilpack.quart_auth.login_user("admin1", set_cookie=False)

    if not init_first:
        auth.init_app(app)
    client = app.test_client()
    assert (await client.get(route + "?reset")).status_code == 200
    assert (await client.get(route + "?login")).status_code == 200
    assert (await client.get(route)).status_code == 401
    assert (await client.get("/login_admin")).status_code == 200
    assert (await client.get(route + "?anonymous")).status_code == 401
    assert (await client.get(route)).status_code == 200
    users["admin1"].is_admin = False
    assert (await client.get(route)).status_code == 403
    users.clear()
    assert (await client.get(route)).status_code == 401


def test_sync_admin_with_single_worker() -> None:
    app = quart.Quart(__name__)
    app.secret_key = "secret"
    auth = pytilpack.quart_auth.QuartAuth[User](app, cookie_secure=False)
    _add_admin_routes(app)

    @auth.user_loader
    async def load_user(user_id: str) -> User:
        async with asyncio.timeout(5):
            return await asyncio.to_thread(User, user_id, is_admin=True)

    async def request() -> None:
        asyncio.get_running_loop().set_default_executor(concurrent.futures.ThreadPoolExecutor(max_workers=1))
        client = app.test_client()
        assert (await client.get("/login_admin")).status_code == 200
        assert (await client.get("/admin-sync")).status_code == 200

    asyncio.run(request())


@pytest.mark.asyncio
async def test_sync_admin_calls(app: quart.Quart) -> None:
    @pytilpack.quart_auth.admin_only
    def admin() -> str:
        return "admin"

    async with app.test_request_context("/"):
        with pytest.raises(werkzeug.exceptions.Unauthorized):
            admin()
        pytilpack.quart_auth.login_user("user1")
        with pytest.raises(werkzeug.exceptions.Forbidden):
            admin()
        pytilpack.quart_auth.login_user("admin1")
        assert admin() == "admin"

    client = app.test_client()
    assert (await client.get("/admin-wrapped")).status_code == 401
    await client.get("/login")
    assert (await client.get("/admin-wrapped")).status_code == 403
    await client.get("/login_admin")
    assert await (await client.get("/admin-wrapped")).get_data(as_text=True) == "admin!"


@pytest.mark.asyncio
async def test_logout_during_user_load() -> None:
    app = quart.Quart(__name__)
    app.secret_key = "secret"
    auth = pytilpack.quart_auth.QuartAuth[User](app)
    started = asyncio.Event()
    resume = asyncio.Event()

    @auth.user_loader
    async def load_user(user_id: str) -> User:
        started.set()
        await resume.wait()
        return User(user_id, is_admin=True)

    async with app.test_request_context("/"), asyncio.timeout(5), asyncio.TaskGroup() as group:
        pytilpack.quart_auth.login_user("admin1")
        loading = group.create_task(pytilpack.quart_auth.acurrent_user())
        await started.wait()
        pytilpack.quart_auth.logout_user()
        resume.set()
    assert not loading.result().is_authenticated


@pytest.mark.asyncio
async def test_reset_user(app: quart.Quart) -> None:
    async with app.test_request_context("/"):
        pytilpack.quart_auth.reset_user(User("first"))
        replacement = User("second")
        pytilpack.quart_auth.reset_user(replacement)
        assert await pytilpack.quart_auth.acurrent_user() is replacement
        assert pytilpack.quart_auth.is_authenticated()
        pytilpack.quart_auth.login_user("admin1")
        pytilpack.quart_auth.reset_user(pytilpack.quart_auth.AnonymousUser())
        assert not pytilpack.quart_auth.is_authenticated()
