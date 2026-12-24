#!/usr/bin/env bash
# GitHub'ın ubuntu çalıştırıcısında Google Chrome hazır kurulu gelir. Playwright onunla gerçekten
# çalışabiliyorsa (açma, tıklama, CDP, ekran görüntüsü) Chromium'u indirmek gerekmez: sonraki adımlara
# QV_BROWSER_CHANNEL=chrome yazılır ve 0 döner. Herhangi bir sorunda hiçbir şey yazılmaz ve 1 döner;
# çağıran adım Chromium'u eskisi gibi kurar.
#
# Kullanım (iş akışında): run: bash .github/scripts/chrome-hazir.sh || <Chromium kurulumu>
set -uo pipefail

if timeout -k 5 60 python - <<'PY'
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome")
    context = browser.new_context(http_credentials={"username": "a", "password": "b", "send": "always"},
                                  locale="en-GB", timezone_id="Europe/Istanbul", viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    context.new_cdp_session(page).send("Network.setCacheDisabled", {"cacheDisabled": True})
    page.set_content("<button onclick=\"this.textContent='tamam'\">dene</button>")
    page.hover("button")
    page.click("button")
    if page.text_content("button") != "tamam":
        raise SystemExit("tıklama çalışmadı")
    page.screenshot(full_page=True)
    print("Hazır Google Chrome çalışıyor:", browser.version)
    browser.close()
PY
then
  echo "QV_BROWSER_CHANNEL=chrome" >> "${GITHUB_ENV:?}"
  exit 0
fi
echo "::notice::Hazır Google Chrome kullanılamadı; Playwright Chromium kurulacak." >&2
exit 1
