from __future__ import annotations

import json
from pathlib import Path
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_yaml(relpath: str) -> object:
    return yaml.safe_load((REPO_ROOT / relpath).read_text(encoding="utf-8"))


def test_patching_policy_separates_routine_from_high_risk():
    policy = load_yaml("policies/patching.yml")
    assert "os_packages" in policy["routine_components"]
    assert "security_updates" in policy["routine_components"]
    high_risk = policy["high_risk_components"]
    assert {"kernel", "intel_gpu", "level_zero", "pytorch_xpu", "vllm", "llama_cpp", "firmware_bios"} <= set(high_risk.keys())
    for comp in high_risk.values():
        assert comp["auto_apply"] is False
        assert comp["approval"] == "manual"


def test_patch_playbook_structure_and_tags():
    content = (REPO_ROOT / "playbooks/patch.yml").read_text()
    assert "patch" in content
    assert "reboot" in content or "reboot-required" in content
    assert "validation" in content


def test_upgrade_playbook_requires_explicit_component_and_version():
    content = (REPO_ROOT / "playbooks/upgrade.yml").read_text()
    assert "upgrade_component" in content
    assert "upgrade_version" in content
    assert "validation" in content


def test_upgrade_policy_defines_current_candidate_previous():
    policy = load_yaml("policies/upgrades.yml")
    components = policy["lifecycle_components"]
    for name, spec in components.items():
        assert "current" in spec
        assert "candidate" in spec
        assert "previous_known_good" in spec


def test_commission_playbook_phases_order_and_tags():
    path = REPO_ROOT / "playbooks/commission.yml"
    assert path.exists(), "playbooks/commission.yml must exist"
    plays = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(plays, list)
    assert len(plays) >= 9
    expected_phases = [
        "preflight",
        "bootstrap",
        "baseline_idempotency",
        "storage",
        "omix",
        "rocm",
        "gpu_validation",
        "pytorch_xpu",
        "inference",
    ]
    observed_phases = []
    for play in plays:
        assert play.get("hosts") == "ai_hosts", f"Play {play.get('name')} must target ai_hosts"
        assert play.get("any_errors_fatal") is True, f"Play {play.get('name')} must set any_errors_fatal: true"
        tags = play.get("tags", [])
        if isinstance(tags, str):
            tags = [tags]
        phase = next((p for p in expected_phases if p in tags), None)
        assert phase is not None, f"Play {play.get('name')} must carry one of the phase tags: {expected_phases}"
        observed_phases.append(phase)
    assert observed_phases == expected_phases, (
        f"Phases must be in exact order: {expected_phases}, got {observed_phases}"
    )


def test_commission_playbook_checkpoint_persistence():
    content = (REPO_ROOT / "playbooks/commission.yml").read_text(encoding="utf-8")
    assert "/var/lib/local-ai/evidence/checkpoints" in content
    assert "reboot_required" in content


def test_makefile_includes_commission_playbook():
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "playbooks/commission.yml" in makefile



def test_rollback_requires_committed_nonempty_target():
    from jinja2 import Environment

    tasks = load_yaml("playbooks/upgrade.yml")[0]["tasks"]
    gate = next(t for t in tasks if t["name"].startswith("Enforce that the request"))
    checks = [Environment().compile_expression(c) for c in gate["ansible.builtin.assert"]["that"]]
    for value in (None, "", " ", False, "1.2.3"):
        assert all(check(upgrade_mode="rollback", upgrade_target_version=value,
                         upgrade_registry_entry={"previous_known_good": value})
                   for check in checks) == (value == "1.2.3")

    assert not all(check(upgrade_mode="rollback", upgrade_target_version="other",
                         upgrade_registry_entry={"previous_known_good": None}) for check in checks)


@pytest.mark.parametrize("mode,field", [("upgrade", "candidate"), ("rollback", "previous_known_good")])
def test_registry_authorization_rejects_overridden_targets(mode, field):
    from jinja2 import Environment

    gate = next(task for task in load_yaml("playbooks/upgrade.yml")[0]["tasks"]
                if task["name"].startswith("Enforce that the request"))
    checks = [Environment().compile_expression(expr) for expr in gate["ansible.builtin.assert"]["that"]]

    def allowed(**overrides):
        values = dict(upgrade_mode=mode, upgrade_target_version="1.2.3", upgrade_version="1.2.3",
                      upgrade_registry_entry={field: "1.2.3"})
        return all(check(**(values | overrides)) for check in checks)

    assert allowed()
    assert not allowed(transition_target_version="1.2.4")
    assert not allowed(upgrade_registry_entry={field: "1.2.4"})
    assert not allowed(upgrade_registry_entry={field: None})
    if mode == "upgrade":
        assert not allowed(upgrade_version="1.2.4")


