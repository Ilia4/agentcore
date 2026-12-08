"""Synthetic M00 scenario SY-22. Remove exact duplicates in original order."""

import json
import sys
from pathlib import Path


def run(data):
    return [list(row) for row in dict.fromkeys(map(tuple, data))]


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
