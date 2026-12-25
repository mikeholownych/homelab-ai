"""Phase 3a contract: ai-ms-s1-max-01 is a production peer, no longer a lab host."""
import json
import shlex
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
HOST = "ai-ms-s1-max-01"


def jinja_env() -> jinja2.Environment:
    """Ansible's trim_blocks plus its bool filter (templates here are rendered without Ansible)."""
    env = jinja2.Environment(trim_blocks=True)
    env.filters["bool"] = bool
    env.filters["to_json"] = json.dumps
    return env


def load(path: str):
    return yaml.safe_load((ROOT / path).read_text())


def test_production_hosts_registers_ms_s1_max():
    hosts = load("inventory/production/hosts.yml")
    for group in ("production", "inference", "gpu", "monitoring", "cluster"):
        assert HOST in hosts["all"]["children"][group]["hosts"], group


def test_lab_no_longer_lists_live_ms_s1_max():
    hosts = load("inventory/lab/hosts.yml")
    for name, group in hosts["all"]["children"].items():
        assert HOST not in (group or {}).get("hosts", {}), name
    assert not (ROOT / f"inventory/lab/host_vars/{HOST}.yml").exists()


def test_production_host_vars_promotion_contract():
    hv = load(f"inventory/production/host_vars/{HOST}.yml")
    assert hv["node_metadata"]["environment"] == "production"
    assert hv["capabilities"]["cluster_eligible"] is True
    features = hv["features"]
    for flag in ("monitoring", "scheduled_reconciliation", "os_tuning"):
        assert features[flag] is True, flag
    for flag in (
        # Scrape target only, like ai-5820-01: the observability stack lives on the grafana host.
        "observability",
        "model_registry",
        "clustering",
        "cmdb_export",
        "itsm_integration",
        "ray_enabled",
        "distributed_vllm_enabled",
    ):
        assert features[flag] is False, flag
    loom_evaluation = (
        hv.get("hrx_loom_managed") is True
        and hv.get("hrx_loom_enabled") is True
        and hv.get("hrx_loom_exclusive") is True
    )
    assert hv["inference_service_enabled"] is (not loom_evaluation)
    assert hv["llama_cpp_hip_enabled"] is False
    (gufo,) = hv["inference_service_workers"]
    assert gufo["worker_id"] == "ms-s1-gufo-qwen38-27b"
    assert gufo["port"] == 8101
    # The LAN bind and its key-file paths stay declared for the HIP rollback artifact.
    assert hv["llama_cpp_hip_host"] == "10.0.8.6"
    assert hv["orchestrator_gateway_enabled"] is True
    assert hv["security_firewall_enabled"] is True
    assert hv["security_inference_api_firewall_enabled"] is True
    assert hv["security_inference_api_cidrs"] == ["10.0.8.5/32"]
    assert hv["security_inference_api_ports"] == [8101]
    assert hv["rocm_install_enabled"] is True
    assert hv["intel_gpu_install_enabled"] is False
    assert hv["intel_gpu_physical_validation_enabled"] is False
    assert hv["users_runtime_rootless_enabled"] is True
    assert hv["storage_lvm"]["enabled"] is True


