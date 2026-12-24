"""Hazırlık ekranı, aylık rapor, rota ve kanıt fotoğrafı.

test_app_flow.py'nin sahte dünyasını kullanır; hiçbir istek gerçek Quietvox'a, GitHub'a ya da haritaya gitmez.
"""
from __future__ import annotations

import csv
import io
import re
import struct
import zlib
from datetime import date, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from test_app_core import PENDING, actions, click_id, qv, stored
from test_app_flow import app, browser, card, confirm, later, make_order, site  # noqa: F401 (app, browser, site: fixture)
from test_app_takvim import go_to

EARPHONE = "Earphone 3.5mm New Style 2017RP(QV1.2S)"
OVER_EAR = "Earphone over the Ear/hearing aid 3.5mm Jack(QV1.300)"
TICKED = '.kalem[aria-pressed="true"]'


def item(name, quantity):
    return {"item": name, "quantity": quantity, "weight": "", "return_quantity": ""}


def day_of(world, days):
    return (date.fromisoformat(world.today) + timedelta(days=days)).isoformat()


def refresh(page):
    page.locator("#btn-refresh").click()
    expect(page.locator("#toast")).to_contain_text("Veriler güncellendi")


def set_tomorrow(page, world, count):
    """Yarına `count` teslimat bırakır ve Hazırlık ekranını açar."""
    world.deliveries = [make_order(n, "delivery", day_of(world, 1)) for n in range(1, count + 1)]
    refresh(page)
    page.locator("#tab-prep").click()


def bag(page, n):
    return page.locator(f'.hz-canta[data-canta="delivery:{qv(n)}"]')


def bags_in_order(page):
    return [key[-2:] for key in page.locator(".hz-canta").evaluate_all("l => l.map(b => b.dataset.canta)")]


def tick_all(page, n):
    for button in bag(page, n).locator(".kalem").all():
        button.click()


def totals(page):
    page.locator(".hz-toplam summary").click()
    rows = page.locator(".hz-toplam tr").evaluate_all("l => l.map(r => [r.cells[0].textContent, r.cells[1].textContent])")
    page.locator(".hz-toplam summary").click()
    return dict(rows)


# ---------------------------------------------------------------- hazırlık ekranı

def test_finished_bag_closes_moves_down_and_can_be_reopened(app):
    page, world = app
    set_tomorrow(page, world, 3)
    sentence = page.locator("#hz-soz")
    expect(sentence).to_have_text("Yarın 3 çanta hazırlanacak")
    assert bags_in_order(page) == ["01", "02", "03"]

    tick_all(page, 1)
    expect(sentence).to_have_text("Yarın 3 çanta: 1 hazır, 2 kaldı")
    assert bags_in_order(page) == ["02", "03", "01"]
    expect(bag(page, 1).locator("summary")).to_contain_text("Hazır")
    expect(bag(page, 1).locator(".kalem").first).to_be_hidden()
    expect(page.locator("#hazirlik-say")).to_have_text("2")

    bag(page, 1).locator("summary").click()
    expect(bag(page, 1).locator(TICKED)).to_have_count(2)
    bag(page, 1).locator(".kalem").first.click()  # yanlış konmuş kalem çıkarılır
    expect(sentence).to_have_text("Yarın 3 çanta hazırlanacak")
    assert bags_in_order(page) == ["01", "02", "03"]
    assert not world.dispatches, "hazırlık işaretleri Quietvox'a gitmez"
    expect(page.locator(".hz-alt")).to_contain_text("Quietvox'a bildirmek için Verilecekler'de Hazırlandı'ya dokunun.")

    page.reload()  # işaretler telefonda kalır
    page.locator("#tab-prep").click()
    expect(bag(page, 1).locator(TICKED)).to_have_count(1)


@pytest.mark.parametrize("width", (320, 360, 375, 412))
def test_number_of_bags_is_not_read_as_part_of_the_date(app, width):
    """Başlık iki satıra bölününce sayı "çanta"nın yanında kalır: "1 Ocak Cuma 2 / çanta" değil."""
    page, world = app
    page.set_viewport_size({"width": width, "height": 812})
    go_to(page, world, "2026-12-24T09:00:00", [make_order(n, "delivery", "2027-01-01") for n in (1, 2)], [])
    page.locator("#tab-prep").click()
    page.locator("#hz-tarih").fill("2027-01-01")
    expect(page.locator("#hz-soz")).to_have_text("1 Ocak Cuma 2 çanta hazırlanacak")
    tops = page.locator("#hz-soz").evaluate("""h => { const n = h.lastChild, at = i => { const r = document.createRange();
      r.setStart(n, i); r.setEnd(n, i + 1); return Math.round(r.getBoundingClientRect().top); };
      const i = n.nodeValue.indexOf('çanta'); return [at(i - 2), at(i)]; }""")
    assert tops[0] == tops[1]


