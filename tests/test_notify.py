"""notify_mail.py için testler (kurgusal veri; e-posta gönderilmez)."""
import re
import traceback
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

import pytest

import notify_mail

DATA = {
    "deliveries": [{"id": "2000000001", "date": "2026-11-16", "location_name": "Demo Otel",
                    "waybill": {"client": "Örnek Travel", "tour_end": "2026-11-20"},
                    "dr_form": {"qv_booking_id": "2000000001", "clients": "20",
                                "equipment": [{"item": "QV9 RX EU(QV9.1)", "quantity": "20"},
                                              {"item": "QV9 TX EU(QV9.2)", "quantity": "1"},
                                              {"item": "Lanyards", "quantity": "VIKING Lanyards"}]}}],
    "returns": [{"id": "2000000001", "date": "2026-11-21", "dr_form": {"qv_booking_id": "2000000001"}}],
}
PRINTED = datetime(2026, 11, 15, 9, 30, tzinfo=timezone.utc)


def test_parse_orders_validates_and_dedupes():
    text = "2000000001:2026-11-16, kötü, 2000000001:2026-11-16,123:2026-11-16,2000000002:2026-13-01x"
    assert notify_mail.parse_orders(text) == [("2000000001", "2026-11-16")]


def test_each_day_of_a_split_delivery_is_its_own_row():
    """Aynı numaranın iki günü birlikte basılınca e-posta tek sipariş yazıyor, ikinci gün kayboluyordu."""
    days = ("2026-12-24", "2026-12-26")
    data = {"deliveries": [{"id": no, "date": day, "location_name": "Demo Otel", "dr_form": {"qv_booking_id": "2000300030"}}
                           for no, day in zip(("2000300030", "2000300030_2026-12-26"), days)],
            "returns": [{"id": no, "date": day, "dr_form": {"qv_booking_id": "2000300030"}}
                        for no, day in (("2000300030", "2026-12-25"), ("2000300030_2026-12-27", "2026-12-27"))]}
    orders = notify_mail.parse_orders(",".join(f"2000300030:{day}" for day in days))
    rows = notify_mail.build_rows(orders, data, PRINTED)

    assert [(row[0], row[5], row[6]) for row in rows] == [("2000300030", "24.12.2026", "25.12.2026"),
                                                          ("2000300030", "26.12.2026", "27.12.2026")]
    assert notify_mail.build_text(rows).startswith("2 siparişin ")


def test_return_of_an_earlier_day_is_not_shown_for_a_later_delivery():
    """24.12 ve 26.12 teslimatlarından yalnızca ilkinin iadesi (25.12) listedeyken ikinci satır da 25.12 yazıyordu."""
    def order(day, **extra):
        return {"id": "2000300030", "date": day, "dr_form": {"qv_booking_id": "2000300030"}, **extra}
    late = order("2026-12-26", waybill={"tour_end": "2026-12-28"})
    data = {"deliveries": [order("2026-12-24"), late], "returns": [order("2026-12-25")]}
    rows = notify_mail.build_rows([("2000300030", "2026-12-24"), ("2000300030", "2026-12-26")], data, PRINTED)
    assert [row[6] for row in rows] == ["25.12.2026", "28.12.2026"]

    # Kâğıt basıldıktan sonra teslimat ve iadesi birlikte öne alındı: satır yeni günleri yazar
    moved = {"deliveries": [order("2026-12-20")], "returns": [order("2026-12-21")]}
    row = notify_mail.build_rows([("2000300030", "2026-12-24")], moved, PRINTED)[0]
    assert (row[5], row[6]) == ("20.12.2026", "21.12.2026")


def test_rows_contain_hotel_agency_pax_equipment_dates_and_time():
    rows = notify_mail.build_rows([("2000000001", "2026-11-16"), ("2000000099", "2026-11-17")], DATA, PRINTED)

    assert rows[0] == ["2000000001", "Demo Otel", "Örnek Travel", "20", "RX 20, TX 1 (3 kalem)",
                       "16.11.2026", "21.11.2026", "15.11.2026 12:30"]
    assert rows[1][0] == "2000000099" and rows[1][1] == "—" and rows[1][5] == "17.11.2026"


