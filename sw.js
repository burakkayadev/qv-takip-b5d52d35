/* Quietvox Sipariş Takip — Service Worker
 *
 * Strateji:
 *  - Uygulama sayfası (index.html): kayıtlı kopya HEMEN açılır, ağ beklenmez. Yeni sayfa arkada iner ve
 *    sonraki açılışta gelir; "Şimdi Güncelle" (?guncelle=) ve paylaşım bağlantısı (?v=) yeni sayfayı bekler.
 *  - data.json: yalnızca ağ; ulaşılamazsa son kopya "X-QV-Offline" ile işaretli döner.
 *  - Manifest ve ikonlar: her sürümde yeniden iner. Yazı tipi, QR ve şifreleme kütüphanesi (CDN): adresleri
 *    sürümlü olduğu için bir kez iner, güncellemede silinmez.
 *  - Diğer her şey (version.json, aynı klasördeki PDF vb.): dokunulmaz, doğrudan ağ.
 *
 * Tüm yollar görelidir; site bir alt yolda (ör. /repo/) yayınlansa da çalışır.
 */
'use strict';

// Her yayında .github/workflows/version.yml yazar: değişince telefon yeni sayfayı kurar, eski kabuğu siler.
const VERSION = 'b20';
const SHELL_CACHE = 'qv-shell-' + VERSION;
const DATA_CACHE = 'qv-data-1';   // sürümden bağımsız: güncelleme çevrimdışı veriyi, yazı tipini ve QR'ı silmesin
const CDN_CACHE = 'qv-cdn-1';
const CURRENT_CACHES = [SHELL_CACHE, DATA_CACHE, CDN_CACHE];

const DATA_WAIT_MS = 12000;     // yalnızca yanıtın başlaması için; yavaş inen gövde kesilmez
const UPDATE_WAIT_MS = 30000;   // "Şimdi Güncelle" ve paylaşım bağlantısı
const STALE_WAIT_MS = 3000;     // kayıtlı sayfanın eski olduğu biliniyorsa

const CDN_HOSTS = ['fonts.googleapis.com', 'fonts.gstatic.com', 'cdnjs.cloudflare.com'];

const inScope = (path) => new URL(path, self.registration.scope).href;
const INDEX_KEY = inScope('./index.html');
const APP_URLS = [inScope('./'), INDEX_KEY];
const DATA_KEY = inScope('./data.json');
// Kayıtlı sayfa bilinen en yeni sayfaysa bu kayıt vardır (bkz. savePage)
const FRESH_KEY = inScope('./kayitli-sayfa-guncel');
const SHELL_FILES = [
  './manifest.webmanifest',
  './icons/favicon-32.png',
  './icons/icon-192.png',
  './icons/icon-512.png',
  './icons/icon-maskable-192.png',
  './icons/icon-maskable-512.png',
  './icons/apple-touch-icon.png'
].map(inScope);

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE)
      .then((cache) => Promise.all([
        cache.addAll(SHELL_FILES.map((url) => new Request(url, { cache: 'reload' }))),
        downloadPage().then((page) => cache.put(INDEX_KEY, page)),
        cache.put(FRESH_KEY, new Response())
      ]))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((names) => Promise.all(
        names
          .filter((name) => name.startsWith('qv-') && !CURRENT_CACHES.includes(name))
          .map((name) => caches.delete(name))
      ))
      .then(() => self.clients.claim())
  );
});

// Depo dolu ya da kapalı olabilir: okunamayan kayıt yok sayılır, yazılamayan kayıt taze yanıtı engellemez
function readCopy(cacheName, key) {
  return caches.open(cacheName).then((cache) => cache.match(key)).catch(() => undefined);
}

// Depo doluysa eski kopya da silinir: yoksa ağ gidince eski siparişler, uygulamanın kendi sakladığı daha yeni
// listenin yerine geçer. Yanıt yarım kaldıysa eski kopya kalır.
function saveCopy(cacheName, key, response) {
  return caches.open(cacheName)
    .then((cache) => cache.put(key, response)
      .catch((err) => err.name === 'QuotaExceededError' && cache.delete(key)))
    .catch(() => undefined);
}

