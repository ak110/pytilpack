__lazy_modules__ = [
    "contextlib",
    "contextvars",
    "datetime",
    "hashlib",
    "io",
    "json",
    "logging",
    "logging.handlers",
    "pathlib",
    "pytilpack.python",
    "re",
    "threading",
    "time",
    "typing",
    "uuid",
]

# pylint: disable=redefined-builtin

import contextlib
import contextvars
import datetime as dt
import hashlib
import io
import json
import logging
import logging.handlers
import pathlib
import re
import threading
import time
import typing
import uuid

import pytilpack.python

_logger = logging.getLogger(__name__)


def _json_default(o: typing.Any) -> typing.Any:
    if isinstance(o, dt.datetime):
        return o.isoformat(timespec="milliseconds")
    if isinstance(o, dt.date):
        return o.isoformat()
    if isinstance(o, dt.time):
        return o.isoformat(timespec="milliseconds")
    if isinstance(o, pathlib.Path):
        return str(o)
    if hasattr(o, "__dict__"):
        return o.__dict__
    return str(o)


_exception_history_lock = threading.Lock()
_exception_history: dict[str, tuple[dt.datetime, int]] = {}


def clear_exception_history() -> None:
    with _exception_history_lock:
        _exception_history.clear()


_DEFAULT_FORMAT = "%(asctime)s [%(levelname)-5s] %(name)s: %(message)s"


class _LocalFormatter(logging.Formatter):
    @typing.override
    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        return dt.datetime.fromtimestamp(record.created, dt.UTC).astimezone().isoformat(timespec="milliseconds")


def _formatter(format: str) -> logging.Formatter:
    return _LocalFormatter(format) if format == _DEFAULT_FORMAT else logging.Formatter(format)


def _configure_handler(handler: logging.Handler, level: int | None, format: str | None) -> logging.Handler:
    try:
        if level is not None:
            handler.setLevel(level)
        if format is not None:
            handler.setFormatter(_formatter(format))
    except BaseException:
        handler.close()
        raise
    return handler


def stream_handler(
    stream: io.TextIOBase | None = None,
    level: int | None = logging.INFO,
    format: str | None = _DEFAULT_FORMAT,
) -> logging.Handler:
    handler = logging.StreamHandler(stream)
    return _configure_handler(handler, level, format)


def file_handler(
    log_path: str | pathlib.Path,
    mode: str = "w",
    encoding: str = "utf-8",
    level: int | None = logging.DEBUG,
    format: str | None = _DEFAULT_FORMAT,
    max_bytes: int | None = None,
    when: str | None = None,
    backup_count: int = 5,
) -> logging.Handler:
    if max_bytes is not None and when is not None:
        raise AssertionError("max_bytesとwhenは同時に指定できません。")
    log_path = pathlib.Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler: logging.Handler
    if max_bytes is not None:
        handler = logging.handlers.RotatingFileHandler(
            log_path, mode=mode, encoding=encoding, maxBytes=max_bytes, backupCount=backup_count
        )
    elif when is not None:
        handler = logging.handlers.TimedRotatingFileHandler(log_path, when=when, backupCount=backup_count, encoding=encoding)
    else:
        handler = logging.FileHandler(log_path, mode=mode, encoding=encoding)
    return _configure_handler(handler, level, format)


def multiprocess_file_handler(
    log_path: str | pathlib.Path,
    max_bytes: int,
    backup_count: int = 5,
    encoding: str = "utf-8",
    level: int | None = logging.DEBUG,
    format: str | None = _DEFAULT_FORMAT,
) -> logging.Handler:
    try:
        import filelock  # pylint: disable=import-outside-toplevel
    except ImportError as e:
        raise ImportError(
            "multiprocess_file_handlerにはfilelockが必要です。`pip install pytilpack2[logging]`で導入してください。"
        ) from e
    log_path = pathlib.Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = _MultiprocessRotatingFileHandler(
        log_path,
        filelock.FileLock,
        max_bytes=max_bytes,
        backup_count=backup_count,
        encoding=encoding,
    )
    return _configure_handler(handler, level, format)


