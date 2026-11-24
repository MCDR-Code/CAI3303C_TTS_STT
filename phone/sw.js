// Sky phone app service worker: makes the app installable and keeps its shell
// (page, icons) for a quick start. Questions, audio and translations always go to
// the Sky server and are never cached.
const CACHE = 'sky-shell-v1';
const SHELL = ['/app', '/manifest.webmanifest', '/phone/icons/icon-192.png', '/phone/icons/icon-512.png'];

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    // One by one, so a missing key (401) on one file doesn't stop the install.
    await Promise.all(SHELL.map(async path => {
      try { const r = await fetch(path, { credentials: 'same-origin' }); if (r.ok) await cache.put(path, r); } catch { /* offline */ }
    }));
    self.skipWaiting();
  })());
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) if (name !== CACHE) await caches.delete(name);
    await self.clients.claim();
  })());
});

const OFFLINE = `<!doctype html><meta name=viewport content="width=device-width,initial-scale=1"><title>Sky</title>
<body style="font:17px system-ui;padding:32px;color:#183044;background:#f3f7fa"><h1 style="color:#135da4">Sky</h1>
<p>The Sky server is not reachable right now.</p><p>Check that <b>Start-Phone.ps1</b> is running on CLOCKTOWER and that this is the
current tunnel address (it changes every time the tunnel starts).</p><button onclick="location.reload()">Try again</button>`;

self.addEventListener('fetch', event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== location.origin) return;
  if (request.mode === 'navigate' && url.pathname === '/app') {
    // Always try the server first, so updates show up right away.
    event.respondWith((async () => {
      try {
        const response = await fetch(request);
        if (response.ok) (await caches.open(CACHE)).put('/app', response.clone());
        return response;
      } catch {
        return new Response(OFFLINE, { headers: { 'Content-Type': 'text/html; charset=utf-8' } });
      }
    })());
    return;
  }
  if (url.pathname.startsWith('/phone/icons/')) {
    event.respondWith(caches.match(request, { ignoreSearch: true }).then(hit => hit || fetch(request)));
  }
});
