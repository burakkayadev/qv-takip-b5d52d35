"""Quietvox'un qv_action.py'nin kullandığı bölümünü taklit eden yerel sahte portal (veriler kurgusal).

Taklit edilenler: jQuery FullCalendar v1 takvimi (gotoDate / clientEvents / removeEvents), fare üzerindeyken
görünen düzenle simgesi, "Edit Order" penceresi, "No, just save changes" SMS sorusu, takvim feed'i ve oturum.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Istanbul")
USER, PASSWORD = "test-kullanici", "test-sifre-123"
STATUS_NAMES = {2: "Delivered", 3: "Lost", 4: "Cancelled", 5: "Confirmed", 6: "Returned", 8: "Duplicated"}
OPTIONS = {5: (5, 2, 4), 2: (2, 6, 3), 3: (3, 2, 6), 4: (4, 5, 2), 6: (6, 2), 8: (8, 2, 6)}
ITEMS = (("QV9.2 : QV9 TX EU", "1"), ("QV9.1 : QV9 RX EU", "32"), ("QV1.38 : Battery AA disposable", "68"))

PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><style>
.fc-event{width:200px;margin:2px;background:#cde}.fc-event a{display:none}.fc-event:hover a{display:inline}
.modal{display:none;position:fixed;top:20px;left:300px;width:700px;background:#fff;border:1px solid}
.modal.in{display:block}#sms{z-index:2;top:80px}</style></head><body><div id="extended_calendar"></div>
<div id="dialog_large" class="modal"><h3></h3><div class="modal-body"></div>
<div class="modal-footer"><button type="button" class="btn-primary">Save</button></div></div>
<div id="sms" class="modal"><button id="yes" type="button">Yes, send sms</button>
<button id="no" type="button">No, just save changes</button></div><script>
const root = document.getElementById('extended_calendar'), dialog = document.getElementById('dialog_large');
const sms = document.getElementById('sms'), status = () => document.querySelector('#Order_status').value;
let events = [], currentId = '', firstStatus = '';
function render() {
  root.innerHTML = '<table class="fc-header"><tr><td>Takvim</td></tr></table>';
  events.forEach((event) => {
    const box = document.createElement('div'); box.className = 'fc-event';
    box.innerHTML = event.title + ' <a class="edit-order" href="#">edit</a>';
    box.querySelector('a').addEventListener('click', (e) => { e.preventDefault(); openDialog(event.id); });
    root.appendChild(box);
  });
}
async function load(year, month) {
  const start = new Date(year, month, 1) / 1000, end = new Date(year, month + 1, 1) / 1000;
  const type = location.pathname.includes('delivery') ? 'delivery' : 'return';
  events = await (await fetch(`/calendar/getContent.html?type=${type}&start=${start}&end=${end}`)).json();
  events.forEach((event) => { event.start = new Date(event.start + 'T00:00:00'); });
  render();
}
function calendar(method, ...args) {
  if (method === 'gotoDate') load(args[0], args[1]);
  if (method === 'clientEvents') return events.slice();
  if (method === 'removeEvents') { events = events.filter((event) => !args[0](event)); render(); }
}
window.jQuery = (selector) => ({length: document.querySelectorAll(selector).length, fullCalendar: calendar});
async function openDialog(id) {
  currentId = id;
  dialog.querySelector('h3').textContent = 'Update Order ' + id;
  dialog.querySelector('.modal-body').innerHTML = await (await fetch('/order/segmentUpdate?pencere=1&id=' + id)).text();
  firstStatus = status(); dialog.classList.add('in');
}
async function save(sendSms) {
  const form = new URLSearchParams(new FormData(document.getElementById('order-form')));
  form.append('sms', sendSms ? '1' : '0'); sms.classList.remove('in');
  const response = await fetch('/order/segmentUpdate?id=' + currentId, {method: 'POST', body: form});
  if (response.ok) dialog.classList.remove('in');
}
dialog.querySelector('.btn-primary').addEventListener('click', () => {
  if (status() === '2' && firstStatus !== '2') sms.classList.add('in'); else save(false);
});
document.getElementById('no').addEventListener('click', () => save(false));
document.getElementById('yes').addEventListener('click', () => save(true));
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') dialog.classList.remove('in'); });
render();
</script></body></html>"""

LOGIN = ('<form method="post" action="/login"><input type="text" name="username">'
         '<input type="password" name="password"><button type="submit">Login</button></form>')


