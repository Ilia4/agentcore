from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.db.models import Agent, AuditLog, Event, ModelCall
from agentcore.gateway.events import ScriptCompletedEvent
from agentcore.scripts.models import Script, ScriptRun, ScriptSubmission
from agentcore.scripts.sanitation import SCANNER_VERSION, scan_python

MAX_CODE_BYTES = 16_384
DIGEST_PATTERN = r"^[a-f0-9]{64}$"


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_submission_id: UUID
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(min_length=1, max_length=500)
    language: Literal["python"]
    code: str = Field(min_length=1)
    sha256: Annotated[str, Field(pattern=DIGEST_PATTERN)]
    source: Literal["manual", "wrapper", "synthetic"]
    permission: Literal["owner_approved", "synthetic"]
    provenance_ref: UUID


def agent_scripts(agent: Agent):
    return (
        Script.agent_id == agent.id,
        Script.owner_id == agent.owner_id,
        Script.project_slug == agent.project_slug,
    )


def submit(
    db: Session,
    agent: Agent,
    body: Submission,
    retention_hours: int,
    *,
    local_synthetic: bool = False,
) -> tuple[Script, bool]:
    if agent.owner_id is None or agent.project_slug is None:
        raise ApiError(403, "missing_project", "Agent has no assigned project and owner.")
    synthetic = body.source == "synthetic" and body.permission == "synthetic"
    if synthetic != local_synthetic or (
        not local_synthetic and (body.source == "synthetic" or body.permission != "owner_approved")
    ):
        raise ApiError(422, "invalid_provenance", "Submission provenance is invalid.")
    if any(not value.strip() for value in (body.name, body.description, body.code)):
        raise ApiError(422, "invalid_script", "Script fields must contain text.")
    try:
        combined = body.code + body.name + body.description
        if "\x00" in combined:
            raise UnicodeError
        combined.encode("utf-8")
        code = body.code.encode("utf-8")
    except UnicodeError:
        raise ApiError(422, "invalid_encoding", "Script fields must contain valid UTF-8.") from None
    if len(code) > MAX_CODE_BYTES:
        raise ApiError(413, "script_too_large", "Script exceeds the byte limit.")
    if sha256(code).hexdigest() != body.sha256:
        raise ApiError(422, "digest_mismatch", "Script SHA-256 does not match.")
    scan_python(body.code, body.name, body.description)

    # Serialize registration by instance. The unique constraints also protect the database.
    db.execute(select(Agent.id).where(Agent.id == agent.id).with_for_update())
    fingerprint = sha256(body.model_dump_json().encode()).hexdigest()
    receipt = db.get(ScriptSubmission, (agent.id, body.client_submission_id))
    if receipt is not None:
        if receipt.script_id is None:
            raise ApiError(410, "script_erased", "This submission has been removed.")
        if receipt.request_hash != fingerprint:
            raise ApiError(409, "submission_conflict", "Submission ID is already in use.")
        existing = db.scalar(
            select(Script)
            .where(Script.id == receipt.script_id, *agent_scripts(agent))
            .with_for_update()
        )
        if existing is None or existing.expires_at <= datetime.now(UTC):
            raise ApiError(410, "script_expired", "Script retention has expired.")
        scan_python(existing.code, existing.name, existing.description)
        existing.review_status = "passed"
        existing.scanner_version = SCANNER_VERSION
        return existing, False

    script = db.scalar(
        select(Script)
        .where(
            *agent_scripts(agent), Script.language == body.language, Script.sha256 == body.sha256
        )
        .with_for_update()
    )
    created = script is None
    if script is None:
        script = Script(
            **body.model_dump(exclude={"client_submission_id"}),
            id=uuid4(),
            agent_id=agent.id,
            owner_id=agent.owner_id,
            project_slug=agent.project_slug,
            review_status="passed",
            scanner_version=SCANNER_VERSION,
            expires_at=datetime.now(UTC) + timedelta(hours=retention_hours),
        )
        db.add(script)
        db.flush()
        db.add(
            AuditLog(
                actor_id=agent.owner_id,
                action="script.submitted",
                details={"script_id": str(script.id)},
            )
        )
    elif script.expires_at <= datetime.now(UTC):
        raise ApiError(410, "script_expired", "Script retention has expired.")
    else:
        scan_python(script.code, script.name, script.description)
        script.review_status = "passed"
        script.scanner_version = SCANNER_VERSION
    db.add(
        ScriptSubmission(
            agent_id=agent.id,
            client_submission_id=body.client_submission_id,
            request_hash=fingerprint,
            script_id=script.id,
        )
    )
    return script, created


def referenced_script(db: Session, agent: Agent, event: ScriptCompletedEvent) -> Script:
    script = db.scalar(
        select(Script)
        .where(
            Script.id == event.payload.script_ref,
            *agent_scripts(agent),
            Script.expires_at > func.now(),
            Script.review_status == "passed",
        )
        .with_for_update(read=True)
    )
    if script is None:
        raise ApiError(404, "script_not_found", "Script was not found.")
    if event.payload.sha256 != script.sha256 or event.payload.language != script.language:
        raise ApiError(
            422, "script_reference_mismatch", "Script digest or language does not match."
        )
    return script


def record_run(db: Session, script: Script, row: Event, event: ScriptCompletedEvent) -> None:
    task = event.task_id
    if (
        task is not None
        and db.scalar(
            select(Event.id)
            .where(
                Event.agent_id == script.agent_id,
                Event.project_slug == script.project_slug,
                Event.task_id == task,
                Event.event_type == "task.started",
            )
            .limit(1)
        )
        is None
    ):
        raise ApiError(422, "task_unconfirmed", "A matching task.started event is required.")
    data = event.payload
    call_id = None
    if data.model_call_id is not None:
        call = db.scalar(
            select(ModelCall)
            .where(
                ModelCall.agent_id == script.agent_id,
                ModelCall.project_slug == script.project_slug,
                ModelCall.task_id == task,
                ModelCall.run_id == event.run_id,
                ModelCall.usage_source == data.usage_source,
                ModelCall.model_call_id == data.model_call_id,
            )
            .with_for_update()
        )
        if call is None or task is None:
            raise ApiError(422, "usage_unconfirmed", "No confirmed matching model call.")
        if (
            db.scalar(select(ScriptRun.id).where(ScriptRun.model_call_row_id == call.id))
            is not None
        ):
            raise ApiError(
                409, "usage_already_linked", "Model call is already linked to a script run."
            )
        call_id = call.id
    # Generation-only and unknown observations remain in the event stream.
    if data.status not in {"generated", "unknown"}:
        db.add(
            ScriptRun(
                script_id=script.id,
                event_row_id=row.id,
                model_call_row_id=call_id,
                task_id=task,
                occurred_at=event.occurred_at,
                duration_ms=data.duration_ms,
                execution_status=data.status,
                source=data.source,
                retries=data.retries,
                input_type=data.input_type,
                output_type=data.output_type,
                error_code=data.error_code,
            )
        )
