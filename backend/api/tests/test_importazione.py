"""Importazione in blocco, deduplica, pratiche storiche e collegamenti tra documenti (contratto 1.3).

Ogni test costruisce il suo lotto SINTETICO in una cartella temporanea (radice delle importazioni) e un indice
per impronta per il finto motore (la stessa convenzione dei lotti di docs/collaudo/lotti): il finto non legge
i contenuti, risponde con i protocolli, la data e il luogo dell'indice. Numeri di protocollo e indirizzi sono
unici per test: il database delle prove è condiviso e il ricalcolo guarda tutto l'archivio.
"""
import datetime as dt
import hashlib
import itertools
import json
import os
import random
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from api import importazione as modulo_importazione
from api.archivio import get_archivio
from api.collegamenti_documenti import normalizza_luogo, ricalcola
from api.config import get_settings
from api.enums import Canale, Ruolo, Stato, StatoCollegamentoDoc as SC, StatoImportazione as SI
from api.models import (
    CollegamentoDocumento, Documento, Importazione, LavoroMotore, Pratica, ProtocolloDocumento, RegistroAzioni,
)
from api.worker import esegui_coda
from motore.client import MotoreHttp
from motore.finto.app import crea_app

P = "/api/v1"
PDF = "application/pdf"
_numeri = itertools.count(random.SystemRandom().randint(8_000_000, 8_900_000))


def num() -> str:
    """Numero di protocollo sintetico, unico nella sessione di prova."""
    return f"{next(_numeri):07d}"


# --- infrastruttura ---------------------------------------------------------------------------------

@pytest.fixture
def indice() -> dict:
    return {}


@pytest.fixture
def worker(indice):
    motore = MotoreHttp(http_client=TestClient(crea_app(indice=indice), base_url="http://finto"))

    def _esegui() -> dict[str, int]:
        return esegui_coda(client=motore, archivio=get_archivio(), dormi=lambda s: None)
    return _esegui


@pytest.fixture
def radice(tmp_path, monkeypatch) -> Path:
    r = tmp_path / "import"
    r.mkdir()
    monkeypatch.setattr(get_settings(), "import_radice", str(r))
    return r


@pytest.fixture
def s(crea_ufficio, crea_utente):
    a, b = crea_ufficio(), crea_ufficio()
    return dict(a=a, b=b, smi=crea_utente(Ruolo.smistatore), op=crea_utente(Ruolo.operatore, a),
                op_b=crea_utente(Ruolo.operatore, b), admin=crea_utente(Ruolo.amministratore))


def prot(numero: str, anno: int | None, ruolo: str = "proprio", dedotto: bool = False, data: str | None = None) -> dict:
    testo = f"{numero}/{anno}" if anno and not dedotto else numero
    return {"numero": numero, "anno": anno, "anno_dedotto": dedotto, "data": data, "ruolo": ruolo,
            "frase": ("Prot. n. " if ruolo == "proprio" else "Rif. prot. n. ") + testo}


def scrivi(cartella: Path, nome: str, indice: dict, *, tipo: str = "esposto", data: str = "2024-03-01",
           comune: str = "Borgoverde", luogo: str | None = None, tema: str = "Cani", protocolli=()) -> Path:
    """Un file sintetico (contenuto unico) e la sua voce nell'indice del finto motore."""
    cartella.mkdir(parents=True, exist_ok=True)
    p = cartella / nome
    p.write_bytes(f"documento sintetico {nome} {uuid.uuid4()}".encode())
    indice[hashlib.sha256(p.read_bytes()).hexdigest()] = {
        "tipo": tipo, "data": data, "comune": comune, "luogo": f"{luogo or 'via Sintetica ' + uuid.uuid4().hex[:6]}, {comune}",
        "tema": tema, "protocolli": list(protocolli)}
    return p


def importa(client: TestClient, cartella: str, prova: bool = False) -> dict:
    r = client.post(f"{P}/importazioni", json={"cartella": cartella, "prova": prova})
    assert r.status_code == 202, r.text
    return r.json()


def lotto(client: TestClient, lid: str) -> dict:
    return client.get(f"{P}/importazioni/{lid}").json()


def pratica_di(db, p: Path) -> Pratica:
    sha = hashlib.sha256(p.read_bytes()).hexdigest()
    doc = db.execute(select(Documento).where(Documento.sha256 == sha)).scalar_one()
    db.expire_all()
    return db.get(Pratica, db.get(Documento, doc.id).pratica_id)


def collegamenti_tra(db, *files: Path) -> list[CollegamentoDocumento]:
    shas = [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]
    ids = list(db.execute(select(Documento.id).where(Documento.sha256.in_(shas))).scalars())
    db.expire_all()
    return list(db.execute(select(CollegamentoDocumento).where(
        CollegamentoDocumento.documento_a_id.in_(ids), CollegamentoDocumento.documento_b_id.in_(ids))).scalars())


# --- lotto completo ---------------------------------------------------------------------------------

