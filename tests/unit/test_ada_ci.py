"""Cold synthetic installation and fail-closed CI admission."""
import base64
import subprocess
import zipfile

import pytest
import yaml

from tests.unit.test_ada import bundle, digest, reapprove, wheel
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


def test_install_generation(tmp_path, bundle, monkeypatch):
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
    expected = ci.prepare(tmp_path, packet, pin, workspace)
    generation = tmp_path / "generation"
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
    (generation / "collections/shadow.py").touch()
    rejected(check, "generation changed", "CI_SEAL")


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
        assert not any("pip install" in step.get("run", "") for step in steps)
    step = yaml.safe_load((ada.ROOT / ".github/actions/ada-controller/action.yml").read_text())["runs"]["steps"][0]
    result = subprocess.run(["/bin/bash", "-c", step["run"]], env={"PATH": "/nonexistent", "ASSET": "", "PIN": "", "DIGEST": ""},
                            capture_output=True, text=True)
    assert result.returncode == 1 and "BLOCKED_UPSTREAM_SECURITY_INCIDENT" in result.stdout
