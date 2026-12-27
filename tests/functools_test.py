import asyncio
import logging
import sys
import types
import typing

import pytest
import requests

import pytilpack.functools


@pytest.mark.asyncio
async def test_retry() -> None:
    call_count = 0

    @pytilpack.functools.retry(2, initial_delay=0, exponential_base=0)
    def f_sync():
        nonlocal call_count
        call_count += 1

    f_sync()
    assert call_count == 1

    call_count = 0

    @pytilpack.functools.retry(2, initial_delay=0, exponential_base=0)
    def f_sync_err():
        nonlocal call_count
        call_count += 1
        raise RuntimeError("test")

    with pytest.raises(RuntimeError):
        f_sync_err()
    assert call_count == 3

    call_count = 0

    @pytilpack.functools.retry(2, initial_delay=0, exponential_base=0)
    async def f_async():
        nonlocal call_count
        call_count += 1

    await f_async()
    assert call_count == 1

    call_count = 0

    @pytilpack.functools.retry(2, initial_delay=0, exponential_base=0)
    async def f_async_err():
        nonlocal call_count
        call_count += 1
        raise RuntimeError("test")

    with pytest.raises(RuntimeError):
        await f_async_err()
    assert call_count == 3


@pytest.mark.asyncio
async def test_retry_async_wait_runs_other_tasks() -> None:
    other_done = asyncio.Event()
    attempts = 0

    async def other() -> None:
        other_done.set()

    @pytilpack.functools.retry(1, initial_delay=0.001)
    async def f() -> bool:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("test")
        return other_done.is_set()

    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(other())
        assert await f()


class _StatusCodeError(Exception):
    def __init__(self, status_code: int) -> None:
        super().__init__(f"status_code={status_code}")
        self.status_code = status_code


@pytest.mark.asyncio
async def test_retry_default_status_codes() -> None:
    call_count = 0

    @pytilpack.functools.retry(max_retries=2, initial_delay=0, exponential_base=0)
    def f_sync(status_code: int):
        nonlocal call_count
        call_count += 1
        raise _StatusCodeError(status_code)

    @pytilpack.functools.retry(max_retries=2, initial_delay=0, exponential_base=0)
    async def f_async(status_code: int):
        nonlocal call_count
        call_count += 1
        raise _StatusCodeError(status_code)

    for status_code in (408, 429, 500, 502, 503, 504, 529):
        call_count = 0
        with pytest.raises(_StatusCodeError):
            f_sync(status_code)
        assert call_count == 3, f"sync: status_code={status_code}"

        call_count = 0
        with pytest.raises(_StatusCodeError):
            await f_async(status_code)
        assert call_count == 3, f"async: status_code={status_code}"

    call_count = 0
    with pytest.raises(_StatusCodeError):
        f_sync(404)
    assert call_count == 1

    call_count = 0
    with pytest.raises(_StatusCodeError):
        await f_async(404)
    assert call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("duration", [0.124, 0.125])
@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
async def test_warn_if_slow(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch, duration: float, is_async: bool
) -> None:
    ticks = iter((0.0, duration))
    monkeypatch.setattr(pytilpack.functools, "time", types.SimpleNamespace(perf_counter=lambda: next(ticks)))

    @pytilpack.functools.warn_if_slow(threshold_seconds=0.125)
    def sync_call(x: int, *, label: str) -> str:
        return f"{x}-{label}"

    @pytilpack.functools.warn_if_slow(threshold_seconds=0.125)
    async def async_call(x: int, *, label: str) -> str:
        return f"{x}-{label}"

    with caplog.at_level(logging.WARNING):
        result = await async_call(42, label="test") if is_async else sync_call(42, label="test")
    assert result == "42-test"
    if duration < 0.125:
        assert not caplog.records
    else:
        assert len(caplog.records) == 1
        (record,) = caplog.records
        assert record.levelno == logging.WARNING
        assert ("async_call" if is_async else "sync_call") in record.getMessage()


@pytest.mark.asyncio
async def test_retry_override() -> None:
    call_count = 0

    @pytilpack.functools.retry(max_retries=5, initial_delay=0, exponential_base=0)
    def f(retry=None):
        del retry  # noqa
        nonlocal call_count
        call_count += 1
        raise RuntimeError("test")

    with pytest.raises(RuntimeError):
        f()
    assert call_count == 6

    call_count = 0
    with pytest.raises(RuntimeError):
        f(retry=pytilpack.functools.Retry(max_retries=2))
    assert call_count == 3

    call_count = 0
    with pytest.raises(RuntimeError):
        f(retry=pytilpack.functools.Retry(max_retries=1))
    assert call_count == 2

    call_count = 0

    @pytilpack.functools.retry(max_retries=5, initial_delay=0, exponential_base=0)
    async def f_async(retry=None):
        del retry  # noqa
        nonlocal call_count
        call_count += 1
        raise RuntimeError("test")

    with pytest.raises(RuntimeError):
        await f_async()
    assert call_count == 6

    call_count = 0
    with pytest.raises(RuntimeError):
        await f_async(retry=pytilpack.functools.Retry(max_retries=2))
    assert call_count == 3


