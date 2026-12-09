"""Fixed static parser. Input is always treated as source text."""

import ast
import json
import sys
from pathlib import PurePosixPath

SAFE_IMPORTS = {
    "__future__",
    "bisect",
    "collections",
    "dataclasses",
    "datetime",
    "decimal",
    "enum",
    "fractions",
    "functools",
    "itertools",
    "math",
    "numbers",
    "operator",
    "re",
    "statistics",
    "string",
    "typing",
}
DENIED_NAMES = {
    "__import__",
    "breakpoint",
    "compile",
    "delattr",
    "eval",
    "exec",
    "getattr",
    "globals",
    "input",
    "locals",
    "open",
    "setattr",
    "vars",
}
DENIED_ATTRIBUTES = {
    "chdir",
    "connect",
    "environ",
    "getenv",
    "popen",
    "read_bytes",
    "read_text",
    "send",
    "socket",
    "system",
    "urlopen",
    "write_bytes",
    "write_text",
}


def inspect(source: str, filename: str) -> list[dict]:
    try:
        tree = ast.parse(source, filename=filename)
    except (SyntaxError, ValueError, RecursionError):
        return [{"code": "invalid_python", "line": 1, "blocker": True}]
    known = SAFE_IMPORTS | (
        {"pytest", "main"} if PurePosixPath(filename).parent.name == "tests" else set()
    )
    nodes: list[tuple[ast.AST, int]] = [(tree, 0)]
    findings = [
        {"code": "module_side_effect", "line": item.lineno, "blocker": True}
        for item in tree.body
        if not isinstance(item, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef))
        and not (isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant))
        and not (
            isinstance(item, (ast.Assign, ast.AnnAssign)) and isinstance(item.value, ast.Constant)
        )
    ][:24]
    if len(findings) == 24:
        return findings
    remaining = 6000
    while nodes:
        item, depth = nodes.pop()
        remaining -= 1
        if remaining < 0 or depth > 55:
            findings.append({"code": "ast_limit", "line": 1, "blocker": True})
            break
        code = None
        if isinstance(item, ast.Import):
            if any(name.name.split(".")[0] not in known for name in item.names):
                code = "import_denied"
        elif isinstance(item, ast.ImportFrom):
            if item.level or not item.module or item.module.split(".")[0] not in known:
                code = "import_denied"
        elif isinstance(item, ast.Name) and item.id in DENIED_NAMES:
            code = "dynamic_or_external_operation"
        elif isinstance(item, ast.Attribute) and (
            item.attr.startswith("__") or item.attr in DENIED_ATTRIBUTES
        ):
            code = "dynamic_or_external_operation"
        elif isinstance(item, (ast.Global, ast.Nonlocal)):
            code = "shared_state"
        if code is not None:
            findings.append({"code": code, "line": getattr(item, "lineno", 1), "blocker": True})
            if len(findings) == 24:
                break
        nodes.extend((child, depth + 1) for child in ast.iter_child_nodes(item))
    return findings


if __name__ == "__main__":
    print(json.dumps(inspect(sys.stdin.buffer.read(64 * 1024 + 1).decode("utf-8"), sys.argv[1])))
