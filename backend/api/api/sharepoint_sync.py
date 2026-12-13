"""Sincronizzazione con SharePoint (solo con ESPOSTI_ARCHIVIO_TIPO=sharepoint): la chiama il worker tra un lavoro e l'altro.

Struttura: `<Lavoro>/<numero pratica>/<file>` per le pratiche non chiuse, `<Archivio>/<numero pratica>/<file>`
per le chiuse (docs/sharepoint.md). Due compiti:

1. **Allineamento** (a ogni giro, solo una query se non c'è nulla da fare): la posizione di un documento segue lo
   stato della pratica. Chiusa → il file passa in «Archivio»; riaperta → torna in «Lavoro». Lo decide l'applicazione:
   lo stato della pratica nel database è la verità. Anche una pratica unita a un'altra porta i documenti nella
   cartella della pratica che li contiene. L'identificativo SharePoint non cambia con lo spostamento.
2. **Scansione** (ogni ESPOSTI_SP_INTERVALLO_SCANSIONE_S secondi): i file che una persona ha messo direttamente
   su SharePoint diventano visibili nell'applicazione.
   - un file in `Lavoro` crea una pratica nuova (canale `sharepoint`) che segue il percorso normale (analisi →
     smistamento);
   - un file in `Archivio` crea una pratica storica già chiusa (come l'importazione in blocco);
   - un file dentro una cartella che ha il numero di una pratica esistente diventa un documento di quella pratica;
   - un file con la stessa impronta di un documento già presente non crea nulla (e non si cancella mai: i file
     delle persone restano dove sono);
   - si importano gli stessi formati dell'importazione in blocco (PDF, Word, RTF); gli altri si saltano.
   Un file modificato da meno di ESPOSTI_SP_ETA_MINIMA_S secondi si lascia al giro dopo: potrebbe essere un
   caricamento dell'applicazione non ancora registrato, o un salvataggio in corso.
   Il contenuto si legge in streaming solo per calcolare l'impronta: niente sul disco della macchina.

Nel registro e nel log solo conteggi: mai nomi di file né contenuti.
"""
import datetime as dt
import hashlib
import logging
import time
import uuid
from collections import Counter
from pathlib import Path

from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session

from documenti import (
    AREA_ACQUISIRE, AREA_ARCHIVIO, AREA_LAVORO, ArchivioDocumenti, ErroreArchivio, ErroreNonTrovato, VoceArchivio,
)

from .archivio import area_della_pratica
from .coda import accoda
from .config import get_settings
from .db import get_sessionmaker
from .enums import Canale, Stato, TipoArchivio
from .importazione import FORMATI, blocca_impronta, estensione
from .models import CambioStato, Documento, ElementoSharePoint, Pratica
from .numerazione import prossimo_numero
from .registro import registra

log = logging.getLogger("sharepoint")

LIMITE_SPOSTAMENTI_PER_GIRO = 50
# solo ciò che cambia qualcosa finisce nel registro (non i giri a vuoto, né i file rimandati)
CONTEGGI_DA_REGISTRARE = ("importati", "doppioni", "scartati", "saltati", "spostati", "mancanti", "errori")
MARCATORE_CARTELLA_PRONTA = "_PRONTA.txt"
_ultima_scansione = 0.0


def _ora() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _nascosto(nome: str) -> bool:
    """File che non sono documenti: nascosti, blocchi di Office (`~$...`), temporanei."""
    return nome.startswith((".", "~$")) or nome.lower().endswith((".tmp", ".crdownload", ".part"))


# --- 1. allineamento --------------------------------------------------------------------------------

def allinea_posizioni(archivio: ArchivioDocumenti, limite: int = LIMITE_SPOSTAMENTI_PER_GIRO) -> Counter:
    """Sposta su SharePoint i documenti la cui area o cartella non corrisponde a quella della pratica."""
    conteggi: Counter = Counter()
    area_attesa = case((Pratica.stato == Stato.CHIUSA, AREA_ARCHIVIO), else_=AREA_LAVORO)
    with get_sessionmaker()() as db:
        righe = db.execute(
            select(Documento, Pratica).join(Pratica, Pratica.id == Documento.pratica_id)
            .where(Documento.archivio == TipoArchivio.sharepoint)
            .where(or_(Documento.area_archivio.is_distinct_from(area_attesa),
                       Documento.cartella_archivio.is_distinct_from(Pratica.numero)))
            .order_by(Documento.caricato_il, Documento.id).limit(limite)).all()
        for doc, pratica in righe:
            area, cartella = area_della_pratica(pratica.stato), pratica.numero
            try:
                archivio.sposta(doc.id_archivio, area, cartella)
            except ErroreNonTrovato:
                conteggi["mancanti"] += 1       # cancellato su SharePoint: non si riprova all'infinito
            except ErroreArchivio:
                conteggi["errori"] += 1         # SharePoint non risponde: si riprova al giro dopo
                continue
            else:
                conteggi["spostati"] += 1
                if doc.id_archivio_testo:
                    try:
                        archivio.sposta(doc.id_archivio_testo, area, cartella)
                    except ErroreArchivio:
                        pass                    # il testo si rigenera con una nuova analisi
            doc.area_archivio, doc.cartella_archivio = area, cartella
            db.commit()
    return conteggi


