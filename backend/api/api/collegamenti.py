"""Collegamenti tra pratiche: automatici (stesso protocollo, calcolati a ogni lettura), manuali, e quelli che
vengono dai collegamenti tra documenti (protocollo richiamato, anno dedotto, proposte per stesso luogo).

Una pratica fuori dal perimetro dell'utente si mostra solo con numero, ufficio e stato, senza `id`:
non c'è nulla da aprire. L'id compare solo per ciò che l'utente può già vedere.
"""
import uuid
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .enums import StatoCollegamentoDoc as SC, TipoCollegamentoDoc as TC
from .models import Collegamento, Pratica, TipoCollegamento, Utente, vista_collegamenti_pratiche as vcp
from .permessi import pratiche_visibili
from .schemas import CollegamentoOut, PraticaRef, TipoCollegamentoOut

# tipo del collegamento tra documenti → riga di tipo_collegamento (per etichetta e codice)
CODICE_TIPO_DOC = {TC.protocollo: "DOC_PROTOCOLLO", TC.protocollo_anno_dedotto: "DOC_ANNO_DEDOTTO",
                   TC.stesso_luogo: "DOC_STESSO_LUOGO"}
STATI_VISIBILI = (SC.automatico.value, SC.proposto.value, SC.confermato.value)


@dataclass
class Collegata:
    pratica: Pratica
    tipo: TipoCollegamento
    etichetta: str
    collegamento: Collegamento | None  # None = automatico o tra documenti
    stato_doc: str | None = None       # per i collegamenti tra documenti: automatico | proposto | confermato
    collegamento_doc_id: uuid.UUID | None = None
    documento_id: uuid.UUID | None = None
    altro_documento_id: uuid.UUID | None = None


def collegate(db: Session, pratica: Pratica) -> list[Collegata]:
    """Tutte le pratiche collegate, senza guardare i permessi (lo si fa in uscita)."""
    out: list[Collegata] = []
    gia: set[uuid.UUID] = set()
    tipi = {t.codice: t for t in db.execute(select(TipoCollegamento)).scalars()}
    if pratica.chiave_protocollo:  # numero e anno: un protocollo senza anno non collega nulla
        tipo = tipi["STESSO_PROTOCOLLO"]
        for altra in db.execute(select(Pratica).where(Pratica.chiave_protocollo == pratica.chiave_protocollo,
                                                       Pratica.id != pratica.id, Pratica.unita_in_id.is_(None))
                                .order_by(Pratica.creata_il, Pratica.id)).scalars():
            out.append(Collegata(altra, tipo, tipo.etichetta, None))
            gia.add(altra.id)
    # dai collegamenti tra documenti: un'altra pratica una volta sola per tipo (anche se più coppie di documenti
    # la collegano; per una proposta basta confermarne una), e niente doppioni dello «stesso protocollo»
    visti: set[tuple] = set()
    for r in db.execute(select(vcp).where(vcp.c.pratica_id == pratica.id, vcp.c.stato.in_(STATI_VISIBILI))
                        .order_by(vcp.c.stato, vcp.c.tipo, vcp.c.collegamento_id)).all():
        if (r.altra_pratica_id, r.tipo) in visti or (r.stato != SC.proposto.value and r.altra_pratica_id in gia):
            continue
        visti.add((r.altra_pratica_id, r.tipo))
        tipo = tipi[CODICE_TIPO_DOC[TC(r.tipo)]]
        etichetta = tipo.etichetta + (" (proposta da confermare)" if r.stato == SC.proposto.value
                                      else " (confermato)" if r.stato == SC.confermato.value else "")
        out.append(Collegata(db.get(Pratica, r.altra_pratica_id), tipo, etichetta, None, r.stato,
                             r.collegamento_id, r.documento_id, r.altro_documento_id))
    manuali = db.execute(select(Collegamento).where(
        Collegamento.rimosso_il.is_(None),
        or_(Collegamento.pratica_da_id == pratica.id, Collegamento.pratica_a_id == pratica.id))
        .order_by(Collegamento.creato_il, Collegamento.id)).scalars().all()
    for c in manuali:
        in_uscita = c.pratica_da_id == pratica.id
        altra = db.get(Pratica, c.pratica_a_id if in_uscita else c.pratica_da_id)
        etichetta = c.tipo.etichetta if in_uscita else (c.tipo.etichetta_inversa or c.tipo.etichetta)
        out.append(Collegata(altra, c.tipo, etichetta, c))
    return out


def riferimento(p: Pratica, visibile: bool) -> PraticaRef:
    base = dict(numero=p.numero, ufficio=p.ufficio, stato=p.stato)
    if not visibile:
        return PraticaRef(id=None, **base)
    return PraticaRef(id=p.id, tipo=p.tipo, titolo=p.titolo, protocollo=p.protocollo, comune=p.comune,
                      storica=p.storica, **base)


def id_visibili(db: Session, utente: Utente, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if not ids:
        return set()
    return set(db.execute(pratiche_visibili(utente).with_only_columns(Pratica.id).where(Pratica.id.in_(ids))).scalars())


def collegamenti_visti(db: Session, utente: Utente, pratica: Pratica) -> list[CollegamentoOut]:
    righe = collegate(db, pratica)
    visibili = id_visibili(db, utente, [r.pratica.id for r in righe])
    return [CollegamentoOut(
        id=r.collegamento.id if r.collegamento else None, automatico=r.collegamento is None and r.stato_doc != "proposto"
        and r.stato_doc != "confermato",
        tipo=TipoCollegamentoOut.model_validate(r.tipo), etichetta=r.etichetta,
        nota=r.collegamento.nota if r.collegamento else None,
        pratica=riferimento(r.pratica, r.pratica.id in visibili),
        creato_il=r.collegamento.creato_il if r.collegamento else None,
        livello="documento" if r.collegamento_doc_id else "pratica", stato=r.stato_doc,
        collegamento_documento_id=r.collegamento_doc_id, documento_id=r.documento_id,
        altro_documento_id=r.altro_documento_id if r.pratica.id in visibili else None) for r in righe]
