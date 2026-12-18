"""Transfer a pinned snapshot from a trusted operator process."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import UUID

from ..common.api_client import AgentCoreClient
from ..common.http import ConnectorError
from ..common.native_package import SLUG, package_files
from ..common.skill_tree import checksums, content_id, read_skill
from ..common.staging import _read


def automatic_policy(state: Path, category: Path, agent: UUID) -> dict[str, list[str]]:
    try:
        policy = json.loads(_read(state, "exchange-policy.json", 8192))
        if (
            set(policy) != {"agent_id", "category", "approved"}
            or policy["agent_id"] != str(agent)
            or policy["category"] != str(category)
            or not isinstance(policy["approved"], dict)
            or not all(
                SLUG.fullmatch(name)
                and isinstance(values, list)
                and all(isinstance(value, str) and len(value) == 64 for value in values)
                for name, values in policy["approved"].items()
            )
        ):
            raise ValueError
        return policy["approved"]
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ConnectorError("invalid_exchange_policy") from None


def transfer(
    client: AgentCoreClient, state: Path, category: Path, agent: UUID, name: str, expected: str
) -> dict:
    if (
        category.parent.name != "skills"
        or not SLUG.fullmatch(name)
        or not SLUG.fullmatch(category.name)
    ):
        raise ConnectorError("select_one_skill_category")
    raw = read_skill(category / name)
    if content_id(raw) != expected:
        raise ConnectorError("native_digest_mismatch")
    try:
        files = {path: data.decode("utf-8") for path, data in raw.items()}
    except UnicodeError:
        raise ConnectorError("invalid_skill_encoding") from None
    hashes = checksums(raw)
    package_files(files, expected, hashes)
    key = (str(agent), str(category), name, expected)
    with closing(sqlite3.connect(state / "skill-index.sqlite")) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS transfers (
            agent TEXT, category TEXT, name TEXT, digest TEXT, receipt TEXT NOT NULL,
            PRIMARY KEY (agent, category, name, digest))""")
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT receipt FROM transfers WHERE agent=? AND category=? AND name=? AND digest=?",
            key,
        ).fetchone()
        if existing:
            return json.loads(existing[0])
        receipt = client.submit_native(
            {
                "format": 1,
                "slug": name,
                "category": category.name,
                "digest": expected,
                "checksums": hashes,
                "files": files,
            }
        )
        if receipt["digest"] != expected:
            raise ConnectorError("invalid_response")
        db.execute("INSERT INTO transfers VALUES (?, ?, ?, ?, ?)", (*key, json.dumps(receipt)))
        return receipt