def test_lotto_gruppi_conteggi_e_seconda_importazione_senza_nuove_analisi(s, accedi, radice, indice, worker, db):
    d = radice / "lotto_a"
    n_e1, n_r1, n_v1, n_e2, n_e4, n_i4, n_r3, n_x, n_l5, n_l6 = (num() for _ in range(10))
    luogo = f"via dei Gelsi {uuid.uuid4().hex[:5]}"
    e1 = scrivi(d, "e1.pdf", indice, data="2024-02-05", protocolli=[prot(n_e1, 2024, data="2024-02-05")])
    r1 = scrivi(d, "r1.docx", indice, tipo="riscontro_ats", data="2024-03-18",
                protocolli=[prot(n_r1, 2024), prot(n_e1, 2024, "richiamato")])
    v1 = scrivi(d / "sotto", "v1.rtf", indice, tipo="verbale_sopralluogo", data="2024-03-01",
                protocolli=[prot(n_v1, 2024), prot(n_e1, 2024, "richiamato")])
    e2 = scrivi(d, "e2.doc", indice, data="2024-05-02", protocolli=[prot(n_e2, 2024)])          # esposto senza riscontro
    r3 = scrivi(d, "r3.pdf", indice, tipo="riscontro_ats", data="2024-06-01",                    # riscontro senza esposto
                protocolli=[prot(n_x, 2024), prot(n_r3, 2024, "richiamato", dedotto=True)])
    e4 = scrivi(d, "e4.pdf", indice, data="2023-09-11", protocolli=[prot(n_e4, 2023, dedotto=True)])   # anno dedotto
    i4 = scrivi(d, "i4.pdf", indice, tipo="integrazione", data="2023-09-25",
                protocolli=[prot(n_i4, 2023), prot(n_e4, 2023, "richiamato")])
    l5 = scrivi(d, "l5.pdf", indice, data="2024-03-01", comune="Pievalta", luogo=luogo, protocolli=[prot(n_l5, 2024)])
    l6 = scrivi(d, "l6.pdf", indice, data="2024-06-20", comune="Pievalta", luogo=luogo.upper().replace("VIA", "Via"),
                protocolli=[prot(n_l6, 2024)])
    (d / "copia_e1.pdf").write_bytes(e1.read_bytes())                    # doppione nel lotto
    (d / "foto.jpg").write_bytes(b"\xff\xd8 immagine sintetica")
    (d / "note.txt").write_text("sintetico")
    (d / "vuoto.pdf").write_bytes(b"")
    unici = [e1, r1, v1, e2, r3, e4, i4, l5, l6]

    admin = accedi(s["admin"])
    elenco = admin.get(f"{P}/importazioni").json()
    assert elenco["configurata"] and {"cartella": "lotto_a", "file": 13} in elenco["cartelle"]
    assert {"cartella": "lotto_a/sotto", "file": 1} in elenco["cartelle"]
    lid = importa(admin, "lotto_a")["id"]
    worker()
    l = lotto(admin, lid)
    assert l["stato"] == "concluso" and l["esito"] == "ok"
    c = l["conteggi"]
    assert (c["file_totali"], c["importati"], c["gia_presenti"], c["doppioni_nel_lotto"]) == (13, 9, 0, 1)
    assert c["saltati_per_formato"] == {".jpg": 1, ".txt": 1} and c["errori"] == {"file_vuoto": 1}
    assert c["analisi"]["completato"] == 9 and l["analisi"] == {"in_coda": 0, "in_corso": 0, "completato": 9, "errore": 0}
    assert c["collegamenti"]["pratiche_unite"] == 3            # r1 e v1 in e1, i4 in e4

    # gruppi: esposto + riscontro + verbale; esposto con anno dedotto + integrazione; il resto da solo
    pe1, pe4 = pratica_di(db, e1), pratica_di(db, e4)
    assert pratica_di(db, r1).id == pratica_di(db, v1).id == pe1.id and pratica_di(db, i4).id == pe4.id
    assert len({pratica_di(db, f).id for f in unici}) == 6
    assert pe1.canale == Canale.importazione_storica and pe1.stato == Stato.CHIUSA and pe1.unita_in_id is None
    assert pe1.tipo == "esposto" and pe1.protocollo == f"{n_e1}/2024"
    svuotate = db.execute(select(Pratica).where(Pratica.unita_in_id.in_([pe1.id, pe4.id]))).scalars().all()
    assert len(svuotate) == 3 and all(p.documento_principale_id is None for p in svuotate)
    # tipi di collegamento: richiamo esatto, anno dedotto (controllato), proposta per stesso luogo
    assert {(x.tipo.value, x.stato.value) for x in collegamenti_tra(db, e1, r1, v1)} == {("protocollo", "automatico")}
    assert [(x.tipo.value, x.motivo) for x in collegamenti_tra(db, e4, i4)] == [("protocollo_anno_dedotto", "anno_dedotto")]
    assert [(x.tipo.value, x.stato.value) for x in collegamenti_tra(db, l5, l6)] == [("stesso_luogo", "proposto")]
    assert pratica_di(db, l5).id != pratica_di(db, l6).id           # la proposta non unisce nulla

    # elenco Storiche: le pratiche svuotate non compaiono
    smi = accedi(s["smi"])
    mie = {pratica_di(db, f).id for f in unici}
    storiche = smi.get(f"{P}/pratiche?storiche=true&per_page=100").json()["items"]
    assert mie <= {uuid.UUID(r["id"]) for r in storiche} and all(r["storica"] for r in storiche)
    assert not {p.id for p in svuotate} & {uuid.UUID(r["id"]) for r in storiche}
    assert not mie & {uuid.UUID(r["id"]) for r in smi.get(f"{P}/pratiche?storiche=false&per_page=100").json()["items"]}
    # la pratica svuotata resta apribile e dice dove sono finiti i documenti
    assert smi.get(f"{P}/pratiche/{svuotate[0].id}").json()["unita_in_id"] in {str(pe1.id), str(pe4.id)}

    # nel registro del ricalcolo: id, tipi e conteggi; mai protocolli o nomi di file
    reg = db.execute(select(RegistroAzioni).where(RegistroAzioni.azione == "collegamenti.ricalcola",
                                                  RegistroAzioni.oggetto_id == lid)).scalar_one()
    testo = json.dumps(reg.dettagli)
    assert reg.dettagli["motivo"] == "lotto" and reg.dettagli["pratiche_unite"] == 3
    assert not any(n in testo for n in (n_e1, n_r1, n_e4, n_l5)) and ".pdf" not in testo and "Gelsi" not in testo
    assert ".pdf" not in json.dumps(l) and n_e1 not in json.dumps(l)

    # stessa cartella importata di nuovo: nessun documento e nessuna analisi in più
    prima = (db.execute(select(func.count()).select_from(Documento)).scalar_one(),
             db.execute(select(func.count()).select_from(LavoroMotore)).scalar_one())
    lid2 = importa(admin, "lotto_a")["id"]
    worker()
    l2 = lotto(admin, lid2)
    assert l2["stato"] == "concluso"
    # anche la copia di e1 è già presente in archivio (da un altro lotto): «già presente», non «doppione nel lotto»
    assert (l2["conteggi"]["importati"], l2["conteggi"]["gia_presenti"], l2["conteggi"]["doppioni_nel_lotto"]) == (0, 10, 0)
    assert l2["analisi"] == {"in_coda": 0, "in_corso": 0, "completato": 0, "errore": 0}
    assert (db.execute(select(func.count()).select_from(Documento)).scalar_one(),
            db.execute(select(func.count()).select_from(LavoroMotore)).scalar_one()) == prima
    assert l2["conteggi"]["collegamenti"]["pratiche_unite"] == 0 and l2["conteggi"]["collegamenti"]["nuovi"] == {}


def test_secondo_lotto_completa_le_pratiche_del_primo(s, accedi, radice, indice, worker, db):
    n_e, n_r, n_e2, n_r2 = num(), num(), num(), num()
    esposto = scrivi(radice / "uno", "esposto.pdf", indice, data="2024-04-11", protocolli=[prot(n_e, 2024)])
    riscontro_solo = scrivi(radice / "uno", "riscontro.pdf", indice, tipo="riscontro_ats", data="2024-05-20",
                            protocolli=[prot(n_r2, 2024), prot(n_e2, 2024, "richiamato")])
    admin = accedi(s["admin"])
    importa(admin, "uno")
    worker()
    p_esposto, p_riscontro = pratica_di(db, esposto), pratica_di(db, riscontro_solo)
    smi = accedi(s["smi"])
    passi = smi.get(f"{P}/pratiche/{p_esposto.id}/percorso").json()
    assert [(x["passo"], x["stato"]) for x in passi][-1] == ("riscontro", "atteso")        # riscontro atteso
    passi = smi.get(f"{P}/pratiche/{p_riscontro.id}/percorso").json()
    assert passi[0]["passo"] == "esposto" and passi[0]["stato"] == "atteso" and n_e2 in passi[0]["testo"]

    # secondo lotto: il riscontro del primo esposto e l'esposto del riscontro rimasto solo
    risc = scrivi(radice / "due", "riscontro_tardivo.pdf", indice, tipo="riscontro_ats", data="2024-05-13",
                  protocolli=[prot(n_r, 2024, data="2024-05-13"), prot(n_e, 2024, "richiamato")])
    esp2 = scrivi(radice / "due", "esposto_tardivo.pdf", indice, data="2024-04-01", protocolli=[prot(n_e2, 2024)])
    importa(admin, "due")
    worker()
    assert pratica_di(db, risc).id == p_esposto.id                    # completata la pratica del primo lotto
    p2 = pratica_di(db, esp2)
    assert pratica_di(db, riscontro_solo).id == p2.id                 # resta la pratica dell'esposto
    db.expire_all()
    assert db.get(Pratica, p_riscontro.id).unita_in_id == p2.id       # quella del primo lotto è svuotata
    passi = smi.get(f"{P}/pratiche/{p_esposto.id}/percorso").json()
    ris = [x for x in passi if x["passo"] == "riscontro"]
    assert ris == [{**ris[0], "stato": "concluso", "protocollo": f"{n_r}/2024", "titolo": "Riscontro ricevuto"}]
    assert ris[0]["data"].startswith("2024-05-13")
    esp = next(x for x in passi if x["passo"] == "esposto")
    assert esp["stato"] == "concluso" and esp["protocollo"] == f"{n_e}/2024" and esp["data"].startswith("2024-04-11")


