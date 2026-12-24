import asyncio
import threading

import pytest

import pytilpack.asyncio.threadpool

_HANG_TIMEOUT = 30


async def _async_add(a: int, b: int) -> int:
    await asyncio.sleep(0.001)
    return a + b


async def _async_mul(a: int, b: int) -> int:
    await asyncio.sleep(0.001)
    return a * b


def test_thread_pool_submit() -> None:
    with pytilpack.asyncio.threadpool.ThreadPool(max_workers=2) as pool:
        future = pool.submit(_async_add(1, 2))
        assert future.result(timeout=_HANG_TIMEOUT) == 3

        future = pool.submit(_async_mul(3, 4))
        assert future.result(timeout=_HANG_TIMEOUT) == 12


def test_thread_pool_map() -> None:
    with pytilpack.asyncio.threadpool.ThreadPool(max_workers=2) as pool:
        coros = [_async_add(i, i + 1) for i in range(5)]
        futures = pool.map(coros)
        assert len(futures) == 5
        results = [f.result(timeout=_HANG_TIMEOUT) for f in futures]
        assert results == [1, 3, 5, 7, 9]


def test_thread_pool_shutdown() -> None:
    pool = pytilpack.asyncio.threadpool.ThreadPool(max_workers=2)
    pool.submit(_async_add(1, 2))
    pool.shutdown()
    for worker in pool.workers:
        assert worker.thread is None


@pytest.mark.asyncio
async def test_thread_pool_ashutdown() -> None:
    pool = pytilpack.asyncio.threadpool.ThreadPool(max_workers=2)
    pool.submit(_async_add(1, 2))
    await pool.ashutdown()
    for worker in pool.workers:
        assert worker.thread is None


@pytest.mark.asyncio
async def test_thread_pool_async_context_manager() -> None:
    async with pytilpack.asyncio.threadpool.ThreadPool(max_workers=2) as pool:
        future = pool.submit(_async_add(5, 6))
        assert future.result(timeout=_HANG_TIMEOUT) == 11
    for worker in pool.workers:
        assert worker.thread is None


def test_worker_thread() -> None:
    worker = pytilpack.asyncio.threadpool.WorkerThread(name="test-worker")
    _assert_worker_rejects_submit(worker)
    assert worker.thread is None and worker.loop is None
    worker.start()
    try:
        assert worker.thread is not None and worker.loop is not None
        thread = worker.thread
        worker.start()
        assert worker.thread is thread
        assert worker.submit(_async_add(10, 20)).result(timeout=_HANG_TIMEOUT) == 30
    finally:
        worker.stop()
    worker.stop()
    assert worker.thread is None and worker.loop is None and worker.stopped.is_set()
    _assert_worker_rejects_submit(worker)


def _assert_worker_rejects_submit(worker: pytilpack.asyncio.threadpool.WorkerThread) -> None:
    coro = _async_add(1, 2)
    try:
        with pytest.raises(RuntimeError, match="^worker not started$"):
            worker.submit(coro)
    finally:
        coro.close()  # pylint: disable=no-member


def test_worker_start_waits_for_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = pytilpack.asyncio.threadpool.WorkerThread(name="starting-worker")
    new_event_loop = asyncio.new_event_loop
    preparing = threading.Event()
    proceed = threading.Event()
    started = threading.Event()

    def prepare_loop() -> asyncio.AbstractEventLoop:
        preparing.set()
        assert proceed.wait(timeout=_HANG_TIMEOUT)
        return new_event_loop()

    def start() -> None:
        worker.start()
        started.set()

    monkeypatch.setattr(asyncio, "new_event_loop", prepare_loop)
    starter = threading.Thread(target=start)
    starter.start()
    try:
        assert preparing.wait(timeout=_HANG_TIMEOUT)
        assert worker.thread is not None and worker.loop is None
        assert not started.is_set()
        _assert_worker_rejects_submit(worker)
        proceed.set()
        assert started.wait(timeout=_HANG_TIMEOUT)
        assert worker.submit(_async_add(1, 2)).result(timeout=_HANG_TIMEOUT) == 3
    finally:
        proceed.set()
        starter.join(timeout=_HANG_TIMEOUT)
        worker.stop()
        assert not starter.is_alive()


def test_worker_restart_waits_for_cleanup() -> None:
    worker = pytilpack.asyncio.threadpool.WorkerThread(name="restart-worker")
    worker.start()
    worker.stop()
    started = threading.Event()
    cleaning = threading.Event()
    finish = threading.Event()
    stopped = threading.Event()

    async def work() -> None:
        started.set()
        try:
            await asyncio.Future()
        finally:
            cleaning.set()
            await asyncio.to_thread(finish.wait)

    def stop() -> None:
        worker.stop()
        stopped.set()

    worker.start()
    future = worker.submit(work())
    thread = threading.Thread(target=stop)
    try:
        assert started.wait(timeout=_HANG_TIMEOUT)
        assert not worker.stopped.is_set()
        thread.start()
        assert cleaning.wait(timeout=_HANG_TIMEOUT)
        assert not stopped.is_set()
        with pytest.raises(RuntimeError) as exc_info:
            worker.start()
        assert str(exc_info.value) == "ワーカーは停止処理中です。stop() の完了を待ってから start() を再試行してください。"
        _assert_worker_rejects_submit(worker)
    finally:
        finish.set()
        if thread.ident is not None:
            thread.join(timeout=_HANG_TIMEOUT)
        else:
            worker.stop()
        assert not thread.is_alive()
        assert future.done()
    assert worker.thread is None and worker.loop is None
    worker.start()
    try:
        assert worker.submit(_async_add(1, 2)).result(timeout=_HANG_TIMEOUT) == 3
    finally:
        worker.stop()


def test_submit_after_shutdown() -> None:
    pool = pytilpack.asyncio.threadpool.ThreadPool(max_workers=1)
    try:
        assert pool.submit(_async_add(1, 2)).result(timeout=_HANG_TIMEOUT) == 3
    finally:
        pool.shutdown()
    pool.shutdown()
    coro = _async_add(1, 2)
    try:
        with pytest.raises(RuntimeError):
            pool.submit(coro)
    finally:
        coro.close()  # pylint: disable=no-member


def test_thread_pool_destructor(caplog: pytest.LogCaptureFixture) -> None:
    started = threading.Event()
    stopped = threading.Event()

    async def wait_for_stop() -> None:
        try:
            started.set()
            await asyncio.Future()
        finally:
            stopped.set()

    pool = pytilpack.asyncio.threadpool.ThreadPool(max_workers=2)
    pool.submit(wait_for_stop())
    assert started.wait(timeout=_HANG_TIMEOUT)
    with caplog.at_level("WARNING", logger="pytilpack.asyncio.threadpool"):
        del pool
    assert stopped.wait(timeout=_HANG_TIMEOUT)
    assert any(record.name == "pytilpack.asyncio.threadpool" and record.levelname == "WARNING" for record in caplog.records)
