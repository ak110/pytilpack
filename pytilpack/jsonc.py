__lazy_modules__ = ["dataclasses", "json", "pathlib", "pytilpack.io", "re", "typing"]

import dataclasses
import json
import pathlib
import re
import typing

import pytilpack.io

__all__ = ["add", "edit", "edit_file", "load", "loads", "remove"]

_PathKey = str | int
_Path = typing.Sequence[_PathKey]


def load(
    source: pytilpack.io.PathOrIO,
    encoding: str = "utf-8",
    errors: str = "replace",
    strict: bool = False,
    **kwargs,
) -> typing.Any:
    try:
        text = pytilpack.io.read_text(source, encoding=encoding, errors=errors)
    except FileNotFoundError:
        if strict:
            raise
        return {}
    return loads(text, **kwargs)


def loads(text: str, **kwargs) -> typing.Any:
    return json.loads(_remove_trailing_commas(_remove_comments(text)), **kwargs)


def _remove_comments(text: str) -> str:
    pattern = re.compile(
        r'"(?:[^"\\]|\\.)*"'
        r"|//[^\r\n]*"
        r"|/\*.*?\*/",
        re.DOTALL,
    )

    def replacer(m: re.Match) -> str:
        s = m.group(0)
        if s.startswith('"'):
            return s
        if s.startswith("/*"):
            return "\n" * s.count("\n")
        return ""

    return pattern.sub(replacer, text)


def edit(
    text: str,
    updates: typing.Mapping[_Path, typing.Any],
    ensure_ascii: bool = False,
    default: typing.Callable[[typing.Any], typing.Any] | None = None,
    **dumps_kwargs: typing.Any,
) -> str:
    root = _Parser(text).parse()
    replacements: list[tuple[int, int, str]] = []
    for path, value in updates.items():
        node = _resolve(root, tuple(path))
        dumped = json.dumps(value, ensure_ascii=ensure_ascii, default=default, **dumps_kwargs)
        replacements.append((node.start, node.end, dumped))
    replacements.sort(key=lambda r: r[0], reverse=True)
    for i in range(len(replacements) - 1):
        curr_start = replacements[i][0]
        next_end = replacements[i + 1][1]
        if curr_start < next_end:
            raise ValueError("updates contains overlapping paths; specify paths that do not contain one another")
    result = text
    for start, end, new_text in replacements:
        result = result[:start] + new_text + result[end:]
    return result


def edit_file(
    path: pytilpack.io.PathOrIO,
    updates: typing.Mapping[_Path, typing.Any],
    encoding: str = "utf-8",
    errors: str = "strict",
    ensure_ascii: bool = False,
    default: typing.Callable[[typing.Any], typing.Any] | None = None,
    **dumps_kwargs: typing.Any,
) -> None:
    if isinstance(path, (str, pathlib.Path)):
        file_path = pathlib.Path(path)
        with file_path.open(encoding=encoding, errors=errors, newline="") as source:
            original = source.read()
            encoding = source.encoding
        updated = edit(original, updates, ensure_ascii=ensure_ascii, default=default, **dumps_kwargs)
        file_path.write_bytes(updated.encode(encoding, errors))
        return

    stream = typing.cast(typing.IO[typing.Any], path)
    stream.seek(0)
    content = stream.read()
    original = content if isinstance(content, str) else bytes(content).decode(encoding=encoding, errors=errors)
    updated = edit(original, updates, ensure_ascii=ensure_ascii, default=default, **dumps_kwargs)
    # pyfltr: allow-comment: 追記モードの書き込みは常に末尾へ届くため、書く前に空にする
    stream.seek(0)
    stream.truncate()
    try:
        pytilpack.io.write_text(stream, updated, encoding=encoding, errors=errors)
    except UnicodeError:
        stream.seek(0)
        stream.truncate()
        stream.write(content)
        raise


@dataclasses.dataclass
class _Member:
    start: int
    value: "_Node"
    comma: int | None
    previous_comma: int | None
    duplicate: bool


@dataclasses.dataclass
class _Node:
    kind: str
    start: int
    end: int
    members: dict[str, _Member] | None = None
    items: list["_Node"] | None = None


