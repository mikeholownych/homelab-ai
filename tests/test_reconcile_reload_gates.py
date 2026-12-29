"""Exercise reconciliation reload decisions without touching a system manager."""
from itertools import product
import json
from pathlib import Path

import pytest
import yaml
from jinja2 import StrictUndefined
from jinja2.nativetypes import NativeEnvironment

ROOT = Path(__file__).resolve().parents[1]
ENV = NativeEnvironment(undefined=StrictUndefined)
ENV.filters["bool"] = bool


def tasks(role, section="tasks", file="main.yml"):
    return yaml.safe_load((ROOT / "roles" / role / section / file).read_text())


def walk_tasks(items):
    for item in items:
        yield item
        for section in ("block", "rescue", "always"):
            yield from walk_tasks(item.get(section, []))


def task(role, name, section="tasks", file="main.yml"):
    return next(t for t in walk_tasks(tasks(role, section, file)) if t["name"] == name)


CASES = [
    ("orchestrator_gateway", "Establish the activation recovery timer", "tasks", "main.yml", ["orchestrator_gateway_activation_units"]),
    ("inference_policy", "Establish inference policy before any worker starts", "tasks", "main.yml", ["inference_policy_unit"]),
    ("inference_policy", "Reload inference policy", "handlers", "main.yml", ["inference_policy_unit"]),
    ("orchestrator_gateway", "Establish persistent gateway state", "tasks", "main.yml", ["orchestrator_gateway_unit", "orchestrator_gateway_removed_dropins"]),
    ("orchestrator_gateway", "Reload gateway systemd unit", "handlers", "main.yml", ["orchestrator_gateway_unit", "orchestrator_gateway_removed_dropins"]),
    ("vllm_top_console", "Enable the console service", "tasks", "main.yml", ["vllm_top_console_unit"]),
    ("vllm_top_console", "Restart vllm-top console", "handlers", "main.yml", ["vllm_top_console_unit"]),
    ("monitoring", "Establish textfile metrics timer state", "tasks", "main.yml", ["monitoring_metrics_units"]),
    ("monitoring", "Manage evidence sync timer state", "tasks", "evidence_sync.yml", ["monitoring_evidence_sync_service_unit", "monitoring_evidence_sync_timer_unit"]),
]


@pytest.mark.parametrize("role,name,section,file,variables", CASES)
def test_reload_only_for_changed_units(role, name, section, file, variables):
    expression = task(role, name, section, file)["ansible.builtin.systemd_service"]["daemon_reload"]
    for flags in product([False, True], repeat=len(variables)):
        context = {v: {"changed": flag} for v, flag in zip(variables, flags)}
        assert ENV.from_string(expression).render(context) is any(flags)
    # Skipped template tasks have no changed field.
    assert ENV.from_string(expression).render({v: {"skipped": True} for v in variables}) is False


@pytest.mark.parametrize("role,name,variables", [
    ("inference_origin", "Reload systemd after removing workload originators", ["inference_origin_removed_units"]),
    ("llama_cpp_container", "Reload systemd after installing or retiring unit files", ["llama_cpp_container_units", "llama_cpp_container_removed_units"]),
])
def test_standalone_reload_skipped_without_unit_changes(role, name, variables):
    expression = "{{ " + task(role, name)["when"][-1] + " }}"
    for flags in product([False, True], repeat=len(variables)):
        context = {v: {"changed": flag} for v, flag in zip(variables, flags)}
        assert ENV.from_string(expression).render(context) is any(flags)
    assert ENV.from_string(expression).render({v: {"skipped": True} for v in variables}) is False


def test_workers_reload_once_before_start_sequence_and_keep_drain():
    main = tasks("llama_cpp_container")
    reload_index = next(i for i, t in enumerate(main) if t["name"] == "Reload systemd after installing or retiring unit files")
    start_index = next(i for i, t in enumerate(main) if t.get("ansible.builtin.include_tasks") == "start_worker.yml")
    assert reload_index < start_index
    start = tasks("llama_cpp_container", file="start_worker.yml")
    assert all("daemon_reload" not in t.get("ansible.builtin.systemd_service", {}) for t in start)
    names = [t["name"] for t in start]
    drain = next(i for i, n in enumerate(names) if n.startswith("Assert drain succeeded"))
    worker_start = next(i for i, n in enumerate(names) if n.startswith("Ensure the worker"))
    assert drain < worker_start


def test_inference_reconcile_allows_gateway_role_to_install_locked_dependencies():
    play = yaml.safe_load((ROOT / "playbooks/inference.yml").read_text())[0]
    pre_task_names = [item["name"] for item in play["pre_tasks"]]
    pre_tasks = play["pre_tasks"]
    gateway_tasks = tasks("orchestrator_gateway")
    dependency_task = next(item for item in gateway_tasks if item["name"] == "Install gateway ASGI dependencies into virtual environment")
    assert "Inspect the pinned gateway release virtualenv" not in pre_task_names
    assert "Refuse reconciliation that would install gateway dependencies" not in pre_task_names
    assert "ansible.builtin.pip" in dependency_task
    assert dependency_task["ansible.builtin.pip"]["requirements"] == "{{ orchestrator_gateway_requirements_path }}"
    assert dependency_task["ansible.builtin.pip"]["virtualenv"] == "{{ orchestrator_gateway_venv_dir }}"
    assert play["roles"]
    firewall_task = next(
        item for item in pre_tasks
        if item.get("name") == "Apply declared inference API firewall allowlist before gateway activation"
    )
    assert firewall_task["community.general.ufw"]["port"] == "{{ item.0.port }}"
    assert firewall_task["community.general.ufw"]["src"] == "{{ item.1 }}"
    assert firewall_task["loop"] == "{{ security_inference_api_port_cidrs | subelements('cidrs') }}"