@pytest.mark.asyncio
async def test_retry_should_retry() -> None:

    def should_retry_func(exc: Exception) -> bool:
        return isinstance(exc, ValueError)

    call_count = 0

    @pytilpack.functools.retry(max_retries=3, initial_delay=0, exponential_base=0, should_retry=should_retry_func)
    def f(error_type: type[Exception]):
        nonlocal call_count
        call_count += 1
        raise error_type("test")

    call_count = 0
    with pytest.raises(ValueError):
        f(ValueError)
    assert call_count == 4

    call_count = 0
    with pytest.raises(RuntimeError):
        f(RuntimeError)
    assert call_count == 1

    @pytilpack.functools.retry(max_retries=3, initial_delay=0, exponential_base=0, should_retry=should_retry_func)
    async def f_async(error_type: type[Exception]):
        nonlocal call_count
        call_count += 1
        raise error_type("test")

    call_count = 0
    with pytest.raises(ValueError):
        await f_async(ValueError)
    assert call_count == 4

    call_count = 0
    with pytest.raises(RuntimeError):
        await f_async(RuntimeError)
    assert call_count == 1


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "retry_after,exponential_base,expected_waits", [(1, 1, [1, 1, 1]), (2, 1, [2, 2]), (None, 2, [1, 2, 4])]
)
async def test_retry_override_total_delay(
    monkeypatch: pytest.MonkeyPatch,
    is_async: bool,
    retry_after: int | None,
    exponential_base: int,
    expected_waits: list[int],
) -> None:

    waits: list[float] = []

    def sleep(delay: float, **kwargs: typing.Any) -> None:
        del kwargs
        waits.append(delay)

    async def async_sleep(delay: float, **kwargs: typing.Any) -> None:
        del kwargs
        waits.append(delay)

    monkeypatch.setattr(pytilpack.functools.time, "sleep", sleep)
    monkeypatch.setattr(pytilpack.functools.asyncio, "sleep", async_sleep)
    response = requests.Response()
    response.status_code = 429
    if retry_after is not None:
        response.headers["Retry-After"] = str(retry_after)
    override = pytilpack.functools.Retry(max_retries=3, exponential_base=exponential_base, max_jitter=0)
    call_count = 0

    @pytilpack.functools.retry(max_retries=1, initial_delay=1, exponential_base=1)
    def f_sync(retry=None):
        del retry  # noqa
        nonlocal call_count
        call_count += 1
        raise requests.HTTPError(response=response)

    @pytilpack.functools.retry(max_retries=1, initial_delay=1, exponential_base=1)
    async def f_async(retry=None):
        del retry  # noqa
        nonlocal call_count
        call_count += 1
        raise requests.HTTPError(response=response)

    with pytest.raises(requests.HTTPError):
        if is_async:
            await f_async(retry=override)
        else:
            f_sync(retry=override)
    assert call_count == len(expected_waits) + 1
    assert waits == expected_waits


def test_retry_override_should_retry() -> None:
    call_count = 0

    @pytilpack.functools.retry(max_retries=3, initial_delay=0, exponential_base=0)
    def f(retry=None, error_type: type[Exception] = RuntimeError):
        del retry  # noqa
        nonlocal call_count
        call_count += 1
        raise error_type("test")

    with pytest.raises(RuntimeError):
        f()
    assert call_count == 4

    def custom_should_retry(exc: Exception) -> bool:
        return isinstance(exc, ValueError)

    call_count = 0
    with pytest.raises(RuntimeError):
        f(retry=pytilpack.functools.Retry(should_retry=custom_should_retry), error_type=RuntimeError)
    assert call_count == 1

    call_count = 0
    with pytest.raises(ValueError):
        f(retry=pytilpack.functools.Retry(should_retry=custom_should_retry), error_type=ValueError)
    assert call_count == 4


@pytest.mark.asyncio
async def test_aretry() -> None:
    attempts = 0

    async def fetch() -> int:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TimeoutError
        return attempts

    with pytest.warns(DeprecationWarning, match="pytilpack.functools.retry"):
        wrapped = pytilpack.functools.aretry(max_retries=1, initial_delay=0, max_jitter=0)(fetch)
    assert await wrapped() == 2


