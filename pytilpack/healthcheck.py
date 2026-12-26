__lazy_modules__ = ["asyncio", "datetime", "functools", "logging", "pytilpack.asyncio", "pytilpack.logging", "time", "typing"]

import asyncio
import datetime as dt
import functools
import logging
import time
import typing

import pytilpack.asyncio
import pytilpack.logging

CheckerType = typing.Callable[[], typing.Awaitable[None]]

CheckerEntry = tuple[str, CheckerType]

CheckerEntries = list[CheckerEntry]

_started_at = dt.datetime.now().astimezone()
startup_time = _started_at.replace(tzinfo=None)

logger = logging.getLogger(__name__)


class HealthCheckDetail(typing.TypedDict):
    status: typing.Literal["ok", "fail"]
    response_time_ms: float
    error: typing.NotRequired[str]


class HealthCheckResult(typing.TypedDict):
    status: typing.Literal["ok", "fail"]
    checked: str
    uptime: str
    details: typing.NotRequired[dict[str, HealthCheckDetail]]


def make_entry[**P](
    name: str,
    func: typing.Callable[P, object],
    /,
    *args: P.args,
    **kwargs: P.kwargs,
) -> CheckerEntry:
    check = pytilpack.asyncio.ensure_async(func)

    @functools.wraps(func)
    async def wrapper() -> None:
        await check(*args, **kwargs)

    return (name, wrapper)


async def run(
    checks: CheckerEntries,
    output_details: bool = True,
    dedup_window: dt.timedelta | None = None,
    now: dt.datetime | None = None,
    start_time: dt.datetime | None = None,
) -> HealthCheckResult:
    if dedup_window is None:
        dedup_window = dt.timedelta(days=1)
    if now is None:
        checked = dt.datetime.now().astimezone()
        now = checked.replace(tzinfo=None) if start_time is not None and start_time.utcoffset() is None else checked
    else:
        checked = now if now.utcoffset() is None else now.astimezone()
    if start_time is None:
        start_time = startup_time if now.utcoffset() is None else _started_at
    check_names = [name for name, _ in checks]
    if len(checks) != len(set(check_names)):
        raise AssertionError(f"ヘルスチェック名が重複しています: {check_names}")

    details: dict[str, HealthCheckDetail] = {}

    async def run_check(name: str, func: typing.Callable[[], typing.Awaitable[None]]) -> tuple[str, HealthCheckDetail]:
        start = time.perf_counter()
        try:
            await func()
            elapsed = (time.perf_counter() - start) * 1000
            return name, {"status": "ok", "response_time_ms": int(elapsed)}
        except Exception as e:
            elapsed = (time.perf_counter() - start) * 1000
            pytilpack.logging.exception_with_dedup(
                logger,
                e,
                f"Health check failed: {name}",
                dedup_window=dedup_window,
                now=now,
            )
            return name, HealthCheckDetail(
                status="fail",
                response_time_ms=int(elapsed),
                error=f"{e.__class__.__name__}: {e}",
            )

    tasks = [run_check(name, func) for name, func in checks]
    done = await asyncio.gather(*tasks)

    for name, result in done:
        details[name] = result

    uptime = now - start_time
    overall_status: typing.Literal["ok", "fail"] = "ok" if all(v["status"] == "ok" for v in details.values()) else "fail"

    result = HealthCheckResult(status=overall_status, checked=str(checked), uptime=str(uptime))
    if output_details:
        result["details"] = details
    return result
