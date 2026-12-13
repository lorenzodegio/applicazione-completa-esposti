#!/usr/bin/env bash
# Importazione dei documenti REALI (da WSL, sulla workstation):
#
#   scripts/importa-reali.sh          motore, azzeramento, avvio, utenti, poi SOLO la prova (conteggi)
#   scripts/importa-reali.sh --via    gli stessi passi, poi anche l'importazione vera
#
# La cartella dei documenti si monta in sola lettura come sottocartella «reali» della radice di
# importazione: si monta SOLO quella cartella, mai la cartella superiore (che contiene merged.csv).
# Lo script stampa solo conteggi: mai nomi di file, protocolli o contenuti.
#
# Variabili (facoltative): DOCUMENTI_REALI (predefinita /home/lorenzo/vlm_pdf/documenti),
# MOTORE_DIR (predefinita ~/classificatore-esposti-v2), RADICE_IMPORT (predefinita ~/import-reali).
set -euo pipefail

VIA=0
case "${1:-}" in
  "") ;;
  --via) VIA=1 ;;
  *) echo "Uso: scripts/importa-reali.sh [--via]"; exit 2 ;;
esac

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MOTORE_DIR="${MOTORE_DIR:-$HOME/classificatore-esposti-v2}"
DOCUMENTI_REALI="${DOCUMENTI_REALI:-/home/lorenzo/vlm_pdf/documenti}"
RADICE_IMPORT="${RADICE_IMPORT:-$HOME/import-reali}"
OVERRIDE="$RADICE_IMPORT/compose.reali.yml"
API=http://127.0.0.1:8100/api/v1

passo() { echo; echo "=== $*"; }
ferma() { echo "ERRORE: $*" >&2; exit 1; }
# stesse variabili e stessi file compose per ogni comando: un «up» senza di esse rimonterebbe il finto motore
app() { (cd "$APP_DIR" && IMPORT_DIR="$RADICE_IMPORT" DEMO=0 MOTORE_URL=http://motore:8080 \
          docker compose -f compose.yml -f "$OVERRIDE" "$@"); }

passo "0. Controlli"
command -v docker >/dev/null || ferma "docker non disponibile in WSL (integrazione di Docker Desktop attiva?)"
[ -d "$DOCUMENTI_REALI" ] || ferma "cartella dei documenti non trovata: $DOCUMENTI_REALI"
[ -d "$MOTORE_DIR" ] || ferma "repository del motore non trovato: $MOTORE_DIR"
echo "Ramo dell'applicazione: $(git -C "$APP_DIR" branch --show-current) · motore: $(git -C "$MOTORE_DIR" branch --show-current)"

passo "1. Motore (Ollama e servizio motore)"
docker network inspect esposti_interna >/dev/null 2>&1 || docker network create --internal esposti_interna >/dev/null
(cd "$MOTORE_DIR" && docker compose up -d ollama motore)
for _ in $(seq 1 60); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' sire-motore-1 2>/dev/null)" = healthy ] && break
  sleep 5
done
[ "$(docker inspect -f '{{.State.Health.Status}}' sire-motore-1 2>/dev/null)" = healthy ] \
  || ferma "il motore non risulta pronto (docker compose logs --tail 30 motore, in $MOTORE_DIR)"
echo "Motore pronto."

passo "2. Azzeramento dell'applicazione"
mkdir -p "$RADICE_IMPORT/reali"
cat > "$OVERRIDE" <<EOF
# Generato da scripts/importa-reali.sh: documenti reali in sola lettura come /import/reali
services:
  api:
    volumes: ["$DOCUMENTI_REALI:/import/reali:ro"]
  worker:
    volumes: ["$DOCUMENTI_REALI:/import/reali:ro"]
EOF
# protezione: se l'ambiente contiene già documenti (per esempio un'importazione fatta), si chiede conferma
presenti=$(cd "$APP_DIR" && docker compose exec -T db psql -U esposti -d esposti -tAc \
           "select count(*) from documento" 2>/dev/null | tr -d '[:space:]' || true)
if [ -n "$presenti" ] && [ "$presenti" != 0 ]; then
  echo "L'ambiente contiene già $presenti documenti: l'azzeramento li cancella (archivio e database)."
  risposta=""
  read -r -p "Scrivi AZZERA per continuare: " risposta || true
  [ "$risposta" = AZZERA ] || ferma "azzeramento annullato: nulla è stato cambiato"
