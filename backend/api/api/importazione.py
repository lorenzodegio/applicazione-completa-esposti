"""Importazione in blocco di documenti storici da una cartella (piano 5.2).

- La **radice** è fissa, da configurazione (ESPOSTI_IMPORT_RADICE, montata in sola lettura). Dal browser e dal
  comando si indica solo una sua sottocartella relativa: niente percorsi assoluti, niente `..`, niente link
  simbolici (né nel percorso né tra i file).
- Un **lotto** (`importazione`) scorre i file uno alla volta: PDF, Word (.doc, .docx) e RTF diventano
  documenti di una nuova **pratica storica** (canale `importazione_storica`), in coda per il motore; gli altri
  formati si saltano e si contano per estensione. Un file con la stessa impronta di un documento già presente
  non crea nulla (né documento né analisi).
- **Ripresa**: ogni file si chiude con un commit che contiene documento e conteggi; un lotto interrotto
  riparte dal file successivo all'ultimo salvato (la deduplica per sha256 protegge comunque dai doppioni).
- Il worker scorre il lotto **a blocchi** (ESPOSTI_IMPORT_FILE_PER_GIRO file per giro), alternando con le
  analisi: la coda del motore non si ferma durante la scansione.
- File e cartelle nascosti si saltano; nei conteggi le estensioni sono solo tipi noti, mai frammenti di nomi.
- Quando le analisi del lotto sono concluse, il worker ricalcola i collegamenti su tutto l'archivio
  (`collegamenti_documenti.ricalcola`) e chiude il lotto.
- Nel lotto e nel registro **solo conteggi**: mai nomi di file, protocolli o contenuti.
"""
import datetime as dt
import hashlib
import json
import logging
import mimetypes
import os
import re
import uuid
from pathlib import Path, PurePosixPath

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

<<<<<<< HEAD
from documenti import AREA_ARCHIVIO, ArchivioDocumenti, ErroreArchivio
=======
from documenti import ArchivioDocumenti, ErroreArchivio
>>>>>>> origin/Syed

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
BLOCCO_IMPRONTA = 727_003                # pg_advisory_xact_lock(BLOCCO_IMPRONTA, hashtext(sha256)): doppioni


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


def _utf8(nome: str) -> bool:
    """Una cartella con un nome non UTF-8 non si offre (non si potrebbe nemmeno scegliere dal browser)."""
    try:
        nome.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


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
                                  if not _nascosta(d) and not (attuale / d).is_symlink() and _utf8(d))
        if livello >= PROFONDITA_CARTELLE:
            sottocartelle[:] = []
        if livello == 0:
            continue
        out.append({"cartella": attuale.relative_to(base).as_posix(), "file": sum(1 for _, nascosto in file_della_cartella(attuale) if not nascosto)})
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
    """Tutti i file regolari, in ordine, anche nelle sottocartelle, come (percorso, nascosto). Nascosto: il
    nome del file o di una cartella intermedia comincia con «.» (es. `._a.pdf` di macOS, `.cartella/b.pdf`):
    non si importa, si conta tra i saltati. I link simbolici si ignorano."""
    for dirpath, dirnames, filenames in os.walk(cartella, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not (Path(dirpath) / d).is_symlink())
        sotto_nascosta = any(_nascosta(x) for x in Path(dirpath).relative_to(cartella).parts)
        for nome in sorted(filenames):
            p = Path(dirpath) / nome
            if not p.is_symlink() and p.is_file():
                yield p, sotto_nascosta or _nascosta(nome)


