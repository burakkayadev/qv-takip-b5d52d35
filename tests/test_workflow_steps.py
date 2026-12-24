"""İş akışı adımlarının davranışı: adımlardaki kabuk metni sahte python/gh/curl/sleep ile gerçekten çalıştırılır
(GitHub'a, Quietvox'a, ntfy'ye bağlanmaz)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

import qv_action
import scraper

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
SCRIPTS = ROOT / ".github" / "scripts"
# Tam yol: Windows'ta çıplak "bash", PATH'ten önce System32'deki WSL bash'ını bulur
BASH = shutil.which("bash")
needs_bash = pytest.mark.skipif(BASH is None, reason="bash yok")

UPDATE_STEP = "Siparişi Quietvox'ta güncelle"
SCRAPE_STEP = "Kazıyıcıyı çalıştır"
WAIT_STEP = "20 dakika bekle ve bir sonraki senkronu başlat"

# Sahte komutlar çağrılarını "calls" dosyasına yazar; çıkış kodları / çıktılar sırayla "<ad>.plan"dan gelir
FAKES = {
    "python": """if [ "$1" = - ]; then cat > stdin.py; fi
case "$1" in *.py) echo "$1 [${QV_BROWSER_CHANNEL:-}]${QV_ELAPSED_S:+ yeniden}" >> calls ;; -m) echo "install" >> calls; exit 0 ;; esac
code=$(head -n 1 python.plan); sed -i 1d python.plan; exit "${code:-0}" """,
    "gh": """echo "gh $1 $2 $3" >> calls
answer=$(head -n 1 gh.plan); sed -i 1d gh.plan
[ "$answer" = HATA ] && exit 1
[ -z "$answer" ] || echo "$answer" """,
    "curl": 'echo "curl $*" >> calls',
    "sleep": 'echo "sleep $1" >> calls',
}


def step_text(workflow: str, name: str) -> str:
    text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
    assert text.count(f"- name: {name}\n") == 1, f"{workflow}: '{name}' adımı bulunamadı"
    return re.split(r"\n(?= {2,6}(?:- |#|\w+:\n))", text.split(f"- name: {name}\n")[1])[0]


def step_minutes(workflow: str, name: str) -> int:
    return int(re.search(r"timeout-minutes: (\d+)", step_text(workflow, name)).group(1))


def run_script(tmp_path: Path, script: str, python: str = "", gh: str = "", **env: str) -> tuple[int, list[str]]:
    """Kabuk metnini GitHub'daki gibi `bash -e` ile çalıştırır; (çıkış kodu, sahte komut çağrıları) döner."""
    (tmp_path / "bin").mkdir()
    for name, body in FAKES.items():
        path = tmp_path / "bin" / name
        path.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8", newline="\n")
        path.chmod(0o755)
    shutil.copytree(SCRIPTS, tmp_path / ".github" / "scripts")
    for name, text in {"python.plan": python, "gh.plan": gh}.items():
        (tmp_path / name).write_text("".join(f"{part}\n" for part in text.split()), encoding="utf-8", newline="\n")
    for name in ("calls", "output", "env"):
        (tmp_path / name).write_text("")
    (tmp_path / "step.sh").write_text(script, encoding="utf-8", newline="\n")
    base = {key: value for key, value in os.environ.items() if not key.startswith("QV_")}
    result = subprocess.run(
        [BASH, "-c", 'export PATH="$PWD/bin:$PATH"; bash -e step.sh'], cwd=tmp_path, capture_output=True,
        text=True, encoding="utf-8", timeout=60,
        env={**base, "GITHUB_OUTPUT": "output", "GITHUB_ENV": "env", "GITHUB_REPOSITORY": "a/b",
             "GITHUB_RUN_ID": "100", **env})
    return result.returncode, (tmp_path / "calls").read_text(encoding="utf-8").splitlines()


def run_step(tmp_path: Path, workflow: str, name: str, **kwargs: str) -> tuple[int, list[str]]:
    script = textwrap.dedent(step_text(workflow, name).split("run: |\n")[1])
    # GitHub ifadeleri kabuktan önce yerine koyar
    return run_script(tmp_path, re.sub(r"\$\{\{.*?\}\}", "7", script), **kwargs)


# --- action.yml ---------------------------------------------------------------------------------------

