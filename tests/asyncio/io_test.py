import collections.abc
import datetime as dt
import inspect
import io
import json
import pathlib
import typing

import pytest
import yaml

import pytilpack.asyncio
import pytilpack.json
import pytilpack.jsonc
import pytilpack.pathlib
import pytilpack.yaml


@pytest.mark.asyncio
async def test_file_operations(tmp_path: pathlib.Path) -> None:
    text_file = tmp_path / "test.txt"
    bytes_file = tmp_path / "test.bin"

    test_text = "Hello, World!\n日本語テスト"
    test_bytes = b"Hello, World!\x00\x01\x02"

    await pytilpack.asyncio.write_text(text_file, test_text)
    assert text_file.read_text(encoding="utf-8") == test_text
    text_file.write_bytes(test_text.encode("utf-8"))

    result_text = await pytilpack.asyncio.read_text(text_file)
    assert result_text == test_text

    await pytilpack.asyncio.write_bytes(bytes_file, test_bytes)
    assert bytes_file.read_bytes() == test_bytes
    bytes_file.write_bytes(test_bytes)

    result_bytes = await pytilpack.asyncio.read_bytes(bytes_file)
    assert result_bytes == test_bytes


@pytest.mark.asyncio
async def test_json_operations(tmp_path: pathlib.Path) -> None:
    json_file = tmp_path / "test.json"

    test_data = {"name": "テスト", "value": 42, "list": [1, 2, 3], "nested": {"key": "value"}}

    await pytilpack.asyncio.write_json(json_file, test_data)
    assert json.loads(json_file.read_text(encoding="utf-8")) == test_data
    json_file.write_text('{"name":"テスト","value":42,"list":[1,2,3],"nested":{"key":"value"}}', encoding="utf-8")

    result = await pytilpack.asyncio.read_json(json_file)
    assert result == test_data


@pytest.mark.parametrize(
    "name,text",
    [
        ("read_json", '{"x":1}'),
        ("read_jsonc", '{"x":1} // comment'),
        ("read_yaml", "x: !include missing"),
        ("read_yaml_all", "x: 1\n---\nx: !include missing"),
    ],
)
@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.asyncio
async def test_missing_reference(tmp_path: pathlib.Path, name: str, text: str, strict: bool) -> None:
    reference = tmp_path / "missing"
    options: dict[str, typing.Any] = {"strict": strict}
    if name.startswith("read_json"):
        options["object_hook"] = lambda _: reference.read_text(encoding="utf-8")
    else:
        # pyfltr: allow-comment: SafeLoaderの祖先数はPyYAMLが決める。タグの登録をこの試験に限るため継承する
        class Loader(yaml.SafeLoader):  # pylint: disable=too-many-ancestors
            pass

        Loader.add_constructor("!include", lambda _loader, _node: reference.read_text(encoding="utf-8"))
        options["Loader"] = Loader

    with pytest.raises(FileNotFoundError) as error:
        _SYNC_FUNCTIONS[name](io.StringIO(text), **options)
    assert error.value.filename == str(reference)
    with pytest.raises(FileNotFoundError) as error:
        await getattr(pytilpack.asyncio, name)(io.StringIO(text), **options)
    assert error.value.filename == str(reference)


@pytest.mark.parametrize("name", ["read_json", "read_jsonc", "read_yaml", "read_yaml_all"])
@pytest.mark.asyncio
async def test_missing_input(tmp_path: pathlib.Path, name: str) -> None:
    path = tmp_path / "missing"
    read = getattr(pytilpack.asyncio, name)
    assert await read(path) == ([] if name == "read_yaml_all" else {})
    with pytest.raises(FileNotFoundError) as error:
        await read(path, strict=True)
    assert error.value.filename == str(path)


@pytest.mark.asyncio
async def test_json_operations_with_options(tmp_path: pathlib.Path) -> None:
    json_file = tmp_path / "test_options.json"

    test_data = {"z": 1, "a": 2, "japanese": "日本語"}

    await pytilpack.asyncio.write_json(json_file, test_data, sort_keys=True, indent=2)

    content = await pytilpack.asyncio.read_text(json_file)
    lines = content.strip().split("\n")
    assert '"a": 2' in lines[1]
    assert '"japanese": "日本語"' in lines[2]
    assert '"z": 1' in lines[3]

    result = await pytilpack.asyncio.read_json(json_file)
    assert result == test_data