# --- 2. scansione -------------------------------------------------------------------------------------

def _impronta(archivio: ArchivioDocumenti, id_archivio: str) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with archivio.apri(id_archivio) as f:
        while blocco := f.read(1024 * 1024):
            h.update(blocco)
            n += len(blocco)
    return h.hexdigest(), n


def _troppo_recente(voce: VoceArchivio) -> bool:
    if not voce.modificato:
        return False
    try:
        t = dt.datetime.fromisoformat(voce.modificato.replace("Z", "+00:00"))
    except ValueError:
        return False
    return (_ora() - t).total_seconds() < get_settings().sp_eta_minima_s


def scansiona(archivio: ArchivioDocumenti) -> Counter:
    """Un passaggio su «Lavoro» e «Archivio»: importa i file nuovi. Se SharePoint non risponde la scansione si
    interrompe (ErroreArchivio) e riparte dal giro successivo: i file già esaminati non si rifanno."""
    conteggi: Counter = Counter()
    with get_sessionmaker()() as db:
        noti: set[str] = set()
        for principale, testo in db.execute(select(Documento.id_archivio, Documento.id_archivio_testo)
                                            .where(Documento.archivio == TipoArchivio.sharepoint)):
            noti.add(principale)
            if testo:
                noti.add(testo)
        visti = dict(db.execute(select(ElementoSharePoint.id_archivio, ElementoSharePoint.etag)).all())
    for area in (AREA_LAVORO, AREA_ARCHIVIO):
        for voce in archivio.elenca(area):
            conteggi["file_visti"] += 1
            if voce.id_archivio in noti or visti.get(voce.id_archivio) == voce.etag:
                continue
            if _troppo_recente(voce):
                conteggi["rimandati"] += 1
                continue
            _esamina(archivio, voce, conteggi)
    return conteggi


def _registra_elemento(db: Session, voce: VoceArchivio, esito: str, sha: str | None) -> None:
    db.merge(ElementoSharePoint(id_archivio=voce.id_archivio, etag=voce.etag, esito=esito, sha256=sha,
                                esaminato_il=_ora()))


def _esamina(archivio: ArchivioDocumenti, voce: VoceArchivio, conteggi: Counter) -> None:
    cfg = get_settings()
    ext = estensione(Path(voce.nome))
    sha: str | None = None
    if _nascosto(voce.nome) or ext not in FORMATI:
        esito = "saltato"
    elif voce.dimensione == 0 or voce.dimensione > cfg.max_mb_per_file * 1024 * 1024:
        esito = "scartato"
    else:
        try:
            sha, dimensione = _impronta(archivio, voce.id_archivio)
        except ErroreNonTrovato:
            return                        # sparito nel frattempo
        except ErroreArchivio:
            conteggi["errori_archivio"] += 1
            return                        # non si registra: si riprova al prossimo giro
        esito = "importato"
    with get_sessionmaker()() as db:
        try:
            if esito == "importato":
                if _doppione(db, sha):
                    esito = "doppione"
                else:
                    _importa(db, voce, ext, sha, dimensione)
            _registra_elemento(db, voce, esito, sha)
            db.commit()
        except Exception as e:            # un file non ferma la scansione; nel log solo il tipo dell'errore
            db.rollback()
            log.error("file di SharePoint non importato: %s", type(e).__name__)
            conteggi["errori"] += 1
            with get_sessionmaker()() as db2:
                _registra_elemento(db2, voce, "errore", sha)
                db2.commit()
            return
    conteggi[{"importato": "importati", "doppione": "doppioni", "saltato": "saltati", "scartato": "scartati"}[esito]] += 1


def _doppione(db: Session, sha: str) -> bool:
    blocca_impronta(db, sha)   # lo stesso lock dei caricamenti: niente doppioni da richieste parallele
    return db.execute(select(Documento.id).where(Documento.sha256 == sha).limit(1)).first() is not None


