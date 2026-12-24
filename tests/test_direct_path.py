"""Üretimde kullanılan doğrudan yol (takvim feed'i + belge uçları). Tarayıcısız: portal yanıtları sahtedir."""
from __future__ import annotations

import asyncio
import itertools
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import portal_audit
import scraper
from test_direct import DR_HTML, WAYBILL_HTML

DELIVERY, CRUISE_DELIVERY, RETURN, _CRUISE_RETURN = scraper.CALENDARS
BASE = "https://portal.test"
FEED = BASE + "/calendar/getContent.html?type=delivery"
OK_DR, OK_WAYBILL = (200, DR_HTML), (200, WAYBILL_HTML)


class Portal:
    """context.request yerine geçer; `answer(url, kaçıncı istek)` (kod, gövde) döner ya da hata fırlatır."""

    def __init__(self, feed=(200, "[]"), dr=OK_DR, waybill=OK_WAYBILL):
        self.answers = {"getContent": feed, scraper.DR_FORM_PATH: dr, scraper.WAYBILL_PATH: waybill}
        self.calls: list[str] = []
        self.request = self

    async def get(self, url, **_kw):
        self.calls.append(url)
        answer = next(value for part, value in self.answers.items() if part in url)
        code, body = answer(url, self.calls.count(url)) if callable(answer) else answer

        async def text():
            return body
        return SimpleNamespace(ok=code < 400, status=code, text=text)

    def count(self, part):
        return sum(part in url for url in self.calls)


def events(count, day="2026-11-26", status=5):
    return 200, json.dumps([{"id": 100 + n, "title": f"Acente<br>Otel {n}", "start": day, "status": status}
                            for n in range(count)])


def scrape(portal, settings, spec=DELIVERY, documents=None):
    page = SimpleNamespace(context=portal)
    return asyncio.run(scraper.scrape_calendar_direct(
        page, settings, spec, FEED, {} if documents is None else documents, float("inf")))


@pytest.fixture
def scrape_all(settings, monkeypatch):
    """Üretimdeki gibi dört takvimi tarar (menü bulunmuş, tıklama yolu kapalı)."""
    async def no_links(_page):
        return []

    async def menu(_page, _settings):
        return {spec.key: f"{BASE}{'/cruises' if spec.cruise else ''}/calendar/{spec.kind}Calendar.html"
                for spec in scraper.CALENDARS}

    monkeypatch.setattr(scraper, "collect_links", no_links)
    monkeypatch.setattr(scraper, "discover_calendar_urls", menu)
    production = scraper.replace(settings, base_url=BASE, click_fallback=False)
    return lambda portal: asyncio.run(scraper.scrape_all(SimpleNamespace(context=portal), production))


def seed(settings, count, day="2026-11-26", age=timedelta(minutes=20)):
    """Önceki senkrondan kalan data.json: belgesi okunmuş `count` teslimat."""
    orders = [{"id": str(100 + n), "date": day, "time": "", "title": "eski", "status": "confirmed",
               "location_name": "Bilinen Otel", "source_calendar": DELIVERY.name, "waybill": {"client": "Acente"},
               "dr_form": {"customer": "Acente", "clients": "7"}} for n in range(count)]
    document = {**scraper.empty_document(settings, datetime.now(timezone.utc) - age), "deliveries": orders}
    scraper.write_json_atomic(settings.output, document)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    async def instant(_seconds):
        return None
    monkeypatch.setattr(scraper.asyncio, "sleep", instant)


# ---- Geçici hatalar ---------------------------------------------------------

@pytest.mark.parametrize("failure", [502, 429, ConnectionError("bağlantı koptu")])
def test_quick_temporary_error_is_retried(settings, failure):
    def answer(_url, attempt):
        if attempt == 3:
            return events(1)
        if isinstance(failure, Exception):
            raise failure
        return failure, ""

    orders, errors = scrape(Portal(feed=answer), settings)
    assert (len(orders), errors) == (1, 0)


def test_missing_page_and_slow_error_are_not_retried(settings, monkeypatch):
    missing = Portal(feed=(404, ""))
    assert scrape(missing, settings) is None and len(missing.calls) == 1
    clock = itertools.count(step=29)  # her saat okuması 29 sn ilerler: yanıtlar geç geliyor
    monkeypatch.setattr(scraper.time, "monotonic", lambda: next(clock))
    slow = Portal(feed=(504, ""))
    assert scrape(slow, settings) is None and len(slow.calls) == 1


