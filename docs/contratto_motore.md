# Contratto del motore — versione 1.3

Questo documento definisce **l'unico punto di contatto** tra l'applicazione
(questo repository) e il motore di classificazione (`classificatore-esposti-v2`,
repository separato). Nessuna delle due parti legge file, cartelle o database
dell'altra: si scambiano solo i messaggi descritti qui.

Tutti gli esempi sono **sintetici** (comuni, persone, protocolli inventati).

---

## 1. Ruoli

| Parte | Responsabilità |
|---|---|
| **Applicazione** (`backend/motore`, worker) | tiene la coda dei lavori; prende **un lavoro alla volta**; scarica il documento dall'archivio in una cartella temporanea; lo invia al motore; salva il risultato; cancella la copia temporanea |
| **Motore** (servizio Docker separato) | riceve un documento, lo analizza, restituisce il risultato; **non conserva il documento** dopo la consegna del risultato; conserva il **risultato** (anche il testo delle pagine) nella sua **cache locale** (sezione 3.4); non scrive contenuti dei documenti nei log |

**Cache del motore (dalla 1.3).** Un documento con la stessa impronta `sha256` e la stessa `versione_motore`
non si rianalizza: il motore restituisce il risultato salvato (`da_cache: true`). La cache sta sulla macchina,
in un **volume dedicato del motore** (mai nelle cartelle di lavoro dei dati reali), contiene **solo risultati**
(anche il testo delle pagine) ed è **cancellabile per intero**. `DELETE /v1/analisi/{id}` cancella il lavoro,
non la cache.

L'unità di lavoro è **un documento**. Una pratica con tre documenti genera tre
lavori. Il risultato della pratica è quello del suo *documento principale*
(vedi [piano](piano.md)).

---

## 2. Trasporto

HTTP/JSON tra due servizi della stessa rete Docker. URL di base da
configurazione (`MOTORE_URL`, es. `http://motore:8080`). Il motore non è
esposto fuori dalla rete interna.

Il modello è **asincrono**: l'analisi (soprattutto OCR di fogli scritti a
mano) può durare minuti.

| Metodo | Percorso | Scopo |
|---|---|---|
| `GET` | `/v1/salute` | stato, versione del motore e del contratto |
| `POST` | `/v1/analisi` | consegna un documento; risponde `202` con l'id del lavoro |
| `GET` | `/v1/analisi/{id_lavoro}` | stato del lavoro e, se concluso, risultato |
| `DELETE` | `/v1/analisi/{id_lavoro}` | l'applicazione conferma di aver salvato il risultato: il motore cancella tutto ciò che resta del lavoro |

**Uno alla volta**: l'applicazione non invia un nuovo lavoro finché il
precedente non è concluso. Se il motore riceve un lavoro mentre è occupato
risponde `429` con `Retry-After`; l'applicazione riprova più tardi.

### 2.1 `GET /v1/salute`

```json
{
  "stato": "pronto",
  "versione_motore": "2.3.0",
  "versione_contratto": "1.3",
  "occupato": false,
  "cache": { "voci": 412 }
}
```

`cache` è facoltativo (dalla 1.3): quante voci ha la cache dei risultati.

### 2.2 `POST /v1/analisi`

`multipart/form-data` con due parti:

- `documento`: il file (PDF, immagine, `.docx`…). **`.eml` per ora non è supportato dal motore vero**:
  risponde con l'errore `formato_non_supportato` (sezione 5);
- `metadati`: JSON

```json
{
  "versione_contratto": "1.3",
  "id_lavoro": "6f1c2a0e-8b7d-4d5e-9a31-0c2b9e4f7a10",
  "documento": {
    "id": "d2b5c7e1-3a4f-4b8e-9c10-5e6f7a8b9c0d",
    "nome_file": "esposto_pollaio.pdf",
    "tipo_mime": "application/pdf",
    "sha256": "9f2c…e41a"
  },
  "contesto": {
    "protocollo_noto": "0005120/2025",
    "canale": "caricamento_manuale"
  }
}
```