def test_tagged_transition_requires_validation_before_completion():
    _, validation, completion = load_yaml("playbooks/upgrade.yml")
    assert {"upgrade", "rollback"} <= set(validation.get("tags", []))
    assert "validation_run.rc" in str(completion["tasks"][0])
    tags = set(load_yaml("playbooks/upgrade.yml")[0]["tags"])
    assert tags <= set(validation["tags"])
    assert all(tags <= set(completion.get("tags", []) + t.get("tags", [])) for t in completion["tasks"])


def test_completion_defaults():
    completion = load_yaml("playbooks/upgrade.yml")[-1]
    for name in ("upgrade_mode", "upgrade_evidence_dir"):
        assert name in completion["vars"]


@pytest.mark.parametrize("component,role", [("vllm", "vllm_xpu"), ("pytorch_xpu", "pytorch_xpu")])
def test_component_transition_runs_inside_role(component, role):
    entry = load_yaml(f"playbooks/upgrades/transition_{component}.yml")[0]["ansible.builtin.include_role"]
    assert entry["name"] == role
    assert entry["tasks_from"] == "transition.yml"
    steps = load_yaml(f"roles/{role}/tasks/transition.yml")
    assert all("ansible.builtin.apt" not in step for step in steps)
    if component == "vllm":
        handlers = load_yaml("roles/vllm_xpu/handlers/main.yml")
        assert any("notify" in step for step in steps)
        assert any(handler["name"] == "Restart vLLM service" for handler in handlers)


@pytest.mark.parametrize("mode,result,accepted", [
    ("lifecycle", {"rc": 0}, True), ("operations", {"rc": 1}, False),
    ("upgrade", {"rc": 0}, True), ("rollback", {"rc": 0}, True),
    ("upgrade", {"rc": False}, False), ("rollback", {"rc": 0, "failed": True}, False),
    ("upgrade", {"rc": 1}, False), ("rollback", {"rc": 0, "skipped": True}, False),
])
def test_tagged_completion_evidence(tmp_path, mode, result, accepted):
    check_completion(tmp_path, mode, result, accepted)


@pytest.mark.parametrize("mode", ["upgrade", "rollback"])
def test_inherited_validation_cannot_authorize_completion(tmp_path, mode):
    check_completion(tmp_path, mode, {"rc": 1}, False, inherited=True)


def check_completion(tmp_path, mode, result, accepted, inherited=False):
    import os
    import subprocess
    import sys

    transition, validation, completion = load_yaml("playbooks/upgrade.yml")
    # Exercise import tags through the actual post-task include and aggregator tags.
    local = dict(hosts="localhost", connection="local", become=False, gather_facts=False)
    validate = load_yaml("playbooks/validate.yml")[0]
    include = next(task for task in validate["post_tasks"]
                   if task.get("ansible.builtin.include_role", {}).get("name") == "validation")
    aggregate = next(task for task in load_yaml("roles/validation/tasks/main.yml")
                     if task.get("register") == "validation_run")
    role = tmp_path / "roles/validation/tasks"
    role.mkdir(parents=True)
    (role / "main.yml").write_text(yaml.safe_dump([
        {"ansible.builtin.set_fact": {"validation_run": result}, "tags": aggregate["tags"]}]))
    stub = dict(local, tags=validate["tags"], post_tasks=[include])
    (tmp_path / "validate.yml").write_text(yaml.safe_dump([stub]))
    completion.update(local)
    for task in completion["tasks"]:
        for module in ("ansible.builtin.file", "ansible.builtin.copy"):
            if module in task:
                task[module].pop("owner")
                task[module].pop("group")
    play = tmp_path / "transition.yml"
    tasks = transition["tasks"]
    gate = next(i for i, task in enumerate(tasks) if task["name"].startswith("Enforce that"))
    transition.update(local, tasks=tasks[gate + 1:-1])
    play.write_text(yaml.safe_dump([transition, validation, completion]))
    evidence = tmp_path / "evidence"
    tag = mode
    mode = "rollback" if tag == "rollback" else "upgrade"
    values = dict(upgrade_component="vllm", upgrade_mode=mode, upgrade_target_version="fixture",
                  upgrade_registry_entry={"current": "old"}, ansible_python_interpreter=sys.executable)
    if inherited:
        values["validation_run"] = {"rc": 0}
    if tag == "lifecycle":
        del values["upgrade_mode"]
    cmd = [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(play),
           "--tags", tag, "-e", json.dumps(values)]
    artifact = evidence / "upgrade-transition.json"
    previous = evidence / "upgrade-transition.previous.json"
    retry = tag == "rollback" and result.get("failed")
    if retry:
        evidence.mkdir()
        artifact.write_bytes(b'{"mode":"upgrade"}')
        previous.write_bytes(b'{"mode":"older"}')

    def execute():
        return subprocess.run(cmd, cwd=tmp_path, timeout=30, text=True, capture_output=True,
                              env=dict(os.environ, ANSIBLE_BECOME="false", LOCAL_AI_EVIDENCE_RUN_DIR=str(evidence)))

    run = execute()
    assert (run.returncode == 0) == accepted, run.stdout + run.stderr
    assert artifact.exists() == accepted
    if accepted:
        assert json.loads(artifact.read_text())["mode"] == mode
    elif inherited:
        assert "Reject pre-existing validation results" in run.stdout
        assert "Inspect the previous completion receipt" not in run.stdout
    else:
        assert "Require successful independent validation" in run.stdout
    if retry:
        assert previous.read_bytes() == b'{"mode":"upgrade"}'
        (role / "main.yml").write_text(yaml.safe_dump([
            {"ansible.builtin.set_fact": {"validation_run": {"rc": 0}}, "tags": aggregate["tags"]}]))
        recovered = execute()
        assert recovered.returncode == 0, recovered.stdout + recovered.stderr
        assert json.loads(artifact.read_text())["mode"] == "rollback"
        assert previous.read_bytes() == b'{"mode":"upgrade"}'
        assert (evidence / "upgrade-transition.previous.json.~1~").read_bytes() == b'{"mode":"older"}'