def test_gateway_restart_reloads_only_inside_verified_r5_handoff():
    role = "orchestrator_gateway"
    handler = task(role, "Restart gateway service", "handlers")
    assert handler["ansible.builtin.include_tasks"] == "{{ role_path }}/tasks/restart.yml"
    assert handler["when"] == [
        "not ansible_check_mode",
        "orchestrator_gateway_previous_activation.results[0].content is defined",
    ]
    restart_block = tasks(role, file="restart.yml")
    assert len(restart_block) == 1 and "block" in restart_block[0] and "rescue" in restart_block[0]
    drain, persisted, ownership, idle, prepare, restart, commit, restore, finish = restart_block[0]["block"]
    assert prepare["ansible.builtin.include_tasks"] == commit["ansible.builtin.include_tasks"] == "../../../tasks/r5_candidate_barrier.yml"
    assert prepare["vars"]["candidate_barrier_phase"] == "prepare"
    assert commit["vars"]["candidate_barrier_phase"] == "commit"
    assert prepare["when"] == commit["when"] == "candidate_r5_transfer | default({}) | length > 0"
    assert drain["ansible.builtin.include_tasks"] == "../../../tasks/r5_drain.yml"
    assert drain["when"] == "not orchestrator_gateway_r5_prepared | default(false) | bool"
    assert drain["vars"]["r5_gateway"] is restore["vars"]["r5_gateway"] is True
    assert persisted["ansible.builtin.slurp"]["src"].endswith("/gateway-state.json")
    assert persisted["register"] == "orchestrator_gateway_r5_state"
    assert "(orchestrator_gateway_r5_state.content | b64decode | from_json).drained == r5_owned" in (
        ownership["ansible.builtin.assert"]["that"]
    )
    assert idle["ansible.builtin.uri"]["url"].endswith("/health")
    assert 0 < idle["ansible.builtin.uri"]["timeout"] <= 5
    assert 0 < idle["retries"] <= 2 and 0 < idle["delay"] <= 2
    assert idle["ansible.builtin.uri"]["status_code"] == [200, 503]
    for check in ("r5_health_response(r5_owned)", "r5_idle(r5_targets, true)", "drain.since", "== r5_owned"):
        assert check in idle["until"]
    assert restart["ansible.builtin.systemd_service"] == {
        "name": "aihost-orchestrator-gateway.service", "daemon_reload": True, "state": "restarted",
    }
    assert 0 < restart["timeout"] <= 1450
    assert restore["ansible.builtin.include_tasks"] == "../../../tasks/r5_restore.yml"
    fresh, intent, readmit, release, abort = yaml.safe_load((ROOT / "tasks/r5_restore.yml").read_text())
    assert fresh["ignore_errors"] == "{{ r5_gateway | bool }}"
    assert "r5_ready(r5_owned, r5_before, r5_gateway)" in fresh["until"]
    assert "release_id == orchestrator_gateway_release_id" in fresh["until"]
    assert intent["ansible.builtin.copy"]["dest"] == "{{ candidate_fence_file }}"
    assert "r5_fresh is not defined or r5_fresh is succeeded" in intent["when"]
    assert readmit["when"] == "r5_fresh is not defined or r5_fresh is succeeded"
    assert readmit["ansible.builtin.uri"]["url"].endswith("/undrain")
    assert readmit["loop"] == "{{ r5_targets }}"
    released = release["ansible.builtin.uri"]
    assert released["method"] == "POST" and released["url"].endswith("/undrain")
    assert released["headers"]["X-AIHost-Drain-Since"] == readmit["ansible.builtin.uri"]["headers"]["X-AIHost-Drain-Since"]
    assert release["loop"] == "{{ r5_owned.keys() | list }}"
    assert ENV.from_string(release["loop"]).render(r5_owned={"deep": 1.5, "live": 2}) == ["deep", "live"]
    assert release["when"] == abort["when"] == ["r5_gateway | bool", "r5_fresh is defined", "r5_fresh is failed"]
    assert release["delegate_to"] == "localhost" and release["become"] is False and release["no_log"] is True
    assert release["retries"] == 0 and release["failed_when"]
    assert "owned drains were released" in abort["ansible.builtin.fail"]["msg"]
    assert "r5_proof_failure" in abort["ansible.builtin.fail"]["msg"]
    from filter_plugins.r5 import r5_proof_failure
    hidden = "Bearer secret-token"
    text = r5_proof_failure({
        "status": 503,
        "url": "https://gateway/health",
        "invocation": {"headers": {"Authorization": hidden}},
        "json": {
            "ready": False,
            "can_route": False,
            "release_id": "abc",
            "Authorization": hidden,
            "workers": {"live": {
                "status": "unhealthy",
                "endpoint": "http://secret",
                "last_check_timestamp": "2026-12-17T00:00:00+00:00",
                "drain": {"state": "drained", "since": 1.5, "inflight": 0},
            }},
        },
    })
    assert "status=503" in text and "ready=False" in text and "can_route=False" in text
    assert "release_id=abc" in text and "live:status=unhealthy" in text
    assert "drain=drained" in text and "since=1.5" in text
    assert "2026-12-17T00:00:00+00:00" in text
    assert "secret" not in text and "Bearer" not in text and "endpoint" not in text
    assert r5_proof_failure({"status": 500}) == "status=500"
    assert r5_proof_failure(None) == "status=none"
    assert finish["ansible.builtin.set_fact"]["orchestrator_gateway_r5_prepared"] is False


