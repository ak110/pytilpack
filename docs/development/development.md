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
AGENTS.mdが指定する`writing-standards`・`review-standards`と該当するreferencesを読む。
個人用のagent-toolkitは任意で利用できる。
導入仕様は[Claude Code](https://code.claude.com/docs/en/discover-plugins)と
[Codex](https://developers.openai.com/plugins/build/plugins)の公式資料を参照する。

## 開発環境の構築手順

`make setup`を実行するシェルで、あらかじめ`mise`と`uv`を呼び出せるようにする。
`uv`が未導入の場合は、[uvの公式インストール手順](https://docs.astral.sh/uv/getting-started/installation/)から利用するOSの手順を選ぶ。

1. 本リポジトリをcloneする
2. 以下を順に実行する

    ```bash
    mise install
    make setup
    ```

## 開発コマンド

| コマンド | 用途 |
| --- | --- |
| `make format` | 整形 + 軽量lint + 自動修正（開発時の手動実行用）。実行前に仮想環境を`uv.lock`と`.python-version`のバージョンへ同期する |
| `make test` | CIだけが実行する`pylint`と実ブラウザーの試験を除く全チェックの実行（手元で全体を確かめる場合に使う。通常は変更箇所を対象に検証し、全体はCIで判定する）。実行前に`make format`と同じ同期を行う |
| `make update` | 依存更新 |
| `make docs` | ドキュメントのローカルプレビュー（`http://127.0.0.1:8000/`） |

個別の検証では、開発環境を同期した後、次のように配布名 `pyfltr2` を指定して実行する。
CLI名は従来どおり `pyfltr` である。仮想環境の有効化やPATH上の別の `pyfltr` には依存しない。

```bash
uvx --exclude-newer-package pyfltr2=false --from pyfltr2 pyfltr run <path>
```

pytestでは変更影響選択（`pytest-impact-selection`）を有効にしている。
対象を指定しない全件のpytestが成功すると、testscopeの実行履歴を `.testscope/` へ記録する。
全件を実行するには `make test` を使うか、上の起動例の引数を `run --commands=pytest` にする。
以後、引数を `run --changed-since=HEAD` にすると、履歴が示す影響先と従来の静的な選定の和を実行する。
`run <path>` は指定したパスの範囲の中だけで選び、履歴が示しても範囲外のテストは足さない。
パスを指定する時は、利用側のテストも自分で列挙して渡す。
履歴が無い場合と共有設定・`conftest.py`を変えた場合は、従来の選定か全件へ戻る。
CIは各pushの全件を実行し、選択は手元の検証だけに使う。

## サプライチェーン攻撃対策

ロックファイル尊重・公開待機・ピン留め運用の3点を基本方針とする。

- `uv.lock`をそのまま使うため`UV_FROZEN=1`を常時有効化している
- `pyproject.toml`の`exclude-newer`で公開直後パッケージの即時導入を抑制している
- GitHub Actionsは`pinact`でハッシュピン留めし、定期更新している

依存の追加・更新は`uv add`/`uv remove`/`uv lock --upgrade-package`で行う。

依存パッケージの脆弱性検知の仕組み（Dependabot alerts・定期監査ワークフロー）は設けない。
本リポジトリはライブラリであり`uv.lock`は開発専用のため、利用者の実行環境への脆弱性の影響は限定的である。

`pyproject.toml`の`[tool.uv] override-dependencies`による上書きは本リポジトリの依存解決にのみ適用され、
配布物のメタデータには含まれない。
上流パッケージの厳密ピンにより依存更新だけでは問題を解消できない場合の上書きによる迂回の採否は、
[`agent-basics:coding-standards`の「バージョン指定と更新」](https://github.com/ak110/dotfiles/blob/master/agent-basics/skills/coding-standards/SKILL.md#バージョン指定と更新)を参照する。
本リポジトリでは、利用者環境へ波及する脆弱性は上書きで迂回せず、上流の追従を待つ。
開発時にのみ用いる依存は上書きで迂回してよく、判断の根拠と解除条件をコメントへ残す。
本リポジトリでの依存の分類と検証は、以下の「依存のバージョン制約を変更する場合の確認手順」に従う。
`[project.dependencies]`と`[project.optional-dependencies]`が宣言する依存、および
それらから推移的に解決される依存は利用者環境へ波及する。
開発用の依存グループ経由でのみ入る依存は利用者環境へ波及しない。

### 依存のバージョン制約を変更する場合の確認手順

`pyproject.toml`の`dependencies`・`optional-dependencies`・`override-dependencies`で
バージョン指定を変更する場合は、以下の手順で確認する。

1. 依存を更新する場合は、既存の`override-dependencies`を全件確認する。
    各指定の付随コメントに記録した迂回理由と解除条件が、現行の依存グラフでも成立するかを再点検する。
    逆依存は`uv tree --locked --universal --invert --package <名前>`で確認する。
    対象が依存グラフにない場合もコマンドは終了コード0となり、依存ツリーを出力しない。
    終了コードではなく、出力に迂回対象の依存元が含まれるかで指定の要否を判断する。
    前提を失った指定は撤去し、`uv lock`でロックファイルを再生成する。

2. 変更対象パッケージの逆依存を全件確認する。
    `uv tree --locked --universal --invert --package <名前>`で逆依存を列挙し、
    各逆依存がPyPIの`requires_dist`で課す制約を個別に確認する。
    変更後のバージョン指定と、対象環境で適用されるすべての逆依存の制約を同時に満たす候補があるかを確認する。
    制約の共通範囲が空なら、その組み合わせでは解決できない。
    共通範囲があっても、適合する配布バージョンを取得できなかったり、対象環境やほかの依存条件を満たせなかったりする場合がある。
    実際に依存を解決できるかは、後続の手順で確かめる。

3. `override-dependencies`を追加または変更する場合は、逆依存を2つに分類する。
    実行時依存と開発用依存をそれぞれ確認する。
    `uv tree --locked --universal --no-dev --invert --package <名前>`が`pytilpack2`へ到達する場合、
    到達したパッケージは利用者環境へ波及する実行時依存である。
    到達しない場合は開発用の依存グループ経由でのみ入る依存である。

4. ロックファイルの再解決範囲を意識してバージョンを反映する。
    `uv lock`は制約が緩んでも既存のロック内容を保持し、自動ではバージョンを上げない。
    特定パッケージの引き上げは`uv lock --upgrade-package <名前>`、全体更新は`uv lock --upgrade`を指定する。
    制約を変更したのにバージョンが変わらない場合は、他の依存の制約が原因だと判断する前に、再解決の範囲を確認する。

5. 配布物をインストールする流れで依存解決が成立するかを、コマンドを実行して確かめる。
    `uv lock`・`uv sync`・`uv run`の成功だけでは、配布物をインストールする処理が成立するかを確認できない。
    上書き設定が適用されない状態で依存解決が成立することを
    `env --unset=UV_OVERRIDE uvx --no-config --exclude-newer "1 day" --from . pytilpack --help`を実行して確かめる。
    この確認コマンドは利用者環境と同じ流れで配布物の依存を解決するため、
    上書き設定に依存したバージョン指定を検出できる。
    `--no-config`で設定ファイルの探索を無効化し、`env --unset=UV_OVERRIDE`で環境変数による上書きも無効化する。
    この指定では`pyproject.toml`の`exclude-newer`が適用されない。
    公開待機を維持するため`--exclude-newer`を明示する。
    このコマンドが解決するのは配布物のメタデータが宣言する実行時依存に限る。
    extrasは導入しないため、`optional-dependencies`のバージョン指定を変更した場合は、
    対象extraを含む形でもコマンドを実行して確かめる。
    対応するCLIサブコマンドがある場合は、次の形式で機能別に確認する。

    ```bash
    env --unset=UV_OVERRIDE uvx --no-config --exclude-newer "1 day" --from "pytilpack2[<extra名>] @ ." pytilpack <サブコマンド> --help
    ```

    対応サブコマンドがない依存の場合は、次の形式で対象extraを導入して共通の処理の流れを検証する。

    ```bash
    env --unset=UV_OVERRIDE uvx --no-config --exclude-newer "1 day" --from "pytilpack2[<extra名>] @ ." pytilpack --help
    ```

    開発用の依存グループだけに適用される上書きは観測できない。
    `make test`ではpyfltr本体が`uvx`の解決した独立環境で動き、pytestなどのPython系ツールは
    実行前に`uv.lock`へ同期した本リポジトリの仮想環境で動く。
    どちらの環境も配布物をインストールする流れを通らないため、配布物の依存が解決できない問題を検出しない。
    コマンドの実行が失敗した場合は原因を確認する。
    通信障害・パッケージ索引の障害・ビルド環境の不備など、バージョン指定以外の原因を解消して再度確かめる。
    変更したバージョン指定に起因する依存解決不能を確認した場合は、配布物のインストールを不能にするため
    依存を解決できないバージョン指定は採用しない。

6. 開発環境側でツールが起動することを実行して確かめる。
    `override-dependencies`の追加・変更・撤去は開発環境の依存解決にも影響する。
    上書きにより開発用の依存グループが要求するバージョンが満たされなくなると、上書き対象のパッケージを使う
    開発用ツールが起動しなくなる。前段のどの手順もこの不成立を観測しない。
    上書きを追加・変更・撤去した場合は、`uv lock`で変更をロックファイルへ反映したうえで、
    上書き対象のパッケージへ依存する開発用ツールを`uv run --locked <ツール名> --help`のような
    軽量な指定で変更後のロックから起動し、終了コードが0になることを確かめる。
    `--locked`は`uv.lock`が変更されないことを表明する指定であり、
    ロックファイルへ未反映の変更が残っている場合に実行を失敗させる。
    `--frozen`はロックを更新せずに実行するため、上書きの変更直後は旧ロック由来の環境を観測し、
    起動不能を検出できない。この確認に`--frozen`を用いない。
    起動しない状態を許容する場合は、影響範囲・許容する理由・解除条件を
    変更した`pyproject.toml`の`override-dependencies`のコメントへ残す。

7. 実行時依存へ到達するパッケージのAPIを検証する。
    依存解決の成立は、バージョンを変更したパッケージのAPIに関する機能上の非互換を観測しない。
    逆依存の確認で実行時依存への到達を認めた場合は、そのパッケージのAPIを読み込む処理の流れを特定し、
    最小の実行または対応するテストで検証する。
    コア依存の`mcp`では`pytilpack/cli/mcp.py`が該当するため、
    `uv run --locked pytilpack mcp --help`の終了コードが0であることと、
    `tests/cli/mcp_test.py`が成功することを実行して確かめる。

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
4. `uv run --frozen python scripts/check_docs_api.py`で対応情報と定義元の一致を確かめる。`uv build --wheel --out-dir <空の出力ディレクトリ>`でwheelを作成する。生成されたwheelのパスを`uv run --frozen python scripts/check_extras_imports.py <wheelのパス>`へ渡して単独extraのimportを確かめる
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

公開が一部だけ成功した場合は、元の構築artifactを使える失敗ジョブの再実行を優先する。
既存ファイルと候補の内容が異なる場合、または既存ファイルの公開証明が確認できない場合は停止する。旧版や別のタグでの公開は行わない。
利用者としての取得・検証方法は[配布物の来歴を検証する](../guide/index.md)を参照。

通常の公開にはdotfilesの`releaser`コマンドを使う。
`releaser`はpushとCIの完了を待ち、検収したコミットのSHAを`expected_sha`へ渡して`release.yaml`を起動する。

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