@pytest.mark.parametrize("mode,enabled,expected", [
    ("single", True, "vllm.service"), ("dual_tp1", True, "fixture.service"),
    ("single", False, None), ("dual_tp1", False, None),
])
def test_vllm_transition_dispatch(tmp_path, mode, enabled, expected):
    import subprocess
    import sys

    # Exercise the tagged role with real defaults and file writes, replacing only systemd.
    role = tmp_path / "roles/vllm_xpu"
    for directory in ("tasks", "handlers", "defaults"):
        (role / directory).mkdir(parents=True)
    (role / "defaults/main.yml").write_bytes((REPO_ROOT / "roles/vllm_xpu/defaults/main.yml").read_bytes())
    tasks = load_yaml("roles/vllm_xpu/tasks/transition.yml")
    for task in tasks:
        if "ansible.builtin.copy" in task:
            for key in ("owner", "group"):
                task["ansible.builtin.copy"].pop(key, None)
    (role / "tasks/transition.yml").write_text(yaml.safe_dump(tasks))
    handlers = load_yaml("roles/vllm_xpu/handlers/main.yml")
    for handler in handlers:
        args = handler.pop("ansible.builtin.systemd_service")
        handler["ansible.builtin.debug"] = {"msg": "restarting " + args.get("name", "daemon")}
    (role / "handlers/main.yml").write_text(yaml.safe_dump(handlers))
    variables = dict(transition_target_version="0.7.3", vllm_xpu_config_dir=str(tmp_path),
                     vllm_xpu_install_enabled=True, vllm_xpu_deployment_mode=mode,
                     vllm_xpu_service_enabled=enabled and mode == "single",
                     vllm_xpu_workers_state="started" if enabled else "stopped",
                     vllm_xpu_workers={"a": {"service_name": "fixture.service"}},
                     ansible_python_interpreter=sys.executable)
    play = tmp_path / "play.yml"
    play.write_text(yaml.safe_dump([dict(hosts="localhost", connection="local", gather_facts=False,
        vars=variables, tasks=load_yaml("playbooks/upgrades/transition_vllm.yml"))]))
    result = subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,",
                             str(play), "--tags", "rollback",
                             "-e", "upgrade_vllm_digest=sha256:" + "a" * 64], cwd=tmp_path,
                            timeout=45, capture_output=True, text=True)
    assert (result.returncode == 0) == enabled, result.stdout + result.stderr
    if enabled:
        defaults = load_yaml("roles/vllm_xpu/defaults/main.yml")
        digest = defaults["vllm_xpu_digest_by_tag"]["0.7.3"]
        assert (tmp_path / "image-ref").read_text().strip().endswith("@" + digest)
        assert f"restarting {expected}" in result.stdout
        assert result.stdout.count("restarting ") == 1
        assert (tmp_path / "VERSION").read_text().strip() == "0.7.3"
    else:
        assert "Require a running vLLM deployment" in result.stdout
        assert not (tmp_path / "image-ref").exists()
        assert not (tmp_path / "VERSION").exists()


