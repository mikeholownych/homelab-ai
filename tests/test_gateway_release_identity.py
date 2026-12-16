"""The deployed gateway release id must name the code it ships.

2026-10-10/11: gateway code changed in 6a3a52e while inventory still pinned t5820-gateway-b41eaa1, so a deploy put
newer code into the directory named for older code. The release id must name a commit whose gateway code is identical
to the working tree's (git history is required; CI checks out full history for this)."""
import os
import re
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)


@pytest.mark.parametrize("host,prefix", [("ai-5820-01", "t5820-gateway"), ("ai-ms-s1-max-01", "ms-s1-gateway")])
def test_release_id_names_a_commit_or_exact_content_addressed_artifact(host, prefix):
    if git("rev-parse", "--is-inside-work-tree").returncode != 0:
        pytest.skip("not a git checkout")
    host_vars = yaml.safe_load((ROOT / f"inventory/production/host_vars/{host}.yml").read_text())
    release_id = host_vars["orchestrator_gateway_release_id"]
    match = re.fullmatch(prefix + r"-(?:sha256-([0-9a-f]{64})|([0-9a-f]{7,40}))", release_id)
    assert match, f"release id {release_id!r} is neither commit- nor manifest-addressed"
    assert host_vars["orchestrator_gateway_release_dir"].endswith("/" + release_id)
    if match.group(1):
        digest = subprocess.run([
            sys.executable, str(ROOT / "roles/orchestrator_gateway/files/gateway-artifact.py"),
            str(ROOT), str(ROOT / "roles/orchestrator_gateway/files/gateway-requirements.lock"), "--digest",
        ], capture_output=True, text=True, check=True).stdout.strip()
        assert match.group(1) == digest, "release ID does not match exact gateway modules and dependency lock"
    else:
        sha = match.group(2)
        assert git("cat-file", "-e", sha + "^{commit}").returncode == 0, f"{sha} is not in this checkout's history"
        files = ROOT / "roles/orchestrator_gateway/files"
        artifact = runpy.run_path(str(files / "gateway-artifact.py"))
        lock = files / "gateway-requirements.lock"
        live = artifact["manifest"](ROOT, lock)
        # Diff can skip assume-unchanged entries. Compare raw bytes without clean filters.
        lock_path = str(lock.relative_to(ROOT))
        paths = sorted(lock_path if name == lock.name else name for name in live)
        tree = git("ls-tree", "-rz", sha, "--", *artifact["MODULES"], lock_path)
        tree.check_returncode()
        committed = {}
        for entry in tree.stdout.split("\0"):
            if not entry:
                continue
            metadata, path = entry.split("\t", 1)
            if "__pycache__" in Path(path).parts or Path(path).suffix == ".pyc":
                continue
            mode, kind, blob = metadata.split()
            assert kind == "blob" and mode in {"100644", "100755"}, path
            committed[path] = blob
        hashes = git("hash-object", "--no-filters", "--", *paths)
        hashes.check_returncode()
        shipped = dict(zip(paths, hashes.stdout.splitlines(), strict=True))
        assert committed == shipped, (
            f"gateway code differs from {release_id}; use a commit or content-addressed identity for the exact artifact")


def test_gateway_source_install_copies_only_files_in_the_hashed_manifest():
    tasks = yaml.safe_load((ROOT / "roles/orchestrator_gateway/tasks/main.yml").read_text(encoding="utf-8"))
    directory_task = next(task for task in tasks if task["name"] == "Create gateway source directories from the artifact manifest")
    source_task = next(task for task in tasks if task["name"] == "Install only gateway source files declared by the artifact manifest")

    assert "orchestrator_gateway_expected_manifest.stdout | from_json" in directory_task["loop"]
    assert "map('dirname')" in directory_task["loop"]
    assert source_task["ansible.builtin.copy"]["src"] == "{{ playbook_dir }}/../{{ item }}"
    assert source_task["ansible.builtin.copy"]["dest"] == "{{ orchestrator_gateway_release_dir }}/{{ item }}"
    assert "orchestrator_gateway_expected_manifest.stdout | from_json" in source_task["loop"]
    assert "__pycache__" not in source_task["loop"]
    assert "*.pyc" not in source_task["loop"]


