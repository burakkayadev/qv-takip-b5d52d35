"""Uygulamanın işlem akışı: telefon → aracı → GitHub → sonuç.

Gerçek tarayıcıda çalışır; aracı (Google Apps Script) ve sipariş verisi sahtedir, hiçbir istek
gerçek Quietvox'a ya da GitHub'a gitmez.
"""
from __future__ import annotations

import functools
import http.server
import json
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
RELAY = "https://script.google.com/macros/s/TEST_araci/exec"
PASSWORD = "deneme-sifresi-123"
CORS = {"access-control-allow-origin": "*"}


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D102
        pass


def make_order(n: int, kind: str, day: str, status: str = "confirmed") -> dict:
    qv = f"20009990{n:02d}"
    place = f"Deneme Oteli {n:02d}\nÖrnek Cd. No:{n}\nİstanbul"
    return {
        "id": qv, "type": kind, "date": day, "time": "", "title": f"Deneme Tur · Deneme Oteli {n:02d}",
        "location_name": f"Deneme Oteli {n:02d}", "status": status,
        "waybill": {"tour_manager_name": "Deneme Rehber", "tour_manager_phone": "+900000000000",
                    "tour_reference": f"REF-{n}", "qv_id": qv, "client": "Deneme Tur", "delivery_location": place,
                    "delivery_phone": "+900000000001", "return_location": place, "tour_start": day, "tour_end": day},
        "dr_form": {"customer": "Deneme Tur", "reference": f"REF-{n}", "qv_booking_id": qv, "clients": "10", "groups": "1",
                    "instruction_language": "English", "service_start_date": day, "delivery_station": "Istanbul", "qr_content": qv,
                    "equipment": [{"item": "QV9 TX EU(QV9.2)", "quantity": "1", "weight": "", "return_quantity": "1"},
                                  {"item": "QV9 RX EU(QV9.1)", "quantity": "11", "weight": "", "return_quantity": "11"}],
                    "total_weight": "3 Kg"},
        "raw": {},
    }


class World:
    """Sahte aracı + sahte veri."""

    def __init__(self):
        today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
        self.today = today.isoformat()
        tomorrow = (today + timedelta(days=1)).isoformat()
        self.deliveries = [make_order(n, "delivery", tomorrow) for n in range(1, 18)]
        self.returns = [make_order(50, "return", self.today, "delivered")]
        self.dispatches: list[dict] = []
        self.runs: list[dict] = []
        self.password = PASSWORD
        self.lose_answers = 0      # istek ulaşır ama yanıt telefona dönmez
        self.dispatch_status = 204
        self.cancelled: list[str] = []   # "Vazgeç" ile aracıya bildirilen siparişler

    def data(self) -> dict:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"schema_version": 1, "status": "ok", "status_message": "", "generated_at": now,
                "deliveries": self.deliveries, "returns": self.returns}

    def on_data(self, route):
        route.fulfill(status=200, headers=CORS, content_type="application/json", body=json.dumps(self.data()))

    def on_relay(self, route):
        req = json.loads(route.request.post_data)
        if req["sifre"] != self.password:
            return self.reply(route, 401, {"message": "Şifre yanlış"})
        path = req["yol"]
        if path == "/durum":
            now = int(datetime.now(timezone.utc).timestamp() * 1000)
            return self.reply(route, 200, {"sonKontrol": now, "sonSaglam": now, "uyari": False, "anahtarUyari": False, "onarim": None})
        if path.endswith("/dispatches"):
            if self.dispatch_status != 204:
                return self.reply(route, self.dispatch_status, {})
            if req["istek"] not in [d["istek"] for d in self.dispatches]:  # aracı aynı numarayı bir kez çalıştırır
                self.dispatches.append({"istek": req["istek"], "yol": path, **req["govde"].get("inputs", {})})
                if "action.yml" in path:
                    inputs = req["govde"]["inputs"]
                    tag = f"{inputs['istek']} · " if inputs.get("istek") else ""  # action.yml run-name ile aynı biçim
                    self.runs.insert(0, {
                        "id": 1000 + len(self.runs), "status": "queued", "conclusion": None, "html_url": "https://github.com/x",
                        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "display_title": f"{inputs['action']} · {tag}{inputs['order_ids']} · {inputs['order_date']}"})
            if self.lose_answers:
                self.lose_answers -= 1
                return route.abort()
            return self.reply(route, 204, None)
        if path == "/vazgec":
            self.cancelled.append(req["govde"]["siparis"])
            return self.reply(route, 200, {})
        if "action.yml/runs" in path:
            count = re.search(r"per_page=(\d+)", path)
            return self.reply(route, 200, {"workflow_runs": self.runs[:int(count[1]) if count else 30]})
        if "/runs" in path:
            return self.reply(route, 200, {"workflow_runs": []})
        return self.reply(route, 200, {"state": "active"})

    @staticmethod
    def reply(route, code, body):
        route.fulfill(status=200, headers=CORS, content_type="application/json", body=json.dumps({"kod": code, "veri": body}))

    def finish(self, conclusion: str):
        self.runs[0].update(status="completed", conclusion=conclusion)


