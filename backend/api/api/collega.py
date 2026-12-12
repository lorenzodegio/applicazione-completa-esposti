"""Ricalcolo dei collegamenti tra documenti su tutto l'archivio: python -m api.collega

Idempotente: rilanciato senza novità non cambia nulla. Unisce i documenti solo tra pratiche storiche; i
collegamenti confermati o rimossi da una persona non si toccano. In uscita e nel registro solo conteggi.
"""
import json

from .collegamenti_documenti import ricalcola
from .db import get_sessionmaker


def main() -> None:
    with get_sessionmaker()() as db:
        esito = ricalcola(db, motivo="comando")
        db.commit()
    print(json.dumps(esito.conteggi(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
