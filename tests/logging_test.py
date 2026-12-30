import asyncio
import concurrent.futures
import datetime as dt
import io
import json
import logging
import logging.handlers
import multiprocessing
import pathlib
import threading
import types
import typing

import filelock
import pytest

import pytilpack.logging


@pytest.fixture(autouse=True)
def _clear_exception_history() -> typing.Generator[None, None, None]:
    pytilpack.logging.clear_exception_history()
    yield
    pytilpack.logging.clear_exception_history()


def test_logging(tmp_path: pathlib.Path, capsys: pytest.CaptureFixture) -> None:
    logger = logging.getLogger(__name__)
    try:
        logger.setLevel(logging.DEBUG)
        logger.addHandler(pytilpack.logging.stream_handler())
        logger.addHandler(pytilpack.logging.file_handler(tmp_path / "test.log"))

        logger.debug("debug")
        logger.info("info")
        logger.warning("warning")

        lines = (tmp_path / "test.log").read_text(encoding="utf-8").splitlines()
        assert capsys.readouterr().err.splitlines() == lines[1:]
        for line, level in zip(lines, ["DEBUG", "INFO", "WARNING"], strict=True):
            timestamp, message = line.split(" ", 1)
            assert dt.datetime.fromisoformat(timestamp).utcoffset() is not None
            assert message == f"[{level:<5}] {__name__}: {level.lower()}"
    finally:
        for handler in logger.handlers[:]:
            logger.removeHandler(handler)
            handler.close()


def test_timer(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter((100, 103))
    monkeypatch.setattr(pytilpack.logging, "time", types.SimpleNamespace(perf_counter=lambda: next(ticks)))
    with caplog.at_level(logging.INFO), pytilpack.logging.timer("test"):
        pass
    assert caplog.record_tuples == [("pytilpack.logging", logging.INFO, "[test] done in 3 s")]


@pytest.mark.parametrize("error", [ValueError("timer failure"), asyncio.CancelledError()])
def test_timer_failure(error: BaseException, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter((100, 103))
    monkeypatch.setattr(pytilpack.logging, "time", types.SimpleNamespace(perf_counter=lambda: next(ticks)))
    with caplog.at_level(logging.INFO), pytest.raises(type(error)) as caught, pytilpack.logging.timer("test"):
        raise error
    assert caught.value is error
    (record,) = caplog.records
    assert record.name == "pytilpack.logging"
    assert record.levelno == logging.WARNING
    assert record.message.startswith("[test] failed in 3 s")


def test_exception_with_dedup(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("test_logger")
    logger.setLevel(logging.DEBUG)

    now = dt.datetime(2023, 1, 1, 12, 0, 0)
    dedup_window = dt.timedelta(hours=1)

    exc1 = ValueError("test error")
    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, exc1, msg="テストエラー", dedup_window=dedup_window, now=now)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "WARNING"
    assert caplog.records[0].message == "テストエラー (ValueError)"
    assert caplog.records[0].exc_info is None

    caplog.clear()

    now2 = now + dt.timedelta(minutes=30)
    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, exc1, msg="テストエラー", dedup_window=dedup_window, now=now2)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "INFO"
    assert caplog.records[0].message == "テストエラー (ValueError)"
    assert caplog.records[0].exc_info is None

    caplog.clear()

    now3 = now + dt.timedelta(hours=2)
    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, exc1, msg="テストエラー", dedup_window=dedup_window, now=now3)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "WARNING"
    assert caplog.records[0].message == "テストエラー (ValueError)"
    assert caplog.records[0].exc_info is None

    caplog.clear()

    exc2 = RuntimeError("test error")
    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, exc2, msg="テストエラー", dedup_window=dedup_window, now=now3)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "WARNING"
    assert caplog.records[0].message == "テストエラー (RuntimeError)"
    assert caplog.records[0].exc_info is None

    caplog.clear()

    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, exc1, msg="別のテストエラー", dedup_window=dedup_window, now=now3)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "WARNING"
    assert caplog.records[0].message == "別のテストエラー (ValueError)"
    assert caplog.records[0].exc_info is None

    caplog.clear()

    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, ValueError("新しいエラー"))

    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "WARNING"
    assert caplog.records[0].message == "Unhandled exception occurred (ValueError)"
    assert caplog.records[0].exc_info is None


def test_exception_with_dedup_str(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("test_logger_str")
    logger.setLevel(logging.DEBUG)

    now = dt.datetime(2023, 1, 1, 12, 0, 0)
    dedup_window = dt.timedelta(hours=1)

    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, "接続エラー", msg="テストエラー", dedup_window=dedup_window, now=now)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "WARNING"
    assert caplog.records[0].message == "テストエラー"
    assert caplog.records[0].exc_info is None

    caplog.clear()

    now2 = now + dt.timedelta(minutes=30)
    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, "接続エラー", msg="テストエラー", dedup_window=dedup_window, now=now2)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "INFO"

    caplog.clear()

    now3 = now + dt.timedelta(hours=2)
    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, "接続エラー", msg="テストエラー", dedup_window=dedup_window, now=now3)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "WARNING"
    assert caplog.records[0].exc_info is None

    caplog.clear()

    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, "別のエラー", msg="テストエラー", dedup_window=dedup_window, now=now3)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "WARNING"


