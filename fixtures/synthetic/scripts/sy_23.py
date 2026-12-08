"""Synthetic M00 scenario SY-23. Escape active spreadsheet strings."""

import json
import sys
from pathlib import Path


def run(data):
    return [
        "'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@")) else value
        for value in data
    ]


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
