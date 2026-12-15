"""Validate observed measurements before comparing evaluation arms."""
from __future__ import annotations

import json
import math
from pathlib import Path


def read_summary(path: Path, *, expected_arm: str | None = None) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit(f"{path.name} requires a summary object")
    arm = data.get("arm")
    if not isinstance(arm, str) or not arm.strip():
        raise SystemExit(f"{path.name} requires a nonempty arm")
    if expected_arm is not None and arm != expected_arm:
        raise SystemExit(f"{path.name} must identify arm {expected_arm}")
    if "n_trials" in data and (type(data["n_trials"]) is not int or data["n_trials"] <= 0):
        raise SystemExit(f"{path.name} requires positive n_trials")
    for key in ("accepted_rate", "escape_rate", "oracle_coverage_rate", "mean_tokens_per_task"):
        value = data.get(key)
        if value is None and key != "accepted_rate":
            continue
        if (type(value) not in (float, int) or value < 0
                or (isinstance(value, float) and not math.isfinite(value))
                or (key.endswith("_rate") and value > 100)):
            raise SystemExit(f"{path.name} has invalid {key}")
    return data