def test_next_bag_opens_after_the_finished_one_not_the_skipped_one(app):
    """Eksiği olan ilk çanta atlanıp ikinci hazırlanınca sıra üçüncüdedir; her seferinde birinciye dönülmez."""
    page, world = app
    set_tomorrow(page, world, 4)
    opened = lambda: page.locator(".hz-canta[open]").evaluate_all("l => l.map(b => b.dataset.canta.slice(-2))")
    assert opened() == ["01"], "yalnızca sırası gelen çanta açık durur"
    bag(page, 2).locator("summary").click()
    items = bag(page, 2).locator(".kalem")
    items.nth(0).click()
    items.nth(1).dblclick()  # çift dokunuşun ikincisi yerine kayan çantaya düşmez
    assert opened() == ["01", "03"]
    expect(page.locator(TICKED)).to_have_count(2)
    expect(bag(page, 3).locator(".kalem").last).to_be_in_viewport()

    bag(page, 1).locator("summary").click()  # elle kapatılan, veri yenilenince açılmaz
    world.deliveries[3]["dr_form"]["clients"] = "12"
    refresh(page)
    expect(bag(page, 4)).to_contain_text("12")
    assert opened() == ["03"]
    for button in bag(page, 3).locator(".kalem").all():  # klavyeyle: odak da sıradaki çantaya geçer
        button.press("Space")
    expect(bag(page, 4).locator("summary")).to_be_focused()
    assert opened() == ["04"]


def test_refresh_does_not_take_the_button_from_under_the_finger(app):
    page, world = app
    set_tomorrow(page, world, 2)
    first = bag(page, 1).locator(".kalem").first
    place = first.bounding_box()
    page.mouse.move(place["x"] + 20, place["y"] + 20)
    page.mouse.down()
    with page.expect_response(re.compile("data.json")):
        page.evaluate("document.querySelector('#btn-refresh').click()")
    page.wait_for_timeout(200)
    page.mouse.up()
    expect(first).to_have_attribute("aria-pressed", "true")


def test_message_names_the_order_when_one_hotel_has_several_bags(app):
    page, world = app
    world.deliveries = [make_order(n, "delivery", day_of(world, 1)) for n in (1, 2, 3)]
    for order in world.deliveries[:2]:
        order["location_name"] = "Conrad Istanbul Bosphorus"
    refresh(page)
    page.locator("#tab-prep").click()
    page.get_by_role("button", name="Hepsini işaretle").click()
    expect(page.locator("#toast")).to_contain_text(f"Conrad Istanbul Bosphorus {qv(1)}: çanta hazır")
    later(page, 1)
    tick_all(page, 2)
    later(page, 1)
    tick_all(page, 3)
    expect(page.locator("#toast")).to_contain_text("Deneme Oteli 03: çanta hazır")


def test_reserved_order_and_unnamed_item_are_said_openly(app):
    page, world = app
    world.deliveries = [make_order(1, "delivery", day_of(world, 1), "reserved")]
    world.deliveries[0]["dr_form"]["equipment"].append(item("", ""))
    refresh(page)
    page.locator("#tab-prep").click()
    expect(bag(page, 1).locator("summary")).to_contain_text(f"Onay bekliyor · {qv(1)}")
    expect(bag(page, 1).locator(".kalem").last).to_have_text("Adı yazmayan kalem")
    expect(page.locator("#prep-radar-note")).to_have_text("Önümüzdeki 30 günde henüz onaylanmamış (Rezerve) 1 sipariş var.")


def test_preparation_does_not_open_on_a_day_that_has_passed(app):
    """Uygulama günlerce açık kalabilir: takvimden dönünce geçen haftanın çantaları değil yarınınkiler çıkar."""
    page, world = app
    world.deliveries = [make_order(n, "delivery", day_of(world, days)) for n, days in ((1, 1), (2, 6))]
    refresh(page)
    page.locator("#tab-prep").click()
    assert bags_in_order(page) == ["01"]
    page.locator("#tab-calendar").click()
    page.clock.set_fixed_time((date.fromisoformat(world.today) + timedelta(days=5)).isoformat() + "T10:00:00+03:00")
    page.locator("#btn-refresh").click()
    page.wait_for_timeout(200)
    page.locator("#tab-prep").click()
    expect(page.locator("#hz-soz")).to_have_text("Yarın 1 çanta hazırlanacak")
    assert bags_in_order(page) == ["02"]


