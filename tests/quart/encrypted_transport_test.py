import asyncio
import base64
import contextlib
import json
import logging
import typing

import pytest
import quart
from cryptography.hazmat.primitives.asymmetric import ec

import pytilpack.quart
from pytilpack._encrypted_transport import bhttp, chunked, hpke, middleware

_DRAFT_SERVER_SECRET = "1c190d72acdbe4dbc69e680503bb781a932c70a12c8f3754434c67d8640d8698"
_DRAFT_KEY_CONFIG = "010020668eb21aace159803974a4c67f08b4152d29bed10735fd08f98ccdd6fe09570800080001000100010003"
_DRAFT_REQUEST = "00034745540568747470730b6578616d706c652e636f6d012f"
_DRAFT_CLIENT_SECRET = "b26d565f3f875ed480d1abced3d665159650c99174fd0b124ac4bda0c64ae324"
_DRAFT_INFO = "6d6573736167652f6268747470206368756e6b656420726571756573740001002000010001"
_DRAFT_ENCAPSULATED_REQUEST = (
    "01002000010001"
    "8811eb457e100811c40a0aa71340a1b81d804bb986f736f2f566a7199761a032"
    "1c2ad24942d4d692563012f2980c8fef437a336b9b2fc938ef77a5834f"
    "1d2e33d8fd25577afe31bd1c79d094f76b6250ae6549b473ecd950501311"
    "001c6c1395d0ef7c1022297966307b8a7f"
)
_DRAFT_RESPONSE = "0140c8"
_DRAFT_RESPONSE_NONCE = "bcce7f4cb921309ba5d62edf1769ef09"
_DRAFT_RESPONSE_KEY = "8209f78f2a1610d80c7125009b00aff0"
_DRAFT_RESPONSE_BASE_NONCE = "fead854635d2d5527d64f546"
_DRAFT_ENCAPSULATED_RESPONSE = (
    "bcce7f4cb921309ba5d62edf1769ef09"
    "1179bf1cc87fa0e2c02de4546945aa3d1e48"
    "12b348b5bd4c594c16b6170b07b475845d1f32"
    "00ed9d8a796617a5b27265f4d73247f639"
)

_A3_INFO = "4f6465206f6e2061204772656369616e2055726e"
_A3_IKM_E = "4270e54ffd08d79d5928020af4686d8f6b7d35dbe470265f1f5aa22816ce860e"
_A3_IKM_R = "668b37171f1072f3cf12ea8a236a45df23fc13b82af3609ad1e354f6ef817550"
_A3_PK_R = (
    "04fe8c19ce0905191ebc298a9245792531f26f0cece2460639e8bc39cb7f706a"
    "826a779b4cf969b8a0e539c7f62fb3d30ad6aa8f80e30f1d128aafd68a2ce72ea0"
)
_A3_SK_R = "f3ce7fdae57e1a310d87f1ebbde6f328be0a99cdbcadf4d6589cf29de4b8ffd2"
_A3_ENC = (
    "04a92719c6195d5085104f469a8b9814d5838ff72b60501e2c4466e5e67b325a"
    "c98536d7b61a1af4b78e5b7f951c0900be863c403ce65c9bfcb9382657222d18c4"
)
_A3_KEY = "868c066ef58aae6dc589b6cfdd18f97e"
_A3_BASE_NONCE = "4e0bc5018beba4bf004cca59"
_A3_EXPORTER_SECRET = "14ad94af484a7ad3ef40e9f3be99ecc6fa9036df9d4920548424df127ee0d99f"
_A3_PT = "4265617574792069732074727574682c20747275746820626561757479"
_A3_ENCRYPTIONS = [
    (0, "436f756e742d30", "5ad590bb8baa577f8619db35a36311226a896e7342a6d836d8b7bcd2f20b6c7f9076ac232e3ab2523f39513434"),
    (1, "436f756e742d31", "fa6f037b47fc21826b610172ca9637e82d6e5801eb31cbd3748271affd4ecb06646e0329cbdf3c3cd655b28e82"),
    (2, "436f756e742d32", "895cabfac50ce6c6eb02ffe6c048bf53b7f7be9a91fc559402cbc5b8dcaeb52b2ccc93e466c28fb55fed7a7fec"),
    (4, "436f756e742d34", "8787491ee8df99bc99a246c4b3216d3d57ab5076e18fa27133f520703bc70ec999dd36ce042e44f0c3169a6a8f"),
    (255, "436f756e742d323535", "2ad71c85bf3f45c6eca301426289854b31448bcf8a8ccb1deef3ebd87f60848aa53c538c30a4dac71d619ee2cd"),
    (256, "436f756e742d323536", "10f179686aa2caec1758c8e554513f16472bd0a11e2a907dde0b212cbe87d74f367f8ffe5e41cd3e9962a6afb2"),
]
_A3_EXPORTS = [
    ("", "5e9bc3d236e1911d95e65b576a8a86d478fb827e8bdfe77b741b289890490d4d"),
    ("00", "6cff87658931bda83dc857e6353efe4987a201b849658d9b047aab4cf216e796"),
    ("54657374436f6e74657874", "d8f1ea7942adbba7412c6d431c62d01371ea476b823eb697e1f6e6cae1dab85a"),
]


