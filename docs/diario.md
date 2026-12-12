# Diario delle decisioni

Decisioni prese strada facendo, senza un confronto preventivo: data, cosa, perché.
Le decisioni di prodotto stabili finiscono anche in `backend/api/README.md` («Decisioni»).

## 2026-10-21 — ambiente Docker, salute, temi, versione della valutazione (Agente A, ramo `lorenzo`)

- **Compose con progetto `esposti-app`** nella radice; immagini costruite dai Dockerfile del repository
  (`backend/Dockerfile` unica per api, worker, finto motore e test; `frontend/backoffice/Dockerfile`;
  `e2e/Dockerfile`). Motivo: dipendenze installate una volta in build, avvio veloce, nessun `pip`/`npm` all'avvio.
- **Sorgenti del backend dentro l'immagine** (si ricostruisce con `--build`), **`src/` del backoffice montata**
  in sola lettura. Motivo: il backend deve essere riproducibile nelle prove; il frontend beneficia del
  ricaricamento al volo di Vite.
- **Container senza privilegi** (utente `esposti` uid 1000 nel backend, `node` nel backoffice). Motivo: igiene minima.
- **Database di sviluppo su volume `pgdata`**, **archivio su volume `archivio`**; `down -v` azzera entrambi.
  Un database `esposti_test` separato (creato da `docker/db/initdb.sql`) per pytest. Motivo: i test non
  devono mai toccare i dati dell'ambiente di sviluppo.
- **Healthcheck di PostgreSQL su `-h 127.0.0.1`**. Motivo: durante l'inizializzazione il server temporaneo
  ascolta solo sul socket; così il servizio risulta pronto solo dopo `initdb.sql`.
- **Reti**: `worker` **e `api`** su `default` + `esposti_interna` (esterna, interna senza internet);
  `motore-finto` solo su `default`. Motivo: `api` deve poter interrogare il motore vero per `/salute`;
  il finto non va sulla rete condivisa per non creare ambiguità di nomi con altri progetti.
- **`MOTORE_URL` → `ESPOSTI_MOTORE_URL`** di api e worker, default `http://motore-finto:8080`.
- **La demo usa sempre il finto nello stesso processo**, anche con il motore vero. Motivo: i suoi file sono
  sintetici e costruiti per gli scenari del finto; inviarli al motore vero darebbe risultati senza senso.
- **Finto motore**: `python -m motore.finto` legge `MOTORE_FINTO_HOST` (default `0.0.0.0`, adatto a Docker)
  e `MOTORE_FINTO_PORTA` (default 8080).
- **Worker**: crea la cartella temporanea se manca; all'avvio cancella le cartelle `esposti-*` rimaste da
  un'interruzione. Motivo: un documento non deve restare sulla macchina dopo un arresto brusco.
- **`/salute`**: 503 solo per database o archivio non funzionanti; motore irraggiungibile o contratto di
  versione principale diversa = `degradato` con 200. Motivo: senza motore le persone lavorano comunque
  e i lavori aspettano in coda; un 503 farebbe anche fallire l'healthcheck e bloccare lo stack quando il
  motore vero non c'è. Timeout verso il motore: 2 s. Nessun URL o messaggio interno nella risposta.
- **Compatibilità del contratto** in `/salute`: stessa versione principale (`1.x`). Motivo: le versioni
  minori del contratto aggiungono, non rompono (da confermare quando il contratto passerà a 2.0).
- **Archivio: nuovo metodo `verifica()`** nell'interfaccia (scrive e cancella un file di prova). Motivo:
  `/salute` non deve conoscere l'implementazione; SharePoint dovrà implementarlo a sua volta.
- **Temi non toccati accettati** (decisione del coordinatore): il backend li conferma a nome di chi valida
  e lo scrive nel registro con `implicito: true`. Il backoffice continua a inviare tutte le decisioni
  (i temi proposti partono già su «Conferma»: si invia ciò che si vede) e lo dice con una riga nel modulo.
