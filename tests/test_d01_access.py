from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.db.models import Agent
from agentcore.gateway import limits
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.identity.models import PasswordReset, RegistrationInvite, User
from agentcore.main import create_app

PASSWORD = "synthetic-only fixture passphrase"
NEW_PASSWORD = "another synthetic-only passphrase"
REGISTRATION = "/api/v1/auth/registration"
ADMIN = "/api/v1/admin/access"
SESSION = "/api/v1/auth/session"
REQUEST = {"X-AgentCore-Request": "1"}


def register(client, username, **values):
    return client.post(
        REGISTRATION,
        headers=REQUEST,
        json={
            "username": username,
            "name": "Synthetic Applicant",
            "password": PASSWORD,
            "confirm_password": PASSWORD,
            **values,
        },
    )


def login(client, username, password=PASSWORD):
    return client.post(SESSION, headers=REQUEST, json={"username": username, "password": password})


def csrf(client):
    return {"X-CSRF-Token": client.cookies.get("agentcore_csrf")}


def test_closed_registration_and_login_rate_limit(migrated_db, monkeypatch):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 1, 12, 0, 30, tzinfo=tz)

    monkeypatch.setattr(limits, "datetime", FixedDatetime)
    with TestClient(create_app(Settings(database_url=migrated_db))) as client:
        assert client.get(REGISTRATION).json() == {"mode": "closed"}
        assert register(client, "synthetic-closed").status_code == 403
        for _ in range(8):
            assert login(client, "synthetic-unknown").status_code == 401
        assert login(client, "synthetic-unknown").status_code == 429


