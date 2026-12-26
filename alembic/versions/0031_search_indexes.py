"""Colunas normalizadas de número/complemento e índices trigram para busca.

A busca agora separa rua, número, complemento e CEP de texto livre, compara por
tokens e tolera erros de digitação. Para evitar varredura completa em meio
milhão de quitações:
- `street_number_key` indexa o número normalizado (sem zeros à esquerda/espaço).
- `complement_search` normaliza o complemento ("apto 402" -> "apt 402").
- `street_search` é atualizado para as novas expansões de títulos (Dr., Prof.,
  Pe., N. S.) apenas nas ruas cujo valor mudou.
- Em PostgreSQL, `pg_trgm` com índice GIN acelera `LIKE '%token%'` e buscas por
  similaridade em `transactions`, `portal_buildings` e `market_comparables`.

Revision ID: 0031_search_indexes
Revises: 0030_itbi_condominium_matches
"""

import logging

import sqlalchemy as sa
from alembic import op
from sqlalchemy.exc import SQLAlchemyError

from app.domain.complement import complement_search_text
from app.domain.slugs import street_number_key, street_search_text

logger = logging.getLogger(__name__)

revision = "0031_search_indexes"
down_revision = "0030_itbi_condominium_matches"
branch_labels = None
depends_on = None

INSERT_CHUNK = 1_000


def _backfill_via_map(
    conn: sa.Connection,
    *,
    temp_table: str,
    src_col: str,
    dst_col: str,
    src_len: int,
    dst_len: int,
    rows: list[dict[str, str | None]],
) -> None:
    if not rows:
        return
    mapa = op.create_table(
        temp_table,
        sa.Column("src", sa.String(length=src_len), primary_key=True),
        sa.Column("dst", sa.String(length=dst_len), nullable=True),
    )
    for start in range(0, len(rows), INSERT_CHUNK):
        conn.execute(mapa.insert(), rows[start : start + INSERT_CHUNK])

    conn.execute(
        sa.text(
            f"UPDATE transactions SET {dst_col} = ("
            f"  SELECT dst FROM {temp_table} m WHERE m.src = transactions.{src_col}"
            f") WHERE {src_col} IN (SELECT src FROM {temp_table})"
        )
    )
    op.drop_table(temp_table)


def upgrade() -> None:
    op.add_column(
        "transactions",
        sa.Column("street_number_key", sa.String(length=30), nullable=True),
    )
    op.add_column(
        "transactions",
        sa.Column("complement_search", sa.String(length=120), nullable=True),
    )

    conn = op.get_bind()

    # 1. Atualiza `street_search` só nas ruas que ganharam nova normalização.
    street_rows = [
        {"src": street, "dst": novo}
        for street, atual in conn.execute(
            sa.text("SELECT DISTINCT street, street_search FROM transactions WHERE street IS NOT NULL")
        )
        if (novo := street_search_text(street)) != atual
    ]
    # Dedup por `src` caso a mesma rua tenha tido dois `street_search` diferentes.
    unique_streets = list({row["src"]: row for row in street_rows}.values())
    _backfill_via_map(
        conn,
        temp_table="_search_street_map",
        src_col="street",
        dst_col="street_search",
        src_len=300,
        dst_len=300,
        rows=unique_streets,
    )

    # 2. Preenche `street_number_key` por valores distintos de `street_number`.
    number_rows = [
        {"src": num, "dst": street_number_key(num)}
        for (num,) in conn.execute(
            sa.text("SELECT DISTINCT street_number FROM transactions WHERE street_number IS NOT NULL")
        )
        if num
    ]
    _backfill_via_map(
        conn,
        temp_table="_search_number_map",
        src_col="street_number",
        dst_col="street_number_key",
        src_len=20,
        dst_len=30,
        rows=number_rows,
    )

    # 3. Preenche `complement_search` por valores distintos de `complement`.
    comp_rows = [
        {"src": comp, "dst": complement_search_text(comp)}
        for (comp,) in conn.execute(
            sa.text("SELECT DISTINCT complement FROM transactions WHERE complement IS NOT NULL")
        )
        if comp
    ]
    _backfill_via_map(
        conn,
        temp_table="_search_complement_map",
        src_col="complement",
        dst_col="complement_search",
        src_len=100,
        dst_len=120,
        rows=comp_rows,
    )

    op.create_index(
        "ix_transactions_street_number_key", "transactions", ["street_number_key"]
    )
    op.create_index(
        "ix_transactions_city_street_number_key",
        "transactions",
        ["city", "street_number_key"],
    )
    op.create_index("ix_transactions_postal_code", "transactions", ["postal_code"])

    if conn.dialect.name == "postgresql":
        try:
            with conn.begin_nested():
                conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
                conn.execute(
                    sa.text(
                        "CREATE INDEX IF NOT EXISTS ix_transactions_street_search_trgm "
                        "ON transactions USING gin (street_search gin_trgm_ops)"
                    )
                )
                conn.execute(
                    sa.text(
                        "CREATE INDEX IF NOT EXISTS ix_portal_buildings_street_key_trgm "
                        "ON portal_buildings USING gin (street_key gin_trgm_ops)"
                    )
                )
                conn.execute(
                    sa.text(
                        "CREATE INDEX IF NOT EXISTS ix_market_comparables_rua_norm_trgm "
                        "ON market_comparables USING gin (rua_normalizada gin_trgm_ops)"
                    )
                )
        except SQLAlchemyError as exc:
            logger.warning(
                "Não foi possível habilitar pg_trgm / índices GIN (seguindo sem trigram): %s",
                exc,
            )


def downgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        conn.execute(sa.text("DROP INDEX IF EXISTS ix_market_comparables_rua_norm_trgm"))
        conn.execute(sa.text("DROP INDEX IF EXISTS ix_portal_buildings_street_key_trgm"))
        conn.execute(sa.text("DROP INDEX IF EXISTS ix_transactions_street_search_trgm"))

    op.drop_index("ix_transactions_postal_code", table_name="transactions")
    op.drop_index("ix_transactions_city_street_number_key", table_name="transactions")
    op.drop_index("ix_transactions_street_number_key", table_name="transactions")
    op.drop_column("transactions", "complement_search")
    op.drop_column("transactions", "street_number_key")
