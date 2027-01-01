---
description: pytilpackの開発環境の構築、開発コマンド、文書サイトの運用、リリースの手順。
---

# 開発手順

## エージェントの共通品質基準

Claude Codeでは`claude plugin marketplace add ak110/dotfiles`の後に
`claude plugin install agent-basics@ak110-dotfiles`で共通品質スキルを導入する。
Codexでは`codex plugin marketplace add ak110/dotfiles`を実行し、`/plugins`から
`agent-basics@ak110-dotfiles`をインストールする。
リポジトリの`.claude/settings.json`と`.codex/config.toml`は導入済みプラグインを有効化する共有設定である。
Codexでは信頼したプロジェクトの設定が読み込まれる。
AGENTS.mdが作業ごとに指定するスキルと、該当する参照資料を読む。
個人用のagent-toolkitは任意で利用できる。
導入仕様は[Claude Code](https://code.claude.com/docs/en/discover-plugins)と
[Codex](https://developers.openai.com/plugins/build/plugins)の公式資料を参照する。

## 開発環境の構築手順

`make setup`を実行するシェルで、あらかじめ`mise`と`uv`を呼び出せるようにする。
`uv`が未導入の場合は、[uvの公式インストール手順](https://docs.astral.sh/uv/getting-started/installation/)から利用するOSの手順を選ぶ。

1. 本リポジトリをクローンする
2. 以下を順に実行する

    ```bash
    mise install
    make setup
    ```

## 開発コマンド

| コマンド | 用途 |
| --- | --- |
| `make format` | 整形 + 軽量lint + 自動修正（開発時の手動実行用）。実行前に仮想環境を`uv.lock`と`.python-version`のバージョンへ同期する |
| `make test` | `pylint`と実ブラウザーの試験を除く全チェックの実行（手元で全体を確かめる場合に使う。通常は変更箇所を対象に検証し、全体はCIで判定する）。実行前に`make format`と同じ同期を行う |
| `make update` | 依存更新 |
| `make docs` | ドキュメントのローカルプレビュー（`http://127.0.0.1:8000/`） |

個別の検証では、作業ツリーの依存が未同期の場合だけ、先に`make sync`で任意依存までそろえる。
次のように配布名 `pyfltr2` を指定して実行する。
CLI名は従来どおり `pyfltr` である。仮想環境の有効化やPATH上の別の `pyfltr` には依存しない。

```bash
env --unset=UV_PYTHON uvx --exclude-newer-package pyfltr2=false --from pyfltr2 pyfltr run <path>
```

pytestでは変更影響選択（`pytest-impact-selection`）を有効にしている。
対象を指定しない全件のpytestが成功すると、testscopeの実行履歴を `.testscope/` へ記録する。
全件を実行するには `make test` を使うか、上の起動例の引数を `run --commands=pytest` にする。
以後、引数を `run --changed-since=HEAD` にすると、履歴が示す影響先と従来の静的な選定の和を実行する。
`run <path>` は指定したパスの範囲の中だけで選び、履歴が示しても範囲外のテストは足さない。
パスを指定する時は、利用側のテストも自分で列挙して渡す。
履歴が無い場合と共有設定・`conftest.py`を変えた場合は、従来の選定か全件へ戻る。
CIは各プッシュの全件を実行し、選択は手元の検証だけに使う。

## サプライチェーン攻撃対策

- `UV_FROZEN=1`で`uv.lock`をそのまま使い、`pyproject.toml`の`exclude-newer`で公開直後のパッケージの導入を避ける
- GitHub Actionsは`pinact`でハッシュに固定し、定期更新する
- 依存の追加・削除には`uv add`・`uv remove`を使う

依存パッケージの脆弱性検知の仕組み（Dependabot alerts・定期監査ワークフロー）は設けない。
本リポジトリはライブラリであり`uv.lock`は開発専用のため、利用者の実行環境への脆弱性の影響は限定的である。

`pyproject.toml`の`[tool.uv]`に書く上書き（`override-dependencies`）は配布物のメタデータに含まれない。
利用者に影響する脆弱性は上書きで回避せず、上流の対応を待つ。
上書きは開発専用の依存に限り、理由と解除条件をコメントに残す。

### 依存のバージョン制約を変更する場合の確認手順

1. `uv tree --locked --universal --invert --package <名前>`で変更対象の依存元を列挙する。
    対象がなくても終了コードは0なので、出力で判断する。
2. 各依存元のPyPIの`requires_dist`を調べ、対象環境で変更後の指定とすべての制約を同時に満たせるか確かめる。
3. 上書きを検討する場合は、手順1に`--no-dev`を加える。
    `pytilpack2`までたどれる依存は、extraや間接的な依存も含めて実行時に使うため、上書きしない。
4. 解除条件を満たした上書きを外し、バージョン指定を変更してから`uv lock`で反映する。
    制約を緩めても既存のバージョンは自動では上がらないため、更新には`uv lock --upgrade-package <名前>`（全体なら`uv lock --upgrade`）を使う。
5. 次のコマンドで上書きを無効にし、配布物の依存を解決できるか確かめる。
    extraのバージョン指定を変えた場合は、2行目も実行する。
    対応するサブコマンドがあれば、2行目の`--help`の前にその名前を入れる。

    ```bash
    env --unset=UV_OVERRIDE uvx --no-config --exclude-newer "1 day" --from . pytilpack --help
    env --unset=UV_OVERRIDE uvx --no-config --exclude-newer "1 day" --from "pytilpack2[<extra名>] @ ." pytilpack --help
    ```

    通信障害などは解消して再確認し、依存を解決できないバージョン指定は採用しない。

6. 上書きを追加・変更・削除した場合は、`uv lock`の後に影響する開発用ツールを`uv run --locked <ツール名> --help`で起動し、終了コードが0になることを確かめる。
    `--frozen`では変更を反映し忘れても古いロックで実行できてしまう。
    起動できない状態を許容する場合は、影響範囲・理由・解除条件を上書きのコメントに残す。
7. 実行時の依存を変えた場合は、そのAPIを読み込む処理を動かす。
    `mcp`なら`uv run --locked pytilpack mcp --help`と`tests/cli/mcp_test.py`の成功を確かめる。

## ドキュメントサイト運用

MkDocs + mkdocs-llmstxtで利用者向けガイドとllms.txtを生成し、GitHub Pagesにデプロイする。

### OGPの画像

Material for MkDocsの`social`プラグインが、ページごとのOGPと題名入りの画像を生成する。
画像の生成にはCairoが要るため、プラグインは環境変数`PYTILPACK_DOCS_SOCIAL`が`true`の時（公開用のワークフロー`docs.yaml`）だけ有効になる。
Cairoの無い環境（Windowsなど）でも、`make docs`と`uv run --frozen mkdocs build --strict`はOGPなしで成功する。

手元で画像を確かめるには、Cairoを導入した環境で`PYTILPACK_DOCS_SOCIAL=true uv run --frozen mkdocs build --strict`を実行し、`site/assets/images/social/`の画像を見る。
フォントは初回にGoogle Fontsから取得する。
画像の題名は空白でだけ改行され、空白の無い長い日本語の題名は、枠の幅を越えた部分が画像に描かれない。このような題名は、ページのfrontmatterの`social.cards_layout_options.title`で区切りの空白を入れる（例は`docs/guide/encrypted-transport.md`）。

### モジュールの追加・変更

1. 対応する実装とテストを、[アーキテクチャ](architecture.md)の「テスト規約」に従って追加する
2. 任意依存を使う場合は`pyproject.toml`のextraと`all`へ直接依存を宣言し、`scripts/check_extras_imports.py`の`EXTRA_MODULES`へ対応するモジュールを加える
3. `docs/guide/index.md`のextra表とモジュール分類を更新し、プラットフォームなどの利用上の重要な制約があれば添える。CLIは`_SUBCOMMANDS`と`docs/guide/cli.md`へ加える
4. `uv run --frozen python scripts/check_docs_api.py`で対応情報と定義元の一致を確かめる。`uv build --wheel --out-dir <空の出力ディレクトリ>`でwheelを作成する。生成されたwheelのパスを`uv run --frozen python scripts/check_extras_imports.py <wheelのパス>`へ渡して単独extraのインポートを確かめる
5. 「開発コマンド」の起動例で、変更箇所と関連するテストを指定して検証する。文書は `uv run --frozen mkdocs build --strict` で確認する

対応情報の不足・過剰・分類の不一致では、pre-commitとCIが失敗して所在を表示する。
エージェントの追加作業は`add-module`スキル、既存対応の変更は`check-module-sync`スキルも同じ手順へ接続する。

## リリース手順

Releaseワークフロー（`release.yaml`）はCIで検収したmasterのコミットの完全なSHAを`expected_sha`で受け取り、起動時のmasterの先端と一致する場合だけ公開する。
`expected_sha`は必須のため、`bump`だけを渡す起動は失敗する。

構築ジョブは起動時のコミットをタグ付けし、wheelとsdistの配布メタデータを `scripts/check_release_distributions.py` で確認する。
公開ジョブは、その候補にGitHubの来歴証明とPEP 740の公開証明を付けてから、GitHubの `pypi` environmentでTrusted Publishingを行う。
PyPIの登録先は新配布 `pytilpack2` である。Trusted PublisherのOwnerに `ak110`、Repositoryに `pytilpack`、
Workflowに `release.yaml`、Environmentに `pypi` を指定する。初回は[Pending Publisherの登録手順](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)を参照。
旧配布への登録やAPIトークンは使わない。
GitHub Releaseの作成・案内の補完は、PyPI上の両ファイルと公開証明の確認後に行う。

公開が一部だけ成功した場合は、元の構築成果物を使える失敗ジョブの再実行を優先する。
既存ファイルと候補の内容が異なる場合、または既存ファイルの公開証明が確認できない場合は停止する。旧バージョンや別のタグでの公開は行わない。
利用者としての取得・検証方法は[配布物の来歴を検証する](../guide/index.md)を参照。

通常の公開にはdotfilesの`releaser`コマンドを使う。
`releaser`はプッシュとCIの完了を待ち、検収したコミットのSHAを`expected_sha`へ渡して`release.yaml`を起動する。

```bash
releaser patch  # minor・majorも指定できる
```

`releaser`を使わずに手動で起動する場合は、事前に`gh`コマンドをインストールして`gh auth login`でログインし、次の順に実行する。

1. masterの先端の完全なSHA（小文字16進数40桁）を取得し、変数`sha`へ入れる

    ```bash
    git fetch origin
    sha="$(git rev-parse origin/master)"
    ```

2. そのSHAでCI（`ci.yaml`）が成功したことを確かめる

    ```bash
    gh run list --workflow=ci.yaml --branch=master --commit="$sha"
    ```

3. CIで検収した同じSHAを`expected_sha`へ渡して起動する。
   `bump`には`PATCH`・`MINOR`・`MAJOR`のいずれかを指定する

    ```bash
    gh workflow run release.yaml --ref=master --field="bump=PATCH" --field="expected_sha=$sha"
    ```

起動までにmasterが進むと、`expected_sha`が起動時の先端と一致せず、Releaseはタグの作成より前に失敗する。
その場合は新しい先端で手順1から検収し直し、そのSHAで起動し直す。

<https://github.com/ak110/pytilpack/actions>で状況を確認できる。
