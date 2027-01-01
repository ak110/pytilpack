import asyncio
import collections
import contextlib
import dataclasses
import datetime as dt
import logging
import os
import pathlib
import re
import sys
import threading
import typing
import urllib.parse

import pytest
import quart
import quart_auth

import pytilpack.quart

playwright_api = pytest.importorskip("playwright.async_api")

if sys.platform == "win32":
    pytest.skip("実ブラウザの試験はLinuxのCIで実行する", allow_module_level=True)

pytestmark = pytest.mark.timeout(120)


@pytest.fixture(autouse=True, scope="module")
def _run_only_on_request(request: pytest.FixtureRequest) -> None:
    # pyfltr: allow-comment ファイル名だけの指定は、変更箇所の検証（pyfltr）が渡す指定と区別できない。
    named = any(f"{pathlib.Path(__file__).name}::" in arg for arg in request.config.args)
    if not named and os.environ.get("PYTILPACK_REQUIRE_BROWSER_TESTS") != "1":
        pytest.skip(
            "実ブラウザの試験はCIで実行する。手元では`<このファイル>::<試験名>`と指定するか、"
            "PYTILPACK_REQUIRE_BROWSER_TESTS=1を付けて実行する"
        )


_EXCLUDE = ["/_pytilpack_quart_dummy", "/health"]
# pyfltr: allow-comment Firefoxはページの表示後にfaviconを読み込む。Service Workerを通すと、試験が応答を止める通信に混ざる。
_EXCLUDE_WITH_FAVICON = [*_EXCLUDE, "/favicon.ico"]


@dataclasses.dataclass
class _Exchange:
    method: str
    path: str
    query: bytes
    request_headers: list[tuple[bytes, bytes]]
    request_body: bytearray = dataclasses.field(default_factory=bytearray)
    status: int = 0
    response_headers: list[tuple[bytes, bytes]] = dataclasses.field(default_factory=list)
    response_body: bytearray = dataclasses.field(default_factory=bytearray)
    stalled: bool = False
    disconnected: bool = False

    def raw(self) -> bytes:
        parts = [self.method.encode(), self.path.encode(), self.query, bytes(self.request_body), bytes(self.response_body)]
        for name, value in self.request_headers + self.response_headers:
            parts += [name, value]
        return b"\n".join(parts)


