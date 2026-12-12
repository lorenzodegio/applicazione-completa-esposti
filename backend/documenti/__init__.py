"""Interfaccia unica per l'archivio dei documenti (piano, sezione 4)."""
from .interfaccia import (
    AREA_ACQUISIRE, AREA_ARCHIVIO, AREA_LAVORO, AREE, ArchivioConCartelle, ArchivioDocumenti, ErroreArchivio, ErroreNonTrovato,
    RiferimentoArchivio, VoceArchivio,
)
from .locale import ArchivioCartellaLocale

__all__ = ["AREA_ACQUISIRE", "AREA_ARCHIVIO", "AREA_LAVORO", "AREE", "ArchivioCartellaLocale", "ArchivioConCartelle", "ArchivioDocumenti",
           "ErroreArchivio", "ErroreNonTrovato", "RiferimentoArchivio", "VoceArchivio"]
