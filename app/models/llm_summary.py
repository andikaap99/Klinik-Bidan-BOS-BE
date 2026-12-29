from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class LlmSummary(Base):
    """Hasil ringkasan dashboard dari LLM (atau fallback), satu batch per run job."""

    __tablename__ = "llm_summaries"
    __table_args__ = (
        CheckConstraint("scope IN ('prediksi', 'profil')", name="llm_summaries_scope_chk"),
        CheckConstraint(
            "sumber IN ('llm', 'fallback')", name="llm_summaries_sumber_chk"
        ),
        CheckConstraint(
            "jsonb_typeof(narasi) = 'object'", name="llm_summaries_narasi_obj"
        ),
        Index("llm_summaries_scope_gen_idx", "scope", text("generated_at DESC")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    sumber: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str | None] = mapped_column(Text)
    narasi: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'")
    )
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
