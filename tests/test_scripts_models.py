from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pydantic import SecretStr
from sqlalchemy import func, select

from agentcore.db.connection import Database
from agentcore.db.models import Agent, Event, Script, ScriptRun, User


def test_separate_runs_share_code_and_keep_unknowns(migrated_db: SecretStr) -> None:
    database = Database(migrated_db)
    now = datetime.now(UTC)
    with database.session.begin() as db:
        owner = User(username="synthetic-owner", password_hash="fixture-only", role_name="viewer")
        db.add(owner)
        db.flush()
        agent = Agent(name="synthetic", runtime="hermes", project_slug="fixture", owner_id=owner.id)
        db.add(agent)
        db.flush()
        script = Script(
            name="Synthetic",
            description="Count rows",
            language="python",
            code="x = 1",
            sha256="a" * 64,
            source="manual",
            permission="owner_approved",
            provenance_ref=uuid4(),
            agent_id=agent.id,
            owner_id=owner.id,
            project_slug="fixture",
            review_status="pending",
            scanner_version="none",
            expires_at=now + timedelta(days=14),
        )
        db.add(script)
        db.flush()
        for status in ("succeeded", "failed"):
            event = Event(
                agent_id=agent.id,
                event_id=uuid4(),
                event_type="script.completed",
                schema_version=1,
                payload={},
                payload_sha256="b" * 64,
                occurred_at=now,
            )
            db.add(event)
            db.flush()
            db.add(
                ScriptRun(
                    script_id=script.id,
                    event_row_id=event.id,
                    occurred_at=now,
                    source="wrapper",
                    execution_status=status,
                )
            )
    with database.session() as db:
        assert db.scalar(select(func.count()).select_from(Script)) == 1
        runs = list(db.scalars(select(ScriptRun)))
        assert len(runs) == 2
        assert {run.result_status for run in runs} == {"unverified"}
        assert all(run.duration_ms is None and run.model_call_row_id is None for run in runs)
    database.engine.dispose()
