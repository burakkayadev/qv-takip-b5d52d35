"""Uygulama çekirdeği: iki pencere, kötü ağ, kayıtlı veri, toplu iş, gün dönümü, geri tuşu.

test_app_flow.py'nin sahte dünyasını kullanır; hiçbir istek gerçek Quietvox'a ya da GitHub'a gitmez.
Seçiciler tasarımdan bağımsızdır: id, .card[data-qv-id], data-* ve ekrandaki metin.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from playwright.sync_api import expect

from test_app_flow import (CORS, ROOT, World, app, browser, card, confirm, later, make_order,  # noqa: F401 (app, browser, site: fixture)
                           orders_in, site)

QUEUE, PENDING, MARKS = "qv.queue.v1", "qv.pending.v1", "qv.marks.v1"
RELAY_URL = "https://script.google.com/**"


def qv(n: int) -> str:
    return f"20009990{n:02d}"


def action_button(page, n):
    return card(page, n).get_by_role("button", name=re.compile("Hazırlandı|Teslim Alındı")).first


def queue_offline(page, n):
    action_button(page, n).click()
    page.locator("#dlg button", has_text="Sıraya al").click()


def send(page, n):
    action_button(page, n).click()
    confirm(page)


def send_all(page):
    page.locator("#btn-filters").click()
    page.locator("#btn-select").click()
    page.locator("#bulk-all").click()
    page.locator("#bulk-send").click()
    confirm(page)


def stored(page, key):
    return json.loads(page.evaluate("k => localStorage.getItem(k)", key) or "{}")


def click_id(page, name):
    page.evaluate("id => document.getElementById(id).click()", name)


def hang_data(page):
    """data.json isteği sunucuya gider ama yanıt hiç gelmez."""
    page.context.route("**/data.json*", lambda route: None)


def restore_data(page, world):
    page.context.route("**/data.json*", world.on_data)


def utc(seconds=0):
    """Şu andan `seconds` sonrası (sayfanın saati ileri alındığı için gelecekteki an da kullanılır)."""
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def data_stamped(world, seconds, read=None):
    """Bundan sonraki veri `seconds` sonra damgalanmış görünür. read: portalın okunmaya BAŞLANDIĞI an;
    verilmezse dosyada yazmaz."""
    extra = {"generated_at": utc(seconds), **({} if read is None else {"read_started_at": utc(read)})}
    world.data = lambda: {**World.data(world), **extra}


def hold_data(page):
    """data.json istekleri bekletilir; dönen liste sonra yanıtlanır."""
    held = []
    page.context.route("**/data.json*", lambda route: held.append(route))
    return held


def close_app(page):
    """Uygulamayı kapatır (aynı sitede boş bir sayfaya geçer); yeniden açmak için adresini döner."""
    url = page.url
    page.goto(url.split("?")[0].replace("index.html", "kapali.html"))
    return url


def actions(world):
    """Gönderilen işlemler (uygulamanın kendi başlattığı senkron hariç)."""
    return [d for d in world.dispatches if "action.yml" in d["yol"]]


# ---------------------------------------------------------------- iki pencere

def test_two_windows_keep_each_others_actions_and_marks(app):
    page, world = app
    other = page.context.new_page()
    other.goto(page.url)
    expect(card(other, 1)).to_be_visible()
    page.context.set_offline(True)
    queue_offline(page, 1)
    queue_offline(other, 2)
    for window, n in ((page, 3), (other, 4)):
        action_button(window, n).click()
        window.locator("#dlg button", has_text="Yalnızca burada işaretle").click()
    assert set(stored(page, QUEUE)) == {f"delivery:{qv(1)}", f"delivery:{qv(2)}"}
    assert set(stored(page, MARKS)) == {f"delivery:{qv(3)}", f"delivery:{qv(4)}"}
    expect(card(page, 2)).to_contain_text("internet gelince gönderilecek")  # ötekinin işlemi bu ekranda da görünür

    page.context.set_offline(False)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    later(page, 6)
    expect(card(other, 2)).to_contain_text("Gönderildi")
    assert sorted(o[:10] for d in world.dispatches for o in orders_in(d)) == [qv(1), qv(2)]
    assert set(stored(page, PENDING)) == {f"delivery:{qv(1)}", f"delivery:{qv(2)}"}


def test_result_is_not_written_while_another_window_is_sending(app):
    """İnternet gelince bir pencere sıradakini gönderirken öteki sonuç yazıyordu; aynı ana denk gelince yeni gönderilen işin kaydı siliniyordu."""
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    other = page.context.new_page()
    other.goto(page.url)
    expect(card(other, 1)).to_contain_text("Gönderildi")
    held = []
    page.context.route(RELAY_URL, lambda route: held.append(route) if "action.yml/dispatches" in route.request.post_data else world.on_relay(route))
    send(page, 2)
    expect(card(page, 2)).to_contain_text("Gönderiliyor")
    world.finish("success")
    later(other, 13)
    later(page, 13)
    assert not stored(page, PENDING)[f"delivery:{qv(1)}"].get("verified")
    page.context.route(RELAY_URL, world.on_relay)
    for route in held:
        world.on_relay(route)
    expect(card(page, 2)).to_contain_text("Gönderildi")
    later(other, 13)
    for window in (page, other):
        expect(card(window, 1)).to_contain_text("Quietvox'ta doğrulandı")
        expect(card(window, 2)).to_contain_text("Gönderildi")
    assert len(actions(world)) == 2


def test_finished_order_does_not_come_back_in_the_window_whose_data_is_older(app):
    """Yeni veriyi önce alan pencere biten işin kaydını düşürünce iş, verisi eski pencerede yeniden "Hazırlandı" diye soruluyordu."""
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    later(page, 6)
    other = page.context.new_page()
    other.goto(page.url)
    expect(card(other, 1)).to_contain_text("Gönderildi")
    world.runs[0]["updated_at"] = utc()
    world.finish("success")
    later(page, 7)  # sonucu önce bu pencere görür, veriyi de önce bu pencere yeniler
    expect(card(other, 1)).to_contain_text("Quietvox'ta doğrulandı")
    world.deliveries[0]["status"] = "delivered"
    later(page, 46)
    expect(card(page, 1)).to_have_count(0)
    assert stored(page, PENDING) == {}
    expect(card(other, 1)).to_have_count(0)


# ---------------------------------------------------------------- kötü ağ ve kayıtlı veri

def test_saved_orders_open_at_once_and_a_hung_request_does_not_lock_refresh(app):
    page, world = app
    later(page, 5)
    hang_data(page)
    page.reload()
    expect(card(page, 1)).to_be_visible()  # ağ yanıtı beklenmez
    page.locator("#btn-refresh").click()
    expect(page.locator("#toast")).to_contain_text("Yenileniyor")
    later(page, 41)  # iki kaynak da 20'şer saniyede bırakılır
    expect(page.locator("#btn-refresh")).to_have_attribute("aria-busy", "false")
    expect(page.locator("#banners")).to_contain_text("Çevrimdışı")
    restore_data(page, world)
    page.locator("#btn-refresh").click()
    expect(page.locator("#toast")).to_contain_text("Veriler güncellendi")
    expect(page.locator("#banners")).not_to_contain_text("Çevrimdışı")


@pytest.mark.parametrize("age, label", [(3 * 3600, "Veri Eski (Son çekim:"), (600, "Güncel:")])
def test_saved_data_is_never_verified_and_old_data_is_marked_old(app, age, label):
    page, world = app
    world.deliveries[0]["status"] = "delivered"
    data_stamped(world, -age)
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).to_have_count(0)
    expect(page.locator("#updated")).to_contain_text(label)
    later(page, 5)
    hang_data(page)
    page.reload()
    expect(card(page, 2)).to_be_visible()
    expect(page.locator("#updated")).to_contain_text(label)
    click_id(page, "nav-archive")
    expect(card(page, 1)).to_be_visible()
    expect(page.locator("#list")).not_to_contain_text("Doğrulandı")


def test_saved_copy_is_written_again_after_it_was_dropped_to_make_room(app):
    page, world = app
    data_stamped(world, 0)  # data.json bundan sonra hiç değişmez
    page.locator("#btn-refresh").click()
    later(page, 5)
    has_copy = "Boolean(localStorage.getItem('qv.cache.v1'))"
    assert page.evaluate(has_copy)
    page.evaluate("""() => {
      const write = Storage.prototype.setItem;
      let full = true;  // işlem ilk seferde sığmaz: yer açmak için sipariş kopyası silinir
      Storage.prototype.setItem = function (key, value) {
        if (full && key === 'qv.queue.v1') { full = false; throw new DOMException('dolu', 'QuotaExceededError'); }
        return write.call(this, key, value);
      };
    }""")
    page.context.set_offline(True)
    queue_offline(page, 1)
    assert not page.evaluate(has_copy)
    page.context.set_offline(False)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    later(page, 5)
    assert page.evaluate(has_copy)


@pytest.mark.parametrize("age, shown", [(-600, 17), (600, 3)])
def test_offline_copy_replaces_the_list_only_if_it_is_newer(app, age, shown):
    """Service Worker'ın data.json kopyası, telefonun kendi sakladığı listeden eski olabilir."""
    page, world = app
    later(page, 5)
    copy = json.dumps({**world.data(), "generated_at": utc(age), "deliveries": world.deliveries[:3]})

    def offline(route):
        if "raw.githubusercontent.com" in route.request.url:
            return route.abort()
        # Kopya, alındığı anın saatini taşır: ekrandaki liste bu yüzden "gelecekten" sayılmamalı
        taken = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        route.fulfill(status=200, headers={"X-QV-Offline": "1", "date": taken}, content_type="application/json", body=copy)

    page.context.route("**/data.json*", offline)
    page.reload()
    expect(page.locator("#banners")).to_contain_text("Çevrimdışı")
    expect(page.locator("#list .card")).to_have_count(shown)
    page.locator("#btn-refresh").click()
    expect(page.locator("#toast")).to_contain_text("kayıtlı veri gösteriliyor")
    expect(page.locator("#list .card")).to_have_count(shown)

    world.deliveries = world.deliveries[:5]
    restore_data(page, world)
    page.locator("#btn-refresh").click()
    expect(page.locator("#list .card")).to_have_count(5)
    expect(page.locator("#banners")).not_to_contain_text("Çevrimdışı")


