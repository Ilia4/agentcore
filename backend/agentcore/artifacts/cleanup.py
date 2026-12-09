import argparse
import json
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError

from agentcore.artifacts.storage import ArtifactStore
from agentcore.compute.retention import purge_execution_payloads
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.identity.models import UiSession
from agentcore.scripts.retention import purge_old_counters, purge_old_receipts, purge_scripts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run local retention and reconcile the artifact store."
    )
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument(
        "--check-only", action="store_true", help="Report missing files without deleting."
    )
    parser.add_argument("--offset", type=int, default=0, help="Offset for missing file inspection.")
    args = parser.parse_args()
    if not 1 <= args.limit <= 1000 or args.offset < 0:
        parser.exit(2, "Use a batch limit between 1 and 1000.\n")
    settings = Settings()
    if settings.database_url is None:
        parser.exit(2, "Set AGENTCORE_DATABASE_URL.\n")
    database = Database(settings.database_url)
    store = ArtifactStore(settings.artifacts_dir)
    report: dict = {}
    try:
        if not args.check_only:
            with database.session.begin() as db:
                expired_sessions = (
                    select(UiSession.token_hash)
                    .where(UiSession.expires_at <= datetime.now(UTC))
                    .order_by(UiSession.expires_at, UiSession.token_hash)
                    .limit(args.limit)
                )
                report["expired_sessions"] = len(
                    db.scalars(
                        delete(UiSession)
                        .where(UiSession.token_hash.in_(expired_sessions))
                        .returning(UiSession.token_hash)
                    ).all()
                )
                report["expired_artifacts"] = store.purge_expired(db, args.limit)
                report["expired_scripts"] = purge_scripts(db, args.limit)
                report["expired_execution_payloads"] = purge_execution_payloads(db, args.limit)
                report["old_receipts"] = purge_old_receipts(db, args.limit)
                report["old_rate_buckets"] = purge_old_counters(db, args.limit)
            with database.session() as db:
                report["removed_files"] = store.reconcile(
                    db, settings.artifact_cleanup_grace_hours, args.limit
                )
        with database.session() as db:
            report.update(store.inspect(db, args.limit, args.offset, verify_digest=args.check_only))
    except SQLAlchemyError:
        parser.exit(2, "Database operation failed. Confirm connectivity and migrations.\n")
    finally:
        database.engine.dispose()
    print(json.dumps(report))


if __name__ == "__main__":
    main()
