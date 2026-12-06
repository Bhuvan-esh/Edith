const CACHE = "edith-v1";
const ASSETS = ["/", "/styles.css", "/app.js", "/manifest.json"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ASSETS)).catch(() => {}));
});

self.addEventListener("fetch", (e) => {
  if (e.request.method !== "GET" || e.request.url.includes("/jobs")) return;
  e.respondWith(
    fetch(e.request).catch(() => caches.match(e.request))
  );
});