def test_whole_bag_is_marked_with_one_tap_and_undone(app):
    page, world = app
    set_tomorrow(page, world, 1)
    page.get_by_role("button", name="Hepsini işaretle").click()
    expect(page.locator("#hz-soz")).to_have_text("Yarın 1 çanta: hazır")
    page.locator("#toast button", has_text="Geri al").click()
    expect(page.locator("#hz-soz")).to_have_text("Yarın 1 çanta hazırlanacak")
    expect(page.locator(TICKED)).to_have_count(0)


def test_bag_without_equipment_list_can_be_marked_ready_and_back(app):
    page, world = app
    world.deliveries = [make_order(1, "delivery", day_of(world, 1))]
    world.deliveries[0]["dr_form"]["equipment"] = []
    refresh(page)
    page.locator("#tab-prep").click()
    expect(bag(page, 1)).to_contain_text("malzeme listesi yok")
    bag(page, 1).get_by_role("button", name="Hazır olarak işaretle").click()
    expect(page.locator("#hz-soz")).to_have_text("Yarın 1 çanta: hazır")
    later(page, 1)
    bag(page, 1).locator("summary").click()
    bag(page, 1).get_by_role("button", name="Hazır işaretini kaldır").click()
    expect(page.locator("#hz-soz")).to_have_text("Yarın 1 çanta hazırlanacak")

    later(page, 1)
    bag(page, 1).get_by_role("button", name="Hazır olarak işaretle").click()
    expect(page.locator("#hz-soz")).to_have_text("Yarın 1 çanta: hazır")
    world.deliveries[0]["dr_form"]["equipment"] = [item(EARPHONE, "15")]  # liste sonradan girildi: çanta yeniden bakılır
    refresh(page)
    expect(page.locator("#hz-soz")).to_have_text("Yarın 1 çanta hazırlanacak")


def test_sent_bag_stays_in_the_list_the_totals_and_on_paper(app):
    page, world = app
    world.deliveries = [make_order(n, "delivery", day_of(world, 1)) for n in range(1, 4)]
    world.deliveries[0]["status"] = "delivered"
    world.deliveries[2]["status"] = "cancelled"
    refresh(page)
    page.locator("#tab-prep").click()
    expect(page.locator("#hz-soz")).to_have_text("Yarın 2 çanta: 1 hazır, 1 kaldı")
    assert bags_in_order(page) == ["02", "01"]
    found = totals(page)
    assert found["RX Cihaz"] == "22" and list(found) == ["Kişi", "RX Cihaz", "TX Mikrofon"]
    page.evaluate("() => { window.print = () => {}; }")
    page.get_by_role("button", name="Listeyi yazdır (A4)").click()
    paper = page.locator("#print-sheets")
    for n, there in ((1, 1), (2, 1), (3, 0)):
        expect(paper.locator("tr", has_text=qv(n))).to_have_count(there)


def test_totals_keep_headphone_types_and_lanyard_brands_apart(app):
    page, world = app
    world.deliveries = [make_order(n, "delivery", day_of(world, 1)) for n in (1, 2)]
    world.deliveries[0]["dr_form"]["equipment"] = [item(EARPHONE, "27"), item(OVER_EAR, "3"), item("Lanyards", "VIKING Lanyards")]
    world.deliveries[1]["dr_form"]["equipment"] = [item(EARPHONE, "10"), item(OVER_EAR, "2"), item("Lanyards", "Quietvox Lanyard")]
    refresh(page)
    page.locator("#tab-prep").click()
    names = bag(page, 1).locator(".kalem").all_inner_texts()
    assert len(set(names)) == 3, names
    found = totals(page)
    assert found["Kulaklık"] == "37" and found["Kulak üstü kulaklık"] == "5"
    assert found["Yaka ipi (VIKING)"] == "1 çanta" and found["Yaka ipi (Quietvox)"] == "1 çanta"
    assert found["Kişi"] == "20"


