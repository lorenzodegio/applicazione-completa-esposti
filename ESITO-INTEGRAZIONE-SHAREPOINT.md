# Esito integrazione SharePoint

## Contenuto

- Base: `applicazione-completa-esposti(2).zip`.
- Modifiche Claude: tutti i 22 file di `sharepoint-modifiche(1).zip` sono stati applicati al progetto.
- Aggiunta la cartella SharePoint `Da acquisire`.
- Cartella con più file: viene acquisita come una pratica sola quando contiene `_PRONTA.txt`.
- File singolo caricato direttamente nella radice di `Da acquisire`: viene acquisito come pratica autonoma dopo il tempo minimo configurato.
- Il marcatore `_PRONTA.txt` è monouso e viene eliminato dopo l'acquisizione.
- Le pratiche non chiuse vengono allineate a `Lavoro`; quelle chiuse ad `Archivio`.
- Aggiunto `compose.sharepoint.yml` autonomo: API e worker non montano `/dati` né `/import`; l’importazione da cartella locale è disattivata in modalità SharePoint.
- La cartella temporanea del worker è configurata su `/tmp/esposti-lavoro`, montata in memoria.
- Aggiunto `sharepoint.env.example` e istruzioni Linux.

## Verifiche eseguite qui

- Compilazione sintattica Python (`compileall`): superata.
- Sintassi YAML dei file Compose: superata.
- Test del client SharePoint con Graph simulato: **17 superati**.

## Verifiche non eseguite

- I test API/sincronizzazione che richiedono PostgreSQL di test non sono stati eseguiti in questo ambiente perché manca il modulo `pgserver`.
- Non è stato possibile eseguire Docker Compose in questo ambiente.
- Non è stato effettuato un collegamento a un tenant SharePoint reale.
- Non è stata verificata la migrazione 0009 su un database PostgreSQL reale.

## Limiti da considerare prima dell'uso reale

- Non è inclusa la migrazione dei documenti già presenti nell'archivio locale verso SharePoint. Se il database/archivio esistente contiene documenti, non attivare SharePoint su quel database senza una procedura di migrazione verificata.
- La sincronizzazione è periodica (default 60 secondi); il singolo file nella radice di `Da acquisire` attende inoltre il tempo minimo (default 120 secondi).
- Le cartelle di `Da acquisire` sono lotti monouso. Una volta acquisita una cartella, per documenti aggiuntivi va creata una nuova cartella.
- Prima di usare documenti ATS reali occorre collaudare con un sito SharePoint di test e documenti sintetici.

Il pacchetto è una versione integrata per prova tecnica, non una certificazione di prontezza per la produzione.


## Verifiche successive (6 dicembre 2026)

- Suite completa con PostgreSQL di prova (pgserver): **333 test superati, 0 falliti** (prima: 326 + 1 fallito).
- Corretto il test di migrazione che si aspettava ancora «0008» come ultima migrazione (ora legge la testa reale: 0009).
- Nuova prova integrata `api/tests/test_sharepoint_integrato.py` (5 scenari): client SharePoint vero contro un Graph finto, con
  API, worker e database. Conferma i due modi di funzionare e la regola «Lavoro = non chiuse, Archivio = chiuse».
- Corretto `python -m api.azzera`: ora svuota anche `sharepoint_elemento` (prima, dopo l'azzeramento, i file già visti non
  sarebbero più rientrati). Test di regressione aggiunto.
- Il segreto del client non compare più nel `repr` della configurazione SharePoint.
- Resta non verificato un collegamento a un tenant SharePoint reale e Docker Compose.
