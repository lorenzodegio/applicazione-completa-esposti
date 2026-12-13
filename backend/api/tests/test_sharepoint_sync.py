"""Sincronizzazione con SharePoint: file messi direttamente su SharePoint, spostamento tra «Lavoro» e «Archivio»,
caricamento dall'interfaccia. Un SharePoint finto in memoria (stessa interfaccia di ArchivioSharePoint): nessuna
rete, solo dati SINTETICI. Il database delle prove è condiviso: ogni test usa contenuti unici e controlla i propri
documenti, mai i conteggi globali.
"""
import datetime as dt
import hashlib
import io
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from api import sharepoint_sync as sync
from api.archivio import get_archivio
from api.config import get_settings
from api.enums import Canale, Ruolo, Stato, StatoLavoro, TipoArchivio
from api.main import app
from api.models import Documento, ElementoSharePoint, LavoroMotore, Pratica
from api.worker import esegui_coda
from documenti import ArchivioCartellaLocale, ErroreArchivio, ErroreNonTrovato, RiferimentoArchivio, VoceArchivio
from motore.client import MotoreHttp
from motore.finto.app import crea_app

P = "/api/v1"
VECCHIO = "2020-01-01T00:00:00Z"


class ArchivioFinto:
    """SharePoint in memoria: stessa interfaccia di ArchivioSharePoint."""
    supporta_cartelle = True

    def __init__(self):
        self.file: dict[str, dict] = {}
        self.aperture = 0
        self.mosse: list[tuple[str, str, str]] = []
        self.guasto = False

    def metti(self, nome: str, dati: bytes, area: str = "lavoro", cartella: str = "", modificato: str = VECCHIO) -> str:
        """Una persona lascia un file su SharePoint."""
        id_ = uuid.uuid4().hex
        self.file[id_] = dict(nome=nome, dati=dati, area=area, cartella=cartella, etag=uuid.uuid4().hex,
                              modificato=modificato)
        return id_

    def salva(self, pratica_id, nome_file, contenuto, id_documento=None, *, area="lavoro", cartella=None):
        dati = contenuto.read()
        id_ = self.metti(nome_file, dati, area, cartella or str(pratica_id), modificato=dt.datetime.now(dt.timezone.utc).isoformat())
        return RiferimentoArchivio("sharepoint", id_, hashlib.sha256(dati).hexdigest(), len(dati), area, cartella)

    def salva_accanto(self, rif, suffisso, contenuto):
        base = self.file[rif.id_archivio]
        id_ = self.metti(f"{base['nome'].rsplit('.', 1)[0]}.{suffisso}", contenuto, base["area"], base["cartella"])
        return RiferimentoArchivio("sharepoint", id_, hashlib.sha256(contenuto).hexdigest(), len(contenuto))

    def apri(self, rif_id):
        self.aperture += 1
        if self.guasto:
            raise ErroreArchivio("guasto")
        if rif_id not in self.file:
            raise ErroreNonTrovato("assente")
        return io.BytesIO(self.file[rif_id]["dati"])

    def impronta(self, rif_id):
        return hashlib.sha256(self.file[rif_id]["dati"]).hexdigest()

    def elimina(self, rif_id):
        self.file.pop(rif_id, None)

    def verifica(self):
        pass

    def sposta(self, rif_id, area, cartella):
        if rif_id not in self.file:
            raise ErroreNonTrovato("assente")
        self.file[rif_id].update(area=area, cartella=cartella)
        self.mosse.append((rif_id, area, cartella))

    def elenca(self, area):
        if self.guasto:
            raise ErroreArchivio("guasto")
        for id_, f in list(self.file.items()):
            if f["area"] == area:
                yield VoceArchivio(id_archivio=id_, nome=f["nome"], dimensione=len(f["dati"]), area=area,
                                   cartella=f["cartella"], etag=f["etag"], modificato=f["modificato"])


def unico(prefisso: str = "documento sintetico") -> bytes:
    return f"{prefisso} {uuid.uuid4()}".encode()


def doc_di(db, dati: bytes) -> Documento | None:
    db.expire_all()
    return db.execute(select(Documento).where(Documento.sha256 == hashlib.sha256(dati).hexdigest())).scalar_one_or_none()