class _Recorder:
    def __init__(self, prefix: str = "") -> None:
        self.target: typing.Any = None
        self.prefix = prefix
        self.exchanges: list[_Exchange] = []
        self.fault: str | None = None
        self.resume = False
        self.config_stalls: list[str] = []
        self.next_post_hooks: list[typing.Callable[[], None]] = []

    async def _stall(self, exchange: _Exchange, receive: typing.Any) -> list[dict[str, typing.Any]] | None:
        messages = [await receive()]
        while messages[-1].get("more_body", False):
            messages.append(await receive())
        exchange.stalled = True
        disconnect = asyncio.create_task(receive())
        while not self.resume and not disconnect.done():
            await asyncio.sleep(0.02)
        if disconnect.done():
            return None
        disconnect.cancel()
        return messages

    async def __call__(self, scope: typing.Any, receive: typing.Any, send: typing.Any) -> None:
        if scope["type"] != "http":
            await self.target(scope, receive, send)
            return
        path: str = scope["path"]
        headers: list[tuple[bytes, bytes]] = list(scope["headers"])
        if self.prefix and path.startswith(self.prefix + "/"):
            headers.append((b"x-forwarded-prefix", self.prefix.encode()))
            scope = dict(scope, headers=headers)
        exchange = _Exchange(scope["method"], path, scope["query_string"], headers)
        self.exchanges.append(exchange)
        if exchange.method == "POST" and path.endswith("/__transport"):
            while self.next_post_hooks:
                self.next_post_hooks.pop(0)()

        async def recording_receive():
            message = await receive()
            if message["type"] == "http.disconnect":
                exchange.disconnected = True
            exchange.request_body += message.get("body", b"")
            return message

        replay: list[dict[str, typing.Any]] = []
        stall_config = path.endswith("/__transport/config") and bool(self.config_stalls)
        if stall_config and self.config_stalls.pop(0) == "body":
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{", "more_body": True})
        if stall_config or self.fault == "stall-all" or (self.fault == "stall" and path.endswith("/__transport")):
            messages = await self._stall(exchange, recording_receive)
            if messages is None:
                return
            replay = messages

        async def replaying_receive():
            return replay.pop(0) if replay else await recording_receive()

        fault = self.fault if path.endswith("/__transport") else None
        if fault in ("404", "503"):
            await recording_receive()
            await send({"type": "http.response.start", "status": int(fault), "headers": []})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return

        async def recording_send(message: dict[str, typing.Any]) -> None:
            if message["type"] == "http.response.start":
                exchange.status = message["status"]
                exchange.response_headers = list(message.get("headers", []))
            elif message["type"] == "http.response.body":
                if fault == "truncate" and not message.get("more_body", False):
                    message = {"type": "http.response.body", "body": b"", "more_body": False}
                exchange.response_body += bytes(message.get("body", b""))
            await send(message)

        await self.target(scope, replaying_receive, recording_send)

    def dump(self) -> bytes:
        return b"\n".join(exchange.raw() for exchange in self.exchanges)

    def transport_posts(self) -> list[_Exchange]:
        return [e for e in self.exchanges if e.method == "POST" and e.path.endswith("/__transport")]

    def assert_hidden(self, *markers: str) -> None:
        dump = self.dump()
        for marker in markers:
            assert marker.encode() not in dump, f"外側の記録に目印が現れた: {marker}"


@dataclasses.dataclass
class _Site:
    app: quart.Quart
    transport: pytilpack.quart.EncryptedTransport
    recorder: _Recorder
    raw_app: typing.Any
    calls: collections.Counter
    received: dict[str, typing.Any]
    sse_continue: threading.Event
    base_url: str = ""

    def use_middleware(self, enabled: bool) -> None:
        self.recorder.target = self.transport if enabled else self.raw_app

    def update_version_on_next_post(self, version: str) -> None:
        # pyfltr: allow-comment ブラウザは画面遷移の後にService Workerの更新を自動で確かめる。
        # pyfltr: allow-comment 先にバージョンを変えると、試験が送る前にWorkerが入れ替わることがある。
        def update() -> None:
            self.transport.protocol_version = version

        self.recorder.next_post_hooks.append(update)


_SHARED_WORKER = """
onconnect = async (event) => {
  const port = event.ports[0];
  const response = await fetch("api/json", {
    method: "POST",
    headers: {"content-type": "application/json", "x-marker": "MARK-SW-HEADER"},
    body: JSON.stringify({value: "MARK-SW-FETCH"}),
  });
  const json = await response.json();
  const source = new EventSource("events?tag=MARK-SW-ES");
  source.onmessage = (message) => {
    source.close();
    port.postMessage({json, event: message.data});
  };
};
"""

_PUSH_SCRIPT = """
async function notifyClients(message) {
  const clients = await self.clients.matchAll({includeUncontrolled: true});
  for (const client of clients) client.postMessage(message);
}
self.addEventListener("push", (event) => {
  const text = event.data ? event.data.text() : "";
  event.waitUntil((async () => {
    let shown = "ok";
    try {
      await self.registration.showNotification("app notification", {body: text, tag: "app"});
    } catch (error) {
      shown = error.name + ": " + error.message;
    }
    await notifyClients({kind: "push", text, shown});
  })());
});
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil((async () => {
    await notifyClients({kind: "notificationclick", tag: event.notification.tag});
    await self.clients.openWindow("opened-from-notification").catch(() => null);
  })());
});
self.addEventListener("message", (event) => {
  if (!event.data || event.data.type !== "test-dispatch-notificationclick") return;
  const click = new ExtendableEvent("notificationclick");
  Object.defineProperty(click, "notification", {value: {tag: event.data.tag, close() {}}});
  self.dispatchEvent(click);
});
"""

_TRANSPORT_FETCH_SCRIPT = """
const transportUrl = (path) => new URL(path, self.registration.scope);
const transportActions = {
  async json() {
    const response = await self.pytilpackTransport.fetch(transportUrl("api/json"), {
      method: "POST",
      headers: {"content-type": "application/json", "x-marker": ["MARK", "SWT", "HEADER"].join("-")},
      body: JSON.stringify({value: ["MARK", "SWT", "BODY"].join("-")}),
    });
    const json = await response.json();
    const health = await (await self.pytilpackTransport.fetch(transportUrl("health"))).text();
    return {json, health};
  },
  async count() {
    return (await self.pytilpackTransport.fetch(transportUrl("api/count"), {method: "POST"})).json();
  },
  async redirect() {
    const response = await self.pytilpackTransport.fetch(transportUrl("form"), {
      method: "POST",
      body: new URLSearchParams({x: ["MARK", "SWT", "FORM"].join("-"), y: "y"}),
    });
    return {status: response.status, text: await response.text()};
  },
  async cleanup() {
    const listeners = new Map();
    const requests = new Set();
    const getSignal = Object.getOwnPropertyDescriptor(Request.prototype, "signal").get;
    Object.defineProperty(Request.prototype, "signal", {configurable: true, get() {
      const signal = getSignal.call(this);
      if (!listeners.has(signal)) {
        const active = new Set();
        listeners.set(signal, active);
        const {addEventListener, removeEventListener} = signal;
        signal.addEventListener = function (type, listener, options) {
          active.add(listener);
          addEventListener.call(this, type, listener, options);
        };
        signal.removeEventListener = function (type, listener) {
          active.delete(listener);
          removeEventListener.call(this, type, listener);
        };
      }
      return signal;
    }});
    const add = Set.prototype.add;
    Set.prototype.add = function (value) {
      if (value && value.abort instanceof AbortController) add.call(requests, this);
      return add.call(this, value);
    };
    const count = await transportActions.count();
    const remaining = () => [...listeners.values()].map((active) => active.size);
    const deadline = Date.now() + 5000;
    while (remaining().some(Boolean) && Date.now() < deadline) await new Promise((resolve) => setTimeout(resolve, 10));
    const completed = remaining();
    const controller = new AbortController();
    const generateKey = SubtleCrypto.prototype.generateKey;
    SubtleCrypto.prototype.generateKey = function (...args) {
      controller.abort();
      return generateKey.apply(this, args);
    };
    let error = null;
    try {
      await self.pytilpackTransport.fetch(transportUrl("api/count"), {method: "POST", signal: controller.signal});
    } catch (e) {
      error = e.name;
    }
    Object.assign(SubtleCrypto.prototype, {generateKey});
    Set.prototype.add = add;
    return {count, completed, error, inflight: [...requests].map((entries) => entries.size)};
  },
  async abort() {
    const controller = new AbortController();
    const started = Date.now();
    setTimeout(() => controller.abort(), 1000);
    try {
      await self.pytilpackTransport.fetch(transportUrl("slow-page"), {signal: controller.signal});
      return {error: null};
    } catch (error) {
      return {error: error.name, elapsed: Date.now() - started};
    }
  },
  async abortBody() {
    const controller = new AbortController();
    const response = await self.pytilpackTransport.fetch(transportUrl("events?tag=MARK-SWT-SSE"), {signal: controller.signal});
    const reader = response.body.getReader();
    const first = await reader.read();
    controller.abort();
    let error = null;
    try {
      await reader.read();
    } catch (e) {
      error = e.name;
    }
    return {chunk: new TextDecoder().decode(first.value), error};
  },
};
self.addEventListener("message", (event) => {
  if (!event.data || event.data.type !== "test-transport-fetch" || !event.ports[0]) return;
  const port = event.ports[0];
  event.waitUntil((async () => {
    try {
      port.postMessage(await transportActions[event.data.action]());
    } catch (error) {
      port.postMessage({error: String(error)});
    }
  })());
});
"""

_LEGACY_PUSH_WORKER = """
self.addEventListener("install", (event) => event.waitUntil(self.skipWaiting()));
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("push", () => {});
self.addEventListener("fetch", (event) => {
  if (event.request.mode !== "navigate") event.respondWith(fetch(event.request));
});
"""

# pyfltr: allow-comment Chromiumは、古いService Workerを止める途中に要求が届くと切り替えをやめる。その重なりを起こす。
_OVERLAP_SCRIPT = """
navigator.serviceWorker.getRegistration().then((registration) => {
  registration.addEventListener("updatefound", () => {
    registration.installing.addEventListener("statechange", async () => {
      for (let i = 0; i < 20; i++) await fetch("/overlap").catch(() => {});
    }, {once: true});
  });
});
"""


_RELAY_WORKER = """
self.addEventListener("install", (event) => event.waitUntil(self.skipWaiting()));
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  const { request } = event;
  const relays = { "": () => fetch(request), "?url": () => fetch(request.url), "?init": () => fetch(request, { cache: "no-store" }) };
  event.respondWith(relays[self.location.search]());
});
"""


_RELAYS = ["", "?url", "?init"]


_FORWARD_HANDLER_SCRIPT = """
self.pytilpackTransport.setFetchHandler((event) => {
  const {request} = event;
  if (request.method === "POST") return new Response("<p id='updated'>handler</p>", {headers: {"content-type": "text/html"}});
  return self.pytilpackTransport.fetch(request, {cache: "no-store"});
});
"""


_FORWARD_NAVIGATION_SCRIPT = """
self.pytilpackTransport.setFetchHandler((event) => {
  if (event.request.mode === "navigate") return self.pytilpackTransport.fetch(event.request);
});
"""


_RELEASE_EDGE_SCRIPT = """
self.pytilpackTransport.setFetchHandler((event) => {
  const url = new URL(event.request.url);
  if (url.pathname === "/forward") return self.pytilpackTransport.fetch(event.request);
  if (url.pathname === "/handler-error") throw new Error("handler boom");
});
self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "test-ping" && event.ports[0]) {
    event.ports[0].postMessage("pong");
  }
});
"""


def _guide_fetch_handler() -> str:
    guide = (pathlib.Path(__file__).parents[2] / "docs/guide/encrypted-transport.md").read_text(encoding="utf-8")
    snippet = re.search(r"```javascript\n(self\.pytilpackTransport\.setFetchHandler\(.*?)```", guide, re.DOTALL)
    assert snippet is not None
    return snippet.group(1)


def _make_site(
    prefix: str = "",
    service_worker_script: str | None = None,
    exclude_paths: list[str] | None = None,
    allow_cross_site_paths: list[str] | None = None,
) -> _Site:
    app = quart.Quart(__name__)
    app.secret_key = "browser-test-secret-key-0123456789"
    app.config["QUART_AUTH_COOKIE_SECURE"] = False
    quart_auth.QuartAuth(app)
    calls: collections.Counter = collections.Counter()
    received: dict[str, typing.Any] = {}
    sse_continue = threading.Event()

    @app.route("/")
    async def index():
        calls["index"] += 1
        return "<html><body><h1 id='title'>MARK-INDEX-BODY</h1></body></html>"

    @app.route("/slow-page")
    async def slow_page():
        calls["slow_page"] += 1
        await asyncio.sleep(6)
        return "<p id='slow'>MARK-SLOW-PAGE</p>"

    @app.route("/health")
    async def health():
        calls["health"] += 1
        return "MARK-HEALTH-PLAIN"

    @app.route("/form", methods=["GET", "POST"])
    async def form():
        if quart.request.method == "GET":
            return "<form method='post'><input id='x' name='x'><input id='y' name='y'><button id='submit'>send</button></form>"
        calls["form_post"] += 1
        data = await quart.request.form
        received["form"] = dict(data)
        return quart.redirect(quart.url_for("result", v=data["x"]), 303)

    @app.route("/result")
    async def result():
        return f"<p id='result'>{quart.request.args['v']}</p>"

    @app.route("/search")
    async def search():
        received["search"] = (quart.request.path, quart.request.args.get("q"))
        received["search_headers"] = {k.lower(): v for k, v in quart.request.headers.items()}
        return f"<p id='search'>{quart.request.args.get('q')}</p>"

    @app.route("/api/json", methods=["POST"])
    async def api_json():
        calls["api_json"] += 1
        data = await quart.request.get_json()
        received["json"] = (data, quart.request.headers.get("X-Marker"))
        return {"echo": data["value"] + "-ECHO", "header": quart.request.headers.get("X-Marker")}

    @app.route("/api/count", methods=["POST"])
    async def api_count():
        calls["api_count"] += 1
        return {"count": calls["api_count"]}

    @app.route("/upload", methods=["GET", "POST"])
    async def upload():
        if quart.request.method == "GET":
            return (
                "<form method='post' enctype='multipart/form-data'><input type='file' id='file' name='file'>"
                "<button id='submit'>upload</button></form>"
            )
        files = await quart.request.files
        content = files["file"].read()
        received["upload"] = (files["file"].filename, content)
        return f"<p id='uploaded'>{len(content)}:{content.decode()[::-1]}</p>"

    @app.route("/login", methods=["POST"])
    async def login():
        quart_auth.login_user(quart_auth.AuthUser("user-1"))
        response = await quart.make_response(quart.redirect(quart.url_for("whoami"), 303))
        response.headers.add("Set-Cookie", "nopath=1")
        return response

    @app.route("/whoami")
    async def whoami():
        user = quart_auth.current_user
        received["whoami"] = (await user.is_authenticated, quart.request.cookies.get("nopath"))
        return f"<p id='user'>{user.auth_id}</p>"

    @app.route("/account/login")
    async def account_login():
        response = await quart.make_response("ok")
        response.headers.add("Set-Cookie", "acct=1")
        return response

    @app.route("/other")
    async def other():
        received["other_cookie"] = quart.request.cookies.get("acct")
        return "ok"

    @app.route("/events")
    async def events():
        tag = quart.request.args.get("tag", "")

        async def generate():
            yield f"data: {tag}-1\n\n".encode()
            if tag == "MARK-SSE":
                while not sse_continue.is_set():
                    await asyncio.sleep(0.05)
                yield f"data: {tag}-2\n\n".encode()

        response = typing.cast(quart.Response, await quart.make_response(generate(), {"Content-Type": "text/event-stream"}))
        response.timeout = None
        return response

    @app.route("/shared-worker.js")
    async def shared_worker():
        return quart.Response(_SHARED_WORKER, content_type="text/javascript")

    @app.route("/legacy-push-worker.js")
    async def legacy_push_worker():
        return quart.Response(_LEGACY_PUSH_WORKER, content_type="text/javascript")

    @app.route("/relay-worker.js")
    async def relay_worker():
        return quart.Response(_RELAY_WORKER, content_type="text/javascript")

    raw_app = app.asgi_app
    transport = pytilpack.quart.EncryptedTransport(
        app,
        exclude_paths=_EXCLUDE if exclude_paths is None else exclude_paths,
        service_worker_script=service_worker_script,
        allow_cross_site_paths=allow_cross_site_paths or [],
    )
    app.asgi_app = transport  # type: ignore[method-assign]
    if prefix:
        app.asgi_app = pytilpack.quart.ProxyFix(app, static_prefix=prefix)  # type: ignore[method-assign]
    recorder = _Recorder(prefix)
    site = _Site(app, transport, recorder, raw_app, calls, received, sse_continue)
    recorder.target = app.asgi_app
    app.asgi_app = recorder  # type: ignore[method-assign]
    return site


@contextlib.asynccontextmanager
async def _serve(site: _Site, prefix: str = ""):
    async with pytilpack.quart.run(site.app, host="localhost", port=0) as port:
        site.base_url = f"http://localhost:{port}{prefix}"
        yield site


@contextlib.asynccontextmanager
async def _launch_browser(engine: str, channel: str | None = None):
    async with playwright_api.async_playwright() as playwright:
        browser_type = getattr(playwright, engine)
        # pyfltr: allow-comment Firefoxは、ホストのネットワーク構成が変わると、5秒間通信のない接続を閉じる。
        # pyfltr: allow-comment 試験が応答を待たせている接続を閉じないよう、構成の変化を通信へ反映させない。
        prefs = {"network.notify.changed": False} if engine == "firefox" else None
        async with await browser_type.launch(channel=channel, firefox_user_prefs=prefs) as browser:
            yield browser


@contextlib.asynccontextmanager
async def _browser(channel: str | None = None, engine: str = "chromium", **context_options):
    async with _launch_browser(engine, channel) as browser:
        yield await browser.new_context(**context_options)


async def _open_established(context, site: _Site, path: str = "/"):
    page = await context.new_page()
    await page.goto(site.base_url + path)
    await page.wait_for_function("navigator.serviceWorker && navigator.serviceWorker.controller !== null")
    await page.wait_for_selector("#title")
    return page


@pytest.mark.asyncio
async def test_operations_are_encrypted() -> None:
    site = _make_site()
    async with _serve(site), _browser() as context:
        page = await _open_established(context, site)
        assert site.calls["index"] == 1
        assert await page.text_content("#title") == "MARK-INDEX-BODY"

        await page.goto(site.base_url + "/form")
        await page.fill("#x", "MARK-FORM-X")
        await page.fill("#y", "MARK-FORM-Y")
        await page.click("#submit")
        await page.wait_for_selector("#result")
        assert await page.text_content("#result") == "MARK-FORM-X"
        assert page.url == site.base_url + "/result?v=MARK-FORM-X"
        assert site.received["form"] == {"x": "MARK-FORM-X", "y": "MARK-FORM-Y"}
        assert site.calls["form_post"] == 1

        await page.goto(site.base_url + "/search?q=MARK-QUERY")
        assert await page.text_content("#search") == "MARK-QUERY"
        assert site.received["search"] == ("/search", "MARK-QUERY")

        result = await page.evaluate(
            """fetch("/api/json", {method: "POST", headers: {"content-type": "application/json", "x-marker": "MARK-HEADER"},
                body: JSON.stringify({value: "MARK-JSON"})}).then((r) => r.json())"""
        )
        assert result == {"echo": "MARK-JSON-ECHO", "header": "MARK-HEADER"}
        assert site.received["json"] == ({"value": "MARK-JSON"}, "MARK-HEADER")

        await page.goto(site.base_url + "/upload")
        await page.set_input_files(
            "#file", {"name": "MARK-FILENAME.txt", "mimeType": "text/plain", "buffer": b"MARK-FILE-CONTENT"}
        )
        await page.click("#submit")
        await page.wait_for_selector("#uploaded")
        assert await page.text_content("#uploaded") == "17:TNETNOC-ELIF-KRAM"
        assert site.received["upload"] == ("MARK-FILENAME.txt", b"MARK-FILE-CONTENT")

        await page.evaluate(
            """window.sse = []; window.source = new EventSource("/events?tag=MARK-SSE");
            window.source.onmessage = (m) => window.sse.push(m.data); null;"""
        )
        await page.wait_for_function("window.sse.length === 1")
        site.sse_continue.set()
        await page.wait_for_function("window.sse.length === 2")
        assert await page.evaluate("window.sse") == ["MARK-SSE-1", "MARK-SSE-2"]
        await page.evaluate("window.source.close()")

        site.recorder.assert_hidden(
            "MARK-INDEX-BODY",
            "MARK-FORM-X",
            "MARK-FORM-Y",
            "MARK-QUERY",
            "MARK-HEADER",
            "MARK-JSON",
            "MARK-FILENAME",
            "MARK-FILE-CONTENT",
            "TNETNOC-ELIF-KRAM",
            "MARK-SSE",
            "/form",
            "/search",
            "/api/json",
            "/upload",
            "/events",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["", "/app"])
async def test_cookie_login(prefix: str) -> None:
    site = _make_site(prefix=prefix)
    async with _serve(site, prefix), _browser() as context:
        page = await _open_established(context, site, "/")
        await page.evaluate(
            """document.body.innerHTML = '<form method="post" action="login"><button id="login">login</button></form>'"""
        )
        await page.click("#login")
        await page.wait_for_selector("#user")
        assert await page.text_content("#user") == "user-1"
        assert page.url == site.base_url + "/whoami"
        assert site.received["whoami"] == (True, "1")
        cookies = {cookie["name"]: cookie for cookie in await context.cookies()}
        assert cookies["QUART_AUTH"]["path"] == (prefix or "/")
        assert cookies["nopath"]["path"] == (prefix or "/")
        site.recorder.assert_hidden("user-1", "/whoami", "/login")


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["", "/app"])
async def test_excluded_path_bypasses_service_worker(prefix: str) -> None:
    site = _make_site(prefix=prefix)
    async with _serve(site, prefix), _browser() as context:
        page = await _open_established(context, site, "/")
        posts_before = len(site.recorder.transport_posts())
        assert await page.evaluate("fetch('health').then((r) => r.text())") == "MARK-HEALTH-PLAIN"
        await page.goto(site.base_url + "/health")
        assert "MARK-HEALTH-PLAIN" in await page.content()
        assert site.calls["health"] == 2
        assert len(site.recorder.transport_posts()) == posts_before
        plain = [e for e in site.recorder.exchanges if e.method == "GET" and e.path == prefix + "/health"]
        assert len(plain) == 2
        assert all(b"MARK-HEALTH-PLAIN" in bytes(e.response_body) for e in plain)

        page = await _open_established(context, site, "/")
        assert await page.evaluate("fetch('api/count', {method: 'POST'}).then((r) => r.json()).then((j) => j.count)") == 1
        assert len(site.recorder.transport_posts()) > posts_before
        assert not any(e.path == prefix + "/api/count" for e in site.recorder.exchanges)


