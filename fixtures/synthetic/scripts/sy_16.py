"""Synthetic M00 scenario SY-16. Check composite key uniqueness."""

import json
import sys
from collections import Counter
from pathlib import Path


def run(data):
    counts = Counter(map(tuple, data))
    return [list(key) for key, count in counts.items() if count > 1]


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
