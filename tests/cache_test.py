from __future__ import annotations

import os
import pathlib
import typing

import pytest

from pytilpack import cache

CountingLoaderType = tuple[typing.Callable[[pathlib.Path], str], typing.Callable[[], int]]


@pytest.fixture(name="counting_loader")
def _counting_loader() -> CountingLoaderType:
    call_count = 0

    def loader(path: pathlib.Path) -> str:
        nonlocal call_count
        call_count += 1
        return path.read_text(encoding="utf-8")

    return loader, lambda: call_count


def test_cached_file_loader_errors(tmp_path: pathlib.Path, counting_loader: CountingLoaderType) -> None:
    loader_func, get_count = counting_loader
    path = tmp_path / "sample.txt"
    path.write_text("sample", encoding="utf-8")
    loader = cache.CachedFileLoader[str]()
    with pytest.raises(ValueError, match="loader"):
        loader.load(path)
    assert loader.load(path, loader=loader_func) == "sample"
    with pytest.raises(ValueError, match="loader"):
        loader.load(path)

    missing = tmp_path / "missing"
    loader = cache.CachedFileLoader(loader_func)
    with pytest.raises(FileNotFoundError) as error:
        loader.load(missing)
    assert str(missing) in str(error.value)
    assert get_count() == 1


def test_cached_file_loader(
    tmp_path: pathlib.Path,
    counting_loader: CountingLoaderType,
) -> None:
    loader_func, get_count = counting_loader

    test_file = tmp_path / "test.txt"
    test_file.write_text("test", encoding="utf-8")

    loader = cache.CachedFileLoader(loader_func)
    assert loader.load(test_file) == "test"
    assert loader.load(test_file) == "test"
    assert get_count() == 1

    loader.clear()
    assert loader.load(test_file) == "test"
    assert get_count() == 2

    test_file2 = tmp_path / "test2.txt"
    test_file2.write_text("test2", encoding="utf-8")
    assert loader.load(test_file2) == "test2"
    assert get_count() == 3

    loader.remove(test_file)
    assert loader.load(test_file) == "test"
    assert loader.load(test_file2) == "test2"
    assert get_count() == 4

    previous_stat = test_file.stat()
    test_file.write_text("updated", encoding="utf-8")
    os.utime(test_file, ns=(previous_stat.st_atime_ns, previous_stat.st_mtime_ns + 2_000_000_000))
    assert loader.load(test_file) == "updated"

    loader_upper = cache.CachedFileLoader(lambda p: p.read_text(encoding="utf-8").upper())
    assert loader_upper.load(test_file) == "UPDATED"
    assert loader_upper.load(test_file, lambda p: p.read_text(encoding="utf-8").lower()) == "updated"


def test_cached_file_loader_relative_path(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = pathlib.Path("sample.txt")
    first, second = tmp_path / "first", tmp_path / "second"
    for directory in (first, second):
        directory.mkdir()
        (directory / path).write_text(directory.name, encoding="utf-8")
        os.utime(directory / path, (1_700_000_000, 1_700_000_000))

    calls: list[pathlib.Path] = []

    def read(file: pathlib.Path) -> str:
        calls.append(file)
        return file.read_text(encoding="utf-8")

    loader = cache.CachedFileLoader(read)
    monkeypatch.chdir(first)
    assert loader.load(path) == path.read_text(encoding="utf-8")
    monkeypatch.chdir(second)
    assert loader.load(path) == path.read_text(encoding="utf-8")
    assert loader.load(path) == path.read_text(encoding="utf-8")
    assert calls == [path, path]

    loader.remove(path)
    monkeypatch.chdir(first)
    assert loader.load(path) == path.read_text(encoding="utf-8")
    assert calls == [path, path]
    monkeypatch.chdir(second)
    assert loader.load(path) == path.read_text(encoding="utf-8")
    assert calls == [path, path, path]
    assert loader.load(second / path) == path.read_text(encoding="utf-8")
    assert calls[-1] == second / path


def test_cached_file_loader_restores_default_loader(tmp_path: pathlib.Path, counting_loader: CountingLoaderType) -> None:
    loader_func, get_count = counting_loader
    path = tmp_path / "sample.txt"
    path.write_text("abc", encoding="utf-8")
    loader = cache.CachedFileLoader(loader_func)
    assert loader.load(path, lambda p: p.read_text(encoding="utf-8").upper()) == "ABC"
    assert loader.load(path) == "abc"
    assert loader.load(path, loader_func) == "abc"
    assert get_count() == 1


def test_cached_file_loader_older_mtime(tmp_path: pathlib.Path, counting_loader: CountingLoaderType) -> None:
    loader_func, get_count = counting_loader
    path = tmp_path / "sample.txt"
    path.write_text("abc", encoding="utf-8")
    loader = cache.CachedFileLoader(loader_func)
    assert loader.load(path) == "abc"

    previous_stat = path.stat()
    path.write_text("xyz", encoding="utf-8")
    os.utime(path, ns=(previous_stat.st_atime_ns, previous_stat.st_mtime_ns - 2_000_000_000))
    assert loader.load(path) == "xyz"
    assert loader.load(path) == "xyz"
    assert get_count() == 2
