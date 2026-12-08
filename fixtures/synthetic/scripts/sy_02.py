"""Synthetic M00 scenario SY-02. Sum quantities in a date interval."""

import json
import sys
from pathlib import Path


def run(data):
    return sum(qty for day, qty in data["rows"] if data["start"] <= day <= data["end"])


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
