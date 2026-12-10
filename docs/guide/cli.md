---
description: pytilpackのCLIコマンドの使い方。
---

# CLIコマンド

一部機能はCLIから利用できる。

## uvxから起動する場合

次の例はPyPIの新配布 `pytilpack2` を取得できる場合に使う。
新配布を取得できない場合や利用するPythonで導入できない場合は、既存のCLIをそのまま使うか、[利用者向けガイド](index.md)の旧公開版を導入する。
`uvx`は別の環境で実行するため、既存の環境から旧配布を外す必要はない。
`uvx --from pytilpack2 pytilpack`はベースパッケージのみで起動する。
`mcp`や`fetch`はベース依存で動作するためそのまま実行できる。
`wait-for-db-connection`や`babel`のように追加依存を必要とするサブコマンドは`--from`で必要なextrasを明示する。

```bash
uvx --from pytilpack2 pytilpack --version
uvx --from pytilpack2 pytilpack mcp
uvx --from pytilpack2 pytilpack fetch https://example.com/
uvx --from='pytilpack2[sqlalchemy]' pytilpack wait-for-db-connection 'sqlite:///:memory:'
uvx --from='pytilpack2[babel]' pytilpack babel extract .
```

extrasが足りない状態で該当サブコマンドを呼ぶと、必要なextras名を含むエラーメッセージが表示される。

## `pytilpack delete-empty-dirs`

空のディレクトリを削除する。ルートディレクトリは省略時に保持する。

```bash
pytilpack delete-empty-dirs ./work --verbose
pytilpack delete-empty-dirs --help
```

`--no-keep-root`で空になったルートも削除する。

## `pytilpack delete-old-files`

指定した日数より古いファイルと空ディレクトリを削除する。

```bash
pytilpack delete-old-files ./work --days=7 --verbose
pytilpack delete-old-files --help
```

`--no-delete-empty-dirs`で空ディレクトリを保持する。

## `pytilpack sync`

```bash
pytilpack sync ./source ./destination --delete --verbose
pytilpack sync --help
```

コピー元からコピー先へファイル・ディレクトリを同期する。
`--delete`でコピー元に存在しないコピー先のファイル・ディレクトリを削除する。

コピー先のパスはリンクを含めて指定どおりに解決し、その下にあるリンクは辿らない。
コピー先の中のリンクは、置き換える時も`--delete`で消す時もリンクだけを消し、リンク先を変えない。
コピー元のリンクは辿って内容をコピーする。
コピー元とコピー先の一方が他方の内側にある場合は、何も変えずにエラーで終える。
コピー元とコピー先が同じ場所なら何もしない。
Python APIの`pytilpack.pathlib.sync`も同じ規則で動き、拒否は`ValueError`で示す。

## `pytilpack fetch`

```bash
pytilpack fetch https://example.com/ --accept=text/html
pytilpack fetch https://example.com/ --raw -O page.html
pytilpack fetch --help
```

主にAIエージェントが外部の資料を読むためのwget・curlの代わりで、URLから本文を取得して標準出力に出力する。
HTMLは簡略化し、他のテキスト形式（`text/*`）・JSON・XMLはそのまま出力する。
`--raw`でHTMLも簡略化せずに出力し、`-O`（`--output-document`）で標準出力の代わりにファイルへ書き込む。
接続エラーと一時的なHTTPエラー（429、503など）は再試行する。
HTTPエラーと扱えない形式（バイナリなど）は、理由を標準エラーに出して終了コード1で終了する。
通信ログは`--verbose`の指定時だけ標準エラーに出す。

普通の取得では本文の無いページやエラーしか返さない次のサイトは、専用の取得先から本文を取得する。
Python APIの`pytilpack.htmlrag.fetch_url`とMCPの`fetch_url`ツールも同じ処理を使う。

| サイト | URLの形 | 取得先と返す内容 |
| --- | --- | --- |
| ChatGPTの共有リンク | `https://chatgpt.com/share/<ID>`、`https://chat.openai.com/share/<ID>` | 共有会話のJSONから、タイトルとユーザー・ChatGPTの発言（思考過程・ツールの入出力・非表示の発言を除く） |
| Geminiの共有リンク | `https://gemini.google.com/share/<ID>`、短縮形`https://share.gemini.google/<コード>` | 共有会話の読み込み口から、タイトルと各往復の質問・回答 |
| Stack Exchange系の質問 | `stackoverflow.com`、`ja.stackoverflow.com`、`superuser.com`、`serverfault.com`、`askubuntu.com`、`*.stackexchange.com`の`/questions/<ID>` | Stack Exchange APIから、質問と回答（スコア順、スコアと採用の有無付き） |
| GitHubのファイル表示 | `https://github.com/<owner>/<repo>/blob/<ref>/<path>` | `raw.githubusercontent.com`の原文 |
| GitHubのリポジトリのトップ | `https://github.com/<owner>/<repo>` | GitHub APIで取得したREADMEの原文 |
| GitHubのIssue・Pull Request | `https://github.com/<owner>/<repo>/issues/<番号>`、`/pull/<番号>` | GitHub APIから、タイトル・状態・作成者・本文と会話のコメント（先頭100件まで）。末尾に取得した範囲を書く（PRの行単位のレビューコメントは含まない） |
| GitHub Gist | `https://gist.github.com/<user>/<ID>` | GitHub APIから、ファイルごとの内容 |
| GitLabのファイル表示 | `https://gitlab.com/<namespace>/<project>/-/blob/<ref>/<path>` | `/-/raw/`の原文 |
| GitLabのリポジトリのトップ | `https://gitlab.com/<namespace>/<project>` | GitLab APIのプロジェクトの説明とREADMEの原文 |
| Bitbucketのファイル表示 | `https://bitbucket.org/<workspace>/<repo>/src/<ref>/<path>` | `/raw/`の原文 |
| Bitbucketのリポジトリのトップ | `https://bitbucket.org/<workspace>/<repo>` | Bitbucket APIのリポジトリの説明と、既定ブランチの`README.md`の原文 |
| Hugging Faceのファイル表示 | `https://huggingface.co/<repo>/blob/<ref>/<path>`（`/datasets/`・`/spaces/`付きも同じ） | `/raw/`の原文 |
| Codebergのファイル表示 | `https://codeberg.org/<owner>/<repo>/src/<branch\|commit\|tag>/<ref>/<path>` | `/raw/`の原文 |
| Qiitaの記事 | `https://qiita.com/<user>/items/<ID>` | 記事のMarkdown原文 |
| arXivのPDF | `https://arxiv.org/pdf/<ID>`（末尾`.pdf`と版番号を含む） | HTML版の論文本文。HTML版を取得できなければ、概要ページである旨の1行を先頭に付けた概要ページ |
| Blueskyの投稿 | `https://bsky.app/profile/<handle>/post/<rkey>` | 公開APIから、投稿者・日時・本文と返信（深さ・件数に上限あり） |
| npmのパッケージページ | `https://www.npmjs.com/package/<name>`（`@scope/name`を含む） | レジストリの名前・版・説明と、同じ版のREADMEの原文 |
| crates.ioのクレートページ | `https://crates.io/crates/<name>` | crates.io APIの説明と、最新の安定版のREADME |
| YouTubeの動画 | `https://www.youtube.com/watch?v=<ID>`、`https://youtu.be/<ID>`、`/shorts/<ID>` | 動画ページに埋め込まれた情報から、タイトル・チャンネル名・概要欄 |