def _importa(db: Session, voce: VoceArchivio, ext: str, sha: str, dimensione: int) -> None:
    """Un file di SharePoint diventa un documento: di una pratica esistente se sta in una cartella col suo numero,
    altrimenti di una pratica nuova. Il commit lo fa chi chiama."""
    pratica = None
    prima = voce.cartella.split("/")[0] if voce.cartella else ""
    if prima:
        pratica = db.execute(select(Pratica).where(Pratica.numero == prima)).scalar_one_or_none()
        if pratica is not None and pratica.unita_in_id:
            pratica = db.get(Pratica, pratica.unita_in_id) or pratica
    if pratica is None:
        canale = Canale.importazione_storica if voce.area == AREA_ARCHIVIO else Canale.sharepoint
        pratica = Pratica(numero=prossimo_numero(db), protocollo=None, tipo="esposto",
                          titolo=Path(voce.nome).stem[:300] or "documento", comune=None, canale=canale,
                          stato=Stato.IN_ANALISI)
        db.add(pratica)
        db.flush()
        db.add(CambioStato(pratica_id=pratica.id, da_stato=None, a_stato=Stato.IN_ANALISI, utente_id=None))
        registra(db, utente_id=None, azione="pratica.crea", oggetto_tipo="pratica", oggetto_id=pratica.id,
                 pratica_id=pratica.id, dettagli={"canale": canale.value, "origine": "sharepoint"})
    doc = Documento(id=uuid.uuid4(), pratica_id=pratica.id, nome_file=voce.nome[:500], tipo_mime=FORMATI[ext],
                    dimensione=dimensione, sha256=sha, archivio=TipoArchivio.sharepoint, id_archivio=voce.id_archivio,
                    area_archivio=voce.area, cartella_archivio=voce.cartella[:200], caricato_da=None,
                    caricato_il=_ora())
    db.add(doc)
    db.flush()
    if pratica.documento_principale_id is None:
        pratica.documento_principale_id = doc.id
    registra(db, utente_id=None, azione="documento.carica", oggetto_tipo="documento", oggetto_id=doc.id,
             pratica_id=pratica.id, dettagli={"sha256": sha, "dimensione": dimensione, "origine": "sharepoint"})
    accoda(db, doc, None)
    db.flush()


# --- acquisizione esplicita da SharePoint ---------------------------------------------------------------

def scansiona_da_acquisire(archivio: ArchivioDocumenti) -> Counter:
    """Importa elementi dalla cartella «Da acquisire».

    Una cartella viene importata come UNA pratica soltanto se contiene `_PRONTA.txt`.
    I file sciolti direttamente nella radice diventano ciascuno una pratica autonoma,
    dopo il periodo di attesa che evita di leggere caricamenti ancora in corso.
    """
    conteggi: Counter = Counter()
    voci = list(archivio.elenca(AREA_ACQUISIRE))
    marker_per_cartella = {v.cartella: v for v in voci
                           if v.nome.casefold() == MARCATORE_CARTELLA_PRONTA.casefold()}
    with get_sessionmaker()() as db:
        gia_esaminati = set(db.execute(select(ElementoSharePoint.id_archivio)).scalars())
        gia_esaminati.update(db.execute(select(Documento.id_archivio).where(
            Documento.archivio == TipoArchivio.sharepoint)).scalars())
    gruppi: dict[str, list[VoceArchivio]] = {}
    for voce in voci:
        if voce.nome.casefold() == MARCATORE_CARTELLA_PRONTA.casefold() or voce.id_archivio in gia_esaminati:
            continue
        if voce.cartella:
            gruppi.setdefault(voce.cartella, []).append(voce)
        else:
            # Un file singolo lasciato nella radice è una pratica autonoma.
            gruppi[f"__singolo__:{voce.id_archivio}"] = [voce]

    for chiave, gruppo in gruppi.items():
        cartella = gruppo[0].cartella
        singolo = chiave.startswith("__singolo__:")
        if not singolo and cartella not in marker_per_cartella:
            conteggi["in_attesa"] += len(gruppo)
            continue
        # Anche con il marcatore, non acquisire file che risultano ancora in caricamento.
        if any(_troppo_recente(v) for v in gruppo):
            conteggi["rimandati"] += len(gruppo)
            continue
        completato = _importa_gruppo_acquisizione(archivio, gruppo, conteggi)
        if completato and not singolo:
            # Il marcatore è monouso: evita che futuri file aggiunti per errore alla vecchia cartella
            # vengano interpretati come una seconda pratica.
            try:
                archivio.elimina(marker_per_cartella[cartella].id_archivio)
            except ErroreArchivio:
                pass
    return conteggi


