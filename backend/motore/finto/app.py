"""Finto motore: stessa forma del vero (contratto 1.3), risposte deterministiche.

Non legge il contenuto dei documenti. Sceglie il risultato così, nell'ordine:

1. **indice per impronta** (lotti sintetici di importazione): se lo `sha256` del documento è nell'indice
   (file JSON indicato da MOTORE_FINTO_INDICE, oppure `crea_app(indice=...)`), il risultato si costruisce
   dai dati dell'indice: tipo, data, comune, luogo, protocolli (proprio e richiamati), tema. L'indice lo
   scrive il generatore dei lotti (docs/collaudo/genera_lotti.py) con gli stessi dati stampati nei PDF;
2. altrimenti lo **scenario dal NOME** del file:

    nome contiene …            scenario
    --------------------------------------------------------------------------
    riscontro                  riscontro ATS con proprio + richiamato (esempio 6.3)
    verbale                    verbale di sopralluogo che richiama l'esposto (6.5)
    senza_anno                 protocolli senza anno, anno dedotto dalla data (6.6)
    manoscritto | incerto      foglio scritto a mano, lettura incerta (6.2)
    errore | .pages            formato_non_supportato, non ritentabile (6.4)
    illeggibile                documento_illeggibile, non ritentabile
    scaduto                    tempo_scaduto, ritentabile (fallisce sempre)
    instabile                  errore_interno la prima volta, poi riesce
    occupato                   la prima consegna riceve 429 + Retry-After
    invalido                   risultato che viola il contratto (frase > 300)
    (metadati malformati)      422 richiesta_non_valida, non ritentabile (1.2)
    (altro)                    esposto digitato, nessuna incertezza (6.1)

Cache (1.3, sezione 3.4): un documento con la stessa impronta già analizzato con successo non si rianalizza;
il risultato torna con `documento.id` della richiesta attuale e `da_cache: true`. La cache sta in memoria e
contiene solo risultati; `DELETE /v1/analisi/{id}` cancella il lavoro, non la cache.

Ogni lavoro passa da in_coda → in_corso → concluso a ogni interrogazione
(MOTORE_FINTO_INTERROGAZIONI, default 2). Si avvia anche da solo:
    uvicorn motore.finto.app:app --port 8080
"""
import copy
import hashlib
import json
import os
from pathlib import Path

from fastapi import FastAPI, File, Form, Response, UploadFile
from fastapi.responses import JSONResponse

from ..contratto import VERSIONE_CONTRATTO

ESEMPI = Path(__file__).resolve().parent.parent / "contratto" / "esempi"
VERSIONE_MOTORE = "finto-1.3.0"

# tipo di documento dell'indice → esempio da cui partire
BASE_PER_TIPO = {"riscontro_ats": "riscontro", "verbale_sopralluogo": "verbale_sopralluogo"}
TEMI_NOTI = {"Cani", "Gatti e colonie feline", "Animali da reddito", "Avvelenamenti"}


class StatoFinto:
    def __init__(self, indice: dict | None = None) -> None:
        self.lavori: dict[str, dict] = {}
        self.tentativi_per_nome: dict[str, int] = {}
        self.interrogazioni_per_concludere = int(os.environ.get("MOTORE_FINTO_INTERROGAZIONI", "2"))
        self.indice: dict[str, dict] = indice if indice is not None else carica_indice()
        self.cache: dict[str, dict] = {}   # sha256 → risultato (senza documento.id)

    def occupato(self) -> bool:
        return any(not j["concluso"] for j in self.lavori.values())


def carica_indice() -> dict[str, dict]:
    """Indice dei lotti sintetici: {"documenti": {sha256: dati}}. Nessun file = indice vuoto."""
    percorso = os.environ.get("MOTORE_FINTO_INDICE")
    if not percorso or not Path(percorso).is_file():
        return {}
    return json.loads(Path(percorso).read_text(encoding="utf-8")).get("documenti", {})


def _esempio(nome: str, **sostituzioni: str) -> dict:
    testo = (ESEMPI / f"{nome}.json").read_text(encoding="utf-8")
    for k, v in sostituzioni.items():
        testo = testo.replace("{{" + k + "}}", v)
    return json.loads(testo)


def _voce(valore, frase: str) -> dict | None:
    return {"valore": valore, "frase": frase[:300], "pagina": 1} if valore else None


