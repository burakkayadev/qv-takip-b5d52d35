"""Ana ekranın sadeliği: tek sıra sayı, kırmızı rozet, kısa başlık, tek cümleler, ilk ekrana sığan siparişler.

test_app_flow.py'nin sahte dünyasını kullanır; hiçbir istek gerçek Quietvox'a ya da GitHub'a gitmez.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from playwright.sync_api import expect

from test_app_core import action_button, click_id, queue_offline, send
from test_app_flow import app, browser, card, later, make_order, new_phone, site  # noqa: F401 (app, browser, new_phone, site: fixture)

TABS = ("deliveries", "returns")


def shown_text(page, selector):
    """Öğenin gözle görülen yazısı (yazı boyu sıfır olan ya da kırpılan parçalar sayılmaz)."""
    return page.evaluate("""s => {
      const kok = document.querySelector(s), metin = [];
      const gez = document.createTreeWalker(kok, NodeFilter.SHOW_TEXT);
      for (let n = gez.nextNode(); n; n = gez.nextNode()) {
        const alan = document.createRange(); alan.selectNodeContents(n);
        const kutu = alan.getBoundingClientRect(), kap = n.parentElement.closest('.sr-only, .sub');
        if (kutu.width > 1 && kutu.height > 1 && !kap) metin.push(n.nodeValue);
      }
      return metin.join(' ').replace(/\\s+/g, ' ').trim();
    }""", selector)


def numbers(page, tab):
    return page.locator(f'button[data-tab="{tab}"][data-filter]')


def day(world, n):
    return (date.fromisoformat(world.today) + timedelta(days=n)).isoformat()


def refresh(page):
    page.locator("#btn-refresh").click()
    expect(page.locator("#toast")).to_contain_text("Veriler güncellendi")


# ---------------------------------------------------------------- teslimi yapılmamış siparişin iadesi

WARNING = "henüz teslim edilmemiş görünüyor"


def test_pickup_of_an_order_that_was_never_delivered_is_asked_with_a_warning(app):
    """Yanlış sekmede "Teslim Alındı" onaylanınca bugünün teslimatı listeden sessizce düşüyordu."""
    page, world = app
    world.deliveries = [make_order(1, "delivery", day(world, 0)), make_order(2, "delivery", day(world, -2), "delivered")]
    world.returns = [make_order(1, "return", day(world, 1)), make_order(2, "return", day(world, 1)),
                     make_order(50, "return", day(world, 1), "delivered")]
    refresh(page)
    page.locator("#tab-returns").click()
    page.locator('button[data-tab="returns"][data-filter="all"]').click()
    dialog = page.locator("#dlg")
    for n, warned in ((1, True), (2, False), (50, False)):  # 2: teslimi yalnızca teslimat kaydında görünüyor
        assert ("simdi" in card(page, n).get_attribute("class").split()) is not warned
        action_button(page, n).click()
        expect(dialog).to_contain_text("teslim alındı mı?")
        if warned:
            expect(dialog).to_contain_text(WARNING + " (teslim günü: Bugün). Yalnızca cihazları geri aldıysanız gönderin.")
        else:
            expect(dialog).not_to_contain_text(WARNING)
        page.keyboard.press("Escape")
    page.locator("#btn-filters").click()
    page.locator("#btn-select").click()
    page.locator("#bulk-all").click()
    page.locator("#bulk-send").click()
    expect(dialog).to_contain_text("3 sipariş teslim alındı mı?")
    expect(dialog).to_contain_text("1 sipariş Quietvox'ta " + WARNING)
    first = dialog.locator(".dlg-list li")  # hangisi olduğu da yazar ve başta durur
    expect(first.nth(0)).to_contain_text("Teslim edilmemiş")
    expect(first.nth(0)).to_contain_text(card(page, 1).get_attribute("data-qv-id"))
    expect(dialog.locator(".dlg-list small")).to_have_count(1)


def test_pickup_warning_is_seen_without_scrolling_on_a_small_screen_with_large_text(app):
    page, world = app
    world.returns = [make_order(1, "return", day(world, 1))]
    world.returns[0]["waybill"]["return_location"] = world.returns[0]["location_name"] = "Conrad Istanbul Bosphorus Otel ve Kongre Merkezi"
    refresh(page)
    page.set_viewport_size({"width": 320, "height": 568})
    page.evaluate("localStorage.setItem('qv.font.v1', '\"xl\"')")
    page.reload()
    page.locator("#tab-returns").click()
    page.locator('button[data-tab="returns"][data-filter="all"]').click()
    action_button(page, 1).click()
    warning, buttons = page.locator("#dlg .onay-uyari").bounding_box(), page.locator("#dlg .dlg-son").bounding_box()
    assert warning["y"] + warning["height"] <= buttons["y"] + 1


def test_pickup_right_after_a_confirmed_delivery_has_no_warning(app):
    """Teslim doğrulandı ama yeni liste henüz gelmedi: "teslim edilmemiş" demek yanlış olurdu."""
    page, world = app
    world.deliveries, world.returns = [make_order(1, "delivery", day(world, 0))], [make_order(1, "return", day(world, 0))]
    refresh(page)
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    world.finish("success")
    later(page, 40)
    expect(card(page, 1)).to_contain_text("doğrulandı")
    page.locator("#tab-returns").click()
    page.locator('button[data-tab="returns"][data-filter="all"]').click()
    action_button(page, 1).click()
    expect(page.locator("#dlg")).to_contain_text("teslim alındı mı?")
    expect(page.locator("#dlg")).not_to_contain_text(WARNING)


def test_bulk_question_about_past_days_asks_whether_they_were_delivered(app):
    page, world = app
    world.deliveries = [make_order(n, "delivery", day(world, -n)) for n in (1, 2)] + [make_order(3, "delivery", day(world, 1))]
    refresh(page)
    page.locator('button[data-tab="deliveries"][data-filter="overdue"]').click()
    page.locator("#btn-filters").click()
    page.locator("#btn-select").click()
    page.locator("#bulk-all").click()
    page.locator("#bulk-send").click()
    expect(page.locator("#dlg h2")).to_have_text("2 sipariş teslim edildi mi?")


@pytest.mark.parametrize("ahead, words", [(0, "Bugünün 1"), (1, "Yarının 1"), (4, "gününün 1")])
def test_empty_day_says_that_its_order_is_only_marked_on_this_phone(app, ahead, words):
    page, world = app
    world.deliveries = [make_order(1, "delivery", day(world, ahead)), make_order(2, "delivery", day(world, 9))]
    refresh(page)
    action_button(page, 1).click()
    page.locator("#dlg button", has_text="Yalnızca burada işaretle").click()
    if ahead < 2:
        page.locator(f'button[data-tab="deliveries"][data-filter="{("today", "tomorrow")[ahead]}"]').click()
    else:
        page.locator("#btn-filters").click()
        page.locator("#date-input").fill(day(world, ahead))
    expect(page.locator("#list")).to_contain_text(words + " siparişi yalnızca bu telefonda işaretli.")


def test_day_heading_does_not_split_its_counts_on_the_narrowest_screen(app):
    page, world = app
    world.deliveries = [make_order(n, "delivery", day(world, 0), "delivered" if n > 14 else "confirmed") for n in range(1, 30)]  # "14 sipariş" ve "15 bitti"
    page.set_viewport_size({"width": 320, "height": 700})
    page.evaluate("localStorage.setItem('qv.font.v1', '\"xl\"')")
    page.reload()
    expect(card(page, 1)).to_be_visible()
    lines = page.locator(".gun-no .yuk, .gun-no > [aria-hidden] > span").evaluate_all(
        "all => all.filter(e => e.offsetWidth).map(e => [e.textContent, e.getClientRects().length, Math.round(e.offsetHeight / parseFloat(getComputedStyle(e).lineHeight))])")
    assert lines and all(height <= 1 for _, _, height in lines), lines
    assert page.evaluate("document.documentElement.scrollWidth") <= 320


def test_return_without_a_date_is_not_counted_as_late(app):
    page, world = app
    world.returns = [make_order(60, "return", day(world, -1), "delivered"), make_order(61, "return", "", "delivered")]
    refresh(page)
    expect(page.locator('button[data-tab="returns"][data-filter="overdue"]')).to_contain_text("1")
    click_id(page, "tab-returns")
    page.locator('button[data-tab="returns"][data-filter="overdue"]').click()
    expect(page.locator("#list .card")).to_have_count(1)


def test_app_opens_where_the_phone_does_not_allow_photo_storage(app):
    page, _ = app  # sayfa hatası olursa fixture kırılır
    page.add_init_script("IDBFactory.prototype.open = () => { throw new DOMException('kapalı', 'SecurityError'); }")
    page.reload()
    expect(card(page, 1)).to_be_visible()
    card(page, 1).locator("summary").click()
    expect(card(page, 1).locator('a[href^="tel:"]').first).to_be_visible()
    assert "+90\u00a0000\u00a0000\u00a000\u00a000" in card(page, 1).evaluate("e => e.textContent")  # numara satır sonunda bölünmez


# ---------------------------------------------------------------- sayılar ve rozet

def test_phone_shows_one_row_of_named_numbers_for_the_open_list(app):
    page, world = app
    world.returns += [make_order(60, "return", day(world, -3), "delivered"), make_order(61, "return", day(world, 1), "delivered")]
    refresh(page)
    for tab, counts in (("deliveries", (0, 0, 17, 17)), ("returns", (1, 1, 1, 2))):
        page.locator(f"#tab-{tab}").click()
        for other in TABS:
            for cell in numbers(page, other).all():
                expect(cell).to_be_visible(visible=other == tab)
        texts = numbers(page, tab).all_inner_texts()
        assert [re.sub(r"\s+", " ", t).strip() for t in texts] == [f"{n} {ad}" for n, ad in zip(counts, ("Geciken", "Bugün", "Yarın", "Tümü"))]
        for i, n in enumerate(counts):  # her sayı, dokununca açılan listenin uzunluğudur
            numbers(page, tab).nth(i).click()
            expect(numbers(page, tab).nth(i)).to_have_attribute("aria-pressed", "true")
            expect(page.locator("#list .card")).to_have_count(n)


def test_numbers_leave_the_phone_where_they_say_nothing(app):
    page, _ = app
    click_id(page, "nav-archive")
    expect(page.locator("#daypanel")).to_be_hidden()
    page.locator("#tab-prep").click()
    expect(page.locator("#daypanel")).to_be_hidden()
    page.set_viewport_size({"width": 1280, "height": 800})  # bilgisayarda iki sıra, her ekranda
    for tab in TABS:
        expect(numbers(page, tab)).to_have_count(4)
        for cell in numbers(page, tab).all():
            expect(cell).to_be_visible()


def test_late_orders_of_the_other_list_show_on_its_button(app):
    page, world = app
    badge = {tab: page.locator(f"#gec-{tab}") for tab in TABS}
    for tab in TABS:
        expect(badge[tab]).to_be_hidden()  # geciken yoksa boş rozet de yok
    world.deliveries += [make_order(40, "delivery", day(world, -2)), make_order(41, "delivery", day(world, -1))]
    world.returns.append(make_order(60, "return", day(world, -3), "delivered"))
    refresh(page)
    page.locator("#tab-deliveries").click()
    expect(badge["returns"]).to_have_text("1")
    expect(badge["returns"]).to_be_visible()
    expect(badge["deliveries"]).to_be_hidden()  # açık listenin gecikeni üstteki sayılarda
    expect(page.get_by_role("button", name="Alınacaklar, 1 geciken")).to_be_visible()

    page.locator("#tab-returns").click()
    expect(badge["returns"]).to_be_hidden()
    expect(badge["deliveries"]).to_have_text("2")
    page.locator("#tab-calendar").click()  # ikisi de açık değil
    for tab in TABS:
        expect(badge[tab]).to_be_visible()


# ---------------------------------------------------------------- başlık ve yoğun gün cümlesi

def test_phone_title_is_only_the_list_name(app):
    page, _ = app
    numbers(page, "deliveries").nth(3).click()
    expect(page.locator("#view-title")).to_have_text("Verilecekler · Tümü")  # ekran okuyucu bütününü okur
    assert shown_text(page, "#view-title") == "Verilecekler"
    page.set_viewport_size({"width": 1280, "height": 800})
    assert shown_text(page, "#view-title") == "Verilecekler · Tümü"


def test_archive_title_still_names_its_day_filter(app):
    page, _ = app  # Önceden Alınanlar'da sayılar yok: süzgeç başlıkta yazmazsa hiçbir yerde görünmez
    click_id(page, "nav-archive")
    page.locator("#btn-filters").click()
    page.locator('.filter[data-filter="tomorrow"]').click()
    assert shown_text(page, "#view-title") == "Önceden Alınanlar · Yarın"


def test_busy_day_sentence_counts_what_the_tap_opens(app):
    page, world = app
    world.deliveries[0]["status"] = "reserved"  # onaylı olmasa da o günün çantasıdır
    refresh(page)
    line = page.locator("#prep-radar-toggle")
    expect(line).to_have_text("Yarın yoğun: 17 sipariş")
    line.click()
    expect(page.locator("#hz-soz")).to_have_text("Yarın 17 çanta hazırlanacak")


def test_busy_day_sentence_gives_the_date_of_a_later_day(app):
    page, world = app
    for order in world.deliveries[:6]:
        order["date"] = day(world, 5)
    world.deliveries = world.deliveries[:8]
    refresh(page)
    expect(page.locator("#prep-radar-toggle")).to_have_text(re.compile(rf"^{int(day(world, 5)[8:])} [A-ZÇĞİÖŞÜ][a-zçğıöşü]+ yoğun: 6 sipariş$"))


@pytest.mark.parametrize("reserved, sentence", [(3, "3 sipariş onay bekliyor"), (0, "Yoğun gün yok")])
def test_quiet_month_says_what_is_waiting(app, reserved, sentence):
    page, world = app
    world.deliveries = world.deliveries[:4]
    for order in world.deliveries[:reserved]:
        order["status"] = "reserved"
    refresh(page)
    expect(page.locator("#prep-radar")).to_be_visible()
    expect(page.locator("#prep-radar-toggle")).to_have_text(sentence)
    expect(page.locator("#prep-radar-toggle svg")).to_be_visible(visible=reserved > 0)  # ok, yalnızca açılacak bir şey varsa


def test_sentence_above_the_other_lists_says_it_is_about_deliveries(app):
    page, world = app
    line, arrow = page.locator("#prep-radar-toggle"), page.locator("#prep-radar-toggle svg")
    expect(arrow).to_be_visible()  # dokununca cümledeki gün açılır
    page.locator("#tab-returns").click()
    expect(line).to_have_text("Yarın yoğun: 17 verilecek sipariş")
    world.deliveries = world.deliveries[:4]
    world.deliveries[0]["status"] = "reserved"
    refresh(page)
    expect(line).to_have_text("1 verilecek sipariş onay bekliyor")
    expect(arrow).to_be_visible()  # dokununca cümledeki sipariş açılır
    line.click()
    expect(line).to_have_text("1 sipariş onay bekliyor")
    expect(page.locator("#list .card")).to_have_count(1)
    expect(card(page, 1)).to_contain_text("Onay bekliyor (Rezerve)")
    assert "Rezerve" not in shown_text(page, "#list .card .kunye")  # Quietvox'taki adını yalnızca ekran okuyucu okur


def test_waiting_sentence_opens_exactly_the_orders_it_counts(app):
    page, world = app
    world.deliveries = [make_order(n, "delivery", day(world, d), "reserved") for n, d in ((1, -1), (2, 0), (3, 1), (4, 30), (5, 31))]
    world.deliveries.append(make_order(6, "delivery", day(world, 1)))
    refresh(page)
    line = page.locator("#prep-radar-toggle")
    expect(line).to_have_text("3 sipariş onay bekliyor")  # bugün … +30 gün
    line.click()
    expect(page.locator("#list .card")).to_have_count(3)
    expect(line.locator("svg")).to_be_hidden()  # liste zaten açık: dokununca açılacak bir şey yok
    expect(page.locator("#view-title")).to_have_text("Verilecekler")  # süzgecin adı kaldırılabilir etikette yazıyor
    expect(page.locator("#active-filters")).to_have_text("Onay bekleyen")
    page.locator("#tab-returns").click()  # süzgeç öteki listeye taşınmaz
    expect(card(page, 50)).to_be_visible()
    line.click()
    page.get_by_role("button", name="Onay bekleyen filtresini kaldır").click()
    expect(page.locator("#list .card")).to_have_count(5)


def test_search_does_not_claim_the_filter_it_ignores(app):
    page, world = app  # arama bütün günlere bakar: süzgecin adı ve sayısı sonuçların üstünde kalmaz
    world.deliveries.append(make_order(40, "delivery", day(world, 3), "reserved"))
    refresh(page)
    chip, count = page.locator("#active-filters button"), page.locator("#filter-n")
    page.locator("#btn-filters").click()
    page.locator("#date-next").click()  # yarın
    page.locator("#date-next").click()  # öbür gün
    expect(chip).to_have_count(1)
    page.locator("#search").fill("deneme")
    expect(page.locator("#list .card")).to_have_count(18)
    expect(chip).to_have_count(0)
    expect(count).to_be_hidden()
    page.locator("#search-clear").click()  # arama bitince seçili gün yerindedir
    expect(chip).to_have_count(1)
    expect(count).to_have_text("1")


def test_hotel_group_does_not_count_devices_of_an_order_without_a_list(app):
    page, world = app
    world.deliveries = [make_order(n, "delivery", day(world, 1)) for n in (1, 2)]
    for order in world.deliveries:
        order["location_name"] = "Tek Otel"
        order["waybill"]["delivery_location"] = "Tek Otel"
    refresh(page)
    click_id(page, "btn-group-hotel")
    head = page.locator(".hotel-pack-head small")
    expect(head).to_have_text(re.compile(r"^2 sipariş, toplam [1-9]\d* cihaz$"))
    world.deliveries[1]["dr_form"]["equipment"] = []  # onay bekleyen siparişin listesi henüz yoktur
    refresh(page)
    expect(head).to_have_text("2 sipariş")


# ---------------------------------------------------------------- günü geçen işler

def test_late_lists_say_why_and_what_to_do(app):
    page, world = app
    world.deliveries.append(make_order(40, "delivery", day(world, -12)))
    world.returns.append(make_order(60, "return", day(world, -3), "delivered"))
    refresh(page)
    note, line = page.locator("#late-note"), page.locator("#prep-radar-toggle")
    for tab, text in (("deliveries", "Quietvox'ta Teslim Edildi yazmıyor. Teslim ettiyseniz Hazırlandı'ya dokunun."),
                      ("returns", "Quietvox'ta iadesi işlenmemiş. Aldıysanız Teslim Alındı'ya dokunun.")):
        page.locator(f"#tab-{tab}").click()
        expect(note).to_be_hidden()
        expect(line).to_be_visible()
        numbers(page, tab).nth(0).click()
        expect(note).to_have_text(text)
        expect(line).to_be_hidden()
        expect(page.locator("#prep-radar")).to_be_visible()  # sağlık denetimi bu bölümü arar


def test_late_delivery_is_asked_as_delivered_not_as_ready(app):
    page, world = app
    world.deliveries += [make_order(40, "delivery", day(world, -12)), make_order(41, "delivery", world.today)]
    refresh(page)
    for cell, n, question in ((0, 40, "Deneme Oteli 40 teslim edildi mi?"), (1, 41, "Deneme Oteli 41 hazır mı?"), (2, 1, "Deneme Oteli 01 hazır mı?")):
        numbers(page, "deliveries").nth(cell).click()
        action_button(page, n).click()
        expect(page.locator("#dlg h2")).to_have_text(question)
        page.keyboard.press("Escape")


def test_past_returns_never_marked_delivered_can_be_found(app):
    """Teslimi Quietvox'ta işlenmemiş geçmiş iade dört sayının hiçbirinde yoktur; liste bunu söyler ve açar."""
    page, world = app
    world.returns += [make_order(60, "return", day(world, -3), "delivered"), make_order(61, "return", day(world, -1)),
                      make_order(62, "return", day(world, -1), "reserved"), make_order(63, "return", day(world, -1), "cancelled"),
                      make_order(64, "return", day(world, -1), "returned"), make_order(65, "return", day(world, 2))]
    refresh(page)
    page.locator("#tab-returns").click()
    link = page.get_by_role("button", name="Teslimi işlenmemiş 2 eski iade")
    for cell, shown in ((0, 1), (1, 0), (2, 0), (3, 1)):  # Geciken, Bugün, Yarın, Tümü
        numbers(page, "returns").nth(cell).click()
        expect(link).to_have_count(shown)
    # Tümü'nde tek cümledir: verileceklerin cümlesinin yerinde durur, listeyi aşağı itmez
    expect(page.locator("#prep-radar")).to_contain_text("Teslimi işlenmemiş 2 eski iade")
    expect(page.locator("#list > :first-child")).to_have_class(re.compile(r"\bgun\b"))
    assert numbers(page, "returns").nth(0).locator("b").inner_text() == "1"  # Geciken'in kuralı değişmedi
    link.click()
    expect(page.locator("#list .card")).to_have_count(2)
    for n in (61, 62):
        expect(action_button(page, n)).to_contain_text("Teslim Alındı")
    expect(page.locator("#late-note")).to_have_text("Quietvox'ta Teslim Edildi yazmıyor. Aldıysanız Teslim Alındı'ya dokunun.")
    send(page, 61)
    expect(action_button(page, 61)).to_contain_text("Gönderildi")
    assert [d["action"] for d in world.dispatches] == ["returned"]
    page.get_by_role("button", name="Teslimi işlenmemiş filtresini kaldır").click()
    expect(numbers(page, "returns").nth(3)).to_have_attribute("aria-pressed", "true")


