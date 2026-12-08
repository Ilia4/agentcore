"""Synthetic M00 scenario SY-05. Subtract returns from revenue."""

import json
import sys
from pathlib import Path


def run(data):
    return sum(-value if kind == "return" else value for kind, value in data)


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