@pytest.mark.parametrize("codes, opened", [((503, 200), 200), ((503, 503, 503), 503), ((404,), 404)])
def test_page_is_reopened_after_a_server_error(settings, codes, opened):
    answers = iter(codes)

    class Page:
        async def goto(self, _url, **_kw):
            return SimpleNamespace(status=next(answers))

        async def wait_for_load_state(self, *_args, **_kw):
            return None

    assert asyncio.run(scraper.goto(Page(), BASE + "/login.html", settings)).status == opened
    assert next(answers, None) is None


# ---- Takvim eksik ya da bozuk ----------------------------------------------

@pytest.mark.parametrize("count", [0, 3, 15])
def test_truncated_feed_never_replaces_known_orders(settings, count):
    seed(settings, 20)
    assert scrape(Portal(feed=events(count)), settings) is None


def test_small_shrink_is_normal(settings):
    seed(settings, 20)
    assert len(scrape(Portal(feed=events(17)), settings)[0]) == 17


def test_lasting_smaller_calendar_is_accepted_but_an_empty_one_is_not(settings):
    seed(settings, 20, age=timedelta(hours=7))
    assert len(scrape(Portal(feed=events(3)), settings)[0]) == 3
    assert scrape(Portal(feed=events(0)), settings) is None


@pytest.mark.parametrize("start", [1e18, -1e13, float("nan"), float("inf"), 10**400])
def test_one_malformed_event_does_not_stop_the_sync(settings, start):
    feed = json.dumps([{"id": 1, "title": "x", "start": start}, *json.loads(events(1)[1])])
    assert len(scrape(Portal(feed=(200, feed)), settings)[0]) == 1


@pytest.mark.parametrize("status", [float("inf"), float("nan")])
def test_malformed_status_is_unknown_and_does_not_stop_the_sync(settings, status):
    orders, _errors = scrape(Portal(feed=events(1, status=status)), settings)
    assert orders[0]["status"] == ""


def test_unreadable_cruise_calendar_never_falls_back_to_the_main_feed(scrape_all):
    portal = Portal(feed=lambda url, _attempt: (404, "") if "/cruises/" in url else events(1))
    results, errors = scrape_all(portal)
    assert {key: orders and len(orders) for key, orders in results.items()} == {
        "delivery": 1, "cruise_delivery": None, "return": 1, "cruise_return": None}
    assert errors == 0 and portal.count("getContent") == 4  # her feed bir kez
    assert portal.count("/order/") == 2  # sipariş iki takvimde; D&R + WayBill bir kez indirilir


# ---- Sipariş belgeleri ------------------------------------------------------

@pytest.mark.parametrize("dr", [(500, ""), (200, ""), (200, "<div>PHP error</div>"),
                                (200, "<form><input type='password'></form>"),
                                # Sayfa ekipman tablosundan önce ya da tablonun ortasında kesilmiş
                                (200, DR_HTML.split('<table id="delivered-retruned"')[0] + "Fatal error"),
                                (200, DR_HTML.split("<tr><td># Battery")[0])])
def test_unreadable_documents_keep_the_known_details(settings, dr):
    seed(settings, 1)
    orders, errors = scrape(Portal(feed=events(1, day="2026-11-27", status=2), dr=dr), settings)
    assert errors == 1
    assert orders[0]["dr_form"]["clients"] == "7" and orders[0]["location_name"] == "Bilinen Otel"
    # Durum ve gün yine portalın takviminden gelir; eski bilgiyle tahmin edilmez
    assert (orders[0]["status"], orders[0]["date"], orders[0]["title"]) == (
        "delivered", "2026-11-27", "Acente · Otel 0")


def test_form_without_equipment_or_return_station_value_is_complete():
    """Ekipmanı henüz girilmemiş sipariş ve boş istasyon alanı arıza değildir."""
    head, rest = DR_HTML.split("<tr><td># QV9 TX")
    form = head + rest[rest.index("</table>"):].replace("<td>Istanbul</td>", "<td></td>")
    assert scraper.dr_form_complete(form)
    assert not scraper.parse_dr_form_tables(form)["dr_form"].get("equipment")


