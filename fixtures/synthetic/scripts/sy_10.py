"""Synthetic M00 scenario SY-10. Join rows with a lookup table."""

import json
import sys
from pathlib import Path


def run(data):
    lookup = dict(data["lookup"])
    return [[key, lookup.get(key)] for key in data["rows"]]


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
