from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
from jsonschema import Draft202012Validator, FormatChecker
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
HARNESS_PATH = REPO_ROOT / "roles/benchmarking/files/run_benchmark.py"
SCHEMA_DIR = REPO_ROOT / "schemas"
VALIDATE_SCRIPT = REPO_ROOT / "scripts/validate_contract.py"
RUN_ID = "20260923T000000Z-abcd1234"


def load_harness():
    spec = importlib.util.spec_from_file_location("run_benchmark", HARNESS_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_yaml(relpath: str):
    return yaml.safe_load((REPO_ROOT / relpath).read_text(encoding="utf-8"))


def load_validate_contract():
    spec = importlib.util.spec_from_file_location("validate_contract", VALIDATE_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_schema(name: str) -> dict:
    return json.loads((SCHEMA_DIR / f"{name}.schema.json").read_text(encoding="utf-8"))


def validate(schema_name: str, doc: dict) -> list[str]:
    validator = Draft202012Validator(load_schema(schema_name), format_checker=FormatChecker())
    return sorted(validator.iter_errors(doc), key=lambda error: list(error.absolute_path))  # type: ignore[no-any-return]


def base_args(mod, **overrides) -> argparse.Namespace:
    kwargs = {
        "profile": "small",
        "hostname": "ai-5820-01",
        "git_sha": "0123456789abcdef0123456789abcdef01234567",
        "runtime": "vllm",
        "base_url": "http://127.0.0.1:1",
        "auth_env_file": None,
        "api_key_env": "VLLM_API_KEY",
        "model": "cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit",
        "revision": "main",
        "artifact_sha256": "0" * 64,
        "quantization": "AWQ-4bit",
        "prompt": "Write a short sentence about efficient inference.",
        "prompt_suffix": "",
        "max_new_tokens": 32,
        "iterations": 1,
        "duration": 2.0,
        "request_timeout": 5.0,
        "tensor_parallelism": 1,
        "context_window_tokens": 4096,
        "gpu_count": 1,
        "psu_capacity_watts": 1000.0,
        "gpu_tdp_watts": 225.0,
        "system_base_power_watts": 250.0,
        "power_headroom_pct": 20.0,
        "abort_temperature_c": 90.0,
        "run_id": RUN_ID,
        "baseline_id": "B0",
        "config_id": "b0",
        "git_dirty": False,
        "generated_at": "2026-09-23T00:00:00Z",
        "prompt_class": "short",
        "output_class": "short",
        "concurrency": 1,
        "requests": 1,
        "warmup_requests": 0,
        "max_deviation_pct": 5.0,
        "correctness_sentinel": False,
        "service_unit": "vllm.service",
        "container_name": "vllm-xpu",
    }
    kwargs.update(overrides)
    return argparse.Namespace(**kwargs)


def full_identity(mod) -> dict:
    return {
        "boot_id": "ae00235f-d992-4926-b6cd-5f3c60396aca",
        "systemd_invocation_id": "d279b0c9757240ac8b89695cbde627a6",
        "systemd_nrestarts": 0,
        "systemd_active_state": "active",
        "container_id": "1ede1ad090a9",
        "image_ref": "localhost/vllm-openai-xpu:v0.9.1",
        "image_digest": "sha256:4bdfd5b928b4a6a95c92b1edc861f13587a797a32db8c1bc96ca4e2c0d58629d",
        "model_observed": ["cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit"],
        "model_expected": "cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit",
        "gpu_identity": [
            {"gpu_index": 0, "card": "card1", "pci_address": "0000:51:00.0",
             "driver": "xe", "vendor": "8086", "device": "e222", "hwmon": "hwmon4"},
            {"gpu_index": 1, "card": "card2", "pci_address": "0000:93:00.0",
             "driver": "xe", "vendor": "8086", "device": "e222", "hwmon": "hwmon5"},
        ],
        "service_unit": "vllm.service",
        "api_key_configured": True,
    }


def measured_record(i: int, *, warmup: bool = False, ttft_ms: float = 40.0) -> dict:
    return {
        "status": "ok",
        "sample_class": "warmup" if warmup else "measured",
        "http_status": 200,
        "ttft_ms": ttft_ms,
        "completion_tokens": 128,
        "prompt_tokens": 4102,
        "generation_seconds": 3.2,
        "elapsed_seconds": 3.4,
        "generation_tokens_per_second": 40.0,
        "finish_reason": "stop",
        "request_id": f"req-{i:04d}",
        "inter_token_latency_ms": [30.0, 28.0, 31.0],
    }


# --------------------------------------------------------------------------- A

def test_real_pass_run_card_validates_against_schema():
    mod = load_harness()
    doc = mod.build_benchmark_document(
        profile_name="small", hostname="ai-5820-01",
        git_sha="0123456789abcdef0123456789abcdef01234567",
        simulated=False, model_id="cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit",
        revision="main", quantization="AWQ-4bit", gpu_count=2, tensor_parallelism=2,
        context_window_tokens=4096, duration_seconds=30.0, status="PASS", mode="real",
        runtime="vllm", benchmark_run_id=RUN_ID, baseline_id="B0", config_id="b0",
        identity=full_identity(mod),
        workload=mod.build_workload_document(
            RUN_ID, {"observed_tokens": 4102, "deviation_tokens": 6, "deviation_pct": 0.1,
                     "token_source": "server_tokenize", "tokenize_endpoint": "/tokenize",
                     "prompt_text": "// b0 workload block\n" * 40},
            "medium", "short", 512, 1, 20, 5, 5.0, "cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit",
            profile="small"),
        safety=mod.default_safety_block("real", "vllm"),
        metrics={"generation_tokens_per_second": 42.1, "ttft_ms": 35.8,
                 "gpu_temperature_c": 77, "system_ram_gib": 5},
        validity={"state": "VALID", "reasons": [], "interrupted": False},
    )
    errors = validate("benchmark", doc)
    assert not errors, [f"{e.message} @ {list(e.absolute_path)}" for e in errors]
    assert doc["status"] == "PASS"
    assert doc["identity"] is not None and doc["workload"] is not None


def test_component_documents_validate_against_component_schemas():
    mod = load_harness()
    identity = full_identity(mod)
    system = {"hostname": "ai-5820-01", "bios_version": "S0KT99A",
              "kernel_version": "6.12.0-amd64", "intel_runtime_version": "1.5.1",
              "level_zero_version": "1.19.0", "pytorch_version": "2.8.0+xpu",
              "vllm_version": "0.9.1", "llama_commit": "abc1234def5678"}
    prompt = {"observed_tokens": 4102, "deviation_tokens": 6, "deviation_pct": 0.1,
              "token_source": "server_tokenize", "tokenize_endpoint": "/tokenize",
              "prompt_text": "// b0 workload block\n" * 40}
    pairs = [
        ("benchmark-environment", mod.build_environment_document(RUN_ID, identity, "ai-5820-01", system)),
        ("benchmark-workload", mod.build_workload_document(
            RUN_ID, prompt, "medium", "short", 512, 1, 20, 5, 5.0,
            "cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit", profile="small")),
        ("benchmark-metrics", mod.build_metrics_document(RUN_ID, [measured_record(0)])),
        ("benchmark-validity", mod.build_validity_document(RUN_ID, {"state": "VALID", "reasons": []})),
    ]
    for name, doc in pairs:
        errors = validate(name, doc)
        assert not errors, f"{name}: {[e.message for e in errors]}"


# --------------------------------------------------------------------------- B

def test_cli_real_mode_requires_model_attribute():
    result = subprocess.run(
        [sys.executable, str(HARNESS_PATH), "--mode", "real",
         "--base-url", "http://127.0.0.1:1", "--output", "/tmp/never-written.json"],
        capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"},
    )
    assert result.returncode == 2
    assert "--model is required" in result.stderr


def test_playbook_and_inventory_wire_b0_identity():
    tasks = load_yaml("roles/benchmarking/tasks/main.yml")
    run = next(task for task in tasks if task.get("name") == "Run inference benchmark harness")
    argv = str(run["ansible.builtin.command"]["argv"])
    for flag in ("--model", "--baseline-id", "--config-id", "--service-unit",
                 "--prompt-class", "--output-class", "--concurrency", "--requests",
                 "--warmup-requests", "--max-deviation-pct", "--evidence-dir"):
        assert flag in argv, f"playbook must pass {flag}"
    defaults = load_yaml("roles/benchmarking/defaults/main.yml")
    assert defaults["benchmarking_baseline_id"] == "B0"
    assert defaults["benchmarking_model"] == "cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit"
    production = load_yaml("inventory/production/host_vars/ai-5820-01.yml")
    lab = load_yaml("inventory/lab/host_vars/ai-5820-test-01.yml")
    for host_vars in (production, lab):
        assert host_vars["benchmarking_baseline_id"] == "B0"
        assert host_vars["benchmarking_model"] == defaults["benchmarking_model"]
        assert host_vars["benchmarking_quantization"] == "AWQ-4bit"
    assert production["benchmarking_service_unit"] == "vllm.service"


def test_b0_matrix_file_is_self_consistent():
    matrix = json.loads((REPO_ROOT / "roles/benchmarking/files/b0-matrix.json").read_text())
    points = matrix["load_points"]
    assert [p["id"] for p in points] == matrix["matrix"]["order"]
    assert len(points) == 11
    expected_classes = {"short", "medium", "large", "very_large", "max_near_window"}
    for point in points:
        assert point["prompt_class"] in expected_classes
        assert point["prompt_tokens"] + point["output_tokens"] <= 65536
        assert point["concurrency"] >= 1 and point["requests"] >= 1
    identity = matrix["matrix"]["frozen_identity"]
    assert identity["model"] == "cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit"
    assert identity["tensor_parallel_size"] == 2
    assert identity["max_model_len"] == 65536
    assert matrix["matrix"]["global_stop_conditions"]
    assert matrix["matrix"]["elimination_rule"]["code"] == "DEVICE_ERROR_BUDGET_EXCEEDED"
    assert "throughput floor" not in matrix["matrix"]["elimination_rule"]["condition"]


@pytest.mark.parametrize("throughput", [0.5, 1.0, 4.0, 8.0])
def test_low_throughput_is_valid_and_not_evaluated(throughput):
    mod = load_harness()
    validity = mod.compute_validity("PASS", [])
    doc = mod.build_benchmark_document(
        status="PASS", mode="real", runtime="vllm", validity=validity,
        benchmark_run_id=RUN_ID, identity=full_identity(mod),
        workload={"workload_id": "b0-medium-short-c1"},
        metrics={"generation_tokens_per_second": throughput},
    )
    assert doc["validity"]["state"] == "VALID"
    assert doc["validity"]["performance_assessment"] == "NOT_EVALUATED"
    assert doc["telemetry"]["generation_tokens_per_second"]["observed"]["value"] == throughput


def test_validity_rejects_performance_failure_reason():
    validate_contract = load_validate_contract()
    payload = {
        "status": "PASS", "simulated": False, "identity": {}, "workload": {},
        "failure_criteria": [],
        "validity": {"state": "VALID", "reasons": [
            {"code": "LOW_THROUGHPUT", "detail": "below reference"}
        ]},
    }
    errors = validate_contract.validate_benchmark_payload(payload)
    assert any("performance observation" in error for error in errors)


# --------------------------------------------------------------------------- C

def test_sampler_fails_closed_without_hwmon():
    mod = load_harness()
    sampler = mod.TelemetrySampler(interval_sec=0.01)
    sampler.sample_once()
    if not mod.discover_gpu_hwmons():
        assert sampler.telemetry_source == "unavailable"
        assert sampler.max_temperature() is None
        assert sampler.required_sensor_present is False


def test_real_run_without_server_is_not_run_not_fabrication(monkeypatch):
    mod = load_harness()
    fake_devices(mod, monkeypatch)
    args = base_args(mod, requests=1, concurrency=1, warmup_requests=0)
    doc, records, metrics_doc = mod.run_real_benchmark(args)
    assert doc["status"] == "NOT_RUN"
    assert doc["simulated"] is False
    assert doc["failure_criteria"] == []
    assert doc["validity"]["state"] == "INVALID"
    codes = {r["code"] for r in doc["validity"]["reasons"]}
    assert "SERVICE_UNREACHABLE" in codes
    assert metrics_doc["counts"]["failed"] > 0
    assert any(r.get("status") != "ok" for r in records)


# --------------------------------------------------------------------------- D

def test_metrics_distributions_include_percentiles_and_itl():
    mod = load_harness()
    records = [measured_record(0, ttft_ms=35.0), measured_record(1, ttft_ms=40.0),
               measured_record(2, ttft_ms=39.0), measured_record(3, warmup=True)]
    metrics = mod.build_metrics_document(RUN_ID, records)
    dist = metrics["distributions"]
    for key in ("ttft_ms", "inter_token_latency_ms", "end_to_end_ms", "decode_tokens_per_second"):
        for pct in ("p50", "p95", "p99"):
            assert dist[key][pct] is not None, f"{key}.{pct} missing"
    assert metrics["counts"]["measured"] == 3
    assert metrics["counts"]["warmup"] == 1


# --------------------------------------------------------------------------- E

def test_prefill_never_reported_as_derived():
    mod = load_harness()
    metrics = mod.build_metrics_document(RUN_ID, [measured_record(0)])
    assert metrics["prefill"]["classification"] == "UNSUPPORTED"
    assert metrics["prefill"]["tokens_per_second"] is None
    assert "never" in metrics["prefill"]["reason"].lower()
    assert not validate("benchmark-metrics", metrics)


def test_workload_classes_span_context_window():
    mod = load_harness()
    window = 65536
    for prompt_class in ("short", "medium", "large", "very_large", "max_near_window"):
        target = mod.PROMPT_CLASSES[prompt_class]
        assert target >= 1024 and target < window
    assert set(mod.OUTPUT_CLASSES) == {"tiny", "short", "medium", "large"}


def test_concurrency_bounds_enforced():
    result = subprocess.run(
        [sys.executable, str(HARNESS_PATH), "--mode", "real", "--model", "m",
         "--base-url", "http://127.0.0.1:1", "--concurrency", "0"],
        capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"},
    )
    assert result.returncode == 2
    assert "--concurrency must be at least 1" in result.stderr


# --------------------------------------------------------------------------- F

def test_environment_document_binds_identity_chain():
    mod = load_harness()
    identity = full_identity(mod)
    system = {"hostname": "ai-5820-01", "bios_version": "S0KT99A",
              "kernel_version": "6.12.0-amd64", "vllm_version": "0.9.1"}
    env = mod.build_environment_document(RUN_ID, identity, "ai-5820-01", system)
    ident = env["identity"]
    assert ident["boot_id"] == "ae00235f-d992-4926-b6cd-5f3c60396aca"
    assert ident["systemd_invocation_id"] == "d279b0c9757240ac8b89695cbde627a6"
    assert ident["container_id"] == "1ede1ad090a9"
    assert ident["image_digest"].startswith("sha256:")
    assert ident["service"]["unit"] == "vllm.service"
    assert ident["service"]["active_state"] == "active"
    assert ident["service"]["nrestarts"] == 0
    assert [g["pci_address"] for g in ident["gpu_identity"]] == ["0000:51:00.0", "0000:93:00.0"]
    assert ident["versions"]["api_key_configured"] is True


def test_identity_fail_closed_requires_bindings():
    mod = load_harness()
    assert mod.identity_requires_fail_closed({}, 1)
    assert mod.identity_requires_fail_closed(full_identity(mod), 2) == []


# --------------------------------------------------------------------------- G

def test_sentinel_is_deterministic_and_checked():
    mod = load_harness()
    first = mod.build_sentinel("medium", RUN_ID)
    second = mod.build_sentinel("medium", RUN_ID)
    assert first == second and first.startswith("RESPONSE_MARKER_")
    assert mod.build_sentinel("medium", "20260923T000000Z-00000000") != first


def test_sentinel_correctness_failure_records_invalid():
    mod = load_harness()
    validity = mod.compute_validity("FAIL", [{"code": "CORRECTNESS_FAILURE", "detail": "all responses invalid"}])
    doc = mod.build_benchmark_document(
        status="FAIL", mode="real", runtime="vllm", validity=validity,
        benchmark_run_id=RUN_ID, identity=full_identity(mod),
        workload={"workload_id": "b0-medium-short-c1"},
    )
    assert doc["validity"]["state"] == "INVALID"
    assert any(r["code"] == "CORRECTNESS_FAILURE" for r in doc["validity"]["reasons"])


# --------------------------------------------------------------------------- I

def test_warmup_records_excluded_from_metrics():
    mod = load_harness()
    records = [measured_record(0, warmup=True), measured_record(1, warmup=True),
               measured_record(2), measured_record(3), measured_record(4)]
    metrics = mod.build_metrics_document(RUN_ID, records)
    assert metrics["counts"]["measured"] == 3
    assert metrics["counts"]["warmup"] == 2
    assert metrics["distributions"]["ttft_ms"]["count"] == 3


def test_deterministic_filler_hits_exact_char_budget():
    mod = load_harness()
    budget = int(1024 * 3.8)
    filler = mod._deterministic_filler(1024, 3.8, "b0-short-1024")
    assert len(filler) == budget
    assert filler.startswith("// b0-short-1024")


def test_prompt_calibration_iterates_to_deviation_bound(monkeypatch):
    mod = load_harness()
    state = {"calls": 0}

    def fake_tokenize(base_url, api_key, model, prompt, timeout_sec=30.0):
        state["calls"] += 1
        cpt = state["calls"]
        ratio = 3.8 - 0.05 * cpt
        return {"ok": True, "count": max(int(len(prompt) / ratio), 1), "endpoint": "/tokenize"}

    monkeypatch.setattr(mod, "tokenize_prompt", fake_tokenize)
    result = mod.build_deterministic_prompt(
        prompt_class="short", target_tokens=1024,
        base_url="http://127.0.0.1:8000", api_key=None,
        model="m", max_deviation_pct=5.0,
    )
    assert result["token_source"] == "server_tokenize"
    assert result["deviation_pct"] <= 5.0
    assert state["calls"] >= 2


def test_prompt_suffix_is_appended_and_resized(monkeypatch):
    mod = load_harness()
    monkeypatch.setattr(mod, "tokenize_prompt", lambda *a, **k: {"ok": False})
    result = mod.build_deterministic_prompt(
        prompt_class="medium", target_tokens=4096,
        base_url="http://127.0.0.1:8000", api_key=None, model="m",
        suffix="\n\nExplain the code above in detail.",
    )
    assert result["prompt_text"].endswith("\n\nExplain the code above in detail.")
    assert result["observed_tokens"] == max(int(len(result["prompt_text"]) / 3.8), 1)


def test_fixed_custom_prompt_accepts_suffix(monkeypatch):
    mod = load_harness()
    monkeypatch.setattr(mod, "tokenize_prompt", lambda *a, **k: {"ok": False})
    result = mod.build_deterministic_prompt(
        prompt_class="fixed_custom", target_tokens=1024,
        base_url="http://127.0.0.1:8000", api_key=None, model="m",
        suffix=" Be detailed.",
    )
    assert result["prompt_text"].endswith("Be detailed.")


# --------------------------------------------------------------------------- J

def test_thermal_abort_sampler_stops(monkeypatch):
    mod = load_harness()
    monkeypatch.setattr(mod, "discover_gpu_topology",
                        lambda: [{"card": "card1", "hwmon": "hwmonFake"}])
    monkeypatch.setattr(mod, "_gpu_max_temp_c", lambda hwmon: 95.0)
    sampler = mod.TelemetrySampler(interval_sec=0.01, abort_threshold_c=90.0)
    sampler.run()
    assert sampler.aborted is True
    assert sampler.max_temperature() == 95.0
    assert sampler.required_sensor_present is True


def test_thermal_abort_reason_code_is_in_failure_taxonomy():
    mod = load_harness()
    assert "THERMAL_ABORT" in mod.FAILURE_TAXONOMY
    validity = mod.compute_validity(
        "FAIL", [{"code": "THERMAL_ABORT", "detail": mod.FAILURE_TAXONOMY["THERMAL_ABORT"]}]
    )
    assert validity["state"] == "INVALID"


def test_power_budget_over_refusal_respects_not_run():
    mod = load_harness()
    args = base_args(mod, gpu_count=2, gpu_tdp_watts=300.0, psu_capacity_watts=750.0,
                     system_base_power_watts=200.0, power_headroom_pct=10.0)
    doc, records, metrics_doc = mod.run_real_benchmark(args)
    assert doc["safety"]["power_budget"]["status"] == "refused"
    assert doc["status"] == "NOT_RUN"
    assert doc["failure_criteria"] == []
    codes = {r["code"] for r in doc["validity"]["reasons"]}
    assert "POWER_BUDGET_EXCEEDED" in codes
    assert records == []


# --------------------------------------------------------------------------- L/M

def test_evidence_bundle_immutable_rejects_duplicate_run_id(tmp_path):
    mod = load_harness()
    docs = {"manifest": {"benchmark_run_id": RUN_ID}, "validity": {"state": "VALID"}}
    mod.write_run_evidence(tmp_path, RUN_ID, docs)
    with pytest.raises(FileExistsError):
        mod.write_run_evidence(tmp_path, RUN_ID, docs)


def test_simulated_projection_isolated_and_non_authoritative(tmp_path):
    mod = load_harness()
    doc = mod.run_simulated_benchmark(base_args(mod))
    assert doc["status"] == "SIMULATED_PASS"
    paths = mod.write_simulated_projection(tmp_path, doc)
    assert "benchmarks/simulated/benchmark.json" in str(paths["benchmark"])
    index = json.loads(Path(paths["index"]).read_text())
    assert index["authoritative"] is False
    assert "Not physical acceptance evidence" in index["note"]
    assert not (tmp_path / "benchmarks" / RUN_ID).exists()


def test_run_card_carries_run_id_and_harness_identity():
    mod = load_harness()
    doc = mod.build_benchmark_document(
        status="SIMULATED_PASS", mode="simulated", runtime="simulated",
        benchmark_run_id="20260923T000000Z-feedface",
        raw_artifacts={"requests_jsonl": "raw/requests.jsonl"},
    )
    assert re.match(r"^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}$", doc["benchmark_run_id"])
    assert doc["harness"]["version"]
    assert re.match(r"^[0-9a-f]{64}$", doc["harness"]["source_sha256"])
    assert re.match(r"^[0-9a-f]{40}$", doc["git_sha"])


def test_validate_contract_accepts_benchmark_fixture_end_to_end():
    fixture = REPO_ROOT / "tests/fixtures/schemas/benchmark.valid.json"
    result = subprocess.run(
        [sys.executable, str(VALIDATE_SCRIPT), "benchmark", str(fixture)],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_validator_accepts_all_supported_failure_criterion_codes():
    mod = load_harness()
    validate_contract = load_validate_contract()
    base = mod.build_benchmark_document(
        status="NOT_RUN", mode="real", runtime="vllm",
        identity=full_identity(mod),
        workload={"workload_id": "b0-medium-short-c1"},
    )
    for code in ("power_budget_exceeded", "thermal_abort", "telemetry_lost"):
        doc = dict(base)
        doc["failure_criteria"] = [{"criterion": code, "status": "triggered"}]
        errors = validate_contract.validate_benchmark_payload(doc)
        assert not errors, f"{code}: {errors}"
    doc = dict(base)
    doc["failure_criteria"] = [{"criterion": "telemetry_lost", "status": "triggered"}]
    errors = validate_contract.validate_benchmark_payload(doc)
    assert not errors


def fake_devices(mod, monkeypatch, temp=77):
    cards = full_identity(mod)["gpu_identity"]
    monkeypatch.setattr(mod, "discover_gpu_topology", lambda: cards)
    monkeypatch.setattr(mod, "_gpu_max_temp_c", lambda path: temp)
    monkeypatch.setattr(mod, "_read_sysfs", lambda path:
                        "MemTotal: 8388608 kB\nMemAvailable: 3145728 kB" if path == "/proc/meminfo" else "")
    monkeypatch.setattr(mod, "collect_live_identity", lambda **kwargs: full_identity(mod))
    monkeypatch.setattr(mod, "tokenize_prompt", lambda *a, **kw: {"ok": True, "count": mod.PROMPT_CLASSES["short"]})
    return cards


@pytest.mark.parametrize("check", ["peak", "sensor_loss"])
def test_peak_and_sensor_loss_survive_recovery(monkeypatch, check):
    mod = load_harness()
    cards = fake_devices(mod, monkeypatch, 83)
    sampler = mod.TelemetrySampler(interval_sec=1)
    sampler.sample_once()
    readings = iter([45, None, 45, 45])
    monkeypatch.setattr(mod, "_gpu_max_temp_c", lambda path: next(readings))
    sampler.sample_once()
    sampler.sample_once()
    if check == "peak":
        assert sampler.max_temperature() == 83
        return
    assert not sampler.required_sensor_present
    assert sampler.samples[1]["temperatures_c"][cards[1]["card"]] is None


def test_cli_persists_sampled_telemetry(monkeypatch, tmp_path):
    mod = load_harness()
    fake_devices(mod, monkeypatch)
    monkeypatch.setattr(mod, "_run_one_request", lambda *a: measured_record(a[-1]))
    args = base_args(mod, gpu_count=2, mode="real", output=str(tmp_path / "report.json"),
                     evidence_dir=str(tmp_path / "evidence"))
    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", lambda self: args)
    assert mod.main() == 0
    raw, = (tmp_path / "evidence").rglob("telemetry.jsonl")
    samples = [json.loads(line) for line in raw.read_text().splitlines()]
    assert samples
    assert samples[0]["system_ram_gib"] == 5
    assert set(samples[0]["temperatures_c"].values()) == {77}


@pytest.mark.parametrize("check", ["measurements", "correctness"])
def test_real_benchmark_report(monkeypatch, check):
    mod = load_harness()
    fake_devices(mod, monkeypatch)
    monkeypatch.setattr(mod, "_run_one_request", lambda *a: measured_record(a[-1]))
    doc, _, _ = mod.run_real_benchmark(base_args(mod, gpu_count=2))
    assert doc["status"] == "PASS", doc["validity"]
    if check == "correctness":
        assert doc["correctness"]["mode"] == "response_received"
        assert "sentinel" not in doc["correctness"]["summary"]
        return
    assert doc["telemetry"]["gpu_temperature_c"]["observed"]["value"] == 77
    assert doc["telemetry"]["system_ram_gib"]["observed"]["value"] == 5
    assert doc["telemetry"]["prompt_tokens_per_second"]["classification"] == "UNAVAILABLE"


def test_real_samples_are_preserved(monkeypatch, tmp_path):
    mod = load_harness()
    fake_devices(mod, monkeypatch)
    monkeypatch.setattr(mod, "_run_one_request", lambda *a: measured_record(a[-1]))
    samples = []
    doc, records, _ = mod.run_real_benchmark(base_args(mod, gpu_count=2), telemetry_samples=samples)
    assert doc["status"] == "PASS", doc["validity"]
    paths = mod.write_run_evidence(tmp_path, RUN_ID, {"requests": records, "telemetry": samples})
    for key, rows in (("requests", records), ("telemetry", samples)):
        assert rows and list(map(json.loads, Path(paths[key + "_jsonl"]).read_text().splitlines())) == rows


@pytest.mark.parametrize("temp", [95, None, float("nan")])
def test_unsafe_initial_sample_blocks_requests(monkeypatch, temp):
    mod = load_harness()
    fake_devices(mod, monkeypatch, temp)
    calls = []
    monkeypatch.setattr(mod, "_run_one_request", lambda *a: calls.append(a) or measured_record(a[-1]))
    doc, records, _ = mod.run_real_benchmark(base_args(mod, gpu_count=2, requests=4))
    assert not calls and not records
    assert doc["validity"]["state"] == "INVALID"


@pytest.mark.parametrize("check", ["status", "metadata"])
def test_mixed_failures_keep_attempt_metadata(monkeypatch, check):
    mod = load_harness()
    fake_devices(mod, monkeypatch)

    def execute(*args):
        if args[-1] < 2:
            raise TimeoutError()
        return measured_record(2)

    monkeypatch.setattr(mod, "_run_one_request", execute)
    doc, records, _ = mod.run_real_benchmark(base_args(mod, gpu_count=2, requests=3, warmup_requests=1))
    if check == "status":
        assert doc["status"] == "FAIL"
        return
    assert [r["sample_class"] for r in records] == ["warmup", "measured", "measured"]
    assert [r["request_id"] for r in records] == [f"{RUN_ID}-{i:04d}" for i in range(3)]


def test_abort_during_request_preserves_only_started_work(monkeypatch):
    mod = load_harness()
    fake_devices(mod, monkeypatch)
    sampler = mod.TelemetrySampler(interval_sec=60, abort_threshold_c=90)
    monkeypatch.setattr(mod, "TelemetrySampler", lambda **kwargs: sampler)
    calls = []

    def execute(*args):
        calls.append(args[-1])
        monkeypatch.setattr(mod, "_gpu_max_temp_c", lambda path: 95)
        sampler.sample_once()
        return measured_record(args[-1])

    monkeypatch.setattr(mod, "_run_one_request", execute)
    doc, records, _ = mod.run_real_benchmark(base_args(mod, gpu_count=2, requests=4))
    assert calls == [0]
    assert len(records) == 1
    assert doc["status"] == "FAIL"
    assert doc["safety"]["thermal_abort_triggered"]
    assert doc["safety"]["peak_gpu_temperature_c"] == 95


def mock_stream(mod, monkeypatch, *events):
    import io

    def open_response(request, timeout):
        assert json.loads(request.data)["stream"] is True
        response = io.BytesIO(b"".join(b"data: " + (event if isinstance(event, bytes) else json.dumps(event).encode())
                                       + b"\n\n" for event in events))
        response.status = 200
        return response

    monkeypatch.setattr(mod.urllib.request, "urlopen", open_response)


def test_stream_needs_terminal_event(monkeypatch):
    mod = load_harness()
    args = ("http://localhost", None, "m", "p", 12, 1)
    mock_stream(mod, monkeypatch, {"choices": [{"text": "partial"}]})
    assert mod.stream_vllm_completion(*args)["failure_code"] == "INVALID_RESPONSE"


def test_marker_must_be_prefix(monkeypatch):
    mod = load_harness()
    args = ("http://localhost", None, "m", "p", 12, 1)
    mock_stream(mod, monkeypatch, {"choices": [{"text": "late MARK", "finish_reason": "stop"}]})
    assert mod.stream_vllm_completion(*args, sentinel="MARK")["correctness"] == "RESPONSE_INVALID"


@pytest.mark.parametrize("runtime", ["vllm", "llama"])
@pytest.mark.parametrize("wrapped", [True, False])
def test_transport_timeout_counter(monkeypatch, runtime, wrapped):
    mod = load_harness()

    def timeout_error(*args, **kwargs):
        raise mod.urllib.error.URLError(TimeoutError()) if wrapped else TimeoutError()

    monkeypatch.setattr(mod.urllib.request, "urlopen", timeout_error)
    result = mod._run_one_request(base_args(mod, runtime=runtime), None, "p", None, RUN_ID, "measured", 0)
    assert mod.build_metrics_document(RUN_ID, [result])["counts"]["timed_out"] == 1


@pytest.mark.parametrize("check", ["timing", "metadata"])
def test_llama_time_to_first_content_and_metadata(monkeypatch, check):
    import io

    mod = load_harness()
    mock_stream(mod, monkeypatch, {"content": "", "stop": False}, {"content": "MARK", "stop": False},
                {"stop": True, "tokens_predicted": 2, "timings": {"predicted_ms": 400}})
    stream = mod.urllib.request.urlopen
    clock = iter([1.0, 1.05, 1.45])

    def respond(request, timeout):
        if json.loads(request.data)["stream"]:
            return stream(request, timeout)
        # A buffered client observes only the final reply at 450 ms.
        next(clock)
        return io.BytesIO(json.dumps({"content": "MARK", "tokens_predicted": 2,
                                      "timings": {"predicted_ms": 400, "prompt_ms": 50}}).encode())

    monkeypatch.setattr(mod.urllib.request, "urlopen", respond)
    monkeypatch.setattr(mod.time, "perf_counter", lambda: next(clock))
    result = mod._run_one_request(base_args(mod, runtime="llama"), None, "p", "MARK", RUN_ID, "warmup", 0)
    assert result["status"] == "ok"
    if check == "timing":
        assert result["ttft_ms"] == pytest.approx(50)
        return
    assert result["sample_class"] == "warmup" and result["request_id"] == RUN_ID
    assert result["correctness"] == "RESPONSE_VALID"
    assert result["generation_tokens_per_second"] == 5


@pytest.mark.parametrize("check", ["status", "workload"])
def test_mixed_sentinel_results_and_final_workload(monkeypatch, check):
    mod = load_harness()
    fake_devices(mod, monkeypatch)
    tokenized = []
    submitted = []

    def tokenize(base, key, model, text, **kwargs):
        tokenized.append(text)
        return {"ok": True, "count": mod.PROMPT_CLASSES["short"] + int("RESPONSE_MARKER" in text)}

    def execute(*args):
        submitted.append(args[2])
        return dict(measured_record(args[-1]), correctness="RESPONSE_INVALID" if args[-1] else "RESPONSE_VALID")

    monkeypatch.setattr(mod, "tokenize_prompt", tokenize)
    monkeypatch.setattr(mod, "_run_one_request", execute)
    doc, _, _ = mod.run_real_benchmark(base_args(mod, gpu_count=2, requests=2, correctness_sentinel=True))
    if check == "status":
        assert doc["status"] == "FAIL"
        assert doc["correctness"]["observed"]["invalid_responses"] == 1
        return
    assert submitted[0] == tokenized[-1]
    assert doc["workload"]["workload_sha256"] == mod.hashlib.sha256(submitted[0].encode()).hexdigest()
    assert doc["workload"]["observed_prompt_tokens"] == mod.PROMPT_CLASSES["short"] + 1


def test_llama_only_completed_streams_count_as_measured(monkeypatch):
    mod = load_harness()
    fake_devices(mod, monkeypatch)
    args = base_args(mod, runtime="llama", gpu_count=2)
    marker = {"content": "answer", "stop": False}
    mock_stream(mod, monkeypatch, marker)
    failed, _, metrics = mod.run_real_benchmark(args)
    assert failed["status"] == "NOT_RUN"
    assert metrics["counts"]["invalid_response"] == 1
    mock_stream(mod, monkeypatch, marker, {"stop": True, "timings": {"predicted_n": 2, "predicted_ms": 50}})
    doc, records, metrics = mod.run_real_benchmark(args)
    assert doc["status"] == "PASS"
    assert metrics["counts"]["measured"] == 1
    assert records[0]["sample_class"] == "measured"


@pytest.mark.parametrize("field,value,code", [
    ("systemd_invocation_id", "different", "SERVICE_INVOCATION_CHANGED"),
    ("systemd_nrestarts", 1, "SERVICE_RESTART"),
    ("boot_id", "different", "SERVICE_RESTART"),
    ("container_id", None, "SERVICE_RESTART"),
    ("systemd_active_state", "inactive", "SERVICE_RESTART"),
    ("model_observed", [], "MODEL_IDENTITY_CHANGED"),
    ("gpu_identity", [], "TP_TOPOLOGY_CHANGED"),
])
def test_identity_drift_invalidates_completed_work(monkeypatch, field, value, code):
    mod = load_harness()
    fake_devices(mod, monkeypatch)
    snapshots = iter([full_identity(mod), {**full_identity(mod), field: value}])
    monkeypatch.setattr(mod, "collect_live_identity", lambda **kw: next(snapshots))
    monkeypatch.setattr(mod, "_run_one_request", lambda *a: measured_record(0))
    doc, records, _ = mod.run_real_benchmark(base_args(mod, gpu_count=2))
    assert records and doc["status"] == "FAIL"
    assert code in {reason["code"] for reason in doc["validity"]["reasons"]}


def test_execution_deadline_retains_completed_and_bounds_stalled_request(monkeypatch):
    mod = load_harness()
    fake_devices(mod, monkeypatch)
    release = mod.threading.Event()
    finished = mod.threading.Event()
    calls = []

    def execute(args, *params):
        calls.append(args.request_timeout)
        if params[-1] == 1:
            release.wait(1.5)
            finished.set()
        return measured_record(params[-1])

    monkeypatch.setattr(mod, "_run_one_request", execute)
    args = base_args(mod, gpu_count=2, requests=3, duration=0.15, request_timeout=5)
    try:
        doc, records, metrics = mod.run_real_benchmark(args)
        assert not finished.is_set()
        assert doc["status"] == "INCOMPLETE"
        assert metrics["counts"]["timed_out"] == 1
        assert metrics["counts"]["measured"] == 1
        assert len(calls) == 2 and all(0 < limit <= args.duration for limit in calls)
        assert records[1]["failure_code"] == "TIMEOUT"
        assert args.request_timeout == 5
    finally:
        release.set()
    assert finished.wait(1)
    assert len(records) == len(calls) == 2


def test_model_order_does_not_change_identity(monkeypatch):
    mod = load_harness()
    fake_devices(mod, monkeypatch)
    before = full_identity(mod)
    before["model_observed"].append("second-model")
    snapshots = iter([before, {**before, "model_observed": before["model_observed"][::-1]}])
    monkeypatch.setattr(mod, "collect_live_identity", lambda **kw: next(snapshots))
    monkeypatch.setattr(mod, "_run_one_request", lambda *a: measured_record(0))
    doc, _, _ = mod.run_real_benchmark(base_args(mod, gpu_count=2))
    assert doc["status"] == "PASS"


def test_missing_final_snapshot_fails_closed(monkeypatch):
    mod = load_harness()
    fake_devices(mod, monkeypatch)
    snapshots = iter([full_identity(mod)])
    monkeypatch.setattr(mod, "collect_live_identity", lambda **kw: next(snapshots))
    monkeypatch.setattr(mod, "_run_one_request", lambda *a: measured_record(0))
    doc, records, _ = mod.run_real_benchmark(base_args(mod, gpu_count=2))
    assert records and doc["validity"]["state"] == "INVALID"
    assert any(r["code"] == "HARNESS_ERROR" for r in doc["validity"]["reasons"])


@pytest.mark.parametrize("failure", ["thermal_abort_triggered", "telemetry_lost"])
def test_concurrent_abort_preserves_both_started_attempts(monkeypatch, failure):
    mod = load_harness()
    cards = fake_devices(mod, monkeypatch)
    sampler = mod.TelemetrySampler(interval_sec=60, abort_threshold_c=90)
    monkeypatch.setattr(mod, "TelemetrySampler", lambda **kwargs: sampler)
    started = mod.threading.Barrier(2, timeout=2)
    sampled = mod.threading.Event()
    calls = []

    def execute(*args):
        index = args[-1]
        calls.append(index)
        started.wait()
        if index == 0:
            if failure == "telemetry_lost":
                monkeypatch.setattr(mod, "discover_gpu_topology", lambda: cards[:1])
            else:
                monkeypatch.setattr(mod, "_gpu_max_temp_c", lambda path: 95)
            sampler.sample_once()
            sampled.set()
        assert sampled.wait(2)
        return measured_record(index)

    monkeypatch.setattr(mod, "_run_one_request", execute)
    args = base_args(mod, gpu_count=2, requests=4, concurrency=2, warmup_requests=0)
    doc, records, _ = mod.run_real_benchmark(args)
    assert sorted(calls) == [0, 1]
    assert [row["request_id"] for row in records] == [f"{RUN_ID}-{i:04d}" for i in range(2)]
    assert all(row["status"] == "ok" for row in records)
    assert doc["safety"][failure] is True
    assert doc["validity"]["state"] == "INVALID"


@pytest.mark.parametrize("terminal", [
    *[{"choices": [{"finish_reason": value}]} for value in
      ("error", "abort", "content_filter", " ", False, ["stop"], {"reason": "stop"})],
    {"error": {"message": "failed"}}, b"{bad", {"choices": [None]}, {"choices": [{"text": 42}]},
    b'{"choices":[{"finish_reason":"error","finish_reason":"stop"}]}',
])
def test_invalid_vllm_terminal_cannot_be_rescued_by_done(monkeypatch, terminal):
    mod = load_harness()
    mock_stream(mod, monkeypatch, {"choices": [{"text": "partial"}]}, terminal, b"[DONE]")
    result = mod.stream_vllm_completion("http://localhost", None, "m", "p", 12, 1,
                                        request_id="attempt", sample_class="warmup")
    assert result["failure_code"] == "INVALID_RESPONSE"
    assert result["request_id"] == "attempt" and result["sample_class"] == "warmup"


@pytest.mark.parametrize("reason", ["stop", "length", None])
def test_vllm_terminal_accepts_usage_trailer(monkeypatch, reason):
    mod = load_harness()
    mock_stream(mod, monkeypatch, {"choices": [{"text": "answer", "finish_reason": reason}]},
                {"choices": [], "usage": {"completion_tokens": 7}}, b"[DONE]")
    result = mod.stream_vllm_completion("http://localhost", None, "m", "p", 12, 1)
    assert result["status"] == "ok" and result["completion_tokens"] == 7


def test_vllm_choice_after_finish_is_invalid(monkeypatch):
    mod = load_harness()
    mock_stream(mod, monkeypatch, {"choices": [{"text": "ok", "finish_reason": "stop"}]},
                {"choices": [{"text": "late"}]}, b"[DONE]")
    result = mod.stream_vllm_completion("http://localhost", None, "m", "p", 12, 1)
    assert result["failure_code"] == "INVALID_RESPONSE"


def test_llama_error_at_stop_is_invalid(monkeypatch):
    mod = load_harness()
    mock_stream(mod, monkeypatch, {"content": "partial"}, {"stop": True, "error": "aborted",
                "timings": {"predicted_n": 2, "predicted_ms": 50}})
    result = mod._run_one_request(base_args(mod, runtime="llama"), None, "p", None, RUN_ID, "measured", 0)
    assert result["failure_code"] == "INVALID_RESPONSE"


@pytest.mark.parametrize("terminal", [
    b'{"stop":false,"stop":true,"timings":{"predicted_n":2,"predicted_ms":10}}',
    {"stop": True, "timings": ["invalid"]},
    {"stop": True, "timings": {"predicted_n": True, "predicted_ms": 10}},
    {"stop": True, "tokens_predicted": 0, "timings": {"predicted_n": 2, "predicted_ms": 10}},
    {"stop": True, "timings": {"predicted_n": 2, "predicted_ms": "10"}},
    {"stop": True, "timings": {"predicted_n": 2, "predicted_per_second": True}},
    {"stop": True, "timings": {"predicted_n": 2, "predicted_per_second": 10**400}},
])
def test_llama_invalid_terminal_metrics(monkeypatch, terminal):
    mod = load_harness()
    mock_stream(mod, monkeypatch, {"content": "partial"}, terminal)
    result = mod.probe_llama_completion("http://localhost", None, "p", 12, 1,
                                        request_id="attempt", sample_class="warmup")
    assert result["failure_code"] == "INVALID_RESPONSE"
    assert result["request_id"] == "attempt" and result["sample_class"] == "warmup"