@pytest.mark.parametrize("width", (320, 375))
def test_totals_do_not_break_words_with_the_largest_text(app, width):
    """Kişi sayısı girilmemiş bir çanta varken uzayan "20 (1 çantada yazmıyor)" adları "Mikrofo / n" diye böldürmez."""
    page, world = app
    world.deliveries = [make_order(n, "delivery", day_of(world, 1)) for n in (1, 2, 3)]
    world.deliveries[2]["dr_form"]["clients"] = ""
    refresh(page)
    page.set_viewport_size({"width": width, "height": 812})
    page.evaluate("document.documentElement.classList.add('fs-xl')")
    page.locator("#tab-prep").click()
    assert totals(page)["Kişi"] == "20 (1 çantada yazmıyor)"
    page.locator(".hz-toplam summary").click()
    assert page.locator(".hz-toplam td").evaluate_all("""cells => cells.filter(c => {
      const text = c.firstChild; let at = 0;
      return text.nodeValue.split(' ').some(word => {
        const r = document.createRange(); r.setStart(text, at); r.setEnd(text, at + word.length); at += word.length + 1;
        return new Set([...r.getClientRects()].map(box => Math.round(box.top))).size > 1;
      });
    }).map(c => c.textContent)""") == []
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("width", (320, 360, 375))
def test_chosen_day_stays_inside_its_button_with_the_largest_text(app, width):
    page, world = app
    page.set_viewport_size({"width": width, "height": 812})
    go_to(page, world, "2026-12-24T09:00:00", [make_order(n, "delivery", "2026-12-28") for n in (1, 2)], [])
    page.evaluate("document.documentElement.classList.add('fs-xl')")
    page.locator("#tab-prep").click()
    page.locator("#hz-tarih").fill("2026-12-28")
    expect(page.locator("#hz-sec span")).to_have_text("28 Ara Pzt")
    left, right, top, bottom = page.locator("#hz-sec").evaluate("""box => { const a = box.getBoundingClientRect(), s = getComputedStyle(box),
      b = box.querySelector('span').getBoundingClientRect(); return [b.left - a.left - parseFloat(s.paddingLeft),
      a.right - parseFloat(s.paddingRight) - b.right, b.top - a.top, a.bottom - b.bottom]; }""")
    assert min(left, right, top, bottom) > -0.5, (left, right, top, bottom)


def test_busy_day_says_the_number_of_bags_of_the_day_it_opens(app):
    """Listedeki şerit, yoğun gün satırı ve açılan günün başlığı aynı sayıyı söyler; onaylanmamış siparişin de çantası vardır."""
    page, world = app
    world.deliveries = [make_order(n, "delivery", day_of(world, 6), "reserved" if n > 5 else "confirmed") for n in range(1, 8)]
    refresh(page)
    expect(page.locator("#prep-radar-msg")).to_contain_text("yoğun: 7 sipariş")
    page.locator("#tab-prep").click()
    busy = page.locator("#prep-radar-lists button")
    expect(busy).to_contain_text("7 çanta hazırlanacak")
    busy.click()
    expect(page.locator("#hz-soz")).to_contain_text("7 çanta hazırlanacak")
    bag(page, 1).get_by_role("button", name="Hepsini işaretle").click()
    expect(page.locator("#hz-soz")).to_contain_text("7 çanta: 1 hazır, 6 kaldı")
    page.locator("#hz-yarin").click()
    expect(busy).to_contain_text("7 çanta: 1 hazır, 6 kaldı")


def test_ticks_follow_the_item_when_the_list_changes(app):
    page, world = app
    set_tomorrow(page, world, 1)
    rx = bag(page, 1).locator(".kalem", has_text="RX Cihaz")
    rx.click()
    world.deliveries[0]["dr_form"]["equipment"].insert(0, item(EARPHONE, "15"))
    refresh(page)
    expect(rx).to_have_attribute("aria-pressed", "true")
    expect(page.locator(TICKED)).to_have_count(1)
    world.deliveries[0]["dr_form"]["equipment"][-1]["quantity"] = "14"  # adet değişti: yeniden sayılmalı
    refresh(page)
    expect(page.locator(TICKED)).to_have_count(0)


