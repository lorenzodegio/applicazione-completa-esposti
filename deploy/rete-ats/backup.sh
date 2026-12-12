#!/usr/bin/env bash
# Copia del database e dei documenti in ~/backup-esposti (fuori dal repository). Tiene gli ultimi 14 giorni.
set -euo pipefail
cd "$(dirname "$0")"
DEST="${1:-$HOME/backup-esposti}"; mkdir -p "$DEST"; chmod 700 "$DEST"
T=$(date +%Y%m%d-%H%M)
docker compose --env-file .env exec -T db pg_dump -U esposti -Fc esposti > "$DEST/db-$T.dump"
docker run --rm -v esposti-rete_archivio:/dati:ro -v "$DEST":/b alpine tar czf "/b/archivio-$T.tar.gz" -C /dati .
find "$DEST" -type f \( -name 'db-*.dump' -o -name 'archivio-*.tar.gz' \) -mtime +14 -delete
echo "Backup in $DEST: db-$T.dump e archivio-$T.tar.gz"
