import os
import time
from pathlib import Path

import pytest

from pytilpack.cli.main import main


def test_delete_old_files_cli(tmp_path: Path) -> None:
    old = tmp_path / "old.txt"
    new = tmp_path / "new.txt"
    old.write_text("古い", encoding="utf-8")
    new.write_text("新しい", encoding="utf-8")
    empty = tmp_path / "empty"
    empty.mkdir()
    for path, days in ((old, 3), (new, 1)):
        past = time.time() - days * 86400
        os.utime(path, (past, past))
    main(["delete-old-files", str(tmp_path), "--days", "2", "--no-delete-empty-dirs"])
    assert not old.exists()
    assert new.read_text(encoding="utf-8") == "新しい"
    assert empty.is_dir()
    main(["delete-old-files", str(tmp_path), "--days", "2"])
    assert not empty.exists()
    main(["delete-old-files", str(tmp_path), "--days=0"])
    assert not new.exists()


@pytest.mark.parametrize("days", ["-7", "-0.1", "-1e-15", "-1e-400", "nan", "inf", "-inf", "1e20", "1000000", "bad"])
def test_invalid_days(tmp_path: Path, capsys: pytest.CaptureFixture[str], days: str) -> None:
    old = tmp_path / "old"
    old.touch()
    os.utime(old, (1_000_000_000, 1_000_000_000))
    new = tmp_path / "new"
    new.touch()
    empty = tmp_path / "empty"
    empty.mkdir()

    with pytest.raises(SystemExit) as error:
        main(["delete-old-files", str(tmp_path), f"--days={days}"])
    assert error.value.code == 2
    assert "--days" in capsys.readouterr().err
    assert old.is_file()
    assert new.is_file()
    assert empty.is_dir()