def test_lifecycle_tag_promotes_pytorch_with_role_defaults(tmp_path):
    import shutil
    import subprocess
    import sys

    role = REPO_ROOT / "roles/pytorch_xpu"
    (tmp_path / "roles").mkdir()
    (tmp_path / "roles/pytorch_xpu").symlink_to(role)
    (tmp_path / "upgrades").symlink_to(REPO_ROOT / "playbooks/upgrades")
    promoter = tmp_path / "promote"
    shutil.copyfile(role / "files/promote_venv.py", promoter)
    promoter.chmod(0o700)
    old = tmp_path / "old"
    old.mkdir()
    (tmp_path / "current").symlink_to(old)
    version = load_yaml("roles/pytorch_xpu/defaults/main.yml")["pytorch_xpu_python_version"]
    target = tmp_path / f"fixture-py{version}"
    transition = load_yaml("playbooks/upgrade.yml")[0]
    play = tmp_path / "transition.yml"
    variables = dict(upgrade_component="pytorch_xpu", upgrade_target_version="fixture",
                     pytorch_xpu_root=str(tmp_path), pytorch_xpu_promoter=str(promoter),
                     ansible_python_interpreter=sys.executable)
    play.write_text(yaml.safe_dump([dict(hosts="localhost", connection="local", gather_facts=False,
        tags=transition["tags"], vars=variables, tasks=[transition["tasks"][-1]])]))
    target.symlink_to(old)
    rejected = subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,",
                               str(play), "--tags", "lifecycle"], cwd=tmp_path,
                              timeout=45, capture_output=True, text=True)
    assert rejected.returncode != 0 and "Refuse to promote" in rejected.stdout
    assert (tmp_path / "current").resolve() == old
    assert not (tmp_path / "previous").is_symlink()
    target.unlink()
    target.mkdir()
    result = subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,",
                             str(play), "--tags", "lifecycle"], cwd=tmp_path,
                            timeout=45, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "current").resolve() == target
    assert (tmp_path / "previous").resolve() == old


@pytest.mark.parametrize("mode,override", [
    ("rollback", "entry"), ("upgrade", "raw"), ("rollback", "file"),
    ("upgrade", "policy"), ("upgrade", None), ("rollback", None),
])
def test_transition_registry_provenance(tmp_path, mode, override):
    import subprocess
    import sys

    transition = load_yaml("playbooks/upgrade.yml")[0]
    tasks = transition["tasks"]
    # Run the actual registry and authorization tasks without host discovery or dispatch.
    start = next(i for i, t in enumerate(tasks) if t["name"].startswith("Resolve on-host"))
    end = next(i for i, t in enumerate(tasks) if t["name"].startswith("Resolve the transition"))
    transition.update(hosts="localhost", connection="local", gather_facts=False, become=False,
                      tasks=tasks[:start] + tasks[end:end + 2])
    play = tmp_path / "playbooks/upgrade.yml"
    play.parent.mkdir()
    play.write_text(yaml.safe_dump([transition]))
    (tmp_path / "policies").symlink_to(REPO_ROOT / "policies")
    registry = tmp_path / "inventory/production/group_vars/gpu.yml"
    registry.parent.mkdir(parents=True)

    def profiles(version: str) -> dict:
        return {"runtime_profiles": {"vllm": {"candidate": version, "previous_known_good": version}}}

    registry.write_text(yaml.safe_dump(profiles("committed")))
    alternate = tmp_path / "alternate.yml"
    alternate.write_text(yaml.safe_dump(profiles("other")))
    values = dict(upgrade_component="vllm", upgrade_mode=mode,
                  upgrade_version="other" if override else "committed")
    if override == "policy":
        values["upgrade_policy"] = {"lifecycle_components": {"vllm": {}}}
    elif override == "entry":
        values["upgrade_registry_entry"] = profiles("other")["runtime_profiles"]["vllm"]
    elif override == "raw":
        values["upgrade_lifecycle_raw"] = profiles("other")
    elif override == "file":
        values["upgrade_lifecycle_file"] = str(alternate)
    run = subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,",
                          str(play), "--tags", mode, "-e", json.dumps(values)],
                         cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert (run.returncode == 0) == (override is None), run.stdout + run.stderr
    if override:
        assert "Lifecycle authorization differs from repository" in run.stdout
