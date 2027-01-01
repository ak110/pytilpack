---
description: pytilpackのインストール方法、extrasの一覧、モジュールの一覧。
---

# 利用者向けガイド

## インストール

`pytilpack2` はPyPIで指定する配布名で、Pythonのインポート名とCLI名は引き続き `pytilpack` である。
対象はPython 3.12以上、4.0未満である。

### 新規の環境に新配布を導入する

標準ライブラリ用の支援と、ベース依存を使うモジュールを導入する:

コア依存: `beautifulsoup4`、`httpx`、`mcp`、`werkzeug`（Windowsでは`tzdata`も導入する）。

```bash
pip install pytilpack2
```

各モジュールが必要とするライブラリはextrasで追加インストールする:

```bash
pip install 'pytilpack2[all]'       # 全モジュール
pip install 'pytilpack2[fastapi]'   # pytilpack.fastapi 用
pip install 'pytilpack2[flask]'     # pytilpack.flask 用
# ...
```

Python 3.15以降では、各モジュールは関数内でだけ使う依存ライブラリを最初の利用時まで読み込まない（遅延インポート）。
このため必要なextrasが未導入の場合、`ImportError`がモジュールのインポート時ではなく該当機能の初回呼び出し時に発生することがある。

### 同じ環境をpipで切り替える

旧配布を外す前に、同じPythonを使う別の環境などで新配布と必要なextrasを導入できることを確かめる。
その後、旧配布が入っている環境で `pip uninstall pytilpack` を実行する。
旧配布を外した環境に新配布を導入する。新旧の配布を同じ環境に入れない。

### 依存宣言やロックファイルで管理する環境を切り替える

新配布を導入できることを確かめ、依存宣言の `pytilpack` を、必要なextrasとバージョン範囲を確認して `pytilpack2` に置き換える。
ロックファイルがあれば利用中のツールで更新する。依存解決が通ってから環境を再構築し、旧配布が残っていないことを確認する。
既存環境から先に旧配布をアンインストールする必要はない。

### CLIを一時実行する

`uvx`は既存のプロジェクト環境とは別の環境を使う。
既存環境から旧配布を外す必要はない。

`uvx`でCLIを使う場合、サブコマンドが要求するextrasを`--from`で明示する:

```bash
uvx --from pytilpack2 pytilpack mcp
uvx --from='pytilpack2[sqlalchemy]' pytilpack wait-for-db-connection 'sqlite:///:memory:'
```

