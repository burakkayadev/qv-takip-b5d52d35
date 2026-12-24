"""Sesli özet, sesli komut ve hatırlatıcı.

test_app_flow.py'nin sahte dünyasını kullanır. Mikrofon, hoparlör ve yeni pencere sahtedir; hiçbir istek
gerçek Quietvox'a, GitHub'a ya da Google'a gitmez.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from test_app_flow import ROOT, World, app, browser, make_order, site  # noqa: F401 (app, browser, site: fixture)

PERSEMBE = "2026-12-24"
CONRAD, GALATA, SURA = "Conrad Istanbul Bosphorus", "Galataport Istanbul", "Sura Hagia Sophia Hotel İstanbul"
SEASONS = ("Four Seasons Bosphorus", "Four Seasons Hotel Istanbul At Sultanahmet")

SAHTE_SES = """() => {
  const ses = window.ses = { sozler: [], hata: '', acilan: [], birakilan: 0 };
  window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
  Object.defineProperty(window, 'speechSynthesis', { configurable: true, value: {
    speaking: false, pending: false, simdiki: null, getVoices: () => [],
    speak(u) {
      if (ses.hata) { const h = ses.hata; ses.hata = ''; setTimeout(() => u.onerror && u.onerror({ error: h })); return; }
      ses.sozler.push(u.text); this.simdiki = u; this.speaking = true;
    },
    cancel() { const u = this.simdiki; this.simdiki = null; this.speaking = false; if (u && u.onerror) setTimeout(() => u.onerror({ error: 'interrupted' })); },
    bitir() { const u = this.simdiki; this.simdiki = null; this.speaking = false; if (u && u.onend) u.onend(); } } });
  window.SpeechRecognition = class {
    start() { ses.mikrofon = this; this.onstart(); }
    abort() { ses.birakilan += 1; }
  };
  window.open = (url) => { ses.acilan.push(url); return null; };
}"""


def order(n, kind, day, hotel=CONRAD, status="confirmed"):
    o = make_order(n, kind, day, status)
    o.update(location_name=hotel, title=f"Deneme Tur · {hotel}")
    o["waybill"].update(delivery_location=hotel, return_location=hotel)
    return o


def day(n, start=PERSEMBE):
    return (datetime.fromisoformat(start) + timedelta(days=n)).date().isoformat()


def start_at(page, world, clock, deliveries=(), returns=()):
    """Telefonun saatini kurar (İstanbul), siparişleri verir ve uygulamayı sahte sesle açar."""
    now = datetime.fromisoformat(clock + "+03:00")
    world.deliveries, world.returns = list(deliveries), list(returns)
    stamp = (now - timedelta(minutes=5)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    world.data = lambda: {**World.data(world), "generated_at": stamp}
    page.clock.set_system_time(now)
    page.evaluate("localStorage.removeItem('qv.cache.v1'); Storage.prototype.setItem = () => {};")  # gerçek saatli kopya kalmasın
    page.reload()
    page.wait_for_selector("#list .card, #list .empty")
    page.evaluate(SAHTE_SES)


def listen(page):
    page.evaluate("document.getElementById('btn-voice-cmd').click()")


def say(page, sentence):
    """Mikrofona cümleyi söyler; uygulamanın bu cümle üzerine söylediği sözü döner."""
    listen(page)
    page.evaluate("""text => { const m = window.ses.mikrofon; window.ses.sozler = [];
        m.onresult({ results: [[{ transcript: text }]] }); m.onend(); }""", sentence)
    return " ".join(page.evaluate("window.ses.sozler"))


def shown(page):
    return page.evaluate("[...document.querySelectorAll('#list .card[data-qv-id]')].map(c => c.dataset.qvId)")


def ids(*numbers):
    return [f"20009990{n:02d}" for n in numbers]


def tab(page):
    return page.evaluate("document.querySelector('.tab[aria-current=\"page\"]')?.dataset.tab || 'archive'")


def field(page, kind):
    return page.locator(f'#dlg input[type="{kind}"]')


def calendar(page):
    return page.locator("#dlg").get_by_role("button", name="Google Takvim'e ekle")


def opened(page):
    """Açılan Google Takvim adresinin alanları."""
    urls = page.evaluate("window.ses.acilan")
    assert len(urls) == 1 and urls[0].startswith("https://calendar.google.com/"), urls
    return {k: v[0] for k, v in parse_qs(urlsplit(urls[0]).query).items()}


# ---------------------------------------------------------------- gün ve saat (cümle tablosu)

# (bugün, cümle, gün, saat). '' = cümlede yok. 2026-12-24 Perşembe'dir
CUMLELER = [(PERSEMBE, *satir) for satir in [
    ("bugün ne var", "2026-12-24", ""),
    ("yarın ne var", "2026-12-25", ""),
    ("yarının hazırlığı", "2026-12-25", ""),
    ("yarından sonra", "2026-12-26", ""),
    ("öbür gün ne var", "2026-12-26", ""),
    ("dün", "2026-12-23", ""),
    ("dünkü teslimatlar", "2026-12-23", ""),
    # Hafta günleri
    ("cuma", "2026-12-25", ""),
    ("cuma günü ne var", "2026-12-25", ""),
    ("perşembe", "2026-12-24", ""),
    ("cumartesi verilecekler", "2026-12-26", ""),
    ("pazar", "2026-12-27", ""),
    ("pazartesi verilecekler", "2026-12-28", ""),
    ("çarşamba", "2026-12-30", ""),
    ("önümüzdeki perşembe", "2026-12-31", ""),
    ("haftaya pazartesi", "2026-12-28", ""),
    ("haftaya salı", "2026-12-29", ""),
    ("gelecek hafta çarşamba", "2026-12-30", ""),
    ("haftaya cuma", "2027-01-01", ""),
    ("haftaya bugün", "2026-12-31", ""),
    ("geçen cuma", "2026-12-18", ""),
    ("geçen pazartesi alınanlar", "2026-12-21", ""),
    ("geçen perşembe", "2026-12-17", ""),
    ("önceki salı", "2026-12-22", ""),
    ("geçen hafta salı", "2026-12-15", ""),
    # Kaç gün sonra, önce
    ("3 gün sonra", "2026-12-27", ""),
    ("iki gün önce", "2026-12-22", ""),
    ("bir hafta sonra", "2026-12-31", ""),
    ("iki hafta sonra", "2027-01-07", ""),
    # Ayın günü, ay adı, yıl sonu
    ("ayın 28'i", "2026-12-28", ""),
    ("ayın 18'inde alınacaklar", "2026-12-18", ""),
    ("ayın yirmi beşinde", "2026-12-25", ""),
    ("ayın otuzunda", "2026-12-30", ""),
    ("ayın onunda", "2027-01-10", ""),
    ("ayın üçünde", "2027-01-03", ""),
    ("3'ünde", "2027-01-03", ""),
    ("geçen ayın 20'sinde", "2026-11-20", ""),
    ("yirmi üç aralık", "2026-12-23", ""),
    ("otuz bir aralık", "2026-12-31", ""),
    ("bir ocak", "2027-01-01", ""),
    ("altı ocak", "2027-01-06", ""),
    ("4 ocak pazartesi", "2027-01-04", ""),
    ("5 mart", "2027-03-05", ""),
    ("20 kasım alınacaklar", "2026-11-20", ""),
    ("31 kasım", "", ""),
    ("aralık 28", "2026-12-28", ""),
    ("ocak 2'de westin var mı", "2027-01-02", ""),
    ("ocak 2'de saat 9'a hatırlat", "2027-01-02", "09:00"),
    ("25 aralık 8'de hatırlat", "2026-12-25", "08:00"),
    ("28 aralık'taki teslimatlar", "2026-12-28", ""),
    ("ocak ayının 5'i", "2027-01-05", ""),
    ("ocağın 5'inde", "2027-01-05", ""),
    ("evvelsi gün", "2026-12-22", ""),
    ("önceki gün", "2026-12-22", ""),
    ("öbürsü gün", "2026-12-26", ""),
    # Otel ve kişi adı ay ya da gün sanılmaz
    ("cuma nişantaşı'nda ne var", "2026-12-25", ""),
    ("westin nişantaşı 28'inde ne var", "2026-12-28", ""),
    ("nişantaşı siparişleri", "", ""),
    ("ayın 28 nişantaşı", "2026-12-28", ""),
    ("salih bey'i ara", "", ""),
    # Gün olmayan sayı ve sözler
    ("3 siparişim var mı", "", ""),
    ("8 kişi kaldı", "", ""),
    ("onu göster", "", ""),
    ("hava bugünlerde nasıl", "", ""),
    ("onun siparişleri", "", ""),
    ("bir sipariş", "", ""),
    ("beşiktaş siparişleri", "", ""),
    ("conrad siparişleri", "", ""),
    ("bir hatırlatıcı kur", "", ""),
    # Saat
    ("saat 8'e conrad hatırlatıcı kur", "", "08:00"),
    ("8'e conrad'ı hatırlat", "", "08:00"),
    ("saat üçe alarm", "", "03:00"),
    ("saat bire alarm", "", "01:00"),
    ("saat on bire alarm", "", "11:00"),
    ("on ikiye alarm kur", "", "12:00"),
    ("saat on dörde", "", "14:00"),
    ("saat 8 buçuğa alarm kur", "", "08:30"),
    ("yedi buçukta", "", "07:30"),
    ("saat 14 30'a alarm", "", "14:30"),
    ("14.45'e alarm", "", "14:45"),
    ("dokuz otuza alarm", "", "09:30"),
    ("saat 00:30 alarm", "", "00:30"),
    ("sekize çeyrek var", "", "07:45"),
    ("sekizi on geçe hatırlat", "", "08:10"),
    ("saat 25'e alarm", "", ""),
    ("akşam altıya", "", "18:00"),
    ("akşam 8 buçukta", "", "20:30"),
    ("öğleden sonra 3'e hatırlat", "", "15:00"),
    ("öğlen 1'e alarm", "", "13:00"),
    ("gece 11'e", "", "23:00"),
    ("gece 1'de alarm", "", "01:00"),
    ("sabahın yedisinde", "", "07:00"),
    ("öğlen yarımda", "", "12:30"),
    ("bir buçukta alarm", "", "01:30"),
    # İkisi birden
    ("yarın akşam sekiz buçuk", "2026-12-25", "20:30"),
    ("yarın öğlen hatırlat", "2026-12-25", "12:00"),
    ("geçen cuma saat 9'da", "2026-12-18", "09:00"),
    ("bu akşam 7'de hatırlat", "2026-12-24", "19:00"),
    ("cuma saat 9'a galataport hatırlatıcısı kur", "2026-12-25", "09:00"),
    ("28 aralık saat 10'a alarm", "2026-12-28", "10:00"),
    ("saat 10'a 28 aralık için alarm", "2026-12-28", "10:00"),
    ("saat 8 25 aralık", "2026-12-25", "08:00"),
    ("haftaya salı sekiz buçuğa hatırlat", "2026-12-29", "08:30"),
    ("ayın 28'inde saat 9'a 3 çanta", "2026-12-28", "09:00"),
]] + [
    ("2026-12-31", "yarın sabah 9'a", "2027-01-01", "09:00"),
    ("2026-12-31", "cuma", "2027-01-01", ""),
    ("2026-12-31", "ayın 2'sinde", "2027-01-02", ""),
    ("2027-01-03", "28 aralık", "2026-12-28", ""),
    ("2027-01-03", "ayın 28'i", "2027-01-28", ""),
    ("2027-01-03", "dünkü iadeler", "2027-01-02", ""),
    ("2028-02-28", "yarın", "2028-02-29", ""),
    ("2027-02-27", "ayın otuzunda", "", ""),
]
# Söylenen günün ertesi 00:00'ı kasteden cümleler
GECE_YARISI = ["gece yarısı", "gece yarısına alarm", "gece 12'ye alarm", "gece on ikide"]
SURELER = [("yarım saat sonra", 30), ("çeyrek saat sonra hatırlat", 15), ("bir saat sonra", 60), ("bir buçuk saat sonra", 90),
           ("2 saat sonra conrad'ı hatırlat", 120), ("on dakika sonra", 10), ("1 saat 15 dakika sonra", 75),
           ("öğleden sonra 3'e", 0), ("yarından sonra", 0), ("üç gün sonra", 0),
           ("1,5 saat sonra", 90), ("yarım saate hatırlat", 30), ("10 dakika içinde", 10), ("doksan dakika sonra", 90)]


@pytest.fixture(scope="module")
def parse(browser):
    """Uygulamadaki ayrıştırma işlevleri, sayfadan bağımsız."""
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    code = html[html.index("  var VOICE_MONTHS"):html.index("  // Yön: \"teslim al\"")]
    code += re.search(r"  function addDays\(.*?\n  }\n", html, re.S)[0]
    page = browser.new_page()

    def run(expression, arg):
        return page.evaluate("arg => {" + code + "const plain = s => voiceDigits(voicePlain(s)); return " + expression + "; }", arg)
    yield run
    page.close()


def test_spoken_day_and_time_table(parse):
    assert len(CUMLELER) >= 60
    got = parse("arg.map(([today, s]) => { const t = voiceTime(plain(s)); return [voiceDate(t.rest, today), t.time]; })",
                [list(c[:2]) for c in CUMLELER])
    wrong = [(c, tuple(g)) for c, g in zip(CUMLELER, got) if tuple(g) != c[2:]]
    assert not wrong, "\n".join(map(str, wrong))


def test_midnight_and_delays_table(parse):
    got = parse("arg.map(s => { const t = voiceTime(plain(s)); return [t.time, t.next]; })", GECE_YARISI)
    assert got == [["00:00", True]] * len(GECE_YARISI)
    got = parse("arg.map(s => voiceDelay(plain(s)))", [s for s, _ in SURELER])
    assert got == [n for _, n in SURELER]


# ---------------------------------------------------------------- sayılar ekrandaki listeyle aynı

def test_spoken_numbers_match_the_open_list(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(1)), order(2, "delivery", day(1), GALATA), order(3, "delivery", day(1), status="delivered"),
                                                order(4, "delivery", day(1), status="cancelled"), order(5, "delivery", day(4))],
             [order(50, "return", day(0), status="delivered"), order(51, "return", day(-3), status="delivered")])
    said = say(page, "Yarın verilecekler")
    assert said.startswith("Yarın 3 teslimat var. 2 tanesi bekliyor.")
    assert "Verilecek oteller: Conrad Istanbul Bosphorus, Galataport Istanbul." in said
    assert sorted(shown(page)) == ids(1, 2)
    expect(page.locator("#toast")).to_contain_text("Yarın 3 teslimat var.")  # sesi kapalı telefonda da görünür
    assert say(page, "Pazartesi ne var").startswith("28 Aralık Pazartesi 1 teslimat var.")
    assert shown(page) == ids(5)
    assert say(page, "Geciken iadeler") == "1 iade gecikti."
    assert shown(page) == ids(51)
    assert say(page, "Geciken teslimatlar") == "Geciken teslimat yok."
    assert say(page, "Yarın alınacaklar") == "Yarın iade alımı yok."


def test_today_when_everything_is_done(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T17:00", [order(1, "delivery", day(0), status="delivered"), order(2, "delivery", day(0), status="delivered"), order(3, "delivery", day(1))],
             [order(50, "return", day(0), status="returned")])
    assert say(page, "Bugün ne var?") == "Bugün 2 teslimat ve 1 iade alımı var. Hepsi tamam."
    assert say(page, "Özeti oku") == "Bugün 2 teslimat ve 1 iade alımı var. Hepsi tamam."
    page.evaluate("document.getElementById('btn-speak').click()")
    assert "24 Aralık Perşembe. Bugün 2 teslimat ve 1 iade alımı var. Hepsi tamam." in page.evaluate("window.ses.sozler.at(-1)")


def test_mark_only_on_the_phone_is_not_said_to_be_done(app):
    """Quietvox'a gönderilmemiş iş için "Hepsi tamam" denmez."""
    page, world = app
    start_at(page, world, f"{PERSEMBE}T17:00", [order(1, "delivery", day(0), status="delivered"), order(2, "delivery", day(0))])
    page.evaluate("""() => localStorage.setItem('qv.marks.v1', JSON.stringify({ 'delivery:2000999002': { prepared: true, done: false, note: '', items: {}, ts: Date.now() } }))""")
    page.reload()
    page.wait_for_selector("#list .card, #list .empty")
    page.evaluate(SAHTE_SES)
    assert say(page, "Bugün ne var") == "Bugün 2 teslimat var. 1 tanesi yalnızca bu telefonda işaretli."