# Windowsでは開いているファイルを移動できないため、ロックの内側でだけログ本体を開き、解放前に閉じる。
class _MultiprocessRotatingFileHandler(logging.handlers.RotatingFileHandler):
    def __init__(
        self,
        log_path: pathlib.Path,
        lock_factory: typing.Callable[[str], contextlib.AbstractContextManager[typing.Any]],
        max_bytes: int,
        backup_count: int,
        encoding: str,
    ) -> None:
        super().__init__(log_path, mode="a", maxBytes=max_bytes, backupCount=backup_count, encoding=encoding, delay=True)
        self.process_lock = lock_factory(f"{self.baseFilename}.lock")

    def emit(self, record: logging.LogRecord) -> None:
        with self.process_lock:
            try:
                super().emit(record)
            finally:
                self._close_stream()

    def _close_stream(self) -> None:
        if self.stream is not None:
            stream, self.stream = self.stream, None
            stream.close()


@contextlib.contextmanager
def timer(name: str, logger: logging.Logger | None = None):
    start_time = time.perf_counter()
    completed = False
    try:
        yield
        completed = True
    finally:
        elapsed = time.perf_counter() - start_time
        if logger is None:
            logger = _logger
        if completed:
            logger.info(f"[{name}] done in {elapsed:.0f} s")
        else:
            logger.warning(f"[{name}] failed in {elapsed:.0f} s. The exception was re-raised; see its traceback for the cause.")


def exception_with_dedup(
    logger: logging.Logger,
    exc: BaseException | str,
    msg: str = "Unhandled exception occurred",
    dedup_window: dt.timedelta | None = None,
    dedup_count: int | None = None,
    now: dt.datetime | None = None,
) -> None:
    if dedup_window is None and dedup_count is None:
        dedup_window = dt.timedelta(days=1)
    if now is None:
        now = dt.datetime.now()

    is_exception = isinstance(exc, BaseException)
    parts = (
        ["exception", f"{type(exc).__module__}.{type(exc).__qualname__}", str(exc), msg]
        if is_exception
        else ["str", str(exc), msg]
    )
    raw = json.dumps([now.utcoffset() is None, *parts])
    fingerprint = hashlib.sha256(raw.encode("utf-8")).hexdigest()

    with _exception_history_lock:
        last = _exception_history.get(fingerprint)
        if last is None:
            should_warn = True
            count = 0
        else:
            last_seen, count = last
            now = max(last_seen, now)
            count += 1
            time_expired = dedup_window is not None and (now - last_seen) >= dedup_window
            count_expired = dedup_count is not None and count >= dedup_count
            should_warn = time_expired or count_expired
        _exception_history[fingerprint] = (now, 0 if should_warn else count)

    if is_exception:
        msg = f"{msg} ({type(exc).__name__})"
    if should_warn:
        logger.warning(msg)
    else:
        logger.info(msg)


_current_context_id: contextvars.ContextVar[str] = contextvars.ContextVar("_current_context_id", default="")


@contextlib.asynccontextmanager
async def capture_context(
    target_logger: logging.Logger,
    formatter: logging.Formatter,
    level: int = logging.INFO,
) -> typing.AsyncGenerator[typing.Callable[[], str], None]:
    context_id: str = str(uuid.uuid4())
    token = _current_context_id.set(context_id)
    try:
        with io.StringIO() as buffer, contextlib.closing(logging.StreamHandler(buffer)) as handler:
            handler.setFormatter(formatter)
            handler.setLevel(level)
            handler.addFilter(ContextFilter(context_id))
            target_logger.addHandler(handler)
            try:
                yield buffer.getvalue
            finally:
                target_logger.removeHandler(handler)
    finally:
        _current_context_id.reset(token)


class ContextFilter(logging.Filter):
    def __init__(self, target_id: str) -> None:
        super().__init__()
        self.target_id = target_id

    def filter(self, record: logging.LogRecord) -> bool:
        del record  # noqa
        return _current_context_id.get("") == self.target_id


