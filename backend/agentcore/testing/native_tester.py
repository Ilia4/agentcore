"""Inert Tester for instruction-only receipts. Never interpret templates or call tools."""

import re
import unicodedata
from hashlib import sha256
from pathlib import PurePosixPath

from connector.common.http import ConnectorError
from connector.common.native_package import package_files
from connector.common.skill_header import document
from connector.common.skill_tree import checksums, content_id

from agentcore.registry.native_security import screening

POLICY = "hermes-document-v1"
PLAIN = re.compile(r"[\w .,;?!()\-:№]+")
SCRIPT = {".py", ".sh", ".ps1", ".js", ".ts", ".exe"}


def test_package(files: dict[str, str], expected: str, slug: str) -> dict:
    """Return machine-readable evidence for this exact input; no raw user text."""
    raw = {k: v.encode() for k, v in files.items()}
    manifest = checksums(raw)
    actual = content_id(raw)
    executable = any(PurePosixPath(path).suffix.lower() in SCRIPT for path in files)
    checks = {
        "content_address": actual == expected,
        "package": False,
        "static_review": False,
        "no_runtime": not executable,
        "single_document": set(files) == {"SKILL.md"},
        "hermes_format": False,
        "identity": False,
        "inert_markdown": False,
        "bounded_size": False,
    }
    try:
        package_files(files, expected, manifest)
        checks["package"] = True
        checks["static_review"] = screening(files) == "quarantined"
        parsed = document(files["SKILL.md"])
        checks["hermes_format"] = True
        checks["identity"] = parsed.name == slug
        checks["bounded_size"] = len(raw["SKILL.md"]) <= 4096 and len(parsed.description) <= 120
        # No tool tags, interpolation, external references, code fences or hidden directives.
        lines = [
            line.removeprefix("# ").removeprefix("- ")
            for line in parsed.instructions.splitlines()
            if line.strip()
        ]
        checks["inert_markdown"] = bool(lines) and all(
            len(line) <= 400
            and PLAIN.fullmatch(line)
            and not any(unicodedata.category(c).startswith("C") for c in line)
            and not re.search(
                r"(?i)\b(?:execute|run command|install|shell|http|download|"
                r"запусти|скачай|установи)\b",
                line,
            )
            for line in [parsed.description, *lines]
        )
    except (ValueError, ConnectorError, RecursionError):
        pass
    return dict(
        policy=POLICY,
        digest=actual,
        kind="executable" if executable else "instructions",
        document_sha256=sha256(raw.get("SKILL.md", b"")).hexdigest(),
        checks=checks,
        disposition="requires_m10b"
        if executable
        else "passed"
        if all(checks.values())
        else "blocked",
    )