def test_day_can_be_chosen_and_unknown_day_is_not_called_empty(app):
    page, world = app
    set_tomorrow(page, world, 2)
    world.deliveries.append(make_order(9, "delivery", day_of(world, 4)))
    refresh(page)
    page.locator("#hz-bugun").click()
    expect(page.locator("#hz-soz")).to_have_text("Bugün çanta yok")
    page.get_by_role("button", name=re.compile("Sıradaki: Yarın, 2 çanta")).click()
    expect(page.locator("#hz-yarin")).to_have_attribute("aria-pressed", "true")
    page.locator("#hz-tarih").fill(day_of(world, 4))
    assert bags_in_order(page) == ["09"]
    page.locator("#hz-tarih").fill(day_of(world, 200))
    expect(page.locator("#hz-soz")).to_contain_text("için veri yok")
    page.locator("#hz-yarin").click()
    page.get_by_role("button", name="Verilecekler listesinde göster").click()
    expect(page.locator("#view-title")).to_have_text("Verilecekler · Yarın")


def test_order_opened_from_a_busy_day_is_a_delivery_and_is_sent_once(app):
    page, world = app
    world.deliveries = [make_order(n, "delivery", day_of(world, 3)) for n in range(1, 7)]
    refresh(page)
    click_id(page, "tab-prep")
    page.locator("#prep-radar-lists button").click()  # yoğun gün: 3 gün sonra
    assert len(bags_in_order(page)) == 6
    bag(page, 2).locator("summary").click()
    bag(page, 2).get_by_role("button", name="Sipariş ayrıntısı").click()
    dialog = page.locator("#dlg")
    expect(dialog).to_contain_text("Verilecek")
    dialog.get_by_role("button", name=re.compile("Hazırlandı")).first.click()
    confirm(page)
    page.wait_for_timeout(200)
    assert [d["action"] for d in actions(world)] == ["delivered"]
    assert set(stored(page, PENDING)) == {f"delivery:{qv(2)}"}
    # "Hazırlandı" gönderilen çanta, Quietvox'un yanıtı beklenirken hazırlanacaklar arasında durmaz
    expect(page.locator("#hz-soz")).to_contain_text("6 çanta: 1 hazır, 5 kaldı")
    assert bags_in_order(page)[-1] == "02"


def test_long_preparation_list_prints_every_bag(app):
    page, world = app
    world.deliveries = [make_order(n, "delivery", day_of(world, 1)) for n in range(1, 61)]
    for order in world.deliveries:  # gerçek çantalar kadar kalem: malzeme sütunu ötekileri sıkıştırır
        order["dr_form"]["equipment"] += [item(EARPHONE, "34"), item(OVER_EAR, "2"), item("Lanyards", "Quietvox Lanyard")] + [
            item(f"Deneme malzemesi {i}", "1") for i in range(8)]
    refresh(page)
    page.locator("#tab-prep").click()
    page.evaluate("() => { window.basildi = 0; window.print = () => { window.basildi += 1; }; }")
    page.get_by_role("button", name="Listeyi yazdır (A4)").click()
    expect(page.locator("#print-sheets tbody tr", has_text="Deneme Oteli")).to_have_count(60)
    page.wait_for_timeout(100)
    later(page, 1)
    assert page.evaluate("window.basildi") == 1
    page.emulate_media(media="print")
    # Kâğıdın gizleyen kutusundan taşan satır basılmaz
    cut = page.evaluate("""() => [...document.querySelectorAll('#print-sheets tr')].filter(row => {
      for (let box = row.parentElement; box && box.id !== 'print-root'; box = box.parentElement) {
        if (getComputedStyle(box).overflowY !== 'visible' && row.getBoundingClientRect().bottom > box.getBoundingClientRect().bottom + 1) return true;
      }
      return false;
    }).length""")
    assert cut == 0
    # Kişi sayısı "1 / 0" diye iki satıra bölünmez, adet de adından kopmaz
    expect(page.locator(".hz-kagit tbody tr").first).to_contain_text(re.compile("11\u00a0RX Cihaz"))
    assert page.locator(".hz-kagit td.n").first.evaluate("c => { const r = document.createRange(); r.selectNodeContents(c); return r.getClientRects().length; }") == 1
    assert len(re.findall(rb"/Type\s*/Page\b", page.pdf(format="A4"))) > 1


# ---------------------------------------------------------------- aylık rapor

def report(page, month=None):
    click_id(page, "btn-report")
    if month:
        page.locator("#report-month").select_option(month)
    with page.expect_download() as download:
        page.get_by_role("button", name="İndir (Excel)").click()
    text = download.value.path().read_text(encoding="utf-8-sig")
    return list(csv.reader(io.StringIO(text), delimiter=";"))


