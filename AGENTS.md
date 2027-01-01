# AGENTS.md: pytilpack

主要Pythonライブラリ向けのユーティリティを、利用者が必要なモジュールと依存だけで使えるように保つ。
モジュールごとにインポートできる構成と、extras単位の依存管理を守る。

## 作業に応じた基準

設計からレビューまで同じ品質基準を使う。
ユーザーにしか決められない目的・要件・選好・認可などが不明なら確認し、その範囲内で実装手段は自分で選ぶ。
共通スキルの導入方法は[開発ガイド](docs/development/development.md)にある。

- 設計を決める、または見直す時は`agent-basics:design-standards`を起動する
- コード・スクリプト・CI設定を書く前に`agent-basics:coding-standards`を起動し、「実装の共通基準」を読む。
  言語別の資料は、同スキルの「適用する基準の選び方」の表に当たる時に読む
- テストを書く前か検証方法を選ぶ前に`agent-basics:testing-standards`を起動する
- 画面・CLIの出力・通知を書く前に`agent-basics:ui-ux-standards`を起動する
- 文書・コメント・文言を書く時は`agent-basics:writing-standards`を起動する
- レビューする時は`agent-basics:review-standards`を起動する
- レビューの指摘の採否を決めて直す時は`agent-basics:reviewee-standards`を起動する
- モジュールの追加時は`add-module`で実装とテスト、依存宣言、文書をそろえる
- モジュール・extras・CLI・API文書の対応を変える時は`check-module-sync`で実装との一致を確かめる
- `pathlib.sync`や同期CLIのリンク処理、削除、ルートの重なりを変える時は`sync-link-boundary`でコピー先の境界を検証する

## 実装とテストの不変条件

モジュール単位での互換性とテストの独立性を保つため、モジュールや依存を変える時は[アーキテクチャ](docs/development/architecture.md)の該当章に従う。

- 「モジュールの構成と依存」: コア依存を最小限に保ち、任意依存はextrasで宣言する。
  利用者の更新を妨げないよう、コア依存には原則上限を設けない。
  実機や公式資料で非互換などを確認した場合に限り、解除条件を添えて設ける。
- 同章と「公開API設計方針」: インポートは原則トップレベルに置き、任意extraやUnix専用依存を関数内で読み込む条件を守る。
- 「公開API設計方針」: 作成直後の不正な読み取りを防ぐため、厳密なファイル権限は`os.open`などで作成時に確定する。
- 「テスト規約」: SQLAlchemyの二重初期化を防ぐため、同じサブクラスは`session`スコープのフィクスチャでワーカーごとに1回初期化する。
  テスト間の干渉を防ぐため、各テスト前に全行を削除し、検証対象を自分が挿入した行に限る。

## 変更範囲の検証

手元で変更の影響を確かめ、全体のlintとテストの合否はプッシュ後のCIで判定する。
作業ツリーの依存が未同期なら、個別のテストを実行する前に`make sync`で任意依存までそろえる。
同期済みならそのまま進める。

変更ファイルと参照をたどって特定した利用側のテスト・lint対象を次のコマンドに渡す。

```bash
env --unset=UV_PYTHON uvx --exclude-newer-package pyfltr2=false --from pyfltr2 pyfltr run <path>
```

共通設定・`conftest.py`・依存のバージョン指定・ロックファイルなどで利用側を列挙しきれない場合も、CIとの重複を減らすため全体の実行に広げず列挙できた範囲を指定し、残りはCIで確かめる。
手元で全体を確かめたい場合は`make test`を使ってよい。

ホストのCPUを占めないよう、作業中の検証と`make test`では`pylint`と実ブラウザーの試験を省く。
実ブラウザーの試験（`tests/quart/encrypted_transport_browser_test.py`）はCIで実行する。
`EncryptedTransport`かこの試験を直す時は、関係する試験を`env --unset=UV_PYTHON uv run --frozen pytest <ファイル>::<試験名>`で指定して動かす。

公開へ渡す前に、変更したPythonファイルだけにまとめて1回`pylint`をかけ、指摘を直す。
上の`pyfltr run`に`--commands=pylint --enable=pylint`を足し、変更した`.py`ファイルだけを渡す。
レーンから統合先へ直接取り込む時だけは、代わりに`atk lane submit --run-verification`で取り込み時に実行する。

コミット時にはフックで`pyfltr fast`が動く。
