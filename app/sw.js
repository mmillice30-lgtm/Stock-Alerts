// Offline support: cache the app shell; always try the network first for alerts.
const CACHE = "tradelog-v14";
const SHELL = ["./", "index.html", "config.js", "names.js", "manifest.webmanifest", "icon-192.png", "icon-512.png", "apple-touch-icon.png"];
self.addEventListener("install", e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL))); self.skipWaiting(); });
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))));
  self.clients.claim();
});
self.addEventListener("fetch", e => {
  if (e.request.method !== "GET") return;
  e.respondWith(fetch(e.request).then(r => {
    if (r.ok && new URL(e.request.url).origin === location.origin) {
      const copy = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copy));
    }
    return r;
  }).catch(() => caches.match(e.request, {ignoreSearch: true})));
});
// Notifications sent to this device. Phones require every push to show something.
self.addEventListener("push", e => {
  let m = {};
  try { m = e.data.json(); } catch {}
  e.waitUntil(self.registration.showNotification(m.title || "Trade log", { body: m.body || "Open the app for details.", icon: "icon-192.png", tag: m.tag || undefined }));
});
self.addEventListener("notificationclick", e => {
  e.notification.close();
  e.waitUntil(clients.matchAll({ type: "window", includeUncontrolled: true }).then(ws => {
    const open = ws.find(w => w.url.startsWith(self.registration.scope));
    return open ? open.focus() : clients.openWindow(self.registration.scope);
  }));
});
