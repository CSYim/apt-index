// Keeps the app usable offline: always tries the network first, falls back to the last copy.
const CACHE = 'malmun-v2';
const SHELL = ['./', 'index.html', 'asr-worker.js', 'manifest.webmanifest', 'icon-192.png', 'icon-512.png', 'icon-180.png'];
self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)));
  self.skipWaiting();
});
self.addEventListener('activate', e => e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith('malmun-') && k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin) return;
  // Voice clips never change (named by their text); everything else is re-checked with the server
  // on every open, so an update shows up at once instead of after GitHub's 10-minute cache.
  const clip = url.pathname.includes('/audio/') && url.pathname.endsWith('.mp3');
  e.respondWith(
    (clip ? fetch(e.request) : fetch(url.href, { cache: 'no-cache', credentials: 'same-origin' }))
      .then(res => {
        if (res.status === 200) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(e.request, copy)); }
        return res;
      })
      .catch(() => caches.match(e.request).then(r => r || caches.match('index.html')))
  );
});
