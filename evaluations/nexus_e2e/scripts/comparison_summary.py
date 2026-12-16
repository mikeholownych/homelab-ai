"""Validate observed measurements before comparing evaluation arms."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path


def _validate_counts(path: Path, data: dict) -> None:
    counts = data["per_task_pass"]
    if not isinstance(counts, dict) or not counts:
        raise SystemExit(f"{path.name} requires nonempty per_task_pass")
    if data.get("tasks", len(counts)) != len(counts):
        raise SystemExit(f"{path.name} per_task_pass contradicts tasks")
    passes = trials = 0
    for task, value in counts.items():
        if not task.strip() or not isinstance(value, str) or not re.fullmatch(r"[0-9]+/[0-9]+", value):
            raise SystemExit(f"{path.name} has invalid per_task_pass entry")
        try:
            accepted, total = map(int, value.split("/"))
        except ValueError as exc:
            raise SystemExit(f"{path.name} has invalid per_task_pass counts") from exc
        if not total or accepted > total:
            raise SystemExit(f"{path.name} has impossible per_task_pass counts")
        if data.get("reps", total) != total:
            raise SystemExit(f"{path.name} per_task_pass contradicts reps")
        passes += accepted
        trials += total
    if data.get("n_trials", trials) != trials:
        raise SystemExit(f"{path.name} per_task_pass contradicts n_trials")
    if data["accepted_rate"] != round(100 * passes / trials, 1):
        raise SystemExit(f"{path.name} per_task_pass contradicts accepted_rate")


def read_summary(path: Path, *, expected_arm: str | None = None) -> dict:
    def unique_fields(pairs: list[tuple[str, object]]) -> dict:
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise SystemExit(f"{path.name} contains duplicate JSON keys")
        return fields

    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
    if not isinstance(data, dict):
        raise SystemExit(f"{path.name} requires a summary object")
    arm = data.get("arm")
    if not isinstance(arm, str) or not arm.strip():
        raise SystemExit(f"{path.name} requires a nonempty arm")
    if expected_arm is not None and arm != expected_arm:
        raise SystemExit(f"{path.name} must identify arm {expected_arm}")
    for key in ("n_trials", "tasks", "reps"):
        if key in data and (type(data[key]) is not int or data[key] <= 0):
            raise SystemExit(f"{path.name} requires positive {key}")
    if all(key in data for key in ("n_trials", "tasks", "reps")):
        if data["tasks"] * data["reps"] != data["n_trials"]:
            raise SystemExit(f"{path.name} n_trials contradicts tasks and reps")
    for key in ("accepted_rate", "escape_rate", "oracle_coverage_rate", "mean_tokens_per_task"):
        value = data.get(key)
        if value is None and key != "accepted_rate":
            continue
        if (type(value) not in (float, int) or value < 0
                or (isinstance(value, float) and not math.isfinite(value))
                or (key.endswith("_rate") and value > 100)):
            raise SystemExit(f"{path.name} has invalid {key}")
    if "per_task_pass" in data:
        _validate_counts(path, data)
    return data


def require_same_tasks(*summaries: dict | None) -> None:
    task_sets = {frozenset(row["per_task_pass"]) for row in summaries if row and "per_task_pass" in row}
    if len(task_sets) > 1:
        raise SystemExit("per_task_pass must cover the same tasks across comparison arms")
