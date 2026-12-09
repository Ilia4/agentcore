import json
from datetime import UTC, datetime
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.config import Settings
from agentcore.testing.models import SandboxRecord, SandboxVerification
from agentcore.testing.sandbox import Verification
from agentcore.testing.specification import content_digest


def admitted_environment(
    db: Session,
    settings: Settings,
    owner: UUID,
    project: str,
    *,
    lock: bool = False,
) -> tuple[SandboxVerification, Verification] | None:
    supervisor = settings.sandbox_backend
    if supervisor is None:
        return None
    current = supervisor.environment
    query = (
        select(SandboxVerification, SandboxRecord)
        .join(SandboxRecord, SandboxRecord.id == SandboxVerification.sandbox_id)
        .where(
            SandboxRecord.owner_id == owner,
            SandboxRecord.project_slug == project,
            SandboxRecord.identity == current.sandbox_id,
            SandboxRecord.enabled,
        )
        .order_by(SandboxVerification.verified_at.desc(), SandboxVerification.id.desc())
        .limit(1)
    )
    row = db.execute(query.with_for_update(read=True) if lock else query).one_or_none()
    if row is None:
        return None
    stored, backend = row
    try:
        attestation = Verification.model_validate_json(json.dumps(stored.attestation))
        if (
            backend.environment == current.model_dump(mode="json")
            and stored.digest == content_digest(stored.attestation)
            and stored.verified_at == attestation.verified_at
            and stored.expires_at == attestation.expires_at
            and attestation.permits(current, datetime.now(UTC))
        ):
            return stored, attestation
    except (ValidationError, ValueError):
        return None
    return None