def test_report_has_finished_orders_and_old_months_and_starts_with_this_month(app):
    page, world = app
    this, old = world.today[:7], (date.fromisoformat(world.today).replace(day=1) - timedelta(days=5)).isoformat()
    future = (date.fromisoformat(world.today).replace(day=28) + timedelta(days=10)).isoformat()
    world.deliveries = [make_order(1, "delivery", old, "returned"), make_order(2, "delivery", world.today, "delivered"),
                        make_order(3, "delivery", world.today), make_order(4, "delivery", old, "cancelled"),
                        make_order(5, "delivery", future), make_order(6, "delivery", "")]
    world.returns = [make_order(1, "return", old, "returned")]
    refresh(page)
    click_id(page, "btn-report")
    months = page.locator("#report-month")
    assert months.locator("option").evaluate_all("l => l.map(o => o.value)") == [future[:7], this, old[:7]]
    assert months.input_value() == this
    page.get_by_role("button", name="Kapat").click()

    rows = [r for r in report(page) if r and r[0] in ("Teslimat", "İade")]
    assert sorted(r[2] for r in rows) == [qv(2), qv(3)]
    rows = [r for r in report(page, old[:7]) if r and r[0] in ("Teslimat", "İade")]
    assert [(r[0], r[2], r[3]) for r in rows] == [("Teslimat", qv(1), "İade alındı"), ("İade", qv(1), "İade alındı")]


def test_report_says_which_part_of_the_month_is_missing(app):
    """Uygulamadaki veri ayın ortasında başlar ya da biterse rapor eksik olduğunu yazar; bilinmeyen kişi sayısı 0 değildir."""
    page, world = app
    world.deliveries = [make_order(1, "delivery", "2026-10-22", "returned"), make_order(2, "delivery", "2026-11-10", "returned"),
                        make_order(3, "delivery", "2027-01-23")]
    world.deliveries[2]["dr_form"]["clients"] = "0"
    world.returns = []
    refresh(page)
    notes = lambda month: [r[0] for r in report(page, month) if r and r[0].startswith("Not:")]
    assert notes("2026-10") == ["Not: 22.10.2026 öncesi uygulamada yok; ayın başı eksik olabilir."]
    assert notes("2026-11") == []
    assert notes("2027-01") == ["Not: 23.01.2027 sonrası uygulamada yok; ayın sonu eksik olabilir."]
    people = {r[2]: r[6] for r in report(page, "2027-01") if r and r[0] == "Teslimat"}
    assert people == {qv(3): ""}
    assert ["Deneme Oteli 03", "1", "0", ""] in report(page, "2027-01")  # otel özetinde de 0 kişi değildir
    world.deliveries[2]["date"] = "2027-01-31"  # ayın son günü: eksik yok
    refresh(page)
    assert notes("2027-01") == []


@pytest.mark.parametrize("text", ['=HYPERLINK("https://ornek.test";"Ödeme")', "+1+1", "-2+3", "@SUM(A1)"])
def test_report_never_writes_a_formula(app, text):
    page, world = app
    world.deliveries = [make_order(1, "delivery", world.today)]
    world.deliveries[0]["waybill"]["tour_manager_name"] = text
    refresh(page)
    cells = [cell for row in report(page) for cell in row]
    assert "'" + text in cells
    assert not [cell for cell in cells if re.match(r"[=+\-@\t\r]", cell)]


# ---------------------------------------------------------------- rota

def route(page):
    page.evaluate("() => { window.open = url => { window.acilan = url; }; }")
    click_id(page, "btn-route")
    url = page.evaluate("window.acilan")
    query = parse_qs(urlsplit(url).query)
    return query.get("waypoints", [""])[0].split("|") + query["destination"]


def test_route_skips_orders_without_an_address_and_says_so(app):
    page, world = app
    world.deliveries = [make_order(n, "delivery", world.today) for n in range(1, 14)]
    for n in (1, 2):
        world.deliveries[n]["location_name"] = world.deliveries[n]["title"] = "Deneme Tur · N/A"
        world.deliveries[n]["waybill"].update(delivery_location="", return_location="")
    refresh(page)
    stops = route(page)
    assert len(stops) == 10 and not [s for s in stops if "N/A" in s or "belli" in s]
    toast = page.locator("#toast")
    expect(toast).to_contain_text("İlk 10 otel rotaya eklendi")
    expect(toast).to_contain_text("2 siparişin adresi yok, rotaya eklenmedi")


# ---------------------------------------------------------------- kanıt fotoğrafı

def png(width, height):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    pixels = zlib.compress((b"\0" + b"\x80" * width) * height)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)) +
            chunk(b"IDAT", pixels) + chunk(b"IEND", b""))


