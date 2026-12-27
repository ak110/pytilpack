import datetime as dt
import hashlib
import json
import os
import pathlib
import stat
import sys
import types
import typing

import azure.core.credentials
import cryptography
import cryptography.hazmat.primitives.asymmetric.ed25519
import cryptography.hazmat.primitives.serialization
import cryptography.x509
import cryptography.x509.oid
import pytest

import pytilpack.msal


def test_load_pem_certificate(tmp_path: pathlib.Path) -> None:
    cert_path = tmp_path / "test.pem"

    private_key = cryptography.hazmat.primitives.asymmetric.ed25519.Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
    subject = issuer = cryptography.x509.Name(
        [cryptography.x509.NameAttribute(cryptography.x509.oid.NameOID.COMMON_NAME, "localhost")]
    )
    cert = (
        cryptography.x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(1)
        .not_valid_before(dt.datetime(2024, 1, 1, tzinfo=dt.UTC))
        .not_valid_after(dt.datetime(2030, 1, 1, tzinfo=dt.UTC))
        .sign(private_key, None)
    )
    cert_pem = cert.public_bytes(cryptography.hazmat.primitives.serialization.Encoding.PEM)
    key_pem = private_key.private_bytes(
        encoding=cryptography.hazmat.primitives.serialization.Encoding.PEM,
        format=cryptography.hazmat.primitives.serialization.PrivateFormat.PKCS8,
        encryption_algorithm=cryptography.hazmat.primitives.serialization.NoEncryption(),
    )
    cert_path.write_bytes(cert_pem + key_pem)

    result = pytilpack.msal.load_pem_certificate(cert_path)
    der = cert.public_bytes(cryptography.hazmat.primitives.serialization.Encoding.DER)
    assert result == {"private_key": cert_pem + key_pem, "thumbprint": hashlib.sha1(der, usedforsecurity=False).hexdigest()}


