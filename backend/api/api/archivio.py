from functools import lru_cache

<<<<<<< HEAD
from documenti import AREA_ARCHIVIO, AREA_LAVORO, ArchivioCartellaLocale, ArchivioDocumenti, ErroreArchivio

from .config import get_settings
from .enums import Stato
=======
from documenti import ArchivioCartellaLocale, ArchivioDocumenti

from .config import get_settings
>>>>>>> origin/Syed


@lru_cache
def get_archivio() -> ArchivioDocumenti:
<<<<<<< HEAD
    """L'archivio scelto da ESPOSTI_ARCHIVIO_TIPO: «locale», «cartella» (OneDrive sincronizzato) o «sharepoint» (Graph)."""
    cfg = get_settings()
    if cfg.archivio_tipo == "cartella":
        from documenti.cartella import ArchivioCartellaSincronizzata
        return ArchivioCartellaSincronizzata(cfg.cartella_radice)
    if cfg.archivio_tipo == "sharepoint":
        from documenti.sharepoint import ArchivioSharePoint, ConfigSharePoint   # httpx solo se serve
        return ArchivioSharePoint(ConfigSharePoint(
            tenant_id=cfg.sp_tenant_id, client_id=cfg.sp_client_id, client_secret=cfg.sp_client_secret,
            sito=cfg.sp_sito, libreria=cfg.sp_libreria, cartella_lavoro=cfg.sp_cartella_lavoro,
            cartella_archivio=cfg.sp_cartella_archivio, cartella_acquisire=cfg.sp_cartella_acquisire,
            dir_temporanea=cfg.dir_temporanea))
    if cfg.archivio_tipo != "locale":
        raise ErroreArchivio("ESPOSTI_ARCHIVIO_TIPO deve essere «locale», «cartella» o «sharepoint»")
    return ArchivioCartellaLocale(cfg.archivio_radice)


def area_della_pratica(stato: Stato) -> str:
    """Dove stanno i documenti di una pratica su SharePoint: le chiuse in «archivio», tutte le altre in «lavoro»."""
    return AREA_ARCHIVIO if stato == Stato.CHIUSA else AREA_LAVORO
=======
    # Quando ci sarà SharePoint, si cambia solo questa funzione.
    return ArchivioCartellaLocale(get_settings().archivio_radice)
>>>>>>> origin/Syed
