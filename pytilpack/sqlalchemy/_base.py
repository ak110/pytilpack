__lazy_modules__ = [
    "datetime",
    "logging",
    "pytilpack.asyncio",
    "secrets",
    "sqlalchemy",
    "sqlalchemy.engine",
    "sqlalchemy.exc",
    "sqlalchemy.sql.base",
    "threading",
    "time",
    "typing",
]

import datetime as dt
import logging
import secrets
import threading
import time
import typing

import sqlalchemy
import sqlalchemy.engine
import sqlalchemy.exc
import sqlalchemy.sql.base

import pytilpack.asyncio

_SENTINEL = object()

logger = logging.getLogger(__name__)


def _engine_kwargs(
    kwargs: dict[str, typing.Any],
    pool_size: int | None,
    max_overflow: int | None,
    pool_recycle: int | None,
    pool_pre_ping: bool,
) -> dict[str, typing.Any]:
    result = kwargs.copy()
    if pool_size is not None and pool_size < 0:
        result["poolclass"] = sqlalchemy.pool.NullPool
    else:
        if pool_size is not None:
            result["pool_size"] = pool_size
            if max_overflow is None:
                max_overflow = pool_size
        if max_overflow is not None:
            result["max_overflow"] = max_overflow
    if pool_recycle is not None:
        result["pool_recycle"] = pool_recycle
    if pool_pre_ping is not None:
        result["pool_pre_ping"] = pool_pre_ping
    return result


def _session_log_message(phase: typing.Literal["開始", "終了"], name: str, session: object) -> str:
    return (
        f"セッション{phase}: {name} session={id(session):x},"
        f" thread={threading.get_ident():x},"
        f" task={pytilpack.asyncio.get_task_id_hex()}"
    )


class _QueryMixin:
    @classmethod
    def select(cls) -> sqlalchemy.Select[typing.Self]:
        return sqlalchemy.select(cls).select_from(cls)

    @classmethod
    def insert(cls) -> sqlalchemy.Insert:
        return sqlalchemy.insert(cls)

    @classmethod
    def update(cls) -> sqlalchemy.Update:
        return sqlalchemy.update(cls)

    @classmethod
    def delete(cls) -> sqlalchemy.Delete:
        return sqlalchemy.delete(cls)


class _UniqueIDMixin:
    @classmethod
    def generate_unique_id(cls) -> str:
        return secrets.token_urlsafe(32)


def _count_query(query: sqlalchemy.Select | sqlalchemy.CompoundSelect) -> sqlalchemy.Select:
    if not query._has_row_limiting_clause:  # pylint: disable=protected-access
        query = query.order_by(None)
    return sqlalchemy.select(sqlalchemy.func.count()).select_from(query.subquery())  # pylint: disable=not-callable


def _id_filter(model: type, id_: str | int, unique: bool = False):
    return (model.unique_id if unique else model.id) == id_  # type: ignore[attr-defined]


def _query_options[T](query: T, for_update: bool, options: sqlalchemy.sql.base.ExecutableOption | None = None) -> T:
    configured: typing.Any = query
    if options is not None:
        configured = configured.options(options)
    if for_update:
        configured = configured.with_for_update()
    return typing.cast(T, configured)


def _require_instance[T](instance: T | None, model: type, id_: int) -> T:
    if instance is None:
        raise ValueError(
            f"{model.__qualname__}が見つかりませんでした。id={id_}。"
            "存在するIDを指定するか、見つからない場合にNoneを返すget_by_id()を使う"
        )
    return instance


def _page_start(page: int, per_page: int) -> int:
    if page <= 0:
        raise ValueError(f"ページ番号は1以上でなければなりません: page={page}")
    if per_page <= 0:
        raise ValueError(f"1ページあたりのアイテム数は1以上でなければなりません: per_page={per_page}")
    return (page - 1) * per_page


