import contextvars
import datetime as dt
import logging
import threading
import types
import typing

import pytest

import pytilpack.asyncio
import pytilpack.healthcheck


@pytest.mark.parametrize("kind", ["instance", "method", "lambda"])
@pytest.mark.parametrize("fail", [True, False])
@pytest.mark.asyncio
async def test_awaitable_result(kind: str, fail: bool) -> None:
    class Check:
        calls = 0

        async def __call__(self) -> int:
            self.calls += 1
            if fail:
                raise ValueError("offline")
            return 42

    check = Check()
    checks: dict[str, typing.Callable[[], typing.Awaitable[int]]] = {
        "instance": check,
        "method": check.__call__,
        "lambda": lambda: check(),  # pylint: disable=unnecessary-lambda  # lambdaが返すAwaitableの完了も確かめる
    }
    func = checks[kind]
    result = await pytilpack.healthcheck.run([pytilpack.healthcheck.make_entry("db", func)])
    assert check.calls == 1
    assert result["status"] == ("fail" if fail else "ok")
    details = result.get("details")
    assert details is not None
    assert details["db"]["status"] == result["status"]
    wrapped: typing.Callable[[], typing.Awaitable[int]] = pytilpack.asyncio.ensure_async(func)
    if fail:
        assert details["db"].get("error") == "ValueError: offline"
        with pytest.raises(ValueError, match="offline"):
            await wrapped()
    else:
        assert await wrapped() == 42
    assert check.calls == 2


def sync_success_check() -> None:
    pass


async def mock_success_check() -> None:
    pass


async def mock_fail_check() -> None:
    raise ValueError("テストエラー")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "checkers,expected_status,expected_errors,output_details",
    [
        ([mock_success_check], "ok", [None], True),
        ([mock_success_check, mock_success_check], "ok", [None, None], True),
        ([sync_success_check, mock_success_check], "ok", [None, None], True),
        ([mock_fail_check], "fail", ["ValueError: テストエラー"], True),
        ([mock_success_check, mock_fail_check], "fail", [None, "ValueError: テストエラー"], True),
        ([mock_success_check], "ok", [None], False),
        ([], "ok", [], True),
    ],
)
async def test_run(checkers, expected_status: str, expected_errors: list[str | None], output_details: bool) -> None:
    checks = [pytilpack.healthcheck.make_entry(f"check-{i}", check) for i, check in enumerate(checkers)]
    start = dt.datetime(2024, 1, 1, 10)
    now = dt.datetime(2024, 1, 1, 12, 30)
    result = await pytilpack.healthcheck.run(checks, output_details=output_details, now=now, start_time=start)

    assert result["status"] == expected_status
    assert result["checked"] == str(now)
    assert result["uptime"] == str(now - start)

    if output_details:
        details = result.get("details")
        assert details is not None
        assert details.keys() == {name for name, _ in checks}
        for (name, _), error in zip(checks, expected_errors, strict=True):
            detail = details[name]
            assert detail["response_time_ms"] >= 0
            if error is None:
                assert detail["status"] == "ok"
                assert "error" not in detail
            else:
                assert detail["status"] == "fail"
                assert detail.get("error") == error
    else:
        assert "details" not in result


@pytest.mark.asyncio
async def test_run_duplicate_names() -> None:
    checks = [pytilpack.healthcheck.make_entry("duplicate", mock_success_check)] * 2
    with pytest.raises(AssertionError, match="ヘルスチェック名が重複しています"):
        await pytilpack.healthcheck.run(checks)


@pytest.mark.asyncio
async def test_run_response_time(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = contextvars.ContextVar("clock", default=10.0)

    async def advance_clock(seconds: float) -> None:
        clock.set(clock.get() + seconds)

    monkeypatch.setattr(pytilpack.healthcheck, "time", types.SimpleNamespace(perf_counter=clock.get))
    checks = [
        pytilpack.healthcheck.make_entry("slow", advance_clock, 0.125),
        pytilpack.healthcheck.make_entry("fast", advance_clock, 0.015625),
    ]
    result = await pytilpack.healthcheck.run(checks)
    details = result.get("details")
    assert details is not None
    assert details["slow"]["response_time_ms"] == 125
    assert details["fast"]["response_time_ms"] == 15


@pytest.mark.asyncio
async def test_mixed_timezones_and_startup_time(monkeypatch: pytest.MonkeyPatch) -> None:
    start = dt.datetime(2024, 1, 15, 12)
    now = start + dt.timedelta(hours=1)
    monkeypatch.setattr(pytilpack.healthcheck, "startup_time", start)
    result = await pytilpack.healthcheck.run([])
    checked = dt.datetime.fromisoformat(result["checked"])
    assert result["uptime"] == str(checked - start.astimezone())
    result = await pytilpack.healthcheck.run([], now=now.astimezone(dt.UTC), start_time=start)
    assert result["uptime"] == "1:00:00"
    result = await pytilpack.healthcheck.run([], now=now, start_time=start.astimezone(dt.UTC))
    assert result["uptime"] == "1:00:00"


@pytest.mark.asyncio
async def test_checked_local_time_and_failure_log(caplog: pytest.LogCaptureFixture) -> None:
    result = await pytilpack.healthcheck.run([])
    assert dt.datetime.fromisoformat(result["checked"]).utcoffset() is not None

    now = dt.datetime(2024, 1, 1, tzinfo=dt.UTC)
    checks = [pytilpack.healthcheck.make_entry("db", mock_fail_check)]
    result = await pytilpack.healthcheck.run(checks, output_details=False, now=now, start_time=now - dt.timedelta(hours=1))
    checked = dt.datetime.fromisoformat(result["checked"])
    assert checked == now
    assert checked.utcoffset() == now.astimezone().utcoffset()
    assert result["uptime"] == "1:00:00"
    assert "db" in caplog.text
    assert "ValueError" in caplog.text
    assert "テストエラー" not in caplog.text


@pytest.mark.asyncio
async def test_run_sync_check_in_other_thread() -> None:
    threads: list[int] = []

    def record_thread() -> None:
        threads.append(threading.get_ident())

    result = await pytilpack.healthcheck.run([pytilpack.healthcheck.make_entry("sync", record_thread)])
    assert result["status"] == "ok"
    assert len(threads) == 1
    assert threads[0] != threading.get_ident()


@pytest.mark.asyncio
async def test_failure_log_dedup_window(caplog: pytest.LogCaptureFixture) -> None:
    checks = [pytilpack.healthcheck.make_entry("dedup-window", mock_fail_check)]
    first = dt.datetime(2024, 1, 1, tzinfo=dt.UTC)
    for minutes in (0, 5, 15):
        now = first + dt.timedelta(minutes=minutes)
        await pytilpack.healthcheck.run(checks, dedup_window=dt.timedelta(minutes=10), now=now)
    levels = [record.levelno for record in caplog.records if "dedup-window" in record.message]
    assert levels == [logging.WARNING, logging.INFO, logging.WARNING]