# Estensioni che si possono riportare nei conteggi (sono tipi di file, non pezzi di nomi). Tutto il resto, anche
# se ha la forma di un'estensione («relazione.Bianchi», «Verbale 12.04.2025 Bianchi»), conta come «(altra)».
ESTENSIONI_NOTE = {
    ".pdf", ".doc", ".docx", ".rtf", ".odt", ".ott", ".txt", ".csv", ".tsv", ".xls", ".xlsx", ".ods", ".ppt",
    ".pptx", ".odp", ".eml", ".msg", ".p7m", ".xml", ".html", ".htm", ".json", ".jpg", ".jpeg", ".png", ".gif",
    ".bmp", ".tif", ".tiff", ".heic", ".webp", ".svg", ".zip", ".7z", ".rar", ".gz", ".tar", ".pages", ".numbers",
    ".key", ".mp3", ".mp4", ".m4a", ".wav", ".avi", ".mov", ".db", ".ini", ".lnk", ".tmp", ".bak", ".log",
}
SENZA_ESTENSIONE = "(senza estensione)"
ALTRA_ESTENSIONE = "(altra)"
NASCOSTO = "(nascosto)"
_FORMA_ESTENSIONE = re.compile(r"^\.[a-z0-9]{1,8}$")


def estensione(p: Path) -> str:
    """Chiave per i conteggi: mai un frammento del nome del file."""
    ext = p.suffix.lower()
    if not ext:
        return SENZA_ESTENSIONE
    return ext if _FORMA_ESTENSIONE.match(ext) and ext in ESTENSIONI_NOTE else ALTRA_ESTENSIONE


def nome_sicuro(p: Path) -> str:
    """Nome del file in UTF-8 valido anche se sul disco non lo è (byte non UTF-8 → «�»)."""
    return os.fsencode(p.name).decode("utf-8", errors="replace")


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while blocco := f.read(1024 * 1024):
            h.update(blocco)
    return h.hexdigest()


def blocca_impronta(db: Session, sha: str) -> None:
    """Lock di transazione sull'impronta: controllo del doppione e inserimento del documento non si
    sovrappongono (due caricamenti dello stesso file, o un caricamento durante una scansione)."""
    db.execute(text("SELECT pg_advisory_xact_lock(:k, hashtext(:s))"), {"k": BLOCCO_IMPRONTA, "s": sha})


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
    """Un lotto in errore torna in coda (riparte dal file dov'era); uno in corso lo riprende comunque il worker."""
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


def esegui_lotto(lotto_id: uuid.UUID, archivio: ArchivioDocumenti, *, max_file: int | None = None) -> bool | None:
    """Scorre la cartella del lotto: tutta (max_file=None, il comando) o un blocco di file (il worker, che così
    alterna la scansione con le analisi). True = restano file da scorrere; False = scansione finita (o lotto
    non più da scorrere); None = un altro processo sta già scorrendo un lotto."""
    blocco = _Blocco()
    if not blocco.preso:
        blocco.rilascia()
        return None
    try:
        while True:
            altro = _scorri(lotto_id, archivio, max_file or 10**9)
            if not altro or max_file is not None:
                return altro
    finally:
        blocco.rilascia()


CHIAVE_ELENCO = "_impronta_elenco"      # sha256 dell'elenco ordinato dei percorsi relativi (non i nomi)
CHIAVE_PASSAGGIO = "_inizio_passaggio"   # quando è partito il passaggio corrente sulla cartella
CHIAVE_VISTE = "_impronte_viste"         # solo per la prova: impronte dei file da importare già incontrati


def conteggi_pubblici(conteggi: dict | None) -> dict:
    """I conteggi da mostrare e da scrivere nel registro: senza le chiavi interne della ripresa."""
    return {k: v for k, v in (conteggi or {}).items() if not k.startswith("_")}


def impronta_elenco(base: Path, elenco) -> str:
    """Impronta dell'elenco ordinato dei percorsi relativi: se alla ripresa cambia, la posizione non vale più."""
    h = hashlib.sha256()
    for f, _ in elenco:
        h.update(os.fsencode(f.relative_to(base).as_posix()) + b"\0")
    return h.hexdigest()


def _copia(conteggi: dict) -> dict:
    return json.loads(json.dumps(conteggi))   # un oggetto nuovo: il jsonb si riscrive