def test_day_outside_the_data_is_not_said_to_be_free(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(1)), order(2, "delivery", day(9))])
    assert say(page, "30 Aralık'ta ne var") == "30 Aralık Çarşamba teslimat ya da iade yok."
    for sentence in ("5 Mart'ta ne var", "5 Mart'ta Conrad'da ne var"):
        assert say(page, sentence) == "5 Mart Cuma için veri yok. Quietvox'tan kontrol edin."


def test_late_work_is_said_for_both_directions(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(-2)), order(2, "delivery", day(-3))], [order(50, "return", day(-3), status="delivered")])
    assert say(page, "Geciken var mı") == "1 iade ve 2 teslimat gecikti."
    assert shown(page) == ids(50)
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(-2))])
    assert say(page, "Gecikenler") == "1 teslimat gecikti."
    assert shown(page) == ids(1)


@pytest.mark.parametrize("sentence, answer, numbers", [
    ("Bu hafta ne var", "Bu hafta 3 teslimat ve 1 iade alımı var. 2 tanesi bekliyor.", ["1", "1"]),
    ("Haftaya ne var", "Gelecek hafta 2 teslimat var.", ["1", "1"]),
    ("Haftaya alınacaklar", "Gelecek hafta iade alımı yok.", []),
    ("Hafta sonu ne var", "Bu hafta sonu 1 iade alımı var.", ["1", "1"]),
])
def test_week_opens_the_calendar_week(app, sentence, answer, numbers):
    """Hafta sorulunca bugünün özeti okunmaz: takvimin haftası açılır, söylenen bekleyen sayısı oradakidir."""
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(1)), order(2, "delivery", day(-2), status="delivered"), order(3, "delivery", day(0), status="delivered"),
                                                order(4, "delivery", day(4)), order(5, "delivery", day(8))], [order(50, "return", day(2), status="delivered")])
    assert say(page, sentence).startswith(answer)
    expect(page.locator("#ekran-takvim")).to_be_visible()
    assert page.evaluate("[...document.querySelectorAll('#ekran-takvim .tkv-say:not(.bitti)')].map(n => n.textContent.trim())") == numbers


