"""Synthetic M00 scenario SY-11. Compare decimals with tolerance."""

import json
import sys
from decimal import Decimal
from pathlib import Path


def run(data):
    tolerance = Decimal(data["tolerance"])
    return [abs(Decimal(left) - Decimal(right)) <= tolerance for left, right in data["rows"]]


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