def jsonify(
    data: typing.Any, indent: int | None = None, truncate: bool = True, model_dump_kwargs: dict[str, typing.Any] | None = None
) -> str:
    if model_dump_kwargs is None:
        model_dump_kwargs = {}
    try:
        if truncate:
            data = truncate_values(data, bytes_to_str=True, model_dump_kwargs=model_dump_kwargs)
        else:
            data = pytilpack.python.pydantic_to_dict(data, **model_dump_kwargs)

        separators = None if indent is not None else (",", ":")
        result = json.dumps(data, ensure_ascii=False, indent=indent, separators=separators, default=_json_default)
    except Exception:
        _logger.warning("jsonify失敗。repr()の文字列を返して処理を続ける（対応不要）")
        return repr(data)

    if indent is None:
        return result.replace("\x85", r"\u0085").replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")
    return result


def truncate_values(
    data: typing.Any,
    max_str_len: int = 100,
    max_bytes_len: int = 100,
    bytes_to_str: bool = False,
    model_dump_kwargs: dict[str, typing.Any] | None = None,
    max_num_list_len: int = 3,
) -> typing.Any:
    if model_dump_kwargs is None:
        model_dump_kwargs = {}
    data = pytilpack.python.pydantic_to_dict(data, **model_dump_kwargs)

    if isinstance(data, str):
        if len(data) > max_str_len:
            return data[:max_str_len] + "..."
        return data
    if isinstance(data, bytes):
        if bytes_to_str:
            decoded = data.decode("utf-8", errors="replace")
            if len(decoded) > max_str_len:
                return decoded[:max_str_len] + "..."
            return decoded
        else:
            if len(data) > max_bytes_len:
                return data[:max_bytes_len] + b"..."
            return data
    if isinstance(data, dict):
        return {
            truncate_values(k, max_str_len, max_bytes_len, bytes_to_str, model_dump_kwargs, max_num_list_len): truncate_values(
                v, max_str_len, max_bytes_len, bytes_to_str, model_dump_kwargs, max_num_list_len
            )
            for k, v in data.items()
        }
    if isinstance(data, list):
        if len(data) > max_num_list_len and all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in data):
            return [*data[:max_num_list_len], "..."]
        return [
            truncate_values(item, max_str_len, max_bytes_len, bytes_to_str, model_dump_kwargs, max_num_list_len)
            for item in data
        ]
    if isinstance(data, tuple):
        return tuple(
            truncate_values(item, max_str_len, max_bytes_len, bytes_to_str, model_dump_kwargs, max_num_list_len)
            for item in data
        )
    return data


REDACTED = "[REDACTED]"

