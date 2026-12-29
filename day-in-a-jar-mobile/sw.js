const CACHE_NAME = "day-in-a-jar-mobile-v6";
const PRECACHE_URLS = [
  "./",
  "./index.html",
  "./style.css?v=3",
  "./app.js?v=5",
  "./js/state.js",
  "./js/gist-sync.js",
  "./js/firefly-sim.js",
  "./js/renderer.js",
  "./manifest.webmanifest",
  "./assets/jar_front.png",
  "./assets/cork.png",
  "./assets/moss.png",
  "./assets/firefly_core.png",
  "./assets/firefly_halo.png",
  "./assets/apple-touch-icon.png",
  "./assets/icon-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) => cache.addAll(PRECACHE_URLS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  // Never cache GitHub API sync calls
  if (url.hostname === "api.github.com") return;

  const isAppShell =
    url.origin === self.location.origin &&
    (req.mode === "navigate" ||
      url.pathname.endsWith(".html") ||
      url.pathname.endsWith(".css") ||
      url.pathname.endsWith(".js") ||
      url.pathname.endsWith("/"));

  // Network-first for HTML/CSS/JS so refreshes always show the latest update immediately
  if (isAppShell) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
          }
          return res;
        })
        .catch(() => caches.match(req))
    );
    return;
  }

  // Cache-first for static image sprites
  event.respondWith(
    caches.match(req).then((cached) => {
      if (cached) return cached;
      return fetch(req).then((res) => {
        if (res && res.ok && url.origin === self.location.origin) {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
        }
        return res;
      });
    })
  );
});
