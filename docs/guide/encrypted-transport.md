---
description: Quartアプリの通信をアプリケーション層でも暗号化するEncryptedTransportの使い方。
# OGP画像の題名は空白でだけ改行されるため、1行に収まらない題名へ区切りを入れる
social:
  cards_layout_options:
    title: アプリケーション層の 暗号化
---

# アプリケーション層の暗号化（`pytilpack.quart.EncryptedTransport`）

`EncryptedTransport`はQuartアプリのブラウザとサーバーの間のリクエストとレスポンスを、HTTPSとは別にアプリケーション層でも暗号化するASGIミドルウェアである。
ブラウザ側はミドルウェアが配信するService Worker、サーバー側はミドルウェアが暗号化と復号を担うため、アプリのルーティング・テンプレート・fetch・フォームは変更しない。
例外は次の2つで、導入前に見直す。

- `download`属性のあるリンク（下の「ファイルのダウンロード」）
- 画面を離れる時の`navigator.sendBeacon`（下の「画面を離れる時の送信」）

暗号化の形式はChunked Oblivious HTTP Messages（draft-ietf-ohai-chunked-ohttp-08）の要求と応答で、中身の要求と応答はBinary HTTP（RFC 9292）で直列化する。
HPKEの組み合わせはDHKEM(P-256, HKDF-SHA256)、HKDF-SHA256、AES-128-GCMである。
ブラウザ側はWeb Crypto APIだけを使い、外部のJavaScriptライブラリを使わない。
応答は区切りごとに暗号化して送るため、SSE（`pytilpack.sse`など）も全体を溜めずに届く。

## 導入

`quart` extraで使える。

```python
import quart

import pytilpack.quart

app = quart.Quart(__name__)
app.secret_key = "..."  # 全ワーカーで同じ十分に長い乱数
app.asgi_app = pytilpack.quart.EncryptedTransport(app)
```

- 暗号化の鍵はアプリの`secret_key`から導く。
  Quartの`session`と同じく全ワーカーで同じ値を設定すれば、追加の保存先なしで全ワーカーが同じ鍵を使う。
  通常モードで`secret_key`が未設定なら、暗号化対象の最初の要求で設定を促す`RuntimeError`を送出する。
  解除モードでは、通常のパスへの要求と解除用Service Workerの配信に鍵は要らない。
  `secret_key`を変えると鍵も変わり、ブラウザ側は新しい鍵を取り直して要求を1回だけ再送する。
- ミドルウェアは、URLの前置き（`APPLICATION_ROOT`、`ProxyFix`の前置き）の直下に受付パス`__transport`を置く。
  Service Workerのスクリプトと鍵の設定もその下で配信する（例: 前置きが無ければ`/__transport`、`/app`なら`/app/__transport`）。
- 導入前に、アプリが使うCookieの`Path`が前置き（前置きが無ければ`/`）であることを確かめる（下の「Cookie」）。
- 導入前に、暗号化の対象のパスを指す`download`属性のあるリンクを探し、サーバーが保存を指示する形へ変える（下の「ファイルのダウンロード」）。
- 導入前に、画面を離れる時に`navigator.sendBeacon`で送る処理を探し、Service Workerへ渡す形へ変える（下の「画面を離れる時の送信」）。

### 対象外にするパス

外部のクライアント（ヘルスチェック、Webhook、APIクライアントなど）が使うパスは、`exclude_paths`で対象外にする。
対象外のパス（URLの前置きより後ろ）とその下のパスは、Service Workerもミドルウェアも素通しにするため、暗号化されない。
既定は空で、明示したパスだけが対象外になる。

```python
app.asgi_app = pytilpack.quart.EncryptedTransport(app, exclude_paths=["/healthz", "/webhooks"])
```

起動用ページ（Service Workerを準備する間と、準備できない時に出るページ）の表示中は、タブにアプリのファビコンが出ない。
ブラウザが自動で取得する`/favicon.ico`がService Workerを経由せず、ミドルウェアが403を返すためである。
ファビコンを出すには、ファビコンのパスを`exclude_paths`へ加える。
この場合、ファビコンの要求と応答は暗号化されない。

```python
app.asgi_app = pytilpack.quart.EncryptedTransport(app, exclude_paths=["/favicon.ico"])
```

