"""qv_action.py uçtan uca: gerçek Chromium ile yerel sahte portala karşı (Quietvox'a bağlanmaz)."""
from __future__ import annotations

import asyncio
import dataclasses
from datetime import date
from types import SimpleNamespace

import pytest

pytest.importorskip("playwright")

import mock_portal  # noqa: E402
import notify_mail  # noqa: E402
import qv_action  # noqa: E402
import scraper  # noqa: E402

DAY = "2026-12-25"
IDS = ["2000900001", "2000900002"]
DELIVERED, RETURNED = qv_action.ACTIONS["delivered"], qv_action.ACTIONS["returned"]


def order(status: int, *days: str) -> dict:
    return {"status": status, "days": list(days or (DAY,)), "counts": ["", "", ""]}


@pytest.fixture
def portal():
    instance = mock_portal.MockPortal({})
    yield instance
    instance.stop()


@pytest.fixture
def messages(monkeypatch, tmp_path):
    """Gönderilen ntfy bildirimleri; beklemeler kısaltılır, kanıtlar geçici klasöre yazılır."""
    sent: list[str] = []
    monkeypatch.setattr(scraper, "send_ntfy", lambda settings, message, **kwargs: sent.append(message))
    monkeypatch.setattr(notify_mail, "send_action_failure_alert", lambda *args: None)
    monkeypatch.setattr(qv_action, "ROUND_PAUSES_S", (0, 0))
    monkeypatch.setattr(qv_action, "VERIFY_PAUSE_MS", 0)
    monkeypatch.setattr(qv_action, "EVENT_WAIT_STEPS", 40)
    monkeypatch.setattr(qv_action, "DEBUG_DIR", tmp_path / "debug")
    return sent


def run(portal, tmp_path, spec, ids, dry_run=False, elapsed=0, **env) -> int:
    settings = scraper.load_settings({
        "QV_BASE_URL": portal.url, "QV_USER": mock_portal.USER, "QV_PASS": mock_portal.PASSWORD,
        "QV_COOKIES": str(tmp_path / "cookies.json"), "QV_OUTPUT": str(tmp_path / "data.json"), **env})
    return asyncio.run(qv_action.run_many(
        settings, spec, [(oid, date.fromisoformat(DAY)) for oid in ids], dry_run, elapsed))


def test_toplu_teslimde_yapilabilenler_bir_kez_yazilir_kalanlar_tek_tek_bildirilir(portal, messages, tmp_path):
    portal.orders.update({
        "2000900001": order(5),
        "2000900002": order(2),  # zaten Delivered
        "2000900003": order(5, "2026-12-27"),  # teslim günü portalda değişmiş
        "2000900004": order(5, DAY, "2026-12-28"),  # iki güne bölünmüş teslimat
        "2000900005": order(4),  # iptal edilmiş
        "2000900006": order(6),  # iadesi alınmış
        "2000900007": order(5, "2027-01-12"),  # başka aya taşınmış
    })
    assert run(portal, tmp_path, DELIVERED, list(portal.orders)) == qv_action.EXIT_ORDERS

    assert portal.saves == [("2000900001", 2), ("2000900003", 2), ("2000900004", 2)]
    assert portal.sms == 0
    assert [entry["status"] for entry in portal.orders.values()] == [2, 2, 2, 2, 4, 6, 5]
    assert len(messages) == 4
    assert "✅ 4 sipariş" in messages[0] and "2000900001, 2000900002, 2000900003, 2000900004" in messages[0]
    for message, expected in zip(messages[1:], (("2000900005", "iptal edilmiş"), ("2000900006", "iadesi alınmış"),
                                                ("2000900007", "takvimde bulunamadı"))):
        assert message.startswith("❌") and all(part in message for part in expected)


