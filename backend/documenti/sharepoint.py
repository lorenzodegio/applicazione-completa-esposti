"""Archivio dei documenti su SharePoint (Microsoft Graph), piano sezione 4.

Struttura nella libreria di documenti del sito:

    <Da acquisire>/<cartella o file>      ingresso manuale (cartella pronta con _PRONTA.txt)
    <Lavoro>/<numero pratica>/<file>       pratiche non chiuse
    <Archivio>/<numero pratica>/<file>     pratiche chiuse

- Accesso **applicativo** (client credentials): l'applicazione, non la singola persona, scrive e legge. Con il
  permesso `Sites.Selected` limitato al solo sito (vedi docs/sharepoint.md).
- Nulla passa dal disco della macchina: un file piccolo si carica in un'unica richiesta, uno grande con una
  sessione di caricamento a blocchi; la lettura è un flusso (`apri`) che il chiamante consuma e chiude.
  L'impronta sha256 si calcola mentre il file passa.
- L'identificativo d'archivio è l'`id` dell'elemento di SharePoint: **non cambia** se il file viene spostato
  (da «Lavoro» ad «Archivio») o rinominato.
- Il testo estratto si salva accanto al documento (`<nome>.testo.json`).
- Mai nomi di file, percorsi o contenuti nei messaggi d'errore e nei log.
"""
import hashlib
import io
import re
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import BinaryIO, Callable, Iterator
from urllib.parse import quote

import httpx

from .interfaccia import (
    AREA_ACQUISIRE, AREA_ARCHIVIO, AREA_LAVORO, AREE, ErroreArchivio, ErroreNonTrovato, RiferimentoArchivio, VoceArchivio,
)

GRAPH = "https://graph.microsoft.com/v1.0"
LOGIN = "https://login.microsoftonline.com"

LIMITE_RICHIESTA_SEMPLICE = 4 * 1024 * 1024   # oltre: sessione di caricamento (limite di Graph)
BLOCCO_SESSIONE = 10 * 320 * 1024             # i blocchi devono essere multipli di 320 KiB
MAX_TENTATIVI = 5
_NON_AMMESSI = re.compile(r'[\\/:*?"<>|#%\x00-\x1f]')   # caratteri che SharePoint non accetta nei nomi (e # %)


@dataclass(frozen=True)
class ConfigSharePoint:
    tenant_id: str
    client_id: str
    client_secret: str = field(repr=False)   # mai in un repr, in un log o in un messaggio d'errore
    sito: str                          # «contoso.sharepoint.com:/sites/ats»
    libreria: str = "Documenti"        # nome della libreria di documenti del sito
    cartella_lavoro: str = "Lavoro"
    cartella_archivio: str = "Archivio"
    cartella_acquisire: str = "Da acquisire"
    dir_temporanea: str | None = None  # solo per un file non «riavvolgibile» (di norma mai usata)
    timeout_secondi: float = 60.0


def nome_sicuro(nome: str, *, di_riserva: str = "documento") -> str:
    """Nome valido per SharePoint: senza separatori né caratteri vietati, senza punti o spazi ai bordi."""
    nome = nome.replace("\\", "/").split("/")[-1]
    nome = _NON_AMMESSI.sub("_", nome).strip(" .")
    if nome.startswith("~$"):
        nome = "_" + nome[2:]
    return nome[:200] or di_riserva


def _percorso(*parti: str) -> str:
    """Percorso per gli indirizzi di Graph: ogni parte codificata, separate da «/»."""
    return "/".join(quote(p, safe="") for p in parti if p)


class _Flusso(io.RawIOBase):
    """Lettura in streaming di una risposta HTTP: si legge a blocchi e si chiude; niente su disco."""

    def __init__(self, risposta: "httpx.Response"):
        self._risposta = risposta
        self._it = risposta.iter_bytes(64 * 1024)
        self._resto = b""

    def readable(self) -> bool:
        return True

    def readinto(self, buf) -> int:
        while not self._resto:
            try:
                self._resto = next(self._it)
            except StopIteration:
                return 0
            except httpx.HTTPError as e:
                raise ErroreArchivio("lettura da SharePoint interrotta") from e
        n = min(len(buf), len(self._resto))
        buf[:n] = self._resto[:n]
        self._resto = self._resto[n:]
        return n

    def close(self) -> None:
        try:
            self._risposta.close()
        finally:
            super().close()