def test_ms_s1_gateway_exposes_only_the_exclusive_qwen4_loom_route():
    """The temporary Loom profile has one loopback-only Qwen4 worker and no inherited capabilities."""
    hv = load(f"inventory/production/host_vars/{HOST}.yml")
    assert hv["orchestrator_gateway_engine"] == "asgi"
    assert hv["orchestrator_gateway_remote_host"] == "10.0.8.6"
    assert hv["orchestrator_gateway_remote_port"] == 8443
    assert hv["orchestrator_gateway_tls_sans"] == ["IP:10.0.8.6", "DNS:ai-ms-s1-max-01"]

    aliases = hv["orchestrator_gateway_model_aliases"]
    assert aliases == {"engineering/qwen4-loom": {
        "pool": "loom", "reasoning": {"mode": "on", "budget": 4096, "answer_allowance": 8192}}}

    routes = hv["orchestrator_gateway_routes"]
    assert [route["id"] for route in routes] == ["qwen4-loom", "default"]
    assert routes[0]["match"] == {"model": ["engineering/qwen4-loom"]}
    assert routes[0]["pool"] == routes[1]["pool"] == "loom"
    assert routes[0]["fallback"] == routes[1]["fallback"] == []

    workers = {w["worker_id"]: w for w in hv["orchestrator_gateway_workers"]}
    assert set(workers) == {"ms-s1-hip-qwen38-27b", "ms-s1-vulkan-qwen36-mtp", "ms-s1-hrx-loom-qwen4"}
    assert workers["ms-s1-hip-qwen38-27b"]["state"] == "stopped"
    assert workers["ms-s1-vulkan-qwen36-mtp"]["state"] == "stopped"
    loom = workers["ms-s1-hrx-loom-qwen4"]
    assert loom["auth_mode"] == "none"
    assert loom["endpoint"] == "http://127.0.0.1:18080"
    assert loom["pool"] == "loom" and loom["engine"] == "hrx_loom"
    assert loom["model_id"] == "Qwen/Qwen4-35B-A3B"
    # Single-tool proposal and JSON-object shape passed direct Loom probes; gateway evidence is pinned below.
    assert loom["capabilities"] == ["navigation", "reasoning", "structured_output", "tool_call_proposal", "vision"]
    assert loom["context_limit"] == 131072 and loom["max_concurrency"] == 8
    assert loom["resource_envelope"]["initial_rows"] == 4
    assert loom["resource_envelope"]["http_connection_limit"] == 64
    assert loom["status"] == "qualified"
    probe = load("playbooks/gateway_support_probe.yml")[0]
    assert probe["vars"]["gateway_support_probe_models"][HOST] == ["engineering/qwen4-loom"]
    assert loom["artifact_digest"].startswith("sha256:")
    assert hv["orchestrator_gateway_production_worker_count"] == 1
    capability_evidence = hv["orchestrator_gateway_capability_evidence"]
    assert set(capability_evidence) == {
        "sha256:ed973b193da4e1d8755e3735b6fc92d0e1d9c8f7d30bd2bde442fbc0de5e7928",
        "sha256:0b21525e972670ed59e1812e170b27c26355381f0656ecc4e25617ece7dac58b",
        "sha256:322e194ff79741c7baa497c240f677f54b201b0efab44ca8e50f122b39123482",
    }
    assert loom["artifact_digest"] in capability_evidence
    loom_capability_evidence = capability_evidence[loom["artifact_digest"]]
    assert loom_capability_evidence["tools"] == {
        "result": "pass", "evidence_id": "qwen4-loom-direct-tool-single-20261210T172525Z", "date": "2026-12-10"
    }
    assert loom_capability_evidence["structured_output"] == {
        "result": "pass", "evidence_id": "qwen4-loom-direct-json-object-schema-20261210T172623Z-172848Z",
        "date": "2026-12-10"
    }
    assert loom_capability_evidence["vision"] == {
        "result": "pass", "evidence_id": "qwen4-loom-direct-vision-red-20261210T174054Z", "date": "2026-12-10"
    }
    assert loom_capability_evidence["reasoning"]["result"] == "pass"
    assert loom_capability_evidence["reasoning_controllable"]["result"] == "pass"


def test_ms_s1_gateway_tls_port_open_to_controller_and_5820_peer_only():
    hv = load(f"inventory/production/host_vars/{HOST}.yml")
    assert {"port": 8443, "cidrs": ["10.0.8.95/32", "10.0.8.5/32"]} in hv["security_inference_api_port_cidrs"]
    assert hv["orchestrator_gateway_remote_client_cidrs"] == ["10.0.8.95/32", "10.0.8.5/32"]
    # The HIP worker port stays reachable from the 5820 gateway only.
    assert hv["security_inference_api_cidrs"] == ["10.0.8.5/32"]
    assert hv["security_inference_api_ports"] == [8101]


def test_ms_s1_gateway_does_not_replace_the_5820_controller_trust():
    hv = load(f"inventory/production/host_vars/{HOST}.yml")
    assert hv["orchestrator_gateway_tls_controller_trust_store_enabled"] is False
    assert hv["orchestrator_gateway_tls_pki_dir"].endswith("/pki/ai-ms-s1-max-01")
    intel = load("inventory/production/host_vars/ai-5820-01.yml")
    assert hv["orchestrator_gateway_tls_pki_dir"] != intel["orchestrator_gateway_tls_pki_dir"]


