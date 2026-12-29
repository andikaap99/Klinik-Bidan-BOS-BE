"""tambah llm_summaries

Revision ID: ba66552ac807
Revises: b9315e9ffdac
Create Date: 2026-12-29 16:59:08.121919

"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'ba66552ac807'
down_revision: str | Sequence[str] | None = 'b9315e9ffdac'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Hasil ringkasan dashboard dari LLM (atau fallback), satu batch per run."""
    op.create_table(
        "llm_summaries",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("sumber", sa.Text(), nullable=False),
        sa.Column("model", sa.Text()),
        sa.Column(
            "narasi",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "generated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("scope IN ('prediksi', 'profil')", name="llm_summaries_scope_chk"),
        sa.CheckConstraint(
            "sumber IN ('llm', 'fallback')", name="llm_summaries_sumber_chk"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(narasi) = 'object'", name="llm_summaries_narasi_obj"
        ),
    )
    op.create_index(
        "llm_summaries_scope_gen_idx",
        "llm_summaries",
        ["scope", sa.text("generated_at DESC")],
    )


def downgrade() -> None:
    """Hapus tabel ringkasan LLM."""
    op.drop_index("llm_summaries_scope_gen_idx", table_name="llm_summaries")
    op.drop_table("llm_summaries")
