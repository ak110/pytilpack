__lazy_modules__ = [
    "asyncio",
    "base64",
    "collections.abc",
    "hashlib",
    "hmac",
    "importlib.resources",
    "json",
    "logging",
    "os",
    "pathlib",
    "pytilpack._encrypted_transport",
    "pytilpack.web",
    "re",
    "typing",
    "urllib.parse",
]

import asyncio
import base64
import collections.abc
import hashlib
import hmac
import importlib.resources
import json
import logging
import os
import pathlib
import re
import typing
import urllib.parse

import pytilpack.web
from pytilpack._encrypted_transport import bhttp, chunked, hpke

logger = logging.getLogger(__name__)

Scope = typing.Any
Message = typing.Any
Receive = typing.Any
Send = typing.Any
ASGIApp = collections.abc.Callable[..., collections.abc.Awaitable[None]]

PROTOCOL_VERSION = "1"

TRANSPORT_PATH = "/__transport"

VERSION_HEADER = b"x-transport-version"
REJECT_HEADER = b"x-transport-reject"
REQUEST_CONTENT_TYPE = b"message/ohttp-chunked-req"
RESPONSE_CONTENT_TYPE = b"message/ohttp-chunked-res"

_KEY_DERIVATION_LABEL = b"pytilpack encrypted transport key v1"
_SUITE = hpke.P256_SHA256_AES128GCM

