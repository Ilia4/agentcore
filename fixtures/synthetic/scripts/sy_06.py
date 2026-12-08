"""Synthetic M00 scenario SY-06. Calculate median per group."""

import json
import sys
from pathlib import Path
from statistics import median


def run(data):
    return [median(group) if group else None for group in data]


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
