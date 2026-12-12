"""Collegamenti tra documenti e pratiche come gruppi di documenti collegati.

Regole (docs/piano.md, 3.7 bis):

- **automatico** (`protocollo`): il protocollo richiamato da un documento è il protocollo proprio di un altro
  (numero e anno), oppure due documenti hanno lo stesso protocollo proprio;
- **automatico controllato** (`protocollo_anno_dedotto`): stesso numero, anno mancante o dedotto su almeno un
  lato, date dei due documenti entro 18 mesi;
- **proposta** (`stesso_luogo`): stesso comune e stesso indirizzo (normalizzati), date entro 6 mesi, nessun
  protocollo in comune; non unisce nulla finché una persona non la conferma.

Le pratiche sono i gruppi di documenti collegati (automatici + confermati). Il ricalcolo **unisce** i documenti
solo tra pratiche storiche: la pratica che resta è quella dell'esposto più vecchio (o, senza esposti, del
documento più vecchio); le pratiche svuotate restano, con `unita_in_id`, nascoste dagli elenchi. Se nel gruppo
c'è una pratica viva, il collegamento si vede ma i documenti non si spostano.

Un collegamento **confermato o rimosso da una persona non si cambia mai in automatico**. Il ricalcolo è
idempotente: rifatto senza novità non cambia nulla. Nel registro solo id, tipi e conteggi.
"""
import datetime as dt
import re
import unicodedata
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import combinations

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from .enums import Canale, StatoCollegamentoDoc as SC, TipoCollegamentoDoc as TC
from .models import (
    CollegamentoDocumento, Documento, LavoroMotore, Pratica, ProtocolloDocumento, RisultatoMotore,
)
from .registro import registra

FINESTRA_ANNO_DEDOTTO = dt.timedelta(days=548)   # 18 mesi
FINESTRA_LUOGO = dt.timedelta(days=183)          # 6 mesi
BLOCCO_RICALCOLO = 727_001                       # pg_advisory_xact_lock: un ricalcolo alla volta
STATI_UMANI = (SC.confermato, SC.rimosso)
STATI_CHE_UNISCONO = (SC.automatico, SC.confermato)
MAX_ID_NEL_REGISTRO = 50                          # nel registro: conteggi e al massimo 50 id


# --- normalizzazione dei luoghi -----------------------------------------------------------------

_ABBREVIAZIONI = {"v": "via", "vle": "viale", "pza": "piazza", "pzza": "piazza", "p": "piazza", "cso": "corso",
                  "loc": "localita", "fraz": "frazione", "str": "strada"}


def normalizza(testo: str | None) -> str:
    if not testo:
        return ""
    t = unicodedata.normalize("NFKD", testo).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"\b(p)\.?\s*(zza|za)\b", r"\1\2", t)      # p.zza, p.za → pzza, pza
    t = re.sub(r"[^a-z0-9]+", " ", t).split()
    return " ".join(_ABBREVIAZIONI.get(x, x) for x in t if x not in ("n", "nr", "civ"))


def normalizza_luogo(luogo: str | None, comune: str | None) -> str:
    """«Via dei Gelsi n. 3, Castelrovo» e «via dei gelsi 3» (comune Castelrovo) diventano uguali."""
    l, c = normalizza(luogo), normalizza(comune)
    if c and l.endswith(" " + c):
        l = l[: -len(c) - 1]
    if c and l.startswith(c + " "):
        l = l[len(c) + 1:]
    return l.strip()


# --- dati dei documenti --------------------------------------------------------------------------

@dataclass
class Cit:
    numero: str
    anno: int | None
    dedotto: bool
    ruolo: str

    @property
    def certo(self) -> bool:
        return self.anno is not None and not self.dedotto


