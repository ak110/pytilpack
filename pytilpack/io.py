__lazy_modules__ = ["io", "pathlib", "typing"]

import io
import pathlib
import typing

PathOrIO = str | pathlib.Path | typing.IO[str] | typing.IO[bytes]


def read_text(
    source: PathOrIO,
    encoding: str = "utf-8",
    errors: str = "replace",
) -> str:
    if isinstance(source, (str, pathlib.Path)):
        return pathlib.Path(source).read_text(encoding=encoding, errors=errors)
    content = source.read()
    if isinstance(content, str):
        return content
    return bytes(content).decode(encoding=encoding, errors=errors)


def write_text(
    dest: PathOrIO,
    text: str,
    encoding: str = "utf-8",
    errors: str = "replace",
) -> None:
    if isinstance(dest, (str, pathlib.Path)):
        p = pathlib.Path(dest)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding=encoding, errors=errors)
    elif _is_binary_writer(dest):
        typing.cast(typing.IO[bytes], dest).write(text.encode(encoding=encoding, errors=errors))
    else:
        typing.cast(typing.IO[str], dest).write(text)


def _is_binary_writer(dest: typing.IO[str] | typing.IO[bytes]) -> bool:
    if isinstance(dest, (io.RawIOBase, io.BufferedIOBase)):
        return True
    # pyfltr: allow-comment: tempfileなどのラッパーは基底クラスで見分けられないため、空文字列を受け取れるかで判定する
    try:
        typing.cast(typing.IO[str], dest).write("")
    except TypeError:
        return True
    return False