_REDACT_HEADER_PATTERN = re.compile(r"(?i)\b((?:proxy-)?authorization)([ \t]*[:=][ \t]*)\S[^\r\n]*")
_REDACT_NAMED_KEY = r"(?:[\w-]*api key[\w-]*|(?=[\w-]*?(?:api[_-]?key|token|secret|password))[\w-]+)"
_REDACT_NAME = rf"(?:(?:proxy-)?authorization|{_REDACT_NAMED_KEY})"
_REDACT_SPACE = r"(?:\s|\\[nrt])*"
_REDACT_QUOTES = ('"', "'", r"\"", r"\'")
_REDACT_CONTINUATION = r"(?a:\w)|\w+Q"
# pyfltr: allow-comment `\\"`で始まる形は、JSONの文字列の中のJSONに現れる。
# pyfltr: allow-comment 閉じる引用符がない文字列は、行末までを値とする。
_REDACT_STRING = "(?:{})".format(
    "|".join(
        (
            r"Q(?:\\.|[^Q\\\r\n]|Q(?=W))*(?:Q(?!W)|\\?(?=[\r\n]|\Z))"
            if len(quote) == 1
            else r"\\Q(?:\\\\(?:\\\\|\\Q|[^Q\\\r\n])|\\[^Q\\\r\n]|[^Q\\\r\n]|\\Q(?=W))*(?:\\Q(?!W)|\\*(?=[Q\r\n]|\Z))"
        )
        .replace("Q", quote[-1])
        .replace("W", _REDACT_CONTINUATION.replace("Q", re.escape(quote)))
        for quote in _REDACT_QUOTES
    )
)
_REDACT_QUOTED_KEY_PATTERN = re.compile(
    rf"""(?i)(?P<head>(?P<key>\\?["']){_REDACT_NAME}(?P=key)[ \t]*[:=][ \t]*(?P<open>[\[(]{_REDACT_SPACE})?b?)"""
    rf"""(?=(?P<quote>\\?["'])){_REDACT_STRING}(?(open)(?:{_REDACT_SPACE},{_REDACT_SPACE}b?{_REDACT_STRING})*)"""
)
_REDACT_PAIR_PATTERN = re.compile(
    rf"""(?i)(?P<head>(?:\(|(?:[\[(]|\],){_REDACT_SPACE}\[){_REDACT_SPACE}"""
    rf"""b?(?P<key>\\?["']){_REDACT_NAME}(?P=key){_REDACT_SPACE},{_REDACT_SPACE}b?)"""
    rf"""(?=(?P<quote>\\?["'])){_REDACT_STRING}(?={_REDACT_SPACE}(?:[\])]|\Z)|[\r\n])"""
)
_REDACT_QUOTED_HEADER_BARE_PATTERN = re.compile(
    r"""(?i)((["'])(?:proxy-)?authorization\2[ \t]*[:=][ \t]*)(?!(?:null|none)\b|b["'])[^\s"'\\,{}()\[\]][^,}\])\r\n]*"""
)
_REDACT_DELIMITERS = r"\s,;&)}\]"
_REDACT_NAMED_PATTERN = re.compile(
    rf"""(?i)(?P<head>(?P<key>["']\b|(?<![\w-])){_REDACT_NAMED_KEY}(?P=key)[ \t]*[:=][ \t]*)"""
    rf"""(?!\[{_REDACT_SPACE}b?\\?["'])"""
    r"""|\\\\|\\?["']|[\r\n]"""
)
_REDACT_QUOTED_VALUE = re.compile(rf"""(?i)(?P<bytes>b?)(?=(?P<quote>\\?["'])){_REDACT_STRING}""")
_REDACT_BARE_VALUE = re.compile(rf"(?i)(?:\[REDACTED\]|[^{_REDACT_DELIMITERS}])[^{_REDACT_DELIMITERS}]*")
_REDACT_OUTER_QUOTE = re.compile(
    r"\\\\|" + "|".join(rf"{q}(?!{_REDACT_CONTINUATION.replace('Q', q)})" for q in map(re.escape, _REDACT_QUOTES))
)
_REDACT_ENCLOSED_VALUE = re.compile(r"""(\\?["'])(?:(?!\1)(?:\\.|[^\\\r\n]))*\1(?!\w)""")
_REDACT_KEYLIKE_PATTERN = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{32,}(?![A-Za-z0-9_-])")


def redact_secrets(text: str) -> str:
    if not text:
        return text
    text = _REDACT_HEADER_PATTERN.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
    for pattern in (_REDACT_QUOTED_KEY_PATTERN, _REDACT_PAIR_PATTERN):
        text = pattern.sub(rf"\g<head>\g<quote>{REDACTED}\g<quote>", text)
    text = _REDACT_QUOTED_HEADER_BARE_PATTERN.sub(rf"\g<1>{REDACTED}", text)
    text = _redact_named_values(text)
    return _REDACT_KEYLIKE_PATTERN.sub(REDACTED, text)


def _redact_named_values(text: str) -> str:
    parts: list[str] = []
    outer: set[str] = set()
    start = pos = 0
    while match := _REDACT_NAMED_PATTERN.search(text, pos):
        pos = match.end()
        if not match["head"]:
            char = match[0]
            if char in "\r\n":
                outer.clear()
            elif char in outer:
                outer.remove(char)
            elif char != "\\\\":
                outer.add(char)
            continue
        if (
            (close := _REDACT_OUTER_QUOTE.match(text, pos))
            and close[0] in outer
            and not _REDACT_ENCLOSED_VALUE.match(text, pos)
        ):
            continue
        if value := _REDACT_QUOTED_VALUE.match(text, pos):
            replacement = value.expand(rf"\g<bytes>\g<quote>{REDACTED}\g<quote>")
            end = value.end()
        elif value := _REDACT_BARE_VALUE.match(text, pos):
            replacement = REDACTED
            end = value.end()
            if close := next((m for m in _REDACT_OUTER_QUOTE.finditer(text, pos, end) if m[0] in outer), None):
                end = close.start()
            elif text[end - 1] in "\"'":
                end -= 1
        else:
            continue
        parts.extend((text[start:pos], replacement))
        start = pos = end
    parts.append(text[start:])
    return "".join(parts)