def _draft_pair() -> tuple[chunked.RequestEncapsulator, chunked.RequestDecapsulator, bytes]:
    suite = hpke.X25519_SHA256_AES128GCM
    server = hpke.load_private(suite, bytes.fromhex(_DRAFT_SERVER_SECRET))
    client = hpke.load_private(suite, bytes.fromhex(_DRAFT_CLIENT_SECRET))
    encapsulator = chunked.RequestEncapsulator(1, suite, hpke.serialize_public(suite, server), client)
    request = bytes.fromhex(_DRAFT_REQUEST)
    sealed = encapsulator.header + encapsulator.seal_chunk(request[:12]) + encapsulator.seal_chunk(request[12:])
    sealed += encapsulator.seal_final(b"")
    return encapsulator, chunked.RequestDecapsulator({1: (suite, server)}), sealed


def test_draft_example_request() -> None:
    suite = hpke.X25519_SHA256_AES128GCM
    server = hpke.load_private(suite, bytes.fromhex(_DRAFT_SERVER_SECRET))
    public_key = hpke.serialize_public(suite, server)
    assert bytes.fromhex(_DRAFT_KEY_CONFIG)[3:35] == public_key
    assert chunked.request_info(chunked.request_header(1, suite)) == bytes.fromhex(_DRAFT_INFO)

    _, decapsulator, sealed = _draft_pair()
    assert sealed == bytes.fromhex(_DRAFT_ENCAPSULATED_REQUEST)
    assert b"".join(decapsulator.feed(sealed)) + decapsulator.finish() == bytes.fromhex(_DRAFT_REQUEST)


def test_draft_example_response() -> None:
    encapsulator, decapsulator, sealed = _draft_pair()
    decapsulator.feed(sealed)
    decapsulator.finish()
    response_encapsulator = decapsulator.response_encapsulator(bytes.fromhex(_DRAFT_RESPONSE_NONCE))
    assert response_encapsulator.keys.key == bytes.fromhex(_DRAFT_RESPONSE_KEY)
    assert response_encapsulator.keys.nonce == bytes.fromhex(_DRAFT_RESPONSE_BASE_NONCE)
    response = bytes.fromhex(_DRAFT_RESPONSE)
    encapsulated = (
        response_encapsulator.start()
        + response_encapsulator.seal_chunk(response[:1])
        + response_encapsulator.seal_chunk(response[1:])
        + response_encapsulator.seal_final(b"")
    )
    assert encapsulated == bytes.fromhex(_DRAFT_ENCAPSULATED_RESPONSE)

    response_decapsulator = encapsulator.response_decapsulator()
    assert b"".join(response_decapsulator.feed(encapsulated)) + response_decapsulator.finish() == response


