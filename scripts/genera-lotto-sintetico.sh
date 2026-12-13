#!/usr/bin/env bash
# Rigenera i lotti SINTETICI dell'importazione in blocco in docs/collaudo/lotti/ (contenuti inventati):
# lotto1/ (52 documenti, 20 pratiche attese), lotto2/ (completa il primo), finto_motore.json (indice per
# impronta del finto motore) e atteso.json. Container usa e getta: le librerie si installano solo lì.
set -euo pipefail
cd "$(dirname "$0")/.."
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD/docs/collaudo":/collaudo -w /collaudo python:3.12-slim \
  sh -c "pip install -q --disable-pip-version-check --root-user-action=ignore --target /tmp/lib reportlab==4.2.5 python-docx==1.1.2 \
         && PYTHONPATH=/tmp/lib python genera_lotti.py"
