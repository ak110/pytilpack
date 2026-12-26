import argparse
import base64
import configparser
import email.parser
import hashlib
import json
import pathlib
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile

_PROJECT = "pytilpack2"
_PYPI_AFTER_ATTEMPTS = 7
_PYPI_AFTER_INTERVAL_SECONDS = 10
_PUBLISHER = {
    "kind": "GitHub",
    "repository": "ak110/pytilpack",
    "workflow": "release.yaml",
    "environment": "pypi",
}


def check_distributions(directory: pathlib.Path, version: str) -> tuple[pathlib.Path, pathlib.Path]:
    stem = f"{_PROJECT}-{version}"
    wheel = directory / f"{stem}-py3-none-any.whl"
    sdist = directory / f"{stem}.tar.gz"
    files = set(directory.glob("*.whl")) | set(directory.glob("*.tar.gz"))
    if files != {wheel, sdist}:
        raise ValueError(
            f"候補のwheelとsdistが一致しません。期待: {wheel.name}, {sdist.name}。実際: {sorted(p.name for p in files)}"
        )

    with zipfile.ZipFile(wheel) as archive:
        metadata = archive.read(f"{stem}.dist-info/METADATA")
        entry_points = configparser.ConfigParser()
        entry_points.read_string(archive.read(f"{stem}.dist-info/entry_points.txt").decode())
        if entry_points.get("console_scripts", "pytilpack", fallback="") != "pytilpack.cli.main:main":
            raise ValueError(f"{wheel.name} に従来のCLIエントリーポイントがありません。")
        with archive.open("pytilpack/__init__.py"):
            pass
    _check_metadata(wheel, metadata, version)

    with tarfile.open(sdist, mode="r:gz") as archive:
        source = archive.extractfile(f"{stem}/PKG-INFO")
        if source is None:
            raise ValueError(f"{sdist.name} に配布メタデータがありません。")
        with source:
            _check_metadata(sdist, source.read(), version)
        if not archive.getmember(f"{stem}/pytilpack/__init__.py").isfile():
            raise ValueError(f"{sdist.name} にpytilpackパッケージがありません。")
    return wheel, sdist


def _check_metadata(path: pathlib.Path, data: bytes, version: str) -> None:
    metadata = email.parser.BytesParser().parsebytes(data, headersonly=True)
    if metadata.get("Name") != _PROJECT or metadata.get("Version") != version:
        raise ValueError(f"{path.name} のNameまたはVersionが、公開する配布名・タグと一致しません。")


def _pypi_json(path: str) -> dict | None:
    try:
        request = urllib.request.Request(f"https://pypi.org/{path}", headers={"Cache-Control": "no-cache"})
        with urllib.request.urlopen(request, timeout=15) as response:
            data = json.load(response)
            if not isinstance(data, dict):
                raise ValueError(f"PyPIの {path} がJSONオブジェクトを返しませんでした。")
            return data
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code != 404:
            raise ValueError(f"PyPIの {path}: {exc}") from exc
        return None
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"PyPIの {path}: {exc}") from exc


def _has_publish_attestation(provenance: dict, filename: str, digest: str) -> bool:
    for bundle in provenance["attestation_bundles"]:
        if any(bundle["publisher"].get(key) != value for key, value in _PUBLISHER.items()):
            continue
        for attestation in bundle["attestations"]:
            statement = json.loads(base64.b64decode(attestation["envelope"]["statement"], validate=True))
            if statement["predicateType"] == "https://docs.pypi.org/attestations/publish/v1" and any(
                subject["name"] == filename and subject["digest"].get("sha256") == digest for subject in statement["subject"]
            ):
                return True
    return False


def check_pypi(files: tuple[pathlib.Path, pathlib.Path], version: str, *, complete: bool) -> None:
    expected = {}
    for path in files:
        with path.open("rb") as stream:
            expected[path.name] = hashlib.file_digest(stream, "sha256").hexdigest()

    attempts = _PYPI_AFTER_ATTEMPTS if complete else 1
    unconfirmed = set(expected)
    for attempt in range(attempts):
        if attempt:
            time.sleep(_PYPI_AFTER_INTERVAL_SECONDS)
        label = f"PyPI照会{attempt + 1}/{attempts}"
        try:
            unconfirmed = _check_pypi_snapshot(expected, version, complete=complete, label=label)
        except (ValueError, KeyError) as exc:
            raise ValueError(f"{label}: {exc}") from exc
        if not unconfirmed:
            return
    raise ValueError(
        f"PyPIに候補の全ファイルと公開証明がそろっていません（照会{attempts}回）。"
        f"未確認: {sorted(unconfirmed)}。PyPI上の配布物と公開証明を確認してください。"
    )


def _check_pypi_snapshot(expected: dict[str, str], version: str, *, complete: bool, label: str) -> set[str]:
    release = _pypi_json(f"pypi/{_PROJECT}/json") if complete else None
    if release is None or release["info"]["version"] != version:
        release = _pypi_json(f"pypi/{_PROJECT}/{version}/json")
    published = set()
    for file in release["urls"] if release is not None else ():
        filename, digest = file["filename"], file["digests"]["sha256"]
        if filename not in expected or expected[filename] != digest:
            raise ValueError(f"PyPIの{filename}が公開候補と一致しません。同じバージョンに異なる配布物は追加しません。")
        published.add(filename)

    unconfirmed = expected.keys() - published if complete else set()
    for filename in sorted(unconfirmed):
        print(f"{label}: 配布物: {filename} の反映待ち", flush=True)
    for filename in sorted(published):
        digest = expected[filename]
        provenance = _pypi_json(f"integrity/{_PROJECT}/{version}/{filename}/provenance")
        if provenance is None and complete:
            print(f"{label}: 公開証明: {filename} の反映待ち", flush=True)
            unconfirmed.add(filename)
            continue
        if provenance is None or not _has_publish_attestation(provenance, filename, digest):
            raise ValueError(f"PyPIの{filename}に期待する公開証明がありません。公開状態を確認してください。")
    return unconfirmed


def main() -> int:
    parser = argparse.ArgumentParser(description="候補の内容とPyPI公開状態を確認する")
    parser.add_argument("directory", type=pathlib.Path)
    parser.add_argument("version")
    parser.add_argument("--pypi", choices=("before", "after"))
    args = parser.parse_args()

    try:
        files = check_distributions(args.directory, args.version)
        if args.pypi:
            check_pypi(files, args.version, complete=args.pypi == "after")
    except (OSError, ValueError, KeyError, tarfile.TarError, zipfile.BadZipFile, configparser.Error) as exc:
        print(f"公開候補の検査に失敗しました: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