def test_old_data_is_said(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    page.clock.set_system_time(datetime.fromisoformat(f"{PERSEMBE}T12:00+03:00"))
    assert "Bilgiler eski, son güncelleme 09:55." in say(page, "Bugün ne var")


def test_wrong_phone_clock_is_said(app):
    """Saat yanlışken ekranda bant çıkıyor, ses ise yanlış günün işini uyarısız okuyordu."""
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    assert "saati yanlış" not in say(page, "Bugün ne var")
    page.clock.set_system_time(datetime.fromisoformat(f"{day(-1)}T10:00+03:00"))  # telefon bir gün geride kaldı
    page.locator("#btn-refresh").click()
    expect(page.locator("#banners")).to_contain_text("Telefonun saati yanlış")
    assert "Telefonun saati yanlış, günler de yanlış olabilir." in say(page, "Bugün ne var")


def test_today_opens_the_tab_that_has_work(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(1))], [order(50, "return", day(0), status="delivered")])
    assert tab(page) == "deliveries"
    assert say(page, "Bugün ne var").startswith("Bugün 1 iade alımı var.")
    assert (tab(page), shown(page)) == ("returns", ids(50))


def test_tab_commands_say_the_length_of_the_list(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(n, "delivery", day(n)) for n in (1, 2, 3)], [order(50, "return", day(-2), status="delivered")])
    assert say(page, "Verilecekler") == "Verilecek 3 sipariş var."
    assert len(shown(page)) == 3
    assert say(page, "Alınacaklar") == "Alınacak sipariş yok."
    assert tab(page) == "returns"
    assert say(page, "Önceden alınanlar") == "Önceden alınan sipariş yok."
    say(page, "Takvimi aç")
    expect(page.locator("#ekran-takvim")).to_be_visible()