def test_kapanmis_siparise_iade_yazilmaz_nedeni_soylenir(portal, messages, tmp_path):
    closed = {"2000900001": (3, "kayıp"), "2000900002": (4, "iptal edilmiş"), "2000900003": (8, "mükerrer")}
    portal.orders.update({oid: order(status) for oid, (status, _) in closed.items()})
    assert run(portal, tmp_path, RETURNED, list(closed)) == qv_action.EXIT_ORDERS

    assert portal.saves == [] and len(messages) == 3
    for message, (oid, (_, reason)) in zip(messages, closed.items()):
        assert message.startswith(f"❌ Sipariş {oid} ") and f"Quietvox'ta {reason} görünüyor" in message


@pytest.mark.parametrize("lost", [False, True])
def test_iade_adetleri_yazilir_portal_saklamazsa_uyarilir(portal, messages, tmp_path, lost):
    portal.orders["2000900001"] = order(2)
    portal.lose_counts = lost
    assert run(portal, tmp_path, RETURNED, ["2000900001"]) == qv_action.EXIT_OK

    assert portal.saves == [("2000900001", 6)]
    assert portal.orders["2000900001"]["counts"] == (["", "", ""] if lost else ["1", "32", "3"])
    assert [message[0] for message in messages] == (["⚠", "✅"] if lost else ["✅"])
    if lost:
        assert "iade adetleri" in messages[0] and "2. kalem boş (yazılan 32)" in messages[0]


def test_kaydin_yaniti_kaybolsa_da_iade_adetleri_denetlenir(portal, messages, tmp_path, monkeypatch):
    """İlk tur kaydeder ama yanıt gelmez; ikinci tur siparişi zaten Returned bulur."""
    monkeypatch.setattr(qv_action, "SAVE_TIMEOUT_MS", 1000)
    portal.orders["2000900001"] = order(2)
    portal.lose_counts = portal.lose_answer = True
    assert run(portal, tmp_path, RETURNED, ["2000900001"]) == qv_action.EXIT_OK
    assert portal.saves == [("2000900001", 6)]
    assert [message[0] for message in messages] == ["⚠", "✅"] and "2. kalem boş (yazılan 32)" in messages[0]


def test_onceden_returned_olanin_elle_duzeltilen_adetlerine_karisilmaz(portal, messages, tmp_path):
    portal.orders["2000900001"] = {**order(6), "counts": ["1", "30", "0"]}
    assert run(portal, tmp_path, RETURNED, ["2000900001"]) == qv_action.EXIT_OK
    assert portal.saves == [] and [message[0] for message in messages] == ["✅"]


def test_oturum_dusunce_yeniden_girilip_devam_edilir(portal, messages, tmp_path, monkeypatch):
    monkeypatch.setattr(qv_action, "ROUND_PAUSES_S", ())  # sonraki tur yeniden girdiği için hatayı örter
    ids = ["2000900001", "2000900002"]
    portal.orders.update({oid: order(5) for oid in ids})
    portal.drop_session_after_save = True
    assert run(portal, tmp_path, DELIVERED, ids) == qv_action.EXIT_OK
    assert portal.saves == [(oid, 2) for oid in ids]
    assert portal.logins == 3


@pytest.mark.parametrize("trouble", ["site kapalı", "tarayıcı çöktü"])
def test_gecici_ariza_sonraki_turda_toparlanir(portal, messages, tmp_path, monkeypatch, trouble):
    ids = ["2000900001", "2000900002"]
    portal.orders.update({oid: order(5) for oid in ids})
    if trouble == "site kapalı":
        portal.closed = True
        monkeypatch.setattr(qv_action, "ROUND_PAUSES_S", (0,))
        launch, launches = scraper.launch_browser, []

        async def launch_and_reopen(*args):
            launches.append(1)
            portal.closed = len(launches) == 1
            return await launch(*args)
        monkeypatch.setattr(scraper, "launch_browser", launch_and_reopen)
    else:
        process, calls = qv_action.process_order, []

        async def crash_on_second_order(page, *args):
            calls.append(1)
            if len(calls) == 2:
                await page.context.browser.close()
            return await process(page, *args)
        monkeypatch.setattr(qv_action, "process_order", crash_on_second_order)
    assert run(portal, tmp_path, DELIVERED, ids) == qv_action.EXIT_OK
    assert portal.saves == [(oid, 2) for oid in ids]
    assert len(messages) == 1 and "✅ 2 sipariş" in messages[0]