def only_backup_answers(page, body):
    """Site 503 verir; data.json yalnızca GitHub Raw'dan okunabilir."""
    page.context.route("**/data.json*", lambda route: route.fulfill(
        status=200, headers={"access-control-allow-origin": "*"}, content_type="application/json", body=body)
        if "raw.githubusercontent.com" in route.request.url else route.fulfill(status=503))


@pytest.mark.parametrize("age, shown", [(-600, 17), (0, 3), (600, 3)])
def test_backup_source_does_not_bring_back_an_older_list(app, age, shown):
    """Site yanıt vermeyince okunan GitHub Raw dosyası geriden gelebilir: yapılmış iş yeniden yapılacak görünmesin.
    Aynı damgalı dosya alınır: bir takvim okunamayınca içerik değişir, damga değişmez."""
    page, world = app
    data_stamped(world, 0)
    page.locator("#btn-refresh").click()
    later(page, 5)
    screen = world.data()
    stamp = utc(age) if age else screen["generated_at"]
    backup = json.dumps({**screen, "generated_at": stamp, "deliveries": world.deliveries[:3]})
    only_backup_answers(page, backup)
    page.locator("#btn-refresh").click()
    expect(page.locator("#toast")).to_contain_text("Veriler güncellendi" if shown == 3 else "Daha yeni veri yok")
    later(page, 5)
    expect(page.locator("#list .card")).to_have_count(shown)
    expect(page.locator("#banners")).not_to_contain_text("Çevrimdışı")
    saved = json.loads(page.evaluate("localStorage.getItem('qv.cache.v1')"))["raw"]
    assert len(saved["deliveries"]) == shown, "telefondaki kopya da eskisiyle değişmez"


@pytest.mark.parametrize("reopened", [False, True])
def test_published_file_that_lags_behind_the_backup_does_not_bring_finished_work_back(app, reopened):
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    world.finish("success")
    later(page, 13)
    expect(card(page, 1)).to_contain_text("doğrulandı")
    before = json.dumps(World.data(world))
    world.deliveries[0]["status"] = "delivered"
    data_stamped(world, 60)
    only_backup_answers(page, json.dumps(world.data()))  # yayın bir an yanıt vermez, yedekte yeni liste var
    click_id(page, "btn-refresh")
    expect(card(page, 1)).to_have_count(0)
    later(page, 5)  # telefondaki kopya yazılır
    page.context.route("**/data.json*", lambda route: route.fulfill(status=200, headers=CORS, content_type="application/json", body=before))
    if reopened:
        page.reload()
        page.wait_for_selector("#list .card")
    else:
        click_id(page, "btn-refresh")
    expect(page.locator("#btn-refresh")).to_have_attribute("aria-busy", "false")
    page.wait_for_timeout(200)
    expect(card(page, 1)).to_have_count(0)  # yayındaki dosya henüz eski: biten iş yeniden "Hazırlandı" diye sorulmaz
    data_stamped(world, 120)
    world.deliveries[1]["status"] = "delivered"
    restore_data(page, world)
    click_id(page, "btn-refresh")
    expect(card(page, 2)).to_have_count(0)  # yetişince alınır


def test_older_backup_does_not_verify_the_saved_list(app):
    """Telefondaki liste, ağdan yalnızca ondan eski bir dosya gelebildiyse "Doğrulandı" sayılmaz."""
    page, world = app
    world.deliveries[0]["status"] = "delivered"
    data_stamped(world, 0)
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).to_have_count(0)
    later(page, 5)
    only_backup_answers(page, json.dumps({**world.data(), "generated_at": utc(-600)}))
    page.reload()
    page.locator("#btn-refresh").click()
    expect(page.locator("#toast")).to_contain_text("Daha yeni veri yok")
    click_id(page, "nav-archive")
    expect(card(page, 1)).to_be_visible()
    expect(page.locator("#list")).not_to_contain_text("Doğrulandı")
    restore_data(page, world)
    page.locator("#btn-refresh").click()
    expect(page.locator("#list")).to_contain_text("Doğrulandı")


