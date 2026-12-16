from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import pytest
import jsonschema
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
HARNESS_PATH = REPO_ROOT / "roles/benchmarking/files/run_benchmark.py"
SCHEMA_PATH = REPO_ROOT / "schemas/benchmark.schema.json"


def load_yaml(relpath: str) -> object:
    return yaml.safe_load((REPO_ROOT / relpath).read_text(encoding="utf-8"))


def load_harness():
    spec = importlib.util.spec_from_file_location("run_benchmark", HARNESS_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def test_benchmark_harness_script_exists():
    assert HARNESS_PATH.exists()


def test_benchmark_defaults_contain_five_profiles():
    defaults = load_yaml("roles/benchmarking/defaults/main.yml")
    profiles = defaults["benchmarking_profiles"]
    expected_profiles = {"small", "medium_32b", "large_70b", "low_precision_moe", "sustained_load"}
    assert expected_profiles <= set(profiles.keys())


def test_harness_generates_schema_valid_result(tmp_path):
    mod = load_harness()
    schema = load_schema()

    doc = mod.build_benchmark_document(
        profile_name="small",
        hostname="ai-p620-01",
        git_sha="0123456789abcdef0123456789abcdef01234567",
        simulated=True,
        model_id="Qwen/Qwen2.5-Coder-7B-Instruct",
        revision="main",
        artifact_sha256="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        quantization="FP16",
        gpu_count=1,
        tensor_parallelism=1,
        context_window_tokens=4096,
        duration_seconds=30.0,
        status="PASS",
    )

    jsonschema.validate(instance=doc, schema=schema)
    assert doc["status"] == "SIMULATED_PASS"
    assert doc["simulated"] is True
    assert "not physical acceptance evidence" in doc["correctness"]["summary"].lower()
    assert doc["execution"]["gpu_count"] == 1


def test_playbook_benchmark_structure():
    content = (REPO_ROOT / "playbooks/benchmark.yml").read_text()
    assert "benchmark" in content
    assert "benchmarking" in content


def test_power_budget_refusal_math():
    mod = load_harness()
    ok = mod.evaluate_power_budget(2, 225, 1000, 250, 20.0)
    assert ok["status"] == "ok" and ok["limit_watts"] == 800.0
    refused = mod.evaluate_power_budget(2, 300, 750, 200, 10.0)
    assert refused["status"] == "refused"
    assert refused["estimated_watts"] > refused["limit_watts"]


def test_scheduled_profile_split_defaults_preserve_active_profile_behavior():
    defaults = load_yaml("roles/benchmarking/defaults/main.yml")
    assert defaults["benchmarking_scheduled_profiles"] == []
    assert defaults["benchmarking_scheduled_index_path"]
    assert defaults["benchmarking_scheduled_max_total_duration_seconds"] > 0


def test_benchmark_role_supports_scheduled_profile_split():
    tasks = load_yaml("roles/benchmarking/tasks/main.yml")
    names = [task.get("name", "") for task in tasks]
    assert "Resolve scheduled benchmark profile split" in names
    assert "Validate scheduled benchmark profile split" in names
    assert "Emit scheduled benchmark evidence index" in names

    run = next(
        task for task in tasks if task.get("name") == "Run inference benchmark harness"
    )
    assert run["loop"] == "{{ benchmarking_run_profiles }}"
    argv = str(run["ansible.builtin.command"]["argv"])
    assert "--profile" in argv
    assert "'benchmark-' ~ item ~ '.json'" in argv
    assert "'benchmark.json'" in argv

    index = next(
        task
        for task in tasks
        if task.get("name") == "Emit scheduled benchmark evidence index"
    )
    assert "benchmarking_scheduled_index_path" in str(
        index["ansible.builtin.copy"]["dest"]
    )


def test_simulated_mode_writes_only_beneath_benchmarks_simulated():
    tasks = load_yaml("roles/benchmarking/tasks/main.yml")
    run = next(
        task for task in tasks if task.get("name") == "Run inference benchmark harness"
    )
    argv = str(run["ansible.builtin.command"]["argv"])
    assert "'/benchmarks/simulated/'" in argv
    assert "~ item ~" in argv
    assert "'--evidence-dir'" in argv
    assert "benchmarking_evidence_dir" in argv


def test_scheduled_split_falls_back_to_active_profile_and_validates_budget():
    tasks = load_yaml("roles/benchmarking/tasks/main.yml")

    resolve = next(
        task
        for task in tasks
        if task.get("name") == "Resolve scheduled benchmark profile split"
    )
    resolve_text = str(resolve["ansible.builtin.set_fact"])
    assert "benchmarking_scheduled_profiles" in resolve_text
    assert "benchmarking_active_profile" in resolve_text
    assert "benchmarking_scheduled_run" in resolve_text

    validate = next(
        task
        for task in tasks
        if task.get("name") == "Validate scheduled benchmark profile split"
    )
    rendered = " ".join(str(cond) for cond in validate["ansible.builtin.assert"]["that"])
    assert "difference" in rendered
    assert "unique" in rendered
    assert "sum" in rendered
    assert "benchmarking_scheduled_max_total_duration_seconds" in rendered


def test_real_mode_fails_honestly_without_server(tmp_path):
    import subprocess
    import sys as _sys

    out = tmp_path / "bench.json"
    result = subprocess.run(
        [
            _sys.executable, str(HARNESS_PATH),
            "--mode", "real", "--runtime", "vllm", "--model", "test/model",
            "--base-url", "http://127.0.0.1:1",
            "--iterations", "1", "--duration", "2",
            "--output", str(out),
        ],
        capture_output=True, text=True, timeout=60,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert result.returncode != 0
    doc = json.loads(out.read_text())
    jsonschema.validate(instance=doc, schema=load_schema())
    assert doc["simulated"] is False
    # Nothing was measured, so the honest state is NOT_RUN with unavailable
    # telemetry - never a fabricated FAIL or PASS.
    assert doc["status"] == "NOT_RUN"
    assert doc["failure_criteria"] == []
    for metric in doc["telemetry"].values():
        assert metric["observed"]["status"] == "unavailable"


def test_thermal_abort_marks_failure_criterion():
    mod = load_harness()
    safety = {
        "mode": "real", "runtime": "vllm",
        "guardrails": {
            "psu_capacity_watts": 1000, "gpu_tdp_watts_per_gpu": 225,
            "system_base_power_watts": 250, "power_headroom_pct": 20.0,
            "abort_temperature_c": 90,
        },
        "power_budget": {"status": "ok", "estimated_watts": 700.0, "limit_watts": 800.0},
        "thermal_abort_triggered": True,
        "telemetry_source": "hwmon", "peak_gpu_temperature_c": 91.2,
    }
    doc = mod.build_benchmark_document(status="FAIL", mode="real", runtime="vllm", safety=safety)
    criteria = [c["criterion"] for c in doc["failure_criteria"]]
    assert "thermal_abort" in criteria
    assert doc["safety"]["thermal_abort_triggered"] is True


def test_sampler_records_unavailable_without_hwmon():
    mod = load_harness()
    sampler = mod.TelemetrySampler(interval_sec=0.01)
    sampler.sample_once()
    # On CI hosts without GPU hwmon the source is honestly unavailable.
    if not mod.discover_gpu_hwmons():
        assert sampler.telemetry_source == "unavailable"
        assert sampler.max_temperature() is None


def test_stream_parser_reports_connection_failure_not_pass():
    mod = load_harness()
    result = mod.stream_vllm_completion(
        base_url="http://127.0.0.1:1", api_key=None, model="m",
        prompt="p", max_new_tokens=8, timeout_sec=5,
    )
    assert result["status"] == "error"
    assert "tokens_per_second" not in result


def test_system_provenance_is_never_fabricated():
    mod = load_harness()
    source = HARNESS_PATH.read_text()
    for literal in ("M34KT39A", "6.8.0-40-generic", "26.27.39122.11", "b374829a"):
        assert literal not in source, f"harness still hard-codes {literal}"
    prov = mod._live_system_provenance("test-host")
    import re
    assert re.match(r"^\d+\.\d+\.\d+", prov["kernel_version"])
    for value in prov.values():
        assert isinstance(value, str) and len(value) > 0


@pytest.mark.parametrize("mode,subdir", [("simulated", "benchmarks/simulated"), ("real", "")])
@pytest.mark.parametrize("repeat", [False, True], ids=["fresh", "repeat"])
def test_scheduled_index_matches_rendered_outputs(mode, subdir, repeat, tmp_path):
    import subprocess
    import sys
    from jinja2.nativetypes import NativeEnvironment

    env = NativeEnvironment()
    env.filters["ternary"] = lambda flag, yes, no: yes if flag else no
    tasks = {task["name"]: task for task in load_yaml("roles/benchmarking/tasks/main.yml")}
    ctx = load_yaml("roles/benchmarking/defaults/main.yml")
    profiles = ["small", "large_70b"]
    ctx.update(benchmarking_mode=mode, benchmarking_evidence_dir=str(tmp_path), inventory_hostname="fixture",
               benchmarking_scheduled_profiles=profiles)
    if repeat:
        ctx["benchmarking_scheduled_evidence_outputs"] = ["stale"]

    def render(template):
        return env.from_string(template).render(ctx) if isinstance(template, str) else template

    resolve = tasks["Resolve scheduled benchmark profile split"]["ansible.builtin.set_fact"]
    ctx.update({key: render(value) for key, value in resolve.items()})
    run = tasks["Run inference benchmark harness"]
    results = []
    expected = []
    for profile in profiles:
        ctx["item"] = profile
        argv = render(run["ansible.builtin.command"]["argv"])
        results.append({"item": profile, "cmd": argv})
        path = argv[argv.index("--output") + 1]
        assert Path(path) == tmp_path / subdir / f"benchmark-{profile}.json"
        expected.append(path)
    ctx[run["register"]] = {"results": results}
    mapping = tasks["Map scheduled benchmark profile evidence outputs"]
    for item in render(mapping["loop"]):
        ctx["item"] = item
        ctx.update({key: render(value) for key, value in mapping["ansible.builtin.set_fact"].items()})
    assert ctx["benchmarking_scheduled_evidence_outputs"] == expected
    env.filters["to_nice_json"] = json.dumps
    emit = tasks["Emit scheduled benchmark evidence index"]["ansible.builtin.copy"]
    index = render(emit["content"])
    if isinstance(index, str):
        index = json.loads(index)
    assert index == {"split": True, "profiles": profiles, "outputs": expected}
    if mode == "simulated":
        for result in results:
            argv = result["cmd"]
            assert argv[argv.index("--mode") + 1] == "simulated"
            assert argv[argv.index("--evidence-dir") + 1] == str(tmp_path)
            subprocess.run([sys.executable, HARNESS_PATH, *argv[2:]], cwd=tmp_path, check=True, timeout=10)
        for profile, output in zip(index["profiles"], index["outputs"], strict=True):
            card = json.loads(Path(output).read_text())
            assert card["simulated"] is True
            assert card["duration"]["test_type"] == profile


@pytest.mark.parametrize("field,value", [
    ("size_gib", True), ("size_gib", 10**400), ("size_gib", "40"),
    ("size_gib", -1), ("size_gib", 0), ("size_gib", float("nan")), ("size_gib", float("inf")),
    ("recommended_tensor_parallel", True), ("recommended_tensor_parallel", False),
    ("recommended_tensor_parallel", 1.0), ("recommended_tensor_parallel", 0),
    ("model_catalog_per_device_vram_gib", 0), ("model_catalog_kv_cache_reserve_gib", float("nan")),
])
def test_invalid_catalog_numbers_excluded_from_sizing(field, value):
    from filter_plugins.aihost_validators import catalog_excess_variants, catalog_invalid_entries

    variant = {"quant": "Q8", "size_gib": 40, "recommended_tensor_parallel": 2}
    catalog = {
        "model_catalog_per_device_vram_gib": 16,
        "model_catalog_kv_cache_reserve_gib": 0,
        "model_catalog_entries": [{"id": "test", "repo_id": "org/model", "variants": [variant]}],
    }
    assert not catalog_invalid_entries(catalog)
    assert len(catalog_excess_variants(catalog)) == 1
    target = variant if field in variant else catalog
    target[field] = value
    assert any(field in problem for problem in catalog_invalid_entries(catalog))
    assert catalog_excess_variants(catalog) == []


@pytest.mark.parametrize("invalid", [
    {"size_gib": -1}, {"recommended_tensor_parallel": True}, {"recommended_tensor_parallel": False},
])
def test_catalog_sizing_preserves_valid_siblings(invalid):
    from filter_plugins.aihost_validators import catalog_excess_variants

    oversized = {"quant": "Q8", "size_gib": 40, "recommended_tensor_parallel": 2}
    catalog = {
        "model_catalog_per_device_vram_gib": 16,
        "model_catalog_kv_cache_reserve_gib": 2,
        "model_catalog_entries": [{"id": "test", "repo_id": "org/model", "variants": [
            dict(oversized, quant="invalid", **invalid),
            dict(oversized, quant="exact", size_gib=28),
            dict(oversized, quant="excluded", recommended_tensor_parallel=None),
            oversized,
        ]}],
    }
    assert catalog_excess_variants(catalog) == ["test/Q8: 20.0 + 2 > 16 GiB/device"]


def test_scheduled_index_ansible_repeat(tmp_path):
    import shutil
    import subprocess

    ansible = shutil.which("ansible-playbook")
    if not ansible:
        pytest.skip("requires ansible-playbook")
    tasks = load_yaml("roles/benchmarking/tasks/main.yml")
    start = next(i for i, task in enumerate(tasks)
                 if task["name"] == "Resolve scheduled benchmark profile split")
    profiles = ["small", "large_70b"]
    play = {
        "hosts": "localhost", "connection": "local", "gather_facts": False,
        "vars_files": [str(REPO_ROOT / "roles/benchmarking/defaults/main.yml")],
        "vars": {"benchmarking_mode": "simulated", "benchmarking_harness_path": str(HARNESS_PATH),
                 "benchmarking_evidence_dir": str(tmp_path), "benchmarking_auth_env_file": "/dev/null"},
        "tasks": [],
    }
    for i, order in enumerate([profiles, profiles[::-1]]):
        play["tasks"].append({"ansible.builtin.set_fact": {"benchmarking_scheduled_profiles": order}})
        play["tasks"].extend(tasks[start:])
        play["tasks"].append({"ansible.builtin.copy": {
            "src": "{{ benchmarking_scheduled_index_path }}", "remote_src": True,
            "dest": str(tmp_path / f"index-{i}.json"),
        }})
    path = tmp_path / "schedule.yml"
    overrides = json.dumps(play.pop("vars"))
    path.write_text(json.dumps([play]))
    result = subprocess.run([ansible, "-i", "localhost,", "-e", overrides, str(path)], cwd=tmp_path,
                            capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
    for i, order in enumerate([profiles, profiles[::-1]]):
        index = json.loads((tmp_path / f"index-{i}.json").read_text())
        outputs = [str(tmp_path / "benchmarks/simulated" / f"benchmark-{p}.json") for p in order]
        assert index == {"split": True, "profiles": order, "outputs": outputs}
        for profile, output in zip(order, outputs, strict=True):
            card = json.loads(Path(output).read_text())
            assert card["simulated"] is True
            assert card["duration"]["test_type"] == profile


@pytest.mark.parametrize("entry", ["site", "benchmark"])
def test_retired_host_never_enters_benchmark_role(tmp_path: Path, entry: str) -> None:
    import subprocess
    import sys

    (include,) = [
        task for play in load_yaml(f"playbooks/{entry}.yml")
        for task in play.get("tasks", [])
        if task.get("ansible.builtin.include_role", {}).get("name") == "benchmarking"
    ]
    include["ansible.builtin.include_role"]["name"] = "benchmark_marker"
    marker = tmp_path / "roles/benchmark_marker/tasks"
    marker.mkdir(parents=True)
    (marker / "main.yml").write_text("- ansible.builtin.set_fact:\n    entered: true\n")
    playbook = tmp_path / "check.yml"
    plays = []
    for host, expected in [("ai-5820-01", False), ("ai-ms-s1-max-01", True)]:
        inventory = load_yaml(f"inventory/production/host_vars/{host}.yml")
        variables = {key: inventory[key] for key in ("capabilities", "inference_origin_retire_onhost_tools")
                     if key in inventory}
        plays.append({
            "hosts": host, "gather_facts": False, "vars": variables,
            "tasks": [include, {"ansible.builtin.assert": {
                "that": f"(entered | default(false)) == {expected}",
            }}],
        })
    playbook.write_text(yaml.safe_dump(plays))
    subprocess.run([
        str(Path(sys.executable).with_name("ansible-playbook")),
        "-i", "ai-5820-01,ai-ms-s1-max-01,", "-c", "local", str(playbook),
    ], cwd=tmp_path, check=True, timeout=30)
