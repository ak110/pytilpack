__lazy_modules__ = [
    "asyncio",
    "concurrent.futures",
    "contextlib",
    "contextvars",
    "dataclasses",
    "logging",
    "pytilpack.asyncio",
    "pytilpack.paginator",
    "pytilpack.sqlalchemy._base",
    "sqlalchemy",
    "sqlalchemy.event",
    "sqlalchemy.ext.asyncio",
    "sqlalchemy.sql.base",
    "threading",
    "typing",
    "weakref",
]

import asyncio
import concurrent.futures
import contextlib
import contextvars
import dataclasses
import logging
import threading
import typing
import weakref

import sqlalchemy
import sqlalchemy.event
import sqlalchemy.ext.asyncio
import sqlalchemy.sql.base

import pytilpack.asyncio
import pytilpack.paginator
from pytilpack.sqlalchemy._base import (
    _count_query,
    _engine_kwargs,
    _id_filter,
    _page_query,
    _query_options,
    _QueryMixin,
    _ReprMixin,
    _require_instance,
    _session_log_message,
    _ToDictMixin,
    _UniqueIDMixin,
    _WaitForConnectionState,
)

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class _InitArgs:
    url: str | sqlalchemy.engine.URL
    autoflush: bool
    expire_on_commit: bool
    engine_kwargs: dict


type _EngineAndSessionmaker = tuple[
    sqlalchemy.ext.asyncio.AsyncEngine,
    sqlalchemy.ext.asyncio.async_sessionmaker[sqlalchemy.ext.asyncio.AsyncSession],
]


class _LoopEngines:
    # pyfltr: allow-comment 接続はループをまたいで使えないため、エンジンをイベントループごとに持つ。
    # pyfltr: allow-comment ループの外で作ったエンジンはスレッドごとに預かり、そのスレッドで最初に使ったループへ引き渡す。
    def __init__(self, create: typing.Callable[[], _EngineAndSessionmaker]) -> None:
        self._create = create
        self._lock = threading.Lock()
        self._by_loop: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _EngineAndSessionmaker] = (
            weakref.WeakKeyDictionary()
        )
        self._unbound = threading.local()

    def get(self) -> _EngineAndSessionmaker:
        loop = _running_loop()
        if loop is None:
            pair: _EngineAndSessionmaker | None = getattr(self._unbound, "pair", None)
            if pair is None:
                pair = self._create()
                self._unbound.pair = pair
            return pair
        with self._lock:
            pair = self._by_loop.get(loop)
            if pair is None:
                pair = getattr(self._unbound, "pair", None)
                self._unbound.pair = None
                if pair is None:
                    pair = self._create()
                self._by_loop[loop] = pair
            return pair

    def take_unbound(self) -> _EngineAndSessionmaker | None:
        pair: _EngineAndSessionmaker | None = getattr(self._unbound, "pair", None)
        if pair is not None:
            self._unbound.pair = None
        return pair

    def current_engine(self) -> sqlalchemy.ext.asyncio.AsyncEngine | None:
        loop = _running_loop()
        if loop is not None:
            with self._lock:
                pair = self._by_loop.get(loop)
            if pair is not None:
                return pair[0]
        unbound: _EngineAndSessionmaker | None = getattr(self._unbound, "pair", None)
        return unbound[0] if unbound is not None else None

    def bind_to_running_loop(self, pair: _EngineAndSessionmaker) -> None:
        loop = _running_loop()
        assert loop is not None
        with self._lock:
            self._by_loop[loop] = pair

    def pop(self) -> list[sqlalchemy.ext.asyncio.AsyncEngine]:
        engines: list[sqlalchemy.ext.asyncio.AsyncEngine] = []
        loop = _running_loop()
        if loop is not None:
            with self._lock:
                pair = self._by_loop.pop(loop, None)
            if pair is not None:
                engines.append(pair[0])
        unbound: _EngineAndSessionmaker | None = getattr(self._unbound, "pair", None)
        if unbound is not None:
            self._unbound.pair = None
            engines.append(unbound[0])
        return engines


def _running_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _is_sqlite_memory_url(url: str | sqlalchemy.engine.URL) -> bool:
    parsed = sqlalchemy.make_url(url)
    if parsed.get_backend_name() != "sqlite":
        return False
    db = parsed.database
    if db in (None, "", ":memory:"):
        return True
    if parsed.query.get("mode") == "memory":
        return True
    return db.startswith("file::memory:")