def test_exception_with_dedup_count(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("test_logger_count")
    logger.setLevel(logging.DEBUG)

    now = dt.datetime(2023, 1, 1, 12, 0, 0)
    exc = ValueError("test error")

    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, exc, dedup_count=3, now=now)
        assert caplog.records[-1].levelname == "WARNING"

        pytilpack.logging.exception_with_dedup(logger, exc, dedup_count=3, now=now)
        assert caplog.records[-1].levelname == "INFO"

        pytilpack.logging.exception_with_dedup(logger, exc, dedup_count=3, now=now)
        assert caplog.records[-1].levelname == "INFO"

        pytilpack.logging.exception_with_dedup(logger, exc, dedup_count=3, now=now)
        assert caplog.records[-1].levelname == "WARNING"

        pytilpack.logging.exception_with_dedup(logger, exc, dedup_count=3, now=now)
        assert caplog.records[-1].levelname == "INFO"


def test_exception_with_dedup_count_str(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("test_logger_count_str")
    logger.setLevel(logging.DEBUG)

    now = dt.datetime(2023, 1, 1, 12, 0, 0)

    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, "timeout", dedup_count=2, now=now)
        assert caplog.records[-1].levelname == "WARNING"
        assert caplog.records[-1].exc_info is None

        pytilpack.logging.exception_with_dedup(logger, "timeout", dedup_count=2, now=now)
        assert caplog.records[-1].levelname == "INFO"

        pytilpack.logging.exception_with_dedup(logger, "timeout", dedup_count=2, now=now)
        assert caplog.records[-1].levelname == "WARNING"
        assert caplog.records[-1].exc_info is None


def test_exception_with_dedup_both_windows(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("test_logger_both")
    logger.setLevel(logging.DEBUG)

    now = dt.datetime(2023, 1, 1, 12, 0, 0)
    dedup_window = dt.timedelta(hours=1)
    exc = ValueError("test error")

    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, exc, dedup_window=dedup_window, dedup_count=5, now=now)
        assert caplog.records[-1].levelname == "WARNING"

        for _ in range(3):
            pytilpack.logging.exception_with_dedup(logger, exc, dedup_window=dedup_window, dedup_count=5, now=now)
            assert caplog.records[-1].levelname == "INFO"

        now2 = now + dt.timedelta(hours=2)
        pytilpack.logging.exception_with_dedup(logger, exc, dedup_window=dedup_window, dedup_count=5, now=now2)
        assert caplog.records[-1].levelname == "WARNING"

    caplog.clear()
    pytilpack.logging.clear_exception_history()

    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, exc, dedup_window=dedup_window, dedup_count=3, now=now)
        assert caplog.records[-1].levelname == "WARNING"

        for _ in range(2):
            pytilpack.logging.exception_with_dedup(logger, exc, dedup_window=dedup_window, dedup_count=3, now=now)
            assert caplog.records[-1].levelname == "INFO"

        pytilpack.logging.exception_with_dedup(logger, exc, dedup_window=dedup_window, dedup_count=3, now=now)
        assert caplog.records[-1].levelname == "WARNING"


def _assert_second_call_warns(
    caplog: pytest.LogCaptureFixture,
    first: tuple[BaseException | str, str],
    second: tuple[BaseException | str, str],
) -> None:
    logger = logging.getLogger("test_logger_fingerprint")
    logger.setLevel(logging.DEBUG)
    now = dt.datetime(2023, 1, 1, 12, 0, 0)
    pytilpack.logging.clear_exception_history()
    caplog.clear()
    with caplog.at_level(logging.INFO):
        pytilpack.logging.exception_with_dedup(logger, first[0], msg=first[1], now=now)
        pytilpack.logging.exception_with_dedup(logger, second[0], msg=second[1], now=now)
    assert [r.levelname for r in caplog.records] == ["WARNING", "WARNING"]
    assert all(record.exc_info is None for record in caplog.records)


def test_exception_with_dedup_distinguishes_exception_and_str(caplog: pytest.LogCaptureFixture) -> None:
    _assert_second_call_warns(caplog, (ValueError("x"), "y"), ("ValueError:x", "y"))
    _assert_second_call_warns(caplog, ("ValueError:x", "y"), (ValueError("x"), "y"))


def test_exception_with_dedup_distinguishes_element_boundaries(caplog: pytest.LogCaptureFixture) -> None:
    _assert_second_call_warns(caplog, ("a:b", "c"), ("a", "b:c"))
    _assert_second_call_warns(caplog, (ValueError("a:b"), "c"), (ValueError("a"), "b:c"))


def test_exception_with_dedup_distinguishes_same_name_classes(caplog: pytest.LogCaptureFixture) -> None:

    class _First:
        class Error(Exception):
            pass

    class _Second:
        class Error(Exception):
            pass

    assert _First.Error.__name__ == _Second.Error.__name__
    _assert_second_call_warns(caplog, (_First.Error("e"), "m"), (_Second.Error("e"), "m"))