@pytest.mark.parametrize("change", ["module", "lock", "extra", "removed", "hidden_module", "hidden_lock"])
def test_commit_identity_checks_shipped_files(tmp_path, monkeypatch, change):
    script = Path("roles/orchestrator_gateway/files/gateway-artifact.py")
    (tmp_path / script).parent.mkdir(parents=True)
    shutil.copyfile(ROOT / script, tmp_path / script)
    lock = tmp_path / script.parent / "gateway-requirements.lock"
    lock.write_text("dep==1\n")
    for name in ("orchestrator_gateway", "orchestrator_runtime", "orchestrator_contract"):
        package = tmp_path / name
        package.mkdir()
        (package / "__init__.py").touch()
    module = tmp_path / "orchestrator_runtime/example.py"
    module.write_text("value = 1\n")
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    git("init").check_returncode()
    git("add", ".").check_returncode()
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "commit", "--no-gpg-sign", "-m", "fixture").check_returncode()
    sha = git("rev-parse", "--short", "HEAD").stdout.strip()
    inventory = tmp_path / "inventory/production/host_vars/test.yml"
    inventory.parent.mkdir(parents=True)
    inventory.write_text(f"orchestrator_gateway_release_id: test-{sha}\n"
                         f"orchestrator_gateway_release_dir: /srv/test-{sha}\n")
    module.with_suffix(".pyc").touch()
    test_release_id_names_a_commit_or_exact_content_addressed_artifact("test", "test")
    if change.startswith("hidden_"):
        change = change.removeprefix("hidden_")
        target = module if change == "module" else lock
        git("update-index", "--assume-unchanged", str(target.relative_to(tmp_path))).check_returncode()
    if change == "module":
        module.write_text("value = 2\n")
    elif change == "lock":
        lock.write_text("dep==2\n")
    elif change == "extra":
        module.with_name("added.py").touch()
    else:
        module.unlink()
    with pytest.raises(AssertionError, match="gateway code differs"):
        test_release_id_names_a_commit_or_exact_content_addressed_artifact("test", "test")


def test_production_lock_includes_rs256_backend_and_dependencies():
    lock = ROOT / "roles/orchestrator_gateway/files/gateway-requirements.lock"
    pins = {
        line.partition("==")[0].lower()
        for line in lock.read_text().splitlines()
        if re.fullmatch(r"[\w.-]+==\S+ --hash=sha256:[0-9a-f]{64}", line)
    }
    assert {"pyjwt", "cryptography", "cffi", "pycparser"} <= pins


def test_gateway_staging_resumes_matching_files_and_preserves_seals(tmp_path):
    import json

    helper = ROOT / "roles/orchestrator_gateway/files/gateway-artifact.py"
    artifact = runpy.run_path(str(helper))
    source = tmp_path / "source"
    stage = tmp_path / "stage"
    stage.mkdir()
    for name in artifact["MODULES"]:
        (source / name).mkdir(parents=True)
        (source / name / "app.py").write_text("version = 1\n")
    lock = source / "gateway-requirements.lock"
    lock.write_text("dep==1\n")
    expected = json.dumps(artifact["manifest"](source, lock))

    def check(*, allowed=True, mode="--preflight"):
        result = subprocess.run(
            [sys.executable, str(helper), str(stage), str(stage / lock.name), mode, "release-1"],
            input=expected, capture_output=True, text=True,
        )
        assert (result.returncode == 0) == allowed, result.stderr

    check()
    module = stage / "orchestrator_gateway"
    module.symlink_to(source / module.name)
    check(allowed=False)
    module.unlink()
    module.mkdir()
    check()
    file = module / "app.py"
    file.write_text("conflict")
    check(allowed=False)
    assert file.read_text() == "conflict"
    shutil.copyfile(source / module.name / file.name, file)
    check()
    check(mode="--verify-stage", allowed=False)
    marker = stage / "RELEASE_ID"
    marker.write_text("release-2\n")
    check(allowed=False)
    marker.write_text("release-1\n")
    shutil.copytree(source, stage, dirs_exist_ok=True)
    check()
    check(mode="--verify-stage")
    seal = stage / "ARTIFACT.json"
    seal.write_text("{}")
    check(allowed=False)
    seal.write_text(expected)
    check()
    file.unlink()
    check(allowed=False)
    assert seal.read_text() == expected


