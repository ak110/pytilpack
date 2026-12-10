---
verified-digest: 5d5716f47a7ea7162872a7bcd73960263ca6ed567adebf77bd4d3a32c4d093a3
name: sync-link-boundary
description: pathlib.syncとsync CLIのリンク処理、削除、ルートの重なりを変えたときに、コピー先の境界を網羅検査する。
verifies:
  - pytilpack/pathlib.py
  - pytilpack/cli/sync.py
  - tests/pathlib_sync_links_test.py
---

# 同期のリンク境界

同期後も解決済みのコピー先ルートの外にある既存項目の種類、内容、モード、リンク先は変わらない。外に新規作成できるのはコピー先の祖先ディレクトリだけである。この境界が破れると、同期対象に指定していないデータを失いうる。

`tests/pathlib_sync_links_test.py`は`pytilpack.pathlib.sync`と同期CLIのサブコマンドを各ケースで1回呼び、一時ディレクトリの前後の状態を比較する。同一ルートでは変更しないこと、重なった別ルートでは変更せずに拒否することも確かめる。

ディレクトリのケースでは、ルートの関係4種、コピー先の有無、削除の有無、項目の深さ2段、コピー元の項目7種、コピー先の項目9種から、成立する組をAPIとCLIで列挙する。呼び出し前にコピー先の有無を確かめ、実行して性質を満たした組を重複なしで数える。API・CLIのそれぞれで、ルートの関係とコピー先の有無ごとに、次の件数に一致することを確かめる。

| ルートの関係 | リンクなし（既存 / 未作成） | リンクあり（既存 / 未作成） |
| --- | --- | --- |
| 独立 | 36 / 12 | 216 / 16 |
| 同一 | 12 / 0 | 16 / 0 |
| コピー先がコピー元の内側 | 36 / 12 | 216 / 16 |
| コピー元がコピー先の内側 | 36 / 0 | 216 / 0 |

シンボリックリンクを作れない環境では、リンクなしの組は実行し、リンクありの組だけをスキップする。ファイルのコピー元と、コピー先ルートそのものがリンクの場合は個別ケースで扱う。並行した外部更新、コピー元の循環リンク、Windowsジャンクションの実作成は範囲外である。

## 実行と更新

```bash
uvx --exclude-newer-package pyfltr2=false --from pyfltr2 pyfltr run tests/pathlib_sync_links_test.py
```

感度確認では実ファイルを操作せず、コピー先外の差分を調べる判定器に変更あり・なしの前後データを渡す。失敗した場合は、表示された入力の組と前後の差を契約に照らし、実装と期待値のどちらが違うか確かめる。失敗に合わせて性質を弱めない。

対象コードの変更後は、実装と期待値の対応を確認して再実行する。対象のケースがスキップされずに成功してから、追従記録を更新する。

```bash
uvx --exclude-newer-package pyfltr2=false --from pyfltr2 pyfltr verification-sync --update .claude/skills/sync-link-boundary/SKILL.md
```