def _page_query(
    query: sqlalchemy.Select | sqlalchemy.CompoundSelect, start: int, per_page: int, total: int
) -> sqlalchemy.Select | sqlalchemy.CompoundSelect:
    if start >= total:
        return query.limit(0)
    offset = query._offset_clause  # pylint: disable=protected-access
    if isinstance(offset, sqlalchemy.BindParameter) and isinstance(offset.value, int):
        if offset.value < 0:
            query = query.offset(None)
    elif offset is not None:
        query = query.offset(sqlalchemy.case((offset < 0, 0), else_=offset))
    return query.slice(start, min(total, start + per_page))


class _ReprMixin:
    def _repr_attrs(self) -> dict[str, typing.Any]:
        id_ = getattr(self, "id", _SENTINEL)
        if id_ is not _SENTINEL:
            return {"id": id_}
        return {}

    def __repr__(self) -> str:
        try:
            attrs = self._repr_attrs()
            attrs_str = ", ".join(f"{k}={v!r}" for k, v in attrs.items())
            return f"<{self.__class__.__module__}.{self.__class__.__qualname__}({attrs_str})>"
        except Exception:
            return f"<{self.__class__.__module__}.{self.__class__.__qualname__}>"


class _ToDictMixin:
    def to_dict(
        self,
        includes: list[str] | None = None,
        excludes: list[str] | None = None,
        exclude_none: bool = False,
        value_converter: typing.Callable[[typing.Any], typing.Any] | None = None,
        datetime_to_iso: bool = True,
    ) -> dict[str, typing.Any]:
        if includes is not None and excludes is not None:
            raise ValueError("includesとexcludesは同時に指定できません。")
        mapper = sqlalchemy.inspect(self.__class__, raiseerr=True)
        assert mapper is not None
        all_columns = [
            mapper.get_property_by_column(column).key
            for column in self.__table__.columns  # type: ignore[attr-defined]
        ]
        if includes is None:
            includes = all_columns
            if excludes is not None:
                unknown = set(excludes) - set(all_columns)
                if unknown:
                    raise ValueError(
                        f"excludesに未知のフィールドが含まれています: {sorted(unknown)}。指定できるフィールド: {all_columns}"
                    )
                includes = list(filter(lambda x: x not in excludes, includes))
        else:
            unknown = set(includes) - set(all_columns)
            if unknown:
                raise ValueError(
                    f"includesに未知のフィールドが含まれています: {sorted(unknown)}。指定できるフィールド: {all_columns}"
                )

        def convert_value(value: typing.Any) -> typing.Any:
            if datetime_to_iso and isinstance(value, dt.datetime | dt.date):
                return value.isoformat()
            if value_converter is not None:
                return value_converter(value)
            return value

        return {
            column_name: convert_value(getattr(self, column_name))
            for column_name in includes
            if not exclude_none or getattr(self, column_name) is not None
        }


# pyfltr: allow-comment クエリにもパスワードを書けるため（libpqの`password`やpyodbcの`odbc_connect`など）、クエリは表示しない。
def _mask_url(url: str) -> str:
    try:
        return sqlalchemy.engine.make_url(url).set(query={}).render_as_string(hide_password=True)
    except (sqlalchemy.exc.ArgumentError, ValueError):
        return "解析できない形式"


class _WaitForConnectionState:
    def __init__(self, url: str, timeout: float) -> None:
        self.url = url
        self.timeout = timeout
        self.start_time = time.monotonic()
        self.failed = False

    def on_success(self) -> None:
        if self.failed:
            logger.info("DB接続成功")

    def on_failure(self, exc: BaseException) -> float:
        if not self.failed:
            self.failed = True
            logger.info("DB接続待機中 . . .")
        remain_time = self.timeout - (time.monotonic() - self.start_time)
        if remain_time <= 0:
            raise RuntimeError(
                f"DB接続タイムアウト (URL: {_mask_url(self.url)}、待機: {self.timeout}秒)。"
                "DBサーバーが起動して接続を受け付けるかを確かめるか、timeout（CLIでは--timeout）を延ばして再実行する"
            ) from exc
        return min(1, remain_time)
