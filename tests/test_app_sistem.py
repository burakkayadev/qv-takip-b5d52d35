"""Sistem ekranı, Ayarlar ve PIN kilidi: vazgeçme, toplu tekrar, gerçek senkron sonucu, tek cümlelik durum.

test_app_flow.py'nin sahte dünyasını kullanır; hiçbir istek gerçek Quietvox'a ya da GitHub'a gitmez.
"""
from __future__ import annotations

import hashlib
import json
import re
import time

import pytest
from playwright.sync_api import expect

from test_app_core import (PENDING, QUEUE, RELAY_URL, action_button, actions, click_id, data_stamped, failed_bulk,
                           queue_offline, qv, send, stored)
from test_app_flow import (PASSWORD, RELAY, ROOT, World, app, browser, card, later, make_order, new_phone,  # noqa: F401 (fixture)
                           site)

CANCELS = "qv.vazgec.v1"


def relay_answers(page, world, answers):
    """Aracının verdiği yanıtları değiştirir: {yolun parçası: (kod, gövde) | "kes" | "beklet"}. Kalanı World yanıtlar."""
    held = []

    def on_relay(route):
        path = json.loads(route.request.post_data)["yol"]
        for part, answer in answers.items():
            if part not in path:
                continue
            if answer == "kes":
                return route.abort()
            if answer == "beklet":
                held.append(route)
                return None
            return world.reply(route, *answer)
        return world.on_relay(route)

    page.context.route(RELAY_URL, on_relay)
    return held


def open_system(page, details=False):
    click_id(page, "btn-system")
    screen = page.locator("#ekran-sistem")
    expect(screen.locator("#sis-ozet h2")).to_be_visible()
    if details:
        screen.locator("summary", has_text="Ayrıntılar").click()
    return screen


def headline(page):
    return page.locator("#sis-ozet h2")


def row(page, n):
    return page.locator("#ekran-sistem .act-row", has_text=qv(n))


def fail(page, world, *numbers):
    """Siparişler gönderilir, GitHub'daki çalıştırmaları başarısız biter."""
    for n in numbers:
        if n == 50:
            click_id(page, "nav-returns")
        send(page, n)
        expect(card(page, n)).to_contain_text("Gönderildi")
        world.finish("failure")
        later(page, 13)
        expect(card(page, n)).to_contain_text("İşlenemedi")


def disconnect(page):
    page.evaluate("localStorage.removeItem('qv.araci.v1')")
    page.reload()
    page.wait_for_selector("#list .card")


# ---------------------------------------------------------------- vazgeç

def test_giving_up_also_tells_the_guard(app):
    page, world = app
    fail(page, world, 1)
    open_system(page)
    row(page, 1).get_by_role("button", name="Vazgeç").click()
    expect(page.locator("#toast")).to_contain_text("yeniden gönderilmeyecek")
    expect(row(page, 1)).to_have_count(0)
    expect(headline(page)).to_have_text("Her şey yolunda")
    later(page, 1)
    assert world.cancelled == [qv(1)]
    assert stored(page, CANCELS) == {}


def test_unreachable_relay_hears_the_cancel_later(app):
    page, world = app
    answers = {"/vazgec": "kes"}
    relay_answers(page, world, answers)
    fail(page, world, 1)
    open_system(page)
    row(page, 1).get_by_role("button", name="Vazgeç").click()
    later(page, 2)
    assert list(stored(page, CANCELS)) == [qv(1)]
    page.reload()  # uygulama kapanıp açılsa da unutulmaz
    page.wait_for_selector("#list .card")
    later(page, 2)
    assert world.cancelled == []
    answers.clear()
    later(page, 31)
    assert world.cancelled == [qv(1)]
    assert stored(page, CANCELS) == {}


def test_late_cancel_does_not_stop_an_order_that_was_sent_again(app):
    page, world = app
    answers = {"/vazgec": "kes"}
    relay_answers(page, world, answers)
    fail(page, world, 1)
    open_system(page)
    row(page, 1).get_by_role("button", name="Vazgeç").click()
    later(page, 2)
    page.locator("#ekran-geri").click()
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    answers.clear()
    later(page, 61)
    assert world.cancelled == []
    assert stored(page, CANCELS) == {}


def test_action_being_sent_cannot_be_dropped(app):
    page, world = app
    held = relay_answers(page, world, {"/dispatches": "beklet"})
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderiliyor")
    open_system(page)
    row(page, 1).get_by_role("button", name="Vazgeç").click()
    expect(page.locator("#toast")).to_contain_text("iptal edilemez")
    assert list(stored(page, QUEUE)) == [f"delivery:{qv(1)}"]
    world.on_relay(held[0])
    expect(row(page, 1)).to_contain_text("sonucu bekleniyor")
    assert world.cancelled == []


def test_dropping_an_unanswered_action_warns_that_it_may_have_arrived(app):
    page, world = app
    world.lose_answers = 1
    send(page, 1)
    expect(card(page, 1)).to_contain_text("yeniden denenecek")
    open_system(page)
    row(page, 1).get_by_role("button", name="Vazgeç").click()
    expect(page.locator("#toast")).to_contain_text("ulaşmış olabilir")
    expect(row(page, 1)).to_have_count(0)
    later(page, 20)
    assert len(world.dispatches) == 1
    assert world.cancelled == [qv(1)]