def test_menu_shows_late_deliveries_next_to_late_returns(app):
    page, world = app
    row = page.locator("#nav-late-deliveries")
    page.locator("#btn-menu").click()
    expect(row).to_be_hidden()  # geciken yoksa satır da yok
    page.keyboard.press("Escape")
    world.deliveries += [make_order(40, "delivery", day(world, -2)), make_order(41, "delivery", day(world, -1))]
    world.returns.append(make_order(60, "return", day(world, -3), "delivered"))
    refresh(page)
    page.locator("#btn-menu").click()
    expect(row).to_have_text(re.compile(r"Geciken teslimatlar\s*2"))
    expect(page.locator("#nav-overdue")).to_have_text(re.compile(r"Geciken iadeler\s*1"))
    row.click()
    expect(page.locator("#list .card")).to_have_count(2)
    expect(numbers(page, "deliveries").nth(0)).to_have_attribute("aria-pressed", "true")
    page.locator("#btn-menu").click()
    expect(row).to_have_attribute("aria-current", "true")


def test_delivered_set_in_the_archive_is_still_waited_for(app):
    page, world = app
    world.deliveries[0]["status"], world.deliveries[1]["status"] = "delivered", "returned"
    refresh(page)
    click_id(page, "nav-archive")
    expect(card(page, 1)).to_contain_text("İadesi bekleniyor")
    expect(card(page, 2)).not_to_contain_text("İadesi bekleniyor")


