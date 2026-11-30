"""Importazione in blocco (pagina di Amministrazione) e collegamenti tra documenti.

L'amministratore lancia e segue i lotti: vede solo cartelle (relative alla radice) e conteggi, mai pratiche,
nomi di file o contenuti. Nessun percorso libero arriva dal browser: la cartella deve essere una di quelle che
il server stesso elenca. Il lavoro lungo lo fa il worker; qui si crea solo il lotto.

Smistatore e operatore confermano o rimuovono i collegamenti tra documenti delle pratiche che vedono.
"""
import datetime as dt
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..collegamenti import id_visibili
from ..collegamenti_documenti import BLOCCO_RICALCOLO, ricalcola
from ..db import get_db
from ..deps import smistatore_o_operatore, solo_amministratore
from ..enums import StatoCollegamentoDoc as SC, StatoImportazione as SI
from ..importazione import ErroreCartella, conteggi_pubblici, analisi_del_lotto, crea_lotto, elenca_cartelle, radice, riprendi_lotto
from ..models import CollegamentoDocumento, Documento, Importazione, Utente
from ..permessi import carica_pratica
from ..registro import registra
from ..schemas import (
    CartellaImportOut, CollegamentoDocumentoOut, ImportazioneIn, ImportazioneOut, ImportazioniOut, RicalcoloOut,
)

router = APIRouter(tags=["importazioni"])

MESSAGGI = {
    "importazione_non_configurata": "Importazione non configurata: manca la cartella radice sulla macchina",
    "cartella_non_valida": "Cartella non ammessa",
    "cartella_non_trovata": "Cartella non trovata",
}


def _out(db: Session, lotto: Importazione) -> ImportazioneOut:
    out = ImportazioneOut.model_validate(lotto)
    out.conteggi = conteggi_pubblici(lotto.conteggi)   # senza le chiavi interne della ripresa
    out.analisi = analisi_del_lotto(db, lotto.id) if not lotto.prova else {}
    return out


@router.get("/importazioni", response_model=ImportazioniOut)
def elenco(_: Utente = Depends(solo_amministratore), db: Session = Depends(get_db)) -> ImportazioniOut:
    lotti = db.execute(select(Importazione).where(Importazione.tipo == "cartella")
                       .order_by(Importazione.avviata_il.desc(), Importazione.id).limit(20)).scalars().all()
    return ImportazioniOut(configurata=radice() is not None,
                           cartelle=[CartellaImportOut(**c) for c in elenca_cartelle()],
                           lotti=[_out(db, x) for x in lotti])


@router.post("/importazioni", response_model=ImportazioneOut, status_code=202)
def avvia(dati: ImportazioneIn, admin: Utente = Depends(solo_amministratore),
          db: Session = Depends(get_db)) -> ImportazioneOut:
    """Solo una cartella tra quelle elencate dal server; il lotto lo scorre il worker."""
    if radice() is None:
        raise HTTPException(409, MESSAGGI["importazione_non_configurata"])
    if dati.cartella not in {c["cartella"] for c in elenca_cartelle()}:
        raise HTTPException(422, MESSAGGI["cartella_non_valida"])
    aperto = db.execute(select(Importazione.id).where(
        Importazione.cartella == dati.cartella, Importazione.prova.is_(False),
        Importazione.stato.in_([SI.in_coda, SI.in_corso])).limit(1)).first()
    if aperto and not dati.prova:
        raise HTTPException(409, "Per questa cartella c'è già un lotto in corso")
    try:
        lotto = crea_lotto(db, cartella=dati.cartella, prova=dati.prova, utente_id=admin.id)
    except ErroreCartella as e:
        raise HTTPException(422, MESSAGGI.get(e.codice, "Cartella non ammessa"))
    db.commit()
    return _out(db, lotto)


@router.get("/importazioni/{lotto_id}", response_model=ImportazioneOut)
def dettaglio(lotto_id: uuid.UUID, _: Utente = Depends(solo_amministratore),
              db: Session = Depends(get_db)) -> ImportazioneOut:
    lotto = db.get(Importazione, lotto_id)
    if lotto is None:
        raise HTTPException(404, "Lotto non trovato")
    return _out(db, lotto)