def _add_referer_routes(site: _Site) -> None:
    app = site.app

    @app.route("/ref/<name>")
    async def ref_page(name: str):
        return (
            f"<html><body><h1 id='title'>{name}</h1><img src='image'><img src='/outside.png'>"
            "<a id='go' href='target'>go</a></body></html>"
        )

    @app.route("/ref/image")
    async def ref_image():
        site.received.setdefault("referer", {})["image"] = quart.request.headers.get("Referer")
        return "image"

    @app.route("/ref/api")
    async def ref_api():
        site.received.setdefault("referer", {})["fetch"] = quart.request.headers.get("Referer")
        return "api"

    @app.route("/ref/target")
    async def ref_target():
        site.received.setdefault("referer", {})["navigate"] = quart.request.headers.get("Referer")
        return "<p id='target'>target</p>"


async def _visit_referer_page(page, site: _Site) -> dict[str, str | None]:
    site.received.pop("referer", None)
    await page.goto(site.base_url + "/ref/MARKREFPATH?q=MARKREFQUERY")
    await page.wait_for_selector("#title")
    await page.wait_for_function("document.images.length === 2 && Array.from(document.images).every(img => img.complete)")
    await page.evaluate("fetch('api').then((r) => r.text())")
    await page.click("#go")
    await page.wait_for_selector("#target")
    return dict(site.received["referer"])


@pytest.mark.asyncio
@pytest.mark.parametrize("script", [None, _guide_fetch_handler(), _FORWARD_HANDLER_SCRIPT], ids=["none", "guide", "forward"])
async def test_referer_hidden_outside_scope_and_preserved_inside(script: str | None) -> None:
    site = _make_site(prefix="/app", service_worker_script=script)
    _add_referer_routes(site)
    async with _serve(site, "/app"):
        async with _browser(channel="chromium") as context:
            page = await _open_established(context, site)
            encrypted = await _visit_referer_page(page, site)
            async with asyncio.timeout(10):
                while not {"/favicon.ico", "/outside.png"} <= {e.path for e in site.recorder.exchanges}:
                    await asyncio.sleep(0.05)
            site.recorder.assert_hidden("MARKREFPATH", "MARKREFQUERY")

        recorder = site.app.asgi_app
        site.app.asgi_app = site.raw_app  # type: ignore[method-assign]
        site.recorder.target = pytilpack.quart.ProxyFix(site.app)
        site.app.asgi_app = recorder  # type: ignore[method-assign]
        async with _browser(channel="chromium") as context:
            page = await context.new_page()
            plain = await _visit_referer_page(page, site)

    expected_page = site.base_url + "/ref/MARKREFPATH?q=MARKREFQUERY"
    assert plain == {"image": expected_page, "fetch": expected_page, "navigate": expected_page}
    assert encrypted == plain


@pytest.mark.asyncio
async def test_narrow_cookie_path(caplog: pytest.LogCaptureFixture) -> None:
    site = _make_site()
    async with _serve(site), _browser() as context:
        page = await _open_established(context, site)
        with caplog.at_level(logging.WARNING, logger="pytilpack._encrypted_transport.middleware"):
            await page.evaluate("fetch('/account/login').then((r) => r.text())")
        cookies = {cookie["name"]: cookie for cookie in await context.cookies()}
        assert cookies["acct"]["path"] == "/account"
        assert "CookieのPath" in caplog.text
        assert "acct" not in caplog.text
        await page.evaluate("fetch('/other').then((r) => r.text())")
        assert site.received["other_cookie"] is None
        for exchange in site.recorder.exchanges[-2:]:
            assert all(b"acct=" not in value for name, value in exchange.request_headers if name == b"cookie")


_BOOTSTRAP_TITLES = {
    "en-US": {"sw": "Service Worker required", "failed": "Failed to load"},
    "ja-JP": {"sw": "Service Workerが必要です", "failed": "読み込みに失敗しました"},
}
_BOOTSTRAP_MESSAGES = {
    "en-US": {"sw": "Enable Service Workers", "failed": "The page could not be loaded."},
    "ja-JP": {"sw": "Service Workerを有効", "failed": "ページを読み込めませんでした。"},
}


async def _wait_bootstrap_message(page, text: str) -> None:
    await page.wait_for_function(
        "(text) => document.getElementById('pytilpack-transport-message').textContent.includes(text)", arg=text
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["en-US", "ja-JP"])
async def test_first_access_and_disabled_service_worker(locale: str) -> None:
    site = _make_site()
    async with _serve(site), _browser(service_workers="block", locale=locale) as context:
        page = await context.new_page()
        await page.goto(site.base_url + "/")
        await _wait_bootstrap_message(page, _BOOTSTRAP_MESSAGES[locale]["sw"])
        assert await page.title() == _BOOTSTRAP_TITLES[locale]["sw"]
        status = await page.evaluate("fetch('/api/count', {method: 'POST'}).then((r) => r.status)")
        assert status == 403
        assert site.calls == collections.Counter()
        assert b"MARK-INDEX-BODY" not in site.recorder.dump()


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["en-US", "ja-JP"])
async def test_bootstrap_repeated_failure_title(locale: str) -> None:
    site = _make_site()
    async with _serve(site), _browser(locale=locale) as context:
        await context.add_init_script(
            "sessionStorage.setItem('pytilpack-transport-bootstrap',"
            " JSON.stringify({url: location.href, time: Date.now(), count: 2}));"
        )
        page = await context.new_page()
        await page.goto(site.base_url + "/")
        await _wait_bootstrap_message(page, _BOOTSTRAP_MESSAGES[locale]["failed"])
        assert await page.title() == _BOOTSTRAP_TITLES[locale]["failed"]
        text = await page.inner_text("body")
        assert ("再読み込み" if locale == "ja-JP" else "Reload") in text
        assert ("暗号化" if locale == "ja-JP" else "encrypt") not in text
        assert site.calls["index"] == 0


