"""Prima messa in servizio: crea gli uffici (VET, IGP) e il primo amministratore.

Si lancia UNA volta, da install.ps1, in una finestra PowerShell dell'operatore (chiede la password).
Se nel database ci sono gia' utenti non fa nulla. Gli altri utenti si creano poi dall'interfaccia
(menu Utenti dell'amministratore). La password non viene mai stampata ne' salvata in chiaro.
"""
import getpass
import sys

from sqlalchemy import func, select

from api.db import get_sessionmaker
from api.enums import Provider, Ruolo
from api.models import Ufficio, Utente
from api.registro import registra
from api.security import hash_password

UFFICI = [("VET", "Medicina Veterinaria"), ("IGP", "Igiene pubblica")]


def main() -> int:
    with get_sessionmaker()() as db:
        if db.execute(select(func.count()).select_from(Utente)).scalar_one() > 0:
            print("Ci sono gia' utenti nel database: non creo nulla.")
            return 0
        print("Primo accesso: creazione del primo amministratore.")
        username = input("Nome utente dell'amministratore [admin]: ").strip() or "admin"
        nome = input("Nome e cognome: ").strip()
        if len(username) < 3 or not nome:
            print("Nome utente (almeno 3 caratteri) e nome e cognome sono obbligatori.")
            return 1
        while True:
            pw = getpass.getpass("Password (almeno 10 caratteri): ")
            if len(pw) < 10:
                print("Servono almeno 10 caratteri.")
                continue
            if pw != getpass.getpass("Ripeti la password: "):
                print("Le password non coincidono.")
                continue
            break
        for codice, nome_uff in UFFICI:
            if not db.execute(select(Ufficio).where(Ufficio.codice == codice)).scalar_one_or_none():
                u = Ufficio(codice=codice, nome=nome_uff)
                db.add(u)
                db.flush()
                registra(db, utente_id=None, azione="ufficio.crea", oggetto_tipo="ufficio", oggetto_id=u.id,
                         dettagli={"origine": "crea-primo-accesso"})
        admin = Utente(username=username, nome_visualizzato=nome, ruolo=Ruolo.amministratore,
                       password_hash=hash_password(pw), provider=Provider.locale)
        db.add(admin)
        db.flush()
        registra(db, utente_id=None, azione="utente.crea", oggetto_tipo="utente", oggetto_id=admin.id,
                 dettagli={"origine": "crea-primo-accesso", "ruolo": "amministratore"})
        db.commit()
        print(f"Creati gli uffici {', '.join(c for c, _ in UFFICI)} e l'amministratore '{username}'.")
        print("Accedi all'applicazione e crea gli altri utenti dal menu Utenti.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