def test_rfc9180_a3_p256() -> None:
    suite = hpke.P256_SHA256_AES128GCM
    ephemeral = hpke.derive_key_pair(suite, bytes.fromhex(_A3_IKM_E))
    recipient = hpke.derive_key_pair(suite, bytes.fromhex(_A3_IKM_R))
    assert hpke.serialize_public(suite, recipient) == bytes.fromhex(_A3_PK_R)
    assert isinstance(recipient, ec.EllipticCurvePrivateKey)
    assert recipient.private_numbers().private_value == int(_A3_SK_R, 16)

    enc, sender = suite.setup_sender(bytes.fromhex(_A3_PK_R), bytes.fromhex(_A3_INFO), ephemeral)
    assert enc == bytes.fromhex(_A3_ENC)
    assert sender.key == bytes.fromhex(_A3_KEY)
    assert sender.base_nonce == bytes.fromhex(_A3_BASE_NONCE)
    assert sender.exporter_secret == bytes.fromhex(_A3_EXPORTER_SECRET)
    receiver = suite.setup_receiver(enc, recipient, bytes.fromhex(_A3_INFO))
    for seq, aad, ciphertext in _A3_ENCRYPTIONS:
        sender.seq = seq
        assert sender.seal(bytes.fromhex(aad), bytes.fromhex(_A3_PT)) == bytes.fromhex(ciphertext)
        receiver.seq = seq
        assert receiver.open(bytes.fromhex(aad), bytes.fromhex(ciphertext)) == bytes.fromhex(_A3_PT)
    for context, value in _A3_EXPORTS:
        assert sender.export(bytes.fromhex(context), 32) == bytes.fromhex(value)


def _p256_exchange(chunks: list[bytes]) -> tuple[chunked.RequestEncapsulator, bytes]:
    suite = hpke.P256_SHA256_AES128GCM
    server = hpke.derive_key_pair(suite, b"server")
    encapsulator = chunked.RequestEncapsulator(7, suite, hpke.serialize_public(suite, server))
    decapsulator = chunked.RequestDecapsulator({7: (suite, server)})
    decapsulator.feed(encapsulator.header + encapsulator.seal_final(b"request"))
    decapsulator.finish()
    response = decapsulator.response_encapsulator()
    sealed = response.start() + b"".join(response.seal_chunk(chunk) for chunk in chunks) + response.seal_final(b"end")
    return encapsulator, sealed


def _open_response(encapsulator: chunked.RequestEncapsulator, data: bytes) -> bytes:
    decapsulator = encapsulator.response_decapsulator()
    return b"".join(decapsulator.feed(data)) + decapsulator.finish()


def test_response_bound_to_request() -> None:
    encapsulator, sealed = _p256_exchange([b"a", b"b"])
    assert _open_response(encapsulator, sealed) == b"abend"
    other, _ = _p256_exchange([b"a"])
    with pytest.raises(chunked.FormatError):
        _open_response(other, sealed)


def test_response_chunk_nonces_and_limit() -> None:
    suite = hpke.P256_SHA256_AES128GCM
    server = hpke.derive_key_pair(suite, b"server")
    encapsulator = chunked.RequestEncapsulator(7, suite, hpke.serialize_public(suite, server))
    decapsulator = chunked.RequestDecapsulator({7: (suite, server)})
    decapsulator.feed(encapsulator.header + encapsulator.seal_final(b"x"))
    decapsulator.finish()
    response = decapsulator.response_encapsulator()
    counter = chunked.ResponseCounter(suite, response.keys)
    nonces = {counter.next_nonce() for _ in range(100)}
    assert len(nonces) == 100
    assert response.seal_chunk(b"same") != response.seal_chunk(b"same")
    response.counter = 1 << 96
    with pytest.raises(chunked.FormatError):
        response.seal_chunk(b"x")
    context = hpke.Context(suite=suite, key=b"\x00" * 16, base_nonce=b"\x00" * 12, exporter_secret=b"", seq=(1 << 96) - 1)
    with pytest.raises(hpke.HPKEError):
        context.seal(b"", b"x")