def _scorri(lotto_id: uuid.UUID, archivio: ArchivioDocumenti, max_file: int) -> bool:
    """Un blocco di file, a partire da `file_esaminati`. Ogni file si conclude con un commit che contiene
    insieme il documento importato e i conteggi aggiornati: dopo un'interruzione si riparte esattamente
    dal file successivo all'ultimo salvato."""
    cfg = get_settings()
    with get_sessionmaker()() as db:
        lotto = db.get(Importazione, lotto_id)
        if lotto is None or lotto.stato not in (SI.in_coda, SI.in_corso):
            return False
        if lotto.stato == SI.in_coda:
            ripresa = "file_esaminati" in (lotto.conteggi or {})
            lotto.stato, lotto.iniziata_il, lotto.aggiornata_il = SI.in_corso, lotto.iniziata_il or _ora(), _ora()
            registra(db, utente_id=None, azione="importazione.inizia", oggetto_tipo="importazione",
                     oggetto_id=lotto.id, dettagli={"ripresa": ripresa, "prova": lotto.prova})
            db.commit()
        try:
            base = risolvi(lotto.cartella or "")
            elenco = list(file_della_cartella(base))
        except ErroreCartella as e:
            lotto.stato, lotto.esito, lotto.aggiornata_il = SI.errore, e.codice, _ora()
            registra(db, utente_id=None, azione="importazione.errore", oggetto_tipo="importazione",
                     oggetto_id=lotto.id, dettagli={"codice": e.codice})
            db.commit()
            return False
        chiave = "da_importare" if lotto.prova else "importati"
        impronta = impronta_elenco(base, elenco)
        precedenti = lotto.conteggi or {}
        if "file_esaminati" in precedenti and precedenti.get(CHIAVE_ELENCO) == impronta:
            conteggi: dict = _copia(precedenti)
        else:
            # primo giro, oppure la cartella è cambiata dopo un'interruzione (file aggiunti, tolti, rinominati):
            # la posizione non vale più, si riparte da 0 (la deduplica per impronta evita i doppioni)
            if "file_esaminati" in precedenti:
                registra(db, utente_id=None, azione="importazione.cartella_cambiata", oggetto_tipo="importazione",
                         oggetto_id=lotto.id, dettagli={"file_esaminati_prima": precedenti.get("file_esaminati")})
            conteggi = {"file_totali": len(elenco), "file_esaminati": 0, chiave: 0, "gia_presenti": 0,
                        "doppioni_nel_lotto": 0, "saltati_per_formato": {}, "errori": {},
                        "ripartenze": precedenti.get("ripartenze", 0) + 1 if "file_esaminati" in precedenti else 0,
                        CHIAVE_ELENCO: impronta, CHIAVE_PASSAGGIO: _ora().isoformat()}
            if lotto.prova:
                conteggi[CHIAVE_VISTE] = []
        conteggi["file_totali"] = len(elenco)
        inizio_passaggio = dt.datetime.fromisoformat(conteggi[CHIAVE_PASSAGGIO])
        da = conteggi["file_esaminati"]
        a = min(len(elenco), da + max_file)

        def conta(gruppo: str, voce: str) -> None:
            conteggi[gruppo][voce] = conteggi[gruppo].get(voce, 0) + 1

        for i in range(da, a):
            f, nascosto = elenco[i]
            ext = estensione(f)
            salvato: str | None = None
            try:
                if nascosto:
                    conta("saltati_per_formato", NASCOSTO)
                elif ext not in FORMATI:
                    conta("saltati_per_formato", ext)
                else:
                    dimensione = f.stat().st_size
                    if dimensione == 0:
                        conta("errori", "file_vuoto")
                    elif dimensione > cfg.max_mb_per_file * 1024 * 1024:
                        conta("errori", "file_troppo_grande")
                    else:
                        sha = _sha256(f)
                        blocca_impronta(db, sha)
                        esistente = db.execute(select(Documento.importazione_id, Documento.caricato_il)
                                               .where(Documento.sha256 == sha)
                                               .order_by(Documento.caricato_il).limit(1)).first()
                        if lotto.prova:   # niente si scrive: le impronte viste restano nel lotto, tra un giro e l'altro
                            if esistente is not None:
                                conteggi["gia_presenti"] += 1
                            elif sha in conteggi[CHIAVE_VISTE]:
                                conteggi["doppioni_nel_lotto"] += 1
                            else:
                                conteggi[CHIAVE_VISTE].append(sha)
                                conteggi[chiave] += 1
                        elif esistente is not None and esistente[0] == lotto.id:
                            # di questo lotto: in questo passaggio è una copia nella cartella; in un passaggio
                            # precedente (cartella cambiata, si è ripartiti da 0) era già stato importato
                            conteggi["doppioni_nel_lotto" if esistente[1] >= inizio_passaggio else chiave] += 1
                        elif esistente is not None:
                            conteggi["gia_presenti"] += 1
                        else:
                            salvato = _importa_file(db, lotto, f, ext, sha, archivio)
                            conteggi[chiave] += 1
            except OSError:
                db.rollback()
                conta("errori", "lettura")
            except ErroreArchivio:
                db.rollback()
                conta("errori", "archivio")
            except UnicodeError:
                db.rollback()
                conta("errori", "nome_non_valido")
            except Exception as e:   # un file non ferma il lotto; nel log solo il tipo dell'errore
                db.rollback()
                log.error("file non importato (lotto %s, posizione %d): %s", lotto_id, i + 1, type(e).__name__)
                conta("errori", "errore_file")
            conteggi["file_esaminati"] = i + 1
            lotto.conteggi, lotto.aggiornata_il = _copia(conteggi), _ora()
            try:
                db.commit()   # documento e conteggi insieme
            except Exception as e:
                # il database ha rifiutato: niente file orfano in archivio, il file si conta tra gli errori
                db.rollback()
                if salvato:
                    archivio.elimina(salvato)
                    conteggi[chiave] -= 1
                log.error("file non importato (lotto %s, posizione %d): %s", lotto_id, i + 1, type(e).__name__)
                conta("errori", "errore_file")
                lotto.conteggi, lotto.aggiornata_il = _copia(conteggi), _ora()
                db.commit()

        if a < len(elenco):
            return True
        conteggi.pop(CHIAVE_VISTE, None)     # le impronte servivano solo durante la prova
        lotto.conteggi, lotto.aggiornata_il = _copia(conteggi), _ora()
        lotto.stato = SI.concluso if lotto.prova else SI.in_analisi
        if lotto.prova:
            lotto.conclusa_il, lotto.esito = _ora(), "prova"
        registra(db, utente_id=None, azione="importazione.scansione_conclusa", oggetto_tipo="importazione",
                 oggetto_id=lotto.id, dettagli={"prova": lotto.prova, **conteggi_pubblici(conteggi)})
        db.commit()
        return False