@pytest.mark.asyncio
async def test_capture_context() -> None:
    logger = logging.getLogger("test_capture_context")
    logger.setLevel(logging.DEBUG)
    formatter = logging.Formatter("[%(levelname)s] %(message)s")

    original_handlers = logger.handlers[:]
    captured_content = ""
    async with pytilpack.logging.capture_context(logger, formatter, logging.INFO) as get_value:
        capture_handlers = [handler for handler in logger.handlers if handler not in original_handlers]
        assert len(capture_handlers) == 1
        assert get_value() == ""

        logger.info("テストメッセージ1")
        logger.debug("デバッグメッセージ")
        logger.warning("テストメッセージ2")

        captured_content = get_value()
        assert "[INFO] テストメッセージ1\n" in captured_content
        assert "[WARNING] テストメッセージ2\n" in captured_content
        assert "デバッグメッセージ" not in captured_content

    assert all(handler not in logger.handlers for handler in capture_handlers)


@pytest.mark.asyncio
async def test_capture_context_multiple_tasks() -> None:
    logger = logging.getLogger("test_capture_context_multi")
    logger.setLevel(logging.DEBUG)
    formatter = logging.Formatter("[%(levelname)s] %(message)s")

    entered = [asyncio.Event(), asyncio.Event()]
    emitted = [asyncio.Event(), asyncio.Event()]

    async def capture(index: int) -> str:
        async with pytilpack.logging.capture_context(logger, formatter, logging.INFO) as get_value:
            entered[index].set()
            await entered[1 - index].wait()
            logger.info("タスク%d", index)
            if index == 0:
                logger.warning("タスク0の警告")
            else:
                logger.error("タスク1のエラー")
            emitted[index].set()
            await emitted[1 - index].wait()
            return get_value()

    async with asyncio.timeout(5):
        result1, result2 = await asyncio.gather(capture(0), capture(1))
    assert result1.splitlines() == ["[INFO] タスク0", "[WARNING] タスク0の警告"]
    assert result2.splitlines() == ["[INFO] タスク1", "[ERROR] タスク1のエラー"]


@pytest.mark.asyncio
async def test_capture_context_nested() -> None:
    logger = logging.getLogger("test_capture_context_nested")
    logger.setLevel(logging.DEBUG)
    formatter = logging.Formatter("[%(levelname)s] %(message)s")

    async with pytilpack.logging.capture_context(logger, formatter, logging.INFO) as outer_get_value:
        logger.info("外側のメッセージ1")

        async with pytilpack.logging.capture_context(logger, formatter, logging.WARNING) as inner_get_value:
            logger.info("内側のメッセージ（INFOレベル）")
            logger.warning("内側のメッセージ（WARNINGレベル）")

            inner_captured = inner_get_value()
            assert "内側のメッセージ（WARNINGレベル）" in inner_captured
            assert "内側のメッセージ（INFOレベル）" not in inner_captured
            assert "外側のメッセージ1" not in inner_captured

        logger.info("外側のメッセージ2")

        outer_captured = outer_get_value()
        assert "外側のメッセージ1" in outer_captured
        assert "外側のメッセージ2" in outer_captured
        assert "内側のメッセージ（WARNINGレベル）" not in outer_captured


@pytest.mark.parametrize(
    "data,max_str_len,max_bytes_len,bytes_to_str,expected",
    [
        ("short", 100, 100, False, "short"),
        ("a" * 150, 100, 100, False, "a" * 100 + "..."),
        (b"short", 100, 100, False, b"short"),
        (b"x" * 150, 100, 100, False, b"x" * 100 + b"..."),
        (b"short", 100, 100, True, "short"),
        (b"x" * 150, 100, 100, True, "x" * 100 + "..."),
        ({"key": "a" * 150}, 100, 100, False, {"key": "a" * 100 + "..."}),
        ({"k1": "short", "k2": "b" * 150}, 100, 100, False, {"k1": "short", "k2": "b" * 100 + "..."}),
        ({"k1": b"short", "k2": b"x" * 150}, 100, 100, True, {"k1": "short", "k2": "x" * 100 + "..."}),
        (["short", "a" * 150], 100, 100, False, ["short", "a" * 100 + "..."]),
        ([b"short", b"x" * 150], 100, 100, True, ["short", "x" * 100 + "..."]),
        (("short", "a" * 150), 100, 100, False, ("short", "a" * 100 + "...")),
        ((b"short", b"x" * 150), 100, 100, True, ("short", "x" * 100 + "...")),
        (
            {"outer": {"inner": "a" * 150}},
            100,
            100,
            False,
            {"outer": {"inner": "a" * 100 + "..."}},
        ),
        (
            {"list": ["a" * 150, b"x" * 150]},
            100,
            100,
            False,
            {"list": ["a" * 100 + "...", b"x" * 100 + b"..."]},
        ),
        (
            {"list": [b"a" * 150, b"x" * 150]},
            100,
            100,
            True,
            {"list": ["a" * 100 + "...", "x" * 100 + "..."]},
        ),
        (123, 100, 100, False, 123),
        (None, 100, 100, False, None),
        (True, 100, 100, False, True),
    ],
)
def test_truncate_values(
    data: typing.Any,
    max_str_len: int,
    max_bytes_len: int,
    bytes_to_str: bool,
    expected: typing.Any,
) -> None:
    actual = pytilpack.logging.truncate_values(data, max_str_len, max_bytes_len, bytes_to_str)
    assert actual == expected