_OUTER_ONLY_HEADERS = frozenset(
    {
        b"content-type",
        b"content-length",
        b"transfer-encoding",
        b"accept-encoding",
        b"connection",
        b"keep-alive",
        VERSION_HEADER,
        b"origin",
        b"referer",
        b"sec-fetch-site",
        b"sec-fetch-mode",
        b"sec-fetch-dest",
        b"sec-fetch-user",
    }
)
_INNER_IGNORED_HEADERS = frozenset(
    {
        b"cookie",
        b"host",
        b"content-length",
        b"transfer-encoding",
        b"accept-encoding",
        b"connection",
        b"keep-alive",
        b"forwarded",
        b"x-real-ip",
    }
)
_INNER_PREFERRED_HEADERS = frozenset({b"accept", b"authorization", b"accept-language", b"cache-control"})
_RESPONSE_HOP_HEADERS = frozenset({b"content-length", b"transfer-encoding", b"connection", b"keep-alive"})
_HTTP_TOKEN = re.compile(rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
_REQUEST_TARGET = re.compile(rb"/[!-~]*")
_NAVIGATION_DESTINATIONS = frozenset({b"document", b"embed", b"frame", b"iframe", b"object"})


class _KeyPair(typing.NamedTuple):
    key_id: int
    private_key: hpke.PrivateKey
    public_key: bytes


def derive_key_pair(secret: str | bytes) -> _KeyPair:
    secret_bytes = secret.encode("utf-8") if isinstance(secret, str) else secret
    ikm = hmac.new(secret_bytes, _KEY_DERIVATION_LABEL, hashlib.sha256).digest()
    private_key = hpke.derive_key_pair(_SUITE, ikm)
    public_key = hpke.serialize_public(_SUITE, private_key)
    return _KeyPair(key_id=hashlib.sha256(public_key).digest()[0], private_key=private_key, public_key=public_key)


def default_cookie_path(request_path: str) -> str:
    if not request_path.startswith("/") or request_path.count("/") <= 1:
        return "/"
    return request_path[: request_path.rindex("/")]


def cookie_path_matches(cookie_path: str, request_path: str) -> bool:
    if request_path == cookie_path:
        return True
    if not request_path.startswith(cookie_path):
        return False
    return cookie_path.endswith("/") or request_path[len(cookie_path)] == "/"


def _cookie_path_attribute(set_cookie: str) -> str | None:
    for attribute in set_cookie.split(";")[1:]:
        name, _, value = attribute.strip().partition("=")
        if name.strip().lower() == "path":
            value = value.strip()
            return value if value.startswith("/") else None
    return None


def _static_text(name: str) -> str:
    return importlib.resources.files("pytilpack._encrypted_transport").joinpath("static", name).read_text(encoding="utf-8")


def _js_string(value: typing.Any) -> str:
    return json.dumps(value).replace("<", "\\u003c")


class EncryptedTransportMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        get_secret: collections.abc.Callable[[], str | bytes | None],
        exclude_paths: collections.abc.Iterable[str] = (),
        allow_cross_site_paths: collections.abc.Iterable[str] = (),
        proxy_headers: collections.abc.Iterable[str] = (),
        service_worker_script: str | None = None,
        service_worker_script_file: str | os.PathLike[str] | None = None,
        uninstall: bool = False,
        get_max_body_size: collections.abc.Callable[[], int | None] | None = None,
        get_body_timeout: collections.abc.Callable[[], float | None] | None = None,
    ) -> None:
        if service_worker_script is not None and service_worker_script_file is not None:
            raise ValueError("service_worker_scriptとservice_worker_script_fileはどちらか一方だけを指定する")
        self.app = app
        self.get_secret = get_secret
        self.exclude_paths = tuple(exclude_paths)
        self.allow_cross_site_paths = tuple(allow_cross_site_paths)
        if isinstance(proxy_headers, str):
            proxy_headers = (proxy_headers,)
        self.proxy_headers = frozenset(name.encode("ascii").lower() for name in proxy_headers)
        for name, paths in (
            ("exclude_paths", self.exclude_paths),
            ("allow_cross_site_paths", self.allow_cross_site_paths),
        ):
            for path in paths:
                if not path.startswith("/"):
                    raise ValueError(f"{name}は/で始まるパスで指定する: {path!r}")
        self.service_worker_script = service_worker_script
        self.service_worker_script_file = (
            pathlib.Path(service_worker_script_file) if service_worker_script_file is not None else None
        )
        self.uninstall = uninstall
        self.get_max_body_size = get_max_body_size
        self.get_body_timeout = get_body_timeout
        self.protocol_version = PROTOCOL_VERSION
        self._keys: tuple[bytes, _KeyPair] | None = None

    def key_pair(self) -> _KeyPair:
        secret = self.get_secret()
        if not secret:
            raise RuntimeError(
                "暗号化の鍵を導くsecret_keyが設定されていません。"
                "アプリのsecret_key（Quartでは app.secret_key）へ全ワーカーで同じ十分に長い乱数を設定する"
            )
        secret_bytes = secret.encode("utf-8") if isinstance(secret, str) else secret
        if self._keys is None or self._keys[0] != secret_bytes:
            self._keys = (secret_bytes, derive_key_pair(secret_bytes))
        return self._keys[1]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        root = scope.get("root_path", "") or ""
        path: str = scope["path"]
        base = root + TRANSPORT_PATH
        passthrough = self.uninstall or self._is_excluded(path, root)
        if not passthrough:
            self.key_pair()
        if path == base:
            await self._handle_transport(scope, receive, send, root)
            return
        if path == base + "/sw.js":
            await self._send_text(
                send, 200, self._service_worker(root), "text/javascript", [(b"service-worker-allowed", (root + "/").encode())]
            )
            return
        if path == base + "/config":
            await self._send_config(send)
            return
        if passthrough:
            if root and path == root:
                scope = {**scope, "path": root + "/"}
                if scope.get("raw_path") is not None:
                    scope["raw_path"] += b"/"
            await self.app(scope, receive, send)
            return
        close = await self._drain(scope, receive)
        relayed = _may_be_relayed_navigation(scope)
        if relayed or _is_navigation(scope):
            headers = close
            if _is_cross_site(scope):
                # pyfltr: allow-comment 起動用ページの読み直しは自分のオリジンからの要求になる。
                # pyfltr: allow-comment 送信元を隠し、Service Workerが別サイトからの要求と判定できるようにする。
                headers = [*close, (b"referrer-policy", b"no-referrer")]
            # pyfltr: allow-comment 暗号化を有効にする前からあるService Workerがfetchで中継した画面遷移は、
            # pyfltr: allow-comment download属性のあるリンクや画面のfetchの要求と区別できない。
            # pyfltr: allow-comment 403なら、画面では本文の起動用ページが動き、ダウンロードは失敗する。
            status = 403 if relayed else 200
            await self._send_text(send, status, self._bootstrap_page(root), "text/html; charset=utf-8", headers)
        else:
            await self._send_text(
                send,
                403,
                "This resource is available only through the encrypted transport.\n",
                "text/plain; charset=utf-8",
                close,
            )

    def _is_excluded(self, path: str, root: str) -> bool:
        if root:
            if not pytilpack.web.path_has_prefix(path, root):
                return False
            path = path[len(root) :] or "/"
        return any(cookie_path_matches(excluded, path) for excluded in self.exclude_paths)

    def _service_worker(self, root: str) -> str:
        if self.uninstall:
            return _static_text("uninstall-sw.js")
        script = _static_text("sw.js")
        replacements = {
            "__PYTILPACK_TRANSPORT_VERSION__": _js_string(self.protocol_version),
            "__PYTILPACK_TRANSPORT_BASE__": _js_string(root + TRANSPORT_PATH),
            "__PYTILPACK_TRANSPORT_SCOPE__": _js_string(root + "/"),
            "__PYTILPACK_TRANSPORT_EXCLUDE__": _js_string([root + path for path in self.exclude_paths]),
            "__PYTILPACK_TRANSPORT_ALLOW_CROSS_SITE__": _js_string([root + path for path in self.allow_cross_site_paths]),
        }
        for name, value in replacements.items():
            script = script.replace(name, value)
        app_script = self.service_worker_script
        if self.service_worker_script_file is not None:
            app_script = self.service_worker_script_file.read_text(encoding="utf-8")
        if app_script:
            script += "\n// ---- application script ----\n" + app_script + "\n"
        return script

    def _bootstrap_page(self, root: str) -> str:
        page = _static_text("bootstrap.html")
        page = page.replace("__PYTILPACK_TRANSPORT_SW__", _js_string(root + TRANSPORT_PATH + "/sw.js"))
        return page.replace("__PYTILPACK_TRANSPORT_SCOPE__", _js_string(root + "/"))

    async def _send_config(self, send: Send) -> None:
        key_pair = self.key_pair()
        config = {
            "version": self.protocol_version,
            "key_id": key_pair.key_id,
            "kem_id": _SUITE.kem_id,
            "kdf_id": _SUITE.kdf_id,
            "aead_id": _SUITE.aead_id,
            "public_key": base64.urlsafe_b64encode(key_pair.public_key).rstrip(b"=").decode("ascii"),
        }
        await self._send_text(send, 200, json.dumps(config), "application/json")

    async def _send_text(
        self,
        send: Send,
        status: int,
        text: str,
        content_type: str,
        extra_headers: list[tuple[bytes, bytes]] | None = None,
    ) -> None:
        body = text.encode("utf-8")
        headers = [
            (b"content-type", content_type.encode("ascii")),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"cache-control", b"no-store"),
            *(extra_headers or []),
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body, "more_body": False})

    async def _reject(self, send: Send, reason: str, extra_headers: list[tuple[bytes, bytes]] | None = None) -> None:
        await self._send_text(
            send,
            400,
            f"rejected: {reason}\n",
            "text/plain; charset=utf-8",
            [(REJECT_HEADER, reason.encode("ascii")), *(extra_headers or [])],
        )

    def _max_body_size(self) -> int | None:
        return self.get_max_body_size() if self.get_max_body_size is not None else None

    def _body_timeout(self) -> float | None:
        return self.get_body_timeout() if self.get_body_timeout is not None else None

    async def _drain(self, scope: Scope, receive: Receive) -> list[tuple[bytes, bytes]]:
        max_body_size = self._max_body_size()
        received = 0
        try:
            async with asyncio.timeout(self._body_timeout()):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect" or not message.get("more_body", False):
                        return []
                    received += len(message.get("body", b""))
                    if max_body_size is not None and received > max_body_size:
                        return _close_headers(scope)
        except TimeoutError:
            return _close_headers(scope)

    async def _handle_transport(self, scope: Scope, receive: Receive, send: Send, root: str) -> None:
        if scope["method"] != "POST":
            close = await self._drain(scope, receive)
            await self._send_text(send, 405, "method not allowed\n", "text/plain; charset=utf-8", [(b"allow", b"POST"), *close])
            return
        headers = dict(scope["headers"])
        if headers.get(VERSION_HEADER, b"").decode("latin-1") != self.protocol_version:
            close = await self._drain(scope, receive)
            await self._reject(send, "version", close)
            return
        key_pair = self.key_pair()
        decapsulator = chunked.RequestDecapsulator({key_pair.key_id: (_SUITE, key_pair.private_key)})
        max_body_size = self._max_body_size()
        received = 0
        plaintext = bytearray()
        failed = False
        disconnected = False
        too_large = False
        try:
            async with asyncio.timeout(self._body_timeout()):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        disconnected = True
                        break
                    data = message.get("body", b"")
                    received += len(data)
                    if max_body_size is not None and received > max_body_size:
                        too_large = message.get("more_body", False)
                        if not too_large:
                            await self._send_text(send, 413, "request too large\n", "text/plain; charset=utf-8")
                            return
                        break
                    if not failed:
                        try:
                            for chunk in decapsulator.feed(data):
                                plaintext += chunk
                        except chunked.FormatError:
                            failed = True
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await self._send_text(send, 408, "request timeout\n", "text/plain; charset=utf-8", _close_headers(scope))
            return
        if too_large:
            # pyfltr: allow-comment 残りの本文は読まず、接続を閉じて上限を超えた送信が接続を占めないようにする。
            await self._send_text(send, 413, "request too large\n", "text/plain; charset=utf-8", _close_headers(scope))
            return
        if disconnected:
            return
        if not failed:
            try:
                plaintext += decapsulator.finish()
            except chunked.FormatError:
                failed = True
        if failed:
            await self._reject(send, "key")
            return
        try:
            inner = bhttp.decode_request(bytes(plaintext))
        except chunked.FormatError:
            await self._send_text(send, 400, "malformed request\n", "text/plain; charset=utf-8")
            return
        inner_scope = _inner_scope(scope, inner, root, self.proxy_headers)
        if inner_scope is None:
            await self._send_text(send, 400, "invalid request\n", "text/plain; charset=utf-8")
            return
        await self._run_inner(inner_scope, inner.content, receive, send, decapsulator, root)

    async def _run_inner(
        self,
        inner_scope: Scope,
        body: bytes,
        receive: Receive,
        send: Send,
        decapsulator: chunked.RequestDecapsulator,
        root: str,
    ) -> None:
        encapsulator = decapsulator.response_encapsulator()
        body_sent = False
        started = False
        finished = False
        transport_path = root + TRANSPORT_PATH
        request_path: str = inner_scope["path"]

        async def inner_receive() -> Message:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        async def inner_send(message: Message) -> None:
            nonlocal started, finished
            if finished:
                return
            if message["type"] == "http.response.start":
                outer_headers: list[tuple[bytes, bytes]] = [
                    (b"content-type", RESPONSE_CONTENT_TYPE),
                    (b"cache-control", b"no-store"),
                ]
                inner_headers: list[tuple[bytes, bytes]] = []
                for name, value in message.get("headers", []):
                    lower = bytes(name).lower()
                    if lower == b"set-cookie":
                        outer_headers.append((b"set-cookie", _fix_cookie(bytes(value), request_path, transport_path)))
                    elif lower not in _RESPONSE_HOP_HEADERS:
                        inner_headers.append((lower, bytes(value)))
                await send({"type": "http.response.start", "status": 200, "headers": outer_headers})
                head = bhttp.encode_response_head(int(message["status"]), inner_headers)
                await send(
                    {
                        "type": "http.response.body",
                        "body": encapsulator.start() + encapsulator.seal_chunk(head),
                        "more_body": True,
                    }
                )
                started = True
            elif message["type"] == "http.response.body":
                if not started:
                    return
                data = bhttp.encode_content_chunk(bytes(message.get("body", b"")))
                if message.get("more_body", False):
                    if data:
                        await send({"type": "http.response.body", "body": encapsulator.seal_chunk(data), "more_body": True})
                else:
                    final = encapsulator.seal_final(data + bhttp.encode_response_end())
                    await send({"type": "http.response.body", "body": final, "more_body": False})
                    finished = True

        await self.app(inner_scope, inner_receive, inner_send)
        if started and not finished:
            await send(
                {"type": "http.response.body", "body": encapsulator.seal_final(bhttp.encode_response_end()), "more_body": False}
            )