def test_5820_routes_to_the_remote_ms_s1_loom_worker_and_keeps_hip_stopped():
    """The parent routes through MS1's TLS gateway; the retired HIP worker stays stopped."""
    hv = load("inventory/production/host_vars/ai-5820-01.yml")
    aliases = hv["orchestrator_gateway_model_aliases"]
    assert "engineering/interactive-rocm" not in aliases
    assert aliases["engineering/lead"]["pool"] == "loom"
    assert aliases["engineering/deep"]["pool"] == "deep"
    assert aliases["engineering/lead-reasoning"]["pool"] == "loom"
    assert aliases["engineering/qwen4-loom"]["pool"] == "loom"

    routes = {route["id"]: route for route in hv["orchestrator_gateway_routes"]}
    _ids = [route["id"] for route in hv["orchestrator_gateway_routes"]]
    assert "interactive-rocm" not in routes
    assert routes["default"]["pool"] == "loom"
    assert routes["engineering-auto"]["fallback"] == ["loom", "deep"]

    workers = {w["worker_id"]: w for w in hv["orchestrator_gateway_workers"]}
    assert set(workers) == {
        "b0-live-vllm-worker1", "b0-live-strata-deep-worker", "b0-live-ornith15-gpu0",
        "ms-s1-hip-qwen38-27b", "ms-s1-hrx-loom-qwen4-peer",
    }
    assert workers["b0-live-ornith15-gpu0"]["pool"] == "ornith15"
    assert workers["b0-live-ornith15-gpu0"]["endpoint"] == "http://127.0.0.1:8002"
    assert workers["b0-live-vllm-worker1"]["state"] == "stopped"
    assert workers["b0-live-vllm-worker1"]["pool"] == "lead"
    assert workers["b0-live-vllm-worker1"]["endpoint"] == "http://127.0.0.1:8000"
    assert workers["b0-live-strata-deep-worker"]["pool"] == "deep"
    assert workers["b0-live-strata-deep-worker"]["endpoint"] == "http://127.0.0.1:8001"
    peer = workers["ms-s1-hrx-loom-qwen4-peer"]
    assert peer["pool"] == "loom" and peer["engine"] == "hrx_loom"
    assert peer["endpoint"] == "https://10.0.8.6:8443"
    assert peer["remote_gateway_worker_id"] == "ms-s1-hrx-loom-qwen4"
    assert "port" not in peer
    assert hv["orchestrator_gateway_production_worker_count"] == 3
    assert workers["ms-s1-hip-qwen38-27b"]["state"] == "stopped"


def test_ms_s1_rocm_reasoning_control_is_verified_for_the_deployed_artifact():
    hv = load(f"inventory/production/host_vars/{HOST}.yml")
    digest = "sha256:322e194ff79741c7baa497c240f677f54b201b0efab44ca8e50f122b39123482"
    evidence = hv["orchestrator_gateway_capability_evidence"][digest]
    assert evidence["reasoning"] == {
        "result": "pass", "evidence_id": "ms1-rocm-reasoning-20261207T0643Z", "date": "2026-12-07"
    }
    assert evidence["reasoning_controllable"] == {
        "result": "pass", "evidence_id": "ms1-rocm-reasoning-control-20261207T0644Z", "date": "2026-12-07"
    }


def test_5820_engineering_auto_fast_first_across_peers():
    hv = load("inventory/production/host_vars/ai-5820-01.yml")
    routes = {r["id"]: r for r in hv["orchestrator_gateway_routes"]}
    auto = routes["engineering-auto"]
    assert auto["match"] == {"model": ["engineering/auto"]}
    assert auto["pool"] == "ornith15"
    assert auto["fallback"] == ["loom", "deep"]
    assert auto["max_queue_wait_ms"] == 100
    assert auto.get("fallback_on_saturation") is True
    ids = [r["id"] for r in hv["orchestrator_gateway_routes"]]
    assert ids.index("engineering-auto") < ids.index("default")
    aliases = hv["orchestrator_gateway_model_aliases"]
    assert "engineering/auto" not in aliases
    for name in ("engineering/lead", "engineering/deep", "engineering/lead-reasoning"):
        assert name in aliases
    assert "engineering/interactive-rocm" not in aliases
    assert hv["orchestrator_gateway_pool_quality_weights"] == {
        "loom": 2.0, "deep": 3.0, "ornith15": 2.0,
    }


