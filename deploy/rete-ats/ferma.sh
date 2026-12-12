#!/usr/bin/env bash
# Spegne l'applicazione. I dati restano (database e documenti sono in volumi Docker).
cd "$(dirname "$0")"
docker compose --env-file .env --profile finto down
