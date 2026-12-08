"""Synthetic M00 scenario SY-04. Calculate weighted mean price."""

import json
import sys
from decimal import Decimal
from pathlib import Path


def run(data):
    results = []
    for group in data:
        weight = sum(qty for _, qty in group)
        value = sum(Decimal(price) * qty for price, qty in group)
        results.append(str((value / weight).quantize(Decimal("0.01"))) if weight else None)
    return results


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