def test_answer_without_order_lists_does_not_empty_the_screen(app):
    page, world = app
    world.data = lambda: {"status": "ok"}
    page.locator("#btn-refresh").click()
    expect(page.locator("#toast")).to_contain_text("kayıtlı veri gösteriliyor")
    expect(card(page, 1)).to_be_visible()


def test_verified_label_drops_when_offline_or_old(app):
    page, world = app
    world.deliveries[0]["status"] = "delivered"
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).to_have_count(0)
    click_id(page, "nav-archive")
    listing = page.locator("#list")
    expect(listing).to_contain_text("Doğrulandı")
    page.context.set_offline(True)
    expect(listing).not_to_contain_text("Doğrulandı")
    page.context.set_offline(False)
    expect(listing).to_contain_text("Doğrulandı")
    hang_data(page)
    later(page, 91 * 60)
    expect(listing).not_to_contain_text("Doğrulandı")
    expect(page.locator("#updated")).to_contain_text("Veri Eski")


def test_update_button_is_harmless_without_internet(app):
    page, _ = app
    page.evaluate("caches.open('deneme')")
    page.context.set_offline(True)
    click_id(page, "btn-update-now")
    expect(page.locator("#toast")).to_contain_text("İnternet yok")
    later(page, 2)
    expect(card(page, 1)).to_be_visible()
    assert page.evaluate("caches.has('deneme')"), "çevrimdışı kopya silinmemeli"


# ---------------------------------------------------------------- işlem kuyruğu

def test_long_offline_wait_is_not_shown_as_failure(app):
    page, world = app
    page.context.set_offline(True)
    queue_offline(page, 1)
    later(page, 4 * 3600)  # en uzun izleme süresinden de uzun
    data_stamped(world, 4 * 3600)
    page.context.set_offline(False)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    later(page, 13)
    expect(card(page, 1)).to_contain_text("sonucu bekleniyor")
    assert len(actions(world)) == 1


def reopen_without_network(page, seconds):
    """Uygulama kapanır, `seconds` sonra yeniden açılır; ne veri ne aracı yanıt verir."""
    url = close_app(page)
    page.clock.fast_forward(int(seconds * 1000))
    hang_data(page)
    page.context.route(RELAY_URL, lambda route: None)
    page.goto(url)


@pytest.mark.parametrize("hours, run_seen", [(4, True), (0.7, False)])
def test_finished_action_is_not_called_failed_before_newer_data_arrives(app, hours, run_seen):
    page, world = app
    later(page, 5)
    if not run_seen:  # gönderim kabul edilir ama uygulama kapanana dek sonuç sorulamaz
        page.context.route(RELAY_URL, lambda route: world.on_relay(route) if "/dispatches" in route.request.post_data else None)
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    later(page, 13)
    assert bool(stored(page, PENDING)[f"delivery:{qv(1)}"].get("run")) == run_seen
    world.finish("success")
    reopen_without_network(page, hours * 3600)
    expect(card(page, 1)).to_contain_text("sonucu bekleniyor")
    expect(page.locator("#list")).not_to_contain_text("İşlenemedi")
    expect(page.locator("#banners")).not_to_contain_text("işlenemedi")
    action_button(page, 1).click()  # dokunmak ikinci kez göndermez
    later(page, 41)
    assert len(actions(world)) == 1
    expect(page.locator("#btn-refresh")).to_have_attribute("aria-busy", "false")
    expect(page.locator("#list")).not_to_contain_text("İşlenemedi")

    world.deliveries[0]["status"] = "delivered"
    data_stamped(world, hours * 3600)
    restore_data(page, world)
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).to_have_count(0)


@pytest.mark.parametrize("status", ["ok", "partial"])
def test_action_that_newer_data_still_lacks_is_called_failed(app, status):
    page, world = app
    later(page, 5)
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    reopen_without_network(page, 4 * 3600)
    expect(card(page, 1)).to_contain_text("sonucu bekleniyor")
    later(page, 41)
    data_stamped(world, 4 * 3600)
    newer = world.data
    world.data = lambda: {**newer(), "status": status}  # bir siparişin belgesi okunamasa da durumlar günceldir
    restore_data(page, world)
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).to_contain_text("İşlenemedi")
    expect(page.locator("#banners")).to_contain_text("1 işlem Quietvox'a işlenemedi")


def test_order_lost_while_the_earlier_run_is_looked_up_is_not_sent(app):
    page, world = app
    tried, held = [], []

    def on_relay(route):
        path = json.loads(route.request.post_data)["yol"]
        if path.endswith("/dispatches") and not tried:
            tried.append(path)
            return route.abort()  # ilk istek GitHub'a hiç ulaşmaz
        if "action.yml/runs" in path and not held:
            return held.append(route)  # yeniden denemeden önceki arama uzun sürer
        return world.on_relay(route)

    page.context.route(RELAY_URL, on_relay)
    send(page, 1)
    expect(card(page, 1)).to_contain_text("yeniden denenecek")
    later(page, 16)
    assert len(held) == 1
    world.deliveries[0]["status"] = "lost"
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).to_have_count(0)
    world.on_relay(held[0])
    expect(page.locator("#banners")).to_contain_text("1 işlem Quietvox'a işlenemedi")
    assert "Kayıp" in stored(page, PENDING)[f"delivery:{qv(1)}"]["neden"]
    assert actions(world) == []


# ---------------------------------------------------------------- çift dokunuş

def tap(page, spot, count):
    """count=2: aynı yere hızlı çift dokunuşun ikincisi."""
    page.mouse.move(*spot)
    page.mouse.down(click_count=count)
    page.mouse.up(click_count=count)


def middle(page, n):
    """Siparişin ana düğmesinin ortası. Satır ortada durur: üstte bant çıkınca liste parmağın altında kalır."""
    button = action_button(page, n)
    button.evaluate("b => b.scrollIntoView({ block: 'center' })")
    page.wait_for_timeout(100)
    box = button.bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def under(page, spot):
    """Parmağın altındaki düğmenin siparişi ve yazısı."""
    return page.evaluate("""([x, y]) => { const b = document.elementFromPoint(x, y).closest('button');
      return b ? b.closest('.card').dataset.qvId + ' ' + b.textContent : ''; }""", spot)


def test_second_half_of_a_double_tap_does_not_resend_when_the_result_arrives_between(app):
    page, world = app
    send(page, 5)
    expect(card(page, 5)).to_contain_text("Gönderildi")
    later(page, 3)
    world.finish("failure")
    held = []
    page.context.route(RELAY_URL, lambda route: held.append(route))
    spot = middle(page, 5)
    tap(page, spot, 1)
    page.wait_for_timeout(100)
    page.context.route(RELAY_URL, world.on_relay)
    for route in held:
        world.on_relay(route)
    page.wait_for_timeout(150)
    assert under(page, spot).startswith(qv(5)) and "Tekrar gönder" in under(page, spot)
    tap(page, spot, 2)
    page.wait_for_timeout(300)
    assert len(actions(world)) == 1
    later(page, 2)
    tap(page, spot, 1)  # bilerek dokununca gönderilir
    expect(action_button(page, 5)).to_contain_text("Gönderildi")
    assert len(actions(world)) == 2