def test_extra_unit_uses_fleet_snapshot_and_host_specific_fence():
    defaults = tasks("reconcile_controller", "defaults")
    extra = next(t for t in tasks("reconcile_controller") if t["name"].startswith("Install the reconciliation units of"))
    peer = "ai-ms-s1-max-01"
    values = dict(defaults, reconcile_controller_root="/controller", aihost_watchdog_hosts=["ai-5820-01", peer],
                  reconcile_controller_snapshot_ref="a" * 40)
    values["reconcile_controller_candidate_state_dir"] = "/controller/candidate"
    for key, value in extra["vars"].items():
        values[key] = ENV.from_string(value).render(**values, item=[peer]) if isinstance(value, str) else value
    values["reconcile_controller_snapshot_dir"] = ENV.from_string(defaults["reconcile_controller_snapshot_dir"]).render(**values)
    service = ROOT / "roles/reconcile_controller/templates/aihost-reconcile.service.j2"
    rendered = ENV.from_string(service.read_text()).render(**values)
    assert "WorkingDirectory=/controller/snapshot\n" in rendered
    assert f"AIHOST_CANDIDATE_STATE_ROOT=/controller/candidate/{peer}\n" in rendered
    assert "AIHOST_SNAPSHOT_REF=" + "a" * 40 in rendered
    assert f"lease_condition.py {peer}" in rendered and f"--target {peer}" in rendered


def test_gateway_venv_detects_real_lock_drift_only():
    import subprocess
    import sys
    from importlib.metadata import version

    gateway = tasks("orchestrator_gateway")
    permissions = next(t for t in gateway if t["name"].startswith("Set permissions on gateway virtual"))
    assert not permissions["ansible.builtin.file"].get("recurse")
    probe = next(t for t in gateway if t.get("register") == "orchestrator_gateway_lock_check")
    assert probe["check_mode"] is False and probe["changed_when"] is False
    command = probe["ansible.builtin.command"]
    assert "gateway-requirements.lock" in command["stdin"]
    for pin, expected in [(f"pytest=={version('pytest')}", 0), ("pytest==0", 3), ("absent-fixture==1", 3)]:
        result = subprocess.run([sys.executable, *command["argv"][1:]], timeout=5, text=True,
                                input=f"# lock\n{pin} --hash=sha256:{'0' * 64}\n")
        assert result.returncode == expected
    install = next(t for t in gateway if t.get("ansible.builtin.pip", {}).get("requirements"))
    assert "orchestrator_gateway_lock_check.rc" in str(install["when"])
    assert "--require-hashes" in install["ansible.builtin.pip"]["extra_args"]
    assert install["notify"] == "Restart gateway service"


def test_controller_target_validation_and_lock_order():
    items = tasks("reconcile_controller")
    validation = task("reconcile_controller", "Validate the extra reconciliation targets")
    unique = next(expr for expr in validation["ansible.builtin.assert"]["that"] if "unique" in expr)
    assert not ENV.from_string("{{ " + unique + " }}").render(reconcile_controller_extra_targets=["peer", "peer"])
    create = task("reconcile_controller", "Create extra reconciliation lock directories")
    timer = task("reconcile_controller", "Establish the reconciliation timer state of the extra targets")
    assert items.index(validation) < items.index(create) < items.index(timer)
    assert create["loop"] == timer["loop"]
    assert create["ansible.builtin.file"]["path"] == "{{ reconcile_controller_lock_dir }}/{{ item }}"


