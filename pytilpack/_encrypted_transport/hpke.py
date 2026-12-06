__lazy_modules__ = [
    "cryptography.exceptions",
    "cryptography.hazmat.primitives.asymmetric",
    "cryptography.hazmat.primitives.ciphers.aead",
    "cryptography.hazmat.primitives.serialization",
    "dataclasses",
    "hashlib",
    "hmac",
]

import dataclasses
import hashlib
import hmac

import cryptography.exceptions
from cryptography.hazmat.primitives.asymmetric import ec, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

KEM_P256_SHA256 = 0x0010
KEM_X25519_SHA256 = 0x0020
KDF_HKDF_SHA256 = 0x0001
AEAD_AES_128_GCM = 0x0001

_HASH_LEN = 32
_P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


class HPKEError(Exception):
    pass


def i2osp(value: int, length: int) -> bytes:
    return value.to_bytes(length, "big")


def extract(salt: bytes, ikm: bytes) -> bytes:
    return hmac.new(salt or b"\x00" * _HASH_LEN, ikm, hashlib.sha256).digest()


def expand(prk: bytes, info: bytes, length: int) -> bytes:
    if length > 255 * _HASH_LEN:
        raise HPKEError(f"HKDFのExpandで導出できる長さを超えた: {length}")
    output = b""
    block = b""
    counter = 1
    while len(output) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        output += block
        counter += 1
    return output[:length]


def _labeled_extract(suite_id: bytes, salt: bytes, label: bytes, ikm: bytes) -> bytes:
    return extract(salt, b"HPKE-v1" + suite_id + label + ikm)


def _labeled_expand(suite_id: bytes, prk: bytes, label: bytes, info: bytes, length: int) -> bytes:
    return expand(prk, i2osp(length, 2) + b"HPKE-v1" + suite_id + label + info, length)


PrivateKey = ec.EllipticCurvePrivateKey | x25519.X25519PrivateKey


@dataclasses.dataclass(frozen=True)
class _Kem:
    kem_id: int
    n_enc: int

    @property
    def suite_id(self) -> bytes:
        return b"KEM" + i2osp(self.kem_id, 2)

    def generate(self) -> PrivateKey:
        if self.kem_id == KEM_P256_SHA256:
            return ec.generate_private_key(ec.SECP256R1())
        return x25519.X25519PrivateKey.generate()

    def derive_key_pair(self, ikm: bytes) -> PrivateKey:
        dkp_prk = _labeled_extract(self.suite_id, b"", b"dkp_prk", ikm)
        if self.kem_id == KEM_X25519_SHA256:
            return x25519.X25519PrivateKey.from_private_bytes(_labeled_expand(self.suite_id, dkp_prk, b"sk", b"", 32))
        for counter in range(256):
            candidate = _labeled_expand(self.suite_id, dkp_prk, b"candidate", i2osp(counter, 1), 32)
            value = int.from_bytes(candidate, "big")
            if 0 < value < _P256_ORDER:
                return ec.derive_private_key(value, ec.SECP256R1())
        raise HPKEError("DeriveKeyPairで有効な秘密鍵を導出できなかった")

    def serialize_public(self, private_key: PrivateKey) -> bytes:
        public_key = private_key.public_key()
        if isinstance(public_key, ec.EllipticCurvePublicKey):
            return public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        return public_key.public_bytes(Encoding.Raw, PublicFormat.Raw)

    def _dh(self, private_key: PrivateKey, public_bytes: bytes) -> bytes:
        try:
            if isinstance(private_key, ec.EllipticCurvePrivateKey):
                peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public_bytes)
                return private_key.exchange(ec.ECDH(), peer)
            return private_key.exchange(x25519.X25519PublicKey.from_public_bytes(public_bytes))
        except ValueError as e:
            raise HPKEError("鍵共有の公開鍵が不正") from e

    def _extract_and_expand(self, dh: bytes, kem_context: bytes) -> bytes:
        eae_prk = _labeled_extract(self.suite_id, b"", b"eae_prk", dh)
        return _labeled_expand(self.suite_id, eae_prk, b"shared_secret", kem_context, _HASH_LEN)

    def encap(self, public_bytes: bytes, ephemeral: PrivateKey | None = None) -> tuple[bytes, bytes]:
        ephemeral = ephemeral if ephemeral is not None else self.generate()
        enc = self.serialize_public(ephemeral)
        dh = self._dh(ephemeral, public_bytes)
        return self._extract_and_expand(dh, enc + public_bytes), enc

    def decap(self, enc: bytes, private_key: PrivateKey) -> bytes:
        if len(enc) != self.n_enc:
            raise HPKEError("カプセル化した鍵の長さが不正")
        dh = self._dh(private_key, enc)
        return self._extract_and_expand(dh, enc + self.serialize_public(private_key))