def _frames(data: bytes) -> tuple[bytes, list[bytes], bytes]:
    nonce, rest = data[:16], data[16:]
    frames: list[bytes] = []
    offset = 0
    while True:
        length, next_offset = chunked.decode_varint(rest, offset) or (0, 0)
        if length == 0:
            return nonce, frames, rest[offset:]
        frames.append(rest[offset : next_offset + length])
        offset = next_offset + length


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda n, f, last: n + f[0][:-1] + bytes([f[0][-1] ^ 1]) + f[1] + last, id="tamper"),
        pytest.param(lambda n, f, last: n + f[0] + f[1], id="missing-final"),
        pytest.param(lambda n, f, last: n + f[1] + f[0] + last, id="reorder"),
        pytest.param(lambda n, f, last: n + f[0] + last, id="drop-chunk"),
        pytest.param(lambda n, f, last: n + f[0] + f[1] + last[:-1], id="truncate-final"),
        pytest.param(lambda n, f, last: n + f[0] + f[1] + b"\x00" + f[1][1:], id="non-final-as-final"),
    ],
)
def test_response_tampering_detected(mutate) -> None:
    encapsulator, sealed = _p256_exchange([b"first", b"second"])
    nonce, frames, last = _frames(sealed)
    assert len(frames) == 2
    with pytest.raises(chunked.FormatError):
        _open_response(encapsulator, mutate(nonce, frames, last))


def test_response_wrong_key() -> None:
    suite = hpke.P256_SHA256_AES128GCM
    server = hpke.derive_key_pair(suite, b"server")
    other = hpke.derive_key_pair(suite, b"other")
    encapsulator = chunked.RequestEncapsulator(7, suite, hpke.serialize_public(suite, server))
    decapsulator = chunked.RequestDecapsulator({7: (suite, other)})
    with pytest.raises(chunked.FormatError):
        decapsulator.feed(encapsulator.header + encapsulator.seal_chunk(b"data"))


def test_bhttp_rfc9292_examples() -> None:
    known = bytes.fromhex(
        "0003474554056874747073000a2f68656c6c6f2e747874406c0a757365722d6167656e74346375726c2f372e31362e33"
        "206c69626375726c2f372e31362e33204f70656e53534c2f302e392e376c207a6c69622f312e322e3304686f73740f77"
        "77772e6578616d706c652e636f6d0f6163636570742d6c616e677561676506656e2c206d690000"
    )
    request = bhttp.decode_request(known)
    assert request.method == b"GET"
    assert request.path == b"/hello.txt"
    assert request.headers[1] == (b"host", b"www.example.com")
    assert bhttp.encode_request(request) == known
    assert bhttp.decode_request(known[:-2]) == request
    indeterminate = b"\x02" + known[1:].replace(bytes.fromhex("406c0a"), bytes.fromhex("0a"), 1)[:-2] + b"\x00" * 12
    assert bhttp.decode_request(indeterminate) == request

    head = bhttp.encode_response_head(200, [(b"Content-Type", b"text/plain")])
    body = bhttp.encode_content_chunk(b"Hello") + bhttp.encode_content_chunk(b"") + bhttp.encode_content_chunk(b" World")
    response = bhttp.decode_response(head + body + bhttp.encode_response_end())
    assert response == bhttp.Response(status=200, headers=[(b"content-type", b"text/plain")], content=b"Hello World")


def _make_app(secret: str | None = "secret-for-test", **kwargs) -> tuple[quart.Quart, pytilpack.quart.EncryptedTransport, list]:
    app = quart.Quart(__name__)
    app.secret_key = secret
    calls: list = []

    @app.route("/echo", methods=["GET", "POST"])
    async def echo():
        calls.append(quart.request.path)
        form = await quart.request.form
        return {
            "path": quart.request.path,
            "query": quart.request.args.get("q"),
            "form": form.get("x"),
            "header": quart.request.headers.get("X-Test"),
            "referer": quart.request.headers.get("Referer"),
        }

    @app.route("/login")
    async def login():
        response = await quart.make_response("ok")
        response.headers.add("Set-Cookie", "a=1")
        response.headers.add("Set-Cookie", "b=2; Path=/account")
        return response

    transport = pytilpack.quart.EncryptedTransport(app, **kwargs)
    app.asgi_app = transport  # type: ignore[method-assign]
    return app, transport, calls


