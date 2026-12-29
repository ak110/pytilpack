import asyncio
import datetime as dt
import logging
import pathlib
import signal
import subprocess
import sys
import threading
import time
import typing
import unittest.mock
import warnings

import pytest
import pytest_asyncio
import sqlalchemy
import sqlalchemy.event
import sqlalchemy.exc
import sqlalchemy.ext.asyncio
import sqlalchemy.orm
import sqlalchemy.pool

import pytilpack.sqlalchemy


class Base(sqlalchemy.orm.DeclarativeBase, pytilpack.sqlalchemy.AsyncMixin):  # pylint: disable=too-many-ancestors
    pass


class Test1(Base, pytilpack.sqlalchemy.AsyncUniqueIDMixin):  # pylint: disable=too-many-ancestors
    __test__ = False
    __tablename__ = "test"

    id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(primary_key=True)
    unique_id: sqlalchemy.orm.Mapped[str | None] = sqlalchemy.orm.mapped_column(
        sqlalchemy.String(43), unique=True, nullable=True, doc="ユニークID"
    )


class Test2(Base):  # pylint: disable=too-many-ancestors
    # arid: disable
    __test__ = False
    __tablename__ = "test2"
    __table_args__ = (sqlalchemy.UniqueConstraint("value1", "value2", name="uc1"),)

    id = sqlalchemy.Column(sqlalchemy.Integer, primary_key=True, autoincrement=True)
    name = sqlalchemy.Column(sqlalchemy.String(250), nullable=False, unique=True, doc="名前")
    pass_hash = sqlalchemy.Column(sqlalchemy.String(100), default=None, comment="パスハッシュ")
    # 有効フラグ
    enabled = sqlalchemy.Column(sqlalchemy.Boolean, nullable=False, default=True)
    is_admin = sqlalchemy.Column(sqlalchemy.Boolean, nullable=False, default=False)
    value1 = sqlalchemy.Column(sqlalchemy.Integer, nullable=True, default=0)
    value2 = sqlalchemy.Column(sqlalchemy.Integer, nullable=False, default=512)
    value3 = sqlalchemy.Column("value0", sqlalchemy.Float, nullable=False, default=1.0)
    value4 = sqlalchemy.Column(sqlalchemy.DateTime, nullable=False)
    value5 = sqlalchemy.Column(sqlalchemy.Text, nullable=False, default=lambda: "func")
    # arid: enable


@pytest_asyncio.fixture(name="engine", scope="session", autouse=True)
async def _engine() -> typing.AsyncGenerator[sqlalchemy.ext.asyncio.AsyncEngine, None]:
    Base.init("sqlite+aiosqlite:///:memory:")
    try:
        async with Base.engine().begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield Base.engine()
    finally:
        await Base.term()


@pytest_asyncio.fixture(name="session", scope="function")
async def _session() -> typing.AsyncGenerator[sqlalchemy.ext.asyncio.AsyncSession, None]:
    async with Base.session_scope() as session:
        yield session


@pytest_asyncio.fixture(autouse=True)
async def _clean_tables() -> typing.AsyncGenerator[None, None]:
    async with Base.connect() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            await conn.execute(table.delete())
        await conn.commit()
    yield


def test_repr() -> None:
    # arid: disable
    test1 = Test1(id=1)
    r = repr(test1)
    assert r == f"<{Test1.__module__}.{Test1.__qualname__}(id=1)>"
    assert str(test1) == r

    test1_no_id = Test1()
    assert repr(test1_no_id) == f"<{Test1.__module__}.{Test1.__qualname__}(id=None)>"

    class CustomRepr(Test1):  # pylint: disable=too-many-ancestors
        __test__ = False

        @typing.override
        def _repr_attrs(self):
            return {"id": self.id, "unique_id": self.unique_id}

    custom = CustomRepr(id=42, unique_id="abc")
    assert "id=42" in repr(custom)
    assert "unique_id='abc'" in repr(custom)
    # arid: enable


@pytest.mark.asyncio
async def test_mixin_basic_functionality() -> None:
    async with Base.session_scope():
        assert await Base.count(Test1.select()) == 0

        test_record = Test1(unique_id="test_name")
        Base.session().add(test_record)
        await Base.session().commit()

        result = await Test1.get_by_id(test_record.id)
        assert result is not None
        assert result.unique_id == "test_name"

        assert await Base.count(Test1.select()) == 1

        await Base.session().execute(Test1.delete())
        await Base.session().commit()

        assert await Base.count(Test1.select()) == 0