def test_registration_decisions_duplicate_and_role_isolation(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-owner", PASSWORD)
    settings = Settings(database_url=migrated_db, registration_mode="approval_required")
    app = create_app(settings)
    with TestClient(app) as admin, TestClient(app) as applicant:
        assert register(applicant, "synthetic-first", role="admin").status_code == 422
        assert (
            register(applicant, "synthetic-first", confirm_password=NEW_PASSWORD).status_code == 422
        )
        first = register(applicant, "synthetic-first")
        repeated = register(applicant, "synthetic-first")
        assert first.status_code == repeated.status_code == 202
        assert first.json() == repeated.json() == {"status": "pending"}
        assert register(applicant, "synthetic-second").status_code == 202
        assert login(applicant, "synthetic-first").status_code == 401
        assert login(admin, "synthetic-owner").status_code == 200
        with database.session() as db:
            identities = dict(
                db.execute(select(User.username, User.id).where(User.status == "pending")).all()
            )
        first = f"{ADMIN}/registrations/{identities['synthetic-first']}/decision"
        second = f"{ADMIN}/registrations/{identities['synthetic-second']}/decision"
        assert admin.post(first, json={"status": "active"}).status_code == 403
        assert admin.post(first, headers=csrf(admin), json={"status": "active"}).status_code == 200
        assert (
            admin.post(first, headers=csrf(admin), json={"status": "rejected"}).status_code == 409
        )
        assert (
            admin.post(second, headers=csrf(admin), json={"status": "rejected"}).status_code == 200
        )
        assert login(applicant, "synthetic-second").status_code == 401
        assert login(applicant, "synthetic-first").json()["role"] == "viewer"
        assert (
            applicant.post(second, headers=csrf(applicant), json={"status": "active"}).status_code
            == 403
        )
    database.engine.dispose()


def test_owner_user_management_revokes_sessions_and_keeps_project_boundaries(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-owner", PASSWORD)
    app = create_app(Settings(database_url=migrated_db))
    with TestClient(app) as admin, TestClient(app) as user:
        assert login(admin, "synthetic-owner").status_code == 200
        access = ADMIN + "/settings"
        assert admin.get(access).json() == {"mode": "closed", "pending": 0}
        assert admin.put(access, json={"mode": "approval_required"}).status_code == 403
        assert (
            admin.put(access, headers=csrf(admin), json={"mode": "approval_required"}).status_code
            == 200
        )
        assert register(user, "synthetic-member").status_code == 202
        assert admin.get(access).json() == {"mode": "approval_required", "pending": 1}
        [member] = admin.get(ADMIN + "/users", params={"status": "pending"}).json()["items"]
        identity = member["id"]
        [owner] = admin.get(ADMIN + "/users", params={"status": "active"}).json()["items"]
        assert owner["is_platform_owner"] is True
        assert (
            admin.patch(
                f"{ADMIN}/users/{owner['id']}", headers=csrf(admin), json={"status": "suspended"}
            ).status_code
            == 409
        )
        with database.session.begin() as db:
            owner_id = db.scalar(select(User.id).where(User.is_platform_owner.is_(True)))
            member_id = db.scalar(select(User.id).where(User.username == "synthetic-member"))
            db.add_all(
                [
                    Agent(
                        name="Synthetic owner agent",
                        runtime="hermes",
                        owner_id=owner_id,
                        project_slug="synthetic-owner-project",
                    ),
                    Agent(
                        name="Synthetic member agent",
                        runtime="hermes",
                        owner_id=member_id,
                        project_slug="synthetic-member-project",
                    ),
                ]
            )
        assert (
            admin.post(
                f"{ADMIN}/registrations/{identity}/decision",
                headers=csrf(admin),
                json={"status": "active"},
            ).status_code
            == 200
        )
        assert login(user, "synthetic-member").status_code == 200
        [entry] = admin.get(ADMIN + "/users", params={"identity": identity}).json()["items"]
        assert entry["projects"] == ["synthetic-member-project"] and entry["active_sessions"] == 1
        assert user.get(ADMIN + "/users").status_code == 403
        assert (
            user.patch(
                f"{ADMIN}/users/{identity}", headers=csrf(user), json={"role": "admin"}
            ).status_code
            == 403
        )
        assert (
            admin.patch(
                f"{ADMIN}/users/{identity}", headers=csrf(admin), json={"status": "suspended"}
            ).status_code
            == 200
        )
        assert user.get(SESSION).status_code == 401
        assert login(user, "synthetic-member").status_code == 401
        assert (
            admin.patch(
                f"{ADMIN}/users/{identity}",
                headers=csrf(admin),
                json={"status": "active", "role": "reviewer"},
            ).status_code
            == 200
        )
        assert login(user, "synthetic-member").json()["role"] == "reviewer"
        assert (
            admin.post(f"{ADMIN}/users/{identity}/revoke-sessions", headers=csrf(admin)).status_code
            == 204
        )
        assert user.get(SESSION).status_code == 401
        audits = admin.get(f"{ADMIN}/users/{identity}/history").json()
        assert {entry["action"] for entry in audits} == {
            "identity.registration_requested",
            "identity.registration_active",
            "identity.account_updated",
            "identity.sessions_revoked",
        }
    database.engine.dispose()


def test_invitation_and_recovery_are_single_use_and_revoke_sessions(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-owner", PASSWORD)
    app = create_app(Settings(database_url=migrated_db, registration_mode="invite_only"))
    with TestClient(app) as admin, TestClient(app) as user:
        assert login(admin, "synthetic-owner").status_code == 200
        assert register(user, "synthetic-invited").status_code == 403
        token = admin.post(f"{ADMIN}/invitations", headers=csrf(admin)).json()["token"]
        assert register(user, "synthetic-invited", invite=token).status_code == 202
        assert register(user, "synthetic-late", invite=token).status_code == 403
        with database.session() as db:
            assert db.scalars(select(RegistrationInvite.token_hash)).one() != token
            identity = db.scalar(select(User.id).where(User.username == "synthetic-invited"))
        assert (
            admin.post(
                f"{ADMIN}/registrations/{identity}/decision",
                headers=csrf(admin),
                json={"status": "active"},
            ).status_code
            == 200
        )
        assert login(user, "synthetic-invited").status_code == 200

        reset_url = f"{ADMIN}/users/{identity}/password-reset"
        expired = admin.post(reset_url, headers=csrf(admin)).json()["token"]
        with database.session.begin() as db:
            db.execute(update(PasswordReset).values(expires_at=datetime.now(UTC) - timedelta(1)))
        recover = "/api/v1/auth/password/recover"
        assert (
            user.post(
                recover, headers=REQUEST, json={"token": expired, "password": NEW_PASSWORD}
            ).status_code
            == 403
        )
        reset = admin.post(reset_url, headers=csrf(admin)).json()["token"]
        payload = {"token": reset, "password": NEW_PASSWORD}
        assert user.post(recover, headers=REQUEST, json=payload).status_code == 204
        assert user.post(recover, headers=REQUEST, json=payload).status_code == 403
        assert user.get(SESSION).status_code == 401
        assert login(user, "synthetic-invited", NEW_PASSWORD).status_code == 200
        change = "/api/v1/auth/password/change"
        assert (
            user.post(
                change,
                headers=csrf(user),
                json={"current_password": PASSWORD, "password": PASSWORD},
            ).status_code
            == 401
        )
        assert (
            user.post(
                change,
                headers=csrf(user),
                json={"current_password": NEW_PASSWORD, "password": PASSWORD},
            ).status_code
            == 204
        )
        assert user.get(SESSION).status_code == 401
    database.engine.dispose()