### ファイルのダウンロード

暗号化の対象のパスのファイルを保存させるリンクには`download`属性を付けず、サーバーが応答に`Content-Disposition: attachment`を付ける。

```python
@app.route("/report")
async def report():
    return await quart.send_file("report.pdf", as_attachment=True)
```

暗号化の対象のパスを指す`download`属性のあるリンクは、ChromiumではService Workerを通らないため使えない。
ミドルウェアはこの要求に403を返し、ダウンロードは失敗する。
Service Workerを通すブラウザ（Firefoxで確かめている）では保存できるが、利用者のブラウザによって失敗するため使わない。
`exclude_paths`のパスと、画面のJavaScriptが作った`blob:`のURLを指すリンクでは、`download`属性を使える。

### 画面を離れる時の送信

画面を離れる時に計測や下書きなどを送る処理は、`navigator.sendBeacon`の代わりに、ミドルウェアのService Workerへ`postMessage`で渡す。
Chromiumでは、離れる時の`sendBeacon`が`true`を返しても、要求がService Workerに届く前に消えることがある。
`postMessage`で渡した送信は、画面が閉じた後もService Workerが暗号化して送る。

```javascript
function sendOnLeave(url, body, contentType) {
  const target = new URL(url, document.baseURI).href;
  const worker = navigator.serviceWorker?.controller;
  if (worker && new URL(worker.scriptURL).pathname.endsWith("/__transport/sw.js")) {
    worker.postMessage({ type: "pytilpack-transport-send", url: target, body, contentType });
  } else {
    navigator.sendBeacon(target, new Blob([body], { type: contentType }));
  }
}
```

次のように、画面が隠れる時に呼ぶ。

```javascript
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") {
    sendOnLeave("/api/draft", JSON.stringify({ text: document.querySelector("#draft").value }), "application/json");
  }
});
```

- 画面を制御しているService Workerがミドルウェアのもの（スクリプトのパスが`/__transport/sw.js`で終わる）でなければ、`sendBeacon`へ戻す。
  ミドルウェアを使わない環境や撤去した後も、同じコードで送れる。
- メッセージの項目は次の4つで、すべて指定する。
    - `type`: `"pytilpack-transport-send"`（固定）。
    - `url`: 自分のサーバーの送信先の絶対URL。
    - `body`: 本文（文字列か`ArrayBuffer`）。
    - `contentType`: 本文の`Content-Type`。
- 相対URLはService Workerのスクリプトを基準に解決されるため、上の例のように画面のURLを基準に絶対URLを組み立てる。
- 要求はPOSTで送る。Cookieは`sendBeacon`と同じく付くが、`Referer`は付かない。
- 結果は画面へ返さず、通信に失敗しても再送しない。
- `exclude_paths`のパス、スコープ（URLの前置き）の外、他のオリジンへの送信は暗号化しない。
  URLの前置きのあるアプリでは、前置きを含むURL（前置きが`/app`なら`/app/api/draft`）を渡す。
- この送り方に対応していないバージョンのpytilpackから更新した直後は、最初に開いた画面でService Workerの更新が終わるまで、渡した送信が捨てられる。

### 画面に戻った時に読み取り用の接続を空ける

スマートフォンなどで画面に戻った時、応答が途絶えた通信が接続を占めたままになることがある。
まず、`exclude_paths`に指定したヘルスチェックなどで、小さな応答が届くかを確かめる。
応答が届かず、読み取りを打ち切って接続を空けたい時に、画面から次の合図を送る。

```javascript
navigator.serviceWorker?.controller?.postMessage({ type: "pytilpack-transport-release-reads" });
```

合図を受け取ったService Workerは、その時点で通信中の暗号化したGETとHEADをすべて打ち切る。
同じService Workerを使う別のタブの要求や、受信中のSSEも対象になる。
POSTなどの書き込みは続く。
打ち切った読み取りは通常の通信失敗と同じ扱いになるため、画面側で失敗を受け取ってから必要な読み取りをやり直す。

### 打ち切った個別の読み取り用の接続を空ける