def test_refused_password_is_not_repeated_until_the_phone_reconnects(app):
    page, world = app
    fail(page, world, 1)
    tried = []
    page.context.route(RELAY_URL, lambda route: (tried.append(json.loads(route.request.post_data)["yol"]), world.on_relay(route)))
    world.password = "degisti-000000"
    open_system(page)
    row(page, 1).get_by_role("button", name="Vazgeç").click()
    later(page, 3600)
    assert tried.count("/vazgec") == 1  # aracı her yanlış şifreyi sayar ve sahibine haber verir
    assert list(stored(page, CANCELS)) == [qv(1)]
    click_id(page, "btn-settings")
    dlg = page.locator("#dlg")
    world.password = "yeni-sifre-00000"
    dlg.get_by_placeholder("Uygulama şifresi").fill(world.password)
    dlg.get_by_role("button", name="Bağlan ve dene").click()
    expect(page.locator("#toast")).to_contain_text("Telefon bağlandı")
    later(page, 1)
    assert world.cancelled == [qv(1)]


def test_result_that_never_comes_can_be_given_up(app):
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    open_system(page)
    expect(row(page, 1)).to_contain_text("sonucu bekleniyor")
    expect(row(page, 1).get_by_role("button", name="Vazgeç")).to_have_count(0)
    later(page, 26 * 60)
    row(page, 1).get_by_role("button", name="Vazgeç").click()
    expect(page.locator("#toast")).to_contain_text("ulaşmış olabilir")
    assert stored(page, PENDING) == {}
    page.locator("#ekran-geri").click()
    expect(action_button(page, 1)).to_contain_text("Quietvox'a gönder")


def test_giving_up_from_an_old_notice_does_not_forget_what_was_sent(app):
    page, _ = app
    page.context.set_offline(True)
    queue_offline(page, 1)
    action_button(page, 1).click()
    # Bildirim dururken öteki pencere işi gönderdi
    page.evaluate("""([q, p]) => { const s = localStorage.getItem(q); localStorage.setItem(q, '{}');
      const e = JSON.parse(s); Object.values(e).forEach((x) => { x.gitti = Date.now(); }); localStorage.setItem(p, JSON.stringify(e)); }""", [QUEUE, PENDING])
    page.locator("#toast").get_by_role("button", name="Vazgeç").click()
    expect(page.locator("#toast")).to_contain_text("vazgeçilemez")
    assert list(stored(page, PENDING)) == [f"delivery:{qv(1)}"]


# ---------------------------------------------------------------- tekrar gönder

def test_all_stuck_actions_are_resent_with_one_button(app):
    page, world = app
    fail(page, world, 1, 2, 50)
    screen = open_system(page)
    expect(headline(page)).to_have_text("3 iş takıldı")
    screen.get_by_role("button", name="Hepsini tekrar gönder").click()
    for n in (1, 2, 50):
        expect(row(page, n)).to_contain_text("sonucu bekleniyor")
    expect(headline(page)).to_have_text("Her şey yolunda")
    again = actions(world)[3:]
    assert sorted((d["action"], d["order_ids"].count(":")) for d in again) == [("delivered", 2), ("returned", 1)]


def test_single_stuck_action_has_its_button_in_its_own_row(app):
    page, world = app
    fail(page, world, 1)
    screen = open_system(page)
    expect(headline(page)).to_have_text("1 iş takıldı")
    expect(screen.get_by_role("button", name="tekrar gönder")).to_have_count(1)


def test_resending_without_a_connection_opens_the_connection_form(app):
    page, world = app
    fail(page, world, 1)
    disconnect(page)
    screen = open_system(page)
    expect(headline(page)).to_have_text("Telefon bağlı değil")
    row(page, 1).get_by_role("button", name="Tekrar gönder").click()
    expect(page.locator("#dlg").get_by_placeholder("Uygulama şifresi")).to_be_visible()
    assert list(stored(page, PENDING)) == [f"delivery:{qv(1)}"]
    page.keyboard.press("Escape")
    expect(screen).to_be_visible()


def test_order_missing_from_the_list_is_said_when_resending(app):
    page, world = app
    fail(page, world, 1)
    world.deliveries = world.deliveries[1:]
    page.locator("#btn-refresh").click()
    expect(card(page, 1)).to_have_count(0)
    open_system(page)
    row(page, 1).get_by_role("button", name="Tekrar gönder").click()
    expect(page.locator("#toast")).to_contain_text("Sipariş güncel listede yok")
    assert len(world.dispatches) == 1


def test_stuck_action_of_a_cancelled_order_can_only_be_given_up(app):
    page, world = app
    fail(page, world, 1, 2, 3)
    world.deliveries[0]["status"] = "cancelled"
    page.locator("#btn-refresh").click()
    screen = open_system(page)
    expect(row(page, 1)).to_contain_text("sipariş Quietvox'ta İptal")
    expect(row(page, 1).get_by_role("button")).to_have_text(["Vazgeç"])
    screen.get_by_role("button", name="Hepsini tekrar gönder").click()
    expect(page.locator("#toast")).to_contain_text("2 işlem Quietvox'a gönderildi. Sonuç satırda görünecek")
    assert actions(world)[-1]["order_ids"].count(":") == 2
    expect(headline(page)).to_have_text("1 iş takıldı")
    expect(page.locator("#sis-ozet")).to_contain_text("gönderilemez. Aşağıdan vazgeçin")


# ---------------------------------------------------------------- işlemin durumu

