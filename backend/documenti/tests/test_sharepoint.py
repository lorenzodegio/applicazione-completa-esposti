"""ArchivioSharePoint contro un SharePoint finto in memoria (httpx.MockTransport): nessuna rete, solo dati sintetici."""
import hashlib
import io
import re
import uuid
from urllib.parse import quote

import httpx
import pytest

from documenti import AREA_ARCHIVIO, AREA_LAVORO, ErroreArchivio, ErroreNonTrovato
from documenti import sharepoint as modulo
from documenti.sharepoint import ArchivioSharePoint, ConfigSharePoint, nome_sicuro

CONFIG = ConfigSharePoint(tenant_id="t", client_id="c", client_secret="s", sito="esempio.sharepoint.com:/sites/ats")


from graph_finto import GRAPH_BASE, GraphFinto  # noqa: E402



@pytest.fixture
def graph():
    return GraphFinto()


@pytest.fixture
def arch(graph):
    return ArchivioSharePoint(CONFIG, client=graph.client, dormi=lambda s: None)


def test_salva_in_lavoro_nella_cartella_della_pratica(arch, graph):
    dati = b"contenuto sintetico"
    rif = arch.salva(uuid.uuid4(), "Esposto Rossi.pdf", io.BytesIO(dati), area=AREA_LAVORO, cartella="ESP-2026-000001")
    assert rif.archivio == "sharepoint" and rif.sha256 == hashlib.sha256(dati).hexdigest()
    assert rif.dimensione == len(dati) and (rif.area, rif.cartella) == ("lavoro", "ESP-2026-000001")
    assert graph.file() == {"Lavoro/ESP-2026-000001/Esposto Rossi.pdf": dati}
    assert graph.percorso_di(rif.id_archivio) == "Lavoro/ESP-2026-000001/Esposto Rossi.pdf"


def test_nome_con_caratteri_vietati_e_conflitto(arch, graph):
    a = arch.salva(uuid.uuid4(), "a/b:c?.pdf", io.BytesIO(b"1"), cartella="P1")
    b = arch.salva(uuid.uuid4(), "a/b:c?.pdf", io.BytesIO(b"2"), cartella="P1")   # stesso nome: non si sovrascrive
    assert a.id_archivio != b.id_archivio and len(graph.file()) == 2
    assert all("?" not in p and ":" not in p.split("/")[-1] for p in graph.file())
    assert nome_sicuro("../../x\\evil.pdf") == "evil.pdf" and nome_sicuro("~$bozza.docx") == "_bozza.docx"
    assert nome_sicuro("  ..  ") == "documento"


def test_file_grande_a_blocchi(arch, graph, monkeypatch):
    monkeypatch.setattr(modulo, "LIMITE_RICHIESTA_SEMPLICE", 10)
    monkeypatch.setattr(modulo, "BLOCCO_SESSIONE", 4)
    dati = bytes(range(26))
    rif = arch.salva(uuid.uuid4(), "grande.pdf", io.BytesIO(dati), cartella="P2")
    assert rif.sha256 == hashlib.sha256(dati).hexdigest() and rif.dimensione == 26
    assert graph.file() == {"Lavoro/P2/grande.pdf": dati}
    (sessione,) = graph.sessioni.values()
    assert sessione["intervalli"][0] == "bytes 0-3/26" and sessione["intervalli"][-1] == "bytes 24-25/26"
    assert len(sessione["intervalli"]) == 7


def test_file_non_riavvolgibile(arch, graph):
    class Solo:
        def __init__(self, b): self._b = io.BytesIO(b)
        def read(self, n=-1): return self._b.read(n)
        def seekable(self): return False
    rif = arch.salva(uuid.uuid4(), "x.pdf", Solo(b"abc"), cartella="P3")
    assert rif.dimensione == 3 and graph.file()["Lavoro/P3/x.pdf"] == b"abc"


def test_apri_e_impronta_senza_inviare_il_token_all_indirizzo_di_scarico(arch, graph):
    rif = arch.salva(uuid.uuid4(), "a.pdf", io.BytesIO(b"xyz"), cartella="P4")
    with arch.apri(rif.id_archivio) as f:
        assert f.read() == b"xyz"
    assert arch.impronta(rif.id_archivio) == rif.sha256
    assert graph.intestazioni_download and all("authorization" not in h for h in graph.intestazioni_download)


def test_apri_documento_mancante(arch):
    with pytest.raises(ErroreArchivio):
        arch.apri("NONESISTE")