@dataclass
class Doc:
    id: uuid.UUID
    pratica_id: uuid.UUID
    storica: bool
    tipo: str | None
    data: dt.date | None
    caricato_il: dt.datetime
    comune: str = ""
    luogo: str = ""
    citazioni: list[Cit] = field(default_factory=list)
    ufficio_id: uuid.UUID | None = None

    @property
    def ordine(self) -> tuple:
        return (self.data or self.caricato_il.date(), self.caricato_il, str(self.id))


def _data(v) -> dt.date | None:
    try:
        return dt.date.fromisoformat(v) if v else None
    except ValueError:
        return None


def carica_documenti(db: Session) -> dict[uuid.UUID, Doc]:
    docs: dict[uuid.UUID, Doc] = {}
    for did, pid, tipo, caricato, canale, ufficio in db.execute(
            select(Documento.id, Documento.pratica_id, Documento.tipo_documento, Documento.caricato_il, Pratica.canale,
                   Pratica.ufficio_id)
            .join(Pratica, Pratica.id == Documento.pratica_id)):
        docs[did] = Doc(did, pid, canale == Canale.importazione_storica, tipo, None, caricato, ufficio_id=ufficio)
    # ultimo risultato di ogni documento: data, comune e luogo della scheda
    for did, data_doc, comune, luogo in db.execute(text("""
            SELECT DISTINCT ON (documento_id) documento_id, scheda->'data_doc'->>'valore',
                   scheda->'comune'->>'valore', scheda->'luogo'->>'valore'
            FROM risultato_motore ORDER BY documento_id, ricevuto_il DESC, id""")):
        d = docs.get(did)
        if d:
            d.data, d.comune, d.luogo = _data(data_doc), normalizza(comune), normalizza_luogo(luogo, comune)
    date_protocollo: dict[uuid.UUID, dt.date] = {}
    for p in db.execute(select(ProtocolloDocumento)).scalars():
        d = docs.get(p.documento_id)
        if d is None:
            continue
        d.citazioni.append(Cit(p.numero, p.anno, p.anno_dedotto, p.ruolo))
        if p.data and (p.ruolo == "proprio" or p.documento_id not in date_protocollo):
            date_protocollo[p.documento_id] = p.data
    for did, giorno in date_protocollo.items():
        if docs[did].data is None:
            docs[did].data = giorno
    return docs


# --- candidati ---------------------------------------------------------------------------------

Chiave = tuple[uuid.UUID, uuid.UUID, TC]