# ---------------------------------------------------------------- filtre, seçim, arama

def test_filter_panel_does_not_repeat_the_numbers_above(app):
    page, _ = app
    days = page.locator("#filter-panel .filter[data-filter]")
    page.locator("#btn-filters").click()
    expect(page.locator("#btn-group-hotel")).to_be_visible()
    for button in days.all():
        expect(button).to_be_hidden()
    click_id(page, "nav-archive")  # sayıların olmadığı tek liste
    if page.locator("#filter-panel").is_hidden():
        page.locator("#btn-filters").click()
    expect(days).to_have_count(3)
    for button in days.all():
        expect(button).to_be_visible()


def test_selected_row_says_so(app):
    page, _ = app
    page.locator("#btn-filters").click()
    page.locator("#btn-select").click()
    box = card(page, 1).locator(".sel-box")
    assert box.inner_text().strip() == "Seç"
    box.click()
    expect(box).to_have_attribute("aria-pressed", "true")
    assert box.inner_text().strip() == "Seçildi"
    assert card(page, 2).locator(".sel-box").inner_text().strip() == "Seç"


def test_select_all_turns_into_clear_and_the_bag_has_its_own_word(app):
    page, _ = app
    card(page, 1).locator("summary").first.click()
    page.locator("#btn-filters").click()
    page.locator("#btn-select").click()
    expect(page.get_by_role("button", name="Tümünü seç")).to_have_count(1)  # yalnızca sipariş seçimi
    expect(card(page, 1).get_by_role("button", name="Hepsini işaretle")).to_be_visible()  # çanta, Hazırlık'taki adıyla
    everything, count = page.locator("#bulk-all"), page.locator("#bulk-n")
    everything.click()
    expect(count).to_have_text("17 sipariş seçildi")
    expect(everything).to_have_text("Seçimi kaldır")
    card(page, 2).locator(".sel-box").click()  # biri çıkınca yeniden hepsini seçer
    expect(everything).to_have_text("Tümünü seç")
    everything.click()
    everything.click()
    expect(count).to_have_text("Listeden sipariş seçin")
    expect(page.locator('.sel-box[aria-pressed="true"]')).to_have_count(0)


