#!/usr/bin/env bash
# Geçici hatalarda bir komutu artan beklemeyle yeniden dener. Hata sessizce yutulmaz: son
# denemede de başarısızsa komutun çıkış kodu döner ve iş kırmızıya döner.
#
# Gerçek olaylar (2026-12-10):
#   - sync.yml "next": 20 dk bekledikten sonraki tek `gh` çağrısı "HTTP 503 Service Unavailable"
#     aldı (çalıştırma 48580573367); zincir koptu, veri ~13,5 saat güncellenmedi.
#   - sync.yml: `playwright install --with-deps` apt yüzünden "exit code 100" ile düştü
#     (çalıştırmalar 48439972479, 48543830911); aynı adım action.yml'de de var.
#
# Komutun standart çıktısı aynen geçer (ör. `x=$(retry.sh ... gh ... --jq ...)` için); deneme
# notları standart hataya yazılır.
#
# Kullanım: bash .github/scripts/retry.sh <deneme_sayısı> <ilk_bekleme_sn> <komut> [argümanlar...]
set -uo pipefail

attempts="${1:?Kullanım: retry.sh <deneme_sayısı> <ilk_bekleme_sn> <komut...>}"
delay="${2:?Kullanım: retry.sh <deneme_sayısı> <ilk_bekleme_sn> <komut...>}"
shift 2
[ "$#" -gt 0 ] || { echo "retry.sh: komut verilmedi" >&2; exit 2; }

for ((attempt = 1; attempt <= attempts; attempt++)); do
  "$@" && exit 0
  code=$?
  if ((attempt == attempts)); then
    echo "::error::$attempts denemede başarısız (son kod $code): $*" >&2
    exit "$code"
  fi
  echo "Deneme $attempt/$attempts başarısız (kod $code); $delay sn sonra yeniden denenecek: $*" >&2
  sleep "$delay"
  delay=$((delay * 2))
done
