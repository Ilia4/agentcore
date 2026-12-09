import argparse
import sys
from getpass import getpass

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.db.models import AuditLog
from agentcore.identity.models import User
from agentcore.identity.passwords import password_hasher, validate_credentials

BOOTSTRAP_LOCK = 1725290083


def bootstrap_admin(database: Database, username: str, password: str) -> None:
    validate_credentials(username, password)
    password_hash = password_hasher.hash(password)
    with database.session.begin() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": BOOTSTRAP_LOCK})
        if db.scalar(select(User.id).where(User.role_name == "admin").limit(1)) is not None:
            raise ValueError("An administrator already exists.")
        admin = User(
            username=username,
            password_hash=password_hash,
            role_name="admin",
            is_platform_owner=True,
        )
        db.add(admin)
        db.flush()
        db.add(AuditLog(actor_id=admin.id, action="identity.admin_bootstrapped"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Provision the first internal administrator.")
    parser.add_argument("username")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.exit(2, "Run this command in an interactive terminal.\n")
    settings = Settings()
    if settings.database_url is None:
        parser.exit(2, "Set AGENTCORE_DATABASE_URL.\n")
    password = getpass("Password: ")
    if password != getpass("Confirm password: "):
        parser.exit(2, "Passwords do not match.\n")
    database = Database(settings.database_url)
    try:
        bootstrap_admin(database, args.username, password)
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    except IntegrityError:
        parser.exit(2, "Username is unavailable.\n")
    except SQLAlchemyError:
        parser.exit(2, "Database operation failed. Confirm connectivity and migrations.\n")
    finally:
        database.engine.dispose()
    print("Administrator created.")


if __name__ == "__main__":
    main()