def test_number_of_the_open_list_changes_only_the_day(app):
    page, world = app
    numbers(page, "deliveries").nth(3).click()
    page.locator("#btn-filters").click()
    page.locator("#select-hotel").select_option("Deneme Oteli 03")
    page.locator("#btn-select").click()
    card(page, 3).locator(".sel-box").click()
    for cell, count in ((2, 1), (1, 0), (3, 1)):  # Yarın, Bugün, Tümü
        numbers(page, "deliveries").nth(cell).click()
        expect(page.locator("#list .card")).to_have_count(count)
        expect(page.locator("#select-hotel")).to_have_value("Deneme Oteli 03")
        expect(page.locator("#bulkbar")).to_be_visible()
    expect(card(page, 3).locator(".sel-box")).to_have_attribute("aria-pressed", "true")
    page.locator("#bulk-close").click()
    page.set_viewport_size({"width": 1280, "height": 800})
    numbers(page, "returns").nth(3).click()  # öteki listenin sayısı süzgeçsiz listeyi açar
    expect(page.locator("#select-hotel")).to_have_value("")
    expect(page.locator("#list .card")).to_have_count(1)


# ---------------------------------------------------------------- menü

def test_tab_key_stays_in_the_open_menu(app):
    page, _ = app
    page.locator("#btn-menu").click()
    expect(page.locator("#nav-deliveries")).to_be_focused()
    for _ in range(14):
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement === document.body || Boolean(document.activeElement.closest('#drawer'))")
    page.keyboard.press("Escape")
    expect(page.locator("#btn-menu")).to_be_focused()
    action_button(page, 1).click()  # menü kapanınca liste yeniden kullanılır
    expect(page.locator("#dlg")).to_contain_text("Deneme Oteli 01")


