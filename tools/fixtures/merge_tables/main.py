"""Join bounded tables while preserving the original field names."""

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
    left_keys = columns(parameters.get("left_keys"))
    right_keys = columns(parameters.get("right_keys"))
    if len(left_keys) != len(right_keys):
        raise ValueError("Key lists must both have the same size.")
    how = parameters.get("how", "inner")
    if how not in ("inner", "left", "right", "full"):
        raise ValueError("Unknown join mode.")
    left = index_rows(parameters.get("left"), left_keys, [])
    right = index_rows(parameters.get("right"), right_keys, [])
    if how == "inner":
        keys = [key for key in left if key in right]
    elif how == "left":
        keys = list(left)
    elif how == "right":
        keys = list(right)
    else:
        keys = list(dict.fromkeys([*left, *right]))
    return {"rows": [{"left": left.get(key), "right": right.get(key)} for key in keys]}
