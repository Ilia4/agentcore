"""Synthetic M00 scenario SY-07. Rank top positions with ties."""

import json
import sys
from pathlib import Path


def run(data):
    rows = sorted(data["rows"], key=lambda row: (-row[1], row[0]))
    return [name for name, _ in rows[: data["limit"]]]


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