ブラウザは画面側で`AbortController.abort()`を呼んでもService Workerの上流通信を打ち切らないため、応答の遅い読み取りを打ち切って再送するとHTTP/1.1の接続枠が埋まることがある。
同じタブのSSEや別のタブの読み取りを中断せずに特定のGETまたはHEADだけを打ち切るには、要求へ`x-pytilpack-transport-request-id`ヘッダーで要求ごとに一意な文字列を付ける。
打ち切る時に、同じ値を`pytilpack-transport-release-read`メッセージの`requestId`へ渡す。

```javascript
const controller = new AbortController();
const requestId = crypto.randomUUID();
const response = fetch("/api/items", {
  headers: { "x-pytilpack-transport-request-id": requestId },
  signal: controller.signal,
});

// 打ち切る時
controller.abort();
navigator.serviceWorker?.controller?.postMessage({
  type: "pytilpack-transport-release-read",
  requestId,
});
```

- 対象は暗号化するGETとHEADのうち`requestId`が一致するものだけである。同じタブのSSEや別のタブの読み取り、POSTなどの更新系は打ち切らない。
- `exclude_paths`のパスやスコープ外など暗号化しない要求は合図の対象にならず、`x-pytilpack-transport-request-id`ヘッダーも取り除かない。暗号化する要求では、Service Workerが暗号化する前にこのヘッダーを取り除くため、アプリ側へは届かない。
- `requestId`を省略した場合や、空文字・文字列以外の値を渡した場合は何も打ち切らない。
- 解放の合図が`fetch`の開始より先にService Workerへ届いた場合や、元の要求が終わっていた場合も、その`requestId`を一定時間覚えて後続の同じ`requestId`のGETまたはHEADを上流へ送らずに中断する。要求を再送する時は毎回新しい`requestId`を付ける。

### `ProxyFix`との順序

`EncryptedTransport`で包んだ後に`ProxyFix`で包む（`ProxyFix`を外側にする）。
`ProxyFix`が設定した前置きの下で、Service Workerのスコープ・受付パス・起動用ページが動く。

```python
app.asgi_app = pytilpack.quart.EncryptedTransport(app)
app.asgi_app = pytilpack.quart.ProxyFix(app)
```

### プロキシが設定するヘッダー

アプリで利用者名や接続元IPを信頼する場合は、必ず信頼するプロキシを経由させ、利用者が送った該当ヘッダーをプロキシで上書きするか削除する。
`EncryptedTransport`は、`Forwarded`・`X-Forwarded-*`・`X-Real-IP`を受付パスのリクエストからだけアプリへ渡す。

受付パスのリクエスト（外側）と暗号化した中身（内側）の両方に同名のヘッダーがある時は、外側を優先する。
ただし、`Accept`・`Authorization`・`Accept-Language`・`Cache-Control`の4つは画面側の指定（内側）を優先する。
`proxy_headers`に指定した名前は、この4つであっても外側を優先し、外側に無い場合も内側からは渡さない。

認証プロキシが独自のヘッダーで利用者名を渡す場合は、その名前を`proxy_headers`に指定する。
プロキシが付ける`Authorization`をアプリが信頼する構成では、`Authorization`も`proxy_headers`へ指定する。
例えば次の設定では、プロキシが`X-Auth-User`を削除した場合も、暗号化した中身から同名のヘッダーを渡さない。

```python
app.asgi_app = pytilpack.quart.EncryptedTransport(app, proxy_headers=["X-Auth-User"])
app.asgi_app = pytilpack.quart.ProxyFix(app)
```

### アプリ独自のService Worker

1つのスコープに登録できるService Workerは1つだけである。
同じスコープへ自前のService Worker（Web Pushの`push`・`notificationclick`を処理するものなど）を持つアプリは、その処理をミドルウェアへ渡す。
渡し方は`service_worker_script`（内容）か`service_worker_script_file`（ファイルのパス。要求のたびに読む）である。
ミドルウェアは渡されたスクリプトを、配信するService Workerの本文の後ろへ組み込む。

```python
app.asgi_app = pytilpack.quart.EncryptedTransport(app, service_worker_script_file="static/push-worker.js")
```

- 取り込んだ処理の`push`・`notificationclick`などのイベントは動く。
  暗号化の対象の要求では、ミドルウェアの処理が先に応答するため、取り込んだ処理の`fetch`イベントの応答は使われない。
  先に応答したい時は`self.pytilpackTransport.setFetchHandler`を使う（下の「サーバーより先に応答する」）。