def open_details(page, n):
    card(page, n).locator(".more summary").first.click()


def take_photo(page, n, content):
    card(page, n).locator('input[type="file"]').set_input_files({"name": "foto.png", "mimeType": "image/png", "buffer": content})


def photos(page):
    """Telefonda saklanan fotoğraflar: {anahtar: kayıt}"""
    rows = page.evaluate("""() => new Promise((done, fail) => {
      const open = indexedDB.open('QuietvoxPhotosDB', 1);
      open.onerror = () => fail(open.error);
      open.onsuccess = () => {
        const all = open.result.transaction('photos').objectStore('photos').getAll();
        all.onsuccess = () => { open.result.close(); done(all.result); };
      };
    })""")
    return {row["orderKey"]: row for row in rows}


def store_photo(page, key, days_old=0):
    page.evaluate("""([key, age]) => new Promise(done => {
      const open = indexedDB.open('QuietvoxPhotosDB', 1);
      open.onsuccess = () => {
        const tx = open.result.transaction('photos', 'readwrite');
        tx.objectStore('photos').put({ orderKey: key, dataUrl: 'data:image/gif;base64,R0lGODlhAQABAAAAACw=', timeStr: '01.12.2026 10:00',
          hotel: 'Deneme Oteli', qvId: '1', ts: Date.now() - age * 86400000 });
        tx.oncomplete = () => { open.result.close(); done(); };
      };
    })""", [key, days_old])


def test_photo_is_stamped_inside_the_picture_stored_and_enlarged(app):
    page, world = app
    world.deliveries[0]["location_name"] = "Uzun Adlı Deneme Oteli Boğaziçi Kongre Merkezi ve Konaklama Tesisleri"
    refresh(page)
    page.evaluate("""() => {
      window.damga = [];
      const write = CanvasRenderingContext2D.prototype.fillText;
      CanvasRenderingContext2D.prototype.fillText = function (text, x, y, room) {
        window.damga.push({ text, left: x, right: x + this.measureText(text).width, width: this.canvas.width });
        return write.apply(this, arguments);
      };
    }""")
    open_details(page, 1)
    take_photo(page, 1, png(960, 1280))
    expect(page.locator("#toast")).to_contain_text("Kanıt fotoğrafı damgalandı ve kaydedildi")
    stamp = page.evaluate("window.damga")[0]
    assert qv(1) in stamp["text"] and "Uzun Adlı" in stamp["text"]
    assert stamp["left"] >= 0 and stamp["right"] <= stamp["width"], stamp
    assert set(photos(page)) == {f"delivery:{qv(1)}"}

    box = page.locator("#photo-lightbox")
    page.get_by_role("button", name="Kanıt fotoğrafını büyüt").click()
    expect(box).to_be_visible()
    page.keyboard.press("Escape")
    expect(box).to_be_hidden()

    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="Fotoğrafı sil").click()
    expect(page.locator("#toast")).to_contain_text("Fotoğraf silindi")
    assert photos(page) == {}


@pytest.mark.parametrize("width, font", [(320, "m"), (320, "xl"), (375, "m"), (375, "xl"), (1024, "xl"), (1280, "m"), (1280, "xl")])
def test_time_of_the_photo_is_not_under_the_delete_button(app, width, font):
    page, _ = app
    store_photo(page, f"delivery:{qv(1)}")
    page.evaluate("font => localStorage.setItem('qv.font.v1', JSON.stringify(font))", font)
    page.set_viewport_size({"width": width, "height": 812})
    page.reload()
    open_details(page, 1)
    expect(card(page, 1).locator(".foto span")).to_have_text("01.12.2026 10:00")
    covered = card(page, 1).locator(".ek-is", has=page.locator(".foto")).evaluate("""box => {
      const text = document.createRange();
      text.selectNodeContents(box.querySelector('.foto span'));
      const a = text.getBoundingClientRect(), b = box.querySelector('.btn').getBoundingClientRect();
      return Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0;
    }""")
    assert not covered


def test_unreadable_photo_is_reported_and_not_stored(app):
    page, _ = app
    open_details(page, 1)
    take_photo(page, 1, b"bu bir resim degil")
    expect(page.locator("#toast")).to_contain_text("Fotoğraf açılamadı, kaydedilmedi")
    assert photos(page) == {}
    # Seçim boşalır: telefon aynı dosya yeniden seçilince de haber versin
    assert card(page, 1).locator('input[type="file"]').evaluate("i => i.files.length") == 0