@pytest.mark.parametrize(
    "obj,indent,truncate,expected",
    [
        ({"key": "value"}, None, False, '{"key":"value"}'),
        ({"key": "値"}, None, False, '{"key":"値"}'),
        ({"key": "value"}, 2, False, '{\n  "key": "value"\n}'),
        ({"key": "a" * 150}, None, True, '{"key":"' + "a" * 100 + '..."}'),
        ({"key": b"x" * 150}, None, True, '{"key":"' + "x" * 100 + '..."}'),
        ({"key": "a" * 150}, None, False, '{"key":"' + "a" * 150 + '"}'),
        ([1, 2, 3], None, False, "[1,2,3]"),
        ({"list": ["a" * 150, "b"]}, None, True, '{"list":["' + "a" * 100 + '...","b"]}'),
        ({"dt": dt.datetime(2023, 1, 1, 12, 0, 0, 123000)}, None, False, '{"dt":"2023-01-01T12:00:00.123"}'),
        ({"date": dt.date(2023, 1, 1)}, None, False, '{"date":"2023-01-01"}'),
        (
            {"path": pathlib.Path("/tmp/test")},
            None,
            False,
            '{"path":' + json.dumps(str(pathlib.Path("/tmp/test"))) + "}",
        ),
    ],
)
def test_jsonify(
    obj: typing.Any,
    indent: int | None,
    truncate: bool,
    expected: str,
) -> None:
    actual = pytilpack.logging.jsonify(obj, indent, truncate)
    assert actual == expected


@pytest.mark.parametrize("truncate", [True, False])
def test_jsonify_single_line(truncate: bool) -> None:
    line_boundaries = "\n\r\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"
    data = {f"鍵{line_boundaries}": f"値{line_boundaries}" r"\u2028"}

    actual = pytilpack.logging.jsonify(data, truncate=truncate)

    assert len(actual.splitlines()) == 1
    assert json.loads(actual) == data
    assert "鍵" in actual
    assert "値" in actual
    assert r"\\u2028" in actual


@pytest.mark.parametrize("indent", [0, 2])
def test_jsonify_indent_preserves_line_boundaries(indent: int) -> None:
    data = {"鍵\x85\u2028\u2029": "値\x85\u2028\u2029"}

    assert pytilpack.logging.jsonify(data, indent=indent) == json.dumps(data, ensure_ascii=False, indent=indent)


def test_jsonify_repr_fallback() -> None:
    data = {("key",): "値\u2028"}

    assert pytilpack.logging.jsonify(data) == repr(data)


def test_redact_secrets_multiline() -> None:
    key = "sk_live_" + "A1b2C3d4" * 4
    text = (
        "HTTPError 401 Unauthorized: request to https://api.example.com/v1/items failed\n"
        "Authorization: Bearer abc.def.ghi\n"
        "Proxy-Authorization: Basic dXNlcjpwYXNz\n"
        f'{{"error_code": "E1234", "api_key": "{key}", "message": "invalid credentials"}}\n'
        "retry with password=hunter2; ACCESS_TOKEN = 'tok en' (code=E42)\n"
    )
    actual = pytilpack.logging.redact_secrets(text)
    assert actual == (
        "HTTPError 401 Unauthorized: request to https://api.example.com/v1/items failed\n"
        "Authorization: [REDACTED]\n"
        "Proxy-Authorization: [REDACTED]\n"
        '{"error_code": "E1234", "api_key": "[REDACTED]", "message": "invalid credentials"}\n'
        "retry with password=[REDACTED]; ACCESS_TOKEN = '[REDACTED]' (code=E42)\n"
    )
    assert key not in actual


