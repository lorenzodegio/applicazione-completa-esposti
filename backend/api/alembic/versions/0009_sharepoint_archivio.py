"""SharePoint come archivio di riferimento: posizione dei documenti, elementi esaminati, canale `sharepoint`

- `documento.area_archivio` e `documento.cartella_archivio`: dove sta il file su SharePoint («lavoro» o «archivio»,
  cartella = numero della pratica). Vuoti per i documenti dell'archivio locale;
- `sharepoint_elemento`: file di SharePoint già esaminati dalla scansione (identificativo, etag, esito, impronta):
  non si riscaricano finché non cambiano. Nessun nome di file;
- canale `sharepoint` (pratica nata da un file messo direttamente nella cartella «Lavoro»).

Il downgrade riporta le pratiche del canale `sharepoint` a `import_cartella`; le pratiche e i documenti restano.

Revision ID: 0009
Revises: 0008
"""
import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

CANALI_PRIMA = ("caricamento_manuale", "import_cartella", "importazione_storica")
CANALI_DOPO = (*CANALI_PRIMA, "sharepoint")


def _vincolo_canale(valori) -> None:
    """Il CHECK del canale si sostituisce cercandolo per contenuto (come nella 0008)."""
    conn = op.get_bind()
    nomi = conn.execute(sa.text(
        "SELECT conname FROM pg_constraint WHERE conrelid = 'pratica'::regclass AND contype = 'c' "
        "AND pg_get_constraintdef(oid) LIKE '%canale%'")).scalars().all()
    for nome in nomi:
        op.execute(f'ALTER TABLE pratica DROP CONSTRAINT "{nome}"')
    elenco = ", ".join(f"'{v}'" for v in valori)
    op.execute(f"ALTER TABLE pratica ADD CONSTRAINT canale CHECK (canale IN ({elenco}))")


def upgrade() -> None:
    _vincolo_canale(CANALI_DOPO)
    op.add_column("documento", sa.Column("area_archivio", sa.String(16), nullable=True))
    op.add_column("documento", sa.Column("cartella_archivio", sa.String(200), nullable=True))
    op.create_table(
        "sharepoint_elemento",
        sa.Column("id_archivio", sa.Text, primary_key=True),
        sa.Column("etag", sa.Text, nullable=False),
        sa.Column("esito", sa.String(16), nullable=False),
        sa.Column("sha256", sa.String(64)),
        sa.Column("esaminato_il", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("sharepoint_elemento")
    op.drop_column("documento", "cartella_archivio")
    op.drop_column("documento", "area_archivio")
    op.execute("UPDATE pratica SET canale = 'import_cartella' WHERE canale = 'sharepoint'")
    _vincolo_canale(CANALI_PRIMA)
