import io
import pathlib
import tempfile

import pytest

import pytilpack.jsonc


@pytest.mark.parametrize(
    "text,expected",
    [
        ('{"a": 1} // comment', {"a": 1}),
        ('{"a": /* comment */ 1}', {"a": 1}),
        ('{\n/* comment\n   line2 */\n"a": 1}', {"a": 1}),
        ('{"a": "//not a comment"}', {"a": "//not a comment"}),
        ('{"a": "/* not a comment */"}', {"a": "/* not a comment */"}),
        ('{"a": 1, "b": "hello"}', {"a": 1, "b": "hello"}),
        ('{"a": 1,}', {"a": 1}),
        ('{"a": [1, 2,]}', {"a": [1, 2]}),
        ('{"a": 1, // last\n}', {"a": 1}),
        ('{"a": ",}"}', {"a": ",}"}),
    ],
)
def test_loads(text: str, expected: dict) -> None:
    assert pytilpack.jsonc.loads(text) == expected


def test_load(tmp_path: pathlib.Path) -> None:
    p = tmp_path / "test.jsonc"
    p.write_text('{\n  // comment\n  "key": "value"\n}\n', encoding="utf-8")
    assert pytilpack.jsonc.load(p) == {"key": "value"}

    assert pytilpack.jsonc.load(tmp_path / "missing.jsonc") == {}

    with pytest.raises(FileNotFoundError):
        pytilpack.jsonc.load(tmp_path / "missing.jsonc", strict=True)


def test_edit_preserves_comments_and_blank_lines() -> None:
    text = (
        "{\n"
        "  // トップの説明\n"
        '  "name": "old",\n'
        "\n"
        '  "config": {\n'
        "    /* ネストの説明 */\n"
        '    "port": 8080,\n'
        '    "debug": false\n'
        "  }\n"
        "}\n"
    )
    result = pytilpack.jsonc.edit(text, {("name",): "new", ("config", "port"): 9090})
    assert result == (
        "{\n"
        "  // トップの説明\n"
        '  "name": "new",\n'
        "\n"
        '  "config": {\n'
        "    /* ネストの説明 */\n"
        '    "port": 9090,\n'
        '    "debug": false\n'
        "  }\n"
        "}\n"
    )


def test_edit_array_index() -> None:
    text = '{"items": [\n  1, // first\n  2, // second\n  3, // third\n]}\n'
    result = pytilpack.jsonc.edit(text, {("items", 1): 20})
    assert result == '{"items": [\n  1, // first\n  20, // second\n  3, // third\n]}\n'


def test_edit_root_replacement() -> None:
    text = '// header\n{"a": 1}\n'
    result = pytilpack.jsonc.edit(text, {(): {"b": 2}})
    assert result == '// header\n{"b": 2}\n'


def test_edit_type_mismatch_raises() -> None:
    with pytest.raises(TypeError):
        pytilpack.jsonc.edit('{"a": 1}', {("a", "b"): 2})


def test_edit_file(tmp_path: pathlib.Path) -> None:
    p = tmp_path / "config.jsonc"
    p.write_text('{\n  // note\n  "value": 1\n}\n', encoding="utf-8")
    pytilpack.jsonc.edit_file(p, {("value",): 42})
    assert p.read_text(encoding="utf-8") == '{\n  // note\n  "value": 42\n}\n'


def test_load_io() -> None:
    text = '{\n  // comment\n  "key": "value"\n}\n'

    buf = io.StringIO(text)
    assert pytilpack.jsonc.load(buf) == {"key": "value"}

    buf_b = io.BytesIO(text.encode("utf-8"))
    assert pytilpack.jsonc.load(buf_b) == {"key": "value"}


@pytest.mark.parametrize(
    "text,expected",
    [
        ('{"a": 1} x', "only whitespace and comments may follow the top-level value"),
        ('{"a": 1 /* x', "close it with '\\*/'"),
        ("", "expected a value"),
        ('{"a": ?}', "unexpected character '\\?' at offset 6; expected a value"),
        ('{"a": 1,', "unterminated object starting at offset 0; close it with '}'"),
        ("[1,", "unterminated array starting at offset 0; close it with ']'"),
        ('{"a": "x', "unterminated string starting at offset 6; close it with '\"'"),
    ],
)
def test_edit_parse_error_messages(text: str, expected: str) -> None:
    with pytest.raises(ValueError, match=expected):
        pytilpack.jsonc.edit(text, {})


def test_edit_path_error_messages() -> None:
    with pytest.raises(ValueError, match="specify paths that do not contain one another"):
        pytilpack.jsonc.edit('{"a": {"b": 1}}', {("a",): {"c": 3}, ("a", "b"): 2})
    with pytest.raises(KeyError, match="path \\('b',\\) does not exist; specify an existing key \\(available: \\['a'\\]\\)"):
        pytilpack.jsonc.edit('{"a": 1}', {("b",): 2})
    with pytest.raises(IndexError, match="specify an index from -2 to 1"):
        pytilpack.jsonc.edit("[1, 2]", {(2,): 3})


@pytest.mark.parametrize("value", ["短", "元の値よりもずっと長い値"])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_edit_file_stream(value: str, encoding: str) -> None:
    original = '{\n  // 説明\n\n  "x": "元の値です"\n}\n'
    expected = f'{{\n  // 説明\n\n  "x": "{value}"\n}}\n'

    text = io.StringIO(original)
    pytilpack.jsonc.edit_file(text, {("x",): value}, encoding=encoding)
    assert text.getvalue() == expected

    binary = io.BytesIO(original.encode(encoding))
    pytilpack.jsonc.edit_file(binary, {("x",): value}, encoding=encoding)
    assert binary.getvalue() == expected.encode(encoding)

    with tempfile.NamedTemporaryFile(mode="w+", encoding=encoding) as f:
        f.write(original)
        pytilpack.jsonc.edit_file(f, {("x",): value})
        f.seek(0)
        assert f.read() == expected


@pytest.mark.parametrize("mode", ["r+", "a+", "r+b", "a+b"])
@pytest.mark.parametrize("value", [1, 12345])
def test_edit_file_opened_file(tmp_path: pathlib.Path, mode: str, value: int) -> None:
    path = tmp_path / "a.jsonc"
    path.write_bytes(b'{"x": 100} // note')
    with path.open(mode) as f:
        pytilpack.jsonc.edit_file(f, {("x",): value})
    assert path.read_bytes() == f'{{"x": {value}}} // note'.encode()


@pytest.mark.parametrize("mode", ["r+", "a+", "r+b", "a+b"])
def test_edit_file_opened_file_keeps_original_on_encode_error(tmp_path: pathlib.Path, mode: str) -> None:
    path = tmp_path / "a.jsonc"
    original = b'{"x": 100}'
    path.write_bytes(original)
    with path.open(mode, encoding=None if "b" in mode else "ascii") as f, pytest.raises(UnicodeEncodeError):
        pytilpack.jsonc.edit_file(f, {("x",): "日"}, encoding="ascii", errors="strict")
    assert path.read_bytes() == original