def test_waiting_action_says_the_phone_is_not_connected(app):
    page, world = app
    page.context.set_offline(True)
    queue_offline(page, 1)
    relay_answers(page, world, {"/dispatches": "kes"})  # internet gelince bağlantı silinmeden gönderilmesin
    page.context.set_offline(False)
    disconnect(page)
    expect(card(page, 1)).to_contain_text("Sırada: telefon bağlı değil")
    open_system(page)
    expect(page.locator("#sis-ozet")).to_contain_text("1 iş sırada bekliyor")
    assert world.dispatches == []


def test_order_of_a_partly_failed_bulk_is_shown_as_being_checked(app):
    page, world = app
    failed_bulk(page, world)
    expect(card(page, 1)).to_contain_text("bu sipariş kontrol ediliyor")
    expect(card(page, 1)).not_to_contain_text("Gönderildi")


def test_run_record_is_kept_in_the_details_once_per_run(app):
    page, world = app
    fail(page, world, 1, 2)
    screen = open_system(page)
    screen.get_by_role("button", name="Hepsini tekrar gönder").click()
    expect(row(page, 2)).to_contain_text("sonucu bekleniyor")
    world.runs[0].update(status="in_progress", html_url="https://github.com/x/runs/2")
    later(page, 13)
    expect(row(page, 1)).to_contain_text("işleniyor")
    expect(screen.locator(".act-row a")).to_have_count(0)
    screen.locator("summary", has_text="Ayrıntılar").click()
    record = screen.get_by_role("link", name="GitHub kaydı")
    expect(record).to_have_text("GitHub kaydı: Deneme Oteli 01 ve 1 iş daha")
    expect(record).to_have_attribute("href", "https://github.com/x/runs/2")


# ---------------------------------------------------------------- gerçek senkron sonucu

def sync_run(job_status, conclusion):
    """Çekim bitmiş ("sync" işi), çalıştırma zincirin bekleme işi yüzünden hâlâ sürüyor."""
    run = {"id": 77, "status": "in_progress", "conclusion": None, "html_url": "https://github.com/x",
           "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"}
    jobs = {"jobs": [{"name": "sync", "status": job_status, "conclusion": conclusion, "completed_at": "2026-01-01T00:03:00Z"},
                     {"name": "next", "status": "in_progress", "conclusion": None, "completed_at": None}]}
    return run, jobs


@pytest.mark.parametrize("conclusion, text", [
    ("success", "Quietvox'a girildi"), ("failure", "Deneme çekimi başarısız"), ("cancelled", "sonucu alınamadı")])
def test_new_password_result_comes_from_the_fetch_not_from_the_whole_run(app, conclusion, text):
    page, world = app
    page.evaluate("""() => { window.nacl = { box: Object.assign(() => new Uint8Array(16),
      { keyPair: () => ({ publicKey: new Uint8Array(32), secretKey: new Uint8Array(32) }) }) }; }""")
    run, jobs = sync_run("in_progress", None)
    answers = {"public-key": (200, {"key": "AAAA", "key_id": "1"}), "/secrets/QV_PASS": (204, None),
               "sync.yml/runs": (200, {"workflow_runs": []})}
    relay_answers(page, world, answers)
    click_id(page, "btn-settings")
    dlg = page.locator("#dlg")
    dlg.locator("summary", has_text="Quietvox şifresi").click()
    dlg.get_by_placeholder("Yeni Quietvox şifresi").fill("deneme-yeni-sifre")
    save = dlg.get_by_role("button", name="Kaydet ve Dene")
    save.click()
    expect(dlg).to_contain_text("Deneme sırada bekliyor")
    answers.update({"sync.yml/runs": (200, {"workflow_runs": [run]}), "/runs/77/jobs": (200, jobs)})
    later(page, 11)
    expect(dlg).to_contain_text("giriş deneniyor")
    expect(save).to_be_disabled()
    answers["/runs/77/jobs"] = (200, sync_run("completed", conclusion)[1])
    later(page, 11)
    expect(dlg).to_contain_text(text)
    expect(save).to_be_enabled()
    # Yeni şifre reddedilip yedekle girilmiş olabilir: sonuç ne olursa olsun veri yeniden alınır ve uyarı görünür
    world.data = lambda: {**World.data(world), "auth_backup": True}
    later(page, 61)
    expect(page.locator("#banners")).to_contain_text("yedek şifreyle devam ediliyor")


def test_new_password_result_is_said_even_if_settings_were_closed(app):
    page, world = app
    page.evaluate("""() => { window.nacl = { box: Object.assign(() => new Uint8Array(16),
      { keyPair: () => ({ publicKey: new Uint8Array(32), secretKey: new Uint8Array(32) }) }) }; }""")
    answers = {"public-key": (200, {"key": "AAAA", "key_id": "1"}), "/secrets/QV_PASS": (204, None),
               "sync.yml/runs": (200, {"workflow_runs": []})}
    relay_answers(page, world, answers)
    click_id(page, "btn-settings")
    dlg = page.locator("#dlg")
    dlg.locator("summary", has_text="Quietvox şifresi").click()
    dlg.get_by_placeholder("Yeni Quietvox şifresi").fill("deneme-yeni-sifre")
    dlg.get_by_role("button", name="Kaydet ve Dene").click()
    expect(dlg).to_contain_text("Deneme sırada bekliyor")
    page.keyboard.press("Escape")
    run, jobs = sync_run("completed", "cancelled")
    answers.update({"sync.yml/runs": (200, {"workflow_runs": [run]}), "/runs/77/jobs": (200, jobs)})
    later(page, 11)
    expect(page.locator("#toast")).to_contain_text("sonucu alınamadı")


