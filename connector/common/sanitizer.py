"""Source-side minimization for a single explicitly approved Python file."""

import ast
import re
from collections.abc import Iterator

from .http import ConnectorError

BLOCKED = re.compile(
    r"sk-[\w-]{20,}|gh[pousr]_[A-Za-z0-9]{28,}|github_pat_[\w]{28,}|"
    r"AKIA[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|Bearer\s+[\w.-]{16,}|"
    r"\b(?:password|passwd|secret|api[_ -]?key|credential|token|dsn|"
    r"private[_ -]?data|confidential|конфиденциальн\w*)\s*[:=]|"
    r"(?:[a-z][a-z0-9+.-]*://|(?<!\w)[a-z]:[\\/]|\\\\|"
    r"/(?:home|Users|root|mnt|opt|srv|var|etc|tmp|data)/)|"
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?<!\w)\+\d[\d ()-]{8,20}\d|"
    r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)",
    re.I,
)


def _literal_samples(tree: ast.AST) -> Iterator[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bytes):
                raise ConnectorError("script_blocked")
            if isinstance(node.value, str):
                yield node.value
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            if isinstance(node.left, ast.Constant) and isinstance(node.right, ast.Constant):
                left, right = node.left.value, node.right.value
                if isinstance(left, str) and isinstance(right, str):
                    yield left + right


def validate_source(source: str, *, name: str, description: str) -> None:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        raise ConnectorError("invalid_python") from None
    if (
        any(BLOCKED.search(sample) for sample in (source, name, description))
        or any(len(sample) > 160 or BLOCKED.search(sample) for sample in _literal_samples(tree))
        or any(ord(char) < 32 and char not in "\r\n\t" for char in source)
    ):
        raise ConnectorError("script_blocked")
