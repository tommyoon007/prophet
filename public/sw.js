/* 🔮 예언자 — 최소 Service Worker (앱 설치 조건 충족용, 데이터는 항상 네트워크 우선) */
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function (e) {
  if (e.request.method !== 'GET') return;
  // 데이터 JSON은 항상 최신을 받는다(캐시 우회)
  if (e.request.url.indexOf('/data/') !== -1) {
    e.respondWith(fetch(e.request, { cache: 'no-store' }));
    return;
  }
  e.respondWith(fetch(e.request));
});