- **Versione della valutazione** (decisione del coordinatore): campo `versione` nel corpo, `null` = «non
  c'era ancora». Anche una creazione concorrente (due persone che partono entrambe da nessuna valutazione)
  dà 409. Il 409 ha `codice: "valutazione_modificata"` per distinguerlo dagli altri conflitti; il backoffice
  ricarica la pratica, riparte dalla valutazione salvata da altri e avvisa. La versione della pratica
  (`pratica.versione`) resta separata e non cambia con il salvataggio di una bozza.
- **Decisioni «da confermare» del README del backend**: tutte confermate così come erano (restituzione,
  limite di accesso, amministratore, IN_ANALISI → DA_SMISTARE, ritentativi, registro delle letture,
  attività, «senza riscontro», collegamenti, chi crea le pratiche). Motivo: coerenti con il piano e coperte
  da test; nessun caso d'uso visto finora le contraddice.
- **Prove in progetti compose separati** (`esposti-prove-<suite>`), database su tmpfs, nessuna porta
  sull'host, sempre il finto, `down -v` prima e dopo. Motivo: «database pulito a ogni esecuzione» e
  nessun conflitto con lo stack di sviluppo acceso. Un solo comando: `scripts/prove.sh`.
- **End-to-end con Playwright 1.63.0** (immagine `mcr.microsoft.com/playwright:v1.63.0-noble`), Chromium.
  Motivo: versione stabile di settembre 2026, non l'ultimissima. Il browser raggiunge il backoffice come
  `http://backoffice:5173`: per questo Vite accetta l'host da `VITE_HOST_AMMESSI`.
- **Scenari del finto: sono 9, non 8** (lettura pulita, riscontro, manoscritto/incerto, formato/.pages,
  illeggibile, scaduto, instabile, occupato, invalido): l'end-to-end li copre tutti.
- **Intervallo del worker 0,5 s nelle prove** (2 s in sviluppo). Motivo: prove più rapide, stessa logica.

## 2026-10-21 — correzioni dopo la revisione (Agente A, ramo `lorenzo`)

- **Timeout dell'applicazione 2100 s** (era 600). Motivo: il motore vero ha `tempo_max_s = 1800`
  (circa 45 s per pagina trascritta); con un'attesa più lunga è il motore a dichiarare `tempo_scaduto`
  e l'applicazione non abbandona un lavoro che sta ancora andando.
- **Codici HTTP in `stato()` del client**: il corpo conta più del codice. Corpo conforme = si usa
  (anche il 404 del motore riavviato, `errore_interno` ritentabile); corpo non conforme con codice ≠ 200 =
  `MotoreIrraggiungibile`, ritentabile; corpo non conforme con 200 = `risultato_non_valido`. Motivo: un
  500 o un URL sbagliato non sono un risultato fuori contratto e non devono bloccare per sempre il documento.
- **`/salute` con motore «non_pronto»**: motore raggiungibile ma con `stato` diverso da `pronto` →
  motore `non_pronto`, generale `degradato` (200). Motivo: il motore vero dice `non_pronto` se manca il
  modello o i digest non coincidono; i lavori non andrebbero avanti.
- **Contratto 1.2** (versione minore): `richiesta_non_valida` (422, non ritentabile), anche nel finto;
  annotati `acquisizione` sempre `ocr` nel motore vero, `frase` convenzionale del protocollo dal nome del
  file, `.eml` non supportato. `Risultato.versione_contratto` deve essere `1.x` (qualunque minore). Motivo:
  allineare il contratto a ciò che il motore vero fa davvero; la regola delle versioni minori lo consente.
