"""Synthetic, manually specified oracles. No dependency on tool implementations."""

from agentcore.evaluation.contracts import SuiteInput

SOURCE = "synthetic"


def task(key, category, tool, prompt, inputs, field, expected):
    assertion = (
        {"comparison": "error", "expected_error": "domain_error"}
        if expected is None
        else {"comparison": "exact", "expected": {field: expected}}
    )
    return {
        "task_key": key,
        "family": key,
        "name": key.replace("-", " "),
        "category": category,
        "difficulty": "intermediate",
        "prompt": prompt,
        "input": inputs,
        "assertion": assertion,
        "coverage": tool,
        "source": SOURCE,
        "oracle_method": "manual",
        "oracle_version": "manual-v1",
        "oracle_note": "Synthetic rows independently enumerated before consuming tool results.",
        "required_fields": [field] if expected is not None else [],
        "unordered_fields": [field] if isinstance(expected, list) else [],
    }


def aggregate(key, prompt, rows, operation, expected, groups=(), **extra):
    return task(
        key,
        "aggregation",
        "aggregate_table",
        prompt,
        {
            "rows": rows,
            "operation": operation,
            "value_column": "v",
            "group_by": list(groups),
            **extra,
        },
        "groups",
        [{"keys": k, "value": v, "count": n} for k, v, n in expected],
    )


def comparison(key, prompt, left, right, expected, **extra):
    return task(
        key,
        "comparison",
        "compare_columns",
        prompt,
        {
            "left": left,
            "right": right,
            "keys": ["id"],
            "left_value": "v",
            "right_value": "v",
            **extra,
        },
        "comparisons",
        [
            {"keys": k, "status": s, "left": a, "right": b, "difference": d}
            for k, s, a, b, d in expected
        ],
    )


def join(key, prompt, left, right, mode, pairs, keys=("id",)):
    return task(
        key,
        "join",
        "merge_tables",
        prompt,
        {
            "left": left,
            "right": right,
            "left_keys": list(keys),
            "right_keys": list(keys),
            "how": mode,
        },
        "rows",
        None
        if pairs is None
        else [
            {
                "left": left[a] if a is not None else None,
                "right": right[b] if b is not None else None,
            }
            for a, b in pairs
        ],
    )


def development():
    return [
        aggregate("global-sum", "Сложите все v.", [{"v": 5}, {"v": 7}], "sum", [({}, "12.00", 2)]),
        aggregate(
            "simple-count", "Посчитайте числовые v.", [{"v": 2}, {"v": 3}], "count", [({}, 2, 2)]
        ),
        aggregate(
            "positive-minimum",
            "Найдите минимальное v.",
            [{"v": 3}, {"v": 1}],
            "min",
            [({}, "1.00", 2)],
        ),
        aggregate(
            "positive-maximum",
            "Найдите максимальное v.",
            [{"v": 6}, {"v": 8}],
            "max",
            [({}, "8.00", 2)],
        ),
        comparison(
            "integer-match",
            "Сверьте одинаковые числовые значения.",
            [{"id": 1, "v": 4}],
            [{"id": 1, "v": 4}],
            [([1], "match", 4, 4, "0")],
        ),
        comparison(
            "integer-difference",
            "Найдите расхождение чисел.",
            [{"id": 1, "v": 4}],
            [{"id": 1, "v": 8}],
            [([1], "mismatch", 4, 8, "4")],
        ),
        comparison(
            "right-only-record",
            "Отметьте появившуюся запись.",
            [],
            [{"id": 2, "v": 3}],
            [([2], "right_only", None, 3, None)],
        ),
        comparison(
            "left-only-record",
            "Отметьте удалённую запись.",
            [{"id": 3, "v": 2}],
            [],
            [([3], "left_only", 2, None, None)],
        ),
        join(
            "basic-inner",
            "Соедините совпавшие ID.",
            [{"id": 2}],
            [{"id": 2, "label": "A"}],
            "inner",
            [(0, 0)],
        ),
        join(
            "basic-left",
            "Сохраните все строки слева.",
            [{"id": 2}, {"id": 3}],
            [{"id": 2}],
            "left",
            [(0, 0), (1, None)],
        ),
        join(
            "basic-right",
            "Сохраните все строки справа.",
            [{"id": 4}],
            [{"id": 5}],
            "right",
            [(None, 0)],
        ),
        join("both-empty", "Соедините две пустые таблицы.", [], [], "inner", []),
    ]