def test_second_half_of_a_double_tap_does_not_reach_the_order_that_moves_up(app):
    page, world = app
    send(page, 5)
    expect(card(page, 5)).to_contain_text("Gönderildi")
    later(page, 3)
    world.deliveries[4]["status"] = "delivered"
    held = hold_data(page)
    page.locator("#btn-refresh").click()
    page.wait_for_timeout(100)
    spot = middle(page, 5)
    tap(page, spot, 1)
    for route in held:
        world.on_data(route)
    page.wait_for_timeout(200)
    assert under(page, spot).startswith(qv(6))  # 5. sipariş listeden kalktı, yerine 6. geldi
    tap(page, spot, 2)
    page.wait_for_timeout(300)
    expect(page.locator("#dlg")).to_be_hidden()
    later(page, 2)
    tap(page, spot, 1)
    expect(page.locator("#dlg")).to_contain_text("Deneme Oteli 06")


def test_second_half_of_a_double_tap_does_not_give_up_the_waiting_action(app):
    page, world = app
    page.context.set_offline(True)
    queue_offline(page, 5)
    later(page, 8)
    drop = page.locator("#toast").get_by_role("button", name="Vazgeç")
    action_button(page, 5).click()
    box = drop.bounding_box()
    spot = box["x"] + 10, box["y"] + box["height"] / 2
    later(page, 8)
    # Satırın düğmesi tam "Vazgeç"in çıkacağı yere getirilir
    action_button(page, 5).evaluate("(b, y) => { const r = b.getBoundingClientRect(); window.scrollBy(0, r.y + r.height / 2 - y); }", spot[1])
    page.wait_for_timeout(100)
    assert under(page, spot).startswith(qv(5))
    tap(page, spot, 1)
    expect(drop).to_be_visible()
    tap(page, spot, 2)
    page.wait_for_timeout(200)
    assert list(stored(page, QUEUE)) == [f"delivery:{qv(5)}"]
    later(page, 2)
    tap(page, spot, 1)  # bilerek dokununca vazgeçilir
    expect(page.locator("#toast")).to_contain_text("Vazgeçildi, gönderilmeyecek")
    assert stored(page, QUEUE) == {}


def test_quick_taps_on_the_same_button_all_count_when_data_arrives_between(app):
    page, world = app
    page.locator("#btn-filters").click()
    held = hold_data(page)
    click_id(page, "btn-refresh")
    box = page.locator("#date-next").bounding_box()
    for i in range(4):
        tap(page, (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2), i + 1)
        if i == 1:
            for route in held:
                world.on_data(route)
            expect(page.locator("#btn-refresh")).to_have_attribute("aria-busy", "false")
    day = datetime.fromisoformat(world.today) + timedelta(days=4)
    expect(page.locator("#date-input")).to_have_value(day.date().isoformat())


def test_bulk_confirmation_sends_only_the_orders_it_shows(app):
    """Pencere "Gönderilmeyecek: 1 sipariş" derken o siparişin ilk gönderimi başarısız bitince onay onu da gönderiyordu."""
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    page.locator("#btn-filters").click()
    page.locator("#btn-select").click()
    page.locator("#bulk-all").click()
    page.locator("#bulk-send").click()
    dialog = page.locator("#dlg")
    expect(dialog).to_contain_text("16 sipariş hazır mı?")
    expect(dialog).to_contain_text("Gönderilmeyecek: 1 sipariş zaten sırada")
    world.finish("failure")
    later(page, 30)
    page.wait_for_timeout(300)
    before = len(actions(world))
    confirm(page)
    page.wait_for_timeout(500)
    sent = [order for dispatch in actions(world)[before:] for order in orders_in(dispatch)]
    assert len(sent) == 16 and not any(qv(1) in order for order in sent)


def test_message_of_the_previous_order_is_gone_once_the_next_one_is_confirmed(app):
    """Birini "Yalnızca burada işaretle"yip ötekini gönderince ekranda "Quietvox'a gönderilmedi, Geri al" kalıyordu."""
    page, world = app
    action_button(page, 3).click()
    page.locator("#dlg button", has_text="Yalnızca burada işaretle").click()
    toast = page.locator("#toast")
    expect(toast.get_by_role("button", name="Geri al")).to_be_visible()
    held = []
    page.context.route(RELAY_URL, lambda route: held.append(route))  # yavaş ağ: gönderimin yanıtı bekleniyor
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderiliyor")
    expect(toast).to_be_empty(timeout=1000)  # kendi süresi (6 sn) dolmadan
    page.context.route(RELAY_URL, world.on_relay)
    for route in held:
        world.on_relay(route)
    expect(toast).to_contain_text("1 işlem Quietvox'a gönderildi")


def test_one_broken_record_does_not_keep_the_app_from_opening(app):
    page, _ = app
    for broken in (None, 5, {}):
        page.evaluate("([keys, v]) => keys.forEach(k => localStorage.setItem(k, JSON.stringify({ 'delivery:bozuk': v })))",
                      [[QUEUE, PENDING], broken])
        page.reload()
        expect(card(page, 1)).to_be_visible()
        expect(action_button(page, 1)).to_be_enabled()


def test_waiting_action_goes_together_with_the_recovered_list(app):
    """Telefon "bağlı" görünürken ağ kesikse iş sırada kalır; veri yeniden gelince iş 5 dakikaya kadar beklemesin."""
    page, world = app
    page.context.route("**/data.json*", lambda route: route.abort())
    page.context.route(RELAY_URL, lambda route: route.abort())
    page.locator("#btn-refresh").click()
    send(page, 1)
    later(page, 700)  # gönderim denemelerinin arası iyice açılır
    assert world.dispatches == []
    page.context.route(RELAY_URL, world.on_relay)
    restore_data(page, world)
    later(page, 31)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    assert len(actions(world)) == 1


def test_give_up_stays_when_the_attempt_fails(app):
    """Sıradaki satıra dokununca deneme hemen başlar; hata bildirimi "Vazgeç"i silmemeli."""
    page, world = app
    page.context.route(RELAY_URL, lambda route: route.abort())
    send(page, 1)
    expect(page.locator("#toast")).to_contain_text("Gönderilemedi")
    later(page, 1)
    action_button(page, 1).click()
    toast = page.locator("#toast")
    expect(toast).to_contain_text("Gönderilemedi")
    later(page, 1)
    toast.get_by_role("button", name="Vazgeç").click()
    assert stored(page, QUEUE) == {}
    page.context.route(RELAY_URL, world.on_relay)
    later(page, 400)
    assert actions(world) == []


def test_give_up_of_one_order_is_not_offered_for_the_next_one(app):
    page, world = app
    page.context.route(RELAY_URL, lambda route: route.abort())
    send(page, 1)
    expect(page.locator("#toast")).to_contain_text("Gönderilemedi")
    page.context.route(RELAY_URL, world.on_relay)
    later(page, 1)
    action_button(page, 1).click()  # bu deneme başarılı
    expect(card(page, 1)).to_contain_text("Gönderildi")
    page.context.route(RELAY_URL, lambda route: route.abort())
    send(page, 2)
    expect(page.locator("#toast")).to_contain_text("Gönderilemedi")
    expect(page.locator("#toast").get_by_role("button", name="Vazgeç")).to_have_count(0)