def test_empty_result_names_what_will_be_cleared(app):
    page, _ = app
    page.locator("#search").fill("zzzz")
    clear = page.locator("#list .empty button")
    expect(clear).to_have_text("Aramayı temizle")
    clear.click()
    expect(page.locator("#list .card")).to_have_count(17)


# ---------------------------------------------------------------- onay penceresi

def test_dialog_says_in_one_sentence_what_will_happen(app):
    page, world = app
    action_button(page, 1).click()
    note = page.locator("#dlg .dlg-note").first
    expect(note).to_contain_text("Quietvox'ta Teslim Edildi olarak işaretlenir.")
    # Otomasyonun formda ayrıca seçtiği iki kutu; iade de işlendi sanılmasın
    expect(note).to_contain_text("Teslim ve iade şekli “elden” seçilir. İadeyi alınca ayrıca bildirirsiniz.")
    expect(note).not_to_contain_text("İnternet gelince")
    page.keyboard.press("Escape")
    page.locator("#tab-returns").click()
    action_button(page, 50).click()
    expect(note).to_contain_text("Quietvox'ta İade Alındı olarak işaretlenir.")
    expect(note).not_to_contain_text("elden")
    page.keyboard.press("Escape")
    page.context.set_offline(True)
    action_button(page, 50).click()
    expect(note).to_contain_text("İnternet gelince Quietvox'ta İade Alındı olarak işaretlenir.")
    assert world.dispatches == []


def test_sender_of_a_wrong_order_is_told_what_to_do(app):
    page, world = app
    action_button(page, 1).click()
    expect(page.locator("#dlg .dlg-note").first).to_contain_text("Buradan geri alınamaz.")
    page.locator("#dlg button", has_text="Onayla ve gönder").click()
    expect(action_button(page, 1)).to_contain_text("Gönderildi")
    action_button(page, 1).click()
    toast = page.locator("#toast")
    expect(toast).to_have_text("Gönderildi, sonucu bekleniyor. Yanlış siparişse sonuç gelince Quietvox sitesinden düzeltin.")
    later(page, 4)
    expect(toast).to_be_visible()  # iki cümle okunacak kadar durur

    page.context.set_offline(True)
    action_button(page, 2).click()
    expect(page.locator("#dlg .dlg-note").first).not_to_contain_text("geri alınamaz")  # sıradayken vazgeçilebilir
    page.locator("#dlg button", has_text="Sıraya al").click()
    action_button(page, 2).click()
    toast.get_by_role("button", name="Vazgeç").click()
    expect(toast).to_contain_text("Vazgeçildi, gönderilmeyecek")
    expect(action_button(page, 2)).to_contain_text("Quietvox'a gönder")
    page.context.set_offline(False)
    later(page, 2)
    assert [d["order_id"] for d in world.dispatches] == ["2000999001"]


