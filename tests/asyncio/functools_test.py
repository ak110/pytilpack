import asyncio
import threading

import pytest

import pytilpack.asyncio


@pytest.mark.asyncio
async def test_run_sync():

    @pytilpack.asyncio.run_sync
    def sync_func(a: int, k: int) -> str:
        return str(a + k)

    assert await sync_func(1, k=2) == "3"


@pytest.mark.asyncio
async def test_acquire_with_timeout():
    lock = asyncio.Lock()
    async with pytilpack.asyncio.acquire_with_timeout(lock, 0.001) as acquired:
        assert acquired and lock.locked()
    assert not lock.locked()

    async with lock:
        async with pytilpack.asyncio.acquire_with_timeout(lock, 0.001) as acquired:
            assert not acquired and lock.locked()
        assert lock.locked()


async def async_func():
    await asyncio.sleep(0.0)
    return "Done"


@pytest.mark.asyncio(loop_scope="function")
async def test_run():
    await asyncio.to_thread(_sync_test_run)


def _sync_test_run():
    for _ in range(3):
        assert pytilpack.asyncio.run(async_func()) == "Done"


@pytest.mark.asyncio
async def test_run_async():
    for _ in range(3):
        assert pytilpack.asyncio.run(async_func()) == "Done"


async def _independent_coro() -> str:
    await asyncio.sleep(0)
    return "ok"


@pytest.mark.asyncio(loop_scope="function")
async def test_run_preserves_parent_loop_queue() -> None:
    queue: asyncio.Queue[str] = asyncio.Queue()
    await queue.put("before")

    assert pytilpack.asyncio.run(_independent_coro()) == "ok"

    assert await queue.get() == "before"
    await queue.put("after")
    assert await queue.get() == "after"


@pytest.mark.asyncio(loop_scope="function")
async def test_run_preserves_parent_loop_background_task() -> None:
    progress: list[int] = []

    async def background() -> None:
        for i in range(3):
            progress.append(i)
            await asyncio.sleep(0)

    task = asyncio.create_task(background())
    await asyncio.sleep(0)

    assert pytilpack.asyncio.run(_independent_coro()) == "ok"

    await task
    assert progress == [0, 1, 2]


def test_run_from_non_async_context() -> None:
    assert pytilpack.asyncio.run(_independent_coro()) == "ok"


@pytest.mark.asyncio
async def test_run_in_thread():

    caller = threading.get_ident()

    @pytilpack.asyncio.run_in_thread
    async def add(a: int, k: int) -> tuple[int, int]:
        return a + k, threading.get_ident()

    for a, k, expected in [(1, 2, 3), (10, 20, 30)]:
        result, thread = await add(a, k=k)
        assert result == expected
        assert thread != caller


@pytest.mark.asyncio
async def test_run_in_thread_cancel_does_not_block_loop() -> None:
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    @pytilpack.asyncio.run_in_thread
    async def block() -> None:
        started.set()
        release.wait(timeout=10)
        finished.set()

    task = asyncio.ensure_future(block())
    try:
        assert await asyncio.to_thread(started.wait, 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not finished.is_set()
    finally:
        release.set()
    assert await asyncio.to_thread(finished.wait, 10)


def test_run_in_thread_cancelled_work_finishes_before_asyncio_run_returns() -> None:
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    @pytilpack.asyncio.run_in_thread
    async def block() -> None:
        started.set()
        release.wait(timeout=10)
        await asyncio.sleep(0.1)
        finished.set()

    async def main() -> None:
        task = asyncio.ensure_future(block())
        assert await asyncio.to_thread(started.wait, 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not finished.is_set()
        release.set()

    asyncio.run(main())
    assert finished.is_set()
