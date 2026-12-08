"""Synthetic M00 scenario SY-19. Normalize decimal separators."""

import json
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path


def run(data):
    result = []
    for value in data:
        try:
            result.append(str(Decimal(value.replace(",", ".")).quantize(Decimal("0.01"))))
        except InvalidOperation:
            result.append(None)
    return result


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