def _copy_connect_listeners(
    source: sqlalchemy.ext.asyncio.AsyncEngine,
    target: sqlalchemy.ext.asyncio.AsyncEngine,
) -> None:
    target_dispatch: typing.Any = target.sync_engine.pool.dispatch
    source_dispatch: typing.Any = source.sync_engine.pool.dispatch
    default_listeners = set(target_dispatch.connect.listeners)
    for listener in source_dispatch.connect.listeners:
        if listener not in default_listeners and not getattr(listener, "__module__", "").startswith("sqlalchemy."):
            sqlalchemy.event.listen(target.sync_engine, "connect", listener)


class _MemoryRunner:
    # pyfltr: allow-comment メモリーDBの内容を同じスレッドの連続するrun_with_sessionで保つため、専用スレッドとループを保持する。
    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        self._ready.wait()

    def _serve(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.call_soon(self._ready.set)
        try:
            self._loop.run_forever()
        finally:
            self._loop.close()

    def run[T](self, coro: typing.Coroutine[typing.Any, typing.Any, T]) -> T:
        ctx = contextvars.copy_context()
        future: concurrent.futures.Future[T] = concurrent.futures.Future()
        done_event = threading.Event()
        task_holder: list[asyncio.Task[T]] = []

        def _start() -> None:
            task = self._loop.create_task(coro, context=ctx)
            task_holder.append(task)

            def _on_done(done_task: asyncio.Task[T]) -> None:
                try:
                    if future.done():
                        return
                    if done_task.cancelled():
                        future.cancel()
                    elif (exc := done_task.exception()) is not None:
                        future.set_exception(exc)
                    else:
                        future.set_result(done_task.result())
                finally:
                    done_event.set()

            task.add_done_callback(_on_done)

        def _cancel() -> None:
            if task_holder and not task_holder[0].done():
                task_holder[0].cancel()

        self._loop.call_soon_threadsafe(_start)
        try:
            while True:
                try:
                    return future.result(timeout=0.1)
                except concurrent.futures.TimeoutError:
                    pass
        except KeyboardInterrupt:
            self._loop.call_soon_threadsafe(_cancel)
            done_event.wait(timeout=5.0)
            raise

    def is_current_thread(self) -> bool:
        return self._thread is threading.current_thread()

    def close(self, cleanup: typing.Callable[[], typing.Coroutine[typing.Any, typing.Any, None]]) -> None:
        if not self._loop.is_closed() and not self.is_current_thread():
            try:
                asyncio.run_coroutine_threadsafe(cleanup(), self._loop).result()
            finally:
                self._loop.call_soon_threadsafe(self._loop.stop)
                self._thread.join()


class AsyncMixin(_QueryMixin, sqlalchemy.ext.asyncio.AsyncAttrs, _ReprMixin, _ToDictMixin):
    _init_args: _InitArgs | None = None

    _engines: _LoopEngines | None = None

    _memory_runners_lock: threading.Lock | None = None
    _memory_runners: dict[int, _MemoryRunner] | None = None

    session_var: contextvars.ContextVar[sqlalchemy.ext.asyncio.AsyncSession] = contextvars.ContextVar("session_var")

    @classmethod
    def init(
        cls,
        url: str | sqlalchemy.engine.URL,
        pool_size: int | None = None,
        max_overflow: int | None = None,
        pool_recycle: int | None = 280,
        pool_pre_ping: bool = True,
        autoflush: bool = True,
        expire_on_commit: bool = False,
        eagerly_init: bool = True,
        **kwargs: typing.Any,
    ) -> None:
        if cls._init_args is not None:
            raise RuntimeError(
                f"DB接続はすでに初期化されています。{cls.__qualname__}.init()はクラスごとに1回だけ呼び、"
                "初期化済みの接続をそのまま使う（term()の後も再初期化はできない）"
            )

        # pyfltr: allow-comment 複数のDBを同時に使えるよう、接続と同じくinit()を呼んだクラスごとに持つ。
        cls.session_var = contextvars.ContextVar("session_var")

        engine_kwargs = _engine_kwargs(kwargs, pool_size, max_overflow, pool_recycle, pool_pre_ping)

        cls._init_args = _InitArgs(
            url=url,
            autoflush=autoflush,
            expire_on_commit=expire_on_commit,
            engine_kwargs=engine_kwargs,
        )
        cls._engines = _LoopEngines(cls._create_engine_and_sessionmaker)
        if _is_sqlite_memory_url(url):
            cls._memory_runners_lock = threading.Lock()
            cls._memory_runners = {}
        else:
            cls._memory_runners_lock = None
            cls._memory_runners = None

        if eagerly_init:
            cls._get_engine_and_sessionmaker()

    @classmethod
    async def term(cls) -> None:
        if cls._init_args is None:
            logger.warning(f"未初期化時のterm()呼び出し。{cls.__qualname__}.init()前のため何もせずに戻った（対応不要）")
            return
        if cls._memory_runners is not None and cls._memory_runners_lock is not None:
            with cls._memory_runners_lock:
                runners = list(cls._memory_runners.values())
                cls._memory_runners.clear()
            for runner in runners:
                await asyncio.to_thread(runner.close, cls._dispose_current_loop_engines)
        await cls._dispose_current_loop_engines()

    @classmethod
    async def _dispose_current_loop_engines(cls) -> None:
        if cls._engines is None:
            return
        for engine in cls._engines.pop():
            await engine.dispose()

    @classmethod
    def _create_engine_and_sessionmaker(cls) -> _EngineAndSessionmaker:
        if cls._init_args is None:
            raise RuntimeError(f"init()が呼ばれていません。先に{cls.__qualname__}.init()でDB接続を初期化する")
        engine = sqlalchemy.ext.asyncio.create_async_engine(cls._init_args.url, **cls._init_args.engine_kwargs)
        sessionmaker = sqlalchemy.ext.asyncio.async_sessionmaker(
            engine,
            autoflush=cls._init_args.autoflush,
            expire_on_commit=cls._init_args.expire_on_commit,
        )
        return engine, sessionmaker

    @classmethod
    def _get_engine_and_sessionmaker(cls) -> _EngineAndSessionmaker:
        if cls._init_args is None or cls._engines is None:
            raise RuntimeError(f"init()が呼ばれていません。先に{cls.__qualname__}.init()でDB接続を初期化する")
        return cls._engines.get()

    @classmethod
    def engine(cls) -> sqlalchemy.ext.asyncio.AsyncEngine:
        return cls._get_engine_and_sessionmaker()[0]

    @classmethod
    def sessionmaker(
        cls,
    ) -> sqlalchemy.ext.asyncio.async_sessionmaker[sqlalchemy.ext.asyncio.AsyncSession]:
        return cls._get_engine_and_sessionmaker()[1]

    @classmethod
    def connect(cls) -> sqlalchemy.ext.asyncio.AsyncConnection:
        return cls.engine().connect()

    @classmethod
    @contextlib.asynccontextmanager
    async def session_scope(
        cls,
        name: str | None = None,
        log_level: int = logging.DEBUG,
    ):
        token = await cls.start_session(name=name, log_level=log_level)
        try:
            yield cls.session()
        finally:
            await cls.close_session(token, name=name, log_level=log_level)

    @classmethod
    async def start_session(
        cls, name: str | None = None, log_level: int = logging.DEBUG
    ) -> contextvars.Token[sqlalchemy.ext.asyncio.AsyncSession]:
        # arid: disable
        session = cls.sessionmaker()()  # pylint: disable=not-callable
        token = cls.session_var.set(session)
        try:
            if name is not None:
                logger.log(log_level, _session_log_message("開始", name, session))
        except BaseException:
            await cls.close_session(token)
            raise
        return token
        # arid: enable

    @classmethod
    async def close_session(
        cls,
        token: contextvars.Token[sqlalchemy.ext.asyncio.AsyncSession],
        name: str | None = None,
        log_level: int = logging.DEBUG,
    ) -> None:
        # arid: disable
        session = cls.session()
        try:
            if name is not None:
                logger.log(log_level, _session_log_message("終了", name, session))
        finally:
            try:
                await asafe_close(session)
            finally:
                cls.session_var.reset(token)
        # arid: enable

    # arid: disable
    @classmethod
    def session(cls) -> sqlalchemy.ext.asyncio.AsyncSession:
        sess = cls.session_var.get(None)
        if sess is None:
            raise RuntimeError(f"セッションが開始されていません。{cls.__qualname__}.start_session()を呼び出してください。")
        return sess

    # arid: enable

    @classmethod
    async def count(cls, query: sqlalchemy.Select | sqlalchemy.CompoundSelect) -> int:
        # pylint: disable=not-callable
        return await cls.scalar_one_or_none(_count_query(query)) or 0

    @classmethod
    async def scalar_one[T](cls, query: sqlalchemy.Select[T] | sqlalchemy.CompoundSelect[T]) -> T:
        return (await cls.session().execute(query)).scalar_one()

    @classmethod
    async def scalar_one_or_none[T](cls, query: sqlalchemy.Select[T] | sqlalchemy.CompoundSelect[T]) -> T | None:
        return (await cls.session().execute(query)).scalar_one_or_none()

    @classmethod
    async def scalars[T](cls, query: sqlalchemy.Select[T] | sqlalchemy.CompoundSelect[T]) -> list[T]:
        return list((await cls.session().execute(query)).scalars().all())

    @classmethod
    async def one[*Ts](cls, query: sqlalchemy.Select[*Ts] | sqlalchemy.CompoundSelect[*Ts]) -> sqlalchemy.Row[*Ts]:
        return (await cls.session().execute(query)).one()

    @classmethod
    async def one_or_none[*Ts](
        cls, query: sqlalchemy.Select[*Ts] | sqlalchemy.CompoundSelect[*Ts]
    ) -> sqlalchemy.Row[*Ts] | None:
        return (await cls.session().execute(query)).one_or_none()

    @classmethod
    async def all[*Ts](cls, query: sqlalchemy.Select[*Ts] | sqlalchemy.CompoundSelect[*Ts]) -> list[sqlalchemy.Row[*Ts]]:
        return list((await cls.session().execute(query)).all())

    @classmethod
    async def get_by_id_not_null(
        cls, id_: int, for_update: bool = False, options: sqlalchemy.sql.base.ExecutableOption | None = None
    ) -> typing.Self:
        instance = await cls.get_by_id(id_, for_update=for_update, options=options)
        return _require_instance(instance, cls, id_)

    @classmethod
    async def get_by_id(
        cls, id_: int, for_update: bool = False, options: sqlalchemy.sql.base.ExecutableOption | None = None
    ) -> typing.Self | None:
        q = cls.select().where(_id_filter(cls, id_))  # type: ignore  # pylint: disable=no-member
        q = _query_options(q, for_update, options)
        return await cls.scalar_one_or_none(q)  # type: ignore[arg-type]

    @classmethod
    async def paginate(
        cls,
        query: sqlalchemy.Select | sqlalchemy.CompoundSelect,
        page: int,
        per_page: int,
        scalar: bool = True,
    ) -> pytilpack.paginator.Paginator:
        page_query = _page_query(query, page, per_page)
        total = await cls.count(query)
        items = await (cls.scalars(page_query) if scalar else cls.all(page_query))
        # pylint: disable=protected-access
        return pytilpack.paginator.Paginator(page=page, per_page=per_page, items=items, total=total)

    @classmethod
    def run_with_session[**P, R](cls, func: typing.Callable[P, typing.Awaitable[R]], *args: P.args, **kwargs: P.kwargs) -> R:
        if cls._memory_runners is not None and cls._memory_runners_lock is not None and cls._engines is not None:
            tid = threading.get_ident()
            created = False
            with cls._memory_runners_lock:
                runner = cls._memory_runners.get(tid)
                if runner is None:
                    runner = _MemoryRunner()
                    cls._memory_runners[tid] = runner
                    created = True
            unbound_pair = cls._engines.take_unbound() if created else None
            caller_engine = cls._engines.current_engine() if created and unbound_pair is None else None

            async def memory_wrapper() -> R:
                assert cls._engines is not None
                if unbound_pair is not None:
                    cls._engines.bind_to_running_loop(unbound_pair)
                elif caller_engine is not None:
                    _copy_connect_listeners(caller_engine, cls.engine())
                async with cls.session_scope():
                    return await func(*args, **kwargs)

            return runner.run(memory_wrapper())

        async def wrapper() -> R:
            try:
                async with cls.session_scope():
                    return await func(*args, **kwargs)
            finally:
                await cls.term()

        return pytilpack.asyncio.run(wrapper())


class AsyncUniqueIDMixin(_UniqueIDMixin):
    @classmethod
    async def get_by_unique_id(
        cls: type[typing.Self],
        unique_id: str | int,
        allow_id: bool = False,
        for_update: bool = False,
    ) -> typing.Self | None:
        assert issubclass(cls, AsyncMixin)
        q = cls.select().where(_id_filter(cls, unique_id, not (allow_id and isinstance(unique_id, int))))
        q = _query_options(q, for_update)
        return await cls.scalar_one_or_none(q)


async def await_for_connection(url: str, timeout: float = 180.0) -> None:
    state = _WaitForConnectionState(url, timeout)
    while True:
        try:
            engine = sqlalchemy.ext.asyncio.create_async_engine(url)
            try:
                async with engine.connect() as connection:
                    await connection.execute(sqlalchemy.text("SELECT 1"))
            finally:
                await engine.dispose()
            state.on_success()
            break
        except Exception as e:
            await asyncio.sleep(state.on_failure(e))


async def asafe_close(session: sqlalchemy.ext.asyncio.AsyncSession, log_level: int | None = logging.DEBUG):
    try:
        await asyncio.shield(session.close())
    except Exception as e:
        if log_level is not None:
            logger.log(log_level, "セッションクローズ失敗: %s", type(e).__name__)
