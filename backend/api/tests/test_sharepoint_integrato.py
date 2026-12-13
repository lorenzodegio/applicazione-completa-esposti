"""SharePoint, prova integrata: il client vero (ArchivioSharePoint) contro un Graph finto in memoria, con API, database
e worker veri. Verifica i due modi di lavorare e la regola «Lavoro = non chiuse, Archivio = chiuse». Solo dati SINTETICI.

1. dall'interfaccia: il file va subito su SharePoint (mai sul disco), il worker lo elabora e il testo estratto sta accanto;
2. da SharePoint: ciò che una persona mette in «Lavoro», in «Archivio» o in «Da acquisire» compare nell'applicazione.
"""
import hashlib
import json
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "documenti" / "tests"))
from graph_finto import GraphFinto  # noqa: E402

from api import sharepoint_sync as sync  # noqa: E402
from api.archivio import get_archivio  # noqa: E402
from api.config import get_settings  # noqa: E402
from api.enums import Canale, Ruolo, Stato, TipoArchivio  # noqa: E402
from api.main import app  # noqa: E402
from api.models import Documento, ElementoSharePoint, Pratica  # noqa: E402
from api.worker import cartella_temporanea, esegui_coda  # noqa: E402
from documenti.sharepoint import ArchivioSharePoint, ConfigSharePoint  # noqa: E402
from motore.client import MotoreHttp  # noqa: E402
from motore.finto.app import crea_app  # noqa: E402

P = "/api/v1"
CONFIG = ConfigSharePoint(tenant_id="t", client_id="c", client_secret="s", sito="esempio.sharepoint.com:/sites/ats")


@pytest.fixture
def graph():
    return GraphFinto()


@pytest.fixture
def arch(graph, monkeypatch):
    monkeypatch.setattr(sync, "_ultima_scansione", 0.0)
    return ArchivioSharePoint(CONFIG, client=graph.client, dormi=lambda s: None)


@pytest.fixture
def api(arch):
    app.dependency_overrides[get_archivio] = lambda: arch
    yield
    app.dependency_overrides.pop(get_archivio, None)


def unico(prefisso: str) -> bytes:
    return f"{prefisso} {uuid.uuid4()}".encode()


def persona_mette(graph: GraphFinto, percorso_cartella: str, nome: str, dati: bytes) -> None:
    """Una persona carica un file direttamente su SharePoint (non passa dall'applicazione)."""
    graph._nuovo(graph._crea_percorso(percorso_cartella), nome, contenuto=dati)


def analizza(arch) -> dict:
    motore = MotoreHttp(http_client=TestClient(crea_app(indice={}), base_url="http://finto"))
    return esegui_coda(client=motore, archivio=arch, dormi=lambda s: None, importazioni=False, sharepoint=False)


def doc_di(db, dati: bytes) -> Documento:
    db.expire_all()
    return db.execute(select(Documento).where(Documento.sha256 == hashlib.sha256(dati).hexdigest())).scalar_one()


def percorsi(graph: GraphFinto, prefisso: str) -> set[str]:
    return {p for p in graph.file() if p.startswith(prefisso)}


def temporanei() -> set[str]:
    return {str(p) for p in Path(cartella_temporanea()).rglob("*")}


# --- 1. dall'interfaccia ---------------------------------------------------------------------------------

def test_caricamento_dall_interfaccia_elaborazione_chiusura_e_riapertura(api, arch, graph, db, crea_utente, accedi):
    radice = Path(get_settings().archivio_radice).expanduser()
    locali_prima = {p for p in radice.rglob("*") if p.is_file()}
    temp_prima = temporanei()
    client = accedi(crea_utente(Ruolo.smistatore))
    a, b = unico("primo documento"), unico("secondo documento")
    r = client.post(f"{P}/pratiche", files=[("files", ("atto uno.pdf", a, "application/pdf")),
                                            ("files", ("atto due.pdf", b, "application/pdf"))])
    assert r.status_code == 201, r.text
    numero = r.json()["pratica"]["numero"]

    # su SharePoint, in «Lavoro/<numero>», e niente sul disco della macchina
    assert {p for p in graph.file() if f"Lavoro/{numero}/" in p} == {f"Lavoro/{numero}/atto uno.pdf",
                                                                   f"Lavoro/{numero}/atto due.pdf"}
    assert {p for p in radice.rglob("*") if p.is_file()} == locali_prima

    # il worker legge da SharePoint, elabora in memoria e salva il testo accanto al documento
    assert analizza(arch).get("completato") == 2
    assert temporanei() == temp_prima                                    # cartella temporanea ripulita
    assert f"Lavoro/{numero}/atto uno.testo.json" in graph.file()
    db.expire_all()
    pratica = db.execute(select(Pratica).where(Pratica.numero == numero)).scalar_one()
    assert pratica.stato == Stato.DA_SMISTARE
    doc = doc_di(db, a)
    assert json.loads(graph.file()[f"Lavoro/{numero}/atto uno.testo.json"])["pagine"] is not None
    assert client.get(f"{P}/documenti/{doc.id}/testo").status_code == 200   # l'interfaccia rilegge da SharePoint
    assert client.get(f"{P}/documenti/{doc.id}/contenuto").content == a
    id_prima = doc.id_archivio

    # pratica chiusa → «Archivio» (documenti e testo); stesso identificativo
    pratica.stato = Stato.CHIUSA
    db.commit()
    sync.sincronizza(arch, forza=True)
    assert percorsi(graph, "Lavoro/" + numero) == set()
    assert percorsi(graph, "Archivio/" + numero) == {f"Archivio/{numero}/atto uno.pdf", f"Archivio/{numero}/atto due.pdf",
                                                      f"Archivio/{numero}/atto uno.testo.json",
                                                      f"Archivio/{numero}/atto due.testo.json"}
    db.expire_all()
    assert (doc_di(db, a).id_archivio, doc_di(db, a).area_archivio) == (id_prima, "archivio")
    assert client.get(f"{P}/documenti/{doc.id}/contenuto").content == a   # si apre anche da «Archivio»

    # riaperta → di nuovo in «Lavoro»
    pratica = db.get(Pratica, pratica.id)
    pratica.stato = Stato.IN_LAVORAZIONE
    db.commit()
    sync.sincronizza(arch, forza=True)
    assert percorsi(graph, "Archivio/" + numero) == set() and len(percorsi(graph, "Lavoro/" + numero)) == 4


