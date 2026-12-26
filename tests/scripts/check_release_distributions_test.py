import base64
import email.message
import hashlib
import importlib.util
import io
import json
import pathlib
import sys
import tarfile
import urllib.error
import urllib.request
import zipfile

import pytest

_SOURCE = pathlib.Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("release_checker", _SOURCE / "scripts/check_release_distributions.py")
assert _SPEC is not None and _SPEC.loader is not None
release = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(release)

_ENTRY_POINTS = "[console_scripts]\npytilpack = pytilpack.cli.main:main\n"


@pytest.fixture(name="candidates")
def _candidates(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    wheel = tmp_path / "pytilpack2-1.2.3-py3-none-any.whl"
    sdist = tmp_path / "pytilpack2-1.2.3.tar.gz"
    metadata = b"Name: pytilpack2\nVersion: 1.2.3\n"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("pytilpack2-1.2.3.dist-info/METADATA", metadata)
        archive.writestr(
            "pytilpack2-1.2.3.dist-info/entry_points.txt", "[console_scripts]\npytilpack = pytilpack.cli.main:main\n"
        )
        archive.writestr("pytilpack/__init__.py", "")
    with tarfile.open(sdist, "w:gz") as archive:
        info = tarfile.TarInfo("pytilpack2-1.2.3/PKG-INFO")
        info.size = len(metadata)
        archive.addfile(info, io.BytesIO(metadata))
        archive.addfile(tarfile.TarInfo("pytilpack2-1.2.3/pytilpack/__init__.py"))
    return wheel, sdist


def test_distributions(candidates: tuple[pathlib.Path, pathlib.Path]) -> None:
    assert release.check_distributions(candidates[0].parent, "1.2.3") == candidates


def test_rejects_missing_sdist(candidates: tuple[pathlib.Path, pathlib.Path]) -> None:
    candidates[1].unlink()
    with pytest.raises(ValueError, match="候補のwheelとsdist"):
        release.check_distributions(candidates[0].parent, "1.2.3")


def test_rejects_old_distribution_metadata(candidates: tuple[pathlib.Path, pathlib.Path]) -> None:
    wheel, _ = candidates
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("pytilpack2-1.2.3.dist-info/METADATA", "Name: pytilpack\nVersion: 1.2.3\n")
        archive.writestr(
            "pytilpack2-1.2.3.dist-info/entry_points.txt", "[console_scripts]\npytilpack = pytilpack.cli.main:main\n"
        )
        archive.writestr("pytilpack/__init__.py", "")
    with pytest.raises(ValueError, match="NameまたはVersion"):
        release.check_distributions(wheel.parent, "1.2.3")


def _provenance(filename: str, digest: str, workflow: str = "release.yaml") -> dict:
    statement = {
        "predicateType": "https://docs.pypi.org/attestations/publish/v1",
        "subject": [{"name": filename, "digest": {"sha256": digest}}],
    }
    return {
        "attestation_bundles": [
            {
                "publisher": {
                    "kind": "GitHub",
                    "repository": "ak110/pytilpack",
                    "workflow": workflow,
                    "environment": "pypi",
                },
                "attestations": [{"envelope": {"statement": base64.b64encode(json.dumps(statement).encode()).decode()}}],
            }
        ]
    }


@pytest.mark.parametrize(
    ("published_count", "proof", "complete", "message", "attempts"),
    [
        (0, "valid", False, None, 1),
        (1, "valid", False, None, 1),
        (0, "valid", True, "候補の全ファイル", 7),
        (1, "valid", True, "候補の全ファイル", 7),
        (2, "missing", True, "未確認", 7),
        (2, "valid", True, None, 1),
        (1, "wrong-file", False, "公開候補と一致しません", 1),
        (1, "wrong-file", True, "公開候補と一致しません", 1),
        (1, "unexpected-file", True, "公開候補と一致しません", 1),
        (1, "missing", False, "期待する公開証明がありません", 1),
        (1, "wrong-workflow", False, "期待する公開証明がありません", 1),
        (1, "wrong-workflow", True, "期待する公開証明がありません", 1),
        (1, "wrong-digest", True, "期待する公開証明がありません", 1),
    ],
)
def test_pypi_publication(
    candidates: tuple[pathlib.Path, pathlib.Path],
    monkeypatch: pytest.MonkeyPatch,
    published_count: int,
    proof: str,
    complete: bool,
    message: str | None,
    attempts: int,
) -> None:
    urls = []
    index: dict[str, dict[str, object]] = {}
    for path in candidates[:published_count]:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        urls.append(
            {
                "filename": "unexpected.whl" if proof == "unexpected-file" else path.name,
                "digests": {"sha256": "0" * 64 if proof == "wrong-file" else digest},
            },
        )
        if proof != "missing":
            index[f"integrity/pytilpack2/1.2.3/{path.name}/provenance"] = _provenance(
                path.name,
                "0" * 64 if proof == "wrong-digest" else digest,
                "other.yaml" if proof == "wrong-workflow" else "release.yaml",
            )
    if complete:
        index["pypi/pytilpack2/json"] = {"info": {"version": "1.2.3"}, "urls": urls}
    elif urls:
        index["pypi/pytilpack2/1.2.3/json"] = {"urls": urls}
    requests = []
    sleeps: list[float] = []

    def get_json(path: str) -> dict | None:
        requests.append(path)
        return index.get(path)

    monkeypatch.setattr(release, "_pypi_json", get_json)
    monkeypatch.setattr("time.sleep", sleeps.append)

    if message is None:
        release.check_pypi(candidates, "1.2.3", complete=complete)
    else:
        with pytest.raises(ValueError, match=message):
            release.check_pypi(candidates, "1.2.3", complete=complete)
    assert requests.count("pypi/pytilpack2/json" if complete else "pypi/pytilpack2/1.2.3/json") == attempts
    assert sleeps == [10] * (attempts - 1)


@pytest.mark.parametrize(
    ("status", "result"), [(200, 1), (404, 0), (429, 1)], ids=["invalid-json-value", "eventually-visible", "rate-limited"]
)
def test_pypi_after_waits_only_for_missing_data(
    candidates: tuple[pathlib.Path, pathlib.Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status: int,
    result: int,
) -> None:
    wheel, sdist = candidates
    digests = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in candidates}
    urls = [{"filename": name, "digests": {"sha256": digest}} for name, digest in digests.items()]
    index_url = "https://pypi.org/pypi/pytilpack2/json"
    version_url = "https://pypi.org/pypi/pytilpack2/1.2.3/json"
    info = {"version": "1.2.3"}
    wheel_url = f"https://pypi.org/integrity/pytilpack2/1.2.3/{wheel.name}/provenance"
    sdist_url = f"https://pypi.org/integrity/pytilpack2/1.2.3/{sdist.name}/provenance"
    wheel_proof = _provenance(wheel.name, digests[wheel.name])
    sdist_proof = _provenance(sdist.name, digests[sdist.name])
    if status == 404:
        responses = [
            (index_url, {"info": {"version": "1.2.2"}, "urls": urls}),
            (version_url, 404),
            (index_url, 404),
            (version_url, {"urls": []}),
            (index_url, {"info": info, "urls": urls[:1]}),
            (wheel_url, wheel_proof),
            (index_url, {"info": info, "urls": urls}),
            (wheel_url, 404),
            (sdist_url, sdist_proof),
            (index_url, {"info": info, "urls": urls}),
            (wheel_url, wheel_proof),
            (sdist_url, sdist_proof),
        ]
        expected_sleeps = [10] * 4
    else:
        responses = [
            (index_url, {"info": info, "urls": urls}),
            (wheel_url, 404),
            (sdist_url, None if status == 200 else status),
        ]
        expected_sleeps = []
    responses_iter = iter(responses)
    sleeps: list[float] = []

    def urlopen(request: urllib.request.Request, *, timeout: int) -> io.BytesIO:
        url, response = next(responses_iter)
        assert request.full_url == url
        assert timeout == 15
        if isinstance(response, int):
            raise urllib.error.HTTPError(url, response, "PyPI response", email.message.Message(), io.BytesIO())
        return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr("time.sleep", sleeps.append)
    monkeypatch.setattr(sys, "argv", ["check_release_distributions.py", str(wheel.parent), "1.2.3", "--pypi", "after"])

    assert release.main() == result
    assert next(responses_iter, None) is None
    assert sleeps == expected_sleeps
    output, diagnostic = capsys.readouterr()
    if result == 0:
        assert not diagnostic
        assert f"照会3/7: 配布物: {sdist.name}" in output
        assert f"照会4/7: 公開証明: {wheel.name}" in output
    else:
        assert "公開候補の検査に失敗しました" in diagnostic
        assert f"照会1/7: 公開証明: {wheel.name}" in output
        assert "照会1/7" in diagnostic
        assert sdist.name in diagnostic
