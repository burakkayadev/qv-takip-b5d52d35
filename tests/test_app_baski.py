"""Yazdırma, önizleme, toplu seçim ve toplu gönderim.

test_app_flow.py'nin sahte dünyasını kullanır; hiçbir istek gerçek Quietvox'a, GitHub'a ya da e-postaya gitmez.
Yazdırma ekranı açılmaz: window.print sayan bir işlevle değiştirilir, sayfa sayısı Chromium'un PDF çıktısından okunur.
"""
from __future__ import annotations

import re
import zlib
from datetime import datetime, timedelta

import pytest
from playwright.sync_api import expect

from test_app_core import (PENDING, QUEUE, action_button, actions, click_id, close_app, queue_offline, qv, send,
                           send_all, stored)
from test_app_flow import (PASSWORD, RELAY, app, browser, card, confirm, later, make_order,  # noqa: F401 (fixture'lar)
                           new_phone, orders_in, site)

PRINTED, NOTIFY, QUESTIONS = "qv.printed.v1", "qv.notify.queue.v1", "qv.soru.v1"
A4 = {"format": "A4", "print_background": False, "prefer_css_page_size": True}


def refresh(page):
    page.locator("#btn-refresh").click()
    expect(page.locator("#toast")).to_contain_text("Veriler güncellendi")


def count_prints(page):
    page.evaluate("() => { window.basilan = 0; window.print = () => { window.basilan++; }; }")


def printed(page):
    return page.evaluate("window.basilan")


def open_print(page, n):
    card(page, n).locator("button.qbtn", has_text="Yazdır").click()


def choose(page, mode, preview=False):
    row = page.locator(f'#dlg [data-print-mode="{mode}"]')
    if not preview:
        row.locator(".btn-print").click()
    else:
        row.get_by_role("button", name="Önizle").click()
        page.locator("#pv-print").click()
    later(page, 1)


def print_order(page, n, mode="form", preview=False):
    """Siparişi basar; "kâğıda çıktı mı" sorusu (sorulursa) açık kalır."""
    later(page, 2)  # çift yazdırma kilidi
    open_print(page, n)
    choose(page, mode, preview)


def answer(page, text):
    page.locator("#dlg button", has_text=text).click()


def mails(world):
    return [d for d in world.dispatches if "notify.yml" in d["yol"]]


def select_mode(page):
    page.locator("#btn-filters").click()
    page.locator("#btn-select").click()


def select(page, *numbers):
    select_mode(page)
    for n in numbers:
        card(page, n).locator(".sel-box").click()


def second_day(world):
    """Parçalı teslimat: 1. siparişin iki gün sonraki ikinci teslimatı (kazıyıcı kimliğe günü ekler)."""
    second = make_order(1, "delivery", (datetime.fromisoformat(world.today) + timedelta(days=2)).date().isoformat())
    second["id"] = f"{qv(1)}_2"
    return second