- 取り込んだ処理から自分のサーバーへ要求を送る時は、`fetch`の代わりに`self.pytilpackTransport.fetch`を使う（下の「取り込んだ処理からの要求」）。
- `importScripts`による取り込みは使わない。
  `importScripts`の取得はService Workerを経由しないため、ミドルウェアが拒否する（下の「保護の範囲」）。
- 導入後は`navigator.serviceWorker.register`による自前のスクリプトの登録をやめる。
  登録するとミドルウェアのService Workerが置き換わり、暗号化した通信が止まる。
  Push購読などで登録を使う処理は、`navigator.serviceWorker.ready`で得た登録を使う。
- 導入前に同じスコープへ別のスクリプトで登録していた端末では、最初のアクセスで同じ登録のスクリプトだけがミドルウェアのものへ置き換わる
  （登録自体は変わらないことをChromiumで確かめている）。
  Push APIの仕様では購読は登録に結び付くため、置き換え後も購読は残る。
  自動試験のブラウザでは購読を作れないため、購読が実際に残ることは確かめていない（確かめているのは、置き換えの前後で登録が同じであることと、取り込んだ処理へ`push`が届いて通知を出すこと）。
  移行後に`registration.pushManager.getSubscription()`が`null`を返したら購読し直す処理を入れておく。

#### 取り込んだ処理からの要求

Service Workerの中で`fetch`を呼んでも同じService Workerの`fetch`イベントは起きないため、その要求は暗号化されない。
暗号化が有効な時、ミドルウェアは対象外でないパスへの暗号化しない要求を403で拒否する。
取り込んだ処理から自分のサーバーへ要求を送る時は、`self.pytilpackTransport.fetch`を使う。
引数と戻り値は`fetch`と同じで、`Request`かURLと、要求の設定（`method`・`headers`・`body`・`redirect`・`signal`など）を受け取り、`Response`で解決する`Promise`を返す。

```javascript
self.addEventListener("pushsubscriptionchange", (event) => {
  event.waitUntil((async () => {
    const subscription = await self.registration.pushManager.subscribe(event.oldSubscription.options);
    await self.pytilpackTransport.fetch(new URL("api/push-subscription", self.registration.scope), {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(subscription),
    });
  })());
});
```

- 相対URLはService WorkerのスクリプトのURL（受付パスの下の`sw.js`）を基準に解決される。
  例の`api/push-subscription`をそのまま渡すと`/__transport/api/push-subscription`になるため、例のように`self.registration.scope`（URLの前置き）を基準にURLを組み立てる。
- 対象外のパス、スコープの外、他のオリジンへの要求は、`fetch`と同じく暗号化せずに送る。
- 鍵の変更とpytilpackの更新による形式のバージョンの不一致は、画面からの要求と同じく自動で再送する。
  リダイレクトも`redirect`の指定どおりに扱う。
- 通信の失敗は`TypeError`で拒否する（`fetch`のネットワークエラーと同じ）。更新系の要求が二重に実行されないよう、自動では再送しない。
- 要求の`Referer`は付けない（`referrer`へURLを明示した時と、下の「サーバーより先に応答する」の関数が受け取った`event.request`を渡した時だけ付ける）。
- 応答を読み終えるまでService Workerが止まらないよう、イベントの処理の中では`event.waitUntil`へ渡す。
- 解除モード（`uninstall=True`）では取り込んだ処理も読み込まれない。

#### サーバーより先に応答する

端末に控えた画面をサーバーの応答より先に出すなど、暗号化の対象の要求へアプリが先に応答したい時は、取り込んだ処理の最上位で`self.pytilpackTransport.setFetchHandler`に関数を登録する。
関数は要求ごとに`fetch`イベントを受け取り、`Response`を返すとそれが応答になる。
何も返さなければ、ミドルウェアが通常どおり暗号化してサーバーへ送る。どちらも`Promise`で返せる。

次の例は、控えた画面をすぐに出し、裏でサーバーから取り直して次回に備える。