- `id_lavoro` lo genera l'applicazione: un secondo invio con lo stesso id
  non crea un secondo lavoro (idempotenza).
- Il motore verifica `sha256`; se non coincide risponde `422`
  `impronta_non_coincide`.
- Metadati mancanti o malformati (JSON non valido, `id_lavoro` o `documento`
  incompleti): `422` `richiesta_non_valida`, non ritentabile (dalla 1.2).
- `contesto` è facoltativo e serve solo come aiuto (es. protocollo già
  noto dall'arrivo); il motore restituisce comunque ciò che legge nel
  documento.

Risposta `202`:

```json
{ "id_lavoro": "6f1c2a0e-8b7d-4d5e-9a31-0c2b9e4f7a10", "stato": "in_coda" }
```

### 2.3 `GET /v1/analisi/{id_lavoro}`

Mentre lavora:

```json
{ "id_lavoro": "6f1c…7a10", "stato": "in_corso", "avanzamento": { "pagine_lette": 1, "pagine_totali": 3 } }
```

Concluso: `stato: "completato"` e il campo `risultato` (sezione 3).
In errore: `stato: "errore"` e il campo `errore` (sezione 5).

---

## 3. Risultato

Il risultato descrive **un documento**. Le voci della scheda portano sempre
la **frase del documento** che le giustifica, e la pagina dove si trova.

```json
{
  "versione_contratto": "1.3",
  "versione_motore": "2.3.0",
  "documento": { "id": "d2b5…9c0d", "sha256": "9f2c…e41a" },
  "da_cache": false,

  "tipo_documento": {
    "valore": "esposto",
    "motivo": "Il mittente è un privato che descrive un problema e chiede un intervento."
  },

  "protocollo": {
    "numero": "0005120/2025",
    "data": "2025-04-11",
    "frase": "Prot. n. 0005120/2025 del 11/04/2025",
    "pagina": 1
  },
  "protocolli": [
    { "numero": "0005120", "anno": 2025, "anno_dedotto": false, "data": "2025-04-11", "ruolo": "proprio",
      "fonte": "testo", "frase": "Prot. n. 0005120/2025 del 11/04/2025", "pagina": 1 }
  ],

  "pagine": [
    {
      "numero": 1,
      "acquisizione": "testo_nativo",
      "testo": "Prot. n. 0005120/2025 del 11/04/2025\nOggetto: esposto per pollaio…",
      "lettura_incerta": false,
      "motivo_incertezza": null
    },
    {
      "numero": 2,
      "acquisizione": "ocr_manoscritto",
      "testo": "Io sottoscritto … circa 40 galline + 6 oche tenute a meno di 10 metri dalla mia finestra …",
      "lettura_incerta": true,
      "motivo_incertezza": "Foglio scritto a mano: nomi, date e numeri vanno controllati sull'originale."
    }
  ],
  "lettura_incerta": true,

  "scheda": {
    "data_doc":     { "valore": "2025-04-09", "frase": "Castelrovo, 9 aprile 2025", "pagina": 2 },
    "comune":       { "valore": "Castelrovo", "frase": "residente in Castelrovo, via dei Gelsi", "pagina": 2 },
    "luogo":        { "valore": "via dei Gelsi, Castelrovo", "frase": "residente in Castelrovo, via dei Gelsi", "pagina": 2 },
    "ambito": [
      { "valore": "Medicina Veterinaria", "frase": "circa 40 galline + 6 oche", "pagina": 2 },
      { "valore": "Igiene pubblica", "frase": "odore insopportabile soprattutto d'estate", "pagina": 2 }
    ],
    "ambito_altro": null,
    "problematica": [
      { "valore": "Condizioni igieniche carenti", "frase": "escrementi accumulati lungo la rete", "pagina": 2 },
      { "valore": "Odori molesti", "frase": "odore insopportabile soprattutto d'estate", "pagina": 2 }
    ],
    "problematica_altro": null,
    "elementi": [
      { "valore": "Presenza escrementi", "frase": "escrementi accumulati lungo la rete", "pagina": 2 },
      { "valore": "Precedenti segnalazioni", "frase": "ho già avvisato i vigili due volte", "pagina": 2 }
    ],
    "elementi_altro": null
  },

  "proposta": {
    "esito": "Accolto",
    "urgenza": "Bassa",
    "azione": ["Sopralluogo congiunto"],
    "motivo": "Chi segnala, dove e cosa sono indicati: istanza completa. La situazione dura da mesi e i vigili sono già stati avvisati due volte, quindi urgenza ridotta.",
    "domanda_decisiva": "L'esposto indica chi segnala, dove e qual è il problema?",
    "da_verificare_sull_originale": [
      "Numero degli animali (pagina 2, manoscritto)",
      "Data del documento (pagina 2, manoscritto)"
    ]
  },

  "temi": [
    {
      "valore": "Animali da reddito",
      "motivo": "Galline e oche tenute in un cortile privato.",
      "frase": "circa 40 galline + 6 oche",
      "pagina": 2
    }
  ]
}
```

### 3.1 Significato dei campi

| Campo | Obbligatorio | Note |
|---|---|---|
| `tipo_documento.valore` | sì | vocabolario `tipo_documento` |
| `protocollo` | no | il protocollo **proprio** del documento nella forma storica (`"0005120/2025"`; `/AAAA` solo se l'anno è scritto, non se dedotto); `null` se non c'è un proprio. **Dalla 1.3 cambia significato**: prima era il primo protocollo trovato (in un riscontro spesso il «Rif. Prot.» dell'esposto); ora il riferimento all'esposto sta in `protocolli` con `ruolo: richiamato` |
| `protocolli[]` | sì, dalla 1.3 (anche vuota) | tutti i protocolli citati nel documento: sezione 3.3 |
| `da_cache` | sì, dalla 1.3 | `true` se il risultato viene dalla cache del motore (sezione 3.4) |
| `pagine[]` | sì | una voce per pagina, in ordine; `testo` può essere vuoto |
| `pagine[].acquisizione` | sì | `testo_nativo` (testo già presente nel file), `ocr` (stampato scansionato), `ocr_manoscritto` (scritto a mano), `nessuna` (pagina non leggibile). **Il motore vero oggi scrive sempre `ocr` per le pagine trascritte** (non distingue `ocr_manoscritto`): l'applicazione lo mostra come informazione e non ci basa nessuna logica; l'incertezza si legge da `lettura_incerta` |
| `pagine[].lettura_incerta` | sì | `true` se il motore non è sicuro del testo di quella pagina |
| `lettura_incerta` | sì | `true` se almeno una pagina è incerta; produce l'avviso in pratica |
| `scheda.*` | sì (anche vuoti) | voce singola: oggetto o `null`; voce multipla: lista, anche vuota |
| `scheda.*.frase` | sì per ogni voce valorizzata | testo **letterale** del documento; massimo 300 caratteri. Eccezione: quando il protocollo è ricavato dal **nome del file**, la frase è convenzionale, `(nome del file) …`, con `pagina: 1`, e non è testo del documento |
| `scheda.*_altro` | no | testo libero quando il valore non è nel vocabolario |
| `scheda.luogo` | no (dalla 1.3) | `{valore, frase, pagina}` o `null`: indirizzo o luogo dei fatti («via dei Gelsi 3, Castelrovo»); serve all'applicazione per **proporre** collegamenti tra documenti dello stesso posto |
| `proposta.esito`, `urgenza` | sì | vocabolari `esito`, `urgenza` |
| `proposta.azione` | sì | lista (anche vuota), vocabolario `azione` |
| `proposta.motivo` | sì | perché la proposta, in italiano semplice, mostrato all'operatore |
| `proposta.domanda_decisiva` | sì | la domanda del percorso di valutazione che ha determinato l'esito |
| `proposta.da_verificare_sull_originale` | sì | lista (anche vuota) di cose da controllare sul documento originale |
| `temi[]` | sì | uno o più temi proposti per il fascicolo (vocabolario `tema`); l'operatore li conferma |

Date in formato ISO `AAAA-MM-GG`. Testo in UTF-8.

### 3.2 Dove finisce ogni parte nell'applicazione

| Parte del risultato | Dove viene salvata |
|---|---|
| `pagine[]` (testo estratto) | **accanto al documento**, nell'archivio (SharePoint / cartella locale), come `<id_documento>.testo.json`; nel database solo riferimento e impronta |
| `tipo_documento`, `protocollo`, `lettura_incerta`, `scheda` (con `luogo`), `proposta`, `temi` | database (`risultato_motore`) |
| `protocolli[]` | database (`protocollo_documento`, uno per protocollo citato; l'ultimo risultato del documento sostituisce i precedenti): base dei **collegamenti tra documenti** |

La proposta **non diventa mai** da sola la valutazione della pratica: precompila
il modulo, e decide l'operatore.

### 3.3 Protocolli (dalla 1.3)

Ogni elemento di `protocolli`:

```json
{
  "numero": "0005120",
  "anno": 2025,
  "anno_dedotto": false,
  "data": "2025-04-11",
  "ruolo": "proprio",
  "fonte": "testo",
  "frase": "Prot. n. 0005120/2025 del 11/04/2025",
  "pagina": 1
}
```

| Campo | Note |
|---|---|
| `numero` | sempre **7 cifre**, senza anno |
| `anno` | intero o `null` |
| `anno_dedotto` | `true` se l'anno **non** è scritto accanto al numero né nella data del protocollo, ma ricavato dalla data del timbro o del documento |
| `data` | data del protocollo se scritta («del 11/04/2025»), altrimenti `null` |
| `ruolo` | `proprio`: il protocollo assegnato a **questo** documento (timbro di protocollo, intestazione «Prot. n. … del …» in testa, nome del file); **al massimo uno** per documento. `richiamato`: protocollo di un altro documento citato nel testo («rif. prot.», «riferimento», «in riscontro a», «in risposta a», «vs. nota/prot.», «ns. prot.», «Vs. rif.», «nota prot. n. … del …», «a seguito della segnalazione prot. …» e simili) |
| `fonte` | `testo` o `nome_file`. Dal nome del file si ricava un proprio (anno `null`) solo se il testo non ha già un proprio e il numero non è già tra i richiamati; la `frase` è allora convenzionale, `(nome del file) …` |
| `frase` | letterale, massimo 300 caratteri |
| `pagina` | dove si trova la frase |

- **Anno mancante**: se il documento ha una data (timbro, data del documento) si usa quell'anno con
  `anno_dedotto: true`; altrimenti `anno: null`.
- **Ordine**: il proprio per primo, poi i richiamati nell'ordine delle pagine. **Niente doppioni** (stesso
  numero, anno e ruolo: si tiene la prima occorrenza).

L'applicazione usa i protocolli per collegare i documenti: richiamato = proprio di un altro documento (numero e
anno), o stesso proprio; con l'anno mancante o dedotto su un lato, solo se le date dei due documenti sono entro
18 mesi (piano, sezione 3.7 bis).

### 3.4 Cache e `da_cache` (dalla 1.3)

- Stessa impronta `sha256` e stessa `versione_motore`: il motore non rianalizza; restituisce il risultato
  salvato con `documento.id` della **richiesta attuale** e `"da_cache": true` (altrimenti `false`). Il lavoro
  passa comunque per gli stati del contratto (può concludersi subito).
- La cache è sulla macchina del motore, in un volume dedicato, solo risultati, cancellabile per intero
  (sezione 1). `DELETE /v1/analisi/{id}` cancella il lavoro, non la cache.

### 3.5 Compatibilità con la 1.2

L'applicazione accetta 1.2 e 1.3 (e ogni `1.x`). Con un risultato 1.2 (senza `protocolli` né `da_cache`)
ricava `protocolli` da `protocollo`: un solo elemento, con `ruolo: richiamato` se il tipo è `riscontro_ats` e
la frase contiene «rif», altrimenti `proprio`; numero portato a 7 cifre, anno scritto o, se manca, quello della
data del protocollo. Dalla 1.3 `protocolli` e `da_cache` sono obbligatori: un risultato 1.3 che non li ha è
fuori contratto.

---

## 4. Vocabolari

I valori sono **codici testuali stabili**. L'applicazione tiene i vocabolari in
tabella; un valore sconosciuto non fa fallire il salvataggio ma viene
segnalato (e mostrato come "valore non riconosciuto").

Esito, urgenza, azione, ambito, problematica ed elementi sono **gli elenchi
del modulo di valutazione ATS**, con le stesse etichette: così proposta
dell'IA e valutazione dell'operatore si confrontano campo per campo.

| Vocabolario | Scelta | Valori (versione 1.3) |
|---|---|---|
| `tipo_documento` | singola | `esposto`, `inoltro_per_competenza`, `richiesta_ente`, `riscontro_ats`, `lettera_avvocato`, `integrazione`, `verbale_sopralluogo` (dalla 1.3: verbale di sopralluogo, accertamento, ispezione o controllo, di ATS, Polizia Locale, Carabinieri forestali o altro ente), `altro` |
| `ambito` | multipla | `Medicina Veterinaria`, `Igiene pubblica`, `Disturbo/rumori`, `ARPA`, `Altro` (elenco attuale, vedi 4.1) |
| `problematica` | multipla | `Maltrattamento animale`, `Abbandono animale`, `Condizioni igieniche carenti`, `Odori molesti`, `Rumori persistenti`, `Uccisione`, `Condizione di inidonea detenzione`, `Altro` |
| `elementi` | multipla | `Ferite/sofferenza animale`, `Presenza escrementi`, `Odori molesti`, `Rumori persistenti`, `Rischio sanitario`, `Foto/allegati`, `Precedenti segnalazioni`, `Animali liberi o randagi`, `Omessa custodia`, `Altro` |
| `esito` | singola | `Accolto`, `Archiviato`, `Da approfondire`, `Altro`, `Invio Modulo` |
| `urgenza` | singola | `Bassa`, `Normale`, `Alta`, `Immediata` |
| `azione` | multipla | `Sopralluogo`, `Sopralluogo congiunto`, `Contatto segnalante`, `Richiesta integrazione`, `Trasmissione ad altro ente` |
| `tema` | multipla | `Cani`, `Gatti e colonie feline`, `Animali da reddito`, `Avvelenamenti` (l'elenco crescerà) |

Quando il valore è `Altro`, il testo libero va nel campo `*_altro`
corrispondente (`ambito_altro`, `problematica_altro`, `elementi_altro`).

### 4.1 Ambito: elenco storico e elenco attuale

La direzione ha chiesto di passare a un nuovo elenco di ambiti. Il motore
**produce solo l'elenco attuale**. L'applicazione **accetta anche quello
storico** (le valutazioni ATS già compilate lo usano) e lo converte così:

| Elenco storico | → Elenco attuale |
|---|---|
| `Veterinario` | `Medicina Veterinaria` |
| `Igiene pubblica` | `Igiene pubblica` |
| `Disturbo/rumori` | `Disturbo/rumori` |
| `Colonia felina` | `Medicina Veterinaria` |
| `Allevamento/detenzione animali` | `Medicina Veterinaria` |
| `Altro` | `Altro` |
| — | `ARPA` (nuovo, senza corrispondente storico) |

`Colonia felina` e `Allevamento/detenzione animali` confluiscono in
`Medicina Veterinaria`; la distinzione non si perde, perché resta nel
**tema** (`Gatti e colonie feline`, `Animali da reddito`). L'applicazione
conserva sempre anche il valore originale.

---

## 5. Errori

```json
{
  "id_lavoro": "6f1c…7a10",
  "stato": "errore",
  "errore": {
    "codice": "documento_illeggibile",
    "messaggio": "Nessuna pagina contiene testo riconoscibile.",
    "ritentabile": false
  }
}
```

| Codice | Ritentabile | Significato |
|---|---|---|
| `formato_non_supportato` | no | tipo di file non gestito |
| `documento_illeggibile` | no | nessun testo ricavabile |
| `impronta_non_coincide` | sì | il file è arrivato danneggiato |
| `tempo_scaduto` | sì | analisi oltre il tempo massimo del motore |
| `occupato` | sì | (solo come `429`) un altro lavoro è in corso |
| `richiesta_non_valida` | no | (come `422` a `POST /v1/analisi`) metadati mancanti o malformati; dalla 1.2 |
| `errore_interno` | sì | qualunque altro errore |

`messaggio` non contiene mai testo del documento.

Codici HTTP di `GET /v1/analisi/{id_lavoro}`: il corpo conta più del codice. Un corpo
conforme (anche con `404`, per esempio un lavoro che il motore non conosce più dopo un
riavvio, con `errore_interno` ritentabile) si usa così com'è; un corpo non conforme con un
codice diverso da `200` (500 testuale, `{"detail": "Not Found"}` di un URL sbagliato, un
proxy) è un guasto e si ritenta; un corpo non conforme con `200` è un risultato fuori
contratto (`risultato_non_valido`, non si ritenta). Dopo 3 tentativi falliti
l'applicazione porta la pratica in `DA_SMISTARE` con l'avviso "analisi non
disponibile": il lavoro umano non si blocca.

---

## 6. Esempi sintetici

### 6.1 Esposto digitato, nessuna incertezza (risultato abbreviato)

```json
{
  "versione_contratto": "1.3",
  "versione_motore": "2.3.0",
  "documento": { "id": "a1…", "sha256": "…" },
  "da_cache": false,
  "tipo_documento": { "valore": "esposto", "motivo": "Email di un privato che segnala animali in difficoltà." },
  "protocollo": { "numero": "0004512/2025", "data": "2025-04-08", "frase": "Protocollo 0004512/2025", "pagina": 1 },
  "protocolli": [ { "numero": "0004512", "anno": 2025, "anno_dedotto": false, "data": "2025-04-08", "ruolo": "proprio", "fonte": "testo", "frase": "Protocollo 0004512/2025", "pagina": 1 } ],
  "pagine": [
    { "numero": 1, "acquisizione": "testo_nativo", "testo": "Buonasera, in via delle Robinie a Borgoverde ci sono cinque cani in un recinto senza riparo, uno zoppica…", "lettura_incerta": false, "motivo_incertezza": null }
  ],
  "lettura_incerta": false,
  "scheda": {
    "data_doc": { "valore": "2025-04-07", "frase": "inviato il 7 aprile 2025 alle 21:15", "pagina": 1 },
    "comune": { "valore": "Borgoverde", "frase": "in via delle Robinie a Borgoverde", "pagina": 1 },
    "luogo": { "valore": "via delle Robinie, Borgoverde", "frase": "in via delle Robinie a Borgoverde", "pagina": 1 },
    "ambito": [ { "valore": "Medicina Veterinaria", "frase": "cinque cani in un recinto", "pagina": 1 } ],
    "ambito_altro": null,
    "problematica": [ { "valore": "Condizione di inidonea detenzione", "frase": "in un recinto senza riparo", "pagina": 1 } ],
    "problematica_altro": null,
    "elementi": [ { "valore": "Ferite/sofferenza animale", "frase": "uno zoppica", "pagina": 1 } ],
    "elementi_altro": null
  },
  "proposta": {
    "esito": "Accolto",
    "urgenza": "Normale",
    "azione": ["Sopralluogo congiunto"],
    "motivo": "Luogo e problema sono precisi; un animale è ferito, quindi urgenza non bassa.",
    "domanda_decisiva": "Ci sono animali feriti o in pericolo immediato?",
    "da_verificare_sull_originale": []
  },
  "temi": [ { "valore": "Cani", "motivo": "Cani detenuti in un recinto.", "frase": "cinque cani in un recinto", "pagina": 1 } ]
}
```

### 6.2 Foglio scritto a mano, lettura incerta

È l'esempio completo della sezione 3 (pollaio a Castelrovo).

### 6.3 Riscontro ATS: protocollo proprio + quello dell'esposto richiamato

```json
{
  "tipo_documento": { "valore": "riscontro_ats", "motivo": "Lettera di ATS al segnalante che riferisce l'esito del sopralluogo." },
  "protocollo": { "numero": "0003390/2025", "data": "2025-05-06", "frase": "Prot. n. 0003390/2025 del 06/05/2025", "pagina": 1 },
  "protocolli": [
    { "numero": "0003390", "anno": 2025, "anno_dedotto": false, "data": "2025-05-06", "ruolo": "proprio", "fonte": "testo", "frase": "Prot. n. 0003390/2025 del 06/05/2025", "pagina": 1 },
    { "numero": "0003177", "anno": 2025, "anno_dedotto": false, "data": null, "ruolo": "richiamato", "fonte": "testo", "frase": "Rif. Prot. 0003177/2025", "pagina": 1 }
  ],
  "da_cache": false,
  "lettura_incerta": false,
  "proposta": {
    "esito": "Accolto",
    "urgenza": "Bassa",
    "azione": [],
    "motivo": "È la risposta di ATS a un esposto già trattato: nessuna nuova azione.",
    "domanda_decisiva": "Il documento è una risposta di ATS a un esposto esistente?",
    "da_verificare_sull_originale": []
  },
  "temi": [ { "valore": "Cani", "motivo": "Riferito a un cane tenuto alla catena.", "frase": "il cane tenuto alla catena", "pagina": 1 } ]
}
```

L'applicazione collega automaticamente il riscontro all'esposto il cui protocollo **proprio** è
`0003177/2025`; nel percorso della pratica il passo "Riscontro" passa da *atteso* a *concluso*, con il
protocollo proprio del riscontro (`0003390/2025`). In 1.2 `protocollo` era `"0003177/2025"` (il «Rif.»):
dalla 1.3 è il proprio.

### 6.4 Errore

```json
{ "id_lavoro": "…", "stato": "errore", "errore": { "codice": "formato_non_supportato", "messaggio": "Tipo di file .pages non gestito.", "ritentabile": false } }
```

### 6.5 Verbale di sopralluogo che richiama l'esposto (1.3, abbreviato)

```json
{
  "tipo_documento": { "valore": "verbale_sopralluogo", "motivo": "Verbale redatto dalla Polizia Locale durante un sopralluogo congiunto con ATS." },
  "protocollo": { "numero": "0005342/2025", "data": "2025-04-28", "frase": "Prot. n. 0005342/2025 del 28/04/2025", "pagina": 1 },
  "protocolli": [
    { "numero": "0005342", "anno": 2025, "anno_dedotto": false, "data": "2025-04-28", "ruolo": "proprio", "fonte": "testo", "frase": "Prot. n. 0005342/2025 del 28/04/2025", "pagina": 1 },
    { "numero": "0005120", "anno": 2025, "anno_dedotto": false, "data": "2025-04-11", "ruolo": "richiamato", "fonte": "testo", "frase": "a seguito della segnalazione prot. n. 0005120/2025 del 11/04/2025", "pagina": 1 }
  ],
  "da_cache": false,
  "scheda": {
    "data_doc": { "valore": "2025-04-25", "frase": "In data 25/04/2025", "pagina": 1 },
    "comune": { "valore": "Castelrovo", "frase": "si sono recati in via dei Gelsi 3, Castelrovo", "pagina": 1 },
    "luogo": { "valore": "via dei Gelsi 3, Castelrovo", "frase": "si sono recati in via dei Gelsi 3, Castelrovo", "pagina": 1 }
  }
}
```

### 6.6 Protocollo senza anno: anno dedotto dalla data del documento (1.3, abbreviato)

```json
{
  "tipo_documento": { "valore": "riscontro_ats", "motivo": "Lettera di ATS che risponde a una segnalazione indicata solo con il numero di protocollo." },
  "protocollo": { "numero": "0002210", "data": null, "frase": "Prot. n. 0002210", "pagina": 1 },
  "protocolli": [
    { "numero": "0002210", "anno": 2026, "anno_dedotto": true, "data": null, "ruolo": "proprio", "fonte": "testo", "frase": "Prot. n. 0002210", "pagina": 1 },
    { "numero": "0009031", "anno": 2026, "anno_dedotto": true, "data": null, "ruolo": "richiamato", "fonte": "testo", "frase": "in riscontro alla vs. nota prot. n. 9031", "pagina": 1 }
  ],
  "da_cache": false,
  "scheda": { "data_doc": { "valore": "2026-02-03", "frase": "Pievalta, 3 febbraio 2026", "pagina": 1 } }
}
```

Gli esempi completi, eseguibili, sono in `backend/motore/contratto/esempi/` (`riscontro.json`,
`verbale_sopralluogo.json`, `protocollo_senza_anno.json`, …).

---

## 7. Regole di evoluzione

- `versione_contratto` segue `MAGGIORE.MINORE`. Aggiungere campi facoltativi
  o valori di vocabolario = versione minore; togliere o rinominare campi =
  versione maggiore, concordata da entrambe le parti.
- L'applicazione ignora i campi che non conosce e accetta qualunque versione
  minore della stessa principale (`1.x`); una versione principale diversa è un
  risultato fuori contratto e, in `/salute`, un motore «contratto_diverso».
- Ogni modifica a questo documento passa dal ramo `backend` con revisione.
- Il **finto motore** dell'applicazione implementa esattamente questo
  contratto ed è il riferimento per i test di contratto.

---

## 8. Storico delle versioni

| Versione | Modifiche |
|---|---|
| 1.0 | prima stesura |
| 1.1 | vocabolari fissati sugli elenchi del modulo ATS; `lettera_avvocato` tra i tipi di documento (il motore la produce già); ambito: elenco attuale + conversione dall'elenco storico (4.1) |
| 1.3 | `protocolli` (tutti i protocolli citati, `proprio`/`richiamato`, anno scritto o dedotto) e `da_cache` obbligatori; `protocollo` diventa il protocollo **proprio** (cambio di significato); `scheda.luogo` facoltativo; tipo `verbale_sopralluogo`; cache dei risultati del motore (sezioni 1 e 3.4) e `cache` facoltativo in `/v1/salute`; con un risultato 1.2 l'applicazione ricava `protocolli` da `protocollo` (3.5). Motore `2.3.0` |
| 1.2 | codice d'errore `richiesta_non_valida` (`422`, non ritentabile) per metadati malformati; regola sui codici HTTP di `GET /v1/analisi/{id}`; annotati: `acquisizione` del motore vero sempre `ocr` per le pagine trascritte, `frase` convenzionale quando il protocollo viene dal nome del file, `.eml` non ancora supportato. L'applicazione accetta qualunque `1.x` |
