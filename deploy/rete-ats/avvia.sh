#!/usr/bin/env bash
# Avvia (o aggiorna) Gestione Esposti ATS sulla rete locale. Da lanciare in WSL.
#   ./avvia.sh              HTTP sulla porta 8002
#   ./avvia.sh --https      HTTPS sulla porta 8443 (serve certs/fullchain.pem e certs/privkey.pem)
#   ./avvia.sh --finto      usa il motore simulato (prove con documenti sintetici)
#   ./avvia.sh --onedrive "/mnt/c/Users/<utente>/OneDrive - <ente>/<cartella SharePoint>"
#                           archivio su SharePoint tramite la cartella sincronizzata da OneDrive
#   ./avvia.sh --locale     torna all'archivio locale (volume Docker)
set -euo pipefail
cd "$(dirname "$0")"

HTTPS=0; FINTO=0; ONEDRIVE=""; LOCALE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --https) HTTPS=1 ;; --finto) FINTO=1 ;; --locale) LOCALE=1 ;;
    --onedrive) shift; ONEDRIVE="${1:-}"; [ -n "$ONEDRIVE" ] || { echo "Dopo --onedrive va indicato il percorso della cartella"; exit 1; } ;;
    *) echo "Opzione sconosciuta: $1"; exit 1 ;;
  esac
  shift
done

imposta() {  # imposta CHIAVE VALORE in .env (aggiunge o sostituisce); il valore va tra virgolette: i percorsi possono avere spazi
  local v="${2//\\/\\\\}"; v="${v//&/\\&}"; v="${v//|/\\|}"
  if grep -q "^$1=" .env; then sed -i "s|^$1=.*|$1=\"$v\"|" .env; else printf '%s="%s"\n' "$1" "$2" >> .env; fi
}

mkdir -p certs
if [ ! -f .env ]; then
  umask 077
  {
    echo "# Generato da avvia.sh. NON metterlo in git, NON incollarlo in chat."
    echo "DB_PASSWORD=$(tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32)"
    echo "WEB_PORT=8002"
    echo "WEB_PORT_HTTPS=8443"
    echo "WEB_CONF=nginx.http.conf"
    echo "COOKIE_SECURE=false"
    echo "MOTORE_URL=http://motore:8080"
  } > .env
  chmod 600 .env
  echo "Creato .env con una password casuale per il database."
fi

if [ "$HTTPS" = 1 ]; then
  [ -f certs/fullchain.pem ] && [ -f certs/privkey.pem ] || { echo "Mancano certs/fullchain.pem e certs/privkey.pem (vedi LEGGIMI-RETE.md)"; exit 1; }
  imposta WEB_CONF nginx.https.conf; imposta COOKIE_SECURE true
else
  imposta WEB_CONF nginx.http.conf; imposta COOKIE_SECURE false
fi
if [ "$FINTO" = 1 ]; then imposta MOTORE_URL http://motore-finto:8080; else imposta MOTORE_URL http://motore:8080; fi

if [ "$LOCALE" = 1 ]; then imposta ARCHIVIO_TIPO locale; fi
if [ -n "$ONEDRIVE" ]; then
  [ -d "$ONEDRIVE" ] || { echo "La cartella non esiste: $ONEDRIVE"; echo "Da WSL i percorsi Windows iniziano con /mnt/c/ (es. /mnt/c/Users/<utente>/OneDrive - ...)."; exit 1; }
  for c in Lavoro Archivio; do
    [ -d "$ONEDRIVE/$c" ] || { mkdir -p "$ONEDRIVE/$c" && echo "Creata la cartella $c in $ONEDRIVE"; }
  done
  mkdir -p "$ONEDRIVE/Esposti/Documenti"
  imposta ARCHIVIO_TIPO cartella; imposta CARTELLA_SHAREPOINT "$ONEDRIVE"
  echo "Archivio su SharePoint tramite OneDrive: $ONEDRIVE"
  echo "RICORDA: in Esplora file, sulle cartelle Lavoro, Archivio e Esposti scegli «Mantieni sempre su questo dispositivo»,"
  echo "e lascia OneDrive acceso e collegato finche' l'applicazione e' in uso."
fi
mkdir -p sharepoint-vuota

# rete interna condivisa col motore (come in docs/avvio.md)
docker network inspect esposti_interna >/dev/null 2>&1 || docker network create --internal esposti_interna >/dev/null

PROFILI=()
[ "$FINTO" = 1 ] && PROFILI=(--profile finto)
docker compose --env-file .env "${PROFILI[@]}" up -d --build

set -a; . ./.env; set +a
echo
echo "Attendo che l'applicazione risponda..."
for i in $(seq 1 60); do
  if [ "$HTTPS" = 1 ]; then U="https://127.0.0.1:${WEB_PORT_HTTPS}/api/v1/salute"; else U="http://127.0.0.1:${WEB_PORT}/api/v1/salute"; fi
  if curl -ks -o /dev/null -w '%{http_code}' "$U" | grep -q '^200$'; then
    echo "OK: l'applicazione risponde."; break
  fi
  sleep 2
done
echo
if [ "$HTTPS" = 1 ]; then echo "Indirizzo (da questo PC):  https://localhost:${WEB_PORT_HTTPS}/"; else echo "Indirizzo (da questo PC):  http://localhost:${WEB_PORT}/"; fi
echo "Per i colleghi (dopo abilita-rete-ats.ps1): http://10.1.20.20:${WEB_PORT}/  -  accesso: http://10.1.20.20:${WEB_PORT}/login"
if [ "$(docker compose --env-file .env exec -T db psql -U esposti -d esposti -tAc 'select count(*) from utente' 2>/dev/null | tr -d '[:space:]')" = "0" ]; then
  echo "Nessun utente nel database: lancia ./crea-primo-accesso.sh"
fi