@pytest.mark.parametrize("status, stale, shown", [
    (5, "feed", "feed=5"),
    (5, "pencere", "pencere=5/Confirmed"),
    (5, "form", "form=5"),
    (2, "feed", "feed=5"),  # zaten Delivered: kaydedilmez ama yine de doğrulanır
])
def test_uc_okumadan_biri_tutmazsa_dogrulandi_denmez(portal, messages, tmp_path, monkeypatch, status, stale, shown):
    monkeypatch.setattr(qv_action, "ROUND_PAUSES_S", ())
    portal.orders["2000900001"] = order(status)
    portal.stale = stale
    assert run(portal, tmp_path, DELIVERED, ["2000900001"]) == qv_action.EXIT_ORDERS
    assert portal.saves == ([("2000900001", 2)] if status == 5 else [])
    assert len(messages) == 1 and "portalda doğrulanamadı" in messages[0] and shown in messages[0]


# --- Hazır Chrome iş sırasında bozulursa (tarayıcı gerçekten çökertilir / sayfa yanıtsız bırakılır) -------

@pytest.fixture
def broken_browser(portal, monkeypatch):
    """`break_at(n, how)`: n. pencere açılışından başlayarak her seferinde tarayıcıyı bozar."""
    launch, open_dialog, opened = scraper.launch_browser, qv_action.open_edit_dialog, []

    async def launch_chromium(playwright, settings):  # test makinesinde Google Chrome olmayabilir
        return await launch(playwright, dataclasses.replace(settings, browser_channel=""))

    def break_at(number, how):
        async def open_and_break(page, *args):
            opened.append(1)
            if len(opened) >= number:
                if how == "çöktü":
                    session = await page.context.new_cdp_session(page)
                    crash = asyncio.ensure_future(session.send("Page.crash"))  # yanıtı ancak tarayıcı kapanınca gelir
                    crash.add_done_callback(lambda task: task.cancelled() or task.exception())
                    await asyncio.sleep(0.3)
                portal.hang = how == "takıldı"
            return await open_dialog(page, *args)
        monkeypatch.setattr(qv_action, "open_edit_dialog", open_and_break)
        return opened
    monkeypatch.setattr(scraper, "launch_browser", launch_chromium)
    monkeypatch.setattr(qv_action, "EVIDENCE_TIMEOUT_S", 0.5)
    monkeypatch.setattr(qv_action, "TIME_BUDGET_S", 120)  # asılı kalan iş testi 16 dakika bekletmesin
    monkeypatch.setattr(qv_action, "LAST_ORDER_S", 1)
    yield break_at
    portal.hang = False


@pytest.mark.parametrize("number, how", [(3, "çöktü"), (1, "takıldı")])  # 1: ilk sipariş, 2: doğrulaması, 3: ikinci sipariş
def test_hazir_chrome_bozulursa_is_chromiuma_birakilir(portal, messages, tmp_path, broken_browser, number, how):
    portal.orders.update({oid: order(5) for oid in IDS})
    opened = broken_browser(number, how)
    code = run(portal, tmp_path, DELIVERED, IDS, QV_BROWSER_CHANNEL="chrome",
               QV_NAV_TIMEOUT_MS="1500" if how == "takıldı" else "")
    assert code == qv_action.EXIT_BROWSER
    assert len(opened) == number  # bozuk tarayıcıyla sürdürülmez
    assert messages == []  # sonucu Chromium ile çalışan deneme bildirir


def test_sayfa_yanit_vermezse_kanit_toplarken_asili_kalinmaz(portal, messages, tmp_path, monkeypatch, broken_browser):
    monkeypatch.setattr(qv_action, "ROUND_PAUSES_S", ())
    portal.orders.update({oid: order(5) for oid in IDS})
    broken_browser(1, "takıldı")
    assert run(portal, tmp_path, DELIVERED, IDS, QV_NAV_TIMEOUT_MS="1500") == qv_action.EXIT_ORDERS
    assert len(messages) == 1 and "2 sipariş" in messages[0]
    assert "İŞLENEMEDİ: Quietvox sayfası zamanında yanıt vermedi (" in messages[0] and "Timeout" in messages[0]