@pytest.fixture(scope="module")
def site():
    handler = functools.partial(QuietHandler, directory=str(ROOT))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/index.html"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def app(site, browser):
    """(sayfa, dünya): PIN geçilmiş, aracıya bağlı telefon."""
    yield from open_app(site, browser, connected=True)


@pytest.fixture
def new_phone(site, browser):
    yield from open_app(site, browser, connected=False)


def open_app(site, browser, connected):
    world = World()
    ctx = browser.new_context(viewport={"width": 375, "height": 812}, service_workers="block", locale="tr-TR")
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    pin = html.split("PIN_DEFAULT", 1)[1].split("sha: '", 1)[1][:64]
    store = {"qv.pin.ok.v1": pin}
    if connected:
        store["qv.araci.v1"] = json.dumps({"adres": RELAY, "sifre": PASSWORD})
    ctx.add_init_script("if (!sessionStorage.kuruldu) { sessionStorage.kuruldu = 1; const s = " + json.dumps(store) +
                        "; for (const k in s) localStorage.setItem(k, s[k]); }")
    # Beklenmeyen hiçbir dış istek gerçek bir sunucuya ulaşmasın
    ctx.route(lambda url: not url.startswith("http://127.0.0.1"), lambda r: r.abort())
    ctx.route("**/data.json*", world.on_data)
    ctx.route("https://script.google.com/**", world.on_relay)
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.clock.install()
    page.goto(site)
    page.wait_for_selector("#list .card")
    yield page, world
    ctx.close()
    assert not errors, errors


def card(page, n):
    return page.locator(f'#list .card[data-qv-id="20009990{n:02d}"]')


def press(page, n):
    card(page, n).locator(".primary .check").click()


def confirm(page):
    page.locator("#dlg button", has_text="Onayla ve gönder").click()


def later(page, seconds):
    page.clock.run_for(seconds * 1000)
    page.wait_for_timeout(150)


def orders_in(dispatch):
    return dispatch["order_ids"].split(",")


def test_phone_connects_with_only_a_password(new_phone):
    page, world = new_phone
    page.evaluate("localStorage.setItem('qv.github.v1', JSON.stringify({token: 'eski'}))")
    page.evaluate("document.getElementById('btn-settings').click()")
    dlg = page.locator("#dlg")
    dlg.locator('input[type="url"]').fill(RELAY)
    dlg.get_by_placeholder("Uygulama şifresi").fill("yanlis-sifre-000")
    dlg.locator("button", has_text="Bağlan ve dene").click()
    expect(dlg).to_contain_text("Şifre yanlış.")
    assert page.evaluate("localStorage.getItem('qv.araci.v1')") is None
    dlg.get_by_placeholder("Uygulama şifresi").fill(PASSWORD)
    dlg.locator("button", has_text="Bağlan ve dene").click()
    expect(page.locator("#toast")).to_contain_text("Telefon bağlandı")
    assert page.evaluate("localStorage.getItem('qv.github.v1')") is None, "eski GitHub anahtarı telefondan silinmeli"