def _importa_file(db: Session, lotto: Importazione, f: Path, ext: str, sha: str, archivio: ArchivioDocumenti) -> str:
    """Un file = una pratica storica con un documento, in coda per il motore. Il commit lo fa chi chiama;
    restituisce la chiave d'archivio, da togliere se il commit fallisce."""
    nome = nome_sicuro(f)
    titolo = os.fsencode(f.stem).decode("utf-8", errors="replace")
    pratica = Pratica(numero=prossimo_numero(db), protocollo=None, tipo="esposto", titolo=titolo[:300] or "documento",
                      comune=None, canale=Canale.importazione_storica, stato=Stato.IN_ANALISI)
    db.add(pratica)
    db.flush()
    db.add(CambioStato(pratica_id=pratica.id, da_stato=None, a_stato=Stato.IN_ANALISI, utente_id=None))
    registra(db, utente_id=None, azione="pratica.crea", oggetto_tipo="pratica", oggetto_id=pratica.id,
             pratica_id=pratica.id, dettagli={"canale": Canale.importazione_storica.value,
                                              "importazione_id": str(lotto.id)})
    doc_id = uuid.uuid4()
    with open(f, "rb") as contenuto:
<<<<<<< HEAD
        rif = archivio.salva(pratica.id, nome, contenuto, id_documento=doc_id, area=AREA_ARCHIVIO,
                             cartella=pratica.numero)   # pratica storica: su SharePoint va in «Archivio»