@pytest.mark.parametrize(
    "text,expected",
    [
        ("id " + "a" * 31 + " end", "id " + "a" * 31 + " end"),
        ("id " + "a" * 32 + " end", "id [REDACTED] end"),
        ("id " + "x_-9" * 8 + ".", "id [REDACTED]."),
        ('secret="a b c" next', 'secret="[REDACTED]" next'),
        ("token: 'x y'", "token: '[REDACTED]'"),
        ("API KEY: abc", "API KEY: [REDACTED]"),
        ("x-token-api key-id=abc", "x-token-api key-id=[REDACTED]"),
        ("--x-token-id=abc", "--x-token-id=[REDACTED]"),
        ("token key=abc", "token key=abc"),
        pytest.param("a-" * 20000, "[REDACTED]", id="long-hyphenated"),
        pytest.param("password" * 8000, "[REDACTED]", id="long-repeated-key"),
        ("Api-Key=abc", "Api-Key=[REDACTED]"),
        ("apikey=abc", "apikey=[REDACTED]"),
        ("Password = abc", "Password = [REDACTED]"),
        ("authorization=Token abc def", "authorization=[REDACTED]"),
        ("token expired at 12:00", "token expired at 12:00"),
        ("", ""),
        ("plain error message\nline 2\r\n", "plain error message\nline 2\r\n"),
        ("Authorization: [REDACTED]abc\n", "Authorization: [REDACTED]\n"),
        ('password="[REDACTED]abc" code=E42', 'password="[REDACTED]" code=E42'),
        ("password=[REDACTED]abc code=E42", "password=[REDACTED] code=E42"),
        (json.dumps({"password": 'abc"def ghi', "code": "E42"}), '{"password": "[REDACTED]", "code": "E42"}'),
        ("token: 'it\\'s secret' code=E42", "token: '[REDACTED]' code=E42"),
        ("(password=abc) code=E42", "(password=[REDACTED]) code=E42"),
        ("[token=abc] code=E42", "[token=[REDACTED]] code=E42"),
        ("{secret=abc} code=E42", "{secret=[REDACTED]} code=E42"),
        ('{"Authorization": "Bearer abcdefgh12345678"}', '{"Authorization": "[REDACTED]"}'),
        (
            '{"Authorization": "Basic dXNlcjpwYXNz", "Accept": "text/plain"}',
            '{"Authorization": "[REDACTED]", "Accept": "text/plain"}',
        ),
        (
            "{'proxy-authorization': 'Basic dXNlcjpwYXNz', 'Accept': 'text/plain'}",
            "{'proxy-authorization': '[REDACTED]', 'Accept': 'text/plain'}",
        ),
        ('{"Authorization": "Bearer a\\"b c", "Accept": "*/*"}', '{"Authorization": "[REDACTED]", "Accept": "*/*"}'),
        ('{"Authorization": Bearer abc, "Accept": "*/*"}\nnext', '{"Authorization": [REDACTED], "Accept": "*/*"}\nnext'),
        ('{"Authorization": "[REDACTED]abc"}', '{"Authorization": "[REDACTED]"}'),
        ('{"Authorization": "Bearer abc', '{"Authorization": "[REDACTED]"'),
        ("{'Authorization': None, 'Accept': 'x'}", "{'Authorization': None, 'Accept': 'x'}"),
        ("{'Authorization': b'Bearer abc', 'Accept': b'x'}", "{'Authorization': b'[REDACTED]', 'Accept': b'x'}"),
        ("[('Authorization', 'Bearer abc'), ('Accept', 'x')]", "[('Authorization', '[REDACTED]'), ('Accept', 'x')]"),
        ("[(b'authorization', b'Bearer abc')]", "[(b'authorization', b'[REDACTED]')]"),
        ('["authorization", "accept", "cookie"]', '["authorization", "accept", "cookie"]'),
        ('{"allow_headers": ["Authorization", "Content-Type"]}', '{"allow_headers": ["Authorization", "Content-Type"]}'),
        ('{"required": ["password", "email"]}', '{"required": ["password", "email"]}'),
        ("token=b'abc' code=E42", "token=b'[REDACTED]' code=E42"),
        ('{"msg":"password=abc","status":200}', '{"msg":"password=[REDACTED]","status":200}'),
        ('GET "/x?token=abc" status=200', 'GET "/x?token=[REDACTED]" status=200'),
        ('{"password": abc"def}', '{"password": [REDACTED]}'),
        ("'token=abc'def' next", "'token=[REDACTED]' next"),
        ('message="abc user=x', 'message="abc user=x'),
        ('Get "/x?token=abc": dial', 'Get "/x?token=[REDACTED]": dial'),
        (r'{"msg":"password=abc\"!def"}', '{"msg":"password=[REDACTED]"}'),
        ('<a href="/x?token=abc">link</a>', '<a href="/x?token=[REDACTED]">link</a>'),
        ('Failed "/x?token=abc". Retrying', 'Failed "/x?token=[REDACTED]". Retrying'),
        ('GET "/x?token=" status=500 user=5', 'GET "/x?token=" status=500 user=5'),
        ("'Missing token:' user=5 path=/x", "'Missing token:' user=5 path=/x"),
        ('{"status":200,"msg":"Enter password:"}', '{"status":200,"msg":"Enter password:"}'),
        ("input('password: ') failed at line 3", "input('password: ') failed at line 3"),
        ('{"password": "ab"cd"}', '{"password": "[REDACTED]"}'),
        ("password='it's' next", "password='[REDACTED]' next"),
        ('token=b"ab"cd"', 'token=b"[REDACTED]"'),
        ('"/x?token=abc"が失敗しました status=500', '"/x?token=[REDACTED]"が失敗しました status=500'),
        ('GET "/x?token="が失敗 status=500', 'GET "/x?token="が失敗 status=500'),
        ("b'token=abc': dial", "b'token=[REDACTED]': dial"),
        ("it's bad password='!abc' user=x", "it's bad password='[REDACTED]' user=x"),
        ("users' password='!abc' user=x", "users' password='[REDACTED]' user=x"),
        ('token="abc"は無効です status=500 user=5', 'token="[REDACTED]"は無効です status=500 user=5'),
        ("password='abc'が違います。 user=5 \"x\"", "password='[REDACTED]'が違います。 user=5 \"x\""),
        ('{"password": "abc"は無効, "user": "x"}', '{"password": "[REDACTED]"は無効, "user": "x"}'),
        (r"token=\"abc\"は無効", r"token=\"[REDACTED]\"は無効"),
        ('password="abc"秘密" next', 'password="[REDACTED]" next'),
        ('login failed." token="/abc+d=" x', 'login failed." token="[REDACTED]" x'),
        ("it was 'x. password='!abc' y", "it was 'x. password='[REDACTED]' y"),
        ("it's bad password='!abc def' user=x", "it's bad password='[REDACTED]' user=x"),
        ("it's bad password=' abc' user=x", "it's bad password='[REDACTED]' user=x"),
        (r"it's bad password='!a\'b' user=x", "it's bad password='[REDACTED]' user=x"),
        ('GET "/x?token=": dial "timeout"', 'GET "/x?token=": dial "timeout"'),
        ('upstream said "bad\nrequest." token="/abc+d=" x', 'upstream said "bad\nrequest." token="[REDACTED]" x'),
        ('{"msg":"Enter password: ","status":200,"id":5}', '{"msg":"Enter password: ","status":200,"id":5}'),
        ('raise ValueError(f"Missing token:") from e', 'raise ValueError(f"Missing token:") from e'),
        ('url = r"{u}?token=" + t', 'url = r"{u}?token=" + t'),
        ('RB"/x?token=abc": dial', 'RB"/x?token=[REDACTED]": dial'),
        ('token="abc"|user="x"|status="500" end', 'token="[REDACTED]"|user="x"|status="500" end'),
        ('{"password":"abc"}{"user":"x"}', '{"password":"[REDACTED]"}{"user":"x"}'),
        ('<a href="/x?token=abc">"link"</a> end', '<a href="/x?token=[REDACTED]">"link"</a> end'),
    ],
)
def test_redact_secrets(text: str, expected: str) -> None:
    assert pytilpack.logging.redact_secrets(text) == expected


