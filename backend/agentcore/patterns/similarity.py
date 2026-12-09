"""Inspectable similarity with fixed weights and explicit missing evidence."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

ALGORITHM = "patterns-1.1"
WEIGHTS = {"structure": 0.35, "operations": 0.25, "purpose": 0.20, "io": 0.10, "libraries": 0.10}
# Only a fixed vocabulary leaves the description. Matching works in both languages.
VOCABULARY = {
    "sum": ("sum", "total", "сумм", "итог"),
    "group": ("group", "групп", "агрег"),
    "count": ("count", "подсч"),
    "compare": ("compare", "reconcil", "сравн", "свер"),
    "join": ("join", "merge", "соедин", "объедин"),
    "date": ("date", "period", "дат", "период"),
    "median": ("median", "медиан"),
    "mean": ("mean", "average", "средн"),
    "validate": ("validat", "провер"),
    "duplicates": ("duplicat", "дубл"),
    "null": ("null", "missing", "пропуск", "пуст"),
    "round": ("round", "округл"),
    "identifier": ("identifier", "sku", "ключ"),
    "quantity": ("quantity", "qty", "колич"),
    "amount": ("amount", "денеж"),
    "weight": ("weight", "вес"),
    "clean": ("clean", "trim", "очист", "нормал"),
}
ARITHMETIC = {"Add", "Sub", "Mult", "Div", "FloorDiv", "Mod", "Pow", "MatMult"}
HARD_RULES = (
    "currency",
    "units",
    "rounding",
    "rounding_mode",
    "null_policy",
    "duplicates",
    "join_kind",
    "numeric_rules",
    "formula",
    "comparison",
)
FILES = {"csv", "xlsx", "json", "text", "none"}


@dataclass(frozen=True)
class Evidence:
    sha256: str
    normalized: str | None
    features: dict
    purpose: frozenset[str]
    io: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Similarity:
    components: dict[str, float | None]
    score: float
    conflicts: tuple[str, ...]
    match: str

    def accepted(self, threshold: float) -> bool:
        return not self.conflicts and (
            self.match in {"exact", "normalized"} or self.score >= threshold
        )

    def as_dict(self) -> dict:
        return {
            "components": self.components,
            "available": {key: value is not None for key, value in self.components.items()},
            "score": self.score,
            "conflicts": list(self.conflicts),
            "match": self.match,
        }


def description_tags(text: str) -> frozenset[str]:
    words = re.findall(r"[a-zа-яё]+", text[:650].casefold())
    return frozenset(
        key
        for key, prefixes in VOCABULARY.items()
        if any(word.startswith(prefixes) for word in words)
    )


def io_tags(input_type: str | None, output_type: str | None) -> frozenset[str]:
    return frozenset(
        f"{side}:{value}"
        for side, value in (("input", input_type), ("output", output_type))
        if value is not None and value in FILES
    )


def task_count(rows: Iterable[tuple[UUID, str, UUID | None]]) -> int:
    return len({(agent, project, task) for agent, project, task in rows if task is not None})


def _jaccard(a: Iterable[str], b: Iterable[str]) -> float | None:
    first, second = set(a), set(b)
    if not first or not second:
        return None
    return len(first & second) / len(first | second)


def _structure(left: dict, right: dict) -> float | None:
    a, b = left.get("nodes"), right.get("nodes")
    if not a or not b:
        return None
    if left.get("structural") and left["structural"] == right.get("structural"):
        return 1.0
    keys = a.keys() | b.keys()
    return sum(min(a.get(key, 0), b.get(key, 0)) for key in keys) / sum(
        max(a.get(key, 0), b.get(key, 0)) for key in keys
    )


def compare(left: Evidence, right: Evidence) -> Similarity:
    a, b = left.features, right.features
    match = "similarity"
    if left.sha256 == right.sha256:
        match = "exact"
    elif left.normalized and left.normalized == right.normalized:
        match = "normalized"

    components = {
        "structure": _structure(a, b),
        "operations": _jaccard(a.get("operations", []), b.get("operations", [])),
        "purpose": _jaccard(left.purpose, right.purpose),
        "io": _jaccard(left.io, right.io),
        "libraries": _jaccard(
            set(a.get("libraries", [])) - {"other"},
            set(b.get("libraries", [])) - {"other"},
        ),
    }
    semantic_a = a.get("semantic", {})
    semantic_b = b.get("semantic", {})
    conflicts = [
        rule
        for rule in HARD_RULES
        if semantic_a.get(rule) and semantic_b.get(rule) and semantic_a[rule] != semantic_b[rule]
    ]
    operators_a = set(semantic_a.get("operators", [])) & ARITHMETIC
    operators_b = set(semantic_b.get("operators", [])) & ARITHMETIC
    if operators_a and operators_b and operators_a != operators_b:
        conflicts.append("arithmetic")
    score = round(sum(WEIGHTS[key] * (value or 0) for key, value in components.items()), 6)
    return Similarity(components, score, tuple(conflicts), match)
