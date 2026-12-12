# backend/documenti

Interfaccia unica per leggere e scrivere i documenti delle pratiche
(vedi [piano, sezione 4](../../docs/piano.md#4-documenti-e-archivio)).

- **SharePoint è l'archivio di riferimento**; la macchina elabora soltanto
  (scarico temporaneo, elaborazione, salvataggio, cancellazione).
- Ogni documento ha identificativo d'archivio (SharePoint) e impronta `sha256`.
- Il testo estratto si salva **accanto** al documento, non nel database.
<<<<<<< HEAD
- Implementazioni: **cartella locale** (`locale.py`: sviluppo e prima fase, percorso da
  configurazione fuori dal repository) e **SharePoint** (`sharepoint.py`: Microsoft Graph,
  cartelle `Lavoro/<numero pratica>` e `Archivio/<numero pratica>`; ingresso diretto da `Da acquisire`; vedi
  [docs/sharepoint.md](../../docs/sharepoint.md)).
- `ArchivioConCartelle` (solo SharePoint): `sposta` (da Lavoro ad Archivio quando la pratica si
  chiude) ed `elenca` (per scoprire i file messi direttamente su SharePoint).
- Migrazione locale → SharePoint con verifica delle impronte prima di ogni
  cancellazione.
- Il resto del backend usa solo l'interfaccia, mai l'implementazione concreta.
=======
- Implementazioni: **cartella locale** (sviluppo e prima fase, percorso da
  configurazione fuori dal repository) e **SharePoint** (struttura ancora da
  definire).
- Migrazione locale → SharePoint con verifica delle impronte prima di ogni
  cancellazione.
- Il resto del backend usa solo l'interfaccia, mai l'implementazione concreta.

Ancora nessun codice.
>>>>>>> origin/Syed
