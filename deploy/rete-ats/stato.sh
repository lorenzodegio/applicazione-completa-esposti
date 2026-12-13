#!/usr/bin/env bash
# Stato dei servizi e salute dell'applicazione (nessun contenuto delle pratiche).
cd "$(dirname "$0")"
set -a; . ./.env; set +a
docker compose --env-file .env ps
echo; echo "Salute:"; curl -s "http://127.0.0.1:${WEB_PORT}/api/v1/salute" || curl -ks "https://127.0.0.1:${WEB_PORT_HTTPS}/api/v1/salute"; echo
echo; echo "Ultimi errori (api e worker):"
docker compose --env-file .env logs --tail 300 api worker 2>/dev/null | grep -Ei 'error|traceback|critical' | tail -10 || true
