"""Importazione in blocco da cartella (piano 5.2), comando sulla macchina:

    python -m api.importa cartella <sottocartella> [--prova]
    python -m api.importa stato

`<sottocartella>` è relativa alla radice ESPOSTI_IMPORT_RADICE (montata in sola lettura, es. /import):
niente percorsi assoluti, `..` o link simbolici. Il comando scorre la cartella in questo processo (un lotto alla
volta: se un altro lotto è in lavorazione, il nuovo resta in coda e lo prende il worker). Se per la stessa
cartella c'è un lotto interrotto o in errore, lo riprende: i file già importati si saltano (impronta sha256).
Le analisi le fa il worker, un documento alla volta; a lotto analizzato il worker ricalcola i collegamenti.

`--prova` mostra solo i conteggi (nessun documento, nessuna analisi). In uscita e nel registro solo numeri:
mai nomi di file, protocolli o contenuti.
"""
import argparse
import json

from sqlalchemy import select

from .archivio import get_archivio
from .config import get_settings
from .db import get_sessionmaker
from .enums import StatoImportazione as SI
from .importazione import ErroreCartella, conteggi_pubblici, analisi_del_lotto, crea_lotto, esegui_lotto, radice, riprendi_lotto
from .models import Importazione


def _stampa(lotto: Importazione, analisi: dict | None = None) -> None:
    print(f"Lotto {lotto.id} — stato: {lotto.stato.value}{' (prova)' if lotto.prova else ''}")
    print(json.dumps({"conteggi": conteggi_pubblici(lotto.conteggi), **({"analisi": analisi} if analisi else {})},
                     ensure_ascii=False, indent=2))


def cartella(rel: str, prova: bool) -> int:
    if radice() is None:
        print("Importazione non configurata: imposta ESPOSTI_IMPORT_RADICE (cartella montata in sola lettura).")
        return 2
    with get_sessionmaker()() as db:
        lotto = None
        if not prova:
            lotto = db.execute(select(Importazione).where(
                Importazione.cartella == rel, Importazione.prova.is_(False),
                Importazione.stato.in_([SI.in_coda, SI.in_corso, SI.errore]))
                .order_by(Importazione.avviata_il.desc()).limit(1)).scalar_one_or_none()
        try:
            if lotto is not None:
                print("Riprendo il lotto non concluso per questa cartella.")
                riprendi_lotto(db, lotto, None)
            else:
                lotto = crea_lotto(db, cartella=rel, prova=prova, utente_id=None)
        except ErroreCartella as e:
            print(f"Cartella non utilizzabile ({e.codice}).")
            return 2
        db.commit()
        lotto_id = lotto.id
    if esegui_lotto(lotto_id, get_archivio()) is None:
        print("Un altro lotto è in lavorazione: questo resta in coda e lo prenderà il worker.")
    with get_sessionmaker()() as db:
        lotto = db.get(Importazione, lotto_id)
        _stampa(lotto, None if lotto.prova else analisi_del_lotto(db, lotto.id))
        if lotto.stato == SI.in_analisi:
            print("Documenti in coda per il motore: il worker li analizza uno alla volta e, alla fine, "
                  "ricalcola i collegamenti (python -m api.importa stato per seguirlo).")
        return 1 if lotto.stato == SI.errore else 0


def stato() -> int:
    with get_sessionmaker()() as db:
        lotti = db.execute(select(Importazione).order_by(Importazione.avviata_il.desc()).limit(10)).scalars().all()
        if not lotti:
            print("Nessun lotto.")
        for lotto in lotti:
            _stampa(lotto, None if lotto.prova else analisi_del_lotto(db, lotto.id))
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Importazione in blocco di documenti storici (solo conteggi in uscita)")
    sotto = ap.add_subparsers(dest="comando", required=True)
    c = sotto.add_parser("cartella", help="importa una sottocartella della radice delle importazioni")
    c.add_argument("percorso", help="sottocartella relativa alla radice (es. lotto1)")
    c.add_argument("--prova", action="store_true", help="solo conteggi: nessun documento, nessuna analisi")
    sotto.add_parser("stato", help="ultimi lotti, con conteggi e analisi")
    args = ap.parse_args()
    get_settings()
    raise SystemExit(cartella(args.percorso, args.prova) if args.comando == "cartella" else stato())


if __name__ == "__main__":
    main()