def _close_headers(scope: Scope) -> list[tuple[bytes, bytes]]:
    # pyfltr: allow-comment HTTP/2以降は接続ごとのヘッダーを禁じるため、HTTP/1.xにだけ付ける。
    if scope.get("http_version", "1.1") in ("1.0", "1.1"):
        return [(b"connection", b"close")]
    return []


def _is_navigation(scope: Scope) -> bool:
    headers = {name.lower(): value for name, value in scope["headers"]}
    # pyfltr: allow-comment Chromiumはdownload属性のあるリンクの要求をService Workerへ渡さず、navigateとemptyの組で送る。
    # pyfltr: allow-comment 起動用ページを返すと、案内のHTMLが目的のファイルとして保存される。
    if headers.get(b"sec-fetch-dest", b"document") not in _NAVIGATION_DESTINATIONS:
        return False
    mode = headers.get(b"sec-fetch-mode")
    if mode is not None:
        return mode == b"navigate"
    return scope["method"] == "GET" and b"text/html" in headers.get(b"accept", b"")


def _may_be_relayed_navigation(scope: Scope) -> bool:
    return any(name.lower() == b"sec-fetch-dest" and value == b"empty" for name, value in scope["headers"])


def _is_cross_site(scope: Scope) -> bool:
    headers = {name.lower(): value for name, value in scope["headers"]}
    if headers.get(b"origin") == b"null":
        return True
    # pyfltr: allow-comment Service Workerが要求を作り直して中継すると、別サイトからの画面遷移もSec-Fetch-Siteがsame-originになる。
    if headers.get(b"sec-fetch-dest") == b"empty" and headers.get(b"sec-fetch-mode") != b"navigate":
        return True
    site = headers.get(b"sec-fetch-site")
    if site is None:
        return scope["method"] not in ("GET", "HEAD")
    return site in (b"cross-site", b"same-site")