@pytest.mark.asyncio
async def test_excluded_favicon_reaches_app_while_bootstrap_shown() -> None:
    site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON)

    @site.app.route("/favicon.ico")
    async def favicon():
        site.calls["favicon"] += 1
        return quart.Response(b"MARK-FAVICON", content_type="image/x-icon")

    async with _serve(site), _browser(channel="chromium", service_workers="block", locale="en-US") as context:
        page = await context.new_page()
        await page.goto(site.base_url + "/")
        await _wait_bootstrap_message(page, _BOOTSTRAP_MESSAGES["en-US"]["sw"])
        async with asyncio.timeout(10):
            while True:
                calls = site.calls["favicon"]
                statuses = [e.status for e in site.recorder.exchanges if e.path == "/favicon.ico"]
                if statuses and all(statuses) and calls == len(statuses):
                    break
                await asyncio.sleep(0.1)
        assert all(status == 200 for status in statuses)
        assert calls == len(statuses)
        assert site.calls["index"] == 0


@pytest.mark.asyncio
async def test_bootstrap_does_not_request_favicon_while_loading() -> None:
    site = _make_site()
    async with _serve(site), _browser(channel="chromium") as context:
        await _open_established(context, site)
        assert "/favicon.ico" not in [e.path for e in site.recorder.exchanges]


def _add_file_routes(site: _Site) -> None:
    app = site.app

    @app.route("/file")
    async def file():
        return quart.Response(b"MARK-FILE", headers={"Content-Disposition": "attachment; filename=file.txt"})

    @app.route("/file/links")
    async def file_links():
        return "<a id='attribute' href='/file' download='file.txt'>a</a><a id='header' href='/file'>b</a>"


@pytest.mark.asyncio
async def test_download_links(engine: str) -> None:
    site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON)
    _add_file_routes(site)
    async with _serve(site), _browser(engine=engine) as context:
        page = await _open_established(context, site)
        await page.goto(site.base_url + "/file/links")
        results = {}
        for name in ("header", "attribute"):
            async with page.expect_download() as downloading:
                await page.click(f"#{name}")
            download = await downloading.value
            failure = await download.failure()
            results[name] = None if failure else pathlib.Path(await download.path()).read_bytes()
        # pyfltr: allow-comment Firefoxはdownload属性のあるリンクの要求もService Workerへ渡すため、保存できる。
        assert results == {"header": b"MARK-FILE", "attribute": None if engine == "chromium" else b"MARK-FILE"}


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["blank", "iframe"])
async def test_first_access_in_new_tab_and_iframe(engine: str, target: str) -> None:
    site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON)
    async with _serve(site), _browser(engine=engine) as context:
        page = await context.new_page()
        await page.goto(site.base_url + "/health")
        if target == "blank":
            await page.evaluate('document.body.innerHTML = \'<a id="go" href="/" target="_blank">go</a>\'')
            async with context.expect_page() as opened:
                await page.click("#go")
            await (await opened.value).wait_for_selector("#title")
        else:
            await page.evaluate("document.body.innerHTML = '<iframe src=\"/\"></iframe>'")
            await page.frame_locator("iframe").locator("#title").wait_for()
        assert any(e.method == "GET" and e.path == "/" and e.status == 200 for e in site.recorder.exchanges)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["404", "503", "truncate"])
@pytest.mark.parametrize("locale", ["en-US", "ja-JP"])
async def test_no_automatic_resend_on_failure(fault: str, locale: str) -> None:
    site = _make_site()
    async with _serve(site), _browser(locale=locale) as context:
        page = await _open_established(context, site)
        posts_before = len(site.recorder.transport_posts())
        site.recorder.fault = fault
        error = await page.evaluate(
            "fetch('/api/count', {method: 'POST'}).then((r) => r.text()).then(() => null, (e) => String(e))"
        )
        assert error is not None
        assert site.calls["api_count"] == (1 if fault == "truncate" else 0)
        assert len(site.recorder.transport_posts()) == posts_before + 1
        assert all(exchange.path != "/api/count" for exchange in site.recorder.exchanges)

        await page.goto(site.base_url + "/")
        await page.wait_for_selector("#pytilpack-transport-reload")
        assert await page.get_by_role("button", name="再読み込み" if locale == "ja-JP" else "Reload").is_visible()
        text = await page.inner_text("body")
        assert ("サーバーと通信できませんでした。" if locale == "ja-JP" else "Could not communicate with the server.") in text
        assert ("暗号化" if locale == "ja-JP" else "encrypt") not in text
        assert "MARK-INDEX-BODY" not in await page.content()


@pytest.mark.asyncio
@pytest.mark.parametrize("failures", [1, 3])
async def test_repeated_reload_on_error_page(failures: int) -> None:
    site = _make_site()
    async with _serve(site), _browser(locale="ja-JP") as context:
        # pyfltr: allow-comment 試験が遅くても、起動用ページが読み直しの繰り返しとみなす10秒以内に収める。
        await context.clock.set_fixed_time(dt.datetime.now(dt.UTC))
        page = await _open_established(context, site)
        reload_button = page.get_by_role("button", name="再読み込み")
        site.recorder.fault = "503"
        await page.reload()
        await reload_button.wait_for()
        for _ in range(failures):
            await page.evaluate("window.previousPage = true")
            await reload_button.click()
            await page.wait_for_function(
                "!window.previousPage && document.getElementById('pytilpack-transport-reload') !== null"
            )
        site.recorder.fault = None
        await reload_button.click()
        await page.wait_for_selector("#title")


_HTTP1_CONNECTION_LIMIT = 6


async def _wait_until(condition: typing.Callable[[], bool]) -> None:
    async with asyncio.timeout(20):
        while not condition():
            await asyncio.sleep(0.02)


async def _fill_connections(page, site: _Site) -> list[_Exchange]:
    def stalled() -> list[_Exchange]:
        return [exchange for exchange in site.recorder.exchanges if exchange.stalled]

    site.recorder.fault = "stall"
    await page.evaluate("void fetch('/api/count', {method: 'POST'}).catch(() => {})")
    await _wait_until(lambda: len(stalled()) == 1)
    await page.evaluate("for (let i = 0; i < 12; i++) void fetch('/search?q=' + i).catch(() => {})")
    await _wait_until(lambda: len(stalled()) == _HTTP1_CONNECTION_LIMIT)
    site.recorder.fault = None
    return stalled()


@pytest.fixture(name="engine", params=["chromium", "firefox"])
def _engine(request: pytest.FixtureRequest) -> str:
    return request.param


def _add_source_routes(site: _Site) -> None:
    app = site.app

    @app.route("/source")
    async def source():
        response = await quart.make_response("<p id='source'>source</p>")
        response.set_cookie("lax", "1", samesite="Lax")
        response.set_cookie("strict", "1", samesite="Strict")
        return response

    @app.route("/source/form")
    async def source_form():
        return "<form method='post' action='update'><button id='submit'>send</button></form><a id='go' href='update'>go</a>"

    @app.route("/source/update", methods=["GET", "POST"])
    @app.route("/callback/update", methods=["GET", "POST"], endpoint="callback_update")
    async def source_update():
        site.calls["update"] += 1
        headers = quart.request.headers
        site.received["update"] = (headers.get("Sec-Fetch-Site"), headers.get("Referer"), sorted(quart.request.cookies))
        return "<p id='updated'>updated</p>"


@contextlib.asynccontextmanager
async def _foreign_site():
    app = quart.Quart(__name__)

    @app.route("/")
    async def index():
        args = quart.request.args
        response = await quart.make_response(
            f"<form method='{args['method']}' action='{args['action']}'><button id='submit'>send</button></form>"
        )
        if args["policy"]:
            response.headers["Referrer-Policy"] = args["policy"]
        return response

    async with pytilpack.quart.run(app, host="127.0.0.1", port=0) as port:

        def url(action: str, method: str = "post", policy: str = "") -> str:
            return f"http://127.0.0.1:{port}/?" + urllib.parse.urlencode({"action": action, "method": method, "policy": policy})

        yield url


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["", "/app"])
async def test_cross_site_submission(engine: str, prefix: str) -> None:
    site = _make_site(prefix, exclude_paths=_EXCLUDE_WITH_FAVICON, allow_cross_site_paths=["/callback"])
    _add_source_routes(site)
    async with _serve(site, prefix), _foreign_site() as foreign, _browser(engine=engine) as context:
        page = await _open_established(context, site)
        await page.goto(site.base_url + "/source")

        for policy in ("", "no-referrer", "same-origin", "strict-origin"):
            await page.goto(foreign(site.base_url + "/source/update", policy=policy))
            async with page.expect_navigation() as navigation:
                await page.click("#submit")
            response = await navigation.value
            assert response is not None and response.status == 403, policy
            assert await page.locator("#updated").count() == 0
            assert site.calls["update"] == 0, policy

            await page.goto(foreign(site.base_url + "/callback/update", policy=policy))
            await page.click("#submit")
            await page.wait_for_selector("#updated")
            assert site.received["update"][0] == "cross-site", policy
            assert site.received["update"][2] == ["lax", "strict"]
            site.calls["update"] = 0

            await page.goto(foreign(site.base_url + "/source/update", method="get", policy=policy))
            await page.click("#submit")
            await page.wait_for_selector("#updated")
            assert site.received["update"][0] == "cross-site", policy
            site.calls["update"] = 0


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", ["", "no-referrer"])
async def test_cross_site_first_access(engine: str, policy: str) -> None:
    site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON, allow_cross_site_paths=["/callback"])
    _add_source_routes(site)
    async with _serve(site), _foreign_site() as foreign, _launch_browser(engine) as browser:
        for path, method, blocked in (
            ("/source/update", "post", True),
            ("/callback/update", "post", False),
            ("/source/update", "get", False),
        ):
            site.received.pop("update", None)
            async with await browser.new_context(locale="en-US") as context:
                cookies = [{"name": "lax", "value": "1", "url": site.base_url, "sameSite": "Lax"}]
                await context.add_cookies(cookies)
                page = await context.new_page()
                await page.goto(foreign(site.base_url + path, method=method, policy=policy))
                await page.click("#submit")
                if blocked:
                    await page.wait_for_function("document.title === 'This submission was not accepted'")
                    assert "update" not in site.received
                else:
                    await page.wait_for_selector("#updated")
                    assert site.received["update"][0] == "cross-site"


