"use strict";
(() => {
  const VERSION = __PYTILPACK_TRANSPORT_VERSION__;
  const BASE = __PYTILPACK_TRANSPORT_BASE__;
  const SCOPE = __PYTILPACK_TRANSPORT_SCOPE__;
  const EXCLUDE = __PYTILPACK_TRANSPORT_EXCLUDE__;
  const ALLOW_CROSS_SITE = __PYTILPACK_TRANSPORT_ALLOW_CROSS_SITE__;
  const RESEND_MESSAGE = "pytilpack-transport-resend";
  const ABORT_MESSAGE = "pytilpack-transport-abort";
  const SEND_MESSAGE = "pytilpack-transport-send";
  const RELEASE_READS_MESSAGE = "pytilpack-transport-release-reads";
  const RELEASE_READ_MESSAGE = "pytilpack-transport-release-read";
  const REQUEST_ID_HEADER = "x-pytilpack-transport-request-id";
  const RELEASED_ID_TTL = 30000;
  const RELEASED_ID_LIMIT = 100;
  const RELEASED = Symbol("pytilpack-transport-released");
  const REFERRER_POLICY = "strict-origin";
  const KEM_P256 = 0x0010;
  const KDF_HKDF_SHA256 = 0x0001;
  const AEAD_AES_128_GCM = 0x0001;
  const CHUNK_SIZE = 65536;
  const NULL_BODY_STATUS = new Set([101, 103, 204, 205, 304]);
  const REDIRECT_STATUS = new Set([301, 302, 303, 307, 308]);
  const encoder = new TextEncoder();
  const EMPTY = new Uint8Array(0);
  const FINAL = encoder.encode("final");
  const subtle = self.crypto.subtle;

  class TransportError extends Error {}
  class Rejected extends TransportError {
    constructor(reason) {
      super(`rejected: ${reason}`);
      this.reason = reason;
    }
  }

  function concat(...parts) {
    let length = 0;
    for (const part of parts) length += part.length;
    const out = new Uint8Array(length);
    let offset = 0;
    for (const part of parts) {
      out.set(part, offset);
      offset += part.length;
    }
    return out;
  }

  function i2osp(value, length) {
    const out = new Uint8Array(length);
    let rest = value;
    for (let i = length - 1; i >= 0 && rest > 0; i--) {
      out[i] = rest % 256;
      rest = Math.floor(rest / 256);
    }
    return out;
  }

  function xor(a, b) {
    return a.map((value, i) => value ^ b[i]);
  }

  function encodeVarint(value) {
    if (value < 0x40) return Uint8Array.of(value);
    if (value < 0x4000) return Uint8Array.of(0x40 | (value >> 8), value & 0xff);
    if (value < 0x40000000) return i2osp(value + 0x80000000, 4);
    const out = i2osp(value, 8);
    out[0] |= 0xc0;
    return out;
  }

  function base64UrlDecode(text) {
    const base64 = text.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((text.length + 3) % 4);
    return Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  }


  async function hmac(key, data) {
    const cryptoKey = await subtle.importKey("raw", key.length ? key : new Uint8Array(32), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
    return new Uint8Array(await subtle.sign("HMAC", cryptoKey, data));
  }

  const extract = (salt, ikm) => hmac(salt, ikm);

  async function expand(prk, info, length) {
    let out = EMPTY;
    let block = EMPTY;
    for (let counter = 1; out.length < length; counter++) {
      block = await hmac(prk, concat(block, info, Uint8Array.of(counter)));
      out = concat(out, block);
    }
    return out.slice(0, length);
  }

  const HPKE_V1 = encoder.encode("HPKE-v1");
  const KEM_SUITE_ID = concat(encoder.encode("KEM"), i2osp(KEM_P256, 2));
  const HPKE_SUITE_ID = concat(encoder.encode("HPKE"), i2osp(KEM_P256, 2), i2osp(KDF_HKDF_SHA256, 2), i2osp(AEAD_AES_128_GCM, 2));

  const labeledExtract = (suiteId, salt, label, ikm) => extract(salt, concat(HPKE_V1, suiteId, encoder.encode(label), ikm));
  const labeledExpand = (suiteId, prk, label, info, length) =>
    expand(prk, concat(i2osp(length, 2), HPKE_V1, suiteId, encoder.encode(label), info), length);

  const aesKey = (raw) => subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);

  async function aeadSeal(key, nonce, aad, plaintext) {
    return new Uint8Array(await subtle.encrypt({ name: "AES-GCM", iv: nonce, additionalData: aad }, key, plaintext));
  }

  async function aeadOpen(key, nonce, aad, ciphertext) {
    try {
      return new Uint8Array(await subtle.decrypt({ name: "AES-GCM", iv: nonce, additionalData: aad }, key, ciphertext));
    } catch {
      throw new TransportError("decryption failed");
    }
  }

  async function setupSender(config) {
    const header = concat(Uint8Array.of(config.keyId), i2osp(KEM_P256, 2), i2osp(KDF_HKDF_SHA256, 2), i2osp(AEAD_AES_128_GCM, 2));
    const info = concat(encoder.encode("message/bhttp chunked request"), Uint8Array.of(0), header);
    const ephemeral = await subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"]);
    const enc = new Uint8Array(await subtle.exportKey("raw", ephemeral.publicKey));
    const recipient = await subtle.importKey("raw", config.publicKey, { name: "ECDH", namedCurve: "P-256" }, false, []);
    const dh = new Uint8Array(await subtle.deriveBits({ name: "ECDH", public: recipient }, ephemeral.privateKey, 256));
    const eaePrk = await labeledExtract(KEM_SUITE_ID, EMPTY, "eae_prk", dh);
    const sharedSecret = await labeledExpand(KEM_SUITE_ID, eaePrk, "shared_secret", concat(enc, config.publicKey), 32);
    const pskIdHash = await labeledExtract(HPKE_SUITE_ID, EMPTY, "psk_id_hash", EMPTY);
    const infoHash = await labeledExtract(HPKE_SUITE_ID, EMPTY, "info_hash", info);
    const context = concat(Uint8Array.of(0), pskIdHash, infoHash);
    const secret = await labeledExtract(HPKE_SUITE_ID, sharedSecret, "secret", EMPTY);
    const key = await aesKey(await labeledExpand(HPKE_SUITE_ID, secret, "key", context, 16));
    const baseNonce = await labeledExpand(HPKE_SUITE_ID, secret, "base_nonce", context, 12);
    const exporterSecret = await labeledExpand(HPKE_SUITE_ID, secret, "exp", context, 32);
    let seq = 0;
    return {
      header: concat(header, enc),
      enc,
      async seal(aad, plaintext) {
        const ciphertext = await aeadSeal(key, xor(baseNonce, i2osp(seq, 12)), aad, plaintext);
        seq++;
        return ciphertext;
      },
      exportSecret: (label, length) => labeledExpand(HPKE_SUITE_ID, exporterSecret, "sec", encoder.encode(label), length),
    };
  }


  const CONFIG_TIMEOUT = 5000;
  let configPromise = null;

  function requestConfig() {
    return fetch(`${BASE}/config`, { cache: "no-store", credentials: "same-origin", signal: AbortSignal.timeout(CONFIG_TIMEOUT) });
  }

  async function readConfig() {
    const response = await requestConfig();
    if (!response.ok) throw new TransportError(`config: HTTP ${response.status}`);
    return response.json();
  }

  function loadConfig(force) {
    if (!configPromise || force) {
      const promise = (async () => {
        const config = await readConfig().catch((error) => {
          if (error instanceof TransportError || error instanceof SyntaxError) throw error;
          return readConfig();
        });
        if (config.kem_id !== KEM_P256 || config.kdf_id !== KDF_HKDF_SHA256 || config.aead_id !== AEAD_AES_128_GCM) {
          throw new TransportError("unsupported key configuration");
        }
        return { keyId: config.key_id, publicKey: base64UrlDecode(config.public_key) };
      })();
      promise.catch(() => {
        if (configPromise === promise) configPromise = null;
      });
      configPromise = promise;
    }
    return configPromise;
  }


  function encodeString(bytes) {
    return concat(encodeVarint(bytes.length), bytes);
  }

  function encodeRequest(request) {
    const url = new URL(request.url);
    const fields = concat(
      ...request.headers.map(([name, value]) => concat(encodeString(encoder.encode(name.toLowerCase())), encodeString(encoder.encode(value)))),
    );
    return concat(
      encodeVarint(0),
      encodeString(encoder.encode(request.method)),
      encodeString(encoder.encode(url.protocol.slice(0, -1))),
      encodeString(encoder.encode(url.host)),
      encodeString(encoder.encode(url.pathname + url.search)),
      encodeString(fields),
      encodeString(request.body || EMPTY),
      encodeVarint(0),
    );
  }

  class ByteQueue {
    constructor(iterator) {
      this.iterator = iterator;
      this.parts = [];
      this.length = 0;
      this.done = false;
    }

    async fill() {
      if (this.done) return false;
      const { value, done } = await this.iterator.next();
      if (done) {
        this.done = true;
        return false;
      }
      if (value.length) {
        this.parts.push(value);
        this.length += value.length;
      }
      return true;
    }

    async read(length) {
      while (this.length < length) {
        if (!(await this.fill())) throw new TransportError("message truncated");
      }
      this.length -= length;
      const pieces = [];
      for (let rest = length; rest > 0; ) {
        const part = this.parts[0];
        const piece = part.subarray(0, rest);
        pieces.push(piece);
        rest -= piece.length;
        if (piece.length === part.length) this.parts.shift();
        else this.parts[0] = part.subarray(piece.length);
      }
      return concat(...pieces);
    }

    async varint() {
      const first = (await this.read(1))[0];
      let value = first & 0x3f;
      for (const byte of await this.read((1 << (first >> 6)) - 1)) value = value * 256 + byte;
      return value;
    }

    async readToEnd() {
      while (await this.fill());
      const out = concat(...this.parts);
      this.parts = [];
      this.length = 0;
      return out;
    }
  }

  async function* readStream(stream) {
    const reader = stream.getReader();
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) return;
        yield value;
      }
    } finally {
      reader.releaseLock();
    }
  }

  async function* openResponseChunks(stream, sender) {
    const queue = new ByteQueue(readStream(stream));
    const responseNonce = await queue.read(16);
    const secret = await sender.exportSecret("message/bhttp chunked response", 16);
    const prk = await extract(concat(sender.enc, responseNonce), secret);
    const key = await aesKey(await expand(prk, encoder.encode("key"), 16));
    const baseNonce = await expand(prk, encoder.encode("nonce"), 12);
    for (let counter = 0; ; counter++) {
      const length = await queue.varint();
      const nonce = xor(baseNonce, i2osp(counter, 12));
      if (length === 0) {
        yield await aeadOpen(key, nonce, FINAL, await queue.readToEnd());
        return;
      }
      const plaintext = await aeadOpen(key, nonce, EMPTY, await queue.read(length));
      if (!plaintext.length) throw new TransportError("empty chunk");
      yield plaintext;
    }
  }

  async function readFields(queue) {
    const decoder = new TextDecoder();
    const fields = [];
    for (;;) {
      const nameLength = await queue.varint();
      if (nameLength === 0) return fields;
      const name = decoder.decode(await queue.read(nameLength));
      fields.push([name, decoder.decode(await queue.read(await queue.varint()))]);
    }
  }

  async function parseResponse(chunks, abort, finish) {
    const queue = new ByteQueue(chunks);
    if ((await queue.varint()) !== 3) throw new TransportError("unexpected response framing");
    let status;
    let headers;
    do {
      status = await queue.varint();
      headers = await readFields(queue);
    } while (status >= 100 && status < 200);
    const body = new ReadableStream({
      async pull(controller) {
        try {
          const length = await queue.varint();
          if (length) {
            controller.enqueue(await queue.read(length));
            return;
          }
          await readFields(queue);
          if ((await queue.readToEnd()).some((byte) => byte !== 0)) throw new TransportError("trailing data");
          finish();
          controller.close();
        } catch (error) {
          abort.abort();
          controller.error(error);
        }
      },
      cancel() {
        abort.abort();
      },
    });
    return { status, headers, body };
  }


  const NAVIGATION_WAIT = 5000;

  // pyfltr: allow-comment ブラウザは、画面を閉じてもService Workerの通信を打ち切らない。
  // pyfltr: allow-comment 応答の来ない通信がHTTP/1.1の同時接続の上限（1サーバーあたり6本）を占めると次の画面遷移を送れないため、依頼した画面を記録して打ち切る。
  const inflight = new Set();
  const pendingReads = new Set();
  const releasedIds = new Map();
  const releasedRequests = new WeakSet();
  let requestCount = 0;

  const isRead = (request) => request.method === "GET" || request.method === "HEAD";

  function readRequestId(request) {
    const value = request.headers.get(REQUEST_ID_HEADER);
    return value || null;
  }

  function rememberReleasedId(requestId) {
    const existing = releasedIds.get(requestId);
    if (existing !== undefined) {
      clearTimeout(existing);
      releasedIds.delete(requestId);
    }
    const timer = setTimeout(() => releasedIds.delete(requestId), RELEASED_ID_TTL);
    releasedIds.set(requestId, timer);
    while (releasedIds.size > RELEASED_ID_LIMIT) {
      const [oldestId, oldestTimer] = releasedIds.entries().next().value;
      clearTimeout(oldestTimer);
      releasedIds.delete(oldestId);
    }
  }

  function consumeReleasedId(requestId) {
    const timer = releasedIds.get(requestId);
    if (timer === undefined) return false;
    clearTimeout(timer);
    releasedIds.delete(requestId);
    return true;
  }

  function trackPendingRead(method, clientId, order, requestId, signal) {
    if (!isRead({ method })) return { requestId: null, signal, released: () => false, cleanup: () => {} };
    const releaseAbort = new AbortController();
    if (requestId && consumeReleasedId(requestId)) releaseAbort.abort(RELEASED);
    const entry = { request: { method, clientId, order, requestId }, abort: releaseAbort };
    pendingReads.add(entry);
    const combined = signal ? AbortSignal.any([signal, releaseAbort.signal]) : releaseAbort.signal;
    return {
      requestId,
      signal: combined,
      released: () => releaseAbort.signal.aborted,
      cleanup() {
        pendingReads.delete(entry);
      },
    };
  }

  // pyfltr: allow-comment 更新系の要求は、結果が分からなくなるため打ち切らない。
  function releaseReads(matches) {
    let matched = false;
    for (const entry of [...inflight]) {
      if (isRead(entry.request) && matches(entry.request)) {
        matched = true;
        entry.abort.abort(RELEASED);
      }
    }
    for (const entry of [...pendingReads]) {
      if (matches(entry.request)) {
        matched = true;
        entry.abort.abort(RELEASED);
      }
    }
    return matched;
  }

  // pyfltr: allow-comment 画面遷移の要求は対象にしない。Firefoxのclients.getは、読み込み中の画面と閉じた画面を区別しない。
  async function releaseClosedClients() {
    const ids = new Set([...inflight].map((entry) => entry.request.clientId).filter(Boolean));
    await Promise.all(
      [...ids].map(async (id) => {
        if (!(await self.clients.get(id))) releaseReads((request) => request.clientId === id);
      }),
    );
  }

  async function reachable() {
    try {
      await requestConfig();
      return true;
    } catch {
      return false;
    }
  }

  // pyfltr: allow-comment 応答が遅いだけの画面を打ち切らないよう、小さな応答も届かない時だけ接続を空ける。
  // pyfltr: allow-comment 読み込みの途中で閉じた画面の見守りも残るため、後から始まった画面を打ち切らないよう、先に始まった読み取りに限る。
  async function watchNavigation(entry) {
    await new Promise((resolve) => setTimeout(resolve, NAVIGATION_WAIT));
    if (!inflight.has(entry) || (await reachable()) || !inflight.has(entry)) return;
    releaseReads((other) => other.order < entry.request.order);
    if (inflight.has(entry) && !(await reachable()) && inflight.has(entry) && isRead(entry.request)) entry.abort.abort();
  }

  async function transport(request, config, signal) {
    const sender = await setupSender(config);
    const plaintext = encodeRequest(request);
    const parts = [sender.header];
    for (let offset = 0; offset < plaintext.length; offset += CHUNK_SIZE) {
      const sealed = await sender.seal(EMPTY, plaintext.subarray(offset, offset + CHUNK_SIZE));
      parts.push(encodeVarint(sealed.length), sealed);
    }
    parts.push(Uint8Array.of(0), await sender.seal(FINAL, EMPTY));
    if (signal && signal.aborted) throw signal.reason;
    const abort = new AbortController();
    const entry = { request, abort };
    const onAbort = () => abort.abort();
    const finish = () => {
      inflight.delete(entry);
      if (signal) signal.removeEventListener("abort", onAbort);
    };
    abort.signal.addEventListener("abort", finish);
    if (signal) signal.addEventListener("abort", onAbort);
    inflight.add(entry);
    if (request.mode === "navigate") void watchNavigation(entry);
    try {
      const response = await fetch(BASE, {
        method: "POST",
        body: concat(...parts),
        headers: { "content-type": "message/ohttp-chunked-req", "x-transport-version": VERSION },
        credentials: "same-origin",
        cache: "no-store",
        redirect: "error",
        signal: abort.signal,
      });
      const reject = response.headers.get("x-transport-reject");
      if (reject) throw new Rejected(reject);
      if (response.status !== 200 || response.headers.get("content-type") !== "message/ohttp-chunked-res") {
        throw new TransportError(`transport: HTTP ${response.status}`);
      }
      return await parseResponse(openResponseChunks(response.body, sender), abort, finish);
    } catch (error) {
      abort.abort();
      throw error;
    }
  }

  async function send(request, allowResend, signal) {
    try {
      return await transport(request, await loadConfig(false), signal);
    } catch (error) {
      if (!(error instanceof Rejected)) throw error;
      if (error.reason === "key") return transport(request, await loadConfig(true), signal);
      if (error.reason === "version" && allowResend) return resendWithUpdatedWorker(request, signal);
      throw error;
    }
  }

  function headerValue(headers, name) {
    const found = headers.find(([key]) => key === name);
    return found ? found[1] : null;
  }

  async function exchange(request, allowResend, signal) {
    let current = request;
    for (let i = 0; i < 20; i++) {
      const response = await send(current, allowResend, signal);
      const location = headerValue(response.headers || [], "location");
      if (response.passthrough || !REDIRECT_STATUS.has(response.status) || !location) return response;
      if (current.mode === "navigate" || current.redirect === "manual") return response;
      if (current.redirect === "error") throw new TransportError("redirect not allowed");
      response.body.cancel().catch(() => {});
      const next = new URL(location, current.url);
      const toGet = response.status === 303 || ((response.status === 301 || response.status === 302) && current.method === "POST");
      current = {
        ...current,
        url: next.href,
        method: toGet ? "GET" : current.method,
        body: toGet ? null : current.body,
        headers: toGet ? current.headers.filter(([name]) => !name.toLowerCase().startsWith("content-")) : current.headers,
      };
      if (!shouldHandle(current)) {
        // pyfltr: allow-comment バージョン更新の前のWorkerも読むため、passthroughはURLの文字列のまま保つ。
        const { method, headers, body } = current;
        return { passthrough: next.href, init: next.origin === self.location.origin ? { method, headers, body } : {} };
      }
    }
    throw new TransportError("too many redirects");
  }


  function updatedWorker() {
    const registration = self.registration;
    const ready = (worker) => worker && worker !== self.serviceWorker && ["installed", "activating", "activated"].includes(worker.state);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new TransportError("worker update timed out")), 30000);
      const check = () => {
        const worker = [registration.waiting, registration.active].find(ready);
        if (worker) {
          clearTimeout(timer);
          resolve(worker);
          return true;
        }
        return false;
      };
      if (check()) return;
      const candidate = registration.installing;
      if (!candidate) {
        clearTimeout(timer);
        reject(new TransportError("no updated worker"));
        return;
      }
      candidate.addEventListener("statechange", () => {
        if (check()) return;
        if (candidate.state === "redundant") {
          clearTimeout(timer);
          reject(new TransportError("updated worker became redundant"));
        }
      });
    });
  }

  async function resendWithUpdatedWorker(request, signal) {
    await self.registration.update();
    const worker = await updatedWorker();
    if (signal && signal.aborted) throw signal.reason;
    const channel = new MessageChannel();
    let onAbort;
    const finish = () => {
      if (signal) signal.removeEventListener("abort", onAbort);
    };
    const reply = new Promise((resolve, reject) => {
      channel.port1.onmessage = (event) => resolve(event.data);
      onAbort = () => {
        channel.port1.postMessage({ type: ABORT_MESSAGE });
        reject(signal.reason);
      };
      if (signal) signal.addEventListener("abort", onAbort, { once: true });
    });
    worker.postMessage({ type: RESEND_MESSAGE, request }, [channel.port2]);
    const data = await reply;
    if (!data.body) finish();
    if (data.error) throw new TransportError(data.error);
    if (data.passthrough) return { passthrough: data.passthrough, init: data.init };
    // pyfltr: allow-comment 本文が届く間の中断も新しいWorkerへ伝えるため、本文が終わってからリスナーを外す。
    const relay = new TransformStream();
    data.body.pipeTo(relay.writable).catch(() => {}).finally(finish);
    return { status: data.status, headers: data.headers, body: relay.readable };
  }

  self.addEventListener("message", (event) => {
    const data = event.data;
    if (!data || data.type !== RESEND_MESSAGE || !event.ports[0]) return;
    const port = event.ports[0];
    const abort = new AbortController();
    port.onmessage = (message) => {
      if (message.data && message.data.type === ABORT_MESSAGE) abort.abort();
    };
    event.waitUntil(
      (async () => {
        const order = ++requestCount;
        data.request.order = order;
        const pending = trackPendingRead(
          data.request.method,
          data.request.clientId ?? null,
          order,
          data.request.requestId ?? null,
          abort.signal,
        );
        try {
          if (pending.signal && pending.signal.aborted) throw pending.signal.reason;
          const response = await exchange(data.request, false, pending.signal);
          if (response.passthrough) {
            port.postMessage({ passthrough: response.passthrough, init: response.init });
            return;
          }
          let finish;
          const finished = new Promise((resolve) => {
            finish = resolve;
          });
          const relay = new TransformStream({ flush: () => finish() });
          response.body.pipeTo(relay.writable).catch(() => finish());
          port.postMessage({ status: response.status, headers: response.headers, body: relay.readable }, [relay.readable]);
          await finished;
        } catch (error) {
          port.postMessage({ error: String(error) });
        } finally {
          pending.cleanup();
        }
      })(),
    );
  });


  function pathMatches(base, path) {
    return path === base || (path.startsWith(base) && (base.endsWith("/") || path[base.length] === "/"));
  }

  function shouldHandle(request) {
    const url = new URL(request.url);
    if (url.origin !== self.location.origin || !url.pathname.startsWith(SCOPE)) return false;
    if (pathMatches(BASE, url.pathname)) return false;
    return !EXCLUDE.some((path) => pathMatches(path, url.pathname));
  }

  function toResponse(response, request, signal) {
    if (response.passthrough) return fetch(response.passthrough, { ...response.init, signal });
    const location = headerValue(response.headers, "location");
    if (REDIRECT_STATUS.has(response.status) && location && (request.mode === "navigate" || request.redirect === "manual")) {
      response.body.cancel().catch(() => {});
      return Response.redirect(new URL(location, request.url).href, response.status);
    }
    const headers = new Headers();
    for (const [name, value] of response.headers) {
      try {
        headers.append(name, value);
      } catch {
      }
    }
    if (!headers.has("referrer-policy")) headers.set("referrer-policy", REFERRER_POLICY);
    const nullBody = NULL_BODY_STATUS.has(response.status) || request.method === "HEAD";
    if (nullBody) response.body.pipeTo(new WritableStream()).catch(() => {});
    return new Response(nullBody ? null : response.body, { status: response.status, headers });
  }

  // pyfltr: allow-comment bootstrap.htmlが読み直しの繰り返しを数える記録のキーと同じ値にする。
  // pyfltr: allow-comment 利用者が押した再読み込みは繰り返しに数えないよう、押した時に記録を消す。
  const BOOTSTRAP_KEY = "pytilpack-transport-bootstrap";

  const isJapanese = () => (self.navigator.language || "").startsWith("ja");

  function htmlPage(status, title, message, extra, headers) {
    const html = `<!doctype html><html lang="${isJapanese() ? "ja" : "en"}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${title}</title></head><body><p>${message}</p>${extra}</body></html>`;
    return new Response(html, { status, headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store", ...headers } });
  }

  function crossSitePage() {
    const ja = isJapanese();
    const title = ja ? "送信を受け付けませんでした" : "This submission was not accepted";
    const message = ja
      ? "送信を受け付けませんでした。このサイトのページを開いて、操作をやり直してください。繰り返す場合は、サイトの管理者に連絡してください。"
      : "Your submission was not accepted. Open a page on this site and try again. If this keeps happening, contact the site administrator.";
    return htmlPage(403, title, message, "", {});
  }

  // pyfltr: allow-comment 再読み込みは自分の画面からの要求になるため、別サイトからの要求だった時は送信元を隠し、読み直した後もfetchSiteが別サイトと判定できるようにする。
  function errorPage(site) {
    const ja = isJapanese();
    const title = ja ? "ページを表示できません" : "This page cannot be displayed";
    const message = ja
      ? "サーバーと通信できませんでした。［再読み込み］を押すと、接続をやり直します。"
      : "Could not communicate with the server. Press Reload to connect again.";
    const label = ja ? "再読み込み" : "Reload";
    const scope = JSON.stringify(SCOPE).replace(/</g, "\\u003c");
    const extra = `<button id="pytilpack-transport-reload" type="button" style="font:inherit;min-height:44px">${label}</button><script>
document.getElementById("pytilpack-transport-reload").addEventListener("click", async () => {
  const registration = await navigator.serviceWorker.getRegistration(${scope});
  if (registration) await registration.unregister();
  try {
    sessionStorage.removeItem("${BOOTSTRAP_KEY}");
  } catch {
  }
  location.reload();
});
</script>`;
    return htmlPage(503, title, message, extra, site === "cross-site" ? { "referrer-policy": "no-referrer" } : {});
  }

  const isOwnUrl = (url) => new URL(url).origin === self.location.origin;

  // pyfltr: allow-comment アプリの別サイト対策が働くよう、暗号化しない場合にブラウザが付けるSec-Fetch-Siteの代わりを求める。
  // pyfltr: allow-comment Firefoxは画面遷移のOriginをService Workerへ渡さないため、Refererでも見分ける。
  // pyfltr: allow-comment event.clientIdは送信元ではなく遷移する側の画面を指すことがあるため、送信元の判定に使わない。
  function fetchSite(request) {
    if (request.mode !== "navigate") return "same-origin";
    const origin = request.headers.get("origin");
    if (origin !== null) return origin === self.location.origin ? "same-origin" : "cross-site";
    if (request.referrer) return isOwnUrl(request.referrer) ? "same-origin" : "cross-site";
    // pyfltr: allow-comment アドレスバーからの表示は別サイトと断定できないため、値を渡さない。送信元が隠された要求は別サイトとして扱う。
    const hidden = request.referrerPolicy === "no-referrer" || request.referrerPolicy === "same-origin";
    return hidden || !isRead(request) ? "cross-site" : null;
  }

  function isBlocked(request, site) {
    if (site !== "cross-site" || isRead(request)) return false;
    const { pathname } = new URL(request.url);
    return !ALLOW_CROSS_SITE.some((path) => pathMatches(path, pathname));
  }

  function innerHeaders(request, referrer, site) {
    const headers = [...request.headers].filter(([name]) => name.toLowerCase() !== REQUEST_ID_HEADER);
    if (referrer) headers.push(["referer", referrer]);
    if (site) headers.push(["sec-fetch-site", site]);
    return headers;
  }

  async function originalReferrer(event) {
    const request = event.request;
    if (request.referrerPolicy !== REFERRER_POLICY || !request.referrer || !event.clientId) return request.referrer;
    if (!isOwnUrl(request.referrer)) return request.referrer;
    const client = await self.clients.get(event.clientId);
    if (!client) return request.referrer;
    const url = new URL(client.url);
    url.hash = "";
    url.username = "";
    url.password = "";
    return url.href;
  }

  function failure(request) {
    return request.mode === "navigate" ? errorPage(fetchSite(request)) : Response.error();
  }

  let fetchHandler = null;
  // pyfltr: allow-comment 登録された処理を待つ間に要求元の画面が閉じても参照元を求められるよう、待つ前に求め始める。
  const referrers = new WeakMap();

  function setFetchHandler(handler) {
    if (typeof handler !== "function") throw new TypeError("pytilpack transport: fetch handler must be a function");
    fetchHandler = handler;
  }

  async function respond(event) {
    const request = event.request;
    if (isBlocked(request, fetchSite(request))) {
      console.warn("pytilpack transport: cross-site submission blocked (see allow_cross_site_paths)");
      return crossSitePage();
    }
    if (request.mode === "navigate") void releaseClosedClients();
    if (fetchHandler) {
      try {
        referrers.set(request, originalReferrer(event));
        const response = await fetchHandler(event);
        if (response) return response;
        if (releasedRequests.has(request)) return failure(request);
      } catch (error) {
        if (releasedRequests.has(request) || Boolean(error && error[RELEASED])) return failure(request);
        console.error("pytilpack transport: fetch handler failed", error);
        // pyfltr: allow-comment 登録された処理が送信した後に失敗した場合があるため、更新系の要求は送り直さない。
        if (!isRead(request)) return failure(request);
      }
    }
    return respondFromServer(event);
  }

  async function respondFromServer(event) {
    const request = event.request;
    const order = ++requestCount;
    const pending = trackPendingRead(request.method, event.clientId, order, readRequestId(request), null);
    try {
      if (pending.signal && pending.signal.aborted) throw pending.signal.reason;
      const site = fetchSite(request);
      const hasBody = request.method !== "GET" && request.method !== "HEAD";
      const referrer = await (referrers.get(request) ?? originalReferrer(event));
      const data = {
        method: request.method,
        url: request.url,
        headers: innerHeaders(request, referrer, site),
        body: hasBody ? new Uint8Array(await request.arrayBuffer()) : null,
        redirect: request.redirect,
        mode: request.mode,
        clientId: event.clientId,
        order,
        requestId: pending.requestId,
      };
      const response = await toResponse(await exchange(data, true, pending.signal), data, pending.signal);
      if (request.mode !== "navigate" || response.body === null) return response;
      const body = await response.arrayBuffer();
      return new Response(body, { status: response.status, headers: response.headers });
    } catch {
      console.warn("pytilpack transport: encrypted request failed");
      return failure(request);
    } finally {
      pending.cleanup();
    }
  }

  // pyfltr: allow-comment Service Workerが自分で呼んだfetchはfetchイベントを起こさないため、取り込んだスクリプト向けに暗号化した送信の入口を公開する。
  async function transportFetch(input, init) {
    const request = new Request(input, init);
    // pyfltr: allow-comment initを指定すると画面遷移の種類と送信元が消えるため、元の要求から別サイトかどうかを求める。
    const site = fetchSite(input instanceof Request ? input : request);
    if (!shouldHandle(request)) return fetch(request);
    if (request.signal.aborted) throw request.signal.reason;
    const order = ++requestCount;
    const pending = trackPendingRead(request.method, null, order, readRequestId(request), request.signal);
    try {
      if (pending.signal && pending.signal.aborted) throw pending.signal.reason;
      const hasBody = request.method !== "GET" && request.method !== "HEAD";
      const original = init?.referrer === undefined ? await referrers.get(input) : undefined;
      const referrer = original ?? (/^https?:/.test(request.referrer) ? request.referrer : null);
      const data = {
        method: request.method,
        url: request.url,
        headers: innerHeaders(request, referrer, site),
        body: hasBody ? new Uint8Array(await request.arrayBuffer()) : null,
        redirect: request.redirect,
        mode: request.mode,
        clientId: null,
        order,
        requestId: pending.requestId,
      };
      return await toResponse(await exchange(data, true, pending.signal), data, pending.signal);
    } catch (error) {
      if (pending.released()) {
        if (input instanceof Request) releasedRequests.add(input);
        const releasedError = new TypeError(`pytilpack transport: encrypted request failed: ${error}`);
        releasedError[RELEASED] = true;
        throw releasedError;
      }
      if (request.signal.aborted) throw request.signal.reason;
      throw new TypeError(`pytilpack transport: encrypted request failed: ${error}`);
    } finally {
      pending.cleanup();
    }
  }

  self.pytilpackTransport = Object.freeze({ fetch: transportFetch, setFetchHandler });

  self.addEventListener("message", (event) => {
    const data = event.data;
    if (!data) return;
    if (data.type === RELEASE_READS_MESSAGE) {
      releaseReads(() => true);
      return;
    }
    if (data.type !== RELEASE_READ_MESSAGE) return;
    if (typeof data.requestId !== "string" || !data.requestId) return;
    if (!releaseReads((request) => request.requestId === data.requestId)) {
      rememberReleasedId(data.requestId);
    }
  });

  // pyfltr: allow-comment 画面を離れる時のsendBeaconは、fetchイベントに届く前に消えることがあるため、画面からメッセージで受けて送る。
  self.addEventListener("message", (event) => {
    const data = event.data;
    if (!data || data.type !== SEND_MESSAGE) return;
    event.waitUntil(
      (async () => {
        try {
          const response = await transportFetch(data.url, {
            method: "POST",
            headers: { "content-type": data.contentType },
            body: data.body,
          });
          await response.arrayBuffer();
        } catch {
          console.warn("pytilpack transport: request sent by message failed");
        }
      })(),
    );
  });

  self.addEventListener("install", (event) => event.waitUntil(self.skipWaiting()));
  self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
  self.addEventListener("fetch", (event) => {
    if (shouldHandle(event.request)) event.respondWith(respond(event));
  });
})();