def test_ripresa_dopo_un_interruzione_riparte_da_dove_era(s, accedi, radice, indice, worker, db, monkeypatch):
    files = [scrivi(radice / "lungo", f"doc{i:02d}.pdf", indice, data="2024-01-10", protocolli=[prot(num(), 2024)])
             for i in range(7)]
    admin = accedi(s["admin"])
    lid = uuid.UUID(importa(admin, "lungo")["id"])
    originale = modulo_importazione._importa_file
    chiamate = {"n": 0}

    class Arresto(BaseException):
        """Il processo si ferma di colpo (come un kill): nessun except lo intercetta."""

    def si_interrompe(*a, **k):
        chiamate["n"] += 1
        if chiamate["n"] == 4:
            raise Arresto()
        return originale(*a, **k)
    monkeypatch.setattr(modulo_importazione, "_importa_file", si_interrompe)
    with pytest.raises(Arresto):
        modulo_importazione.esegui_lotto(lid, get_archivio())
    db.expire_all()
    assert db.get(Importazione, lid).stato == SI.in_corso                     # rimasto a metà
    assert db.execute(select(func.count()).select_from(Documento).where(Documento.importazione_id == lid)).scalar_one() == 3
    monkeypatch.setattr(modulo_importazione, "_importa_file", originale)
    worker()                                                                   # il worker lo riprende
    l = lotto(admin, str(lid))
    assert l["stato"] == "concluso" and l["conteggi"]["importati"] == 7 and l["conteggi"]["gia_presenti"] == 0
    assert db.execute(select(func.count()).select_from(Documento).where(Documento.importazione_id == lid)).scalar_one() == 7
    shas = [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]
    assert db.execute(select(func.count(func.distinct(Documento.sha256))).where(Documento.sha256.in_(shas))).scalar_one() == 7
    assert db.execute(select(func.count()).select_from(Documento).where(Documento.sha256.in_(shas))).scalar_one() == 7
    azioni = [r.azione for r in db.execute(select(RegistroAzioni).where(RegistroAzioni.oggetto_id == str(lid))
                                           .order_by(RegistroAzioni.id)).scalars()]
    # ripreso dal file dopo l'ultimo salvato: nessuna nuova «inizia», nessun file contato due volte
    assert azioni.count("importazione.inizia") == 1 and azioni[-1] == "importazione.conclusa"
    assert l["conteggi"]["file_esaminati"] == 7 and l["conteggi"]["doppioni_nel_lotto"] == 0


def test_lotto_in_errore_si_riprende_a_mano(s, accedi, radice, indice, worker, db):
    scrivi(radice / "sparisce", "a.pdf", indice, protocolli=[prot(num(), 2024)])
    admin = accedi(s["admin"])
    lid = importa(admin, "sparisce")["id"]
    (radice / "sparisce").rename(radice / "spostata")                       # cartella non più disponibile
    worker()
    assert lotto(admin, lid)["stato"] == "errore" and lotto(admin, lid)["esito"] == "cartella_non_trovata"
    (radice / "spostata").rename(radice / "sparisce")
    assert admin.post(f"{P}/importazioni/{lid}/riprendi").json()["stato"] == "in_coda"
    worker()
    assert lotto(admin, lid)["stato"] == "concluso" and lotto(admin, lid)["conteggi"]["importati"] == 1
    assert admin.post(f"{P}/importazioni/{lid}/riprendi").status_code == 409


def test_prova_solo_conteggi_e_comando(s, accedi, radice, indice, worker, db, capsys):
    from api.importa import cartella as comando
    scrivi(radice / "prova", "a.pdf", indice, protocolli=[prot(num(), 2024)])
    scrivi(radice / "prova", "b.rtf", indice, protocolli=[prot(num(), 2024)])
    (radice / "prova" / "c.odt").write_bytes(b"sintetico")
    prima = db.execute(select(func.count()).select_from(Documento)).scalar_one()
    assert comando("prova", True) == 0
    uscita = capsys.readouterr().out
    assert '"da_importare": 2' in uscita and '".odt": 1' in uscita and "a.pdf" not in uscita
    assert db.execute(select(func.count()).select_from(Documento)).scalar_one() == prima
    assert comando("../fuori", False) == 2 and "cartella_non_valida" in capsys.readouterr().out
    assert comando("prova", False) == 0                                     # il comando importa nel suo processo
    worker()
    assert db.execute(select(func.count()).select_from(Documento)).scalar_one() == prima + 2
    lotti = db.execute(select(Importazione).where(Importazione.cartella == "prova")
                       .order_by(Importazione.avviata_il)).scalars().all()
    assert [(x.prova, x.stato) for x in lotti] == [(True, SI.concluso), (False, SI.concluso)]


# --- sicurezza della cartella e permessi dell'importazione ----------------------------------------------

def test_nessun_percorso_libero_dal_browser(s, accedi, radice, tmp_path, indice):
    scrivi(radice / "buona", "a.pdf", indice)
    fuori = tmp_path / "fuori"
    scrivi(fuori, "segreto.pdf", indice)
    os.symlink(fuori, radice / "collegata")                                  # link simbolico verso fuori
    os.symlink(fuori / "segreto.pdf", radice / "buona" / "link.pdf")        # file collegato: ignorato
    (radice / ".nascosta").mkdir()
    admin = accedi(s["admin"])
    cartelle = [c["cartella"] for c in admin.get(f"{P}/importazioni").json()["cartelle"]]
    assert cartelle == ["buona"] and admin.get(f"{P}/importazioni").json()["cartelle"][0]["file"] == 1
    for cattiva in ("collegata", "../fuori", str(fuori), "buona/../../fuori", ".nascosta", "buona/..", "non_esiste"):
        r = admin.post(f"{P}/importazioni", json={"cartella": cattiva})
        assert r.status_code == 422, cattiva
        assert str(tmp_path) not in r.text
    for c in ("collegata", "../fuori", str(fuori), ".nascosta", "a\\b"):
        with pytest.raises(modulo_importazione.ErroreCartella):
            modulo_importazione.risolvi(c)
    for chi in ("smi", "op"):
        c = accedi(s[chi])
        assert c.get(f"{P}/importazioni").status_code == 403
        assert c.post(f"{P}/importazioni", json={"cartella": "buona"}).status_code == 403
        assert c.post(f"{P}/collegamenti-documenti/ricalcola").status_code == 403


def test_importazione_non_configurata(s, accedi, monkeypatch):
    monkeypatch.setattr(get_settings(), "import_radice", "")
    admin = accedi(s["admin"])
    assert admin.get(f"{P}/importazioni").json()["configurata"] is False
    assert admin.post(f"{P}/importazioni", json={"cartella": "x"}).status_code == 409


# --- deduplica del caricamento a mano ------------------------------------------------------------------

def test_caricamento_a_mano_di_un_doppione_409_con_la_pratica_esistente(s, accedi, worker, db, crea_pratica):
    smi = accedi(s["smi"])
    contenuto = f"esposto sintetico {uuid.uuid4()}".encode()
    r = smi.post(f"{P}/pratiche", files=[("files", ("esposto.pdf", contenuto, PDF))])
    assert r.status_code == 201
    pid, numero = r.json()["pratica"]["id"], r.json()["pratica"]["numero"]
    documenti, lavori = (db.execute(select(func.count()).select_from(t)).scalar_one() for t in (Documento, LavoroMotore))
    archivio = {p for p in get_archivio().radice.rglob("*") if p.is_file()}

    doppio = smi.post(f"{P}/pratiche", files=[("files", ("altro_nome.pdf", contenuto, PDF))])
    assert doppio.status_code == 409
    det = doppio.json()["detail"]
    assert det["codice"] == "documento_gia_presente" and det["pratica"]["id"] == pid and numero in det["messaggio"]
    # un operatore di un altro ufficio, sulla sua pratica: vede solo numero, ufficio e stato
    mia = crea_pratica(Stato.DA_VALIDARE, s["b"])
    r = accedi(s["op_b"]).post(f"{P}/pratiche/{mia.id}/documenti", files=[("files", ("x.pdf", contenuto, PDF))])
    assert r.status_code == 409 and r.json()["detail"]["pratica"] == {
        "id": None, "numero": numero, "stato": "IN_ANALISI", "ufficio": None} and r.json()["detail"]["documento_id"] is None
    # stesso file due volte nella stessa richiesta; un file nuovo insieme a un doppione: nessuno dei due entra
    nuovo = f"altro sintetico {uuid.uuid4()}".encode()
    assert smi.post(f"{P}/pratiche", files=[("files", ("a.pdf", nuovo, PDF)), ("files", ("b.pdf", nuovo, PDF))]).status_code == 422
    assert smi.post(f"{P}/pratiche", files=[("files", ("n.pdf", nuovo, PDF)), ("files", ("d.pdf", contenuto, PDF))]).status_code == 409
    assert (db.execute(select(func.count()).select_from(Documento)).scalar_one(),
            db.execute(select(func.count()).select_from(LavoroMotore)).scalar_one()) == (documenti, lavori)
    assert {p for p in get_archivio().radice.rglob("*") if p.is_file()} == archivio     # niente avanzi in archivio
    assert smi.post(f"{P}/pratiche", files=[("files", ("n.pdf", nuovo, PDF))]).status_code == 201