def test_prepared_is_sent_once_and_followed_until_verified(app):
    page, world = app
    press(page, 1)
    confirm(page)
    btn = card(page, 1).locator(".primary .check")
    expect(btn).to_contain_text("Gönderildi")
    assert len(world.dispatches) == 1
    sent = world.dispatches[0]
    assert (sent["action"], sent["order_id"]) == ("delivered", "2000999001")

    world.runs[0]["status"] = "in_progress"
    later(page, 13)
    expect(btn).to_contain_text("işleniyor")
    press(page, 1)  # beklerken dokunmak ikinci kez göndermemeli
    later(page, 2)
    assert len(world.dispatches) == 1

    world.finish("success")
    later(page, 13)
    expect(btn).to_contain_text("Quietvox'ta doğrulandı")
    expect(btn).to_have_attribute("aria-pressed", "false")  # yeşil tik yalnızca gerçek veriyle

    world.deliveries[0]["status"] = "delivered"
    later(page, 46)
    expect(card(page, 1)).to_have_count(0)  # veri gelince "Önceden Alınanlar"a geçer
    assert page.evaluate("localStorage.getItem('qv.pending.v1')") in (None, "{}")


def test_offline_action_survives_reload_and_is_sent_when_online(app):
    page, world = app
    page.context.set_offline(True)
    press(page, 2)
    page.locator("#dlg button", has_text="Sıraya al").click()
    expect(card(page, 2)).to_contain_text("internet gelince gönderilecek")
    assert world.dispatches == []
    page.context.set_offline(False)
    page.reload()
    expect(card(page, 2)).to_contain_text("Gönderildi")
    assert [orders_in(d)[0][:10] for d in world.dispatches] == ["2000999002"]


def test_lost_answer_does_not_send_twice(app):
    page, world = app
    world.lose_answers = 1
    press(page, 3)
    confirm(page)
    expect(card(page, 3)).to_contain_text("yeniden denenecek")
    later(page, 16)
    expect(card(page, 3)).to_contain_text("Gönderildi")
    assert len(world.runs) == 1


def test_failure_is_visible_and_can_be_resent(app):
    page, world = app
    press(page, 4)
    confirm(page)
    expect(card(page, 4)).to_contain_text("Gönderildi")
    world.finish("failure")
    later(page, 13)
    expect(card(page, 4)).to_contain_text("İşlenemedi")
    page.locator("button, .banner", has_text="işlem Quietvox'a işlenemedi").first.click()
    page.locator("#ekran-sistem .act-row button", has_text="Tekrar gönder").click()
    expect(page.locator("#ekran-sistem .act-row")).to_contain_text("sonucu bekleniyor")
    assert len(world.dispatches) == 2
    assert world.dispatches[0]["istek"] != world.dispatches[1]["istek"]
    # Eski (başarısız) çalıştırma yeni gönderimin sonucu sanılmamalı
    later(page, 13)
    expect(page.locator("#ekran-sistem .act-row")).to_contain_text("sonucu bekleniyor")


def test_guard_rerun_turns_failure_into_success(app):
    page, world = app
    press(page, 5)
    confirm(page)
    expect(card(page, 5)).to_contain_text("Gönderildi")
    world.finish("failure")
    later(page, 13)
    expect(card(page, 5)).to_contain_text("İşlenemedi")
    world.finish("success")  # bekçi aynı çalıştırmayı yeniden başlattı ve başarılı oldu
    later(page, 91)
    expect(card(page, 5)).to_contain_text("Quietvox'ta doğrulandı")


def test_wrong_password_keeps_action_queued_with_reason(app):
    page, world = app
    world.password = "degisti-000000"
    press(page, 6)
    confirm(page)
    expect(card(page, 6)).to_contain_text("uygulama şifresi kabul edilmedi")
    assert world.dispatches == []
    world.password = PASSWORD
    later(page, 16)
    expect(card(page, 6)).to_contain_text("Gönderildi")
    assert len(world.dispatches) == 1


