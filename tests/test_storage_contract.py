from __future__ import annotations

from pathlib import Path
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_ROOT = REPO_ROOT / "inventory" / "production"
STORAGE_ROLE_ROOT = REPO_ROOT / "roles" / "storage"


def load_yaml(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_ai_5820_01_declares_exact_storage_lvm_contract() -> None:
    host_vars = load_yaml(PRODUCTION_ROOT / "host_vars" / "ai-5820-01.yml")
    assert "storage_lvm" in host_vars
    assert host_vars["storage_lvm"] == {
        "enabled": True,
        "vg": "ubuntu-vg",
        "lv": "local-ai-lv",
        "size": "550g",
        "fstype": "xfs",
        "mount_path": "/var/lib/local-ai",
        "reserve_gib": 50,
        "expected_pvs": [
            "/dev/nvme0n1p3",
            "/dev/nvme1n1p1",
        ],
    }


def test_storage_role_includes_lvm_tasks_conditionally() -> None:
    main_tasks = (STORAGE_ROLE_ROOT / "tasks" / "main.yml").read_text(encoding="utf-8")
    assert "lvm.yml" in main_tasks
    assert "storage_lvm" in main_tasks


def test_storage_lvm_preflight_precedes_mutation() -> None:
    lvm_tasks_path = STORAGE_ROLE_ROOT / "tasks" / "lvm.yml"
    assert lvm_tasks_path.exists(), "roles/storage/tasks/lvm.yml must exist"
    lvm_tasks = lvm_tasks_path.read_text(encoding="utf-8")

    assert "pvs --reportformat json" in lvm_tasks
    assert "vgs --reportformat json" in lvm_tasks
    assert "lvs --reportformat json" in lvm_tasks
    assert "findmnt --json" in lvm_tasks
    assert "blkid -p" in lvm_tasks

    lvol_idx = lvm_tasks.index("community.general.lvol")
    assert lvm_tasks.index("pvs --reportformat json") < lvol_idx
    assert lvm_tasks.index("vgs --reportformat json") < lvol_idx
    assert lvm_tasks.index("lvs --reportformat json") < lvol_idx
    assert lvm_tasks.index("findmnt --json") < lvol_idx
    assert lvm_tasks.index("blkid -p") < lvol_idx


def test_storage_lvm_avoids_destructive_commands_and_enforces_safe_defaults() -> None:
    lvm_tasks_path = STORAGE_ROLE_ROOT / "tasks" / "lvm.yml"
    assert lvm_tasks_path.exists()
    lvm_tasks = lvm_tasks_path.read_text(encoding="utf-8")

    # Forbidden destructive commands / flags
    assert "pvcreate" not in lvm_tasks
    assert "vgcreate" not in lvm_tasks
    assert "wipefs" not in lvm_tasks
    assert "force: true" not in lvm_tasks
    assert "force: yes" not in lvm_tasks

    # Mandatory safe flags
    assert "force: false" in lvm_tasks
    assert "resizefs: false" in lvm_tasks
    assert "UUID=" in lvm_tasks
    assert "storage_manage_runtime" in lvm_tasks


def test_mount_requires_exact_device_target_and_type():
    import json
    import re
    from jinja2 import Environment

    tasks = load_yaml(STORAGE_ROLE_ROOT / "tasks/lvm.yml")
    task = next(t for t in tasks if t["name"].startswith("Validate mountpoint"))
    probe = next(t for t in tasks if t.get("register") == "storage_findmnt_cmd")
    assert "FSROOT" in probe["ansible.builtin.command"]["cmd"]
    env = Environment()
    env.filters["from_json"] = json.loads
    env.tests["search"] = lambda text, pattern: re.search(pattern, text)
    checks = [env.compile_expression(expr) for expr in task["ansible.builtin.assert"]["that"]]

    def accepted(**updates):
        row = {"target": "/data", "source": "/dev/mapper/vg-local--ai", "maj:min": "253:7", "fstype": "xfs", "fsroot": "/"}
        row.update(updates)
        return all(check(storage_lvm={"lv": "local-ai", "mount_path": "/data", "fstype": "xfs"},
                         storage_existing_lv={"lv_kernel_major": "253", "lv_kernel_minor": "7"},
                         storage_lv_exists=True,
                         storage_findmnt_cmd={"stdout": json.dumps({"filesystems": [row]})},
                         mounted=[row]) for check in checks)

    assert accepted()
    assert not accepted(**{"maj:min": "253:8", "source": "/dev/vg/local-ai-backup"})
    assert not accepted(fstype="ext4")
    assert not accepted(target="/other")
    assert not accepted(fsroot="/other", source="/dev/mapper/vg-local--ai[/other]")
    assert not accepted(fsroot=None)


def test_lvm_units_and_reserve():
    import re
    from jinja2 import Environment

    tasks = load_yaml(STORAGE_ROLE_ROOT / "tasks/lvm.yml")
    env = Environment()
    env.filters["regex_replace"] = lambda s, pat, repl: re.sub(pat, repl, s)
    env.tests["match"] = lambda s, pattern: re.match(pattern, s)
    parse = next(t for t in tasks if t["name"].startswith("Parse requested"))["ansible.builtin.set_fact"]
    check = next(t for t in tasks if t["name"].startswith("Validate volume group free"))["ansible.builtin.assert"]
    for size, expected in [("512M", 512 << 20), ("1T", 1 << 40), ("512m", 512 << 20), ("550G", 550 << 30), ("1t", 1 << 40)]:
        requested = int(env.from_string(parse["storage_req_size_bytes"]).render(storage_lvm={"size": size}))
        assert requested == expected
        for delta in (-1, 0):
            assert env.compile_expression(check["that"][0])(
                storage_target_vg={"vg_free": expected + (1 << 30) + delta},
                storage_req_size_bytes=requested, storage_reserve_bytes=1 << 30) == (delta == 0)
    inputs = tasks[0]["ansible.builtin.assert"]["that"]
    for reserve in ("1\n", "-1", "1.5", True):
        assert not all(env.compile_expression(expr)(storage_lvm={"reserve_gib": reserve})
                       for expr in inputs if "storage_lvm.reserve_gib" in expr)
    for size in ("0g", "oops", "-1g", "5%FREE", "1t\n"):
        assert not all(env.compile_expression(expr)(storage_lvm={"size": size})
                       for expr in inputs if "storage_lvm.size" in expr)


def run_local(tmp_path, plays, *args):
    import os
    import subprocess

    play = tmp_path / "verify.yml"
    play.write_text(yaml.safe_dump(plays))
    return subprocess.run([str(REPO_ROOT / ".venv/bin/ansible-playbook"), "-i", "localhost,", str(play), *args],
                          cwd=tmp_path, capture_output=True, text=True, timeout=90,
                          env={**os.environ, "ANSIBLE_ROLES_PATH": str(REPO_ROOT / "roles"),
                               "ANSIBLE_CONFIG": str(REPO_ROOT / "ansible.cfg"),
                               "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"})


def test_storage_tag_reaches_guard(tmp_path):
    baseline = load_yaml(REPO_ROOT / "playbooks/baseline.yml")[0]
    storage = next(t for t in baseline["tasks"] if t["name"] == "Include storage baseline role")
    play = dict(hosts="localhost", connection="local", gather_facts=False, tasks=[storage],
                vars={"storage_lvm": {"enabled": True}})
    result = run_local(tmp_path, [play], "--check", "--tags", "storage")
    assert result.returncode != 0 and "storage_lvm inputs must specify" in result.stdout, result.stdout + result.stderr


def test_staged_netplan_applies_once(tmp_path):
    stub = tmp_path / "netplan"
    log = tmp_path / "applied"
    stub.write_text(f'''#!/bin/sh
if [ "$1" = apply ]; then
    if [ ! -e "{log}" ]; then
        echo failed > "{log}"
        exit 1
    fi
    echo applied >> "{log}"
fi
''')
    stub.chmod(0o700)
    plays = [dict(hosts="localhost", connection="local", gather_facts=False, roles=["networking"],
                  vars=dict(networking_root_dir=str(tmp_path), networking_manage_netplan=True,
                            networking_manage_runtime=True, networking_netplan_binary=str(stub),
                            networking_apply=apply)) for apply in (False, True, True)]
    # A partial apply must invalidate even a previously successful receipt.
    receipt = tmp_path / "etc/netplan/60-aihost.yaml.applied"
    receipt.parent.mkdir(parents=True)
    receipt.write_text("a" * 40)
    receipt.chmod(0o600)
    failed = run_local(tmp_path, plays[:2])
    assert failed.returncode != 0 and log.read_text() == "failed\n", failed.stdout + failed.stderr
    assert not receipt.exists()
    result = run_local(tmp_path, plays[1:])
    assert result.returncode == 0, result.stdout + result.stderr
    assert log.read_text() == "failed\napplied\n"
    import hashlib

    installed = receipt.with_name("60-aihost.yaml")
    assert receipt.read_text() == hashlib.sha1(installed.read_bytes()).hexdigest()


def test_ansible_lvm_report_and_size(tmp_path):
    import json

    tasks = load_yaml(STORAGE_ROLE_ROOT / "tasks/lvm.yml")
    checks = [t for t in tasks if t["name"].startswith((
        "Validate target volume group", "Parse requested", "Validate existing filesystem", "Validate mountpoint"))]
    checks.append({"ansible.builtin.assert": {"that": ["storage_req_size_bytes | int == 536870912"]}})
    row = {"target": "/data", "source": "/dev/mapper/vg-local--ai", "maj:min": "253:7", "fstype": "xfs", "fsroot": "/"}
    play = dict(hosts="localhost", connection="local", gather_facts=False, tasks=checks,
                vars=dict(storage_lvm=dict(vg="vg", lv="local-ai", size="512m", mount_path="/data", fstype="xfs"),
                          storage_target_vg=dict(vg_name="vg"), storage_vgs_report=[dict(vg_name="vg")],
                          storage_lvs_report=[dict(vg_name="vg", lv_name="local-ai")],
                          storage_blkid_cmd=dict(rc=0, stderr="", stdout='/dev/vg/local-ai: TYPE="xfs"'),
                          storage_existing_lv=dict(lv_kernel_major="253", lv_kernel_minor="7"),
                          storage_lv_exists=True,
                          storage_findmnt_cmd=dict(rc=0, stdout=json.dumps({"filesystems": [row]}))))
    result = run_local(tmp_path, [play])
    assert result.returncode == 0, result.stdout + result.stderr


def test_oversized_lv_is_accepted_without_shrinking():
    from jinja2 import Environment

    tasks = load_yaml(STORAGE_ROLE_ROOT / "tasks/lvm.yml")
    guard = next(t for t in tasks if t["name"].startswith("Validate existing logical volume"))
    expression = guard["ansible.builtin.assert"]["that"][0]
    import re

    env = Environment()
    env.tests["match"] = lambda value, pattern: re.match(pattern, value)
    assert env.compile_expression(expression)(
        storage_existing_lv={"lv_size": str(2 << 40)}, storage_req_size_bytes=1 << 40)
    volume = next(t["community.general.lvol"] for t in tasks if "community.general.lvol" in t)
    assert volume.get("shrink", True) is False


def test_storage_evidence_requires_exact_volume(tmp_path):
    import json

    tasks = load_yaml(STORAGE_ROLE_ROOT / "tasks/lvm.yml")
    start = next(i for i, task in enumerate(tasks) if "storage_lvs_evidence_cmd" == task.get("register"))
    evidence = tasks[start + 1:]
    copy = evidence[-1]["ansible.builtin.copy"]
    copy.pop("owner")
    copy.pop("group")
    target = dict(vg_name="data", lv_name="models", lv_size="8192")
    other = dict(target, vg_name="other", lv_size="1024")

    def report(key, rows):
        return dict(stdout=json.dumps({"report": [{key: rows}]}))

    group = dict(vg_name="data", vg_size="16384.00", vg_free="0")
    cases = [(1, [group]), (1, []), (1, [group, group]), (1, [{"vg_name": "data", "vg_size": "16384"}]),
                          (1, [dict(group, vg_free=True)]), (1, [dict(group, vg_free="-0.5")]),
                          (1, [dict(group, vg_size="16384.25")]), (1, [dict(group, vg_free="16385")]),
                          (1, [dict(group, vg_size="9007199254740992.00", vg_free="9007199254740993.00")]),
                          (0, [group]), (2, [group])]
    for index, (count, groups) in enumerate(cases):
        path = tmp_path / f"layout-{index}.json"
        play = dict(hosts="localhost", connection="local", gather_facts=False, tasks=evidence,
                    vars=dict(storage_manage_runtime=True, storage_lvm_evidence_path=str(path),
                              storage_lvm=dict(vg="data", lv="models", mount_path="/data", fstype="xfs"),
                              storage_lvm_uuid=dict(stdout="uuid"),
                              storage_vgs_evidence_cmd=report("vg", groups),
                              storage_pvs_evidence_cmd=report("pv", [dict(vg_name="data")]),
                              storage_lvs_evidence_cmd=report("lv", [other] + [target] * count)))
        result = run_local(tmp_path, [play])
        if count == 1 and groups == [group]:
            assert result.returncode == 0, result.stdout + result.stderr
            assert json.loads(path.read_text())["vg_free_bytes"] == "0"
            assert json.loads(path.read_text())["lv_size_bytes"] == "8192"
        else:
            assert result.returncode != 0 and "exactly one" in result.stdout
            assert not path.exists()


def test_storage_preflight_rejects_ambiguous_targets():
    from jinja2 import Environment

    tasks = load_yaml(STORAGE_ROLE_ROOT / "tasks/lvm.yml")
    gate = next(t for t in tasks if t["name"].startswith("Validate target volume group"))
    assert tasks.index(gate) < next(i for i, t in enumerate(tasks) if "community.general.lvol" in t)
    env = Environment()
    checks = [env.compile_expression(expr) for expr in gate["ansible.builtin.assert"]["that"]]
    vg = {"vg_name": "data"}
    lv = dict(vg, lv_name="models")
    for groups, volumes, valid in [(1, 0, True), (1, 1, True), (2, 1, False), (1, 2, False)]:
        assert all(check(storage_lvm={"vg": "data", "lv": "models"}, storage_target_vg=vg,
                         storage_vgs_report=[vg] * groups, storage_lvs_report=[lv] * volumes +
                         [dict(lv, vg_name="other")]) for check in checks) == valid


def test_existing_lv_requires_reliable_filesystem_probe():
    import re
    from jinja2 import Environment

    tasks = load_yaml(STORAGE_ROLE_ROOT / "tasks/lvm.yml")
    gate = next(t for t in tasks if t["name"].startswith("Validate existing filesystem"))
    env = Environment()
    env.tests["search"] = lambda text, pattern: re.search(pattern, text) is not None
    conditions = gate["when"]
    checks = [env.compile_expression(expr) for expr in gate["ansible.builtin.assert"]["that"]]
    for rc, output, error, valid in [
        (0, '/dev/data/models: TYPE="xfs" USAGE="filesystem"', "", True),
        (2, "", "", True), (8, "", "", False), (2, "", "cannot open", False),
        (0, "", "", False), (0, 'SEC_TYPE="xfs" TYPE="ext4"', "", False),
    ]:
        context = dict(storage_lv_exists=True, storage_lvm={"fstype": "xfs"},
                       storage_blkid_cmd=dict(rc=rc, stdout=output, stderr=error))
        applies = all(env.compile_expression(expr)(**context) for expr in conditions)
        assert (not applies or all(check(**context) for check in checks)) == valid


def test_exact_lvm_capacity() -> None:
    import re
    from jinja2 import Environment

    env = Environment()
    env.tests["match"] = lambda value, pattern: re.match(pattern, value)
    tasks = load_yaml(STORAGE_ROLE_ROOT / "tasks/lvm.yml")
    threshold = 2**53 + 4
    for name, key, field in (
        ("Validate volume group free", "storage_target_vg", "vg_free"),
        ("Validate existing logical volume", "storage_existing_lv", "lv_size"),
    ):
        guard = next(t for t in tasks if t["name"].startswith(name))
        checks = [env.compile_expression(expr) for expr in guard["ansible.builtin.assert"]["that"]]
        for value in (threshold, str(threshold), f"{threshold}.00", f"{threshold + 1}.0"):
            assert all(check(**{key: {field: value}}, storage_req_size_bytes=threshold,
                             storage_reserve_bytes=0) for check in checks)
        for value in (f"{threshold - 1}.00", "1e20", f"{threshold}.5", float(threshold),
                      None, True, f"{threshold}\n"):
            assert not all(check(**{key: {field: value}}, storage_req_size_bytes=threshold,
                                 storage_reserve_bytes=0) for check in checks), (field, value)


def test_expected_physical_volume_requires_unique_membership():
    from jinja2 import Environment

    tasks = load_yaml(STORAGE_ROLE_ROOT / "tasks/lvm.yml")
    gate = next(t for t in tasks if t["name"].startswith("Validate expected physical volumes"))
    assert tasks.index(gate) < next(i for i, t in enumerate(tasks) if "community.general.lvol" in t)
    env = Environment()
    checks = [env.compile_expression(expr) for expr in gate["ansible.builtin.assert"]["that"]]
    expected = {"pv_name": "/dev/fixture", "vg_name": "data"}
    wrong = dict(expected, vg_name="other")
    unrelated = dict(expected, pv_name="/dev/unrelated")
    for rows, valid in [([expected, unrelated], True), ([], False), ([wrong], False),
                        ([expected, wrong], False), ([wrong, expected], False), ([expected] * 2, False)]:
        assert all(check(storage_lvm={"vg": "data"}, item=expected["pv_name"],
                         storage_pvs_report=rows) for check in checks) == valid, rows
