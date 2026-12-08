"""Synthetic M00 scenario SY-08. Measure filled value coverage."""

import json
import sys
from pathlib import Path


def run(data):
    filled = sum(bool(value) for value in data)
    return {"filled": filled, "total": len(data), "share": filled / len(data) if data else None}


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
