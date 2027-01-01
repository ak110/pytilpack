---
verified-digest: 182bc447e78f8d11c133fe91bfdc1277a7bf3f75671faf0b8d855abec50f24a8
name: sync-link-boundary
user-invocable: false
description: pathlib.syncとsync CLIのリンク処理、削除、ルートの重なりを変えたときに、コピー先の境界を網羅検査する。
verifies:
  - pytilpack/pathlib.py
  - pytilpack/cli/sync.py
  - tests/pathlib_sync_links_test.py
---

# 同期のリンク境界

同期対象外のデータの消失を防ぐため、APIとCLIの両方で同期前後の状態を比較する。
解決済みのコピー先ルートの外では、既存項目の種類、内容、モード、リンク先を保ち、新規作成はコピー先に必要な祖先ディレクトリに限る。

## 境界の検証

ルートが同一なら変更せず、別のルートが重なる場合は変更前に拒否し、独立していればコピー先の境界内で同期することを確かめる。
対象コードを変えたら実装と期待値の対応を確認し、次のテストを再実行する。

```bash
env --unset=UV_PYTHON uvx --exclude-newer-package pyfltr2=false --from pyfltr2 pyfltr run tests/pathlib_sync_links_test.py
```

テストは各ケースで`pytilpack.pathlib.sync`と同期CLIのサブコマンドをそれぞれ1回呼び、一時ディレクトリの前後を比較する。
ディレクトリの組み合わせや件数を確認する時は、対象の不足を見つけるために`.claude/skills/sync-link-boundary/references/cases.md`を読む。
コピー元がファイルの場合とコピー先ルート自体がリンクの場合は個別にテストする。
シンボリックリンクを作れない環境では、作成失敗と同期の不具合を混同しないようリンクありの組だけをスキップし、リンクなしの組を実行する。
作成できる環境では両方を実行する。
並行した外部更新、コピー元の循環リンク、Windowsジャンクションの実作成はこのテストの範囲外である。

## 失敗時の判断と追従記録

コピー先外の差分を検出する判定器には、変更あり・なしの前後データを渡して感度を確かめる。
誤ってデータを壊さないよう、感度確認では実ファイルを操作せず、同期の実行にはテスト用の一時ディレクトリを使う。
失敗したら入力の組と前後の差を契約に照らし、境界を弱めずに実装か期待値の誤りを直して再検証する。
未検証の変更を検証済みと記録しないよう、スキップがあれば対象ケースを実行できる環境で再検証し、対象がすべて成功してから追従記録を更新する。

```bash
uvx --exclude-newer-package pyfltr2=false --from pyfltr2 pyfltr verification-sync --update .claude/skills/sync-link-boundary/SKILL.md
```
