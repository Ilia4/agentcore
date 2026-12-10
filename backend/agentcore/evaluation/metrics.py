from collections import Counter, defaultdict
from collections.abc import Sequence
from math import ceil
from random import Random
from statistics import mean, median

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.ai.contracts import Usage
from agentcore.analytics.economics import measured_economy
from agentcore.evaluation.evaluator import Assessment
from agentcore.evaluation.models import (
    BenchmarkTask,
    EvaluationExperiment,
    EvaluationPairRecord,
    EvaluationResult,
    EvaluationRun,
)
from agentcore.evaluation.planning import ExperimentConfiguration

EVALUATED = {"correct", "incorrect", "partial"}
WAITING = {"queued", "running", "pending"}
OBSERVATIONS = ("input_tokens", "output_tokens", "total_tokens", "observed_calls", "wall_ms")


def known_numbers(values: Sequence[int | None]) -> dict:
    observed = [value for value in values if value is not None]
    return {
        "total": sum(observed) if observed else None,
        "known": len(observed),
        "missing": len(values) - len(observed),
        "mean": mean(observed) if observed else None,
        "median": median(observed) if observed else None,
        "p95": sorted(observed)[ceil(len(observed) * 0.95) - 1] if len(observed) >= 20 else None,
    }


def clustered_interval(values: dict[str, list[int]], seed: int) -> list[float] | None:
    averages = [mean(values[task]) for task in sorted(values)]
    if len(averages) < 20:
        return None
    rng = Random(seed)
    draws = sorted(mean(rng.choices(averages, k=len(averages))) for _ in range(1000))
    return [draws[24], draws[974]]


def run_evidence(run: EvaluationRun, result: EvaluationResult | None) -> dict:
    evidence = Usage.model_validate(result.usage) if result and result.usage else None
    trace = Assessment.model_validate(result.assessment).tool_trace if result else None
    return {
        "id": str(run.id),
        "status": run.status,
        "input_tokens": evidence.input_tokens if evidence else None,
        "output_tokens": evidence.output_tokens if evidence else None,
        "total_tokens": evidence.total_tokens if evidence else None,
        "observed_calls": evidence.observed_calls if evidence else None,
        "wall_ms": result.wall_ms if result else None,
        "tool_calls": trace.count("tool_selected") if trace is not None else None,
        "search_hits": trace.count("tool_hit") if trace is not None else None,
        "search_misses": trace.count("tool_miss") if trace is not None else None,
        "fallback": trace.count("fallback_used") if trace is not None else None,
    }


def side_summary(runs: list[dict]) -> dict:
    statuses = Counter(run["status"] for run in runs)
    evaluated = sum(statuses[value] for value in EVALUATED)
    terminal = len(runs) - sum(statuses[value] for value in WAITING)
    return {
        "planned": len(runs),
        "terminal": terminal,
        "evaluated": evaluated,
        "statuses": dict(statuses),
        "correctness": statuses["correct"] / len(runs) if runs else None,
        "correctness_evaluated": statuses["correct"] / evaluated if evaluated else None,
        "success_rate": evaluated / len(runs) if runs else None,
        **{field: known_numbers([run[field] for run in runs]) for field in OBSERVATIONS},
        "cost": None,
        "tool_calls": known_numbers([run.get("tool_calls") for run in runs])["total"],
        "script_submissions": None,
        "search_hits": known_numbers([run.get("search_hits") for run in runs])["total"],
        "search_misses": known_numbers([run.get("search_misses") for run in runs])["total"],
        "fallback": known_numbers([run.get("fallback") for run in runs])["total"],
    }


def difference(a: int | None, b: int | None) -> int | None:
    return a - b if a is not None and b is not None else None


def pair_delta(left: dict, right: dict) -> dict:
    return {
        **{field: difference(left[field], right[field]) for field in OBSERVATIONS},
        "correctness": (int(right["status"] == "correct") - int(left["status"] == "correct"))
        if left["status"] not in WAITING and right["status"] not in WAITING
        else None,
        "cost": None,
    }


def evaluation_metrics(db: Session, experiment: EvaluationExperiment) -> dict:
    cfg = ExperimentConfiguration.model_validate(experiment.configuration["snapshot"], strict=False)
    records = db.execute(
        select(EvaluationPairRecord, BenchmarkTask, EvaluationRun, EvaluationResult)
        .join(BenchmarkTask, BenchmarkTask.id == EvaluationPairRecord.task_id)
        .join(EvaluationRun, EvaluationRun.pair_id == EvaluationPairRecord.id)
        .outerjoin(EvaluationResult, EvaluationResult.run_id == EvaluationRun.id)
        .where(EvaluationPairRecord.experiment_id == experiment.id)
        .order_by(EvaluationPairRecord.position, EvaluationRun.position)
    )
    modes: dict[str, list[dict]] = {"A": [], "B": []}
    by_category: dict[str, dict[str, list[dict]]] = defaultdict(lambda: {"A": [], "B": []})
    rows: dict[str, dict] = {}
    for pair, task, run, result in records:
        category = str(task.specification["category"])
        observed = run_evidence(run, result)
        modes[run.mode].append(observed)
        by_category[category][run.mode].append(observed)
        row = rows.setdefault(
            str(pair.id),
            {
                "id": str(pair.id),
                "task_id": str(task.id),
                "category": category,
                "coverage": task.specification["coverage"],
                "repetition": pair.repetition,
                "first_mode": pair.first_mode,
            },
        )
        row[run.mode] = observed
    paired_tokens: dict[str, list[int]] = defaultdict(list)
    both_correct = 0
    for row in rows.values():
        row["difference"] = pair_delta(row["A"], row["B"])
        row["both_correct"] = row["A"]["status"] == row["B"]["status"] == "correct"
        if row["both_correct"]:
            both_correct += 1
            if (value := row["difference"]["total_tokens"]) is not None:
                paired_tokens[row["task_id"]].append(value)
    summaries = {mode: side_summary(runs) for mode, runs in modes.items()}
    left, right = summaries["A"]["correctness"], summaries["B"]["correctness"]
    quality = (
        None
        if left is None or right is None or experiment.status != "completed"
        else right >= left - cfg.limits.max_correctness_drop
    )
    paired_deltas = [delta for series in paired_tokens.values() for delta in series]
    return {
        "experiment": str(experiment.id),
        "configuration": cfg.model_dump(mode="json"),
        "provenance": cfg.profile.provenance,
        "modes": summaries,
        "categories": {
            category: {key: side_summary(runs) for key, runs in split.items()}
            for category, split in by_category.items()
        },
        "pairs": list(rows.values()),
        "pairs_total": len(rows),
        "independent_tasks": len({row["task_id"] for row in rows.values()}),
        "both_correct": both_correct,
        "correct_pairs_with_tokens": len(paired_deltas),
        "token_differences": known_numbers(
            [row["difference"]["total_tokens"] for row in rows.values()]
        ),
        "correct_pair_token_delta": sum(paired_deltas) if paired_deltas else None,
        "token_difference_ci95_by_task": clustered_interval(paired_tokens, cfg.seed),
        "quality_threshold_met": quality,
        "economy": measured_economy(None, 0, None),
        "limitations": ["Commercial attribution requires independent tool execution evidence."],
    }
