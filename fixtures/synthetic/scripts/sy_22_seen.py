"""Synthetic alternative for SY-22 using a set."""

import json
import sys
from pathlib import Path


def run(data):
    seen = set()
    rows = []
    for row in data:
        key = tuple(row)
        if key not in seen:
            rows.append(row)
            seen.add(key)
    return rows


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
