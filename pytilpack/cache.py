__lazy_modules__ = ["dataclasses", "pathlib", "typing"]

import dataclasses
import pathlib
import typing


@dataclasses.dataclass
class CacheEntry[T]:
    mtime: float
    data: T
    loader: typing.Callable[[pathlib.Path], T]


def _cache_key(path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    return path, path.absolute()


class CachedFileLoader[T]:
    def __init__(self, loader: typing.Callable[[pathlib.Path], T] | None = None) -> None:
        self._loader = loader
        self._cache: dict[tuple[pathlib.Path, pathlib.Path], CacheEntry[T]] = {}

    def load(
        self,
        path: pathlib.Path,
        loader: typing.Callable[[pathlib.Path], T] | None = None,
    ) -> T:
        if not path.exists():
            raise FileNotFoundError(f"ファイルが存在しません: {path}。パスの指定を見直すか、ファイルを作成してから呼び出す")

        effective_loader = loader if loader is not None else self._loader
        if effective_loader is None:
            raise ValueError("ローダー関数が指定されていません。load()のloader引数か、CachedFileLoader()のloader引数で指定する")

        stats = path.stat()
        current_mtime = stats.st_mtime

        key = _cache_key(path)
        if cache_entry := self._cache.get(key):
            if cache_entry.mtime == current_mtime and cache_entry.loader is effective_loader:
                return cache_entry.data
            self._cache.pop(key, None)

        data = effective_loader(path)
        self._cache[key] = CacheEntry(current_mtime, data, effective_loader)
        return data

    def clear(self) -> None:
        self._cache.clear()

    def remove(self, path: pathlib.Path) -> None:
        self._cache.pop(_cache_key(path), None)
