"""Importazione in blocco di documenti storici da una cartella (piano 5.2).

- La **radice** è fissa, da configurazione (ESPOSTI_IMPORT_RADICE, montata in sola lettura). Dal browser e dal
  comando si indica solo una sua sottocartella relativa: niente percorsi assoluti, niente `..`, niente link
  simbolici (né nel percorso né tra i file).
- Un **lotto** (`importazione`) scorre i file uno alla volta: PDF, Word (.doc, .docx) e RTF diventano
  documenti di una nuova **pratica storica** (canale `importazione_storica`), in coda per il motore; gli altri
  formati si saltano e si contano per estensione. Un file con la stessa impronta di un documento già presente
  non crea nulla (né documento né analisi).
- **Ripresa**: rilanciare un lotto interrotto riparte da capo sulla stessa cartella; la deduplica per sha256
  salta ciò che è già stato importato, e i conteggi si rifanno (i file già importati da questo lotto contano
  come importati, non come «già presenti»).
- Quando le analisi del lotto sono concluse, il worker ricalcola i collegamenti su tutto l'archivio
  (`collegamenti_documenti.ricalcola`) e chiude il lotto.
- Nel lotto e nel registro **solo conteggi**: mai nomi di file, protocolli o contenuti.
"""
import datetime as dt
import hashlib
import logging
import mimetypes
import os
import uuid
from pathlib import Path, PurePosixPath

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from documenti import ArchivioDocumenti, ErroreArchivio

from .coda import accoda
from .collegamenti_documenti import ricalcola
from .config import get_settings
from .db import get_engine, get_sessionmaker
from .enums import Canale, Stato, StatoImportazione as SI, StatoLavoro, TipoArchivio
from .models import CambioStato, Documento, Importazione, LavoroMotore, Pratica
from .numerazione import prossimo_numero
from .registro import registra

log = logging.getLogger("importazione")

FORMATI = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".rtf": "application/rtf",
}
BLOCCO_IMPORTAZIONE = 727_002            # pg_try_advisory_lock: un lotto alla volta, anche tra worker e comando
PROFONDITA_CARTELLE = 3                  # sottocartelle elencate per la scelta
OGNI_N_FILE = 10                         # ogni quanti file si salvano i conteggi (avanzamento)
SENZA_ESTENSIONE = "(senza estensione)"


class ErroreCartella(Exception):
    """Cartella non ammessa o non disponibile. `codice` è un codice, mai un percorso."""
    def __init__(self, codice: str):
        super().__init__(codice)
        self.codice = codice


def _ora() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


# --- radice e cartelle -------------------------------------------------------------------------

def radice() -> Path | None:
    r = get_settings().import_radice
    if not r:
        return None
    p = Path(r)
    return p.resolve() if p.is_dir() else None


def _nascosta(nome: str) -> bool:
    return nome.startswith(".")


def elenca_cartelle() -> list[dict]:
    """Sottocartelle della radice (fino a PROFONDITA_CARTELLE livelli), senza link simbolici né cartelle
    nascoste, con il numero di file (anche nelle sottocartelle). Percorsi relativi, con «/»."""
    base = radice()
    if base is None:
        return []
    out = []
    for cartella, sottocartelle, _ in os.walk(base, followlinks=False):
        attuale = Path(cartella)
        livello = len(attuale.relative_to(base).parts)
        sottocartelle[:] = sorted(d for d in sottocartelle
                                  if not _nascosta(d) and not (attuale / d).is_symlink())
        if livello >= PROFONDITA_CARTELLE:
            sottocartelle[:] = []
        if livello == 0:
            continue
        out.append({"cartella": attuale.relative_to(base).as_posix(), "file": sum(1 for _ in file_della_cartella(attuale))})
    return sorted(out, key=lambda c: c["cartella"])