@pytest.mark.parametrize("conclusion, sentence, detail", [
    ("failure", "Son senkron başarısız", "başarısız"), ("cancelled", "Her şey yolunda", "sonuç alınamadı")])
def test_system_screen_judges_the_sync_by_its_fetch(app, conclusion, sentence, detail):
    page, world = app
    run, jobs = sync_run("completed", conclusion)
    relay_answers(page, world, {"sync.yml/runs": (200, {"workflow_runs": [run]}), "/runs/77/jobs": (200, jobs)})
    screen = open_system(page, details=True)
    expect(screen.locator(".sys-row", has_text="Senkron")).to_contain_text(detail)
    expect(headline(page)).to_have_text(sentence)


def test_failed_sync_can_be_started_next_to_the_sentence(app):
    page, world = app
    run, jobs = sync_run("completed", "failure")
    relay_answers(page, world, {"sync.yml/runs": (200, {"workflow_runs": [run]}), "/runs/77/jobs": (200, jobs)})
    open_system(page)
    page.locator("#sis-ozet").get_by_role("button", name="Şimdi senkronla").click()
    expect(headline(page)).to_have_text("Senkron başlatıldı")
    assert "sync.yml" in world.dispatches[0]["yol"]


def test_result_of_a_started_sync_replaces_the_waiting_sentence(app):
    page, world = app
    run, jobs = sync_run("completed", "failure")
    answers = {"sync.yml/runs": (200, {"workflow_runs": [run]}), "/runs/77/jobs": (200, jobs)}
    relay_answers(page, world, answers)
    open_system(page)
    page.locator("#sis-ozet").get_by_role("button", name="Şimdi senkronla").click()
    expect(headline(page)).to_have_text("Senkron başlatıldı")
    answers["/runs/77/jobs"] = (200, sync_run("in_progress", None)[1])
    later(page, 61)
    expect(page.locator("#sis-sync")).to_contain_text("çalışıyor")
    expect(headline(page)).to_have_text("Senkron başlatıldı")  # sonucu belli olmadan "yolunda" denmez
    answers["/runs/77/jobs"] = (200, sync_run("completed", "success")[1])
    later(page, 61)
    expect(headline(page)).to_have_text("Her şey yolunda")


def test_solved_problem_leaves_the_side_column(app):
    page, world = app
    page.set_viewport_size({"width": 1280, "height": 800})
    run, jobs = sync_run("completed", "failure")
    answers = {"sync.yml/runs": (200, {"workflow_runs": [run]}), "/runs/77/jobs": (200, jobs)}
    relay_answers(page, world, answers)
    open_system(page)
    side = page.locator("#yolda-sistem")
    expect(side).to_contain_text("Son senkron başarısız")
    page.keyboard.press("Escape")
    expect(side).to_contain_text("Son senkron başarısız")
    answers["/runs/77/jobs"] = (200, sync_run("completed", "success")[1])
    for _ in range(8):
        later(page, 60)
    expect(side).not_to_contain_text("Son senkron başarısız")


# ---------------------------------------------------------------- tek cümlelik durum

@pytest.mark.parametrize("unread", ["/", "/actions"])  # aracı hiç yok; aracı var, GitHub'a ulaşamıyor
def test_status_that_was_not_read_is_never_called_fine(app, unread):
    page, world = app
    answers = {unread: "beklet"}
    held = relay_answers(page, world, answers)
    open_system(page)
    expect(headline(page)).to_have_text("Kontrol ediliyor…")
    answers[unread] = "kes"
    for route in held:
        route.abort()
    expect(headline(page)).to_have_text("Bağlantıda sorun var")
    expect(page.locator("#sis-ozet h2, #sis-ozet h3")).to_have_count(1)  # birkaç istek okunamadı, bir kez söylenir
    answers.clear()
    page.locator("#sis-ozet").get_by_role("button", name="Yeniden dene").click()
    expect(headline(page)).to_have_text("Her şey yolunda")


def test_backup_that_stopped_long_ago_reaches_the_sentence(app):
    page, world = app
    old = {"id": 5, "status": "completed", "conclusion": "success", "html_url": "https://github.com/x",
           "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"}
    relay_answers(page, world, {"backup.yml/runs": (200, {"workflow_runs": [old]})})
    open_system(page)
    expect(headline(page)).to_have_text("Yedek uzun süredir alınmadı")
    page.locator("#sis-ozet").get_by_role("button", name="Yedek al").click()
    expect(headline(page)).to_have_text("Yedek başlatıldı")


def test_failed_login_is_not_repeated_as_a_failed_sync(app):
    page, world = app
    problem_login(page, world)
    run, jobs = sync_run("completed", "failure")
    relay_answers(page, world, {"sync.yml/runs": (200, {"workflow_runs": [run]}), "/runs/77/jobs": (200, jobs)})
    page.locator("#btn-refresh").click()
    open_system(page)
    expect(page.locator("#sis-sync")).to_contain_text("başarısız")
    expect(page.locator("#sis-ozet h2, #sis-ozet h3")).to_have_text(["Quietvox'a girilemiyor"])


