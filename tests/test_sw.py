"""Service worker (sw.js): kötü ağda açılış, sürüm geçişi, çevrimdışı veri.

Gerçek Chromium ve gerçek sw.js; site sahtedir (küçük bir sayfa), dışarıya hiçbir istek çıkmaz.
sw.js'teki bekleme süreleri testler çabuk bitsin diye onda birine indirilir.
"""
from __future__ import annotations

import hashlib
import http.server
import json
import re
import threading
import time
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VERSION_LINE = r"const VERSION = '[^']*';"  # .github/workflows/version.yml bu kalıbı arar
CDN = {
    "https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@200..800&display=swap": "@font-face{font-family:Plus Jakarta Sans;src:url(https://fonts.gstatic.com/a.woff2)}",
    "https://fonts.gstatic.com/a.woff2": "yazi-tipi",
    "https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js": "window.QRCode = 1;",
}


class Site:
    """GitHub Pages gibi: 10 dk tarayıcı önbelleği, ETag, ara sunucuda eski kopya kalabilir."""

    def __init__(self):
        self.build = 1        # yayındaki sayfa
        self.sw_build = 1     # yayındaki sw.js
        self.edge = None      # sorgusuz adreslere verilen eski sayfa sürümü
        self.fault = {}       # dosya adı ("*": hepsi) → "askida" | "kopuk" | "yarim" | HTTP kodu
        self.hold = None      # Event: arkada inen ilk sayfanın yanıtı, olay gelene kadar yolda kalır
        self.slow = 0.0       # gövde bu kadar saniyede iner
        self.orders = 1
        self.log = []         # (dosya, sorgu, kod)
        self.over = threading.Event()
        site = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):  # noqa: N802
                site.answer(self)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.handle_error = lambda *args: None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.url = self.origin + "/qv/"

    def file(self, name, query):
        if name == "index.html":
            build = self.build if query or self.edge is None else self.edge
            page = f"<!DOCTYPE html><title>QV {build}</title><script>navigator.serviceWorker.register('./sw.js')</script>"
            return "text/html", page.encode()
        if name == "sw.js":
            text = (ROOT / name).read_text(encoding="utf-8")
            text, lines = re.subn(VERSION_LINE, f"const VERSION = 'b{self.sw_build}';", text)
            assert lines == 1
            return "text/javascript", re.sub(r"(_WAIT_MS = \d+)0;", r"\1;", text).encode()
        if name == "data.json":
            return "application/json", json.dumps({"n": self.orders, "dolgu": "x" * 200_000}).encode()
        if name == "kilavuz.html":
            return "text/html", b"<title>Kilavuz</title>"
        path = ROOT / name
        return ("image/png", path.read_bytes() + b"QV %d" % self.build) if path.is_file() else (None, b"")

    def answer(self, http_):
        name, _, query = http_.path.removeprefix("/qv/").partition("?")
        name = name or "index.html"
        fault = self.fault.get(name, self.fault.get("*"))
        if fault == "askida":
            self.over.wait(60)
        if fault in ("askida", "kopuk"):
            http_.close_connection = True
            return
        kind, body = self.file(name, query)
        etag = '"' + hashlib.md5(body).hexdigest() + '"'
        code = 404 if kind is None else 304 if http_.headers.get("if-none-match") == etag else 200
        code = fault if isinstance(fault, int) else code
        if self.hold and query.startswith("sw="):
            hold, self.hold = self.hold, None
            hold.wait(30)
        self.log.append((name, query, code))
        body = body if code == 200 else b"" if code == 304 else b"<title>sunucu hatasi</title>"
        http_.send_response(code)
        for key, value in (("content-type", kind or "text/html"), ("etag", etag), ("cache-control", "max-age=600"),
                           ("content-length", str(len(body)))):
            http_.send_header(key, value)
        http_.end_headers()
        if fault == "yarim":
            body = body[:len(body) // 2]
        if self.slow and name == "data.json":
            half = len(body) // 2
            http_.wfile.write(body[:half])
            http_.wfile.flush()
            time.sleep(self.slow)
            body = body[half:]
        http_.wfile.write(body)


class Phone:
    """Her `open()` uygulamanın kapatılıp yeniden açılmasıdır (service worker da soğuk başlar)."""

    def __init__(self, browser, site):
        self.site = site
        self.cdn_requests = []
        self.cdn_status = 200  # None: ağ yok
        self.ctx = browser.new_context()
        self.page = self.ctx.new_page()
        self.cdp = self.ctx.new_cdp_session(self.page)
        self.cdp.send("ServiceWorker.enable")

    def use_cdn(self):
        """Sahte CDN. Yalnızca gereken testte açılır: Playwright yönlendirme açıkken tarayıcı önbelleğini kapatır."""
        self.ctx.route(lambda url: url in CDN, self.on_cdn)

    def on_cdn(self, route):
        url = route.request.url
        if self.cdn_status is None:
            return route.abort()
        ok = self.cdn_status == 200
        if ok:
            self.cdn_requests.append(url)
        return route.fulfill(status=self.cdn_status, headers={"access-control-allow-origin": "*"}, body=CDN[url] if ok else "hata")

    def open(self, path=""):
        """Uygulamayı açar, görünen sayfanın başlığını döndürür (askıdaki ağ 60 sn yanıt vermez)"""
        self.page.goto("about:blank")
        self.cdp.send("ServiceWorker.stopAllWorkers")
        self.page.goto(self.site.url + path, timeout=10000, wait_until="domcontentloaded")
        return self.page.title()

    def wait_installed(self, build):
        """Yeni sürüm kurulup eskisinin kabuğu silinene kadar bekler. (`ready` kullanılmaz: sw.js kurulamazsa hiç sonuçlanmaz)"""
        self.wait_js("""async (shell) => { const names = await caches.keys(); const reg = await navigator.serviceWorker.getRegistration();
            return reg && !reg.installing && !reg.waiting && reg.active && reg.active.state === 'activated' && navigator.serviceWorker.controller
                && names.filter((n) => n.startsWith('qv-shell-')).join() === shell; }""", f"qv-shell-b{build}")

    def wait_js(self, script, arg=None, seconds=8):
        end = time.time() + seconds
        while not self.page.evaluate(script, arg):
            assert time.time() < end, f"beklenen olmadı: {script[:80]}… {arg}"
            time.sleep(0.05)

    def wait_saved_page(self, build):
        self.wait_js("""async (title) => { for (const n of await caches.keys()) {
            const r = await (await caches.open(n)).match(new URL('./index.html', location).href);
            if (r && (await r.text()).includes(title)) return true; } return false; }""", f"<title>QV {build}</title>")

    def wait_copy(self, name, there):
        """`name` dosyasının kayıtlı kopyası oluşana (there=True) ya da silinene kadar bekler."""
        self.wait_js("async ([url, there]) => !!(await caches.match(new URL(url, location).href)) === there", [name, there])

    def data(self):
        """[sipariş verisi, çevrimdışı işareti, HTTP kodu]; yanıt yoksa ya da yarım kaldıysa None"""
        return self.page.evaluate("""async () => { try { const r = await fetch('./data.json?t=' + Date.now(), { cache: 'no-store' });
            return [r.ok ? (await r.json()).n : null, r.headers.get('X-QV-Offline'), r.status]; } catch (err) { return null; } }""")

    def text(self, url):
        return self.page.evaluate("(u) => fetch(u, { cache: 'no-store' }).then((r) => r.text()).catch(() => null)", url)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"])  # dışarıya istek çıkamaz
        yield b
        b.close()


@pytest.fixture
def phone(browser):
    """1. sürümü kurulu telefon."""
    site = Site()
    phone = Phone(browser, site)
    phone.open()
    phone.wait_installed(1)
    yield phone
    site.over.set()
    phone.ctx.close()
    site.server.shutdown()
    site.server.server_close()


def publish(site, build):
    site.build = site.sw_build = build


def test_workflow_can_write_the_version():
    """version.yml sürümü bu satıra yazar; satır bulunmazsa yeni sürüm telefonlara hiç kurulmaz."""
    assert len(re.findall(VERSION_LINE, (ROOT / "sw.js").read_text(encoding="utf-8"))) == 1


@pytest.mark.parametrize("fault", ["askida", "kopuk", 503, 404])
def test_saved_app_opens_whatever_the_network_does(phone, fault):
    phone.site.fault["*"] = fault
    for path in ("", "index.html", "?tab=returns&filter=today"):
        assert phone.open(path) == "QV 1"


def test_new_version_arrives_on_next_launch_and_stays(phone):
    """Ara sunucu ve tarayıcı önbelleği hâlâ eski sayfayı tutsa da eski sürüme dönülmez."""
    site = phone.site
    site.edge = 1
    publish(site, 2)
    phone.open()
    phone.wait_installed(2)
    assert [phone.open() for _ in range(3)] == ["QV 2"] * 3
    assert phone.text("./icons/icon-192.png").endswith("QV 2")  # ikonlar da tarayıcının eski kopyasından alınmaz
    site.fault["*"] = "kopuk"
    assert phone.open() == "QV 2"


def test_page_is_refreshed_even_if_version_line_did_not_change(phone):
    phone.site.build = 2  # sürüm numarasını yazan iş akışı çalışmamış
    assert phone.open() == "QV 1"  # ağ sağlamken bile beklenmez: kayıtlı sayfa hemen açılır
    phone.wait_saved_page(2)
    assert phone.open() == "QV 2"


def test_unchanged_page_is_not_downloaded_again(phone):
    phone.site.log.clear()
    phone.open()
    end = time.time() + 5
    while not (own := [row for row in phone.site.log if row[1].startswith("sw=")]) and time.time() < end:
        time.sleep(0.05)
    assert [code for _, _, code in own] == [304]


@pytest.mark.parametrize("link", ["?guncelle=1", "?v=19_1766550000"])
def test_update_button_and_shared_link_wait_for_the_new_page(phone, link):
    site = phone.site
    publish(site, 2)
    assert phone.open(link) == "QV 2"
    assert phone.open() == "QV 2"
    # Ağ yanıt vermiyor: uygulama yine açılır
    site.fault["*"] = "askida"
    assert phone.open(link) == "QV 2"


def test_late_download_does_not_replace_a_newer_page(phone):
    site = phone.site
    late = site.hold = threading.Event()
    site.build = 2
    assert phone.open() == "QV 1"  # 2. sürüm arkada inmeye başladı, yolda kaldı
    end = time.time() + 5
    while site.hold and time.time() < end:
        time.sleep(0.05)
    assert site.hold is None
    site.build = 3
    phone.page.goto(site.url + "?guncelle=1")  # `open` değil: o, süren indirmeyi keser
    assert phone.page.title() == "QV 3"
    phone.wait_saved_page(3)
    late.set()
    phone.page.wait_for_timeout(500)
    assert phone.open() == "QV 3"


def test_unmarked_saved_page_is_marked_again(phone):
    """Sayfa saklanmış, "güncel" işareti yazılamamış: sayfa değişmese ve yanıt geç gelse de işaret geri gelir."""
    late = phone.site.hold = threading.Event()
    phone.page.evaluate("async () => (await caches.open('qv-shell-b1')).delete(new URL('./kayitli-sayfa-guncel', location).href)")
    assert phone.open() == "QV 1"
    late.set()
    phone.wait_copy("./kayitli-sayfa-guncel", True)


def test_full_storage_never_hides_fresh_page_or_data(phone):
    site = phone.site
    assert phone.data() == [1, None, 200]
    phone.cdp.send("Storage.overrideQuotaForOrigin", {"origin": site.origin, "quotaSize": 1000})
    publish(site, 2)
    site.orders = 2
    phone.open()
    assert phone.data() == [2, None, 200]
    # Yeni veri saklanamadı: eski kopya silinir, yoksa ağ gidince uygulamanın kendi sakladığı yeni listenin yerine geçer
    phone.wait_copy("./data.json", False)
    site.fault["data.json"] = "kopuk"
    assert phone.data() is None
    # Yeni sayfa saklanamadı: bundan sonra her açılış önce ağa sorar, ağ yoksa eski kopya açılır
    phone.wait_copy("./kayitli-sayfa-guncel", False)
    assert [phone.open(), phone.open()] == ["QV 2", "QV 2"]
    site.fault["*"] = "askida"
    assert phone.open() == "QV 1"
    # Yer açılınca yeni sürüm kendiliğinden kurulur
    site.fault.clear()
    phone.cdp.send("Storage.overrideQuotaForOrigin", {"origin": site.origin})
    phone.open()
    phone.wait_installed(2)
    assert phone.data() == [2, None, 200]
    phone.wait_copy("./data.json", True)
    site.fault["*"] = "askida"
    assert phone.open() == "QV 2"
    assert phone.data() == [2, "1", 200]


def test_orders_come_from_network_and_saved_copy_is_marked(phone):
    site = phone.site
    assert phone.data() == [1, None, 200]
    site.orders = 2
    site.slow = 2.0  # başlık hemen, gövde bekleme sınırından uzun sürede iner: kesilmez
    assert phone.data() == [2, None, 200]
    site.slow = 0.0
    site.fault["data.json"] = 503  # sunucu hatası gizlenmez, uygulama yedek kaynağı dener
    assert phone.data() == [None, None, 503]
    site.orders = 3
    site.fault["data.json"] = "yarim"  # yarım kalan yanıt sağlam kopyanın yerine geçmez
    assert phone.data() is None
    for fault in ("kopuk", "askida"):
        site.fault["data.json"] = fault
        start = time.time()
        assert phone.data() == [2, "1", 200]
        assert time.time() - start < 5  # sunucu 60 sn susuyor: beklemeyi sw.js kesmeli
    # Sürüm geçişi çevrimdışı veriyi silmez
    publish(site, 2)
    phone.open()
    phone.wait_installed(2)
    assert phone.data() == [2, "1", 200]


def test_other_pages_in_the_folder_do_not_replace_the_app(phone):
    assert phone.open("kilavuz.html") == "Kilavuz"
    phone.page.wait_for_timeout(300)
    phone.site.fault["*"] = "kopuk"
    assert phone.open() == "QV 1"


def test_font_and_qr_survive_version_change(phone):
    site = phone.site
    phone.use_cdn()
    phone.open()
    phone.cdn_status = 503
    assert [phone.text(url) for url in CDN] == ["hata"] * 3
    phone.cdn_status = 200  # hata yanıtı saklanmadı
    assert [phone.text(url) for url in CDN] == list(CDN.values())
    publish(site, 2)
    phone.open()
    phone.wait_installed(2)
    phone.cdn_status = None
    site.fault["*"] = "kopuk"
    assert phone.open() == "QV 2"
    assert [phone.text(url) for url in CDN] == list(CDN.values())
    assert sorted(phone.cdn_requests) == sorted(CDN)  # her dosya bir kez indi


def test_version_file_is_never_saved(phone):
    phone.open()
    phone.text("./version.json")
    phone.site.fault["*"] = "kopuk"
    assert phone.text("./version.json") is None
