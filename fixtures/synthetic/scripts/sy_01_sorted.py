"""Synthetic alternative for SY-01 using sorted groups."""

import json
import sys
from itertools import groupby
from pathlib import Path


def run(data):
    ordered = sorted(data, key=lambda row: row[0])
    return {sku: sum(qty for _, qty in rows) for sku, rows in groupby(ordered, lambda row: row[0])}


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