class _FixedDatetime(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(100_000, tz)


@pytest.mark.parametrize("access_token,expires_in", [("test_token", 3600), ("another_token", 7200)])
def test_simple_token_credential(access_token: str, expires_in: int, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = types.SimpleNamespace(datetime=_FixedDatetime, UTC=dt.UTC, timedelta=dt.timedelta)
    monkeypatch.setattr(pytilpack.msal, "dt", clock)
    cred = pytilpack.msal.SimpleTokenCredential(access_token, expires_in)
    assert isinstance(cred, azure.core.credentials.TokenCredential)

    token = cred.get_token("scope")
    assert token.token == access_token
    assert isinstance(token.expires_on, int)
    assert token.expires_on == 100_000 + expires_in


def test_file_token_cache(tmp_path: pathlib.Path) -> None:
    cache_path = tmp_path / "token_cache.json"
    cache = pytilpack.msal.FileTokenCache(cache_path)
    assert not cache_path.exists()
    cache.save()
    assert not cache_path.exists()

    test_data = {"AppMetadata": {"appmetadata--": {"client_id": None, "environment": None}}}
    cache.get().add(test_data)
    assert cache.get().has_state_changed
    cache.save()
    assert json.loads(cache_path.read_text(encoding="utf-8")) == test_data
    assert not cache.get().has_state_changed

    new_cache = pytilpack.msal.FileTokenCache(cache_path)
    assert not new_cache.get().has_state_changed
    assert json.loads(new_cache.get().serialize()) == test_data


@pytest.mark.skipif(sys.platform == "win32", reason="Windowsはファイルのモードで読み取りを制限しない")
def test_file_token_cache_permission(tmp_path: pathlib.Path) -> None:
    new_path = tmp_path / "new_cache.json"
    new_cache = pytilpack.msal.FileTokenCache(new_path)
    new_cache.get().add({"AppMetadata": {"appmetadata--": {"client_id": None, "environment": None}}})
    new_cache.save()
    assert stat.S_IMODE(new_path.stat().st_mode) == 0o600

    existing_path = tmp_path / "token_cache.json"
    existing_path.write_text("{}", encoding="utf-8")
    existing_path.chmod(0o640)
    cache = pytilpack.msal.FileTokenCache(existing_path)
    cache.get().add({"AppMetadata": {"appmetadata--": {"client_id": None, "environment": None}}})
    cache.save()
    assert stat.S_IMODE(existing_path.stat().st_mode) == 0o640
    assert sorted(p.name for p in tmp_path.iterdir()) == ["new_cache.json", "token_cache.json"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windowsは非特権でシンボリックリンクを作れない環境がある")
def test_file_token_cache_symlink(tmp_path: pathlib.Path) -> None:
    target_dir = tmp_path / "real"
    target_dir.mkdir()
    target_path = target_dir / "token_cache.json"
    target_path.write_text("{}", encoding="utf-8")
    target_path.chmod(0o640)
    link_path = tmp_path / "link.json"
    link_path.symlink_to(target_path)

    data = {"AppMetadata": {"appmetadata--": {"client_id": None, "environment": None}}}
    cache = pytilpack.msal.FileTokenCache(link_path)
    cache.get().add(data)
    cache.save()

    assert link_path.is_symlink()
    assert link_path.resolve() == target_path.resolve()
    assert json.loads(target_path.read_text(encoding="utf-8")) == data
    assert stat.S_IMODE(target_path.stat().st_mode) == 0o640
    assert [p.name for p in target_dir.iterdir()] == ["token_cache.json"]

    dangling_target = target_dir / "new_real.json"
    dangling_link = tmp_path / "dangling.json"
    dangling_link.symlink_to(dangling_target)
    dangling_cache = pytilpack.msal.FileTokenCache(dangling_link)
    dangling_cache.get().add(data)
    dangling_cache.save()

    assert dangling_link.is_symlink()
    assert json.loads(dangling_target.read_text(encoding="utf-8")) == data
    assert stat.S_IMODE(dangling_target.stat().st_mode) == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="WindowsはPOSIXグループ権限を持たない")
def test_file_token_cache_preserves_gid_and_restricts_on_chown_error(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = {"AppMetadata": {"appmetadata--": {"client_id": None, "environment": None}}}
    other_gids = [gid for gid in os.getgroups() if gid != os.getegid()]
    if other_gids:
        shared_gid = other_gids[0]
        for via_link in (False, True):
            target = tmp_path / f"shared_{via_link}.json"
            target.write_text("{}", encoding="utf-8")
            os.chown(target, -1, shared_gid)
            target.chmod(0o660)
            path = tmp_path / f"shared_link_{via_link}.json" if via_link else target
            if via_link:
                path.symlink_to(target)
            cache = pytilpack.msal.FileTokenCache(path)
            cache.get().add(data)
            cache.save()
            st = target.stat()
            assert st.st_gid == shared_gid
            assert stat.S_IMODE(st.st_mode) == 0o660

    restricted = tmp_path / "restricted.json"
    restricted.write_text("{}", encoding="utf-8")
    restricted.chmod(0o660)
    restricted_resolved = str(restricted.resolve())
    real_stat = pathlib.Path.stat

    def fake_stat(self: pathlib.Path, *args: typing.Any, **kwargs: typing.Any) -> os.stat_result:
        st = real_stat(self, *args, **kwargs)
        if os.fspath(self) == restricted_resolved:
            values = list(st)
            values[stat.ST_GID] = st.st_gid + 1
            return os.stat_result(values)
        return st

    def deny_fchown(*_args: typing.Any, **_kwargs: typing.Any) -> None:
        raise PermissionError("not permitted")

    monkeypatch.setattr(pathlib.Path, "stat", fake_stat)
    monkeypatch.setattr(os, "fchown", deny_fchown)
    cache = pytilpack.msal.FileTokenCache(restricted)
    cache.get().add(data)
    cache.save()
    assert stat.S_IMODE(real_stat(restricted).st_mode) == 0o600


def test_retry_file_token_cache_save(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "missing" / "cache"
    cache = pytilpack.msal.FileTokenCache(path)
    data = {"AppMetadata": {"appmetadata--": {"client_id": None, "environment": None}}}
    cache.get().add(data)
    with pytest.raises(FileNotFoundError):
        cache.save()
    path.mkdir(parents=True)
    with pytest.raises(OSError):
        cache.save()
    path.rmdir()
    assert not list(path.parent.iterdir())
    cache.save()
    assert json.loads(pytilpack.msal.FileTokenCache(path).get().serialize()) == data
