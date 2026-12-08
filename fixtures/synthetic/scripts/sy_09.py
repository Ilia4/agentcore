"""Synthetic M00 scenario SY-09. Compare keys in two tables."""

import json
import sys
from pathlib import Path


def run(data):
    left, right = map(set, data)
    return {
        "both": sorted(left & right),
        "left": sorted(left - right),
        "right": sorted(right - left),
    }


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
