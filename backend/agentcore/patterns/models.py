from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base


class ScriptFingerprint(Base):
    __tablename__ = "script_fingerprints"
    __table_args__ = (
        Index("ix_fingerprint_scope_digest", "owner_id", "project_slug", "language", "normalized"),
    )

    script_id: Mapped[UUID] = mapped_column(
        ForeignKey("scripts.id", ondelete="CASCADE"), primary_key=True
    )
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    project_slug: Mapped[str] = mapped_column(String(64))
    language: Mapped[str] = mapped_column(String(24))
    sha256: Mapped[str] = mapped_column(String(64))
    normalized: Mapped[str | None] = mapped_column(String(64))
    normalizer: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24))
    analyzed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    structural: Mapped[str | None] = mapped_column(String(64))
    features: Mapped[dict | None] = mapped_column(JSONB)
