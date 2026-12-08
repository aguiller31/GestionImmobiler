/* Service worker of the Gestion immobilière PWA (served at /sw.js).
 *
 * - App shell (styles, scripts, icons, offline page) precached per version.
 * - Pages: network first (with navigation preload); the last copy of each
 *   page is kept per user so it can be read without a connection, with a
 *   banner saying it is an offline copy. At most MAX_PAGES pages per user.
 * - HTMX fragments, downloads, uploads and forms always go to the network;
 *   a form sent while offline gets a clear "not saved" page.
 * - Files shared to the app (Web Share Target) are kept in a cache until the
 *   /share page has uploaded them.
 */

const VERSION = "__VERSION__";
const SHELL_CACHE = `shell-${VERSION}`;
const PAGES_PREFIX = "pages-user-";
const SHARE_CACHE = "share-target";
const META_CACHE = "meta";
const PRECACHE = ["__PRECACHE__"];
const MAX_PAGES = 60;
const NETWORK_TIMEOUT_MS = 6000;

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(SHELL_CACHE).then((cache) => cache.addAll(PRECACHE)));
  // No skipWaiting here: the page asks the user before switching versions.
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keep = new Set([SHELL_CACHE, SHARE_CACHE, META_CACHE]);
    for (const name of await caches.keys()) {
      if (!keep.has(name) && !name.startsWith(PAGES_PREFIX)) await caches.delete(name);
    }
    if (self.registration.navigationPreload) await self.registration.navigationPreload.enable();
    await self.clients.claim();
  })());
});

self.addEventListener("message", (event) => {
  const data = event.data || {};
  if (data.type === "SKIP_WAITING") self.skipWaiting();
  if (data.type === "SET_USER") event.waitUntil(setUser(String(data.userId || "")));
  if (data.type === "CLEAR_PAGES") event.waitUntil(clearPages());
});

// Notifications sent by the server (Web Push): {title, body, url}.
self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (_error) { data = { body: event.data && event.data.text() }; }
  event.waitUntil(self.registration.showNotification(data.title || "Gestion immobilière", {
    body: data.body || "",
    icon: "/static/pwa/icon-192.png",
    badge: "/static/pwa/icon-192.png",
    data: { url: data.url || "/" },
    lang: "fr",
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL(event.notification.data?.url || "/", self.location.origin).href;
  event.waitUntil((async () => {
    for (const client of await self.clients.matchAll({ type: "window", includeUncontrolled: true })) {
      if ("focus" in client) {
        await client.focus();
        if ("navigate" in client) await client.navigate(target);
        return;
      }
    }
    await self.clients.openWindow(target);
  })());
});

async function setUser(userId) {
  const cache = await caches.open(META_CACHE);
  await cache.put("/__meta/user", new Response(userId));
}

async function currentUser() {
  const cache = await caches.open(META_CACHE);
  const response = await cache.match("/__meta/user");
  return response ? (await response.text()) : "";
}

async function clearPages() {
  for (const name of await caches.keys()) {
    if (name.startsWith(PAGES_PREFIX)) await caches.delete(name);
  }
}

const NEVER_CACHE = [/\/download(\/|$)/, /\.(ics|csv)$/, /^\/share/, /^\/pwa\//, /^\/health$/, /^\/sw\.js$/, /\/receipts\//];

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (request.method === "POST" && url.pathname === "/share-target") {
    event.respondWith(receiveShare(event));
    return;
  }
  if (request.method !== "GET") {
    event.respondWith(fetch(request).catch(() => offlineAction(request)));
    return;
  }
  if (url.pathname.startsWith("/static/")) {
    event.respondWith(staticAsset(event));
    return;
  }
  if (request.mode === "navigate" && !NEVER_CACHE.some((pattern) => pattern.test(url.pathname))) {
    event.respondWith(page(event));
  }
  // Everything else (HTMX fragments, downloads, JSON) goes to the network as usual.
});

async function staticAsset(event) {
  const cached = await caches.match(event.request, { ignoreVary: true });
  if (cached) return cached;
  const response = await fetch(event.request);
  // Versioned shell files and icons are immutable for a given URL.
  if (response.ok && new URL(event.request.url).search.startsWith("?v=")) {
    const cache = await caches.open(SHELL_CACHE);
    cache.put(event.request, response.clone());
  }
  return response;
}

function withTimeout(promise, ms) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("timeout")), ms);
    promise.then((value) => { clearTimeout(timer); resolve(value); },
                 (error) => { clearTimeout(timer); reject(error); });
  });
}

async function page(event) {
  // Pages are kept per user, and only once the page told us who is signed in.
  const user = await currentUser();
  const cacheName = PAGES_PREFIX + user;
  try {
    const preloaded = await event.preloadResponse;
    const response = preloaded || await withTimeout(fetch(event.request), NETWORK_TIMEOUT_MS);
    if (user && response.ok && response.type === "basic" && !response.redirected
        && (response.headers.get("content-type") || "").includes("text/html")) {
      const copy = response.clone();
      event.waitUntil(storePage(cacheName, event.request, copy));
    }
    return response;
  } catch (_error) {
    const cached = user && await (await caches.open(cacheName)).match(event.request, { ignoreVary: true });
    if (cached) return markOffline(cached);
    return (await caches.match("/offline")) || new Response("Hors connexion", { status: 503 });
  }
}

async function storePage(cacheName, request, response) {
  const cache = await caches.open(cacheName);
  const headers = new Headers(response.headers);
  headers.set("x-saved-at", new Date().toISOString());
  const body = await response.blob();
  await cache.put(request, new Response(body, { status: response.status, headers }));
  const keys = await cache.keys();
  for (const old of keys.slice(0, Math.max(0, keys.length - MAX_PAGES))) await cache.delete(old);
}

async function markOffline(response) {
  // The page script shows a banner when this attribute is present.
  const savedAt = response.headers.get("x-saved-at") || "";
  const html = (await response.text()).replace(
    "<body", `<body data-offline-copy="${savedAt.replace(/[^0-9TZ:.\-]/g, "")}"`);
  const headers = new Headers(response.headers);
  headers.delete("content-length");
  return new Response(html, { status: 200, headers });
}

function offlineAction(request) {
  const isHtmx = request.headers.get("HX-Request") === "true";
  const message = "Vous êtes hors connexion : cette action n’a pas été enregistrée. Réessayez quand la connexion sera revenue.";
  if (isHtmx) {
    return new Response(message, { status: 503, headers: { "content-type": "text/plain; charset=utf-8" } });
  }
  return caches.match("/offline").then((cached) => cached || new Response(message, {
    status: 503, headers: { "content-type": "text/plain; charset=utf-8" },
  }));
}

async function receiveShare(event) {
  const form = await event.request.formData();
  const cache = await caches.open(SHARE_CACHE);
  for (const key of await cache.keys()) await cache.delete(key);
  let index = 0;
  for (const file of form.getAll("files")) {
    if (!(file instanceof File) || !file.name) continue;
    await cache.put(`/__share/${index}`, new Response(file, {
      headers: {
        "content-type": file.type || "application/octet-stream",
        "x-file-name": encodeURIComponent(file.name),
        "x-file-modified": String(file.lastModified || Date.now()),
      },
    }));
    index += 1;
  }
  const note = [form.get("title"), form.get("text"), form.get("url")].filter(Boolean).join(" — ");
  const target = new URL("/share", self.location.origin);
  target.searchParams.set("shared", String(index));
  if (note) target.searchParams.set("note", note.slice(0, 300));
  return Response.redirect(target.href, 303);
}
