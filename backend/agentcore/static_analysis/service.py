import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Literal

from pydantic import Field, JsonValue
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.ai.contracts import WireModel
from agentcore.api.errors import ApiError
from agentcore.builder.context import safe_text
from agentcore.builder.models import BuildArtifact
from agentcore.registry.lifecycle import checked_package
from agentcore.registry.models import SkillVersion
from agentcore.registry.packages import MAX_FILE_BYTES, check_package
from agentcore.static_analysis.models import StaticRun

POLICY_VERSION = "compute-v1"
ANALYZER_VERSION = "python-ast+ruff-0.17.6"
PARSER = Path(__file__).with_name("policy_ast.py").resolve()


class StaticFinding(WireModel):
    file: str
    line: int = Field(ge=1)
    code: str
    blocker: bool


class StaticReport(WireModel):
    status: Literal["clear", "blocked", "unavailable"]
    analyzer_version: str = ANALYZER_VERSION
    policy_version: str = POLICY_VERSION
    findings: list[StaticFinding]
    duration_ms: int


def inspect_files(files: dict[str, str]) -> StaticReport:
    start = monotonic()
    findings: list[StaticFinding] = []
    status: Literal["clear", "blocked", "unavailable"] = "clear"
    ruff = Path(sys.executable).parent / ("ruff.exe" if os.name == "nt" else "ruff")
    env = {"SYSTEMROOT": os.environ["SYSTEMROOT"]} if "SYSTEMROOT" in os.environ else {}
    try:
        check_package(files)
        with TemporaryDirectory(prefix="agentcore-static-") as cwd:
            for filename, code in sorted(files.items()):
                safe_text(code)
                if not filename.endswith(".py"):
                    continue
                raw = code.encode("utf-8")
                if len(raw) > MAX_FILE_BYTES:
                    raise ApiError(413, "package_too_large", "File exceeds the analysis limit.")
                policy = subprocess.run(
                    [sys.executable, "-I", "-S", "-B", str(PARSER), filename],
                    input=raw,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env=env,
                    cwd=cwd,
                    timeout=2,
                    check=True,
                )
                findings.extend(
                    StaticFinding(file=filename, **value) for value in json.loads(policy.stdout)
                )
                lint = subprocess.run(
                    [
                        str(ruff),
                        "check",
                        "--isolated",
                        "--no-cache",
                        "--select",
                        "E9,F63,F7,F82,F401,S",
                        "--ignore",
                        "S101",
                        "--output-format",
                        "json",
                        "--stdin-filename",
                        filename,
                        "-",
                    ],
                    input=raw,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env=env,
                    cwd=cwd,
                    timeout=2,
                    check=False,
                )
                if lint.returncode not in (0, 1):
                    raise ValueError("Ruff failed")
                for report in json.loads(lint.stdout)[:24]:
                    flag = str(report["code"])
                    findings.append(
                        StaticFinding(
                            file=filename,
                            line=report["location"]["row"],
                            code=flag,
                            blocker=flag != "F401",
                        )
                    )
    except ApiError as exc:
        status = "blocked"
        findings.append(StaticFinding(file="package", line=1, code=exc.code, blocker=True))
    except (OSError, ValueError, subprocess.SubprocessError):
        status = "unavailable"
        findings.append(
            StaticFinding(file="package", line=1, code="static_check_unavailable", blocker=True)
        )
    if status == "clear" and any(item.blocker for item in findings):
        status = "blocked"
    return StaticReport(
        status=status, findings=findings, duration_ms=round((monotonic() - start) * 1000)
    )


def analyze_draft(db: Session, draft: BuildArtifact) -> StaticRun:
    existing = db.scalar(
        select(StaticRun).where(
            StaticRun.artifact_id == draft.id,
            StaticRun.policy_version == POLICY_VERSION,
            StaticRun.analyzer_version == ANALYZER_VERSION,
        )
    )
    if existing is not None:
        if existing.digest != draft.digest:
            raise ApiError(409, "static_digest_changed", "Draft integrity changed.")
        return existing
    version = db.get_one(SkillVersion, draft.version_id)
    package = checked_package(db, version)
    if package.digest != draft.digest:
        raise ApiError(409, "static_digest_changed", "Draft integrity changed.")
    report = inspect_files(package.files)
    value = StaticRun(
        artifact_id=draft.id,
        digest=package.digest,
        policy_version=POLICY_VERSION,
        analyzer_version=ANALYZER_VERSION,
        status=report.status,
        findings=[item.model_dump(mode="json") for item in report.findings],
        duration_ms=report.duration_ms,
    )
    db.add(value)
    db.flush()
    return value


def static_summary(value: StaticRun) -> dict[str, JsonValue]:
    return {
        "digest": value.digest,
        "status": value.status,
        "policy_version": value.policy_version,
        "analyzer_version": value.analyzer_version,
        "duration_ms": value.duration_ms,
        "findings": list[JsonValue](value.findings),
    }
