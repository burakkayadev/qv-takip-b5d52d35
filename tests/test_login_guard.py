"""Giriş hatası koruması: yedek şifre, siparişleri koruma, saatte en fazla bir alarm e-postası."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

import notify_mail
import scraper

NOW = datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc)
ORDERS = [{"id": "QV-1", "date": "2026-11-26", "waybill": {}, "dr_form": {}, "raw": {}}]


def previous_doc(**extra):
    return {"schema_version": 1, "demo": False, "status": "ok", "status_message": "",
            "generated_at": "2026-11-25T08:00:00Z", "deliveries": list(ORDERS), "returns": [], **extra}


def stub_senders(monkeypatch):
    sent = {"mail": 0, "ntfy": 0}

    def fake_mail(settings, now):
        sent["mail"] += 1
        return True

    def fake_ntfy(*args, **kwargs):
        sent["ntfy"] += 1
        return True

    monkeypatch.setattr(scraper, "send_login_alert", fake_mail)
    monkeypatch.setattr(scraper, "send_ntfy", fake_ntfy)
    return sent


def read(settings):
    return json.loads(settings.output.read_text(encoding="utf-8"))


def test_backup_settings_only_when_backup_differs(settings):
    assert scraper.backup_settings(settings) is None
    same = scraper.load_settings({"QV_USER": "u", "QV_PASS": "abcd1", "QV_PASS_BACKUP": "abcd1"})
    assert scraper.backup_settings(same) is None
    other = scraper.load_settings({"QV_USER": "u", "QV_PASS": "eski-1", "QV_PASS_BACKUP": "yeni-2"})
    backup = scraper.backup_settings(other)
    assert (backup.password, backup.http_pass) == ("yeni-2", "yeni-2")  # HTTP Basic ana şifreyi izliyordu
    separate = scraper.load_settings({"QV_USER": "u", "QV_PASS": "eski-1", "QV_PASS_BACKUP": "yeni-2",
                                      "QV_HTTP_PASS": "kapi-3"})
    assert scraper.backup_settings(separate).http_pass == "kapi-3"


def test_login_alert_due_respects_one_hour():
    assert scraper.login_alert_due(None, NOW)
    assert scraper.login_alert_due({"login_alert_at": "bozuk"}, NOW)
    assert not scraper.login_alert_due({"login_alert_at": "2026-11-25T08:05:00Z"}, NOW)
    assert scraper.login_alert_due({"login_alert_at": "2026-11-25T08:00:00Z"}, NOW)


def test_login_failure_keeps_orders_and_mails_at_most_hourly(settings, monkeypatch):
    sent = stub_senders(monkeypatch)
    settings.output.write_text(json.dumps(previous_doc()), encoding="utf-8")

    assert scraper.handle_login_failure(settings, previous_doc(), NOW) == scraper.EXIT_LOGIN
    first = read(settings)
    assert first["deliveries"] == ORDERS and first["status"] == "login_failed"
    assert first["login_alert_at"] == "2026-11-25T09:00:00Z"
    assert sent == {"mail": 1, "ntfy": 1}

    scraper.handle_login_failure(settings, first, NOW + timedelta(minutes=30))
    second = read(settings)
    assert sent == {"mail": 1, "ntfy": 1}  # 30 dk sonra: e-posta da ntfy de tekrarlanmaz
    assert second["login_alert_at"] == first["login_alert_at"]

    scraper.handle_login_failure(settings, second, NOW + timedelta(minutes=61))
    third = read(settings)
    assert sent["mail"] == 2 and third["deliveries"] == ORDERS
    assert third["login_alert_at"] == "2026-11-25T10:01:00Z"  # yeni zaman kaydedildi: sonraki 1 saat sessiz

    scraper.handle_login_failure(settings, third, NOW + timedelta(minutes=91))
    assert sent["mail"] == 2


def test_unsent_alert_is_retried_next_run(settings, monkeypatch):
    stub_senders(monkeypatch)
    monkeypatch.setattr(scraper, "send_login_alert", lambda s, n: False)  # SMTP tanımlı değil / hata
    scraper.handle_login_failure(settings, previous_doc(), NOW)
    assert "login_alert_at" not in read(settings)


@pytest.mark.parametrize("state, code, status", [
    ("login_failed", scraper.EXIT_LOGIN, "login_failed"),
    ("unreachable", scraper.EXIT_FAILURE, "partial"),
])
def test_reminder_still_goes_out_once_when_the_portal_cannot_be_read(settings, monkeypatch, state, code, status):
    """Şifre bozukken ya da portal kapalıyken "Yarın ... var" bildirimi sessizce kayboluyordu."""
    sent = []
    monkeypatch.setattr(scraper, "send_login_alert", lambda s, now: False)
    monkeypatch.setattr(scraper, "send_ntfy", lambda s, message, **kw: sent.append((message, kw.get("click"))) or True)
    monkeypatch.setattr(scraper, "due_reminder", lambda now, already: "" if "evening" in already else "evening")
    settings = replace(settings, ntfy_topic="kurgusal-konu", reminder=scraper.REMINDER_AUTO)
    yesterday = {"date": "2026-11-24", "kinds": ["morning", "noon", "evening"]}
    order = {**ORDERS[0], "location_name": "Conrad", "status": "confirmed"}
    document = previous_doc(deliveries=[order], reminders_sent=yesterday)

    for _ in range(3):  # sorun sürerken senkron 25 dakikada bir yine çalışır
        assert scraper.finish(settings, document, scraper.Outcome(state, message="Siteye ulaşılamadı.")) == code
        document = read(settings)
        assert document["status"] == status and document["deliveries"] == [order]
        assert document["reminders_sent"] == {"date": "2026-11-25", "kinds": ["evening"]}

    reminders = [entry for entry in sent if "Yarın" in entry[0]]
    assert reminders == [("📦 Yarın 1 Teslimat (Conrad) var.\nListenin son güncellemesi: 25.11 11:00", "?filter=tomorrow")]


@pytest.mark.parametrize("state", ["login_failed", "unreachable"])
def test_no_reminder_without_a_real_list(settings, monkeypatch, state):
    monkeypatch.setattr(scraper, "send_login_alert", lambda s, now: False)
    monkeypatch.setattr(scraper, "due_reminder", lambda now, already: "evening")
    settings = replace(settings, ntfy_topic="kurgusal-konu", reminder=scraper.REMINDER_AUTO)
    for previous in (None, previous_doc(demo=True)):
        sent = []
        monkeypatch.setattr(scraper, "send_ntfy", lambda s, message, **kw: sent.append(message) or True)
        scraper.finish(settings, previous, scraper.Outcome(state))
        assert not [message for message in sent if "Yarın" in message] and "reminders_sent" not in read(settings)


def test_old_list_does_not_accuse_of_returns_it_cannot_know_about():
    """Kesinti günlerce sürünce, liste okunduktan sonra günü gelen iadeler "hâlâ alınmadı" diye bildiriliyordu."""
    returns = [{"date": f"2026-11-{day}", "status": "delivered", "location_name": f"Otel {day}"} for day in (24, 25, 26)]
    document = {"generated_at": "2026-11-25T08:00:00Z", "deliveries": [], "returns": returns}

    def missed(today):
        return [text for text in scraper.reminder_messages("morning", document, today) if text.startswith("⚠️")]
    assert missed(date(2026, 11, 25)) == missed(date(2026, 11, 28)) == [
        "⚠️ Almayı unuttun: 1 iade hâlâ alınmadı (Otel 24)."]
    document["generated_at"] = "2026-11-28T05:00:00Z"
    assert "3 iade" in missed(date(2026, 11, 28))[0]


@pytest.mark.parametrize("state, status", [("login_failed", "login_failed"), ("unreachable", "partial")])
def test_broken_list_does_not_stop_the_status_from_being_written(settings, monkeypatch, state, status):
    """Hatırlatma bozuk listede çökünce durum ve e-posta damgası yazılmıyor, uyarı her senkronda yineleniyordu."""
    sent = stub_senders(monkeypatch)
    monkeypatch.setattr(scraper, "due_reminder", lambda now, already: "evening")
    settings = replace(settings, ntfy_topic="kurgusal-konu", reminder=scraper.REMINDER_AUTO)
    document = previous_doc(deliveries=None)
    for _ in range(2):
        scraper.finish(settings, document, scraper.Outcome(state, message="Siteye ulaşılamadı."))
        document = read(settings)
        assert document["status"] == status
    assert sent == ({"mail": 1, "ntfy": 1} if state == "login_failed" else {"mail": 0, "ntfy": 0})


def test_reminder_mentions_the_list_age_only_when_it_is_old():
    def note(minutes):
        return scraper.stale_note({"generated_at": scraper.utc_stamp(datetime.now(timezone.utc) - timedelta(minutes=minutes))})
    assert note(30) == "" and note(95).startswith("\nListenin son güncellemesi: ")
    assert scraper.stale_note({}) == ""


def test_alert_mail_subject_steps_and_recipients(monkeypatch):
    captured = {}
    monkeypatch.setattr(notify_mail, "send", lambda message, host, port, user, password: captured.update(
        message=message, host=host, port=port))
    env = {"MAIL_TO": "a@example.com, b@example.org", "SMTP_USER": "gonderen@example.com", "SMTP_PASS": "x"}

    assert notify_mail.send_login_alert(NOW, env, "https://ornek.github.io/repo/")
    message = captured["message"]
    assert message["Subject"] == "Quietvox Oturum Uyarisi - Sifre Kontrolu Gerekiyor"
    assert message["From"] == "Quietvox Takip Sistemi <gonderen@example.com>"
    assert message["Reply-To"] == "gonderen@example.com"
    assert message["To"] == "a@example.com, b@example.org"
    text = message.get_body(("plain",)).get_content()
    assert "25.11.2026 12:00" in text and "Kaydet ve Dene" in text and "QV_PASS" in text
    assert "hiçbir sipariş silinmedi" in text
    assert (captured["host"], captured["port"]) == ("smtp.gmail.com", 465)


def test_alert_to_overrides_mail_to_and_missing_smtp_sends_nothing(monkeypatch):
    calls = []
    monkeypatch.setattr(notify_mail, "send", lambda *a: calls.append(a))
    assert not notify_mail.send_login_alert(NOW, {"MAIL_TO": "a@example.com"})
    assert notify_mail.send_login_alert(NOW, {"MAIL_TO": "a@example.com", "ALERT_TO": "c@example.net",
                                             "SMTP_USER": "g@example.com", "SMTP_PASS": "x"})
    assert calls[0][0]["To"] == "c@example.net"