@pytest.fixture
def sp():
    return ArchivioFinto()


@pytest.fixture
def azzera_scansione(monkeypatch):
    monkeypatch.setattr(sync, "_ultima_scansione", 0.0)


def esegui_analisi(archivio) -> dict:
    motore = MotoreHttp(http_client=TestClient(crea_app(indice={}), base_url="http://finto"))
    return esegui_coda(client=motore, archivio=archivio, dormi=lambda s: None, importazioni=False, sharepoint=False)


# --- file messi direttamente su SharePoint --------------------------------------------------------------

def test_file_in_lavoro_diventa_pratica_e_segue_il_percorso_normale(sp, db):
    dati = unico()
    sp.metti("esposto rumori.pdf", dati, "lavoro")
    conteggi = sync.scansiona(sp)
    assert conteggi["importati"] == 1
    doc = doc_di(db, dati)
    pratica = db.get(Pratica, doc.pratica_id)
    assert (pratica.canale, pratica.stato, pratica.titolo) == (Canale.sharepoint, Stato.IN_ANALISI, "esposto rumori")
    assert doc.archivio == TipoArchivio.sharepoint and doc.area_archivio == "lavoro" and pratica.documento_principale_id == doc.id
    assert db.execute(select(LavoroMotore).where(LavoroMotore.documento_id == doc.id)).scalar_one().stato == StatoLavoro.in_coda
    esegui_analisi(sp)                                       # l'analisi la fa il worker, come per ogni documento
    db.expire_all()
    assert db.get(Pratica, pratica.id).stato == Stato.DA_SMISTARE   # ora la vede lo smistatore
    assert db.get(Documento, doc.id).id_archivio_testo         # il testo estratto sta accanto al documento su SharePoint


def test_file_in_archivio_diventa_pratica_storica_chiusa(sp, db):
    dati = unico()
    sp.metti("vecchio esposto.docx", dati, "archivio")
    sync.scansiona(sp)
    pratica = db.get(Pratica, doc_di(db, dati).pratica_id)
    assert pratica.canale == Canale.importazione_storica and pratica.storica
    esegui_analisi(sp)
    db.expire_all()
    assert db.get(Pratica, pratica.id).stato == Stato.CHIUSA     # archivio: non entra in Smistamento né in Inbox


def test_file_in_cartella_con_numero_di_pratica_si_aggiunge_a_quella_pratica(sp, db, crea_pratica):
    pratica = crea_pratica(Stato.IN_LAVORAZIONE)
    dati = unico()
    sp.metti("riscontro.pdf", dati, "lavoro", pratica.numero)
    prima = db.execute(select(Pratica.id)).all()
    sync.scansiona(sp)
    doc = doc_di(db, dati)
    assert doc.pratica_id == pratica.id and doc.cartella_archivio == pratica.numero
    assert len(db.execute(select(Pratica.id)).all()) == len(prima)    # nessuna pratica nuova


def test_doppione_non_crea_nulla_e_non_si_cancella(sp, db):
    dati = unico()
    sp.metti("a.pdf", dati)
    id_copia = sp.metti("copia di a.pdf", dati)
    conteggi = sync.scansiona(sp)
    assert conteggi["importati"] == 1 and conteggi["doppioni"] == 1
    assert id_copia in sp.file                                        # i file delle persone restano dove sono
    assert len(db.execute(select(Documento).where(Documento.sha256 == hashlib.sha256(dati).hexdigest())).all()) == 1


def test_un_file_esaminato_non_si_riscarica(sp, db):
    sp.metti("a.pdf", unico())
    sp.metti("b.xlsx", b"foglio")
    sync.scansiona(sp)
    letture = sp.aperture
    assert letture == 1                                               # l'xlsx non si legge nemmeno: formato saltato
    conteggi = sync.scansiona(sp)
    assert sp.aperture == letture and not conteggi["importati"]