```javascript
self.pytilpackTransport.setFetchHandler(async (event) => {
  const { request } = event;
  if (request.mode !== "navigate" || request.method !== "GET") return;
  const cache = await caches.open("pages");
  const cached = await cache.match(request);
  const latest = self.pytilpackTransport.fetch(request).then(async (response) => {
    if (response.ok) await cache.put(request, response.clone());
    return response;
  });
  event.waitUntil(latest.catch(() => {}));
  return cached ?? latest;
});
```

- 応答は`event.respondWith`ではなく戻り値で渡す。
- 登録できる関数は1つで、もう一度登録すると置き換わる。
- 控えた画面は復号した内容のまま端末に残る。ログインが要る画面を控える時は、ログアウトの応答を受け取った後に`caches.delete`で消す。
- 関数が失敗すると、GETとHEADはミドルウェアが通常どおりサーバーへ送る。
  POSTなどは、二重に実行されないよう送り直さず、通信の失敗として扱う。
- 本文のある要求を通常の処理へ渡す時は、`event.request.clone()`から本文を読む。
- `exclude_paths`のパスなど暗号化の対象外の要求と、ミドルウェアが拒否する別のサイトからの送信では呼ばれない。
  対象外の要求には、取り込んだ処理の通常の`fetch`イベントで応答できる。

### SharedWorkerとDedicated Worker

SharedWorkerの中からの同一オリジンへの要求（fetch、EventSource）も、ページからの要求と同じく暗号化した通信を通る（Chromiumで確かめている）。
SharedWorkerの要求がService Workerを経由しないブラウザでは、その要求は下の「経由しない要求」として拒否され、平文へは切り替わらない。
その場合はSharedWorkerの中の要求をページ側からの要求へ切り替える。
Dedicated Workerは確かめておらず、SharedWorkerと同じ扱いになるとは限らない。

## 保護の範囲

| 段階 | 守る | 守らない（外側に平文で出る） |
| --- | --- | --- |
| 最初のアクセス、強制再読み込みなどService Workerを経由しない画面遷移 | 応答（アプリへ渡さず、アプリの内容を含まない起動用ページだけを返す） | その要求のURL・クエリ・ヘッダー・Cookie・本文 |
| 暗号化した通信の確立後 | 要求のメソッド・パス・クエリ・アプリ向けヘッダー・本文、応答のステータス・ヘッダー（`Set-Cookie`を除く）・本文 | 接続先のホスト名、受付パス、Cookieと`Set-Cookie`、通信量と時刻 |
| Service Workerが使えない、または無効 | 応答（案内だけを返し、アプリの内容を返さない） | 案内を表示するまでの要求のURL・クエリ・ヘッダー・Cookie・本文 |

- Service Workerを経由しない要求のうち画面遷移以外は、アプリへ渡さずにアプリの内容を含まないエラー（403）を返す。
  経由しない要求の本文はサーバーに届いた後で捨てるだけで、送信自体は防げない。
- 起動用ページはService Workerを登録して同じURLを読み直す。読み直しが続く場合は止めて案内を表示し、平文の通信へは切り替えない。
- 暗号化した通信の確立後の要求は、受付パスへのPOSTになる。
  ミドルウェアは復号した内容を元の要求としてアプリへ渡すため、アプリから見たパス・クエリ・フォーム・JSON・ファイルは暗号化しない場合と同じになる。

## Cookie

Service WorkerはHttpOnlyのCookieを読み書きできないため、Cookieと`Set-Cookie`は暗号化せず、外側の通常のヘッダーのまま扱う。
ブラウザは外側の要求の送信先（受付パス）でCookieを選ぶため、受付パスへ届くCookieだけが使える。

- 使えるもの: `Path=/`か前置きのパスのCookie（Quartの`session`、`quart_auth`の既定。`ProxyFix`に`static_prefix`を指定して`SESSION_COOKIE_PATH`と`QUART_AUTH_COOKIE_PATH`へ前置きを設定する場合も含む）。
- `Path`を省いたCookie: 送られる範囲が元より広がらないよう、ミドルウェアは元の要求のパスから求めた既定のパス（RFC 6265 §5.1.4）を`Path`として明示して付ける。
  `/login`や`/app/login`への応答なら既定のパスは前置き（または`/`）になり、受付パスへ届く。
  `/account/login`への応答なら`Path=/account`になり、範囲は元のままだが受付パスへ届かない。
