from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
import pytest
import jsonschema
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
AGGREGATOR_PATH = REPO_ROOT / "roles/validation/files/aggregate_validation.py"
SCHEMA_PATH = REPO_ROOT / "schemas/validation.schema.json"


def load_aggregator():
    spec = importlib.util.spec_from_file_location("aggregate_validation", AGGREGATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def test_aggregator_script_exists():
    assert AGGREGATOR_PATH.exists()


def test_aggregator_produces_valid_schema_document(tmp_path):
    mod = load_aggregator()
    schema = load_schema()

    _out_file = tmp_path / "validation.json"
    _summary_file = tmp_path / "validation_summary.txt"

    doc = mod.build_validation_document(
        node_id="ai-p620-01",
        environment="production",
        hardware_profile="p620_dual_b65",
        git_sha="0123456789abcdef0123456789abcdef01234567",
        simulated=True,
        checks_data={
            "cpu": {"status": "PASS", "expected": "AMD Threadripper PRO 3945WX", "observed": "AMD Threadripper PRO 3945WX"},
            "machine_model": {"status": "PASS", "expected": "30E1S7NJ00", "observed": "30E1S7NJ00"},
            "gpu_count": {"status": "PASS", "expected": 2, "observed": 2},
            "gpu_model": {"status": "PASS", "expected": "Intel Arc Pro B65", "observed": "Intel Arc Pro B65"},
            "gpu_vram": {"status": "PASS", "expected": 32.0, "observed": 32.0},
            "level_zero": {"status": "PASS", "expected": 2, "observed": 2},
            "pytorch_xpu": {"status": "PASS", "expected": 2, "observed": 2},
            "pcie_topology": {"status": "PASS", "expected": "Gen4 x16", "observed": "Gen4 x16"},
            "rebar": {"status": "PASS", "expected": True, "observed": True},
            "vllm_service": {"status": "PASS", "expected": "healthy", "observed": "healthy"},
            "single_gpu_inference": {"status": "PASS", "expected": "PASS", "observed": "PASS"},
            "dual_gpu_inference": {"status": "PASS", "expected": "PASS", "observed": "PASS"},
            "llama_cpp_fallback": {"status": "PASS", "expected": "PASS", "observed": "PASS"},
            "required_services": {"status": "PASS", "expected": "active", "observed": "active"},
            "scheduled_reconciliation": {"status": "PASS", "expected": "enabled", "observed": "enabled"},
            "vault_access": {"status": "PASS", "expected": "accessible", "observed": "accessible"},
            "os_tuning_profile": {"status": "PASS", "expected": "baseline", "observed": "baseline"},
            "os_tuning_governor": {"status": "PASS", "expected": "PASS", "observed": "PASS"},
            "os_tuning_thp": {"status": "PASS", "expected": "PASS", "observed": "PASS"},
            "os_tuning_hugepages": {"status": "PASS", "expected": "PASS", "observed": "PASS"},
            "os_tuning_sysctl": {"status": "PASS", "expected": "PASS", "observed": "PASS"},
            "os_tuning_kernel_memory": {"status": "PASS", "expected": "PASS", "observed": "PASS"},
            "os_tuning_pcie_aspm": {"status": "PASS", "expected": "performance", "observed": "performance"},
            "running_kernel": {"status": "PASS", "expected": "PASS", "observed": "PASS"},
            "numa_topology": {"status": "PASS", "expected": "stable", "observed": "PASS"},
            "intel_gpu_stack_status": {"status": "PASS", "expected": "pre_verification_fail_closed",
                                       "observed": "pre_verification_fail_closed"},
        }
    )

    jsonschema.validate(instance=doc, schema=schema)
    assert doc["status"] == "PASS"
    assert doc["summary"]["classification"] == "healthy"
    assert doc["simulated"] is True


def test_blocking_failure_causes_blocked_status(tmp_path):
    mod = load_aggregator()
    schema = load_schema()

    doc = mod.build_validation_document(
        node_id="ai-p620-01",
        environment="production",
        hardware_profile="p620_dual_b65",
        git_sha="0123456789abcdef0123456789abcdef01234567",
        simulated=False,
        checks_data={
            "gpu_count": {"status": "FAIL", "expected": 2, "observed": 1, "severity": "blocking"},
        }
    )

    jsonschema.validate(instance=doc, schema=schema)
    assert doc["status"] in ("BLOCKED", "FAIL")
    assert doc["summary"]["blocking_failures"] > 0
    assert doc["summary"]["classification"] == "blocked"


def test_uncommissioned_not_tested_causes_incomplete_status():
    mod = load_aggregator()
    schema = load_schema()

    doc = mod.build_validation_document(
        node_id="ai-p620-01",
        environment="production",
        hardware_profile="p620_dual_b65",
        git_sha="0123456789abcdef0123456789abcdef01234567",
        simulated=False,
        checks_data={}
    )

    jsonschema.validate(instance=doc, schema=schema)
    assert doc["status"] == "NOT_TESTED"
    assert doc["summary"]["classification"] == "incomplete"
    assert doc["summary"]["not_tested"] > 0


def _load_d5820_profile():
    path = REPO_ROOT / "profiles" / "hardware" / "d5820_dual_b65.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_hardware_profile_spec_derives_d5820_expected_values():
    mod = load_aggregator()
    schema = load_schema()

    doc = mod.build_validation_document(
        node_id="ai-5820-01",
        environment="production",
        hardware_profile="d5820_dual_b65",
        git_sha="0123456789abcdef0123456789abcdef01234567",
        simulated=True,
        checks_data={},
        hardware_profile_spec=_load_d5820_profile(),
    )

    jsonschema.validate(instance=doc, schema=schema)
    by_id = {check["id"]: check for check in doc["checks"]}
    assert by_id["machine_model"]["expected"]["value"] == "Precision 5820 Tower"
    assert by_id["cpu"]["expected"]["value"] == "Intel(R) Xeon(R) W-2123"
    assert by_id["gpu_count"]["expected"]["value"] == 2
    assert by_id["gpu_vram"]["expected"]["value"] == 32.0
    assert by_id["pcie_topology"]["expected"]["value"] == "Gen3"
    assert by_id["machine_model"]["expected"]["summary"] == "Precision 5820 Tower"
    assert doc["status"] == "NOT_TESTED"


def test_aggregator_cli_accepts_hardware_profile_json(tmp_path):
    profile_path = tmp_path / "d5820.json"
    profile_path.write_text(json.dumps(_load_d5820_profile()))

    process = subprocess.run(
        [str(AGGREGATOR_PATH), "--node-id", "ai-5820-01", "--hardware-profile",
         "d5820_dual_b65", "--git-sha", "0123456789abcdef0123456789abcdef01234567",
         "--simulated", "--hardware-profile-json", str(profile_path)],
        check=False, capture_output=True, text=True,
    )
    assert process.returncode == 0, process.stderr
    doc = json.loads(process.stdout)
    by_id = {check["id"]: check for check in doc["checks"]}
    assert by_id["machine_model"]["expected"]["value"] == "Precision 5820 Tower"
    assert by_id["gpu_count"]["expected"]["value"] == 2


def test_not_applicable_checks_do_not_block_healthy_status():
    mod = load_aggregator()
    schema = load_schema()

    checks_data = {
        check_id: {"status": "PASS", "expected": "PASS", "observed": "PASS"}
        for check_id in mod.REQUIRED_CHECKS_SPEC
    }
    # Set unmanaged/retired checks to NOT_APPLICABLE
    checks_data["vllm_service"] = {"status": "NOT_APPLICABLE", "expected": "unmanaged", "observed": "NOT_APPLICABLE"}
    checks_data["dual_gpu_inference"] = {"status": "NOT_APPLICABLE", "expected": "unmanaged", "observed": "NOT_APPLICABLE"}
    checks_data["os_tuning_governor"] = {"status": "NOT_APPLICABLE", "expected": "unmanaged", "observed": "NOT_APPLICABLE"}
    checks_data["os_tuning_thp"] = {"status": "NOT_APPLICABLE", "expected": "unmanaged", "observed": "NOT_APPLICABLE"}
    checks_data["os_tuning_hugepages"] = {"status": "NOT_APPLICABLE", "expected": "unmanaged", "observed": "NOT_APPLICABLE"}
    checks_data["os_tuning_sysctl"] = {"status": "NOT_APPLICABLE", "expected": "unmanaged", "observed": "NOT_APPLICABLE"}
    checks_data["running_kernel"] = {"status": "NOT_APPLICABLE", "expected": "unmanaged", "observed": "NOT_APPLICABLE"}

    doc = mod.build_validation_document(
        node_id="ai-5820-01",
        environment="production",
        hardware_profile="d5820_dual_b65",
        git_sha="0123456789abcdef0123456789abcdef01234567",
        simulated=False,
        checks_data=checks_data,
        hardware_profile_spec=_load_d5820_profile(),
    )

    jsonschema.validate(instance=doc, schema=schema)
    assert doc["status"] == "PASS"
    assert doc["summary"]["classification"] == "healthy"
    assert doc["summary"]["not_tested"] == 0
    assert doc["summary"]["not_applicable"] == 7
    assert doc["summary"]["blocking_failures"] == 0
    assert doc["summary"]["failed_checks"] == 0


def test_hardware_evidence_preserves_not_applicable_pcie_status():
    mod = load_aggregator()
    pcie = mod._evidence_check("not_applicable", "not applicable",
                               "integrated GPU with unified memory", "pci.json")
    doc = mod.build_validation_document(
        node_id="ai-ms-s1-max-01",
        environment="production",
        hardware_profile="ms_s1_max_strix_halo",
        git_sha="0123456789abcdef0123456789abcdef01234567",
        simulated=False,
        checks_data={"pcie_topology": pcie},
    )
    by_id = {check["id"]: check for check in doc["checks"]}
    assert by_id["pcie_topology"]["status"] == "NOT_APPLICABLE"
    assert by_id["pcie_topology"]["observed"]["value"] == "integrated GPU with unified memory"
    assert doc["summary"]["not_applicable"] == 1


def test_validation_playbook_uses_shared_per_run_evidence_and_fetches_report():
    playbook = yaml.safe_load((REPO_ROOT / "playbooks/validate.yml").read_text())
    play = playbook[0]
    assert "local_ai_evidence_dir" in play["vars"]
    assert "/var/lib/local-ai/evidence/runs/" in play["vars"]["local_ai_evidence_dir"]
    fetch = next(task for task in play["post_tasks"]
                 if task.get("name") == "Capture validation report in the guarded controller evidence run")
    assert fetch["ansible.builtin.fetch"]["src"] == "{{ local_ai_evidence_dir }}/validation.json"
    assert fetch["ansible.builtin.fetch"]["flat"] is True


def test_evidence_dir_auto_discovery(tmp_path):
    _mod = load_aggregator()
    schema = load_schema()

    # Create mock hardware.json and pci.json and xpu-validation.json
    hw_file = tmp_path / "hardware.json"
    hw_file.write_text(json.dumps({
        "status": "pass",
        "checks": [
            {"rule": "machine_model", "status": "pass", "expected": "Precision 5820 Tower", "observed": "Precision 5820 Tower"},
            {"rule": "cpu_model", "status": "pass", "expected": "Intel(R) Xeon(R) W-2123", "observed": "Intel(R) Xeon(R) W-2123 CPU @ 3.60GHz"},
            {"rule": "gpu_count", "status": "pass", "expected": 2, "observed": ["0000:51:00.0", "0000:93:00.0"]},
            {"rule": "gpu_model_match", "status": "pass", "expected": "Intel Arc Pro B65", "observed": "Intel Arc Pro B65"},
            {"rule": "gpu_memory", "status": "pass", "expected": 32.0, "observed": [32.0, 32.0]},
            {"rule": "level_zero_detected", "status": "pass", "expected": 2, "observed": [{"uuid": "uuid1"}, {"uuid": "uuid2"}]},
        ]
    }))

    pci_file = tmp_path / "pci.json"
    pci_file.write_text(json.dumps({
        "status": "pass",
        "checks": [
            {"rule": "pcie_link_health", "status": "pass", "expected": "Gen3 Link", "observed": []},
            {"rule": "resizable_bar_enabled", "status": "pass", "expected": True, "observed": [True, True]},
        ]
    }))

    xpu_file = tmp_path / "xpu-validation.json"
    xpu_file.write_text(json.dumps({
        "status": "PASS",
        "device_count": 2,
        "torch_version": "2.12.1+xpu",
    }))

    profile_path = tmp_path / "d5820.json"
    profile_path.write_text(json.dumps(_load_d5820_profile()))

    # Run aggregator CLI with --evidence-dir
    process = subprocess.run(
        [str(AGGREGATOR_PATH), "--node-id", "ai-5820-01", "--hardware-profile",
         "d5820_dual_b65", "--git-sha", "0123456789abcdef0123456789abcdef01234567",
         "--simulated", "--hardware-profile-json", str(profile_path),
         "--evidence-dir", str(tmp_path),
         "--not-applicable", "vllm_service=vLLM retired; llama.cpp workers serve inference",
         "--not-applicable", "dual_gpu_inference=independent TP=1 workers; no tensor parallelism"],
        check=False, capture_output=True, text=True,
    )
    assert process.returncode == 0, process.stderr
    doc = json.loads(process.stdout)
    jsonschema.validate(instance=doc, schema=schema)
    by_id = {check["id"]: check for check in doc["checks"]}
    # Observed values come from the evidence, not from the aggregator.
    assert by_id["cpu"]["observed"]["value"] == "Intel(R) Xeon(R) W-2123 CPU @ 3.60GHz"
    assert by_id["gpu_vram"]["observed"]["value"] == [32.0, 32.0]
    # Nothing without an observation is a PASS: these have no evidence and no live inputs here.
    for check_id in ("single_gpu_inference", "llama_cpp_fallback", "required_services", "scheduled_reconciliation",
                     "vault_access"):
        assert by_id[check_id]["status"] == "NOT_TESTED", check_id
    assert by_id["vllm_service"]["observed"]["value"] == "vLLM retired; llama.cpp workers serve inference"
    assert by_id["machine_model"]["status"] == "PASS"
    assert by_id["cpu"]["status"] == "PASS"
    assert by_id["gpu_count"]["status"] == "PASS"
    assert by_id["gpu_model"]["status"] == "PASS"
    assert by_id["gpu_vram"]["status"] == "PASS"
    assert by_id["level_zero"]["status"] == "PASS"
    assert by_id["pytorch_xpu"]["status"] == "PASS"
    assert by_id["pcie_topology"]["status"] == "PASS"
    assert by_id["rebar"]["status"] == "PASS"
    assert by_id["vllm_service"]["status"] == "NOT_APPLICABLE"
    assert by_id["dual_gpu_inference"]["status"] == "NOT_APPLICABLE"



def test_live_checks_report_what_they_observe(tmp_path, monkeypatch):
    # 2026-10-10: reconciliation was published as "verified systemd timer reconciliation active" (PASS) with no timer.
    import datetime as dt
    mod = load_aggregator()
    states = {("is-active", "aihost-llama-worker1.service"): "active", ("is-active", "aihost-orchestrator-gateway.service"): "failed"}
    monkeypatch.setattr(mod, "_systemctl", lambda *args: states.get(args, ""))
    stamp = tmp_path / "reconcile-last.json"
    now = dt.datetime(2026, 10, 10, 22, 0, tzinfo=dt.timezone.utc)
    observe = lambda: mod.observe_live_checks({}, required_units=["aihost-llama-worker1.service", "aihost-orchestrator-gateway.service"],
                                              reconcile_stamp=str(stamp), vault_config=str(tmp_path / "absent.json"), now=now)
    checks = observe()
    assert checks["required_services"]["status"] == "FAIL"
    assert checks["required_services"]["observed"]["value"] == "not active: aihost-orchestrator-gateway.service=failed"
    assert checks["scheduled_reconciliation"]["status"] == "FAIL"
    assert checks["scheduled_reconciliation"]["observed"]["value"] == "no reconciliation stamp"
    assert checks["vault_access"]["status"] == "NOT_TESTED"  # no client config: not observed, so not a verdict

    stamp.write_text(json.dumps({"completed_at": "2026-10-10T18:00:00Z", "result": "success", "git_sha": "a" * 40}))
    checks = observe()
    assert checks["scheduled_reconciliation"]["status"] == "FAIL"  # 4 h old: the hourly run has stopped succeeding
    assert "4.0 h ago" in checks["scheduled_reconciliation"]["observed"]["value"]

    stamp.write_text(json.dumps({"completed_at": "2026-10-10T21:10:00Z", "result": "success", "git_sha": "a" * 40}))
    states[("is-active", "aihost-orchestrator-gateway.service")] = "active"
    checks = observe()
    assert checks["required_services"]["status"] == "PASS" and checks["scheduled_reconciliation"]["status"] == "PASS"
    assert checks["scheduled_reconciliation"]["observed"]["value"].endswith("snapshot aaaaaaaaaaaa")

    stamp.write_text("{not json")
    assert observe()["scheduled_reconciliation"]["status"] == "FAIL"
    assert "vault_access" not in mod.observe_live_checks({}, required_units=[], reconcile_stamp=None, vault_config=None)


def test_vault_access_is_an_actual_login(tmp_path, monkeypatch):
    mod = load_aggregator()
    for name in ("role", "secret"):
        (tmp_path / name).write_text("x\n")
    config = tmp_path / "platform-credentials.json"
    config.write_text(json.dumps({"vault_addr": "https://vault.invalid:8200", "ca_cert": str(tmp_path / "ca.pem"),
                                  "role_id_file": str(tmp_path / "role"), "secret_id_file": str(tmp_path / "secret")}))
    monkeypatch.setattr(mod.ssl, "create_default_context", lambda cafile=None: None)

    def refused(request, context=None, timeout=None):
        raise mod.urllib.error.HTTPError(request.full_url, 400, "invalid role or secret ID", {}, None)
    monkeypatch.setattr(mod.urllib.request, "urlopen", refused)
    result = mod._vault_login(config)
    assert result["status"] == "FAIL" and result["observed"]["value"] == "login refused: HTTP 400"

    calls = []

    class Reply:
        def __init__(self, body):
            self.body = body
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False
        def read(self, *a):
            return self.body
        def close(self):
            pass

    def accepted(request, context=None, timeout=None):
        calls.append(request.full_url)
        return Reply(json.dumps({"auth": {"client_token": "t", "policies": ["default", "t5820-platform"]}}).encode())
    monkeypatch.setattr(mod.urllib.request, "urlopen", accepted)
    result = mod._vault_login(config)
    assert result["status"] == "PASS"
    assert calls == ["https://vault.invalid:8200/v1/auth/approle/login", "https://vault.invalid:8200/v1/auth/token/revoke-self"]


def test_single_gpu_inference_is_observed_from_gateway_completions(tmp_path):
    import datetime as dt
    mod = load_aggregator()
    chain = tmp_path / "evidence-chain.jsonl"
    rows = [
        {"event": "response_validated", "worker_id": "w1", "termination": "tool_calls", "recorded_at": "2026-10-10T20:00:00+00:00"},
        {"event": "response_validated", "worker_id": "w2", "termination": "stop", "recorded_at": "2026-10-09T01:00:00+00:00"},
        {"event": "response_validated", "worker_id": "w2", "termination": "output_limit", "recorded_at": "2026-10-10T21:00:00+00:00"},
    ]
    chain.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    now = dt.datetime(2026, 10, 10, 22, 0, tzinfo=dt.timezone.utc)
    result = mod._inference_check(chain, ["w1", "w2"], 24, now)
    assert result["status"] == "NOT_TESTED"  # w2: only a stale success and a truncated reply; idle is not a failure
    assert result["observed"]["value"] == "w1 2026-10-10T20:00:00Z; no validated completion: w2"
    chain.write_text(chain.read_text() + json.dumps({"event": "response_validated", "worker_id": "w2", "termination": "stop",
                                                     "recorded_at": "2026-10-10T21:30:00+00:00"}) + "\n")
    assert mod._inference_check(chain, ["w1", "w2"], 24, now)["status"] == "PASS"


def test_gpu_stack_gate_evaluates_each_checklist_item_from_observations(tmp_path, monkeypatch):
    mod = load_aggregator()
    passing = {c: {"status": "PASS"} for c in ("gpu_count", "gpu_model", "level_zero", "pytorch_xpu")}
    os_release = tmp_path / "os-release"
    monkeypatch.setattr(mod.os, "uname", lambda: type("U", (), {"release": "7.0.0-38-generic"})())
    os_release.write_text('ID=ubuntu\nVERSION_ID="26.04"\nVERSION="26.04.1 LTS (Resolute Raccoon)"\n')
    result = mod._gpu_stack_check(passing, os_release)
    assert result["status"] == "PASS" and "Ubuntu 26.04.1, kernel 7.0.0-38-generic" in result["observed"]["value"]
    os_release.write_text('ID=ubuntu\nVERSION_ID="24.04"\nVERSION="24.04.3 LTS (Noble Numbat)"\n')
    assert mod._gpu_stack_check(passing, os_release)["status"] == "FAIL"  # below the 24.04.4 minimum
    os_release.write_text('ID=ubuntu\nVERSION_ID="24.04"\nVERSION="24.04.4 LTS (Noble Numbat)"\n')
    assert mod._gpu_stack_check(passing, os_release)["status"] == "PASS"
    assert mod._gpu_stack_check({**passing, "pytorch_xpu": {"status": "NOT_TESTED"}}, os_release)["status"] == "NOT_TESTED"
    assert mod._gpu_stack_check({**passing, "level_zero": {"status": "FAIL"}}, os_release)["status"] == "FAIL"


@pytest.mark.parametrize("fixture, status", [("healthy", "PASS"), ("npu_missing", "BLOCKED")])
def test_rocm_classifier_to_aggregate(tmp_path, fixture, status):
    import sys

    mod = load_aggregator()
    profile = yaml.safe_load((REPO_ROOT / "profiles/hardware/ms_s1_max_strix_halo.yml").read_text())
    path = tmp_path / "expected.json"
    path.write_text(json.dumps(profile))
    result = subprocess.run([sys.executable, str(REPO_ROOT / "roles/hardware_validation/files/classify_hardware.py"),
                             "--profile", str(path), "--output-dir", str(tmp_path), "--observed",
                             str(REPO_ROOT / f"tests/fixtures/hardware/ms_s1_max_{fixture}.json")], timeout=10)
    assert result.returncode in (0, 2)
    (tmp_path / "xpu-validation.json").write_text('{"status": "FAIL"}')

    def report():
        checks = mod.discover_evidence_checks(tmp_path, profile, {})
        assert "pytorch_xpu" not in checks
        doc = mod.build_validation_document(node_id="ai-ms-s1-max-01", hardware_profile=profile["profile_name"],
                                            hardware_profile_spec=profile, environment="production",
                                            simulated=True, git_sha="0" * 40, checks_data=checks)
        jsonschema.validate(doc, load_schema())
        return {row["id"]: row for row in doc["checks"]}

    rows = report()
    assert not {"level_zero", "pytorch_xpu", "intel_gpu_stack_status"}.intersection(rows)
    for name in ("gpu_kernel_driver", "gpu_render_node", "rocm_gpu_agent"):
        assert rows[name]["status"] == "PASS"
        assert rows[name]["evidence_refs"] == ["hardware.json"]
    assert rows["rocm_npu_agent"]["status"] == status
    assert rows["npu_device_node"]["status"] == status
    assert "npu_kernel_module" in rows
    (tmp_path / "hardware.json").unlink()
    assert report()["rocm_gpu_agent"]["status"] == "NOT_TESTED"


def test_independent_validation_collects_only_intel_current_runtime(tmp_path):
    import os
    import sys

    play = yaml.safe_load((REPO_ROOT / "playbooks/validate.yml").read_text())[0]
    tasks = play["post_tasks"]
    collector = next(task for task in tasks if task.get("ansible.builtin.include_role", {}).get("name") == "pytorch_xpu")
    assert tasks.index(collector) < next(i for i, task in enumerate(tasks)
                                         if task.get("ansible.builtin.include_role", {}).get("name") == "validation")
    current = tmp_path / "current/bin"
    current.mkdir(parents=True)
    (current / "python").symlink_to(sys.executable)
    stub = tmp_path / "probe.py"
    stub.write_text("""import json, pathlib, sys
assert sys.argv[1:3] == ['--expected-count', '2']
for flag in ('--output', '--validation-output'):
    pathlib.Path(sys.argv[sys.argv.index(flag)+1]).write_text(json.dumps(
        dict(status='PASS', expected_count=2, observed_count=2, physical_acceptance=True)))
""")
    plays = []
    for backend in ("level_zero", "rocm"):
        (tmp_path / backend).mkdir()
        profile = _load_d5820_profile() if backend == "level_zero" else {"compute_evidence_backend": backend}
        plays.append(dict(hosts="localhost", connection="local", gather_facts=False, tasks=[collector],
                          vars=dict(hardware_validation_expected=profile, local_ai_evidence_dir=str(tmp_path / backend),
                                    pytorch_xpu_current=str(current.parent), pytorch_xpu_validator=str(stub))))
    local = tmp_path / "play.yml"
    local.write_text(yaml.safe_dump(plays))

    def collect():
        return subprocess.run([str(REPO_ROOT / ".venv/bin/ansible-playbook"), "-i", "localhost,", str(local),
                               "--tags", "validation"], cwd=tmp_path, capture_output=True, text=True, timeout=40,
                              env={**os.environ, "ANSIBLE_CONFIG": str(REPO_ROOT / "ansible.cfg"),
                                   "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"})

    result = collect()
    assert result.returncode == 0, result.stdout + result.stderr
    assert not list((tmp_path / "rocm").iterdir())
    mod = load_aggregator()
    directory = tmp_path / "level_zero"
    assert (directory / "runtime.json").exists()
    row = mod.discover_evidence_checks(directory, _load_d5820_profile(), {})["pytorch_xpu"]
    assert row["status"] == "PASS" and row["expected"]["value"] == row["observed"]["value"] == 2
    stub.write_text("pass\n")
    assert collect().returncode != 0
    assert not (directory / "xpu-validation.json").exists()
    assert not (directory / "runtime.json").exists()
    # Python also returns 2 when the validator is absent. A prior PASS must not survive as fresh evidence.
    stub.unlink()
    assert collect().returncode != 0
    stub.write_text("""import json, pathlib, sys
failure = json.dumps(dict(status="FAIL", expected_count=2, observed_count=0))
pathlib.Path(sys.argv[sys.argv.index("--validation-output")+1]).write_text(failure)
print(failure)
sys.exit(2)
""")
    assert collect().returncode == 0
    assert mod.discover_evidence_checks(directory, _load_d5820_profile(), {})["pytorch_xpu"]["status"] == "FAIL"
    (directory / "xpu-validation.json").write_text('{"status":"PASS","observed_count":1,"expected_count":1}')
    assert mod.discover_evidence_checks(directory, _load_d5820_profile(), {})["pytorch_xpu"]["status"] == "FAIL"


@pytest.mark.parametrize("status", ["UNKNOWN", None, [], "pass"])
def test_unknown_blocking_status_cannot_pass(status):
    mod = load_aggregator()
    checks = {name: {"status": "PASS"} for name in mod.REQUIRED_CHECKS_SPEC}
    checks["gpu_count"]["status"] = status
    doc = mod.build_validation_document(node_id="test", environment="production", hardware_profile="p620_dual_b65",
                                        git_sha="0" * 40, simulated=True, checks_data=checks)
    assert doc["status"] == "BLOCKED"


@pytest.mark.parametrize("timestamp", ["2026-10-11T00:00:01Z", "2026-10-10T23:00:00", "2026-10-11T02:00:00+01:00"])
def test_invalid_completion_time_is_not_recent(timestamp, tmp_path):
    import datetime as dt

    chain = tmp_path / "chain"
    chain.write_text(json.dumps(dict(event="response_validated", worker_id="gpu", termination="stop",
                                     recorded_at=timestamp)))
    now = dt.datetime(2026, 10, 11, tzinfo=dt.timezone.utc)
    assert load_aggregator()._inference_check(chain, ["gpu"], 24, now)["status"] == "NOT_TESTED"


def commission_play(phase):
    return next(play for play in yaml.safe_load((REPO_ROOT / "playbooks/commission.yml").read_text())
                if phase in play["tags"])


def test_commission_acceptance_guards():
    phase = commission_play("omix")
    assert "ansible.builtin.fail" in phase["tasks"][-1]
    for tag in ("pytorch_xpu", "inference"):
        checkpoint = commission_play(tag)["tasks"][-1]
        assert "when" in checkpoint and "rc" in str(checkpoint["when"])
    assert "force: false" not in (REPO_ROOT / "playbooks/commission.yml").read_text()


@pytest.mark.parametrize("drift", [False, True, "shadow"])
def test_baseline_checkpoint_requires_unchanged_second_run(tmp_path, drift):
    import os
    import shutil

    play = commission_play("baseline_idempotency")
    play.update(hosts="localhost", connection="local", gather_facts=False)
    for role in ("base_os", "time_sync", "networking", "users", "ssh", "security"):
        folder = tmp_path / "roles" / role / "tasks"
        folder.mkdir(parents=True)
        task = {"ansible.builtin.debug": {"msg": role}, "changed_when": False}
        if role == "security":
            task = {"ansible.builtin.copy": {"dest": str(tmp_path / "state"), "content": "ok"},
                    "changed_when": "true" if drift else "baseline_copy.changed", "register": "baseline_copy"}
        (folder / "main.yml").write_text(yaml.safe_dump([task]))
    for resource in ("strategy_plugins", "commission"):
        source = REPO_ROOT / "playbooks" / resource
        if source.exists():
            shutil.copytree(source, tmp_path / resource)
    checkpoint = tmp_path / "baseline_idempotency.json"
    checkpoint.write_text('{"status":"pass","stale":true}')
    local = tmp_path / "commission.yml"
    local.write_text(yaml.safe_dump([play]))
    for path in tmp_path.rglob("*.yml"):
        path.write_text(path.read_text().replace("/var/lib/local-ai/evidence/checkpoints", str(tmp_path))
                        .replace("owner: root", "owner: null").replace("group: root", "group: null"))
    result = subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", local,
                             "--tags", "baseline_idempotency",
                             *(["-e", json.dumps({"commission_first_changes": "{{ commission_host_changes }}"})]
                               if drift == "shadow" else [])], cwd=tmp_path, capture_output=True,
                            text=True, timeout=45, env={**os.environ, "ANSIBLE_BECOME": "false",
                                                        "ANSIBLE_CACHE_PLUGIN": "memory"})
    record = json.loads(checkpoint.read_text())
    if drift == "shadow":
        assert result.returncode != 0 and "preexisting baseline" in result.stdout, result.stdout + result.stderr
        assert record["status"] == "not_tested" and not (tmp_path / "state").exists()
    elif drift:
        assert result.returncode != 0 and "second baseline pass" in result.stdout, result.stdout + result.stderr
        assert record["status"] != "pass"
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert record["status"] == "pass" and record["second_pass_changes"] == 0


