"""Cold synthetic installation and fail-closed CI admission."""
import base64
import subprocess
import zipfile

import pytest
import yaml

from tests.unit.test_ada import bundle, collection, digest, reapprove, wheel
from tools.ada import assurance as ada, ci
from tools.ada.invariants import require


def rejected(call, reason, marker):
    try:
        call()
    except ValueError as exc:
        assert reason in str(exc), str(exc)
    else:
        require(False, marker)


def archive(base, signed):
    root, manifest, policy, approval, signature = signed
    with zipfile.ZipFile(base / "packet.zip", "w") as out:
        for key, doc in zip(ci.DOCUMENTS, (manifest, policy, approval)):
            out.writestr(key, ada.canonical(doc))
        out.writestr("approval.sig", signature)
        for file in root.iterdir():
            out.write(file, "artifacts/" + file.name)
    return digest((base / "packet.zip").read_bytes()), digest(ada.canonical(policy))


def test_transport(tmp_path, bundle):
    packet, _ = archive(tmp_path, bundle)
    path = tmp_path / "packet.zip"
    ci.unpack(path, packet, tmp_path / "ok")
    rejected(lambda: ci.unpack(path, "f" * 64, tmp_path / "bad"), "CI packet digest", "CI_DIGEST")
    with zipfile.ZipFile(path, "w") as out:
        out.writestr("extra", b"unexpected")
    rejected(lambda: ci.unpack(path, digest(path.read_bytes()), tmp_path / "extra"),
             "CI packet path", "CI_PATH")
    with zipfile.ZipFile(path, "w") as out:
        out.writestr("../escaped", b"unsafe")
    with pytest.raises(ValueError, match="unsafe path"):
        ci.unpack(path, digest(path.read_bytes()), tmp_path / "unsafe")
    assert not (tmp_path / "escaped").exists()


def test_container_approval(tmp_path, bundle):
    from tools.ada import incident_guard
    bundle[1]["lock"]["resolver"] = ada.CI_RESOLVER
    packet, pin = archive(tmp_path, reapprove(bundle))
    proof = tmp_path / "proof"
    ci.unpack(tmp_path / "packet.zip", packet, proof)
    assert incident_guard.verify_image(proof, pin) == 0
    (proof / "approval.sig").write_bytes(base64.b64encode(bytes(64)))
    rejected(lambda: incident_guard.verify_image(proof, pin), "signature", "CI_IMAGE")


def test_install_generation(tmp_path, bundle, monkeypatch, request):
    root, manifest, policy, *_ = bundle
    for old in root.iterdir():
        old.unlink()
    path = wheel(root / "ansible_core-2.21.3-py3-none-any.whl")
    sha = digest(path.read_bytes())
    item = manifest["lock"]["artifacts"][0]
    item.update(id="wheel:ansible-core", kind="wheel", name="ansible-core", version="2.21.3",
                file=path.name, size=path.stat().st_size, sha256=sha, platform="current")
    policy["unsigned_digests"] = [sha]
    manifest["lock"]["resolver"] = ada.CI_RESOLVER
    packet, pin = archive(tmp_path, reapprove(bundle))
    workspace = tmp_path / "repo"
    workspace.mkdir()
    lock = workspace / "requirements-gateway-test.lock"
    lock.write_text(f"ansible-core==2.21.3 --hash=sha256:{sha}\n")
    (workspace / "tools/ada").mkdir(parents=True)
    (workspace / "tools/ada/controller-ci.lock").write_bytes(lock.read_bytes())
    (workspace / "requirements-quality.lock").touch()
    (workspace / "requirements.yml").write_text("collections: []")
    monkeypatch.setattr(ada, "source_revision", lambda: "fixture")
    generation = tmp_path / "generation"

    def allow_cleanup():
        if generation.is_dir():
            generation.chmod(0o700)
            for path in generation.rglob("*"):
                if not path.is_symlink() and path.is_dir():
                    path.chmod(0o700)

    request.addfinalizer(allow_cleanup)
    expected = ci.prepare(tmp_path, packet, pin, workspace)
    require(all(not (path.lstat().st_mode & 0o222)
                for path in (generation, *generation.rglob("*")) if not path.is_symlink()),
            "CI_READONLY")
    monkeypatch.setenv("ANSIBLE_COLLECTIONS_PATH", str(generation / "collections"))
    monkeypatch.setenv("ANSIBLE_COLLECTIONS_SCAN_SYS_PATH", "false")

    def check():
        ci.verify_generation(tmp_path, pin, expected, workspace)

    check()
    signature = tmp_path / "bundle/approval.sig"
    saved = signature.read_bytes()
    signature.write_bytes(base64.b64encode(bytes(64)))
    rejected(check, "signature verification", "CI_RECHECK")
    signature.write_bytes(saved)
    assert (workspace / ".venv/bin/ansible-galaxy").exists()
    monkeypatch.setenv("ANSIBLE_COLLECTIONS_SCAN_SYS_PATH", "true")
    rejected(check, "collection search", "CI_SEARCH")
    monkeypatch.setenv("ANSIBLE_COLLECTIONS_SCAN_SYS_PATH", "false")
    directory = generation / "collections"
    mode = directory.stat().st_mode
    directory.chmod(0o700)
    (directory / "shadow.py").touch()
    directory.chmod(mode)
    rejected(check, "collections/shadow.py", "CI_SEAL")