def test_dialog_explains_the_mark_that_stays_on_the_phone(app):
    page, world = app
    action_button(page, 1).click()
    mark = page.locator("#dlg button", has_text="Yalnızca burada işaretle")
    expect(mark).to_contain_text("Quietvox'a gitmez, bu telefonda listeden kalkar.")
    mark.click()
    expect(card(page, 1)).to_have_count(0)
    click_id(page, "nav-archive")
    action_button(page, 1).click()
    undo = page.locator("#dlg button", has_text="Telefondaki işareti kaldır")
    expect(undo).to_contain_text("Sipariş yeniden listeye döner.")
    undo.click()
    page.locator("#tab-deliveries").click()
    expect(card(page, 1)).to_be_visible()
    assert world.dispatches == []


def test_phone_only_mark_has_one_name_and_one_way_back(app):
    """Ayrıntıdaki ve onay penceresindeki aynı iştir; "Teslim Edildi" yalnızca Quietvox'taki durumun adıdır."""
    page, world = app
    toast = page.locator("#toast")
    card(page, 1).locator("summary").first.click()
    detail = card(page, 1).locator(".more-body")
    expect(detail).to_contain_text("Quietvox'a gitmez, bu telefonda listeden kalkar.")
    expect(detail).not_to_contain_text("Teslim Edildi")
    detail.get_by_role("button", name="Yalnızca burada işaretle").click()
    for again in (True, False):
        expect(card(page, 1)).to_have_count(0)
        expect(toast).to_contain_text("Önceden Alınanlar'a taşındı, Quietvox'a gönderilmedi")
        toast.get_by_role("button", name="Geri al").click()
        expect(card(page, 1)).to_be_visible()
        if again:
            action_button(page, 1).click()
            page.locator("#dlg button", has_text="Yalnızca burada işaretle").click()
    assert world.dispatches == []


@pytest.mark.parametrize("online", (True, False))
def test_order_on_its_way_is_not_called_unsent(app, online):
    page, _ = app
    unsent = page.locator("#banners .banner", has_text="yalnızca bu telefonda işaretli")
    action_button(page, 3).click()
    page.locator("#dlg button", has_text="Yalnızca burada işaretle").click()
    expect(unsent).to_be_visible()
    page.context.set_offline(not online)
    go = send if online else queue_offline
    go(page, 1)
    card(page, 1).locator("summary").first.click()
    card(page, 2).locator("summary").first.click()
    mark = {"name": "Yalnızca burada işaretle"}
    expect(card(page, 2).get_by_role("button", **mark)).to_have_count(1)
    expect(card(page, 1).locator(".more-body")).to_contain_text("Kanıt fotoğrafı")
    expect(card(page, 1).get_by_role("button", **mark)).to_have_count(0)
    # Eski sürümde ikisi birden kaydedilebiliyordu: gönderilmiş sipariş bantta "gönderilmedi" diye sayılmaz
    page.evaluate("""key => { const marks = JSON.parse(localStorage.getItem('qv.marks.v1'));
      marks[key] = { done: true, items: {}, note: '', ts: Date.now() }; localStorage.setItem('qv.marks.v1', JSON.stringify(marks)); }""", "delivery:2000999001")
    page.context.set_offline(False)
    page.reload()
    expect(card(page, 2)).to_be_visible()
    expect(card(page, 1)).to_have_count(0)
    expect(unsent).to_contain_text("1 sipariş")  # yalnızca 3


def test_archive_does_not_repeat_the_phone_only_banner(app):
    page, _ = app
    action_button(page, 1).click()
    page.locator("#dlg button", has_text="Yalnızca burada işaretle").click()
    banner = page.locator("#banners .banner", has_text="1 sipariş yalnızca bu telefonda işaretli")
    banner.click()
    expect(card(page, 1)).to_contain_text("Yalnızca bu telefonda işaretli")  # satırın kendisi söylüyor
    expect(banner).to_have_count(0)
    page.locator("#tab-deliveries").click()
    expect(banner).to_be_visible()


def test_dialog_question_is_readable_without_a_hotel_name(app):
    page, world = app
    world.deliveries[0].update(location_name=None, title="N/A")
    refresh(page)
    action_button(page, 1).click()
    expect(page.locator("#dlg h2")).to_have_text("Bu sipariş hazır mı?")


def test_return_dialog_shows_the_written_number_first(app):
    page, world = app
    world.returns[0]["dr_form"]["equipment"] = [{"item": "Battery AA", "quantity": "6", "weight": "", "return_quantity": "1"}]
    refresh(page)
    page.locator("#tab-returns").click()
    action_button(page, 50).click()
    expect(page.locator("#dlg")).to_contain_text("1 (6 verildi)")


# ---------------------------------------------------------------- satır ve ayrıntı

@pytest.mark.parametrize("width, size", [(1240, "fs-l"), (1440, "fs-xl")])
def test_wide_screen_does_not_break_a_word_of_the_agency(app, width, size):
    page, world = app
    world.deliveries[0]["waybill"]["client"] = "ViadellArte Kunst- und Kulturführungen"
    refresh(page)
    page.set_viewport_size({"width": width, "height": 800})
    lines = page.evaluate("""size => { document.documentElement.classList.add(size);
      const ad = document.querySelector('#list .acente').firstChild, alan = document.createRange();
      alan.setStart(ad, ad.nodeValue.indexOf('Kulturf')); alan.setEnd(ad, ad.nodeValue.length);
      return new Set([...alan.getClientRects()].map(k => Math.round(k.top))).size; }""", size)
    assert lines == 1


