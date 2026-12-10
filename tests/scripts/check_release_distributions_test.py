import base64
import hashlib
import importlib.util
import io
import json
import pathlib
import tarfile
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


@pytest.mark.parametrize(
    ("published_count", "proof", "complete", "message"),
    [
        (0, "valid", False, None),
        (1, "valid", False, None),
        (1, "valid", True, "候補の全ファイル"),
        (2, "valid", True, None),
        (1, "wrong-file", False, "公開候補と一致しません"),
        (1, "missing", False, "期待する公開証明がありません"),
        (1, "wrong-workflow", False, "期待する公開証明がありません"),
        (1, "wrong-digest", True, "期待する公開証明がありません"),
    ],
)
def test_pypi_publication(
    candidates: tuple[pathlib.Path, pathlib.Path],
    monkeypatch: pytest.MonkeyPatch,
    published_count: int,
    proof: str,
    complete: bool,
    message: str | None,
) -> None:
    urls = []
    index: dict[str, dict[str, object]] = {}
    for path in candidates[:published_count]:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        urls.append({"filename": path.name, "digests": {"sha256": "0" * 64 if proof == "wrong-file" else digest}})
        statement = {
            "predicateType": "https://docs.pypi.org/attestations/publish/v1",
            "subject": [{"name": path.name, "digest": {"sha256": "0" * 64 if proof == "wrong-digest" else digest}}],
        }
        bundle = {
            "publisher": {
                "kind": "GitHub",
                "repository": "ak110/pytilpack",
                "workflow": "other.yaml" if proof == "wrong-workflow" else "release.yaml",
                "environment": "pypi",
            },
            "attestations": [{"envelope": {"statement": base64.b64encode(json.dumps(statement).encode()).decode()}}],
        }
        if proof != "missing":
            index[f"integrity/pytilpack2/1.2.3/{path.name}/provenance"] = {"attestation_bundles": [bundle]}
    if urls:
        index["pypi/pytilpack2/1.2.3/json"] = {"urls": urls}
    monkeypatch.setattr(release, "_pypi_json", index.get)

    if message is None:
        release.check_pypi(candidates, "1.2.3", complete=complete)
    else:
        with pytest.raises(ValueError, match=message):
            release.check_pypi(candidates, "1.2.3", complete=complete)