def _importa_gruppo_acquisizione(archivio: ArchivioDocumenti, gruppo: list[VoceArchivio],
                                  conteggi: Counter) -> bool:
    """Un gruppo di file pronto diventa una sola pratica; i file restano su SharePoint."""
    cfg = get_settings()
    preparati: list[tuple[VoceArchivio, str, int, str]] = []
    da_registrare: list[tuple[VoceArchivio, str]] = []
    for voce in gruppo:
        ext = estensione(Path(voce.nome))
        if _nascosto(voce.nome) or ext not in FORMATI:
            conteggi["saltati"] += 1
            da_registrare.append((voce, "saltato"))
            continue
        if voce.dimensione == 0 or voce.dimensione > cfg.max_mb_per_file * 1024 * 1024:
            conteggi["scartati"] += 1
            da_registrare.append((voce, "scartato"))
            continue
        try:
            sha, dimensione = _impronta(archivio, voce.id_archivio)
        except ErroreNonTrovato:
            continue
        except ErroreArchivio:
            conteggi["errori_archivio"] += 1
            return False
        preparati.append((voce, sha, dimensione, ext))

    if not preparati and not da_registrare:
        return False

    with get_sessionmaker()() as db:
        try:
            for voce, esito in da_registrare:
                _registra_elemento(db, voce, esito, None)
            nuovi: list[tuple[VoceArchivio, str, int, str]] = []
            for voce, sha, dimensione, ext in preparati:
                if _doppione(db, sha):
                    _registra_elemento(db, voce, "doppione", sha)
                    conteggi["doppioni"] += 1
                else:
                    nuovi.append((voce, sha, dimensione, ext))

            if nuovi:
                prima = Path(nuovi[0][0].nome).stem[:300] or "pratica da SharePoint"
                pratica = Pratica(numero=prossimo_numero(db), protocollo=None, tipo="esposto",
                                  titolo=prima, comune=None, canale=Canale.sharepoint, stato=Stato.IN_ANALISI)
                db.add(pratica)
                db.flush()
                db.add(CambioStato(pratica_id=pratica.id, da_stato=None, a_stato=Stato.IN_ANALISI, utente_id=None))
                registra(db, utente_id=None, azione="pratica.crea", oggetto_tipo="pratica",
                         oggetto_id=pratica.id, pratica_id=pratica.id,
                         dettagli={"canale": Canale.sharepoint.value, "origine": "sharepoint_da_acquisire",
                                   "documenti": len(nuovi)})
                for voce, sha, dimensione, ext in nuovi:
                    doc = Documento(id=uuid.uuid4(), pratica_id=pratica.id, nome_file=voce.nome[:500],
                                    tipo_mime=FORMATI[ext], dimensione=dimensione, sha256=sha,
                                    archivio=TipoArchivio.sharepoint, id_archivio=voce.id_archivio,
                                    area_archivio=AREA_ACQUISIRE, cartella_archivio=voce.cartella[:200],
                                    caricato_da=None, caricato_il=_ora())
                    db.add(doc)
                    db.flush()
                    if pratica.documento_principale_id is None:
                        pratica.documento_principale_id = doc.id
                    registra(db, utente_id=None, azione="documento.carica", oggetto_tipo="documento",
                             oggetto_id=doc.id, pratica_id=pratica.id,
                             dettagli={"sha256": sha, "dimensione": dimensione, "origine": "sharepoint_da_acquisire"})
                    accoda(db, doc, None)
                    _registra_elemento(db, voce, "importato", sha)
                    conteggi["importati"] += 1
            db.commit()
            return True
        except Exception as e:
            db.rollback()
            log.error("gruppo SharePoint non importato: %s", type(e).__name__)
            conteggi["errori"] += 1
            return False


# --- punto d'ingresso per il worker ----------------------------------------------------------------------

def sincronizza(archivio: ArchivioDocumenti, *, forza: bool = False) -> dict[str, int] | None:
    """Allineamento a ogni chiamata; scansione solo se è passato l'intervallo (o con `forza`). None con l'archivio
    locale. Un errore di SharePoint non ferma il worker: si riprova al giro dopo."""
    global _ultima_scansione
    if not getattr(archivio, "supporta_cartelle", False):
        return None
    conteggi: Counter = Counter()
    try:
        conteggi.update(allinea_posizioni(archivio))
        adesso = time.monotonic()
        if forza or not _ultima_scansione or adesso - _ultima_scansione >= get_settings().sp_intervallo_scansione_s:
            _ultima_scansione = adesso
            conteggi.update(scansiona(archivio))
            conteggi.update(scansiona_da_acquisire(archivio))
    except ErroreArchivio as e:
        log.warning("SharePoint non raggiungibile durante la sincronizzazione: %s", type(e).__name__)
        conteggi["errori_archivio"] += 1
    if any(conteggi[k] for k in CONTEGGI_DA_REGISTRARE):
        log.info("sincronizzazione SharePoint: %s", dict(conteggi))
        with get_sessionmaker()() as db:
            registra(db, utente_id=None, azione="sharepoint.sincronizza", oggetto_tipo="archivio", dettagli=dict(conteggi))
            db.commit()
    return dict(conteggi)