def test_message_subject_and_bodies():
    rows = notify_mail.build_rows([("2000000001", "2026-11-16")], DATA, PRINTED)
    message = notify_mail.build_message(rows, "gonderen@example.com", ["a@example.com", "b@example.com"])

    assert message["Subject"] == "Quietvox Siparis Kagidi Basildi"
    assert message["From"] == "Quietvox Takip Sistemi <gonderen@example.com>"
    assert message["Reply-To"] == "gonderen@example.com"
    assert message["Message-ID"] and "@gmail.com>" in message["Message-ID"]
    assert message["Date"]
    assert message["Precedence"] is None
    assert message["To"] == "a@example.com, b@example.com"
    html = message.get_body(("html",)).get_content()
    plain = message.get_body(("plain",)).get_content()
    assert "<table" in html and "Demo Otel" in html and "Demo Otel" in plain
    # Zaten Teslim Edildi olan sipariş için hiçbir işlem başlamaz: e-posta yalnızca baskıyı bildirir
    for body in (html, plain):
        assert "1 siparişin büyük kâğıdı basıldı" in body
        assert not re.search(r"Delivered|Teslim Edildi|işlem|form|belge|irsaliye", body, re.I)


def test_html_escapes_values():
    html = notify_mail.build_html([["1", "<b>x</b>", "", "", "", "", "", ""]])
    assert "&lt;b&gt;x&lt;/b&gt;" in html and "<b>x</b>" not in html


def test_main_without_smtp_secrets_does_not_send(monkeypatch, capsys):
    monkeypatch.setenv("ORDERS", "2000000001:2026-11-16")
    for name in ("MAIL_TO", "SMTP_USER", "SMTP_PASS"):
        monkeypatch.delenv(name, raising=False)

    def fail(*args):
        raise AssertionError("gönderilmemeli")

    monkeypatch.setattr(notify_mail, "send", fail)

    assert notify_mail.main() == 0
    assert "gönderilmedi" in capsys.readouterr().out


def test_main_sends_to_all_recipients(monkeypatch):
    sent = {}
    monkeypatch.setenv("ORDERS", "2000000001:2026-11-16")
    monkeypatch.setenv("MAIL_TO", "a@example.com, b@example.com")
    monkeypatch.setenv("SMTP_USER", "gonderen@example.com")
    monkeypatch.setenv("SMTP_PASS", "uygulama-sifresi")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_PORT", raising=False)
    monkeypatch.setattr(notify_mail, "send", lambda msg, host, port, user, pw: sent.update(msg=msg, host=host, port=port))

    assert notify_mail.main() == 0
    assert sent["host"] == "smtp.gmail.com" and sent["port"] == 465
    assert sent["msg"]["To"] == "a@example.com, b@example.com"


def test_refused_addresses_do_not_reach_the_public_log(monkeypatch):
    """Bütün alıcılar reddedilince smtplib'in hatası adresleri yazar; iş akışı günlüğü herkese açık."""
    class Refusing:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def starttls(self, **kwargs): pass
        def login(self, user, password): pass
        def send_message(self, message):
            raise notify_mail.smtplib.SMTPRecipientsRefused({"a@ornek.test": (550, b"yok"), "b@ornek.test": (550, b"yok")})

    monkeypatch.setattr(notify_mail.smtplib, "SMTP_SSL", Refusing)
    monkeypatch.setattr(notify_mail.smtplib, "SMTP", Refusing)
    for port in (465, 587):
        with pytest.raises(RuntimeError) as caught:
            notify_mail.send(EmailMessage(), "sunucu", port, "u", "p")
        shown = "".join(traceback.format_exception(caught.value))
        assert "2 alıcı adresi kabul edilmedi" in shown and "@" not in shown