def test_half_sent_bulk_says_both_numbers(app):
    page, world = app

    def second_fails(route):
        if "/dispatches" in route.request.post_data and actions(world):
            return world.reply(route, 500, {})
        return world.on_relay(route)

    page.context.route(RELAY_URL, second_fails)
    send_all(page)
    expect(page.locator("#toast")).to_contain_text("15 işlem gönderildi, 2 işlem gönderilemedi:")


def test_list_stamped_in_the_future_does_not_block_the_next_ones(app):
    page, world = app
    stamp = {"at": 10 * 3600}

    def answer(route):
        route.fulfill(status=200, content_type="application/json", body=json.dumps({**World.data(world), "generated_at": utc(stamp["at"])}),
                      headers={**CORS, "date": datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT"), "access-control-expose-headers": "date"})

    page.context.route("**/data.json*", answer)
    page.locator("#btn-refresh").click()
    page.wait_for_timeout(300)
    later(page, 6)  # kayıtlı kopya boş anda yazılır
    assert utc(stamp["at"])[:13] in page.evaluate("localStorage.getItem('qv.cache.v1')")
    world.deliveries[0]["status"] = "cancelled"
    stamp["at"] = 0
    page.reload()
    expect(card(page, 2)).to_be_visible()
    expect(card(page, 1)).to_have_count(0)


def test_queue_of_the_old_version_is_not_sent_twice(app):
    """Eski sürümün kuyruk kaydında numara yok: yanıtı kaybolmuş olabilir, önce çalıştırmalara bakılır."""
    page, world = app
    day = world.deliveries[0]["date"]
    world.runs.insert(0, {"id": 7, "status": "in_progress", "conclusion": None, "html_url": "https://github.com/x",
                          "created_at": utc(), "display_title": f"delivered · {qv(1)}:{day} · {day}"})
    page.evaluate("([key, items]) => localStorage.setItem(key, JSON.stringify(Object.fromEntries(items.map(([id, date]) => "
                  "['delivery:' + id, { action: 'delivered', order_id: id, order_date: date, title: 'x', ts: Date.now() }]))))",
                  [QUEUE, [[qv(1), day], [qv(2), day]]])
    page.reload()
    expect(card(page, 2)).to_contain_text("Gönderildi")
    later(page, 3)
    expect(card(page, 1)).to_contain_text("İşleniyor")  # süren çalıştırması bulundu
    assert [order[:10] for dispatch in actions(world) for order in orders_in(dispatch)] == [qv(2)]


def test_offline_banner_leaves_soon_after_the_network_recovers(app):
    """Bağlantı var ama veri isteği takıldıysa bant 5 dakikalık yenilemeyi bekliyordu."""
    page, world = app
    page.context.route("**/data.json*", lambda route: route.abort())
    page.locator("#btn-refresh").click()
    banner = page.locator("#banners")
    expect(banner).to_contain_text("Çevrimdışı")
    later(page, 31)
    expect(banner).to_contain_text("Çevrimdışı")
    restore_data(page, world)
    later(page, 31)
    expect(banner).not_to_contain_text("Çevrimdışı")


# ---------------------------------------------------------------- telefonun saati yanlış

WRONG_CLOCK = "Telefonun saati yanlış"


def data_from_server_clock(page, world, ahead, age, says_date=True):
    """Sunucunun saati telefondan `ahead` saniye ileride; veri sunucuya göre `age` saniyelik."""
    def on_data(route):
        now = datetime.now(timezone.utc) + timedelta(seconds=ahead)
        date = {"date": now.strftime("%a, %d %b %Y %H:%M:%S GMT")} if says_date else {}
        body = {**World.data(world), "generated_at": (now - timedelta(seconds=age)).strftime("%Y-%m-%dT%H:%M:%SZ")}
        route.fulfill(status=200, headers=date, content_type="application/json", body=json.dumps(body))
    page.context.route("**/data.json*", on_data)
    page.locator("#btn-refresh").click()
    expect(page.locator("#btn-refresh")).to_have_attribute("aria-busy", "false")


@pytest.mark.parametrize("ahead, age, says_date, wrong, old", [
    (24 * 3600, 600, False, True, False),          # telefon bir gün geride: veri "gelecekten" gelir
    (24 * 3600, 20 * 3600, True, True, True),      # üstelik senkron durmuş: eski veri taze görünmez
    (-2 * 3600, 600, True, True, False),           # telefon iki saat ileride: taze veriye "eski" denmez
    (600, 60, True, False, False),                 # küçük kayma zararsız
    (0, 3 * 3600, True, False, True)])
def test_wrong_phone_clock_is_said_and_old_data_stays_old(app, ahead, age, says_date, wrong, old):
    page, world = app
    world.returns[0]["status"] = "returned"
    data_from_server_clock(page, world, ahead, age, says_date)
    banners = page.locator("#banners")
    expect(banners.locator(".banner", has_text=WRONG_CLOCK)).to_have_count(int(wrong))
    expect(banners.locator(".banner", has_text="Bilgiler eski")).to_have_count(int(old))
    assert any("sync.yml" in d["yol"] for d in world.dispatches) == old
    click_id(page, "nav-archive")
    expect(card(page, 50)).to_contain_text("Son bilinen" if wrong or old else "Doğrulandı")
    click_id(page, "btn-system")
    headline = page.locator("#sis-ozet h2")
    expect(headline).to_have_text(WRONG_CLOCK if wrong else "Veri yenileniyor" if old else "Her şey yolunda")


def test_correcting_the_phone_clock_clears_the_warning_and_lets_sync_start(app):
    page, world = app
    data_from_server_clock(page, world, -26 * 3600, 60)  # telefon bir günden çok ileride
    banner = page.locator("#banners .banner", has_text=WRONG_CLOCK)
    expect(banner).to_be_visible()
    # Saat ilerideyken başlatılmış senkronun kaydı, saat düzelince gelecekte kalır
    page.evaluate("localStorage.setItem('qv.synckick.v1', String(Date.now() + 26 * 3600000))")
    data_from_server_clock(page, world, 0, 3 * 3600)
    expect(banner).to_have_count(0)
    expect(page.locator("#banners")).to_contain_text("Bilgiler eski, yenileniyor")
    assert any("sync.yml" in d["yol"] for d in world.dispatches)


def test_request_that_never_became_a_run_is_called_failed(app):
    page, world = app

    class NoRuns(list):
        def insert(self, *_):
            """Aracı isteği kabul eder ama GitHub'da çalıştırma oluşmaz."""

    world.runs = NoRuns()
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    later(page, 24 * 60)
    expect(card(page, 1)).to_contain_text("sonucu bekleniyor")
    later(page, 2 * 60)
    later(page, 13)
    expect(card(page, 1)).to_contain_text("İşlenemedi")


def test_queue_waits_for_fresh_data_and_skips_cancelled_order(app):
    page, world = app
    page.context.set_offline(True)
    queue_offline(page, 1)
    queue_offline(page, 2)
    world.deliveries[0]["status"] = "cancelled"
    page.context.set_offline(False)
    expect(card(page, 2)).to_contain_text("Gönderildi")
    assert [o[:10] for d in world.dispatches for o in orders_in(d)] == [qv(2)]
    assert "İptal" in stored(page, PENDING)[f"delivery:{qv(1)}"]["neden"]


def test_queue_is_sent_within_ten_seconds_when_data_does_not_arrive(app):
    page, world = app
    page.context.set_offline(True)
    queue_offline(page, 1)
    hang_data(page)
    page.context.set_offline(False)
    later(page, 11)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    assert len(world.dispatches) == 1


def test_order_cancelled_while_confirming_is_not_sent(app):
    page, world = app
    action_button(page, 1).click()
    world.deliveries[0]["status"] = "cancelled"
    later(page, 301)  # açık pencerenin arkasında veri yenilenir
    confirm(page)
    expect(page.locator("#toast")).to_contain_text("iptal")
    later(page, 2)
    assert world.dispatches == []


def test_unconfirmed_order_is_announced_before_sending(app):
    page, world = app
    world.deliveries[0]["status"] = "reserved"
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).to_contain_text("Rezerve")
    action_button(page, 1).click()
    expect(page.locator("#dlg")).to_contain_text("henüz onaylı değil")


def test_action_is_saved_even_when_storage_is_full(app):
    page, _ = app
    later(page, 5)
    page.evaluate("""() => {
      let size = 1 << 20;
      while (size >= 1) {
        try { localStorage.setItem('dolu' + size + Math.random(), 'x'.repeat(size)); } catch (e) { size >>= 1; }
      }
    }""")
    page.context.set_offline(True)
    queue_offline(page, 1)
    assert list(stored(page, QUEUE)) == [f"delivery:{qv(1)}"]


def test_no_room_warning_goes_away_once_the_action_is_sent(app):
    page, world = app
    page.evaluate("""() => {
      const write = Storage.prototype.setItem;
      Storage.prototype.setItem = function (key, value) {
        if (/queue|pending/.test(key)) throw new DOMException('dolu', 'QuotaExceededError');
        return write.call(this, key, value);
      };
    }""")
    page.context.set_offline(True)
    queue_offline(page, 1)
    expect(page.locator("#toast")).to_contain_text("Telefonda yer yok")
    expect(page.locator("#banners")).to_contain_text("uygulamayı kapatmayın")
    page.context.set_offline(False)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    expect(page.locator("#banners")).not_to_contain_text("Telefonda yer yok")
    assert len(world.dispatches) == 1


def test_bulk_send_says_what_was_left_out(app):
    page, world = app
    world.deliveries[2]["dr_form"]["qv_booking_id"] = "delivery-x"
    page.locator("#btn-refresh").click()
    expect(page.locator("#toast")).to_contain_text("Veriler güncellendi")
    page.context.set_offline(True)
    queue_offline(page, 1)
    send_all(page)
    toast = page.locator("#toast")
    expect(toast).to_contain_text("15 işlem sıraya alındı")
    expect(toast).to_contain_text("1 sipariş zaten sırada")
    expect(toast).to_contain_text("1 siparişin tarihi ya da QV ID'si belli değil")


def test_bulk_send_still_says_what_was_left_out_after_sending(app):
    page, world = app
    world.deliveries[2]["dr_form"]["qv_booking_id"] = "delivery-x"
    page.locator("#btn-refresh").click()
    expect(page.locator("#toast")).to_contain_text("Veriler güncellendi")
    send_all(page)
    toast = page.locator("#toast")
    expect(toast).to_contain_text("16 işlem Quietvox'a gönderildi")
    expect(toast).to_contain_text("1 siparişin tarihi ya da QV ID'si belli değil")
    assert qv(3) not in "".join(o for d in world.dispatches for o in orders_in(d))


def test_bulk_send_leaves_out_orders_already_on_their_way(app):
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    send_all(page)
    expect(card(page, 17)).to_contain_text("Gönderildi")
    assert [len(orders_in(d)) for d in world.dispatches] == [1, 15, 1]
    assert len({o for d in world.dispatches for o in orders_in(d)}) == 17


def test_app_closed_while_sending_does_not_send_again(app):
    page, world = app
    requests = []
    page.on("request", lambda r: requests.append(r) if "/dispatches" in (r.post_data or "") else None)

    class Unanswered:
        """İstek aracıya ulaşır, yanıtı telefona hiç gelmez."""
        def __init__(self, route):
            self.request = route.request

        def fulfill(self, **_):
            pass

    page.context.route(RELAY_URL, lambda route: world.on_relay(Unanswered(route)))
    with page.expect_request(lambda r: "/dispatches" in (r.post_data or "")):
        send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderiliyor")
    queue = page.evaluate("k => localStorage.getItem(k)", QUEUE)
    url = close_app(page)
    # Tarayıcı sayfadan ayrılırken isteği düşürür ve uygulama bunu yazar; telefonda öldürülen uygulama yazamaz
    page.evaluate("([k, v]) => localStorage.setItem(k, v)", [QUEUE, queue])
    assert len(world.runs) == 1
    page.context.route(RELAY_URL, world.on_relay)
    page.goto(url)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    assert len(requests) == 1


def test_groups_behind_a_stuck_one_say_why_and_are_found_among_many_runs(app):
    page, world = app
    world.dispatch_status = 500
    send_all(page)
    for n in (1, 17):  # 17. sipariş ikinci grupta: hiç denenmedi
        expect(card(page, n)).to_contain_text("sunucu geçici olarak yanıt vermiyor")
    world.dispatch_status = 204
    later(page, 16)
    expect(card(page, 17)).to_contain_text("Gönderildi")
    assert [len(orders_in(d)) for d in world.dispatches] == [15, 2]
    for run in world.runs:
        run.update(status="completed", conclusion="success")
    for _ in range(40):
        add_run(world, "delivered · baskatelefon · 2000000000:2026-01-01 · x", "failure")
    later(page, 13)
    later(page, 13)
    expect(card(page, 1)).to_contain_text("Quietvox'ta doğrulandı")


def test_hung_request_is_dropped_with_the_old_key_method(app):
    page, world = app
    site_url = "https://deneme.github.io/depo/"  # anahtar yöntemi depo adını adresten alır; sayfayı bu test sunar

    def serve(route):
        file = ROOT / (route.request.url.split("?")[0][len(site_url):] or "index.html")
        route.fulfill(path=file) if file.is_file() else route.fulfill(status=404)

    page.context.route(site_url + "**", serve)
    page.context.route(site_url + "data.json*", world.on_data)
    page.context.route("https://api.github.com/**", lambda route: None)
    page.goto(site_url)
    page.evaluate("localStorage.removeItem('qv.araci.v1'); localStorage.setItem('qv.github.v1', JSON.stringify({ token: 'deneme' }))")
    page.reload()
    with page.expect_request("https://api.github.com/**"):
        send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderiliyor")
    later(page, 46)
    expect(card(page, 1)).to_contain_text("bağlantı kurulamadı")
    assert list(stored(page, QUEUE)) == [f"delivery:{qv(1)}"]


def test_note_being_written_is_not_lost_by_touching_outside(app):
    page, _ = app
    action_button(page, 1).click()
    outside = "document.getElementById('dlg').dispatchEvent(new MouseEvent('click', { bubbles: true }))"
    page.locator("#dlg input").first.fill("Resepsiyon Ahmet")
    page.evaluate(outside)
    expect(page.locator("#dlg input").first).to_have_value("Resepsiyon Ahmet")
    page.locator("#dlg button", has_text="Vazgeç").click()
    action_button(page, 1).click()
    page.evaluate(outside)  # yazı yokken dışarı dokunmak kapatır
    expect(page.locator("#dlg")).to_be_hidden()


def test_records_of_the_previous_version_are_followed(app):
    page, world = app
    now = page.evaluate("Date.now()")
    old = {"action": "delivered", "order_date": world.deliveries[0]["date"], "title": "Eski", "ts": now}
    page.evaluate("([k, v]) => localStorage.setItem(k, v)", [PENDING, json.dumps({f"delivery:{qv(1)}": {
        "action": "delivered", "title": "Eski", "ts": now}})])
    page.evaluate("([k, v]) => localStorage.setItem(k, v)", [QUEUE, json.dumps({f"delivery:{qv(2)}": {**old, "order_id": qv(2)}})])
    world.runs.append({"id": 7, "status": "completed", "conclusion": "success", "html_url": "https://github.com/x",
                       "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "display_title": f"delivered · {qv(1)}:2026-01-01 · 2026-01-01"})
    page.reload()
    expect(card(page, 1)).to_contain_text("Quietvox'ta doğrulandı")
    expect(card(page, 2)).to_contain_text("Gönderildi")
    assert re.fullmatch(r"[\w-]{8,64}", world.dispatches[0]["istek"] or "")


def test_queued_action_the_previous_version_already_sent_is_not_sent_again(app):
    """Eski sürüm sıradakini tarihi ayrı yazan başlıkla gönderiyordu; yanıtı kaybolan iş ikinci kez gidiyordu."""
    page, world = app
    now, day = page.evaluate("Date.now()"), world.deliveries[0]["date"]
    old = {"action": "delivered", "order_date": day, "title": "Eski", "ts": now}
    page.evaluate("([k, v]) => localStorage.setItem(k, v)", [QUEUE, json.dumps({f"delivery:{qv(n)}": {**old, "order_id": qv(n)} for n in (2, 3)})])
    for n, seconds in ((2, 0), (3, -3600)):  # 3. siparişin çalıştırması daha eski bir işindir
        world.runs.append({"id": n, "status": "in_progress", "conclusion": None, "html_url": "https://github.com/x",
                           "created_at": utc(seconds), "display_title": f"delivered · {qv(n)} · {day}"})
    page.reload()
    expect(card(page, 3)).to_contain_text("Gönderildi")
    expect(card(page, 2)).to_contain_text("işleniyor")
    assert [orders_in(d) for d in actions(world)] == [[f"{qv(3)}:{day}"]]


# ---------------------------------------------------------------- çalıştırma eşleme ve toplu iş

def add_run(world, title, conclusion):
    world.runs.insert(0, {"id": 5000 + len(world.runs), "status": "completed", "conclusion": conclusion,
                          "html_url": "https://github.com/x", "display_title": title,
                          "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})


def test_result_is_matched_by_tag_not_by_order_number(app):
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    mine = world.runs[0]
    tag = re.search(r" · ([a-z]{8,16}) · ", mine["display_title"])
    assert tag, f"etiket yalnızca küçük harf olmalı: {mine['display_title']}"
    add_run(world, f"delivered · baskatelefon · {qv(1)}:{world.deliveries[0]['date']} · x", "failure")
    later(page, 13)
    expect(card(page, 1)).to_contain_text("sonucu bekleniyor")  # başka telefonun hatası bize yazılmaz
    mine.update(status="completed", conclusion="success")
    later(page, 13)
    expect(card(page, 1)).to_contain_text("Quietvox'ta doğrulandı")


def three_orders(page, world):
    world.deliveries = world.deliveries[:3]
    page.locator("#btn-refresh").click()
    expect(page.locator("#list .card")).to_have_count(3)


def test_interrupted_bulk_send_is_not_mistaken_for_an_older_run(app):
    page, world = app
    three_orders(page, world)
    add_run(world, f"delivered · {qv(1)}:{world.deliveries[0]['date']} · x", "success")  # ilk siparişin eski çalıştırması
    world.dispatch_status = 500
    send_all(page)
    expect(card(page, 1)).to_contain_text("yeniden denenecek")
    world.dispatch_status = 204
    later(page, 16)
    expect(card(page, 3)).to_contain_text("Gönderildi")
    assert [len(orders_in(d)) for d in world.dispatches] == [3]


def failed_bulk(page, world):
    """Üç siparişlik toplu iş biter ama bir kısmı işlenememiştir."""
    three_orders(page, world)
    send_all(page)
    expect(card(page, 3)).to_contain_text("Gönderildi")
    world.runs[0]["updated_at"] = utc()
    world.finish("failure")
    later(page, 13)
    expect(page.locator("#toast")).to_contain_text("işlenemeyen sipariş var")
    expect(page.locator("#list")).not_to_contain_text("İşlenemedi")  # hangisi olduğu henüz bilinmiyor


def test_partly_failed_bulk_shows_only_the_real_failures(app):
    page, world = app
    failed_bulk(page, world)
    world.deliveries[0]["status"] = world.deliveries[1]["status"] = "delivered"
    data_stamped(world, 180, read=120)
    later(page, 151)
    expect(page.locator("#list .card")).to_have_count(1)
    expect(card(page, 3)).to_contain_text("İşlenemedi")


@pytest.mark.parametrize("read", [None, -10])
def test_data_read_before_the_bulk_ended_does_not_mark_finished_orders_failed(app, read):
    page, world = app
    failed_bulk(page, world)
    data_stamped(world, 120, read)  # süren senkron portalı işlemden önce okudu, dosyayı sonra damgaladı
    later(page, 151)
    expect(page.locator("#updated")).to_contain_text("Güncel:")
    expect(page.locator("#list")).not_to_contain_text("İşlenemedi")
    expect(page.locator("#banners")).not_to_contain_text("işlenemedi")
    world.deliveries[0]["status"] = world.deliveries[1]["status"] = "delivered"
    data_stamped(world, 280, read=220)
    later(page, 130)
    expect(page.locator("#list .card")).to_have_count(1)
    expect(card(page, 3)).to_contain_text("İşlenemedi")


def test_wholly_failed_bulk_is_shown_even_if_the_data_is_never_rewritten(app):
    page, world = app
    failed_bulk(page, world)
    data_stamped(world, -60)  # hiçbir sipariş değişmedi: senkron dosyayı yeniden yazmaz
    hang_data(page)
    later(page, 20 * 60)
    expect(page.locator("#list")).not_to_contain_text("İşlenemedi")  # siteye bakılamadan karar verilmez
    restore_data(page, world)
    for _ in range(2):  # süren isteğin iki kaynağı da zaman aşımına uğrar
        later(page, 21)
    page.locator("#btn-refresh").click()
    for n in (1, 2, 3):
        expect(card(page, n)).to_contain_text("İşlenemedi")


@pytest.mark.parametrize("stamp, read", [(20 * 60, None), (60, 5)])
def test_order_the_office_took_back_can_be_sent_again(app, stamp, read):
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    world.runs[0]["updated_at"] = utc()
    world.finish("success")
    later(page, 13)
    data_stamped(world, 60)  # işlemden önce okunmuş olabilir: karar vermeye yetmez
    page.locator("#btn-refresh").click()
    expect(page.locator("#toast")).to_contain_text("Veriler güncellendi")
    expect(card(page, 1)).to_contain_text("Quietvox'ta doğrulandı")
    data_stamped(world, stamp, read)
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).not_to_contain_text("doğrulandı")
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    assert len(world.dispatches) == 2


def test_action_is_remembered_while_its_order_is_missing_from_the_data(app):
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    order = world.deliveries.pop(0)
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).to_have_count(0)
    world.deliveries.insert(0, order)
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).to_contain_text("Gönderildi")


# ---------------------------------------------------------------- gezinme

def test_midnight_moves_the_list_to_the_new_day(app):
    page, _ = app
    expect(page.locator("#list")).to_contain_text("Yarın")
    hang_data(page)  # gün dönümü veri yüklemesini beklemez
    seconds = page.evaluate("""() => { const p = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Istanbul', hour: '2-digit',
      minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).format(new Date()).split(':').map(Number);
      return 86400 - p[0] * 3600 - p[1] * 60 - p[2]; }""")
    page.clock.fast_forward(seconds * 1000)
    later(page, 61)
    expect(page.locator("#list")).to_contain_text("Bugün")
    expect(page.locator("#list")).not_to_contain_text("Yarın")


def test_every_shortcut_opens_the_list_it_names(app):
    page, world = app
    yesterday = (datetime.fromisoformat(world.today) - timedelta(days=1)).date().isoformat()
    world.returns.append(make_order(51, "return", yesterday, "delivered"))
    page.locator("#btn-refresh").click()
    page.locator("#search").fill("Deneme Oteli 03")
    expect(page.locator("#list .card")).to_have_count(1)
    click_id(page, "nav-returns")
    expect(card(page, 50)).to_be_visible()
    expect(page.locator("#search")).to_have_value("")
    click_id(page, "nav-overdue")
    expect(card(page, 51)).to_be_visible()
    expect(card(page, 50)).to_have_count(0)
    page.locator("#tab-deliveries").click()  # "Geciken" sekmeden sekmeye taşınmaz
    expect(page.locator("#list .card")).to_have_count(17)
    page.locator('[data-filter="tomorrow"]').first.click()
    click_id(page, "nav-archive")  # gün süzgeci Önceden Alınanlar'ı boş göstermez
    world.deliveries[0]["status"] = "returned"
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).to_be_visible()


def test_late_delivery_is_reachable_from_the_overdue_box(app):
    page, world = app
    world.deliveries[0]["date"] = (datetime.fromisoformat(world.today) - timedelta(days=1)).date().isoformat()
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).to_have_count(0)  # günü geçti, "Tümü"nde yok
    click_id(page, "tile-overdue")
    expect(card(page, 1)).to_be_visible()
    expect(page.locator("#list .card")).to_have_count(1)
    expect(page.locator("#nav-n-overdue")).to_have_text("0")  # menüdeki sayaç yalnızca geciken iadedir


