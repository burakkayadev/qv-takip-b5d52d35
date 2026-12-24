"""İş akışlarının geçici GitHub/apt hatalarında düşmediğinin testleri (GitHub'a bağlanmaz).

Gerçek olaylar (2026-12-10):
  - sync.yml "next" işi 20 dk bekledikten sonraki tek `gh` çağrısında "HTTP 503" aldı
    (çalıştırma 48580573367); zincir koptu, veri ~13,5 saat güncellenmedi.
  - `playwright install --with-deps` apt yüzünden "exit code 100" ile düştü
    (çalıştırmalar 48439972479, 48543830911).
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
RETRY_SH = ROOT / ".github" / "scripts" / "retry.sh"
# Tam yol: Windows'ta çıplak "bash", PATH'ten önce System32'deki WSL bash'ını bulur
BASH = shutil.which("bash")


def _lines(name: str) -> list[str]:
    return (WORKFLOWS / name).read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("name", ["sync.yml", "action.yml", "healthcheck.yml", "portal_audit.yml"])
def test_playwright_kurulumu_yeniden_denenir(name: str) -> None:
    installs = [l for l in _lines(name) if "playwright install" in l and l.strip().startswith("run:")]
    assert installs, f"{name}: Playwright kurulum adımı bulunamadı"
    for line in installs:
        assert "retry.sh" in line, f"{name}: Playwright kurulumu yeniden denenmiyor: {line.strip()}"


@pytest.mark.parametrize("name", ["sync.yml", "action.yml"])
def test_gh_cagrilari_yeniden_denenir(name: str) -> None:
    """Zinciri sürdüren / senkronu tetikleyen `gh run list` ve `gh workflow run` çağrıları korumalı."""
    calls = [l for l in _lines(name) if re.search(r"\bgh (run list|workflow run)\b", l)]
    # sync.yml'deki hata bildirimi adımı (yalnızca ntfy için önceki sonucu okur) bu kapsamın dışında
    # "next" işinin ara yoklamaları da: hata olursa beklemeye devam edilir, sonuncusu yeniden denenir
    calls = [l for l in calls if "-s completed" not in l and not l.endswith("|| continue")]
    assert calls
    for line in calls:
        assert re.search(r"\bretry(\.sh)?\b", line), f"{name}: yeniden denenmeyen gh çağrısı: {line.strip()}"


def test_next_isi_zaman_asimi_bekleme_ve_denemelere_yeter() -> None:
    text = (WORKFLOWS / "sync.yml").read_text(encoding="utf-8")
    job = text.split("\n  next:", 1)[1]
    timeout = int(re.search(r"timeout-minutes:\s*(\d+)", job).group(1))
    rounds = len(re.search(r"for i in ([\d ]+); do\n\s+sleep \d+", job).group(1).split())
    in_loop, last = (int(seconds) for seconds in re.findall(r"\n\s+sleep (\d+)\n", job))
    sleep = rounds * in_loop + last
    assert sleep == 20 * 60
    # 20 dk bekleme + iki çağrı için en kötü bekleme (15+30+60+120 sn) x 2 + pay
    assert timeout * 60 >= sleep + 2 * (15 + 30 + 60 + 120) + 120


@pytest.mark.skipif(BASH is None, reason="bash yok")
def test_retry_sh_davranisi(tmp_path: Path) -> None:
    script = tmp_path / "retry.sh"
    script.write_bytes(RETRY_SH.read_bytes().replace(b"\r\n", b"\n"))
    (tmp_path / "cnt").write_text("0")
    flaky = 'n=$(cat cnt); echo $((n+1)) > cnt; [ "$n" -ge 2 ] || exit 1; echo TAMAM'
    ok = subprocess.run([BASH, "retry.sh", "5", "0", "bash", "-c", flaky],
                        cwd=tmp_path, capture_output=True, text=True)
    assert ok.returncode == 0 and ok.stdout.strip() == "TAMAM"
    assert (tmp_path / "cnt").read_text().strip() == "3"

    bad = subprocess.run([BASH, "retry.sh", "3", "0", "bash", "-c", "exit 7"],
                         cwd=tmp_path, capture_output=True, text=True)
    assert bad.returncode == 7, "hata yutulmamalı; son kod korunmalı"
