from datetime import datetime
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base


class Skill(Base):
    __tablename__ = "skills"
    __table_args__ = (
        UniqueConstraint("owner_id", "project_slug", "tool_id", name="uq_skills_scope_tool"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tool_id: Mapped[str] = mapped_column(String(64))
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    project_slug: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    source_script_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scripts.id", ondelete="SET NULL"), index=True
    )
    candidate_ref: Mapped[UUID | None]


class SkillPackage(Base):
    __tablename__ = "skill_packages"
    __table_args__ = (CheckConstraint("size_bytes > 0", name="size_bytes"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    digest: Mapped[str] = mapped_column(String(64))
    files: Mapped[dict[str, str]] = mapped_column(JSONB)
    size_bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SkillVersion(Base):
    __tablename__ = "skill_versions"
    __table_args__ = (
        UniqueConstraint("skill_id", "version", name="uq_skill_versions_skill_version"),
        UniqueConstraint("skill_id", "id", name="uq_skill_versions_skill_id"),
        CheckConstraint("status IN ('draft', 'published', 'deprecated', 'revoked')", name="status"),
        CheckConstraint("origin IN ('draft_upload', 'trusted_fixture')", name="origin"),
        Index("ix_skill_versions_search", "search_vector", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    skill_id: Mapped[UUID] = mapped_column(ForeignKey("skills.id", ondelete="RESTRICT"))
    package_id: Mapped[UUID] = mapped_column(
        ForeignKey("skill_packages.id", ondelete="RESTRICT"), unique=True
    )
    version: Mapped[str] = mapped_column(String(64))
    manifest: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), server_default="draft")
    origin: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR, Computed("skill_search_document(manifest)", persisted=True), deferred=True
    )


class SkillPermission(Base):
    __tablename__ = "skill_permissions"

    version_id: Mapped[UUID] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="RESTRICT", deferrable=True, initially="DEFERRED"),
        primary_key=True,
    )
    permission: Mapped[str] = mapped_column(String(40), primary_key=True)


class SkillActive(Base):
    __tablename__ = "skill_active"
    __table_args__ = (
        ForeignKeyConstraint(
            ["skill_id", "version_id"],
            ["skill_versions.skill_id", "skill_versions.id"],
            name="fk_skill_active_exact_version",
            ondelete="RESTRICT",
        ),
    )
    skill_id: Mapped[UUID] = mapped_column(
        ForeignKey("skills.id", ondelete="RESTRICT"), primary_key=True
    )
    version_id: Mapped[UUID]