def test_gateway_preflight_and_verification_precede_publication():
    tasks = yaml.safe_load((ROOT / "roles/orchestrator_gateway/tasks/main.yml").read_text())
    names = [task["name"] for task in tasks]
    for flag, boundary in [
        ("--preflight", "Create gateway source directories from the artifact manifest"),
        ("--verify-stage", "Write the expected staged artifact manifest"),
    ]:
        task = next(t for t in tasks if flag in t.get("ansible.builtin.command", {}).get("argv", []))
        assert names.index(task["name"]) < names.index(boundary)
        assert task["ansible.builtin.command"]["stdin"] == "{{ orchestrator_gateway_expected_manifest.stdout }}"


@pytest.mark.parametrize("enabled,tagged", [(False, False), ("false", True), (True, True)])
def test_console_cleanup_respects_enablement(tmp_path, enabled, tagged):
    binary = tmp_path / "vllm-top"
    binary.write_text("local build")
    literal = tmp_path / "$HOME-shadow"
    literal.write_text("literal binary")
    expanded = tmp_path / (str(Path.home()).lstrip("/") + "-shadow")
    expanded.parent.mkdir(parents=True, exist_ok=True)
    expanded.mkdir()
    (expanded / "marker").write_text("keep")
    other = tmp_path / "unmanaged"
    other.write_text("keep")
    directory = tmp_path / "unexpected directory"
    directory.mkdir()
    marker = directory / "private file"
    marker.write_text("preserve")
    link = tmp_path / "linked binary"
    link.symlink_to(other)
    checkout = tmp_path / ("source tree [old] $USER" if tagged else "source")
    checkout.mkdir()
    (checkout / "Cargo.toml").write_text("user source")
    archived = checkout.with_suffix(".superseded-0.6.0")
    play = tmp_path / "console.yml"
    play.write_text(yaml.safe_dump([{
        "hosts": "localhost", "connection": "local", "gather_facts": False, "become": False,
        "roles": ["vllm_top_console"],
        "vars": {
            "ansible_python_interpreter": sys.executable,
            "vllm_top_console_enabled": enabled,
            "vllm_top_console_shadow_paths": [str(binary), str(directory), str(link), str(literal)],
            "vllm_top_console_superseded_source": str(checkout),
        },
    }]))
    cmd = [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(play)]
    if tagged:
        cmd.extend(["--tags", "console_cleanup"])
    env = dict(os.environ, ANSIBLE_ROLES_PATH=str(ROOT / "roles"), ANSIBLE_NOCOLOR="1",
               ANSIBLE_CACHE_PLUGIN="memory", ANSIBLE_BECOME="false")
    for attempt in range(2):
        run = subprocess.run(cmd, cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30)
        assert run.returncode == 0, run.stdout + run.stderr
        if enabled is not True:
            assert (binary.exists(), checkout.exists(), archived.exists()) == (True, True, False)
        assert other.read_text() == "keep"
        assert marker.read_text() == "preserve"
        assert link.is_symlink() == (enabled is not True)
        assert literal.exists() == (enabled is not True)
        assert (expanded / "marker").read_text() == "keep"
        if enabled is True:
            assert not binary.exists()
            assert (archived / "Cargo.toml").read_text() == "user source"
            if not attempt:
                assert not checkout.exists()
                checkout.mkdir()
                (checkout / "Cargo.toml").write_text("replacement")
            else:
                assert (checkout / "Cargo.toml").read_text() == "replacement"
                assert not (archived / checkout.name).exists()
        else:
            assert binary.read_text() == "local build"
            assert (checkout / "Cargo.toml").read_text() == "user source"
        if attempt or enabled is not True:
            assert "changed=0" in run.stdout