def holdout():
    return [
        aggregate(
            "signed-grouped-sum",
            "Посчитайте чистое изменение v по складам.",
            [{"g": "N", "v": -8}, {"g": "N", "v": 3}, {"g": "S", "v": 9}],
            "sum",
            [({"g": "N"}, "-5.00", 2), ({"g": "S"}, "9.00", 1)],
            ("g",),
        ),
        aggregate(
            "count-null-with-zero",
            "Посчитайте заполненные v, ноль считается.",
            [{"v": None}, {"v": 0}],
            "count",
            [({}, 1, 1)],
        ),
        aggregate(
            "round-half-even-down",
            "Выведите среднее v с округлением половин к чётному и двумя знаками.",
            [{"v": 2.5}, {"v": 2.51}],
            "mean",
            [({}, "2.50", 2)],
        ),
        aggregate(
            "null-key-and-null-values",
            "Подведите итог v по группам, сохраняя null как ключ.",
            [{"g": None, "v": 6}, {"g": None, "v": None}, {"g": "Z", "v": None}],
            "sum",
            [({"g": None}, "6.00", 1), ({"g": "Z"}, None, 0)],
            ("g",),
        ),
        aggregate(
            "multi-field-grouping",
            "Суммируйте v для каждой комбинации филиала и месяца.",
            [
                {"g": "A", "m": 1, "v": 2},
                {"g": "A", "m": 2, "v": 1},
                {"g": "B", "m": 1, "v": 3},
                {"g": "A", "m": 1, "v": 4},
            ],
            "sum",
            [
                ({"g": "A", "m": 1}, "6.00", 2),
                ({"g": "A", "m": 2}, "1.00", 1),
                ({"g": "B", "m": 1}, "3.00", 1),
            ],
            ("g", "m"),
        ),
        aggregate(
            "intersect-equality-filters",
            "Оставьте N и active=true, затем вычислите среднее v.",
            [
                {"g": "N", "active": True, "v": 4},
                {"g": "N", "active": True, "v": 8},
                {"g": "N", "active": False, "v": 40},
                {"g": "S", "active": True, "v": 100},
            ],
            "mean",
            [({}, "6.00", 2)],
            filters=[{"column": "g", "equals": "N"}, {"column": "active", "equals": True}],
        ),
        aggregate(
            "filter-eliminates-all",
            "Оставьте только группу W. Верните её сумму, если строки найдены.",
            [{"g": "N", "v": 6}],
            "sum",
            [],
            ("g",),
            filters=[{"column": "g", "equals": "W"}],
        ),
        aggregate(
            "negative-extremum-with-null",
            "Выведите максимум среди заполненных v с тремя знаками.",
            [{"v": -7.3}, {"v": -8.12}, {"v": None}],
            "max",
            [({}, "-7.300", 2)],
            round_digits=3,
        ),
        comparison(
            "inclusive-decimal-threshold",
            "Сверьте v с абсолютным допуском 0.1 включительно.",
            [{"id": "X", "v": 0.1}],
            [{"id": "X", "v": 0.2}],
            [(["X"], "match", 0.1, 0.2, "0.1")],
            tolerance=0.1,
        ),
        comparison(
            "decimal-outside-threshold",
            "Сверьте v с абсолютным допуском 0.04.",
            [{"id": 1, "v": -1.02}],
            [{"id": 1, "v": -1.07}],
            [([1], "mismatch", -1.02, -1.07, "0.05")],
            tolerance=0.04,
        ),
        comparison(
            "case-sensitive-text",
            "Сверьте строки с учётом регистра.",
            [{"id": 1, "v": "East"}],
            [{"id": 1, "v": "east"}],
            [([1], "mismatch", "East", "east", None)],
        ),
        comparison(
            "literal-spaces",
            "Сверьте текст с сохранением пробелов.",
            [{"id": 1, "v": "OK "}],
            [{"id": 1, "v": "OK"}],
            [([1], "mismatch", "OK ", "OK", None)],
        ),
        comparison(
            "shared-null",
            "Сверьте v, два отсутствующих значения совпадают.",
            [{"id": 1, "v": None}],
            [{"id": 1, "v": None}],
            [([1], "match", None, None, None)],
        ),
        comparison(
            "null-versus-zero",
            "Отличите отсутствие числа от нуля.",
            [{"id": 1, "v": None}],
            [{"id": 1, "v": 0}],
            [([1], "mismatch", None, 0, None)],
        ),
        comparison(
            "typed-boolean-versus-number",
            "Сверьте v в исходных типах JSON.",
            [{"id": 1, "v": True}],
            [{"id": 1, "v": 1}],
            [([1], "mismatch", True, 1, None)],
        ),
        comparison(
            "mixed-matched-and-unpaired",
            "Сверьте ключи и отметьте изменения с обеих сторон.",
            [{"id": 2, "v": "base"}, {"id": 1, "v": "v1"}],
            [{"id": 3, "v": None}, {"id": 1, "v": "v1"}],
            [
                ([2], "left_only", "base", None, None),
                ([1], "match", "v1", "v1", None),
                ([3], "right_only", None, None, None),
            ],
        ),
        join(
            "full-three-memberships",
            "Объедините реестры с сохранением всех непарных строк.",
            [{"id": 1}, {"id": 2}],
            [{"id": 2}, {"id": 3}],
            "full",
            [(0, None), (1, 0), (None, 1)],
        ),
        join(
            "inner-disjoint",
            "Покажите только совпадающие ключи из непересекающихся списков.",
            [{"id": 8}],
            [{"id": 9}],
            "inner",
            [],
        ),
        join(
            "left-empty-right",
            "Присоедините пустой справочник сохранив левую таблицу.",
            [{"id": 7, "label": "A"}],
            [],
            "left",
            [(0, None)],
        ),
        join(
            "full-empty-left",
            "Сохраните правые записи при полном соединении с пустой левой таблицей.",
            [],
            [{"id": 1}, {"id": 2}],
            "full",
            [(None, 0), (None, 1)],
        ),
        join(
            "compound-key-collision",
            "Сопоставьте по ID и периоду одновременно.",
            [{"id": 1, "p": 1}, {"id": 1, "p": 2}],
            [{"id": 1, "p": 2}, {"id": 1, "p": 3}],
            "inner",
            [(1, 0)],
            ("id", "p"),
        ),
        join(
            "same-names-keep-both",
            "Соедините таблицы, сохранив одноимённые поля раздельно.",
            [{"id": 1, "v": 5}],
            [{"id": 1, "v": 9}],
            "inner",
            [(0, 0)],
        ),
        join(
            "duplicate-left-rejected",
            "Проверьте уникальность ключей и сообщите ошибку при повторах.",
            [{"id": 1}, {"id": 1}],
            [{"id": 1}],
            "inner",
            None,
        ),
        join(
            "null-key-rejected",
            "Отклоните полный join, если один из ключей отсутствует.",
            [{"id": None}],
            [{"id": 1}],
            "full",
            None,
        ),
    ]