def risolvi(cartella: str) -> Path:
    """Da percorso relativo (scelto tra quelli elencati) a cartella reale dentro la radice. Rifiuta
    percorsi assoluti, `..`, componenti nascosti e link simbolici in qualunque punto del percorso."""
    base = radice()
    if base is None:
        raise ErroreCartella("importazione_non_configurata")
    if not cartella or "\\" in cartella or "\x00" in cartella:
        raise ErroreCartella("cartella_non_valida")
    rel = PurePosixPath(cartella)
    if rel.is_absolute() or any(p in ("", ".", "..") or _nascosta(p) for p in rel.parts):
        raise ErroreCartella("cartella_non_valida")
    attuale = base
    for parte in rel.parts:
        attuale = attuale / parte
        if attuale.is_symlink():
            raise ErroreCartella("cartella_non_valida")
    try:
        reale = attuale.resolve(strict=True)
    except OSError:
        raise ErroreCartella("cartella_non_trovata")
    if reale != base and base not in reale.parents or not reale.is_dir():
        raise ErroreCartella("cartella_non_trovata")
    return reale


def file_della_cartella(cartella: Path):
    """Tutti i file regolari, in ordine, anche nelle sottocartelle; i link simbolici si ignorano."""
    for dirpath, dirnames, filenames in os.walk(cartella, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not (Path(dirpath) / d).is_symlink())
        for nome in sorted(filenames):
            p = Path(dirpath) / nome
            if not p.is_symlink() and p.is_file():
                yield p


def estensione(p: Path) -> str:
    return p.suffix.lower() or SENZA_ESTENSIONE


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while blocco := f.read(1024 * 1024):
            h.update(blocco)
    return h.hexdigest()


# --- lotti ---------------------------------------------------------------------------------------

def crea_lotto(db: Session, *, cartella: str, prova: bool, utente_id: uuid.UUID | None) -> Importazione:
    risolvi(cartella)  # solleva ErroreCartella
    lotto = Importazione(id=uuid.uuid4(), tipo="cartella", cartella=cartella, prova=prova, stato=SI.in_coda,
                         avviata_da=utente_id, avviata_il=_ora(), aggiornata_il=_ora(), conteggi={})
    db.add(lotto)
    db.flush()
    registra(db, utente_id=utente_id, azione="importazione.crea", oggetto_tipo="importazione", oggetto_id=lotto.id,
             dettagli={"prova": prova})
    return lotto


def riprendi_lotto(db: Session, lotto: Importazione, utente_id: uuid.UUID | None) -> None:
    """Un lotto in errore torna in coda; uno in corso (interrotto) lo riprende comunque il worker."""
    if lotto.stato == SI.errore:
        lotto.stato, lotto.esito, lotto.aggiornata_il = SI.in_coda, None, _ora()
    registra(db, utente_id=utente_id, azione="importazione.riprendi", oggetto_tipo="importazione",
             oggetto_id=lotto.id)


def analisi_del_lotto(db: Session, lotto_id: uuid.UUID) -> dict[str, int]:
    righe = db.execute(select(LavoroMotore.stato, func.count()).join(Documento, Documento.id == LavoroMotore.documento_id)
                       .where(Documento.importazione_id == lotto_id).group_by(LavoroMotore.stato)).all()
    out = {s.value: 0 for s in StatoLavoro}
    out.update({s.value: n for s, n in righe})
    return out


class _Blocco:
    """Lock di sessione su una connessione dedicata: si libera anche se il processo muore."""
    def __init__(self) -> None:
        self.conn = get_engine().connect()
        self.preso = bool(self.conn.exec_driver_sql(f"SELECT pg_try_advisory_lock({BLOCCO_IMPORTAZIONE})").scalar())
        self.conn.commit()

    def rilascia(self) -> None:
        try:
            if self.preso:
                self.conn.exec_driver_sql(f"SELECT pg_advisory_unlock({BLOCCO_IMPORTAZIONE})")
                self.conn.commit()
        finally:
            self.conn.close()


def esegui_lotto(lotto_id: uuid.UUID, archivio: ArchivioDocumenti) -> bool:
    """Scorre la cartella del lotto. False se un altro lotto è già in lavorazione (si riproverà)."""
    blocco = _Blocco()
    if not blocco.preso:
        blocco.rilascia()
        return False
    try:
        _scorri(lotto_id, archivio)
        return True
    finally:
        blocco.rilascia()


