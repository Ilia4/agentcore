"""Synthetic M00 scenario SY-17. Normalize spaces in keys."""

import json
import sys
from pathlib import Path


def run(data):
    return [item.strip() or None for item in data]


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