def test_file_modificato_da_poco_si_rimanda(sp, db):
    dati = unico()
    sp.metti("in-corso.pdf", dati, modificato=dt.datetime.now(dt.timezone.utc).isoformat())
    conteggi = sync.scansiona(sp)
    assert conteggi["rimandati"] == 1 and doc_di(db, dati) is None
    assert db.execute(select(ElementoSharePoint).where(ElementoSharePoint.sha256 == hashlib.sha256(dati).hexdigest())).first() is None


def test_file_nascosti_vuoti_e_formati_non_supportati(sp, db):
    ids = [sp.metti("~$bozza.docx", unico()), sp.metti(".nascosto.pdf", unico()), sp.metti("vuoto.pdf", b""),
           sp.metti("tabella.xlsx", unico())]
    conteggi = sync.scansiona(sp)
    assert conteggi["importati"] == 0 and conteggi["saltati"] == 3 and conteggi["scartati"] == 1
    assert all(i in sp.file for i in ids)


def test_sharepoint_irraggiungibile_non_ferma_il_worker(sp, azzera_scansione):
    sp.guasto = True
    esito = sync.sincronizza(sp, forza=True)
    assert esito["errori_archivio"] == 1


def test_con_archivio_locale_nessuna_sincronizzazione(tmp_path):
    assert sync.sincronizza(ArchivioCartellaLocale(tmp_path / "a")) is None


def test_la_scansione_rispetta_l_intervallo(sp, azzera_scansione, monkeypatch):
    chiamate = []
    originale = sp.elenca
    monkeypatch.setattr(sp, "elenca", lambda area: (chiamate.append(area), originale(area))[1])
    sync.sincronizza(sp)
    n = len(chiamate)
    assert n == 3                                                     # «Lavoro», «Archivio» e «Da acquisire»
    sync.sincronizza(sp)
    assert len(chiamate) == n                                         # troppo presto: nessuna nuova scansione
    sync.sincronizza(sp, forza=True)
    assert len(chiamate) == 2 * n




def test_cartella_pronta_con_piu_documenti_diventa_una_pratica(sp, db):
    cartella = "segnalazione-rumori"
    marker_id = sp.metti("_PRONTA.txt", b"pronta", "da_acquisire", cartella)
    a, b = unico("allegato A"), unico("allegato B")
    sp.metti("esposto.pdf", a, "da_acquisire", cartella)
    sp.metti("foto.docx", b, "da_acquisire", cartella)
    conteggi = sync.scansiona_da_acquisire(sp)
    assert conteggi["importati"] == 2
    da = [doc_di(db, a), doc_di(db, b)]
    assert all(da)
    assert da[0].pratica_id == da[1].pratica_id
    pratica = db.get(Pratica, da[0].pratica_id)
    assert pratica.canale == Canale.sharepoint and pratica.stato == Stato.IN_ANALISI
    assert pratica.documento_principale_id in {da[0].id, da[1].id}
    assert marker_id not in sp.file  # il marcatore è monouso
    sync.allinea_posizioni(sp, limite=10_000)
    assert all(sp.file[d.id_archivio]["area"] == "lavoro" for d in da)
    assert all(sp.file[d.id_archivio]["cartella"] == pratica.numero for d in da)


def test_file_singolo_in_radice_da_acquisire_diventa_pratica(sp, db):
    dati = unico("documento singolo")
    sp.metti("esposto-singolo.pdf", dati, "da_acquisire", "")
    conteggi = sync.scansiona_da_acquisire(sp)
    assert conteggi["importati"] == 1
    doc = doc_di(db, dati)
    pratica = db.get(Pratica, doc.pratica_id)
    assert pratica.canale == Canale.sharepoint and pratica.stato == Stato.IN_ANALISI


def test_cartella_senza_marcatore_non_viene_acquisita(sp, db):
    dati = unico("cartella non pronta")
    sp.metti("esposto.pdf", dati, "da_acquisire", "caricamento-in-corso")
    conteggi = sync.scansiona_da_acquisire(sp)
    assert conteggi["in_attesa"] == 1
    assert doc_di(db, dati) is None


# --- spostamento tra Lavoro e Archivio -------------------------------------------------------------------

