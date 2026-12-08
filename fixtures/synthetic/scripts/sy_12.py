"""Synthetic M00 scenario SY-12. Find conflicting and exact duplicates."""

import json
import sys
from collections import defaultdict
from pathlib import Path


def run(data):
    seen = defaultdict(set)
    exact = 0
    for key, value in data:
        exact += value in seen[key]
        seen[key].add(value)
    return {"conflicts": sorted(key for key, vals in seen.items() if len(vals) > 1), "exact": exact}


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