@pytest.mark.asyncio
async def test_jsonc_operations(tmp_path: pathlib.Path) -> None:
    jsonc_file = tmp_path / "test.jsonc"
    await pytilpack.asyncio.write_text(
        jsonc_file,
        '{\n  // comment\n  "a": 1,\n  "b": [1, 2,],\n}\n',
    )
    assert await pytilpack.asyncio.read_jsonc(jsonc_file) == {"a": 1, "b": [1, 2]}


@pytest.mark.asyncio
async def test_yaml_operations(tmp_path: pathlib.Path) -> None:
    yaml_file = tmp_path / "test.yaml"
    yaml_data = {"a": 1, "b": [1, 2]}
    await pytilpack.asyncio.write_yaml(yaml_file, yaml_data)
    assert yaml.safe_load(yaml_file.read_text(encoding="utf-8")) == yaml_data
    yaml_file.write_text("a: 1\nb: [1, 2]\n", encoding="utf-8")
    assert await pytilpack.asyncio.read_yaml(yaml_file) == yaml_data

    yaml_all_file = tmp_path / "test_all.yaml"
    yaml_all_data = [{"a": 1}, {"b": 2}]
    await pytilpack.asyncio.write_yaml_all(yaml_all_file, yaml_all_data)
    assert list(yaml.safe_load_all(yaml_all_file.read_text(encoding="utf-8"))) == yaml_all_data
    yaml_all_file.write_text("a: 1\n---\nb: 2\n", encoding="utf-8")
    assert await pytilpack.asyncio.read_yaml_all(yaml_all_file) == yaml_all_data

    old_root = tmp_path / "old"
    old_root.mkdir()
    old_file = old_root / "old.txt"
    await pytilpack.asyncio.write_text(old_file, "old")
    before = dt.datetime.now() + dt.timedelta(days=1)
    await pytilpack.asyncio.delete_old_files(old_root, before)
    assert not old_file.exists()


