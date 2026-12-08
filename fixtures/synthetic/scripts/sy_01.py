"""Synthetic M00 scenario SY-01. Sum quantities by SKU."""

import json
import sys
from collections import defaultdict
from pathlib import Path


def run(data):
    totals = defaultdict(int)
    for sku, qty in data:
        totals[sku] += qty
    return dict(totals)


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