@needs_bash
@pytest.mark.parametrize("codes, channel, expected, calls, reported", [
    ("0", "chrome", 0, ["qv_action.py [chrome]"], False),
    ("2", "", 2, ["qv_action.py []"], False),
    ("3", "", 3, ["qv_action.py []"], True),
    ("4", "chrome", 4, ["qv_action.py [chrome]"], True),  # Python kendi yineledi ve bildirdi: baştan başlanmaz
    ("1 0", "chrome", 0, ["qv_action.py [chrome]", "install", "sleep 20", "qv_action.py [] yeniden"], False),
    ("1 1 1", "", 1, ["qv_action.py []", "sleep 20", "qv_action.py [] yeniden", "sleep 20", "qv_action.py [] yeniden"],
     False),
])
def test_islem_adimi_yalnizca_betik_calisamadiysa_yineler(tmp_path, codes, channel, expected, calls, reported):
    assert run_step(tmp_path, "action.yml", UPDATE_STEP, python=codes, QV_BROWSER_CHANNEL=channel) == (expected, calls)
    assert ("bildirildi=1" in (tmp_path / "output").read_text()) is reported


@needs_bash
def test_bildirilemeyen_islem_ntfy_ile_haber_verilir(tmp_path):
    name = "Sonucu bildirilemeyen işlemi bildir"
    assert "if: ${{ failure() && steps.islem.outputs.bildirildi != '1' }}" in step_text("action.yml", name)
    assert "id: islem\n" in step_text("action.yml", UPDATE_STEP)
    code, calls = run_step(tmp_path, "action.yml", name, NTFY_TOPIC="kanal", SIPARIS="2000900001:2026-12-25")
    assert code == 0 and len(calls) == 1
    assert "2000900001:2026-12-25" in calls[0] and calls[0].endswith("https://ntfy.sh/kanal")


def test_adim_sinirlari_is_sinirindan_once_dolar():
    """İş sınırında kesilen çalıştırmada failure() adımları çalışmaz; kullanıcıya haber gitmez."""
    update = step_minutes("action.yml", UPDATE_STEP)
    assert update * 60 > qv_action.TIME_BUDGET_S + qv_action.LAST_ORDER_S
    install = "Tarayıcıyı hazırla (hazır Chrome, olmazsa Playwright Chromium)"
    for workflow, work in (("action.yml", update), ("sync.yml", step_minutes("sync.yml", SCRAPE_STEP))):
        job = int(re.search(r"\n    timeout-minutes: (\d+)", (WORKFLOWS / workflow).read_text(encoding="utf-8")).group(1))
        assert job > step_minutes(workflow, install) + work + 5, workflow


def test_kesilen_isin_kaniti_da_saklanir():
    assert "if: failure() || cancelled()" in step_text("action.yml", "Hata kanıtlarını sakla (ekran görüntüsü + DOM özeti)")


@pytest.mark.parametrize("name", sorted(
    path.name for path in WORKFLOWS.glob("*.yml") if "setup-python" in path.read_text(encoding="utf-8")))
def test_python_312_kurulamazsa_en_yenisi_kurulur(name):
    """3.12 yayımlanmadığı gün senkron, işlem, bildirim ve sağlık denetimi birlikte dururdu."""
    steps = re.split(r"\n {6}(?=- )", (WORKFLOWS / name).read_text(encoding="utf-8"))
    pinned = [index for index, step in enumerate(steps) if "python-version: '3.12'" in step]
    assert pinned
    for index in pinned:
        assert "\n        id: py\n        continue-on-error: true\n" in steps[index]
        assert "\n        if: steps.py.outcome == 'failure'\n" in steps[index + 1]
        assert "python-version: '3.x'" in steps[index + 1]


def test_senkron_tetiklenemezse_islem_basarisiz_sayilmaz():
    assert "continue-on-error: true" in step_text("action.yml", "Senkronu tetikle")


# --- sync.yml -----------------------------------------------------------------------------------------

@needs_bash
@pytest.mark.parametrize("codes, channel, expected, calls", [
    ("0", "chrome", 0, ["scraper.py [chrome]"]),
    ("3", "chrome", 3, ["scraper.py [chrome]"]),
    ("1", "", 1, ["scraper.py []"]),
    ("1 0", "chrome", 0, ["scraper.py [chrome]", "install", "scraper.py []"]),
    ("1 1", "chrome", 1, ["scraper.py [chrome]", "install", "scraper.py []"]),
])
def test_senkron_hazir_chrome_ile_dustuyse_chromium_ile_yinelenir(tmp_path, codes, channel, expected, calls):
    assert run_step(tmp_path, "sync.yml", SCRAPE_STEP, python=codes, QV_BROWSER_CHANNEL=channel) == (expected, calls)


def test_senkron_dalin_guncel_ucuyla_calisir():
    """Sırada bekleyen senkron eski data.json'u görürse aynı bildirimi ikinci kez gönderir."""
    assert "ref: ${{ github.ref_name }}" in step_text("sync.yml", "Depoyu al")


@needs_bash
@pytest.mark.parametrize("previous, notified", [("success", True), ("failure", False), ("HATA", True)])
def test_senkron_bozulunca_bir_kez_haber_verilir(tmp_path, previous, notified):
    (tmp_path / "data.json").write_text('{"status":"error"}')
    code, calls = run_step(tmp_path, "sync.yml", "Senkron bozulduysa bildir", gh=previous, NTFY_TOPIC="kanal")
    assert code == 0 and any(call.startswith("curl") for call in calls) is notified


