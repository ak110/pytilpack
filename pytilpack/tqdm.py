__lazy_modules__ = ["contextlib", "io", "logging", "sys", "threading", "tqdm", "typing"]

import contextlib
import io
import logging
import sys
import threading
import typing

import tqdm


class TqdmStreamHandler(logging.StreamHandler):
    @typing.override
    def emit(self, record):
        with tqdm.tqdm.external_write_mode(file=self.stream):
            super().emit(record)


@contextlib.contextmanager
def capture(capture_stdout: bool = True, capture_stderr: bool = True):
    with (
        _capture_stream("stderr") if capture_stderr else contextlib.nullcontext(),
        _capture_stream("stdout") if capture_stdout else contextlib.nullcontext(),
    ):
        yield


_capture_lock = threading.RLock()


class _CaptureBuffer(io.StringIO):
    def __init__(self, original: typing.TextIO) -> None:
        super().__init__()
        self.original = original
        self.users = 0

    @typing.override
    def write(self, text: str, /) -> int:
        with _capture_lock:
            if self.users:
                return super().write(text)
        return self.original.write(text)


@contextlib.contextmanager
def _capture_stream(name: str):
    with _capture_lock:
        buffer = getattr(sys, name)
        if not isinstance(buffer, _CaptureBuffer):
            buffer = _CaptureBuffer(buffer)
            setattr(sys, name, buffer)
        buffer.users += 1
    try:
        yield
    finally:
        with _capture_lock:
            buffer.users -= 1
            last = buffer.users == 0
            if last:
                setattr(sys, name, buffer.original)
        if last and (text := buffer.getvalue()):
            tqdm.tqdm.write(text, end="", file=buffer.original)