@pytest.mark.parametrize("scenario,services,inference", [
    ("healthy", "PASS", "PASS"),
    ("gpu0-down", "FAIL", "PASS"),
    ("gpu1-down", "FAIL", "PASS"),
    ("gpu1-missing", "PASS", "NOT_TESTED"),
    ("at-cutoff", "PASS", "PASS"),
    ("before-cutoff", "PASS", "NOT_TESTED"),
    ("after-now", "PASS", "NOT_TESTED"),
    ("rollback-only", "PASS", "NOT_TESTED"),
    ("invalid-time", "PASS", "NOT_TESTED"),
])
def test_production_local_validation_targets(tmp_path, monkeypatch, scenario, services, inference):
    import datetime as dt

    host = yaml.safe_load((REPO_ROOT / "inventory/production/host_vars/ai-5820-01.yml").read_text())
    gpu0 = host["llama_cpp_container_workers"]["worker1"]
    active = {w["worker_id"] for w in host["orchestrator_gateway_workers"]
              if w.get("state") != "stopped" and w["endpoint"].startswith("http://127.0.0.1:")}
    retired = host["vllm_xpu_workers"]["worker1"]["service_name"]
    mod = load_aggregator()
    inactive = {retired}
    if scenario == "gpu0-down":
        inactive.add(gpu0["service_name"])
    elif scenario == "gpu1-down":
        inactive.add(host["strata_worker_service_name"])
    monkeypatch.setattr(mod, "_systemctl", lambda verb, unit: "inactive" if unit in inactive else "active")
    now = dt.datetime(2026, 12, 15, tzinfo=dt.timezone.utc)
    rows = []
    for worker in sorted(active):
        times = ["2026-12-15T01:00:00+01:00"]
        if scenario == "gpu1-missing" and worker != gpu0["worker_id"]:
            continue
        if scenario == "at-cutoff":
            times = ["2026-12-14T00:00:00Z"]
        elif scenario == "before-cutoff":
            times = ["2026-12-13T23:59:59.999999Z"]
        elif scenario == "after-now":
            times = ["2026-12-15T00:00:00.000001Z"]
        if worker == gpu0["worker_id"]:
            if scenario == "rollback-only":
                worker = "b0-live-vllm-worker1"
            else:
                if scenario == "invalid-time":
                    times.clear()
                times.extend(["2030-01-01T00:00:00Z", "2026-12-14T23:59:00"])
        rows.extend(dict(event="response_validated", worker_id=worker, termination="stop", recorded_at=t)
                    for t in times)
    chain = tmp_path / "chain.jsonl"
    chain.write_text("".join(json.dumps(row) + "\n" for row in rows))
    checks = mod.observe_live_checks({}, required_units=host["validation_required_units"],
                                     reconcile_stamp=None, vault_config=None,
                                     inference_workers=host["validation_inference_workers"],
                                     gateway_evidence=str(chain), now=now)
    assert checks["required_services"]["status"] == services
    assert checks["single_gpu_inference"]["status"] == inference
    assert set(host["validation_inference_workers"]) == active
    assert {gpu0["service_name"], host["strata_worker_service_name"]} <= set(host["validation_required_units"])
    assert retired not in host["validation_required_units"]


