"""Archivio su cartella Windows sincronizzata da OneDrive/SharePoint, montata in Docker."""
import hashlib
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import BinaryIO, Iterator

from .interfaccia import (AREA_ACQUISIRE, AREA_ARCHIVIO, AREA_LAVORO, ErroreArchivio, ErroreNonTrovato,
                          RiferimentoArchivio, VoceArchivio)

_SUFFISSO = re.compile(r"^[a-z0-9]+(\.[a-z0-9]+)*$")
_AREE = {AREA_LAVORO: "Lavoro", AREA_ARCHIVIO: "Archivio"}
_NON_AMMESSI = re.compile(r'[<>:"/\\|?*\x00-\x1f]')   # caratteri vietati da Windows/OneDrive nei nomi di file
_RISERVATI = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


class ArchivioCartellaSincronizzata:
    """Usa una radice montata da Windows (OneDrive sincronizza SharePoint sul computer ATS).

    La radice contiene esclusivamente le due aree gestite dall'app: Lavoro e Archivio.
    I file temporanei di scrittura sono creati nella stessa cartella del file e rinominati
    atomicamente, così la scansione non li considera documenti completi.
    """
    supporta_cartelle = True

    def __init__(self, radice: str | Path):
        self.radice = Path(radice).expanduser().resolve()

    def _area(self, area: str) -> Path:
        if area not in _AREE:
            raise ErroreArchivio("Area archivio non valida")
        return self.radice / _AREE[area]

    def _percorso(self, rif_id: str) -> Path:
        p = (self.radice / rif_id).resolve()
        if self.radice != p and self.radice not in p.parents:
            raise ErroreArchivio("Percorso fuori dall'archivio")
        return p

    @staticmethod
    def _estensione(nome: str) -> str:
        ext = Path(os.path.basename(nome.replace("\\", "/"))).suffix.lower()
        return ext if re.fullmatch(r"\.[a-z0-9]{1,8}", ext) else ""

    @staticmethod
    def _stem_leggibile(nome: str) -> str:
        """Nome del file senza estensione, ripulito per Windows/OneDrive. Vuoto se non utilizzabile."""
        base = os.path.basename(nome.replace("\\", "/"))
        stem = _NON_AMMESSI.sub("_", Path(base).stem).strip(" .")[:120].rstrip(" .")
        return "" if stem.lower() in _RISERVATI else stem

    @staticmethod
    def _stem_libero(cartella: Path, stem: str) -> str:
        """Aggiunge « (2)», « (3)»… finché nessun file della cartella (documento o file accanto, es. .testo.json)
        usa già quel nome: documenti con lo stesso nome ma estensione diversa non devono condividere il testo."""
        presenti = [f.name.lower() for f in cartella.iterdir()] if cartella.is_dir() else []
        candidato, n = stem, 1
        while any(nome.startswith(candidato.lower() + ".") for nome in presenti):
            n += 1
            candidato = f"{stem} ({n})"
        return candidato

    def salva(self, pratica_id: uuid.UUID, nome_file: str, contenuto: BinaryIO,
              id_documento: uuid.UUID | None = None, *, area: str = AREA_LAVORO,
              cartella: str | None = None) -> RiferimentoArchivio:
        base = self._area(area)
        parti = [p for p in (cartella or str(pratica_id),) if p]
        if any(p in (".", "..") or "/" in p or "\\" in p for p in parti):
            raise ErroreArchivio("Nome cartella non valido")
        # Nome leggibile (quello originale del file) invece del codice interno: chi apre la cartella su
        # SharePoint deve riconoscere i documenti. Il collegamento con il database resta il percorso, non il nome.
        stem = self._stem_leggibile(nome_file) or str(id_documento or uuid.uuid4())
        stem = self._stem_libero(base.joinpath(*parti), stem)
        dest = base.joinpath(*parti, f"{stem}{self._estensione(nome_file)}")
        return self._scrivi(dest, contenuto, area, "/".join(parti))

    def _scrivi(self, dest: Path, contenuto: BinaryIO | bytes, area: str | None = None,
                cartella: str | None = None) -> RiferimentoArchivio:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".parziale")
        h, n = hashlib.sha256(), 0
        try:
            with open(tmp, "xb") as f:
                stream = _Bytes(contenuto) if isinstance(contenuto, bytes) else contenuto
                while blocco := stream.read(1024 * 1024):
                    h.update(blocco); n += len(blocco); f.write(blocco)
                f.flush(); os.fsync(f.fileno())
            os.replace(tmp, dest)
        except OSError as e:
            raise ErroreArchivio("cartella sincronizzata non disponibile o non scrivibile") from e
        finally:
            tmp.unlink(missing_ok=True)
        return RiferimentoArchivio("locale", dest.relative_to(self.radice).as_posix(), h.hexdigest(), n, area, cartella)

    def salva_accanto(self, rif: RiferimentoArchivio, suffisso: str, contenuto: bytes) -> RiferimentoArchivio:
        if not _SUFFISSO.fullmatch(suffisso):
            raise ErroreArchivio("Suffisso non valido")
        p = self._percorso(rif.id_archivio)
        return self._scrivi(p.with_name(p.stem + "." + suffisso), contenuto,
                            rif.area, rif.cartella)

    def apri(self, rif_id: str) -> BinaryIO:
        p = self._percorso(rif_id)
        try:
            return open(p, "rb")
        except FileNotFoundError as e:
            raise ErroreNonTrovato("Documento non trovato nella cartella sincronizzata") from e
        except OSError as e:
            raise ErroreArchivio("Documento non leggibile nella cartella sincronizzata") from e

    def impronta(self, rif_id: str) -> str:
        h = hashlib.sha256()
        with self.apri(rif_id) as f:
            while blocco := f.read(1024 * 1024): h.update(blocco)
        return h.hexdigest()

    def elimina(self, rif_id: str) -> None:
        try: self._percorso(rif_id).unlink(missing_ok=True)
        except OSError as e: raise ErroreArchivio("Impossibile eliminare il file") from e

    def sposta(self, rif_id: str, area: str, cartella: str) -> str:
        src = self._percorso(rif_id)
        if not src.is_file(): raise ErroreNonTrovato("Documento non trovato")
        if not cartella or any(p in (".", "..") or "/" in p or "\\" in p for p in [cartella]):
            raise ErroreArchivio("Cartella pratica non valida")
        dest = self._area(area) / cartella / src.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            if src.resolve() == dest.resolve(): return rif_id
            if dest.exists():
                # Identico documento già presente: non sovrascrivere.
                if self.impronta(rif_id) == self.impronta(dest.relative_to(self.radice).as_posix()):
                    src.unlink(); return dest.relative_to(self.radice).as_posix()
                raise ErroreArchivio("Esiste già un file diverso con lo stesso nome")
            shutil.move(str(src), str(dest))
            nuovo_id = dest.relative_to(self.radice).as_posix()
            parent = src.parent
            while parent != self._area(AREA_LAVORO) and parent != self._area(AREA_ARCHIVIO) and parent != self.radice:
                if any(parent.iterdir()): break
                parent.rmdir()
                parent = parent.parent
            return nuovo_id
        except ErroreArchivio: raise
        except OSError as e: raise ErroreArchivio("Spostamento nella cartella sincronizzata non riuscito") from e

    def elenca_ingressi(self) -> Iterator[VoceArchivio]:
        """Elenca i PDF depositati direttamente in Esposti/Documenti (sorgente immutata)."""
        root = self.radice / "Esposti" / "Documenti"
        if not root.exists():
            return
        try:
            for p in root.iterdir():
                if not p.is_file() or p.suffix.lower() != ".pdf" or p.name.startswith((".", "~$")):
                    continue
                st = p.stat()
                rel = p.relative_to(self.radice).as_posix()
                yield VoceArchivio(rel, p.name, st.st_size, AREA_ACQUISIRE, "",
                                   f"{st.st_size}:{st.st_mtime_ns}",
                                   __import__("datetime").datetime.fromtimestamp(
                                       st.st_mtime, __import__("datetime").timezone.utc).isoformat())
        except OSError as e:
            raise ErroreArchivio("Cartella di ingresso non leggibile") from e

    def elenca(self, area: str) -> Iterator[VoceArchivio]:
        root = self._area(area)
        if not root.exists(): return
        try:
            for p in root.rglob("*"):
                if not p.is_file() or p.name.endswith(".parziale") or p.name.startswith((".", "~$")):
                    continue
                st = p.stat()
                rel = p.relative_to(self.radice).as_posix()
                cartella = p.parent.relative_to(root).as_posix()
                if cartella == ".": cartella = ""
                yield VoceArchivio(rel, p.name, st.st_size, area, cartella,
                                   f"{st.st_size}:{st.st_mtime_ns}",
                                   __import__("datetime").datetime.fromtimestamp(st.st_mtime, __import__("datetime").timezone.utc).isoformat())
        except OSError as e:
            raise ErroreArchivio("Cartella sincronizzata non leggibile") from e

    def verifica(self) -> None:
        try:
            for area in _AREE.values():
                p = self.radice / area
                p.mkdir(parents=True, exist_ok=True)
                prova = p / f".salute-{uuid.uuid4().hex}"
                prova.write_bytes(b"ok"); prova.unlink()
        except OSError as e:
            raise ErroreArchivio("Cartelle OneDrive non disponibili o non scrivibili") from e


class _Bytes:
    def __init__(self, dati: bytes): self.dati, self.pos = dati, 0
    def read(self, n: int) -> bytes:
        blocco = self.dati[self.pos:self.pos+n]; self.pos += len(blocco); return blocco