def add(text: str, path: _Path, key: str, value: typing.Any) -> str:
    parent = _resolve(_Parser(text).parse(), tuple(path))
    members = parent.members
    if members is None or not isinstance(key, str):
        raise TypeError("add requires an object and a string key")
    if key in members:
        raise KeyError(key)

    entry = json.dumps({key: value}, ensure_ascii=False, allow_nan=False)[1:-1]
    close = parent.end - 1
    prefix = text[:close]
    last = max(members.values(), key=lambda member: member.start, default=None)
    if last is not None:
        if last.comma is None:
            prefix = text[: last.value.end] + "," + text[last.value.end : close]
        else:
            entry += ","

    line = max(prefix.rfind("\n"), prefix.rfind("\r")) + 1
    if line > parent.start and not prefix[line:].strip():
        newline = "\r\n" if prefix[:line].endswith("\r\n") else prefix[line - 1]
        indent = prefix[line:] + "  "
        if last is not None:
            before_key = text[: last.start]
            key_indent = before_key[max(before_key.rfind("\n"), before_key.rfind("\r")) + 1 :]
            if not key_indent.strip():
                indent = key_indent
        return prefix[:line] + indent + entry + newline + prefix[line:] + text[close:]
    space = " " if members and not prefix[-1].isspace() else ""
    return prefix + space + entry + text[close:]


def remove(text: str, path: _Path, key: str) -> str:
    members = _resolve(_Parser(text).parse(), tuple(path)).members
    if members is None or not isinstance(key, str):
        raise TypeError("remove requires an object and a string key")
    member = members[key]
    if member.duplicate:
        raise ValueError(f"cannot remove ambiguous duplicate key {key!r}")
    prefix = text[: member.start]
    suffix = text[member.value.end :]
    if member.comma is not None:
        suffix = text[member.value.end : member.comma] + text[member.comma + 1 :]
    elif member.previous_comma is not None:
        prefix = text[: member.previous_comma] + text[member.previous_comma + 1 : member.start]

    line = max(prefix.rfind("\n"), prefix.rfind("\r")) + 1
    if not prefix[line:].strip() and (end := re.match(r"[ \t]*(?:\r\n?|\n)", suffix)):
        return prefix[:line] + suffix[end.end() :]
    return prefix + suffix


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.decoder = json.JSONDecoder()
        self.pos = 0

    def parse(self) -> _Node:
        self._skip_ws()
        node = self._parse_value()
        self._skip_ws()
        if self.pos != len(self.text):
            raise ValueError(
                f"unexpected trailing content at offset {self.pos}; only whitespace and comments may follow the top-level value"
            )
        return node

    def _skip_ws(self) -> None:
        text = self.text
        n = len(text)
        while self.pos < n:
            ch = text[self.pos]
            if ch in " \t\r\n":
                self.pos += 1
                continue
            if ch == "/" and self.pos + 1 < n:
                nxt = text[self.pos + 1]
                if nxt == "/":
                    self.pos += 2
                    while self.pos < n and text[self.pos] not in "\r\n":
                        self.pos += 1
                    continue
                if nxt == "*":
                    end = text.find("*/", self.pos + 2)
                    if end == -1:
                        raise ValueError(f"unterminated block comment at offset {self.pos}; close it with '*/'")
                    self.pos = end + 2
                    continue
            return

    def _parse_value(self) -> _Node:
        self._skip_ws()
        if self.pos >= len(self.text):
            raise ValueError("unexpected end of input; expected a value (object, array, string, number, true, false or null)")
        ch = self.text[self.pos]
        if ch == "{":
            return self._parse_object()
        if ch == "[":
            return self._parse_array()
        if ch == '"':
            start = self.pos
            self._parse_string()
            return _Node("string", start, self.pos)
        if ch == "-" or ch.isdigit():
            start = self.pos
            _, self.pos = self.decoder.raw_decode(self.text, self.pos)
            return _Node("number", start, self.pos)
        if self.text.startswith("true", self.pos):
            node = _Node("true", self.pos, self.pos + 4)
            self.pos += 4
            return node
        if self.text.startswith("false", self.pos):
            node = _Node("false", self.pos, self.pos + 5)
            self.pos += 5
            return node
        if self.text.startswith("null", self.pos):
            node = _Node("null", self.pos, self.pos + 4)
            self.pos += 4
            return node
        raise ValueError(
            f"unexpected character {ch!r} at offset {self.pos};"
            " expected a value (object, array, string, number, true, false or null)"
        )

    def _parse_object(self) -> _Node:
        start = self.pos
        self.pos += 1
        members: dict[str, _Member] = {}
        previous_comma = None
        while True:
            self._skip_ws()
            if self.pos >= len(self.text):
                raise ValueError(f"unterminated object starting at offset {start}; close it with '}}'")
            ch = self.text[self.pos]
            if ch == "}":
                self.pos += 1
                return _Node("object", start, self.pos, members=members)
            key_start = self.pos
            key = self._parse_string()
            self._skip_ws()
            if self.pos >= len(self.text) or self.text[self.pos] != ":":
                raise ValueError(f"expected ':' at offset {self.pos}")
            self.pos += 1
            value_node = self._parse_value()
            self._skip_ws()
            comma = self.pos if self.text.startswith(",", self.pos) else None
            members[key] = _Member(key_start, value_node, comma, previous_comma, key in members)
            if comma is not None:
                previous_comma = comma
                self.pos += 1
                continue
            self._skip_ws()
            if self.pos < len(self.text) and self.text[self.pos] == "}":
                self.pos += 1
                return _Node("object", start, self.pos, members=members)
            raise ValueError(f"expected ',' or '}}' at offset {self.pos}")

    def _parse_array(self) -> _Node:
        start = self.pos
        self.pos += 1
        items: list[_Node] = []
        while True:
            self._skip_ws()
            if self.pos >= len(self.text):
                raise ValueError(f"unterminated array starting at offset {start}; close it with ']'")
            if self.text[self.pos] == "]":
                self.pos += 1
                return _Node("array", start, self.pos, items=items)
            value_node = self._parse_value()
            items.append(value_node)
            self._skip_ws()
            if self.pos < len(self.text) and self.text[self.pos] == ",":
                self.pos += 1
                continue
            self._skip_ws()
            if self.pos < len(self.text) and self.text[self.pos] == "]":
                self.pos += 1
                return _Node("array", start, self.pos, items=items)
            raise ValueError(f"expected ',' or ']' at offset {self.pos}")

    def _parse_string(self) -> str:
        if self.text[self.pos] != '"':
            raise ValueError(f"expected string at offset {self.pos}")
        try:
            value, self.pos = self.decoder.raw_decode(self.text, self.pos)
        except json.JSONDecodeError as exc:
            if exc.msg.startswith("Unterminated string"):
                raise ValueError(f"unterminated string starting at offset {self.pos}; close it with '\"'") from exc
            raise
        return value


