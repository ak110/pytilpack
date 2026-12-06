__lazy_modules__ = ["dataclasses", "os", "pytilpack._encrypted_transport"]

import dataclasses
import os

from pytilpack._encrypted_transport import hpke

REQUEST_INFO_LABEL = b"message/bhttp chunked request"
RESPONSE_EXPORT_LABEL = b"message/bhttp chunked response"
FINAL_AAD = b"final"
HEADER_LENGTH = 7


class FormatError(Exception):
    pass


def encode_varint(value: int) -> bytes:
    if value < 0:
        raise ValueError(f"可変長整数に負の値は使えない: {value}")
    if value < 1 << 6:
        return value.to_bytes(1, "big")
    if value < 1 << 14:
        return (value | 0x4000).to_bytes(2, "big")
    if value < 1 << 30:
        return (value | 0x80000000).to_bytes(4, "big")
    if value < 1 << 62:
        return (value | 0xC000000000000000).to_bytes(8, "big")
    raise ValueError(f"可変長整数で表せない値: {value}")


def decode_varint(data: bytes | bytearray, offset: int) -> tuple[int, int] | None:
    if offset >= len(data):
        return None
    length = 1 << (data[offset] >> 6)
    if offset + length > len(data):
        return None
    value = data[offset] & 0x3F
    for byte in data[offset + 1 : offset + length]:
        value = (value << 8) | byte
    return value, offset + length


def request_header(key_id: int, suite: hpke.Suite) -> bytes:
    return (
        key_id.to_bytes(1, "big")
        + suite.kem_id.to_bytes(2, "big")
        + suite.kdf_id.to_bytes(2, "big")
        + suite.aead_id.to_bytes(2, "big")
    )


def request_info(header: bytes) -> bytes:
    return REQUEST_INFO_LABEL + b"\x00" + header


def _frame(sealed: bytes, final: bool) -> bytes:
    return (b"\x00" if final else encode_varint(len(sealed))) + sealed


class RequestEncapsulator:
    def __init__(
        self,
        key_id: int,
        suite: hpke.Suite,
        public_key: bytes,
        ephemeral: hpke.PrivateKey | None = None,
    ) -> None:
        header = request_header(key_id, suite)
        self.suite = suite
        self.enc, self.context = suite.setup_sender(public_key, request_info(header), ephemeral)
        self.header = header + self.enc

    def seal_chunk(self, chunk: bytes) -> bytes:
        if not chunk:
            raise FormatError("最後以外の区切りを空にはできない")
        return _frame(self.context.seal(b"", chunk), final=False)

    def seal_final(self, chunk: bytes) -> bytes:
        return _frame(self.context.seal(FINAL_AAD, chunk), final=True)

    def response_decapsulator(self) -> "ResponseDecapsulator":
        return ResponseDecapsulator(self.suite, self.context, self.enc)


class _ChunkReader:
    def __init__(self) -> None:
        self.buffer = bytearray()
        self.in_final = False

    def feed(self, data: bytes) -> list[bytes]:
        self.buffer += data
        chunks: list[bytes] = []
        while not self.in_final:
            decoded = decode_varint(self.buffer, 0)
            if decoded is None:
                break
            length, offset = decoded
            if length == 0:
                del self.buffer[:offset]
                self.in_final = True
                break
            if offset + length > len(self.buffer):
                break
            chunks.append(bytes(self.buffer[offset : offset + length]))
            del self.buffer[: offset + length]
        return chunks

    def finish(self) -> bytes:
        if not self.in_final:
            raise FormatError("最後の区切りの印が無いまま入力が終わった")
        return bytes(self.buffer)


class RequestDecapsulator:
    def __init__(self, keys: dict[int, tuple[hpke.Suite, hpke.PrivateKey]]) -> None:
        self.keys = keys
        self._head = bytearray()
        self.context: hpke.Context | None = None
        self.enc = b""
        self.suite: hpke.Suite | None = None
        self._reader = _ChunkReader()

    def feed(self, data: bytes) -> list[bytes]:
        if self.context is None:
            self._head += data
            if len(self._head) < HEADER_LENGTH:
                return []
            key_id = self._head[0]
            if key_id not in self.keys:
                raise FormatError(f"未知の鍵の識別子: {key_id}")
            suite, private_key = self.keys[key_id]
            if bytes(self._head[:HEADER_LENGTH]) != request_header(key_id, suite):
                raise FormatError("HPKEの組み合わせが鍵の設定と一致しない")
            header_length = HEADER_LENGTH + suite.kem.n_enc
            if len(self._head) < header_length:
                return []
            self.suite = suite
            self.enc = bytes(self._head[HEADER_LENGTH:header_length])
            try:
                self.context = suite.setup_receiver(self.enc, private_key, request_info(bytes(self._head[:HEADER_LENGTH])))
            except hpke.HPKEError as e:
                raise FormatError(str(e)) from e
            data = bytes(self._head[header_length:])
            self._head.clear()
        plaintexts: list[bytes] = []
        for sealed in self._reader.feed(data):
            plaintext = self._open(b"", sealed)
            if not plaintext:
                raise FormatError("最後以外の区切りが空")
            plaintexts.append(plaintext)
        return plaintexts

    def finish(self) -> bytes:
        if self.context is None:
            raise FormatError("要求の見出しが足りない")
        return self._open(FINAL_AAD, self._reader.finish())

    def _open(self, aad: bytes, sealed: bytes) -> bytes:
        assert self.context is not None
        try:
            return self.context.open(aad, sealed)
        except hpke.HPKEError as e:
            raise FormatError(str(e)) from e

    def response_encapsulator(self, response_nonce: bytes | None = None) -> "ResponseEncapsulator":
        if self.context is None or self.suite is None:
            raise FormatError("要求を復号する前に応答は作れない")
        return ResponseEncapsulator(self.suite, self.context, self.enc, response_nonce)