@pytest.mark.parametrize("host", ["ai-5820-01", "ai-ms-s1-max-01"])
@pytest.mark.parametrize("changed", [
    "gateway-requirements.lock", "orchestrator_runtime/evidence.py",
    "orchestrator_runtime/runtime.py", "orchestrator_runtime/state.py",
    "orchestrator_runtime/clients.py", "orchestrator_runtime/admission.py",
    "orchestrator_runtime/stream_adapter.py", "orchestrator_runtime/cache.py",
    "orchestrator_runtime/telemetry.py", "orchestrator_runtime/circuit_breaker.py",
    "orchestrator_runtime/health.py", "orchestrator_runtime/capacity.py",
    "orchestrator_gateway/asgi.py", "orchestrator_gateway/responses.py",
])
def test_current_gateway_artifact_replay(tmp_path, host, changed):
    import json

    files = ROOT / "roles/orchestrator_gateway/files"
    helper = files / "gateway-artifact.py"
    lock = files / "gateway-requirements.lock"
    inventory = yaml.safe_load((ROOT / f"inventory/production/host_vars/{host}.yml").read_text())
    release = inventory["orchestrator_gateway_release_id"]
    stage = tmp_path / release
    expected = subprocess.check_output([sys.executable, helper, ROOT, lock], text=True)
    for relative in json.loads(expected):
        target = stage / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(lock if relative == lock.name else ROOT / relative, target)
    (stage / "RELEASE_ID").write_text(release + "\n")
    command = [sys.executable, helper, stage, stage / lock.name]
    staged_digest = subprocess.check_output([*command, "--digest"], text=True).strip()
    assert release.endswith("-sha256-" + staged_digest)
    subprocess.run([*command, "--verify-stage", release], input=expected, text=True, check=True)
    seal = stage / "ARTIFACT.json"
    seal.write_text(expected)
    for _ in range(2):
        subprocess.run([*command, "--preflight", release], input=expected, text=True, check=True)
        subprocess.run([*command, "--verify", seal], check=True)
        assert seal.read_text() == expected
    assert changed in json.loads(expected)
    with (stage / changed).open("a") as stream:
        stream.write("\n# drift\n")
    assert subprocess.check_output([*command, "--digest"], text=True).strip() != staged_digest
    result = subprocess.run([*command, "--preflight", release], input=expected, text=True, capture_output=True)
    assert result.returncode != 0 and "content conflicts" in result.stderr
    verification = subprocess.run([*command, "--verify", seal], text=True, capture_output=True)
    assert verification.returncode != 0 and "content verification failed" in verification.stderr
    assert seal.read_text() == expected


@pytest.mark.parametrize("entry", ["directory", "module", "gateway-requirements.lock", "RELEASE_ID", "ARTIFACT.json"])
def test_preflight_rejects_nonregular_files_before_reading(tmp_path, entry):
    helper = ROOT / "roles/orchestrator_gateway/files/gateway-artifact.py"
    module = tmp_path / "orchestrator_gateway"
    module.mkdir()
    if entry == "directory":
        (module / "app.py").mkdir()
    else:
        os.mkfifo(module / "app.py" if entry == "module" else tmp_path / entry)
    result = subprocess.run(
        [sys.executable, helper, tmp_path, tmp_path / "gateway-requirements.lock", "--preflight", "r1"],
        input='{"orchestrator_gateway/app.py":"digest"}', capture_output=True, text=True, timeout=2,
    )
    assert result.returncode != 0 and "regular file" in result.stderr


