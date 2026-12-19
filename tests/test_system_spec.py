"""EPQ-01 authoritative system specification contracts."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import system_spec  # noqa: E402

SPEC_PATH = ROOT / "spec/aihost-system.spec.yml"
SCHEMA_PATH = ROOT / "schemas/system-spec.schema.json"
DOCS_PATH = ROOT / "docs/system-spec.md"


def load_spec():
    return system_spec.load_spec(SPEC_PATH)


def test_schema_and_spec_validate():
    assert system_spec.validate_spec(SPEC_PATH, SCHEMA_PATH, ROOT) == []


def test_spec_parity_with_production_inventory_and_hardware_profiles():
    assert system_spec.diff_inventory(SPEC_PATH, ROOT) == []


def test_spec_captures_active_and_retired_production_truth():
    spec = load_spec()
    workers = spec["workers"]
    mini = workers["ai-5820-01/b0-live-minicpm5-gpu0"]
    assert mini["lifecycle"] == "active"
    assert mini["engine"] == "llama.cpp-sycl"
    assert mini["model_id"] == "MiniCPM5-15B-A2.5B-Q8_0"
    assert mini["artifact_digest"] == (
        "sha256:ae49af3be3980a40dd8761b9674e73b1324ff1e51afe25044ae3480eb2180f03"
    )
    strata = workers["ai-5820-01/b0-live-strata-deep-worker"]
    assert strata["lifecycle"] == "active"
    assert strata["engine"] == "strata"
    assert strata["model_id"] == "qwen3.8-flash-next-coder-iq1_m"
    loom = workers["ai-ms-s1-max-01/ms-s1-hrx-loom-qwen4"]
    assert loom["lifecycle"] == "active"
    assert loom["engine"] == "hrx-loom"
    assert loom["model_id"] == "Qwen/Qwen4-35B-A3B"
    assert spec["hosts"]["ai-p620-01"]["lifecycle"] == "uncommissioned"
    assert spec["platform_baseline"]["platform_release"] == "26.04"
    assert spec["platform_baseline"]["platform_codename"] == "resolute"
    for engine in ("vllm-xpu", "gufo", "llama.cpp-hip", "llama.cpp-vulkan"):
        assert spec["engines"][engine]["lifecycle"] == "retired"
    assert all(
        worker["lifecycle"] == "retired"
        for worker in workers.values()
        if worker["engine"] in {"vllm-xpu", "gufo", "llama.cpp-vulkan"}
    )


def test_generated_docs_match_spec_render():
    assert DOCS_PATH.read_text(encoding="utf-8") == system_spec.render_markdown(load_spec())


def test_schema_rejects_unknown_top_level_field():
    import jsonschema

    spec = load_spec()
    spec["unexpected"] = True
    schema = json.loads(SCHEMA_PATH.read_text())
    errors = list(jsonschema.Draft202012Validator(schema).iter_errors(spec))
    assert any("Additional properties are not allowed" in error.message for error in errors)


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (
            lambda s: s["pools"]["ai-5820-01/minicpm5"].update(context_limit=131073),
            "context_limit exceeds",
        ),
        (
            lambda s: s["pools"]["ai-5820-01/minicpm5"].update(max_concurrency=3),
            "max_concurrency",
        ),
        (
            lambda s: s["models"]["MiniCPM5-15B-A2.5B-Q8_0"].update(source_revision="main"),
            "floating/empty source_revision",
        ),
        (
            lambda s: s["models"]["MiniCPM5-15B-A2.5B-Q8_0"].update(
                artifact_sha256=["not-a-digest"]
            ),
            "artifact_sha256 invalid",
        ),
        (
            lambda s: s["workers"]["ai-5820-01/b0-live-minicpm5-gpu0"].update(
                artifact_digest="sha256:" + "0" * 64
            ),
            "not attested",
        ),
        (
            lambda s: s.update(
                unsupported_configurations=[
                    rule
                    for rule in s["unsupported_configurations"]
                    if rule["id"] != "no-workload-worker-pinning"
                ]
            ),
            "missing mandatory unsupported_configurations",
        ),
        (
            lambda s: s["engines"]["vllm-xpu"].update(lifecycle="active"),
            "must be lifecycle retired",
        ),
    ],
)
def test_validation_rejects_contract_violations(mutate, expected):
    spec = load_spec()
    mutate(spec)
    errors = system_spec.validate_cross_references(spec)
    assert any(expected in error for error in errors), errors


def test_diff_inventory_detects_worker_and_profile_drift():
    inventory = system_spec.load_inventory(ROOT)
    workers = system_spec.active_workers(inventory)
    assert "ai-5820-01/b0-live-minicpm5-gpu0" in workers
    # Mutating a temporary spec copy must report parity failures without touching the repo.
    spec = load_spec()
    spec["workers"]["ai-5820-01/b0-live-minicpm5-gpu0"]["artifact_digest"] = (
        "sha256:" + "f" * 64
    )
    spec["hardware_profiles"]["d5820_dual_b65"]["profile_sha256"] = "0" * 64
    tmp = Path(__file__).parent / ".tmp-system-spec-drift.yml"
    try:
        tmp.write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
        errors = system_spec.diff_inventory(tmp, ROOT)
    finally:
        tmp.unlink(missing_ok=True)
    assert any("profile d5820_dual_b65 hash mismatch" in error for error in errors)
    assert any("worker ai-5820-01/b0-live-minicpm5-gpu0 artifact_digest mismatch" in error
               for error in errors)


def test_cli_validate_diff_and_render_roundtrip(tmp_path):
    stdout = tmp_path / "spec.md"
    assert system_spec.main(["--spec", str(SPEC_PATH), "validate"]) == 0
    assert system_spec.main(["--spec", str(SPEC_PATH), "diff-inventory", "--json"]) == 0
    assert system_spec.main(["--spec", str(SPEC_PATH), "render", "--output", str(stdout)]) == 0
    assert stdout.read_text(encoding="utf-8") == DOCS_PATH.read_text(encoding="utf-8")


def test_active_worker_valid_until_warns_and_expired_fails():
    from datetime import datetime, timezone

    spec = load_spec()
    as_of = datetime(2026, 12, 19, tzinfo=timezone.utc)
    warnings = system_spec.active_worker_valid_until_warnings(spec, as_of=as_of)
    assert len(warnings) >= 4
    assert all("expires in" in warning for warning in warnings)
    assert system_spec.validate_cross_references(spec, as_of=as_of) == []

    expired = copy.deepcopy(spec)
    expired["workers"]["ai-5820-01/b0-live-minicpm5-gpu0"]["valid_until"] = (
        "2026-12-01T00:00:00+00:00"
    )
    errors = system_spec.validate_cross_references(expired, as_of=as_of)
    assert any("valid_until expired" in error for error in errors), errors
    expired_warnings = system_spec.active_worker_valid_until_warnings(expired, as_of=as_of)
    assert any("expired" in warning for warning in expired_warnings)


def test_ansible_preflight_is_read_only():
    tasks = yaml.safe_load((ROOT / "tasks/system_spec_preflight.yml").read_text())
    assert tasks
    names = " ".join(task["name"] for task in tasks)
    assert "Validate" in names and "parity" in names
    for task in tasks:
        command = task["ansible.builtin.command"]["argv"]
        assert "scripts/system_spec.py" in command[1]
        assert command[-1] in {"validate", "diff-inventory"}
        assert task["delegate_to"] == "localhost"
        assert task["changed_when"] is False
        assert task["check_mode"] is False