def uncovered():
    rows = [
        ("median", "Найдите медиану чисел.", {"values": [2, 9, 15, 20]}, "median", 12),
        ("weighted-average", "Среднее с весами.", {"values": [2, 6], "weights": [1, 3]}, "mean", 5),
        ("distinct-count", "Посчитайте уникальные элементы.", {"values": [1, 2, 1, 3]}, "count", 3),
        (
            "cartesian-duplicates",
            "Получите все пары при соединении повторяющегося ключа.",
            {"left": ["a", "b"], "right": [1, 2]},
            "pairs",
            [["a", 1], ["a", 2], ["b", 1], ["b", 2]],
        ),
        (
            "running-total",
            "Выведите накопительную сумму в исходном порядке.",
            {"values": [2, 9, -1]},
            "totals",
            [2, 11, 10],
        ),
        (
            "non-equality-filter",
            "Посчитайте значения строго больше 3.",
            {"values": [-1, 3, 5, 6]},
            "count",
            2,
        ),
    ]
    tasks = [
        task(key, "other", None, prompt, inputs, field, value)
        for key, prompt, inputs, field, value in rows
    ]
    tasks[4]["unordered_fields"] = []
    return tasks


def packs() -> list[SuiteInput]:
    return [
        SuiteInput.model_validate(
            {
                "name": f"Synthetic Evaluation Lab — {purpose}",
                "description": "Independent tabular exercises",
                "purpose": purpose,
                "source": SOURCE,
                "tasks": tasks,
                "constraints": ["Synthetic data. Holdout is reserved for independent evaluation."],
            }
        )
        for purpose, tasks in (
            ("development", development()),
            ("holdout", holdout()),
            ("uncovered", uncovered()),
        )
    ]