def test_rejected_request_is_marked_failed(app):
    page, world = app
    world.dispatch_status = 422
    press(page, 7)
    confirm(page)
    expect(card(page, 7)).to_contain_text("İşlenemedi (istek kabul edilmedi (422))")


def test_bulk_send_is_split_into_chunks(app):
    page, world = app
    page.locator("#btn-filters").click()
    page.locator("#btn-select").click()
    page.locator("#bulk-all").click()
    page.locator("#bulkbar .bulk-go").click()
    page.locator("#dlg .btn-print").first.click()
    expect(page.locator("#list .check.waiting")).to_have_count(17)
    assert [len(orders_in(d)) for d in world.dispatches] == [15, 2]
    assert len({o for d in world.dispatches for o in orders_in(d)}) == 17


def test_return_is_sent_as_returned(app):
    page, world = app
    page.evaluate("document.getElementById('nav-returns').click()")
    press(page, 50)
    confirm(page)
    expect(card(page, 50)).to_contain_text("Gönderildi")
    assert world.dispatches[0]["action"] == "returned"


def test_system_screen_starts_sync(app):
    page, world = app
    page.evaluate("document.getElementById('btn-system').click()")
    screen = page.locator("#ekran-sistem")
    screen.locator("summary", has_text="Ayrıntılar").click()
    expect(screen.locator(".sys-row", has_text="Bekçi")).to_contain_text("kontrol etti")
    screen.locator("button", has_text="Şimdi senkronla").click()
    expect(screen.locator(".sys-row", has_text="Senkron")).to_contain_text("başlatıldı")
    assert "sync.yml" in world.dispatches[0]["yol"]


# Hiçbir kâğıtta resmî belge adı yazmaz; başlık yalnızca QUIETVOX'tur
DOCUMENT_NAMES = re.compile(r"irsali|waybill|fatura|invoice|sevk|makbuz|fişi?\b|tutana|belge|evrak|form(u|lar)?\b|resm[iî]|delivery|receipt")


def paper_text(page):
    return page.evaluate("document.getElementById('print-sheets').textContent").replace("İ", "i").replace("I", "ı").lower()


@pytest.mark.parametrize("mode", ["waybill", "form", "both"])
def test_printed_papers_have_no_official_document_name(app, mode):
    page, _ = app
    page.evaluate("window.print = () => { window.basildi = true; }")
    page.locator("#list .card .qbtn", has_text="Yazdır").first.click()
    page.locator(f'#dlg [data-print-mode="{mode}"] .btn-print').click()
    later(page, 3)
    assert page.evaluate("window.basildi")
    paper = paper_text(page)
    assert "quıetvox" in paper
    assert not DOCUMENT_NAMES.search(paper), DOCUMENT_NAMES.search(paper)
    assert "irsaliye" not in page.evaluate("document.documentElement.textContent").replace("İ", "i").lower()


@pytest.mark.parametrize("opener, button", [("btn-summary", "Yazdır (A4)"), ("tab-prep", "Listeyi yazdır (A4)")])
def test_printed_lists_have_no_official_document_name(app, opener, button):
    page, _ = app
    page.evaluate("window.print = () => { window.basildi = true; }")
    page.evaluate("id => document.getElementById(id).click()", opener)
    page.get_by_role("button", name=button).click()
    later(page, 3)
    assert page.evaluate("window.basildi")
    assert "deneme oteli 01" in paper_text(page)
    assert not DOCUMENT_NAMES.search(paper_text(page)), DOCUMENT_NAMES.search(paper_text(page))


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_first_card_is_high_and_nothing_overflows(app, scheme):
    page, _ = app
    page.evaluate("s => document.documentElement.setAttribute('data-theme', s)", scheme)
    top = page.locator("#list .card").first.bounding_box()["y"]
    assert top < 420, f"ilk sipariş ekranın altına kaymış: {top}px"
    page.locator("#list .card details.more summary").first.click()
    assert page.evaluate("document.documentElement.scrollWidth") <= 375