@dataclasses.dataclass
class _ResponseKeys:
    key: bytes
    nonce: bytes


def _response_keys(suite: hpke.Suite, context: hpke.Context, enc: bytes, response_nonce: bytes) -> _ResponseKeys:
    entropy_len = max(suite.n_n, suite.n_k)
    secret = context.export(RESPONSE_EXPORT_LABEL, entropy_len)
    prk = hpke.extract(enc + response_nonce, secret)
    return _ResponseKeys(key=hpke.expand(prk, b"key", suite.n_k), nonce=hpke.expand(prk, b"nonce", suite.n_n))


class ResponseCounter:
    def __init__(self, suite: hpke.Suite, keys: _ResponseKeys) -> None:
        self.suite = suite
        self.keys = keys
        self.counter = 0

    def next_nonce(self) -> bytes:
        if self.counter >= 1 << (8 * self.suite.n_n):
            raise FormatError("応答の区切りの番号が上限に達した")
        counter = self.counter.to_bytes(self.suite.n_n, "big")
        self.counter += 1
        return bytes(a ^ b for a, b in zip(self.keys.nonce, counter, strict=True))


class ResponseEncapsulator:
    def __init__(self, suite: hpke.Suite, context: hpke.Context, enc: bytes, response_nonce: bytes | None = None) -> None:
        entropy_len = max(suite.n_n, suite.n_k)
        self.response_nonce = response_nonce if response_nonce is not None else os.urandom(entropy_len)
        if len(self.response_nonce) != entropy_len:
            raise FormatError("応答の乱数の長さが不正")
        self.keys = _response_keys(suite, context, enc, self.response_nonce)
        self._counter = ResponseCounter(suite, self.keys)

    @property
    def counter(self) -> int:
        return self._counter.counter

    @counter.setter
    def counter(self, value: int) -> None:
        self._counter.counter = value

    def start(self) -> bytes:
        return self.response_nonce

    def seal_chunk(self, chunk: bytes) -> bytes:
        if not chunk:
            raise FormatError("最後以外の区切りを空にはできない")
        return _frame(hpke.aead_seal(self.keys.key, self._counter.next_nonce(), b"", chunk), final=False)

    def seal_final(self, chunk: bytes) -> bytes:
        return _frame(hpke.aead_seal(self.keys.key, self._counter.next_nonce(), FINAL_AAD, chunk), final=True)


class ResponseDecapsulator:
    def __init__(self, suite: hpke.Suite, context: hpke.Context, enc: bytes) -> None:
        self.suite = suite
        self.context = context
        self.enc = enc
        self._nonce = bytearray()
        self._counter: ResponseCounter | None = None
        self._reader = _ChunkReader()

    def feed(self, data: bytes) -> list[bytes]:
        entropy_len = max(self.suite.n_n, self.suite.n_k)
        if self._counter is None:
            self._nonce += data
            if len(self._nonce) < entropy_len:
                return []
            keys = _response_keys(self.suite, self.context, self.enc, bytes(self._nonce[:entropy_len]))
            self._counter = ResponseCounter(self.suite, keys)
            data = bytes(self._nonce[entropy_len:])
        plaintexts: list[bytes] = []
        for sealed in self._reader.feed(data):
            plaintext = self._open(b"", sealed)
            if not plaintext:
                raise FormatError("最後以外の区切りが空")
            plaintexts.append(plaintext)
        return plaintexts

    def finish(self) -> bytes:
        if self._counter is None:
            raise FormatError("応答の乱数が足りない")
        return self._open(FINAL_AAD, self._reader.finish())

    def _open(self, aad: bytes, sealed: bytes) -> bytes:
        assert self._counter is not None
        try:
            return hpke.aead_open(self._counter.keys.key, self._counter.next_nonce(), aad, sealed)
        except hpke.HPKEError as e:
            raise FormatError(str(e)) from e