# ---------------------------------------------------------------- otel, sipariş numarası, hazırlık

def test_hotel_names_come_from_the_orders(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(1), GALATA), order(2, "delivery", day(2), SURA), order(3, "delivery", day(3), SEASONS[0]),
                                                order(4, "delivery", day(4), SEASONS[1]), order(5, "delivery", day(4), GALATA)],
             [order(50, "return", day(6), GALATA, "delivered"), order(51, "return", day(1), "Momento Hotel Istanbul Beyazit", "delivered"),
              order(52, "return", day(-9), "Pera Palace Hotel Beyoğlu/İstanbul", "returned")])
    assert say(page, "Galata Port siparişleri") == "Galataport için 2 teslimat ve 1 iade alımı var."
    assert shown(page) == ids(1, 5)
    expect(page.locator("#search")).to_have_value("Galataport")
    expect(page.locator("#search-clear")).to_be_visible()
    assert say(page, "Four Seasons'ta ne var") == "Four Seasons için 2 teslimat var."
    assert say(page, "Hagia Sophia ne zaman").startswith("Hagia Sophia için 1 teslimat var.")
    assert say(page, "momento siparişleri") == "Momento için 1 iade alımı var."
    assert (tab(page), shown(page)) == ("returns", ids(51))
    assert say(page, "Pera Palace nerede") == "Pera Palace için bekleyen iş yok. Biten 1 sipariş var."
    assert tab(page) == "archive"
    # Otel ve gün birlikte: yalnızca o günün o oteli
    assert say(page, "Pazartesi Galataport'ta ne var") == "28 Aralık Pazartesi Galataport için 1 teslimat var."
    assert shown(page) == ids(5)


def test_the_hotel_with_more_spoken_words_wins(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(1), SEASONS[0]), order(2, "delivery", day(3), SEASONS[1]), order(3, "delivery", day(0))])
    for sentence in ("Sultanahmet Four Seasons", "Four Seasons Sultanahmet siparişleri"):
        assert say(page, sentence) == f"{SEASONS[1]} için 1 teslimat var."
        assert shown(page) == ids(2)
    say(page, "Four Seasons Sultanahmet'i hatırlat")
    expect(page.locator("#dlg .hatir-ne")).to_contain_text(ids(2)[0])
    page.keyboard.press("Escape")
    # Söz iki otele uyuyorsa o gün işi olan seçilir; işi yoksa hiçbiri süzülmez
    assert say(page, "Yarın Four Seasons'ta ne var") == f"Yarın {SEASONS[0]} için 1 teslimat var."
    assert shown(page) == ids(1)
    assert say(page, "Bugün Four Seasons'ta ne var") == "Bugün Four Seasons için bekleyen iş yok."
    expect(page.locator("#select-hotel")).to_have_value("")


def test_agency_and_day_together(app):
    page, world = app
    deliveries = [order(1, "delivery", day(1)), order(2, "delivery", day(1), GALATA), order(3, "delivery", day(2))]
    for o in deliveries[1:]:
        o["waybill"]["client"] = o["dr_form"]["customer"] = "Viking River Cruises"
    start_at(page, world, f"{PERSEMBE}T10:00", deliveries)
    assert say(page, "Yarın Viking'de ne var") == "Yarın Viking için 1 teslimat var."
    assert shown(page) == ids(2)
    expect(page.locator("#select-agency")).to_have_value("Viking River Cruises")