@pytest.mark.asyncio
async def test_deletion_preserve_external(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "outside"
    empty = target / "empty"
    empty.mkdir(parents=True)
    protected = target / "old.txt"
    protected.write_text("protected", encoding="utf-8")
    root = tmp_path / "root"
    root.mkdir()
    link = root / "link"
    link.symlink_to(target, target_is_directory=True)

    await pytilpack.asyncio.delete_old_files(root, dt.datetime(2100, 1, 1), keep_root_empty_dir=False)
    assert protected.is_file()
    assert protected.read_text(encoding="utf-8") == "protected"
    assert empty.is_dir()
    await pytilpack.asyncio.delete_empty_dirs(root, keep_root=False)

    assert protected.read_text(encoding="utf-8") == "protected"
    assert empty.is_dir()
    assert link.is_symlink()


@pytest.mark.asyncio
async def test_file_operations_with_encoding(tmp_path: pathlib.Path) -> None:
    test_file = tmp_path / "test_encoding.txt"
    test_text = "Hello, 日本語"

    await pytilpack.asyncio.write_text(test_file, test_text, encoding="utf-8")
    result = await pytilpack.asyncio.read_text(test_file, encoding="utf-8")
    assert result == test_text

    await pytilpack.asyncio.write_text(test_file, test_text, encoding="shift_jis")
    assert test_file.read_bytes() == "Hello, 日本語".encode("shift_jis")
    result = await pytilpack.asyncio.read_text(test_file, encoding="shift_jis")
    assert result == test_text

    await pytilpack.asyncio.write_text(test_file, "Hello\udc80World", encoding="utf-8", errors="ignore")
    result = await pytilpack.asyncio.read_text(test_file, encoding="utf-8")
    assert result == "HelloWorld"


@pytest.mark.asyncio
async def test_asyncio_io_helpers(tmp_path: pathlib.Path) -> None:
    text_file = tmp_path / "append.txt"
    bytes_file = tmp_path / "append.bin"
    await pytilpack.asyncio.write_text(text_file, "hello")
    await pytilpack.asyncio.append_text(text_file, " world")
    assert await pytilpack.asyncio.read_text(text_file) == "hello world"

    await pytilpack.asyncio.write_bytes(bytes_file, b"\x01\x02")
    await pytilpack.asyncio.append_bytes(bytes_file, b"\x03")
    assert await pytilpack.asyncio.read_bytes(bytes_file) == b"\x01\x02\x03"

    delete_file = tmp_path / "delete.txt"
    await pytilpack.asyncio.write_text(delete_file, "x")
    assert delete_file.exists()
    await pytilpack.asyncio.delete_file(delete_file)
    assert not delete_file.exists()

    size_file = tmp_path / "size.bin"
    await pytilpack.asyncio.write_bytes(size_file, b"\x00\x01\x02\x03")
    assert await pytilpack.asyncio.get_size(size_file) == 4

    empty_root = tmp_path / "empty_root"
    empty_child = empty_root / "child"
    empty_child.mkdir(parents=True)
    await pytilpack.asyncio.delete_empty_dirs(empty_root)
    assert empty_root.exists()
    assert not empty_child.exists()

    src_dir = tmp_path / "src"
    dst_dir = tmp_path / "dst"
    src_dir.mkdir()
    await pytilpack.asyncio.write_text(src_dir / "file.txt", "data")
    await pytilpack.asyncio.sync(src_dir, dst_dir)
    assert (dst_dir / "file.txt").exists()

    await pytilpack.asyncio.write_text(dst_dir / "extra.txt", "extra")
    await pytilpack.asyncio.sync(src_dir, dst_dir, delete=True)
    assert not (dst_dir / "extra.txt").exists()

    copy_src = tmp_path / "copy_src.txt"
    await pytilpack.asyncio.write_text(copy_src, "copy_test")
    copy_dst = tmp_path / "copy_dst.txt"
    await pytilpack.asyncio.copy2(copy_src, copy_dst)
    assert copy_dst.read_text() == "copy_test"

    tree_src = tmp_path / "tree_src"
    tree_src.mkdir()
    await pytilpack.asyncio.write_text(tree_src / "a.txt", "aaa")
    tree_dst = tmp_path / "tree_dst"
    await pytilpack.asyncio.copytree(tree_src, tree_dst)
    assert (tree_dst / "a.txt").read_text() == "aaa"

    move_src = tmp_path / "move_src.txt"
    await pytilpack.asyncio.write_text(move_src, "move_test")
    move_dst = tmp_path / "move_dst.txt"
    await pytilpack.asyncio.move(move_src, move_dst)
    assert not move_src.exists()
    assert move_dst.read_text() == "move_test"

    rmtree_dir = tmp_path / "rmtree_dir"
    rmtree_dir.mkdir()
    await pytilpack.asyncio.write_text(rmtree_dir / "x.txt", "x")
    rmtree_result = await pytilpack.asyncio.rmtree(rmtree_dir)
    assert not rmtree_dir.exists()
    assert isinstance(rmtree_result, pytilpack.pathlib.RmtreeResult)
    assert rmtree_result.files == 1
    assert rmtree_result.dirs == 1
    assert rmtree_result.total_size == 1
    assert rmtree_result.errors == 0

    usage = await pytilpack.asyncio.disk_usage(tmp_path)
    assert usage.total > 0


_SYNC_FUNCTIONS: dict[str, collections.abc.Callable[..., typing.Any]] = {
    "read_json": pytilpack.json.load,
    "write_json": pytilpack.json.save,
    "read_jsonc": pytilpack.jsonc.load,
    "read_yaml": pytilpack.yaml.load,
    "read_yaml_all": pytilpack.yaml.load_all,
    "write_yaml": pytilpack.yaml.save,
    "write_yaml_all": pytilpack.yaml.save_all,
}


def _assert_io_signature(name: str) -> None:
    sync = inspect.signature(_SYNC_FUNCTIONS[name])
    asynchronous = inspect.signature(getattr(pytilpack.asyncio, name))
    sync_params = list(sync.parameters.values())[1:]
    async_params = list(asynchronous.parameters.values())[1:]
    defaults = {"Loader": yaml.SafeLoader, "Dumper": pytilpack.yaml.CustomDumper}
    async_params = [
        param.replace(default=defaults[param.name]) if param.name in defaults and param.default is None else param
        for param in async_params
    ]
    assert [(param.name, param.kind, param.default) for param in sync_params] == [
        (param.name, param.kind, param.default) for param in async_params
    ]


@pytest.mark.parametrize("name", list(_SYNC_FUNCTIONS))
def test_io_signature_matches_sync(name: str) -> None:
    _assert_io_signature(name)


def test_signature_check_rejects_sync_only_argument(monkeypatch: pytest.MonkeyPatch) -> None:
    original = inspect.signature(pytilpack.json.load)
    parameters = list(original.parameters.values())
    position = next(
        (index for index, param in enumerate(parameters) if param.kind == inspect.Parameter.VAR_KEYWORD), len(parameters)
    )
    parameters.insert(position, inspect.Parameter("future_option", inspect.Parameter.KEYWORD_ONLY, default=None))
    monkeypatch.setattr(pytilpack.json.load, "__signature__", original.replace(parameters=parameters), raising=False)
    with pytest.raises(AssertionError):
        _assert_io_signature("read_json")