def _doc_su_sharepoint(db, sp, pratica, area="lavoro") -> Documento:
    dati = unico()
    id_ = sp.metti("atto.pdf", dati, area, pratica.numero)
    doc = Documento(pratica_id=pratica.id, nome_file="atto.pdf", sha256=hashlib.sha256(dati).hexdigest(),
                    archivio=TipoArchivio.sharepoint, id_archivio=id_, area_archivio=area, cartella_archivio=pratica.numero)
    db.add(doc)
    db.commit()
    return doc


def test_pratica_chiusa_va_in_archivio_e_riaperta_torna_in_lavoro(sp, db, crea_pratica):
    pratica = crea_pratica(Stato.IN_LAVORAZIONE)
    doc = _doc_su_sharepoint(db, sp, pratica)
    sync.allinea_posizioni(sp, limite=10_000)
    assert sp.file[doc.id_archivio]["area"] == "lavoro"                # nulla da fare finché è in lavorazione

    pratica.stato = Stato.CHIUSA
    db.commit()
    sync.allinea_posizioni(sp, limite=10_000)
    db.expire_all()
    assert sp.file[doc.id_archivio]["area"] == "archivio" and sp.file[doc.id_archivio]["cartella"] == pratica.numero
    assert db.get(Documento, doc.id).area_archivio == "archivio"

    pratica.stato = Stato.IN_LAVORAZIONE                              # riapertura
    db.commit()
    sync.allinea_posizioni(sp, limite=10_000)
    db.expire_all()
    assert sp.file[doc.id_archivio]["area"] == "lavoro" and db.get(Documento, doc.id).area_archivio == "lavoro"


def test_documento_cancellato_su_sharepoint_non_blocca_lo_spostamento(sp, db, crea_pratica):
    pratica = crea_pratica(Stato.CHIUSA)
    doc = _doc_su_sharepoint(db, sp, pratica, area="lavoro")
    del sp.file[doc.id_archivio]
    conteggi = sync.allinea_posizioni(sp, limite=10_000)
    db.expire_all()
    assert conteggi["mancanti"] >= 1 and db.get(Documento, doc.id).area_archivio == "archivio"   # non si riprova all'infinito
    assert not sync.allinea_posizioni(sp, limite=10_000)["mancanti"]


def test_file_lasciato_fuori_cartella_si_porta_nella_cartella_della_pratica(sp, db):
    dati = unico()
    sp.metti("sciolto.pdf", dati, "lavoro", "")
    sync.scansiona(sp)
    doc = doc_di(db, dati)
    sync.allinea_posizioni(sp, limite=10_000)
    pratica = db.get(Pratica, doc.pratica_id)
    assert sp.file[doc.id_archivio]["cartella"] == pratica.numero    # ora si trova da numero di pratica


# --- caricamento dall'interfaccia ------------------------------------------------------------------------

def test_caricamento_da_interfaccia_va_su_sharepoint_e_non_sul_disco(sp, db, crea_utente, accedi):
    app.dependency_overrides[get_archivio] = lambda: sp
    try:
        client = accedi(crea_utente(Ruolo.smistatore))
        radice = Path(get_settings().archivio_radice).expanduser()
        prima = {p for p in radice.rglob("*") if p.is_file()}
        dati = unico("esposto da interfaccia")
        r = client.post(f"{P}/pratiche", files=[("files", ("esposto.pdf", dati, "application/pdf"))])
        assert r.status_code == 201, r.text
        doc_id, numero = r.json()["documenti"][0]["id"], r.json()["pratica"]["numero"]
        doc = db.get(Documento, uuid.UUID(doc_id))
        assert doc.archivio == TipoArchivio.sharepoint and (doc.area_archivio, doc.cartella_archivio) == ("lavoro", numero)
        assert sp.file[doc.id_archivio]["dati"] == dati and sp.file[doc.id_archivio]["cartella"] == numero
        assert {p for p in radice.rglob("*") if p.is_file()} == prima         # niente sul disco della macchina
        c = client.get(f"{P}/documenti/{doc_id}/contenuto")                   # e l'interfaccia lo rilegge da SharePoint
        assert c.status_code == 200 and c.content == dati
    finally:
        app.dependency_overrides.pop(get_archivio, None)