# --- pratiche storiche: permessi, Smistamento, Inbox, filtro ---------------------------------------------

def test_permessi_delle_storiche_e_niente_smistamento_ne_inbox(s, accedi, radice, indice, worker, db):
    f = scrivi(radice / "perm", "e.pdf", indice, protocolli=[prot(num(), 2024)])
    lid = uuid.UUID(importa(accedi(s["admin"]), "perm")["id"])
    smi, op, op_b = accedi(s["smi"]), accedi(s["op"]), accedi(s["op_b"])
    # durante l'analisi: IN_ANALISI, ma né in Smistamento né in Inbox
    assert modulo_importazione.esegui_lotto(lid, get_archivio()) is False   # scansione finita, analisi in coda
    p = pratica_di(db, f)
    assert p.stato == Stato.IN_ANALISI and smi.get(f"{P}/pratiche/{p.id}").json()["storica"] is True
    assert str(p.id) not in {r["id"] for r in smi.get(f"{P}/smistamento?per_page=100").json()["items"]}
    worker()
    p = pratica_di(db, f)
    assert p.stato == Stato.CHIUSA and p.storica
    # anche forzata in DA_SMISTARE / DA_VALIDARE, una storica non compare in Smistamento né in Inbox
    for forzato in (Stato.DA_SMISTARE, Stato.DA_VALIDARE):
        p.stato = forzato
        db.commit()
        assert str(p.id) not in {r["id"] for r in smi.get(f"{P}/smistamento?per_page=100").json()["items"]}
        assert str(p.id) not in {r["id"] for r in smi.get(f"{P}/inbox?per_page=100").json()["items"]}
    p.stato = Stato.CHIUSA
    db.commit()
    # senza ufficio: la vede lo smistatore, non gli operatori (404); l'amministratore non vede pratiche
    assert smi.get(f"{P}/pratiche/{p.id}").json()["storica"] is True
    assert op.get(f"{P}/pratiche/{p.id}").status_code == 404 and accedi(s["admin"]).get(f"{P}/pratiche/{p.id}").status_code == 403
    # lo smistatore la attribuisce all'ufficio A: resta CHIUSA, nessuna Inbox; la vede l'ufficio A, non il B
    v = smi.get(f"{P}/pratiche/{p.id}").json()["versione"]
    r = smi.post(f"{P}/pratiche/{p.id}/assegnazione", json={"versione": v, "ufficio_id": str(s["a"].id)})
    assert r.status_code == 200 and r.json()["stato"] == "CHIUSA" and r.json()["ufficio"]["id"] == str(s["a"].id)
    assert op.get(f"{P}/pratiche/{p.id}").status_code == 200 and op_b.get(f"{P}/pratiche/{p.id}").status_code == 404
    assert str(p.id) in {x["id"] for x in op.get(f"{P}/pratiche?storiche=true&per_page=100").json()["items"]}
    assert str(p.id) not in {x["id"] for x in op.get(f"{P}/inbox?per_page=100").json()["items"]}
    # riattribuirla a un altro ufficio chiede il motivo; una storica non si riapre
    v = smi.get(f"{P}/pratiche/{p.id}").json()["versione"]
    assert smi.post(f"{P}/pratiche/{p.id}/assegnazione", json={"versione": v, "ufficio_id": str(s["b"].id)}).status_code == 422
    assert smi.post(f"{P}/pratiche/{p.id}/stato", json={"versione": v, "a_stato": "IN_LAVORAZIONE",
                                                        "motivo": "prova"}).status_code == 409
    assert op_b.get(f"{P}/pratiche/{p.id}/percorso").status_code == 404


def test_storiche_nei_fascicoli_con_tema_proposto(s, accedi, radice, indice, worker, db):
    f = scrivi(radice / "fasc", "e.pdf", indice, tema="Avvelenamenti", protocolli=[prot(num(), 2024)])
    importa(accedi(s["admin"]), "fasc")
    worker()
    p = pratica_di(db, f)
    smi = accedi(s["smi"])
    righe = smi.get(f"{P}/fascicoli/avvelenamenti/pratiche?per_page=100").json()["items"]
    riga = next(r for r in righe if r["id"] == str(p.id))
    assert riga["temi"] == [] and riga["temi_proposti"] == ["Avvelenamenti"] and riga["storica"]
    # la persona può confermarlo (anche se la pratica è chiusa)
    r = smi.put(f"{P}/pratiche/{p.id}/temi", json={"temi": [{"codice": "avvelenamenti", "stato": "confermato"}]})
    assert r.status_code == 200 and r.json()[0]["stato"] == "confermato"


# --- collegamenti: decisioni delle persone, pratiche vive, ricalcolo ------------------------------------

def test_confermati_e_rimossi_non_si_toccano_e_ricalcolo_idempotente(s, accedi, radice, indice, worker, db):
    n_e, n_r, n_a, n_b = num(), num(), num(), num()
    luogo = f"via del Mulino {uuid.uuid4().hex[:5]}"
    e = scrivi(radice / "dec", "e.pdf", indice, data="2024-02-01", protocolli=[prot(n_e, 2024)])
    r = scrivi(radice / "dec", "r.pdf", indice, tipo="riscontro_ats", data="2024-02-20",
               protocolli=[prot(n_r, 2024), prot(n_e, 2024, "richiamato")])
    a = scrivi(radice / "dec", "a.pdf", indice, data="2024-03-01", comune="Pievalta", luogo=luogo, protocolli=[prot(n_a, 2024)])
    b = scrivi(radice / "dec", "b.pdf", indice, data="2024-05-01", comune="Pievalta", luogo=luogo, protocolli=[prot(n_b, 2024)])
    importa(accedi(s["admin"]), "dec")
    worker()
    smi = accedi(s["smi"])
    pa, pb = pratica_di(db, a), pratica_di(db, b)
    coll = smi.get(f"{P}/pratiche/{pa.id}/collegamenti").json()
    proposta = next(c for c in coll if c["livello"] == "documento")
    assert proposta["stato"] == "proposto" and proposta["pratica"]["id"] == str(pb.id) and not proposta["automatico"]
    assert "proposta" in proposta["etichetta"]
    # l'operatore senza visibilità su entrambe non conferma (404)
    assert accedi(s["op"]).post(f"{P}/collegamenti-documenti/{proposta['collegamento_documento_id']}/conferma").status_code == 404
    # conferma della persona: le due pratiche storiche si uniscono subito
    ok = smi.post(f"{P}/collegamenti-documenti/{proposta['collegamento_documento_id']}/conferma")
    assert ok.status_code == 200 and ok.json()["stato"] == "confermato"
    assert pratica_di(db, a).id == pratica_di(db, b).id
    # rimozione dell'automatico esposto–riscontro (già uniti: i documenti restano dove sono)
    [auto] = collegamenti_tra(db, e, r)
    assert smi.post(f"{P}/collegamenti-documenti/{auto.id}/rimuovi").json()["stato"] == "rimosso"
    for _ in range(2):   # il ricalcolo non cambia le decisioni delle persone; rifatto, non cambia nulla
        esito = ricalcola(db, motivo="prova")
        db.commit()
        assert esito.nuovi == {} and esito.pratiche_unite == 0 and esito.aggiornati == 0 and esito.tolti == 0
    db.expire_all()
    assert db.get(CollegamentoDocumento, auto.id).stato == SC.rimosso
    assert db.get(CollegamentoDocumento, uuid.UUID(proposta["collegamento_documento_id"])).stato == SC.confermato
    azioni = {x.azione for x in db.execute(select(RegistroAzioni).where(RegistroAzioni.oggetto_id == str(auto.id))).scalars()}
    assert azioni == {"collegamento_documento.rimuovi"}


