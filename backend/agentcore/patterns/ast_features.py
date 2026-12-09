"""Fixed child entrypoint: parse bounded text and return only derived features."""

import ast
import json
import re
import sys
from collections import Counter
from hashlib import sha256
from pathlib import PurePath
from typing import Any

MAX_BYTES = 16_384
MAX_NODES = 1600
MAX_DEPTH = 45
LIBRARIES = {
    "csv",
    "pandas",
    "polars",
    "collections",
    "decimal",
    "math",
    "statistics",
    "datetime",
    "openpyxl",
    "itertools",
    "json",
    "re",
}
CALLS = {
    "sum": "sum",
    "groupby": "group",
    "group_by": "group",
    "mean": "mean",
    "average": "mean",
    "median": "median",
    "count": "count",
    "len": "count",
    "min": "min",
    "max": "max",
    "merge": "join",
    "join": "join",
    "concat": "concat",
    "sort_values": "sort",
    "sorted": "sort",
    "drop_duplicates": "deduplicate",
    "duplicated": "detect_duplicates",
    "round": "round",
    "quantize": "round",
    "fillna": "null_fill",
    "fill_null": "null_fill",
    "dropna": "null_drop",
    "drop_nulls": "null_drop",
    "isna": "null_check",
    "is_null": "null_check",
    "read_csv": "csv_input",
    "read_excel": "xlsx_input",
    "to_csv": "csv_output",
    "to_excel": "xlsx_output",
    "strip": "strip",
    "strptime": "parse_date",
    "fromisoformat": "parse_date",
    "replace": "replace",
    "abs": "absolute",
    "Decimal": "decimal",
    "enumerate": "enumerate",
}
CURRENCY = {"USD", "EUR", "RUB", "GBP", "JPY", "CNY"}
UNITS = {"kg", "g", "mg", "m", "cm", "mm", "s", "ms", "hours", "litres"}
ROUNDING = {
    "ROUND_HALF_EVEN",
    "ROUND_HALF_UP",
    "ROUND_HALF_DOWN",
    "ROUND_DOWN",
    "ROUND_UP",
    "ROUND_FLOOR",
    "ROUND_CEILING",
}
JOINS = {"inner", "left", "right", "outer", "full", "semi", "anti", "cross"}
SCOPES = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)


def digest(value: object) -> str:
    return sha256(
        json.dumps(value, ensure_ascii=True, separators=(",", ":"), default=repr).encode()
    ).hexdigest()


def simple_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def locals_of(function: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, int]:
    args = function.args
    names = [arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)]
    names.extend(arg.arg for arg in (args.vararg, args.kwarg) if arg)
    blocked: set[str] = set()
    stack: list[ast.AST] = list(reversed(function.body))
    while stack:
        node = stack.pop()
        if isinstance(node, SCOPES):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                blocked.add(node.name)
            continue
        if isinstance(node, ast.Global | ast.Nonlocal):
            blocked.update(node.names)
        if isinstance(node, ast.Import | ast.ImportFrom):
            blocked.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            blocked.add(node.func.id)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.append(node.id)
        stack.extend(reversed(list(ast.iter_child_nodes(node))))
    return {name: index for index, name in enumerate(dict.fromkeys(names)) if name not in blocked}