async def _post_encrypted(
    client_app: quart.Quart,
    server_config: dict,
    request: bhttp.Request,
    version: str = middleware.PROTOCOL_VERSION,
    outer_headers: dict[str, str] | None = None,
):
    public_key = base64.urlsafe_b64decode(server_config["public_key"] + "==")
    encapsulator = chunked.RequestEncapsulator(server_config["key_id"], hpke.P256_SHA256_AES128GCM, public_key)
    body = encapsulator.header + encapsulator.seal_chunk(bhttp.encode_request(request)) + encapsulator.seal_final(b"")
    response = await client_app.test_client().post(
        "/__transport",
        data=body,
        headers={
            "Content-Type": "message/ohttp-chunked-req",
            "X-Transport-Version": version,
            "Cookie": "s=1",
            **(outer_headers or {}),
        },
    )
    return encapsulator, response


def _request(path: bytes, method: bytes = b"GET", content: bytes = b"", headers=None) -> bhttp.Request:
    return bhttp.Request(
        method=method, scheme=b"https", authority=b"localhost", path=path, headers=headers or [], content=content
    )


@pytest.mark.asyncio
async def test_same_secret_between_instances() -> None:
    app_a, _, _ = _make_app()
    app_b, _, calls_b = _make_app()
    config = await (await app_a.test_client().get("/__transport/config")).get_json()
    request = _request(
        b"/echo?q=query",
        b"POST",
        b"x=form",
        [(b"content-type", b"application/x-www-form-urlencoded"), (b"x-test", b"header")],
    )
    encapsulator, response = await _post_encrypted(app_b, config, request)
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "message/ohttp-chunked-res"
    inner = bhttp.decode_response(_open_response(encapsulator, typing.cast(bytes, await response.get_data())))
    assert inner.status == 200
    assert inner.content == b'{"form":"form","header":"header","path":"/echo","query":"query","referer":null}\n'
    assert calls_b == ["/echo"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("inner_headers", "expected"),
    [([(b"referer", b"https://localhost/page?q=1")], "https://localhost/page?q=1"), ([], None)],
)
async def test_referer_from_envelope_only(inner_headers: list, expected: str | None) -> None:
    app, _, _ = _make_app()
    config = await (await app.test_client().get("/__transport/config")).get_json()
    encapsulator, response = await _post_encrypted(
        app, config, _request(b"/echo", headers=inner_headers), outer_headers={"Referer": "https://localhost/__transport/sw.js"}
    )
    inner = bhttp.decode_response(_open_response(encapsulator, typing.cast(bytes, await response.get_data())))
    assert json.loads(inner.content)["referer"] == expected


@pytest.mark.parametrize(("outer", "inner"), [(True, False), (True, True), (False, True)])
@pytest.mark.asyncio
async def test_proxy_headers(outer: bool, inner: bool) -> None:
    app, _, _ = _make_app(proxy_headers=["X-Auth-User"])
    app.asgi_app = pytilpack.quart.ProxyFix(app)  # type: ignore[method-assign]
    trusted = {
        "X-Forwarded-User": "alice",
        "X-Forwarded-For": "203.0.113.5",
        "X-Real-IP": "203.0.113.5",
        "Forwarded": "for=203.0.113.5",
        "X-Auth-User": "alice",
    }
    outer_headers: dict[str, str] = {**trusted, "X-Identity": "alice"} if outer else {}
    ordinary = {
        "Content-Type": "application/json",
        "Authorization": "Bearer test",
        "X-Requested-With": "fetch",
        "Accept": "text/markdown",
    }

    @app.get("/headers")
    async def headers():
        return {name: quart.request.headers.getlist(name) for name in trusted | ordinary | outer_headers}

    fields = [(name.encode(), value.encode()) for name, value in ordinary.items()]
    if inner:
        fields.extend((name.swapcase().encode(), b"admin") for name in trusted | outer_headers)
    config = await (await app.test_client().get("/__transport/config")).get_json()
    encapsulator, response = await _post_encrypted(
        app, config, _request(b"/headers", headers=fields), outer_headers={"Accept": "*/*", **outer_headers}
    )
    result = bhttp.decode_response(_open_response(encapsulator, typing.cast(bytes, await response.get_data())))
    expected: dict[str, list[str]] = {name: [] for name in trusted}
    assert json.loads(result.content) == expected | {name: [value] for name, value in (outer_headers | ordinary).items()}