def test_system_screen_opens_with_one_sentence_and_hidden_details(app):
    page, _ = app
    screen = open_system(page)
    expect(headline(page)).to_have_text("Her şey yolunda")
    expect(page.locator("#sis-ozet")).to_contain_text("bekleyen iş yok")
    expect(page.locator("#view-title")).to_have_text("Sistem")
    expect(screen.locator(".sys-row").first).to_be_hidden()
    screen.locator("summary", has_text="Ayrıntılar").click()
    for name in ("Sipariş verisi", "Senkron", "Sağlık kontrolü", "Yedek", "Bekçi"):
        expect(screen.locator(".sys-row", has_text=name)).to_be_visible()
    for name in ("Şimdi senkronla", "Sağlık kontrolü yap", "Yedek al"):
        expect(screen.get_by_role("button", name=name)).to_be_visible()
    later(page, 301)  # ekran kendiliğinden yenilense de açılan ayrıntı kapanmaz
    expect(screen.locator(".sys-row", has_text="Bekçi")).to_be_visible()
    page.keyboard.press("Escape")
    expect(card(page, 1)).to_be_visible()


def test_system_screen_follows_an_action_until_it_is_done(app):
    page, world = app
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Gönderildi")
    open_system(page)
    expect(page.locator("#sis-ozet")).to_contain_text("1 iş yolda")
    world.finish("success")
    later(page, 13)
    expect(row(page, 1)).to_contain_text("Quietvox'ta doğrulandı")
    world.deliveries[0]["status"] = "delivered"
    later(page, 46)
    expect(row(page, 1)).to_have_count(0)
    expect(page.locator("#sis-ozet")).to_contain_text("bekleyen iş yok")


def problem_login(page, world):
    world.data = lambda: {**World.data(world), "status": "login_failed"}


def problem_backup(page, world):
    world.data = lambda: {**World.data(world), "auth_backup": True}


def problem_old(page, world):
    data_stamped(world, -3 * 3600)
    world.dispatch_status = 500  # kendiliğinden yenileme de başlatılamıyor


@pytest.mark.parametrize("problem, sentence, button, opens", [
    (problem_login, "Quietvox'a girilemiyor", "Yeni şifreyi gir", "Yeni Quietvox şifresi"),
    (problem_backup, "Yedek şifre kullanılıyor", "Yeni şifreyi gir", "Yeni Quietvox şifresi"),
    (problem_old, "Veri eski", "Yenile", None)])
def test_problem_is_said_once_with_its_solution_beside_it(app, problem, sentence, button, opens):
    page, world = app
    problem(page, world)
    page.locator("#btn-refresh").click()
    expect(page.locator("#banners .banner")).to_have_count(1)
    open_system(page)
    expect(headline(page)).to_have_text(sentence)
    expect(page.locator("#banners .banner")).to_have_count(0)  # üstteki bant aynı şeyi yinelemez
    page.locator("#sis-ozet").get_by_role("button", name=button).click()
    if opens:
        field = page.locator("#dlg").get_by_placeholder(opens)
        expect(field).to_be_visible()
        expect(field).to_be_focused()
        page.keyboard.press("Escape")
    page.locator("#ekran-geri").click()
    expect(page.locator("#banners .banner")).to_have_count(1)


def test_refused_password_is_named_and_its_form_is_open(app):
    page, world = app
    world.password = "degisti-000000"
    send(page, 1)
    expect(card(page, 1)).to_contain_text("uygulama şifresi kabul edilmedi")
    page.keyboard.press("Escape")
    open_system(page)
    expect(headline(page)).to_have_text("Uygulama şifresi kabul edilmedi")
    page.locator("#sis-ozet").get_by_role("button", name="Telefonu bağla").click()
    dlg = page.locator("#dlg")
    world.password = "yeni-sifre-00000"
    dlg.get_by_placeholder("Uygulama şifresi").fill(world.password)
    dlg.get_by_role("button", name="Bağlan ve dene").click()
    expect(row(page, 1)).to_contain_text("sonucu bekleniyor")
    expect(headline(page)).to_have_text("Her şey yolunda")


def test_side_column_button_opens_the_system_screen(app):
    page, _ = app
    page.set_viewport_size({"width": 1280, "height": 800})
    page.locator("#yolda-sistem").click()
    expect(page.locator("#ekran-sistem")).to_be_visible()
    expect(headline(page)).to_have_text("Her şey yolunda")


GUIDE = "https://github.com/burakkayadev/qv-takip-b5d52d35/blob/main/dis-kontrol/KURULUM.md"
KEY_PROBLEM = "Bağlantı izni yenilenmeli"


def guard_says(**changes):
    now = int(time.time() * 1000)
    return 200, {"sonKontrol": now, "sonSaglam": now, "uyari": False, "anahtarUyari": 0, "onarim": None, **changes}


@pytest.mark.parametrize("answers, sentence", [
    ({"/durum": guard_says(anahtarUyari=1)}, KEY_PROBLEM),
    ({"/durum": guard_says(anahtarUyari=1), "/actions": (502, {})}, KEY_PROBLEM),
    ({"/durum": guard_says(sonKontrol=1)}, "Otomatik kontrol çalışmıyor")])