def test_con_una_pratica_viva_il_collegamento_si_vede_ma_i_documenti_non_si_spostano(
        s, accedi, radice, indice, worker, db):
    n_e, n_r = num(), num()
    smi = accedi(s["smi"])
    contenuto = f"esposto vivo {uuid.uuid4()}".encode()
    indice[hashlib.sha256(contenuto).hexdigest()] = {
        "tipo": "esposto", "data": "2024-09-02", "comune": "Castelrovo", "luogo": f"via Viva {n_e}, Castelrovo",
        "tema": "Cani", "protocolli": [prot(n_e, 2024)]}
    viva = smi.post(f"{P}/pratiche", files=[("files", ("esposto_vivo.pdf", contenuto, PDF))]).json()["pratica"]["id"]
    worker()
    v = smi.get(f"{P}/pratiche/{viva}").json()
    assert v["stato"] == "DA_SMISTARE" and not v["storica"]
    r = scrivi(radice / "viva", "riscontro.pdf", indice, tipo="riscontro_ats", data="2024-10-01",
               protocolli=[prot(n_r, 2024), prot(n_e, 2024, "richiamato")])
    importa(accedi(s["admin"]), "viva")
    worker()
    pr = pratica_di(db, r)
    assert pr.storica and pr.id != uuid.UUID(viva) and pr.unita_in_id is None           # niente spostamenti
    coll = smi.get(f"{P}/pratiche/{viva}/collegamenti").json()
    assert [(c["livello"], c["stato"], c["pratica"]["id"]) for c in coll] == [("documento", "automatico", str(pr.id))]
    assert smi.get(f"{P}/pratiche?storiche=false&testo={n_e}").json()["items"][0]["n_collegate"] == 1
    # la pratica viva, assegnata e validata, vede il riscontro nel percorso
    ver = smi.get(f"{P}/pratiche/{viva}").json()["versione"]
    smi.post(f"{P}/pratiche/{viva}/assegnazione", json={"versione": ver, "ufficio_id": str(s["a"].id)})
    passi = smi.get(f"{P}/pratiche/{viva}/percorso").json()
    assert passi[-1]["passo"] == "riscontro" and passi[-1]["stato"] == "concluso" and passi[-1]["protocollo"] == f"{n_r}/2024"
    # l'operatore dell'ufficio A vede il collegamento, ma della storica (senza ufficio) solo numero e stato
    c = accedi(s["op"]).get(f"{P}/pratiche/{viva}/collegamenti").json()[0]
    assert c["pratica"]["id"] is None and c["altro_documento_id"] is None and c["pratica"]["numero"] == pr.numero


def test_collegamento_automatico_anche_per_i_caricamenti_a_mano(s, accedi, indice, worker, db):
    """Dopo l'analisi di un documento caricato a mano si aggiornano i suoi collegamenti (senza unire pratiche)."""
    n_e, n_r = num(), num()
    smi = accedi(s["smi"])
    ids = []
    for tipo, protocolli in (("esposto", [prot(n_e, 2025)]),
                             ("riscontro_ats", [prot(n_r, 2025), prot(n_e, 2025, "richiamato")])):
        contenuto = f"{tipo} {uuid.uuid4()}".encode()
        indice[hashlib.sha256(contenuto).hexdigest()] = {"tipo": tipo, "data": "2025-01-10", "comune": "Borgoverde",
                                                          "tema": "Cani", "protocolli": protocolli}
        ids.append(smi.post(f"{P}/pratiche", files=[("files", (f"{tipo}.pdf", contenuto, PDF))]).json()["pratica"]["id"])
        worker()
    coll = smi.get(f"{P}/pratiche/{ids[0]}/collegamenti").json()
    assert [(c["livello"], c["tipo"]["codice"], c["pratica"]["id"]) for c in coll] == [
        ("documento", "DOC_PROTOCOLLO", ids[1])]
    assert smi.get(f"{P}/pratiche/{ids[1]}").json()["protocollo"] == f"{n_r}/2025"


def test_ricalcolo_a_mano_e_da_comando(s, accedi, capsys, db):
    from api.collega import main
    r = accedi(s["admin"]).post(f"{P}/collegamenti-documenti/ricalcola")
    assert r.status_code == 200 and "documenti" in r.json()["conteggi"]
    main()
    assert '"pratiche_unite"' in capsys.readouterr().out
    assert db.execute(select(RegistroAzioni).where(RegistroAzioni.azione == "collegamenti.ricalcola")
                      .order_by(RegistroAzioni.id.desc()).limit(1)).scalar_one().dettagli["motivo"] == "comando"


def test_ricalcolo_regge_500_documenti_in_pochi_secondi(db):
    """250 coppie esposto–riscontro storiche inserite direttamente: il primo ricalcolo le unisce, il secondo
    non cambia nulla; entrambi in pochi secondi."""
    from api.enums import TipoArchivio
    from api.models import RisultatoMotore, LavoroMotore as Lav
    from api.enums import StatoLavoro
    ora = dt.datetime.now(dt.timezone.utc)
    coppie = []
    for i in range(250):
        n_e, n_r = num(), num()
        pratiche = [Pratica(id=uuid.uuid4(), numero=f"ESP-P-{uuid.uuid4().hex[:10]}", tipo=t, titolo="sintetica",
                            canale=Canale.importazione_storica, stato=Stato.CHIUSA, creata_il=ora, aggiornata_il=ora)
                    for t in ("esposto", "riscontro_ats")]
        db.add_all(pratiche)
        db.flush()
        docs = []
        for p, t in zip(pratiche, ("esposto", "riscontro_ats")):
            d = Documento(id=uuid.uuid4(), pratica_id=p.id, nome_file="x.pdf", sha256=uuid.uuid4().hex * 2,
                          archivio=TipoArchivio.locale, id_archivio="x", tipo_documento=t, caricato_il=ora)
            docs.append(d)
        db.add_all(docs)
        db.flush()
        for p, d in zip(pratiche, docs):
            p.documento_principale_id = d.id
        lav = [Lav(id=uuid.uuid4(), documento_id=d.id, pratica_id=d.pratica_id, stato=StatoLavoro.completato,
                   richiesto_il=ora) for d in docs]
        db.add_all(lav)
        db.flush()
        for d, l, giorno in zip(docs, lav, ("2024-01-10", "2024-02-10")):
            r = RisultatoMotore(id=uuid.uuid4(), lavoro_id=l.id, documento_id=d.id, pratica_id=d.pratica_id,
                                versione_motore="sintetico", versione_contratto="1.3", tipo_documento=d.tipo_documento,
                                lettura_incerta=False, pagine_incerte=[], acquisizione={}, proposta={}, temi_proposti=[],
                                scheda={"data_doc": {"valore": giorno}, "comune": {"valore": "Borgoverde"},
                                        "luogo": {"valore": f"via Prestazioni {i}"}})
            db.add(r)
            db.flush()
            citazioni = [("proprio", n_e)] if d.tipo_documento == "esposto" else [("proprio", n_r), ("richiamato", n_e)]
            db.add_all([ProtocolloDocumento(documento_id=d.id, risultato_id=r.id, numero=n, anno=2024, anno_dedotto=False,
                                            ruolo=ruolo, fonte="testo", frase="sintetica", pagina=1)
                        for ruolo, n in citazioni])
        coppie.append(docs)
    db.commit()
    inizio = time.monotonic()
    esito = ricalcola(db, motivo="prova")
    db.commit()
    primo = time.monotonic() - inizio
    assert esito.documenti >= 500 and esito.nuovi.get("protocollo", 0) >= 250
    db.expire_all()
    assert all(db.get(Documento, e.id).pratica_id == db.get(Documento, r.id).pratica_id for e, r in coppie)
    inizio = time.monotonic()
    di_nuovo = ricalcola(db, motivo="prova")
    db.commit()
    secondo = time.monotonic() - inizio
    assert di_nuovo.nuovi == {} and di_nuovo.pratiche_unite == 0
    # nel registro solo conteggi e al più 50 id
    reg = db.execute(select(RegistroAzioni).where(RegistroAzioni.azione == "collegamenti.ricalcola")
                     .order_by(RegistroAzioni.id.desc()).offset(1).limit(1)).scalar_one().dettagli
    assert len(reg["id_nuovi"]) == 50 and "nuovi_collegamenti" not in reg and "unioni" not in reg
    assert primo < 10 and secondo < 10, (primo, secondo)


