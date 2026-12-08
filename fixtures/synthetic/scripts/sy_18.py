"""Synthetic M00 scenario SY-18. Convert dates to ISO."""

import json
import sys
from datetime import datetime
from pathlib import Path


def run(data):
    def parse(value):
        for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(value, fmt).date().isoformat()
            except ValueError:
                continue
        return None

    return [parse(value) for value in data]


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
