# SharePoint come archivio dei documenti

L'applicazione può tenere i documenti delle pratiche su SharePoint invece che su una cartella della macchina
(`ESPOSTI_ARCHIVIO_TIPO=sharepoint`). La macchina elabora soltanto: riceve/legge i documenti in memoria temporanea,
analizza e salva il testo accanto al documento su SharePoint; non mantiene copie documentali persistenti locali.
Nel database restano scheda, proposta, valutazione e stati.

## Come funziona

```
<libreria>/
  Da acquisire/      ingresso per i documenti caricati direttamente su SharePoint
    nuova-pratica/
      esposto.pdf
      allegato.docx
      _PRONTA.txt     marcatore: la cartella è completa e può essere acquisita
    documento-sciolto.pdf
  Lavoro/             pratiche NON chiuse
    ESP-2026-000123/
      esposto.pdf
      esposto.testo.json
  Archivio/            pratiche CHIUSE
    ESP-2025-000044/
      …
```

**1. Caricamento dall'interfaccia.** Lo smistatore carica uno o più file dalla pagina Smistamento. Il server li
trasmette direttamente a SharePoint in `Lavoro/<numero pratica>/`, calcolando l'impronta durante il passaggio.
Con Docker, `/tmp` dell'API e del worker è montato in memoria (`tmpfs`): i file non vengono conservati in modo
permanente sul disco locale. Il testo estratto viene salvato accanto al documento su SharePoint.

**2. Caricamento direttamente su SharePoint.** Per creare pratiche dall'esterno dell'applicazione si usa
`Da acquisire`:

- **Più documenti della stessa pratica:** crea una cartella, carica tutti i documenti e, solo quando hai finito,
  crea al suo interno un file vuoto chiamato esattamente `_PRONTA.txt`. L'app acquisisce i documenti supportati
  della cartella come **un'unica pratica**, poi li porta in `Lavoro/<numero pratica>/`.
- **Un solo documento:** caricalo direttamente nella radice di `Da acquisire` (non dentro una sottocartella).
  Dopo almeno `ESPOSTI_SP_ETA_MINIMA_S` secondi viene acquisito come una pratica autonoma.
- **Cartella senza `_PRONTA.txt`:** non viene acquisita; resta in attesa. Il marcatore serve a non leggere una
  cartella mentre qualcuno sta ancora caricando gli allegati.
- I formati supportati sono PDF, Word e RTF. I doppioni non generano una seconda registrazione e i file originali
  non vengono cancellati da SharePoint.

La scansione è eseguita dal worker ogni `ESPOSTI_SP_INTERVALLO_SCANSIONE_S` secondi (60). I documenti acquisiti
diventano visibili nell'app dopo la registrazione nel database e seguono il normale flusso di analisi.

**3. Pratiche già organizzate in `Lavoro` o `Archivio`.** I file aggiunti direttamente a una cartella che ha il
numero di una pratica esistente vengono associati a quella pratica. I file sciolti in `Lavoro` possono creare
pratiche singole; i file in `Archivio` creano pratiche storiche chiuse. Per creare una nuova pratica con più file,
usare sempre `Da acquisire` e il marcatore `_PRONTA.txt`.

**4. Chiusura e riapertura.** La posizione segue lo stato della pratica: quando viene chiusa, i suoi documenti
passano da `Lavoro` ad `Archivio`; se viene riaperta, tornano in `Lavoro`. Lo decide l'applicazione in base allo
stato registrato nel database. L'allineamento viene eseguito dal worker.

Nel registro e nei log restano solo conteggi, mai nomi di file né contenuti.

## Predisposizione (una volta, a cura di chi amministra Microsoft 365)

1. **Registrare un'applicazione** in Microsoft Entra ID (accesso senza utente: *client credentials*). Annotare
   *Directory (tenant) ID* e *Application (client) ID*; creare un **segreto** (o, meglio, un certificato).
2. **Permesso minimo:** Microsoft Graph → autorizzazioni dell'applicazione → **`Sites.Selected`**, con consenso
   dell'amministratore. Poi dare all'applicazione l'accesso **in scrittura al solo sito** degli esposti
   (`POST /sites/{id-sito}/permissions` con `roles: ["write"]`). Così non vede gli altri siti di ATS.
3. Nel sito: una libreria di documenti (di solito «Documenti»). Le cartelle `Da acquisire`, `Lavoro` e `Archivio` si creano da sole.
4. Chi deve consultare i file direttamente su SharePoint riceve i permessi di lettura sul sito come d'abitudine.
   Attenzione: chi scrive su SharePoint lo fa in nome proprio, quindi **i permessi dell'applicazione sono
   indipendenti da quelli degli uffici**: l'applicazione continua a mostrare ogni pratica solo a chi di dovere,
   SharePoint no. Se serve la stessa riservatezza anche lì, va configurata sul sito.