def risultato_da_indice(dati: dict, documento_id: str, sha256: str) -> dict:
    """Risultato 1.3 costruito dai dati dell'indice (stessi testi stampati nel documento sintetico)."""
    tipo = dati["tipo"]
    r = _esempio(BASE_PER_TIPO.get(tipo, "lettura_pulita"), documento_id=documento_id, sha256=sha256)
    r["tipo_documento"] = {"valore": tipo, "motivo": f"Documento sintetico di tipo «{tipo}» (indice del finto motore)."}
    protocolli = [{"numero": p["numero"], "anno": p.get("anno"), "anno_dedotto": bool(p.get("anno_dedotto")),
                   "data": p.get("data"), "ruolo": p["ruolo"], "fonte": "testo", "frase": p["frase"][:300], "pagina": 1}
                  for p in dati.get("protocolli", [])]
    protocolli.sort(key=lambda p: p["ruolo"] != "proprio")   # il proprio per primo
    r["protocolli"] = protocolli
    proprio = next((p for p in protocolli if p["ruolo"] == "proprio"), None)
    r["protocollo"] = None if proprio is None else {
        "numero": proprio["numero"] + (f"/{proprio['anno']}" if proprio["anno"] and not proprio["anno_dedotto"] else ""),
        "data": proprio["data"], "frase": proprio["frase"], "pagina": 1}
    righe = [p["frase"] for p in protocolli] + [dati.get("frase_luogo") or dati.get("luogo") or "", dati.get("frase_data") or ""]
    testo = "\n".join(x for x in righe if x)
    r["pagine"] = [{"numero": 1, "acquisizione": "testo_nativo", "testo": testo, "lettura_incerta": False,
                    "motivo_incertezza": None}]
    r["lettura_incerta"] = False
    s = r["scheda"]
    s["data_doc"] = _voce(dati.get("data"), dati.get("frase_data") or dati.get("data") or "")
    s["comune"] = _voce(dati.get("comune"), dati.get("frase_luogo") or dati.get("comune") or "")
    s["luogo"] = _voce(dati.get("luogo"), dati.get("frase_luogo") or dati.get("luogo") or "")
    tema = dati.get("tema")
    frase_tema = (dati.get("frase_tema") or tema or "")[:300]
    if tema in TEMI_NOTI:
        r["temi"] = [{"valore": tema, "motivo": "Tema del documento sintetico.", "frase": frase_tema, "pagina": 1}]
        for voce in s["ambito"]:
            voce["frase"], voce["pagina"] = frase_tema, 1
        for campo in ("problematica", "elementi"):
            s[campo] = []
    else:
        r["temi"] = []
        s["ambito"], s["problematica"], s["elementi"] = [], [], []
    return r


