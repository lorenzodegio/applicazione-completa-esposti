# Avvio e prove

Tutto gira in **Docker**, dall'interno di WSL (`cd ~/applicazione-completa-esposti`). Niente venv,
niente `pip`/`npm` sull'host. Solo dati **sintetici**.

Il modo raccomandato è il `compose.yml` nella radice. I `.bat` di `runningScripts/` restano per chi
lavora senza Docker, ma non sono più la strada principale.

## Una volta sola

La rete dove si aggancia il motore vero è condivisa fra i due repository ed è **interna** (senza internet).
Se non c'è ancora:

```
docker network create --internal esposti_interna
```

## Avvio con il finto motore

```
docker compose up -d --build
```

| Servizio | Cosa fa | Dove |
|---|---|---|
| `db` | PostgreSQL 16 (volume `pgdata`) | solo in rete Docker |
| `api` | migrazioni + demo sintetica all'avvio, poi FastAPI | http://127.0.0.1:8100/api/v1 (documentazione su `/docs`) |
| `worker` | coda dei lavori, un documento alla volta | reti `default` ed `esposti_interna` |
| `motore-finto` | finto motore, contratto 1.3, porta 8080 (con l'indice dei lotti sintetici, sotto) | `http://motore-finto:8080` (solo in rete Docker) |
| `backoffice` | Vite, inoltra `/api` all'API | http://127.0.0.1:5173 |

La porta 8000 dell'host è occupata da un servizio di Windows: per questo l'API è pubblicata su **8100**.
L'archivio dei documenti sta nel volume `archivio` (mai nel repository).

Dopo una modifica al backend: `docker compose up -d --build`. I sorgenti del backoffice (`src/`) sono
montati in sola lettura: Vite ricarica al volo; dopo un cambio di dipendenze serve `--build`.

Stato: `curl -s http://127.0.0.1:8100/api/v1/salute` (database, archivio, coda, motore con versioni;
`503` solo se database o archivio non funzionano; motore assente, non pronto o con contratto di altra versione
principale = `"degradato"` con `200`).

## Avvio con il motore vero

Il motore vero (repository `classificatore-esposti-v2`) è un servizio `motore`, porta 8080, agganciato
alla rete `esposti_interna`. Si avvia dal suo repository; qui basta indicare l'URL:

```
MOTORE_URL=http://motore:8080 docker compose up -d
```

`MOTORE_URL` diventa `ESPOSTI_MOTORE_URL` di `api` (per `/salute`) e `worker`.
L'applicazione aspetta ogni analisi fino a `ESPOSTI_MOTORE_TIMEOUT_SECONDI` (default **2100 s**), più del
tempo massimo del motore vero (`tempo_max_s = 1800`, circa 45 s per pagina trascritta): così è il motore a
dichiarare `tempo_scaduto`, non l'applicazione. I temporanei del worker stanno su tmpfs (`/tmp/esposti-lavoro`). Senza la variabile si usa
`http://motore-finto:8080`. Lo stack parte anche se il motore vero non c'è: i lavori restano in coda e
`/salute` dice `"motore": {"stato": "irraggiungibile"}`. Per tornare al finto: `docker compose up -d`.

La demo dell'avvio (`python -m api.demo`) usa **sempre** il finto nello stesso processo: i suoi file sono
sintetici, fatti per gli scenari del finto. Al motore vero arrivano solo i documenti caricati dal backoffice.

## Utenti demo

Password di tutti: `password-sintetica-1` (solo sviluppo).

| Utente | Ruolo |
|---|---|
| `gestore_delle_pratiche` | smistatore (vede tutto, assegna, carica nuovi esposti) |
| `op.vet` | operatore di Medicina Veterinaria |
| `op.igp` | operatore di Igiene pubblica |
| `admin` | amministratore (uffici, utenti e importazioni in blocco; non vede le pratiche) |

La demo crea 8 pratiche sintetiche analizzate dal finto e ne assegna alcune agli uffici. È ripetibile:
se c'è già, non rifà nulla.

## Caricare i documenti

Come **smistatore**: menu **Smistamento** → **«Carica un nuovo esposto»** (si apre il riquadro) → campo
**«Documenti (anche più di uno)»** → pulsante **«Carica e analizza»**.

- Si accettano **PDF, Word (.doc, .docx) e RTF**; altri formati vengono rifiutati prima dell'invio.
- Con più file si sceglie **«Una pratica per ogni file»** (predefinito) oppure **«Tutti i file in una sola
  pratica»**. Titolo, protocollo e comune facoltativi valgono solo quando si crea una pratica sola.
- I file si inviano uno alla volta, con la barra di avanzamento; per ogni documento compare la pratica creata
  (link «Aprila») e lo stato dell'analisi, aggiornato da solo: *In coda per il motore*, *In analisi*,
  *Analizzato*, *Analisi non disponibile (codice)*. Le pratiche analizzate compaiono poi in «Da smistare».

## Importazione in blocco di documenti storici

I documenti si importano da una **cartella della macchina montata in sola lettura** come radice `/import` di
`api` e `worker` (`IMPORT_DIR`; senza, una cartella vuota del repository). Si importa una sua **sottocartella**:
dal browser non arriva mai un percorso, la pagina sceglie solo tra le sottocartelle elencate dal server.
Ogni PDF, Word (.doc, .docx) o RTF diventa una **pratica storica** (già chiusa, mai in Smistamento né in Inbox);
gli altri file si saltano e si contano; un file già presente (stessa impronta) non si importa due volte.
A lotto analizzato il worker ricalcola i collegamenti tra i documenti (protocollo proprio/richiamato, anno
dedotto entro 18 mesi, proposte «stesso luogo») e i documenti collegati finiscono nella stessa pratica.

Con i **lotti sintetici** (`docs/collaudo/lotti/lotto1`, `lotto2`) e il finto motore:

```
IMPORT_DIR=./docs/collaudo/lotti docker compose up -d --build
```

- **dalla pagina**: `admin` → **Importazioni** → Cartella `lotto1` → (eventualmente «Solo prova») →
  **Avvia importazione**; la pagina segue il lotto (file esaminati, importati, già presenti, doppioni, saltati
  per formato, errori, analisi, collegamenti). «Riprendi» per un lotto in errore; «Ricalcola i collegamenti»
  rifà il ricalcolo su tutto l'archivio;
- **dal comando** (stessa regola sulle cartelle; scorre il lotto nel suo processo, le analisi le fa il worker):

```
docker compose exec worker python -m api.importa cartella lotto1 --prova   # solo conteggi
docker compose exec worker python -m api.importa cartella lotto1           # importa (o riprende un lotto interrotto)
docker compose exec worker python -m api.importa stato                     # ultimi lotti, conteggi e analisi
docker compose exec worker python -m api.collega                           # ricalcolo dei collegamenti a mano
```

Atteso con i lotti sintetici: `lotto1` = 52 documenti in **20** pratiche storiche (una proposta «stesso luogo»
da confermare); `lotto1` di nuovo = nessun documento né analisi in più; `lotto2` = 5 documenti, **21** pratiche
(`docs/collaudo/lotti/atteso.json`). Il finto motore non legge i contenuti: per i documenti dei lotti risponde
con l'**indice per impronta** `docs/collaudo/lotti/finto_motore.json` (montato nel servizio `motore-finto`,
`MOTORE_FINTO_INDICE`), che riporta gli stessi dati stampati nei PDF. Si rigenerano tutti insieme con
`scripts/genera-lotto-sintetico.sh`.

