"""Synthetic M00 scenario SY-13. Align sheet exports by column names."""

import json
import sys
from pathlib import Path


def run(data):
    return [
        dict(zip(sheet["columns"], row, strict=True)) for sheet in data for row in sheet["rows"]
    ]


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