def test_deneme_kipi_kaydetmez(portal, messages, tmp_path):
    portal.orders["2000900001"] = order(2)
    assert run(portal, tmp_path, RETURNED, ["2000900001"], dry_run=True) == qv_action.EXIT_OK
    assert portal.saves == [] and messages == []


# --- Tur ve süre kuralları (portala gidilmez) -------------------------------------------------------

@pytest.fixture
def rounds(monkeypatch, messages):
    """Tarayıcı ve giriş sahte; sınama yalnızca `login` ile `process` davranışını belirler."""
    class Browser:
        async def close(self) -> None:
            pass

    class Page:
        async def wait_for_timeout(self, ms: float) -> None:
            pass

    async def launch(*args):
        return Browser()

    async def nothing(*args):
        pass
    monkeypatch.setattr(scraper, "launch_browser", launch)
    monkeypatch.setattr(qv_action, "disable_http_cache", nothing)

    def configure(logins, process):
        results = iter(logins)

        async def login(browser, settings):
            result = next(results)
            if isinstance(result, Exception):
                raise result
            return (Page(), settings, False) if result else None
        monkeypatch.setattr(scraper, "login_with_fallback", login)
        monkeypatch.setattr(qv_action, "process_order", process)
    return configure


@pytest.fixture
def clock(monkeypatch):
    """qv_action'ın saati: yalnızca sınama ilerletir (Playwright'ın açılış süresi bütçeden yemesin)."""
    state = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(qv_action, "time", SimpleNamespace(monotonic=lambda: state.now))
    return state


def test_sonraki_turlarda_yalnizca_kalan_siparisler_denenir(portal, messages, rounds, tmp_path):
    tried = []

    async def second_fails(page, settings, spec, oid, *rest):
        tried.append(oid)
        return "kaydedilemedi" if oid == IDS[1] else ""
    rounds([True] * 3, second_fails)
    assert run(portal, tmp_path, DELIVERED, IDS) == qv_action.EXIT_ORDERS
    assert tried == [IDS[0], IDS[1], IDS[1], IDS[1]]


@pytest.mark.parametrize("spent, elapsed", [(qv_action.TIME_BUDGET_S, 0), (60, qv_action.TIME_BUDGET_S - 60)])
def test_sure_butcesi_dolunca_yeni_siparise_baslanmaz(portal, messages, rounds, clock, tmp_path, spent, elapsed):
    """Betik baştan çalıştırıldıysa önceki denemelerde geçen süre de bütçeden düşer."""
    tried = []

    async def slow(page, settings, spec, oid, *rest):
        tried.append(oid)
        clock.now += spent
        return ""
    rounds([True] * 3, slow)
    assert run(portal, tmp_path, DELIVERED, IDS, elapsed=elapsed) == qv_action.EXIT_ORDERS
    assert tried == IDS[:1]
    assert messages[0].startswith("✅") and IDS[0] in messages[0]
    assert "denenemedi" in messages[1] and IDS[1] in messages[1]


TIMEOUT, REFUSED = qv_action.BrowserProblem("Page.goto: Timeout 30000ms exceeded."), "sipariş iptal edilmiş görünüyor"