_KEMS = {
    KEM_P256_SHA256: _Kem(KEM_P256_SHA256, 65),
    KEM_X25519_SHA256: _Kem(KEM_X25519_SHA256, 32),
}


@dataclasses.dataclass(frozen=True)
class Suite:
    kem_id: int
    kdf_id: int = KDF_HKDF_SHA256
    aead_id: int = AEAD_AES_128_GCM

    def __post_init__(self) -> None:
        if self.kem_id not in _KEMS or self.kdf_id != KDF_HKDF_SHA256 or self.aead_id != AEAD_AES_128_GCM:
            raise HPKEError(
                f"対応しないHPKEの組み合わせ: kem={self.kem_id:#06x} kdf={self.kdf_id:#06x} aead={self.aead_id:#06x}"
            )

    @property
    def kem(self) -> _Kem:
        return _KEMS[self.kem_id]

    @property
    def suite_id(self) -> bytes:
        return b"HPKE" + i2osp(self.kem_id, 2) + i2osp(self.kdf_id, 2) + i2osp(self.aead_id, 2)

    @property
    def n_k(self) -> int:
        return 16

    @property
    def n_n(self) -> int:
        return 12

    def setup_sender(self, public_bytes: bytes, info: bytes, ephemeral: PrivateKey | None = None) -> tuple[bytes, "Context"]:
        shared_secret, enc = self.kem.encap(public_bytes, ephemeral)
        return enc, self._key_schedule(shared_secret, info)

    def setup_receiver(self, enc: bytes, private_key: PrivateKey, info: bytes) -> "Context":
        return self._key_schedule(self.kem.decap(enc, private_key), info)

    def _key_schedule(self, shared_secret: bytes, info: bytes) -> "Context":
        psk_id_hash = _labeled_extract(self.suite_id, b"", b"psk_id_hash", b"")
        info_hash = _labeled_extract(self.suite_id, b"", b"info_hash", info)
        context = b"\x00" + psk_id_hash + info_hash
        secret = _labeled_extract(self.suite_id, shared_secret, b"secret", b"")
        return Context(
            suite=self,
            key=_labeled_expand(self.suite_id, secret, b"key", context, self.n_k),
            base_nonce=_labeled_expand(self.suite_id, secret, b"base_nonce", context, self.n_n),
            exporter_secret=_labeled_expand(self.suite_id, secret, b"exp", context, _HASH_LEN),
        )


P256_SHA256_AES128GCM = Suite(KEM_P256_SHA256)
X25519_SHA256_AES128GCM = Suite(KEM_X25519_SHA256)


@dataclasses.dataclass
class Context:
    suite: Suite
    key: bytes
    base_nonce: bytes
    exporter_secret: bytes
    seq: int = 0

    def _next_nonce(self) -> bytes:
        if self.seq >= (1 << (8 * self.suite.n_n)) - 1:
            raise HPKEError("HPKEのシーケンス番号が上限に達した")
        return bytes(a ^ b for a, b in zip(self.base_nonce, i2osp(self.seq, self.suite.n_n), strict=True))

    def seal(self, aad: bytes, plaintext: bytes) -> bytes:
        ciphertext = AESGCM(self.key).encrypt(self._next_nonce(), plaintext, aad)
        self.seq += 1
        return ciphertext

    def open(self, aad: bytes, ciphertext: bytes) -> bytes:
        try:
            plaintext = AESGCM(self.key).decrypt(self._next_nonce(), ciphertext, aad)
        except cryptography.exceptions.InvalidTag as e:
            raise HPKEError("HPKEの復号に失敗した") from e
        self.seq += 1
        return plaintext

    def export(self, exporter_context: bytes, length: int) -> bytes:
        return _labeled_expand(self.suite.suite_id, self.exporter_secret, b"sec", exporter_context, length)


def aead_seal(key: bytes, nonce: bytes, aad: bytes, plaintext: bytes) -> bytes:
    return AESGCM(key).encrypt(nonce, plaintext, aad)


def aead_open(key: bytes, nonce: bytes, aad: bytes, ciphertext: bytes) -> bytes:
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad)
    except cryptography.exceptions.InvalidTag as e:
        raise HPKEError("AEADの復号に失敗した") from e


def derive_key_pair(suite: Suite, ikm: bytes) -> PrivateKey:
    return suite.kem.derive_key_pair(ikm)


def serialize_public(suite: Suite, private_key: PrivateKey) -> bytes:
    return suite.kem.serialize_public(private_key)


def load_private(suite: Suite, private_bytes: bytes) -> PrivateKey:
    if suite.kem_id == KEM_X25519_SHA256:
        return x25519.X25519PrivateKey.from_private_bytes(private_bytes)
    return ec.derive_private_key(int.from_bytes(private_bytes, "big"), ec.SECP256R1())
