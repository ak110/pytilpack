import datetime as dt
import http.server
import ipaddress
import pathlib
import ssl
import threading
import typing

import babel.messages.mofile
import babel.messages.pofile
import cryptography.hazmat.primitives.asymmetric.ec
import cryptography.hazmat.primitives.hashes
import cryptography.hazmat.primitives.serialization
import cryptography.x509
import cryptography.x509.oid
import pytest

import pytilpack.pytest

TESTS_DIR = pathlib.Path(__file__).parent


@pytest.fixture(autouse=True, scope="session")
def _pytilpack_basetmp(tmp_path_factory: pytest.TempPathFactory) -> None:  # type: ignore[misc]
    pytilpack.pytest.register_basetmp(tmp_path_factory)


@pytest.fixture(name="locales_dir", scope="session")
def _locales_dir(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    source_dir = TESTS_DIR / "fixtures" / "locales"
    output_dir = tmp_path_factory.mktemp("locales")
    for po_path in sorted(source_dir.glob("**/*.po")):
        with po_path.open("rb") as f:
            catalog = babel.messages.pofile.read_po(f)
        mo_path = output_dir / po_path.relative_to(source_dir).with_suffix(".mo")
        mo_path.parent.mkdir(parents=True, exist_ok=True)
        with mo_path.open("wb") as f:
            babel.messages.mofile.write_mo(f, catalog)
    return output_dir


@pytest.fixture
def data_dir():
    yield TESTS_DIR / "data"


@pytest.fixture(name="self_signed_url")
def _self_signed_url(tmp_path: pathlib.Path) -> typing.Generator[str, None, None]:
    private_key = cryptography.hazmat.primitives.asymmetric.ec.generate_private_key(
        cryptography.hazmat.primitives.asymmetric.ec.SECP256R1()
    )
    name = cryptography.x509.Name([cryptography.x509.NameAttribute(cryptography.x509.oid.NameOID.COMMON_NAME, "127.0.0.1")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        cryptography.x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private_key.public_key())
        .serial_number(1)
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(
            cryptography.x509.SubjectAlternativeName([cryptography.x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(private_key, cryptography.hazmat.primitives.hashes.SHA256())
    )
    serialization = cryptography.hazmat.primitives.serialization
    pem_path = tmp_path / "self_signed.pem"
    pem_path.write_bytes(
        private_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        + cert.public_bytes(serialization.Encoding.PEM)
    )

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b"self-signed page"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem_path)
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"https://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join()
