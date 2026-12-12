"""Contratto 1.3 eseguibile (docs/contratto_motore.md, sezioni 2, 3 e 5).

Regole del contratto rispettate qui:
- i campi sconosciuti si ignorano (extra="ignore");
- i valori dei vocabolari NON si vincolano: un valore sconosciuto non fa fallire il
  salvataggio, lo segnala l'applicazione (api/analisi.py);
- `frase` al massimo 300 caratteri; date ISO; pagine in ordine;
- dalla 1.3 `protocolli` (tutti i protocolli citati, con ruolo) e `da_cache` sono obbligatori;
  un risultato 1.0–1.2 si accetta ancora: `protocolli` si ricava da `protocollo` (sezione 3.3).
"""
import datetime as dt
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

VERSIONE_CONTRATTO = "1.3"
# Si accetta qualunque versione minore della stessa principale (regole di evoluzione, sezione 7).
VERSIONE_COMPATIBILE = r"^1\.[0-9]+$"

Acquisizione = Literal["testo_nativo", "ocr", "ocr_manoscritto", "nessuna"]


def minore(versione: str) -> int:
    """Versione minore del contratto («1.3» → 3)."""
    return int(versione.split(".")[1])


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Voce(_M):
    valore: str
    frase: str = Field(max_length=300)
    pagina: int = Field(ge=1)


class VoceData(_M):
    valore: dt.date
    frase: str = Field(max_length=300)
    pagina: int = Field(ge=1)


class TipoDocumento(_M):
    valore: str
    motivo: str


class Protocollo(_M):
    """Campo storico: dalla 1.3 è il protocollo PROPRIO del documento (null se non ce n'è uno)."""
    numero: str
    data: dt.date | None = None
    frase: str = Field(max_length=300)
    pagina: int = Field(ge=1)


class ProtocolloCitato(_M):
    """Un protocollo citato nel documento (1.3): il proprio (al massimo uno) o uno richiamato."""
    numero: str = Field(pattern=r"^[0-9]{7}$")          # sempre 7 cifre, senza anno
    anno: int | None = Field(default=None, ge=1900, le=2999)
    anno_dedotto: bool = False                          # anno ricavato dalla data del timbro o del documento
    data: dt.date | None = None                         # data del protocollo, se scritta
    ruolo: Literal["proprio", "richiamato"]
    fonte: Literal["testo", "nome_file"] = "testo"
    frase: str = Field(max_length=300)
    pagina: int = Field(ge=1)


class Pagina(_M):
    numero: int = Field(ge=1)
    acquisizione: Acquisizione
    testo: str
    lettura_incerta: bool
    motivo_incertezza: str | None = None


class Scheda(_M):
    data_doc: VoceData | None
    comune: Voce | None
    luogo: Voce | None = None                           # 1.3, facoltativo: indirizzo o luogo dei fatti
    ambito: list[Voce]
    ambito_altro: str | None = None
    problematica: list[Voce]
    problematica_altro: str | None = None
    elementi: list[Voce]
    elementi_altro: str | None = None


class Proposta(_M):
    esito: str
    urgenza: str
    azione: list[str]
    motivo: str
    domanda_decisiva: str
    da_verificare_sull_originale: list[str]


class TemaProposto(_M):
    valore: str
    motivo: str
    frase: str = Field(max_length=300)
    pagina: int = Field(ge=1)


class DocumentoRef(_M):
    id: str
    sha256: str


_NUMERO_1_2 = re.compile(r"^\s*(?:n\.?\s*)?([0-9]{1,7})\s*(?:/\s*([0-9]{4}))?\s*$", re.IGNORECASE)


def protocolli_da_1_2(protocollo: Protocollo | None, tipo_documento: str) -> list[ProtocolloCitato]:
    """Contratto 1.3, sezione 6: con un risultato 1.2 (senza `protocolli`) si ricava un solo elemento da
    `protocollo`. Ruolo «richiamato» se il documento è un riscontro ATS e la frase contiene «rif»,
    altrimenti «proprio». Un numero che non si sa leggere non produce nulla."""
    if protocollo is None:
        return []
    m = _NUMERO_1_2.match(protocollo.numero)
    if not m:
        return []
    anno = int(m.group(2)) if m.group(2) else (protocollo.data.year if protocollo.data else None)
    ruolo = "richiamato" if tipo_documento == "riscontro_ats" and "rif" in protocollo.frase.lower() else "proprio"
    return [ProtocolloCitato(numero=m.group(1).zfill(7), anno=anno, anno_dedotto=False, data=protocollo.data,
                             ruolo=ruolo, fonte="testo", frase=protocollo.frase, pagina=protocollo.pagina)]


class Risultato(_M):
    versione_contratto: str = Field(pattern=VERSIONE_COMPATIBILE)
    versione_motore: str
    documento: DocumentoRef
    tipo_documento: TipoDocumento
    protocollo: Protocollo | None = None
    protocolli: list[ProtocolloCitato] | None = None    # obbligatorio dalla 1.3 (anche vuoto)
    da_cache: bool | None = None                        # obbligatorio dalla 1.3
    pagine: list[Pagina]
    lettura_incerta: bool
    scheda: Scheda
    proposta: Proposta
    temi: list[TemaProposto]

    @model_validator(mode="after")
    def _coerenza(self) -> "Risultato":
        numeri = [p.numero for p in self.pagine]
        if numeri != sorted(numeri) or len(set(numeri)) != len(numeri):
            raise ValueError("pagine non in ordine o duplicate")
        if self.lettura_incerta != any(p.lettura_incerta for p in self.pagine):
            raise ValueError("lettura_incerta non coerente con le pagine")
        if minore(self.versione_contratto) >= 3:
            if self.protocolli is None:
                raise ValueError("dalla 1.3 «protocolli» è obbligatorio (anche vuoto)")
            if self.da_cache is None:
                raise ValueError("dalla 1.3 «da_cache» è obbligatorio")
        if self.protocolli is None:   # 1.0–1.2: si ricava da `protocollo`
            self.protocolli = protocolli_da_1_2(self.protocollo, self.tipo_documento.valore)
        if sum(1 for p in self.protocolli if p.ruolo == "proprio") > 1:
            raise ValueError("al massimo un protocollo «proprio» per documento")
        return self

    @property
    def pagine_incerte(self) -> list[int]:
        return [p.numero for p in self.pagine if p.lettura_incerta]


class Avanzamento(_M):
    pagine_lette: int
    pagine_totali: int


class Errore(_M):
    codice: str
    messaggio: str
    ritentabile: bool


class StatoLavoro(_M):
    id_lavoro: str
    stato: Literal["in_coda", "in_corso", "completato", "errore"]
    avanzamento: Avanzamento | None = None
    risultato: Risultato | None = None
    errore: Errore | None = None

    @model_validator(mode="after")
    def _coerenza(self) -> "StatoLavoro":
        if self.stato == "completato" and self.risultato is None:
            raise ValueError("stato completato senza risultato")
        if self.stato == "errore" and self.errore is None:
            raise ValueError("stato errore senza errore")
        return self


class Salute(_M):
    stato: str
    versione_motore: str
    versione_contratto: str
    occupato: bool
