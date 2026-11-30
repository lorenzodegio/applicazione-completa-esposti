"""Percorso della pratica: non è una tabella, si calcola (piano 3.8).

I passi che vengono dai documenti (esposto in entrata, verbale di sopralluogo, riscontro in uscita) portano il
protocollo **proprio** del documento e la sua data (data del documento, o del protocollo, o dell'arrivo).
Il riscontro è «atteso» finché non arriva (per le pratiche storiche anche se chiuse: l'archivio è incompleto).
"""
import datetime as dt
import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .analisi import stato_analisi_documento
from .collegamenti import collegate, id_visibili, riferimento
from .enums import Stato, StatoAttivita
from .models import Assegnazione, Attivita, Documento, Pratica, ProtocolloDocumento, Ufficio, Utente, Valutazione
from .schemas import PassoPercorso
from .valutazione import ultimo_risultato_principale

TIPI_INOLTRO = {"inoltro_per_competenza": "Inoltro per competenza", "richiesta_ente": "Richiesta di un ente"}


def _giorno(d: dt.date) -> dt.datetime:
    return dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc)


def testo_protocollo(p: ProtocolloDocumento | None) -> str | None:
    """«0005120/2025»; senza anno scritto: «0002210» (con l'anno dedotto tra parentesi, se c'è)."""
    if p is None:
        return None
    if p.anno and not p.anno_dedotto:
        return f"{p.numero}/{p.anno}"
    return f"{p.numero} (anno dedotto: {p.anno})" if p.anno else p.numero


class _DatiDocumenti:
    """Protocolli e date dei documenti, con due query."""
    def __init__(self, db: Session, ids: list[uuid.UUID]):
        self.propri: dict[uuid.UUID, ProtocolloDocumento] = {}
        self.richiamati: dict[uuid.UUID, list[ProtocolloDocumento]] = {}
        self.date: dict[uuid.UUID, dt.date] = {}
        if not ids:
            return
        for p in db.execute(select(ProtocolloDocumento).where(ProtocolloDocumento.documento_id.in_(ids))
                            .order_by(ProtocolloDocumento.pagina, ProtocolloDocumento.id)).scalars():
            if p.ruolo == "proprio":
                self.propri[p.documento_id] = p
            else:
                self.richiamati.setdefault(p.documento_id, []).append(p)
        for did, valore in db.execute(text("""
                SELECT DISTINCT ON (documento_id) documento_id, scheda->'data_doc'->>'valore'
                FROM risultato_motore WHERE documento_id = ANY(:ids)
                ORDER BY documento_id, ricevuto_il DESC, id"""), {"ids": list(ids)}):
            try:
                if valore:
                    self.date[did] = dt.date.fromisoformat(valore)
            except ValueError:
                pass

    def data(self, d: Documento) -> dt.datetime:
        giorno = self.date.get(d.id) or (self.propri[d.id].data if d.id in self.propri else None)
        return _giorno(giorno) if giorno else d.caricato_il

    def protocollo(self, d: Documento) -> str | None:
        return testo_protocollo(self.propri.get(d.id))


def _passo_documento(dati: _DatiDocumenti, d: Documento, passo: str, titolo: str) -> PassoPercorso:
    return PassoPercorso(passo=passo, stato="concluso", titolo=titolo, data=dati.data(d), documento_id=d.id, pagina=1,
                         protocollo=dati.protocollo(d))