@pytest.mark.asyncio
async def test_retry_passes_own_retry_argument() -> None:

    @pytilpack.functools.retry(max_retries=1, initial_delay=0)
    def f(retry: typing.Any = True) -> typing.Any:
        return retry

    @pytilpack.functools.retry(max_retries=1, initial_delay=0)
    async def f_async(retry: typing.Any = True) -> typing.Any:
        return retry

    for value in (False, None, 3):
        assert f(retry=value) is value
        assert await f_async(retry=value) is value
    assert f(retry=pytilpack.functools.Retry(max_retries=2)) is True

    @pytilpack.functools.retry(max_retries=1, initial_delay=0)
    def no_retry_arg(x: int) -> int:
        return x

    @pytilpack.functools.retry(max_retries=1, initial_delay=0)
    async def no_retry_arg_async(x: int) -> int:
        return x

    assert no_retry_arg(1, retry=None) == 1  # type: ignore[call-arg]  # ty: ignore[unknown-argument]
    assert await no_retry_arg_async(2, retry=None) == 2  # type: ignore[call-arg]  # ty: ignore[unknown-argument]

    @pytilpack.functools.retry(max_retries=1, initial_delay=0)
    def kwargs_only(**kw: typing.Any) -> dict[str, typing.Any]:
        return kw

    @pytilpack.functools.retry(max_retries=1, initial_delay=0)
    async def kwargs_only_async(**kw: typing.Any) -> dict[str, typing.Any]:
        return kw

    assert kwargs_only(a=1, retry=None) == {"a": 1}
    assert await kwargs_only_async(a=2, retry=None) == {"a": 2}


@pytest.mark.asyncio
async def test_retry_forward_ref_annotation() -> None:
    @pytilpack.functools.retry(max_retries=1, initial_delay=0)
    def f(x: "_LaterType") -> "_LaterType":
        return x

    if sys.version_info >= (3, 14):

        @pytilpack.functools.retry(max_retries=1, initial_delay=0)
        async def f_async(x: _LaterType) -> _LaterType:  # noqa: F821  # type: ignore[name-defined]  # ty: ignore[unresolved-reference]
            return x
    else:

        @pytilpack.functools.retry(max_retries=1, initial_delay=0)
        async def f_async(x: "_LaterType") -> "_LaterType":
            return x

    class _LaterType:
        pass

    obj = _LaterType()
    assert f(obj, retry=None) is obj  # type: ignore[call-arg]  # ty: ignore[unknown-argument]
    assert await f_async(obj, retry=None) is obj  # type: ignore[call-arg]  # ty: ignore[unknown-argument]


@pytest.mark.parametrize("override", [False, True])
def test_retry_accepts_one_shot_iterators(override: bool) -> None:
    def settings() -> dict[str, typing.Any]:
        return {
            "max_retries": 3,
            "initial_delay": 0,
            "includes": iter([RuntimeError]),
            "excludes": iter([NotImplementedError]),
            "retry_status_codes": iter([503]),
        }

    errors: list[Exception] = []
    calls = 0

    decorator_settings = {} if override else settings()

    @pytilpack.functools.retry(**decorator_settings)
    def f() -> None:
        nonlocal calls
        calls += 1
        raise errors[min(calls, len(errors)) - 1]

    kwargs: dict[str, typing.Any] = {"retry": pytilpack.functools.Retry(**settings())} if override else {}
    unavailable = RuntimeError()
    unavailable.status_code = 503  # type: ignore[attr-defined]
    # pyfltr: allow-comment 2回の呼び出しで、includesとretry_status_codesの判定が保たれる
    for _ in range(2):
        errors[:] = [unavailable]
        calls = 0
        with pytest.raises(RuntimeError):
            f(**kwargs)
        assert calls == 4
    # pyfltr: allow-comment 2回目の失敗でも、excludesの判定が保たれる
    errors[:] = [unavailable, NotImplementedError()]
    calls = 0
    with pytest.raises(NotImplementedError):
        f(**kwargs)
    assert calls == 2


def test_retry_first_delay_is_limited_by_max_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    delays: list[float] = []
    monkeypatch.setattr(pytilpack.functools, "time", types.SimpleNamespace(sleep=delays.append))

    @pytilpack.functools.retry(max_retries=2, initial_delay=10, max_jitter=0)
    def f(**_: typing.Any) -> None:
        raise RuntimeError("test")

    with pytest.raises(RuntimeError):
        f(retry=pytilpack.functools.Retry(max_delay=5))
    assert delays == [5, 5]
