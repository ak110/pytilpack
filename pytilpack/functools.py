__lazy_modules__ = [
    "asyncio",
    "dataclasses",
    "functools",
    "inspect",
    "logging",
    "pytilpack",
    "pytilpack.http",
    "pytilpack.python",
    "sys",
    "time",
    "typing",
]

import asyncio
import dataclasses
import functools
import inspect
import logging
import sys
import time
import typing

import pytilpack.http
import pytilpack.python
from pytilpack import _retry


class _Unset:
    def __repr__(self) -> str:
        return "UNSET"


UNSET = _Unset()


@dataclasses.dataclass
class Retry:
    max_retries: int | _Unset = UNSET
    initial_delay: float | _Unset = UNSET
    exponential_base: float | _Unset = UNSET
    max_delay: float | _Unset = UNSET
    max_jitter: float | _Unset = UNSET
    includes: typing.Iterable[type[Exception]] | None | _Unset = UNSET
    excludes: typing.Iterable[type[Exception]] | None | _Unset = UNSET
    loglevel: int | _Unset = UNSET
    retry_status_codes: typing.Iterable[int] | None | _Unset = UNSET
    should_retry: typing.Callable[[Exception], bool] | None | _Unset = UNSET

    # pyfltr: allow-comment 一度しか反復できないイテレーターを渡されても、同じ設定で何度でも判定できるようにする。
    def __post_init__(self) -> None:
        if not isinstance(self.includes, _Unset):
            self.includes = _to_tuple(self.includes)
        if not isinstance(self.excludes, _Unset):
            self.excludes = _to_tuple(self.excludes)
        if not isinstance(self.retry_status_codes, _Unset):
            self.retry_status_codes = _to_tuple(self.retry_status_codes)


def _to_tuple[T](values: typing.Iterable[T] | None) -> tuple[T, ...] | None:
    return None if values is None else tuple(values)


@dataclasses.dataclass
class _RetryConfig:
    max_retries: int
    initial_delay: float
    exponential_base: float
    max_delay: float
    max_jitter: float
    includes: typing.Iterable[type[Exception]]
    excludes: typing.Iterable[type[Exception]]
    loglevel: int
    retry_status_codes: typing.Iterable[int] | None
    should_retry: typing.Callable[[Exception], bool] | None
    total_delay: float


@dataclasses.dataclass
class _RetryState:
    cfg: _RetryConfig
    backoff: _retry.Backoff
    attempt: int = 0
    retry_after_total: float = 0.0
    retry_after: float | None = None

    def next_wait(self, exc: Exception, logger: logging.Logger, name: str) -> float:
        cfg = self.cfg
        if isinstance(exc, tuple(cfg.excludes)):
            raise exc
        self.attempt += 1
        if self.attempt > cfg.max_retries:
            raise exc
        if cfg.should_retry is not None and not cfg.should_retry(exc):
            raise exc
        if cfg.retry_status_codes is not None:
            status = pytilpack.http.get_status_code_from_exception(exc)
            if status is not None and status not in cfg.retry_status_codes:
                raise exc
        if self.retry_after_total >= cfg.total_delay:
            raise exc
        logger.log(cfg.loglevel, "%s: %s (retry %d/%d)", name, type(exc).__name__, self.attempt, cfg.max_retries)
        self.retry_after = pytilpack.http.get_retry_after_from_exception(exc)
        if self.retry_after is not None:
            logger.log(cfg.loglevel, "Retry-After: %.1f", self.retry_after)
        return self.backoff.wait(self.retry_after)

    def slept(self) -> None:
        if self.retry_after is None:
            self.backoff.advance()
        else:
            self.retry_after_total += self.retry_after


def _apply_retry_override(
    retry_override: Retry | None,
    max_retries: int,
    initial_delay: float,
    exponential_base: float,
    max_delay: float,
    max_jitter: float,
    includes: typing.Iterable[type[Exception]] | None,
    excludes: typing.Iterable[type[Exception]] | None,
    loglevel: int,
    retry_status_codes: typing.Iterable[int] | None,
    should_retry: typing.Callable[[Exception], bool] | None,
) -> _RetryConfig:
    if retry_override is not None:
        if not isinstance(retry_override.max_retries, _Unset):
            max_retries = retry_override.max_retries
        if not isinstance(retry_override.initial_delay, _Unset):
            initial_delay = retry_override.initial_delay
        if not isinstance(retry_override.exponential_base, _Unset):
            exponential_base = retry_override.exponential_base
        if not isinstance(retry_override.max_delay, _Unset):
            max_delay = retry_override.max_delay
        if not isinstance(retry_override.max_jitter, _Unset):
            max_jitter = retry_override.max_jitter
        if not isinstance(retry_override.includes, _Unset):
            includes = retry_override.includes
        if not isinstance(retry_override.excludes, _Unset):
            excludes = retry_override.excludes
        if not isinstance(retry_override.loglevel, _Unset):
            loglevel = retry_override.loglevel
        if not isinstance(retry_override.retry_status_codes, _Unset):
            retry_status_codes = retry_override.retry_status_codes
        if not isinstance(retry_override.should_retry, _Unset):
            should_retry = retry_override.should_retry
    if includes is None:
        includes = (Exception,)
    if excludes is None:
        excludes = ()
    total_delay = sum(min(initial_delay * (exponential_base**i), max_delay) for i in range(max_retries))
    total_delay = max(total_delay, 0.001)
    return _RetryConfig(
        max_retries=max_retries,
        initial_delay=initial_delay,
        exponential_base=exponential_base,
        max_delay=max_delay,
        max_jitter=max_jitter,
        includes=includes,
        excludes=excludes,
        loglevel=loglevel,
        retry_status_codes=retry_status_codes,
        should_retry=should_retry,
        total_delay=total_delay,
    )


