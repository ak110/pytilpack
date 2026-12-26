import io
import json
import pathlib
import tempfile

import pytest

import pytilpack.json


def test_load_not_exist(tmp_path: pathlib.Path) -> None:
    # pylint: disable=use-implicit-booleaness-not-comparison
    assert pytilpack.json.load(tmp_path / "not_exist.json") == {}


def test_load_not_exist_strict(tmp_path: pathlib.Path) -> None:
    with pytest.raises(FileNotFoundError):
        pytilpack.json.load(tmp_path / "not_exist.json", strict=True)


_DATA = {"a": "💯", "c": 1}
_EXTERNAL_JSON = '{"a": "💯", "c": 1}'


def test_load_save(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "a.json"
    pytilpack.json.save(path, _DATA)
    saved = path.read_text(encoding="utf-8")
    assert json.loads(saved) == _DATA
    assert "💯" in saved

    path.write_bytes(_EXTERNAL_JSON.encode("utf-8"))
    assert pytilpack.json.load(path) == _DATA


def test_load_save_io() -> None:
    text = io.StringIO()
    binary = io.BytesIO()
    pytilpack.json.save(text, _DATA)
    pytilpack.json.save(binary, _DATA)
    for saved in (text.getvalue(), binary.getvalue().decode("utf-8")):
        assert json.loads(saved) == _DATA
        assert "💯" in saved

    assert pytilpack.json.load(io.StringIO(_EXTERNAL_JSON)) == _DATA
    assert pytilpack.json.load(io.BytesIO(_EXTERNAL_JSON.encode("utf-8"))) == _DATA


def test_edit_preserves_blank_lines() -> None:
    text = '{\n  "name": "old",\n\n  "count": 1\n}\n'
    result = pytilpack.json.edit(text, {("name",): "new"})
    assert result == '{\n  "name": "new",\n\n  "count": 1\n}\n'


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_edit_file(tmp_path: pathlib.Path, newline: bytes) -> None:
    p = tmp_path / "a.json"
    original = newline.join([b"{", b'  "value": 1', b"}", b""])
    p.write_bytes(original)
    pytilpack.json.edit_file(p, {("value",): 42})
    assert p.read_bytes() == original.replace(b"1", b"42")


def test_edit_file_decode_error(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "a.json"
    original = '{"name": "日", "n": 1}'.encode("cp932")
    path.write_bytes(original)
    with pytest.raises(UnicodeDecodeError):
        pytilpack.json.edit_file(path, {("n",): 2})
    assert path.read_bytes() == original

    pytilpack.json.edit_file(path, {("n",): 2}, errors="replace")
    assert path.read_bytes() == '{"name": "\ufffd\ufffd", "n": 2}'.encode()


def test_save_binary_temporary_file_encoding() -> None:
    with tempfile.NamedTemporaryFile(mode="w+b") as f:
        pytilpack.json.save(f, {"a": "日本語"}, encoding="shift_jis")
        f.seek(0)
        assert f.read() == '{"a": "日本語"}\n'.encode("shift_jis")


@pytest.mark.parametrize("value,expected", [(1, '{\n  "x": 1\n}\n'), (12345, '{\n  "x": 12345\n}\n')])
def test_edit_file_stream(value: int, expected: str) -> None:
    original = '{\n  "x": 100\n}\n'
    text = io.StringIO(original)
    pytilpack.json.edit_file(text, {("x",): value})
    assert text.getvalue() == expected

    binary = io.BytesIO(original.encode("utf-8"))
    pytilpack.json.edit_file(binary, {("x",): value})
    assert binary.getvalue() == expected.encode("utf-8")