Con il **motore vero** e una cartella di documenti (montata sempre in sola lettura, mai nel repository).
I nomi delle **sottocartelle** li vede l'amministratore nella pagina e restano nel lotto: usare nomi neutri
(per esempio `lotto-2026-12`), mai nomi di persone, indirizzi o protocolli. I nomi dei file invece non escono
mai: nei conteggi le estensioni sono solo tipi di file noti (le altre contano come «(altra)»), i file nascosti
(`._…`, `.cartella/…`) si saltano come «(nascosto)».

```
IMPORT_DIR=/percorso/della/cartella DEMO=0 MOTORE_URL=http://motore:8080 docker compose up -d
docker compose exec worker python -m api.importa cartella <sottocartella> --prova
docker compose exec worker python -m api.importa cartella <sottocartella>
```

Il motore analizza un documento alla volta (minuti per documento con le scansioni): `python -m api.importa stato`
o la pagina dicono a che punto è. Il worker scorre il lotto a blocchi di `ESPOSTI_IMPORT_FILE_PER_GIRO` file
(default 20) alternandoli con le analisi, così la coda del motore (anche per i caricamenti a mano) non si ferma.
Un'interruzione non fa danni: rilanciando lo stesso comando (o riavviando il worker) il lotto riparte dal file
successivo all'ultimo salvato. Nel lotto, nella pagina e nel registro solo conteggi.