def test_photo_that_does_not_fit_on_the_phone_is_reported(app):
    page, _ = app
    page.evaluate("""() => {
      const put = IDBObjectStore.prototype.put;
      IDBObjectStore.prototype.put = function (row) { const req = put.call(this, row); this.transaction.abort(); return req; };
    }""")
    open_details(page, 1)
    take_photo(page, 1, png(40, 40))
    expect(page.locator("#toast")).to_contain_text("Fotoğraf kaydedilemedi")
    expect(card(page, 1).get_by_role("button", name="Kanıt fotoğrafı çek")).to_be_visible()


def test_pictures_are_read_only_when_shown_and_old_ones_are_removed(app):
    page, _ = app
    for n in (1, 2, 3):
        store_photo(page, f"delivery:{qv(n)}")
    store_photo(page, f"delivery:{qv(4)}", days_old=91)
    page.context.add_init_script("""
      window.okunan = [];
      for (const name of ['get', 'getAll', 'openCursor']) {
        const read = IDBObjectStore.prototype[name];
        IDBObjectStore.prototype[name] = function (key) { window.okunan.push(name + ':' + (key || '')); return read.apply(this, arguments); };
      }""")
    page.reload()
    expect(card(page, 1)).to_be_visible()
    page.wait_for_timeout(300)
    assert page.evaluate("window.okunan") == []
    open_details(page, 2)
    expect(card(page, 2).locator(".foto img")).to_have_attribute("src", re.compile("^data:image/"))
    expect(card(page, 2)).to_contain_text("01.12.2026 10:00")
    assert page.evaluate("window.okunan") == [f"get:delivery:{qv(2)}"]
    later(page, 6)
    page.wait_for_timeout(300)
    assert set(photos(page)) == {f"delivery:{qv(n)}" for n in (1, 2, 3)}


@pytest.mark.parametrize("tab, status", [("tab-returns", "delivered"), ("nav-archive", "returned")])
def test_delivery_note_and_photo_are_seen_from_the_return(app, tab, status):
    page, world = app
    world.returns[0]["status"] = status  # iade alınınca kart Önceden Alınanlar'a geçer; kanıt orada da durur
    key = f"delivery:{qv(50)}"
    store_photo(page, key)
    page.evaluate("""key => localStorage.setItem('qv.marks.v1', JSON.stringify({ [key]: { note: 'Resepsiyona bırakıldı', items: {}, ts: Date.now() } }))""", key)
    page.reload()
    click_id(page, tab)
    open_details(page, 50)
    expect(card(page, 50)).to_contain_text("Resepsiyona bırakıldı")
    expect(card(page, 50).locator(".foto img")).to_have_attribute("src", re.compile("^data:image/"))


def test_photo_opens_above_the_order_window(app):
    page, world = app
    store_photo(page, f"delivery:{qv(1)}")
    page.reload()
    page.locator("#tab-prep").click()
    page.locator("#hz-yarin").click()
    bag(page, 1).get_by_role("button", name="Sipariş ayrıntısı").click()
    page.get_by_role("button", name="Kanıt fotoğrafını büyüt").click()
    on_top = """() => { const r = document.querySelector('#lightbox-close').getBoundingClientRect();
      return document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2).id; }"""
    expect(page.locator("#photo-lightbox")).to_be_visible()
    assert page.evaluate(on_top) == "lightbox-close"
    page.locator("#lightbox-close").click()
    expect(page.locator("#photo-lightbox")).to_be_hidden()
    expect(page.locator("#dlg")).to_be_visible()


# ---------------------------------------------------------------- Sistem ekranının ilk cümlesi

def test_problem_title_is_not_broken_on_the_smallest_phone_with_the_largest_text(app):
    page, world = app
    page.set_viewport_size({"width": 320, "height": 640})
    page.evaluate("document.documentElement.classList.add('fs-xl')")
    world.dispatch_status = 503
    page.locator("#list .check").first.click()
    confirm(page)
    page.evaluate("document.querySelector('#btn-system').click()")
    title = page.locator("#ekran-sistem h2").first
    expect(title).to_have_text("1 iş gönderilemedi")
    assert title.evaluate("""h => { const t = h.firstChild, i = t.nodeValue.lastIndexOf(' ') + 1, r = document.createRange();
      r.setStart(t, i); r.setEnd(t, t.nodeValue.length); return r.getClientRects().length; }""") == 1