def test_change_notification_opens_the_tab_with_the_change(app):
    page, world = app
    world.returns[0]["changes"] = [{"at": "2026-01-01T10:00:00Z", "text": "Saat değişti"}]
    page.goto(page.url.split("?")[0] + "?changed=1")
    expect(card(page, 50)).to_be_visible()


@pytest.mark.parametrize("move", ["archive", "search"])
def test_late_data_does_not_replace_the_list_the_user_opened(app, move):
    page, world = app
    world.returns[0]["changes"] = [{"at": "2026-01-01T10:00:00Z", "text": "Saat değişti"}]
    later(page, 5)
    held = hold_data(page)
    page.goto(page.url.split("?")[0] + "?changed=1")
    if move == "archive":
        click_id(page, "nav-archive")
    else:
        page.locator("#search").fill("Deneme Oteli 50")
    title = page.locator("#view-title").inner_text()
    for route in held:
        world.on_data(route)
    expect(page.locator("#btn-refresh")).to_have_attribute("aria-busy", "false")
    expect(page.locator("#view-title")).to_have_text(title)
    expect(card(page, 50)).to_have_count(0)


def test_back_button_closes_what_is_open_instead_of_the_app(app):
    page, _ = app  # Chromium'da Escape ile Android geri tuşu aynı yoldan (CloseWatcher) geçer
    page.locator("#btn-menu").click()
    expect(page.locator("#drawer")).to_have_attribute("aria-hidden", "false")
    page.keyboard.press("Escape")
    expect(page.locator("#drawer")).to_have_attribute("aria-hidden", "true")
    action_button(page, 1).click()
    expect(page.locator("#dlg")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#dlg")).to_be_hidden()
    expect(card(page, 1)).to_be_visible()


def test_double_tap_does_not_confirm_the_dialog_it_opened(app):
    page, world = app
    action_button(page, 5).click()
    target = page.locator("#dlg button", has_text="Onayla ve gönder").bounding_box()
    page.keyboard.press("Escape")
    # Kartın düğmesi tam "Onayla ve gönder"in çıkacağı yere getirilir
    box = action_button(page, 5).bounding_box()
    page.evaluate("dy => window.scrollBy(0, dy)", box["y"] + box["height"] / 2 - (target["y"] + target["height"] / 2))
    box = action_button(page, 5).bounding_box()
    x = max(box["x"], target["x"]) + 10
    y = target["y"] + target["height"] / 2
    assert box["y"] < y < box["y"] + box["height"] and x < min(box["x"] + box["width"], target["x"] + target["width"])
    page.mouse.dblclick(x, y)
    expect(page.locator("#dlg")).to_be_visible()
    later(page, 2)
    assert world.dispatches == []


def test_message_is_usable_while_a_window_is_open(app):
    page, world = app
    world.password = "degisti-000000"
    send(page, 1)
    settings = page.locator("#toast").get_by_role("button", name="Ayarlar")
    settings.click()  # bildirimdeki düğme bağlantı ayarını açar
    expect(page.locator("#dlg")).to_contain_text("Telefon Bağlantısı")


def test_offline_support_is_set_up_when_opened_with_the_pin(site, browser):
    ctx = browser.new_context(viewport={"width": 375, "height": 812}, service_workers="block")
    sha = hashlib.sha256(b"qv-pin-v1:135790").hexdigest()
    ctx.add_init_script("localStorage.setItem('qv.pin.custom.v1', JSON.stringify({ sha: '%s', fb: 'x' }));"
                        "navigator.serviceWorker.register = url => { window.kayit = url; return Promise.resolve(); };" % sha)
    ctx.route(lambda url: not url.startswith("http://127.0.0.1"), lambda r: r.abort())
    ctx.route("**/data.json*", World().on_data)
    page = ctx.new_page()
    page.goto(site, wait_until="load")
    assert page.evaluate("window.kayit") is None  # kilit açılmadan uygulama başlamaz
    for digit in "135790":
        page.get_by_role("button", name=digit, exact=True).click()
    expect(card(page, 1)).to_be_visible()
    assert page.evaluate("window.kayit") == "./sw.js"
    ctx.close()