@pytest.mark.parametrize("value", ["failed", {"status": 500}])
def test_redact_secrets_json_url_key(value: str | dict[str, int]) -> None:
    text = json.dumps({"https://x/?token=abc": value, "s": 1}, separators=(",", ":"))
    assert json.loads(pytilpack.logging.redact_secrets(text)) == {"https://x/?token=[REDACTED]": value, "s": 1}


@pytest.mark.parametrize(
    "message,expected",
    [
        ('Get "/x?token=abc": dial', 'Get "/x?token=[REDACTED]": dial'),
        ('Get "/x?token=" status=1', 'Get "/x?token=" status=1'),
        ('token="abc"が無効です', 'token="[REDACTED]"が無効です'),
        ('"/x?token=abc"が失敗', '"/x?token=[REDACTED]"が失敗'),
        ('GET "/x?token="が失敗', 'GET "/x?token="が失敗'),
        ('{"msg":"password=abc","status":200}', '{"msg":"password=[REDACTED]","status":200}'),
    ],
)
def test_redact_secrets_quoted_message(message: str, expected: str) -> None:
    text = json.dumps({"msg": message, "status": 200}, ensure_ascii=False)
    assert json.loads(pytilpack.logging.redact_secrets(text)) == {"msg": expected, "status": 200}


@pytest.mark.parametrize("head", ["password=", "Token: ", '"password": ', "'api-key'="])
@pytest.mark.parametrize("quote", ['"', "'"])
def test_redact_secrets_value_boundaries(head: str, quote: str) -> None:
    for value, expected in (
        ("abc next", "[REDACTED] next"),
        (f"abc{quote}def next", "[REDACTED] next"),
        (f"{quote}abc{quote} next", f"{quote}[REDACTED]{quote} next"),
        (f"{quote}ab{quote}cd{quote} next", f"{quote}[REDACTED]{quote} next"),
        (f"{quote}abc", f"{quote}[REDACTED]{quote}"),
        (f"{quote}abc user=x\r\nnext", f"{quote}[REDACTED]{quote}\r\nnext"),
    ):
        assert pytilpack.logging.redact_secrets(head + value) == head + expected


@pytest.mark.parametrize("depth", [0, 1])
@pytest.mark.parametrize("indent", [None, 2])
@pytest.mark.parametrize(
    "value,expected",
    [
        ("Bearer abcdefgh12345678", "[REDACTED]"),
        ('a"b\\', "[REDACTED]"),
        ("あ\n'", "[REDACTED]"),
        ("", "[REDACTED]"),
        (["Bearer abc", 'd"e'], ["[REDACTED]"]),
        (None, None),
    ],
)
def test_redact_secrets_json_headers(value: typing.Any, expected: typing.Any, indent: int | None, depth: int) -> None:
    data = {"Authorization": value, "Proxy-Authorization": value, "Accept": ["text/plain"], "status": 401}
    text = json.dumps(data, indent=indent)
    if depth:
        text = json.dumps({"body": text, "status": 401})

    actual = json.loads(pytilpack.logging.redact_secrets(text))

    if depth:
        assert actual["status"] == 401
        actual = json.loads(actual["body"])
    assert actual == data | {"Authorization": expected, "Proxy-Authorization": expected}


