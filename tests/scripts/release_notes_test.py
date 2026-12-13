import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest
import yaml

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or not shutil.which("jq"), reason="ReleaseジョブはLinuxのbashとjqを使う"
)

_WORKFLOW = pathlib.Path(__file__).parents[2] / ".github/workflows/release.yaml"
_CHANGES = "### Bug Fixes\n\n- 修正内容\n\n**Full Changelog**: https://github.com/ak110/pytilpack/compare/v1.2.2...v1.2.3\n"


def _publish(tmp_path: pathlib.Path, status: int, body: str) -> None:
    steps = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["github-release"]["steps"]
    script = next(step["run"] for step in steps if step.get("name", "").startswith("Create GitHub Release"))
    (tmp_path / "release.json").write_text(json.dumps({"body": body}), encoding="utf-8")
    mocks = """
curl() { echo "$STATUS"; }
gh() {
    [[ "$1" == release && "$3" == "$TAG" && "${!#}" == --notes-file=* ]] || exit 1
    echo "$2" >> actions
    notes="${!#}"
    cat "${notes#--notes-file=}" > published.md
}
"""
    subprocess.run(
        ["bash", "-c", mocks + script],
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "TAG": "v1.2.3",
            "GH_TOKEN": "test",
            "RUNNER_TEMP": str(tmp_path),
            "GITHUB_API_URL": "https://example.invalid",
            "GITHUB_REPOSITORY": "ak110/pytilpack",
            "STATUS": str(status),
        },
        check=True,
    )


@pytest.mark.parametrize(("status", "action", "body"), [(404, "create", _CHANGES), (200, "edit", "手動の変更内容")])
def test_release_notes(tmp_path: pathlib.Path, status: int, action: str, body: str) -> None:
    (tmp_path / "CHANGES.md").write_text(_CHANGES, encoding="utf-8")
    _publish(tmp_path, status, body)
    published = (tmp_path / "published.md").read_text(encoding="utf-8")
    assert published.startswith(body.rstrip("\n") + "\n\n")
    notice = published[len(body) :].strip()
    assert "\n" not in notice
    assert notice.startswith("[")
    assert notice.count("](https://ak110.github.io/pytilpack/guide/#verification)") == 1
    assert notice.count("](https://github.com/ak110/pytilpack/attestations)") == 1

    _publish(tmp_path, 200, published)
    assert (tmp_path / "actions").read_text(encoding="utf-8").splitlines() == [action]


def test_preserve_old_release_notes(tmp_path: pathlib.Path) -> None:
    _publish(tmp_path, 200, "## pytilpack2の配布物の来歴を検証する\n\n旧手順\n\n" + _CHANGES)
    assert not (tmp_path / "actions").exists()
