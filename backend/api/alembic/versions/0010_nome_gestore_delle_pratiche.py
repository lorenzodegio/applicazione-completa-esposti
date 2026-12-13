"""Aggiorna il nominativo visualizzato dell'account gestore delle pratiche.

Revision ID: 0010
Revises: 0009
"""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE utente "
            "SET nome_visualizzato = 'Sara Gestore' "
            "WHERE username = 'gestore_delle_pratiche' "
            "AND nome_visualizzato IN ("
            "'Sara Smistatrice', 'Sara Smistatrice (sintetica)')"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE utente "
            "SET nome_visualizzato = 'Sara Smistatrice (sintetica)' "
            "WHERE username = 'gestore_delle_pratiche' "
            "AND nome_visualizzato = 'Sara Gestore'"
        )
    )