@pytest.mark.parametrize("a,ca,b,cb,uguali", [
    ("via dei Gelsi n. 3, Castelrovo", "Castelrovo", "Via dei gelsi 3", "castelrovo", True),
    ("P.zza del Mercato 1", "Castelrovo", "piazza del Mercato 1, Castelrovo", "Castelrovo", True),
    ("v. San Rocco 40", "Pievalta", "via San Rocco 40", "Pievalta", True),
    ("Località Prato Lungo", "Pievalta", "localita prato lungo", "Pievalta", True),
    ("via dei Gelsi 3", "Castelrovo", "via dei Gelsi 5", "Castelrovo", False),
])
def test_normalizzazione_dei_luoghi(a, ca, b, cb, uguali):
    assert (normalizza_luogo(a, ca) == normalizza_luogo(b, cb)) is uguali


# --- correzioni dopo la revisione (R) ---------------------------------------------------------------------

def _ultimo_lotto(db, cartella: str) -> Importazione:
    db.expire_all()
    return db.execute(select(Importazione).where(Importazione.cartella == cartella)
                      .order_by(Importazione.avviata_il.desc()).limit(1)).scalar_one()


def _registro_del_lotto(db, lid) -> str:
    return json.dumps([r.dettagli for r in db.execute(select(RegistroAzioni).where(
        RegistroAzioni.oggetto_id == str(lid))).scalars()])


def test_b1_nei_conteggi_nessun_frammento_di_nome(s, accedi, radice, indice, worker, db):
    d = radice / "nomi"
    scrivi(d, "esposto.pdf", indice, protocolli=[prot(num(), 2024)])
    for nome in ("Verbale 12.04.2025 Bianchi", "Esposto sig. Rossi", "relazione.Bianchi", "foto.JPG", "LEGGIMI"):
        (d / nome).write_bytes(b"sintetico")
    lid = importa(accedi(s["admin"]), "nomi")["id"]
    worker()
    l = _ultimo_lotto(db, "nomi")
    assert l.conteggi["saltati_per_formato"] == {"(altra)": 3, ".jpg": 1, "(senza estensione)": 1}
    testo = json.dumps(l.conteggi) + _registro_del_lotto(db, lid)
    assert not any(x in testo.lower() for x in ("bianchi", "rossi", "leggimi", "verbale"))


def test_b2_nome_non_utf8_e_guasto_su_un_file_non_fermano_il_lotto(s, accedi, radice, indice, worker, db,
                                                                   monkeypatch, caplog):
    d = radice / "byte"
    d.mkdir()
    strano = d / os.fsdecode(b"esposto_\xe9t\xe9.pdf")             # nome con byte non UTF-8
    strano.write_bytes(f"sintetico {uuid.uuid4()}".encode())
    indice[hashlib.sha256(strano.read_bytes()).hexdigest()] = {"tipo": "esposto", "protocolli": [prot(num(), 2024)]}
    rotto = scrivi(d, "rotto_Bianchi.pdf", indice, protocolli=[prot(num(), 2024)])
    buono = scrivi(d, "zeta.pdf", indice, protocolli=[prot(num(), 2024)])
    originale = modulo_importazione._importa_file

    def guasto(db_, lotto_, f, *a, **k):
        if f.name.startswith("rotto"):
            raise ValueError("guasto sintetico con il nome rotto_Bianchi.pdf")
        return originale(db_, lotto_, f, *a, **k)
    monkeypatch.setattr(modulo_importazione, "_importa_file", guasto)
    importa(accedi(s["admin"]), "byte")
    with caplog.at_level("ERROR"):
        worker()
    l = _ultimo_lotto(db, "byte")
    assert l.stato == SI.concluso and l.conteggi["importati"] == 2 and l.conteggi["errori"] == {"errore_file": 1}
    doc = db.execute(select(Documento).where(Documento.sha256 == hashlib.sha256(strano.read_bytes()).hexdigest())).scalar_one()
    assert doc.nome_file == "esposto_�t�.pdf" and pratica_di(db, strano).titolo == "esposto_�t�"
    assert pratica_di(db, buono).storica
    assert "ValueError" in caplog.text and "Bianchi" not in caplog.text and "rotto" not in caplog.text
    assert db.execute(select(Documento).where(Documento.sha256 == hashlib.sha256(rotto.read_bytes()).hexdigest())).first() is None


def test_d1_file_e_cartelle_nascosti_non_si_importano(s, accedi, radice, indice, worker, db):
    d = radice / "nascosti"
    scrivi(d, "visibile.pdf", indice, protocolli=[prot(num(), 2024)])
    nascosti = [scrivi(d, "._visibile.pdf", indice), scrivi(d / ".cartella", "b.pdf", indice)]
    admin = accedi(s["admin"])
    assert {"cartella": "nascosti", "file": 1} in admin.get(f"{P}/importazioni").json()["cartelle"]
    importa(admin, "nascosti")
    worker()
    l = _ultimo_lotto(db, "nascosti")
    assert l.conteggi["importati"] == 1 and l.conteggi["saltati_per_formato"] == {"(nascosto)": 2}
    for f in nascosti:
        assert db.execute(select(Documento).where(Documento.sha256 == hashlib.sha256(f.read_bytes()).hexdigest())).first() is None


def test_d2_conferma_prende_prima_il_lock_del_ricalcolo(s, accedi, radice, indice, worker, db):
    """Con il ricalcolo in corso (lock preso da un'altra connessione) la conferma aspetta senza tenere bloccata
    la riga del collegamento: stesso ordine dei lock del ricalcolo, niente stallo."""
    import threading
    from sqlalchemy import text
    from api.collegamenti_documenti import BLOCCO_RICALCOLO
    from api.db import get_engine
    luogo = f"via Stallo {uuid.uuid4().hex[:5]}"
    a = scrivi(radice / "stallo", "a.pdf", indice, data="2024-03-01", luogo=luogo, protocolli=[prot(num(), 2024)])
    b = scrivi(radice / "stallo", "b.pdf", indice, data="2024-04-01", luogo=luogo, protocolli=[prot(num(), 2024)])
    importa(accedi(s["admin"]), "stallo")
    worker()
    [c] = collegamenti_tra(db, a, b)
    smi = accedi(s["smi"])
    with get_engine().connect() as ricalcolo:
        ricalcolo.execute(text("SELECT pg_advisory_lock(:k)"), {"k": BLOCCO_RICALCOLO})
        risposta = {}
        t = threading.Thread(target=lambda: risposta.setdefault(
            "r", smi.post(f"{P}/collegamenti-documenti/{c.id}/conferma")))
        t.start()
        time.sleep(1.0)
        assert t.is_alive()                                           # aspetta il lock del ricalcolo…
        with get_engine().connect() as altra:                         # …senza tenere la riga
            altra.execute(text("SELECT id FROM collegamento_documento WHERE id = :i FOR UPDATE NOWAIT"), {"i": c.id})
            altra.rollback()
        ricalcolo.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": BLOCCO_RICALCOLO})
        ricalcolo.commit()
        t.join(30)
    assert risposta["r"].status_code == 200 and pratica_di(db, a).id == pratica_di(db, b).id