@pytest.mark.parametrize("release,expected,identity", [
    ('ID=fedora\nVERSION_ID="42"\n', "FAIL", "fedora 42"),
    ('ID=linuxmint\nID_LIKE="ubuntu debian"\nVERSION_ID=26.04\n', "FAIL", "linuxmint 26.04"),
    ('VERSION_ID="26.04"\n', "NOT_TESTED", "unknown 26.04"),
    ('ID="ubuntu"\n', "NOT_TESTED", "Ubuntu ?"),
    ('ID="ubuntu"\nVERSION_ID="26.04"\n', "PASS", "Ubuntu 26.04"),
    ('ID=ubuntu\nVERSION_ID="42"\n', "NOT_TESTED", "Ubuntu ?"),
    ('ID=ubuntu\nVERSION_ID="26.04bad"\n', "NOT_TESTED", "Ubuntu ?"),
    ('ID=ubuntu\nVERSION="24.04.4rc1"\n', "NOT_TESTED", "Ubuntu ?"),
])
def test_gpu_stack_distribution_identity(tmp_path, monkeypatch, release, expected, identity):
    mod = load_aggregator()
    passing = {key: {"status": "PASS"} for key in ("gpu_count", "gpu_model", "level_zero", "pytorch_xpu")}
    monkeypatch.setattr(mod.os, "uname", lambda: type("U", (), {"release": "6.17.0"})())
    path = tmp_path / "os-release"
    path.write_text(release)
    result = mod._gpu_stack_check(passing, path)
    assert result["status"] == expected
    assert result["observed"]["value"].startswith(identity + ", kernel ")
    assert str(path) in result["evidence_refs"]


