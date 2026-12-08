"""Synthetic M00 scenario SY-03. Aggregate by location and SKU."""

import json
import sys
from itertools import groupby
from pathlib import Path


def run(data):
    groups = sorted(data, key=lambda row: row[:2])
    return [
        [*key, sum(row[2] for row in rows)]
        for key, rows in groupby(groups, key=lambda row: row[:2])
    ]


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