@needs_bash
@pytest.mark.parametrize("answers, waited, started", [
    ("100 " * 11, 1200, True),
    ("HATA " * 9 + "100", 1200, True),  # ara yoklamadaki API hatası zinciri koparmaz
    ("100 100 101", 360, False),  # yerini yenisi aldı: beklemeyi bırakır
    ("100 " * 9 + "101", 1200, False),
])
def test_zincir_yerini_yenisi_aldiysa_beklemez(tmp_path, answers, waited, started):
    code, calls = run_step(tmp_path, "sync.yml", WAIT_STEP, gh=answers)
    assert code == 0
    assert sum(int(call.split()[1]) for call in calls if call.startswith("sleep")) == waited
    assert ("gh workflow run sync.yml" in calls) is started


HEALTH_STEP = "Sırası geldiyse sağlık denetimini başlat (05/11/17 UTC)"


@pytest.mark.parametrize("step, condition, runs, expected", [
    ("Senkron bozulduysa bildir", 'select(. != "cancelled")',
     [{"conclusion": "cancelled"}, {"conclusion": "failure"}, {"conclusion": "success"}], "failure"),
    ("Senkron bozulduysa bildir", 'select(. != "cancelled")', [{"conclusion": "cancelled"}], "success"),
    (HEALTH_STEP, 'select(.event != "push")',
     [{"event": "push", "createdAt": "B"}, {"event": "workflow_dispatch", "createdAt": "A"}], "A"),
    (HEALTH_STEP, 'select(.event != "push")', [{"event": "push", "createdAt": "B"}], ""),
])
def test_gh_suzgeci_iptali_ve_push_denetimini_saymaz(step, condition, runs, expected):
    """Süzgeç, gh'nin yaptığı gibi jq ile gerçekten çalıştırılır (GitHub çalıştırıcısında jq hazır gelir)."""
    query = re.search(r"--jq '([^']+)'", step_text("sync.yml", step)).group(1)
    assert condition in query
    if not shutil.which("jq"):
        pytest.skip("jq yok")
    result = subprocess.run(["jq", "-r", query], input=json.dumps(runs), capture_output=True, text=True, check=True)
    assert result.stdout.strip() == expected


# --- apk.yml ------------------------------------------------------------------------------------------

@needs_bash
@pytest.mark.parametrize("answers, calls", [
    ("var", ["gh release view apk", "gh release upload apk", "gh release edit apk"]),
    ("HATA", ["gh release view apk", "gh release create apk"]),
])
def test_apk_surumu_silinmeden_guncellenir(tmp_path, answers, calls):
    assert run_step(tmp_path, "apk.yml", "Sürüme yükle", gh=answers) == (0, calls)


# --- Tarayıcı seçimi: hazır Google Chrome, sorun çıkarsa Playwright Chromium ----------------------------

@pytest.mark.parametrize("channel, broken, launches", [
    ("", False, [{"headless": True}]),
    ("chrome", False, [{"headless": True, "channel": "chrome"}]),
    ("chrome", True, [{"headless": True, "channel": "chrome"}, {"headless": True}]),
])
def test_kurulu_chrome_acilamazsa_chromiuma_dusulur(channel, broken, launches):
    calls = []

    async def launch(**options):
        calls.append(options)
        if broken and "channel" in options:
            raise RuntimeError("Chromium distribution 'chrome' is not found")
        return "tarayıcı"
    playwright = SimpleNamespace(chromium=SimpleNamespace(launch=launch))
    settings = scraper.load_settings({"QV_BROWSER_CHANNEL": channel})
    assert asyncio.run(scraper.launch_browser(playwright, settings)) == "tarayıcı"
    assert calls == launches


@pytest.mark.parametrize("name", ["sync.yml", "action.yml"])
def test_is_akisi_once_hazir_chromeu_dener(name):
    line = next(l for l in (WORKFLOWS / name).read_text(encoding="utf-8").splitlines() if "chrome-hazir.sh" in l)
    first, second, third = (part.strip() for part in line.split("||"))
    assert first == "run: bash .github/scripts/chrome-hazir.sh"
    assert "retry.sh" in second and "playwright install" in second and "esnek-kur.sh" in third


@needs_bash
@pytest.mark.parametrize("code, written", [("0", "QV_BROWSER_CHANNEL=chrome\n"), ("1", "")])
def test_chrome_hazir_betigi(tmp_path, code, written):
    result, _ = run_script(tmp_path, "bash .github/scripts/chrome-hazir.sh", python=code)
    assert result == int(code)
    assert (tmp_path / "env").read_text() == written
    compile((tmp_path / "stdin.py").read_text(encoding="utf-8"), "chrome-hazir", "exec")
