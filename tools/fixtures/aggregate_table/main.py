"""Group, filter and aggregate bounded synthetic tables."""

from decimal import ROUND_HALF_EVEN, Decimal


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


def run(parameters: dict) -> dict:
    if not isinstance(parameters, dict):
        raise ValueError("Expected parameters object.")
    groups = parameters.get("group_by", [])
    if not isinstance(groups, list):
        raise ValueError("Group columns must be an array.")
    if groups:
        columns(groups)
    value_column = parameters.get("value_column")
    if not isinstance(value_column, str) or not value_column.strip():
        raise ValueError("Choose a numeric value column.")
    operation = parameters.get("operation")
    if operation not in ("sum", "count", "min", "max", "mean"):
        raise ValueError("Unknown aggregation operation.")
    digits = parameters.get("round_digits", 2)
    if type(digits) is not int or not 0 <= digits <= 8:
        raise ValueError("Rounding digits must be an integer from zero to eight.")
    filters = parameters.get("filters", [])
    if not isinstance(filters, list) or len(filters) > 8:
        raise ValueError("Use up to eight equality filters.")
    conditions = []
    for condition in filters:
        if (
            not isinstance(condition, dict)
            or condition.keys() != {"column", "equals"}
            or not isinstance(condition["column"], str)
            or not condition["column"].strip()
        ):
            raise ValueError("Invalid equality filter.")
        conditions.append((condition["column"], cell(condition["equals"])))

    grouped = {}
    needed = [*groups, value_column, *(name for name, _ in conditions)]
    for row in table(parameters.get("rows")):
        validate_row(row, needed)
        value = row[value_column]
        if value is not None and type(value) not in (int, float):
            raise ValueError("Aggregation requires numbers or null.")
        if any(cell(row[name]) != expected for name, expected in conditions):
            continue
        key = tuple(cell(row[name]) for name in groups)
        keys, values = grouped.setdefault(key, ({name: row[name] for name in groups}, []))
        if value is not None:
            values.append(Decimal(str(value)))

    results = []
    quantum = Decimal(1).scaleb(-digits)
    for keys, values in grouped.values():
        count = len(values)
        if operation == "count":
            result = count
        elif not values:
            result = None
        else:
            if operation == "min":
                amount = min(values)
            elif operation == "max":
                amount = max(values)
            else:
                amount = sum(values, Decimal(0))
                if operation == "mean":
                    amount /= count
            result = str(amount.quantize(quantum, rounding=ROUND_HALF_EVEN))
        results.append({"keys": keys, "value": result, "count": count})
    return {"groups": results}
