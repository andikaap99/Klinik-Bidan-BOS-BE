"""tambah obat pada medical_records

Revision ID: b9315e9ffdac
Revises: e96eb8ab7d6c
Create Date: 2026-12-29 15:54:29.996295

"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'b9315e9ffdac'
down_revision: str | Sequence[str] | None = 'e96eb8ab7d6c'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Daftar obat yang diketik bidan (array JSONB nama obat)."""
    op.add_column(
        "medical_records",
        sa.Column(
            "obat",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )
    op.create_check_constraint(
        "mr_obat_arr", "medical_records", "jsonb_typeof(obat) = 'array'"
    )


def downgrade() -> None:
    """Hapus daftar obat."""
    # Nama constraint mengikuti naming convention (prefix ck_<tabel>_)
    op.drop_constraint(
        "ck_medical_records_mr_obat_arr", "medical_records", type_="check"
    )
    op.drop_column("medical_records", "obat")
