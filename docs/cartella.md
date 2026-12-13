# SharePoint tramite OneDrive sincronizzato (Windows 11 + Docker)

Questa modalità usa la sincronizzazione OneDrive configurata sulla macchina ATS. SharePoint rimane il repository documentale; OneDrive mantiene una copia sincronizzata sulla macchina e Docker monta la cartella Windows nel backend e nel worker.

## Struttura prevista

La cartella indicata da `CARTELLA_SHAREPOINT` contiene le due aree gestite dall'applicazione e la cartella di ingresso:

```text
Esposti Veterinaria/
├── Lavoro/
├── Archivio/
└── Esposti/
    └── Documenti/       # PDF in ingresso, direttamente in questa cartella
```

L'applicazione crea le sottocartelle con il numero della pratica in `Lavoro` e `Archivio`. I PDF presenti direttamente in `Esposti/Documenti` vengono rilevati dal worker; per ciascun PDF viene creata una nuova pratica e una copia gestita in `Lavoro/<numero pratica>/`. L'originale resta in `Esposti/Documenti` e non viene spostato né modificato.

## Configurazione su Windows ATS

1. Configurare OneDrive sulla macchina ATS e sincronizzare la cartella SharePoint autorizzata.
2. Verificare che `Lavoro` e `Archivio` siano disponibili localmente (non solo segnaposto cloud). Per il funzionamento continuo, disattivare per queste due cartelle la funzione che libera spazio automaticamente e scegliere **Mantieni sempre su questo dispositivo**.
3. Nel file `.env` accanto a `compose.yml` impostare:

```env
ARCHIVIO_TIPO=cartella
CARTELLA_SHAREPOINT=C:/Users/UTENTE/OneDrive - ATS/Esposti Veterinaria
DEMO=0
```

Sostituire il percorso di esempio con quello reale della macchina ATS. Non inserire credenziali Microsoft Graph: questa modalità non le usa.
4. Avviare/ricreare lo stack con il normale comando di distribuzione dopo aver verificato il percorso. API e worker ricevono lo stesso bind mount Docker `/sharepoint`.

## Comportamento

- Un caricamento dall'applicazione viene scritto in `Lavoro/<numero pratica>/` e OneDrive lo sincronizza verso SharePoint.
- Un file aggiunto da SharePoint in `Lavoro` o `Archivio` viene rilevato dal worker a intervalli regolari e registrato nell'applicazione. Un file sciolto direttamente nella radice di una delle due aree diventa una pratica; un file in una sottocartella il cui nome corrisponde al numero pratica viene associato a quella pratica.
- I soli PDF aggiunti direttamente in `Esposti/Documenti` vengono acquisiti come nuove pratiche. L'originale resta nella cartella di ingresso; la copia gestita dall'applicazione viene salvata in `Lavoro/<numero pratica>/` e segue le normali regole di chiusura/riapertura.
- La scansione usa identificativo/etag e impronta SHA-256 per evitare reimportazioni; i file appena modificati vengono lasciati al giro successivo.
- Lo stato della pratica è la fonte per gli spostamenti: chiusa → `Archivio`; riaperta → `Lavoro`.
- La scansione attende almeno `ESPOSTI_SP_ETA_MINIMA_S` secondi dalla modifica per ridurre il rischio di leggere file ancora in sincronizzazione. L'impostazione predefinita è 120 secondi.
- La scansione periodica è configurata da `ESPOSTI_SP_INTERVALLO_SCANSIONE_S` (predefinito 60 secondi).

## Limiti e cautele

La presenza del file sul disco locale non dimostra da sola che OneDrive abbia completato l'upload a SharePoint. Il backend non può attestare lo stato remoto di sincronizzazione: la conferma va verificata in OneDrive/SharePoint. In caso di rete o OneDrive non disponibili, le modifiche locali possono restare in attesa di sincronizzazione. Non usare questa modalità finché il proprietario del sito non ha confermato che la cartella è autorizzata per l'applicazione e non è condivisa con flussi incompatibili.

Non avviare in produzione prima di un collaudo con documenti sintetici: caricamento app → SharePoint, inserimento SharePoint → app, chiusura/riapertura, riavvio di Docker e gestione di OneDrive disconnesso. La sincronizzazione OneDrive deve restare attiva mentre i container sono in funzione.