def _has_retry_param(func: typing.Callable[..., typing.Any]) -> bool:
    try:
        if sys.version_info >= (3, 14):
            import annotationlib  # noqa: PLC0415  # pylint: disable=import-outside-toplevel

            sig = inspect.signature(func, annotation_format=annotationlib.Format.STRING)
        else:
            sig = inspect.signature(func)
    except (TypeError, ValueError):
        return False
    return any(
        param.name == "retry" and param.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        for param in sig.parameters.values()
    )


def retry[**P, R](
    max_retries: int = 3,
    initial_delay: float = 1.0,
    exponential_base: float = 2.0,
    max_delay: float = 30.0,
    max_jitter: float = 0.5,
    includes: typing.Iterable[type[Exception]] | None = None,
    excludes: typing.Iterable[type[Exception]] | None = None,
    loglevel: int = logging.INFO,
    retry_status_codes: typing.Iterable[int] | None = (408, 429, 500, 502, 503, 504, 529),
    should_retry: typing.Callable[[Exception], bool] | None = None,
) -> typing.Callable[[typing.Callable[P, R]], typing.Callable[P, R]]:
    includes = _to_tuple(includes)
    excludes = _to_tuple(excludes)
    retry_status_codes = _to_tuple(retry_status_codes)

    def decorator(func: typing.Callable[P, R]) -> typing.Callable[P, R]:
        logger = logging.getLogger(func.__module__)
        has_retry_param = _has_retry_param(func)

        def state_for(kwargs: typing.Any) -> _RetryState:
            retry_arg = kwargs.get("retry")
            if isinstance(retry_arg, Retry):
                retry_override: Retry | None = kwargs.pop("retry")
            else:
                retry_override = None
                if retry_arg is None and "retry" in kwargs and not has_retry_param:
                    kwargs.pop("retry")
            cfg = _apply_retry_override(
                retry_override,
                max_retries,
                initial_delay,
                exponential_base,
                max_delay,
                max_jitter,
                includes,
                excludes,
                loglevel,
                retry_status_codes,
                should_retry,
            )
            return _RetryState(cfg, _retry.Backoff(cfg.initial_delay, cfg.exponential_base, cfg.max_delay, cfg.max_jitter))

        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args: P.args, **kwargs: P.kwargs):
                state = state_for(kwargs)
                while True:
                    try:
                        return await func(*args, **kwargs)
                    except tuple(state.cfg.includes) as exc:  # pylint: disable=catching-non-exception
                        await asyncio.sleep(state.next_wait(exc, logger, func.__name__))
                        state.slept()

            return typing.cast(typing.Callable[P, R], async_wrapper)

        @functools.wraps(func)
        def sync_wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            state = state_for(kwargs)
            while True:
                try:
                    return func(*args, **kwargs)
                except tuple(state.cfg.includes) as exc:  # pylint: disable=catching-non-exception
                    time.sleep(state.next_wait(exc, logger, func.__name__))
                    state.slept()

        return sync_wrapper

    return decorator


@pytilpack.python.deprecated("Use pytilpack.functools.retry instead.")
def aretry[**P, R](
    max_retries: int = 3,
    initial_delay: float = 1.0,
    exponential_base: float = 2.0,
    max_delay: float = 30.0,
    max_jitter: float = 0.5,
    includes: typing.Iterable[type[Exception]] | None = None,
    excludes: typing.Iterable[type[Exception]] | None = None,
    loglevel: int = logging.INFO,
) -> typing.Callable[[typing.Callable[P, typing.Awaitable[R]]], typing.Callable[P, typing.Awaitable[R]]]:
    return retry(
        max_retries=max_retries,
        initial_delay=initial_delay,
        exponential_base=exponential_base,
        max_delay=max_delay,
        max_jitter=max_jitter,
        includes=includes,
        excludes=excludes,
        loglevel=loglevel,
    )


def warn_if_slow[**P, R](
    threshold_seconds: float = 0.001,
) -> typing.Callable[[typing.Callable[P, R]], typing.Callable[P, R]]:

    def decorator(func: typing.Callable[P, R]) -> typing.Callable[P, R]:
        logger = logging.getLogger(func.__module__)

        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args: P.args, **kwargs: P.kwargs):
                start = time.perf_counter()
                result = await func(*args, **kwargs)
                duration = time.perf_counter() - start
                if duration >= threshold_seconds:
                    logger.warning(
                        "Function %s took %.3f s (threshold %.3f s). Processing continued;"
                        " investigate the slow call, or raise threshold_seconds if this duration is expected.",
                        func.__qualname__,
                        duration,
                        threshold_seconds,
                    )
                return result

            return typing.cast(typing.Callable[P, R], async_wrapper)

        else:

            @functools.wraps(func)
            def sync_wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
                start = time.perf_counter()
                result = func(*args, **kwargs)
                duration = time.perf_counter() - start
                if duration >= threshold_seconds:
                    logger.warning(
                        "Function %s took %.3f s (threshold %.3f s). Processing continued;"
                        " investigate the slow call, or raise threshold_seconds if this duration is expected.",
                        func.__qualname__,
                        duration,
                        threshold_seconds,
                    )
                return result

            return sync_wrapper

    return decorator
