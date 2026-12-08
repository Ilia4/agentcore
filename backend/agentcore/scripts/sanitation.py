import ast
import re
import tokenize
from collections.abc import Iterable
from io import StringIO

from agentcore.api.errors import ApiError
from agentcore.gateway.events import KNOWN_SECRET

SCANNER_VERSION = "python-static-v1"
RULES = (
    KNOWN_SECRET,
    re.compile(r"-----BEGIN [A-Z ]{0,32}PRIVATE KEY-----", re.I),
    re.compile(r"[a-z][a-z0-9+.-]*://[^\s/'\"]{1,160}:[^\s/@'\"]{1,160}@", re.I),
    re.compile(
        r"(?:[a-z][a-z0-9+.-]*://[^\s/]*\.(?:internal|local|corp)(?:[/:\s'\"\x00]|$))", re.I
    ),
    re.compile(
        r"(?<!\w)(?:[A-Za-z]:[\\/]|\\\\|/(?:home|Users|root|mnt|opt|srv|var|etc|tmp|data)/)"
    ),
    re.compile(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.I),
    re.compile(r"(?<!\w)\+\d[\d ()-]{8,20}\d(?!\w)"),
    re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)"),
    re.compile(r"\b(?:confidential|private[_ -]?data|конфиденциальн\w*)\s*[:=]", re.I),
)
DECLARED_SECRET = re.compile(
    r"\b(?:password|passwd|secret|api[_ -]?key|token|dsn)\s*[:=]\s*['\"]?[^\s'\"=]{4,}",
    re.I,
)

SENSITIVE = re.compile(
    r"(?:^|_)(?:password|passwd|pwd|token|secret|api_?key|private_?key|credential[s]?|"
    r"dsn|database_url|connection_string|email|phone|passport|ssn|full_name|address)(?:_|$)",
    re.I,
)


def _literal_strings(node: ast.AST) -> Iterable[str]:
    for part in ast.walk(node):
        if isinstance(part, ast.BinOp) and isinstance(part.op, ast.Add):
            if isinstance(part.left, ast.Constant) and isinstance(part.right, ast.Constant):
                if isinstance(part.left.value, str) and isinstance(part.right.value, str):
                    yield part.left.value + part.right.value
        if isinstance(part, ast.Constant):
            if isinstance(part.value, str):
                yield part.value
            elif isinstance(part.value, bytes):
                yield part.value.decode("utf-8", errors="replace")


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
        return str(node.slice.value)
    return ""


def _assignments(tree: ast.AST) -> Iterable[tuple[str, ast.AST]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                yield _name(target), node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            yield _name(node.target), node.value
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    yield key.value, value
        elif isinstance(node, ast.keyword) and node.arg is not None:
            yield node.arg, node.value
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            args = node.args
            positional = args.posonlyargs + args.args
            for arg, default in zip(reversed(positional), reversed(args.defaults), strict=False):
                yield arg.arg, default
            for arg, keyword_default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
                if keyword_default is not None:
                    yield arg.arg, keyword_default


def _bound_literal(value: ast.AST) -> bool:
    if isinstance(value, ast.Call):
        # Environment lookups with only a variable name have no embedded value.
        if _name(value.func) in {"getenv", "get"} and len(value.args) == 1 and not value.keywords:
            return False
    return any(text.strip() for text in _literal_strings(value))


def scan_python(code: str, name: str, description: str) -> None:
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        raise ApiError(422, "invalid_python", "Script is not valid Python source.") from None
    samples = (code, name, description, *_literal_strings(tree))
    comments = (
        token.string
        for token in tokenize.generate_tokens(StringIO(code).readline)
        if token.type == tokenize.COMMENT
    )
    if (
        any(rule.search(sample) for sample in samples for rule in RULES)
        or any(DECLARED_SECRET.search(sample) for sample in (name, description, *comments))
        or any(
            SENSITIVE.search(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", target))
            and _bound_literal(value)
            for target, value in _assignments(tree)
        )
    ):
        raise ApiError(422, "sanitation_rejected", "Script failed sanitation.")
