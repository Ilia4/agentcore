import json
import tokenize
from datetime import UTC, datetime
from hashlib import sha256
from io import StringIO
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from agentcore.patterns.models import ScriptFingerprint
from agentcore.scripts.models import Script

NORMALIZER = "python-tokens-1"
MAX_BYTES = 16_384


class Exact(NamedTuple):
    original: str
    normalized: str | None
    status: str


def fingerprint(code: str, language: str) -> Exact:
    raw = code.encode("utf-8")
    original = sha256(raw).hexdigest()
    if language != "python":
        return Exact(original, None, "unsupported")
    if len(raw) > MAX_BYTES:
        return Exact(original, None, "too_complex")
    digest = sha256()
    try:
        # Spaces between tokens carry no meaning. Keep explicit nesting and literal spelling.
        for token in tokenize.generate_tokens(StringIO(code.replace("\r\n", "\n")).readline):
            if token.type == tokenize.ERRORTOKEN:
                return Exact(original, None, "invalid_syntax")
            if token.type in {tokenize.ENDMARKER, tokenize.NL}:
                continue
            spelling = (
                ""
                if token.type in {tokenize.INDENT, tokenize.DEDENT, tokenize.NEWLINE}
                else token.string
            )
            digest.update(json.dumps((token.type, spelling), ensure_ascii=False).encode())
            digest.update(b"\n")
    except (SyntaxError, tokenize.TokenError, RecursionError):
        return Exact(original, None, "invalid_syntax")
    return Exact(original, digest.hexdigest(), "exact")


def eligible(owner_id: UUID, project: str):
    return (
        Script.owner_id == owner_id,
        Script.project_slug == project,
        Script.expires_at > func.now(),
        Script.review_status == "passed",
        Script.permission.in_(("owner_approved", "synthetic")),
    )


def record(db: Session, script: Script, exact: Exact, features: dict | None = None) -> None:
    values = dict(
        owner_id=script.owner_id,
        project_slug=script.project_slug,
        language=script.language,
        sha256=exact.original,
        normalized=exact.normalized,
        normalizer=NORMALIZER,
        status=features["status"] if features else exact.status,
        structural=features.get("structural") if features else None,
        features=features,
        analyzed_at=datetime.now(UTC),
    )
    db.execute(
        insert(ScriptFingerprint)
        .values(script_id=script.id, **values)
        .on_conflict_do_update(index_elements=[ScriptFingerprint.script_id], set_=values)
    )


def matches(db: Session, owner_id: UUID, project: str, exact: Exact, language: str):
    same = ScriptFingerprint.sha256 == exact.original
    if exact.normalized is not None:
        same = or_(same, ScriptFingerprint.normalized == exact.normalized)
    return db.scalars(
        select(ScriptFingerprint)
        .join(Script, Script.id == ScriptFingerprint.script_id)
        .where(
            *eligible(owner_id, project),
            ScriptFingerprint.owner_id == owner_id,
            ScriptFingerprint.project_slug == project,
            ScriptFingerprint.language == language,
            ScriptFingerprint.normalizer == NORMALIZER,
            same,
        )
        .order_by(ScriptFingerprint.script_id)
    ).all()