@pytest.mark.parametrize("protect_auth", [False, True])
@pytest.mark.asyncio
async def test_inner_preferred_headers_and_proxy_headers_override(protect_auth: bool) -> None:
    proxy_headers = ["X-Auth-User", "Authorization"] if protect_auth else ["X-Auth-User"]
    app, _, _ = _make_app(proxy_headers=proxy_headers)
    names = ("Accept", "Authorization", "Accept-Language", "Cache-Control", "X-Identity", "X-Auth-User")

    @app.get("/headers")
    async def headers():
        return {name: quart.request.headers.getlist(name) for name in names}

    outer_headers = {
        "Accept": "*/*",
        "Authorization": "Basic proxy",
        "Accept-Language": "en-US",
        "Cache-Control": "no-cache",
        "X-Identity": "outer-user",
        "X-Auth-User": "alice",
    }
    inner_headers = [
        (b"accept", b"application/json"),
        (b"authorization", b"Bearer app-token"),
        (b"accept-language", b"ja"),
        (b"cache-control", b"max-age=60"),
        (b"x-identity", b"inner-user"),
        (b"x-auth-user", b"admin"),
    ]
    config = await (await app.test_client().get("/__transport/config")).get_json()
    encapsulator, response = await _post_encrypted(
        app, config, _request(b"/headers", headers=inner_headers), outer_headers=outer_headers
    )
    result = json.loads(
        bhttp.decode_response(_open_response(encapsulator, typing.cast(bytes, await response.get_data()))).content
    )
    assert result == {
        "Accept": ["application/json"],
        "Authorization": ["Basic proxy"] if protect_auth else ["Bearer app-token"],
        "Accept-Language": ["ja"],
        "Cache-Control": ["max-age=60"],
        "X-Identity": ["outer-user"],
        "X-Auth-User": ["alice"],
    }


@pytest.mark.asyncio
async def test_rejects_without_calling_app() -> None:
    app, _, calls = _make_app()
    config = await (await app.test_client().get("/__transport/config")).get_json()
    other_app, _, _ = _make_app(secret="another-secret")
    other_config = await (await other_app.test_client().get("/__transport/config")).get_json()

    _, response = await _post_encrypted(app, {**other_config, "key_id": config["key_id"]}, _request(b"/echo"))
    assert response.status_code == 400
    assert response.headers["X-Transport-Reject"] == "key"

    _, response = await _post_encrypted(app, config, _request(b"/echo"), version="0")
    assert response.status_code == 400
    assert response.headers["X-Transport-Reject"] == "version"
    assert not calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "request_",
    [
        pytest.param(_request(b"/echo", method=b"\xff"), id="method-non-ascii"),
        pytest.param(_request(b"/echo", method=b""), id="method-empty"),
        pytest.param(_request(b"/echo", method=b"GET /x"), id="method-space"),
        pytest.param(_request(b"/echo", method=b"GET\n"), id="method-newline"),
        pytest.param(_request(b"echo"), id="path-relative"),
        pytest.param(_request(b"/echo\n"), id="path-newline"),
        pytest.param(_request(b"/echo?q=\xff"), id="query-non-ascii"),
        pytest.param(_request(b"/echo", headers=[(b"", b"a")]), id="header-name-empty"),
        pytest.param(_request(b"/echo", headers=[(b"x-\xff", b"a")]), id="header-name-non-ascii"),
        pytest.param(_request(b"/echo", headers=[(b"x-test", b"a\r\nb: c")]), id="header-value-newline"),
        pytest.param(_request(b"/echo", headers=[(b"x-test", b"a\0")]), id="header-value-nul"),
    ],
)
async def test_invalid_inner_request_rejected(request_: bhttp.Request) -> None:
    app, transport, _ = _make_app()
    config = await (await app.test_client().get("/__transport/config")).get_json()
    called = False

    async def inner_app(*_: typing.Any) -> None:
        nonlocal called
        called = True

    transport.app = inner_app
    _, response = await _post_encrypted(app, config, request_)
    assert response.status_code == 400
    assert not called