def test_d2_un_errore_alla_chiusura_del_lotto_non_ferma_il_worker(s, accedi, radice, indice, worker, db, monkeypatch):
    scrivi(radice / "chiusura", "a.pdf", indice, protocolli=[prot(num(), 2024)])
    importa(accedi(s["admin"]), "chiusura")
    chiamate = {"n": 0}
    vero = modulo_importazione.ricalcola

    def una_volta_rotto(*a, **k):
        chiamate["n"] += 1
        if chiamate["n"] == 1:
            raise RuntimeError("guasto sintetico")
        return vero(*a, **k)
    monkeypatch.setattr(modulo_importazione, "ricalcola", una_volta_rotto)
    worker()                                     # il primo tentativo fallisce, il worker va avanti
    assert _ultimo_lotto(db, "chiusura").stato in (SI.in_analisi, SI.concluso)
    worker()
    assert _ultimo_lotto(db, "chiusura").stato == SI.concluso and chiamate["n"] >= 2


def test_d3_due_caricamenti_simultanei_dello_stesso_file_un_solo_documento(s, accedi, db):
    import threading
    contenuto = f"simultaneo {uuid.uuid4()}".encode()
    client = [accedi(s["smi"]), accedi(s["smi"])]
    via = threading.Barrier(2)
    esiti: list[int] = []

    def carica_(c):
        via.wait()
        esiti.append(c.post(f"{P}/pratiche", files=[("files", ("x.pdf", contenuto, PDF))]).status_code)
    fili = [threading.Thread(target=carica_, args=(c,)) for c in client]
    for f in fili:
        f.start()
    for f in fili:
        f.join(30)
    assert sorted(esiti) == [201, 409]
    sha = hashlib.sha256(contenuto).hexdigest()
    assert db.execute(select(func.count()).select_from(Documento).where(Documento.sha256 == sha)).scalar_one() == 1


def test_s1_il_worker_scorre_il_lotto_a_blocchi_alternando_con_le_analisi(s, accedi, radice, indice, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "import_file_per_giro", 3)
    for i in range(7):
        scrivi(radice / "blocchi", f"d{i}.pdf", indice, protocolli=[prot(num(), 2024)])
    importa(accedi(s["admin"]), "blocchi")
    assert modulo_importazione.gestisci_importazioni(get_archivio()) is True   # primo blocco: 3 file
    l = _ultimo_lotto(db, "blocchi")
    assert l.stato == SI.in_corso and l.conteggi["file_esaminati"] == 3 and l.conteggi["importati"] == 3
    # tra un blocco e l'altro il worker analizza (anche i caricamenti a mano): un lavoro, poi il blocco dopo
    ordine: list[str] = []
    vero = modulo_importazione.esegui_lotto

    def traccia(*a, **k):
        ordine.append("blocco")
        return vero(*a, **k)
    monkeypatch.setattr(modulo_importazione, "esegui_lotto", traccia)
    motore = MotoreHttp(http_client=TestClient(crea_app(indice=indice), base_url="http://finto"))
    import api.worker as modulo_worker
    vero_elabora = modulo_worker.elabora

    def elabora(*a, **k):
        ordine.append("analisi")
        return vero_elabora(*a, **k)
    monkeypatch.setattr(modulo_worker, "elabora", elabora)
    esegui_coda(client=motore, archivio=get_archivio(), dormi=lambda s: None)
    assert ordine[:4] == ["blocco", "analisi", "blocco", "analisi"]
    l = _ultimo_lotto(db, "blocchi")
    assert l.stato == SI.concluso and l.conteggi["importati"] == 7 and l.conteggi["analisi"]["completato"] == 7


def test_s2_storiche_di_uffici_diversi_non_si_uniscono(s, accedi, radice, indice, worker, db):
    luogo1, luogo2 = (f"via Uffici {uuid.uuid4().hex[:5]}" for _ in range(2))
    a1 = scrivi(radice / "uffici", "a1.pdf", indice, data="2024-03-01", luogo=luogo1, protocolli=[prot(num(), 2024)])
    b1 = scrivi(radice / "uffici", "b1.pdf", indice, data="2024-04-01", luogo=luogo1, protocolli=[prot(num(), 2024)])
    a2 = scrivi(radice / "uffici", "a2.pdf", indice, data="2024-03-01", luogo=luogo2, protocolli=[prot(num(), 2024)])
    b2 = scrivi(radice / "uffici", "b2.pdf", indice, data="2024-04-01", luogo=luogo2, protocolli=[prot(num(), 2024)])
    importa(accedi(s["admin"]), "uffici")
    worker()
    smi = accedi(s["smi"])

    def attribuisci(f, ufficio):
        p = pratica_di(db, f)
        assert smi.post(f"{P}/pratiche/{p.id}/assegnazione",
                        json={"versione": p.versione, "ufficio_id": str(ufficio.id)}).status_code == 200
    attribuisci(a1, s["a"])
    attribuisci(b1, s["b"])          # uffici diversi
    attribuisci(b2, s["a"])          # solo la più recente ha un ufficio
    [c1], [c2] = collegamenti_tra(db, a1, b1), collegamenti_tra(db, a2, b2)
    assert smi.post(f"{P}/collegamenti-documenti/{c1.id}/conferma").status_code == 200
    assert pratica_di(db, a1).id != pratica_di(db, b1).id                       # visibile, ma non uniti
    assert [x["pratica"]["id"] for x in smi.get(f"{P}/pratiche/{pratica_di(db, a1).id}/collegamenti").json()] == [
        str(pratica_di(db, b1).id)]
    assert smi.post(f"{P}/collegamenti-documenti/{c2.id}/conferma").status_code == 200
    p = pratica_di(db, a2)
    assert pratica_di(db, b2).id == p.id and p.ufficio_id == s["a"].id           # resta l'esposto più vecchio,
    reg = db.execute(select(RegistroAzioni).where(RegistroAzioni.azione == "pratica.unisci",   # con l'ufficio
                                                  RegistroAzioni.pratica_id == p.id)).scalar_one()
    assert reg.dettagli["ufficio_id"] == str(s["a"].id)
    assert ricalcola(db, motivo="prova").gruppi_con_uffici_diversi >= 1
    db.rollback()


def test_s5_migrazione_0008_downgrade_e_upgrade_con_dati():
    """Su un database a parte: head → dati storici e collegamenti → 0007 → head."""
    import argparse
    from alembic import command
    from alembic.config import Config
<<<<<<< HEAD
    from alembic.script import ScriptDirectory
