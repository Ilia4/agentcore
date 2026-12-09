from datetime import datetime
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base


class EconomicMeasurement(Base):
    __tablename__ = "economic_measurements"
    __table_args__ = (
        UniqueConstraint("owner_id", "project_slug", "pair_id", name="uq_economic_pair"),
        UniqueConstraint(
            "owner_id", "project_slug", "baseline_run_id", name="uq_economic_baseline"
        ),
        UniqueConstraint(
            "owner_id", "project_slug", "agentcore_run_id", name="uq_economic_agentcore"
        ),
        Index("ix_economic_scope_time", "owner_id", "project_slug", "observed_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    project_slug: Mapped[str] = mapped_column(String(64))
    skill_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="RESTRICT"), index=True
    )
    pair_id: Mapped[UUID]
    baseline_run_id: Mapped[UUID]
    agentcore_run_id: Mapped[UUID]
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    synthetic: Mapped[bool] = mapped_column(Boolean)
    digest: Mapped[str] = mapped_column(String(64))
    observation: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