def _salva_conteggi(db: Session, lotto: Importazione, conteggi: dict) -> None:
    lotto.conteggi = {**conteggi, "saltati_per_formato": dict(conteggi["saltati_per_formato"]),
                      "errori": dict(conteggi["errori"])}
    lotto.aggiornata_il = _ora()
    db.commit()


def _scorri(lotto_id: uuid.UUID, archivio: ArchivioDocumenti) -> None:
    cfg = get_settings()
    Sessione = get_sessionmaker()
    with Sessione() as db:
        lotto = db.get(Importazione, lotto_id)
        if lotto is None or lotto.stato not in (SI.in_coda, SI.in_corso):
            return
        ripresa = lotto.stato == SI.in_corso
        lotto.stato, lotto.iniziata_il, lotto.aggiornata_il = SI.in_corso, lotto.iniziata_il or _ora(), _ora()
        registra(db, utente_id=None, azione="importazione.inizia", oggetto_tipo="importazione", oggetto_id=lotto.id,
                 dettagli={"ripresa": ripresa, "prova": lotto.prova})
        db.commit()
        try:
            base = risolvi(lotto.cartella or "")
            elenco = list(file_della_cartella(base))
        except ErroreCartella as e:
            lotto.stato, lotto.esito, lotto.aggiornata_il = SI.errore, e.codice, _ora()
            registra(db, utente_id=None, azione="importazione.errore", oggetto_tipo="importazione",
                     oggetto_id=lotto.id, dettagli={"codice": e.codice})
            db.commit()
            return
        chiave = "da_importare" if lotto.prova else "importati"
        conteggi: dict = {"file_totali": len(elenco), "file_esaminati": 0, chiave: 0, "gia_presenti": 0,
                          "doppioni_nel_lotto": 0, "saltati_per_formato": {}, "errori": {}}
        _salva_conteggi(db, lotto, conteggi)
        visti: set[str] = set()

        def errore(codice: str) -> None:
            conteggi["errori"][codice] = conteggi["errori"].get(codice, 0) + 1

        for i, f in enumerate(elenco, 1):
            conteggi["file_esaminati"] = i
            ext = estensione(f)
            if ext not in FORMATI:
                conteggi["saltati_per_formato"][ext] = conteggi["saltati_per_formato"].get(ext, 0) + 1
            else:
                try:
                    dimensione = f.stat().st_size
                    if dimensione == 0:
                        errore("file_vuoto")
                    elif dimensione > cfg.max_mb_per_file * 1024 * 1024:
                        errore("file_troppo_grande")
                    else:
                        sha = _sha256(f)
                        if sha in visti:
                            conteggi["doppioni_nel_lotto"] += 1
                        else:
                            visti.add(sha)
                            esistente = db.execute(select(Documento.importazione_id).where(Documento.sha256 == sha)
                                                   .order_by(Documento.caricato_il).limit(1)).first()
                            if esistente is not None:
                                conteggi[chiave if esistente[0] == lotto.id else "gia_presenti"] += 1
                            elif lotto.prova:
                                conteggi[chiave] += 1
                            else:
                                _importa_file(db, lotto, f, ext, sha, archivio)
                                conteggi[chiave] += 1
                except OSError:
                    db.rollback()
                    errore("lettura")
                except ErroreArchivio:
                    db.rollback()
                    errore("archivio")
            if i % OGNI_N_FILE == 0:
                _salva_conteggi(db, lotto, conteggi)

        lotto.stato = SI.concluso if lotto.prova else SI.in_analisi
        if lotto.prova:
            lotto.conclusa_il, lotto.esito = _ora(), "prova"
        _salva_conteggi(db, lotto, conteggi)
        registra(db, utente_id=None, azione="importazione.scansione_conclusa", oggetto_tipo="importazione",
                 oggetto_id=lotto.id, dettagli={"prova": lotto.prova, **lotto.conteggi})
        db.commit()