def _coppia(x: uuid.UUID, y: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    return (x, y) if x < y else (y, x)


def _entro(a: Doc, b: Doc, finestra: dt.timedelta) -> bool:
    return a.data is not None and b.data is not None and abs(a.data - b.data) <= finestra


def candidati_protocollo(docs: dict[uuid.UUID, Doc]) -> dict[Chiave, str]:
    """{(a, b, tipo): motivo}. Coppie proprio–proprio e proprio–richiamato con lo stesso numero."""
    per_numero: dict[str, list[tuple[Doc, Cit]]] = defaultdict(list)
    for d in docs.values():
        for c in d.citazioni:
            per_numero[c.numero].append((d, c))
    esatti: dict[tuple, str] = {}
    dedotti: set[tuple] = set()
    for gruppo in per_numero.values():
        for (d1, c1), (d2, c2) in combinations(gruppo, 2):
            if d1.id == d2.id or (c1.ruolo != "proprio" and c2.ruolo != "proprio"):
                continue
            coppia = _coppia(d1.id, d2.id)
            if c1.certo and c2.certo:
                if c1.anno == c2.anno:
                    motivo = "stesso_proprio" if c1.ruolo == c2.ruolo == "proprio" else "richiamo"
                    if esatti.get(coppia) != "richiamo":
                        esatti[coppia] = motivo
            elif _entro(d1, d2, FINESTRA_ANNO_DEDOTTO):
                dedotti.add(coppia)
    out: dict[Chiave, str] = {(a, b, TC.protocollo): m for (a, b), m in esatti.items()}
    out.update({(a, b, TC.protocollo_anno_dedotto): "anno_dedotto" for a, b in dedotti if (a, b) not in esatti})
    return out


def candidati_luogo(docs: dict[uuid.UUID, Doc], gruppo_di: dict[uuid.UUID, uuid.UUID]) -> set[Chiave]:
    """Stesso comune e indirizzo, date entro 6 mesi, nessun protocollo in comune, gruppi diversi."""
    per_luogo: dict[tuple[str, str], list[Doc]] = defaultdict(list)
    for d in docs.values():
        if d.comune and d.luogo:
            per_luogo[(d.comune, d.luogo)].append(d)
    out: set[Chiave] = set()
    for gruppo in per_luogo.values():
        for d1, d2 in combinations(gruppo, 2):
            if (gruppo_di[d1.id] == gruppo_di[d2.id] or d1.pratica_id == d2.pratica_id
                    or not _entro(d1, d2, FINESTRA_LUOGO)):
                continue
            if {c.numero for c in d1.citazioni} & {c.numero for c in d2.citazioni}:
                continue
            a, b = _coppia(d1.id, d2.id)
            out.add((a, b, TC.stesso_luogo))
    return out


class _Gruppi:
    """Union-find sui documenti."""
    def __init__(self, ids):
        self.p = {i: i for i in ids}

    def trova(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def unisci(self, a, b):
        ra, rb = self.trova(a), self.trova(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


# --- ricalcolo ---------------------------------------------------------------------------------

@dataclass
class EsitoRicalcolo:
    documenti: int = 0
    nuovi: dict[str, int] = field(default_factory=dict)          # tipo → nuovi collegamenti automatici/proposti
    aggiornati: int = 0
    tolti: int = 0                                               # automatici/proposti non più sostenuti
    intoccati_persona: int = 0                                   # confermati/rimossi: mai cambiati
    pratiche_unite: int = 0                                      # pratiche svuotate in questo ricalcolo
    documenti_spostati: int = 0
    gruppi_con_pratica_viva: int = 0                             # collegati ma non spostati
    gruppi_con_uffici_diversi: int = 0                           # storiche di uffici diversi: non spostati
    elenco_nuovi: list[dict] = field(default_factory=list)
    unioni: list[dict] = field(default_factory=list)

    def conteggi(self) -> dict:
        return {"documenti": self.documenti, "nuovi": self.nuovi, "aggiornati": self.aggiornati, "tolti": self.tolti,
                "intoccati_persona": self.intoccati_persona, "pratiche_unite": self.pratiche_unite,
                "documenti_spostati": self.documenti_spostati, "gruppi_con_pratica_viva": self.gruppi_con_pratica_viva,
                "gruppi_con_uffici_diversi": self.gruppi_con_uffici_diversi}


def _ora() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def ricalcola(db: Session, *, utente_id: uuid.UUID | None = None, motivo: str = "manuale",
              documenti: set[uuid.UUID] | None = None, importazione_id: uuid.UUID | None = None,
              unisci: bool = True) -> EsitoRicalcolo:
    """Ricalcola i collegamenti su tutto l'archivio e unisce le pratiche storiche collegate.

    Con `documenti` aggiorna solo i collegamenti che li riguardano e non unisce nulla (dopo l'analisi di un
    documento caricato a mano). Non fa commit: lo fa chi chiama, nella stessa transazione del registro.
    """
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": BLOCCO_RICALCOLO})
    db.flush()
    esito = EsitoRicalcolo()
    docs = carica_documenti(db)
    esito.documenti = len(docs)
    interessa = (lambda a, b: True) if documenti is None else (lambda a, b: a in documenti or b in documenti)

    esistenti: dict[Chiave, CollegamentoDocumento] = {
        (c.documento_a_id, c.documento_b_id, c.tipo): c for c in db.execute(select(CollegamentoDocumento)).scalars()}
    decisi = {k: c.stato for k, c in esistenti.items() if c.stato in STATI_UMANI}

    # 1. protocolli
    prot = candidati_protocollo(docs)
    # 2. gruppi: automatici (non rimossi da una persona) + confermati
    gruppi = _Gruppi(docs)
    for (a, b, tipo) in prot:
        if decisi.get((a, b, tipo)) != SC.rimosso:
            gruppi.unisci(a, b)
    for (a, b, tipo), stato in decisi.items():
        if stato == SC.confermato and a in docs and b in docs:
            gruppi.unisci(a, b)
    gruppo_di = {d: gruppi.trova(d) for d in docs}
    # 3. proposte per luogo, tra gruppi diversi
    luogo = candidati_luogo(docs, gruppo_di)

    voluti: dict[Chiave, tuple[SC, str]] = {k: (SC.automatico, m) for k, m in prot.items()}
    voluti.update({k: (SC.proposto, "stesso_luogo") for k in luogo})

    for k, (stato, mot) in voluti.items():
        if not interessa(k[0], k[1]):
            continue
        c = esistenti.get(k)
        if c is None:
            c = CollegamentoDocumento(id=uuid.uuid4(), documento_a_id=k[0], documento_b_id=k[1], tipo=k[2],
                                      stato=stato, motivo=mot, creato_da=None, creato_il=_ora())
            db.add(c)
            esito.nuovi[k[2].value] = esito.nuovi.get(k[2].value, 0) + 1
            esito.elenco_nuovi.append({"id": str(c.id), "tipo": k[2].value, "stato": stato.value,
                                       "documenti": [str(k[0]), str(k[1])]})
        elif c.stato in STATI_UMANI:
            esito.intoccati_persona += 1
        elif c.stato != stato or c.motivo != mot:
            c.stato, c.motivo = stato, mot
            esito.aggiornati += 1
    vecchi = [c.id for k, c in esistenti.items()
              if c.stato not in STATI_UMANI and k not in voluti and interessa(k[0], k[1])]
    if vecchi:
        db.execute(delete(CollegamentoDocumento).where(CollegamentoDocumento.id.in_(vecchi)))
        esito.tolti = len(vecchi)
    db.flush()

    # 4. unione delle pratiche storiche dello stesso gruppo
    if unisci and documenti is None:
        _unisci_storiche(db, docs, prot, decisi, esito, utente_id)

    if documenti is None or esito.nuovi or esito.tolti or esito.aggiornati:
        registra(db, utente_id=utente_id, azione="collegamenti.ricalcola", oggetto_tipo="archivio",
                 oggetto_id=str(importazione_id) if importazione_id else None,
                 dettagli={"motivo": motivo, **esito.conteggi(),
                           "id_nuovi": [x["id"] for x in esito.elenco_nuovi][:MAX_ID_NEL_REGISTRO],
                           **({"importazione_id": str(importazione_id)} if importazione_id else {})})
    return esito


def _unisci_storiche(db: Session, docs: dict[uuid.UUID, Doc], prot: dict[Chiave, str], decisi: dict,
                     esito: EsitoRicalcolo, utente_id: uuid.UUID | None) -> None:
    # gruppi calcolati solo tra documenti di pratiche storiche: i collegamenti con pratiche vive si vedono,
    # ma non spostano documenti
    storici = {d for d, x in docs.items() if x.storica}
    gruppi = _Gruppi(storici)
    vivi_collegati: set = set()
    archi = [(a, b) for (a, b, t) in prot if decisi.get((a, b, t)) != SC.rimosso]
    archi += [(a, b) for (a, b, t), s in decisi.items() if s == SC.confermato and a in docs and b in docs]
    for a, b in archi:
        if a in storici and b in storici:
            gruppi.unisci(a, b)
        elif (a in storici) != (b in storici) and docs[a].pratica_id != docs[b].pratica_id:
            vivi_collegati.add(gruppi.trova(a) if a in storici else gruppi.trova(b))
    esito.gruppi_con_pratica_viva = len(vivi_collegati)

    membri: dict[uuid.UUID, list[Doc]] = defaultdict(list)
    for d in storici:
        membri[gruppi.trova(d)].append(docs[d])
    for elenco in membri.values():
        pratiche = {d.pratica_id for d in elenco}
        if len(pratiche) < 2:
            continue
        # uffici diversi (decisione del coordinatore): collegamento visibile, nessuno spostamento
        uffici = {d.ufficio_id for d in elenco if d.ufficio_id is not None}
        if len(uffici) > 1:
            esito.gruppi_con_uffici_diversi += 1
            continue
        esposti = sorted((d for d in elenco if d.tipo == "esposto"), key=lambda d: d.ordine)
        destinazione = (esposti[0] if esposti else min(elenco, key=lambda d: d.ordine)).pratica_id
        _sposta(db, destinazione, sorted(pratiche - {destinazione}), esito, utente_id,
                ufficio_id=next(iter(uffici), None))


def _sposta(db: Session, destinazione: uuid.UUID, sorgenti: list[uuid.UUID], esito: EsitoRicalcolo,
            utente_id: uuid.UUID | None, *, ufficio_id: uuid.UUID | None = None) -> None:
    dest = db.execute(select(Pratica).where(Pratica.id == destinazione).with_for_update(of=Pratica)).scalar_one()
    ufficio_preso = None
    if ufficio_id is not None and dest.ufficio_id is None:   # la pratica che resta prende l'ufficio di chi lo ha
        dest.ufficio_id = ufficio_preso = ufficio_id
    spostati = db.execute(select(Documento.id).where(Documento.pratica_id.in_(sorgenti))).scalars().all()
    db.execute(update(Documento).where(Documento.pratica_id.in_(sorgenti)).values(pratica_id=destinazione))
    db.execute(update(LavoroMotore).where(LavoroMotore.documento_id.in_(spostati)).values(pratica_id=destinazione))
    db.execute(update(RisultatoMotore).where(RisultatoMotore.documento_id.in_(spostati)).values(pratica_id=destinazione))
    # pratiche già svuotate in passato in una sorgente: puntano direttamente alla destinazione
    db.execute(update(Pratica).where(Pratica.unita_in_id.in_(sorgenti)).values(unita_in_id=destinazione))
    ora = _ora()
    for p in db.execute(select(Pratica).where(Pratica.id.in_(sorgenti)).with_for_update(of=Pratica)).scalars():
        for campo in ("protocollo", "data_protocollo", "comune"):
            if getattr(dest, campo) is None and getattr(p, campo) is not None:
                setattr(dest, campo, getattr(p, campo))
        p.unita_in_id, p.documento_principale_id = destinazione, None
        p.versione += 1
        p.aggiornata_il = ora
        registra(db, utente_id=utente_id, azione="pratica.svuota", oggetto_tipo="pratica", oggetto_id=p.id,
                 pratica_id=p.id, dettagli={"unita_in": str(destinazione)})
    if dest.documento_principale_id is None and spostati:
        dest.documento_principale_id = spostati[0]
    dest.versione += 1
    dest.aggiornata_il = ora
    registra(db, utente_id=utente_id, azione="pratica.unisci", oggetto_tipo="pratica", oggetto_id=dest.id,
             pratica_id=dest.id, dettagli={"pratiche_svuotate": [str(s) for s in sorgenti],
                                           "documenti_spostati": len(spostati),
                                           **({"ufficio_id": str(ufficio_preso)} if ufficio_preso else {})})
    esito.pratiche_unite += len(sorgenti)
    esito.documenti_spostati += len(spostati)
    esito.unioni.append({"pratica": str(destinazione), "svuotate": [str(s) for s in sorgenti],
                         "documenti": len(spostati)})
    db.flush()