def test_fast_lock(tmp_path, bundle):
    bundle[1]["lock"]["resolver"] = ada.CI_RESOLVER
    signed = reapprove(bundle)
    packet, pin = archive(tmp_path, signed)
    ci.unpack(tmp_path / "packet.zip", packet, tmp_path / "bundle")
    (tmp_path / "requirements-gateway-test.lock").write_text("absent==1 --hash=sha256:" + "a" * 64)
    (tmp_path / "requirements-quality.lock").touch()
    (tmp_path / "requirements.yml").write_text("collections: []")
    (tmp_path / "tools/ada").mkdir(parents=True)
    (tmp_path / "tools/ada/controller-ci.lock").touch()
    rejected(lambda: ci.verify_ci(tmp_path / "bundle", pin, tmp_path), "missing declared wheel", "CI_FAST_LOCK")
    rejected(lambda: ada.verify_bundle(*signed, pin), "CI-only approval", "CI_SCOPE")


def test_workflow():
    for file, job in (("fast-gate", "fast"), ("quality", "quality")):
        data = yaml.safe_load((ada.ROOT / f".github/workflows/{file}.yml").read_text())
        steps = data["jobs"][job]["steps"]
        assert steps[1]["uses"] == "./.github/actions/ada-controller"
        assert steps[1]["with"] == {
            "asset": "${{ vars.ADA_CONTROLLER_ASSET_ID }}",
            "policy": "${{ vars.ADA_CONTROLLER_POLICY_SHA256 }}",
            "digest": "${{ vars.ADA_CONTROLLER_ZIP_SHA256 }}",
        }
        assert not any("pip install" in step.get("run", "") for step in steps)
    source = (ada.ROOT / ".github/actions/ada-controller/action.yml").read_text()
    assert "vars." not in source
    action = yaml.safe_load(source)
    assert set(action["inputs"]) == {"asset", "policy", "digest"}
    steps = action["runs"]["steps"]
    bootstrap = steps[0]["run"]
    assert "sysctl" not in bootstrap and "sudo /usr/bin/bwrap" not in bootstrap
    assert 'test "$RUNNER_ENVIRONMENT" = github-hosted' in bootstrap
    assert "apparmor_parser --add" in bootstrap
    assert "profile ada-bwrap /usr/bin/bwrap flags=(unconfined) {\n  userns,\n}" in bootstrap
    step, = [s for s in steps if "gh api" in s.get("run", "")]
    result = subprocess.run(["/bin/bash", "-c", step["run"]], env={"PATH": "/nonexistent", "ASSET": "", "PIN": "", "DIGEST": ""},
                            capture_output=True, text=True)
    assert result.returncode == 1 and "BLOCKED_UPSTREAM_SECURITY_INCIDENT" in result.stdout


def test_other_profile(tmp_path, bundle):
    from tools.ada import incident_guard
    packet, pin = archive(tmp_path, bundle)
    proof = tmp_path / "bundle"
    ci.unpack(tmp_path / "packet.zip", packet, proof)
    (tmp_path / "requirements-gateway-test.lock").touch()
    (tmp_path / "requirements-quality.lock").touch()
    (tmp_path / "requirements.yml").write_text("collections: []")
    (tmp_path / "tools/ada").mkdir(parents=True)
    (tmp_path / "tools/ada/controller-ci.lock").touch()
    rejected(lambda: ci.verify_ci(proof, pin, tmp_path), "not CI approval", "CI_HOST_SCOPE")
    rejected(lambda: incident_guard.verify_image(proof, pin), "not CI approval", "CI_IMAGE_SCOPE")