class MockPortal:
    """orders: {kimlik: {"status": kod, "days": [gün, ...], "counts": [satır başına iade adedi]}}"""

    def __init__(self, orders: dict[str, dict[str, Any]]) -> None:
        self.orders = orders
        self.saves: list[tuple[str, int]] = []  # (sipariş, yazılan durum)
        self.sms = 0
        self.logins = 0
        self.sessions: set[str] = set()
        self.closed = False  # site 503 döner
        self.drop_session_after_save = False
        self.stale = ""  # "feed" / "pencere" / "form": yalnızca o okuma kayıttan sonra da Confirmed gösterir
        self.lose_counts = False  # iade adetleri kaydedilmez
        self.lose_answer = False  # ilk kayıt portala işlenir ama yanıtı kaybolur
        self.hang = False  # takvim sayfası hiç yanıt vermez
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        self.server.handle_error = lambda *args: None  # tarayıcının yarıda kestiği bağlantılar
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def form(self, oid: str, read: str = "form") -> str:
        order = {**self.orders[oid], "status": 5} if self.stale == read else self.orders[oid]
        options = "".join(f'<option value="{code}"{" selected" if code == order["status"] else ""}>'
                          f"{STATUS_NAMES[code]}</option>" for code in OPTIONS[order["status"]])
        radios = "".join(f'<input type="radio" id="Order_{name}_1" name="Order[{name}]" value="1">'
                         for name in ("is_self_delivery", "is_self_return"))
        rows = "".join(
            f'<select name="OrderDeviceItem[{i}][device_item_id]"><option selected>{model}</option></select>'
            f'<input type="text" name="OrderDeviceItem[{i}][delivery_count]" value="{delivered}">'
            f'<input type="text" name="OrderDeviceItem[{i}][return_count]" value="{order["counts"][i]}">'
            for i, (model, delivered) in enumerate(ITEMS))
        return (f'<form id="order-form"><input type="hidden" name="Order[id]" value="{oid}">'
                f'<select id="Order_status" name="Order[status]">{options}</select>{radios}{rows}</form>')

    def feed(self, query: dict[str, list[str]]) -> str:
        first, last = (datetime.fromtimestamp(float(query[key][0]), TZ).date().isoformat() for key in ("start", "end"))
        return json.dumps([
            {"id": int(oid), "title": f"Otel {oid}", "start": day,
             "status": 5 if self.stale == "feed" else order["status"]}
            for oid, order in self.orders.items() for day in order["days"] if first <= day < last])

    def save(self, oid: str, form: dict[str, list[str]]) -> None:
        order = self.orders[oid]
        order["status"] = int(form["Order[status]"][0])
        if not self.lose_counts:
            order["counts"] = [form[f"OrderDeviceItem[{i}][return_count]"][0] for i in range(len(ITEMS))]
        self.saves.append((oid, order["status"]))
        self.sms += int(form["sms"][0])
        if self.drop_session_after_save:
            self.sessions.clear()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        portal = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def send(self, code: int, body: str = "", kind: str = "text/html", **headers: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", f"{kind}; charset=utf-8")
                for name, value in headers.items():
                    self.send_header(name.replace("_", "-"), value)
                self.end_headers()
                self.wfile.write(body.encode("utf-8"))

            def logged_in(self) -> bool:
                return any(f"s={token}" in (self.headers.get("Cookie") or "") for token in portal.sessions)

            def do_POST(self) -> None:
                url = urlsplit(self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8")
                form = parse_qs(body, keep_blank_values=True)
                if portal.closed:
                    self.send(503)
                elif url.path == "/login":
                    portal.logins += 1
                    if (form["username"][0], form["password"][0]) != (USER, PASSWORD):
                        return self.send(200, LOGIN)
                    portal.sessions.add(f"o{portal.logins}")
                    self.send(302, Location="/home.html", Set_Cookie=f"s=o{portal.logins}; Path=/")
                elif not self.logged_in():
                    self.send(302, Location="/login.html")
                else:
                    portal.save(parse_qs(url.query)["id"][0], form)
                    if portal.lose_answer:
                        portal.lose_answer = False
                        return self.send(502)
                    self.send(200, "{}", "application/json")

            def do_GET(self) -> None:
                url = urlsplit(self.path)
                query = parse_qs(url.query)
                if portal.closed:
                    self.send(503)
                elif url.path == "/login.html":
                    self.send(200, LOGIN)
                elif not self.logged_in():
                    self.send(302, Location="/login.html")
                elif url.path == "/calendar/getContent.html":
                    self.send(200, portal.feed(query), "application/json")
                elif url.path == "/order/segmentUpdate":
                    self.send(200, portal.form(query["id"][0], "pencere" if "pencere" in query else "form"))
                elif url.path.startswith("/calendar/"):
                    while portal.hang:
                        time.sleep(0.05)
                    self.send(200, PAGE)
                else:
                    self.send(200, "<h1>Welcome</h1>")

        return Handler
