"""Synthetic M00 scenario SY-15. Classify changes between snapshots."""

import json
import sys
from pathlib import Path


def run(data):
    before, after = map(dict, data)
    return {
        "changed": sorted(key for key in before.keys() & after.keys() if before[key] != after[key]),
        "removed": sorted(before.keys() - after.keys()),
        "added": sorted(after.keys() - before.keys()),
    }


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
