import io
import pathlib
import tempfile

import pytest

import pytilpack.jsonc


@pytest.mark.parametrize(
    "text,expected",
    [
        ('{"a": 1} // comment', {"a": 1}),
        ('{"a":1 // note\r,"b":2\n}', {"a": 1, "b": 2}),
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


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
@pytest.mark.parametrize("comma", ["", ","])
def test_add_remove_nested(newline: str, comma: str) -> None:
    text = newline.join(['{"items": [{', '\t"keep" : 1' + comma + " // ,}", "}]}"])
    result = pytilpack.jsonc.add(text, ("items", 0), '日"', [True])
    assert result == newline.join(['{"items": [{', '\t"keep" : 1, // ,}', '\t"日\\"": [true]' + comma, "}]}"])
    assert pytilpack.jsonc.loads(result) == {"items": [{"keep": 1, '日"': [True]}]}
    assert pytilpack.jsonc.remove(result, ("items", 0), '日"') == text


@pytest.mark.parametrize("text", ["{}", "{/* note */}", "{\n // note\n}"])
def test_add_remove_empty(text: str) -> None:
    result = pytilpack.jsonc.add(text, (), "x", None)
    assert pytilpack.jsonc.loads(result) == {"x": None}
    assert pytilpack.jsonc.remove(result, (), "x") == text


@pytest.mark.parametrize("key", ["a", "b", "c"])
def test_remove_root(key: str) -> None:
    text = r'{"a": 1 /* , */, "\u0062": {"x": 2}, /* note */ "c": 3}'
    result = pytilpack.jsonc.remove(text, (), key)
    expected = {"a": 1, "b": {"x": 2}, "c": 3}
    del expected[key]
    assert pytilpack.jsonc.loads(result) == expected
    assert "/* note */" in result
    assert "/* , */" in result


def test_add_remove_errors() -> None:
    with pytest.raises(KeyError):
        pytilpack.jsonc.add(r'{"\u0061": 1}', (), "a", 2)
    with pytest.raises(KeyError):
        pytilpack.jsonc.remove("{}", (), "missing")
    with pytest.raises(ValueError, match="duplicate"):
        pytilpack.jsonc.remove('{"a": 1, "a": 2}', (), "a")
    with pytest.raises(TypeError):
        pytilpack.jsonc.add("[]", (), "a", 2)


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


@pytest.mark.parametrize("newline", [b"\n", b"\r\n", b"\r"])
def test_edit_file(tmp_path: pathlib.Path, newline: bytes) -> None:
    p = tmp_path / "config.jsonc"
    original = newline.join([b"{", b"  // note", b'  "value": 1', b"}", b""])
    p.write_bytes(original)
    pytilpack.jsonc.edit_file(p, {("value",): 42})
    updated = p.read_bytes()
    assert updated == original.replace(b"1", b"42")
    assert pytilpack.jsonc.load(io.BytesIO(updated)) == {"value": 42}


@pytest.mark.parametrize("encoding", ["utf-16", "utf-32"])
def test_edit_file_requires_bom(tmp_path: pathlib.Path, encoding: str) -> None:
    path = tmp_path / "config.jsonc"
    original = '{"n": 1}'.encode(f"{encoding}-le")
    path.write_bytes(original)
    with pytest.raises(UnicodeError):
        pytilpack.jsonc.edit_file(path, {("n",): 2}, encoding=encoding)
    assert path.read_bytes() == original

    pytilpack.jsonc.edit_file(path, {("n",): 2}, encoding=f"{encoding}-le")
    assert path.read_bytes() == '{"n": 2}'.encode(f"{encoding}-le")


def test_edit_file_locale(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "config.jsonc"
    path.write_bytes(b'// note\r{"n": 1}\r\n')
    pytilpack.jsonc.edit_file(path, {("n",): 2}, encoding="locale")
    assert path.read_bytes() == b'// note\r{"n": 2}\r\n'


def test_edit_file_decode_error(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "config.jsonc"
    original = '// 日\r\n{"n": 1}'.encode("cp932")
    path.write_bytes(original)
    with pytest.raises(UnicodeDecodeError):
        pytilpack.jsonc.edit_file(path, {("n",): 2})
    assert path.read_bytes() == original

    pytilpack.jsonc.edit_file(path, {("n",): 2}, errors="replace")
    assert path.read_bytes() == '// \ufffd\ufffd\r\n{"n": 2}'.encode()


def test_edit_file_keeps_original_on_encode_error(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "config.jsonc"
    original = b'{"x": 100}'
    path.write_bytes(original)
    with pytest.raises(UnicodeEncodeError):
        pytilpack.jsonc.edit_file(path, {("x",): "日"}, encoding="ascii")
    assert path.read_bytes() == original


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


@pytest.mark.parametrize("literal", ["1.", "-", "01", "1e+", '"a\nb"', r'"\x"'])
def test_edit_invalid_literal(literal: str) -> None:
    text = '{"a": ' + literal + ', "b": 2}'
    with pytest.raises(ValueError):
        pytilpack.jsonc.edit(text, {("b",): 3})
    stream = io.StringIO(text)
    with pytest.raises(ValueError):
        pytilpack.jsonc.edit_file(stream, {("b",): 3})
    assert stream.getvalue() == text