def pages_in(pdf: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page\b(?!s)", pdf))


def colours_in(pdf: bytes) -> set:
    """PDF'in boyadığı bütün renkler."""
    seen = set()
    for packed in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        try:
            text = zlib.decompress(packed)
        except zlib.error:  # yazı tipi, resim
            continue
        seen.update(re.findall(rb"([\d.]+ [\d.]+ [\d.]+) (?:rg|RG)\b", text))
    return {c.decode() for c in seen}


# ---------------------------------------------------------------- Büyük basılınca

@pytest.mark.parametrize("preview", [False, True])
@pytest.mark.parametrize("mode", ["form", "both"])
def test_printing_the_form_marks_sends_and_mails(app, mode, preview):
    page, world = app
    count_prints(page)
    open_print(page, 1)
    expect(page.locator("#dlg")).to_contain_text("Büyük basınca Quietvox'a Teslim Edildi gönderilir")
    choose(page, mode, preview)
    assert printed(page) == 1
    assert world.dispatches == [], "kâğıdın çıktığı onaylanmadan bir şey gitmemeli"
    answer(page, "Evet")
    expect(card(page, 1)).to_contain_text("Gönderildi")
    day = world.deliveries[0]["date"]
    assert [(d["action"], d["order_ids"]) for d in actions(world)] == [("delivered", f"{qv(1)}:{day}")]
    assert [d["orders"] for d in mails(world)] == [f"{qv(1)}:{day}"]
    assert list(stored(page, PRINTED)) == [f"{qv(1)}:{day}"]
    expect(page.locator("#print-root")).to_have_attribute("aria-hidden", "true")


@pytest.mark.parametrize("preview", [False, True])
def test_printing_only_the_small_paper_sends_nothing(app, preview):
    page, world = app
    count_prints(page)
    print_order(page, 1, "waybill", preview)
    assert printed(page) == 1
    expect(page.locator("#dlg")).to_be_hidden()
    assert world.dispatches == [] and stored(page, PRINTED) == {}


def test_nothing_is_sent_if_the_paper_did_not_come_out(app):
    page, world = app
    count_prints(page)
    print_order(page, 1)
    answer(page, "Hayır")
    later(page, 2)
    assert world.dispatches == [] and stored(page, PRINTED) == {}
    expect(card(page, 1)).to_contain_text("Hazırlandı")
    print_order(page, 1, preview=True)  # önizlemede "Hayır" denirse önizleme açık kalır, yeniden basılabilir
    answer(page, "Hayır")
    expect(page.locator("#pv-print")).to_be_visible()
    later(page, 2)
    page.locator("#pv-print").click()
    answer(page, "Evet")
    expect(card(page, 1)).to_contain_text("Gönderildi")
    assert len(actions(world)) == 1


@pytest.mark.parametrize("how", ["Escape", "outside"])
def test_closing_the_question_says_that_nothing_was_sent(app, how):
    page, world = app
    count_prints(page)
    print_order(page, 1)
    expect(page.locator("#dlg")).to_contain_text("Büyük kâğıda çıktı mı?")
    if how == "Escape":  # Android geri tuşu da aynı yoldan geçer
        page.keyboard.press("Escape")
    else:
        page.mouse.click(5, 5)
    expect(page.locator("#dlg")).to_be_hidden()
    expect(page.locator("#toast")).to_contain_text("Quietvox'a bir şey gönderilmedi")
    assert world.dispatches == [] and stored(page, PRINTED) == {}


def test_question_is_always_about_the_order_on_the_paper(app):
    page, world = app
    page.context.route("https://fonts.googleapis.com/**", lambda route: None)  # yavaş ağ: baskı yazı tipini bekler
    page.evaluate("() => { window.basilan = []; window.print = () => basilan.push(document.querySelector('.dr-qr-id').textContent); }")
    for n in (1, 2):  # ikinci siparişin Büyük'ü, birincisi yazıcıya gitmeden istenir
        open_print(page, n)
        page.locator('#dlg [data-print-mode="form"] .btn-print').click()
    later(page, 1)
    assert printed(page) == [qv(2)]
    expect(page.locator("#dlg")).to_contain_text(qv(2))
    answer(page, "Evet")
    expect(card(page, 2)).to_contain_text("Gönderildi")
    assert [d["order_ids"][:10] for d in actions(world)] == [qv(2)]


def test_double_tap_prints_once_on_android(app):
    page, _ = app  # Android'de "afterprint" yazdırma ekranı açılır açılmaz gelir
    page.evaluate("""() => { window.basilan = 0;
      window.print = () => { window.basilan++; window.dispatchEvent(new Event('afterprint')); }; }""")
    open_print(page, 1)
    page.locator('#dlg [data-print-mode="waybill"]').get_by_role("button", name="Önizle").click()
    page.locator("#pv-print").dblclick()
    assert printed(page) == 1
    later(page, 2)
    page.locator("#pv-print").click()  # kilit kendiliğinden açılır
    assert printed(page) == 2


def test_order_cancelled_while_the_question_is_open_is_not_sent(app):
    page, world = app
    count_prints(page)
    print_order(page, 1)
    world.deliveries[0]["status"] = "cancelled"
    click_id(page, "btn-refresh")
    expect(page.locator("#toast")).to_contain_text("Veriler güncellendi")
    answer(page, "Evet")
    expect(page.locator("#toast")).to_contain_text("Quietvox'a bir şey gönderilmedi")
    later(page, 1)
    assert world.dispatches == []


def test_print_that_never_opened_is_not_asked_about(app):
    page, world = app
    count_prints(page)
    page.clock.pause_at(page.evaluate("Date.now()") / 1000 + 1)  # saat durur: çift yazdırma kilidi (1,2 sn) sürer
    for n, mode in ((1, "waybill"), (2, "form")):
        open_print(page, n)
        page.locator(f'#dlg [data-print-mode="{mode}"] .btn-print').click()
        page.wait_for_timeout(300)
    assert printed(page) == 1
    expect(page.locator("#dlg")).to_be_hidden()
    later(page, 2)
    assert world.dispatches == [] and stored(page, PRINTED) == {}


def test_order_that_failed_before_is_sent_again_when_printed(app):
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    world.finish("failure")
    later(page, 13)
    expect(card(page, 1)).to_contain_text("İşlenemedi")
    count_prints(page)
    print_order(page, 1)
    answer(page, "Evet")
    expect(card(page, 1)).to_contain_text("sonucu bekleniyor")
    assert len(actions(world)) == 2 and len(mails(world)) == 1


def test_mail_goes_once_and_never_for_unsent_states(app):
    page, world = app
    send(page, 1)  # önce karttan "Hazırlandı", sonra Büyük: işlem yinelenmez, e-posta bir kez gider
    expect(card(page, 1)).to_contain_text("Gönderildi")
    count_prints(page)
    print_order(page, 1)
    expect(page.locator("#dlg")).to_contain_text("yalnızca bilgilendirme e-postası gider")
    answer(page, "Evet")
    later(page, 1)
    assert (len(actions(world)), len(mails(world))) == (1, 1)
    print_order(page, 1)  # yeniden basım: soracak bir şey yok
    expect(page.locator("#dlg")).to_be_hidden()
    assert (len(actions(world)), len(mails(world))) == (1, 1)


@pytest.mark.parametrize("status", ["returned", "cancelled"])
def test_returned_or_cancelled_order_is_printed_without_sending(app, status):
    page, world = app
    world.deliveries[0]["status"] = status
    refresh(page)
    if status == "returned":
        click_id(page, "nav-archive")
    else:  # iptal edilen yalnızca aramada görünür
        page.locator("#search").fill(qv(1))
    count_prints(page)
    page.evaluate("""() => [...document.querySelectorAll('#list .card button')].find(b => /^Yazdır/.test(b.textContent.trim())).click()""")
    expect(page.locator("#dlg [data-print-mode]")).to_have_count(3)
    expect(page.locator("#dlg")).not_to_contain_text("e-postası gider")
    choose(page, "form")
    assert printed(page) == 1
    expect(page.locator("#dlg")).to_be_hidden()  # gönderilecek bir şey yok: soru da sorulmaz
    assert world.dispatches == []


def test_mail_request_is_kept_until_it_is_accepted(app):
    page, world = app
    count_prints(page)
    world.dispatch_status = 500
    print_order(page, 1)
    answer(page, "Evet")
    expect(card(page, 1)).to_contain_text("yeniden denenecek")
    waiting = page.evaluate("k => JSON.parse(localStorage.getItem(k))", NOTIFY)
    assert [p["orders"][:10] for p in waiting] == [qv(1)]
    url = close_app(page)  # uygulama kapanıp açılsa da istek durur
    world.dispatch_status = 204
    page.goto(url)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    later(page, 1)
    assert [m["istek"] for m in mails(world)] == [waiting[0]["istek"]]
    assert page.evaluate("k => JSON.parse(localStorage.getItem(k))", NOTIFY) == []


def test_mail_request_survives_the_app_being_closed_mid_way(app):
    page, world = app
    count_prints(page)
    page.context.route("https://script.google.com/**", lambda route: None)  # yanıt hiç gelmez
    print_order(page, 1)
    answer(page, "Evet")
    later(page, 1)
    assert len(page.evaluate("k => JSON.parse(localStorage.getItem(k))", NOTIFY)) == 1


def test_unconnected_phone_keeps_the_form_in_the_queue(new_phone):
    page, world = new_phone
    count_prints(page)
    print_order(page, 1)
    expect(page.locator("#dlg")).to_contain_text("Bu telefon henüz bağlı değil")
    answer(page, "Evet")
    expect(page.locator("#toast")).to_contain_text("sıraya alındı")
    expect(card(page, 1)).to_contain_text("telefon bağlı değil")
    assert list(stored(page, QUEUE)) == [f"delivery:{qv(1)}"]
    page.locator("#toast").get_by_role("button", name="Ayarlar").click()
    dlg = page.locator("#dlg")
    dlg.locator('input[type="url"]').fill(RELAY)
    dlg.get_by_placeholder("Uygulama şifresi").fill(PASSWORD)
    dlg.locator("button", has_text="Bağlan ve dene").click()
    expect(card(page, 1)).to_contain_text("Gönderildi")
    later(page, 1)
    assert (len(actions(world)), len(mails(world))) == (1, 1)


def test_printed_marks_of_two_windows_do_not_erase_each_other(app):
    page, world = app
    other = page.context.new_page()
    other.goto(page.url)
    expect(card(other, 2)).to_be_visible()
    for window, n in ((page, 1), (other, 2)):
        count_prints(window)
        open_print(window, n)
        window.locator('#dlg [data-print-mode="form"] .btn-print').click()
        answer(window, "Evet")
    expect(card(other, 2)).to_contain_text("Büyük yazdırıldı")
    day = world.deliveries[0]["date"]
    assert set(stored(page, PRINTED)) == {f"{qv(1)}:{day}", f"{qv(2)}:{day}"}


def test_printed_mark_belongs_to_one_day_of_a_split_delivery(app):
    page, world = app
    world.deliveries = world.deliveries[:2] + [second_day(world)]
    page.evaluate("([k, map]) => localStorage.setItem(k, JSON.stringify(map))", [PRINTED, {qv(1): 1, qv(2): 1}])
    page.evaluate("k => { const m = JSON.parse(localStorage[k]); for (const id in m) m[id] = Date.now(); localStorage[k] = JSON.stringify(m); }", PRINTED)
    page.reload()
    first, later_day = card(page, 1), page.locator(f'#list .card[data-qv-id="{qv(1)}_2"]')
    expect(card(page, 2)).to_contain_text("Büyük yazdırıldı")  # eski sürümün yalnız numaralı kaydı, tek günlü sipariş
    for one in (first, later_day):  # hangi günün basıldığı o kayıtta yazmıyor
        expect(one).to_be_visible()
        expect(one).not_to_contain_text("Büyük yazdırıldı")
    count_prints(page)
    print_order(page, 1)
    answer(page, "Evet")
    expect(first).to_contain_text("Büyük yazdırıldı")
    expect(later_day).not_to_contain_text("Büyük yazdırıldı")
    later(page, 2)
    later_day.locator("button.qbtn").click()  # öteki günün Büyük'ü ilk kez basılıyor: e-postası da gider
    choose(page, "form")
    answer(page, "Evet")
    expect(later_day).to_contain_text("Büyük yazdırıldı")
    later(page, 1)
    days = [world.deliveries[0]["date"], world.deliveries[2]["date"]]
    assert [d["orders"] for d in mails(world)] == [f"{qv(1)}:{d}" for d in days]


# ---------------------------------------------------------------- soru yanıtlanmadan kapanan uygulama

def print_and_die(page, world, *numbers):
    """Büyük'ü basar; "çıktı mı" sorusu açıkken telefon uygulamayı kapatır ve kullanıcı yeniden açar."""
    page.evaluate("k => { window.print = () => { window.basilirken = localStorage.getItem(k); }; }", QUESTIONS)
    if len(numbers) == 1:
        print_order(page, *numbers)
    else:
        select(page, *numbers)
        page.locator("#bulk-both").click()
        choose(page, "form")
    expect(page.locator("#dlg")).to_contain_text("Büyük kâğıda çıktı mı?")
    assert qv(numbers[0]) in page.evaluate("window.basilirken"), "kayıt yazdırma ekranından önce yazılmalı"
    click_id(page, "btn-refresh")  # veri kendiliğinden de yenilenir: soru penceresi açıkken bantta ayrıca sorulmaz
    expect(page.locator("#toast")).to_contain_text("Veriler güncellendi")
    expect(question(page)).to_have_count(0)
    page.goto(close_app(page))
    expect(page.locator("#list .card").first).to_be_visible()


def question(page):
    return page.locator("#banners .banner", has_text="Büyük kâğıda çıktı mı?")


@pytest.mark.parametrize("numbers, name", [((1,), "Deneme Oteli 01"), ((1, 2, 3), "3 sipariş")])
def test_unanswered_question_is_asked_again_when_the_app_reopens(app, numbers, name):
    page, world = app
    print_and_die(page, world, *numbers)
    expect(question(page)).to_contain_text(f"{name}: Büyük kâğıda çıktı mı?")
    printed_at = stored(page, QUESTIONS)[f"delivery:{qv(numbers[0])}"]
    later(page, 2)
    assert world.dispatches == [], "yanıt gelmeden bir şey gitmemeli"
    question(page).click()
    dlg = page.locator("#dlg")
    expect(dlg).to_contain_text("Teslim Edildi gönderilir")
    for n in numbers:
        expect(dlg).to_contain_text(qv(n))
    answer(page, "Evet")
    expect(card(page, numbers[-1])).to_contain_text("Gönderildi")
    expect(question(page)).to_have_count(0)
    later(page, 1)
    day = world.deliveries[0]["date"]
    sent = ",".join(f"{qv(n)}:{day}" for n in numbers)
    assert [d["order_ids"] for d in actions(world)] == [sent] and [d["orders"] for d in mails(world)] == [sent]
    mail_time = datetime.fromisoformat(mails(world)[0]["printed_at"].replace("Z", "+00:00"))
    assert round(mail_time.timestamp() * 1000) == printed_at, "e-posta yanıtın değil baskının saatini yazmalı"
    page.reload()
    expect(card(page, 1)).to_contain_text("Büyük yazdırıldı")
    expect(question(page)).to_have_count(0)


def test_reopened_app_shows_the_unanswered_question_at_the_top(app):
    """Tarayıcı eski kaydırmaya dönünce sorunun bandı ekranın üstünde, görünmez kalıyordu."""
    page, _ = app
    count_prints(page)
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    print_order(page, 17)
    expect(page.locator("#dlg-title")).to_have_text("Büyük kâğıda çıktı mı?")
    page.reload()
    expect(question(page)).to_be_in_viewport()
    question(page).click()
    answer(page, "Hayır")
    page.evaluate("window.scrollTo(0, 900)")  # soru kalmayınca liste kaldığı yerden sürer
    page.reload()
    expect(card(page, 1)).to_be_attached()
    page.wait_for_function("window.scrollY > 300")


def test_question_answered_in_one_window_leaves_the_other(app):
    page, _ = app
    count_prints(page)
    other = page.context.new_page()
    other.goto(page.url)
    expect(card(other, 1)).to_be_visible()
    print_order(page, 1)
    expect(question(other)).to_be_visible()
    answer(page, "Hayır")
    expect(question(other)).to_have_count(0)


def test_question_answered_with_no_is_not_asked_again(app):
    page, world = app
    count_prints(page)
    print_order(page, 1)
    answer(page, "Hayır")
    expect(page.locator("#toast")).to_contain_text("bir şey gönderilmedi")
    page.reload()
    expect(card(page, 1)).to_be_visible()
    expect(page.locator("#updated")).to_contain_text("Güncel")
    expect(question(page)).to_have_count(0)
    print_and_die(page, world, 1)
    question(page).click()
    page.keyboard.press("Escape")  # Android geri tuşu da "hayır"dır
    expect(question(page)).to_have_count(0)
    page.reload()
    expect(card(page, 1)).to_be_visible()
    expect(question(page)).to_have_count(0)
    assert world.dispatches == [] and stored(page, PRINTED) == {}


def test_question_is_not_lost_when_another_window_takes_its_place(app):
    page, world = app
    count_prints(page)
    late = []  # 2. siparişin gönderim yanıtı, 1. siparişin sorusu açıkken gelir
    page.context.route("https://script.google.com/**", late.append, times=1)
    send(page, 2)
    print_order(page, 1)
    expect(page.locator("#dlg-title")).to_have_text("Büyük kâğıda çıktı mı?")
    world.reply(late[0], 401, {"message": "Şifre yanlış"})
    page.locator("#toast").get_by_role("button", name="Ayarlar").click()
    expect(page.locator("#dlg-title")).to_have_text("Ayarlar")
    page.keyboard.press("Escape")
    expect(page.locator("#dlg")).to_be_hidden()
    expect(question(page)).to_contain_text("Deneme Oteli 01:")  # yanıtlanmadı: "Hayır" sayılmaz
    expect(page.locator("#toast")).not_to_contain_text("bir şey gönderilmedi")
    question(page).click()
    answer(page, "Evet")
    expect(card(page, 1)).to_contain_text("Gönderildi")
    expect(question(page)).to_have_count(0)


def test_finished_cancelled_and_old_orders_leave_the_question(app):
    page, world = app
    print_and_die(page, world, 1, 2, 3)
    world.deliveries[0]["status"] = "delivered"
    world.deliveries[1]["status"] = "cancelled"
    refresh(page)
    expect(question(page)).to_contain_text("Deneme Oteli 03: Büyük kâğıda çıktı mı?")
    assert list(stored(page, QUESTIONS)) == [f"delivery:{qv(3)}"]
    page.evaluate("k => { const m = JSON.parse(localStorage[k]); for (const id in m) m[id] -= 2 * 864e5; localStorage[k] = JSON.stringify(m); }", QUESTIONS)
    refresh(page)
    expect(question(page)).to_have_count(0)
    assert stored(page, QUESTIONS) == {} and world.dispatches == []


def test_only_a_printed_large_paper_leaves_a_question(app):
    page, _ = app
    page.evaluate("k => { window.kayit = []; window.print = () => { window.kayit.push(localStorage.getItem(k)); }; }", QUESTIONS)
    open_print(page, 1)
    page.locator('#dlg [data-print-mode="form"]').get_by_role("button", name="Önizle").click()
    page.locator("#pv-close").click()  # Büyük'e bakıldı, basılmadı
    print_order(page, 1, "waybill")
    later(page, 2)
    page.evaluate("document.getElementById('btn-summary').click()")
    answer(page, "Yazdır (A4)")
    later(page, 2)
    assert page.evaluate("window.kayit") == [None, None]
    print_order(page, 1, preview=True)
    expect(page.locator("#dlg")).to_contain_text("Büyük kâğıda çıktı mı?")
    assert qv(1) in page.evaluate("window.kayit[2]")


def test_reserved_orders_of_a_bulk_print_are_not_asked_later(app):
    page, world = app
    world.deliveries[0]["status"] = "reserved"
    refresh(page)
    page.evaluate("window.print = () => {}")
    select(page, 1, 2)
    page.locator("#bulk-both").click()
    choose(page, "form")
    page.goto(close_app(page))
    expect(question(page)).to_contain_text("Deneme Oteli 02:")  # Rezerve olan topluca gönderilmez, sonradan da sorulmaz


def test_printing_without_internet_says_so_and_sends_later(app):
    page, world = app
    count_prints(page)
    page.context.set_offline(True)
    print_order(page, 1)
    answer(page, "Evet")
    expect(page.locator("#toast")).to_contain_text("İnternet yok")  # genel "Büyük basıldı" iletisi bunu örtmemeli
    assert world.dispatches == []
    page.context.set_offline(False)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    later(page, 6)
    assert (len(actions(world)), len(mails(world))) == (1, 1)


# ---------------------------------------------------------------- toplu yazdırma ve gönderim

def test_reserved_orders_are_counted_and_left_out_of_bulk_send(app):
    page, world = app
    for n in (2, 5):
        world.deliveries[n - 1]["status"] = "reserved"
    refresh(page)
    select_mode(page)
    page.locator("#bulk-all").click()
    page.locator("#bulk-send").click()
    dlg = page.locator("#dlg")
    expect(dlg).to_contain_text("15 sipariş hazır mı?")
    expect(dlg).to_contain_text("2 sipariş henüz onaylı değil (Rezerve)")
    assert qv(2) not in dlg.inner_text()
    confirm(page)
    expect(card(page, 17)).to_contain_text("Gönderildi")
    sent = "".join(o for d in actions(world) for o in orders_in(d))
    assert qv(2) not in sent and qv(5) not in sent and qv(1) in sent
    select(page, 2)
    page.locator("#bulk-send").click()
    expect(page.locator("#toast")).to_contain_text("satırından tek tek gönderin")
    expect(dlg).to_be_hidden()


def test_reserved_orders_are_left_out_of_bulk_pickup_too(app):
    page, world = app
    world.deliveries[0]["status"] = world.deliveries[1]["status"] = "delivered"
    world.returns = [make_order(n, "return", world.deliveries[0]["date"]) for n in (1, 2, 3)]
    world.returns[1]["status"] = "reserved"
    refresh(page)
    click_id(page, "nav-returns")
    select_mode(page)
    page.locator("#bulk-all").click()
    page.locator("#bulk-send").click()
    expect(page.locator("#dlg")).to_contain_text("2 sipariş teslim alındı mı?")
    expect(page.locator("#dlg")).to_contain_text("1 sipariş henüz onaylı değil (Rezerve)")
    confirm(page)
    expect(card(page, 3)).to_contain_text("Gönderildi")
    assert [o[:10] for d in actions(world) for o in orders_in(d)] == [qv(1), qv(3)]
    assert {d["action"] for d in actions(world)} == {"returned"}


def test_reserved_orders_are_left_out_when_many_forms_are_printed(app):
    page, world = app
    world.deliveries[1]["status"] = "reserved"
    refresh(page)
    count_prints(page)
    select(page, 1, 2, 3)
    page.locator("#bulk-both").click()
    dlg = page.locator("#dlg")
    expect(dlg.locator(".onay-uyari")).to_contain_text("1 sipariş henüz onaylı değil (Rezerve)")
    assert dlg.inner_text().count("Rezerve") == 1  # aynı bilgi pencerede iki kez yazmaz
    choose(page, "form")
    expect(dlg).to_contain_text("2 sipariş için Teslim Edildi gönderilir")
    expect(dlg).to_contain_text("Rezerve olan 1 sipariş gönderilmez")
    answer(page, "Evet")
    expect(page.locator("#bulkbar")).to_be_hidden()  # iş bitti: satırlarda gönderimin durumu görünür
    expect(card(page, 3)).to_contain_text("Gönderildi")
    later(page, 1)
    day = world.deliveries[0]["date"]
    assert [d["order_ids"] for d in actions(world)] == [f"{qv(1)}:{day},{qv(3)}:{day}"]
    assert [d["orders"] for d in mails(world)] == [f"{qv(1)}:{day},{qv(3)}:{day}"]


def test_single_reserved_order_is_asked_with_a_warning(app):
    page, world = app
    world.deliveries[0]["status"] = "reserved"
    refresh(page)
    count_prints(page)
    print_order(page, 1)
    expect(page.locator("#dlg .onay-uyari")).to_contain_text("henüz onaylı değil")
    answer(page, "Evet")
    expect(card(page, 1)).to_contain_text("Gönderildi")


def test_two_days_of_the_same_order_are_both_sent(app):
    page, world = app
    second = second_day(world)
    world.deliveries.append(second)
    refresh(page)
    count_prints(page)
    select_mode(page)
    later_day = page.locator(f'#list .card[data-qv-id="{qv(1)}_2"]')
    for one in (card(page, 1), later_day):
        one.locator(".sel-box").click()
    expect(page.locator("#bulk-n")).to_have_text("2 sipariş seçildi")
    page.locator("#bulk-both").click()
    choose(page, "form")
    answer(page, "Evet")
    expect(later_day).to_contain_text("Gönderildi")
    assert orders_in(actions(world)[0]) == [f"{qv(1)}:{world.deliveries[0]['date']}", f"{qv(1)}:{second['date']}"]


def test_bulk_window_explains_the_hand_boxes_and_the_returned_counts(app):
    page, world = app
    select(page, 1, 2)
    page.locator("#bulk-send").click()
    note = page.locator("#dlg .dlg-note").first
    expect(note).to_contain_text("Hepsine Quietvox'ta \"Teslim Edildi\" yazılır. Buradan geri alınamaz.")
    expect(note).to_contain_text("Teslim ve iade şekli “elden” seçilir. İadeyi alınca ayrıca bildirirsiniz.")
    answer(page, "Vazgeç")
    page.locator("#bulk-close").click()
    click_id(page, "nav-returns")
    select(page, 50)
    page.locator("#bulk-send").click()
    expect(note).to_contain_text("Pil ve kulaklık kullanılmış sayılır, çok azı iade yazılır. Diğerleri verildiği gibi yazılır.")
    expect(note).not_to_contain_text("%")
    assert world.dispatches == []


def test_bulk_window_says_what_will_not_be_sent(app):
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    select(page, 1, 2)
    page.locator("#bulk-send").click()
    dlg = page.locator("#dlg")
    expect(dlg).to_contain_text("1 sipariş hazır mı?")
    expect(dlg).to_contain_text("Gönderilmeyecek: 1 sipariş zaten sırada ya da gönderilmiş")
    answer(page, "Vazgeç")
    card(page, 2).locator(".sel-box").click()
    page.locator("#bulk-send").click()
    expect(page.locator("#toast")).to_contain_text("1 sipariş zaten sırada ya da gönderilmiş")
    assert len(world.dispatches) == 1


def test_selection_works_in_the_archive(app):
    page, world = app
    world.deliveries[0]["status"] = "delivered"
    world.deliveries[1]["status"] = "returned"
    refresh(page)
    click_id(page, "nav-archive")
    select(page, 1)
    expect(page.locator("#bulk-n")).to_have_text("1 sipariş seçildi")
    expect(page.locator("#bulk-both")).to_be_enabled()
    expect(page.locator("#bulk-send")).to_be_hidden()
    page.locator("#bulk-all").click()
    boxes = page.locator('#list .sel-box[aria-pressed="true"]')
    expect(page.locator("#bulk-n")).to_have_text(f"{boxes.count()} sipariş seçildi")
    assert boxes.count() == page.locator("#list .card").count() >= 2


def test_touching_a_box_does_not_rebuild_the_list_or_lose_focus(app):
    page, _ = app
    focus = "document.activeElement.className + '|' + document.activeElement.id"
    select_mode(page)
    assert page.evaluate(focus).startswith("sel-box")
    expect(card(page, 1).locator(".qbtn")).to_be_hidden()  # tek siparişi bastıran düğme, seçilenleri bastıranla karışmasın
    page.evaluate("document.querySelector('#list .card').isaretli = true")
    box = card(page, 1).locator(".sel-box")
    box.click()
    expect(box).to_have_attribute("aria-pressed", "true")
    expect(card(page, 1)).to_have_class(re.compile(r"\bselected\b"))
    expect(page.locator("#bulk-n")).to_have_text("1 sipariş seçildi")
    assert page.evaluate("document.querySelector('#list .card').isaretli === true"), "liste yeniden kurulmamalı"
    assert page.evaluate(focus).startswith("sel-box")
    box.click()
    expect(page.locator("#bulk-both")).to_be_disabled()
    page.locator("#bulk-close").click()
    assert page.evaluate(focus).endswith("|btn-filters")


def test_back_button_leaves_selection_instead_of_the_app(app):
    page, _ = app  # Chromium'da Escape ile Android geri tuşu aynı yoldan geçer
    selecting = "document.body.classList.contains('selecting')"
    select(page, 1)
    page.locator("#bulk-both").click()
    page.locator('#dlg [data-print-mode="both"]').get_by_role("button", name="Önizle").click()
    page.keyboard.press("Escape")  # önce en üstteki kapanır: önizleme
    expect(page.locator("#pv-print")).to_be_hidden()
    expect(page.locator("#bulk-n")).to_have_text("1 sipariş seçildi")
    page.keyboard.press("Escape")
    expect(page.locator("#bulkbar")).to_be_hidden()
    assert page.evaluate(selecting) is False


# ---------------------------------------------------------------- kâğıt

@pytest.mark.parametrize("mode, count", [("waybill", 1), ("form", 1), ("both", 2)])
def test_each_document_is_exactly_one_page(app, mode, count):
    page, world = app
    world.deliveries[0]["dr_form"]["equipment"] *= 9  # uzun ekipman listesi de sayfayı taşırmaz
    refresh(page)
    count_prints(page)
    print_order(page, 1, mode)
    assert pages_in(page.pdf(**A4)) == count
    page.keyboard.press("Escape")
    select(page, 1, 2, 3)
    later(page, 2)
    page.locator("#bulk-both").click()
    choose(page, mode)
    assert pages_in(page.pdf(**A4)) == 3 * count


def test_paper_is_black_on_white_to_its_edges_in_the_dark_theme(app):
    page, _ = app
    page.evaluate("document.documentElement.setAttribute('data-theme', 'dark')")
    count_prints(page)

    def paper():  # "Arka plan grafikleri" açık baskı
        return colours_in(page.pdf(**{**A4, "print_background": True}))

    assert paper() - {"0 0 0", "1 1 1"}, "ölçüm uygulama ekranının renklerini görmeli"
    print_order(page, 1, "both")
    papers = {"Büyük + Küçük": paper()}
    answer(page, "Hayır")
    later(page, 2)
    page.evaluate("document.getElementById('btn-summary').click()")
    answer(page, "Yazdır (A4)")
    later(page, 1)
    papers["Özet"] = paper()
    later(page, 2)
    page.locator("#tab-prep").click()
    page.get_by_role("button", name="Listeyi yazdır (A4)").click()
    later(page, 1)
    papers["Hazırlık"] = paper()
    assert printed(page) == 3
    assert papers == dict.fromkeys(papers, {"0 0 0", "1 1 1"})


def test_summary_says_which_filter_it_belongs_to(app):
    """Süzülmüş özet yalnızca 'Verilecekler' diyordu: kâğıdı eline alan, sayıyı bütün liste sanıyordu."""
    page, world = app
    world.deliveries = world.deliveries[:3]
    for order in world.deliveries[:2]:
        order["status"] = "reserved"
    refresh(page)
    count_prints(page)

    def headings():
        page.evaluate("document.getElementById('btn-summary').click()")
        title = page.locator("#dlg h2").first.text_content()
        answer(page, "Yazdır (A4)")
        later(page, 2)
        return title, page.locator("#print-sheets h1").text_content()

    page.locator("#prep-radar-toggle").click()
    assert headings() == ("Özet: Verilecekler · Onay bekleyen", "Quietvox · Verilecekler · Onay bekleyen")
    page.evaluate("""() => { const s = document.getElementById('select-hotel');
      s.value = 'Deneme Oteli 01'; s.dispatchEvent(new Event('change', {bubbles: true})); }""")
    title, paper = headings()
    assert title == "Özet: Verilecekler · Onay bekleyen · Deneme Oteli 01" and paper.endswith(" · Onay bekleyen · Deneme Oteli 01")
    page.locator("#search").fill("deneme")  # arama süzgece bakmaz: adı da yazılmaz
    title, paper = headings()
    assert "Onay bekleyen" not in title + paper and "“deneme”" in title


@pytest.mark.parametrize("orders, least", [(17, 1), (60, 2)])
def test_long_summary_continues_on_the_next_page(app, orders, least):
    page, world = app
    world.deliveries = [make_order(n, "delivery", world.deliveries[0]["date"]) for n in range(1, orders + 1)]
    refresh(page)
    count_prints(page)
    page.evaluate("document.getElementById('btn-summary').click()")
    page.locator("#dlg button", has_text="Yazdır (A4)").click()
    later(page, 1)
    assert printed(page) == 1
    page.emulate_media(media="print")
    lost = page.evaluate("""() => [...document.querySelectorAll('#print-sheets tbody tr')].filter(tr => {
      for (let p = tr.parentElement; p; p = p.parentElement) {
        if (/hidden|clip/.test(getComputedStyle(p).overflowY) && p.getBoundingClientRect().bottom < tr.getBoundingClientRect().bottom) return true;
      }
      return !tr.getClientRects().length;
    }).length""")
    assert lost == 0, "kâğıda sığmayan satır kesilmemeli"
    # Ekranda sabit duran katman (süs perdesi, gezinme) kâğıtta her sayfanın satırlarını örter
    covering = page.evaluate("""() => [...document.querySelectorAll('*')].flatMap(e => ['', '::before', '::after'].filter(part => {
      const s = getComputedStyle(e, part || null);
      return e.checkVisibility() && s.position === 'fixed' && s.display !== 'none' && (!part || s.content !== 'none');
    }).map(part => e.tagName + '#' + e.id + part))""")
    assert covering == []
    assert page.locator("#print-sheets thead").count() == 2  # başlık satırı her sayfada yinelenir
    assert pages_in(page.pdf(**A4)) >= least


def test_documents_show_the_real_hotel_return_phone_and_people(app):
    page, world = app
    order = world.deliveries[0]
    order.update(location_name="Deneme Tur · N/A", title="Deneme Tur · Gerçek Otel", raw={"return_phone": "+900000000077"})
    order["waybill"]["delivery_location"] = ""
    order["dr_form"]["clients"] = "0"
    refresh(page)
    count_prints(page)
    print_order(page, 1, "both")
    sheets = page.locator("#print-sheets")
    expect(sheets.locator(".wb-half")).to_contain_text("Gerçek Otel")
    expect(sheets.locator(".wb-half")).to_contain_text("Tel: +900000000077")
    expect(sheets.locator(".dr-sub")).to_contain_text("Gerçek Otel")
    assert "N/A" not in sheets.inner_text()
    assert sheets.locator(".dr-cell", has_text=re.compile("Kişi Sayısı", re.I)).locator(".v").inner_text() == "–" \
        or "0" not in sheets.locator(".dr-cell", has_text=re.compile("Kişi Sayısı", re.I)).locator(".v").inner_text()


def read_qr(rows):
    """Sürüm 1, düzey H, sayısal kipteki 21x21 QR kodu (1 = siyah) okur."""
    size = 21
    masks = [lambda x, y: (x + y) % 2, lambda x, y: y % 2, lambda x, y: x % 3, lambda x, y: (x + y) % 3,
             lambda x, y: (x // 3 + y // 2) % 2, lambda x, y: x * y % 2 + x * y % 3,
             lambda x, y: (x * y % 2 + x * y % 3) % 2, lambda x, y: ((x + y) % 2 + x * y % 3) % 2]
    form = [rows[i][8] for i in range(6)] + [rows[7][8], rows[8][8], rows[8][7]] + [rows[8][14 - i] for i in range(9, 15)]
    value = sum(bit << i for i, bit in enumerate(form)) ^ 0x5412
    assert value >> 13 == 2, "hata düzeltme düzeyi H olmalı"
    mask = masks[value >> 10 & 7]
    fixed = lambda x, y: x == 6 or y == 6 or (x < 9 and y < 9) or (x > 12 and y < 9) or (x < 9 and y > 12)  # noqa: E731
    bits, up = [], True
    for right in (20, 18, 16, 14, 12, 10, 8, 5, 3, 1):
        for y in (range(size - 1, -1, -1) if up else range(size)):
            bits += [rows[y][x] ^ (mask(x, y) == 0) for x in (right, right - 1) if not fixed(x, y)]
        up = not up
    take = lambda n: int("".join(str(int(bits.pop(0))) for _ in range(n)), 2)  # noqa: E731
    assert take(4) == 1, "sayısal kip"
    length, text = take(10), ""
    while length:
        part = min(3, length)
        text += str(take(part * 3 + 1)).zfill(part)
        length -= part
    return text


def test_qr_code_is_drawn_without_any_library(app):
    page, _ = app
    count_prints(page)
    for n in (1, 7, 16):
        print_order(page, n)
        rows = page.evaluate("""() => {
          const c = document.querySelector('.dr-qr canvas'), ctx = c.getContext('2d'), s = c.width / 21;
          return [...Array(21)].map((_, y) => [...Array(21)].map((_, x) =>
            ctx.getImageData((x + .5) * s, (y + .5) * s, 1, 1).data[0] < 128 ? 1 : 0));
        }""")
        assert read_qr(rows) == qv(n)
        page.keyboard.press("Escape")
    assert "qrcode" not in page.content().lower(), "QR için dış betik beklenmemeli"


def test_missing_qr_and_equipment_are_said_before_printing(app):
    page, world = app
    form = world.deliveries[0]["dr_form"]
    form.update(qr_content="delivery-x1", equipment=[])
    refresh(page)
    count_prints(page)
    open_print(page, 1)
    warning = page.locator("#dlg .onay-uyari")
    expect(warning).to_contain_text("ekipman listesi boş")
    expect(warning).to_contain_text("QR kodu yapılamıyor, kâğıda numarası yazılır")
    choose(page, "form")
    expect(page.locator(".dr-qr-fallback")).to_have_text("delivery-x1")


def test_document_fonts_are_only_asked_for_when_printing(app):
    page, _ = app
    fonts = []
    page.on("request", lambda r: fonts.append(r) if "Montserrat" in r.url else None)
    page.reload()
    expect(card(page, 1)).to_be_visible()
    page.wait_for_timeout(300)
    assert fonts == []
    page.context.route("https://fonts.googleapis.com/**", lambda route: None)  # yazı tipi hiç gelmez
    count_prints(page)
    open_print(page, 1)
    page.wait_for_timeout(100)
    assert len(fonts) == 1
    assert page.evaluate("document.querySelector('link[href*=Montserrat]').crossOrigin") == "anonymous"
    page.locator('#dlg [data-print-mode="waybill"] .btn-print').click()
    later(page, 0.5)
    assert printed(page) == 0
    later(page, 0.5)
    assert printed(page) == 1, "yavaş ağ yazdırmayı bekletmemeli"


def table_rows(scope):
    """Tablonun gövde satırları: {ilk hücre: [öteki hücreler]}"""
    rows = scope.locator("tbody tr").evaluate_all("rows => rows.map(r => [...r.cells].map(c => c.textContent))")
    assert len(rows) == len({r[0] for r in rows}), "aynı ad iki satırda yazmamalı"
    return {r[0]: r[1:] for r in rows}


def add_item(order, item, quantity):
    order["dr_form"]["equipment"].append({"item": item, "quantity": quantity, "weight": "", "return_quantity": ""})


def test_summary_uses_the_same_names_and_totals_as_the_preparation_screen(app):
    page, world = app
    world.deliveries = world.deliveries[:3]
    for order, kind in zip(world.deliveries, ("VIKING Lanyards", "VIKING Lanyards", "Quietvox Lanyard")):
        add_item(order, "Lanyards", kind)
    add_item(world.deliveries[0], "Earphone 3.5mm New Style 2017RP(QV1.2S)", "20")
    add_item(world.deliveries[1], "Earphone 3.5mm Old Style(QV1.2)", "5")          # aynı Türkçe ad: tek satırda toplanır
    add_item(world.deliveries[1], "Earphone over the Ear/hearing aid 3.5mm Jack(QV1.300)", "2")  # ayrı kalem kalır
    add_item(world.deliveries[2], "Earphone 3.5mm New Style 2017RP(QV1.2S)", "")   # adedi girilmemiş
    refresh(page)
    page.evaluate("document.getElementById('btn-summary').click()")
    summary = table_rows(page.locator("#dlg table").first)
    assert summary == {"TX Mikrofon": ["3"], "RX Cihaz": ["33"], "Yaka ipi (VIKING)": ["2 sipariş"], "Yaka ipi (Quietvox)": ["1 sipariş"],
                       "Kulaklık": ["25 (1 siparişte yazmıyor)"], "Kulak üstü kulaklık": ["2"]}
    page.keyboard.press("Escape")
    page.locator("#tab-prep").click()
    prep = table_rows(page.locator("#hz-cantalar table").first)
    prep.pop("Kişi")
    assert {name: re.findall(r"\d+", cells[0]) for name, cells in prep.items()} == \
        {name: re.findall(r"\d+", cells[0]) for name, cells in summary.items()}


def test_summary_says_what_is_not_entered_instead_of_counting_zero(app):
    page, world = app
    world.deliveries = world.deliveries[:4]
    for order, clients in zip(world.deliveries, ("12", "0", "", "0")):
        order["dr_form"]["clients"] = clients
    for order in world.deliveries[:2]:  # ikisi aynı otelde, birinin kişi sayısı yok
        order["location_name"] = "Deneme Oteli 01"
    world.deliveries[3]["dr_form"]["equipment"] = []
    refresh(page)
    count_prints(page)
    page.evaluate("document.getElementById('btn-summary').click()")
    hotels = {"Deneme Oteli 01": ["2", "12", "22"], "Deneme Oteli 03": ["1", "–", "11"], "Deneme Oteli 04": ["1", "–", "–"]}
    for where, open_paper in (("#dlg", False), ("#print-sheets", True)):
        if open_paper:
            page.locator("#dlg button", has_text="Yazdır (A4)").click()
            later(page, 1)
        text = page.locator(where).text_content()
        assert "4 sipariş, 12 kişi (3 siparişte yazmıyor)" in text
        assert "1 siparişin ekipman listesi Quietvox'ta yok, toplama girmedi." in text
        assert table_rows(page.locator(f"{where} table").last) == hotels
    # Hiçbirinde yazmıyorsa sayı da boş tablo da çıkmaz
    world.deliveries = world.deliveries[3:]
    refresh(page)
    expect(page.locator("#list .card")).to_have_count(1)
    page.evaluate("document.getElementById('btn-summary').click()")
    dlg = page.locator("#dlg")
    expect(dlg).to_contain_text("1 sipariş, kişi sayısı yazmıyor")
    expect(dlg).to_contain_text("Ekipman listesi Quietvox'ta yok.")
    expect(dlg.locator("table")).to_have_count(1)


# ---------------------------------------------------------------- önizleme ve tema

def test_back_button_closes_the_preview_instead_of_the_app(app):
    page, _ = app  # Chromium'da Escape ile Android geri tuşu aynı yoldan geçer
    open_print(page, 1)
    page.locator('#dlg [data-print-mode="both"]').get_by_role("button", name="Önizle").click()
    expect(page.locator("#pv-title")).to_contain_text(re.compile(r"Büyük \+ Küçük, 2\ssayfa"))
    expect(page.locator("#pv-title")).to_contain_text("Deneme Oteli 01")
    page.keyboard.press("Escape")
    expect(page.locator("#pv-print")).to_be_hidden()
    expect(card(page, 1)).to_be_visible()
    count_prints(page)
    print_order(page, 2, "waybill")  # önceki önizlemenin siparişi (Büyük) Küçük'ün ardından gönderilmez
    expect(page.locator("#dlg")).to_be_hidden()
    url = page.url
    open_print(page, 1)
    page.locator('#dlg [data-print-mode="form"]').get_by_role("button", name="Önizle").click()
    page.locator("#pv-close").dblclick()  # çift dokunuş uygulamadan çıkarmaz
    expect(page.locator("#pv-print")).to_be_hidden()
    expect(card(page, 1)).to_be_visible()
    assert page.url == url


@pytest.mark.parametrize("width", [320, 375, 1280])
def test_preview_shows_the_margins_of_the_paper(app, width):
    page, _ = app
    page.set_viewport_size({"width": width, "height": 800})
    open_print(page, 1)
    page.locator('#dlg [data-print-mode="both"]').get_by_role("button", name="Önizle").click()
    page.wait_for_function("document.querySelectorAll('#print-sheets .sheet-wrap').length === 2")
    # Kâğıdın beyaz çerçevesi (gölgenin yayılması), kâğıdın boyuna göre 8 mm; ekrandan taşmaz, öteki kâğıda binmez
    seen = page.evaluate("""() => {
      const root = document.querySelector('#print-root'), bar = document.querySelector('.pv-bar').getBoundingClientRect().bottom;
      return { room: root.clientWidth, slide: root.scrollWidth - root.clientWidth, bar,
        sheets: [...document.querySelectorAll('#print-sheets .sheet-wrap')].map(s => { const r = s.getBoundingClientRect(), g = getComputedStyle(s).boxShadow;
          return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, white: g.startsWith('rgb(255, 255, 255) 0px 0px 0px'), edge: parseFloat(g.split(' ').pop()) }; }) };
    }""")
    one, two = seen["sheets"]
    for sheet in (one, two):
        assert sheet["white"] and abs(sheet["edge"] - (sheet["right"] - sheet["left"]) * 8 / 194) < 0.5
        assert sheet["left"] - sheet["edge"] >= 8 and seen["room"] - sheet["right"] - sheet["edge"] >= 8
    assert seen["slide"] <= 0
    assert one["top"] - one["edge"] > seen["bar"] and two["top"] - two["edge"] - one["bottom"] - one["edge"] >= 8
    page.emulate_media(media="print")  # baskıda kenarı @page verir, çerçeve çizilmez
    assert page.evaluate("(() => { const c = getComputedStyle(document.querySelector('.sheet-wrap')); return [c.boxShadow, c.margin]; })()") == ["none", "0px"]
    assert pages_in(page.pdf(**A4)) == 2


def test_keyboard_stays_in_the_preview(app):
    page, _ = app
    open_print(page, 1)
    page.locator('#dlg [data-print-mode="both"]').get_by_role("button", name="Önizle").click()
    where = "document.activeElement === document.body || Boolean(document.activeElement.closest('#print-root'))"
    for key in ["Tab"] * 4 + ["Shift+Tab"] * 4:
        page.keyboard.press(key)
        assert page.evaluate(where), "sekme tuşu önizlemenin arkasındaki düğmeye gitmemeli"
    page.keyboard.press("Escape")
    expect(page.locator("#pv-print")).to_be_hidden()
    card(page, 2).locator(".qbtn").focus()  # kapanınca liste yeniden kullanılır
    assert page.evaluate("document.activeElement.className") == "qbtn"


def test_status_bar_follows_the_header_colour(app):
    page, _ = app
    seen = set()
    click_id(page, "btn-settings")  # tema düğmesi Ayarlar penceresinde
    for _ in range(2):
        click_id(page, "btn-theme")
        meta, header = page.evaluate("""() => {
          const probe = document.createElement('i');
          probe.style.color = document.querySelector('meta[name="theme-color"]').content;
          document.body.append(probe);
          const pair = [getComputedStyle(probe).color, getComputedStyle(document.querySelector('.topbar')).backgroundColor];
          probe.remove();
          return pair;
        }""")
        assert meta == header
        seen.add(meta)
    assert len(seen) == 2