def test_order_number_is_searched(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(n, "delivery", day(1)) for n in (1, 2, 3)])
    assert say(page, "2000 999 002 numaralı sipariş") == "2000999002 için 1 teslimat var."
    assert shown(page) == ids(2)
    assert say(page, "2000111222") == "2000111222 için sipariş bulunamadı."
    assert shown(page) == ids(2)  # bulunamayan numara listeyi değiştirmez


@pytest.mark.parametrize("sentence, name, bags", [("Yarının hazırlığını aç", "Yarın", 2), ("Pazartesi çantaları", "28 Aralık Pazartesi", 1)])
def test_preparation_opens_the_spoken_day(app, sentence, name, bags):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(1)), order(2, "delivery", day(1)), order(3, "delivery", day(4))])
    assert say(page, sentence) == f"{name} {bags} çanta, {11 * bags} alıcı var."


# ---------------------------------------------------------------- dinleme ekranı

@pytest.mark.parametrize("sentence", ["Hava nasıl", "3 siparişim var mı", "Onu göster", "Hava durumu", "Bu ay ne var", "Ocakta ne var", "31 Kasım'da ne var"])
def test_unknown_command_changes_nothing_and_shows_examples(app, sentence):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0)), order(2, "delivery", day(1), GALATA)])
    say(page, "Galataport")
    before = page.locator("#view-title").inner_text(), shown(page)
    assert say(page, sentence) == "Anlayamadım."
    overlay = page.locator("#voice-overlay")
    expect(overlay.locator("#voice-status")).to_have_text("Anlayamadım")
    expect(overlay.locator("#voice-transcript")).to_contain_text(sentence)
    expect(overlay.locator(".voice-tips > ul > li")).to_have_count(2)
    expect(overlay.locator(".voice-tips > ul > li").first).to_be_visible()
    assert (page.locator("#view-title").inner_text(), shown(page)) == before
    expect(page.locator("#search")).to_have_value("Galataport")
    # Buradan yeniden denenir; anlaşılınca ekran kapanır
    overlay.locator("#btn-voice-retry").click()
    expect(overlay.locator("#voice-status")).to_have_text("Dinliyorum")
    page.evaluate("window.ses.mikrofon.onresult({ results: [[{ transcript: 'bugün ne var' }]] }); window.ses.mikrofon.onend()")
    expect(overlay).to_be_hidden()
    assert shown(page) == ids(1)


def test_escape_closes_the_listening_screen_and_runs_nothing(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0)), order(2, "delivery", day(1))])
    before = shown(page)
    listen(page)
    expect(page.locator("#voice-overlay")).to_be_visible()
    page.evaluate("window.ses.mikrofon.onresult({ results: [[{ transcript: 'yarın' }]] })")
    page.keyboard.press("Escape")
    expect(page.locator("#voice-overlay")).to_be_hidden()
    assert page.evaluate("window.ses.birakilan") == 1
    page.evaluate("window.ses.mikrofon.onend()")  # bırakılan dinleme geç biter
    assert shown(page) == before and page.evaluate("window.ses.sozler") == []
    # Kapat düğmesi ve dışına dokunmak da kapatır
    for close in (lambda: page.locator("#btn-voice-cancel").click(), lambda: page.locator("#voice-overlay").click(position={"x": 5, "y": 5})):
        page.wait_for_timeout(600)
        listen(page)
        close()
        expect(page.locator("#voice-overlay")).to_be_hidden()


def test_double_tap_on_retry_keeps_listening(app):
    """İlk dokunuşta düğme kalkar, yerine Kapat gelir: ikinci dokunuş ekranı kapatmaz."""
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    say(page, "Hava nasıl")
    page.wait_for_timeout(600)
    page.locator("#btn-voice-retry").dblclick()
    expect(page.locator("#voice-status")).to_have_text("Dinliyorum")
    expect(page.locator("#voice-overlay")).to_be_visible()


def test_keyboard_stays_on_the_listening_screen(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    say(page, "Hava nasıl")
    expect(page.locator("#btn-voice-retry")).to_be_focused()
    for _ in range(6):
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement === document.body || !!document.activeElement.closest('#voice-overlay')")
    page.locator("#btn-voice-retry").press("Enter")
    expect(page.locator("#btn-voice-cancel")).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator("#btn-menu")).to_be_focused()
    page.locator("#search").click()  # ekran kapanınca arkası yine kullanılır
    expect(page.locator("#search")).to_be_focused()


@pytest.mark.parametrize("width, height, size", [(320, 640, "xl"), (375, 812, "xl"), (375, 667, "m"), (812, 375, "xl")])
def test_heard_sentence_is_never_covered_by_the_examples(app, width, height, size):
    page, world = app
    page.set_viewport_size({"width": width, "height": height})
    page.evaluate("size => localStorage.setItem('qv.font.v1', JSON.stringify(size))", size)
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    say(page, "Hava bugünlerde nasıl olacak acaba şemsiye almam gerekir mi")
    page.locator(".voice-tips summary").click()
    text, box, tips = page.evaluate("""() => {
      const t = document.querySelector('#voice-transcript'), r = document.createRange(); r.selectNodeContents(t);
      return [r.getBoundingClientRect().bottom, t.getBoundingClientRect().bottom, document.querySelector('.voice-tips').getBoundingClientRect().top];
    }""")
    assert text <= box + 1 and text <= tips
    expect(page.locator("#btn-voice-retry")).to_be_in_viewport(ratio=1)


@pytest.mark.parametrize("width", [375, 1280])
def test_listening_screen_has_the_shape_of_the_other_windows(app, width):
    page, world = app
    page.set_viewport_size({"width": width, "height": 800})
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    shape = """([box, title]) => { const b = document.querySelector(box), c = getComputedStyle(b), r = b.getBoundingClientRect();
      return [c.borderRadius, c.boxShadow, Math.round(r.width), Math.round(document.querySelector(title).getBoundingClientRect().left - r.left)]; }"""
    page.locator("#list .check").first.click()
    page.wait_for_timeout(300)  # açılış canlandırması bitsin
    window = page.evaluate(shape, ["#dlg", "#dlg-title"])
    page.keyboard.press("Escape")
    listen(page)
    page.wait_for_timeout(300)
    assert page.evaluate(shape, [".voice-card", "#voice-status"]) == window