def test_send_update_notification_subject_and_body(monkeypatch, tmp_path):
    vfile = tmp_path / "version.json"
    vfile.write_text('{"version": "4.0.0", "build": 77, "commit": "abc1234", "updated_at": "2026-11-15T18:30:00Z"}',
                     encoding="utf-8")
    sent = {}
    env = {
        "MAIL_TO": "a@example.com, b@example.com",
        "SMTP_USER": "gonderen@example.com",
        "SMTP_PASS": "uygulama-sifresi",
        "COMMIT_MESSAGE": "fix: toplu Hazırlandı senkronizasyonu ve otomatik e-posta",
        "APP_URL": "https://burakkayadev.github.io/qv-takip-b5d52d35/",
    }
    monkeypatch.setattr(notify_mail, "send", lambda msg, host, port, user, pw: sent.update(msg=msg, host=host, port=port))

    assert notify_mail.send_update_notification(env, version_path=vfile) is True
    msg = sent["msg"]
    assert msg["Subject"] == "Quietvox Uygulama Guncellemesi Yayinlandi"
    assert msg["From"] == "Quietvox Takip Sistemi <gonderen@example.com>"
    assert msg["Reply-To"] == "gonderen@example.com"
    assert msg["To"] == "a@example.com, b@example.com"
    plain = msg.get_body(("plain",)).get_content()
    html = msg.get_body(("html",)).get_content()
    assert "Build #77" in plain and "fix: toplu Hazırlandı" in plain
    assert "https://burakkayadev.github.io/qv-takip-b5d52d35/" in plain
    assert "Build #77" in html and "https://burakkayadev.github.io/qv-takip-b5d52d35/" in html


def test_send_health_report_ok_and_warn(monkeypatch):
    sent = []
    monkeypatch.setattr(notify_mail, "send", lambda msg, host, port, user, pw: sent.append(msg))
    env = {"MAIL_TO": "a@example.com, b@hotmail.com", "SMTP_USER": "gonderen@example.com", "SMTP_PASS": "x"}

    report_ok = {
        "healthy": True,
        "checked_at": "15.11.2026 20:00",
        "checks": [{"name": "Portal Testi", "ok": True, "detail": "Aktif"}],
        "optimizations": ["Örnek öneri"],
        "metrics": {"index_kb": 305.0, "data_kb": 1211.7},
    }
    assert notify_mail.send_health_report(report_ok, env) is True
    assert sent[-1]["Subject"] == "Quietvox Sistem Raporu - Tum Sistemler Aktif"
    assert sent[-1]["From"] == "Quietvox Takip Sistemi <gonderen@example.com>"
    assert sent[-1]["Reply-To"] == "gonderen@example.com"

    report_warn = dict(report_ok, healthy=False)
    assert notify_mail.send_health_report(report_warn, env) is True
    assert sent[-1]["Subject"] == "Quietvox Sistem Uyarisi - Kontrol Gerekiyor"


ROOT = Path(__file__).resolve().parent.parent


def missing_on_screen(words):
    """index.html'de (betikteki kaçışlı tırnaklar dahil) geçmeyen sözler."""
    page = (ROOT / "index.html").read_text(encoding="utf-8").replace("\\'", "'")
    return [word for word in words if word not in page]


def test_words_quoted_in_the_mails_are_on_the_screen(monkeypatch):
    """E-posta kullanıcıyı ekrandaki yazıya yönlendirir: çift tırnaklı her söz uygulamada aynen geçmeli."""
    sent = []
    monkeypatch.setattr(notify_mail, "send", lambda msg, *rest: sent.append(msg.get_body(("plain",)).get_content()))
    env = {"MAIL_TO": "a@example.com", "SMTP_USER": "g@example.com", "SMTP_PASS": "x"}
    assert notify_mail.send_login_alert(PRINTED, env, "https://ornek.test/")
    assert notify_mail.send_action_failure_alert([("2000000001", "neden")], "Hazırlandı", env)

    for mail in sent:
        quoted = re.findall(r'"([^"]+)"', mail)
        assert quoted and missing_on_screen(quoted) == []


def test_names_in_the_readme_are_on_the_screen():
    """README'nin kullanım bölümlerinde kalın yazılan her ad ekrandaki yazının aynısıdır."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for heading in ("### Kullanım", "### Quietvox'a yazma", "### Yazdırma"):
        names = re.findall(r"\*\*(.+?):?\*\*", readme.split("\n" + heading, 1)[1].split("\n### ", 1)[0])
        assert len(names) > 5 and missing_on_screen(names) == [], heading
