"""5 kapılı sistem denetiminin testleri (dış ağa ve portala bağlanmaz; yalnızca en sondakiler tarayıcı açar)."""
import asyncio
import functools
import http.server
import json
import re
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from playwright.async_api import async_playwright

import portal_audit
import scraper
import system_check
import ui_gates

NOW = datetime(2026, 11, 19, 18, 0, tzinfo=timezone.utc)


def _run(minutes_ago, conclusion, title="", status="completed"):
    created = (NOW - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")
    return {"createdAt": created, "conclusion": conclusion, "status": status, "displayTitle": title, "url": "u"}


# --- Kapı 1 -------------------------------------------------------------------------------------

def test_freshness_gate_is_red_after_90_minutes_or_when_status_is_not_ok():
    def doc(minutes, status="ok"):
        stamp = (NOW - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")
        return {"generated_at": stamp, "status": status}

    assert system_check.gate_freshness(doc(30), now=NOW)["ok"] is True
    assert system_check.gate_freshness(doc(91), now=NOW)["ok"] is False
    assert system_check.gate_freshness(doc(10, "login_failed"), now=NOW)["ok"] is False
    assert system_check.gate_freshness({"generated_at": "bozuk"}, now=NOW)["ok"] is False
    assert system_check.gate_freshness(None, "HTTP 404", now=NOW)["ok"] is False


def test_freshness_gate_and_the_watchman_agree_on_unread_details():
    """Tek siparişin bozuk belgesi günde 3 uyarı e-postası üretiyordu; bekçi ise aynı veriyi sağlam sayıyordu."""
    code = (system_check.ROOT / "dis-kontrol" / "Code.gs").read_text(encoding="utf-8")
    watchman = re.search(r"veri\.status === 'partial' && /(.+?)/\.test\(veri\.status_message", code).group(1)
    all_read = {spec.key: [] for spec in scraper.CALENDARS}
    results = [(all_read, count) for count in range(8)] + [(all_read, 15), ({**all_read, scraper.CALENDARS[0].key: None}, 1)]
    seen = []
    for calendars, unread in results:
        status, message = scraper._status_for(calendars, unread)
        document = {"generated_at": NOW.isoformat(), "status": status, "status_message": message}
        green = system_check.gate_freshness(document, now=NOW)["ok"]
        assert green is (status == "ok" or bool(re.search(watchman, message))), message
        seen.append(green)
    assert seen == [True] * 6 + [False] * 4


# --- Kapı 2 -------------------------------------------------------------------------------------

def test_sync_failure_is_compensated_only_by_a_later_success():
    runs = [_run(300, "success"), _run(200, "failure"), _run(100, "success")]
    assert system_check.uncompensated(runs, NOW, system_check.sync_covered) == []
    runs = [_run(300, "success"), _run(100, "failure")]  # en son çalıştırma başarısız
    assert len(system_check.uncompensated(runs, NOW, system_check.sync_covered)) == 1


def test_old_cancelled_and_running_runs_are_ignored():
    runs = [_run(60 * 25, "failure"), _run(50, "cancelled"), _run(5, "", status="in_progress")]
    assert system_check.uncompensated(runs, NOW, system_check.sync_covered) == []


def test_action_failure_needs_a_later_success_for_the_same_orders_and_action():
    failed = _run(100, "failure", "returned · 2000221686:2026-11-14 · 2026-11-14")
    same = _run(50, "success", "returned · 2000221582:2026-11-14,2000221686:2026-11-14 · 2026-11-14")
    other = _run(50, "success", "returned · 2000221999:2026-11-14 · 2026-11-14")
    other_kind = _run(50, "success", "delivered · 2000221686:2026-11-14 · 2026-11-14")
    assert system_check.uncompensated([failed, same], NOW, system_check.action_covered) == []
    assert len(system_check.uncompensated([failed, other], NOW, system_check.action_covered)) == 1
    assert len(system_check.uncompensated([failed, other_kind], NOW, system_check.action_covered)) == 1


def test_action_failure_is_compensated_when_data_json_shows_the_orders_done():
    document = {"deliveries": [{"id": "2000221686", "date": "2026-11-14", "status": "returned"},
                               {"id": "2000221700_2026-11-15", "date": "2026-11-15", "status": "delivered"}],
                "returns": [{"id": "2000221686", "date": "2026-11-20", "status": "delivered"}]}

    def covered(title, later=()):
        return system_check.action_covered(_run(100, "failure", title), list(later), document)

    batch = "delivered · 2000221582:2026-11-14,2000221686:2026-11-14 · 2026-11-14"
    assert covered(batch, [_run(50, "success", "delivered · 2000221582:2026-11-14 · 2026-11-14")])
    assert not covered(batch)  # 2000221582 ne yeniden gönderildi ne de data.json'da yapılmış
    assert not covered("returned · 2000221686:2026-11-20 · 2026-11-20")  # iadesi hâlâ alınmamış
    assert covered("delivered · 2000221700:2026-11-15 · 2026-11-15")
    assert not covered("delivered · 2000221700:2026-11-15,2000221700:2026-11-16 · 2026-11-15")  # öteki günü eksik


@pytest.mark.parametrize("status, days, title, expected", [
    ("cancelled", ["25"], "delivered · 2000900001:2026-12-25 · 2026-12-25", True),  # reddedildi, yapılacak iş yok
    ("lost", ["25"], "returned · 2000900001:2026-12-25 · 2026-12-25", True),
    ("duplicated", ["25"], "delivered · 2000900001:2026-12-25 · 2026-12-25", True),
    ("confirmed", ["25"], "delivered · 2000900001:2026-12-25 · 2026-12-25", False),
    ("delivered", ["27"], "delivered · 2000900001:2026-12-25 · 2026-12-25", True),  # günü portalda değişmiş
    ("confirmed", ["27"], "delivered · 2000900001:2026-12-25 · 2026-12-25", False),
    ("delivered", ["25", "30"], "delivered · 2000900001:2026-12-25,2000900001:2026-12-28 · 2026-12-25", True),
    ("delivered", ["25"], "delivered · 2000900001:2026-12-25,2000900001:2026-12-28 · 2026-12-25", False),  # öteki günü yok
    ("delivered", ["25"], "returned · 2000900001:2026-12-25 · 2026-12-25", False),
    ("delivered", [], "delivered · 2000900001:2026-12-25 · 2026-12-25", False),  # belgede hiç yok
])
def test_action_failure_is_closed_when_nothing_is_left_to_do(status, days, title, expected):
    orders = [{"id": "2000900001" if not i else f"2000900001_2026-12-{day}", "date": f"2026-12-{day}", "status": status}
              for i, day in enumerate(days)]
    document = {"deliveries": orders, "returns": orders}
    assert system_check.action_covered(_run(100, "failure", title), [], document) is expected


def test_workflow_gate_uses_the_live_document(monkeypatch):
    """Kapı 2, yayındaki data.json'ı kendisi okur: orada yapılmış görünen sipariş 24 saat kırmızı bırakmaz."""
    title = "delivered · abcdef · 2000900001:2026-12-25,2000900002:2026-12-25 · 2026-12-25"
    failed = {**_run(0, "failure", title), "createdAt": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()}

    def gh(command, **kwargs):
        runs = [failed] if "action.yml" in command else []
        return SimpleNamespace(returncode=0, stdout=json.dumps(runs), stderr="")
    monkeypatch.setattr(system_check.subprocess, "run", gh)

    def healthy(second_status):
        orders = [{"id": "2000900001", "date": "2026-12-25", "status": "delivered"},
                  {"id": "2000900002", "date": "2026-12-25", "status": second_status}]
        monkeypatch.setattr(system_check, "fetch_live_document", lambda url: {"deliveries": orders, "returns": []})
        return system_check.run_gates((2,), "http://localhost/", "", False, False)["healthy"]
    assert healthy("delivered") is True
    assert healthy("confirmed") is False


def test_workflow_gate_reports_uncompensated_failures_and_read_errors():
    def fetch(workflow, limit):
        return [_run(30, "failure", "x")] if workflow == "sync.yml" else []

    def broken(workflow, limit):
        raise RuntimeError("gh yok")

    assert system_check.gate_workflow_runs(NOW, fetch)["ok"] is False
    assert system_check.gate_workflow_runs(NOW, lambda w, n: [_run(30, "success")])["ok"] is True
    assert system_check.gate_workflow_runs(NOW, broken)["ok"] is False


# --- Kapı 3 -------------------------------------------------------------------------------------

def test_targets_are_required_only_while_they_are_in_data_json():
    document = {"deliveries": [{"id": "2000221582"}], "returns": [{"id": "2000221686_2026-11-15"}]}
    assert system_check.targets_in(document) == ["2000221582", "2000221686"]
    assert system_check.targets_in({"deliveries": [], "returns": []}) == []


def test_portal_audit_looks_for_no_order_unless_asked():
    """Kimlik yazılmadan başlatılan denetim, günü geçmiş üç siparişi arayıp 16 Ocak'tan sonra hep kırmızı biterdi."""
    workflow = (system_check.ROOT / ".github" / "workflows" / "portal_audit.yml").read_text(encoding="utf-8")
    assert "AUDIT_IDS: ${{ inputs.ids }}\n" in workflow and not re.search(r"\d{10}", workflow)
    for argv in ([], ["--ids", ""]):
        assert portal_audit.parse_ids(portal_audit.parse_args(argv).ids) == []
    assert portal_audit.problems({"login": "ok", "targets": {}}) == []


def test_portal_mismatch_is_checked_again_with_fresh_data(monkeypatch):
    waits, documents = [], []
    monkeypatch.setattr(system_check.time, "sleep", waits.append)
    monkeypatch.setattr(system_check, "fetch_live_document", lambda url: {"read": len(waits)})

    def check(first_detail):
        waits.clear(), documents.clear()

        def portal(document):
            documents.append(document)
            fresh = document["read"] == 1
            return system_check.gate("Kapı 3", fresh, "" if fresh else first_detail)
        monkeypatch.setattr(system_check, "gate_portal", portal)
        return system_check.run_gates((3,), "http://localhost/", "", False, False)["healthy"]

    assert check("1 sorun: uyuşmazlık: 2000221686") is True
    assert waits == [system_check.RECHECK_WAIT_SECONDS] and documents == [{"read": 0}, {"read": 1}]
    assert check("1 sorun: portal girişi başarısız") is False  # portala boşuna ikinci kez girilmez
    assert waits == []


# --- Kapı 4-5 (ui_gates saf kuralları) --------------------------------------------------------

def _order(oid, day, status, hotel="Otel A", client="Acente A"):
    return {"id": oid, "date": day, "status": status, "location_name": hotel, "waybill": {"client": client}}


def test_expected_counts_match_index_html_rules():
    document = {
        "deliveries": [_order("1", "2026-11-20", "confirmed"), _order("2", "2026-11-19", "delivered"),
                       _order("3", "2026-11-25", "cancelled"), _order("4", "2026-11-10", "confirmed")],
        "returns": [_order("2", "2026-11-21", "delivered"), _order("5", "2026-11-12", "delivered"),
                    _order("6", "2026-11-13", "returned"), _order("7", "2026-11-22", "returned")],
    }
    counts = ui_gates.expected_counts(document, "2026-11-19")
    # verilecek: 1 (bugünden sonra, bekleyen); alınacak: 2 (bugünden sonra, Returned değil)
    # arşiv: 6, 7 (Returned) + 2 (Delivered teslimat) = 3; geciken: 5 (geçmiş, hâlâ Delivered)
    assert counts == {"deliveries": 1, "returns": 1, "archive": 3, "overdue": 1}


def test_expected_filters_count_distinct_hotels_and_agencies():
    document = {"deliveries": [_order("1", "d", "s", "Otel A", "X"), _order("2", "d", "s", "Otel B", "X")],
                "returns": [{"id": "3", "title": "Otel C", "dr_form": {"customer": "Y"}}]}
    assert ui_gates.expected_filters(document) == (3, 2)


def test_hotel_comes_from_the_title_when_the_portal_has_no_place():
    names = [ui_gates.hotel_name({"location_name": place, "title": title}) for place, title in (
        ("Otel A", "Tur X · Otel B"), ("Tur X · N/A", "Tur X · Otel B"), ("", "Otel C"), ("Tur X · N/A", "Tur X · N/A"))]
    assert names == ["Otel A", "Otel B", "Otel C", "Otel belli değil"]


def test_green_badge_only_on_real_status_and_only_with_fresh_data():
    cards = [{"id": "1", "status": "returned", "kind": "return", "verified": True},
             {"id": "2", "status": "delivered", "kind": "return", "verified": True},
             {"id": "3", "status": "delivered", "kind": "delivery", "verified": False}]
    fresh = ui_gates.badge_problems(cards, stale=False, view="archive")
    assert any("'delivered' iken" in p for p in fresh)  # kart 2: Delivered ama "Doğrulandı"
    assert any("rozeti yok" in p for p in fresh)  # kart 3: taze ve Delivered ama rozet eksik
    stale = ui_gates.badge_problems(cards[:1], stale=True, view="archive")
    assert stale and "eskiyken" in stale[0]


def test_data_age_minutes_handles_missing_timezone_and_garbage():
    assert round(ui_gates.data_age_minutes({"generated_at": "2026-11-19T17:30:00"}, NOW)) == 30
    assert ui_gates.data_age_minutes({"generated_at": ""}, NOW) is None


class _Site(http.server.SimpleHTTPRequestHandler):
    """Uygulamanın kendisi, testin verdiği data.json ile."""

    document: dict = {}

    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802
        if not self.path.startswith("/data.json"):
            return super().do_GET()
        body = json.dumps(self.document).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _audit(deliveries):
    """Kapı 4-5'in masaüstü turu, gerçek uygulama ve verilen teslimatlarla; dış adreslere çıkılmaz."""
    handler = type("Site", (_Site,), {"document": {
        "schema_version": 1, "demo": False, "status": "ok", "status_message": "", "returns": [],
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "deliveries": deliveries}})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(handler, directory=str(system_check.ROOT)))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"])
            base = f"http://127.0.0.1:{server.server_address[1]}/"
            return await ui_gates.audit_viewport(browser, base, "Masaüstü", ui_gates.DESKTOP, "", False)
    try:
        result = asyncio.run(run())
    finally:
        server.shutdown()
        server.server_close()
    # Yazı tipi ve karekod adresleri burada bilerek kapalıdır
    closed = (*ui_gates.CDN_HOSTS, "ERR_NAME_NOT_RESOLVED", "net::ERR_FAILED")
    result["gate5"] = [p for p in result["gate5"] if not any(part in p for part in closed)]
    return result


@pytest.mark.parametrize("status, printed", [("delivered", "Büyük=1 sayfa"), (None, "yazdırma denenmedi")])
def test_gates_stay_green_when_nothing_is_left_to_deliver(status, printed):
    """Bekleyen teslim kalmayan günde denetim ilk kartı arayıp düşüyor, günde 3 yanlış uyarı gönderiyordu."""
    today = datetime.now(ui_gates.TZ).date().isoformat()
    result = _audit([_order("2000900001", today, status)] if status else [])
    assert result["gate4"] == [] and result["gate5"] == []
    assert printed in result["notes"][-1]


def test_gate_is_red_when_one_list_shows_no_cards_for_existing_orders(monkeypatch):
    """Verilecekler boş çizilse de öteki listelerin kartları ve doğru sayaçlar denetimi yeşil gösteriyordu."""
    monkeypatch.setattr(ui_gates, "JS_CARDS", "() => document.querySelector('#nav-deliveries[aria-current=\"true\"]') "
                                              f"? [] : ({ui_gates.JS_CARDS})()")
    today = datetime.now(ui_gates.TZ).date().isoformat()
    result = _audit([_order("2000900001", today, "confirmed"), _order("2000900002", today, "delivered")])
    assert result["gate4"] == ["[Masaüstü] [deliveries] listede 0 sipariş kartı var, beklenen 1"]