def test_salva_accanto_e_riscrittura(arch, graph):
    rif = arch.salva(uuid.uuid4(), "Esposto.pdf", io.BytesIO(b"x"), cartella="P5")
    t1 = arch.salva_accanto(rif, "testo.json", b'{"pagine": []}')
    assert graph.percorso_di(t1.id_archivio) == "Lavoro/P5/Esposto.testo.json"
    t2 = arch.salva_accanto(rif, "testo.json", b'{"pagine": [1]}')       # nuova analisi: stesso file, stesso id
    assert t2.id_archivio == t1.id_archivio and arch.impronta(t2.id_archivio) == t2.sha256
    assert len([p for p in graph.file() if p.endswith(".testo.json")]) == 1
    with pytest.raises(ErroreArchivio):
        arch.salva_accanto(rif, "../x", b"")


def test_sposta_da_lavoro_ad_archivio_mantiene_l_id(arch, graph):
    rif = arch.salva(uuid.uuid4(), "a.pdf", io.BytesIO(b"1"), cartella="P6")
    arch.sposta(rif.id_archivio, AREA_ARCHIVIO, "P6")
    assert graph.percorso_di(rif.id_archivio) == "Archivio/P6/a.pdf"
    assert arch.impronta(rif.id_archivio) == rif.sha256               # lo stesso id si legge ancora
    arch.sposta(rif.id_archivio, AREA_LAVORO, "P7")                    # riapertura (e cartella diversa)
    assert graph.percorso_di(rif.id_archivio) == "Lavoro/P7/a.pdf"


def test_elenca_con_sottocartelle_e_pagine():
    g = GraphFinto(pagina=2)      # pagine da 2 elementi: si segue @odata.nextLink
    arch = ArchivioSharePoint(CONFIG, client=g.client, dormi=lambda s: None)
    for nome in ("a.pdf", "b.pdf", "c.docx"):
        arch.salva(uuid.uuid4(), nome, io.BytesIO(nome.encode()), cartella="ESP-1")
    g._nuovo(g._crea_percorso("Lavoro/ESP-2/sotto"), "d.pdf", contenuto=b"d")   # sottocartella fatta da una persona
    g._nuovo(g._crea_percorso("Lavoro"), "messo-a-mano.pdf", contenuto=b"m")   # file lasciato da una persona
    voci = list(arch.elenca(AREA_LAVORO))
    assert {(v.cartella, v.nome) for v in voci} == {
        ("ESP-1", "a.pdf"), ("ESP-1", "b.pdf"), ("ESP-1", "c.docx"), ("ESP-2/sotto", "d.pdf"), ("", "messo-a-mano.pdf")}
    mano = next(v for v in voci if v.nome == "messo-a-mano.pdf")
    assert mano.area == "lavoro" and mano.dimensione == 1 and mano.etag and mano.modificato.startswith("2026-")
    assert list(arch.elenca(AREA_ARCHIVIO)) == []


def test_sposta_elemento_inesistente(arch):
    with pytest.raises(ErroreNonTrovato):
        arch.sposta("NONESISTE", AREA_ARCHIVIO, "P1")


def test_elenca_area_inesistente(arch):
    assert list(arch.elenca(AREA_ARCHIVIO)) == []


def test_elimina_anche_se_gia_assente(arch, graph):
    rif = arch.salva(uuid.uuid4(), "a.pdf", io.BytesIO(b"1"), cartella="P8")
    arch.elimina(rif.id_archivio)
    assert graph.file() == {}
    arch.elimina(rif.id_archivio)   # già cancellato: nessun errore


def test_riprova_su_429_e_503(arch, graph):
    graph.da_fallire = [429, 503]
    rif = arch.salva(uuid.uuid4(), "a.pdf", io.BytesIO(b"1"), cartella="P9")
    assert graph.percorso_di(rif.id_archivio) == "Lavoro/P9/a.pdf"


def test_token_rinnovato_su_401(arch, graph):
    arch.salva(uuid.uuid4(), "a.pdf", io.BytesIO(b"1"), cartella="P10")
    graph.da_fallire = [401]
    arch.salva(uuid.uuid4(), "b.pdf", io.BytesIO(b"2"), cartella="P10")
    assert graph.token_emessi == 2


def test_errore_senza_nomi_di_file(arch, graph):
    graph.da_fallire = [403] * 3
    with pytest.raises(ErroreArchivio) as e:
        arch.salva(uuid.uuid4(), "Esposto-Rossi-Mario.pdf", io.BytesIO(b"1"), cartella="ESP-SEGRETA")
    assert "Rossi" not in str(e.value) and "SEGRETA" not in str(e.value) and "403" in str(e.value)


def test_verifica_crea_le_tre_cartelle(arch, graph):
    arch.verifica()
    assert {v["nome"] for v in graph._figli("RADICE")} == {"Lavoro", "Archivio", "Da acquisire"}
    n = len(graph.richieste)
    arch.verifica()                                    # ripetuta subito: nessuna richiesta
    assert len(graph.richieste) == n


def test_configurazione_incompleta():
    with pytest.raises(ErroreArchivio):
        ArchivioSharePoint(ConfigSharePoint(tenant_id="", client_id="c", client_secret="s", sito="x"))