def test_commission_drops_previous_runtime_results(tmp_path):
    import os

    plays = []
    for tag in ("pytorch_xpu", "inference"):
        phase = commission_play(tag)
        checkpoint = phase["tasks"][-1]
        conditions = checkpoint["when"]
        resets = [task for task in phase["pre_tasks"] if "ansible.builtin.set_fact" in task]
        previous = {key: {"rc": 0} for key in (
            "pytorch_xpu_promotion", "pytorch_xpu_commission_validation",
            "vllm_xpu_live_validation_run", "llama_cpp_sycl_live_validation_run")}
        plays.append(dict(hosts="localhost", connection="local", gather_facts=False,
                          vars=dict(capabilities=dict(gpu=True, inference=tag == "inference"),
                                    runtime_profiles=dict(vllm=dict(enabled=True))),
                          tasks=[{"ansible.builtin.set_fact": previous}, *resets,
                                 {"ansible.builtin.debug": {"msg": "accepted"}, "when": conditions,
                                  "register": "attempt"},
                                 {"ansible.builtin.assert": {"that": ["attempt is skipped"]}}]))
        fresh = ("pytorch_xpu_promotion", "pytorch_xpu_commission_validation") if tag == "pytorch_xpu" else (
            "vllm_xpu_live_validation_run",)
        for invalid in ({"rc": False}, {"rc": 0, "skipped": True}, {"rc": 0, "failed": True}):
            plays[-1]["tasks"].extend([
                {"ansible.builtin.set_fact": {
                    "capabilities": {"gpu": True, "inference": True}, **dict.fromkeys(fresh, invalid)}},
                {"ansible.builtin.debug": {"msg": "accepted"}, "when": conditions, "register": "attempt"},
                {"ansible.builtin.assert": {"that": ["attempt is skipped"]}},
            ])
        plays[-1]["tasks"].extend([
            {"ansible.builtin.set_fact": {"capabilities": {"gpu": True, "inference": True}}},
            *[{"ansible.builtin.command": "/bin/true", "register": key} for key in fresh],
            {"ansible.builtin.assert": {"that": conditions}},
        ])
    local = tmp_path / "attempt.yml"
    local.write_text(yaml.safe_dump(plays))
    result = subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", local],
                            cwd=tmp_path, capture_output=True, text=True, timeout=30,
                            env={**os.environ, "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"})
    assert result.returncode == 0, result.stdout + result.stderr