// index.html'i sunucudan alır; değişmediyse (304) kayıtlı kopyayı döndürür. Adres her seferinde benzersizdir:
// GitHub Pages ve tarayıcı 10 dk eski kopya verebilir, Chrome fetch(event.request)'i no-store'a rağmen HTTP
// önbelleğinden karşılayabilir (ServiceWorkerAutoPreload). Gövde tam inmeden dönmez: yarım sayfa saklanmaz.
async function downloadPage(saved) {
  const etag = saved && saved.headers.get('ETag');
  const response = await fetch(INDEX_KEY + '?sw=' + Date.now(), {
    cache: 'no-store',
    headers: etag ? { 'If-None-Match': etag } : {}
  });
  if (response.status === 304) return saved;
  if (!response.ok) throw new Error('HTTP ' + response.status);
  return new Response(await response.blob(), {
    headers: { 'Content-Type': 'text/html; charset=utf-8', ETag: response.headers.get('ETag') || '' }
  });
}

// Depo doluysa yeni sayfa yazılamaz ve eski kopya kalır. O zaman FRESH_KEY silinir (silmek yer istemez) ve
// sonraki açılışlar kısa süre ağı bekler; telefon eski sürüme takılı kalmaz.
async function savePage(page) {
  const cache = await caches.open(SHELL_CACHE);
  await cache.put(INDEX_KEY, page)
    .then(() => cache.put(FRESH_KEY, new Response()))
    .catch(() => cache.delete(FRESH_KEY));
}

let lastOpen = 0;       // açılışların sırası
let lastAnswered = 0;   // sunucudan yanıt almış en son açılış

async function openApp(event, updating) {
  const order = ++lastOpen;
  const saved = await readCopy(SHELL_CACHE, INDEX_KEY);
  const fresh = await readCopy(SHELL_CACHE, FRESH_KEY);
  const network = downloadPage(saved).then((page) => {
    // Geç inen eski sayfa, daha sonraki bir açılışın kaydettiği yeni sayfanın üstüne yazılmaz
    if (order > lastAnswered) {
      lastAnswered = order;
      if (page !== saved) event.waitUntil(savePage(page.clone()).catch(() => undefined));
      else if (!fresh) event.waitUntil(saveCopy(SHELL_CACHE, FRESH_KEY, new Response()));
    }
    return page;
  });
  if (!saved) return network;
  event.waitUntil(network.catch(() => undefined));
  if (fresh && !updating) return saved;
  return Promise.race([
    network.catch(() => saved),
    new Promise((resolve) => setTimeout(resolve, updating ? UPDATE_WAIT_MS : STALE_WAIT_MS, saved))
  ]);
}

// Kayıtlı kopya yalnızca ağa ulaşılamazsa döner ve "X-QV-Offline: 1" ile işaretlenir; uygulama onu canlı veri
// saymaz (yeşil "Doğrulandı" göstermez). Sunucu hata verirse eski kopya gösterilmez, hata iletilir.
async function loadOrders(event) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), DATA_WAIT_MS);
  try {
    const response = await fetch(DATA_KEY + '?t=' + Date.now(), { cache: 'no-store', signal: ctrl.signal });
    if (response.ok) event.waitUntil(saveCopy(DATA_CACHE, DATA_KEY, response.clone()));
    return response;
  } catch (err) {
    const saved = await readCopy(DATA_CACHE, DATA_KEY);
    if (!saved) throw err;
    const headers = new Headers(saved.headers);
    headers.set('X-QV-Offline', '1');
    return new Response(await saved.blob(), { status: 200, statusText: 'OK (cevrimdisi kopya)', headers });
  } finally {
    clearTimeout(timer);
  }
}

async function savedFirst(event, cacheName, key) {
  const saved = await readCopy(cacheName, key);
  if (saved) return saved;
  const response = await fetch(event.request);
  if (response.ok) event.waitUntil(saveCopy(cacheName, key, response.clone()));
  return response;
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  const address = url.origin + url.pathname;

  if (address === DATA_KEY) {
    event.respondWith(loadOrders(event));
  } else if (request.mode === 'navigate') {
    // Yalnızca uygulamanın kendisi: aynı klasördeki PDF vb. uygulamanın kayıtlı kopyasını ezmesin
    const updating = url.searchParams.has('guncelle') || url.searchParams.has('v');
    if (APP_URLS.includes(address)) event.respondWith(openApp(event, updating));
  } else if (SHELL_FILES.includes(address)) {
    event.respondWith(savedFirst(event, SHELL_CACHE, address));
  } else if (CDN_HOSTS.includes(url.hostname)) {
    event.respondWith(savedFirst(event, CDN_CACHE, request.url));
  }
});