def test_problem_solved_on_the_computer_opens_the_guide(app, answers, sentence):
    page, world = app
    page.evaluate("window.open = (url) => { window.acilan = url; }")
    relay_answers(page, world, answers)
    open_system(page)
    expect(headline(page)).to_have_text(sentence)
    expect(page.locator("#sis-ozet h2, #sis-ozet h3")).to_have_count(1)  # aynı kök bir kez söylenir
    page.locator("#sis-ozet").get_by_role("button", name="Adımları aç").click()
    assert page.evaluate("window.acilan") == GUIDE


def test_action_waits_for_the_renewed_key_and_says_so_plainly(app):
    page, world = app
    answers = {"/actions": (502, {})}
    relay_answers(page, world, answers)
    send(page, 1)
    expect(card(page, 1)).to_contain_text("Sırada: bağlantı izni yenilenmeli")
    expect(page.locator("#toast")).to_contain_text("bağlantı izni yenilenmeli. İşlem sırada bekliyor.")
    for text in ("GitHub", "aracı", "yeniden denenecek"):
        expect(card(page, 1)).not_to_contain_text(text)
        expect(page.locator("#banners")).not_to_contain_text(text)
    open_system(page)
    expect(headline(page)).to_have_text(KEY_PROBLEM)
    expect(page.locator("#sis-ozet")).to_contain_text("1 iş sırada bekliyor.")
    answers.clear()  # anahtar yenilendi: sıradaki iş kendiliğinden gider
    later(page, 61)
    expect(row(page, 1)).to_contain_text("sonucu bekleniyor")
    later(page, 61)
    expect(headline(page)).to_have_text("Her şey yolunda")


def test_guide_answers_the_sentences_that_open_it():
    guide = ROOT / "dis-kontrol" / "KURULUM.md"
    if not guide.exists():
        pytest.skip("kurulum kılavuzu bu kopyada yok")
    text = guide.read_text(encoding="utf-8")
    for sentence in (KEY_PROBLEM, "Otomatik kontrol çalışmıyor"):
        assert f'**"{sentence}":**' in text
        assert sentence in (ROOT / "index.html").read_text(encoding="utf-8")


# ---------------------------------------------------------------- ayarlar

def test_settings_are_grouped_and_what_needs_attention_comes_first(app):
    page, _ = app
    groups = page.locator("#dlg .ayar-grup > h3")
    click_id(page, "btn-settings")
    expect(groups).to_have_text(["Görünüm", "Bağlantı ve şifre", "Bildirimler", "Hakkında"])
    expect(page.locator("#dlg input:visible")).to_have_count(0)  # formlar dokununca açılır
    page.keyboard.press("Escape")
    disconnect(page)
    click_id(page, "btn-settings")
    expect(groups.first).to_have_text("Bağlantı ve şifre")
    expect(page.locator("#dlg").get_by_placeholder("Uygulama şifresi")).to_be_visible()


def test_theme_and_font_size_are_changed_and_kept_from_settings(app):
    page, _ = app
    click_id(page, "btn-settings")
    page.locator("#dlg").get_by_role("button", name="Gece Teması").click()
    page.locator("#dlg").get_by_role("button", name="Çok büyük yazı").click()
    expect(page.locator("#dlg").get_by_role("button", name="Gündüz Teması")).to_be_visible()
    page.reload()
    page.wait_for_selector("#list .card")
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "dark"
    assert page.evaluate("getComputedStyle(document.documentElement).fontSize") == "20px"


def test_settings_give_the_guide_when_the_key_does_not_work(app):
    page, world = app
    page.evaluate("window.nacl = { box: Object.assign(() => {}, { keyPair: () => {} }) }")
    relay_answers(page, world, {"/actions": (502, {})})
    click_id(page, "btn-settings")
    dlg = page.locator("#dlg")
    dlg.locator("summary", has_text="Quietvox şifresi").click()
    dlg.get_by_placeholder("Yeni Quietvox şifresi").fill("deneme-yeni-sifre")
    dlg.get_by_role("button", name="Kaydet ve Dene").click()
    expect(dlg.locator(".pw-status", has_text="Kaydedilemedi: bağlantı izni")).to_be_visible()
    dlg.locator("summary", has_text="Telefon Bağlantısı").click()
    dlg.get_by_placeholder("Uygulama şifresi").fill(PASSWORD)
    dlg.get_by_role("button", name="Bağlan ve dene").click()
    expect(dlg.locator(".pw-status", has_text="Şifre doğru, ama bağlantı izni yenilenmeli")).to_be_visible()
    links = dlg.get_by_role("link", name="Adımları aç")
    expect(links).to_have_count(2)
    for link in links.all():
        expect(link).to_have_attribute("href", GUIDE)


def test_new_phone_is_told_about_the_address_and_continues_where_it_was(new_phone):
    page, world = new_phone
    action_button(page, 1).click()
    dlg = page.locator("#dlg")
    dlg.locator("label", has_text="Kime bırakıldı?").locator("input").fill("Ahmet Bey")
    dlg.get_by_role("button", name="Telefonu bağla").click()
    expect(dlg).to_contain_text("Kurulumda aldığınız adresi ve uygulama şifresini bir kez girin.")
    dlg.get_by_placeholder("Uygulama şifresi").fill(PASSWORD)
    dlg.get_by_role("button", name="Bağlan ve dene").click()
    expect(dlg).to_contain_text("Önce adresi yapıştırın.")
    address = dlg.locator('input[type="url"]')
    expect(address).to_be_focused()
    address.fill(RELAY)
    dlg.get_by_role("button", name="Bağlan ve dene").click()
    expect(page.locator("#toast")).to_contain_text("Telefon bağlandı")
    expect(dlg.locator("h2")).to_have_text("Deneme Oteli 01 hazır mı?")
    expect(dlg.locator("label", has_text="Kime bırakıldı?").locator("input")).to_have_value("Ahmet Bey")
    assert world.dispatches == []  # onaylanmadan gönderilmez
    dlg.get_by_role("button", name="Onayla ve gönder").click()
    expect(card(page, 1)).to_contain_text("Gönderildi")
    # Adres, bağlı telefonda açıklamanın söylediği yerde yazar
    click_id(page, "btn-settings")
    dlg.locator("summary", has_text="Telefon Bağlantısı").click()
    expect(dlg.locator('input[type="url"]')).to_have_value(RELAY)