def crea_app(indice: dict | None = None) -> FastAPI:
    app = FastAPI(title="Finto motore (contratto 1.3)")
    stato = StatoFinto(indice)
    app.state.finto = stato

    def scenario(nome_file: str, sha256: str) -> str:
        if sha256 in stato.indice:
            return "indice"
        n = nome_file.lower()
        if "riscontro" in n: return "riscontro"
        if "verbale" in n: return "verbale_sopralluogo"
        if "senza_anno" in n: return "protocollo_senza_anno"
        if "manoscritto" in n or "incerto" in n: return "lettura_incerta"
        if "errore" in n or n.endswith(".pages"): return "errore_formato"
        if "illeggibile" in n: return "errore_illeggibile"
        if "scaduto" in n: return "errore_scaduto"
        if "instabile" in n: return "instabile"
        if "invalido" in n: return "invalido"
        return "lettura_pulita"

    def risultato_per(job: dict) -> dict:
        sc = job["scenario"]
        if sc == "errore_formato":
            return {"errore": _esempio("errore_formato_non_supportato", id_lavoro=job["id"])["errore"]}
        if sc == "errore_illeggibile":
            return {"errore": {"codice": "documento_illeggibile", "ritentabile": False,
                               "messaggio": "Nessuna pagina contiene testo riconoscibile."}}
        if sc == "errore_scaduto":
            return {"errore": {"codice": "tempo_scaduto", "ritentabile": True,
                               "messaggio": "Analisi oltre il tempo massimo."}}
        if sc == "instabile" and job["tentativo_nome"] == 1:
            return {"errore": {"codice": "errore_interno", "ritentabile": True, "messaggio": "Errore interno."}}
        if sc != "invalido" and job["sha256"] in stato.cache:      # stessa impronta: risultato salvato
            r = copy.deepcopy(stato.cache[job["sha256"]])
            r["documento"]["id"], r["da_cache"] = job["documento_id"], True
            return {"risultato": r}
        if sc == "indice":
            r = risultato_da_indice(stato.indice[job["sha256"]], job["documento_id"], job["sha256"])
        else:
            base = {"instabile": "lettura_pulita", "invalido": "lettura_pulita"}.get(sc, sc)
            r = _esempio(base, documento_id=job["documento_id"], sha256=job["sha256"])
        r["versione_contratto"], r["versione_motore"], r["da_cache"] = VERSIONE_CONTRATTO, VERSIONE_MOTORE, False
        if sc == "invalido":
            r["scheda"]["comune"]["frase"] = "x" * 301  # viola il limite di 300 caratteri
        else:
            stato.cache[job["sha256"]] = copy.deepcopy(r)
        return {"risultato": r}

    @app.get("/v1/salute")
    def salute() -> dict:
        return {"stato": "pronto", "versione_motore": VERSIONE_MOTORE,
                "versione_contratto": VERSIONE_CONTRATTO, "occupato": stato.occupato(),
                "cache": {"voci": len(stato.cache)}}

    @app.post("/v1/analisi", status_code=202)
    async def consegna(documento: UploadFile = File(...), metadati: str = Form(...)):
        try:
            meta = json.loads(metadati)
            id_lavoro, nome = str(meta["id_lavoro"]), str(meta["documento"]["nome_file"])
            if not (meta["documento"]["id"] and meta["documento"]["sha256"]):
                raise KeyError("documento")
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"id_lavoro": None, "stato": "errore", "errore": {
                "codice": "richiesta_non_valida", "messaggio": "Metadati mancanti o malformati.",
                "ritentabile": False}}, status_code=422)
        if id_lavoro in stato.lavori:  # idempotenza
            return {"id_lavoro": id_lavoro, "stato": stato.lavori[id_lavoro]["stato"]}
        if "occupato" in nome.lower() and stato.tentativi_per_nome.get(nome + "#429", 0) == 0:
            stato.tentativi_per_nome[nome + "#429"] = 1
            return JSONResponse({"id_lavoro": id_lavoro, "stato": "errore", "errore": {
                "codice": "occupato", "messaggio": "Un altro lavoro è in corso.", "ritentabile": True}},
                status_code=429, headers={"Retry-After": "1"})
        if stato.occupato():
            return JSONResponse({"id_lavoro": id_lavoro, "stato": "errore", "errore": {
                "codice": "occupato", "messaggio": "Un altro lavoro è in corso.", "ritentabile": True}},
                status_code=429, headers={"Retry-After": "1"})
        contenuto = await documento.read()
        if hashlib.sha256(contenuto).hexdigest() != meta["documento"]["sha256"]:
            return JSONResponse({"id_lavoro": id_lavoro, "stato": "errore", "errore": {
                "codice": "impronta_non_coincide", "messaggio": "Il file è arrivato danneggiato.",
                "ritentabile": True}}, status_code=422)
        stato.tentativi_per_nome[nome] = stato.tentativi_per_nome.get(nome, 0) + 1
        stato.lavori[id_lavoro] = {
            "id": id_lavoro, "stato": "in_coda", "concluso": False, "interrogazioni": 0,
            "scenario": scenario(nome, meta["documento"]["sha256"]), "documento_id": meta["documento"]["id"],
            "sha256": meta["documento"]["sha256"], "tentativo_nome": stato.tentativi_per_nome[nome]}
        return {"id_lavoro": id_lavoro, "stato": "in_coda"}

    @app.get("/v1/analisi/{id_lavoro}")
    def leggi(id_lavoro: str):
        job = stato.lavori.get(id_lavoro)
        if job is None:
            return JSONResponse({"id_lavoro": id_lavoro, "stato": "errore", "errore": {
                "codice": "errore_interno", "messaggio": "Lavoro sconosciuto.", "ritentabile": True}},
                status_code=404)
        if job["concluso"]:
            return job["esito"]
        job["interrogazioni"] += 1
        if job["interrogazioni"] < stato.interrogazioni_per_concludere:
            job["stato"] = "in_corso"
            return {"id_lavoro": id_lavoro, "stato": "in_corso",
                    "avanzamento": {"pagine_lette": job["interrogazioni"], "pagine_totali": stato.interrogazioni_per_concludere}}
        parti = risultato_per(job)
        job["concluso"] = True
        if "risultato" in parti:
            job["stato"] = "completato"
            job["esito"] = {"id_lavoro": id_lavoro, "stato": "completato", "risultato": parti["risultato"]}
        else:
            job["stato"] = "errore"
            job["esito"] = {"id_lavoro": id_lavoro, "stato": "errore", "errore": parti["errore"]}
        return job["esito"]

    @app.delete("/v1/analisi/{id_lavoro}", status_code=204)
    def conferma(id_lavoro: str) -> Response:
        stato.lavori.pop(id_lavoro, None)  # cancella il lavoro (la cache dei risultati resta)
        return Response(status_code=204)

    return app


app = crea_app()