@pytest.mark.asyncio
async def test_cross_site_submission_after_error_page() -> None:
    site = _make_site(allow_cross_site_paths=["/callback"])
    _add_source_routes(site)
    async with _serve(site), _foreign_site() as foreign, _browser() as context:
        page = await _open_established(context, site)
        await page.goto(foreign(site.base_url + "/callback/update"))
        site.recorder.fault = "503"
        await page.click("#submit")
        await page.wait_for_selector("#pytilpack-transport-reload")
        site.recorder.fault = None
        await page.click("#pytilpack-transport-reload")
        await page.wait_for_selector("#updated")
        assert site.received["update"][0] == "cross-site"


@pytest.mark.asyncio
async def test_cross_site_submission_to_own_window(engine: str) -> None:
    site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON, allow_cross_site_paths=["/callback"])
    _add_source_routes(site)
    async with _serve(site), _foreign_site() as foreign, _browser(engine=engine) as context:
        page = await _open_established(context, site)
        for policy in ("no-referrer", "strict-origin"):
            for path, blocked in (("/source/update", True), ("/callback/update", False)):
                await page.goto(foreign(site.base_url + path, policy=policy))
                async with context.expect_page() as opened:
                    await page.evaluate("(url) => void window.open(url, 'own')", site.base_url + "/source")
                own = await opened.value
                await own.wait_for_selector("#source")
                await page.evaluate("document.querySelector('form').target = 'own'")
                async with own.expect_navigation() as navigation:
                    await page.click("#submit")
                response = await navigation.value
                assert response is not None and response.status == (403 if blocked else 200)
                await own.close()
            origin = foreign("").split("/?")[0] + "/"
            assert site.received["update"][:2] == ("cross-site", None if policy == "no-referrer" else origin)
        assert site.calls["update"] == 2


@pytest.mark.asyncio
async def test_same_origin_requests_are_marked(engine: str) -> None:
    site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON)
    _add_source_routes(site)
    async with _serve(site), _browser(engine=engine) as context:
        page = await _open_established(context, site)
        for selector in ("#submit", "#go"):
            await page.goto(site.base_url + "/source/form")
            await page.click(selector)
            await page.wait_for_selector("#updated")
            assert site.received.pop("update")[0] == "same-origin"
        await page.evaluate("fetch('/source/update', {method: 'POST'}).then((r) => r.text())")
        assert site.received.pop("update")[0] == "same-origin"
        await page.goto(site.base_url + "/source/update")
        assert site.received.pop("update")[0] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "locale,title", [("en-US", "This submission was not accepted"), ("ja-JP", "送信を受け付けませんでした")]
)
async def test_cross_site_submission_page(locale: str, title: str) -> None:
    site = _make_site()
    async with _serve(site), _foreign_site() as foreign, _browser(locale=locale) as context:
        page = await _open_established(context, site)
        await page.goto(foreign(site.base_url + "/form"))
        async with page.expect_navigation():
            await page.click("#submit")
        assert await page.title() == title
        assert site.calls["form_post"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("close_page", "script"),
    [(True, None), (False, None), (True, _FORWARD_NAVIGATION_SCRIPT)],
    ids=["closed", "open", "closed-handler"],
)
async def test_stalled_reads_do_not_block_navigation(engine: str, close_page: bool, script: str | None) -> None:
    site = _make_site(service_worker_script=script, exclude_paths=_EXCLUDE_WITH_FAVICON)
    async with _serve(site), _browser(engine=engine) as context:
        page = await _open_established(context, site)
        write, *reads = await _fill_connections(page, site)
        if close_page:
            await page.close()
            page = await context.new_page()

        await page.goto(site.base_url + "/", timeout=8000 if close_page else 25000)
        await page.wait_for_selector("#title")
        await _wait_until(lambda: all(read.disconnected for read in reads))
        assert not write.disconnected
        site.recorder.resume = True
        await _wait_until(lambda: site.calls["api_count"] == 1)


@pytest.mark.asyncio
async def test_release_reads_message(engine: str) -> None:
    site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON)
    async with _serve(site), _browser(engine=engine) as context:
        page = await _open_established(context, site)
        await page.evaluate(
            """async () => {
              const response = await fetch("/events?tag=MARK-SSE");
              window.reader = response.body.getReader();
              await window.reader.read();
            }"""
        )
        stream = site.recorder.transport_posts()[-1]
        site.recorder.fault = "stall"
        await page.evaluate("void (window.write = fetch('/api/count', {method: 'POST'}).then(r => r.json()))")
        await _wait_until(lambda: site.recorder.transport_posts()[-1].stalled)
        write = site.recorder.transport_posts()[-1]
        await page.evaluate(
            """() => {
              window.reads = Promise.allSettled([
                fetch("/search?q=get"), fetch("/search?q=head", {method: "HEAD"}), window.reader.read()
              ]);
            }"""
        )
        await _wait_until(lambda: sum(e.stalled for e in site.recorder.exchanges) == 3)
        reads = [stream, *site.recorder.transport_posts()[-2:]]
        await page.evaluate("navigator.serviceWorker.controller.postMessage({type: 'pytilpack-transport-release-reads'})")
        await _wait_until(lambda: all(read.disconnected for read in reads))
        assert await page.evaluate("window.reads.then(results => results.map(r => r.status))") == ["rejected"] * 3
        assert not write.disconnected
        site.recorder.resume = True
        assert await page.evaluate("window.write") == {"count": 1}


@pytest.mark.asyncio
async def test_release_single_read_message(engine: str) -> None:
    site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON)
    async with _serve(site), _browser(engine=engine) as context:
        page = await _open_established(context, site)
        other_page = await context.new_page()
        await other_page.goto(site.base_url + "/")
        await other_page.wait_for_selector("#title")

        await page.evaluate(
            """async () => {
              const response = await fetch("/events?tag=MARK-SSE");
              window.reader = response.body.getReader();
              await window.reader.read();
            }"""
        )
        stream = site.recorder.transport_posts()[-1]
        site.recorder.fault = "stall"

        await page.evaluate(
            """() => {
              window.write = fetch("/api/count", {
                method: "POST",
                headers: {"x-pytilpack-transport-request-id": "req-target"},
              }).then(r => r.json());
            }"""
        )
        await _wait_until(lambda: sum(e.stalled for e in site.recorder.transport_posts()) == 1)
        write = site.recorder.transport_posts()[-1]

        await page.evaluate(
            """() => {
              window.otherRead = fetch("/search?q=other", {
                headers: {"x-pytilpack-transport-request-id": "req-other"},
              }).then(r => r.text());
              window.holdRead = fetch("/search?q=hold").then(r => r.text());
            }"""
        )
        await other_page.evaluate("void (window.tab2Read = fetch('/search?q=tab2').then(r => r.text()))")
        await _wait_until(lambda: sum(e.stalled for e in site.recorder.transport_posts()) == 4)
        kept_reads = [stream, *site.recorder.transport_posts()[-3:]]

        await page.evaluate(
            """() => {
              window.targetController = new AbortController();
              window.targetRead = fetch("/search?q=target", {
                headers: {"x-pytilpack-transport-request-id": "req-target"},
                signal: window.targetController.signal,
              }).then(
                () => "fulfilled",
                (error) => error.name,
              );
            }"""
        )
        await _wait_until(lambda: sum(e.stalled for e in site.recorder.transport_posts()) == 5)
        target = site.recorder.transport_posts()[-1]

        site.recorder.fault = None
        await page.evaluate(
            """() => {
              navigator.serviceWorker.controller.postMessage({type: "pytilpack-transport-release-read"});
              navigator.serviceWorker.controller.postMessage({type: "pytilpack-transport-release-read", requestId: ""});
              navigator.serviceWorker.controller.postMessage({type: "pytilpack-transport-release-read", requestId: null});
              window.targetController.abort();
              navigator.serviceWorker.controller.postMessage({
                type: "pytilpack-transport-release-read",
                requestId: "req-target",
              });
            }"""
        )
        await _wait_until(lambda: target.disconnected)
        assert await page.evaluate("window.targetRead") == "AbortError"
        assert not write.disconnected
        assert all(not read.disconnected for read in kept_reads)

        after_text = await page.evaluate(
            """async () => {
              const r = await fetch("/search?q=after", {
                headers: {"x-pytilpack-transport-request-id": "req-after"},
              });
              return r.text();
            }"""
        )
        assert after_text == "<p id='search'>after</p>"
        assert "x-pytilpack-transport-request-id" not in site.received["search_headers"]

        site.recorder.resume = True
        assert await page.evaluate("window.write") == {"count": 1}
        assert await page.evaluate("window.otherRead") == "<p id='search'>other</p>"
        assert await page.evaluate("window.holdRead") == "<p id='search'>hold</p>"
        assert await other_page.evaluate("window.tab2Read") == "<p id='search'>tab2</p>"

        site.sse_continue.set()
        next_chunk = await page.evaluate("window.reader.read().then(({value}) => new TextDecoder().decode(value))")
        assert "MARK-SSE" in next_chunk