- **Protocollo: numero + anno**, con una colonna calcolata dal database (`chiave_protocollo`, migrazione
  0006) invece che in Python. Motivo: il protocollo si scrive in più punti (creazione, modifica, worker); una
  colonna generata è sempre coerente e indicizzabile. Spazi intorno alla barra e maiuscole non contano;
  gli zeri iniziali sì (non si sa se `12` e `0000012` siano lo stesso protocollo).
- **Temporanei del worker su tmpfs** (`/tmp/esposti-lavoro`, 1 GB): il documento scaricato non tocca mai
  il disco del container, come nel motore.

## 2026-10-21 — aggancio con il motore vero (coordinatore)

- **Prova di aggancio separata da `scripts/prove.sh`** (`scripts/prova-motore-vero.sh`,
  `compose.motore-vero.yml`, `e2e/motore-vero/`). Motivo: usa la GPU e dura minuti; le prove normali
  restano veloci e sempre con il finto.
- **Documenti della prova: quelli sintetici del motore**, montati in sola lettura nel solo container
  Playwright, con gli stessi nomi dichiarati della prova del motore. Motivo: sono fatti per il motore vero
  (scansioni, scrittura a mano); non si copiano qui per non duplicare file del motore. Nessuna cartella di
  lavoro del motore è montata.
- **Controlli sui temi**: ogni tema proposto deve stare nel vocabolario e avere la frase; si richiede che
  almeno un documento ne abbia, non tutti. Motivo: un documento può legittimamente non riguardare nessun
  tema (per esempio un riscontro generico); la qualità dei temi la giudica Lorenzo.

## 2026-10-22 — caricamento dal backoffice e ripartenza da zero (coordinatore)

