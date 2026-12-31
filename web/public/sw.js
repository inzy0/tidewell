// Tidewell's service worker: lets the home-screen app open when the network is slow.
// Health data never goes through the cache: requests to /api are passed straight to the network.
const SHELL = "tidewell-shell-v1";
self.addEventListener("install", (e) => { self.skipWaiting(); });
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== SHELL).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.includes("/api/")) return;
  // network first, so a new version shows at once; the last good copy if the network fails
  e.respondWith(fetch(e.request).then((r) => {
    if (r.ok && (e.request.mode === "navigate" || /\.(js|css|png|svg|webmanifest)$/.test(url.pathname))) {
      const copy = r.clone(); caches.open(SHELL).then((c) => c.put(e.request, copy));
    }
    return r;
  }).catch(() => caches.match(e.request).then((m) => m || caches.match("./"))));
});