=======
>>>>>>> origin/Syed
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    base = make_url(os.environ["ESPOSTI_DATABASE_URL"])
    nome = f"esposti_migr_{uuid.uuid4().hex[:8]}"
    amministra = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with amministra.connect() as c:
        c.execute(text(f'CREATE DATABASE "{nome}"'))
    url = base.set(database=nome).render_as_string(hide_password=False)
    cartella = Path(__file__).parent.parent
    cfg = Config(str(cartella / "alembic.ini"))
    cfg.set_main_option("script_location", str(cartella / "alembic"))
    cfg.cmd_opts = argparse.Namespace(x=[f"url={url}"])
    motore_db = create_engine(url)
    try:
        command.upgrade(cfg, "head")
        p1, p2, d1, d2, lid = (uuid.uuid4() for _ in range(5))
        with motore_db.begin() as c:
            c.execute(text("INSERT INTO importazione (id, tipo, stato, conteggi) VALUES (:l, 'cartella', 'concluso', '{}')"),
                      {"l": lid})
            for p, numero, unita in ((p1, "ESP-M-1", None), (p2, "ESP-M-2", p1)):
                c.execute(text("INSERT INTO pratica (id, numero, tipo, titolo, canale, stato, versione, unita_in_id) "
                               "VALUES (:p, :n, 'esposto', 't', 'importazione_storica', 'CHIUSA', 1, :u)"),
                          {"p": p, "n": numero, "u": unita})
            for d in (d1, d2):
                c.execute(text("INSERT INTO documento (id, pratica_id, nome_file, sha256, archivio, id_archivio, "
                               "importazione_id) VALUES (:d, :p, 'x.pdf', :s, 'locale', 'x', :l)"),
                          {"d": d, "p": p1, "s": uuid.uuid4().hex, "l": lid})
            a, b = sorted((d1, d2))
            c.execute(text("INSERT INTO collegamento_documento (id, documento_a_id, documento_b_id, tipo, stato) "
                           "VALUES (:i, :a, :b, 'protocollo', 'confermato')"), {"i": uuid.uuid4(), "a": a, "b": b})
        command.downgrade(cfg, "0007")
        with motore_db.begin() as c:
            assert c.execute(text("SELECT DISTINCT canale FROM pratica")).scalars().all() == ["import_cartella"]
            assert c.execute(text("SELECT count(*) FROM information_schema.tables WHERE table_name IN "
                                  "('importazione', 'protocollo_documento', 'collegamento_documento')")).scalar() == 0
            assert c.execute(text("SELECT count(*) FROM documento")).scalar() == 2
        with pytest.raises(Exception), motore_db.begin() as c:       # il vincolo del canale è quello di prima
            c.execute(text("UPDATE pratica SET canale = 'importazione_storica'"))
        command.upgrade(cfg, "head")
        with motore_db.begin() as c:
<<<<<<< HEAD
            testa = ScriptDirectory.from_config(cfg).get_current_head()      # l'ultima migrazione, qualunque sia
            assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == testa
=======
            assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0008"
>>>>>>> origin/Syed
            c.execute(text("UPDATE pratica SET canale = 'importazione_storica'"))
    finally:
        motore_db.dispose()
        with amministra.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{nome}" WITH (FORCE)'))
        amministra.dispose()


def test_n1_cartella_cambiata_durante_una_pausa_si_riparte_da_zero(s, accedi, radice, indice, worker, db, monkeypatch):
    """Un file che nell'ordine va prima, comparso tra un giro e l'altro, non si perde: la posizione salvata
    non vale più (l'impronta dell'elenco è cambiata) e si riparte da 0; i già importati contano come importati."""
    monkeypatch.setattr(get_settings(), "import_file_per_giro", 2)
    d = radice / "cambiata"
    for i in range(1, 6):
        scrivi(d, f"d{i:02d}.pdf", indice, protocolli=[prot(num(), 2024)])
    lid = importa(accedi(s["admin"]), "cambiata")["id"]
    assert modulo_importazione.gestisci_importazioni(get_archivio()) is True       # d01, d02
    assert _ultimo_lotto(db, "cambiata").conteggi["importati"] == 2
    nuovo = scrivi(d, "a00_nuovo.pdf", indice, protocolli=[prot(num(), 2024)])      # va prima di tutti
    worker()
    l = _ultimo_lotto(db, "cambiata")
    assert l.stato == SI.concluso
    assert (l.conteggi["importati"], l.conteggi["doppioni_nel_lotto"], l.conteggi["file_totali"],
            l.conteggi["ripartenze"]) == (6, 0, 6, 1)
    assert pratica_di(db, nuovo).storica                                            # importato davvero
    assert db.execute(select(func.count()).select_from(Documento).where(Documento.importazione_id == l.id)).scalar_one() == 6
    assert "importazione.cartella_cambiata" in _registro_azioni(db, lid)
    pubblici = accedi(s["admin"]).get(f"{P}/importazioni/{lid}").json()["conteggi"]
    assert not [k for k in pubblici if k.startswith("_")]


def _registro_azioni(db, lid) -> list[str]:
    return [r.azione for r in db.execute(select(RegistroAzioni).where(RegistroAzioni.oggetto_id == str(lid))).scalars()]


def test_n2_la_prova_si_scorre_a_blocchi_e_conta_i_doppioni_tra_i_blocchi(s, accedi, radice, indice, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "import_file_per_giro", 2)
    d = radice / "prova_blocchi"
    primo = scrivi(d, "a.pdf", indice)
    for nome in ("b.pdf", "c.pdf", "d.pdf"):
        scrivi(d, nome, indice)
    (d / "e_copia_di_a.pdf").write_bytes(primo.read_bytes())          # doppione in un blocco successivo
    prima = db.execute(select(func.count()).select_from(Documento)).scalar_one()
    admin = accedi(s["admin"])
    lid = importa(admin, "prova_blocchi", prova=True)["id"]
    assert modulo_importazione.gestisci_importazioni(get_archivio()) is True       # un blocco solo
    assert _ultimo_lotto(db, "prova_blocchi").stato == SI.in_corso
    while modulo_importazione.gestisci_importazioni(get_archivio()):
        pass
    l = admin.get(f"{P}/importazioni/{lid}").json()
    assert l["stato"] == "concluso" and (l["conteggi"]["da_importare"], l["conteggi"]["doppioni_nel_lotto"]) == (4, 1)
    assert not [k for k in l["conteggi"] if k.startswith("_")]
    assert "_impronte_viste" not in _ultimo_lotto(db, "prova_blocchi").conteggi          # tolte a fine prova
    assert db.execute(select(func.count()).select_from(Documento)).scalar_one() == prima


def test_n3_se_il_commit_fallisce_nessun_file_orfano_in_archivio(s, accedi, radice, indice, worker, db, monkeypatch):
    from api.models import CambioStato
    d = radice / "orfani"
    rotto = scrivi(d, "a_rotto.pdf", indice, protocolli=[prot(num(), 2024)])
    scrivi(d, "b_buono.pdf", indice, protocolli=[prot(num(), 2024)])
    originale = modulo_importazione._importa_file

    def commit_impossibile(db_, lotto_, f, *a, **k):
        chiave = originale(db_, lotto_, f, *a, **k)
        if f.name.startswith("a_rotto"):   # una riga che il database rifiuterà al commit (pratica inesistente)
            db_.add(CambioStato(pratica_id=uuid.uuid4(), da_stato=None, a_stato=Stato.IN_ANALISI, utente_id=None))
        return chiave
    monkeypatch.setattr(modulo_importazione, "_importa_file", commit_impossibile)
    prima = {p for p in get_archivio().radice.rglob("*") if p.is_file()}
    importa(accedi(s["admin"]), "orfani")
    worker()
    l = _ultimo_lotto(db, "orfani")
    assert l.stato == SI.concluso and l.conteggi["importati"] == 1 and l.conteggi["errori"] == {"errore_file": 1}
    assert db.execute(select(Documento).where(Documento.sha256 == hashlib.sha256(rotto.read_bytes()).hexdigest())).first() is None
    nuovi = {p for p in get_archivio().radice.rglob("*") if p.is_file()} - prima
    assert len([p for p in nuovi if not p.name.endswith(".testo.json")]) == 1   # solo il documento buono