@pytest.mark.parametrize("status, said", [("delivered", "Quietvox'ta zaten tamam"), ("cancelled", "iptal ya da kayıp")])
def test_order_finished_while_connecting_is_said_instead_of_asked(new_phone, status, said):
    page, world = new_phone
    action_button(page, 1).click()
    dlg = page.locator("#dlg")
    dlg.get_by_role("button", name="Telefonu bağla").click()
    world.deliveries[0]["status"] = status
    click_id(page, "btn-refresh")
    expect(card(page, 1)).to_have_count(0)
    dlg.locator('input[type="url"]').fill(RELAY)
    dlg.get_by_placeholder("Uygulama şifresi").fill(PASSWORD)
    dlg.get_by_role("button", name="Bağlan ve dene").click()
    expect(page.locator("#toast")).to_contain_text("Telefon bağlandı")
    expect(page.locator("#toast")).to_contain_text(said)
    expect(dlg).to_be_hidden()
    assert actions(world) == []


def test_connection_result_does_not_close_another_window(new_phone):
    page, world = new_phone
    held = relay_answers(page, world, {"/actions/workflows/action.yml": "beklet"})
    click_id(page, "btn-settings")
    dlg = page.locator("#dlg")
    dlg.locator('input[type="url"]').fill(RELAY)
    dlg.get_by_placeholder("Uygulama şifresi").fill(PASSWORD)
    dlg.get_by_role("button", name="Bağlan ve dene").click()
    expect(dlg).to_contain_text("Deneniyor")
    page.keyboard.press("Escape")
    action_button(page, 1).click()
    expect(dlg).to_contain_text("Deneme Oteli 01")
    world.reply(held[0], 200, {"state": "active"})
    expect(page.locator("#toast")).to_contain_text("Telefon bağlandı")
    expect(dlg).to_be_visible()
    expect(dlg).to_contain_text("Deneme Oteli 01")


def test_setup_guide_names_what_the_app_shows(new_phone):
    guide = ROOT / "dis-kontrol" / "KURULUM.md"
    if not guide.exists():
        pytest.skip("kurulum kılavuzu bu kopyada yok")
    page, _ = new_phone
    step = re.search(r"Menü → (.+?) → (.+?)\*\*", guide.read_text(encoding="utf-8"))
    page.locator("#btn-menu").click()
    page.locator("#drawer").get_by_role("button", name=step[1]).click()
    expect(page.locator("#dlg summary", has_text=step[2])).to_be_visible()
    assert f"Menü > {step[1]} > {step[2]}" in (ROOT / "dis-kontrol" / "Code.gs").read_text(encoding="utf-8")


# ---------------------------------------------------------------- PIN kilidi

@pytest.fixture
def locked(site, browser):
    """Kilitli telefon; PIN 135790, gece teması seçilmiş."""
    ctx = browser.new_context(viewport={"width": 375, "height": 812}, service_workers="block")
    sha = hashlib.sha256(b"qv-pin-v1:135790").hexdigest()
    ctx.add_init_script("localStorage.setItem('qv.pin.custom.v1', JSON.stringify({ sha: '%s', fb: 'x' }));"
                        "localStorage.setItem('qv.theme.v1', '\"dark\"');" % sha)
    ctx.route(lambda url: not url.startswith("http://127.0.0.1"), lambda r: r.abort())
    ctx.route("**/data.json*", World().on_data)
    page = ctx.new_page()
    page.clock.install()
    page.goto(site)
    yield page
    ctx.close()


def type_pin(page, pin):
    for digit in pin:
        page.get_by_role("button", name=digit, exact=True).click()


def test_wrong_pin_is_said_plainly_and_five_of_them_lock_the_keys(locked):
    page = locked
    lock = page.locator("#pinLock")
    type_pin(page, "000000")
    expect(lock).to_contain_text("Yanlış PIN. Tekrar deneyin")
    for _ in range(3):
        type_pin(page, "000000")
    expect(lock).to_contain_text("1 hakkınız kaldı")
    type_pin(page, "000000")
    expect(lock).to_contain_text("Çok fazla yanlış deneme")
    expect(page.get_by_role("button", name="1", exact=True)).to_be_disabled()
    page.reload()  # sayfayı yenilemek beklemeyi sıfırlamaz
    expect(lock).to_contain_text("sn bekleyin")
    page.clock.run_for(31000)
    type_pin(page, "135790")
    expect(lock).to_have_count(0)
    expect(card(page, 1)).to_be_visible()