def test_growing_repeated_results_are_read_once(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    listen(page)
    hear = "parts => window.ses.mikrofon.onresult({ results: parts.map(t => [{ transcript: t }]) })"
    page.evaluate(hear, ["yarın", "yarın ne", "yarın ne var"])
    expect(page.locator("#voice-transcript")).to_have_text("yarın ne var")
    page.evaluate(hear, ["saat 8'e", " Conrad hatırlat"])
    expect(page.locator("#voice-transcript")).to_have_text("saat 8'e Conrad hatırlat")


@pytest.mark.parametrize("code, title, text", [("not-allowed", "Mikrofona izin yok", "mikrofon izni"), ("no-speech", "Sizi duyamadım", "yakın"),
                                               ("network", "Bağlantı kurulamadı", "internet"), ("audio-capture", "Mikrofon bulunamadı", "mikrofon")])
def test_microphone_problems_are_explained(app, code, title, text):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    listen(page)
    page.evaluate("code => { window.ses.mikrofon.onerror({ error: code }); window.ses.mikrofon.onend(); }", code)
    expect(page.locator("#voice-status")).to_have_text(title)
    expect(page.locator("#voice-transcript")).to_contain_text(text)
    expect(page.locator("#btn-voice-retry")).to_be_visible()
    # Örnek cümle yalnızca konuşarak çözülecek sorunda gösterilir
    expect(page.locator(".voice-tips")).to_be_visible(visible=code == "no-speech")


def test_browser_without_speech_recognition_says_so(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    page.evaluate("delete window.SpeechRecognition; window.SpeechRecognition = window.webkitSpeechRecognition = undefined")
    listen(page)
    expect(page.locator("#voice-status")).to_have_text("Bu tarayıcıda çalışmıyor")
    expect(page.locator("#voice-transcript")).to_contain_text("Chrome")


# ---------------------------------------------------------------- sesli özet

def test_summary_button_keeps_its_icon_and_stops(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0)), order(2, "delivery", day(0), GALATA, "delivered")], [order(50, "return", day(-1), status="delivered")])
    button = page.locator("#btn-speak")
    page.evaluate("document.getElementById('btn-speak').click()")
    assert page.evaluate("window.ses.sozler") == ["24 Aralık Perşembe. Bugün 2 teslimat var. 1 tanesi bekliyor. Verilecek oteller: Conrad Istanbul Bosphorus. 1 iade gecikti."]
    expect(button).to_have_text(re.compile(r"^\s*Sesli özeti durdur\s*$"))
    expect(button).to_have_attribute("aria-pressed", "true")
    expect(button.locator("svg")).to_have_count(1)
    page.evaluate("document.getElementById('btn-speak').click()")
    assert page.evaluate("window.speechSynthesis.speaking") is False
    expect(button).to_have_text(re.compile(r"^\s*Sesli dinle\s*$"))
    expect(button.locator("svg")).to_have_count(1)
    page.evaluate("document.getElementById('btn-speak').click()")
    page.evaluate("window.speechSynthesis.bitir()")
    expect(button).to_have_attribute("aria-pressed", "false")


def test_summary_is_also_written_and_can_be_silenced(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    page.evaluate("document.getElementById('btn-speak').click()")
    toast = page.locator("#toast")
    expect(toast).to_contain_text("Bugün 1 teslimat var.")
    toast.get_by_role("button", name="Sustur").click()
    assert page.evaluate("window.speechSynthesis.speaking") is False
    expect(page.locator("#btn-speak")).to_have_attribute("aria-pressed", "false")


def test_opening_the_microphone_also_removes_the_silence_button(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    page.evaluate("document.getElementById('btn-speak').click()")
    expect(page.locator("#toast")).to_contain_text("Sustur")
    listen(page)
    expect(page.locator("#toast")).to_have_text("")


def test_a_command_ends_the_summary(app):
    """Susturulan özetin bittiğini haber vermeyen tarayıcıda düğme "durdur"da takılı kalmaz."""
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    page.evaluate("window.speechSynthesis.cancel = function () { this.speaking = false; }; document.getElementById('btn-speak').click()")
    expect(page.locator("#btn-speak")).to_have_attribute("aria-pressed", "true")
    say(page, "Bugün ne var")
    expect(page.locator("#btn-speak")).to_have_attribute("aria-pressed", "false")


def test_blocked_sound_is_said_and_one_tap_plays_it(app):
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0))])
    page.evaluate("window.ses.hata = 'not-allowed'; document.getElementById('btn-speak').click()")
    toast = page.locator("#toast")
    expect(toast).to_contain_text("Tarayıcı sesi engelledi.")
    expect(page.locator("#btn-speak")).to_have_attribute("aria-pressed", "false")
    toast.get_by_role("button", name="Özeti dinle").click()
    assert len(page.evaluate("window.ses.sozler")) == 1
    # Hiç okuyamayan tarayıcıda özet yazıyla verilir
    page.evaluate("window.speechSynthesis.bitir(); Object.defineProperty(window, 'speechSynthesis', { value: undefined }); document.getElementById('btn-speak').click()")
    expect(toast).to_contain_text("Bu tarayıcı sesli okuyamıyor. Bugün 1 teslimat var.")


# ---------------------------------------------------------------- hatırlatıcı: sesle

@pytest.fixture
def conrad(app):
    """Perşembe 10:00. Conrad: eski teslimat, 29 Aralık teslimatı ve 31 Aralık iadesi; Galataport yalnızca bitmiş iş."""
    page, world = app

    def at(clock=f"{PERSEMBE}T10:00"):
        start_at(page, world, clock, [order(1, "delivery", day(-20)), order(2, "delivery", day(7)), order(3, "delivery", day(5)), order(4, "delivery", day(-9), GALATA, "delivered")],
                 [order(50, "return", day(9), status="delivered")])
    at()
    page.at = at
    return page


