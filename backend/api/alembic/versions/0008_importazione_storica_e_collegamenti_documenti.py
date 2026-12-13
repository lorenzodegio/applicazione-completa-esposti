"""importazione in blocco, pratiche storiche, protocolli e collegamenti tra documenti (contratto 1.3)

- canale `importazione_storica`; `pratica.unita_in_id` (pratica svuotata dal ricalcolo dei collegamenti);
- `importazione` (lotti: conteggi in jsonb, mai nomi di file, protocolli o contenuti);
- `documento.importazione_id`, indice su `documento.sha256` (doppioni);
- `protocollo_documento` (protocolli propri e richiamati di ogni documento);
- `collegamento_documento` (automatico / proposto / confermato / rimosso) e la vista
  `collegamento_documento_pratiche` (le stesse coppie viste tra pratiche diverse, nei due versi);
- tipo di documento `verbale_sopralluogo`; tipi di collegamento per i collegamenti tra documenti.

Il downgrade cancella lotti, protocolli e collegamenti tra documenti e riporta le pratiche storiche al
canale `import_cartella` (le pratiche e i documenti restano; le pratiche svuotate tornano visibili).

Revision ID: 0008
Revises: 0007
"""
import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

CANALI_PRIMA = ("caricamento_manuale", "import_cartella")
CANALI_DOPO = (*CANALI_PRIMA, "importazione_storica")
TIPI_COLLEGAMENTO = [
    ("DOC_PROTOCOLLO", "Stesso protocollo (documenti)"),
    ("DOC_ANNO_DEDOTTO", "Stesso numero di protocollo, anno dedotto"),
    ("DOC_STESSO_LUOGO", "Stesso luogo"),
]


def _enum(nome, *valori):
    return sa.Enum(*valori, name=nome, native_enum=False, length=32, create_constraint=True)


