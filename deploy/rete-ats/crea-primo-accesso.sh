#!/usr/bin/env bash
# Crea gli uffici (VET, IGP) e il primo amministratore. Chiede nome utente e password (non vengono mostrati).
set -euo pipefail
cd "$(dirname "$0")"
docker compose --env-file .env run --rm -it -v "$PWD/crea-primo-accesso.py:/tmp/crea-primo-accesso.py:ro" api python /tmp/crea-primo-accesso.py