@pytest.mark.parametrize("sentence, when, number", [
    ("Saat 8'e Conrad hatırlatıcı kur", (day(5), "08:00"), 3),                 # en yakın bekleyen iş, kendi günü
    ("Yarın saat 9'a Conrad'ı hatırlat", (day(1), "09:00"), 3),                # söylenen gün
    ("Yarın akşam sekiz buçukta Conrad'ı hatırlat", (day(1), "20:30"), 3),
    ("Conrad'ın iadesini hatırlat", (day(9), "09:00"), 50),                    # yalnızca iadeler
    ("2000999002 hatırlat", (day(7), "08:00"), 2),
    ("Yarım saat sonra Conrad'ı hatırlat", (day(0), "10:30"), 3),
    ("Bugün 3'e Conrad'ı hatırlat", (day(0), "15:00"), 3),                     # 03:00 geçti
    ("Bu gece yarısı Conrad'ı hatırlat", (day(1), "00:00"), 3),
    ("Yarın 3'te Conrad'ı hatırlat", (day(1), "15:00"), 3),                    # gece 03:00 değil
    ("Yarın sabah 5'te Conrad'ı hatırlat", (day(1), "05:00"), 3),
    ("Conrad'ı bir gün önce hatırlat", (day(4), "08:00"), 3),                  # işin gününden bir gün önce
    ("Conrad iadesini iki gün önceden hatırlat", (day(7), "09:00"), 50),
    ("Haftaya Conrad'ı hatırlat", (day(5), "08:00"), 3),                       # o haftadaki işi
])
def test_spoken_reminder_picks_order_day_and_time(conrad, sentence, when, number):
    page = conrad
    said = say(page, sentence)
    assert (field(page, "date").input_value(), field(page, "time").input_value()) == when
    expect(page.locator("#dlg .hatir-ne")).to_contain_text(CONRAD)
    expect(page.locator("#dlg .hatir-ne")).to_contain_text(ids(number)[0])
    # Kurulmadan "kuruldu" denmez, hiçbir şey kendiliğinden açılmaz
    assert "Hatırlatıcı hazır: Conrad Istanbul Bosphorus" in said and when[1] in said and "ayarlandı" not in said
    assert page.evaluate("window.ses.acilan") == []


def test_spoken_delay_passes_midnight(conrad):
    conrad.at("2026-12-31T23:50")
    say(conrad, "Yarım saat sonra alarm kur")
    assert (field(conrad, "date").input_value(), field(conrad, "time").input_value()) == ("2027-01-01", "00:20")


def test_spoken_past_time_is_not_offered(conrad):
    conrad.at(f"{PERSEMBE}T15:00")
    assert "Bu saat geçti" in say(conrad, "Bugün saat 14'e Conrad'ı hatırlat")
    expect(calendar(conrad)).to_be_disabled()


def test_hotel_without_pending_work_is_said(conrad):
    said = say(conrad, "Yarın 9'a Galataport'u hatırlat")
    assert said.startswith("Galataport için bekleyen iş yok.")
    expect(conrad.locator("#dlg .hatir-ne")).to_contain_text("Galataport için bekleyen iş yok.")
    calendar(conrad).click()
    assert GALATA in opened(conrad)["text"]


def test_cancelled_and_dateless_orders(app):
    """İptal sipariş bekleyen iş sayılmaz; tarihi olmayan siparişe tarih uydurulmaz."""
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(0), status="reserved"), order(2, "delivery", day(1), GALATA, "cancelled"), order(3, "delivery", "", SURA)])
    assert say(page, "Bugün ne var").startswith("Bugün 1 teslimat var.")  # Rezerve de iştir
    assert say(page, "Galataport siparişleri") == "Galataport için bekleyen iş yok. Bulunan sipariş iptal, kayıp ya da mükerrer."
    assert say(page, "Galataport'u hatırlat").startswith("Galataport için bekleyen iş yok.")
    # Aramada iptaller de listelenir: sözdeki sayılar ekrandakileri tutar
    page.keyboard.press("Escape")
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(1)), order(2, "delivery", day(1), status="cancelled")], [order(50, "return", day(2), status="delivered"), order(51, "return", day(2), status="cancelled")])
    assert say(page, "Conrad") == "Conrad için 1 teslimat ve 1 iade alımı var. İptal edilenler: 2."
    assert len(shown(page)) == 2
    expect(page.locator("#list")).to_contain_text("Alınacaklar: 2 sonuç")
    start_at(page, world, f"{PERSEMBE}T10:00", [order(3, "delivery", "", SURA)])
    page.keyboard.press("Escape")
    say(page, "Hagia Sophia'yı bir gün önce hatırlat")
    expect(page.locator("#dlg .hatir-ne")).to_contain_text("Tarihi belli değil")
    assert field(page, "date").input_value() == PERSEMBE


def test_new_data_does_not_disturb_the_open_screen(app):
    """Veri yenilenince dinleme sürer, hatırlatıcıda yazılanlar kalır; sayı yeni listeden gelir."""
    page, world = app
    start_at(page, world, f"{PERSEMBE}T10:00", [order(1, "delivery", day(1))])

    def refresh(clock, *numbers):
        world.deliveries = [order(n, "delivery", day(1)) for n in numbers]
        page.clock.set_system_time(datetime.fromisoformat(f"{PERSEMBE}T{clock}+03:00"))
        with page.expect_response("**/data.json*"):
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_timeout(300)
    listen(page)
    refresh("10:20", 1, 2)
    expect(page.locator("#voice-overlay")).to_be_visible()
    expect(page.locator("#btn-voice-cancel")).to_be_focused()
    page.keyboard.press("Escape")
    assert say(page, "Yarın ne var").startswith("Yarın 2 teslimat var.") and len(shown(page)) == 2
    say(page, "Yarın 9'a Conrad'ı hatırlat")
    field(page, "time").fill("19:45")
    refresh("10:40", 3)
    assert field(page, "time").input_value() == "19:45"
    calendar(page).click()
    assert opened(page)["dates"].startswith("20261225T194500")