@pytest.mark.asyncio
async def test_set_cookie_path(caplog: pytest.LogCaptureFixture) -> None:
    app, _, _ = _make_app()
    config = await (await app.test_client().get("/__transport/config")).get_json()
    with caplog.at_level(logging.WARNING, logger="pytilpack._encrypted_transport.middleware"):
        encapsulator, response = await _post_encrypted(app, config, _request(b"/login"))
    assert response.headers.getlist("Set-Cookie") == ["a=1; Path=/", "b=2; Path=/account"]
    inner = bhttp.decode_response(_open_response(encapsulator, typing.cast(bytes, await response.get_data())))
    assert all(name != b"set-cookie" for name, _ in inner.headers)
    assert len(caplog.records) == 1
    assert "CookieのPath" in caplog.records[0].getMessage()
    assert "'b'" not in caplog.text
    assert "/account" not in caplog.text


@pytest.mark.asyncio
async def test_plain_requests_not_passed_to_app() -> None:
    app, _, calls = _make_app(exclude_paths=["/health"])

    @app.route("/health")
    async def health():
        return "healthy"

    client = app.test_client()
    response = await client.get("/echo?q=MARK", headers={"Sec-Fetch-Mode": "navigate"})
    assert response.status_code == 200
    page = await response.get_data(as_text=True)
    assert "serviceWorker" in page
    assert "MARK" not in page
    response = await client.post("/echo", form={"x": "MARK"}, headers={"Sec-Fetch-Mode": "cors"})
    assert response.status_code == 403
    assert not calls
    assert await (await client.get("/health")).get_data(as_text=True) == "healthy"

    response = await client.get("/__transport/sw.js")
    assert response.headers["Service-Worker-Allowed"] == "/"
    assert '"/__transport"' in await response.get_data(as_text=True)


@pytest.mark.parametrize("path", ["/app", "/app/"])
@pytest.mark.asyncio
async def test_excluded_root(path: str) -> None:
    app, _, _ = _make_app(exclude_paths=["/"])

    @app.get("/")
    async def index():
        return "root"

    client = app.test_client()
    response = await client.get(path, root_path="/app")
    assert await response.get_data(as_text=True) == "root"
    assert (await client.get("/apple", root_path="/app")).status_code == 403


@pytest.mark.asyncio
async def test_uninstall_mode() -> None:
    app, _, calls = _make_app(secret=None, uninstall=True)

    @app.get("/")
    async def index():
        return "root"

    client = app.test_client()
    assert await (await client.get("/")).get_data(as_text=True) == "root"
    response = await client.get("/echo", headers={"Sec-Fetch-Mode": "navigate"})
    assert (await response.get_json())["path"] == "/echo"
    assert calls == ["/echo"]
    worker = await client.get("/__transport/sw.js")
    assert worker.status_code == 200
    assert "unregister" in await worker.get_data(as_text=True)


@pytest.mark.asyncio
async def test_service_worker_script() -> None:
    app, _, _ = _make_app(service_worker_script="self.addEventListener('push', () => {});")
    script = await (await app.test_client().get("/__transport/sw.js")).get_data(as_text=True)
    assert script.index('addEventListener("fetch"') < script.index("self.addEventListener('push', () => {});")
    with pytest.raises(ValueError):
        _make_app(service_worker_script="a", service_worker_script_file="b")


