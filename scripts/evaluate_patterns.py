"""Measure static matching against independently labelled synthetic pairs."""

import argparse
import json
import tracemalloc
from pathlib import Path
from time import perf_counter

from agentcore.patterns.exact import fingerprint
from agentcore.patterns.similarity import Evidence, Similarity, compare, description_tags, io_tags
from agentcore.patterns.static import inspect_source

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "patterns"
THRESHOLDS = (0.70, 0.75, 0.80, 0.85, 0.90)
SELECTED = 0.80


def evaluate(dataset: str) -> dict:
    fixture = json.loads((FIXTURES / f"{dataset}.json").read_text(encoding="utf-8"))
    if not fixture["synthetic"]:
        raise ValueError("Only synthetic evaluation fixtures are supported.")
    tracemalloc.start()
    start = perf_counter()
    results: list[tuple[dict, Similarity]] = []
    cache: dict[str, dict] = {}
    for pair in fixture["pairs"]:
        evidence = []
        for side in ("left", "right"):
            source = pair[side]
            code = source["code"]
            if code not in cache:
                cache[code] = inspect_source(code)
            result = cache[code]
            if result["status"] != "analyzed":
                raise ValueError("Invalid fixture source.")
            exact = fingerprint(code, "python")
            evidence.append(
                Evidence(
                    exact.original,
                    exact.normalized,
                    result,
                    description_tags(source["description"]),
                    io_tags(*source["io"]),
                )
            )
        results.append((pair, compare(*evidence)))
    duration = perf_counter() - start
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    metrics = {}
    for threshold in THRESHOLDS:
        counts = {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
        mistakes = []
        for pair, result in results:
            actual = result.accepted(threshold)
            expected = pair["compatible"]
            key = ("tp" if expected else "fp") if actual else ("fn" if expected else "tn")
            counts[key] += 1
            if expected != actual:
                mistakes.append(
                    {
                        "id": pair["id"],
                        "type": key,
                        "reason": pair["reason"],
                        "score": result.score,
                        "conflicts": result.conflicts,
                    }
                )
        tp, fp, tn, fn = (counts[key] for key in ("tp", "fp", "tn", "fn"))
        metrics[f"{threshold:.2f}"] = {
            **counts,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None,
            "errors": mistakes,
        }
    return {
        "dataset": dataset,
        "selected_threshold": SELECTED,
        "pair_count": len(results),
        "unique_sources": len(cache),
        "seconds": round(duration, 3),
        "peak_python_bytes_parent": peak,
        "thresholds": metrics,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=("calibration", "holdout"))
    args = parser.parse_args()
    print(json.dumps(evaluate(args.dataset), ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
