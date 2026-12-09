from datetime import datetime
from secrets import token_urlsafe
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base


class RegistrationNotice(Base):
    __tablename__ = "registration_notices"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    nonce: Mapped[str] = mapped_column(String(22), unique=True, default=lambda: token_urlsafe(16))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    sent_state: Mapped[str | None] = mapped_column(String(12))
    attempted_state: Mapped[str | None] = mapped_column(String(12))
    attempts: Mapped[int] = mapped_column(server_default="0")
