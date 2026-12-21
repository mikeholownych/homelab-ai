"""Contract tests for the IOQ-02 corpus extractor and IOQ-09/10 diagnosis pipeline."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parents[1]
EXTRACT = ROOT / "scripts/ioq-extract-corpus"
DIAGNOSE = ROOT / "scripts/ioq-diagnose"
CORPUS_SCHEMA = ROOT / "schemas/ioq-corpus.schema.json"
CANDIDATE_SCHEMA = ROOT / "schemas/ioq-candidate.schema.json"
SPEC = ROOT / "spec/aihost-system.spec.yml"


def _write_evidence(path: Path) -> None:
    records = [
        {
            "event": "worker_selected", "request_id": "req-a", "worker_id": "ms-s1-hrx-loom-qwen4",
            "route_pool": "loom", "model": "engineering/qwen4-loom", "prompt_tokens": 2048,
            "session_id": "raw-session-123", "messages": [{"role": "user", "content": "SECRET_PROMPT_ALPHA"}],
            "prompt": "SECRET_PROMPT_ALPHA",
        },
        {
            "event": "response_validated", "request_id": "req-a", "worker_id": "ms-s1-hrx-loom-qwen4",
            "completion_tokens": 256, "ttft_ms": 300, "elapsed_ms": 1200, "http_status": 200,
            "termination": "stop", "tool_call_valid": True, "response": "SECRET_RESPONSE_BETA",
            "session_id": "raw-session-123",
        },
        {
            "event": "admission_rejected", "request_id": "req-b", "worker_id": "ms-s1-hrx-loom-qwen4",
            "route_pool": "loom", "prompt_tokens": 8192, "failure_class": "capacity_exhausted",
            "session_id": "raw-session-123", "prompt": "SECRET_PROMPT_REJECTED",
        },
        {
            "event": "response_validated", "request_id": "req-c", "worker_id": "b0-live-strata-deep-worker",
            "route_pool": "deep", "model": "engineering/deep", "prompt_tokens": 9000,
            "completion_tokens": 200, "reasoning_tokens": 4096, "ttft_ms": 800, "elapsed_ms": 5000,
            "http_status": 200, "termination": "reasoning_budget_exhausted",
            "reasoning_budget_exhausted": True, "tool_call_valid": True, "session_id": "raw-session-deep",
            "content": "SECRET_RESPONSE_DEEP",
        },
        {
            "event": "response_validated", "request_id": "req-d1", "worker_id": "b0-live-ornith15-gpu0",
            "route_pool": "ornith15", "model": "engineering/ornith15", "prompt_tokens": 8000,
            "completion_tokens": 100, "ttft_ms": 4000, "elapsed_ms": 5000, "http_status": 200,
            "tool_call_valid": True, "session_id": "raw-session-llama", "prompt": "SECRET_PROMPT_LLAMA",
        },
        {
            "event": "response_validated", "request_id": "req-d2", "worker_id": "b0-live-ornith15-gpu0",
            "route_pool": "ornith15", "model": "engineering/ornith15", "prompt_tokens": 8000,
            "completion_tokens": 100, "ttft_ms": 4000, "elapsed_ms": 5000, "http_status": 200,
            "tool_call_valid": True, "session_id": "raw-session-llama", "response": "SECRET_RESPONSE_LLAMA",
        },
    ]
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")


def _metrics_fixture(path: Path) -> None:
    path.write_text(
        "\n".join([
            "# HELP aihost_admission_surface_rejections_total Admission decisions blocked by surface.",
            "# TYPE aihost_admission_surface_rejections_total counter",
            'aihost_admission_surface_rejections_total{worker_id="ms-s1-hrx-loom-qwen4",reason="context_bucket_full"} 7',
            'aihost_worker_inflight{worker_id="b0-live-ornith15-gpu0"} 0',
            'aihost_gpu_power_watts{instance="ai-5820-01",gpu="0"} 55',
            'aihost_gpu_temperature_celsius{instance="ai-5820-01",gpu="0",sensor="edge"} 68',
        ]) + "\n",
        encoding="utf-8",
    )


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def test_extract_corpus_is_sanitized_schema_valid_and_deterministic(tmp_path):
    evidence = tmp_path / "evidence-chain.jsonl"
    _write_evidence(evidence)
    out_a = tmp_path / "corpus-a.json"
    out_b = tmp_path / "corpus-b.json"
    for out in (out_a, out_b):
        result = _run(str(EXTRACT), "--evidence-jsonl", str(evidence),
                      "--flightlog-dir", str(tmp_path / "missing-flightlogs"),
                      "--out", str(out), "--max-records", "100")
        assert result.returncode == 0, result.stdout + result.stderr
    assert out_a.read_bytes() == out_b.read_bytes()

    corpus = json.loads(out_a.read_text(encoding="utf-8"))
    schema = json.loads(CORPUS_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(corpus)
    text = out_a.read_text(encoding="utf-8")
    for secret in ("SECRET_PROMPT", "SECRET_RESPONSE", "raw-session-123", "SECRET_FILE_CONTENT"):
        assert secret not in text
    assert corpus["summary"]["record_count"] == 5
    assert corpus["source"]["evidence_jsonl_sha256"]
    assert corpus["source"]["flightlog_file_count"] == 0
    by_request = {record["request_id"]: record for record in corpus["records"]}
    assert by_request["req-a"]["session_id"].startswith("sha256:")
    assert by_request["req-a"]["session_id"] != "raw-session-123"
    assert by_request["req-a"]["http_status"] == 200
    assert by_request["req-a"]["workload_bucket"] == "short_nav"
    assert by_request["req-b"]["http_status"] == 429
    assert by_request["req-b"]["retry_or_compaction"] is True
    assert by_request["req-c"]["workload_bucket"] == "deep_reasoning"
    assert by_request["req-c"]["reasoning_tokens"] == 4096
    assert by_request["req-d1"]["workload_bucket"] == "medium_edit"

    baseline = corpus["baseline_e_task"]
    assert {"overall", "by_pool", "by_workload"} <= set(baseline)
    assert baseline["by_pool"]["loom"]["request_count"] == 2
    assert baseline["by_pool"]["loom"]["accept_rate"] == 0.5
    assert baseline["by_pool"]["loom"]["retry_event_count"] == 1
    assert baseline["by_pool"]["loom"]["retry_penalty"] > 0
    assert baseline["by_pool"]["loom"]["wall_clock_p50_ms"] >= 0
    assert baseline["by_pool"]["loom"]["wall_clock_p95_ms"] >= baseline["by_pool"]["loom"]["wall_clock_p50_ms"]
    assert corpus["baseline_e_task"]["overall"]["accepted_task_efficiency"] > 0


def test_diagnose_emits_schema_valid_recommendation_only_candidates(tmp_path):
    evidence = tmp_path / "evidence-chain.jsonl"
    _write_evidence(evidence)
    metrics = tmp_path / "metrics.prom"
    _metrics_fixture(metrics)
    corpus_path = tmp_path / "corpus.json"
    extract = _run(str(EXTRACT), "--evidence-jsonl", str(evidence), "--out", str(corpus_path))
    assert extract.returncode == 0, extract.stdout + extract.stderr
    out_dir = tmp_path / "diagnosis"
    ledger_before = (ROOT / "inventory/production/cais/ledger.jsonl").read_bytes()
    diagnose = _run(str(DIAGNOSE), "--corpus", str(corpus_path), "--metrics-fixture", str(metrics),
                    "--spec", str(SPEC), "--out-dir", str(out_dir))
    assert diagnose.returncode == 0, diagnose.stdout + diagnose.stderr
    report = json.loads((out_dir / "diagnosis-report.json").read_text(encoding="utf-8"))
    triggered = {rule["rule_id"] for rule in report["rules"] if rule["triggered"]}
    assert {"A", "B", "C"} <= triggered
    candidates = sorted(out_dir.glob("candidate-*.json"))
    assert len(candidates) >= 3
    schema = json.loads(CANDIDATE_SCHEMA.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    subsystems = set()
    for path in candidates:
        candidate = json.loads(path.read_text(encoding="utf-8"))
        validator.validate(candidate)
        assert candidate["authorization"] == {
            "mode": "recommendation_only",
            "requires_cais_grant": True,
            "requires_offline_signature": True,
        }
        assert candidate["baseline_spec_digest"] == corpus["spec_digest"]
        assert candidate["baseline_release_manifest_digest"] == corpus["release_manifest_digest"]
        assert candidate["rollback_mutation"]
        assert path.name == f"candidate-{candidate['candidate_id']}.json"
        subsystems.add(candidate["subsystem"])
    assert {"routing_policy", "kv_cache_affinity", "reasoning_budget"} <= subsystems
    # The diagnosis output directory is self-contained; authoritative production state is untouched.
    assert (ROOT / "inventory/production/cais/ledger.jsonl").read_bytes() == ledger_before
