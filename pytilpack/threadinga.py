__lazy_modules__ = ["asyncio", "concurrent.futures", "contextvars", "multiprocessing", "typing"]

import asyncio
import concurrent.futures
import contextvars
import multiprocessing
import typing


async def parallel[T](
    funcs: list[typing.Callable[[], typing.Coroutine[typing.Any, typing.Any, T]]],
    max_workers: int | None = None,
    timeout: float | None = None,
) -> list[T]:
    def _thread(
        context: contextvars.Context,
        func: typing.Callable[[], typing.Coroutine[typing.Any, typing.Any, T]],
    ) -> T:
        return context.run(lambda: asyncio.run(func()))

    # pyfltr: allow-comment デフォルトのExecutorを使うと、呼び出し側の`asyncio.to_thread`が空きを待たされる。
    loop = asyncio.get_running_loop()
    executor = concurrent.futures.ThreadPoolExecutor(
        max_workers=max_workers if max_workers is not None else multiprocessing.cpu_count()
    )
    try:
        tasks = [loop.run_in_executor(executor, _thread, contextvars.copy_context(), func) for func in funcs]
    finally:
        # pyfltr: allow-comment 投入済みの処理は最後まで動く。終了を待つと、イベントループが止まる。
        executor.shutdown(wait=False)
    try:
        return list(await asyncio.wait_for(asyncio.gather(*tasks), timeout=timeout))
    except BaseException:
        # pyfltr: allow-comment asyncio.runは、デフォルトのExecutorの終了を待つ。残る処理も待たせる。
        _ = loop.run_in_executor(None, executor.shutdown)
        raise


async def parallel_for[T](func: typing.Callable[[int], typing.Coroutine[typing.Any, typing.Any, T]], n: int) -> list[T]:
    return await parallel([lambda i=i: func(i) for i in range(n)])  # type: ignore[misc]


async def parallel_foreach[T, U](
    func: typing.Callable[[U], typing.Coroutine[typing.Any, typing.Any, T]], items: typing.Iterable[U]
) -> list[T]:
    return await parallel([lambda item=item: func(item) for item in items])  # type: ignore[misc]