fi
app down -v --remove-orphans

passo "3. Avvio con la cartella reali in sola lettura e il motore vero"
app up -d --build
for _ in $(seq 1 90); do
  curl -fsS "$API/salute" 2>/dev/null | grep -q '"contratto_compatibile":true' && break
  sleep 2
done
salute=$(curl -fsS "$API/salute" 2>/dev/null || true)
echo "$salute" | grep -q '"contratto_compatibile":true' || ferma "l'applicazione non vede il motore: $salute"
echo "$salute" | grep -o '"versione_motore":"[^"]*","versione_contratto":"[^"]*"'
app exec -T worker sh -c 'test -d /import/reali' || ferma "la cartella reali non è montata nel worker"
if app exec -T worker sh -c 'touch /import/reali/.prova-scrittura 2>/dev/null'; then
  app exec -T worker sh -c 'rm -f /import/reali/.prova-scrittura'
  ferma "la cartella reali risulta scrivibile: deve essere in sola lettura"
fi
echo "Cartella reali montata in sola lettura."

passo "4. Utenti admin e gestore_delle_pratiche (password di sviluppo)"
# Non si usa api.seed: creerebbe anche pratiche sintetiche con protocolli inventati, che si
# mescolerebbero ai documenti reali (e potrebbero collegarsi a loro).
app exec -T api python - <<'PY'
from sqlalchemy import select
from api.config import get_settings
from api.db import get_sessionmaker
from api.enums import Ruolo
from api.models import Utente
from api.registro import registra
from api.security import hash_password
from api.seed import PASSWORD_SVILUPPO

if get_settings().ambiente != "sviluppo":
    raise SystemExit("Le password di sviluppo si usano solo con ESPOSTI_AMBIENTE=sviluppo")
with get_sessionmaker()() as db:
    for username, nome, ruolo in [("admin", "Amministratore", Ruolo.amministratore),
                                  ("gestore_delle_pratiche", "Gestore delle pratiche", Ruolo.smistatore)]:
        if db.execute(select(Utente).where(Utente.username == username)).scalar_one_or_none():
            print(f"  {username}: già presente")
            continue
        u = Utente(username=username, nome_visualizzato=nome, ruolo=ruolo, password_hash=hash_password(PASSWORD_SVILUPPO))
        db.add(u)
        db.flush()
        registra(db, utente_id=None, azione="utente.crea", oggetto_tipo="utente", oggetto_id=u.id,
                 dettagli={"ruolo": ruolo.value, "origine": "importa-reali"})
        print(f"  {username}: creato")
    db.commit()
print(f"  password: {PASSWORD_SVILUPPO}")
PY

passo "5. Prova: solo conteggi, nessun documento importato"
app exec -T worker python -m api.importa cartella reali --prova

if [ "$VIA" = 0 ]; then
  echo
  echo "Fine della prova. Per l'importazione vera: scripts/importa-reali.sh --via"
  echo "(rifà i passi da capo: l'ambiente adesso è vuoto, quindi non chiede conferme)."
  exit 0
fi

passo "6. Importazione vera"
app exec -T worker python -m api.importa cartella reali
cat <<EOF

L'importazione è partita: il worker analizza un documento alla volta (stima 2,5–4 ore per ~450
documenti) e alla fine ricalcola i collegamenti. Per seguirla:
  - conteggi e stato delle analisi:
      cd $APP_DIR && docker compose exec worker python -m api.importa stato
  - nel browser: http://127.0.0.1:5173 → admin → Importazioni (si aggiorna da sola)
  - le pratiche: http://127.0.0.1:5173 → gestore_delle_pratiche → Gestione pratiche → Storiche
Se il worker o la macchina si fermano, il lotto riprende da solo al riavvio. Per riavviare usa
SEMPRE le stesse variabili e lo stesso override (un «docker compose up» semplice rimonterebbe il
finto motore e nessuna cartella):
  cd $APP_DIR && IMPORT_DIR=$RADICE_IMPORT DEMO=0 MOTORE_URL=http://motore:8080 \\
    docker compose -f compose.yml -f $OVERRIDE up -d
Non rilanciare questo script per riprendere: azzererebbe l'ambiente (chiede conferma).
EOF