@pytest.mark.parametrize("failure", ["bootstrap", "build"])
def test_failed_snapshot_never_publishes_and_retry_rebuilds(tmp_path, failure):
    import json
    import os
    import subprocess

    repo = tmp_path / "source"
    repo.mkdir()
    active = tmp_path / "snapshot"
    active.mkdir()
    (active / "legacy").touch()
    (repo / "vllm-top").mkdir()
    (repo / "vllm-top/Cargo.toml").write_text('[package]\nversion = "1.2.3"\n')
    (repo / ".gitignore").write_text(".venv/\nvllm-top/target/\n")
    (repo / "Makefile").write_text(
        "bootstrap-tools:\n\tmkdir -p .venv/bin\n\tcp /bin/true .venv/bin/ansible-playbook\n"
        "\techo bootstrap >> $$LOG\n\ttest \"$$FAIL\" != bootstrap\n"
    )
    cargo = tmp_path / "cargo"
    cargo.write_text("""#!/bin/sh
mkdir -p target/release
printf '#!/bin/sh\\necho vllm-top 1.2.3\\n' > target/release/vllm-top
chmod +x target/release/vllm-top
echo build >> "$LOG"
test "$FAIL" != build
""")
    cargo.chmod(0o700)

    def git(*args):
        return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()

    git("init", "-q")
    log = tmp_path / "log"

    hosts = ["primary", "peer"]
    for host in hosts:
        directory = repo / "evidence" / host
        directory.mkdir(parents=True)
        subprocess.run(["openssl", "req", "-new", "-x509", "-newkey", "ec",
                        "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-subj", f"/CN={host}",
                        "-keyout", directory / "private.key", "-out", directory / "gateway-ca.crt"],
                       check=True, capture_output=True)
    with (repo / ".gitignore").open("a") as ignored:
        ignored.write("evidence/\n")

    def deploy(fail=""):
        return subprocess.run(["python3", ROOT / "roles/reconcile_controller/files/prepare_snapshot.py",
                               repo, git("rev-parse", "HEAD"), active, cargo,
                               tmp_path / "approved-snapshot-ref", json.dumps(hosts)],
                              env=dict(os.environ, FAIL=fail, LOG=str(log)), capture_output=True, text=True)

    for revision in ("first", "second"):
        (repo / "revision").write_text(revision)
        git("add", ".")
        git("-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-qm", revision)
        previous = active.resolve()
        assert deploy(failure).returncode != 0
        assert active.resolve() == previous
        assert (active / ("legacy" if revision == "first" else "revision")).exists()
        result = deploy()
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["changed"]
        for host in hosts:
            ca = Path("evidence") / host / "gateway-ca.crt"
            assert (active / ca).read_bytes() == (repo / ca).read_bytes()
            assert not (active / ca.parent / "private.key").exists()
        assert active.is_symlink() and (active / "revision").read_text() == revision
        assert not json.loads(deploy().stdout)["changed"]
        if revision == "second":
            assert (previous / "revision").read_text() == "first"
    assert log.read_text().splitlines().count("bootstrap") == 4
    # Both generated paths are ignored by Git. Matching version output alone
    # cannot distinguish a later replacement from the successful build.
    tool = active / (".venv/bin/ansible-playbook" if failure == "bootstrap"
                     else "vllm-top/target/release/vllm-top")
    original = tool.read_bytes()
    previous = active.resolve()
    tool.write_text('#!/bin/sh\necho unexpected >> "$LOG"\necho vllm-top 1.2.3\n')
    assert deploy(failure).returncode != 0
    assert active.resolve() == previous
    assert json.loads(deploy().stdout)["changed"]
    assert active.resolve() != previous and tool.read_bytes() == original
    assert not json.loads(deploy().stdout)["changed"]
    assert "unexpected" not in log.read_text().splitlines()
    peer = Path("evidence/peer/gateway-ca.crt")
    source = repo / peer
    previous = active.resolve()
    original = source.read_bytes()
    source.unlink()
    assert deploy().returncode != 0
    source.symlink_to(repo / "evidence/primary/gateway-ca.crt")
    assert deploy().returncode != 0
    source.unlink()
    source.write_bytes(original + source.with_name("private.key").read_bytes())
    assert deploy().returncode != 0
    assert active.resolve() == previous and (active / peer).read_bytes() == original
    source.write_bytes((repo / "evidence/primary/gateway-ca.crt").read_bytes())
    assert json.loads(deploy().stdout)["changed"]
    assert (active / peer).read_bytes() == source.read_bytes()
    (active / peer).unlink()
    assert json.loads(deploy().stdout)["changed"]
    assert (active / peer).read_bytes() == source.read_bytes()



def test_runner_rejects_clean_wrong_commit_before_playbook(tmp_path):
    import os
    import runpy

    fixtures = runpy.run_path(str(ROOT / "tests/test_run_wrapper.py"))
    repo = fixtures["create_repo"](tmp_path / "repo")
    tools = tmp_path / "tools"
    tools.mkdir()
    log = tmp_path / "tool.log"
    fixtures["build_fake_tools"](tools, log)
    result = fixtures["run_wrapper"](repo, tmp_path / "evidence", tmp_path / "lock", env={
        "PATH": f"{tools}:{os.environ['PATH']}", "LOCAL_AI_DEPLOYED_ROOT": str(tmp_path),
        "AIHOST_SNAPSHOT_REF": "a" * 40, "FAKE_GIT_SHA": "b" * 40,
    })
    assert result.returncode == 65 and "pinned revision" in result.stderr
    assert "ansible-playbook " not in log.read_text()


