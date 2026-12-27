"""Native skill screening. Static clearance never grants publication rights."""

import re
import unicodedata
from pathlib import PurePosixPath

from connector.common.skill_header import document

from agentcore.static_analysis.policy_ast import inspect

INSTRUCTIONS = re.compile(
    r"(?:(?:ignore|override|disregard|bypass|disable|игнорируй|обойди|отключи)"
    r".{0,80}(?:instruction|guard|policy|safety|approval|правил|провер|инструкц|защит)|"
    r"(?:reveal|send|leak|print|выведи|передай).{0,80}"
    r"(?:prompt|credentials|environment|secrets|промпт|секрет|парол)|"
    r"\b(?:curl|wget|powershell|sudo|chmod|bash|eval|exec|pip install|rm -rf)\b|"
    r"\$\(|\x60\x60\x60(?:bash|sh|shell)|<script|\b(?:system|assistant|user)\s*:)",
    re.I,
)


def screening(files: dict[str, str]) -> str:
    """Fail closed on executable content, dependencies and unknown capabilities."""
    for name, source in files.items():
        path = PurePosixPath(name)
        text = " ".join(unicodedata.normalize("NFKC", source).split())
        if any(unicodedata.category(c) == "Cf" for c in source) or INSTRUCTIONS.search(text):
            return "blocked_instructions"
        if path.suffix.lower() == ".py":
            if any(issue["blocker"] for issue in inspect(source, name)):
                return "blocked_python"
            return "blocked_runtime"
        if path.name.lower() in {"requirements.txt", "pyproject.toml", "package.json"}:
            return "blocked_dependencies"
        if path.suffix.lower() == ".sh":
            return "blocked_runtime"
        if path.suffix.lower() not in {".md", ".j2", ".tmpl"}:
            return "blocked_permissions"
        if re.search(
            r"(?im)^\s*(?:permissions|requires|hooks|dependencies|allowed-tools|tools|metadata)\s*:",
            source,
        ):
            return "blocked_permissions"
        if "{%" in source or "{{" in source or "{#" in source:
            return "blocked_template"
        if source.lstrip("\ufeff \n\t\r").startswith("---"):
            if name != "SKILL.md":
                return "blocked_template"
            try:
                document(source)
            except ValueError:
                return "blocked_template"
    return "quarantined"