def test_interrupted_source_install_retries_under_same_identity(tmp_path):
    import json

    source = ROOT / "roles/orchestrator_gateway"
    tasks = yaml.safe_load((source / "tasks/main.yml").read_text())
    names = [
        "Build expected gateway content manifest on controller",
        "Check for a matching partial or sealed gateway release",
        "Create gateway source directories from the artifact manifest",
        "Install only gateway source files declared by the artifact manifest",
        "Record gateway release identity",
        "Install the gateway dependency lock",
        "Verify complete gateway content before sealing",
        "Write the expected staged artifact manifest",
        "Verify staged source and dependency lock before activation",
    ]
    selected = [task for task in tasks if task["name"] in names]
    assert [task["name"] for task in selected] == names
    role = tmp_path / "playbooks/roles/staging"
    (role / "tasks").mkdir(parents=True)
    (role / "files").mkdir()
    helper = role / "files/gateway-artifact.py"
    shutil.copyfile(source / "files" / helper.name, helper)
    lock = role / "files/gateway-requirements.lock"
    lock.write_text("dep==1\n")
    artifact = runpy.run_path(str(helper))
    for package in artifact["MODULES"]:
        (tmp_path / package).mkdir()
        (tmp_path / package / "app.py").write_text("version = 1\n")
    expected = artifact["manifest"](tmp_path, lock)
    release = "test-sha256-" + artifact["manifest_digest"](expected)
    stage = tmp_path / release
    stage.mkdir()
    for task in selected:
        task.pop("notify", None)
        for key in ("ansible.builtin.copy", "ansible.builtin.file"):
            if key in task:
                task[key].pop("owner")
                task[key].pop("group")
        if "ansible.builtin.command" in task:
            argv = task["ansible.builtin.command"]["argv"]
            if argv[1] == "/usr/local/libexec/aihost-gateway-artifact":
                argv[1] = str(helper)

    play = tmp_path / "playbooks/stage.yml"
    play.write_text(yaml.safe_dump([{
        "hosts": "localhost", "connection": "local", "gather_facts": False,
        "roles": ["staging"],
        "vars": {
            "ansible_python_interpreter": sys.executable,
            "orchestrator_gateway_enabled": True,
            "orchestrator_gateway_release_id": release,
            "orchestrator_gateway_release_dir": str(stage),
            "orchestrator_gateway_requirements_path": str(stage / lock.name),
        },
    }]))

    def replay(steps, *, failure=None):
        (role / "tasks/main.yml").write_text(yaml.safe_dump(steps))
        run = subprocess.run(
            [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(play)],
            cwd=tmp_path, capture_output=True, text=True, timeout=45,
            env=dict(os.environ, ANSIBLE_BECOME="false", ANSIBLE_NOCOLOR="1", ANSIBLE_CACHE_PLUGIN="memory"),
        )
        output = run.stdout + run.stderr
        if failure:
            assert run.returncode != 0 and failure in output, output
        else:
            assert run.returncode == 0, output
        return output

    replay(selected[:4] + [{"ansible.builtin.fail": {"msg": "interrupt after copy"}}],
           failure="interrupt after copy")
    module = stage / "orchestrator_gateway/app.py"
    seal = stage / "ARTIFACT.json"
    assert module.read_text() == "version = 1\n"
    assert not seal.exists() and not (stage / "RELEASE_ID").exists()
    replay(selected)
    assert (stage / "RELEASE_ID").read_text().strip() == release
    sealed = seal.read_bytes()
    assert json.loads(sealed) == expected
    assert "changed=0" in replay(selected)
    module.write_text("drift\n")
    replay(selected, failure="content conflicts")
    assert module.read_text() == "drift\n"
    assert seal.read_bytes() == sealed