def test_hanging_documents_stop_after_the_time_budget(scrape_all, settings, monkeypatch):
    """Belge uçları asılıyken senkron adım sınırına takılmaz: kalanlar istenmez, takvim yine işlenir."""
    clock = [0.0]
    monkeypatch.setattr(scraper.time, "monotonic", lambda: clock[0])

    def hang(_url, _attempt):
        clock[0] += 30
        raise TimeoutError

    seed(settings, 60)
    feed = 200, json.dumps(json.loads(events(60, status=2)[1])[::-1])  # takvim gün sırasına uymayabilir
    portal = Portal(feed=lambda url, _attempt: events(0) if "/cruises/" in url else feed, dr=hang)
    results, errors = scrape_all(portal)

    assert scraper.DOCUMENT_BUDGET_SECONDS <= clock[0] <= scraper.DOCUMENT_BUDGET_SECONDS + 60
    assert portal.count("getContent") == 4 and errors == 120  # iki takvimde 60'ar sipariş okunamadı
    assert {order["status"] for order in results["delivery"]} == {"delivered"}
    assert {order["dr_form"]["clients"] for order in results["delivery"]} == {"7"}


def test_nearest_orders_are_read_before_the_time_budget_ends(scrape_all, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(scraper.time, "monotonic", lambda: clock[0])

    def slow(_url, _attempt):
        clock[0] += 100
        return OK_DR

    days = [{"id": day, "title": "x", "start": f"2026-11-{day}", "status": 5} for day in range(30, 24, -1)]
    results, _errors = scrape_all(Portal(feed=(200, json.dumps(days)), dr=slow))
    read = [order["date"][-2:] for order in results["delivery"] if order["dr_form"]["customer"]]
    assert read == ["25", "26", "27"]


def test_far_order_is_read_again_in_every_sync(settings):
    settings = scraper.replace(settings, window_days=32)
    seed(settings, 1, day="2026-12-20")
    orders, _errors = scrape(Portal(feed=events(1, day="2026-12-20")), settings)
    assert orders[0]["dr_form"]["clients"] == "32" and orders[0]["location_name"] == "Demo Otel Sultanahmet"


def test_documents_are_downloaded_once_for_both_calendars(settings):
    portal, documents = Portal(feed=events(1)), {}
    delivery, returned = (scrape(portal, settings, spec, documents)[0][0] for spec in (DELIVERY, RETURN))
    assert portal.count("/order/") == 2  # D&R + WayBill
    assert (delivery["type"], returned["type"]) == ("delivery", "return")
    assert delivery["dr_form"] == returned["dr_form"]
    assert delivery["waybill"] is not returned["waybill"]  # kayıtlar birbirini değiştiremez


@pytest.mark.parametrize("bad, readable", [({"dr": (404, "")}, False), ({"waybill": (200, "<div>PHP error</div>")}, True)])
def test_incomplete_documents_are_asked_again_in_the_other_calendar(settings, bad, readable):
    portal, documents = Portal(feed=events(1), **bad), {}
    results = [scrape(portal, settings, spec, documents) for spec in (DELIVERY, RETURN)]
    assert [errors for _orders, errors in results] == [int(not readable)] * 2
    assert portal.count(scraper.DR_FORM_PATH) == 2 and not documents


# ---- Tarayıcı ve oturum -----------------------------------------------------

@pytest.mark.parametrize("start", [
    scraper.run, lambda settings: portal_audit.run_audit(settings, {}, [], 1, 1)], ids=["scraper", "portal_audit"])
def test_scripts_open_the_browser_through_launch_browser(settings, monkeypatch, start):
    """Doğrudan chromium.launch çağrılırsa hazır Chrome (QV_BROWSER_CHANNEL) kullanılmaz."""
    import playwright.async_api

    opened = []

    class Playwright:
        async def __aenter__(self):
            return "playwright"

        async def __aexit__(self, *_exc):
            return None

    class Browser:
        async def close(self):
            opened.append("kapandı")

    async def launch_browser(driver, used):
        opened.append((driver, used))
        return Browser()

    async def rejected(_browser, _settings):
        return None

    monkeypatch.setattr(playwright.async_api, "async_playwright", Playwright)
    monkeypatch.setattr(scraper, "launch_browser", launch_browser)
    monkeypatch.setattr(scraper, "login_with_fallback", rejected)
    monkeypatch.setattr(scraper, "finish", lambda *_args: scraper.EXIT_LOGIN)
    asyncio.run(start(settings))
    assert opened == [("playwright", settings), "kapandı"]


def test_basic_credentials_are_sent_with_the_first_request(settings):
    """Yoksa Playwright her isteği önce 401 alıp ikinci kez gönderir (portala iki kat istek)."""
    options = {}

    class Context:
        def set_default_timeout(self, _ms):
            return None

        async def add_init_script(self, _script):
            return None

    class Browser:
        async def new_context(self, **kw):
            options.update(kw)
            return Context()

    asyncio.run(scraper.new_context(Browser(), settings))
    assert options["http_credentials"] == {
        "username": "test-kullanici", "password": "test-sifre-123", "send": "always"}
