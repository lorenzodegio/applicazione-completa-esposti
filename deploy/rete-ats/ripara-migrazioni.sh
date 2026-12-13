#!/usr/bin/env bash
# Ripara l'errore "Multiple head revisions" dopo aver unito il codice di due rami (due migrazioni con lo stesso numero 0008).
# Cosa fa: (1) sostituisce 0008_nome_gestore_delle_pratiche.py con 0010_nome_gestore_delle_pratiche.py (stessa modifica,
# numero libero); (2) se il database e' rimasto indietro (versione 0008 ma senza le tabelle dell'importazione) lo riallinea
# a 0007 perche' le migrazioni mancanti vengano applicate; (3) rilancia avvia.sh. Non cancella dati.
set -euo pipefail
cd "$(dirname "$0")"
V=../../backend/api/alembic/versions
OLD="$V/0008_nome_gestore_delle_pratiche.py"
NEW="$V/0010_nome_gestore_delle_pratiche.py"
[ -d "$V" ] || { echo "Non trovo $V: lancia lo script da deploy/rete-ats"; exit 1; }

if [ -f "$OLD" ]; then
  if [ ! -f "$NEW" ]; then
    cat > "$NEW" <<'PY'
"""Aggiorna il nominativo visualizzato dell'account gestore delle pratiche.

Revision ID: 0010
Revises: 0009
"""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE utente "
            "SET nome_visualizzato = 'Sara Gestore' "
            "WHERE username = 'gestore_delle_pratiche' "
            "AND nome_visualizzato IN ("
            "'Sara Smistatrice', 'Sara Smistatrice (sintetica)')"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE utente "
            "SET nome_visualizzato = 'Sara Smistatrice (sintetica)' "
            "WHERE username = 'gestore_delle_pratiche' "
            "AND nome_visualizzato = 'Sara Gestore'"
        )
    )
PY
  fi
  rm "$OLD"
  echo "OK  Migrazione duplicata sostituita da 0010_nome_gestore_delle_pratiche.py"
fi

N=$(grep -l '^revision = "0008"' "$V"/*.py | wc -l)
[ "$N" = 1 ] || { echo "ERRORE: ci sono ancora $N file con revision 0008 in $V. Lasciane uno solo (quello dell'importazione storica)."; exit 1; }

# l'immagine contiene le migrazioni: va ricostruita con i file corretti
docker compose --env-file .env build api
docker compose --env-file .env up -d db
for i in $(seq 1 30); do
  [ "$(docker compose --env-file .env exec -T db pg_isready -U esposti -d esposti >/dev/null 2>&1; echo $?)" = 0 ] && break; sleep 2
done
q() { docker compose --env-file .env exec -T db psql -U esposti -d esposti -tAc "$1" | tr -d '[:space:]'; }
VER=$(q "select version_num from alembic_version" || true)
IMP=$(q "select count(*) from information_schema.tables where table_name='importazione'" || true)
echo "Versione del database: ${VER:-nessuna}  (tabella importazione: ${IMP:-?})"
if [ "$VER" = "0008" ] && [ "$IMP" = "0" ]; then
  echo "Il database risulta a 0008 ma senza le tabelle dell'importazione: lo riallineo a 0007 (nessun dato viene toccato)."
  docker compose --env-file .env run --rm --no-deps -T api alembic stamp 0007
fi
./avvia.sh