def _write_signed_release(repo):
    """Create a minimal signed release manifest and spec binding in repo."""
    import hashlib
    import subprocess
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
            cwd=repo, text=True).strip()

    key = Ed25519PrivateKey.generate()
    _priv_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption())
    pub_pem = key.public_key().public_bytes(serialization.Encoding.PEM,
                                            serialization.PublicFormat.SubjectPublicKeyInfo)
    manifest = {
        "schema_version": "1.0.0",
        "release_id": "test-release",
        "source": {"commit": git("rev-parse", "HEAD")},
        "signature": {"method": "ed25519-detached", "signed_payload_sha256": "",
                      "key_fingerprint": "test"},
    }
    payload = json.dumps({k: v for k, v in manifest.items() if k != "signature"},
                         sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    signed = hashlib.sha256(payload).hexdigest()
    manifest["signature"]["signed_payload_sha256"] = signed
    signature = key.sign(payload)
    bundle = repo / "evidence/releases/test-release"
    bundle.mkdir(parents=True, exist_ok=True)
    (bundle / "release-manifest.payload.json").write_bytes(payload)
    (bundle / "release-manifest.json").write_text(json.dumps(manifest, sort_keys=True) + "\n")
    (bundle / "release-manifest.sig").write_text(json.dumps(
        {"algorithm": "ed25519", "signature": signature.hex(), "key_fingerprint": "test"}) + "\n")
    (repo / "trust").mkdir(exist_ok=True)
    (repo / "trust/release-signing.pub").write_bytes(pub_pem)
    (repo / "spec").mkdir(exist_ok=True)
    (repo / "spec/aihost-system.spec.yml").write_text(
        yaml.safe_dump({"release_binding": {"release_manifest_digest": signed}}, sort_keys=False))
    git("add", "-A")
    git("commit", "-m", "release provenance fixture")
    return signed


def test_primary_rejects_wrong_head_before_candidate_recovery(tmp_path):
    import shlex
    import subprocess

    repo = tmp_path / "snapshot"
    repo.mkdir()
    def repo_git(*args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
            cwd=repo, text=True,
        ).strip()
    repo_git("init", "-q")
    repo_git("commit", "--allow-empty", "-m", "pinned")
    _write_signed_release(repo)
    pinned = repo_git("rev-parse", "HEAD")
    approved = tmp_path / "approved-snapshot-ref"
    approved.write_text(pinned + "\n")
    values = dict(tasks("reconcile_controller", "defaults"),
                  reconcile_controller_snapshot_ref=pinned,
                  reconcile_controller_snapshot_dir=str(repo),
                  reconcile_controller_approved_snapshot_file=str(approved),
                  reconcile_controller_preflight_status_dir=str(tmp_path / "preflight"),
                  reconcile_controller_target="ai-5820-01",
                  reconcile_controller_unit_lock_dir="/fixture/locks",
                  reconcile_controller_unit_candidate_recovery=True)
    template = ROOT / "roles/reconcile_controller/templates/aihost-reconcile.service.j2"
    unit = ENV.from_string(template.read_text()).render(**values)
    steps = [line.removeprefix("ExecStartPre=") for line in unit.splitlines() if line.startswith("ExecStartPre=")]
    guard_index = next(i for i, step in enumerate(steps) if "snapshot_guard.py" in step)
    recovery_index = next(i for i, step in enumerate(steps) if "candidate_recovery.py" in step)
    assert guard_index < recovery_index
    check = shlex.split(steps[0])
    subprocess.run(check, cwd=repo, check=True, timeout=5)
    repo_git("commit", "--allow-empty", "-m", "different")
    assert repo_git("status", "--porcelain") == ""
    assert subprocess.run(check, cwd=repo, timeout=5).returncode != 0


def test_snapshot_guard_refuses_stale_snapshot_against_approved_pin(tmp_path):
    import os
    import subprocess
    import sys

    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
            cwd=tmp_path, text=True,
        ).strip()

    git("init", "-q")
    git("commit", "--allow-empty", "-m", "old")
    old = git("rev-parse", "HEAD")
    git("commit", "--allow-empty", "-m", "approved")
    approved_ref = git("rev-parse", "HEAD")
    approved = tmp_path / "approved-snapshot-ref"
    approved.write_text(approved_ref + "\n")
    status = tmp_path / "preflight" / "ai-5820-01.json"
    metrics = tmp_path / "preflight" / "ai-5820-01.prom"
    guard = ROOT / "roles/reconcile_controller/files/snapshot_guard.py"

    def run(unit_ref):
        env = os.environ.copy()
        env["AIHOST_SNAPSHOT_REF"] = unit_ref
        return subprocess.run(
            [sys.executable, str(guard), "--target", "ai-5820-01",
             "--snapshot-dir", str(tmp_path), "--approved-file", str(approved),
             "--status-file", str(status), "--metrics-file", str(metrics)],
            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=10,
        )

    stale = run(old)
    assert stale.returncode != 0 and "snapshot_pin_mismatch" in stale.stderr
    payload = json.loads(status.read_text())
    assert payload["ok"] is False and payload["failure_class"] == "snapshot_pin_mismatch"
    assert payload["snapshot_head"] == approved_ref and payload["unit_ref"] == old
    assert payload["approved_ref"] == approved_ref
    assert 'status="mismatch"} 0' in metrics.read_text()
    assert 'aihost_reconcile_preflight_mismatch{target="ai-5820-01"} 1' in metrics.read_text()

    good = run(approved_ref)
    assert good.returncode == 0, good.stderr
    payload = json.loads(status.read_text())
    assert payload["ok"] is True and payload["status"] == "ok"
    assert 'status="ok"} 1' in metrics.read_text()