=======
        rif = archivio.salva(pratica.id, nome, contenuto, id_documento=doc_id)
>>>>>>> origin/Syed
    if rif.sha256 != sha:   # il file è cambiato durante la lettura: non si importa
        archivio.elimina(rif.id_archivio)
        raise OSError("impronta cambiata durante la lettura")
    try:
        doc = Documento(id=doc_id, pratica_id=pratica.id, nome_file=nome[:500], tipo_mime=FORMATI.get(ext)
                        or mimetypes.guess_type(nome)[0], dimensione=rif.dimensione, sha256=rif.sha256,
                        archivio=TipoArchivio(rif.archivio), id_archivio=rif.id_archivio, caricato_da=None,
<<<<<<< HEAD
                        area_archivio=rif.area, cartella_archivio=rif.cartella,
=======
>>>>>>> origin/Syed
                        caricato_il=_ora(), importazione_id=lotto.id)
        db.add(doc)
        db.flush()
        pratica.documento_principale_id = doc.id
        registra(db, utente_id=None, azione="documento.carica", oggetto_tipo="documento", oggetto_id=doc.id,
                 pratica_id=pratica.id, dettagli={"sha256": doc.sha256, "dimensione": doc.dimensione,
                                                  "importazione_id": str(lotto.id)})
        accoda(db, doc, None)
        db.flush()
    except Exception:
        archivio.elimina(rif.id_archivio)   # niente avanzi in archivio se il database rifiuta
        raise
    return rif.id_archivio


def concludi_lotti_analizzati(db: Session) -> int:
    """Lotti con tutte le analisi chiuse: ricalcolo dei collegamenti su tutto l'archivio, poi «concluso».
    Un errore su un lotto non ferma il worker: si annulla e si riprova al giro successivo."""
    fatti = 0
    for lotto_id in db.execute(select(Importazione.id).where(Importazione.stato == SI.in_analisi)
                               .order_by(Importazione.avviata_il)).scalars().all():
        try:
            lotto = db.get(Importazione, lotto_id)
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
        except Exception as e:
            db.rollback()
            log.error("chiusura del lotto %s non riuscita: %s", lotto_id, type(e).__name__)
    return fatti


def gestisci_importazioni(archivio: ArchivioDocumenti) -> bool:
    """Chiamata dal worker tra un lavoro e l'altro: un blocco di file del lotto in attesa (anche interrotto),
    poi i lotti da chiudere. True = c'è ancora un lotto da scorrere (il worker non deve fermarsi)."""
    altro = False
    with get_sessionmaker()() as db:
        attesa = db.execute(select(Importazione.id).where(Importazione.stato.in_([SI.in_corso, SI.in_coda]))
                            .order_by(Importazione.avviata_il, Importazione.id).limit(1)).scalar_one_or_none()
    if attesa is not None:
        try:
            altro = bool(esegui_lotto(attesa, archivio, max_file=get_settings().import_file_per_giro))
        except Exception as e:   # guasto imprevisto: il lotto va in errore e si riprende a mano (pagina o comando)
            log.error("importazione interrotta (lotto %s): %s", attesa, type(e).__name__)
            with get_sessionmaker()() as db:
                lotto = db.get(Importazione, attesa)
                if lotto is not None and lotto.stato == SI.in_corso:
                    lotto.stato, lotto.esito, lotto.aggiornata_il = SI.errore, "errore_interno", _ora()
                    registra(db, utente_id=None, azione="importazione.errore", oggetto_tipo="importazione",
                             oggetto_id=lotto.id, dettagli={"codice": "errore_interno"})
                    db.commit()
    with get_sessionmaker()() as db:
        concludi_lotti_analizzati(db)
    return altro