@pytest.mark.asyncio
async def test_async_mixin_context_vars() -> None:
    async with Base.session_scope() as outer:
        assert Base.session() is outer
        async with Base.session_scope() as inner:
            assert inner is not outer
            assert Base.session() is inner
        assert Base.session() is outer
    with pytest.raises(RuntimeError):
        Base.session()


@pytest.mark.asyncio
async def test_async_mixin_to_dict() -> None:
    test_record = Test1(id=1, unique_id="test_dict")
    result = test_record.to_dict()

    assert result == {"id": 1, "unique_id": "test_dict"}

    result_includes = test_record.to_dict(includes=["unique_id"])
    assert result_includes == {"unique_id": "test_dict"}

    result_excludes = test_record.to_dict(excludes=["id"])
    assert result_excludes == {"unique_id": "test_dict"}


@pytest.mark.asyncio
async def test_get_by_id(session: sqlalchemy.ext.asyncio.AsyncSession) -> None:
    session.add(Test1(unique_id="test_get_by_id"))
    await session.commit()

    created_record = (await session.execute(Test1.select().where(Test1.unique_id == "test_get_by_id"))).scalar_one()
    test_id = created_record.id

    assert (await Test1.get_by_id(test_id)).id == test_id  # type: ignore
    assert (await Test1.get_by_id(test_id + 1000)) is None
    assert (await Test1.get_by_id(test_id, for_update=True)).id == test_id  # type: ignore


@pytest.mark.asyncio
async def test_get_by_unique_id(session: sqlalchemy.ext.asyncio.AsyncSession) -> None:
    test1 = Test1(unique_id=Test1.generate_unique_id())
    assert test1.unique_id is not None and len(test1.unique_id) == 43
    unique_id = test1.unique_id
    session.add(test1)
    await session.commit()

    test_id = test1.id

    assert (await Test1.get_by_unique_id(unique_id)).id == test_id  # type: ignore
    assert (await Test1.get_by_unique_id(unique_id, allow_id=True)).id == test_id  # type: ignore
    assert (await Test1.get_by_unique_id(test_id)) is None
    assert (await Test1.get_by_unique_id(test_id, allow_id=True)).id == test_id  # type: ignore
    assert (await Test1.get_by_unique_id(str(test_id), allow_id=True)) is None


@pytest.mark.asyncio
async def test_await_for_connection(tmp_path: pathlib.Path) -> None:
    await pytilpack.sqlalchemy.await_for_connection("sqlite+aiosqlite:///:memory:", timeout=0.1)

    db = tmp_path / "missing" / "db.sqlite3"
    with pytest.raises(RuntimeError) as error:
        await pytilpack.sqlalchemy.await_for_connection(f"sqlite+aiosqlite:///{db}", timeout=0.1)
    assert isinstance(error.value.__cause__, sqlalchemy.exc.OperationalError)


