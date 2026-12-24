"""İş akışı dosyalarının GitHub sınırlarına takılmadığının testleri (Quietvox'a / GitHub'a bağlanmaz).

Gerçek olay (2026-12-05 12:09Z, çalıştırma 47518167374): uygulamadan çok sayıda siparişi tek seferde
'Hazırlandı' yapınca action.yml HİÇ BAŞLAMADI. GitHub çalıştırmayı şu hatayla reddetti:
  "Concurrency group name must be less than 400 characters"  (action.yml satır 36)
Neden: concurrency.group, tüm `order_ids` listesini (sipariş başına 22 karakter) içeriyordu;
18 ve üzeri sipariş grup adını 400 karakterin üstüne çıkarıyordu.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ACTION_YML = ROOT / ".github" / "workflows" / "action.yml"
GROUP_LIMIT = 400  # GitHub: grup adı bu değerden KÜÇÜK olmalı

_GROUP_RE = re.compile(r"^concurrency:[ \t]*\n[ \t]+group:[ \t]*(.+?)[ \t]*$", re.MULTILINE)
_EXPR_RE = re.compile(r"\$\{\{\s*(.*?)\s*\}\}")


def _term(term: str, inputs: dict[str, str]) -> str:
    term = term.strip()
    match = re.fullmatch(r"inputs\.(\w+)", term)
    if match:
        return inputs.get(match.group(1), "")
    match = re.fullmatch(r"'([^']*)'", term)
    if match:
        return match.group(1)
    match = re.fullmatch(r"format\('([^']*)', (inputs\.\w+)\)", term)
    if match:
        return match.group(1).replace("{0}", _term(match.group(2), inputs))
    raise AssertionError(f"Test, bu ifade biçimini değerlendiremiyor: {term!r} — değerlendiriciyi genişletin")


def evaluate(expression: str, inputs: dict[str, str]) -> str:
    """Yalnızca düz metin, `${{ inputs.ad }}`, `${{ a || b }}` ve `${{ a && b || c }}` biçimlerini değerlendirir."""
    def replace(match: re.Match[str]) -> str:
        for part in match.group(1).split("||"):
            values = [_term(term, inputs) for term in part.split("&&")]
            if all(values):
                return values[-1]
        return ""
    return _EXPR_RE.sub(replace, expression)


def group_expression() -> str:
    found = _GROUP_RE.search(ACTION_YML.read_text(encoding="utf-8"))
    assert found, "action.yml içinde üst düzey concurrency.group bulunamadı"
    return found.group(1)


def dispatch_inputs(count: int, action: str = "delivered", first_id: int = 2000265415,
                    day: str = "2026-12-07") -> dict[str, str]:
    """Uygulamanın (index.html runBulk / dispatchOne) gönderdiği girdilerin aynısı."""
    items = [f"{first_id + i}:{day}" for i in range(count)]
    return {"action": action, "order_id": str(first_id), "order_date": day, "order_ids": ",".join(items)}


@pytest.mark.parametrize("count", [1, 2, 17, 18, 50, 300])
def test_toplu_islem_grup_adi_github_sinirini_asmaz(count):
    group = evaluate(group_expression(), dispatch_inputs(count))
    assert len(group) < GROUP_LIMIT, f"{count} sipariş → grup adı {len(group)} karakter (sınır {GROUP_LIMIT})"


def test_grup_adi_siparis_basinadir():
    """Farklı siparişler paralel çalışmalı; aynı sipariş aynı gruba girip sıraya girmeli
    (action.yml yorumu: ortak grup, arka arkaya basılan siparişleri kaybettiriyordu)."""
    expression = group_expression()
    ilk = evaluate(expression, dispatch_inputs(1, first_id=2000221983, day="2026-12-05"))
    ikinci = evaluate(expression, dispatch_inputs(1, first_id=2000245418, day="2026-12-01"))
    assert ilk != ikinci
    assert ilk == evaluate(expression, dispatch_inputs(1, first_id=2000221983, day="2026-12-05"))


def test_istek_etiketi_basligin_ortasinda_gorunur():
    """Uygulama kendi çalıştırmasını etiketle bulur; sağlık denetimi başlıktan tür ve siparişleri okur."""
    import system_check

    expression = re.search(r'^run-name: "(.+)"$', ACTION_YML.read_text(encoding="utf-8"), re.MULTILINE).group(1)
    inputs = dispatch_inputs(2)
    untagged = evaluate(expression, inputs)
    assert untagged == "delivered · 2000265415:2026-12-07,2000265416:2026-12-07 · 2026-12-07"
    tagged = evaluate(expression, {**inputs, "istek": "abcdefghijklmnop"})
    assert tagged == untagged.replace("delivered · ", "delivered · abcdefghijklmnop · ")
    assert system_check._action_key({"displayTitle": tagged}) == system_check._action_key({"displayTitle": untagged})


def test_toplu_islem_farkli_ilk_siparis_farkli_gruptur():
    expression = group_expression()
    assert evaluate(expression, dispatch_inputs(30, first_id=2000265415)) != \
        evaluate(expression, dispatch_inputs(30, first_id=2000265418))