def test_reboot_marker_stops_commissioning(tmp_path):
    import os

    tasks = commission_play("omix")["tasks"]
    marker = tmp_path / "reboot-required"
    probe = next(t for t in tasks if t.get("register") == "commission_reboot_stat")
    probe["ansible.builtin.stat"]["path"] = str(marker)
    play = dict(hosts="localhost", connection="local", gather_facts=False,
                vars=dict(capabilities=dict(gpu=True)), tasks=[probe, tasks[-1]])
    local = tmp_path / "reboot.yml"
    local.write_text(yaml.safe_dump([play]))
    for pending in (False, True):
        if pending:
            marker.touch()
        result = subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", local],
                                cwd=tmp_path, capture_output=True, text=True, timeout=30,
                                env={**os.environ, "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"})
        assert (result.returncode != 0) == pending, result.stdout + result.stderr
        assert ("Reboot is required after OMIX" in result.stdout) == pending


@pytest.mark.parametrize("records,status", [
    ([{"rule": "rocm_gpu_agent", "status": "PASS"}, {"rule": "rocm_gpu_agent", "status": "FAIL"}], "FAIL"),
    (None, "NOT_TESTED"),
    ([{"rule": ["rocm_gpu_agent"], "status": "PASS"}], "NOT_TESTED"),
])
def test_rocm_ambiguous_hardware_evidence(tmp_path, records, status):
    profile = yaml.safe_load((REPO_ROOT / "profiles/hardware/ms_s1_max_strix_halo.yml").read_text())
    (tmp_path / "hardware.json").write_text(json.dumps({"checks": records}))
    checks = load_aggregator().discover_evidence_checks(tmp_path, profile, {})
    assert checks["rocm_gpu_agent"]["status"] == status