def test_ms_s1_monitoring_matches_the_5820_peer_subset():
    """Phase 3e: node_exporter on the LAN address for the grafana scraper only; no on-host lifecycle timers."""
    hv = load(f"inventory/production/host_vars/{HOST}.yml")
    intel = load("inventory/production/host_vars/ai-5820-01.yml")
    assert hv["node_exporter_enabled"] is True
    assert hv["node_exporter_allow_non_loopback"] is True
    assert hv["node_exporter_listen_address"] == f"{hv['ansible_host']}:9100"
    # The grafana host is the only scraper; the port is never opened to the wider LAN.
    assert {"port": 9100, "cidrs": ["10.0.8.2/32"]} in hv["security_inference_api_port_cidrs"]
    assert 9100 not in hv["security_inference_api_ports"]
    # The observability stack is not installed here (it lives on grafana); reconciliation runs from the controller.
    assert hv["observability_install_enabled"] is False
    assert hv["scheduled_ansible_reconcile_enabled"] is False
    assert hv["scheduled_ansible_validate_enabled"] is False
    assert intel["scheduled_ansible_reconcile_enabled"] is False
    assert intel["scheduled_ansible_validate_enabled"] is True
    # Intel-only telemetry stays off.
    assert hv.get("vllm_top_console_enabled") is True
    assert hv["xpu_smi_log_filter_enabled"] is False
    assert hv["intel_gpu_install_enabled"] is False


def test_vllm_top_explicit_gateway_workers_disable_local_discovery():
    """Explicit gateway instances must not probe protected worker sockets directly."""
    template = (ROOT / "roles/vllm_top_console/templates/vllm-top-config.toml.j2").read_text()
    env = jinja_env()
    _hv = load(f"inventory/production/host_vars/{HOST}.yml")
    rendered = env.from_string(template).render(
        vllm_top_console_gateway_workers=["existing-worker"],
        vllm_top_console_loom_instance_enabled=False,
        vllm_top_console_gateway_port=8010,
    )
    assert "auto_discover = false" in rendered
    assert "kind = \"gateway\"" in rendered
    assert all("http://127.0.0.1:8010#" in line for line in rendered.splitlines() if line.startswith("url = "))


def test_ms_s1_vllm_top_uses_endpoint_only_fleet_config():
    hv = load(f"inventory/production/host_vars/{HOST}.yml")
    assert "vllm_top_console_gateway_workers" not in hv
    assert "vllm_top_console_loom_instance_enabled" not in hv
    assert hv["vllm_top_console_version"] == "1.4.0"
    assert len(hv["vllm_top_console_commit"]) == 40
    assert len(hv["vllm_top_console_sha256"]) == 64
    hosts = hv["vllm_top_console_fleet_hosts"]
    assert len(hosts) == 2
    allowed = {"name", "address", "ca_cert", "token_file"}
    for host in hosts:
        assert set(host) <= allowed
        assert "workers" not in host and "gpu_kind" not in host
    template = (ROOT / "roles/vllm_top_console/templates/fleet.toml.j2").read_text()
    rendered = jinja_env().from_string(template).render(
        vllm_top_console_fleet_hosts=hosts,
        vllm_top_console_poll_ms=2000,
        vllm_top_console_history=240,
    )
    assert rendered.count("[[hosts]]") == 2
    effective = "\n".join(line.split("#", 1)[0] for line in rendered.splitlines())
    assert "workers" not in effective and "gpus" not in effective and "gpu_kind" not in effective
    assert all(host["name"] in rendered for host in hosts)

    service = (ROOT / "roles/vllm_top_console/templates/vllm-top-console.service.j2").read_text()
    env = jinja_env()
    env.filters["quote"] = shlex.quote
    rendered_service = env.from_string(service).render(
        vllm_top_console_fleet=True,
        vllm_top_console_gateway_workers=[],
        vllm_top_console_loom_instance_enabled=False,
        vllm_top_console_user="mike",
        vllm_top_console_tty="tty1",
        vllm_top_console_binary_dest="/usr/local/bin/vllm-top",
        vllm_top_console_user_config="/home/mike/.config/vllm-top/config.toml",
        vllm_top_console_ignore_ports=[8443],
        vllm_top_console_gateway_port=8010,
        vllm_top_console_gateway_wait_seconds=90,
    )
    assert "ExecStart=/usr/local/bin/vllm-top --cluster --fleet-file" in rendered_service
    assert "--config" not in rendered_service


