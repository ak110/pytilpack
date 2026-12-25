"use strict";
self.addEventListener("install", (event) => event.waitUntil(self.skipWaiting()));
self.addEventListener("activate", (event) =>
  event.waitUntil(
    (async () => {
      await self.clients.claim();
      await self.registration.unregister();
      const clients = await self.clients.matchAll({ type: "window" });
      await Promise.all(clients.map((client) => client.navigate(client.url).catch(() => null)));
    })(),
  ),
);
// pyfltr: allow-comment 上の読み直しで離れる画面も、このService Workerへ送信を渡す。解除モードのサーバーは平文で受け付ける。
self.addEventListener("message", (event) => {
  const data = event.data;
  if (!data || data.type !== "pytilpack-transport-send") return;
  event.waitUntil(
    fetch(data.url, { method: "POST", headers: { "content-type": data.contentType }, body: data.body }).catch(() =>
      console.warn("pytilpack transport: request sent by message failed"),
    ),
  );
});
