from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ESPOSTI_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://esposti:esposti@localhost:5432/esposti"
    ambiente: str = "sviluppo"  # il seed sintetico gira solo in "sviluppo"
    sessione_durata_ore: int = 8
    cookie_secure: bool = True
    login_max_tentativi: int = 5
    login_finestra_minuti: int = 15
<<<<<<< HEAD
    # archivio documenti: «locale» (cartella fuori dal repository) o «sharepoint» (Microsoft Graph, docs/sharepoint.md)
    archivio_tipo: str = "locale"  # locale | cartella (OneDrive sincronizzato) | sharepoint (Graph)
    archivio_radice: str = "~/.esposti/archivio"
    cartella_radice: str = "/sharepoint"  # radice montata da Windows: contiene Lavoro/ e Archivio/
=======
    # archivio documenti (cartella locale, fuori dal repository) e file temporanei del worker
    archivio_radice: str = "~/.esposti/archivio"
>>>>>>> origin/Syed
    dir_temporanea: str | None = None
    max_mb_per_file: int = 50
    max_file_per_richiesta: int = 20
    # motore: vuoto = finto motore nello stesso processo; altrimenti URL (es. http://motore:8080)
    motore_url: str = ""
    motore_max_tentativi: int = 3
    # sopra il tempo massimo del motore vero (tempo_max_s = 1800): è il motore a dichiarare tempo_scaduto
    motore_timeout_secondi: float = 2100.0
    motore_intervallo_secondi: float = 2.0
    # importazione in blocco: radice fissa (montata in sola lettura); dal browser si sceglie solo una sua
    # sottocartella, mai un percorso libero. Vuota = importazione non configurata.
    import_radice: str = ""
    import_file_per_giro: int = 20   # il worker scorre un lotto a blocchi, alternando con le analisi
<<<<<<< HEAD
    # SharePoint (solo con archivio_tipo = sharepoint). Accesso applicativo: il segreto sta solo nell'ambiente.
    sp_tenant_id: str = ""
    sp_client_id: str = ""
    sp_client_secret: str = ""
    sp_sito: str = ""                    # «contoso.sharepoint.com:/sites/ats»
    sp_libreria: str = "Documenti"
    sp_cartella_lavoro: str = "Lavoro"
    sp_cartella_archivio: str = "Archivio"
    sp_cartella_acquisire: str = "Da acquisire"
    sp_intervallo_scansione_s: int = 60  # ogni quanto il worker cerca i file messi direttamente su SharePoint
    sp_eta_minima_s: int = 120           # un file modificato da meno di così non si importa ancora (potrebbe essere in corso)
=======
>>>>>>> origin/Syed


@lru_cache
def get_settings() -> Settings:
    return Settings()