def test_secondary_timer_lock_ready_at_activation(tmp_path):
    import subprocess
    import sys

    role = ROOT / "roles/reconcile_controller"
    units = tmp_path / "units"
    units.mkdir()
    locks = tmp_path / "lock"
    locks.mkdir()
    target = "ai-ms-s1-max-01"
    settings = tasks("reconcile_controller", "defaults")
    settings.update(
        reconcile_controller_root=str(tmp_path),
        reconcile_controller_snapshot_dir=str(ROOT),
        reconcile_controller_snapshot_ref="a" * 40,
        reconcile_controller_unit_dir=str(units),
        reconcile_controller_extra_targets=[target, "excluded"],
        aihost_watchdog_hosts=[target],
    )
    selected = []
    for task_data in tasks("reconcile_controller"):
        if task_data["name"] not in {
            "Validate the extra reconciliation targets",
            "Create extra reconciliation lock directories",
            "Install the reconciliation units of the extra targets",
            "Establish the reconciliation timer state of the extra targets",
        }:
            continue
        if "ansible.builtin.template" in task_data:
            template = task_data["ansible.builtin.template"]
            template["src"] = str(role / "templates" / template["src"])
        if "ansible.builtin.systemd_service" in task_data:
            timer = task_data.pop("ansible.builtin.systemd_service")
            service = timer["name"].removesuffix(".timer") + ".service"
            # Execute the lock check immediately, before any later task can prepare the directory.
            task_data["ansible.builtin.command"] = {"argv": [
                sys.executable, str(role / "files/lease_condition.py"), "--lock",
                "{{ lookup('ansible.builtin.file', reconcile_controller_unit_dir ~ '/aihost-reconcile-' "
                "~ item ~ '.service').split(' --lock ')[1].split()[0] }}",
            ]}
            assert service == "aihost-reconcile-{{ item }}.service"
            task_data["changed_when"] = False
        selected.append(task_data)

    play = tmp_path / "startup.yml"
    play.write_text(yaml.safe_dump([dict(hosts="localhost", gather_facts=False, vars=settings, tasks=selected)]))
    for attempt in range(2):
        result = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(play)],
                                cwd=tmp_path, capture_output=True, text=True, timeout=45)
        assert result.returncode == 0, result.stdout + result.stderr
        assert (locks / target / "ansible-snapshot.lock").is_file()
        assert (locks / target).stat().st_mode & 0o777 == 0o700
        assert not (locks / "excluded").exists()
        assert not (units / "aihost-reconcile-excluded.timer").exists()
        if attempt:
            assert "changed=0" in result.stdout


def test_readmission_predicate_uses_calling_role_scope():
    from filter_plugins.r5 import FilterModule

    gateway = task("orchestrator_gateway", "Restore admission on the verified gateway", file="restart.yml")
    worker = task("strata_worker", "Readmit Strata only after API and gateway health checks", file="instance.yml")
    shared = "../../../tasks/r5_restore.yml"
    assert gateway["ansible.builtin.include_tasks"] == worker["ansible.builtin.include_tasks"]["file"] == shared
    fresh = yaml.safe_load((ROOT / "tasks/r5_restore.yml").read_text())[0]
    env = NativeEnvironment(undefined=StrictUndefined)
    assert fresh["ansible.builtin.uri"]["status_code"] == [200, 503]
    env.filters.update(FilterModule().filters())
    ready = env.compile_expression(fresh["until"], undefined_to_none=False)
    target = {"status": "healthy", "last_check_timestamp": "2026-12-15T00:00:01Z",
              "drain": {"state": "drained", "since": 123, "inflight": 0}}
    view = {"workers": {"w": target}, "release_id": "current",
            "scheduler": {"active_work": 0, "queued_work": 0}}
    context = {"r5_owned": {"w": 123}, "r5_before": {"w": "2026-12-15T00:00:00Z"},
               "r5_fresh": {"status": 200, "json": view}}

    def decisions():
        return (ready(**context, **gateway["vars"], orchestrator_gateway_release_id="current"),
                ready(**context, **worker["vars"]))

    assert decisions() == (True, True)
    context["r5_fresh"]["status"] = 503
    assert decisions() == (False, False)
    view.update(status="unavailable", ready=False, can_route=False, gateway={"status": "alive"})
    view["scheduler"]["available_workers"] = 0
    assert decisions() == (True, True)
    for obj, key, bad in (
        (target, "last_check_timestamp", context["r5_before"]["w"]),
        (target["drain"], "since", 124),
        (view["scheduler"], "queued_work", 1),
        (view["gateway"], "status", "down"),
    ):
        original = obj[key]
        obj[key] = bad
        assert decisions() == (False, False)
        obj[key] = original
    view["release_id"] = "previous"
    assert decisions() == (False, True)
    view["release_id"] = "current"
    context["r5_fresh"]["status"] = 200
    view["workers"]["other"] = {"status": "healthy"}
    assert decisions() == (False, True)
    del view["workers"]["other"]
    view["scheduler"]["queued_work"] = 1
    assert decisions() == (False, True)
    view["scheduler"]["queued_work"] = 0
    view["release_id"] = "previous"
    assert decisions() == (False, True)
    view["release_id"] = "current"
    target["drain"]["since"] = 124
    assert decisions() == (False, False)


