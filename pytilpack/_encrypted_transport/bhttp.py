__lazy_modules__ = ["dataclasses", "pytilpack._encrypted_transport.chunked"]

import dataclasses

from pytilpack._encrypted_transport.chunked import FormatError, decode_varint, encode_varint

Fields = list[tuple[bytes, bytes]]


@dataclasses.dataclass
class Request:
    method: bytes
    scheme: bytes
    authority: bytes
    path: bytes
    headers: Fields
    content: bytes = b""


@dataclasses.dataclass
class Response:
    status: int
    headers: Fields
    content: bytes = b""


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.offset = 0

    def at_end(self) -> bool:
        return self.offset >= len(self.data)

    def varint(self) -> int:
        decoded = decode_varint(self.data, self.offset)
        if decoded is None:
            raise FormatError("Binary HTTPの可変長整数が不完全")
        value, self.offset = decoded
        return value

    def take(self, length: int) -> bytes:
        if self.offset + length > len(self.data):
            raise FormatError("Binary HTTPの値が不完全")
        value = self.data[self.offset : self.offset + length]
        self.offset += length
        return value

    def string(self) -> bytes:
        return self.take(self.varint())

    def known_fields(self) -> Fields:
        if self.at_end():
            return []
        return _parse_fields(_Reader(self.string()), terminated=False)

    def indeterminate_fields(self) -> Fields:
        if self.at_end():
            return []
        return _parse_fields(self, terminated=True)

    def known_content(self) -> bytes:
        if self.at_end():
            return b""
        return self.string()

    def indeterminate_content(self) -> bytes:
        parts: list[bytes] = []
        while not self.at_end():
            length = self.varint()
            if length == 0:
                break
            parts.append(self.take(length))
        return b"".join(parts)

    def ensure_padding(self) -> None:
        if any(self.data[self.offset :]):
            raise FormatError("Binary HTTPの末尾に余分なデータがある")


def _parse_fields(reader: _Reader, terminated: bool) -> Fields:
    fields: Fields = []
    while not reader.at_end():
        name_length = reader.varint()
        if terminated and name_length == 0:
            return fields
        name = reader.take(name_length)
        fields.append((name, reader.string()))
    return fields


def _encode_string(value: bytes) -> bytes:
    return encode_varint(len(value)) + value


def _encode_fields(fields: Fields) -> bytes:
    return b"".join(_encode_string(name.lower()) + _encode_string(value) for name, value in fields)


def encode_request(request: Request) -> bytes:
    fields = _encode_fields(request.headers)
    return (
        encode_varint(0)
        + _encode_string(request.method)
        + _encode_string(request.scheme)
        + _encode_string(request.authority)
        + _encode_string(request.path)
        + _encode_string(fields)
        + _encode_string(request.content)
        + encode_varint(0)
    )


def decode_request(data: bytes) -> Request:
    reader = _Reader(data)
    framing = reader.varint()
    if framing not in (0, 2):
        raise FormatError(f"Binary HTTPの要求でないFraming Indicator: {framing}")
    method, scheme, authority, path = reader.string(), reader.string(), reader.string(), reader.string()
    if framing == 0:
        headers = reader.known_fields()
        content = reader.known_content()
        reader.known_fields()
    else:
        headers = reader.indeterminate_fields()
        content = reader.indeterminate_content()
        reader.indeterminate_fields()
    reader.ensure_padding()
    return Request(method=method, scheme=scheme, authority=authority, path=path, headers=headers, content=content)


def encode_response_head(status: int, headers: Fields) -> bytes:
    return encode_varint(3) + encode_varint(status) + _encode_fields(headers) + encode_varint(0)


def encode_content_chunk(data: bytes) -> bytes:
    if not data:
        return b""
    return encode_varint(len(data)) + data


def encode_response_end() -> bytes:
    return encode_varint(0) + encode_varint(0)


def decode_response(data: bytes) -> Response:
    reader = _Reader(data)
    framing = reader.varint()
    if framing not in (1, 3):
        raise FormatError(f"Binary HTTPの応答でないFraming Indicator: {framing}")
    while True:
        status = reader.varint()
        headers = reader.known_fields() if framing == 1 else reader.indeterminate_fields()
        if not 100 <= status <= 199:
            break
    if framing == 1:
        content = reader.known_content()
        reader.known_fields()
    else:
        content = reader.indeterminate_content()
        reader.indeterminate_fields()
    reader.ensure_padding()
    return Response(status=status, headers=headers, content=content)
