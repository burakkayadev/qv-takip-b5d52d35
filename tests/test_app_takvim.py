"""Takvim ekranı: aylar, günler, sayılar ve takvimden yapılan işlemler.

test_app_flow.py'nin sahte dünyasını kullanır; hiçbir istek gerçek Quietvox'a ya da GitHub'a gitmez.
Saat 16 Aralık 2026 Çarşamba'ya sabitlenir: testin sonucu çalıştığı güne bağlı olmasın.
"""
from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from test_app_core import actions, click_id, qv
from test_app_flow import World, app, browser, confirm, later, make_order, site  # noqa: F401 (app, browser, site: fixture)

TODAY, TOMORROW = "2026-12-16", "2026-12-17"
SEND = re.compile("Hazırlandı|Teslim Alındı")


def go_to(page, world, moment, deliveries, returns):
    """Saati ve siparişleri değiştirip uygulamayı baştan açar."""
    world.deliveries, world.returns = deliveries, returns
    day = moment[:10]
    world.data = lambda: {**World.data(world), "generated_at": f"{day}T05:55:00Z"}
    page.clock.set_system_time(f"{moment}+03:00")
    # Boşta yazılmayı bekleyen veri kopyası silinenin yerine geçmesin: ondan eski damgalı veri haklı olarak alınmaz
    page.evaluate("""Object.keys(localStorage).forEach(k => { if (!/pin|araci/.test(k)) localStorage.removeItem(k); });
        Storage.prototype.setItem = () => {};""")
    page.reload()
    page.wait_for_selector("#list .card, #list .empty")


@pytest.fixture
def cal(app):
    """(sayfa, dünya): bugün 1 iade, yarın 3 teslimat ve 1 iade; takvim açık."""
    page, world = app
    go_to(page, world, f"{TODAY}T09:00:00",
          [make_order(n, "delivery", TOMORROW) for n in (1, 2, 3)],
          [make_order(50, "return", TODAY, "delivered"), make_order(51, "return", TOMORROW, "delivered")])
    click_id(page, "tab-calendar")
    yield page, world


def title(page):
    return page.locator("#cal-baslik")


def view(page, name):
    page.locator(f"[data-cal-view={name}]").click()


def day(page, label):
    """Izgaradaki gün: '17 Aralık', 'Yarın' gibi."""
    return page.locator(f'#cal-izgara button[aria-label*="{label}"]')


def rows(page):
    return page.locator("#cal-satirlar .card")


def row(page, n):
    return page.locator(f'#cal-satirlar .card[data-qv-id="{qv(n)}"]')


# ---------------------------------------------------------------- açma, kapama, gezinme

def test_calendar_is_a_screen_that_opens_on_this_month(cal):
    page, world = cal
    expect(title(page)).to_have_text("Aralık 2026")
    expect(page.locator("[data-cal-view=month]")).to_have_attribute("aria-pressed", "true")
    today = page.locator('#cal-izgara [aria-current="date"]')
    expect(today).to_have_count(1)
    expect(today).to_have_attribute("aria-label", "Bugün · 16 Aralık Çarşamba: 1 alınacak")
    expect(today).to_have_attribute("aria-pressed", "true")
    expect(row(page, 50)).to_be_visible()
    expect(page.locator("#list")).to_be_hidden()  # altta liste kalmaz: odak görünmeyen yere gidemez