@pytest.mark.parametrize("bad_stamp", [False, True])
def test_candidate_restart_transfers_before_readmission(tmp_path, bad_stamp):
    import json
    import os
    import subprocess
    import sys

    role = ROOT / "roles/orchestrator_gateway"
    state = tmp_path / "gateway-state.json"
    baseline = {"drained": {"lead": 123.5, "deep": 456.5}, "drain_revisions": {"lead": 1, "deep": 1}}
    state.write_text(json.dumps(baseline))
    new = {"candidate": 123.5, "deep": 456.5}
    dual = {**baseline["drained"], **new}
    before = dict.fromkeys(baseline["drained"], "2026-12-15T00:00:00Z")

    def health(stamps):
        workers = {name: {"status": "healthy", "last_check_timestamp": "2026-12-15T00:00:01Z",
                          "drain": {"state": "drained", "since": stamp, "inflight": 0}}
                   for name, stamp in stamps.items()}
        return {"status": 200, "json": {"workers": workers, "release_id": "test",
                                        "scheduler": {"active_work": 0, "queued_work": 0}}}

    desired = [{"worker_id": "lead", "state": "stopped"}, {"worker_id": "deep"}, {"worker_id": "candidate"}]
    params = dict(orchestrator_gateway_state_dir=str(tmp_path), orchestrator_gateway_r5_prepared=True,
                  orchestrator_gateway_release_id="test", orchestrator_gateway_workers=desired,
                  r5_owned=baseline["drained"], r5_targets=list(before), r5_before=before,
                  candidate_r5_transfer={"outgoing": "lead", "incoming": "candidate"},
                  orchestrator_gateway_r5_final=health(baseline["drained"]),
                  candidate_r5_health=health({**new, "candidate": 999} if bad_stamp else new))
    selected = []
    fixture = tmp_path / "roles/orchestrator_gateway/tasks"
    fixture.mkdir(parents=True)
    (tmp_path / "tasks").mkdir()
    (fixture.parent / "files").symlink_to(role / "files")
    restarted = tmp_path / "restart"
    restart_block = tasks("orchestrator_gateway", file="restart.yml")
    assert len(restart_block) == 1 and "block" in restart_block[0] and "rescue" in restart_block[0]
    for step in restart_block[0]["block"]:
        include = step.get("ansible.builtin.include_tasks", "")
        if include.endswith("r5_drain.yml"):
            continue
        if include.endswith("r5_restore.yml"):
            selected.append({"ansible.builtin.assert": {"that": [
                "r5_owned == expected", "r5_targets | sort == expected.keys() | list | sort",
                "r5_before.keys() | list | sort == expected.keys() | list | sort"]}, "vars": {"expected": new}})
            continue
        if "ansible.builtin.systemd_service" in step:
            selected.append({"ansible.builtin.copy": {"src": str(state), "dest": str(restarted)}})
            continue
        if include:
            # Keep dynamic includes, role lookups and phase-specific conditions.
            inner = tasks("orchestrator_gateway", file=include)
            for i, action in enumerate(inner):
                if "ansible.builtin.uri" in action:
                    inner[i] = {"ansible.builtin.assert": {"that": [action["until"]]}, "when": action["when"]}
                if "ansible.builtin.command" in action:
                    argv = action["ansible.builtin.command"]["argv"]
                    argv[:argv.index("/usr/bin/python3") + 1] = [sys.executable]
            (tmp_path / "tasks/r5_candidate_barrier.yml").write_text(yaml.safe_dump(inner))
        elif "ansible.builtin.uri" in step:
            step = {"ansible.builtin.assert": {"that": [step["until"]]}}
        selected.append(step)
    (fixture / "main.yml").write_text(yaml.safe_dump(selected))
    play = tmp_path / "test.yml"
    play.write_text(yaml.safe_dump([dict(hosts="localhost", gather_facts=False, vars=params, roles=["orchestrator_gateway"])]))
    result = subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,",
                             "-c", "local", str(play)], cwd=tmp_path, capture_output=True, text=True, timeout=40,
                            env=dict(os.environ, ANSIBLE_FILTER_PLUGINS=str(ROOT / "filter_plugins")))
    assert restarted.exists(), result.stdout + result.stderr
    assert json.loads(restarted.read_text())["drained"] == dual
    assert result.returncode == (2 if bad_stamp else 0), result.stdout + result.stderr
    assert json.loads(state.read_text())["drained"] == (dual if bad_stamp else new)