def test_paths_must_be_absolute() -> None:
    with pytest.raises(ValueError, match="exclude_paths"):
        _make_app(exclude_paths=["callback"])
    with pytest.raises(ValueError, match="allow_cross_site_paths"):
        _make_app(allow_cross_site_paths=["callback"])


@pytest.mark.asyncio
async def test_secret_key_required() -> None:
    app, transport, calls = _make_app(secret=None)
    with pytest.raises(RuntimeError, match="secret_key"):
        transport.key_pair()
    with pytest.raises(RuntimeError, match="secret_key"):
        await app.test_client().get("/echo", headers={"Sec-Fetch-Mode": "navigate"})
    assert not calls


@pytest.mark.parametrize(
    "request_path,expected",
    [("/login", "/"), ("/app/login", "/app"), ("/account/login", "/account"), ("", "/"), ("/", "/")],
)
def test_default_cookie_path(request_path: str, expected: str) -> None:
    assert middleware.default_cookie_path(request_path) == expected


@pytest.mark.parametrize(
    "cookie_path,request_path,expected",
    [
        ("/", "/__transport", True),
        ("/app", "/app/__transport", True),
        ("/app/", "/app/__transport", True),
        ("/account", "/__transport", False),
        ("/ap", "/app/__transport", False),
    ],
)
def test_cookie_path_matches(cookie_path: str, request_path: str, expected: bool) -> None:
    assert middleware.cookie_path_matches(cookie_path, request_path) is expected


async def _read_until_closed(reader: asyncio.StreamReader) -> bytes:
    data = b""
    with contextlib.suppress(ConnectionResetError):
        while chunk := await reader.read(65536):
            data += chunk
    return data


async def _send_slow_body(writer: asyncio.StreamWriter, chunk: bytes, interval: float) -> None:
    with contextlib.suppress(ConnectionError):
        while True:
            writer.write(chunk)
            await writer.drain()
            await asyncio.sleep(interval)


@contextlib.asynccontextmanager
async def _raw_post(app: quart.Quart, path: str, content_length: int, chunk: bytes, interval: float):
    async with pytilpack.quart.run(app, host="localhost", port=0) as port:
        reader, writer = await asyncio.open_connection("localhost", port)
        writer.write(
            f"POST {path} HTTP/1.1\r\nHost: localhost\r\nContent-Type: message/ohttp-chunked-req\r\n"
            f"X-Transport-Version: {middleware.PROTOCOL_VERSION}\r\nContent-Length: {content_length}\r\n\r\n".encode()
        )
        sender = asyncio.create_task(_send_slow_body(writer, chunk, interval))
        try:
            yield reader
        finally:
            sender.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sender
            writer.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/__transport", "/echo"])
async def test_slow_body_times_out(path: str) -> None:
    app, _, calls = _make_app(exclude_paths=["/_pytilpack_quart_dummy"])
    app.config["BODY_TIMEOUT"] = 0.5
    async with _raw_post(app, path, 1024 * 1024, b"x", 0.1) as reader:
        async with asyncio.timeout(10):
            response = await _read_until_closed(reader)
    assert response.startswith(b"HTTP/1.1 408 ") if path == "/__transport" else response.startswith(b"HTTP/1.1 403 ")
    assert b"connection: close" in response.lower()
    assert not calls


@pytest.mark.asyncio
async def test_too_large_body_closes_connection() -> None:
    app, _, calls = _make_app(exclude_paths=["/_pytilpack_quart_dummy"])
    app.config["MAX_CONTENT_LENGTH"] = 1024
    async with _raw_post(app, "/__transport", 1024 * 1024 * 1024, b"x" * 65536, 0.01) as reader:
        async with asyncio.timeout(10):
            response = await _read_until_closed(reader)
    assert response.startswith(b"HTTP/1.1 413 ")
    assert b"connection: close" in response.lower()
    assert not calls