def _resolve(root: _Node, path: tuple[_PathKey, ...]) -> _Node:
    node = root
    for i, key in enumerate(path):
        if isinstance(key, str):
            if node.kind != "object" or node.members is None:
                raise TypeError(f"path {path[: i + 1]!r} expects an object but got {node.kind}")
            if key not in node.members:
                raise KeyError(
                    f"path {path[: i + 1]!r} does not exist; specify an existing key (available: {sorted(node.members)!r})"
                )
            node = node.members[key].value
        elif isinstance(key, int) and not isinstance(key, bool):
            if node.kind != "array" or node.items is None:
                raise TypeError(f"path {path[: i + 1]!r} expects an array but got {node.kind}")
            items = node.items
            try:
                node = items[key]
            except IndexError as exc:
                raise IndexError(
                    f"array index out of range at path {path[: i + 1]!r}: {key};"
                    f" specify an index from {-len(items)} to {len(items) - 1}"
                ) from exc
        else:
            raise TypeError(f"path key must be str or int, got {type(key).__name__}")
    return node


def _remove_trailing_commas(text: str) -> str:
    pattern = re.compile(
        r'"(?:[^"\\]|\\.)*"'
        r"|,\s*(?=[}\]])",
        re.DOTALL,
    )

    def replacer(m: re.Match) -> str:
        s = m.group(0)
        if s.startswith('"'):
            return s
        return "\n" * s.count("\n")

    return pattern.sub(replacer, text)