# ---------------------------------------------------------------- hatırlatıcı penceresi

def remind(page):
    page.evaluate("document.getElementById('btn-day-remind').click()")
    expect(page.locator("#dlg-title")).to_have_text("Hatırlatıcı kur")


def test_past_time_cannot_be_chosen(conrad):
    page = conrad
    page.at(f"{PERSEMBE}T10:20")
    remind(page)
    assert (field(page, "date").input_value(), field(page, "time").input_value()) == (PERSEMBE, "11:00")  # sıradaki tam saat
    expect(field(page, "date")).to_have_attribute("min", PERSEMBE)
    presets = page.locator("#dlg .time-chip")
    assert presets.evaluate_all("all => all.filter(c => !c.disabled).map(c => c.textContent)") == ["12:00", "18:00"]
    field(page, "time").fill("09:15")
    expect(page.locator("#dlg .dlg-son")).to_contain_text("Bu saat geçti.")  # kapanan düğmenin yanında
    expect(calendar(page)).to_be_disabled()
    field(page, "date").fill(day(1))
    expect(calendar(page)).to_be_enabled()
    assert presets.evaluate_all("all => all.every(c => !c.disabled)")
    field(page, "date").fill(day(-1))
    expect(page.locator("#dlg")).to_contain_text("Bu gün geçti.")
    expect(calendar(page)).to_be_disabled()
    # Pencere açıkken geçen saat de kurulmaz
    field(page, "date").fill(PERSEMBE)
    field(page, "time").fill("10:30")
    expect(calendar(page)).to_be_enabled()
    page.clock.set_system_time(datetime.fromisoformat(f"{PERSEMBE}T10:31+03:00"))
    calendar(page).click()
    assert page.evaluate("window.ses.acilan") == []
    expect(page.locator("#dlg")).to_contain_text("Bu saat geçti.")


def test_late_evening_suggests_tomorrow_morning(conrad):
    conrad.at("2026-12-31T23:10")
    remind(conrad)
    assert (field(conrad, "date").input_value(), field(conrad, "time").input_value()) == ("2027-01-01", "08:00")


@pytest.mark.parametrize("when, time, dates", [(day(1), "00:30", "20261225T003000/20261225T013000"), ("2026-12-31", "23:30", "20261231T233000/20270101T003000"),
                                               (day(1), "08:00", "20261225T080000/20261225T090000")])
def test_calendar_record_has_the_chosen_hour(conrad, when, time, dates):
    page = conrad
    remind(page)
    field(page, "date").fill(when)
    field(page, "time").fill(time)
    calendar(page).click()
    record = opened(page)
    assert (record["dates"], record["ctz"]) == (dates, "Europe/Istanbul")
    expect(page.locator("#toast")).to_contain_text("Kaydet")


def test_title_follows_the_day_until_it_is_typed(conrad):
    page = conrad
    remind(page)
    title = field(page, "text")
    assert title.input_value() == "Quietvox: Bugün, bekleyen iş yok"
    field(page, "date").fill(day(5))
    assert title.input_value() == "Quietvox: 29 Aralık, 1 teslimat"
    page.locator("#dlg .hatir-yazi summary").click()
    title.fill("Şoförü ara")
    field(page, "time").fill("16:00")
    page.locator("#dlg .time-chip", has_text="18:00").click()
    field(page, "date").fill(day(2))
    assert title.input_value() == "Şoförü ara"
    calendar(page).click()
    assert (opened(page)["text"], opened(page)["dates"][:15]) == ("Şoförü ara", "20261226T180000")


def test_order_reminder_on_another_day_names_the_job_day(conrad):
    say(conrad, "Conrad'ı yarın 9'a hatırlat")
    calendar(conrad).click()
    record = opened(conrad)
    assert record["text"] == f"{CONRAD} siparişi hazırlanacak (29 Aralık)"
    assert ids(3)[0] in record["details"] and record["location"] == CONRAD


def test_phone_alarm_only_within_a_day(conrad):
    page = conrad
    alarm = page.locator("#dlg").get_by_role("button", name="Telefon alarmı kur")
    remind(page)
    expect(alarm).to_be_hidden()  # Android olmayan cihazda alarm açılamaz
    page.keyboard.press("Escape")
    page.evaluate("Object.defineProperty(navigator, 'userAgent', { value: 'Mozilla/5.0 (Linux; Android 15) Chrome/140', configurable: true })")
    session = page.context.new_cdp_session(page)
    session.send("Page.enable")
    asked = []
    session.on("Page.frameRequestedNavigation", lambda e: asked.append(e["url"]))
    remind(page)
    expect(alarm).to_be_visible()
    field(page, "date").fill(day(1))
    field(page, "time").fill("10:01")  # 24 saatten uzak: alarm bugün çalardı
    expect(alarm).to_be_hidden()
    expect(page.locator("#dlg")).to_contain_text("en çok 24 saat")
    field(page, "time").fill("00:30")
    expect(alarm).to_be_visible()
    alarm.click()
    page.wait_for_timeout(200)
    assert len(asked) == 1 and asked[0].startswith("intent:"), asked
    assert "alarm.HOUR=0;" in asked[0] and "alarm.MINUTES=30;" in asked[0]


def test_reminder_button_on_the_order(conrad):
    """Sipariş ayrıntısındaki hatırlatıcı: sipariş, kendi günü ve otel adı dolu gelir."""
    page = conrad
    say(page, "Verilecekler")
    page.evaluate("document.querySelector('#list .card .more summary').click()")
    page.locator("#list .card").first.get_by_role("button", name=re.compile("Hatırlatıcı")).first.click()
    box = page.locator("#dlg .hatir-ne")
    expect(box).to_contain_text(CONRAD)
    expect(box).to_contain_text("29 Aralık Salı · teslim edilecek · " + ids(3)[0])
    assert (field(page, "date").input_value(), field(page, "time").input_value()) == (day(5), "08:00")