SQLiteの標準ドライバ以外は、URIに対応するDBドライバも同じ環境へ導入する。
導入例は[CLIコマンドのDB接続待機](cli.md#pytilpack-wait-for-db-connection)を参照。

## 配布物の来歴を検証する {#verification}

この節は新配布 `pytilpack2` で公開済みのバージョンが対象であり、旧配布 `pytilpack` の過去のバージョンは対象外。

[PyPIのDownload files](https://pypi.org/project/pytilpack2/#files)から、
確認したいバージョンのwheelとsdistを取得する。GitHub CLIを `gh auth login` または `GH_TOKEN` で認証し、
`v1.2.3` を対象バージョンのタグに置き換えて、保存したディレクトリで実行する。

```bash
tag=v1.2.3
version="${tag#v}"
(
    set -e
    source_sha="$(gh api "repos/ak110/pytilpack/commits/$tag" --jq .sha)"
    for file in "pytilpack2-$version-py3-none-any.whl" "pytilpack2-$version.tar.gz"; do
        gh attestation verify "$file" --repo ak110/pytilpack \
            --signer-workflow ak110/pytilpack/.github/workflows/release.yaml \
            --source-digest "$source_sha"
    done
)
```

両方の検証が成功すると、期待したワークフローが署名し、記録されたソースコミットが公開タグのコミットと一致することを確認できる。
一覧は[GitHubの来歴証明](https://github.com/ak110/pytilpack/attestations)、PEP 740の公開証明はPyPIの各ファイル詳細で確認できる。

## extras一覧

| Extra | 対象モジュール | 直接依存パッケージ（バージョン指定を除く） |
| --- | --- | --- |
| `all` | 全モジュール | `azure-identity`、`babel`、`bleach`、`cryptography`、`defusedxml`、`fastapi`、`filelock`、`flask-login`、`flask`、`html5lib`、`hypercorn`、`markdown`、`msal`、`openai`、`pillow`、`pycryptodome`、`pydantic`、`pytest`、`pytest-asyncio`、`python-dotenv`、`pyyaml`、`quart-auth`、`quart`、`sqlalchemy[asyncio]`、`tabulate[widechars]`、`tiktoken`、`tinycss2`、`tqdm`、`uvicorn` |
| `babel` | `pytilpack.babel` | `babel` |
| `bleach` | `bleach` | `bleach` |
| `environ` | `pytilpack.environ` | `python-dotenv` |
| `fastapi` | `pytilpack.fastapi` | `defusedxml`、`fastapi`、`html5lib` |
| `flask` | `pytilpack.flask`、`pytilpack.flask_login` | `defusedxml`、`flask-login`、`flask`、`html5lib` |
| `htmlrag` | `pytilpack.htmlrag`（ベース依存で利用可能） | なし（後方互換用の空extra） |
| `logging` | `filelock`（pytilpack.loggingのmultiprocess_file_handler用。他の機能はベース依存で利用可能） | `filelock` |
| `markdown` | `pytilpack.markdown` | `bleach`、`markdown`、`tinycss2` |
| `mcp` | `pytilpack.cli.mcp`（ベース依存で利用可能） | なし（後方互換用の空extra） |
| `msal` | `pytilpack.msal` | `azure-identity`、`cryptography`、`msal` |
| `pycryptodome` | `pytilpack.pycrypto` | `pycryptodome` |
| `pydantic` | `pytilpack.pydantic` | `pydantic` |
| `pytest` | `pytilpack.pytest` | `pytest`、`pytest-asyncio` |
| `pyyaml` | `pytilpack.yaml` | `pyyaml` |
| `quart` | `pytilpack.quart`、`pytilpack.quart_auth` | `cryptography`、`defusedxml`、`html5lib`、`hypercorn`、`quart-auth`、`quart`、`uvicorn` |
| `sqlalchemy` | `pytilpack.sqlalchemy` | `sqlalchemy[asyncio]`、`tabulate[widechars]` |
| `tiktoken` | `pytilpack.tiktoken` | `openai`、`pillow`、`tiktoken` |
| `tqdm` | `pytilpack.tqdm` | `tqdm` |
| `web` | `pytilpack.web` | `html5lib` |

## 主な使い方

必要なモジュールだけをインポートする。
例えば、`pytilpack.jsonc` はextrasを追加せずに使える。
次の例では、コメント付きのJSONからタイムアウトの秒数を取り出す。

```python
import pytilpack.jsonc

settings = pytilpack.jsonc.loads('{"timeout": 30} // 秒')
print(settings["timeout"])
```

`30` と表示される。

一部はCLIもある。詳細は[CLIコマンド](cli.md)を参照。

### 常駐処理のログを調べる

`pytilpack.logging`の`stream_handler`、`file_handler`、`multiprocess_file_handler`に書式を指定しないと、時差付きの現地時刻、重大度、ロガー名、メッセージを出力する。
対象の時間帯から`WARNING`や`ERROR`を抽出し、ロガー名とメッセージごとに記録をまとめる。
以前の書式が必要なら`format="[%(levelname)-5s] %(message)s"`を指定する。
`exception_with_dedup`は例外の本文やトレースバックを出力しない。自分で渡す処理名やメッセージには秘匿値を含めない。
重複判定の履歴はプロセス内の全ロガーで共有し、自動では削除しない。
処理の区切りで履歴をすべて消すには、`pytilpack.logging.clear_exception_history()`を呼ぶ。

`pytilpack.logging.redact_secrets(text)`は、名前に`password`、`token`、`secret`、`api_key`を含む項目などの値を`[REDACTED]`に置き換える。
`passwd=abc`のように対象外の名前では値が残る。
JSONを文字列として別のJSONに埋め込む場合、対象は1段までなので、2段以上埋め込むときは最も内側のJSON文字列に先に`redact_secrets`を使う。

`pytilpack.healthcheck.run`はチェックに失敗すると、`pytilpack.healthcheck`に最初の失敗を`WARNING`、重複を抑えている間の同じ失敗を`INFO`で記録する。
ロガーとハンドラーの両方で`INFO`以上を保存し、チェック名と例外の種類ごとに失敗の合計を数える。
重複の判定には例外の本文も使うが、ログには残さない。表示が同じでも、原因が同じとは限らない。
結果の`checked`には時差付きの現地時刻が入る。
時差のない`now`を渡した場合は時差を補わない。
ヘルスチェックの結果に例外の詳細を含めたくない場合は`output_details=False`を指定する。

### プロキシの後ろでURLの前置きを使う

`pytilpack.flask.ProxyFix`と`pytilpack.quart.ProxyFix`はプロキシが送る`X-Forwarded-*`ヘッダーを要求へ反映する。
これらのヘッダーはクライアントも偽って送れるため、ヘッダーを付け直す信頼できるプロキシの後ろでだけ使い、信頼するプロキシの段数を`x_for`・`x_prefix`などで指定する。

`X-Forwarded-Prefix`の前置きはその要求の`SCRIPT_NAME`（Quartは`root_path`）にだけ反映し、`url_for`が前置き付きのURLを返す。
アプリの設定は変えないため、Cookieの`Path`は既定のまま（通常は`/`）になる。
Cookieの`Path`を前置きに合わせるには、`static_prefix="/app"`のように前置きを指定する。
起動時に`APPLICATION_ROOT`と`SESSION_COOKIE_PATH`（Flaskは`REMEMBER_COOKIE_PATH`、Quartは`QUART_AUTH_COOKIE_PATH`も）へ設定する。

前置きは次の2つのプロキシの構成で受ける。

- 前置きを取り除いて転送する（`/app/x`を`/x`として転送する。WerkzeugのProxyFixと同じ前提）。
- 前置きを付けたまま転送する（`/app/x`を`/app/x`として転送する）。

要求のパスが前置きと等しいか、前置きの後に`/`が続く時だけ、前置きを付けたまま転送されたものとみなす。
前置きが`/app`なら`/apple`は前置き付きとみなさない。

## モジュール一覧

APIの詳細は[ソースコード](https://github.com/ak110/pytilpack/tree/master/pytilpack)を読む。
`pytilpack.xxx`の実装は`pytilpack/xxx.py`または`pytilpack/xxx/`にある。

### Webフレームワーク

- `pytilpack.fastapi`
- `pytilpack.flask`
- `pytilpack.flask_login`
- `pytilpack.quart`: `EncryptedTransport`はブラウザとの通信をアプリケーション層でも暗号化するASGIミドルウェア（[使い方](encrypted-transport.md)）
- `pytilpack.quart_auth`

### データ処理・シリアライゼーション

- `pytilpack.csv`
- `pytilpack.dataclasses`
- `pytilpack.json`
- `pytilpack.jsonc`: JSONCの既存の値は`edit`で変更する。キーの追加には`add(text, path, key, value)`、削除には`remove(text, path, key)`を使う。`path`は親オブジェクトへのパスで、最上位なら`()`を渡す。
  既存キーの追加と存在しないキーの削除は`KeyError`、重複したキーの削除は`ValueError`になる
- `pytilpack.pydantic`
- `pytilpack.sqlalchemy`
- `pytilpack.yaml`

### セキュリティ・暗号

- `pytilpack.crypto`: 署名・トークン関連
- `pytilpack.msal`
- `pytilpack.pycrypto`: AES-GCM暗号化
- `pytilpack.secrets`: シークレットキー関連。Unixでは鍵ファイルを権限`0o600`で作る。
  Windowsではファイルのアクセス権（ACL）を設定しないため、保存先は`%LOCALAPPDATA%`配下などユーザー専用のディレクトリを選ぶ

### HTTP・Web

- `pytilpack.data_url`: データURL関連
- `pytilpack.healthcheck`: ヘルスチェック処理関連
- `pytilpack.htmlrag`: HtmlRAG関連
- `pytilpack.http`: HTTP関連
- `pytilpack.httpx`: HTTP 429の応答を指数バックオフ（`Retry-After`優先）で再送する。`RetryAsyncClient`は`request()`系メソッドに加えて`stream()`と`send()`も再送する。一度しか読めない本文（非同期ジェネレーターなど）は再送せず429の応答をそのまま返す
- `pytilpack.sse`: Server-Sent Events関連。`generator`で包んだ非同期ジェネレーターは、送る内容が`interval`秒（既定15秒）途切れるとコメント行（`: ping`）を送る。
  Quartは応答を既定の60秒（設定`RESPONSE_TIMEOUT`）で打ち切るため、
  [QuartのSSEのガイド](https://quart.palletsprojects.com/en/latest/how_to_guides/server_sent_events/)のとおり応答ごとに`timeout`を`None`にする。
  `ping`を送っていても、この打ち切りは避けられない

  ```python
  @pytilpack.sse.generator()
  async def events():
      yield pytilpack.sse.SSE(data="hello")

  @app.get("/events")
  async def sse_endpoint():
      response = await quart.make_response(
          events(), {"Content-Type": "text/event-stream", "Cache-Control": "no-cache"}
      )
      response.timeout = None
      return response
  ```

- `pytilpack.web`: Web関連

### 国際化・テキスト処理

- `pytilpack.babel`
- `pytilpack.base64`
- `pytilpack.i18n`: 国際化(i18n)関連（ベース依存で利用可能）。Babelを使う翻訳カタログ管理は`pytilpack.babel`を使う
- `pytilpack.markdown`
- `pytilpack.tiktoken`: 高精細画像の入力トークン数をタイル数から見積もる。
  [OpenAIの画像入力ガイド](https://developers.openai.com/api/docs/guides/images-vision#tile-based-image-tokenization)（2026-11-24参照）を基に、
  縦横比を保って2048px四方に収め、短辺が768pxを超える場合は768pxに縮めて長辺の端数を切り捨てる。
  この見積りでは最初の縮小で端数を残し、最終寸法を覆う512px四方のタイルを数える

### 非同期・並行処理

- `pytilpack.asyncio`: 実行中のイベントループから`pytilpack.asyncio.run`を呼ぶと、`coro`は別スレッドの新しいループで実行される。`coro`から親ループのリソース（SQLAlchemyの`AsyncEngine`、`asyncio.Queue`など）を参照しない
- `pytilpack.ratelimit`: レートリミッター
- `pytilpack.threading`
- `pytilpack.threadinga`: asyncio版スレッドユーティリティ

### ファイルシステム・OS

- `pytilpack.cache`: ファイルキャッシュ関連
- `pytilpack.fnctl`: Unix専用（`fcntl`を使う）
- `pytilpack.io`: IO関連のユーティリティ
- `pytilpack.pathlib`: `rename_noreplace(src, dst)`は同じディレクトリの一時ファイルを改名する。保存先が存在するときは両方を残して`FileExistsError`を送出する。Windowsと、`renameat2`の`RENAME_NOREPLACE`を使えるLinuxで利用できる
- `pytilpack.zipfile`: ZIPエントリ名復号、Zip Slip検証

### 開発・テスト支援

- `pytilpack.datetime`
- `pytilpack.environ`: 環境変数関連
- `pytilpack.functools`
- `pytilpack.importlib`
- `pytilpack.logging`
- `pytilpack.modelcheck`: 並行処理の全ての実行順序（`ThreadExplorer`）と状態遷移の全ての到達状態（`explore_states`）を、実際のコードを呼んで確かめる補助。対象のコードは共有資源への1手順の直前で`step()`、ロックの獲得で`acquire()`か`lock()`を呼ぶ。手順の実行後に`report_write(False)`で書込が無かったと報告すると、その手順を読取として扱って順序を減らす。巻き戻し先で選び直した手順の独立性を報告前の予定の操作で判定するには、`ThreadExplorer(backtrack_by="planned")`を指定する。`StepTimeoutError`を受けたら、時間切れした主体が差し替えた関数などへまだ触れうるため、同じプロセスで確認を続けずにプロセスを終えるか、隔離したプロセスで実行する
- `pytilpack.paginator`: 次のページがあるかは`page.has_next`、前のページがあるかは`page.has_prev`で確認する。
  SQLAlchemyの同期版の`paginate()`では、同じセッション内で`page = page.next()`または`page = page.prev()`と書いて移動先のページを受け取る。
  非同期版の`paginate()`と`apaginate()`では、次へ進むときは`page = await page.anext()`、前に戻るときは`page = await page.aprev()`と書く。
  現在の行だけを渡して作った`Paginator`では移動先の行を取得できないため、次のページがあれば`page.next_num`、前のページがあれば`page.prev_num`でページ番号を参照する
- `pytilpack.pytest`
- `pytilpack.python`
- `pytilpack.random`: 疑似乱数関連
- `pytilpack.tqdm`
- `pytilpack.typing`
- `pytilpack.validator`: バリデーション関連
