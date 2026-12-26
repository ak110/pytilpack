import base64
import hashlib
import hmac

import pytest

import pytilpack.crypto


def test_hmac_sign_verify() -> None:
    digest = bytes.fromhex("b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7")
    expected_signature = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    assert pytilpack.crypto.hmac_sign(b"Hi There", b"\x0b" * 20) == expected_signature
    assert pytilpack.crypto.hmac_verify(b"Hi There", expected_signature, b"\x0b" * 20)

    key = "test-secret-key"

    sig = pytilpack.crypto.hmac_sign("hello", key)
    assert pytilpack.crypto.hmac_verify("hello", sig, key)

    sig_bytes = pytilpack.crypto.hmac_sign(b"hello bytes", key)
    assert pytilpack.crypto.hmac_verify(b"hello bytes", sig_bytes, key)

    assert not pytilpack.crypto.hmac_verify("tampered", sig, key)

    assert not pytilpack.crypto.hmac_verify("hello", sig, "wrong-key")
    assert not pytilpack.crypto.hmac_verify("d", "é", "k")


def test_timestamp_signer() -> None:
    signer = pytilpack.crypto.TimestampSigner("my-key")

    token_str = signer.sign("hello world")
    assert signer.unsign(token_str) == "hello world"

    token_bytes = signer.sign(b"\x00\x01\x02\xff")
    assert signer.unsign(token_bytes) == b"\x00\x01\x02\xff"

    data = {"key": "value", "number": 42, "日本語": "テスト"}
    token_dict = signer.sign(data)
    assert signer.unsign(token_dict) == data

    signer_a = pytilpack.crypto.TimestampSigner("same-key", purpose="a")
    signer_b = pytilpack.crypto.TimestampSigner("same-key", purpose="b")

    token = signer_a.sign("data")
    assert signer_a.unsign(token) == "data"
    with pytest.raises(ValueError):
        signer_b.unsign(token)

    current_time = 1000.0
    signer_timed = pytilpack.crypto.TimestampSigner("key", get_time=lambda: current_time)
    token = signer_timed.sign("data")

    current_time = 1005.0
    assert signer_timed.unsign(token, max_age=10.0) == "data"

    current_time = 1060.0
    with pytest.raises(ValueError, match="期限切れ"):
        signer_timed.unsign(token, max_age=10.0)

    token = signer.sign("secret data")
    raw = base64.urlsafe_b64decode(token + "==")
    tampered_raw = raw[:10] + bytes([raw[10] ^ 0xFF]) + raw[11:]
    tampered = base64.urlsafe_b64encode(tampered_raw).rstrip(b"=").decode()
    with pytest.raises(ValueError, match="署名が一致しません"):
        signer.unsign(tampered)


def test_timestamp_signer_error_messages() -> None:
    current_time = 1000.0
    signer = pytilpack.crypto.TimestampSigner("key", get_time=lambda: current_time)
    token = signer.sign("data")

    with pytest.raises(ValueError, match="sign\\(\\)が返したトークン全体を渡す"):
        signer.unsign(token[:8])
    with pytest.raises(ValueError, match="同じkey・purposeのTimestampSignerで検証するか、トークンを再発行する"):
        pytilpack.crypto.TimestampSigner("other").unsign(token)

    raw = base64.urlsafe_b64decode(token + "==")
    message = bytes([0x02]) + raw[1 : -pytilpack.crypto._HMAC_SIZE]  # pylint: disable=protected-access
    sig = hmac.new(signer.derived_key, message, hashlib.sha256).digest()
    other_version = base64.urlsafe_b64encode(message + sig).rstrip(b"=").decode()
    with pytest.raises(ValueError, match="現在のsign\\(\\)でトークンを再発行する"):
        signer.unsign(other_version)

    current_time = 1060.0
    with pytest.raises(ValueError, match="上限: 10.0秒\\)。トークンを再発行するか、max_ageを見直す"):
        signer.unsign(token, max_age=10.0)