@pytest.mark.parametrize("skip", ["vllm_xpu", "llama_cpp_sycl", None])
def test_inference_checkpoint_requires_both_enabled_runtimes(tmp_path, skip):
    import os

    play = commission_play("inference")
    play.update(hosts="localhost", connection="local", gather_facts=False)
    play["vars"] = dict(capabilities=dict(gpu=True, inference=True),
                        runtime_profiles=dict(vllm=dict(enabled=True), llama_cpp=dict(enabled=True)))
    for role in ("vllm_xpu", "llama_cpp_sycl"):
        folder = tmp_path / "roles" / role / "tasks"
        folder.mkdir(parents=True)
        result = f"{role}_live_validation_run"
        play["vars"][result] = {"rc": 0}
        (folder / "main.yml").write_text(yaml.safe_dump([{
            "ansible.builtin.command": "/bin/true", "register": result, "when": skip != role,
        }]))

    checkpoints = tmp_path / "checkpoints"
    checkpoints.mkdir()
    receipt = checkpoints / "inference.json"
    receipt.write_text('{"status":"pass","stale":true}')
    local = tmp_path / "attempt.yml"
    local.write_text(yaml.safe_dump([play]))
    begin = REPO_ROOT / "playbooks/commission/begin.yml"
    if begin.exists():
        (tmp_path / "commission").mkdir()
        (tmp_path / "commission/begin.yml").write_text(begin.read_text())
    for path in tmp_path.rglob("*.yml"):
        path.write_text(path.read_text().replace("/var/lib/local-ai/evidence/checkpoints", str(checkpoints))
                        .replace("owner: root", "owner: null").replace("group: root", "group: null"))
    run = subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", local,
                          "--tags", "inference"], cwd=tmp_path, capture_output=True, text=True, timeout=30,
                         env={**os.environ, "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"})
    assert run.returncode == 0, run.stdout + run.stderr
    record = json.loads(receipt.read_text())
    assert record["status"] == ("not_tested" if skip else "pass")
    assert "stale" not in record


