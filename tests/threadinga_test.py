import asyncio
import concurrent.futures
import threading

import pytest

import pytilpack.threadinga


@pytest.fixture(autouse=True)
def _three_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pytilpack.threadinga.multiprocessing, "cpu_count", lambda: 3)


@pytest.mark.asyncio
async def test_parallel():
    barrier = threading.Barrier(3, timeout=5)

    async def func(x: int) -> int:
        barrier.wait()
        return x + 1

    assert await pytilpack.threadinga.parallel(
        [lambda x=x: func(x) for x in range(3)]  # type: ignore[misc]
    ) == [1, 2, 3]


@pytest.mark.asyncio
async def test_parallel_for():
    barrier = threading.Barrier(3, timeout=5)

    async def func(x: int) -> int:
        barrier.wait()
        return x + 1

    assert await pytilpack.threadinga.parallel_for(func, 3) == [1, 2, 3]


@pytest.mark.asyncio
async def test_parallel_foreach():
    barrier = threading.Barrier(3, timeout=5)

    async def func(x: int) -> int:
        barrier.wait()
        return x + 1

    assert await pytilpack.threadinga.parallel_foreach(func, range(3)) == [1, 2, 3]


@pytest.mark.asyncio(loop_scope="function")
async def test_parallel_does_not_occupy_default_executor() -> None:
    asyncio.get_running_loop().set_default_executor(concurrent.futures.ThreadPoolExecutor(max_workers=1))
    started = threading.Event()
    release = threading.Event()

    async def func() -> int:
        started.set()
        assert release.wait(timeout=10)
        return threading.get_ident()

    task = asyncio.create_task(pytilpack.threadinga.parallel([func] * 10, max_workers=2))
    try:
        async with asyncio.timeout(5):
            assert await asyncio.to_thread(started.wait, 5)
            assert await asyncio.to_thread(lambda: "done") == "done"
        assert not task.done()
    finally:
        release.set()
    assert len(set(await task)) <= 2


@pytest.mark.asyncio
async def test_parallel_cancel_does_not_run_queued() -> None:
    started = threading.Event()
    release = threading.Event()
    workers: list[threading.Thread] = []
    ran: list[str] = []

    async def running() -> None:
        workers.append(threading.current_thread())
        started.set()
        release.wait(timeout=10)
        ran.append("running")

    async def queued() -> None:
        ran.append("queued")

    task = asyncio.create_task(pytilpack.threadinga.parallel([running, queued], max_workers=1))
    try:
        assert await asyncio.to_thread(started.wait, 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not ran
    finally:
        release.set()
    await asyncio.to_thread(workers[0].join, 10)
    assert not workers[0].is_alive()
    assert ran == ["running"]


def test_parallel_remaining_work_finishes_before_asyncio_run_returns() -> None:
    release = threading.Event()
    finished: list[int] = []

    async def fail() -> None:
        raise RuntimeError("test")

    async def work() -> None:
        assert release.wait(timeout=10)
        await asyncio.sleep(0.05)
        finished.append(1)

    async def main() -> None:
        with pytest.raises(RuntimeError, match="test"):
            await pytilpack.threadinga.parallel([fail, work, work, work], max_workers=2)
        assert not finished
        release.set()

    asyncio.run(main())
    assert len(finished) == 3
