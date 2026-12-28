"""Operator-side discovery inside one explicitly selected Hermes skills category."""

import argparse
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from itertools import islice
from pathlib import Path
from time import sleep
from uuid import UUID

from ..common.helper import Configuration, Helper
from ..common.http import ConnectorError
from ..common.skill_tree import content_id, listing, read_skill, valid_path
from ..install import private_state
from .exchange_upload import automatic_policy, transfer


def scan(state: Path, category: Path, author: UUID) -> Iterator[dict]:
    if category.parent.name != "skills" or not valid_path(category.name):
        raise ConnectorError("select_one_skill_category")
    with listing(category) as entries:
        names = [
            entry.name for entry in islice(entries, 129) if entry.is_dir(follow_symlinks=False)
        ]
        if len(names) > 128 or next(entries, None) is not None:
            raise ConnectorError("skill_category_too_large")
    with closing(sqlite3.connect(private_state(state) / "skill-index.sqlite")) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS discoveries (
            author TEXT, source TEXT, name TEXT, digest TEXT, revision INTEGER,
            PRIMARY KEY (author, source, name, digest),
            UNIQUE (author, source, name, revision))""")
        for name in sorted(names):
            if not valid_path(name) or name in {"agentcore", "agentcore-shared"}:
                continue
            try:
                files = read_skill(category / name)
            except (OSError, ConnectorError) as error:
                yield {"skill": name, "error": getattr(error, "code", "skill_unavailable")}
                continue
            digest = content_id(files)
            key = (str(author), str(category), name)
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    """INSERT INTO discoveries SELECT ?, ?, ?, ?, COALESCE(MAX(revision),0)+1
                    FROM discoveries WHERE author=? AND source=? AND name=?
                    ON CONFLICT(author, source, name, digest) DO NOTHING RETURNING revision""",
                    (*key, digest, *key),
                ).fetchone()
            if row:
                yield {"skill": name, "digest": digest, "revision": row[0], "agent_id": str(author)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--category", required=True, type=Path)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--mode", choices=["approval", "manual", "automatic"], default="approval")
    parser.add_argument("--submit", metavar="SKILL")
    parser.add_argument("--sha256")
    args = parser.parse_args()
    if (
        bool(args.submit) != bool(args.sha256)
        or (args.mode == "manual" and not args.submit)
        or (args.submit and (args.watch or args.mode == "automatic"))
    ):
        parser.error("Use --submit SKILL with --sha256 DIGEST for one authorized transfer.")
    try:
        state = private_state(args.state_dir)
        helper = Helper(Configuration.load(state / "config.json"))
        author = UUID(helper.identity(helper.client)["id"])
        if args.submit:
            print(
                json.dumps(
                    transfer(helper.client, state, args.category, author, args.submit, args.sha256)
                )
            )
            return
        while True:
            for change in scan(state, args.category, author):
                print(json.dumps(change), flush=True)
            if args.mode == "automatic":
                policy = automatic_policy(state, args.category, author)
                for name, digests in policy.items():
                    try:
                        digest = content_id(read_skill(args.category / name))
                        if digest in digests:
                            transfer(helper.client, state, args.category, author, name, digest)
                    except (OSError, ConnectorError) as error:
                        print(
                            json.dumps(
                                {
                                    "skill": name,
                                    "error": getattr(error, "code", "skill_unavailable"),
                                }
                            ),
                            flush=True,
                        )
            if not args.watch:
                break
            sleep(30)
    except (OSError, ValueError, sqlite3.Error, ConnectorError) as error:
        parser.exit(1, getattr(error, "code", "skill_discovery_unavailable") + "\n")


if __name__ == "__main__":
    main()