@pytest.mark.asyncio
async def test_release_read_handler_redirect_and_early(engine: str) -> None:
    site = _make_site(service_worker_script=_RELEASE_EDGE_SCRIPT, exclude_paths=[*_EXCLUDE_WITH_FAVICON, "/outside-slow"])
    outside_started = threading.Event()
    outside_cancelled = threading.Event()
    outside_release = threading.Event()

    @site.app.route("/forward")
    async def forward_route():
        return f"<p id='forward'>{quart.request.args.get('q')}</p>"

    @site.app.route("/handler-error")
    async def handler_error_route():
        return "<p id='fallback'>ok</p>"

    @site.app.route("/redirect-outside")
    async def redirect_outside():
        return quart.redirect("/outside-slow", 302)

    @site.app.route("/outside-slow")
    async def outside_slow():
        if not outside_release.is_set():
            outside_started.set()
            try:
                while not outside_release.is_set():
                    await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                outside_cancelled.set()
                raise
        return "<p id='outside'>done</p>"

    async with _serve(site), _browser(engine=engine) as context:
        page = await _open_established(context, site)

        site.recorder.fault = "stall"
        before_single = len(site.recorder.transport_posts())
        await page.evaluate(
            """() => {
              window.fwdSingle = fetch("/forward?q=single", {
                headers: {"x-pytilpack-transport-request-id": "req-fwd"},
              }).then(() => "fulfilled", () => "rejected");
            }"""
        )
        await _wait_until(lambda: len(site.recorder.transport_posts()) == before_single + 1)
        await _wait_until(lambda: site.recorder.transport_posts()[-1].stalled)
        fwd_single = site.recorder.transport_posts()[-1]
        await page.evaluate(
            "navigator.serviceWorker.controller.postMessage({type: 'pytilpack-transport-release-read', requestId: 'req-fwd'})"
        )
        await _wait_until(lambda: fwd_single.disconnected)
        assert await page.evaluate("window.fwdSingle") == "rejected"
        assert len(site.recorder.transport_posts()) == before_single + 1

        before_all = len(site.recorder.transport_posts())
        await page.evaluate("void (window.fwdAll = fetch('/forward?q=all').then(() => 'fulfilled', () => 'rejected'))")
        await _wait_until(lambda: len(site.recorder.transport_posts()) == before_all + 1)
        await _wait_until(lambda: site.recorder.transport_posts()[-1].stalled)
        fwd_all = site.recorder.transport_posts()[-1]
        await page.evaluate("navigator.serviceWorker.controller.postMessage({type: 'pytilpack-transport-release-reads'})")
        await _wait_until(lambda: fwd_all.disconnected)
        assert await page.evaluate("window.fwdAll") == "rejected"
        assert len(site.recorder.transport_posts()) == before_all + 1

        site.recorder.fault = None
        fallback_text = await page.evaluate("fetch('/handler-error').then(r => r.text())")
        assert fallback_text == "<p id='fallback'>ok</p>"

        await page.evaluate(
            """() => {
              window.redirTarget = fetch("/redirect-outside", {
                headers: {"x-pytilpack-transport-request-id": "req-redir"},
              }).then(() => "fulfilled", () => "rejected");
            }"""
        )
        await _wait_until(outside_started.is_set)
        await page.evaluate(
            "navigator.serviceWorker.controller.postMessage({type: 'pytilpack-transport-release-read', requestId: 'req-redir'})"
        )
        await _wait_until(outside_cancelled.is_set)
        assert await page.evaluate("window.redirTarget") == "rejected"

        outside_release.set()
        assert await page.evaluate("fetch('/redirect-outside').then(r => r.text())") == "<p id='outside'>done</p>"

        site.recorder.resume = False
        site.recorder.fault = "stall"
        before_early = len(site.recorder.transport_posts())
        early_status = await page.evaluate(
            """async () => {
              navigator.serviceWorker.controller.postMessage({
                type: "pytilpack-transport-release-read",
                requestId: "req-early",
              });
              await new Promise((resolve) => {
                const channel = new MessageChannel();
                channel.port1.onmessage = () => resolve();
                navigator.serviceWorker.controller.postMessage({type: "test-ping"}, [channel.port2]);
              });
              return fetch("/search?q=early", {
                headers: {"x-pytilpack-transport-request-id": "req-early"},
              }).then(() => "fulfilled", () => "rejected");
            }"""
        )
        assert early_status == "rejected"
        assert len(site.recorder.transport_posts()) == before_early


@pytest.mark.asyncio
async def test_transport_fetch_abort_during_body() -> None:
    site = _make_site(service_worker_script=_TRANSPORT_FETCH_SCRIPT, exclude_paths=_EXCLUDE_WITH_FAVICON)
    async with _serve(site), _browser() as context:
        page = await _open_established(context, site)
        await _wait_worker_activated(page)
        result = await _transport_fetch_in_worker(page, "abortBody")
        assert "MARK-SWT-SSE" in result["chunk"]
        assert result["error"] is not None
        stream = site.recorder.transport_posts()[-1]
        await _wait_until(lambda: stream.disconnected)


@pytest.mark.asyncio
async def test_abandoned_navigations_do_not_interrupt_later_page(engine: str) -> None:
    site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON)
    async with _serve(site), _browser(engine=engine) as context:
        page = await _open_established(context, site)
        site.recorder.fault = "stall"
        for count in range(1, _HTTP1_CONNECTION_LIMIT + 1):
            waiting = await context.new_page()
            loading = asyncio.create_task(waiting.goto(f"{site.base_url}/search?q={count}"))

            def arrived(expected: int = count) -> bool:
                return sum(e.stalled for e in site.recorder.transport_posts()) == expected

            await _wait_until(arrived)
            await waiting.close()
            with contextlib.suppress(playwright_api.Error):
                await loading
        site.recorder.fault = None
        await page.close()

        page = await context.new_page()
        await page.goto(site.base_url + "/", timeout=25000)
        await page.wait_for_selector("#title")