- 使えないもの: 受付パスを含まない狭い`Path`のCookie（上の既定のパスを含む）。
  ミドルウェアは応答にこれを見つけたら、Cookie名やパスを記録せずに警告する。

### 別のサイトからの要求

Service Workerは画面遷移の要求を自分のオリジンの要求として送り直すため、外側の要求には`SameSite=Lax`・`SameSite=Strict`のCookieも付く。
`SameSite`の代わりに、Service Workerは別のサイトの画面から送信されたフォームなど、GET・HEAD以外の画面遷移をアプリへ渡さず、403の画面を表示する。
ここでの別のサイトは、オリジンが異なる送信元を指す（同じドメインのサブドメインやポート違いも含む）。

外部のログイン画面からのPOSTの戻り（OpenID Connectの`form_post`、SAMLなど）を受けるパスは、`allow_cross_site_paths`で通す。
指定したパス（URLの前置きより後ろ）とその下のパスには`SameSite`のCookieが付いたまま届くため、アプリが`state`や署名などで要求を検証する。

```python
app.asgi_app = pytilpack.quart.EncryptedTransport(app, allow_cross_site_paths=["/auth/callback"])
```

アプリは要求の送信元を`Sec-Fetch-Site`で見分けられる。

| 要求 | アプリへ渡す`Sec-Fetch-Site` |
| --- | --- |
| 同じオリジンの画面からの画面遷移、`fetch`、画像など | `same-origin` |
| 別のオリジンの画面からの画面遷移 | `cross-site`（同じドメインのサブドメインからでも`same-site`にはしない） |
| 送信元が分からないGET（アドレスバーからの表示、送信元を隠した別のサイトからの遷移など） | なし |

別のサイトは送信元を隠して値をなしにできるため、値のないGETを安全とはみなせない。
更新の処理はGETで行わず、POSTなどで受ける。

`Referrer-Policy: no-referrer`の画面からの要求は、自分のサイトの画面からでも送信元を確かめられず、`cross-site`として扱う。
このため、画面に`no-referrer`を指定しているアプリでは、自分のフォームの送信も403になる。
フォームのある画面の指定を`strict-origin`などへ変えるか、送信先を`allow_cross_site_paths`へ加えてCSRFトークンなどで防ぐ。
FirefoxでRefererの送信を止めている利用者の送信も、同じ理由で403になる。

## Referer

Service Workerのスコープの外にある同じオリジンへの要求（ブラウザが自動で取得する`/favicon.ico`、前置きの外を指す画像やリンクなど）は、Service Workerを経由せずに平文で送られる。
この要求の`Referer`に暗号化した画面のURL（パスとクエリ）が載らないよう、Service Workerは組み立てる応答に`Referrer-Policy: strict-origin`を付ける。
外側の要求の`Referer`はオリジンだけになる。

暗号化した要求では、ミドルウェアは外側の`Referer`をアプリへ渡さず、Service Workerが封筒に入れた`Referer`を渡す。
アプリが応答で`Referrer-Policy`を指定しない場合、Service Workerはブラウザの既定（`strict-origin-when-cross-origin`）で同じオリジンへ送られる値（要求元の画面のURL）を封筒の`Referer`にする。
このため、アプリが受け取る`Referer`は暗号化しない場合と同じになる。

アプリが`Referrer-Policy`を指定した場合（応答のヘッダー、HTMLの`<meta name="referrer">`、要素の`referrerpolicy`属性、`fetch`の`referrerPolicy`）、Service Workerはその指定を上書きしない。

- スコープの外への要求の`Referer`もその指定に従う。
  同じオリジンへパスを送る指定にすると、スコープの外への要求に画面のパスとクエリが平文で出る。
  該当する指定は`same-origin`、`strict-origin-when-cross-origin`、`no-referrer-when-downgrade`、`origin-when-cross-origin`、`unsafe-url`である。
- 封筒に入れる`Referer`はブラウザがその指定で求めた値になる。
  ただし`strict-origin`を指定した場合は既定の場合と区別できないため、アプリが受け取る`Referer`は要求元の画面のURLになる。
- `fetch`の`referrer`で参照元を明示した要求も、指定の無い場合は要求元の画面のURLになる。

