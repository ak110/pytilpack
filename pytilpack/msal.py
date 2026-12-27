__lazy_modules__ = [
    "azure.core",
    "azure.core.credentials",
    "binascii",
    "cryptography",
    "cryptography.hazmat.backends",
    "cryptography.hazmat.primitives.hashes",
    "cryptography.x509",
    "datetime",
    "msal",
    "os",
    "pathlib",
    "secrets",
    "stat",
    "sys",
    "threading",
]

import binascii
import datetime as dt
import os
import pathlib
import secrets
import stat
import sys
import threading

import azure.core
import azure.core.credentials
import cryptography
import cryptography.hazmat.backends
import cryptography.hazmat.primitives.hashes
import cryptography.x509
import msal


def load_pem_certificate(certificate_path: pathlib.Path | str) -> dict:
    return load_pem_certificate_data(pathlib.Path(certificate_path).read_bytes())


def load_pem_certificate_data(certificate_data: bytes) -> dict:
    cert = cryptography.x509.load_pem_x509_certificate(certificate_data, cryptography.hazmat.backends.default_backend())
    # Azure AD証明書認証ではSHA-1フィンガープリントをthumbprintとして要求する仕様のため、
    # SHA-1を使用する（セキュリティ上の選択ではなくAzure APIの要件）。
    fingerprint = cert.fingerprint(cryptography.hazmat.primitives.hashes.SHA1())
    return {
        "private_key": certificate_data,
        "thumbprint": binascii.hexlify(fingerprint).decode("utf-8"),
    }


class SimpleTokenCredential(azure.core.credentials.TokenCredential):
    def __init__(self, access_token: str, expires_in: int):
        self.access_token = access_token
        self.expires: dt.datetime = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=expires_in)
        self.expires_on: int = int(self.expires.timestamp())

    def get_token(self, *args, **kwargs) -> azure.core.credentials.AccessToken:
        del args, kwargs
        return azure.core.credentials.AccessToken(self.access_token, self.expires_on)


_file_token_cache_lock = threading.Lock()


class FileTokenCache:
    def __init__(self, cache_path: pathlib.Path | str):
        self.cache_path = pathlib.Path(cache_path)
        self.cache = msal.SerializableTokenCache()
        with _file_token_cache_lock:
            if self.cache_path.exists():
                self.cache.deserialize(self.cache_path.read_text("utf-8", errors="replace"))

    def get(self) -> msal.SerializableTokenCache:
        return self.cache

    def save(self) -> None:
        with _file_token_cache_lock:
            if self.cache.has_state_changed:
                try:
                    data = self.cache.serialize().encode("utf-8", errors="replace")
                    target_path = self.cache_path.resolve()
                    existing_stat: os.stat_result | None = None
                    if sys.platform != "win32":
                        try:
                            st = target_path.stat()
                        except FileNotFoundError:
                            pass
                        else:
                            if stat.S_ISREG(st.st_mode):
                                existing_stat = st
                    temp_path = target_path.with_name(f".{target_path.name}.{secrets.token_hex(8)}.tmp")
                    fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
                    try:
                        with os.fdopen(fd, "wb") as file:
                            file.write(data)
                            if sys.platform != "win32" and existing_stat is not None:
                                mode = stat.S_IMODE(existing_stat.st_mode)
                                if existing_stat.st_gid != os.fstat(file.fileno()).st_gid:
                                    try:
                                        os.fchown(file.fileno(), -1, existing_stat.st_gid)
                                    except PermissionError:
                                        mode &= ~stat.S_IRWXG
                                os.fchmod(file.fileno(), mode)
                        os.replace(temp_path, target_path)
                    except BaseException:
                        temp_path.unlink(missing_ok=True)
                        raise
                except BaseException:
                    self.cache.has_state_changed = True
                    raise