@router.post("/importazioni/{lotto_id}/riprendi", response_model=ImportazioneOut)
def riprendi(lotto_id: uuid.UUID, admin: Utente = Depends(solo_amministratore),
             db: Session = Depends(get_db)) -> ImportazioneOut:
    """Un lotto andato in errore torna in coda: riparte dalla stessa cartella, i file già importati si saltano."""
    lotto = db.execute(select(Importazione).where(Importazione.id == lotto_id).with_for_update()).scalar_one_or_none()
    if lotto is None:
        raise HTTPException(404, "Lotto non trovato")
    if lotto.stato != SI.errore:
        raise HTTPException(409, "Si riprende solo un lotto in errore (uno interrotto lo riprende il worker)")
    riprendi_lotto(db, lotto, admin.id)
    db.commit()
    return _out(db, lotto)


@router.post("/collegamenti-documenti/ricalcola", response_model=RicalcoloOut)
def ricalcola_collegamenti(admin: Utente = Depends(solo_amministratore), db: Session = Depends(get_db)) -> RicalcoloOut:
    """Ricalcolo a mano su tutto l'archivio (idempotente): solo conteggi in risposta."""
    esito = ricalcola(db, utente_id=admin.id, motivo="manuale")
    db.commit()
    return RicalcoloOut(conteggi=esito.conteggi())


# --- decisioni delle persone sui collegamenti tra documenti -------------------------------------------

def _carica(db: Session, utente: Utente, collegamento_id: uuid.UUID, *, entrambe: bool) -> CollegamentoDocumento:
    # prima il lock del ricalcolo, poi le righe: lo stesso ordine del ricalcolo (niente stallo)
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": BLOCCO_RICALCOLO})
    c = db.execute(select(CollegamentoDocumento).where(CollegamentoDocumento.id == collegamento_id)
                   .with_for_update()).scalar_one_or_none()
    if c is None:
        raise HTTPException(404, "Collegamento non trovato")
    pratiche = [db.get(Documento, c.documento_a_id).pratica_id, db.get(Documento, c.documento_b_id).pratica_id]
    visibili = id_visibili(db, utente, pratiche)
    if (entrambe and not set(pratiche) <= visibili) or not visibili:
        raise HTTPException(404, "Collegamento non trovato")
    return c


def _registra(db: Session, utente: Utente, c: CollegamentoDocumento, azione: str, prima: str) -> None:
    pratiche = {db.get(Documento, c.documento_a_id).pratica_id, db.get(Documento, c.documento_b_id).pratica_id}
    for pid in sorted(pratiche):
        registra(db, utente_id=utente.id, azione=azione, oggetto_tipo="collegamento_documento", oggetto_id=c.id,
                 pratica_id=pid, dettagli={"tipo": c.tipo.value, "prima": prima, "dopo": c.stato.value})


@router.post("/collegamenti-documenti/{collegamento_id}/conferma", response_model=CollegamentoDocumentoOut)
def conferma(collegamento_id: uuid.UUID, utente: Utente = Depends(smistatore_o_operatore),
             db: Session = Depends(get_db)) -> CollegamentoDocumento:
    """La persona conferma: il collegamento conta per le pratiche e il ricalcolo non lo toccherà più.
    Se entrambe le pratiche sono storiche, il ricalcolo che segue le unisce."""
    c = _carica(db, utente, collegamento_id, entrambe=True)
    if c.stato == SC.confermato:
        raise HTTPException(409, "Collegamento già confermato")
    prima = c.stato.value
    c.stato, c.deciso_da, c.deciso_il = SC.confermato, utente.id, dt.datetime.now(dt.timezone.utc)
    _registra(db, utente, c, "collegamento_documento.conferma", prima)
    db.flush()
    ricalcola(db, utente_id=utente.id, motivo="conferma")
    db.commit()
    return c


@router.post("/collegamenti-documenti/{collegamento_id}/rimuovi", response_model=CollegamentoDocumentoOut)
def rimuovi(collegamento_id: uuid.UUID, utente: Utente = Depends(smistatore_o_operatore),
            db: Session = Depends(get_db)) -> CollegamentoDocumento:
    """La persona lo esclude: non conta più e il ricalcolo non lo ricrea. I documenti già uniti non si spostano."""
    c = _carica(db, utente, collegamento_id, entrambe=False)
    if c.stato == SC.rimosso:
        raise HTTPException(409, "Collegamento già rimosso")
    prima = c.stato.value
    c.stato, c.deciso_da, c.deciso_il = SC.rimosso, utente.id, dt.datetime.now(dt.timezone.utc)
    _registra(db, utente, c, "collegamento_documento.rimuovi", prima)
    db.commit()
    return c