def test_pin_screen_uses_the_chosen_theme_and_has_large_keys(locked):
    page = locked
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "dark"
    body, lock = page.evaluate("[document.body, document.getElementById('pinLock')].map(e => getComputedStyle(e).backgroundColor)")
    assert body == lock
    for key in page.locator("#pinLock .pl-key").all():
        box = key.bounding_box()
        assert box["width"] >= 60 and box["height"] >= 60


def test_forgotten_pin_on_an_unconnected_phone_asks_for_the_key_by_name(locked):
    page = locked
    asked = []
    page.context.route("https://api.github.com/**", lambda route: (asked.append(route.request.url), route.fulfill(
        status=200, headers={"access-control-allow-origin": "*", "access-control-allow-headers": "*"},
        content_type="application/json", body=json.dumps({"permissions": {"push": True}}))))
    lock = page.locator("#pinLock")
    lock.get_by_role("button", name="unuttum").click()
    expect(lock).to_contain_text("Bu telefon bağlı olmadığı için uygulama şifresi burada geçmez")
    expect(lock.get_by_role("link", name="Anahtar nasıl alınır?")).to_have_attribute("href", GUIDE)
    save = lock.get_by_role("button", name="Doğrula")
    save.click()
    expect(lock.locator(".pl-msg")).to_have_text("GitHub anahtarını yazın.")
    lock.locator("input").nth(0).fill("uygulama-sifrem-123")
    lock.locator("input").nth(1).fill("112233")
    save.click()
    expect(lock.locator(".pl-msg")).to_contain_text("GitHub anahtarı değil")
    assert asked == []  # uygulama şifresi GitHub'a gönderilmez
    lock.locator("input").nth(0).fill("github_pat_deneme")
    save.click()
    expect(lock).to_have_count(0)
    expect(card(page, 1)).to_be_visible()


def recover_pin(page, on_check):
    """Bağlı telefonda "PIN'i unuttum"u doldurup doğrulamayı başlatır."""
    page.context.route(RELAY_URL, on_check)
    page.evaluate("([a, s]) => localStorage.setItem('qv.araci.v1', JSON.stringify({ adres: a, sifre: s }))", [RELAY, PASSWORD])
    lock = page.locator("#pinLock")
    lock.get_by_role("button", name="unuttum").click()
    lock.locator("input").nth(0).fill(PASSWORD)
    lock.locator("input").nth(1).fill("246802")
    lock.get_by_role("button", name="Doğrula").click()
    return lock


def test_late_answer_after_leaving_the_pin_page_changes_nothing(locked):
    """Yanıt beklerken geri dönüp PIN'le açınca geç gelen yanıt PIN'i değiştiriyor, uygulamayı ikinci kez başlatıyordu."""
    page = locked
    held = []
    lock = recover_pin(page, held.append)
    expect(lock).to_contain_text("Doğrulanıyor")
    page.keyboard.press("Escape")
    type_pin(page, "135790")
    expect(lock).to_have_count(0)
    expect(card(page, 1)).to_be_visible()
    before = page.evaluate("localStorage.getItem('qv.pin.custom.v1')")
    World().on_relay(held[0])
    page.wait_for_timeout(300)
    assert page.evaluate("localStorage.getItem('qv.pin.custom.v1')") == before
    page.locator("#btn-filters").click()
    expect(page.locator("#filter-panel")).to_be_visible()  # iki kez başlasaydı açılıp hemen kapanırdı


def test_pin_that_could_not_be_stored_is_not_called_saved(locked):
    page = locked
    page.evaluate("""() => { const yaz = Storage.prototype.setItem;
      Storage.prototype.setItem = function (k, v) { if (k === 'qv.pin.custom.v1') throw new Error('dolu'); return yaz.call(this, k, v); }; }""")
    lock = recover_pin(page, World().on_relay)
    expect(lock.locator(".pl-msg")).to_have_text("Telefonda yer yok; PIN değiştirilemedi.")


def test_back_button_returns_from_the_forgotten_pin_page_to_the_keys(locked):
    page = locked
    lock = page.locator("#pinLock")
    for _ in range(2):  # ikinci kez de çalışır
        lock.get_by_role("button", name="unuttum").click()
        expect(lock.locator("input")).to_have_count(2)
        page.keyboard.press("Escape")
        expect(lock.locator("input")).to_have_count(0)
        expect(page.get_by_role("button", name="1", exact=True)).to_be_visible()
    type_pin(page, "135790")
    expect(lock).to_have_count(0)


def test_forgotten_pin_on_a_connected_phone_asks_for_the_app_password(locked):
    page = locked
    page.context.route(RELAY_URL, World().on_relay)
    page.evaluate("a => localStorage.setItem('qv.araci.v1', JSON.stringify({ adres: a, sifre: 'x' }))", RELAY)
    lock = page.locator("#pinLock")
    lock.get_by_role("button", name="unuttum").click()
    expect(lock).to_contain_text("Uygulama şifresini yazın ve yeni 6 haneli")
    expect(lock.get_by_role("link")).to_have_count(0)
    save = lock.get_by_role("button", name="Doğrula")
    save.click()
    expect(lock.locator(".pl-msg")).to_have_text("Uygulama şifresini yazın.")
    lock.locator("input").nth(1).fill("112233")
    for password, answer in (("yanlis-sifre-000", "Şifre yanlış."), (PASSWORD, None)):
        lock.locator("input").nth(0).fill(password)
        save.click()
        if answer:
            expect(lock.locator(".pl-msg")).to_have_text(answer)
    expect(lock).to_have_count(0)
