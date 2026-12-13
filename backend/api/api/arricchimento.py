"""Righe di elenco arricchite (temi, esito, avviso, disaccordo, collegate) con poche query per pagina."""
import uuid
from collections import defaultdict

from sqlalchemy import func, or_, select, union_all
from sqlalchemy.orm import Session

from .enums import StatoTema
from .models import (
    Collegamento, Pratica, PraticaTema, RisultatoMotore, Tema, Valutazione, vista_analisi_principale,
    vista_collegamenti_pratiche as vcp,
)
from .schemas import EsitoRiga, PraticaRiga, PropostaRiga
from .valutazione import disaccordo_per


def arricchisci(db: Session, pratiche: list[Pratica]) -> list[PraticaRiga]:
    ids = [p.id for p in pratiche]
    if not ids:
        return []
    temi: dict[uuid.UUID, list[str]] = defaultdict(list)
    proposti: dict[uuid.UUID, list[str]] = defaultdict(list)
    storiche = {p.id for p in pratiche if p.storica}
    for pid, nome, stato in db.execute(
            select(PraticaTema.pratica_id, Tema.nome, PraticaTema.stato).join(Tema, Tema.id == PraticaTema.tema_id)
            .where(PraticaTema.pratica_id.in_(ids), PraticaTema.stato.in_([StatoTema.confermato, StatoTema.proposto]))
            .order_by(Tema.ordine, Tema.codice)):
        if stato == StatoTema.confermato:
            temi[pid].append(nome)
        elif pid in storiche:
            proposti[pid].append(nome)
    valutazioni = {v.pratica_id: v for v in db.execute(select(Valutazione).where(Valutazione.pratica_id.in_(ids))).scalars()}
    ap = vista_analisi_principale
    proposte, incerte = {}, set()
    for pid, incerta, proposta in db.execute(
            select(ap.c.pratica_id, ap.c.lettura_incerta, RisultatoMotore.proposta)
            .join(RisultatoMotore, RisultatoMotore.id == ap.c.risultato_id).where(ap.c.pratica_id.in_(ids))):
        proposte[pid] = PropostaRiga(esito=proposta.get("esito"), urgenza=proposta.get("urgenza"))
        if incerta:
            incerte.add(pid)
    disaccordi = disaccordo_per(db, ids)

    # collegate (pratiche distinte): manuali attivi, stesso protocollo, collegamenti tra documenti
    altre: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for da, a in db.execute(select(Collegamento.pratica_da_id, Collegamento.pratica_a_id).where(
            Collegamento.rimosso_il.is_(None),
            or_(Collegamento.pratica_da_id.in_(ids), Collegamento.pratica_a_id.in_(ids)))):
        altre[da].add(a)
        altre[a].add(da)
    protocolli = {p.chiave_protocollo for p in pratiche if p.chiave_protocollo}
    if protocolli:
        per_chiave: dict[str, set[uuid.UUID]] = defaultdict(set)
        for pid, chiave in db.execute(select(Pratica.id, Pratica.chiave_protocollo).where(
                Pratica.chiave_protocollo.in_(protocolli), Pratica.unita_in_id.is_(None))):
            per_chiave[chiave].add(pid)
        for p in pratiche:
            if p.chiave_protocollo:
                altre[p.id] |= per_chiave[p.chiave_protocollo]
    for pid, altra in db.execute(select(vcp.c.pratica_id, vcp.c.altra_pratica_id).where(
            vcp.c.pratica_id.in_(ids), vcp.c.stato.in_(["automatico", "proposto", "confermato"]))):
        altre[pid].add(altra)

    out = []
    for p in pratiche:
        v = valutazioni.get(p.id)
        riga = PraticaRiga.model_validate(p)
        riga.temi = temi.get(p.id, [])
        riga.temi_proposti = proposti.get(p.id, [])
        riga.valutazione = EsitoRiga(esito=v.esito, urgenza=v.urgenza, origine=v.origine, compilata=v.compilata) if v else None
        riga.proposta = proposte.get(p.id)
        riga.lettura_incerta = p.id in incerte
        riga.disaccordo = disaccordi.get(p.id, [])
        riga.n_collegate = len(altre[p.id] - {p.id})
        out.append(riga)
    return out
