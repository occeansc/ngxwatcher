// 1.1.0: market data is never cached. Offline shows a notice.
const OFFLINE = `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><title>NGX Watcher · Offline</title><style>body{margin:0;min-height:100vh;display:grid;place-content:center;text-align:center;padding:24px;background:#0b1f33;color:#fff;font:16px/1.5 -apple-system,system-ui,sans-serif}h1{font-size:22px;margin:0 0 8px}p{margin:0 0 20px;color:#a9bbce}button{font:inherit;font-weight:600;padding:11px 24px;border:0;border-radius:10px;background:#6fdcb2;color:#0b1f33}</style><h1>You are offline</h1><p>Connect to load the latest prices.</p><button onclick="location.reload()">Try again</button></html>`;
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(
  caches.keys().then(keys => Promise.all(keys.map(key => caches.delete(key))))
    .then(() => self.clients.claim())
));
self.addEventListener('fetch', event => {
  if (event.request.mode !== 'navigate') return;
  event.respondWith(
    fetch(event.request.url, { cache: 'no-store' }).catch(() =>
      new Response(OFFLINE, { headers: { 'Content-Type': 'text/html; charset=utf-8' } }))
  );
});
