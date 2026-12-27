import asyncio
import types

import pytest

import pytilpack.ratelimit


@pytest.mark.asyncio
async def test_ratelimit_burst_and_refill(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0
    delays: list[float] = []

    async def advance(delay: float) -> None:
        nonlocal now
        assert len(delays) < 2
        delays.append(delay)
        now += delay

    monkeypatch.setattr(pytilpack.ratelimit, "time", types.SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(pytilpack.ratelimit, "asyncio", types.SimpleNamespace(Lock=asyncio.Lock, sleep=advance))
    limiter = pytilpack.ratelimit.RateLimiter(rate=2, per=1)
    async with limiter:
        await limiter.acquire()
        assert now == 0
    await limiter.acquire()
    assert delays == [0.5]

    now += 10
    await limiter.acquire()
    await limiter.acquire()
    assert delays == [0.5]
    await limiter.acquire()
    assert delays == [0.5, 0.5]


@pytest.mark.asyncio
async def test_ratelimit_rate_below_one(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0
    delays: list[float] = []

    async def advance(delay: float) -> None:
        nonlocal now
        assert len(delays) < 2
        delays.append(delay)
        now += delay

    monkeypatch.setattr(pytilpack.ratelimit, "time", types.SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(pytilpack.ratelimit, "asyncio", types.SimpleNamespace(Lock=asyncio.Lock, sleep=advance))
    limiter = pytilpack.ratelimit.RateLimiter(rate=0.5, per=1.0)
    await limiter.acquire()
    assert not delays
    await limiter.acquire()
    await limiter.acquire()
    assert delays == [2.0, 2.0]


@pytest.mark.parametrize(
    ("rate", "per"),
    [(0, 1), (-1, 1), (1, 0), (1, -1), (float("nan"), 1), (1, float("nan")), (1, float("inf")), (1e-300, 1e100)],
)
def test_ratelimit_invalid_arguments(rate: float, per: float) -> None:
    with pytest.raises(ValueError):
        pytilpack.ratelimit.RateLimiter(rate=rate, per=per)