# --- 2. da SharePoint --------------------------------------------------------------------------------

def test_file_messo_in_lavoro_compare_nell_applicazione_e_si_ordina(api, arch, graph, db):
    dati = unico("esposto messo a mano")
    persona_mette(graph, "Lavoro", "rumori via roma.pdf", dati)
    sync.sincronizza(arch, forza=True)
    doc = doc_di(db, dati)
    pratica = db.get(Pratica, doc.pratica_id)
    assert (pratica.canale, pratica.stato, doc.archivio) == (Canale.sharepoint, Stato.IN_ANALISI, TipoArchivio.sharepoint)
    assert analizza(arch).get("completato") == 1
    sync.sincronizza(arch)                                               # allineamento: file nella cartella della pratica
    db.expire_all()
    pratica = db.get(Pratica, pratica.id)
    assert pratica.stato == Stato.DA_SMISTARE                            # ora la vede lo smistatore
    assert f"Lavoro/{pratica.numero}/rumori via roma.pdf" in graph.file()
    assert "Lavoro/rumori via roma.pdf" not in graph.file()


def test_file_messo_in_archivio_diventa_pratica_chiusa_e_resta_in_archivio(api, arch, graph, db):
    dati = unico("vecchio esposto")
    persona_mette(graph, "Archivio", "vecchio.pdf", dati)
    sync.sincronizza(arch, forza=True)
    doc = doc_di(db, dati)
    assert analizza(arch).get("completato") == 1
    sync.sincronizza(arch)
    db.expire_all()
    pratica = db.get(Pratica, doc.pratica_id)
    assert (pratica.canale, pratica.stato) == (Canale.importazione_storica, Stato.CHIUSA)
    assert f"Archivio/{pratica.numero}/vecchio.pdf" in graph.file()


def test_cartella_da_acquisire_con_due_documenti_e_marcatore_e_una_sola_pratica(api, arch, graph, db):
    a, b = unico("allegato uno"), unico("allegato due")
    persona_mette(graph, "Da acquisire/caso rumori", "relazione.pdf", a)
    persona_mette(graph, "Da acquisire/caso rumori", "foto.pdf", b)
    sync.sincronizza(arch, forza=True)
    db.expire_all()
    assert db.execute(select(Documento).where(Documento.sha256 == hashlib.sha256(a).hexdigest())).first() is None  # manca _PRONTA
    persona_mette(graph, "Da acquisire/caso rumori", "_PRONTA.txt", b"ok")
    sync.sincronizza(arch, forza=True)
    da, db_ = doc_di(db, a), doc_di(db, b)
    assert da.pratica_id == db_.pratica_id
    assert db.get(Pratica, da.pratica_id).canale == Canale.sharepoint
    assert "Da acquisire/caso rumori/_PRONTA.txt" not in graph.file()           # marcatore monouso
    assert analizza(arch).get("completato") == 2
    sync.sincronizza(arch)
    numero = db.get(Pratica, da.pratica_id).numero
    assert {f"Lavoro/{numero}/relazione.pdf", f"Lavoro/{numero}/foto.pdf"} <= set(graph.file())
    assert not [p for p in graph.file() if p.startswith("Da acquisire/") and p.endswith(".pdf")]


def test_file_aggiunto_nella_cartella_di_una_pratica_esistente_si_aggiunge_a_quella_pratica(api, arch, graph, db, crea_utente, accedi):
    client = accedi(crea_utente(Ruolo.smistatore))
    r = client.post(f"{P}/pratiche", files=[("files", ("base.pdf", unico("base"), "application/pdf"))])
    numero = r.json()["pratica"]["numero"]
    nuovo = unico("allegato aggiunto a mano")
    persona_mette(graph, f"Lavoro/{numero}", "integrazione.pdf", nuovo)
    sync.sincronizza(arch, forza=True)
    assert db.get(Pratica, doc_di(db, nuovo).pratica_id).numero == numero
