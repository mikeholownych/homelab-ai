"""IOQ-1.0 candidate schema, documentation and separation-of-duties contracts."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas/ioq-candidate.schema.json"
SPEC_PATH = ROOT / "docs/IOQ-1.0-SPEC.md"
DOCS_INDEX = ROOT / "docs/README.md"


def valid_candidate() -> dict:
    return {
        "schema_version": "1.0.0",
        "candidate_id": "ioq-loom-admission-20261219-01",
        "created_at": "2026-12-19T00:00:00Z",
        "baseline_spec_digest": "a" * 64,
        "baseline_release_manifest_digest": "b" * 64,
        "target_host": "ai-ms-s1-max-01",
        "target_pool": "loom",
        "target_worker_id": "ms-s1-hrx-loom-qwen4",
        "subsystem": "admission_envelope",
        "hypothesis": "A tighter context-tier concurrency ceiling reduces queueing while preserving accepted throughput.",
        "mutation": {"qualified_envelope": {"65536": {"max_qualified_concurrency": 6}}},
        "rollback_mutation": {"qualified_envelope": {"65536": {"max_qualified_concurrency": 8}}},
        "objective_metrics": {
            "accepted_task_efficiency": 1.04,
            "cais_pass_rate": 1.0,
            "wall_clock_p95_ms": 25000.0,
            "retry_penalty": 0.01,
            "energy_ratio": 1.01,
            "thermal_delta_c": 1.5,
        },
        "authorization": {
            "mode": "recommendation_only",
            "requires_cais_grant": True,
            "requires_offline_signature": True,
        },
    }


def validator() -> jsonschema.Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def test_ioq_candidate_schema_accepts_valid_candidate():
    validator().validate(valid_candidate())


@pytest.mark.parametrize(
    "path,value",
    [
        (("authorization", "requires_cais_grant"), False),
        (("authorization", "requires_offline_signature"), False),
        (("authorization", "mode"), "auto_apply"),
        (("subsystem",), "unknown_subsystem"),
        (("objective_metrics", "cais_pass_rate"), 1.2),
        (("baseline_spec_digest",), 123),
    ],
)
def test_ioq_candidate_schema_rejects_invalid_candidate(path, value):
    candidate = copy.deepcopy(valid_candidate())
    cursor = candidate
    for key in path[:-1]:
        cursor = cursor[key]
    cursor[path[-1]] = value
    with pytest.raises(jsonschema.ValidationError):
        validator().validate(candidate)


def test_ioq_candidate_schema_rejects_extra_fields_and_missing_rollback():
    candidate = valid_candidate()
    candidate["unexpected"] = True
    with pytest.raises(jsonschema.ValidationError):
        validator().validate(candidate)

    candidate = valid_candidate()
    del candidate["rollback_mutation"]
    with pytest.raises(jsonschema.ValidationError):
        validator().validate(candidate)


def test_ioq_spec_covers_work_packages_formula_gates_and_separation_of_duties():
    text = SPEC_PATH.read_text(encoding="utf-8")
    for index in range(1, 17):
        assert f"IOQ-{index:02d}" in text
    assert "E_{task}" in text
    assert "+5%" in text
    assert "+3" in text and "thermal" in text.lower()
    assert "+3%" in text and "accepted" in text.lower()
    assert "zero cais regressions" in text.lower()
    assert "recommendation_only" in text
    assert "cais_cli grant" in text
    assert "inventory/production/" in text
    assert "sign release manifests" in text.lower()
    assert "IOQ-1.0-SPEC.md" in DOCS_INDEX.read_text(encoding="utf-8")