@pytest.mark.parametrize("tag,keys", [
    ("pytorch_xpu", ["pytorch_xpu_promotion", "pytorch_xpu_commission_validation"]),
    ("inference", ["vllm_xpu_live_validation_run"]),
])
def test_commission_rejects_pinned_results(tmp_path, tag, keys):
    import os

    play = commission_play(tag)
    play.update(hosts="localhost", connection="local", gather_facts=False)
    play["vars"] = dict(capabilities=dict(gpu=True, inference=tag == "inference"),
                        runtime_profiles=dict(vllm=dict(enabled=True)))
    for role in ("pytorch_xpu", "vllm_xpu", "llama_cpp_sycl"):
        folder = tmp_path / "roles" / role / "tasks"
        folder.mkdir(parents=True)
        (folder / "main.yml").write_text("[]\n")
    checkpoints = tmp_path / "checkpoints"
    checkpoints.mkdir()
    receipt = checkpoints / f"{tag}.json"
    receipt.write_text('{"status":"pass","stale":true}')
    local = tmp_path / "attempt.yml"
    (tmp_path / "commission").mkdir()
    for path, text in [(local, yaml.safe_dump([play])),
                       (tmp_path / "commission/begin.yml", (REPO_ROOT / "playbooks/commission/begin.yml").read_text())]:
        path.write_text(text.replace("/var/lib/local-ai/evidence/checkpoints", str(checkpoints))
                        .replace("owner: root", "owner: null").replace("group: root", "group: null"))
    run = subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", local,
                          "--tags", tag, "-e", json.dumps(dict.fromkeys(keys, {"rc": 0}))],
                         cwd=tmp_path, capture_output=True, text=True, timeout=30,
                         env={**os.environ, "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"})
    assert json.loads(receipt.read_text())["status"] == "not_tested"
    assert run.returncode != 0 and "Runtime results cannot be overridden" in run.stdout


@pytest.mark.parametrize("extra,status", [
    ({"expected_device_count": 2, "device_count": 2}, "PASS"),
    ({"expected_device_count": 1}, "FAIL"),
    ({"expected_count": 2.0}, "FAIL"),
    ({"device_count": 2.0}, "FAIL"),
])
def test_xpu_count_consistency(tmp_path, extra, status):
    report = dict(status="PASS", observed_count=2, expected_count=2, physical_acceptance=True)
    report.update(extra)
    (tmp_path / "xpu-validation.json").write_text(json.dumps(report))
    checks = load_aggregator().discover_evidence_checks(tmp_path, _load_d5820_profile(), {})
    assert checks["pytorch_xpu"]["status"] == status


