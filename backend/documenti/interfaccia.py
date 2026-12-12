import uuid
from dataclasses import dataclass
<<<<<<< HEAD
from typing import BinaryIO, Iterator, Protocol

# Le aree SharePoint: ingresso «da_acquisire», pratiche non chiuse «lavoro», pratiche chiuse «archivio».
# L'archivio locale non ha aree: le ignora.
AREA_LAVORO = "lavoro"
AREA_ARCHIVIO = "archivio"
AREA_ACQUISIRE = "da_acquisire"
AREE = (AREA_LAVORO, AREA_ARCHIVIO)
=======
from typing import BinaryIO, Protocol
>>>>>>> origin/Syed


class ErroreArchivio(Exception):
    pass


<<<<<<< HEAD
class ErroreNonTrovato(ErroreArchivio):
    """L'elemento non esiste (più) in archivio: ritentare non serve."""


=======
>>>>>>> origin/Syed
@dataclass(frozen=True)
class RiferimentoArchivio:
    archivio: str       # "locale" | "sharepoint"
    id_archivio: str    # identificativo SharePoint, o chiave relativa nell'archivio locale
    sha256: str         # impronta del contenuto
    dimensione: int
<<<<<<< HEAD
    area: str | None = None       # «da_acquisire» | «lavoro» | «archivio» (solo SharePoint)
    cartella: str | None = None   # cartella della pratica dentro l'area (solo SharePoint)


@dataclass(frozen=True)
class VoceArchivio:
    """Un file visto in archivio (solo SharePoint): serve a scoprire i documenti caricati direttamente lì."""
    id_archivio: str
    nome: str
    dimensione: int
    area: str            # «da_acquisire» | «lavoro» | «archivio»
    cartella: str        # percorso relativo dentro l'area, con «/» ("" = direttamente nell'area)
    etag: str            # cambia se il contenuto cambia
    modificato: str = ""   # ultima modifica (ISO 8601, UTC): un file appena scritto potrebbe non essere finito
=======
>>>>>>> origin/Syed


class ArchivioDocumenti(Protocol):
    """Il resto del backend usa solo questa interfaccia, mai l'implementazione."""

    def salva(self, pratica_id: uuid.UUID, nome_file: str, contenuto: BinaryIO,
<<<<<<< HEAD
              id_documento: uuid.UUID | None = None, *, area: str = AREA_LAVORO,
              cartella: str | None = None) -> RiferimentoArchivio:
        """`area` e `cartella` (numero della pratica) dicono a SharePoint dove mettere il file; l'archivio
        locale non li usa."""
        ...
=======
              id_documento: uuid.UUID | None = None) -> RiferimentoArchivio: ...
>>>>>>> origin/Syed

    def salva_accanto(self, rif: RiferimentoArchivio, suffisso: str, contenuto: bytes) -> RiferimentoArchivio: ...

    def apri(self, rif_id: str) -> BinaryIO: ...

    def impronta(self, rif_id: str) -> str: ...

    def elimina(self, rif_id: str) -> None: ...

    def verifica(self) -> None:
        """Controllo di salute: solleva ErroreArchivio se l'archivio non è raggiungibile o scrivibile."""
        ...
<<<<<<< HEAD


class ArchivioConCartelle(ArchivioDocumenti, Protocol):
    """Archivio che ha aree e cartelle (SharePoint): oltre a salvare e leggere, sposta i file quando la pratica
    cambia area e li elenca, per scoprire i documenti caricati direttamente nell'archivio."""

    supporta_cartelle: bool

    def sposta(self, rif_id: str, area: str, cartella: str) -> str | None:
        """Sposta il file (l'identificativo non cambia) in `area/cartella`; le cartelle mancanti si creano."""
        ...

    def elenca(self, area: str) -> Iterator[VoceArchivio]:
        """Tutti i file dell'area, anche nelle sottocartelle."""
        ...
=======
>>>>>>> origin/Syed