def test_runtime(tmp_path):
    artifacts = {"wheel:ansible-core": {"kind": "wheel", "version": "2.21.3"},
                 "collection:ada_test.sample": {"kind": "collection"}}

    def check(spec):
        payload = collection(tmp_path / "test.tar.gz", files_override={
            "meta/runtime.yml": f"requires_ansible: '{spec}'".encode()}).read_bytes()
        ada.inspect_collection(payload, "ada_test.sample", "1.0.0")
        ci.verify_runtimes({"collection:ada_test.sample": payload}, artifacts)

    check(">=2.18")
    assert "ansible-core=2.20.1" in (ada.ROOT / "tests/integration/Dockerfile.resolute").read_text()
    rejected(lambda: check("!=2.20.1"), "incompatible collection runtime", "CI_RUNTIME")
    rejected(lambda: check("<2.21"), "incompatible collection runtime", "CI_RUNTIME")


def test_selected_ci_lock_covers_repository_inputs():
    from packaging.utils import canonicalize_name

    artifacts = {}
    for line in (ada.ROOT / "tools/ada/controller-ci.lock").read_text().splitlines():
        name, value = line.split("==")
        version, sha = value.split(" --hash=sha256:")
        key = "wheel:" + canonicalize_name(name)
        assert key not in artifacts and ada.valid_hash(sha)
        artifacts[key] = {"version": version, "sha256": sha}
    ada.verify_pins(artifacts, ada.ROOT, ("requirements-gateway-test.lock", "requirements-quality.lock"))
    for line in (ada.ROOT / "requirements.in").read_text().splitlines():
        if line and not line.startswith("#"):
            name, version = line.split("==")
            assert artifacts["wheel:" + canonicalize_name(name)]["version"] == version


def test_noble_controller(monkeypatch):
    from tests.integration import baseline_container_harness as harness
    monkeypatch.setenv("ANSIBLE_COLLECTIONS_PATH", "/sealed/collections")
    instance = object.__new__(harness.DockerBaselineHarness)
    instance.container_name = "test"
    instance.remaining_seconds = lambda: 30
    calls = []

    def record(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "localhost : changed=0", "")

    instance.run = record
    for release in ("noble", "resolute"):
        instance.release = release
        instance.release_config = harness.RELEASE_CONFIGS[release]
        instance.start_container()
        instance.run_playbook("test.yml", {})
        start, play = calls[-2:]
        mount = "type=bind,src=/sealed/venv,dst=/ada-controller,readonly"
        require((mount in start) == (release == "noble"), "CI_NOBLE_MOUNT")
        expected = (["/ada-controller/bin/python", "-IB", "/ada-controller/bin/ansible-playbook"]
                    if release == "noble" else ["/usr/bin/ansible-playbook"])
        require(play[play.index("PYTHONDONTWRITEBYTECODE=1") + 1:play.index("-i")] == expected,
                "CI_NOBLE_CORE")


def test_mount(tmp_path):
    action = yaml.safe_load((ada.ROOT / ".github/actions/ada-controller/action.yml").read_text())
    script = action["runs"]["steps"][-1]["run"]
    generation = tmp_path / "ada/generation"
    generation.mkdir(parents=True)
    # Simulate a successful remount command whose reported flags lack ro.
    prelude = """
    sudo() { echo "$@"; }
    findmnt() { echo "$FLAGS"; }
    """
    def run(flags):
        return subprocess.run(["/bin/bash", "-c", prelude + script], capture_output=True, text=True,
                              env={"RUNNER_TEMP": str(tmp_path), "RUNNER_ENVIRONMENT": "github-hosted",
                                   "FLAGS": flags, "PATH": "/usr/bin:/bin"})

    ok = run("ro,nosuid,nodev,relatime")
    assert ok.returncode == 0, ok.stderr
    assert ok.stdout.splitlines() == [
        f"mount --bind {generation} {generation}",
        f"mount -o remount,bind,ro,nosuid,nodev {generation}",
    ]
    bad = run("rw,nosuid,nodev,relatime")
    assert bad.stdout == ok.stdout and not bad.stderr
    require(bad.returncode == 1, "CI_MOUNT")