def structure(node: ast.AST, local: dict[str, int]) -> Any:
    if isinstance(node, ast.Name):
        return ["Name", local.get(node.id, node.id), type(node.ctx).__name__]
    if isinstance(node, ast.arg):
        return [
            "arg",
            local.get(node.arg, node.arg),
            structure(node.annotation, {}) if node.annotation else None,
        ]
    if isinstance(node, ast.Constant):
        return ["constant", type(node.value).__name__, digest(repr(node.value))]
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        inner = locals_of(node)
        # Decorators/defaults are evaluated outside the function's local scope.
        outer = {
            name: structure(value, local)
            for name, value in ast.iter_fields(node)
            if name not in {"body", "args"} and isinstance(value, ast.AST)
        }
        return [
            type(node).__name__,
            node.name,
            outer,
            structure(node.args, inner),
            [structure(item, local) for item in node.decorator_list],
            [structure(item, inner) for item in node.body],
        ]
    if isinstance(
        node, (ast.ClassDef, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
    ):
        local = {}
    if isinstance(node, ast.arguments):
        return [
            type(node).__name__,
            [
                [name, _field(value, {} if "default" in name else local)]
                for name, value in ast.iter_fields(node)
            ],
        ]
    return [
        type(node).__name__,
        [[name, _field(value, local)] for name, value in ast.iter_fields(node)],
    ]


def _field(value: Any, local: dict[str, int]) -> Any:
    if isinstance(value, ast.AST):
        return structure(value, local)
    if isinstance(value, list):
        return [_field(item, local) for item in value]
    return value


def extract(code: str) -> dict:
    if len(code.encode()) > MAX_BYTES:
        return {"status": "too_complex"}
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return {"status": "invalid_syntax"}
    except (MemoryError, RecursionError, ValueError):
        return {"status": "too_complex"}
    histogram: Counter[str] = Counter()
    libraries: set[str] = set()
    operations: set[str] = set()
    parameters: set[str] = set()
    semantics: dict[str, set[str]] = {}
    stack: list[tuple[ast.AST, int]] = [(tree, 1)]
    count, depth, bindings = 0, 0, 0

    def semantic(key: str, value: str) -> None:
        semantics.setdefault(key, set()).add(value)

    while stack:
        node, level = stack.pop()
        count += 1
        depth = max(depth, level)
        if count > MAX_NODES or level > MAX_DEPTH:
            return {"status": "too_complex"}
        name = type(node).__name__
        histogram[name] += 1
        if isinstance(node, ast.operator | ast.cmpop):
            semantic("operators", name)
        if isinstance(node, ast.Return) and node.value:
            semantic("returns", type(node.value).__name__)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            names = locals_of(node)
            bindings += len(names)
            parameters.add("function_arguments")
            for statement in node.body:
                if isinstance(statement, ast.Return) and isinstance(statement.value, ast.BinOp):
                    expression = statement.value
                    if isinstance(
                        expression.op, ast.Sub | ast.Div | ast.FloorDiv | ast.Mod | ast.Pow
                    ):
                        semantic("formula", digest(structure(expression, names)))
        if isinstance(node, ast.Compare):
            semantic("comparison", ":".join(type(operator).__name__ for operator in node.ops))
        if isinstance(node, ast.Import | ast.ImportFrom):
            imports = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
            )
            libraries.update(
                alias.split(".")[0] if alias.split(".")[0] in LIBRARIES else "other"
                for alias in imports
            )
        if isinstance(node, ast.Call):
            method = simple_name(node.func)
            if method in CALLS:
                operations.add(CALLS[method])
            if method in {"dropna", "drop_nulls", "fillna", "fill_null"}:
                semantic("null_policy", CALLS[method])
            if method in {"drop_duplicates", "duplicated"}:
                semantic("duplicates", CALLS[method])
            if method in {"round", "quantize"}:
                semantic(
                    "rounding",
                    digest(
                        [
                            method,
                            [ast.dump(x) for x in node.args[1:]],
                            [ast.dump(x) for x in node.keywords],
                        ]
                    ),
                )
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
        ):
            parameters.add("column_names")
        if isinstance(node, ast.keyword) and isinstance(node.value, ast.Constant):
            value = node.value.value
            if node.arg == "how" and isinstance(value, str) and value in JOINS:
                semantic("join_kind", "full" if value == "outer" else value)
            if node.arg in {"keep", "validate"}:
                semantic("duplicates", digest(value))
        if isinstance(node, ast.Constant):
            value = node.value
            if type(value) in {int, float, complex}:
                parameters.add("numeric_literals")
                if value not in {0, 1}:
                    semantic("numeric_rules", digest(value))
            if isinstance(value, str):
                if value in CURRENCY:
                    semantic("currency", value)
                if value in UNITS:
                    semantic("units", value)
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                    parameters.add("dates")
                if PurePath(value).suffix.lower() in {".csv", ".xlsx", ".json", ".txt"} or re.match(
                    r"^(?:[A-Za-z]:[\\/]|/|\\\\)", value
                ):
                    parameters.add("file_paths")
        if isinstance(node, ast.Name) and node.id in ROUNDING:
            semantic("rounding_mode", node.id)
        stack.extend((child, level + 1) for child in ast.iter_child_nodes(node))
    return {
        "status": "analyzed",
        "structural": digest(structure(tree, {})),
        "nodes": dict(sorted(histogram.items())),
        "depth": depth,
        "bindings": bindings,
        "operations": sorted(operations),
        "libraries": sorted(libraries),
        "parameters": sorted(parameters),
        "semantic": {kind: sorted(values) for kind, values in sorted(semantics.items())},
    }


if __name__ == "__main__":
    raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    output = {"status": "too_complex"} if len(raw) > MAX_BYTES else extract(raw.decode("utf-8"))
    sys.stdout.write(json.dumps(output, ensure_ascii=True, separators=(",", ":")))
