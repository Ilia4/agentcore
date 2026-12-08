import argparse

from sqlalchemy.exc import SQLAlchemyError

from agentcore.artifacts.storage import ArtifactStore
from agentcore.config import Settings
from agentcore.db.connection import Database


def main() -> None:
    parser = argparse.ArgumentParser(description="Purge a batch of expired artifacts.")
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    if not 1 <= args.limit <= 1000:
        parser.exit(2, "Use a batch limit between 1 and 1000.\n")
    settings = Settings()
    if settings.database_url is None:
        parser.exit(2, "Set AGENTCORE_DATABASE_URL.\n")
    database = Database(settings.database_url)
    try:
        with database.session.begin() as db:
            count = ArtifactStore(settings.artifacts_dir).purge_expired(db, args.limit)
    except SQLAlchemyError:
        parser.exit(2, "Database operation failed. Confirm connectivity and migrations.\n")
    finally:
        database.engine.dispose()
    print(f"Purged expired artifacts: {count}")


if __name__ == "__main__":
    main()