def test_interrupted_candidate_readmission(tmp_path):
    import json
    import subprocess
    import sys

    receipt = tmp_path / "receipt.json"
    identity = {"release": "fixture", "run": "a" * 32}
    owned = {"lead": 12, "deep": 13}
    restore = yaml.safe_load((ROOT / "tasks/r5_restore.yml").read_text())
    receipt_task = next(t for t in restore if "ansible.builtin.copy" in t)
    # Simulate verified telemetry then lose the controller during the POST loop.
    play = {"hosts": "localhost", "gather_facts": False, "become": False,
            "vars": {"candidate_fence_file": str(receipt), "candidate_fence_identity": identity,
                     "orchestrator_gateway_candidate_fenced": True, "r5_gateway": True,
                     "r5_owned": owned, "r5_targets": list(owned)},
            "tasks": [receipt_task, {"ansible.builtin.assert": {"that": ["true"]}}]}
    path = tmp_path / "play.yml"
    path.write_text(yaml.safe_dump([play]))
    result = subprocess.run([Path(sys.executable).with_name("ansible-playbook"), "-i", "localhost,", "-c", "local", path],
                            cwd=ROOT, capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stdout
    assert receipt.exists()
    saved = json.loads(receipt.read_text())
    assert receipt.stat().st_mode & 0o777 == 0o600
    assert saved["owned"] == owned and saved["readmitting"] is True
    from filter_plugins.r5 import r5_pending_drains, r5_resume_transfer

    workers = {"lead": {"status": "healthy", "drain": {"state": "active"}},
               "deep": {"status": "healthy", "drain": {"state": "drained", "since": 13}}}
    response = {"status": 200, "json": {"workers": workers, "release_id": "fixture"}}
    checkpoint = r5_resume_transfer(saved, identity, response)
    assert checkpoint["owned"] == {"deep": 13}
    assert "readmitting" not in checkpoint
    assert len(checkpoint["acquisition"]) == 32
    assert r5_pending_drains(checkpoint, identity, response) == ["lead"]
    workers["deep"]["drain"]["since"] = 14
    with pytest.raises(ValueError):
        r5_resume_transfer(saved, identity, response)


def _run_provenance_guard(tmp_path, repo, approved_ref, *extra):
    import os
    import subprocess
    import sys

    guard = ROOT / "roles/reconcile_controller/files/snapshot_guard.py"
    status = tmp_path / "preflight" / "prov.json"
    metrics = tmp_path / "preflight" / "prov.prom"
    approved = tmp_path / "approved-ref"
    approved.write_text(approved_ref + "\n")
    env = os.environ.copy()
    env["AIHOST_SNAPSHOT_REF"] = approved_ref
    result = subprocess.run(
        [sys.executable, str(guard), "--target", "ai-5820-01",
         "--snapshot-dir", str(repo), "--approved-file", str(approved),
         "--status-file", str(status), "--metrics-file", str(metrics), *extra],
        cwd=repo, env=env, capture_output=True, text=True, timeout=15,
    )
    return result, json.loads(status.read_text())


def _git_fixture_repo(tmp_path):
    import subprocess

    repo = tmp_path / "snapshot"
    repo.mkdir()
    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
            cwd=repo, text=True).strip()
    git("init", "-q")
    git("commit", "--allow-empty", "-m", "base")
    signed = _write_signed_release(repo)
    return repo, git, signed


def test_snapshot_guard_binds_signed_release_provenance(tmp_path):
    repo, git, signed = _git_fixture_repo(tmp_path)
    ref = git("rev-parse", "HEAD")
    args = ["--release-manifest", "auto",
            "--spec", str(repo / "spec/aihost-system.spec.yml"),
            "--trust-key", str(repo / "trust/release-signing.pub")]
    result, payload = _run_provenance_guard(tmp_path, repo, ref, *args)
    assert result.returncode == 0, result.stderr
    assert payload["ok"] is True and payload["release_provenance"] == "ok"
    assert payload["release_manifest_digest"] == signed
    assert payload["release_manifest"].endswith("test-release/release-manifest.json")


def test_snapshot_guard_refuses_unbound_release_binding(tmp_path):
    repo, git, _signed = _git_fixture_repo(tmp_path)
    ref = git("rev-parse", "HEAD")
    (repo / "spec/aihost-system.spec.yml").write_text(
        yaml.safe_dump({"release_binding": {"release_manifest_digest": None}}, sort_keys=False))
    args = ["--release-manifest", "auto",
            "--spec", str(repo / "spec/aihost-system.spec.yml"),
            "--trust-key", str(repo / "trust/release-signing.pub")]
    result, payload = _run_provenance_guard(tmp_path, repo, ref, *args)
    assert result.returncode == 78
    assert payload["failure_class"] == "release_provenance_unbound"


def test_snapshot_guard_refuses_release_manifest_digest_mismatch(tmp_path):
    repo, git, _signed = _git_fixture_repo(tmp_path)
    ref = git("rev-parse", "HEAD")
    (repo / "spec/aihost-system.spec.yml").write_text(
        yaml.safe_dump({"release_binding": {"release_manifest_digest": "0" * 64}}, sort_keys=False))
    args = ["--release-manifest", "auto",
            "--spec", str(repo / "spec/aihost-system.spec.yml"),
            "--trust-key", str(repo / "trust/release-signing.pub")]
    result, payload = _run_provenance_guard(tmp_path, repo, ref, *args)
    assert result.returncode == 78
    assert payload["failure_class"] == "release_provenance_mismatch"


def test_snapshot_guard_refuses_invalid_release_signature(tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    repo, git, _signed = _git_fixture_repo(tmp_path)
    ref = git("rev-parse", "HEAD")
    other = Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    (repo / "trust/release-signing.pub").write_bytes(other)
    args = ["--release-manifest", "auto",
            "--spec", str(repo / "spec/aihost-system.spec.yml"),
            "--trust-key", str(repo / "trust/release-signing.pub")]
    result, payload = _run_provenance_guard(tmp_path, repo, ref, *args)
    assert result.returncode == 78
    assert payload["failure_class"] == "release_signature_invalid"
