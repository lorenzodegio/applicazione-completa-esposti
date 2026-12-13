import io
import uuid

import pytest

from documenti.cartella import ArchivioCartellaSincronizzata
from documenti.interfaccia import AREA_ARCHIVIO, AREA_LAVORO, ErroreNonTrovato


def test_salva_apri_elenca_e_sposta(tmp_path):
    archivio = ArchivioCartellaSincronizzata(tmp_path)
    pratica = uuid.uuid4()
    doc = uuid.uuid4()
    rif = archivio.salva(pratica, "relazione.pdf", io.BytesIO(b"contenuto"), doc,
                         area=AREA_LAVORO, cartella="P-001")
    assert rif.archivio == "locale"
    assert rif.sha256
    assert archivio.apri(rif.id_archivio).read() == b"contenuto"
    voci = list(archivio.elenca(AREA_LAVORO))
    assert len(voci) == 1 and voci[0].cartella == "P-001"
    nuovo_id = archivio.sposta(rif.id_archivio, AREA_ARCHIVIO, "P-001")
    assert nuovo_id.startswith("Archivio/P-001/")
    assert archivio.apri(nuovo_id).read() == b"contenuto"
    assert list(archivio.elenca(AREA_LAVORO)) == []
    assert len(list(archivio.elenca(AREA_ARCHIVIO))) == 1
    with pytest.raises(ErroreNonTrovato):
        archivio.apri(rif.id_archivio)


def test_verifica_crea_solo_le_due_aree(tmp_path):
    archivio = ArchivioCartellaSincronizzata(tmp_path)
    archivio.verifica()
    assert (tmp_path / "Lavoro").is_dir()
    assert (tmp_path / "Archivio").is_dir()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Archivio", "Lavoro"]


def test_elenca_pdf_ingresso_senza_spostare_originale(tmp_path):
    archivio = ArchivioCartellaSincronizzata(tmp_path)
    ingresso = tmp_path / "Esposti" / "Documenti"
    ingresso.mkdir(parents=True)
    originale = ingresso / "esposto-123.pdf"
    originale.write_bytes(b"pdf originale")
    (ingresso / "note.txt").write_text("da ignorare")
    voci = list(archivio.elenca_ingressi())
    assert len(voci) == 1
    assert voci[0].id_archivio == "Esposti/Documenti/esposto-123.pdf"
    assert voci[0].area == "da_acquisire"
    assert archivio.apri(voci[0].id_archivio).read() == b"pdf originale"
    assert originale.exists()