class ArchivioSharePoint:
    """Implementa `ArchivioDocumenti` e `ArchivioConCartelle` su Microsoft Graph."""

    supporta_cartelle = True

    def __init__(self, config: ConfigSharePoint, *, client: "httpx.Client | None" = None,
                 dormi: Callable[[float], None] = time.sleep, ora: Callable[[], float] = time.monotonic):
        mancanti = [n for n in ("tenant_id", "client_id", "client_secret", "sito") if not getattr(config, n)]
        if mancanti:
            raise ErroreArchivio("configurazione SharePoint incompleta: " + ", ".join(mancanti))
        self.cfg = config
        self._http = client or httpx.Client(timeout=config.timeout_secondi)
        self._dormi, self._ora = dormi, ora
        self._blocco = threading.Lock()
        self._token: str | None = None
        self._token_scade = 0.0
        self._drive_id: str | None = None
        self._cartelle: dict[str, str] = {}      # percorso → id (cache: gli id delle cartelle non cambiano)
        self._ultima_verifica = 0.0

    # --- accesso ---------------------------------------------------------------------------------

    def _ottieni_token(self, *, forza: bool = False) -> str:
        with self._blocco:
            if self._token and not forza and self._ora() < self._token_scade - 60:
                return self._token
            try:
                r = self._http.request(
                    "POST", f"{LOGIN}/{self.cfg.tenant_id}/oauth2/v2.0/token",
                    data={"client_id": self.cfg.client_id, "client_secret": self.cfg.client_secret,
                          "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"})
            except httpx.HTTPError as e:
                raise ErroreArchivio("SharePoint non raggiungibile (accesso)") from e
            if r.status_code != 200:
                raise ErroreArchivio(f"accesso a SharePoint rifiutato (HTTP {r.status_code})")
            dati = r.json()
            self._token = dati["access_token"]
            self._token_scade = self._ora() + float(dati.get("expires_in", 3600))
            return self._token

    def _richiesta(self, metodo: str, url: str, *, ok: tuple[int, ...] = (200, 201, 202, 204),
                   flusso: bool = False, **kw) -> "httpx.Response":
        """Una richiesta a Graph con nuovo tentativo su 429/5xx (rispettando Retry-After) e rinnovo del token su 401.
        Restituisce la risposta se lo stato è in `ok`; altrimenti solleva ErroreArchivio (404 compreso: lo gestisce
        chi chiama passando `ok=(200, 404)`)."""
        if not url.startswith("http"):
            url = GRAPH + url
        rinnovato = False
        extra = kw.pop("headers", {})
        for tentativo in range(1, MAX_TENTATIVI + 1):
            intestazioni = {**extra, "Authorization": f"Bearer {self._ottieni_token()}"}
            try:
                if flusso:
                    req = self._http.build_request(metodo, url, headers=intestazioni, **kw)
                    r = self._http.send(req, stream=True, follow_redirects=True)
                else:
                    r = self._http.request(metodo, url, headers=intestazioni, **kw)
            except httpx.HTTPError as e:
                if tentativo == MAX_TENTATIVI:
                    raise ErroreArchivio("SharePoint non raggiungibile") from e
                self._dormi(min(2 ** tentativo, 30))
                continue
            if r.status_code in ok:
                return r
            if flusso:
                r.close()
            if r.status_code == 401 and not rinnovato:
                rinnovato = True
                self._ottieni_token(forza=True)
                continue
            if r.status_code in (429, 500, 502, 503, 504) and tentativo < MAX_TENTATIVI:
                try:
                    attesa = float(r.headers.get("Retry-After", ""))
                except ValueError:
                    attesa = float(2 ** tentativo)
                self._dormi(min(attesa, 60.0))
                continue
            if r.status_code == 404:
                raise ErroreNonTrovato("elemento non trovato in SharePoint")
            raise ErroreArchivio(f"SharePoint ha risposto HTTP {r.status_code}")
        raise ErroreArchivio("SharePoint non risponde")   # irraggiungibile, per completezza

    def _drive(self) -> str:
        if self._drive_id:
            return self._drive_id
        sito = self._richiesta("GET", f"/sites/{self.cfg.sito}").json()["id"]
        for d in self._richiesta("GET", f"/sites/{sito}/drives").json().get("value", []):
            if d.get("name") == self.cfg.libreria:
                self._drive_id = d["id"]
                return self._drive_id
        raise ErroreArchivio("libreria di documenti non trovata nel sito")

    def _nome_area(self, area: str) -> str:
        if area == AREA_LAVORO:
            return self.cfg.cartella_lavoro
        if area == AREA_ARCHIVIO:
            return self.cfg.cartella_archivio
        if area == AREA_ACQUISIRE:
            return self.cfg.cartella_acquisire
        raise ErroreArchivio("area non valida")

    # --- cartelle ----------------------------------------------------------------------------------

    def _cartella_id(self, *parti: str) -> str:
        """Id di una cartella, creandola (e creando le superiori) se manca. Si tengono in memoria solo le cartelle
        delle aree: quelle delle pratiche si cercano ogni volta (qualcuno potrebbe averle cancellate o rinominate)."""
        chiave = "/".join(parti)
        if len(parti) == 1 and chiave in self._cartelle:
            return self._cartelle[chiave]
        drive = self._drive()
        r = self._richiesta("GET", f"/drives/{drive}/root:/{_percorso(*parti)}", ok=(200, 404))
        if r.status_code == 404:
            sopra = self._cartella_id(*parti[:-1]) if len(parti) > 1 else None
            base = f"/drives/{drive}/items/{sopra}/children" if sopra else f"/drives/{drive}/root/children"
            r = self._richiesta("POST", base, ok=(200, 201, 409), json={
                "name": parti[-1], "folder": {}, "@microsoft.graph.conflictBehavior": "fail"})
            if r.status_code == 409:   # creata nel frattempo da un altro processo
                r = self._richiesta("GET", f"/drives/{drive}/root:/{_percorso(*parti)}")
        id_cartella = r.json()["id"]
        if len(parti) == 1:
            self._cartelle[chiave] = id_cartella
        return id_cartella

    # --- ArchivioDocumenti ------------------------------------------------------------------------------

    def salva(self, pratica_id: uuid.UUID, nome_file: str, contenuto: BinaryIO,
              id_documento: uuid.UUID | None = None, *, area: str = AREA_LAVORO,
              cartella: str | None = None) -> RiferimentoArchivio:
        cartella = nome_sicuro(cartella or str(pratica_id), di_riserva=str(pratica_id))
        nome = nome_sicuro(nome_file)
        self._cartella_id(self._nome_area(area), cartella)
        drive = self._drive()
        percorso = _percorso(self._nome_area(area), cartella, nome)
        dimensione, spool = self._dimensione(contenuto)
        sorgente = spool or contenuto
        try:
            if dimensione <= LIMITE_RICHIESTA_SEMPLICE:
                dati = sorgente.read()
                voce = self._richiesta(
                    "PUT", f"/drives/{drive}/root:/{percorso}:/content",
                    params={"@microsoft.graph.conflictBehavior": "rename"}, content=dati,
                    headers={"Content-Type": "application/octet-stream"}, ok=(200, 201)).json()
                impronta = hashlib.sha256(dati).hexdigest()
            else:
                voce, impronta = self._carica_a_blocchi(drive, percorso, sorgente, dimensione)
        finally:
            if spool:
                spool.close()
        if int(voce.get("size", -1)) != dimensione:
            self._elimina_silenzioso(voce.get("id"))
            raise ErroreArchivio("dimensione caricata diversa da quella inviata")
        return RiferimentoArchivio("sharepoint", voce["id"], impronta, dimensione, area, cartella)

    def _dimensione(self, contenuto: BinaryIO) -> tuple[int, BinaryIO | None]:
        """Dimensione del contenuto. Se non si può riavvolgere lo si copia in un file temporaneo (nella cartella
        temporanea configurata, che sul worker è in memoria)."""
        try:
            if contenuto.seekable():
                inizio = contenuto.tell()
                fine = contenuto.seek(0, io.SEEK_END)
                contenuto.seek(inizio)
                return fine - inizio, None
        except (AttributeError, OSError):
            pass
        spool = tempfile.SpooledTemporaryFile(max_size=LIMITE_RICHIESTA_SEMPLICE, dir=self.cfg.dir_temporanea)
        n = 0
        while blocco := contenuto.read(1024 * 1024):
            spool.write(blocco)
            n += len(blocco)
        spool.seek(0)
        return n, spool

    def _carica_a_blocchi(self, drive: str, percorso: str, sorgente: BinaryIO, totale: int) -> tuple[dict, str]:
        sessione = self._richiesta(
            "POST", f"/drives/{drive}/root:/{percorso}:/createUploadSession",
            json={"item": {"@microsoft.graph.conflictBehavior": "rename"}}).json()
        url = sessione["uploadUrl"]   # già autorizzato: senza «Authorization»
        h, inviati = hashlib.sha256(), 0
        try:
            while inviati < totale:
                blocco = sorgente.read(min(BLOCCO_SESSIONE, totale - inviati))
                if not blocco:
                    raise ErroreArchivio("contenuto più corto del previsto")
                h.update(blocco)
                fine = inviati + len(blocco) - 1
                r = self._http.put(url, content=blocco, headers={
                    "Content-Length": str(len(blocco)), "Content-Range": f"bytes {inviati}-{fine}/{totale}"})
                if r.status_code not in (200, 201, 202):
                    raise ErroreArchivio(f"caricamento a blocchi rifiutato (HTTP {r.status_code})")
                inviati += len(blocco)
        except (httpx.HTTPError, ErroreArchivio):
            try:
                self._http.delete(url)   # annulla la sessione: niente avanzi
            except httpx.HTTPError:
                pass
            raise
        return r.json(), h.hexdigest()

    def salva_accanto(self, rif: RiferimentoArchivio, suffisso: str, contenuto: bytes) -> RiferimentoArchivio:
        if not re.fullmatch(r"[a-z0-9]+(\.[a-z0-9]+)*", suffisso):
            raise ErroreArchivio("Suffisso non valido")
        drive = self._drive()
        doc = self._richiesta("GET", f"/drives/{drive}/items/{rif.id_archivio}",
                              params={"$select": "id,name,parentReference"}).json()
        base = doc["name"].rsplit(".", 1)[0] if "." in doc["name"] else doc["name"]
        nome = nome_sicuro(f"{base}.{suffisso}")
        voce = self._richiesta(
            "PUT", f"/drives/{drive}/items/{doc['parentReference']['id']}:/{quote(nome, safe='')}:/content",
            params={"@microsoft.graph.conflictBehavior": "replace"}, content=contenuto,
            headers={"Content-Type": "application/octet-stream"}, ok=(200, 201)).json()
        return RiferimentoArchivio("sharepoint", voce["id"], hashlib.sha256(contenuto).hexdigest(), len(contenuto),
                                   rif.area, rif.cartella)

    def apri(self, rif_id: str) -> BinaryIO:
        """Flusso di lettura: chi lo apre lo chiude (`with`). Un documento non trovato è ErroreArchivio."""
        r = self._richiesta("GET", f"/drives/{self._drive()}/items/{rif_id}/content", flusso=True, ok=(200, 404))
        if r.status_code == 404:
            r.close()
            raise ErroreArchivio("Documento non trovato in archivio")
        return io.BufferedReader(_Flusso(r), buffer_size=64 * 1024)

    def impronta(self, rif_id: str) -> str:
        """sha256 calcolato sul contenuto letto (gli hash di SharePoint non sono sempre disponibili né sha256)."""
        h = hashlib.sha256()
        with self.apri(rif_id) as f:
            while blocco := f.read(1024 * 1024):
                h.update(blocco)
        return h.hexdigest()

    def elimina(self, rif_id: str) -> None:
        """Il file va nel cestino di SharePoint (recuperabile da chi amministra il sito)."""
        self._richiesta("DELETE", f"/drives/{self._drive()}/items/{rif_id}", ok=(200, 204, 404))

    def _elimina_silenzioso(self, rif_id: str | None) -> None:
        if rif_id:
            try:
                self.elimina(rif_id)
            except ErroreArchivio:
                pass

    def verifica(self) -> None:
        """Controllo di salute: accesso, libreria e cartelle di ingresso/lavoro/archivio presenti (al massimo una
        volta al minuto: il controllo di salute gira spesso)."""
        if self._ultima_verifica and self._ora() - self._ultima_verifica < 60:
            return
        for area in (*AREE, AREA_ACQUISIRE):
            self._cartella_id(self._nome_area(area))
        self._ultima_verifica = self._ora()

    # --- ArchivioConCartelle ---------------------------------------------------------------------------------

    def sposta(self, rif_id: str, area: str, cartella: str) -> None:
        destinazione = self._cartella_id(self._nome_area(area), nome_sicuro(cartella))
        self._richiesta("PATCH", f"/drives/{self._drive()}/items/{rif_id}",
                        params={"@microsoft.graph.conflictBehavior": "rename"},
                        json={"parentReference": {"id": destinazione}})

    def elenca(self, area: str) -> Iterator[VoceArchivio]:
        radice = self._nome_area(area)
        drive = self._drive()
        r = self._richiesta("GET", f"/drives/{drive}/root:/{_percorso(radice)}", ok=(200, 404))
        if r.status_code == 404:
            return
        yield from self._elenca_cartella(drive, r.json()["id"], area, "")

    def _elenca_cartella(self, drive: str, cartella_id: str, area: str, relativo: str) -> Iterator[VoceArchivio]:
        url: str | None = f"/drives/{drive}/items/{cartella_id}/children"
        params: dict | None = {"$select": "id,name,size,file,folder,eTag,lastModifiedDateTime", "$top": "200"}
        while url:
            dati = self._richiesta("GET", url, params=params).json()
            for v in dati.get("value", []):
                if "folder" in v:
                    sotto = f"{relativo}/{v['name']}" if relativo else v["name"]
                    yield from self._elenca_cartella(drive, v["id"], area, sotto)
                elif "file" in v:
                    yield VoceArchivio(id_archivio=v["id"], nome=v["name"], dimensione=int(v.get("size", 0)),
                                       area=area, cartella=relativo, etag=v.get("eTag", ""),
                                       modificato=v.get("lastModifiedDateTime", ""))
            url, params = dati.get("@odata.nextLink"), None   # il link successivo contiene già i parametri
