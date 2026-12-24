#!/usr/bin/env bash
# Sabit sürümler kurulamadığında en yeni uyumlu sürümlerle kurar; senkron durmasın diye.
set -euo pipefail
echo "::warning::Sabit sürümler kurulamadı; requirements-esnek.txt ile kuruluyor. requirements.txt güncellenmeli."
retry="$(dirname "$0")/retry.sh"
bash "$retry" 3 15 pip install --upgrade -r requirements-esnek.txt
bash "$retry" 3 30 python -m playwright install --with-deps --only-shell chromium
