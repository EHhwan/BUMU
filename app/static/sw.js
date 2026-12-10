/* 버무 서비스 워커: 홈 화면에 추가할 수 있게 하고, 인터넷이 끊기면 안내 화면을 보여 준다.
   로그인 상태·레시피처럼 바뀌는 화면은 저장해 두지 않고 항상 서버에서 새로 받는다. */
const CACHE = 'bumu-v2';  // 이름을 바꿀 때마다 올리면 예전에 저장한 화면 파일을 지운다
const OFFLINE = '/offline';
const PRECACHE = [OFFLINE, '/static/icons/icon-192.png'];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;  // 다른 사이트(CDN)는 브라우저에 맡긴다

  if (req.mode === 'navigate') {
    // 화면: 항상 서버에서 받고, 연결이 끊겼을 때만 안내 화면
    event.respondWith(fetch(req).catch(() => caches.match(OFFLINE)));
    return;
  }
  if (url.pathname.startsWith('/static/')) {
    // CSS·JS·아이콘: 서버에서 받아 저장해 두고, 연결이 끊기면 저장한 것을 쓴다
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
          return res;
        })
        .catch(() => caches.match(req))
    );
  }
});