### I documenti reali della workstation: `scripts/importa-reali.sh`

Fa tutti i passi in fila, da WSL: avvia motore e Ollama (`classificatore-esposti-v2`), azzera l'applicazione
(se contiene già documenti chiede di scrivere `AZZERA`), la avvia con il motore vero e con **solo**
`/home/lorenzo/vlm_pdf/documenti` montata in sola lettura come sottocartella `reali` (override generato in
`~/import-reali/compose.reali.yml`, fuori dal repository; la cartella superiore con `merged.csv` non si monta),
controlla che la cartella non sia scrivibile, crea `admin` e `gestore_delle_pratiche` con la password di
sviluppo (non usa `api.seed`, che aggiungerebbe pratiche sintetiche con protocolli inventati) e lancia la
prova, che stampa solo conteggi.

```
scripts/importa-reali.sh          # si ferma dopo la prova
scripts/importa-reali.sh --via    # stessi passi, poi l'importazione vera; stampa come seguirla
```

Per riavviare durante un'importazione non si rilancia lo script (azzererebbe): si usano le stesse variabili e
lo stesso override, come stampa lo script alla fine.

## Prove

Ogni suite gira in un **progetto compose separato** (`esposti-prove-<suite>`), con database su tmpfs,
archivio nuovo, nessuna porta sull'host e sempre il finto motore; alla fine si cancella tutto. Si possono
lanciare anche con lo stack di sviluppo acceso.

```
scripts/prove.sh                 # tutte, nell'ordine qui sotto
scripts/prove.sh backend         # pytest su PostgreSQL (database esposti_test)
scripts/prove.sh frontend        # tsc (typecheck) + vitest unit (backend simulato)
scripts/prove.sh live            # vitest: l'app vera contro API + worker + finto via HTTP, dati demo (+ importazione di prova)
scripts/prove.sh e2e             # Playwright (Chromium vero) contro lo stack completo
```

L'end-to-end (`e2e/`, immagine `mcr.microsoft.com/playwright:v1.63.0-noble`, `@playwright/test` 1.63.0)
carica dal backoffice un documento per ciascuno dei 9 scenari del finto (lettura pulita, riscontro,
manoscritto/incerto, formato non supportato, illeggibile, tempo scaduto, instabile, occupato, fuori
contratto), aspetta che il worker svuoti la coda, controlla nel backoffice testo, scheda, proposta,
avvisi ed errori, poi smistamento, validazione nella Inbox (temi accettati), percorso a pallini e
conflitto di versione fra due persone sulla stessa valutazione. Poi (`storiche-importazione.spec.ts`)
l'amministratore importa `lotto1` dalla pagina Importazioni (52 documenti, 20 pratiche storiche), lo reimporta
(nessun documento né analisi in più) e importa `lotto2` (21 pratiche); lo smistatore usa il filtro «Storiche»,
controlla il percorso a pallini con i protocolli e conferma una proposta «stesso luogo». Nelle prove `api` e
`worker` montano `docs/collaudo/lotti` come radice delle importazioni.

### Prova di aggancio con il motore vero

Usa la GPU (tramite il motore), dura alcuni minuti e **non** fa parte di `scripts/prove.sh`. Solo
documenti sintetici: quelli del motore (`classificatore-esposti-v2/tests/dati_sintetici`), montati in sola
lettura nel solo container della prova (`MOTORE_DATI_SINTETICI` per un altro percorso).

