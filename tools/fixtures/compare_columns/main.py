"""Compare two bounded tables by one or more keys."""

from decimal import Decimal


def cell(value):
    if value is None or type(value) in (str, bool):
        return type(value).__name__, value
    if type(value) in (int, float) and abs(value) <= 10**12:
        return "number", Decimal(str(value))
    raise ValueError("Cells must be finite JSON scalars in the supported range.")


def columns(value, maximum=8):
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= maximum
        or any(not isinstance(key, str) or not key.strip() for key in value)
        or len(set(value)) != len(value)
    ):
        raise ValueError("Choose distinct non-empty column names.")
    return value


def validate_row(row, required):
    if not isinstance(row, dict) or len(row) > 40 or not set(required) <= row.keys():
        raise ValueError("A row does not contain all required columns.")
    for name, value in row.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Column names must be non-empty strings.")
        cell(value)


def table(value):
    if not isinstance(value, list) or len(value) > 300:
        raise ValueError("A table must contain at most 300 rows.")
    return value


def index_rows(rows, keys, required):
    indexed = {}
    for row in table(rows):
        validate_row(row, [*keys, *required])
        if any(row[key] is None for key in keys):
            raise ValueError("Join and comparison keys cannot be null.")
        key = tuple(cell(row[name]) for name in keys)
        if key in indexed:
            raise ValueError("Duplicate key in input table.")
        indexed[key] = row
    return indexed


def run(parameters: dict) -> dict:
    if not isinstance(parameters, dict):
        raise ValueError("Expected parameters object.")
    keys = columns(parameters.get("keys"))
    left_value = parameters.get("left_value")
    right_value = parameters.get("right_value")
    columns([left_value])
    columns([right_value])
    tolerance = parameters.get("tolerance", 0)
    if type(tolerance) not in (float, int) or not 0 <= tolerance <= 10**12:
        raise ValueError("Tolerance must be a nonnegative finite number.")
    threshold = Decimal(str(tolerance))
    left = index_rows(parameters.get("left"), keys, [left_value])
    right = index_rows(parameters.get("right"), keys, [right_value])
    results = []
    for key in dict.fromkeys([*left, *right]):
        a, b = left.get(key), right.get(key)
        a_value = a[left_value] if a is not None else None
        b_value = b[right_value] if b is not None else None
        difference = None
        if a is None:
            status = "right_only"
            key_row = b
        elif b is None:
            status = "left_only"
            key_row = a
        else:
            key_row = a
            first, second = cell(a_value), cell(b_value)
            if first[0] == second[0] == "number":
                delta = abs(first[1] - second[1])
                difference = format(delta, "f")
                status = "match" if delta <= threshold else "mismatch"
            else:
                status = "match" if first == second else "mismatch"
        assert key_row is not None
        results.append(
            {
                "keys": [key_row[name] for name in keys],
                "status": status,
                "left": a_value,
                "right": b_value,
                "difference": difference,
            }
        )
    return {"comparisons": results}