def _inner_scope(scope: Scope, inner: bhttp.Request, root: str, proxy_headers: frozenset[bytes]) -> Scope | None:
    if not _HTTP_TOKEN.fullmatch(inner.method) or not _REQUEST_TARGET.fullmatch(inner.path):
        return None
    if any(not _HTTP_TOKEN.fullmatch(name) or re.search(rb"[\0\r\n]", value) for name, value in inner.headers):
        return None
    target = inner.path.decode("ascii")
    raw_path, _, query = target.partition("?")
    path = urllib.parse.unquote(raw_path)
    if root and not pytilpack.web.path_has_prefix(path, root):
        return None
    # pyfltr: allow-comment 受付パスのfetchが自動で付けるヘッダーより、元のリクエストの指定を優先する4種。
    inner_preferred = ({name.lower() for name, _ in inner.headers} & _INNER_PREFERRED_HEADERS) - proxy_headers
    skip_outer = _OUTER_ONLY_HEADERS | inner_preferred
    headers = [(name, value) for name, value in scope["headers"] if name.lower() not in skip_outer]
    outer_names = {name.lower() for name, _ in headers}
    ignored = outer_names | _INNER_IGNORED_HEADERS | proxy_headers
    for name, value in inner.headers:
        name = name.lower()
        if name not in ignored and not name.startswith(b"x-forwarded-"):
            headers.append((name, value))
    method = inner.method.decode("ascii").upper()
    if inner.content or method not in ("GET", "HEAD", "OPTIONS", "DELETE"):
        headers.append((b"content-length", str(len(inner.content)).encode("ascii")))
    inner_scope = dict(scope)
    inner_scope.update(
        {
            "method": method,
            "path": path,
            "raw_path": raw_path.encode("ascii"),
            "query_string": query.encode("ascii"),
            "headers": headers,
        }
    )
    return inner_scope


def _fix_cookie(value: bytes, request_path: str, transport_path: str) -> bytes:
    text = value.decode("latin-1")
    cookie_path = _cookie_path_attribute(text)
    if cookie_path is None:
        cookie_path = default_cookie_path(request_path)
        text = f"{text}; Path={cookie_path}"
    if not cookie_path_matches(cookie_path, transport_path):
        logger.warning(
            "CookieのPathが受付パスを含まないため、以後の要求で送られない。CookieのPathをURLの前置き（無ければ/）にする"
        )
    return text.encode("latin-1")