def test_waiting_order_is_as_tall_as_the_others_on_a_wide_screen(app):
    page, world = app
    world.deliveries[0]["status"] = "reserved"
    refresh(page)
    page.set_viewport_size({"width": 1240, "height": 800})
    waiting, sure = (card(page, n).locator(".kunye").bounding_box()["height"] for n in (1, 2))
    assert waiting == sure  # "Onay bekliyor" sütununa sığar


def test_three_whole_orders_fit_the_first_screen(app):
    page, _ = app
    floor = page.locator("nav.alt").bounding_box()["y"]
    box = page.locator("#list .card").nth(2).bounding_box()
    assert box["y"] + box["height"] <= floor


def test_long_names_do_not_push_the_third_order_off_the_screen(app):
    page, world = app
    world.returns = [make_order(60 + n, "return", day(world, d), "delivered") for n, d in enumerate((-12, -3, -3))]
    for order in world.returns[1:]:
        order["location_name"] = "Four Seasons Hotel Istanbul At Sultanahmet"
        order["waybill"].update(tour_manager_name="Mr Samet Keskinkılıç", client="TURA TURIZM LTD")
    refresh(page)
    click_id(page, "nav-overdue")
    expect(page.locator("#list .card")).to_have_count(3)
    floor = page.locator("nav.alt").bounding_box()["y"]
    second = page.locator("#list .card").nth(1).bounding_box()
    button = page.locator("#list .check").nth(2).bounding_box()
    assert second["y"] + second["height"] <= floor
    assert button["y"] + button["height"] <= floor


def test_opened_order_reaches_the_guide_without_scrolling(app):
    page, world = app
    world.deliveries[0]["dr_form"]["equipment"] = [
        {"item": f"Kalem {n}", "quantity": str(n), "weight": "", "return_quantity": str(n)} for n in range(1, 11)]
    refresh(page)
    row = card(page, 1)
    row.locator("summary").first.click()
    floor = page.locator("nav.alt").bounding_box()["y"]
    for name in ("Rehberi ara", "WhatsApp", "Oteli ara"):
        box = row.get_by_role("link", name=name).bounding_box()
        assert box["y"] + box["height"] <= floor, name
    tops = [item.bounding_box()["y"] for item in row.locator(".kalem").all()]
    assert len(tops) == 10 and len({round(y) for y in tops}) == 5  # telefonda iki sütun
    detail = row.locator(".more-body").inner_text()
    assert "Örnek Cd. No:1" in detail
    assert "Deneme Oteli 01\nÖrnek" not in detail and "Deneme Rehber" not in detail  # satırda yazan yinelenmez


def whatsapp(page, n):
    """Satırın hazır iletisi; sohbet boş açılıyorsa ''."""
    if not card(page, n).locator(".more-body").is_visible():
        card(page, n).locator("summary").first.click()
    href = card(page, n).get_by_role("link", name="WhatsApp").get_attribute("href")
    return parse_qs(urlsplit(href).query).get("text", [""])[0]


def with_phone(order):
    order["waybill"]["tour_manager_phone"] = "+905000000000"
    return order


def test_message_to_the_guide_never_promises_a_past_day(app):
    page, world = app
    world.deliveries = [with_phone(make_order(n, "delivery", day(world, d))) for n, d in ((1, -12), (2, 0))]
    world.returns = [with_phone(make_order(n, "return", day(world, d), "delivered")) for n, d in ((61, -12), (62, 0))]
    refresh(page)
    for tab, late, now in (("deliveries", 1, 2), ("returns", 61, 62)):
        page.locator(f"#tab-{tab}").click()
        numbers(page, tab).nth(0).click()
        assert whatsapp(page, late) == ""
        numbers(page, tab).nth(1).click()
        assert ".".join(reversed(world.today.split("-"))) in whatsapp(page, now)


def test_every_day_of_a_split_delivery_offers_the_same_pickup_message(app):
    page, world = app
    first, second = (with_phone(make_order(1, "delivery", day(world, d), "delivered")) for d in (-1, 0))
    second["id"] += "_" + second["date"]  # portal aynı numaranın sonraki günlerine tarih ekler
    world.deliveries = [first, second]
    world.returns = [with_phone(make_order(1, "return", day(world, 5), "delivered"))]
    refresh(page)
    click_id(page, "nav-archive")
    pickup = ".".join(reversed(day(world, 5).split("-")))
    links = []
    for order in (first, second):
        row = page.locator(f'#list .card[data-qv-id="{order["id"]}"]')
        row.locator("summary").first.click()
        links.append(row.get_by_role("link", name="WhatsApp").get_attribute("href"))
    assert pickup in unquote(links[0]) and links[0] == links[1]


def test_note_of_a_return_asks_who_gave_it_back(app):
    page, _ = app
    for tab, n, title, ask in (("deliveries", 1, "Teslim notu", "Kime bırakıldı?"), ("returns", 50, "İade notu", "Kimden alındı?")):
        page.locator(f"#tab-{tab}").click()
        card(page, n).locator("summary").first.click()
        expect(card(page, n).locator(".more-body")).to_contain_text(ask)
        card(page, n).get_by_role("button", name=title).click()
        expect(page.get_by_role("textbox", name=ask)).to_be_visible()
        page.keyboard.press("Escape")


def test_opened_order_leaves_out_what_the_row_already_says(app):
    page, world = app
    first, second = world.deliveries[:2]
    first["title"] = f'{first["waybill"]["client"]} · {first["location_name"]}'
    first["dr_form"]["equipment"] = [{"item": "Yaka ipi", "quantity": "", "weight": "", "return_quantity": ""}]
    second["title"] = "VIP karşılama"
    refresh(page)
    for n in (1, 2):
        card(page, n).locator("summary").first.click()
    assert "Kayıt" not in card(page, 1).locator(".more-body").inner_text()
    expect(card(page, 2).locator(".more-body")).to_contain_text("VIP karşılama")
    assert card(page, 1).locator(".kalem").inner_text().strip() == "Yaka ipi"  # adet yazmıyorsa çizgi de yok