@pytest.mark.parametrize("depth", [0, 1])
@pytest.mark.parametrize("indent", [None, 2])
@pytest.mark.parametrize("reverse", [False, True])
def test_redact_secrets_json_header_pairs(reverse: bool, indent: int | None, depth: int) -> None:
    pairs = [["Authorization", "Bearer abc"], ["Accept", "x"], ["X-Api-Key", "k"]]
    expected = [["Authorization", "[REDACTED]"], ["Accept", "x"], ["X-Api-Key", "[REDACTED]"]]
    if reverse:
        pairs.reverse()
        expected.reverse()
    text = json.dumps(pairs, indent=indent)
    if depth:
        text = json.dumps({"body": text})

    actual = json.loads(pytilpack.logging.redact_secrets(text))

    assert (json.loads(actual["body"]) if depth else actual) == expected


def test_redact_secrets_nested_json_api_key() -> None:
    text = json.dumps({"body": json.dumps({"api_key": "abc", "tokens": ["d", "e"], "code": "E42"})})
    actual = json.loads(json.loads(pytilpack.logging.redact_secrets(text))["body"])
    assert actual == {"api_key": "[REDACTED]", "tokens": ["[REDACTED]"], "code": "E42"}


@pytest.mark.parametrize(
    "text",
    [
        "Authorization: Bearer abc\npassword='p w' api_key=k " + "z" * 40,
        '"token": "t", Proxy-Authorization = Basic xyz',
        '{"Authorization": "Bearer abc", "Accept": "text/plain"}',
        "{'Proxy-Authorization': 'Basic xyz', 'api_key': 'k'}",
        "{'Authorization': [b'Basic xyz'], 'api_key': b'k', 'tokens': ['a', 'b']}",
        "[('Authorization', 'Basic xyz'), (b'x-api-key', b'k')]",
        json.dumps({"body": json.dumps({"Authorization": ["Basic xyz"], "api_key": "k"})}),
    ],
)
def test_redact_secrets_idempotent(text: str) -> None:
    once = pytilpack.logging.redact_secrets(text)
    assert once != text
    assert pytilpack.logging.redact_secrets(once) == once