## リダイレクトと再送

- 画面遷移ではアドレスバーのURLがリダイレクト先へ変わり、fetchでは要求の`redirect`の指定どおりに振る舞う。
- Service Workerが自動で再送するのは、サーバーが「アプリへ渡していない」と明示して拒否した場合（鍵の変更、形式のバージョンの不一致）だけである。
  通信の失敗や応答の欠落では、更新系の要求が二重に実行されないよう再送せず、fetchにはエラー、画面遷移にはエラー画面を返す。
- 閉じた画面の読み取り（GET・HEAD）の応答が終わっていなければ、Service Workerは次の画面遷移の時に打ち切る。
  ブラウザは閉じた画面の通信をService Workerの中に残すため、放置すると同時接続の上限に達して画面を開けなくなる。
  読み込みの途中で閉じた画面の画面遷移は、開いている画面と区別できないブラウザがあるため、この時は打ち切らない。
  残った画面遷移が接続の上限を占めた時は、次の手順で打ち切る。
- 画面遷移の要求を送ってから5秒たっても応答が終わらない時は、サーバーへ小さな要求を送って応答を待つ。
  応答があれば画面の読み込みを待つ。5秒以内に応答がなく、画面も読み込み中なら、先に始まった読み取りを開いている画面の分も打ち切って接続を空ける。
  もう一度小さな要求を送り、それでも応答がなく読み込みが終わらなければエラー画面を返す。
  更新系の要求（フォームの送信による画面遷移を含む）は、結果が分からなくなるため打ち切らずに待つ。
- 暗号化の鍵の取得は5秒で打ち切り、1回だけやり直す。この取得はアプリに渡らない。
- pytilpackの更新で形式が変わった時も、上の明示された拒否から、Service Workerの更新と再送で利用を続けられる。

## 撤去の手順

受付パスが見つからない状態（404や接続失敗）は一時的な障害と区別できないため、Service Workerは撤去として扱わずエラー画面を返す。
起動用ページで再試行を促された場合も、URLが暗号化されずに送信される可能性がある。
エラー画面の「再読み込み」を押すと、Service Workerの登録を解除して同じURLを読み直す（読み直す時のURLは暗号化されない）。
ミドルウェアが動いていれば起動用ページから暗号化した通信を作り直し、撤去済みなら通常の表示に戻る。

撤去は次の順に行う。

1. `uninstall=True`（解除モード）で動かす。
   解除モードのミドルウェアは、残ったService Workerを自身の登録を解除するものへ更新させ、要求を平文のままアプリへ渡す。
   更新前のService Workerが送る受付パスへの要求も処理し続ける。
2. 受付パスへの要求がアクセスログに現れなくなったことを確かめてから、ミドルウェアを外す。
3. その後に再訪した端末は、エラー画面の「再読み込み」で通常の表示に戻る。

```python
app.asgi_app = pytilpack.quart.EncryptedTransport(app, uninstall=True)
```

## 限界

- Cookieは暗号化されず、受付パスを含まない狭い`Path`のCookieは使えない。
- アプリが`Referrer-Policy`で同じオリジンへパスを送る指定をした場合は、Service Workerのスコープの外への要求の`Referer`に画面のパスとクエリが出る（上の「Referer」）。
- 配信するHTML・JavaScript（起動用ページ、Service Worker）を通信の途中で書き換えられる場合は保護されない。
- 再送（リプレイ）の防止は行わない。
- 暗号化の対象のパスを指す`download`属性のあるリンクは使えない（上の「ファイルのダウンロード」）。
- WebSocketは対象外で、ミドルウェアは変更せずに通す。
- 暗号化した応答はブラウザのHTTPキャッシュに載らない。
  静的ファイルを対象外のパスにすれば通常のキャッシュが有効になるが、暗号化されなくなる。
- 要求の本文はService Worker内で全体を読んでから暗号化し、サーバー側も全体を復号してからアプリへ渡す。
  受け付ける大きさの上限はQuartの`MAX_CONTENT_LENGTH`に従い、超えた時は残りを受信せずに413を返して接続を閉じる。
  本文の受信はQuartの`BODY_TIMEOUT`（既定60秒）で打ち切り、受付パスへの要求には408を返して接続を閉じる。