def _vincolo_canale(valori) -> None:
    """Il CHECK del canale (creato dall'Enum della 0001) si sostituisce cercandolo per contenuto."""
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
    op.add_column("pratica", sa.Column("unita_in_id", sa.Uuid, sa.ForeignKey("pratica.id"), nullable=True))
    op.create_index("ix_pratica_unita_in_id", "pratica", ["unita_in_id"])

    op.create_table(
        "importazione",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("tipo", sa.String(32), nullable=False),
        sa.Column("cartella", sa.Text),
        sa.Column("prova", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("stato", _enum("stato_importazione", "in_coda", "in_corso", "in_analisi", "concluso", "errore"),
                  nullable=False),
        sa.Column("avviata_da", sa.Uuid, sa.ForeignKey("utente.id")),
        sa.Column("avviata_il", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("iniziata_il", sa.DateTime(timezone=True)),
        sa.Column("conclusa_il", sa.DateTime(timezone=True)),
        sa.Column("aggiornata_il", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("conteggi", JSONB, nullable=False, server_default="{}"),
        sa.Column("esito", sa.String(64)),
    )
    op.create_index("ix_importazione_stato", "importazione", ["stato"])

    op.add_column("documento", sa.Column("importazione_id", sa.Uuid, sa.ForeignKey("importazione.id"), nullable=True))
    op.create_index("ix_documento_importazione_id", "documento", ["importazione_id"])
    op.create_index("ix_documento_sha256", "documento", ["sha256"])

    op.create_table(
        "protocollo_documento",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("documento_id", sa.Uuid, sa.ForeignKey("documento.id"), nullable=False),
        sa.Column("risultato_id", sa.Uuid, sa.ForeignKey("risultato_motore.id"), nullable=False),
        sa.Column("numero", sa.String(7), nullable=False),
        sa.Column("anno", sa.Integer),
        sa.Column("anno_dedotto", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("data", sa.Date),
        sa.Column("ruolo", sa.String(16), nullable=False),
        sa.Column("fonte", sa.String(16), nullable=False),
        sa.Column("frase", sa.Text, nullable=False),
        sa.Column("pagina", sa.Integer, nullable=False),
        sa.CheckConstraint("ruolo IN ('proprio', 'richiamato')", name="ck_protocollo_documento_ruolo"),
    )
    op.create_index("ix_protocollo_documento_documento_id", "protocollo_documento", ["documento_id"])
    op.create_index("ix_protocollo_documento_numero", "protocollo_documento", ["numero"])

    op.create_table(
        "collegamento_documento",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("documento_a_id", sa.Uuid, sa.ForeignKey("documento.id"), nullable=False),
        sa.Column("documento_b_id", sa.Uuid, sa.ForeignKey("documento.id"), nullable=False),
        sa.Column("tipo", _enum("tipo_collegamento_doc", "protocollo", "protocollo_anno_dedotto", "stesso_luogo"),
                  nullable=False),
        sa.Column("stato", _enum("stato_collegamento_doc", "automatico", "proposto", "confermato", "rimosso"),
                  nullable=False),
        sa.Column("motivo", sa.String(32)),
        sa.Column("creato_il", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("creato_da", sa.Uuid, sa.ForeignKey("utente.id")),
        sa.Column("deciso_da", sa.Uuid, sa.ForeignKey("utente.id")),
        sa.Column("deciso_il", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("documento_a_id", "documento_b_id", "tipo", name="uq_collegamento_documento"),
        sa.CheckConstraint("documento_a_id < documento_b_id", name="ck_collegamento_documento_ordine"),
    )
    op.create_index("ix_collegamento_documento_documento_a_id", "collegamento_documento", ["documento_a_id"])
    op.create_index("ix_collegamento_documento_documento_b_id", "collegamento_documento", ["documento_b_id"])
    op.create_index("ix_collegamento_documento_stato", "collegamento_documento", ["stato"])

    # Le stesse coppie viste dalle pratiche (solo pratiche diverse), nei due versi.
    op.execute("""
        CREATE VIEW collegamento_documento_pratiche AS
        SELECT c.id AS collegamento_id, c.tipo, c.stato, da.pratica_id, db.pratica_id AS altra_pratica_id,
               c.documento_a_id AS documento_id, c.documento_b_id AS altro_documento_id
        FROM collegamento_documento c
        JOIN documento da ON da.id = c.documento_a_id
        JOIN documento db ON db.id = c.documento_b_id
        WHERE da.pratica_id <> db.pratica_id
        UNION ALL
        SELECT c.id, c.tipo, c.stato, db.pratica_id, da.pratica_id, c.documento_b_id, c.documento_a_id
        FROM collegamento_documento c
        JOIN documento da ON da.id = c.documento_a_id
        JOIN documento db ON db.id = c.documento_b_id
        WHERE da.pratica_id <> db.pratica_id
    """)

    # Vocabolario 1.3: verbale_sopralluogo prima di «altro».
    op.execute("UPDATE voce_vocabolario SET ordine = ordine + 1 "
               "WHERE vocabolario = 'tipo_documento' AND codice = 'altro' AND elenco = 'attuale'")
    voce = sa.table("voce_vocabolario", sa.column("id", sa.Uuid), sa.column("vocabolario", sa.String),
                    sa.column("codice", sa.String), sa.column("etichetta", sa.String), sa.column("ordine", sa.Integer),
                    sa.column("attivo", sa.Boolean), sa.column("elenco", sa.String), sa.column("converte_in", sa.String))
    op.bulk_insert(voce, [dict(id=uuid.uuid4(), vocabolario="tipo_documento", codice="verbale_sopralluogo",
                               etichetta="verbale_sopralluogo", ordine=6, attivo=True, elenco="attuale",
                               converte_in=None)])
    tipi = sa.table("tipo_collegamento", sa.column("id", sa.Uuid), sa.column("codice", sa.String),
                    sa.column("etichetta", sa.String), sa.column("etichetta_inversa", sa.String),
                    sa.column("manuale", sa.Boolean))
    op.bulk_insert(tipi, [dict(id=uuid.uuid4(), codice=c, etichetta=e, etichetta_inversa=None, manuale=False)
                          for c, e in TIPI_COLLEGAMENTO])


def downgrade() -> None:
    codici = ", ".join(f"'{c}'" for c, _ in TIPI_COLLEGAMENTO)
    op.execute(f"DELETE FROM tipo_collegamento WHERE codice IN ({codici})")
    op.execute("DELETE FROM voce_vocabolario WHERE vocabolario = 'tipo_documento' AND codice = 'verbale_sopralluogo'")
    op.execute("UPDATE voce_vocabolario SET ordine = ordine - 1 "
               "WHERE vocabolario = 'tipo_documento' AND codice = 'altro' AND elenco = 'attuale'")
    op.execute("DROP VIEW collegamento_documento_pratiche")
    op.drop_table("collegamento_documento")
    op.drop_table("protocollo_documento")
    op.drop_index("ix_documento_sha256", table_name="documento")
    op.drop_index("ix_documento_importazione_id", table_name="documento")
    op.drop_column("documento", "importazione_id")
    op.drop_index("ix_importazione_stato", table_name="importazione")
    op.drop_table("importazione")
    op.drop_index("ix_pratica_unita_in_id", table_name="pratica")
    op.drop_column("pratica", "unita_in_id")
    op.execute("UPDATE pratica SET canale = 'import_cartella' WHERE canale = 'importazione_storica'")
    _vincolo_canale(CANALI_PRIMA)