def test_opened_order_has_one_main_button_on_a_wide_screen(app):
    page, _ = app
    card(page, 1).locator("summary").first.click()
    end = card(page, 1).locator(".ana-genis .check")
    expect(end).to_be_visible()  # telefonda uzun ayrıntının sonunda da el altında
    page.set_viewport_size({"width": 1280, "height": 800})
    expect(end).to_be_hidden()
    expect(card(page, 1).locator(".primary .check")).to_be_visible()


def test_row_adds_a_sentence_only_when_the_button_is_not_enough(app):
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi, sonucu bekleniyor")
    row = f'#list .card[data-qv-id="{world.deliveries[0]["id"]}"]'
    assert "sonucu bekleniyor" not in shown_text(page, row)  # düğmede "Gönderildi" zaten yazıyor
    world.finish("failure")
    later(page, 40)
    expect(card(page, 1).locator(".check")).to_contain_text("Tekrar gönder")
    assert "İşlenemedi" in shown_text(page, row)
    page.context.set_offline(True)
    queue_offline(page, 2)
    assert "Sırada: internet gelince gönderilecek" in shown_text(page, row.replace("01", "02"))


# ---------------------------------------------------------------- geniş ekran

def left(node):
    return round(node.bounding_box()["x"])


def test_every_kind_of_row_stays_in_its_columns(app):
    page, world = app
    page.set_viewport_size({"width": 1280, "height": 800})
    world.deliveries[1]["status"] = "cancelled"
    world.deliveries[2]["status"] = "delivered"
    refresh(page)
    action_button(page, 1).click()
    page.locator("#dlg button", has_text="Yalnızca burada işaretle").click()
    columns = lambda n: [left(card(page, n).locator(part).first) for part in (".rehber", ".qv", ".qbtn")]
    click_id(page, "nav-archive")
    expect(card(page, 1)).to_contain_text("Yalnızca bu telefonda işaretli")
    usual = columns(3)
    assert columns(1) == usual
    button, note = card(page, 1).locator(".check"), card(page, 1).locator(".yerel")
    assert button.bounding_box()["y"] < note.bounding_box()["y"]  # söz satırın altında, düğmeler yerinde
    page.locator("#search").fill("Deneme Oteli")
    page.locator("#tab-deliveries").click()
    page.locator("#search").fill("Deneme Oteli")
    expect(card(page, 2)).to_contain_text("İptal")
    assert columns(2) == columns(4) == usual


def test_long_words_of_a_wide_row_keep_their_room(app):
    page, world = app
    page.set_viewport_size({"width": 1280, "height": 800})
    refresh(page)
    day_count = page.evaluate("""() => { const r = document.createRange(); r.selectNodeContents(document.querySelector('.gun-no .yuk')); return r.getBoundingClientRect().right; }""")
    assert page.locator(".gun-satir").first.bounding_box()["x"] - day_count >= 6  # "17 sipariş" karta değmez
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    world.finish("failure")
    later(page, 40)
    again = card(page, 1).locator(".check")
    expect(again).to_contain_text("Tekrar gönder")
    lines = again.evaluate("""b => { const r = document.createRange(); r.selectNode([...b.querySelectorAll('span')].map(s => [...s.childNodes]).flat()
      .find(n => n.nodeType === 3 && n.nodeValue.includes('Tekrar gönder'))); return r.getClientRects().length; }""")
    assert lines == 1


def test_system_screen_is_not_repeated_beside_it(app):
    page, _ = app
    page.set_viewport_size({"width": 1280, "height": 800})
    side, back = page.locator("#yolda-sistem"), page.locator("#ekran-geri")
    side.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#sis-ozet")).to_be_visible()
    expect(side).to_be_hidden()
    expect(back).to_be_focused()  # basılan düğme gizlendi, odak ekranda kaldı
    page.keyboard.press("Enter")
    expect(side).to_be_visible()


def test_focus_returns_to_the_button_of_the_closed_screen(app):
    page, _ = app
    for open_with, inside, home in (("tab-calendar", "#cal-next", "#tab-calendar"), ("tab-prep", "#hz-bugun", "#tab-prep"), ("btn-system", "#ekran-geri", "#btn-menu")):
        for leave in ("Escape", "geri"):
            click_id(page, open_with)
            page.locator(inside).focus()
            if leave == "geri":
                page.locator("#ekran-geri").click()
            else:
                page.keyboard.press("Escape")
            expect(page.locator("#list .card").first).to_be_visible()
            expect(page.locator(home)).to_be_focused()


# ---------------------------------------------------------------- veri yokken

def test_failed_load_is_said_once_with_what_to_do(app):
    page, world = app
    # Telefondaki kopya tarayıcı boştayken yazılır: yazılmadan silinirse sonradan geri gelir
    for _ in range(250):
        if page.evaluate("localStorage.getItem('qv.cache.v1') !== null"):
            break
        page.wait_for_timeout(20)
    page.evaluate("localStorage.removeItem('qv.cache.v1')")
    page.context.route("**/data.json*", lambda route: route.abort())
    page.reload()
    box = page.locator("#list .empty")
    expect(box).to_contain_text("Siparişler yüklenemedi")
    expect(box).to_contain_text("İnternet bağlantınızı kontrol edip yeniden deneyin")
    expect(page.locator("#banners .banner")).to_have_count(0)
    page.context.route("**/data.json*", world.on_data)
    box.get_by_role("button", name="Yeniden dene").click()
    expect(card(page, 1)).to_be_visible()


def test_unconnected_phone_is_told_what_to_do(new_phone):
    page, world = new_phone
    action_button(page, 1).click()
    dlg = page.locator("#dlg")
    expect(dlg.locator(".onay-uyari")).to_contain_text("bu telefonu bir kez bağlamanız gerekiyor")
    expect(dlg.get_by_role("button", name="Telefonu bağla")).to_be_visible()
    expect(dlg.locator("button", has_text="Yalnızca burada işaretle")).to_be_visible()
    assert world.dispatches == []
