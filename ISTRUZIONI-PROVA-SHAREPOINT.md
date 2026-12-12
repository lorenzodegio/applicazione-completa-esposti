# Prova locale SharePoint (Linux)

Questa cartella è una copia di prova separata. Non sostituisce il progetto DEMO già presente sul PC.

## 1. Verifiche automatiche senza collegarsi a SharePoint

Dalla radice del progetto:

```bash
scripts/prove.sh backend
```

La suite usa un SharePoint finto in memoria e un database di prova separato. Non richiede credenziali Microsoft 365.
La prova backend richiede che Docker sia già attivo.

## 2. Preparare la connessione SharePoint

Copiare il modello:

```bash
cp sharepoint.env.example .env
nano .env
```

Compilare i valori forniti dall'amministratore Microsoft 365. Non condividere il file `.env` e non inserirlo in Git.
`DEMO=0` è già impostato: con SharePoint non devono essere create pratiche dimostrative.

## 3. Controllare la configurazione

```bash
docker compose -p esposti-sharepoint-test -f compose.sharepoint.yml config
```

Se il comando termina senza errori, la configurazione Compose è leggibile.

## 4. Avviare la copia di prova isolata

```bash
docker compose -p esposti-sharepoint-test -f compose.sharepoint.yml up -d --build
```

Lo stack SharePoint autonomo usa:
- un database/volume PostgreSQL separato dal DEMO;
- backoffice su http://127.0.0.1:15173;
- API su http://127.0.0.1:18100;
- SharePoint come archivio documentale;
- `/tmp` in memoria temporanea e nessun volume `/dati` montato su API/worker.

Per controllare i servizi:

```bash
docker compose -p esposti-sharepoint-test -f compose.sharepoint.yml ps
```

Per vedere i log:

```bash
docker compose -p esposti-sharepoint-test -f compose.sharepoint.yml logs --tail=100 api worker
```

Per fermare soltanto la copia di prova (senza cancellare i volumi):

```bash
docker compose -p esposti-sharepoint-test -f compose.sharepoint.yml down
```

**Non aggiungere `-v` a `down`**: cancellerebbe il database locale della copia di prova.

## 5. Prova dei flussi SharePoint

Dopo che l'amministratore ha configurato il sito e l'applicazione Entra ID:

1. Dall'interfaccia caricare una pratica con due documenti sintetici: deve apparire in `Lavoro/<numero pratica>/`.
2. Chiudere la pratica: i documenti devono passare in `Archivio/<numero pratica>/`.
3. Riaprirla: i documenti devono tornare in `Lavoro/<numero pratica>/`.
4. In `Da acquisire`, creare una cartella, caricare due documenti sintetici e aggiungere `_PRONTA.txt`: l'app deve creare una sola pratica con due documenti.
5. Caricare un singolo documento sintetico direttamente nella radice di `Da acquisire`: viene acquisito dopo il periodo di attesa (default 120 secondi) e appare come una pratica autonoma.

Non usare documenti ATS reali nella prima prova. L'integrazione non è ancora stata collaudata su un tenant SharePoint reale.