def test_grafana_scrapes_ms_s1_under_the_aihost_job():
    grafana = load("inventory/production/host_vars/grafana.yml")
    ms_s1 = load(f"inventory/production/host_vars/{HOST}.yml")
    assert grafana["observability_scrape_aihost_endpoint"] == "10.0.8.5:9100"
    assert grafana["observability_scrape_aihost_extra_targets"] == [
        {"endpoint": f"{ms_s1['ansible_host']}:9100", "instance": HOST}]

    template = (ROOT / "roles/observability/templates/config.alloy.j2").read_text()
    env = jinja_env()
    rendered = env.from_string(template).render(
        observability_scrape_aihost_enabled=True,
        observability_scrape_aihost_endpoint=grafana["observability_scrape_aihost_endpoint"],
        observability_aihost_instance=grafana["observability_aihost_instance"],
        observability_scrape_aihost_extra_targets=grafana["observability_scrape_aihost_extra_targets"],
        observability_textfile_metrics_dir="/var/lib/local-ai/metrics", observability_alloy_http_port=12345,
        observability_vm_http_port=8428, observability_vmalert_http_port=8880, observability_loki_enabled=False,
        observability_loki_http_port=3100, observability_tempo_enabled=False, observability_vllm_scrape_enabled=False)
    assert rendered.count('"job"         = "aihost"') == 2
    assert '"__address__" = "10.0.8.5:9100"' in rendered
    assert '"__address__" = "10.0.8.6:9100"' in rendered
    assert f'"instance"    = "{HOST}"' in rendered
    # With no extra targets the rendering keeps the single 5820 target.
    single = env.from_string(template).render(
        observability_scrape_aihost_enabled=True, observability_textfile_metrics_dir="/m",
        observability_alloy_http_port=1, observability_vm_http_port=2, observability_vmalert_http_port=3,
        observability_loki_enabled=False, observability_tempo_enabled=False)
    assert single.count('"job"         = "aihost"') == 1


def test_reconcile_controller_reconciles_ms_s1_with_its_own_units():
    defaults = load("roles/reconcile_controller/defaults/main.yml")
    assert defaults["reconcile_controller_target"] == "ai-5820-01"
    assert defaults["reconcile_controller_extra_targets"] == [HOST]
    assert defaults["reconcile_controller_extra_schedule"] != "hourly"

    env = jinja_env()
    base = dict(
        reconcile_controller_snapshot_ref="a" * 40, reconcile_controller_snapshot_dir="/h/snap",
        reconcile_controller_candidate_state_dir="/h/cand", reconcile_controller_lock_dir="/h/lock",
        reconcile_controller_evidence_dir="/h/ev", reconcile_controller_random_delay="300s")
    service = (ROOT / "roles/reconcile_controller/templates/aihost-reconcile.service.j2").read_text()
    primary = env.from_string(service).render(
        **base, reconcile_controller_target="ai-5820-01", reconcile_controller_unit_lock_dir="/h/lock",
        reconcile_controller_unit_candidate_recovery=True)
    assert "--target ai-5820-01" in primary and "--lock-root /h/lock " in primary
    assert "candidate_recovery.py" in primary
    extra = env.from_string(service).render(
        **base, reconcile_controller_target=HOST, reconcile_controller_unit_lock_dir=f"/h/lock/{HOST}",
        reconcile_controller_unit_candidate_recovery=False)
    assert f"--target {HOST}" in extra and f"--lock-root /h/lock/{HOST} " in extra
    assert "playbook reconcile.yml" in extra.replace("--playbook ", "playbook ")
    assert "candidate_recovery.py" not in extra
    assert "ai-5820-01" not in extra

    tasks = (ROOT / "roles/reconcile_controller/tasks/main.yml").read_text()
    assert "reconcile_controller_extra_targets" in tasks
    assert "aihost-reconcile-{{ item }}.timer" in tasks