@pytest.mark.asyncio
async def test_form_submission_is_not_interrupted() -> None:
    site = _make_site()
    async with _serve(site), _browser() as context:
        page = await _open_established(context, site)
        await page.goto(site.base_url + "/form")
        await page.fill("#x", "MARK-FORM")
        site.recorder.fault = "stall-all"
        await page.evaluate("document.querySelector('form').requestSubmit()")
        await _wait_until(lambda: sum(exchange.stalled for exchange in site.recorder.exchanges) >= 3)
        submission = next(exchange for exchange in site.recorder.exchanges if exchange.stalled)
        await _wait_until(lambda: sum(e.disconnected for e in site.recorder.exchanges if e.stalled) >= 2)
        assert not submission.disconnected

        site.recorder.fault = None
        site.recorder.resume = True
        await page.wait_for_selector("#result")
        assert await page.inner_text("#result") == "MARK-FORM"
        assert site.calls["form_post"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("stalls", [["headers"], ["body"], ["body", "body"]])
async def test_stalled_key_request_is_retried(stalls: list[str]) -> None:
    site = _make_site()
    async with _serve(site), _browser() as context:
        page = await _open_established(context, site)
        cdp = await context.new_cdp_session(page)
        await cdp.send("ServiceWorker.enable")
        await cdp.send("ServiceWorker.stopAllWorkers")
        site.recorder.config_stalls = stalls.copy()
        before = len(site.recorder.exchanges)
        calls = site.calls["index"]
        await page.reload()
        success = len(stalls) == 1
        await page.wait_for_selector("#title" if success else "#pytilpack-transport-reload")
        assert sum(e.path.endswith("/__transport/config") for e in site.recorder.exchanges[before:]) == 2
        assert site.calls["index"] == calls + int(success)


@pytest.mark.asyncio
@pytest.mark.parametrize("stall_probe", [False, True])
async def test_slow_page_is_not_interrupted(engine: str, stall_probe: bool) -> None:
    site = _make_site()
    async with _serve(site), _browser(engine=engine) as context:
        page = await _open_established(context, site)
        await page.evaluate(
            """() => {
              window.messages = [];
              const source = new EventSource("/events?tag=MARK-SSE");
              source.onmessage = (event) => window.messages.push(event.data);
              source.onerror = () => window.messages.push("error");
            }"""
        )
        await page.wait_for_function("window.messages.length === 1")

        if stall_probe:
            site.recorder.config_stalls = ["headers"]
        slow = await context.new_page()
        loading = asyncio.create_task(slow.goto(site.base_url + "/slow-page"))
        await _wait_until(lambda: site.calls["slow_page"] == 1)
        other = await _open_established(context, site)
        await other.close()
        await loading
        assert "MARK-SLOW-PAGE" in await slow.content()
        assert site.calls["slow_page"] == 1
        if stall_probe:
            await _wait_until(lambda: any(e.disconnected for e in site.recorder.exchanges if e.stalled))
        site.sse_continue.set()
        await page.wait_for_function("window.messages.length >= 2")
        assert (await page.evaluate("window.messages"))[:2] == ["MARK-SSE-1", "MARK-SSE-2"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reload_config", [False, True])
async def test_unresponsive_server_shows_error_page(reload_config: bool) -> None:
    site = _make_site()
    async with _serve(site), _browser(locale="ja-JP") as context:
        page = await _open_established(context, site)
        if reload_config:
            cdp = await context.new_cdp_session(page)
            await cdp.send("ServiceWorker.enable")
            await cdp.send("ServiceWorker.stopAllWorkers")
            site.recorder.config_stalls = ["headers"]
            site.recorder.fault = "stall"
        else:
            site.recorder.fault = "stall-all"
        loading = asyncio.create_task(page.reload(timeout=30000))
        await _wait_until(lambda: any(e.stalled for e in site.recorder.transport_posts()))
        site.recorder.fault = "stall-all"
        await loading
        await page.wait_for_selector("#pytilpack-transport-reload")
        site.recorder.fault = None
        site.recorder.resume = True
        await page.get_by_role("button", name="再読み込み").click()
        await page.wait_for_selector("#title")


@pytest.mark.asyncio
async def test_resend_after_key_change_and_version_mismatch() -> None:
    site = _make_site()
    async with _serve(site), _browser() as context:
        page = await _open_established(context, site)
        count = "fetch('/api/count', {method: 'POST'}).then((r) => r.json())"

        site.app.secret_key = "changed-secret-key-0123456789"
        posts_before = len(site.recorder.transport_posts())
        assert await page.evaluate(count) == {"count": 1}
        assert len(site.recorder.transport_posts()) == posts_before + 2

        site.update_version_on_next_post("2")
        posts_before = len(site.recorder.transport_posts())
        assert await page.evaluate(count) == {"count": 2}
        assert len(site.recorder.transport_posts()) == posts_before + 2
        assert site.calls["api_count"] == 2


@pytest.mark.asyncio
async def test_uninstall_and_removal() -> None:
    site = _make_site()
    async with _serve(site), _browser() as context:
        page = await _open_established(context, site)
        site.transport.uninstall = True
        await page.goto(site.base_url + "/")
        await page.wait_for_function("navigator.serviceWorker.controller === null")
        await _wait_for_promise(page, "navigator.serviceWorker.getRegistrations().then((r) => r.length === 0)")
        count = len(site.recorder.exchanges)
        await page.goto(site.base_url + "/search?q=plain")
        assert await page.text_content("#search") == "plain"
        assert [e.path for e in site.recorder.exchanges[count:]] == ["/search"]

    site = _make_site()
    async with _serve(site), _browser() as context:
        page = await _open_established(context, site)
        site.use_middleware(False)
        await page.goto(site.base_url + "/search?q=after")
        await page.wait_for_selector("#pytilpack-transport-reload")
        await page.click("#pytilpack-transport-reload")
        await page.wait_for_selector("#search")
        assert await page.text_content("#search") == "after"


@pytest.mark.asyncio
async def test_shared_worker_requests() -> None:
    site = _make_site()
    async with _serve(site), _browser() as context:
        page = await _open_established(context, site)
        result = await page.evaluate(
            """new Promise((resolve) => {
                const worker = new SharedWorker("/shared-worker.js");
                worker.port.onmessage = (event) => resolve(event.data);
                worker.port.start();
            })"""
        )
        assert result == {"json": {"echo": "MARK-SW-FETCH-ECHO", "header": "MARK-SW-HEADER"}, "event": "MARK-SW-ES-1"}
        site.recorder.assert_hidden("MARK-SW-FETCH", "MARK-SW-HEADER", "MARK-SW-ES", "/shared-worker.js")


async def _registrations(context, page) -> list[dict]:
    session = await context.new_cdp_session(page)
    ready = asyncio.Event()
    registrations: dict[str, dict] = {}

    def received(event: dict) -> None:
        registrations.update({r["registrationId"]: r for r in event["registrations"] if not r["isDeleted"]})
        if registrations:
            ready.set()

    session.on("ServiceWorker.workerRegistrationUpdated", received)
    await session.send("ServiceWorker.enable")
    await asyncio.wait_for(ready.wait(), timeout=10)
    session.remove_listener("ServiceWorker.workerRegistrationUpdated", received)
    return [dict(r, session=session) for r in registrations.values()]


async def _deliver_push(context, page, origin: str, text: str) -> None:
    registrations = await _registrations(context, page)
    assert len(registrations) == 1
    session = registrations[0]["session"]
    await page.evaluate(
        "window.messages = []; navigator.serviceWorker.onmessage = (event) => window.messages.push(event.data); null;"
    )
    await session.send(
        "ServiceWorker.deliverPushMessage",
        {"origin": origin, "registrationId": registrations[0]["registrationId"], "data": text},
    )
    await page.wait_for_function("window.messages.length > 0")
    assert await page.evaluate("window.messages") == [{"kind": "push", "text": text, "shown": "ok"}]


async def _dispatch_notificationclick(page) -> None:
    await page.evaluate(
        "window.messages = [];"
        " navigator.serviceWorker.controller.postMessage({type: 'test-dispatch-notificationclick', tag: 'app'}); null;"
    )
    await page.wait_for_function("window.messages.length > 0")
    assert await page.evaluate("window.messages") == [{"kind": "notificationclick", "tag": "app"}]


@pytest.mark.asyncio
async def test_push_with_prefix_initial_registration() -> None:
    site = _make_site(prefix="/app", service_worker_script=_PUSH_SCRIPT)
    async with _serve(site, "/app"), _browser(channel="chromium", permissions=["notifications"]) as context:
        page = await _open_established(context, site)
        registrations = await _registrations(context, page)
        assert [r["scopeURL"] for r in registrations] == [site.base_url + "/"]
        assert await page.evaluate("navigator.serviceWorker.controller.scriptURL") == site.base_url + "/__transport/sw.js"
        origin = site.base_url.removesuffix("/app")
        await _deliver_push(context, page, origin, "hello")
        await _dispatch_notificationclick(page)


@pytest.mark.asyncio
@pytest.mark.parametrize("overlap", ["bootstrap", "other-tab"])
async def test_push_after_replacing_existing_registration(overlap: str) -> None:
    site = _make_site(service_worker_script=_PUSH_SCRIPT)
    site.use_middleware(False)
    async with _serve(site), _browser(channel="chromium", permissions=["notifications"]) as context:
        page = await context.new_page()
        await page.goto(site.base_url + "/")
        await page.evaluate(
            "navigator.serviceWorker.register('/legacy-push-worker.js').then(() => navigator.serviceWorker.ready)"
        )
        await page.wait_for_function("navigator.serviceWorker.controller !== null")
        before = await _registrations(context, page)
        assert len(before) == 1

        if overlap == "other-tab":
            other = await context.new_page()
            await other.goto(site.base_url + "/")
            await other.evaluate(_OVERLAP_SCRIPT)
        else:
            await page.add_init_script(_OVERLAP_SCRIPT)
        site.use_middleware(True)
        await page.goto(site.base_url + "/")
        await page.wait_for_selector("#title")
        await page.wait_for_function("navigator.serviceWorker.controller.scriptURL.endsWith('/__transport/sw.js')")
        after = await _registrations(context, page)
        assert [r["registrationId"] for r in after] == [before[0]["registrationId"]]
        await _deliver_push(context, page, site.base_url, "replaced")
        await _dispatch_notificationclick(page)


@pytest.mark.asyncio
async def test_bootstrap_opens_page_after_delayed_activation() -> None:
    site = _make_site()
    site.use_middleware(False)
    async with _serve(site), _browser(locale="en-US") as context:
        other = await context.new_page()
        await other.goto(site.base_url + "/")
        await other.evaluate("navigator.serviceWorker.register('/legacy-push-worker.js').then(() => null)")
        await other.wait_for_function("navigator.serviceWorker.controller !== null")
        await other.evaluate(
            "new Promise((resolve) => { window.source = new EventSource('/events?tag=MARK-SSE'); window.source.onmessage = resolve; })"
            ".then(() => null)"
        )

        site.use_middleware(True)
        page = await context.new_page()
        await page.goto(site.base_url + "/")
        await page.wait_for_function("navigator.serviceWorker.getRegistration().then((r) => r.waiting !== null)")
        await _wait_bootstrap_message(page, _BOOTSTRAP_MESSAGES["en-US"]["sw"])
        await other.evaluate("window.source.close()")
        site.sse_continue.set()
        await page.wait_for_selector("#title")


async def _open_with_relay_worker(context, site: _Site, path: str, query: str = ""):
    site.use_middleware(False)
    page = await context.new_page()
    await page.goto(site.base_url + path)
    await page.evaluate("(url) => navigator.serviceWorker.register(url).then(() => null)", "/relay-worker.js" + query)
    await page.wait_for_function("navigator.serviceWorker.controller !== null")
    site.use_middleware(True)
    return page


@pytest.mark.asyncio
async def test_relayed_navigation_opens_page(engine: str) -> None:
    async with _launch_browser(engine) as browser:
        site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON)
        async with _serve(site), await browser.new_context() as context:
            page = await _open_with_relay_worker(context, site, "/form")
            await page.fill("#x", "MARK-FORM-X")
            await page.click("#submit")
            await page.wait_for_selector("#result")
            assert site.calls["form_post"] == 1

        for query in _RELAYS:
            site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON)
            async with _serve(site), await browser.new_context() as context:
                page = await _open_with_relay_worker(context, site, "/health", query)
                await page.goto(site.base_url + "/")
                await page.wait_for_selector("#title")
                site.recorder.assert_hidden("MARK-INDEX-BODY")


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", ["", "no-referrer"])
@pytest.mark.parametrize("query", _RELAYS)
async def test_relayed_cross_site_submission_is_blocked(engine: str, policy: str, query: str) -> None:
    site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON)
    async with _serve(site), _foreign_site() as foreign, _browser(engine=engine, locale="en-US") as context:
        page = await _open_with_relay_worker(context, site, "/health", query)
        await page.goto(foreign(site.base_url + "/form", policy=policy))
        await page.click("#submit")
        await page.get_by_text("Your submission was not accepted.").wait_for()
        assert site.calls["form_post"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("query", _RELAYS)
async def test_relayed_download_is_not_saved(engine: str, query: str) -> None:
    site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON)
    _add_file_routes(site)
    async with _serve(site), _browser(engine=engine) as context:
        page = await _open_with_relay_worker(context, site, "/file/links", query)
        downloads: list[typing.Any] = []
        page.on("download", lambda download: downloads.append(download))  # pylint: disable=unnecessary-lambda
        await page.click("#attribute")
        await _wait_until(lambda: any(e.path == "/file" and e.status == 403 for e in site.recorder.exchanges))
        # pyfltr: allow-comment 保存が始まるなら、後から始めた別のダウンロードより先に通知される。
        await page.evaluate(
            "const link = document.createElement('a');"
            " link.href = URL.createObjectURL(new Blob(['later'])); link.download = 'later.txt'; link.click();"
        )
        await _wait_until(lambda: any(d.suggested_filename == "later.txt" for d in downloads))
        assert all([await d.failure() for d in downloads if d.suggested_filename != "later.txt"])


def _add_leave_routes(site: _Site) -> None:
    guide = (pathlib.Path(__file__).parents[2] / "docs/guide/encrypted-transport.md").read_text(encoding="utf-8")
    snippet = re.search(r"```javascript\n(function sendOnLeave\(.*?)```", guide, re.DOTALL)
    assert snippet is not None

    @site.app.route("/leave")
    async def leave():
        return f"""<h1 id='title'>leave</h1><script>{snippet.group(1)}
            addEventListener("pagehide", () => sendOnLeave("api/draft", "MARK-LEAVE-BODY", "text/x-leave"));</script>"""

    @site.app.route("/api/draft", methods=["POST"])
    async def draft():
        site.received["draft"] = (await quart.request.get_data(as_text=True), quart.request.content_type)
        site.calls["draft"] += 1
        return ""


# pyfltr: allow-comment Chromiumで離れる時に起きる、trueを返した要求が消える状態を毎回起こす。
_DROP_BEACON = "navigator.sendBeacon = () => true;"


@pytest.mark.asyncio
@pytest.mark.parametrize(("prefix", "leave"), [("", "close"), ("/app", "navigate")])
async def test_send_on_leave(engine: str, prefix: str, leave: str) -> None:
    site = _make_site(prefix=prefix, exclude_paths=_EXCLUDE_WITH_FAVICON)
    _add_leave_routes(site)
    async with _serve(site, prefix), _browser(engine=engine) as context:
        await context.add_init_script(_DROP_BEACON)
        page = await _open_established(context, site, "/leave")
        if leave == "close":
            await context.new_page()
            await page.close(run_before_unload=True)
        else:
            await page.goto(site.base_url + "/")
        await _wait_until(lambda: site.calls["draft"] > 0)
        assert site.received["draft"] == ("MARK-LEAVE-BODY", "text/x-leave")
        assert site.calls["draft"] == 1
        site.recorder.assert_hidden("MARK-LEAVE-BODY", "text/x-leave", "/api/draft")


@pytest.mark.asyncio
async def test_send_on_leave_without_middleware(engine: str) -> None:
    site = _make_site()
    _add_leave_routes(site)
    site.use_middleware(False)
    async with _serve(site), _browser(engine=engine) as context:
        page = await context.new_page()
        await page.goto(site.base_url + "/leave")
        await page.goto(site.base_url + "/")
        await _wait_until(lambda: site.calls["draft"] > 0)
        assert site.received["draft"] == ("MARK-LEAVE-BODY", "text/x-leave")


