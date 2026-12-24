import os
import time
from pathlib import Path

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