```
# 1. nel repository del motore (avvia anche Ollama; servizio "motore" sulla rete esposti_interna)
cd ~/classificatore-esposti-v2 && docker compose up -d motore
# 2. da qui: progetto separato e pulito (esposti-aggancio), worker e api verso http://motore:8080
scripts/prova-motore-vero.sh
```

Cosa fa (`e2e/motore-vero/aggancio.spec.ts`, `compose.motore-vero.yml`):
1. `/salute`: il motore vero risponde, è pronto, contratto `1.x`;
2. lo smistatore carica dal backoffice 6 documenti sintetici: PDF digitale, Word, email inoltrata
   scansionata, tre fogli scritti a mano;
3. il worker li manda al motore uno alla volta; la prova aspetta ogni risultato e stampa il tempo di
   analisi per documento;
4. per ogni documento: lettura incerta sui fogli a mano e non sulle stampe, scheda con frase e pagina
   per ogni voce, proposta con motivo e domanda decisiva, temi del vocabolario con frase, testo letto per
   pagina (dall'archivio);
5. smistamento a Medicina Veterinaria e Inbox dell'operatore: ogni documento c'è, con proposta, valutazione
   precompilata (esito e urgenza della proposta), temi proposti e avviso di lettura incerta.

Prima esecuzione (2026-10-21, 12/12 superati, modelli già caricati): digitale 22 s, Word 18 s, scansione di
2 pagine 72 s, fogli a mano 40–46 s; circa 4 minuti in tutto.

## Rigenerare schema OpenAPI e tipi del frontend

Dopo una modifica all'API:

```
scripts/genera-tipi.sh           # backend/api → frontend/backoffice/openapi.json → src/api/schema.d.ts
```

## Spegnere e azzerare

```
docker compose down              # spegne, i dati restano
docker compose down -v           # spegne e cancella database e archivio (al prossimo avvio: demo nuova)
```

### Ripartire da zero (per esempio per una prova con documenti reali)

Svuota pratiche, documenti con l'archivio, lavori e risultati del motore, protocolli e collegamenti dei
documenti, lotti di importazione, valutazioni, temi delle pratiche, attività, collegamenti, assegnazioni, cambi di stato, note e **registro delle azioni**, e rimette a
1 la numerazione delle pratiche. **Restano** uffici, utenti (con le password), sessioni, temi, vocabolari e
tipi di collegamento. Gira **solo con `ESPOSTI_AMBIENTE=sviluppo`** (quello del compose) e senza
`--conferma` non tocca nulla.

```
docker compose stop worker                                 # nessun lavoro a metà durante lo svuotamento
docker compose exec api python -m api.azzera               # mostra cosa svuoterebbe (solo conteggi)
docker compose exec api python -m api.azzera --conferma    # svuota
DEMO=0 MOTORE_URL=http://motore:8080 docker compose up -d  # riparte senza ricreare la demo, worker compreso
```

- **`DEMO=0`** serve sempre, finché si prova con documenti propri: senza, all'avvio `api` ricrea le 8
  pratiche demo sintetiche (`python -m api.demo` le rifà se non ne trova).
- Il registro è di sola aggiunta: lo svuotamento ne disattiva e riattiva i trigger nella stessa transazione,
  e la prima riga del registro nuovo è `sistema.azzera` (con i conteggi di ciò che è stato svuotato).
- **Documenti reali**: restano solo su questa workstation, nei volumi Docker `esposti-app_archivio`
  (documenti e testo estratto) e `esposti-app_pgdata` (schede, proposte, valutazioni). Mai nel repository,
  in chat o nei log. Finita la prova: di nuovo `python -m api.azzera --conferma`, oppure
  `docker compose down -v` (cancella anche uffici e utenti; al prossimo avvio torna la demo).

Se una prova si interrompe a metà: `docker compose -p esposti-prove-e2e down -v` (o `-backend`,
`-frontend`, `-live`), anche se `scripts/prove.sh` lo fa da solo alla successiva esecuzione.
