__lazy_modules__ = ["fcntl", "msvcrt", "os", "pathlib", "pytilpack.functools", "secrets", "sys", "threading", "typing"]

import os
import pathlib
import secrets
import sys
import threading
import typing

import pytilpack.functools

if sys.platform == "win32":
    import msvcrt  # pylint: disable=import-error
else:
    import fcntl

_lock = threading.Lock()


@pytilpack.functools.retry(includes=[OSError])
def generate_secret_key(cache_path: str | pathlib.Path, nbytes: int | None = None) -> bytes:
    cache_path = pathlib.Path(cache_path)

    with _lock:
        cache_path.parent.mkdir(parents=True, exist_ok=True)

        def opener(path: str, flags: int) -> int:
            return os.open(path, flags | os.O_CREAT, 0o600)

        with open(cache_path, "r+b", opener=opener) as secret:
            _lock_file(secret)
            try:
                secret_key = secret.read()
                if not secret_key:
                    secret_key = secrets.token_bytes(nbytes)
                    secret.seek(0)
                    secret.truncate()
                    secret.write(secret_key)
                    secret.flush()
                return secret_key
            finally:
                _unlock_file(secret)


def _lock_file(file: typing.BinaryIO) -> None:
    if sys.platform == "win32":
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
    else:
        fcntl.flock(file.fileno(), fcntl.LOCK_EX)


def _unlock_file(file: typing.BinaryIO) -> None:
    if sys.platform == "win32":
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(file.fileno(), fcntl.LOCK_UN)