@pytest.mark.asyncio
async def test_paginate() -> None:
    async with Base.session_scope() as session:
        test_items = [Test1(unique_id=f"paginate_test_{i}") for i in range(1, 11)]
        for item in test_items:
            session.add(item)
        await session.commit()

        query = Test1.select().where(Test1.unique_id.like("paginate_test_%")).order_by(Test1.id)
        paginator = await Test1.paginate(query, page=1, per_page=3)

        assert paginator.page == 1
        assert paginator.per_page == 3
        assert paginator.total_items == 10
        assert [item.unique_id for item in paginator.items] == [f"paginate_test_{i}" for i in range(1, 4)]
        assert paginator.pages == 4
        assert paginator.has_next is True
        assert paginator.has_prev is False
        first = paginator
        with pytest.raises(ValueError):
            await first.aprev()

        paginator = await Test1.paginate(query, page=2, per_page=3)
        forward = await first.anext()
        backward = await paginator.aprev()
        assert (forward.page, forward.items) == (paginator.page, paginator.items)
        assert (backward.page, backward.items) == (first.page, first.items)
        with pytest.raises(RuntimeError):
            first.next()
        with pytest.raises(RuntimeError):
            paginator.prev()
        assert paginator.page == 2
        assert [item.unique_id for item in paginator.items] == [f"paginate_test_{i}" for i in range(4, 7)]
        assert paginator.has_next is True
        assert paginator.has_prev is True

        paginator = await Test1.paginate(query, page=4, per_page=3)
        assert paginator.page == 4
        assert [item.unique_id for item in paginator.items] == ["paginate_test_10"]
        assert paginator.has_next is False
        assert paginator.has_prev is True
        with pytest.raises(ValueError):
            await paginator.anext()

        size = sqlalchemy.select(sqlalchemy.func.count()).select_from(Test1).scalar_subquery()  # pylint: disable=not-callable
        for bounded in (
            query.limit(1),
            query.offset(8),
            query.offset(2).limit(5),
            query.limit(0),
            query.offset(size - 12).limit(5),
        ):
            expected = await Test1.scalars(bounded)
            for number in range(1, 4):
                result = await Test1.paginate(bounded, page=number, per_page=3)
                assert result.total_items == len(expected)
                assert result.items == expected[(number - 1) * 3 : number * 3]

        rows = await Test1.paginate(query.offset(2).limit(5), page=1, per_page=3, scalar=False)
        last = await rows.anext()
        assert last.items == await Test1.all(query.offset(5).limit(2))

        with pytest.raises(ValueError):
            await Test1.paginate(query, page=0, per_page=3)

        with pytest.raises(ValueError):
            await Test1.paginate(query, page=1, per_page=0)

        empty_query = Test1.select().where(Test1.id > 100000)
        paginator = await Test1.paginate(empty_query, page=1, per_page=3)
        assert paginator.total_items == 0
        assert len(paginator.items) == 0
        assert paginator.pages == 1


@pytest.mark.asyncio
async def test_async_init_already_called() -> None:

    class TempBase(sqlalchemy.orm.DeclarativeBase, pytilpack.sqlalchemy.AsyncMixin):  # pylint: disable=too-many-ancestors
        pass

    TempBase.init("sqlite+aiosqlite:///:memory:")
    try:
        with pytest.raises(RuntimeError, match="すでに初期化"):
            TempBase.init("sqlite+aiosqlite:///:memory:")
    finally:
        await TempBase.term()


@pytest.mark.asyncio
async def test_asafe_close() -> None:
    assert Base.engine() is not None
    async with sqlalchemy.ext.asyncio.AsyncSession(Base.engine()) as session:
        session.add(Test1(unique_id="uncommitted"))
        await session.flush()
        await pytilpack.sqlalchemy.asafe_close(session)
        assert not session.in_transaction()
        await pytilpack.sqlalchemy.asafe_close(session)

    async with Base.session_scope() as observer:
        assert await observer.scalar(sqlalchemy.select(Test1).where(Test1.unique_id == "uncommitted")) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("log_level", [logging.ERROR, None])
async def test_asafe_close_suppresses_close_error(caplog: pytest.LogCaptureFixture, log_level: int | None) -> None:
    session = sqlalchemy.ext.asyncio.AsyncSession()
    close = unittest.mock.AsyncMock(side_effect=RuntimeError("close failed"))
    with unittest.mock.patch.object(session, "close", close):
        await pytilpack.sqlalchemy.asafe_close(session, log_level=log_level)
    close.assert_awaited_once_with()
    assert "close failed" not in caplog.text
    assert [record.levelno for record in caplog.records if "セッションクローズ失敗" in record.message] == (
        [] if log_level is None else [log_level]
    )


def test_to_dict() -> None:
    # arid: disable
    test2 = Test2(name="test2", enabled=True, value4=dt.datetime(2021, 1, 1))
    assert test2.to_dict(excludes=["pass_hash"]) == {
        "id": None,
        "name": "test2",
        "enabled": True,
        "is_admin": None,
        "value1": None,
        "value2": None,
        "value3": None,
        "value4": "2021-01-01T00:00:00",
        "value5": None,
    }
    assert test2.to_dict(includes=["name", "value3"], exclude_none=True) == {"name": "test2"}
    # arid: enable


def _make_isolated_base() -> tuple[typing.Any, typing.Any]:

    class IsolatedBase(sqlalchemy.orm.DeclarativeBase, pytilpack.sqlalchemy.AsyncMixin):  # pylint: disable=too-many-ancestors
        pass

    class Item(IsolatedBase):  # pylint: disable=too-many-ancestors
        __tablename__ = "items"
        id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(primary_key=True, autoincrement=True)
        name: sqlalchemy.orm.Mapped[str] = sqlalchemy.orm.mapped_column()

    return IsolatedBase, Item