@pytest.mark.parametrize("extra,status", [
    ({"reboot_required": False}, "reboot_required"),
    ({"commission_reboot_stat": {"stat": {"exists": False}}}, "not_tested"),
])
def test_omix_reboot_evidence_cannot_be_overridden(tmp_path, extra, status):
    import os

    play = commission_play("omix")
    play.update(hosts="localhost", connection="local", gather_facts=False, vars={"capabilities": {"gpu": True}})
    role = tmp_path / "roles/intel_gpu/tasks"
    role.mkdir(parents=True)
    (role / "main.yml").write_text("[]\n")
    marker = tmp_path / "reboot-required"
    marker.touch()
    checkpoints = tmp_path / "checkpoints"
    checkpoints.mkdir()
    for phase in ("omix", "inference"):
        (checkpoints / f"{phase}.json").write_text('{"status":"pass"}')
    local = tmp_path / "attempt.yml"
    (tmp_path / "commission").mkdir()
    for path, text in [(local, yaml.safe_dump([play])),
                       (tmp_path / "commission/begin.yml", (REPO_ROOT / "playbooks/commission/begin.yml").read_text())]:
        path.write_text(text.replace("/var/lib/local-ai/evidence/checkpoints", str(checkpoints))
                        .replace("/var/run/reboot-required", str(marker))
                        .replace("owner: root", "owner: null").replace("group: root", "group: null"))
    run = subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", local,
                          "--tags", "omix", "-e", json.dumps(extra)], cwd=tmp_path, capture_output=True,
                         text=True, timeout=45, env={**os.environ, "ANSIBLE_BECOME": "false",
                                                    "ANSIBLE_CACHE_PLUGIN": "memory"})
    assert run.returncode != 0, run.stdout + run.stderr
    assert json.loads((checkpoints / "omix.json").read_text())["status"] == status
    assert json.loads((checkpoints / "inference.json").read_text())["status"] == "not_tested"


@pytest.mark.parametrize("record", [None, [], "PASS"])
def test_malformed_blocking_record(record):
    mod = load_aggregator()
    checks = {name: {"status": "PASS"} for name in mod.REQUIRED_CHECKS_SPEC}
    checks["gpu_count"] = record
    doc = mod.build_validation_document(node_id="test", environment="production", hardware_profile="p620_dual_b65",
                                        git_sha="0" * 40, simulated=True, checks_data=checks)
    assert doc["status"] == "BLOCKED"


@pytest.mark.parametrize("stamp,status", [
    ("2026-10-11T00:00:00.000000001Z", "NOT_TESTED"),
    ("2026-10-11T01:00:00+00:60", "NOT_TESTED"),
    ("2026-10-11T01:00:00.000000000+01:00", "PASS"),
    ("2026-10-10T23:59:59.999999999Z", "PASS"),
])
def test_completion_precision(stamp, status, tmp_path):
    import datetime as dt

    chain = tmp_path / "chain"
    chain.write_text(json.dumps(dict(event="response_validated", worker_id="gpu", termination="stop",
                                     recorded_at=stamp)))
    now = dt.datetime(2026, 10, 11, tzinfo=dt.timezone.utc)
    assert load_aggregator()._inference_check(chain, ["gpu"], 24, now)["status"] == status


@pytest.mark.parametrize("extra", [
    '"recorded_at":"2030-01-01T00:00:00Z"',
    '"worker_id":"other"',
    '"termination":"error"',
    '"nested":' + '[' * 10000 + '0' + ']' * 10000,
], ids=["future", "worker", "termination", "deep"])
def test_ambiguous_completion_cannot_supply_coverage(extra, tmp_path):
    import datetime as dt

    check = load_aggregator()._inference_check
    now = dt.datetime(2026, 10, 11, tzinfo=dt.timezone.utc)
    valid = json.dumps(dict(event="response_validated", worker_id="gpu", termination="stop",
                            recorded_at="2026-10-11T00:00:00Z"))
    chain = tmp_path / "chain"
    invalid = "{" + extra + "," + valid[1:]
    chain.write_text(invalid)
    assert check(chain, ["gpu"], 24, now)["status"] == "NOT_TESTED"
    chain.write_text(invalid + "\n" + valid)
    assert check(chain, ["gpu"], 24, now)["status"] == "PASS"


def test_ms_s1_live_validation_targets(tmp_path, monkeypatch):
    import datetime as dt

    host = yaml.safe_load((REPO_ROOT / "inventory/production/host_vars/ai-ms-s1-max-01.yml").read_text())
    mod = load_aggregator()
    worker = host["hrx_loom_worker_id"]
    assert host["hrx_loom_enabled"] and host["hrx_loom_exclusive"]
    assert host["validation_inference_workers"] == [worker]
    assert host["validation_gateway_evidence"] == "/var/lib/aihost-gateway/evidence-chain.jsonl"
    assert host["validation_reconcile_stamp"] == "/var/lib/local-ai/evidence/reconcile-last.json"
    assert "vault_access" in host["validation_not_applicable"]
    units = host["validation_required_units"]
    assert {"aihost-hrx-loom.service", "aihost-orchestrator-gateway.service",
            "prometheus-node-exporter.service", "aihost-metrics.timer"} <= set(units)
    chain = tmp_path / "chain.jsonl"
    now = dt.datetime(2026, 12, 16, tzinfo=dt.timezone.utc)
    for inactive, source in [(None, worker), ("aihost-hrx-loom.service", "ms-s1-hip-qwen38-27b")]:
        monkeypatch.setattr(mod, "_systemctl", lambda verb, name: "inactive" if name == inactive else "active")
        chain.write_text(json.dumps(dict(event="response_validated", worker_id=source,
                                         termination="stop", recorded_at=now.isoformat())) + "\n")
        checks = mod.observe_live_checks({}, required_units=units, reconcile_stamp=None, vault_config=None,
                                         inference_workers=host["validation_inference_workers"],
                                         gateway_evidence=str(chain), now=now)
        assert checks["required_services"]["status"] == ("FAIL" if inactive else "PASS")
        assert checks["single_gpu_inference"]["status"] == ("PASS" if source == worker else "NOT_TESTED")
