"""Synthetic M00 scenario SY-24. Read quoted CSV with strict validation."""

import csv
import json
import sys
from io import StringIO
from pathlib import Path


def run(data):
    result = []
    for sample in data:
        try:
            result.append(list(csv.reader(StringIO(sample), strict=True)))
        except csv.Error:
            result.append({"error": "invalid_csv"})
    return result


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as source:
        print(json.dumps(run(json.load(source))))