def percorso(db: Session, utente: Utente, pratica: Pratica) -> list[PassoPercorso]:
    passi: list[PassoPercorso] = []
    docs = db.execute(select(Documento).where(Documento.pratica_id == pratica.id)
                      .order_by(Documento.caricato_il, Documento.id)).scalars().all()
    dati = _DatiDocumenti(db, [d.id for d in docs])
    altre = [c for c in collegate(db, pratica) if c.stato_doc != "proposto"]

    # Esposto (entrata)
    esposti = [d for d in docs if d.tipo_documento == "esposto"]
    if not esposti and pratica.tipo == "esposto":
        esposti = [d for d in docs if d.id == pratica.documento_principale_id]
    for d in sorted(esposti, key=dati.data):
        passi.append(_passo_documento(dati, d, "esposto", "Esposto ricevuto"))
    if not esposti and pratica.storica and docs:
        richiamati = [testo_protocollo(p) for d in docs for p in dati.richiamati.get(d.id, [])]
        passi.append(PassoPercorso(passo="esposto", stato="atteso", titolo="Esposto non presente in archivio",
                                   testo=("Richiamato con prot. " + ", ".join(dict.fromkeys(richiamati)))
                                   if richiamati else None))
    # Inoltro (non mostrato se assente)
    for d in docs:
        if d.tipo_documento in TIPI_INOLTRO:
            passi.append(_passo_documento(dati, d, "inoltro", TIPI_INOLTRO[d.tipo_documento]))
    # Proposta dell'IA
    if pratica.documento_principale_id:
        r = ultimo_risultato_principale(db, pratica.id)
        analisi = stato_analisi_documento(db, pratica.documento_principale_id)
        if analisi and analisi.stato == "in_corso" and r is None:
            passi.append(PassoPercorso(passo="proposta_ia", stato="in_corso", titolo="Analisi in corso"))
        elif r:
            passi.append(PassoPercorso(
                passo="proposta_ia", stato="concluso", titolo="Proposta dell'IA", data=r.ricevuto_il,
                testo=f"{r.proposta.get('esito')}, urgenza {r.proposta.get('urgenza')} (suggerimento)",
                documento_id=r.documento_id))
        elif analisi and analisi.stato == "non_disponibile":
            passi.append(PassoPercorso(passo="proposta_ia", stato="concluso", titolo="Analisi non disponibile"))
    # Smistamento
    for a in db.execute(select(Assegnazione).where(Assegnazione.pratica_id == pratica.id)
                        .order_by(Assegnazione.assegnata_il, Assegnazione.id)).scalars():
        uff = db.get(Ufficio, a.ufficio_id)
        passi.append(PassoPercorso(passo="smistamento", stato="concluso", data=a.assegnata_il, testo=a.motivo,
                                   titolo=f"{'Riassegnata' if a.ufficio_precedente_id else 'Assegnata'} a {uff.nome}"))
    if pratica.stato == Stato.DA_SMISTARE:
        passi.append(PassoPercorso(passo="smistamento", stato="atteso", titolo="Smistamento",
                                   testo="In attesa di assegnazione a un ufficio"))
    # Validazione
    v = db.execute(select(Valutazione).where(Valutazione.pratica_id == pratica.id)).scalar_one_or_none()
    if v and v.compilata:
        chi = v.autore_nome or (db.get(Utente, v.autore_id).nome_visualizzato if v.autore_id else None)
        passi.append(PassoPercorso(
            passo="validazione", stato="concluso", testo=f"Valutata da {chi}" if chi else None,
            titolo="Validazione" if v.origine.value == "applicazione" else "Valutazione ATS importata",
            data=_giorno(v.data_compilazione) if v.data_compilazione else v.aggiornata_il))
    elif pratica.stato == Stato.DA_VALIDARE:
        passi.append(PassoPercorso(passo="validazione", stato="atteso", titolo="Validazione",
                                   testo="In attesa della valutazione dell'operatore"))
    # Azioni
    mappa = {StatoAttivita.prevista: "atteso", StatoAttivita.in_corso: "in_corso", StatoAttivita.conclusa: "concluso"}
    for a in db.execute(select(Attivita).where(Attivita.pratica_id == pratica.id, Attivita.stato != StatoAttivita.annullata)
                        .order_by(Attivita.creata_il, Attivita.id)).scalars():
        giorno = a.data_conclusione or a.data_prevista
        passi.append(PassoPercorso(passo="azione", stato=mappa[a.stato], titolo=a.tipo, testo=a.descrizione,
                                   data=_giorno(giorno) if giorno else None))
    # Verbale di sopralluogo: nella pratica o in una pratica collegata
    for d in sorted((d for d in docs if d.tipo_documento == "verbale_sopralluogo"), key=dati.data):
        passi.append(_passo_documento(dati, d, "verbale", "Verbale di sopralluogo"))
    _collegati(db, utente, passi, altre, "verbale_sopralluogo", "verbale", "Verbale di sopralluogo")
    # Riscontro (uscita): atteso finché non arriva
    riscontri = sorted((d for d in docs if d.tipo_documento == "riscontro_ats"), key=dati.data)
    for d in riscontri:
        passi.append(_passo_documento(dati, d, "riscontro", "Riscontro ricevuto"))
    if not riscontri and (pratica.tipo == "esposto" or esposti) and (
            pratica.stato in (Stato.DA_VALIDARE, Stato.IN_LAVORAZIONE, Stato.CHIUSA)):
        if not _collegati(db, utente, passi, altre, "riscontro_ats", "riscontro", "Riscontro ricevuto", primo=True):
            if pratica.stato != Stato.CHIUSA or pratica.storica:
                passi.append(PassoPercorso(passo="riscontro", stato="atteso", titolo="Riscontro",
                                           testo="In attesa del riscontro"))
    return passi


def _collegati(db: Session, utente: Utente, passi: list[PassoPercorso], altre, tipo: str, passo: str, titolo: str,
               primo: bool = False) -> bool:
    """Passi da pratiche collegate di quel tipo (per un altro ufficio: solo numero, ufficio e stato)."""
    trovati = [c for c in altre if c.pratica.tipo == tipo]
    if primo:
        trovati = trovati[:1]
    visti: set[uuid.UUID] = set()
    for c in trovati:
        if c.pratica.id in visti:
            continue
        visti.add(c.pratica.id)
        visibile = c.pratica.id in id_visibili(db, utente, [c.pratica.id])
        doc = db.get(Documento, c.altro_documento_id) if c.altro_documento_id and visibile else None
        dati = _DatiDocumenti(db, [doc.id]) if doc else None
        passi.append(PassoPercorso(passo=passo, stato="concluso", titolo=titolo,
                                   data=dati.data(doc) if doc else c.pratica.creata_il,
                                   protocollo=dati.protocollo(doc) if doc else None,
                                   documento_id=doc.id if doc else None, pagina=1 if doc else None,
                                   pratica_collegata=riferimento(c.pratica, visibile)))
    return bool(trovati)