@pytest.mark.asyncio
async def test_engine_init_and_scalars(tmp_path) -> None:
    IsolatedBase, Item = _make_isolated_base()
    url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    IsolatedBase.init(url)
    try:
        async with IsolatedBase.connect() as conn:
            await conn.run_sync(IsolatedBase.metadata.create_all)

        async with IsolatedBase.session_scope() as session:
            session.add(Item(name="hello"))
            await session.commit()

        async with IsolatedBase.session_scope():
            items = await Item.scalars(Item.select())
            assert len(items) == 1
            assert items[0].name == "hello"
    finally:
        await IsolatedBase.term()


@pytest.mark.asyncio
async def test_thread_local_engine_isolation(tmp_path) -> None:
    IsolatedBase, _ = _make_isolated_base()
    url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    IsolatedBase.init(url)

    engines: list = []
    errors: list[Exception] = []
    barrier = threading.Barrier(2, timeout=5)

    def run_in_thread() -> None:
        async def inner() -> None:
            engine = IsolatedBase.engine()
            assert engine is not None
            engines.append(engine)
            try:
                barrier.wait()
                assert len(engines) == 2
                assert engines[0] is not engines[1], "異なるスレッドが同じエンジンを共有している"
                barrier.wait()
            finally:
                await IsolatedBase.term()

        try:
            asyncio.run(inner())
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=run_in_thread) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
        assert not t.is_alive()

    assert not errors, f"スレッド内でエラーが発生: {errors}"
    assert len(engines) == 2
    assert engines[0] is not engines[1], "異なるスレッドが同じエンジンを共有している"


@pytest.mark.asyncio
async def test_term_resets_engine(tmp_path) -> None:
    IsolatedBase, _ = _make_isolated_base()
    url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    IsolatedBase.init(url)

    engine1 = IsolatedBase.engine()
    await IsolatedBase.term()
    engine2 = IsolatedBase.engine()
    await IsolatedBase.term()

    assert id(engine1) != id(engine2), "term()後も同じエンジンインスタンスが返された"


@pytest.mark.asyncio
async def test_init_args_stored_globally(tmp_path) -> None:
    IsolatedBase, _ = _make_isolated_base()
    url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    IsolatedBase.init(url)
    try:
        engine = IsolatedBase.engine()
        # 文字列表記はURLエンコードの有無（Windowsのパス区切りなど）で変わるため、解析後のURLで比べる
        assert engine.url == sqlalchemy.make_url(url)
    finally:
        await IsolatedBase.term()


@pytest.mark.asyncio
async def test_negative_pool_size_does_not_reuse_connection(tmp_path) -> None:
    IsolatedBase, _ = _make_isolated_base()
    url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    IsolatedBase.init(url, pool_size=-1)
    try:
        engine = IsolatedBase.engine()
        async with engine.begin() as conn:
            await conn.exec_driver_sql("CREATE TABLE persistent_value (value INTEGER)")
            await conn.exec_driver_sql("INSERT INTO persistent_value VALUES (42)")
            await conn.exec_driver_sql("CREATE TEMP TABLE connection_marker (value INTEGER)")
        async with engine.connect() as conn:
            assert (await conn.exec_driver_sql("SELECT value FROM persistent_value")).scalar_one() == 42
            assert (
                await conn.exec_driver_sql("SELECT name FROM sqlite_temp_master WHERE name = 'connection_marker'")
            ).scalar_one_or_none() is None
    finally:
        await IsolatedBase.term()


@pytest.mark.asyncio
async def test_same_thread_reuses_engine(tmp_path) -> None:
    IsolatedBase, _ = _make_isolated_base()
    url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    IsolatedBase.init(url)
    try:
        engine1 = IsolatedBase.engine()
        engine2 = IsolatedBase.engine()
        assert id(engine1) == id(engine2), "同じスレッド内で異なるエンジンが返された"
    finally:
        await IsolatedBase.term()

    # arid: enable


class _PoolConnections:
    def __init__(self) -> None:
        self.opened = 0
        self.closed = 0

    def on_connect(self, *_: typing.Any) -> None:
        self.opened += 1

    def on_close(self, *_: typing.Any) -> None:
        self.closed += 1