def _importa_file(db: Session, lotto: Importazione, f: Path, ext: str, sha: str, archivio: ArchivioDocumenti) -> None:
    """Un file = una pratica storica con un documento, in coda per il motore. Una transazione per file."""
    pratica = Pratica(numero=prossimo_numero(db), protocollo=None, tipo="esposto", titolo=f.stem[:300] or "documento",
                      comune=None, canale=Canale.importazione_storica, stato=Stato.IN_ANALISI)
    db.add(pratica)
    db.flush()
    db.add(CambioStato(pratica_id=pratica.id, da_stato=None, a_stato=Stato.IN_ANALISI, utente_id=None))
    registra(db, utente_id=None, azione="pratica.crea", oggetto_tipo="pratica", oggetto_id=pratica.id,
             pratica_id=pratica.id, dettagli={"canale": Canale.importazione_storica.value,
                                              "importazione_id": str(lotto.id)})
    doc_id = uuid.uuid4()
    with open(f, "rb") as contenuto:
        rif = archivio.salva(pratica.id, f.name, contenuto, id_documento=doc_id)
    if rif.sha256 != sha:   # il file è cambiato durante la lettura: non si importa
        archivio.elimina(rif.id_archivio)
        raise OSError("impronta cambiata durante la lettura")
    doc = Documento(id=doc_id, pratica_id=pratica.id, nome_file=f.name[:500], tipo_mime=FORMATI.get(ext)
                    or mimetypes.guess_type(f.name)[0], dimensione=rif.dimensione, sha256=rif.sha256,
                    archivio=TipoArchivio(rif.archivio), id_archivio=rif.id_archivio, caricato_da=None,
                    caricato_il=_ora(), importazione_id=lotto.id)
    db.add(doc)
    db.flush()
    pratica.documento_principale_id = doc.id
    registra(db, utente_id=None, azione="documento.carica", oggetto_tipo="documento", oggetto_id=doc.id,
             pratica_id=pratica.id, dettagli={"sha256": doc.sha256, "dimensione": doc.dimensione,
                                              "importazione_id": str(lotto.id)})
    accoda(db, doc, None)
    db.commit()


def concludi_lotti_analizzati(db: Session) -> int:
    """Lotti con tutte le analisi chiuse: ricalcolo dei collegamenti su tutto l'archivio, poi «concluso»."""
    fatti = 0
    for lotto in db.execute(select(Importazione).where(Importazione.stato == SI.in_analisi)
                            .order_by(Importazione.avviata_il)).scalars().all():
        analisi = analisi_del_lotto(db, lotto.id)
        if analisi["in_coda"] or analisi["in_corso"]:
            continue
        esito = ricalcola(db, motivo="lotto", importazione_id=lotto.id)
        lotto.conteggi = {**lotto.conteggi, "analisi": analisi, "collegamenti": esito.conteggi()}
        lotto.stato, lotto.conclusa_il, lotto.aggiornata_il, lotto.esito = SI.concluso, _ora(), _ora(), "ok"
        registra(db, utente_id=None, azione="importazione.conclusa", oggetto_tipo="importazione",
                 oggetto_id=lotto.id, dettagli={"analisi": analisi, "collegamenti": esito.conteggi()})
        db.commit()
        fatti += 1
    return fatti


def gestisci_importazioni(archivio: ArchivioDocumenti) -> None:
    """Chiamata dal worker tra un lavoro e l'altro: lotti da scorrere (anche interrotti) e lotti da chiudere."""
    with get_sessionmaker()() as db:
        attesa = db.execute(select(Importazione.id).where(Importazione.stato.in_([SI.in_corso, SI.in_coda]))
                            .order_by(Importazione.avviata_il, Importazione.id).limit(1)).scalar_one_or_none()
    if attesa is not None:
        try:
            esegui_lotto(attesa, archivio)
        except Exception:   # guasto imprevisto: il lotto va in errore e si riprende a mano (pagina o comando)
            log.exception("importazione interrotta (lotto %s)", attesa)
            with get_sessionmaker()() as db:
                lotto = db.get(Importazione, attesa)
                if lotto is not None and lotto.stato == SI.in_corso:
                    lotto.stato, lotto.esito, lotto.aggiornata_il = SI.errore, "errore_interno", _ora()
                    registra(db, utente_id=None, azione="importazione.errore", oggetto_tipo="importazione",
                             oggetto_id=lotto.id, dettagli={"codice": "errore_interno"})
                    db.commit()
    with get_sessionmaker()() as db:
        concludi_lotti_analizzati(db)