- **Caricamento in Smistamento rifatto** (`componenti/CaricaDocumenti.tsx`): solo PDF, Word e RTF
  (rifiuto prima dell'invio); con più file, una pratica per file (predefinito) o tutte in una;
  invio un file alla volta con avanzamento (XMLHttpRequest, perché fetch non espone l'avanzamento
  del caricamento); stato dell'analisi di ogni documento da `GET /lavori/{id}` ogni 3 s finché il
  lavoro non è completato o in errore. Motivo: le prove con molti documenti propri, uno per pratica.
- **Formato non supportato nell'end-to-end**: il modulo ora rifiuta `.pages`; la prova verifica il
  rifiuto e crea quella pratica dall'API, così il percorso d'errore del motore resta coperto.
- **`python -m api.azzera`**: un unico TRUNCATE delle 12 tabelle legate alle pratiche (si riferiscono
  l'una all'altra), trigger del registro disattivati e riattivati nella stessa transazione, prima riga
  del registro nuovo `sistema.azzera`; numerazione da 1; archivio svuotato (radici sospette rifiutate).
  Restano anche le sessioni, perché gli utenti restano. Il test lavora in una transazione annullata e
  non riavvia la numerazione, per non toccare i dati degli altri test.
- **`DEMO=0`** nel compose: senza, all'avvio `api` ricreerebbe le pratiche demo dopo lo svuotamento.

## 2026-10-27 — collaudo manuale (coordinatore)

- **`docs/collaudo/checklist.md`**: 117 prove in 13 aree, ognuna con codice, ruolo, passi, atteso, esito e
  note. Khalil: caricamento, motore, registro, amministrazione, robustezza (48); Syed: accesso,
  smistamento, Inbox, pratica, fascicoli, Gestione pratiche e Home (51); permessi e privacy a entrambi,
  in modo indipendente (18). Motivo: Khalil conosce motore e backend; Syed parte dai flussi
  dell'interfaccia, che gli fanno conoscere l'applicazione.
- **Documenti di collaudo** in `docs/collaudo/dati/`, generati da `scripts/genera-dati-collaudo.sh`
  (container usa e getta con reportlab, python-docx, Pillow): PDF digitale, scansione di email
  inoltrata (solo immagine), Word, RTF, vuoto, danneggiato, formati non ammessi, riscontro con lo stesso
  protocollo e un file per scenario del finto motore. Eccezione mirata nel `.gitignore`. Per il motore
  vero si usano anche i sintetici del motore (non copiati qui).
- **Prove non ancora possibili** segnate nella checklist come tali: suggerimento dell'ufficio
  (SMI-07, N/A), valutazioni ATS (GES-06: atteso elenco vuoto), registro generale (REG-04 via `psql`).
- **Esiti**: copia personale della checklist e riepilogo in `docs/collaudo/esiti-<nome>.md`; modello di
  issue `.github/ISSUE_TEMPLATE/collaudo.yml` (etichetta `collaudo`).

## 2026-11-30 — riparazione dopo i commit diretti in dev (coordinatore)

- **Migrazione doppia**: `0002_rinomina_utente_gestore_delle_pratiche` (Khalil) aveva lo stesso numero di
  `0002_registro_immutabile…`: due teste, l'API non partiva. Rinumerata `0007` dopo `0006`, contenuto
  invariato. Verificata su database vuoto (upgrade, downgrade a 0006 e a base, di nuovo upgrade) e su
  database con la demo creata alla 0006 con il vecchio nome utente (upgrade rinomina, downgrade riporta).
- **Rami**: Khalil aveva portato il lavoro direttamente in `dev`; `backend`, `frontend` e `lorenzo`
  riallineati a `dev` per avanzamento rapido (nessuna storia riscritta). Dal suo commit non ancora in
  `dev` presa solo la modifica a `scripts/ripara-accessi.bat` (applica le migrazioni prima di riparare
  gli accessi: sensata, ora che la migrazione è in coda alla catena); non i file `.bak` né la sua
  rinumerazione `0007`/`0008`, sostituita dalla nostra.
- **File di collaudo di Khalil** rinominati senza spazi: `checklist-khalil.md`, `esiti-khalil.md`.
- **AMM-07 (issue #1)**: il server permetteva già di cambiare ruolo e ufficio (`PATCH /utenti/{id}`), ma
  la pagina non lo offriva. Aggiunto il dialogo «Ruolo e ufficio» in Utenti; il registro `utente.modifica`
  porta ora ruolo e ufficio di prima e di dopo (solo codici e id). Le sessioni dell'utente si chiudono,
  come già per ruolo e disattivazione. Test di server (perimetro delle pratiche, sessioni, registro,
  ufficio disattivato, solo amministratore) e di interfaccia.

## 2026-11-30 — contratto 1.3, importazione in blocco, pratiche storiche, collegamenti tra documenti (Agente A, ramo `lorenzo`)

- **Contratto 1.3 lato applicazione** (specifica del coordinatore): `protocolli` e `da_cache` obbligatori solo per
  risultati `1.3+`; un risultato 1.0–1.2 resta valido e `protocolli` si ricava da `protocollo` (un elemento,
  «richiamato» se riscontro con «rif» nella frase). Nel modello: `numero` sempre 7 cifre (altrimenti risultato
  fuori contratto), **al massimo un proprio** (verificato), `scheda.luogo` facoltativo. Motivo: il contratto
  eseguibile deve fermare ciò che lo viola, come per le altre regole.
- **`pratica.protocollo` = protocollo proprio** (dalla 1.3). L'esempio del riscontro del finto ha ora un proprio
  (`0003390/2025`) e richiama l'esposto (`0003177/2025`); il test che si aspettava il «Rif.» è stato aggiornato.
  Conseguenza: nella demo il riscontro non si collega più alle due pratiche del seed per «stesso protocollo»
  (quelle non hanno documenti): accettato, è il cambio di significato voluto dal contratto.
- **Finto motore 1.3** (`finto-1.3.0`): cache in memoria per impronta (`da_cache: true`, `documento.id` della
  richiesta attuale; `DELETE` non la svuota), `cache.voci` in `/v1/salute`, scenari per nome `verbale` e
  `senza_anno`. **Convenzione per i lotti sintetici**: un **indice per impronta sha256**
  (`MOTORE_FINTO_INDICE`, file `docs/collaudo/lotti/finto_motore.json`, o `crea_app(indice=...)` nei test) con
  tipo, data, comune, luogo, protocolli e tema; ha la precedenza sul nome del file. Motivo: niente numeri di
  protocollo nei nomi dei file (il motore vero potrebbe prenderli come «proprio da nome file») e funziona per
  ogni formato (anche .docx e .rtf).
- **Collegamenti «stesso protocollo» a livello pratica: mantenuti** (calcolati a ogni lettura, come prima),
  accanto ai nuovi **collegamenti tra documenti** (`collegamento_documento`). Motivo: valgono per i protocolli
  scritti a mano e per le pratiche senza documenti analizzati (seed, test, collaudo PRA-06); toglierli avrebbe
  rotto comportamenti già collaudati. In lettura una coppia di pratiche compare una volta sola per tipo; le
  proposte una volta per pratica (basta confermarne una); `n_collegate` conta pratiche distinte.
- **Regole di unione**: resta la pratica dell'esposto più vecchio (data del documento, poi del protocollo, poi
  dell'arrivo); senza esposti quella del documento più vecchio. Si spostano **tutti** i documenti delle
  pratiche sorgenti (con lavori e risultati); le sorgenti restano con `unita_in_id`, senza documento principale,
  nascoste dagli elenchi ma apribili per id (la scheda dice dove sono finiti i documenti); le catene si
  appiattiscono; alla destinazione si copiano protocollo, data e comune se mancano. I temi restano sulla
  pratica svuotata; le chiavi d'archivio dei documenti non cambiano. Motivo: niente si cancella, tutto resta
  tracciato, e una pratica è sempre un gruppo intero.
- **Pratiche vive**: i gruppi da unire si calcolano solo sui documenti di pratiche storiche; un collegamento
  storica–viva si vede (anche nel percorso: riscontro concluso) ma non sposta documenti.
- **Decisioni delle persone**: `confermato` e `rimosso` non si toccano mai; un automatico o una proposta non più
  sostenuti dai dati si tolgono. La **conferma** fa subito il ricalcolo (che unisce se le pratiche sono storiche);
  la **rimozione** non separa documenti già uniti (separare una pratica: non fatto).
- **Proposte «stesso luogo»**: solo tra gruppi e pratiche diverse (niente proposte inutili dentro la stessa
  pratica). Normalizzazione degli indirizzi: minuscole, senza accenti e punteggiatura, «v.»→via, «p.zza»→piazza,
  «n.» tolto, comune in coda tolto.
- **Ricalcolo**: su tutto l'archivio a fine lotto, a mano (`python -m api.collega`, pulsante) e dopo una
  conferma; dopo l'analisi di un documento **caricato a mano** si aggiornano solo i suoi collegamenti, senza
  unire. Un ricalcolo alla volta (`pg_advisory_xact_lock`). Registro: `collegamenti.ricalcola` con motivo,
  conteggi, id e tipi dei collegamenti nuovi e delle unioni; `pratica.unisci` / `pratica.svuota` per ogni unione.
  500 documenti (250 coppie) in pochi secondi, verificato da un test.
- **Pratiche storiche** (canale `importazione_storica`): a fine analisi `CHIUSA` (anche se l'analisi fallisce),
  nuova transizione di sistema `IN_ANALISI → CHIUSA`; escluse da Smistamento e Inbox anche se finissero in
  `DA_SMISTARE`/`DA_VALIDARE`; **non si riaprono né si chiudono** (409), così non restano bloccate in uno stato
  che nessun elenco mostra. Lo smistatore può **attribuirle a un ufficio** (assegnazione registrata, lo stato
  resta `CHIUSA`; cambiare ufficio chiede il motivo): così l'operatore vede le storiche del suo ufficio.
  Nei **Fascicoli** le storiche entrano anche con il tema solo **proposto** dall'IA (nessuno le valida),
  mostrato come proposta; i temi di una storica si confermano o scartano anche da chiusa.
- **Importazione**: il lotto lo crea la pagina (o il comando) e lo scorre il **worker** tra un lavoro e
  l'altro; il comando lo scorre nel suo processo. Un lotto alla volta (`pg_try_advisory_lock` di sessione: si
  libera anche se il processo muore). Un processo interrotto lascia il lotto «in corso» e il worker lo
  riprende; un guasto o una cartella sparita lo mettono «in errore», da riprendere a mano. La ripresa riscorre
  tutta la cartella: i file già importati da quel lotto contano come importati, gli altri doppioni come «già
  presenti», gli identici nello stesso lotto come «doppioni nel lotto». Formati: .pdf, .doc, .docx, .rtf
  (anche nelle sottocartelle); vuoti e troppo grandi sono errori contati; link simbolici ignorati.
- **Cartelle**: la pagina elenca le sottocartelle della radice fino a tre livelli (senza nascoste e senza link
  simbolici); il server accetta solo una di quelle. Nel lotto si salva la **cartella relativa** (serve per
  riprenderlo): è l'unico testo non numerico, scelto dall'amministratore tra quelle preparate sulla macchina.
  Il titolo della pratica storica è il nome del file senza estensione (solo nel database, come per il
  caricamento a mano).
- **Doppioni nel caricamento a mano**: `409` `documento_gia_presente` con la pratica che contiene il file
  (numero, stato, ufficio; l'id solo se la si vede: stessa eccezione dei riferimenti a pratiche collegate);
  lo stesso file due volte nella stessa richiesta: `422`. Una richiesta entra tutta o niente (i file già messi
  in archivio dalla richiesta si tolgono). I test che caricavano più volte lo stesso contenuto ora usano
  contenuti unici; nella checklist di collaudo una nota e la prova CAR-13.
- **Docker**: `api` e `worker` montano `${IMPORT_DIR:-./docker/import-vuota}:/import:ro`
  (`ESPOSTI_IMPORT_RADICE=/import`); nelle prove la radice sono i lotti sintetici; `motore-finto` monta
  `docs/collaudo/lotti` in sola lettura per l'indice.
- **Lotti sintetici nel repository** (`docs/collaudo/lotti/`, eccezione nel `.gitignore` come per
  `docs/collaudo/dati/`): 52 + 5 documenti, generati in modo riproducibile (PDF `invariant`, .docx con date
  fisse) da `docs/collaudo/genera_lotti.py` in un container usa e getta. I test del backend si costruiscono i
  propri lotti (l'immagine del backend non contiene `docs/`), con la stessa convenzione dell'indice.
- **Amministrazione → Importazioni** (solo `admin`, solo conteggi); il ricalcolo a mano è dell'amministratore.
  `python -m api.azzera` svuota anche protocolli, collegamenti tra documenti e lotti.
- **Migrazione 0008** in coda alla catena; upgrade e downgrade provati su database vuoto e con dati (il
  downgrade riporta le storiche al canale `import_cartella` e cancella lotti, protocolli e collegamenti tra
  documenti; poi di nuovo upgrade, downgrade a base, upgrade).

## 2026-11-30 — correzioni dopo la revisione di R (Agente A, ramo `lorenzo`)

- **Estensioni nei conteggi (B1)**: si riporta un'estensione solo se ha la forma `.[a-z0-9]{1,8}` **e** è un tipo
  di file noto (elenco in `importazione.py`); tutto il resto conta come «(altra)», i file senza estensione come
  «(senza estensione)». Più stretto della sola forma chiesta da R: «relazione.Bianchi» ha la forma di
  un'estensione ma è un pezzo di nome. Gli altri testi del lotto e del registro sono codici, numeri e id.
- **Nomi non UTF-8 e guasti su un file (B2)**: nome del file e titolo normalizzati (`os.fsencode` +
  `errors="replace"`); qualunque errore su un file si annulla, si conta (`errore_file`, `nome_non_valido`,
  `lettura`, `archivio`) e il lotto prosegue; nel log solo id del lotto, posizione e tipo dell'eccezione.
  Le sottocartelle con nome non UTF-8 non si offrono nella pagina.
- **Nascosti (D1)**: file e cartelle che cominciano con «.» dentro la cartella scelta non si importano e si
  contano come «(nascosto)»; non entrano nel numero di file mostrato nella pagina.
- **Ordine dei lock (D2)**: conferma/rimozione di un collegamento e salvataggio di un risultato del motore
  prendono **prima** il lock del ricalcolo, poi le righe, come il ricalcolo. La chiusura di un lotto è in
  try/except con rollback: un errore non fa uscire il worker dal giro, si riprova al giro dopo.
- **Doppioni simultanei (D3)**: `pg_advisory_xact_lock(727003, hashtext(sha256))` attorno a controllo e
  inserimento, sia nel caricamento a mano sia nella scansione. Niente indice unico: un database di sviluppo
  usato per il collaudo prima della deduplica può già contenere documenti identici, e la migrazione fallirebbe.
- **Scansione a blocchi (S1)**: il worker scorre `ESPOSTI_IMPORT_FILE_PER_GIRO` file (20) per giro, poi un
  lavoro del motore, poi il blocco dopo. Ogni file si chiude con un commit che contiene documento **e**
  conteggi: la ripresa riparte dal file dopo l'ultimo salvato (prima ripartiva da capo); «importazione.inizia»
  si registra solo all'avvio e alla ripresa di un lotto in errore. Conseguenza: un file presente due volte nella
  cartella e **già in archivio da un altro lotto** conta due volte come «già presente» (non più una come
  «doppione nel lotto»): reimportare `lotto1` dà ora 53 già presenti. La **prova** non scrive nulla e resta
  in un solo giro (i doppioni li riconosce in memoria).
- **Uffici diversi (S2, decisione del coordinatore)**: due pratiche storiche si uniscono solo se hanno lo stesso
  ufficio o se al più una ne ha uno; la pratica che resta prende l'ufficio (nel registro `pratica.unisci`);
  con uffici diversi il collegamento si vede ma i documenti non si spostano (`gruppi_con_uffici_diversi`).
- **Registro del ricalcolo (S3)**: solo conteggi e al massimo 50 id dei collegamenti nuovi (`id_nuovi`); le
  unioni restano nelle righe `pratica.unisci` / `pratica.svuota`.
- **Nomi delle sottocartelle (S4)**: in `docs/avvio.md` l'indicazione di usare nomi neutri (`lotto-2026-12`).
- **Prova automatica della migrazione (S5)**: nella suite backend, su un database creato apposta, head → dati
  storici e collegamenti → 0007 → head.

## 2026-11-30 — ultime correzioni (N1–N3, Agente A, ramo `lorenzo`)

- **Cartella cambiata tra due giri (N1)**: nel lotto si salva l'impronta sha256 dell'elenco ordinato dei percorsi
  relativi (un hash, non i nomi). Se alla ripresa l'elenco è cambiato (file aggiunti, tolti o rinominati) la
  posizione non vale più: si riparte da 0 con conteggi nuovi (`ripartenze` + 1, registro
  `importazione.cartella_cambiata`, solo con il numero di file già esaminati). Un documento di questo lotto
  caricato **prima** dell'inizio del passaggio conta come importato; dopo, è una copia nella cartella
  («doppione nel lotto»). Le chiavi interne (`_impronta_elenco`, `_inizio_passaggio`, `_impronte_viste`)
  non escono mai: pagina, comando e registro mostrano solo i conteggi pubblici.
- **Prova a blocchi (N2)**: anche la prova si scorre a blocchi; le impronte dei file da importare già incontrati
  restano nel lotto tra un giro e l'altro (impronte sha256, non nomi) e si tolgono a fine prova.
- **File orfani (N3)**: se il commit del file fallisce dopo il salvataggio in archivio, il file si toglie
  dall'archivio e si conta tra gli errori. **Caso residuo**: con un arresto brusco del processo tra il
  salvataggio in archivio e il commit resta un file nell'archivio senza documento (nessun dato nel database,
  nessun conteggio); si rimuove con una pulizia degli orfani dell'archivio, da fare insieme alla migrazione
  verso SharePoint (piano, sezione 4).

## 2026-11-30 — aggancio con il motore vero sui lotti sintetici (coordinatore)

- Motore 2.3.0 (contratto 1.3, `classificatore-esposti-v2` `76dec81`), applicazione `eb9dc45`, lotti
  `docs/collaudo/lotti/` montati in sola lettura (`IMPORT_DIR=./docs/collaudo/lotti DEMO=0
  MOTORE_URL=http://motore:8080`), RTX 5060 Ti, un documento alla volta.
- **Lotto 1** (57 file: 52 da importare, 1 doppione, 4 saltati per formato): 20 pratiche, tutte uguali
  ad `atteso.json` (nessuna pratica mista, nessun gruppo spezzato); tipo di documento 52/52; ogni
  documento con il suo protocollo proprio; 30 collegamenti per richiamo, 1 per stesso proprio, 3 con anno
  dedotto, 4 proposte «stesso luogo». Tempi senza cache: 16–22 s per documento (mediana 18 s, PDF
  digitali, Word e RTF di una pagina), 15,5 minuti per il lotto.
- **Lotto 1 importato di nuovo**: nessun documento e nessuna analisi in più.
- **Lotto 2** (5 nuovi, 1 già presente): 21 pratiche, tutte come atteso, tipi 57/57.
- **Secondo giro sul codice finale** con l'archivio dell'applicazione azzerato: il motore risponde dalla
  sua cache (`da_cache`), 57 documenti in 0,4 minuti, stessi gruppi.
- Stima per i 457 documenti reali senza cache: tra 2,5 e 4 ore (i reali hanno più pagine e molte
  scansioni: 18–26 s per un digitale, 40–75 s per manoscritti e scansioni di 2 pagine).

## 2026-12-01 — script per l'importazione dei documenti reali (coordinatore)

- `scripts/importa-reali.sh [--via]`: motore, azzeramento, avvio con il motore vero e la cartella reali in
  sola lettura, utenti, prova (solo conteggi); con `--via` anche l'importazione vera. Non lanciato dal
  coordinatore: lo lancia Lorenzo.
- **Si monta solo `vlm_pdf/documenti`**, come `/import/reali` tramite un override generato fuori dal
  repository (`~/import-reali/compose.reali.yml`), perché il comando di importazione sceglie una sottocartella
  della radice e montare `vlm_pdf` intera esporrebbe `merged.csv`. Meccanismo provato con un lotto sintetico al
  posto dei reali: la cartella risulta in sola lettura e il comando la vede. Lo script controlla comunque che
  non sia scrivibile e si ferma se lo è.
- **Utenti senza `api.seed`**: il seed crea anche otto pratiche sintetiche con protocolli inventati, che
  finirebbero tra i reali (e potrebbero collegarsi a loro per protocollo). Lo script crea solo `admin` e
  `gestore_delle_pratiche`, ripetibile; provato sull'ambiente sintetico.
- **Protezione**: se l'ambiente contiene già documenti, l'azzeramento chiede di scrivere `AZZERA`; per
  riprendere un'importazione interrotta si riavvia con le stesse variabili e lo stesso override (stampati
  dallo script), mai rilanciando lo script.