## Configurazione

Variabili d'ambiente (vedi `backend/api/.env.example` e `compose.yml`; il segreto mai nel repository):

```
ESPOSTI_ARCHIVIO_TIPO=sharepoint
ESPOSTI_SP_TENANT_ID=…
ESPOSTI_SP_CLIENT_ID=…
ESPOSTI_SP_CLIENT_SECRET=…
ESPOSTI_SP_SITO=contoso.sharepoint.com:/sites/esposti
ESPOSTI_SP_LIBRERIA=Documenti
ESPOSTI_SP_CARTELLA_LAVORO=Lavoro
ESPOSTI_SP_CARTELLA_ARCHIVIO=Archivio
ESPOSTI_SP_INTERVALLO_SCANSIONE_S=60
ESPOSTI_SP_ETA_MINIMA_S=120
```

Con Docker: copiare `sharepoint.env.example` in `.env` accanto a `compose.yml`, compilare i valori richiesti e
avviare con il file override che smonta il volume documentale locale:

```bash
docker compose -p esposti-sharepoint-test -f compose.sharepoint.yml config
docker compose -p esposti-sharepoint-test -f compose.sharepoint.yml up -d --build
```

In questa modalità `DEMO=0` e il volume persistente `/dati` non viene montato su API e worker. Il database
PostgreSQL resta locale e conserva soltanto i metadati delle pratiche e delle analisi. `/tmp` resta in memoria
(`tmpfs`) per i passaggi transitori. `GET /api/v1/salute` controlla anche SharePoint (accesso, libreria, cartelle).

Dopo l'aggiornamento: `alembic upgrade head` (migrazione 0009: posizione dei documenti, file già esaminati, canale
`sharepoint`).

## Cose da sapere

- **Documenti già nell'archivio locale.** Non si leggono con l'archivio SharePoint attivo. Si parte da un'installazione
  vuota, oppure si fa prima la migrazione locale → SharePoint con verifica delle impronte (piano, sezione 4: non ancora
  scritta). Con SharePoint usare `DEMO=0`.
- **`python -m api.azzera` con SharePoint.** Svuota il database (anche la memoria dei file già esaminati) ma **non tocca i
  file su SharePoint**: alla scansione successiva ricompaiono come pratiche nuove.
- **Cartelle vuote in `Da acquisire`.** Dopo l'acquisizione i file passano in `Lavoro/<numero>`; la cartella di origine resta
  vuota e si può cancellare a mano.
- **Doppioni dall'interfaccia.** L'impronta si controlla dopo l'invio: un doppione viene rifiutato e il file appena
  inviato finisce nel cestino di SharePoint.
- **Un file modificato su SharePoint dopo l'importazione** (es. salvato di nuovo da Word) ha un'impronta diversa da quella
  registrata: una nuova analisi viene rifiutata («impronta diversa»); l'originale registrato non è più recuperabile
  dall'applicazione, ma SharePoint conserva le versioni.
- **Elenco completo a ogni scansione.** Va bene per migliaia di file; per archivi molto grandi si porta
  l'intervallo a qualche minuto, o si passa alle query *delta* di Graph (miglioria possibile).
- **Limiti di Graph:** carichi di file grandi a blocchi (già gestito), limitazione delle richieste 429 (si riprova
  rispettando `Retry-After`).

## Prove

- `documenti/tests/test_sharepoint.py`: il client contro un SharePoint finto in memoria (nessuna rete).
- `api/tests/test_sharepoint_sync.py`: scansione, acquisizione di cartelle pronte e file singoli, spostamento,
  caricamento dall'interfaccia (database vero).
- `api/tests/test_sharepoint_integrato.py`: tutto insieme, con il client vero contro il Graph finto (`documenti/tests/graph_finto.py`),
  l'API, il worker e il database: caricamento dall'interfaccia → `Lavoro/<numero>`, analisi in memoria, chiusura →
  `Archivio/<numero>`, riapertura → `Lavoro`; file messo a mano in `Lavoro`, in `Archivio`, in `Da acquisire` (con
  `_PRONTA.txt`) o nella cartella di una pratica esistente.
- **Non è stato provato contro un SharePoint reale.** Prima dell'uso: un sito di prova, una pratica sintetica
  caricata dall'interfaccia, una chiusa e riaperta, un file messo a mano in `Lavoro`.