ChatGPTとGeminiの取得先は、提供元が仕様を保証していない内部の取得口である。
専用の取得先からの取得や変換に失敗した時は、警告のログを出し、元のURLを通常どおり取得した結果を返す。
`--raw`の指定時と、`--accept`が既定値と異なる時は、専用の取得先へ切り替えずに元のURLを取得する。

## `pytilpack mcp`

```bash
pytilpack mcp --transport=stdio
pytilpack mcp --help
```

主にAIエージェントが外部の資料を読むためのwget・curlの代わりとなる`fetch_url`ツールを、Model Context Protocolサーバーとして提供する。
`pytilpack fetch`と同じく、普通の取得では本文を取れない有名サイトは専用の取得先から本文を取得する（対象は`pytilpack fetch`の節を参照）。
`--transport`でstdio（デフォルト）またはhttp通信方式を選択できる。

## `pytilpack babel`

以下の新配布の例は、`pytilpack2` を使う環境に導入できる場合に使う。
新配布を導入できない場合は旧環境を変更しない。新規の環境でこの機能に対応する旧公開版を使うなら `pip install 'pytilpack[babel]'` で導入する。
旧公開版での操作例: `pytilpack babel extract ./src -o messages.pot`。
既存の環境を新配布へ切り替える場合は[利用者向けガイド](index.md)を先に参照。

`pytilpack2[babel]`を導入し、gettextメッセージの抽出・初期化・更新・コンパイルを行う。

```bash
pip install 'pytilpack2[babel]'
pytilpack babel extract ./src -o messages.pot
pytilpack babel init -l ja -i messages.pot -d locales
pytilpack babel update -i messages.pot -d locales
pytilpack babel compile -d locales
pytilpack babel --help
```

## `pytilpack wait-for-db-connection`

以下の新配布の例は、`pytilpack2` を使う環境に導入できる場合に使う。
新配布を導入できない場合は旧環境を変更しない。新規の環境でこの機能に対応する旧公開版を使うなら `pip install 'pytilpack[sqlalchemy]'` で導入する。
旧公開版での操作例: `pytilpack wait-for-db-connection 'sqlite:///:memory:' --timeout=180 --verbose`。
既存の環境を新配布へ切り替える場合は[利用者向けガイド](index.md)を先に参照。

`pytilpack2[sqlalchemy]`を導入し、指定URIでDB接続が可能になるまで待機する。
SQLiteの標準ドライバ以外を使う場合は、URIに対応するDBドライバも同じ実行環境へ導入する。

```bash
pip install 'pytilpack2[sqlalchemy]'
pytilpack wait-for-db-connection 'sqlite:///:memory:' --timeout=180 --verbose
pytilpack wait-for-db-connection --help
```

省略時の待機上限は180秒。
非同期ドライバ（`+asyncpg`、`+aiosqlite`等）を含むURIの場合は自動で非同期処理を使用する。
`sqlalchemy` extraにはこれらのDBドライバが含まれない。
たとえば`sqlite+aiosqlite`の場合は次のように`aiosqlite`も導入する。

```bash
pip install 'pytilpack2[sqlalchemy]' aiosqlite
pytilpack wait-for-db-connection 'sqlite+aiosqlite:///:memory:'
uvx --from='pytilpack2[sqlalchemy]' --with=aiosqlite pytilpack wait-for-db-connection 'sqlite+aiosqlite:///:memory:'
```

`postgresql+asyncpg`の場合は`asyncpg`を導入し、接続先のURIを指定する。
uvxはプロジェクトとは別の環境で動作するため、プロジェクトに導入済みでも`--with`で指定する。
ドライバは[SQLAlchemyの各DBの説明](https://docs.sqlalchemy.org/en/20/dialects/)で確認できる。
追加依存の指定は[uvのツール環境の説明](https://docs.astral.sh/uv/concepts/tools/#including-additional-dependencies)に従う。