@pytest.mark.parametrize("answers, channel, elapsed, expected, count", [
    ([TIMEOUT], "chrome", 0, qv_action.EXIT_BROWSER, 1),  # Chrome henüz hiçbir sipariş yapamadı
    ([REFUSED, TIMEOUT], "chrome", 0, qv_action.EXIT_BROWSER, 2),
    ([REFUSED] * 6, "chrome", 0, qv_action.EXIT_ORDERS, 6),  # portalın kalıcı reddi: baştan başlanmaz
    (["", TIMEOUT, ""], "chrome", 0, qv_action.EXIT_OK, 3),  # Chrome çalışıyor; portal yavaşladı
    ([TIMEOUT] * 6, "chrome", 90, qv_action.EXIT_ORDERS, 6),  # Chromium kurulamadı: sonuç yine bildirilir
    ([TIMEOUT] * 6, "", 0, qv_action.EXIT_ORDERS, 6),
])
def test_chromiuma_ne_zaman_gecilir(portal, messages, rounds, tmp_path, answers, channel, elapsed, expected, count):
    left = list(answers)

    async def process(*args):
        return left.pop(0)
    rounds([True] * 3, process)
    code = run(portal, tmp_path, DELIVERED, IDS, elapsed=elapsed, QV_BROWSER_CHANNEL=channel)
    assert (code, len(answers) - len(left)) == (expected, count)
    assert (messages == []) is (expected == qv_action.EXIT_BROWSER)


def test_hazir_chrome_ile_giris_sayfasi_acilamazsa_chromiuma_gecilir(portal, messages, rounds, tmp_path):
    from playwright.async_api import TimeoutError as BrowserTimeout
    rounds([BrowserTimeout("Page.goto: Timeout 30000ms exceeded.")], None)
    assert run(portal, tmp_path, DELIVERED, IDS, QV_BROWSER_CHANNEL="chrome") == qv_action.EXIT_BROWSER
    assert messages == []


def test_siteye_hic_ulasilamazsa_tek_bildirimde_soylenir(portal, messages, rounds, tmp_path):
    rounds([RuntimeError("Giriş sayfası HTTP 503 döndürdü\nayrıntı")] * 3, None)
    assert run(portal, tmp_path, DELIVERED, IDS) == qv_action.EXIT_ORDERS
    assert messages == ["❌ 2 sipariş (2000900001, 2000900002) Quietvox'a Delivered olarak İŞLENEMEDİ: "
                        "Quietvox'a ulaşılamadı: Giriş sayfası HTTP 503 döndürdü"]


def test_giris_reddedilirse_yeniden_denenmez(portal, messages, rounds, tmp_path):
    rounds([False], None)
    assert run(portal, tmp_path, DELIVERED, IDS) == qv_action.EXIT_LOGIN
    assert messages == [scraper.LOGIN_FAILED_MESSAGE]


def test_sonraki_turda_giris_reddedilirse_yapilanlar_da_bildirilir(portal, messages, rounds, tmp_path):
    async def only_first(page, settings, spec, oid, *rest):
        return "" if oid == IDS[0] else "kaydedilemedi"
    rounds([True, False], only_first)
    assert run(portal, tmp_path, DELIVERED, IDS) == qv_action.EXIT_ORDERS
    assert messages[0] == scraper.LOGIN_FAILED_MESSAGE
    assert messages[1].startswith("✅") and IDS[0] in messages[1]
    assert messages[2].startswith("❌") and IDS[1] in messages[2]


def test_sure_dolunca_is_kesilir_ve_sonuc_yine_bildirilir(portal, messages, rounds, clock, tmp_path, monkeypatch):
    async def hang(*args):
        await asyncio.sleep(60)
    monkeypatch.setattr(qv_action, "TIME_BUDGET_S", 0.3)
    monkeypatch.setattr(qv_action, "LAST_ORDER_S", 0.3)
    rounds([True], hang)
    assert run(portal, tmp_path, DELIVERED, IDS) == qv_action.EXIT_ORDERS
    assert "sonucu belirsiz" in messages[0] and IDS[0] in messages[0]
    assert "denenemedi" in messages[1] and IDS[1] in messages[1]


def test_iade_adedi_karsilastirmasi_sayisaldir():
    rows = [{"index": 0, "returned": ""}, {"index": 1, "returned": "032"}, {"index": 2, "returned": "5"}]
    assert qv_action.count_mismatches(rows, {0: "0", 1: "32", 2: "5"}) == ""
    assert qv_action.count_mismatches(rows, {2: "3"}) == "3. kalem 5 (yazılan 3)"
