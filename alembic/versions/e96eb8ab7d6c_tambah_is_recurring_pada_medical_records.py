"""tambah is_recurring pada medical_records

Revision ID: e96eb8ab7d6c
Revises: dfc4c98955cf
Create Date: 2026-12-29 15:44:41.538045

"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e96eb8ab7d6c'
down_revision: str | Sequence[str] | None = 'dfc4c98955cf'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Tambah penanda pasien berulang (jadwal kontrol)."""
    op.add_column(
        "medical_records",
        sa.Column(
            "is_recurring",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    """Hapus penanda pasien berulang."""
    op.drop_column("medical_records", "is_recurring")
