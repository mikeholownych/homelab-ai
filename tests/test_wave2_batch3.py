"""Wave 2 Batch 3: read-only drift check, TLS cert AIOps cause, peer Loom attribution."""
from __future__ import annotations

import hashlib
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _snapshot(root: Path) -> dict:
    result = {}
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        info = path.stat()
        if path.is_dir():
            result[rel] = ("dir", info.st_mtime_ns)
        else:
            result[rel] = ("file", info.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
    return result


def test_drift_check_mode_leaves_fixture_evidence_untouched(tmp_path):
    evidence = tmp_path / "evidence"
    hardware = tmp_path / "hardware"
    tuning = tmp_path / "tuning"
    bin_dir = tmp_path / "bin"
    for directory in (evidence, evidence / "manual", hardware, tuning, bin_dir):
        directory.mkdir(parents=True)
    (evidence / "validation.json").write_text(json.dumps({"status": "PASS", "summary": {}}))
    (evidence / "manual" / "sentinel.json").write_text('{"keep": true}\n')
    (hardware / "observed.json").write_text((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    observed_fixture = ROOT / "tests/fixtures/hardware/healthy.json"
    hardware_stub = bin_dir / "collect-hardware"
    hardware_stub.write_text(f"#!/bin/sh\ncat {observed_fixture}\n")
    hardware_stub.chmod(0o755)
    tuning_stub = bin_dir / "collect-telemetry"
    tuning_stub.write_text(
        f"#!/bin/sh\nexec {sys.executable} {ROOT / 'roles/os_tuning/files/collect_telemetry.py'}\n"
    )
    tuning_stub.chmod(0o755)
    # os_tuning checks requires a baseline profile and collected telemetry; stub collector uses real read-only collector.
    inventory = tmp_path / "inventory.ini"
    inventory.write_text(
        "[ai_hosts]\nlocalhost ansible_connection=local ansible_become=false "
        f"ansible_python_interpreter={sys.executable}\n"
    )
    before = _snapshot(evidence)
    before_hw = _snapshot(hardware)
    before_tuning = _snapshot(tuning)
    extra = {
        "local_ai_evidence_dir": str(evidence),
        "drift_check_evidence_dir": str(evidence),
        "hardware_profile": "p620_dual_b65",
        "hardware_inventory_work_dir": str(hardware),
        "hardware_inventory_observed_path": str(hardware / "observed.json"),
        "hardware_inventory_install_dir": str(bin_dir),
        "hardware_inventory_collector_path": str(hardware_stub),
        "hardware_validation_work_dir": str(hardware),
        "hardware_validation_observed_path": str(hardware / "observed.json"),
        "hardware_validation_evidence_dir": str(evidence),
        "hardware_validation_install_dir": str(bin_dir),
        "hardware_validation_classifier_path": str(bin_dir / "classifier"),
        "hardware_validation_profile_path": str(ROOT / "profiles/hardware/p620_dual_b65.yml"),
        "os_tuning_profile": "baseline",
        "os_tuning_work_dir": str(tuning),
        "os_tuning_evidence_dir": str(evidence),
        "os_tuning_install_dir": str(bin_dir),
        "os_tuning_collector_path": str(tuning_stub),
        "validation_evidence_dir": str(evidence),
        "validation_output_path": str(evidence / "validation.json"),
        "validation_summary_path": str(evidence / "validation_summary.txt"),
        "validation_profile_json_path": str(evidence / "hardware-profile-expected.json"),
        "validation_install_dir": str(bin_dir),
        "validation_aggregator_path": str(bin_dir / "aggregator"),
        "validation_checks_input_path": str(tuning / "tuning-checks.json"),
        "monitoring_alert_script_path": str(bin_dir / "alert"),
    }
    result = subprocess.run(
        [str(ROOT / ".venv/bin/ansible-playbook"), "-i", str(inventory),
         str(ROOT / "playbooks/drift-check.yml"), "--check", "--diff",
         "-e", json.dumps(extra)],
        cwd=ROOT, capture_output=True, text=True, timeout=90,
        env=dict(os.environ, ANSIBLE_BECOME="false", ANSIBLE_NOCOLOR="1",
                 ANSIBLE_CACHE_PLUGIN="memory", ANSIBLE_LOCAL_TEMP=str(tmp_path / "ansible-local")),
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "Drift assessment complete in check mode" in output
    assert "no_drift" in output
    assert _snapshot(evidence) == before
    assert _snapshot(hardware) == before_hw
    assert _snapshot(tuning) == before_tuning


def test_classifier_no_write_leaves_output_directory_absent(tmp_path):
    profile = json.loads(json.dumps(yaml.safe_load(
        (ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())))
    observed = (ROOT / "tests/fixtures/hardware/healthy.json").read_text()
    output_dir = tmp_path / "must-not-exist"
    result = subprocess.run(
        [sys.executable, str(ROOT / "roles/hardware_validation/files/classify_hardware.py"),
         "--profile-json", json.dumps(profile), "--observed", "-", "--no-write"],
        input=observed, text=True, capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["status"] == "pass"
    assert not output_dir.exists()
    # The old writer path still produces evidence in normal mode.
    profile_file = tmp_path / "profile.json"
    profile_file.write_text(json.dumps(profile))
    observed_file = tmp_path / "observed.json"
    observed_file.write_text(observed)
    normal = subprocess.run(
        [sys.executable, str(ROOT / "roles/hardware_validation/files/classify_hardware.py"),
         "--profile", str(profile_file), "--observed", str(observed_file),
         "--output-dir", str(output_dir)],
        text=True, capture_output=True, timeout=10,
    )
    assert normal.returncode == 0, normal.stderr
    assert (output_dir / "hardware.json").is_file()


def test_gateway_tls_alerts_are_classified_and_routed_to_operator_runbook(tmp_path):
    from orchestrator_runtime.aiops import Correlator
    from orchestrator_runtime.remediation import plan, remediate

    c = Correlator(tmp_path / "incidents", tmp_path / "traces")
    alerts = [
        {"labels": {"alertname": "AihostGatewayCertExpiringSoon", "instance": "ai-5820-01",
                    "job": "aihost_gateway"}, "status": "firing",
         "startsAt": "2026-12-17T00:00:00Z"},
        {"labels": {"alertname": "AIHostGatewayCertExpiringSoon", "host": "ai-ms-s1-max-01"},
         "status": "firing", "startsAt": "2026-12-17T00:01:00Z"},
    ]
    rows = c.update(alerts, 1000)
    assert len(rows) == 2
    assert {row["root_cause"] for row in rows} == {"tls_cert_expiring"}
    row = next(row for row in rows if row["host"] == "ai-5820-01")
    action = plan(row)
    assert action == ("ai-5820-01", "runbook", "gateway-tls-cert-renewal")
    assert "qualification-canary" not in ":".join(action)

    audit = tmp_path / "audit.jsonl"
    calls = []
    dry = remediate(row, audit, lambda *args: calls.append(args), lambda _: 200, apply=False, now=10)
    assert dry["outcome"] == "dry_run" and dry["action"] == "ai-5820-01:runbook:gateway-tls-cert-renewal"
    manual = remediate(row, audit, lambda *args: calls.append(args), lambda _: 200, apply=True, now=11)
    assert manual["outcome"] == "manual_review" and manual["action"] == "ai-5820-01:runbook:gateway-tls-cert-renewal"
    assert calls == []
    # Existing attestation cause still routes to its canary, never the TLS runbook.
    assert plan(dict(row, root_cause="cert_or_attestation_expiring")) == (
        "ai-5820-01", "start", "aihost-qualification-canary.service")


def test_peer_loom_alert_is_canonicalized_deduplicated_and_routed_to_ms_s1(tmp_path):
    from orchestrator_runtime.aiops import Correlator
    from orchestrator_runtime.remediation import plan

    c = Correlator(tmp_path / "incidents", tmp_path / "traces")
    starts = "2026-12-17T00:00:00Z"
    alerts = [
        {"labels": {"alertname": "AihostWorkerUnhealthy", "instance": "ai-5820-01",
                    "worker_id": "ms-s1-hrx-loom-qwen4-peer"}, "status": "firing", "startsAt": starts},
        {"labels": {"alertname": "AihostWorkerUnhealthy", "instance": "ai-5820-01",
                    "worker_id": "ms-s1-hrx-loom-qwen4-peer", "severity": "warning"},
         "status": "firing", "startsAt": starts},
        {"labels": {"alertname": "AihostWorkerUnhealthy", "instance": "ai-ms-s1-max-01",
                    "worker_id": "ms-s1-hrx-loom-qwen4"}, "status": "firing", "startsAt": starts},
    ]
    rows = c.update(alerts[:1], 100)
    assert rows[0]["host"] == "ai-ms-s1-max-01" and rows[0]["device"] == "ms-s1-hrx-loom-qwen4"
    rows = c.update(alerts[1:], 105)
    assert len(rows) == 1
    row = rows[0]
    assert row["host"] == "ai-ms-s1-max-01" and row["device"] == "ms-s1-hrx-loom-qwen4"
    assert row["root_cause"] == "worker_unhealthy"
    assert plan(row) == ("ai-ms-s1-max-01", "restart", "aihost-hrx-loom.service")
    assert plan(dict(row, host="ai-5820-01", device="ms-s1-hrx-loom-qwen4-peer")) == (
        "ai-ms-s1-max-01", "restart", "aihost-hrx-loom.service")


def test_peer_alert_webhook_and_rca_context_use_owning_ms_s1_host(tmp_path, monkeypatch):
    import pytest
    pytest.importorskip("httpx")
    from starlette.testclient import TestClient
    from orchestrator_gateway import asgi
    from orchestrator_runtime import CapabilityRegistry, ClientRegistry, EvidenceStore, OrchestratorRuntime

    incidents = tmp_path / "incidents"
    traces = tmp_path / "traces"
    original = asgi.Correlator

    def correlator(**kwargs):
        c = original(incidents, traces, host=kwargs.get("host", "localhost"))
        from orchestrator_runtime import aiops
        real_timestamp = aiops.timestamp
        # Keep both synthetic alerts inside one grouping window.
        monkeypatch.setattr(aiops, "timestamp", lambda _: real_timestamp("2026-12-17T00:00:00Z"))
        return c

    monkeypatch.setattr(asgi, "Correlator", correlator)
    runtime = OrchestratorRuntime(CapabilityRegistry([]), {}, EvidenceStore(tmp_path / "e.jsonl"))
    token = "fixture-monitor-token"
    app = asgi.create_asgi_gateway(runtime, clients=ClientRegistry([]), monitoring_token=token, listener="local")
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer " + token
        alerts = [
            {"labels": {"alertname": "AihostWorkerUnhealthy", "instance": "ai-5820-01",
                        "worker_id": "ms-s1-hrx-loom-qwen4-peer"}, "status": "firing"},
            {"labels": {"alertname": "AihostWorkerUnhealthy", "instance": "ai-ms-s1-max-01",
                        "worker_id": "ms-s1-hrx-loom-qwen4"}, "status": "firing"},
        ]
        assert client.post("/aiops/webhook/api/v2/alerts", json=alerts).status_code == 200
        rows = client.get("/aiops/incidents").json()["incidents"]
        assert len(rows) == 1
        row = rows[0]
        assert (row["host"], row["device"], row["root_cause"]) == (
            "ai-ms-s1-max-01", "ms-s1-hrx-loom-qwen4", "worker_unhealthy")
    # RCA context canonicalizes legacy reporting-gateway peer rows to MS-S1 units.
    rca = runpy.run_path(str(ROOT / "scripts/aiops-rca"))
    legacy = dict(id="a" * 64, host="ai-5820-01", device="ms-s1-hrx-loom-qwen4-peer",
                  root_cause="worker_unhealthy", status="active", start=1)
    calls = []

    class Hosts(dict):
        pass

    def request(host, path):
        assert (host, path) == ("ai-5820-01", "/aiops/incidents")
        return {"incidents": [legacy]}

    def ssh(args, **kwargs):
        calls.append((args[-2], kwargs["input"].splitlines()[0]))
        return "{}"

    monkeypatch.setitem(rca["context"].__globals__, "request", request)
    monkeypatch.setattr(subprocess, "check_output", ssh)
    result = rca["context"]("ai-5820-01", legacy["id"])
    assert calls == [("10.0.8.6", "WORKERS=['aihost-hrx-loom.service']")]
    assert result["incident"]["host"] == "ai-ms-s1-max-01"
    assert result["incident"]["device"] == "ms-s1-hrx-loom-qwen4"

def test_aiops_remediate_cli_dry_run_tls_cert_binding(tmp_path, monkeypatch):
    cli = runpy.run_path(str(ROOT / "scripts/aiops-remediate"))
    row = dict(id="f" * 64, host="ai-5820-01", device="host", root_cause="tls_cert_expiring", status="active")
    audit = tmp_path / "audit.jsonl"
    monkeypatch.setitem(cli["main"].__globals__, "AUDIT", audit)
    monkeypatch.setitem(cli["rca"], "request", lambda *_: {"incidents": [row]})
    binding = cli["rca"]["incident_key"](row)
    monkeypatch.setattr(sys, "argv", [
        "aiops-remediate", "--dry-run", "--incident-id", row["id"],
        "--expected-action", "ai-5820-01:runbook:gateway-tls-cert-renewal",
        "--expected-cause", "tls_cert_expiring", "--expected-binding", binding,
    ])
    assert cli["main"]() == 0
    record = json.loads(audit.read_text().splitlines()[-1])
    assert record["action"] == "ai-5820-01:runbook:gateway-tls-cert-renewal"
    assert record["outcome"] == "dry_run"

