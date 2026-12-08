"""Synthetic M00 scenario SY-21. Validate enumeration values."""

import json
import sys
from pathlib import Path


def run(data):
    allowed = set(data["allowed"])
    return [value for value in data["rows"] if value not in allowed]


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