@pytest.fixture(name="pool_connections")
def _pool_connections() -> typing.Iterator[_PoolConnections]:
    counter = _PoolConnections()
    sqlalchemy.event.listen(sqlalchemy.pool.Pool, "connect", counter.on_connect)
    sqlalchemy.event.listen(sqlalchemy.pool.Pool, "close", counter.on_close)
    try:
        yield counter
    finally:
        sqlalchemy.event.remove(sqlalchemy.pool.Pool, "connect", counter.on_connect)
        sqlalchemy.event.remove(sqlalchemy.pool.Pool, "close", counter.on_close)


async def _count_items(item_cls: typing.Any) -> int:
    return len(await item_cls.scalars(item_cls.select()))


@pytest.mark.asyncio
async def test_run_with_session_in_running_loop_does_not_leave_connections(
    tmp_path, pool_connections: _PoolConnections
) -> None:
    IsolatedBase, Item = _make_isolated_base()
    IsolatedBase.init(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    try:
        async with IsolatedBase.connect() as conn:
            await conn.run_sync(IsolatedBase.metadata.create_all)
        before = pool_connections.opened - pool_connections.closed
        for _ in range(3):
            assert IsolatedBase.run_with_session(_count_items, Item) == 0
        assert pool_connections.opened - pool_connections.closed == before
    finally:
        await IsolatedBase.term()


def test_run_with_session_memory_db_persists_until_term(pool_connections: _PoolConnections) -> None:
    IsolatedBase, Item = _make_isolated_base()
    IsolatedBase.init("sqlite+aiosqlite:///:memory:")

    async def create_table() -> None:
        async with IsolatedBase.connect() as conn:
            await conn.run_sync(IsolatedBase.metadata.create_all)

    async def insert_item(name: str) -> None:
        IsolatedBase.session().add(Item(name=name))
        await IsolatedBase.session().commit()

    before = pool_connections.opened - pool_connections.closed
    try:
        IsolatedBase.run_with_session(create_table)
        IsolatedBase.run_with_session(insert_item, "first")
        IsolatedBase.run_with_session(insert_item, "second")
        assert IsolatedBase.run_with_session(_count_items, Item) == 2
        assert pool_connections.opened - pool_connections.closed == before + 1
    finally:
        asyncio.run(IsolatedBase.term())
    assert pool_connections.opened - pool_connections.closed == before


@pytest.mark.asyncio
async def test_run_with_session_memory_db_in_running_loop(pool_connections: _PoolConnections) -> None:
    IsolatedBase, Item = _make_isolated_base()
    IsolatedBase.init("sqlite+aiosqlite:///:memory:")

    async def create_table() -> None:
        async with IsolatedBase.connect() as conn:
            await conn.run_sync(IsolatedBase.metadata.create_all)

    async def insert_item(name: str) -> None:
        IsolatedBase.session().add(Item(name=name))
        await IsolatedBase.session().commit()

    before = pool_connections.opened - pool_connections.closed
    try:
        IsolatedBase.run_with_session(create_table)
        IsolatedBase.run_with_session(insert_item, "a")
        for _ in range(3):
            assert IsolatedBase.run_with_session(_count_items, Item) == 1
        assert pool_connections.opened - pool_connections.closed == before + 1
    finally:
        await IsolatedBase.term()
    assert pool_connections.opened - pool_connections.closed == before


@pytest.mark.parametrize(
    "url",
    [
        "sqlite+aiosqlite:///:memory:",
        "sqlite+aiosqlite://",
        "sqlite+aiosqlite:///file::memory:?cache=shared&uri=true",
        "sqlite+aiosqlite:///file:pytilpack_mem_test?mode=memory&cache=shared&uri=true",
    ],
)
def test_run_with_session_memory_url_variants(url: str, pool_connections: _PoolConnections) -> None:
    IsolatedBase, Item = _make_isolated_base()
    IsolatedBase.init(url)

    async def create_table() -> None:
        async with IsolatedBase.connect() as conn:
            await conn.run_sync(IsolatedBase.metadata.create_all)

    async def insert_item() -> None:
        IsolatedBase.session().add(Item(name="v"))
        await IsolatedBase.session().commit()

    before = pool_connections.opened - pool_connections.closed
    try:
        IsolatedBase.run_with_session(create_table)
        IsolatedBase.run_with_session(insert_item)
        assert IsolatedBase.run_with_session(_count_items, Item) == 1
    finally:
        asyncio.run(IsolatedBase.term())
    assert pool_connections.opened - pool_connections.closed == before


def _setup_memory_db_with_fk_listener() -> tuple[typing.Any, typing.Callable[[], typing.Awaitable[int]]]:
    IsolatedBase, _ = _make_isolated_base()
    IsolatedBase.init("sqlite+aiosqlite:///:memory:")

    def enable_fk(dbapi_conn: typing.Any, _conn_record: typing.Any) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    sqlalchemy.event.listen(IsolatedBase.engine().sync_engine, "connect", enable_fk)

    async def read_fk() -> int:
        return int((await IsolatedBase.session().execute(sqlalchemy.text("PRAGMA foreign_keys"))).scalar_one())

    return IsolatedBase, read_fk


def test_run_with_session_memory_db_keeps_engine_connect_listener() -> None:
    IsolatedBase, read_fk = _setup_memory_db_with_fk_listener()
    try:
        assert IsolatedBase.run_with_session(read_fk) == 1
        assert IsolatedBase.run_with_session(read_fk) == 1
    finally:
        asyncio.run(IsolatedBase.term())


@pytest.mark.asyncio
async def test_run_with_session_memory_db_keeps_connect_listener_in_running_loop() -> None:
    IsolatedBase, read_fk = _setup_memory_db_with_fk_listener()
    try:
        assert IsolatedBase.run_with_session(read_fk) == 1
        assert IsolatedBase.run_with_session(read_fk) == 1
    finally:
        await IsolatedBase.term()


@pytest.mark.asyncio
async def test_term_closes_memory_runners_from_other_threads(pool_connections: _PoolConnections) -> None:
    IsolatedBase, Item = _make_isolated_base()
    IsolatedBase.init("sqlite+aiosqlite:///:memory:")

    async def create_and_insert() -> int:
        async with IsolatedBase.connect() as conn:
            await conn.run_sync(IsolatedBase.metadata.create_all)
        IsolatedBase.session().add(Item(name="v"))
        await IsolatedBase.session().commit()
        return await _count_items(Item)

    before_conns = pool_connections.opened - pool_connections.closed
    counts: list[int] = []

    def worker() -> None:
        counts.append(IsolatedBase.run_with_session(create_and_insert))

    for _ in range(3):
        t = threading.Thread(target=worker)
        t.start()
        t.join(timeout=10)
        assert not t.is_alive()

    assert counts == [1, 1, 1]
    await IsolatedBase.term()
    assert pool_connections.opened - pool_connections.closed == before_conns
    assert not [t for t in threading.enumerate() if t.name == "pytilpack-memory-runner"]


@pytest.mark.skipif(sys.platform == "win32", reason="SIGINTによるKeyboardInterrupt送出はPOSIXで確認する")
def test_run_with_session_memory_db_cancels_on_sigint() -> None:
    script = """
import asyncio, sqlalchemy, sqlalchemy.orm, pytilpack.sqlalchemy
class B(sqlalchemy.orm.DeclarativeBase, pytilpack.sqlalchemy.AsyncMixin):
    pass
B.init("sqlite+aiosqlite:///:memory:")
async def slow():
    print("READY", flush=True)
    try:
        await asyncio.sleep(10)
    except asyncio.CancelledError:
        print("CANCELLED", flush=True)
        raise
try:
    B.run_with_session(slow)
except KeyboardInterrupt:
    print("INTERRUPTED", flush=True)
finally:
    asyncio.run(B.term())
    print("CLOSED", flush=True)
"""
    with subprocess.Popen(
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
    ) as proc:
        try:
            assert proc.stdout is not None
            ready = proc.stdout.readline().strip()
            assert ready == "READY"
            start_time = time.monotonic()
            proc.send_signal(signal.SIGINT)
            out, err = proc.communicate(timeout=10)
        finally:
            if proc.returncode is None:
                proc.kill()
        assert proc.returncode == 0, err
    elapsed = time.monotonic() - start_time
    lines = out.splitlines()
    assert "CANCELLED" in lines
    assert "INTERRUPTED" in lines
    assert "CLOSED" in lines
    assert elapsed < 5.0


def test_run_with_session_memory_db_propagates_timeout_cancel_and_system_exit(pool_connections: _PoolConnections) -> None:
    IsolatedBase, _ = _make_isolated_base()
    IsolatedBase.init("sqlite+aiosqlite:///:memory:")

    async def raise_timeout() -> None:
        raise TimeoutError("direct")

    async def async_timeout() -> None:
        async with asyncio.timeout(0.01):
            await asyncio.sleep(1)

    async def raise_cancelled() -> None:
        raise asyncio.CancelledError

    async def call_sys_exit() -> None:
        sys.exit(3)

    before = pool_connections.opened - pool_connections.closed
    try:
        with pytest.raises(TimeoutError, match="direct"):
            IsolatedBase.run_with_session(raise_timeout)
        with pytest.raises(TimeoutError):
            IsolatedBase.run_with_session(async_timeout)
        with pytest.raises(asyncio.CancelledError):
            IsolatedBase.run_with_session(raise_cancelled)
        with pytest.raises(SystemExit) as exc_info:
            IsolatedBase.run_with_session(call_sys_exit)
        assert exc_info.value.code == 3
    finally:
        asyncio.run(IsolatedBase.term())
    assert pool_connections.opened - pool_connections.closed == before
    assert not [t for t in threading.enumerate() if t.name == "pytilpack-memory-runner"]


@pytest.mark.asyncio
async def test_run_with_session_memory_db_term_during_execution_and_pending_tasks(
    pool_connections: _PoolConnections,
) -> None:
    IsolatedBase, _ = _make_isolated_base()
    IsolatedBase.init("sqlite+aiosqlite:///:memory:")
    before = pool_connections.opened - pool_connections.closed

    async def call_term_inside() -> str:
        assert (await IsolatedBase.session().execute(sqlalchemy.text("SELECT 1"))).scalar_one() == 1
        await IsolatedBase.term()
        return "ok"

    opened_before_inside = pool_connections.opened
    assert IsolatedBase.run_with_session(call_term_inside) == "ok"
    assert pool_connections.opened > opened_before_inside
    assert pool_connections.opened - pool_connections.closed == before
    assert not [t for t in threading.enumerate() if t.name == "pytilpack-memory-runner"]

    started = threading.Event()
    release = threading.Event()
    bg_cleaned = threading.Event()
    bg_tasks: list[asyncio.Task[None]] = []

    async def run_and_spawn() -> str:
        assert (await IsolatedBase.session().execute(sqlalchemy.text("SELECT 1"))).scalar_one() == 1

        async def bg() -> None:
            try:
                await asyncio.sleep(10)
            finally:
                await asyncio.sleep(0)
                bg_cleaned.set()

        bg_tasks.append(asyncio.create_task(bg()))
        started.set()
        while not release.is_set():
            await asyncio.sleep(0.01)
        return "done"

    opened_before_concurrent = pool_connections.opened
    results: list[str] = []
    worker = threading.Thread(target=lambda: results.append(IsolatedBase.run_with_session(run_and_spawn)))
    worker.start()
    assert started.wait(timeout=5)
    term_task = asyncio.create_task(IsolatedBase.term())
    await asyncio.sleep(0.05)
    release.set()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        await asyncio.wait_for(term_task, timeout=10)
    worker.join(timeout=10)
    assert results == ["done"]
    assert bg_cleaned.is_set()
    assert not [w for w in caught if "Task was destroyed" in str(w.message)]
    assert pool_connections.opened > opened_before_concurrent
    assert pool_connections.opened - pool_connections.closed == before
    assert not [t for t in threading.enumerate() if t.name == "pytilpack-memory-runner"]


@pytest.mark.asyncio
async def test_run_with_session_memory_db_recovers_when_term_races_before_enqueue(
    pool_connections: _PoolConnections,
) -> None:
    IsolatedBase, _ = _make_isolated_base()
    IsolatedBase.init("sqlite+aiosqlite:///:memory:")
    before = pool_connections.opened - pool_connections.closed

    async def ping() -> int:
        return int((await IsolatedBase.session().execute(sqlalchemy.text("SELECT 1"))).scalar_one())

    assert IsolatedBase.run_with_session(ping) == 1
    assert IsolatedBase._memory_runner_local is not None  # pylint: disable=protected-access
    runner = IsolatedBase._memory_runner_local.runner  # pylint: disable=protected-access
    entered = threading.Event()
    term_done = threading.Event()
    original_run = runner.run

    def delayed_run(coro: typing.Any) -> typing.Any:
        entered.set()
        assert term_done.wait(timeout=5)
        return original_run(coro)

    runner.run = delayed_run  # type: ignore[method-assign]
    results: list[int] = []

    def second_call() -> None:
        IsolatedBase._memory_runner_local.runner = runner  # pylint: disable=protected-access
        results.append(IsolatedBase.run_with_session(ping))

    worker = threading.Thread(target=second_call)
    worker.start()
    assert entered.wait(timeout=5)
    await IsolatedBase.term()
    term_done.set()
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert results == [1]
    await IsolatedBase.term()
    assert pool_connections.opened - pool_connections.closed == before
    assert not [t for t in threading.enumerate() if t.name == "pytilpack-memory-runner"]


def test_engine_is_not_shared_between_asyncio_runs(tmp_path, pool_connections: _PoolConnections) -> None:
    IsolatedBase, Item = _make_isolated_base()
    IsolatedBase.init(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")

    async def create_table() -> None:
        async with IsolatedBase.connect() as conn:
            await conn.run_sync(IsolatedBase.metadata.create_all)
        await IsolatedBase.term()

    asyncio.run(create_table())
    engines = []

    async def use() -> int:
        engines.append(IsolatedBase.engine())
        return await _count_items(Item)

    for _ in range(3):
        assert IsolatedBase.run_with_session(use) == 0
    assert len({id(engine) for engine in engines}) == 3
    assert pool_connections.opened == pool_connections.closed


def test_eagerly_initialized_engine_is_used_by_first_loop(tmp_path) -> None:
    IsolatedBase, _ = _make_isolated_base()
    IsolatedBase.init(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    eager = IsolatedBase.engine()

    async def current() -> typing.Any:
        try:
            return IsolatedBase.engine()
        finally:
            await IsolatedBase.term()

    assert asyncio.run(current()) is eager
    assert asyncio.run(current()) is not eager


@pytest.mark.asyncio
async def test_close_session_resets_session_var_when_cancelled(tmp_path) -> None:
    IsolatedBase, _ = _make_isolated_base()
    IsolatedBase.init(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    try:
        before = IsolatedBase.session_var.get(None)
        token = await IsolatedBase.start_session()

        async def cancelled_close(*_: typing.Any, **__: typing.Any) -> None:
            raise asyncio.CancelledError

        with (
            unittest.mock.patch("pytilpack.sqlalchemy.async_.asafe_close", cancelled_close),
            pytest.raises(asyncio.CancelledError),
        ):
            await IsolatedBase.close_session(token)
        assert IsolatedBase.session_var.get(None) is before
    finally:
        await IsolatedBase.term()


@pytest.mark.asyncio
async def test_sessions_are_isolated_between_bases() -> None:
    base1, _ = _make_isolated_base()
    base2, _ = _make_isolated_base()
    base1.init("sqlite+aiosqlite:///:memory:")
    base2.init("sqlite+aiosqlite:///:memory:")
    try:
        async with base1.session_scope() as session1:
            with pytest.raises(RuntimeError, match="セッションが開始されていません"):
                base2.session()
            async with base2.session_scope() as session2:
                assert base1.session() is session1
                assert base2.session() is session2
            assert base1.session() is session1
    finally:
        await base1.term()
        await base2.term()


@pytest.mark.asyncio
async def test_await_for_connection_hides_password() -> None:
    with (
        unittest.mock.patch("sqlalchemy.ext.asyncio.create_async_engine", side_effect=RuntimeError("refused")),
        pytest.raises(RuntimeError, match="DB接続タイムアウト") as error,
    ):
        await pytilpack.sqlalchemy.await_for_connection("postgresql+asyncpg://user:SECRET@localhost/db", timeout=0)
    assert "SECRET" not in str(error.value)
    assert "localhost/db" in str(error.value)


@pytest.mark.parametrize("on_start", [True, False])
@pytest.mark.asyncio
async def test_session_log_failure(on_start: bool) -> None:
    async with Base.session_scope() as outer:
        with (
            unittest.mock.patch("pytilpack.sqlalchemy.async_.logger.log", side_effect=ValueError("log")) as log,
            unittest.mock.patch.object(sqlalchemy.ext.asyncio.AsyncSession, "close", autospec=True) as close,
            pytest.raises(ValueError, match="log"),
        ):
            if not on_start:
                log.side_effect = [None, ValueError("log")]
            async with Base.session_scope(name="inner"):
                assert not on_start
        close.assert_called_once()
        assert close.call_args.args[0] is not outer
        assert Base.session() is outer