def _write_shared_log(log_path: pathlib.Path, writer: str, count: int) -> None:
    logger = logging.getLogger(f"{__name__}.shared_writer_{writer}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = pytilpack.logging.multiprocess_file_handler(log_path, max_bytes=512, backup_count=1000, format="%(message)s")
    logger.addHandler(handler)
    try:
        for i in range(count):
            logger.info(f"{writer}-{i:04d}-{'あ' * 40}")
    finally:
        logger.removeHandler(handler)
        handler.close()


def _read_generations(log_path: pathlib.Path) -> list[str]:
    paths = sorted(
        log_path.parent.glob(f"{log_path.name}.*[0-9]"), key=lambda path: int(path.suffix.removeprefix(".")), reverse=True
    )
    return [line for path in [*paths, log_path] for line in path.read_text(encoding="utf-8").splitlines()]


def test_multiprocess_file_handler_processes(tmp_path: pathlib.Path) -> None:
    log_path = tmp_path / "shared.log"
    count = 200
    # spawnで起動し、親のハンドラやロックを引き継がない独立した書き込み側とする（Windowsと同じ起動方式）
    with concurrent.futures.ProcessPoolExecutor(max_workers=2, mp_context=multiprocessing.get_context("spawn")) as executor:
        futures = [executor.submit(_write_shared_log, log_path, writer, count) for writer in ("a", "b")]
        for future in futures:
            future.result(timeout=50)

    lines = _read_generations(log_path)
    assert sorted(lines) == sorted(f"{writer}-{i:04d}-{'あ' * 40}" for writer in ("a", "b") for i in range(count))
    for writer in ("a", "b"):
        assert [line for line in lines if line.startswith(f"{writer}-")] == [
            f"{writer}-{i:04d}-{'あ' * 40}" for i in range(count)
        ]
    assert len(list(tmp_path.glob("shared.log.*[0-9]"))) > 1


def test_multiprocess_file_handler_rotation(tmp_path: pathlib.Path) -> None:
    log_path = tmp_path / "rotate.log"
    log_path.write_text("existing\n", encoding="utf-8")
    handlers = [
        pytilpack.logging.multiprocess_file_handler(log_path, max_bytes=40, backup_count=2, format="%(message)s")
        for _ in range(2)
    ]
    try:
        assert log_path.read_text(encoding="utf-8") == "existing\n"
        for i, message in enumerate(("a" * 20, "b" * 22, "c" * 24, "d" * 26)):
            handlers[i % 2].handle(logging.makeLogRecord({"msg": message, "levelno": logging.INFO}))

        assert {
            path.name: path.read_text(encoding="utf-8").splitlines()
            for path in tmp_path.iterdir()
            if not path.name.endswith(".lock")
        } == {"rotate.log": ["d" * 26], "rotate.log.1": ["c" * 24], "rotate.log.2": ["b" * 22]}
    finally:
        for handler in handlers:
            handler.close()


class _RecordingStream(io.StringIO):
    def __init__(self, events: list[str], initial: str, fail_write: bool) -> None:
        super().__init__(initial)
        self.seek(0, io.SEEK_END)
        self.events = events
        self.fail_write = fail_write

    def write(self, s: str) -> int:
        if self.fail_write:
            raise OSError(f"write failed: {s!r}")
        return super().write(s)

    def close(self) -> None:
        self.events.append("close")
        super().close()


class _RecordingLock:
    def __init__(self, lock: typing.Any, events: list[str]) -> None:
        self.lock = lock
        self.events = events

    def __enter__(self) -> None:
        self.lock.acquire()
        self.events.append("acquire")

    def __exit__(self, *exc_info: typing.Any) -> None:
        self.events.append("release")
        self.lock.release()


@pytest.mark.parametrize("failure", ["write", "rotate"])
def test_multiprocess_file_handler_failure(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    handler = pytilpack.logging.multiprocess_file_handler(tmp_path / "fail.log", max_bytes=1024, format="%(message)s")
    assert isinstance(handler, logging.handlers.RotatingFileHandler)
    events: list[str] = []
    errors: list[logging.LogRecord] = []

    def open_stream() -> _RecordingStream:
        initial = "x" * 2048 if failure == "rotate" else ""
        return _RecordingStream(events, initial, fail_write=failure == "write")

    def fail_rotate(source: str, dest: str) -> None:
        raise OSError(f"rotate failed: {source} -> {dest}")

    monkeypatch.setattr(handler, "_open", open_stream)
    monkeypatch.setattr(handler, "handleError", errors.append)
    if failure == "rotate":
        monkeypatch.setattr(handler, "rotate", fail_rotate)
    monkeypatch.setattr(handler, "process_lock", _RecordingLock(vars(handler)["process_lock"], events))
    try:
        handler.handle(logging.makeLogRecord({"msg": "record", "levelno": logging.INFO}))
        assert len(errors) == 1
        assert events == ["acquire", "close", "release"]
        assert handler.stream is None
        lock = filelock.FileLock(f"{tmp_path / 'fail.log'}.lock")
        lock.acquire(timeout=0)
        lock.release()
    finally:
        handler.close()


def test_event_time_and_custom_format() -> None:
    event = dt.datetime(2024, 7, 1, 17, 30, tzinfo=dt.UTC)
    record = logging.makeLogRecord({"created": event.timestamp(), "msg": "event", "name": "service"})
    output = io.StringIO()
    pytilpack.logging.stream_handler(output).handle(record)
    checked = dt.datetime.fromisoformat(output.getvalue().split(" ", 1)[0])
    assert checked == event
    assert checked.utcoffset() == event.astimezone().utcoffset()
    assert pytilpack.logging.stream_handler(format="%(message)s").format(record) == "event"


def test_jsonify_preserves_supplied_times() -> None:
    values = [dt.datetime(2024, 1, 1, tzinfo=dt.UTC), dt.date(2024, 1, 1), dt.datetime(2024, 1, 1)]
    assert json.loads(pytilpack.logging.jsonify(values)) == [
        "2024-01-01T00:00:00.000+00:00",
        "2024-01-01",
        "2024-01-01T00:00:00.000",
    ]


def test_file_handler_invalid_options(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "logs" / "app.log"
    with pytest.raises(AssertionError, match="max_bytes"):
        pytilpack.logging.file_handler(path, max_bytes=1024, when="D")
    assert not path.parent.exists()

    with pytest.raises(ValueError, match="Invalid format"):
        pytilpack.logging.file_handler(path, format="invalid")
    path.unlink()


def test_concurrent_exception_count(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger(__name__)
    barrier = threading.Barrier(2, timeout=5)

    def rendezvous(_record: logging.LogRecord) -> bool:
        barrier.wait()
        return True

    def report() -> None:
        pytilpack.logging.exception_with_dedup(logger, "same", dedup_count=3)

    caplog.set_level(logging.INFO, logger.name)
    logger.addFilter(rendezvous)
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            for _ in range(2):
                futures = [pool.submit(report) for _ in range(2)]
                for future in futures:
                    future.result()
    finally:
        logger.removeFilter(rendezvous)
    assert sorted(record.levelno for record in caplog.records[:2]) == [logging.INFO, logging.WARNING]
    assert sorted(record.levelno for record in caplog.records[2:]) == [logging.INFO, logging.WARNING]


def test_delayed_exception_preserves_latest_time(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger(__name__)
    now = dt.datetime(2023, 1, 1)
    window = dt.timedelta(hours=1)
    caplog.set_level(logging.INFO, logger.name)
    for minutes in (30, 0, 60):
        pytilpack.logging.exception_with_dedup(logger, "same", dedup_window=window, now=now + dt.timedelta(minutes=minutes))
    assert [r.levelno for r in caplog.records] == [logging.WARNING, logging.INFO, logging.INFO]
