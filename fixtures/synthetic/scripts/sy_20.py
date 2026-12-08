"""Synthetic M00 scenario SY-20. Check required table columns."""

import json
import sys
from pathlib import Path


def run(data):
    return sorted(set(data["required"]) - set(data["columns"]))


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