def test_back_closes_the_top_layer_first(cal):
    """Escape ile telefonun geri hareketi aynı kapıdan geçer (CloseWatcher)."""
    page, world = cal
    row(page, 50).get_by_role("button", name="Yazdır").click()
    expect(page.locator("#dlg")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#dlg")).to_be_hidden()
    expect(page.locator("#ekran-takvim")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#ekran-takvim")).to_be_hidden()
    expect(page.locator("#list")).to_be_visible()
    expect(rows(page)).to_have_count(0)  # aynı sipariş sayfada iki kez durmaz


@pytest.mark.parametrize("arrow, months", [
    ("cal-next", ["Ocak 2027", "Şubat 2027", "Mart 2027"]),
    ("cal-prev", ["Kasım 2026", "Ekim 2026", "Eylül 2026"])])
def test_month_arrows_never_skip_a_short_month(app, arrow, months):
    page, world = app
    go_to(page, world, "2026-12-31T09:00:00", [make_order(1, "delivery", "2026-12-31")], [])
    click_id(page, "tab-calendar")
    for name in months:
        click_id(page, arrow)
        expect(title(page)).to_have_text(name)
    page.locator("#cal-today").click()
    expect(title(page)).to_have_text("Aralık 2026")
    expect(page.locator("#cal-today")).to_be_hidden()


def test_week_day_and_list_views(cal):
    page, world = cal
    view(page, "week")
    expect(title(page)).to_have_text("14 – 20 Aralık 2026")
    expect(page.locator("#cal-izgara tbody button")).to_have_count(7)
    page.get_by_role("button", name="Sonraki hafta").click()
    page.get_by_role("button", name="Sonraki hafta").click()
    expect(title(page)).to_have_text("28 Aralık – 3 Ocak 2027")
    page.locator("#cal-today").click()

    view(page, "day")
    expect(title(page)).to_have_text("Bugün, 16 Aralık Çarşamba")
    page.get_by_role("button", name="Sonraki gün").click()
    expect(title(page)).to_have_text("Yarın, 17 Aralık Perşembe")
    expect(rows(page)).to_have_count(4)
    page.locator("#cal-today").click()

    view(page, "list")
    expect(title(page)).to_have_text("16 – 22 Aralık 2026")
    expect(page.locator("#cal-satirlar h2")).to_have_count(7)
    expect(rows(page)).to_have_count(5)


def test_only_the_view_buttons_change_the_view_that_opens_next(cal):
    page, world = cal
    view(page, "list")
    page.locator("#cal-satirlar h2 button", has_text="17 Aralık").click()
    expect(title(page)).to_have_text("Yarın, 17 Aralık Perşembe")
    page.keyboard.press("Escape")
    click_id(page, "tab-calendar")
    expect(page.locator("[data-cal-view=list]")).to_have_attribute("aria-pressed", "true")
    expect(title(page)).to_have_text("16 – 22 Aralık 2026")  # bugünden başlar


def test_double_tap_selects_only_the_tapped_day(cal):
    """Güne dokununca sayfa kayar; çift dokunuşun ikincisi parmağın altına gelen başka güne düşmemeli."""
    page, world = cal
    page.set_viewport_size({"width": 375, "height": 700})
    page.emulate_media(reduced_motion="reduce")  # kayma beklenmesin
    under = "([x, y]) => (document.elementFromPoint(x, y).closest('#cal-izgara button') || {}).ariaLabel || ''"
    box = day(page, "9 Aralık").first.bounding_box()
    point = [box["x"] + box["width"] / 2, box["y"] + 16]
    assert "9 Aralık" in page.evaluate(under, point)
    page.mouse.click(*point)
    other = page.evaluate(under, point)
    assert other and "9 Aralık" not in other, "sınama için parmağın altına başka gün gelmeli"
    page.mouse.down(click_count=2)
    page.mouse.up(click_count=2)
    page.wait_for_timeout(100)
    expect(page.locator("#cal-satirlar h2")).to_have_text("9 Aralık Çarşamba")
    expect(page.locator("[data-cal-filter=all]")).to_have_attribute("aria-pressed", "true")

def test_calendar_left_open_overnight_continues_with_the_new_day(app):
    """Akşam bugünün işlerinde bırakılan takvim sabah dünü göstermez; elle seçilen gün ise yerinde kalır."""
    page, world = app
    go_to(page, world, f"{TODAY}T23:58:00", [make_order(1, "delivery", TODAY), make_order(2, "delivery", TOMORROW)], [])
    click_id(page, "tab-calendar")
    expect(page.locator("#cal-satirlar h2")).to_have_text("Bugün · 16 Aralık Çarşamba")
    later(page, 6 * 60)
    expect(page.locator("#cal-satirlar h2")).to_have_text("Bugün · 17 Aralık Perşembe")
    expect(row(page, 2)).to_be_visible()
    expect(page.locator("#cal-today")).to_be_hidden()

    day(page, "16 Aralık").click()
    world.deliveries[0]["status"] = "delivered"
    click_id(page, "btn-refresh")
    expect(row(page, 1)).to_contain_text("Teslim edildi")
    expect(page.locator("#cal-satirlar h2")).to_have_text("16 Aralık Çarşamba")


def test_details_opened_in_the_calendar_stay_closed_in_the_list(cal):
    page, world = cal
    day(page, "Yarın").click()
    row(page, 1).locator("summary").first.click()
    expect(row(page, 1).locator(".more")).to_have_attribute("open", "")
    world.deliveries[1]["status"] = "reserved"
    click_id(page, "btn-refresh")
    expect(row(page, 2)).to_contain_text("Rezerve")
    expect(row(page, 1).locator(".more")).to_have_attribute("open", "")  # yenilenince takvimde açık kalır
    page.keyboard.press("Escape")
    expect(page.locator(f'#list .card[data-qv-id="{qv(1)}"]')).to_be_visible()
    expect(page.locator("#list .more[open]")).to_have_count(0)


# ---------------------------------------------------------------- sayılar

def test_day_shows_its_rows_in_both_directions(cal):
    page, world = cal
    cell = day(page, "Yarın")
    expect(cell).to_have_attribute("aria-label", "Yarın · 17 Aralık Perşembe: 3 verilecek, 1 alınacak")
    assert [t for t in cell.locator(".tkv-say").all_inner_texts()] == ["3", "1"]
    cell.click()
    expect(page.locator("#cal-satirlar h3.tkv-yon-bas")).to_have_text(["Verilecek 3", "Alınacak 1"])
    expect(rows(page)).to_have_count(4)

    page.locator("[data-cal-filter=returns]").click()
    expect(rows(page)).to_have_count(1)
    expect(cell).to_have_attribute("aria-label", "Yarın · 17 Aralık Perşembe: 1 alınacak")
    page.locator("[data-cal-filter=deliveries]").click()
    expect(rows(page)).to_have_count(3)


def test_cancelled_orders_are_visible_but_are_not_work(app):
    page, world = app
    go_to(page, world, f"{TODAY}T09:00:00",
          [make_order(1, "delivery", TOMORROW), make_order(2, "delivery", TOMORROW, "cancelled"),
           make_order(3, "delivery", "2026-12-18", "duplicated")],
          [make_order(51, "return", TOMORROW, "lost")])
    click_id(page, "tab-calendar")
    expect(day(page, "18 Aralık")).to_have_attribute("aria-label", "18 Aralık Cuma: iş yok")
    cell = day(page, "Yarın")
    expect(cell).to_have_attribute("aria-label", "Yarın · 17 Aralık Perşembe: 1 verilecek")
    cell.click()
    expect(page.locator("#cal-satirlar h3.tkv-yon-bas").first).to_have_text("Verilecek 1")
    expect(row(page, 1)).to_be_visible()
    expect(row(page, 2)).to_be_hidden()  # iş gibi görünmesin
    page.locator("#cal-satirlar summary", has_text="İptal edilenler 2").click()
    for n, state in ((2, "İptal"), (51, "Kayıp")):
        expect(row(page, n)).to_contain_text(state)
        row(page, n).locator("summary").first.click()
        expect(row(page, n).locator(".more-body")).to_contain_text("Rehber")
        expect(row(page, n).get_by_role("button", name=SEND)).to_have_count(0)


def test_week_list_only_counts_the_cancelled(app):
    """Liste'de iptallerin sayısı gün başlığında yazar; satırları, dokununca açılan Gün görünümündedir."""
    page, world = app
    go_to(page, world, f"{TODAY}T09:00:00",
          [make_order(1, "delivery", TODAY), make_order(2, "delivery", TODAY, "cancelled"), make_order(3, "delivery", TOMORROW, "cancelled")],
          [make_order(51, "return", TOMORROW, "lost")])
    click_id(page, "tab-calendar")
    view(page, "list")
    heads = page.locator("#cal-satirlar h2 button")
    expect(heads.nth(0)).to_have_text("Bugün · 16 Aralık Çarşamba 1 iptal")
    expect(heads.nth(1)).to_have_text("Yarın · 17 Aralık Perşembe iş yok · 2 iptal")
    expect(rows(page)).to_have_count(1)
    heads.nth(1).click()
    page.locator("#cal-satirlar summary", has_text="İptal edilenler 2").click()
    expect(row(page, 3)).to_contain_text("İptal")
    expect(row(page, 51)).to_contain_text("Kayıp")


@pytest.mark.parametrize("width", [320, 375, 640, 768])
def test_two_digit_counts_fit_in_the_day_with_the_largest_text(app, width):
    page, world = app
    go_to(page, world, f"{TODAY}T09:00:00",
          [make_order(n, "delivery", TOMORROW) for n in range(1, 25)], [make_order(n, "return", TOMORROW, "delivered") for n in range(51, 75)])
    page.set_viewport_size({"width": width, "height": 812})
    page.evaluate("document.documentElement.classList.add('fs-xl')")
    click_id(page, "tab-calendar")
    expect(day(page, "Yarın").locator(".tkv-say")).to_have_text(["24", "24"])
    assert page.evaluate("""() => [...document.querySelectorAll('.tkv-say, .tkv-yon button')].filter(el => {
      const box = el.closest('.tkv-gun, .tkv-yon').getBoundingClientRect(), r = el.getBoundingClientRect();
      return r.left < box.left || r.right > box.right || el.scrollWidth > el.clientWidth;
    }).map(el => el.textContent)""") == []

def test_late_work_is_said_in_words_too(app):
    page, world = app
    go_to(page, world, f"{TODAY}T09:00:00",
          [make_order(1, "delivery", "2026-12-14"), make_order(2, "delivery", "2026-12-15", "delivered")], [])
    click_id(page, "tab-calendar")
    expect(day(page, "14 Aralık")).to_have_attribute("aria-label", "14 Aralık Pazartesi: 1 verilecek (1 gecikti)")
    expect(day(page, "15 Aralık")).to_have_attribute("aria-label", "15 Aralık Salı: 1 teslimat bitti")
    day(page, "14 Aralık").click()
    expect(page.locator("#cal-satirlar h3.tkv-yon-bas")).to_contain_text("1 gecikti")


def test_day_without_data_does_not_say_there_is_no_work(cal):
    page, world = cal
    day(page, "20 Aralık").click()
    expect(page.locator("#cal-satirlar")).to_contain_text("Bu gün için veri yok. Quietvox'tan kontrol edin.")
    expect(day(page, "20 Aralık")).to_have_attribute("aria-label", "20 Aralık Pazar: veri yok")
    expect(page.locator("#cal-veri")).to_have_text("Sipariş bilgisi yalnızca 16.12.2026 – 17.12.2026 arasında var.")

    world.returns.append(make_order(52, "return", "2026-12-22", "delivered"))  # aradaki boş gün gerçekten boş
    click_id(page, "btn-refresh")
    expect(page.locator("#cal-satirlar")).to_contain_text("Bu gün iş yok.")

    world.deliveries, world.returns = [], []  # hiç sipariş yokken boş tarih aralığı yazılmaz
    click_id(page, "btn-refresh")
    expect(page.locator("#cal-satirlar")).to_contain_text("Bu gün için veri yok.")
    expect(page.locator("#cal-veri")).to_be_hidden()


# ---------------------------------------------------------------- işlemler

def test_actions_work_from_the_calendar_and_it_follows_the_data(cal):
    page, world = cal
    day(page, "Yarın").click()
    for n in (2, 51):
        row(page, n).get_by_role("button", name=SEND).first.click()
        confirm(page)
        expect(row(page, n)).to_contain_text("Gönderildi")
    assert [(d["action"], d["order_id"]) for d in actions(world)] == [("delivered", qv(2)), ("returned", qv(51))]

    world.deliveries[1]["status"] = "delivered"  # Quietvox'ta işlendi
    click_id(page, "btn-refresh")
    expect(day(page, "Yarın")).to_have_attribute("aria-label", "Yarın · 17 Aralık Perşembe: 2 verilecek, 1 teslimat bitti, 1 alınacak")
    expect(page.locator("#cal-satirlar h3.tkv-yon-bas").first).to_have_text("Verilecek 2 1 bitti")  # ekran okuyucu "21" okumasın
    expect(row(page, 2).get_by_role("button", name=SEND)).to_have_count(0)  # biten sipariş yeniden gönderilemez
    order = [r.get_attribute("data-qv-id") for r in rows(page).all()]
    assert order == [qv(1), qv(3), qv(2), qv(51)], "biten iş, bekleyenlerin altında durmalı"


def test_finished_order_does_not_offer_finished_work(app):
    page, world = app
    done = make_order(1, "delivery", TODAY, "delivered")
    done["waybill"]["tour_manager_phone"] = "+905000000000"
    todo = make_order(2, "delivery", TODAY)
    todo["waybill"]["tour_manager_phone"] = "+905000000000"
    go_to(page, world, f"{TODAY}T09:00:00", [done, todo], [])
    click_id(page, "tab-calendar")
    texts = {}
    for n in (1, 2):
        row(page, n).locator("summary").first.click()
        body = row(page, n).locator(".more-body")
        expect(body).to_contain_text("Rehber")
        texts[n] = body.get_by_role("link", name="WhatsApp").get_attribute("href")
        shown = 0 if n == 1 else 1
        for name in ("Hatırlatıcı kur", "Yalnızca burada işaretle"):
            expect(body.get_by_role("button", name=name)).to_have_count(shown)
        expect(body.get_by_role("button", name=SEND)).to_have_count(shown)
    assert texts[1] != texts[2], "teslim edilmiş siparişin iletisi teslim edilecekmiş gibi yazılmamalı"


def test_mark_kept_only_on_this_phone_is_shown_and_can_be_undone(cal):
    page, world = cal
    day(page, "Yarın").click()
    row(page, 1).locator("summary").first.click()
    row(page, 1).get_by_role("button", name="Yalnızca burada işaretle").click()
    expect(row(page, 1)).to_contain_text("Yalnızca bu telefonda işaretli")
    expect(day(page, "Yarın")).to_have_attribute(
        "aria-label", "Yarın · 17 Aralık Perşembe: 2 verilecek, 1 teslimat yalnızca bu telefonda işaretli, 1 alınacak")
    row(page, 1).get_by_role("button", name="İşareti kaldır").click()
    expect(row(page, 1)).not_to_contain_text("Yalnızca bu telefonda işaretli")
    expect(day(page, "Yarın")).to_have_attribute("aria-label", "Yarın · 17 Aralık Perşembe: 3 verilecek, 1 alınacak")
    assert actions(world) == []


def test_calendar_can_be_used_with_the_keyboard_only(cal):
    page, world = cal
    day(page, "Bugün").focus()
    page.keyboard.press("ArrowRight")
    expect(day(page, "Yarın")).to_be_focused()
    expect(rows(page)).to_have_count(4)
    page.keyboard.press("Alt+ArrowLeft")  # tarayıcının geri kısayolu; gün değiştirmez
    expect(day(page, "Yarın")).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(day(page, "24 Aralık")).to_be_focused()
    page.keyboard.press("ArrowUp")
    row(page, 1).locator("summary").first.focus()
    page.keyboard.press("Enter")
    expect(row(page, 1).locator(".more-body")).to_contain_text("Rehber")


def test_keyboard_focus_is_not_lost_when_the_pressed_button_disappears(cal):
    page, world = cal
    focused_id = "document.activeElement.id"
    click_id(page, "cal-next")
    page.locator("#cal-today").focus()
    page.keyboard.press("Enter")
    expect(title(page)).to_have_text("Aralık 2026")
    assert page.evaluate(focused_id) == "cal-baslik"
    view(page, "list")
    page.locator("#cal-satirlar h2 button", has_text="17 Aralık").focus()
    page.keyboard.press("Enter")
    expect(title(page)).to_have_text("Yarın, 17 Aralık Perşembe")
    assert page.evaluate(focused_id) == "cal-baslik"


def test_order_detail_window_follows_the_data(cal):
    """Hazırlık'taki 'Sipariş ayrıntısı' penceresi: iptal edilen siparişte işlem düğmesi kalmaz."""
    page, world = cal
    page.keyboard.press("Escape")
    click_id(page, "prep-radar-toggle")
    page.get_by_role("button", name="Sipariş ayrıntısı").first.click()
    dlg = page.locator("#dlg")
    expect(dlg).to_contain_text("Verilecek · Yarın · 17 Aralık Perşembe")
    expect(dlg.get_by_role("button", name=SEND)).to_have_count(1)
    for order in world.deliveries:
        order["status"] = "cancelled"
    click_id(page, "btn-refresh")
    expect(dlg).to_contain_text("İptal")
    expect(dlg.get_by_role("button", name=SEND)).to_have_count(0)
