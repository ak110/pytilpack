import asyncio
import concurrent.futures
import subprocess
import sys
import threading
import types
import typing
import warnings

import pytest

import pytilpack.python
from pytilpack.python import (
    default,
    doc_summary,
    empty,
    get,
    get_bool,
    get_dict,
    get_float,
    get_int,
    get_list,
    get_str,
)


def test_singleton_failed_initialization_retries() -> None:
    attempts = 0

    class Config(pytilpack.python.SingletonMixin):
        def __init__(self) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise ValueError("initialization failed")
            self.value = 42

    try:
        with pytest.raises(ValueError, match="initialization failed"):
            Config.get_singleton()
        assert Config.get_singleton().value == 42
        assert attempts == 2
    finally:
        Config.reset()


@pytest.mark.parametrize("recursive", [False, True])
def test_singleton_nested_initialization(recursive: bool) -> None:
    code = """
import faulthandler
import pytilpack.python
import sys

class Other(pytilpack.python.SingletonMixin):
    pass

class Config(pytilpack.python.SingletonMixin):
    def __init__(self):
        if sys.argv[1] == "True":
            try:
                Config.get_singleton()
            except RecursionError:
                raise
            except RuntimeError:
                return
            raise AssertionError("recursive initialization was accepted")
        self.other = Other.get_singleton()

faulthandler.dump_traceback_later(5, exit=True)
try:
    value = Config.get_singleton()
    assert value is Config.get_singleton()
    if sys.argv[1] == "False":
        assert value.other is Other.get_singleton()
finally:
    faulthandler.cancel_dump_traceback_later()
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(recursive)],
        capture_output=True,
        encoding="utf-8",
        errors="backslashreplace",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_coalesce():
    assert pytilpack.python.coalesce([]) is None
    assert pytilpack.python.coalesce([None]) is None
    assert pytilpack.python.coalesce([], 123) == 123
    assert pytilpack.python.coalesce([None], 123) == 123
    assert pytilpack.python.coalesce([None, 1, 2], 123) == 1


def test_remove_none():
    assert pytilpack.python.remove_none([]) == []
    assert pytilpack.python.remove_none([None]) == []
    assert pytilpack.python.remove_none([1, None, 2]) == [1, 2]


def test_empty():
    assert empty(None)
    assert empty("")
    assert empty([])
    assert not empty(" ")
    assert not empty([0])
    assert not empty(0)


def test_default():
    assert default(None, 123) == 123
    assert default("", "123") == "123"
    assert default([], [123]) == [123]
    assert default(" ", "123") == " "
    assert default([0], [123]) == [0]
    assert default(0, 123) == 0


def test_doc_summary():
    assert doc_summary(None) == ""
    assert int.__doc__ is not None
    assert doc_summary(0) == int.__doc__.splitlines()[0]

    def f() -> None:
        pass

    f.__doc__ = "  先頭行\n2行目  "
    assert doc_summary(f) == "先頭行"


def test_class_field_comments():
    class A:
        a = 1  # aaa(無視されてほしいコメント)
        # bbb
        b = 2  # bbb(無視されてほしいコメント)
        # ccc
        c: str
        # ddd
        # (無視されてほしいコメント)
        d: str = "d"

    assert pytilpack.python.class_field_comments(A) == {
        "b": "bbb",
        "c": "ccc",
        "d": "ddd",
    }


def test_get():
    data = {"a": [{"b": 1}], "none": None}

    assert get(data, "a") == [{"b": 1}]
    assert get(data, ["a", 0]) == {"b": 1}
    assert get(data, ["a", 0, "b"]) == 1

    assert get(data, ["a", 0, "c"], 2) == 2
    assert get(data, ["a", 1], 2) == 2
    assert get(data, ["c", 0], 2) == 2

    assert get(data, "none", 2) == 2
    assert get(data, "none", 2, default_if_none=False) is None

    with pytest.raises(ValueError, match=r"^\.a\[0\]\.b\.c not found;"):
        get(data, ["a", 0, "b", "c"], 2)
    assert get(data, ["a", 0, "b", "c"], 2, errors="ignore") == 2

    with pytest.raises(ValueError, match=r"^\.a\.0 not found;"):
        get(data, ["a", "0"], 2)
    assert get(data, ["a", "0"], 2, errors="ignore") == 2


def test_get_float():
    data = {"a": 1.1, "b": "string", "c": None}

    assert get_float(data, "a") == 1.1
    assert get_float(data, "c", 2.2) == 2.2
    assert get_float(data, "d", 2.2) == 2.2

    with pytest.raises(ValueError):
        get_float(data, "b")
    assert get_float(data, "b", errors="ignore") == 0.0


def test_get_bool():
    data = {"a": True, "b": "string", "c": None}

    assert get_bool(data, "a") is True
    assert get_bool(data, "c", False) is False
    assert get_bool(data, "d", False) is False

    with pytest.raises(ValueError):
        get_bool(data, "b")
    assert get_bool(data, "b", errors="ignore") is False


def test_get_int():
    data = {"a": 1, "b": "string", "c": None}

    assert get_int(data, "a") == 1
    assert get_int(data, "c", 2) == 2
    assert get_int(data, "d", 2) == 2

    with pytest.raises(ValueError):
        get_int(data, "b")
    assert get_int(data, "b", errors="ignore") == 0
    with pytest.raises(ValueError):
        get_int({"a": True}, "a")
    assert get_int({"a": True}, "a", 5, errors="ignore") == 5


def test_get_str():
    data = {"a": "string", "b": 1, "c": None}

    assert get_str(data, "a") == "string"
    assert get_str(data, "c", "default") == "default"
    assert get_str(data, "d", "default") == "default"

    with pytest.raises(ValueError):
        get_str(data, "b")
    assert get_str(data, "b", errors="ignore") == ""


def test_get_list():
    data = {"a": [1, 2, 3], "b": "string", "c": None}

    assert get_list(data, "a") == [1, 2, 3]
    assert get_list(data, "c", [4, 5, 6]) == [4, 5, 6]
    assert get_list(data, "d", [4, 5, 6]) == [4, 5, 6]

    with pytest.raises(ValueError):
        get_list(data, "b")
    assert get_list(data, "b", errors="ignore") == []


def test_get_dict():
    data = {"a": {"key": "value"}, "b": "string", "c": None}

    assert get_dict(data, "a") == {"key": "value"}
    assert get_dict(data, "c", {"d": "v"}) == {"d": "v"}
    assert get_dict(data, "d", {"d": "v"}) == {"d": "v"}

    with pytest.raises(ValueError):
        get_dict(data, "b")
    assert get_dict(data, "b", errors="ignore") == {}


@pytest.mark.parametrize(
    "value,target_type,expected",
    [
        (True, bool, True),
        (False, bool, False),
        (0, bool, False),
        (1, bool, True),
        (2, bool, None),
        ("true", bool, True),
        ("True", bool, True),
        ("false", bool, False),
        ("False", bool, False),
        ("0", bool, False),
        ("1", bool, True),
        ("2", bool, None),
        (42, int, 42),
        (3.14, int, 3),
        ("42", int, 42),
        ("-123", int, -123),
        (True, float, 1.0),
        (False, float, 0.0),
        (3.14, float, 3.14),
        (42, float, 42.0),
        ("3.14", float, 3.14),
        ("-123.45", float, -123.45),
        (True, str, "True"),
        (False, str, "False"),
        (42, str, "42"),
        (3.14, str, "3.14"),
        ("hello", str, "hello"),
        (None, bool, None),
        (None, int, None),
        (None, float, None),
        (None, str, None),
    ],
)
def test_convert_success(value, target_type, expected):
    result = pytilpack.python.convert(value, target_type, None)
    if expected is None or isinstance(expected, bool):
        assert result is expected
    else:
        assert type(result) is type(expected)
        assert result == expected


@pytest.mark.parametrize(("value", "expected"), [(True, 1), (False, 0)])
def test_convert_bool_to_int_value(value: bool, expected: int) -> None:
    actual = pytilpack.python.convert(value, int, -1)
    assert not isinstance(actual, bool)
    assert actual == expected


@pytest.mark.parametrize(
    "value,target_type,errors",
    [
        (2, bool, "strict"),
        (3.14, bool, "strict"),
        ("2", bool, "strict"),
        ([1, 2, 3], bool, "strict"),
        ({"key": "value"}, bool, "strict"),
        ("invalid", int, "strict"),
        ("3.14abc", int, "strict"),
        ([1, 2, 3], int, "strict"),
        ({"key": "value"}, int, "strict"),
        ("invalid", float, "strict"),
        ("3.14abc", float, "strict"),
        ([1, 2, 3], float, "strict"),
        ({"key": "value"}, float, "strict"),
    ],
)
def test_convert_error(value, target_type, errors):
    with pytest.raises(ValueError):
        pytilpack.python.convert(value, target_type, None, errors=errors)


def test_singleton_mixin(monkeypatch: pytest.MonkeyPatch):

    class MyConfig(pytilpack.python.SingletonMixin):
        def __init__(self):
            self.value = "initial"
            self.counter = 0

    class AnotherConfig(pytilpack.python.SingletonMixin):
        def __init__(self):
            self.value = "another"

    config1 = MyConfig.get_singleton()
    assert config1.value == "initial"

    config2 = MyConfig.get_singleton()
    assert config1 is config2

    config1.value = "modified"
    assert config2.value == "modified"

    another1 = AnotherConfig.get_singleton()
    another2 = AnotherConfig.get_singleton()
    assert another1 is another2
    assert id(another1) != id(config1)

    MyConfig.reset()
    config3 = MyConfig.get_singleton()
    assert config3 is not config1
    assert config3.value == "initial"

    with pytest.raises(TypeError, match="は直接インスタンス化できません"):
        MyConfig()

    all_attempted = threading.Event()
    start = threading.Barrier(10, timeout=5)
    original_lock = pytilpack.python.SingletonMixin._lock  # pylint: disable=protected-access
    count_lock = threading.Lock()
    attempts = 0
    initializations = 0
    creations = threading.Barrier(10, timeout=5)

    def new_instance(cls: type, **kwargs: typing.Any) -> object:
        del kwargs
        if not all_attempted.is_set():
            creations.wait()
        return object.__new__(cls)

    class ObservedLock:
        def __enter__(self) -> None:
            nonlocal attempts
            with count_lock:
                attempts += 1
                if attempts == 10:
                    all_attempted.set()
            assert all_attempted.wait(timeout=5), "全スレッドの取得要求がそろわなかった"
            original_lock.acquire()

        def __exit__(self, *args: typing.Any) -> None:
            del args
            original_lock.release()

    class ConcurrentConfig(pytilpack.python.SingletonMixin):
        def __init__(self) -> None:
            nonlocal initializations
            with count_lock:
                initializations += 1
                if initializations == 10:
                    all_attempted.set()
            assert all_attempted.wait(timeout=5), "取得要求が同期点へ到達しなかった"

    monkeypatch.setattr(pytilpack.python.SingletonMixin, "_lock", ObservedLock())
    monkeypatch.setattr(pytilpack.python, "object", types.SimpleNamespace(__new__=new_instance), raising=False)

    def get_instance() -> ConcurrentConfig:
        start.wait()
        return ConcurrentConfig.get_singleton()

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(get_instance) for _ in range(10)]
        instances = [future.result(timeout=10) for future in futures]

    assert initializations == 1
    assert len(instances) == 10
    assert all(inst is instances[0] for inst in instances)


@pytest.mark.parametrize(
    "dst,src,expected",
    [
        ({"a": 1}, {"b": 2}, {"a": 1, "b": 2}),
        ({"a": 1}, {"a": 2}, {"a": 2}),
        ({"a": {"b": 1}}, {"a": {"c": 2}}, {"a": {"b": 1, "c": 2}}),
        ({"a": {"b": 1}}, {"a": {"b": 2, "c": 3}}, {"a": {"b": 2, "c": 3}}),
        ({"a": 1, "b": 2}, {"a": 10}, {"a": 10, "b": 2}),
        ([1, 2], [3, 4], [1, 2, 3, 4]),
        ([], [1], [1]),
        ([1], [], [1]),
        (1, 2, 2),
        ("a", "b", "b"),
        (1, "a", "a"),
        ([1], {"a": 1}, {"a": 1}),
        ({"a": 1}, [1], [1]),
        (None, 1, 1),
        (1, None, None),
        (
            {"a": [1, 2], "b": {"c": 1}},
            {"a": [3], "b": {"d": 2}},
            {"a": [1, 2, 3], "b": {"c": 1, "d": 2}},
        ),
    ],
)
def test_merge(dst, src, expected):
    actual = pytilpack.python.merge(dst, src)
    assert actual == expected


def test_deprecated():

    @pytilpack.python.deprecated()
    def old_func(x: int) -> int:
        return x * 2

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        result = old_func(5)
        assert result == 10
        assert len(w) == 1
        assert issubclass(w[0].category, DeprecationWarning)
        assert "old_func" in str(w[0].message)

    @pytilpack.python.deprecated(reason="Use new_func instead.")
    def old_func2() -> str:
        return "old"

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        result2 = old_func2()
        assert result2 == "old"
        assert len(w) == 1
        assert w[0].category is DeprecationWarning
        assert "old_func2" in str(w[0].message)
        assert "Use new_func instead." in str(w[0].message)

    @pytilpack.python.deprecated()
    async def old_async_func(x: int) -> int:
        return x * 3

    async def run_async():
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            result3 = await old_async_func(5)
            assert result3 == 15
            assert len(w) == 1
            assert issubclass(w[0].category, DeprecationWarning)
            assert "old_async_func" in str(w[0].message)

    asyncio.run(run_async())


def test_find_index() -> None:
    assert pytilpack.python.find_index(iter([1, 2, 4]), lambda x: x % 2 == 0) == 1
    assert pytilpack.python.find_index([1, 3], lambda x: x % 2 == 0) == -1


def test_convert_or_none() -> None:
    assert pytilpack.python.convert_or_none(None, int, 42, errors="strict") == 42
    assert pytilpack.python.convert_or_none("0", int, 42) == 0
    assert pytilpack.python.convert_or_none("invalid", int) is None