@pytest.mark.asyncio
async def test_send_on_leave_during_uninstall(engine: str) -> None:
    site = _make_site(exclude_paths=_EXCLUDE_WITH_FAVICON)
    _add_leave_routes(site)
    async with _serve(site), _browser(engine=engine) as context:
        await context.add_init_script(_DROP_BEACON)
        page = await _open_established(context, site, "/leave")
        site.transport.uninstall = True
        await page.evaluate("navigator.serviceWorker.getRegistration().then((r) => { r.update(); })")
        await _wait_until(lambda: site.calls["draft"] > 0)
        assert site.received["draft"] == ("MARK-LEAVE-BODY", "text/x-leave")


async def _wait_for_promise(page, expression: str) -> None:
    # pyfltr: allow-comment page.wait_for_functionは、式がPromiseを返すと、結果を待たずに成立とみなす。
    async with asyncio.timeout(20):
        while not await page.evaluate(expression):
            await asyncio.sleep(0.02)


async def _wait_worker_activated(page) -> None:
    await _wait_for_promise(
        page,
        """navigator.serviceWorker.getRegistration().then(
            (r) => Boolean(r && !r.installing && !r.waiting && r.active && r.active.state === "activated"))""",
    )


async def _transport_fetch_in_worker(page, action: str) -> typing.Any:
    return await page.evaluate(
        """async (action) => {
            const registration = await navigator.serviceWorker.getRegistration();
            const worker = registration.active;
            return new Promise((resolve, reject) => {
                const timer = setTimeout(() => {
                    const {installing, waiting, active} = registration;
                    const states = [worker, installing, waiting, active].map((w) => w?.state ?? "none").join("/");
                    reject(new Error(`no reply: action=${action} target/installing/waiting/active=${states}`));
                }, 40000);
                const channel = new MessageChannel();
                channel.port1.onmessage = (m) => {
                    clearTimeout(timer);
                    resolve(m.data);
                };
                worker.postMessage({type: "test-transport-fetch", action}, [channel.port2]);
            });
        }""",
        action,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["", "/app"])
async def test_service_worker_script_sends_encrypted_request(prefix: str) -> None:
    site = _make_site(prefix=prefix, service_worker_script=_TRANSPORT_FETCH_SCRIPT)
    async with _serve(site, prefix), _browser() as context:
        page = await _open_established(context, site)
        posts_before = len(site.recorder.transport_posts())
        result = await _transport_fetch_in_worker(page, "json")
        assert result == {"json": {"echo": "MARK-SWT-BODY-ECHO", "header": "MARK-SWT-HEADER"}, "health": "MARK-HEALTH-PLAIN"}
        assert site.received["json"] == ({"value": "MARK-SWT-BODY"}, "MARK-SWT-HEADER")
        assert site.calls["health"] == 1
        assert len(site.recorder.transport_posts()) == posts_before + 1
        assert [e.path for e in site.recorder.exchanges if e.method == "GET" and e.path.endswith("/health")] == [
            prefix + "/health"
        ]
        site.recorder.assert_hidden("MARK-SWT-BODY", "MARK-SWT-HEADER", "/api/json")


@pytest.mark.asyncio
async def test_service_worker_script_request_resend_redirect_abort() -> None:
    site = _make_site(service_worker_script=_TRANSPORT_FETCH_SCRIPT)
    async with _serve(site), _browser() as context:
        page = await _open_established(context, site)

        site.app.secret_key = "changed-secret-key-0123456789"
        posts_before = len(site.recorder.transport_posts())
        assert await _transport_fetch_in_worker(page, "count") == {"count": 1}
        assert len(site.recorder.transport_posts()) == posts_before + 2

        site.update_version_on_next_post("2")
        posts_before = len(site.recorder.transport_posts())
        assert await _transport_fetch_in_worker(page, "count") == {"count": 2}
        assert len(site.recorder.transport_posts()) == posts_before + 2
        assert site.calls["api_count"] == 2

        await _wait_worker_activated(page)
        result = await _transport_fetch_in_worker(page, "redirect")
        assert result == {"status": 200, "text": "<p id='result'>MARK-SWT-FORM</p>"}
        assert site.received["form"] == {"x": "MARK-SWT-FORM", "y": "y"}

        await _wait_worker_activated(page)
        result = await _transport_fetch_in_worker(page, "abort")
        assert result["error"] == "AbortError", result
        assert result["elapsed"] < 5000

        site.update_version_on_next_post("3")
        result = await _transport_fetch_in_worker(page, "abort")
        assert result["error"] == "AbortError", result
        assert result["elapsed"] < 5000
        site.recorder.assert_hidden("MARK-SWT-FORM", "/form", "/result", "/api/count", "/slow-page")


@pytest.mark.asyncio
@pytest.mark.parametrize("resend", [False, True])
async def test_transport_fetch_releases_request(resend: bool) -> None:
    site = _make_site(service_worker_script=_TRANSPORT_FETCH_SCRIPT)
    async with _serve(site), _browser() as context:
        page = await _open_established(context, site)
        await _wait_worker_activated(page)
        if resend:
            site.update_version_on_next_post("2")
        result = await _transport_fetch_in_worker(page, "cleanup")
        assert result == {"count": {"count": 1}, "completed": [0], "error": "AbortError", "inflight": [0]}
        assert site.calls["api_count"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("resend", [False, True])
@pytest.mark.parametrize("target", ["/outside", "/app/health/echo"])
async def test_redirect_to_unhandled_path_uses_plain_request(target: str, resend: bool) -> None:
    site = _make_site(prefix="/app", exclude_paths=[*_EXCLUDE, "/outside"])

    @site.app.route("/outside", methods=["GET", "POST"])
    @site.app.route("/health/echo", methods=["GET", "POST"])
    async def echo() -> dict[str, typing.Any]:
        body = await quart.request.get_data(as_text=True)
        return {"method": quart.request.method, "marker": quart.request.headers.get("X-Marker", ""), "body": body}

    @site.app.route("/redirect/<int:status>", methods=["POST"])
    async def redirect(status: int) -> typing.Any:
        return quart.redirect(target, status)

    async with _serve(site, "/app"), _browser() as context:
        page = await _open_established(context, site)
        for version, status, expected in (
            ("2", 303, {"method": "GET", "marker": "m", "body": ""}),
            ("3", 307, {"method": "POST", "marker": "m", "body": "text"}),
        ):
            await _wait_worker_activated(page)
            if resend:
                site.update_version_on_next_post(version)
            result = await page.evaluate(
                """(status) => fetch(`redirect/${status}`, {method: "POST", headers: {"x-marker": "m"}, body: "text"})
                    .then((r) => r.json())""",
                status,
            )
            assert result == expected
        plain = [e.method for e in site.recorder.exchanges if e.path == target]
        assert plain == ["GET", "POST"]


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["", "/app"])
async def test_fetch_handler_shows_cached_page_first(engine: str, prefix: str) -> None:
    site = _make_site(prefix=prefix, service_worker_script=_guide_fetch_handler(), exclude_paths=_EXCLUDE_WITH_FAVICON)
    release = threading.Event()
    versions = iter(["first", "second", "third"])
    release.set()

    @site.app.route("/cached")
    async def cached() -> str:
        version = next(versions)
        while not release.is_set():
            await asyncio.sleep(0.02)
        site.calls["cached"] += 1
        return f"<h1 id='title'>MARK-{version}</h1>"

    async with _serve(site, prefix), _browser(engine=engine) as context:
        page = await _open_established(context, site, "/cached")
        assert await page.text_content("#title") == "MARK-first"
        await _wait_for_promise(page, "caches.open('pages').then((c) => c.match(location.href)).then(Boolean)")

        release.clear()
        await page.goto(site.base_url + "/cached")
        assert await page.text_content("#title") == "MARK-first"
        assert site.calls["cached"] == 1

        release.set()
        await _wait_for_promise(
            page,
            "caches.open('pages').then((c) => c.match(location.href)).then((r) => r.text()).then((t) => t.includes('second'))",
        )
        await page.goto(site.base_url + "/cached")
        assert await page.text_content("#title") == "MARK-second"
        site.recorder.assert_hidden("MARK-first", "MARK-second")


_FETCH_HANDLER_SCRIPT = """
self.pytilpackTransport.setFetchHandler((event) => {
  const {pathname} = new URL(event.request.url);
  if (pathname === "/answered") return new Response("from-handler");
  if (pathname === "/api/count" || pathname === "/result") throw new Error("handler failed");
});
"""


@pytest.mark.asyncio
async def test_fetch_handler_passes_and_fails() -> None:
    site = _make_site(service_worker_script=_FETCH_HANDLER_SCRIPT)
    async with _serve(site), _browser() as context:
        page = await _open_established(context, site)
        result = await page.evaluate(
            """async () => {
                const text = async (...args) => (await fetch(...args)).text();
                const json = {method: "POST", headers: {"content-type": "application/json"}, body: '{"value": "v"}'};
                return {
                    answered: await text("/answered"),
                    passed: JSON.parse(await text("/api/json", json)).echo,
                    failedRead: await text("/result?v=read"),
                    failedUpdate: await text("/api/count", {method: "POST"}).catch((error) => error.name),
                };
            }"""
        )
        assert result == {
            "answered": "from-handler",
            "passed": "v-ECHO",
            "failedRead": "<p id='result'>read</p>",
            "failedUpdate": "TypeError",
        }
        assert site.calls["api_count"] == 0


@pytest.mark.asyncio
async def test_fetch_handler_keeps_cross_site_protection(engine: str) -> None:
    site = _make_site(service_worker_script=_FORWARD_HANDLER_SCRIPT, exclude_paths=_EXCLUDE_WITH_FAVICON)
    _add_source_routes(site)
    async with _serve(site), _foreign_site() as foreign, _browser(engine=engine) as context:
        page = await _open_established(context, site)
        await page.goto(foreign(site.base_url + "/source/update"))
        async with page.expect_navigation() as navigation:
            await page.click("#submit")
        response = await navigation.value
        assert response is not None and response.status == 403
        assert await page.locator("#updated").count() == 0

        await page.goto(foreign(site.base_url + "/source/update", method="get"))
        await page.click("#submit")
        await page.wait_for_selector("#updated")
        assert site.received["update"][0] == "cross-site"
