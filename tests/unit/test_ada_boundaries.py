"""Exercise the real verifier with independently signed synthetic evidence."""
import base64
import socket
import tarfile
from pathlib import Path

import pytest

from tools.ada import assurance as ada
from tools.ada.invariants import require
from tests.unit.test_ada import bundle, collection, digest, reapprove, verify


def rejects(call, reason, invariant):
    try:
        call()
    except ValueError as exc:
        if reason not in str(exc):
            raise AssertionError(f"Unexpected rejection: {exc}") from exc
    else:
        require(False, invariant)


def sign_approval(b):
    root, _, _, approval, _ = b
    import subprocess
    parent = root.parent
    (parent / "message").write_bytes(ada.canonical(approval))
    subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey",
                    parent / "test-only-private.pem", "-in", parent / "message",
                    "-out", parent / "signature"], check=True, capture_output=True)
    return (*b[:4], base64.b64encode((parent / "signature").read_bytes()).decode())


def replace_collection(b, **kwargs):
    root, manifest, policy, *_ = b
    item = manifest["lock"]["artifacts"][0]
    previous_digest = item["sha256"]
    path = collection(root / item["file"], **kwargs)
    item.update(size=path.stat().st_size, sha256=digest(path.read_bytes()))
    policy["unsigned_digests"] = [
        item["sha256"] if value == previous_digest else value
        for value in policy["unsigned_digests"]
    ]
    if item["sha256"] not in policy["unsigned_digests"]:
        policy["unsigned_digests"].append(item["sha256"])
    return reapprove(b)


@pytest.mark.parametrize("case", [
    "schema", "lock", "approval", "signature", "digest", "size", "identity",
    "transitive", "version", "source", "publisher", "publisher-key", "revoked", "revoked-key",
    "expiry", "path", "symlink", "hardlink", "count", "extra", "missing",
])
def test_verifier_boundary(bundle, case, monkeypatch):
    root, manifest, policy, approval, signature = bundle
    item = manifest["lock"]["artifacts"][0]
    invariant = "ADA_" + case.upper().replace("-", "_")
    reason = ""
    if case == "schema":
        manifest["lock"]["resolver"] = "x" * 16385
        b = reapprove(bundle)
        reason = "schema manifest"
    elif case == "lock":
        manifest["lock_sha256"] = "1" * 64
        approval["manifest_sha256"] = digest(ada.canonical(manifest))
        b = sign_approval(bundle)
        reason = "lock digest"
    elif case == "approval":
        approval["manifest_sha256"] = "1" * 64
        b = sign_approval(bundle)
        reason = "unapproved"
    elif case == "signature":
        b = (*bundle[:4], base64.b64encode(b"x" * 64).decode())
        reason = "signature"
    elif case == "digest":
        path = root / item["file"]
        data = bytearray(path.read_bytes())
        data[4] ^= 1  # Change gzip timestamp without corrupting the archive.
        path.write_bytes(data)
        b, reason = bundle, "digest"
    elif case == "size":
        item["size"] += 1
        b, reason = reapprove(bundle), "size"
    elif case == "identity":
        b = replace_collection(bundle, name="other")
        reason = "identity"
    elif case == "transitive":
        other = collection(root / "ada_test-other-1.0.0.tar.gz", name="other")
        other_item = dict(item, id="collection:ada_test.other", name="ada_test.other",
                          file=other.name, size=other.stat().st_size,
                          sha256=digest(other.read_bytes()), direct=True)
        manifest["lock"]["artifacts"].append(other_item)
        policy["unsigned_digests"].append(other_item["sha256"])
        b = replace_collection(bundle, dependencies={"ada_test.other": ">=1.0.0"})
        reason = "dependency metadata"
    elif case == "version":
        other = collection(root / "ada_test-other-1.0.0.tar.gz", name="other")
        other_item = dict(item, id="collection:ada_test.other", name="ada_test.other",
                          file=other.name, size=other.stat().st_size,
                          sha256=digest(other.read_bytes()), direct=False)
        manifest["lock"]["artifacts"].append(other_item)
        item["dependencies"] = [other_item["id"]]
        b = replace_collection(bundle, dependencies={"ada_test.other": ">=2.0.0"})
        policy["unsigned_digests"].append(other_item["sha256"])
        b = reapprove(b)
        reason = "dependency version"
    elif case == "source":
        item["source"] = "unapproved:source"
        b, reason = reapprove(bundle), "source"
    elif case in ("publisher", "publisher-key"):
        key = digest(policy["approval_key"].encode())
        if case == "publisher-key":
            import subprocess
            key = "1" * 64
            policy["publisher_keys"][key] = policy["approval_key"]
            parent = root.parent
            subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey",
                parent / "test-only-private.pem", "-in", root / item["file"],
                "-out", parent / "publisher-sig"], check=True, capture_output=True)
            sig = base64.b64encode((parent / "publisher-sig").read_bytes()).decode()
        else:
            sig = base64.b64encode(b"x" * 64).decode()
        item.update(authenticity="publisher-verified", publisher_key=key,
                    publisher_signature=sig)
        if case == "publisher":
            policy["publisher_keys"][key] = policy["approval_key"]
            reason = "signature"
        else:
            reason = "fingerprint"
        b = reapprove(bundle)
    elif case == "revoked":
        policy["revoked_artifacts"] = [item["sha256"]]
        b, reason = reapprove(bundle), "revoked artifact"
    elif case == "revoked-key":
        policy["revoked_keys"] = [approval["key_id"]]
        b, reason = reapprove(bundle), "revoked"
    elif case == "expiry":
        approval["expires"] = 1800000000
        b, reason = sign_approval(bundle), "expired"
    elif case in ("path", "symlink", "hardlink"):
        if case == "path":
            b = replace_collection(bundle, files_override={"../escape": b"x"})
            rejects(lambda: verify(b), "unsafe path", invariant)
            return
        member = tarfile.TarInfo("../escape" if case == "path" else "escape")
        if case != "path":
            member.type = tarfile.SYMTYPE if case == "symlink" else tarfile.LNKTYPE
            member.linkname = "../../escape"
        else:
            member.size = 1
        b, reason = replace_collection(bundle, extra=[member]), "unsafe"
    elif case == "count":
        monkeypatch.setattr(ada, "MAX_MEMBERS", 1)
        b, reason = bundle, "count"
    elif case == "extra":
        (root / "extra").write_bytes(b"x")
        b, reason = bundle, "unexpected"
    else:
        (root / item["file"]).unlink()
        b, reason = bundle, "missing"
    rejects(lambda: verify(b), reason, invariant)


def test_network_namespace(tmp_path):
    # A local listener proves the sandbox cannot reach the host network.
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port), 1) as client:
            accepted, _ = server.accept()
            accepted.close()
        code = f"""
import errno, socket
try:
    with socket.create_connection(('127.0.0.1', {port}), 1):
        print('CONNECTED')
except OSError as exc:
    if exc.errno != errno.EPERM:
        raise
    print('DENIED')
"""
        output = ada.sandbox(["/usr/bin/python3", "-I", "-c", code], tmp_path)
        require(output.strip() == b"DENIED", "ADA_NETWORK")


def test_stdin_isolation(tmp_path):
    import subprocess
    import sys
    left, right = socket.socketpair()
    try:
        code = """
import sys
from tools.ada.assurance import sandbox
sandbox(['/usr/bin/python3', '-I', '-c', 'import os; os.write(0, b"leak")'], sys.argv[1])
"""
        result = subprocess.run([sys.executable, "-c", code, str(tmp_path)], stdin=left,
                                capture_output=True, timeout=20, cwd=ada.ROOT)
        assert result.returncode == 0, result.stderr
        right.settimeout(0.2)
        try:
            received = right.recv(16)
        except TimeoutError:
            received = b""
        require(not received, "ADA_STDIN_ISOLATION")
    finally:
        left.close()
        right.close()


def test_cas_integrity(bundle):
    root, manifest, *_ = bundle
    item = manifest["lock"]["artifacts"][0]
    store = root.parent / "store"
    source = root / item["file"]
    data = source.read_bytes()
    source.write_bytes(b"x" * len(data))
    rejects(lambda: ada.publish(store, source, item), "digest", "ADA_CAS_DIGEST")
    assert not (store / "sha256" / item["sha256"]).exists()


def test_restore_revoked(bundle):
    root, manifest, policy, approval, signature = bundle
    store = root.parent / "store"
    ada.publish_bundle(root, manifest, policy, approval, signature, digest(ada.canonical(policy)), store)
    policy["revoked_artifacts"] = [manifest["lock"]["artifacts"][0]["sha256"]]
    b = reapprove(bundle)
    dest = root.parent / "restored"
    rejects(lambda: ada.restore_bundle(*b[1:], digest(ada.canonical(policy)), store, dest),
            "revoked", "ADA_RESTORE_REVOKED")
    assert not dest.exists()


def test_dirty_revision(tmp_path, monkeypatch):
    import subprocess
    def git(*args):
        subprocess.run(["git", "-C", tmp_path, *args], check=True, capture_output=True)
    git("init")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--allow-empty", "-m", "test")
    monkeypatch.setattr(ada, "ROOT", tmp_path)
    assert len(ada.source_revision()) == 40
    (tmp_path / "dirty").write_text("x")
    rejects(ada.source_revision, "dirty source", "ADA_SOURCE_REVISION")


def wheel_bundle(b):
    from tests.unit.test_ada import wheel
    root, manifest, policy, *_ = b
    item = manifest["lock"]["artifacts"][0]
    (root / item["file"]).unlink()
    path = wheel(root / "ansible_core-2.21.3-py3-none-any.whl")
    item.update(id="wheel:ansible-core", kind="wheel", name="ansible-core", version="2.21.3",
                file=path.name, size=path.stat().st_size, sha256=digest(path.read_bytes()), platform="current")
    policy["unsigned_digests"] = [item["sha256"]]
    return reapprove(b)


@pytest.mark.parametrize("case", ["partial", "installed", "venv", "missing-core"])
def test_install_boundary(bundle, monkeypatch, case):
    import json
    monkeypatch.setattr(ada, "verify_project_requirements", lambda manifest: None)
    root, manifest, policy, approval, signature = bundle
    if case != "missing-core":
        bundle = wheel_bundle(bundle)
        root, manifest, policy, approval, signature = bundle
    monkeypatch.setattr(ada, "source_revision", lambda: "a" * 40)
    def fake_sandbox(command, stage, **kwargs):
        args = list(map(str, command))
        if "venv" in args:
            (Path(args[-1]) / "bin").mkdir(parents=True)
            (Path(args[-1]) / "bin/ansible-galaxy").write_text("synthetic launcher")
        if "-c" in args:
            return json.dumps({} if case in ("installed", "missing-core") else {"ansible-core": "2.21.3"}).encode()
        if "check" in args and case == "partial":
            raise ValueError("injected installation failure")
        return b""
    monkeypatch.setattr(ada, "sandbox", fake_sandbox)
    monkeypatch.setattr(ada, "verify_installed_wheels", lambda *args: None)
    monkeypatch.setattr(ada, "verify_installed_collection", lambda *args: None)
    dest = root.parent / "generation"
    call = lambda: ada.install(root, manifest, policy, approval, signature,
                               digest(ada.canonical(policy)), dest, "custom-venv")
    if case == "venv":
        call()
        require((dest / "custom-venv/bin").is_dir(), "ADA_VENV")
    else:
        reason = {"partial": "injected", "installed": "installed wheel", "missing-core": "ansible-core"}[case]
        rejects(call, reason, "ADA_" + case.upper().replace("-", "_"))
        require(not dest.exists(), "ADA_PARTIAL_PUBLICATION")


def test_evidence_binding(bundle):
    _, manifest, policy, *_ = bundle
    pin = digest(ada.canonical(policy))
    evidence = {"schema_version": 1, "invocation_id": "00000000-0000-4000-8000-000000000001",
                "executed_at_unix": 1, "installed_python": {},
                "inventory": sorted(a["id"] + "@" + a["version"] for a in manifest["lock"]["artifacts"]),
                "source_revision": "a" * 40, "manifest_sha256": "1" * 64,
                "policy_sha256": pin,
                "inventory_sha256": digest(ada.canonical(manifest["lock"]["artifacts"]))}
    rejects(lambda: ada.verify_evidence(evidence, manifest, pin, "a" * 40),
            "evidence binding", "ADA_EVIDENCE_BINDING")


def test_existing_cas_cannot_be_replaced(bundle):
    root, manifest, *_ = bundle
    item = manifest["lock"]["artifacts"][0]
    store = root.parent / "store"
    target = ada.publish(store, root / item["file"], item)
    target.chmod(0o600)
    target.write_bytes(b"x" * item["size"])
    rejects(lambda: ada.publish(store, root / item["file"], item), "digest", "ADA_CAS_REPLACEMENT")
    assert target.read_bytes() == b"x" * item["size"]


def test_ambient_collection_shadow(bundle):
    import json
    import sys
    root, manifest, *_ = bundle
    stage = root.parent / "stage"
    stage.mkdir()
    shadow = stage / "shadow/ansible_collections/ada_test/sample"
    shadow.mkdir(parents=True)
    item = manifest["lock"]["artifacts"][0]
    with tarfile.open(root / item["file"], "r:gz") as archive:
        (shadow / "MANIFEST.json").write_bytes(archive.extractfile("MANIFEST.json").read())
    (stage / "ansible.cfg").write_text("[defaults]\ncollections_scan_sys_path = false\n")
    executable = Path(sys.executable).parent / "ansible-galaxy"
    env = ada.collection_environment(stage, stage / "collections")
    env["PYTHONPATH"] = str(stage / "shadow")
    output = ada.sandbox([executable, "collection", "list", "--format", "json"], stage,
                         env=env, readonly=[str(Path(sys.executable).parent.parent)])
    require("ada_test.sample" not in output.decode(), "ADA_AMBIENT_SHADOW")
    env["ANSIBLE_COLLECTIONS_SCAN_SYS_PATH"] = "true"
    positive = ada.sandbox([executable, "collection", "list", "--format", "json"], stage,
                           env=env, readonly=[str(Path(sys.executable).parent.parent)])
    assert "ada_test.sample" in json.dumps(json.loads(positive))


def test_project_closure(tmp_path):
    (tmp_path / "requirements.yml").write_text("collections:\n  - name: test.sample\n    version: 1.0.0\n")
    (tmp_path / "requirements.txt").write_text("# synthetic controller lock\n")
    (tmp_path / "requirements-quality.lock").write_text("# synthetic quality lock\n")
    manifest = {"lock": {"artifacts": []}}
    rejects(lambda: ada.verify_project_requirements(manifest, tmp_path),
            "declared collection", "ADA_PROJECT_CLOSURE")


def test_installed_wheel_tamper(tmp_path):
    import sys
    from tests.unit.test_ada import wheel
    path = wheel(tmp_path / "ansible_core-2.21.3-py3-none-any.whl")
    item = {"kind": "wheel", "id": "wheel:ansible-core"}
    venv = tmp_path / "venv"
    site = venv / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
    blobs = {item["id"]: path.read_bytes()}
    for name, data in ada.wheel_files(blobs[item["id"]]).items():
        target = site / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    ada.verify_installed_wheels([item], blobs, venv)
    (site / "ansible_core/__init__.py").write_text("tampered")
    rejects(lambda: ada.verify_installed_wheels([item], blobs, venv),
            "installed wheel contents", "ADA_WHEEL_CONTENTS")


def test_incident_guard(tmp_path):
    import subprocess
    import sys
    result = subprocess.run(["make", "bootstrap-tools", f"VENV_DIR={tmp_path / 'venv'}",
                             f"PYTHON_BIN={sys.executable}", "PIP=false", "ANSIBLE_GALAXY=false"],
                            capture_output=True, text=True,
                            cwd=ada.ROOT)
    require(result.returncode != 0 and not (tmp_path / "venv").exists()
            and "BLOCKED_UPSTREAM_SECURITY_INCIDENT" in result.stderr, "ADA_INCIDENT_GUARD")


def test_project_wheel_closure(tmp_path):
    (tmp_path / "requirements.yml").write_text("collections: []\n")
    (tmp_path / "requirements.txt").write_text("example==1.0 --hash=sha256:" + "a" * 64 + "\n")
    (tmp_path / "requirements-quality.lock").write_text("# empty\n")
    manifest = {"lock": {"artifacts": [{"id": "wheel:example", "version": "2.0", "sha256": "a" * 64}]}}
    rejects(lambda: ada.verify_project_requirements(manifest, tmp_path),
            "declared wheel", "ADA_PROJECT_WHEEL")
    manifest["lock"]["artifacts"][0]["version"] = "1.0"
    ada.verify_project_requirements(manifest, tmp_path)


def test_installed_wheel_version():
    artifacts = [{"kind": "wheel", "name": "example", "version": "1.0"}]
    ada.verify_wheel_versions({"example": "1.0"}, artifacts)
    rejects(lambda: ada.verify_wheel_versions({"example": "2.0"}, artifacts),
            "installed wheel mismatch", "ADA_INSTALLED")


def test_wheel_entrypoint_authority(tmp_path):
    import zipfile
    from tests.unit.test_ada import wheel
    path = wheel(tmp_path / "example-1.0-py3-none-any.whl", name="example", version="1.0")
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("example-1.0.dist-info/entry_points.txt",
                         "[console_scripts]\nansible-galaxy = example:main\n")
    rejects(lambda: ada.wheel_entrypoints(path.read_bytes(), {"name": "example"}),
            "unsafe wheel entry point", "ADA_ENTRYPOINT_AUTHORITY")


def test_import_ownership(tmp_path):
    import io
    import zipfile
    def payload(files):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            for name in files:
                archive.writestr(name, b"# synthetic")
        return output.getvalue()
    items = [{"id": "wheel:a", "kind": "wheel"}, {"id": "wheel:b", "kind": "wheel"}]
    blobs = {"wheel:a": payload(["example/__init__.py"]),
             "wheel:b": payload(["example/child.py"])}
    rejects(lambda: ada.verify_import_ownership(items, blobs), "foreign import namespace", "ADA_IMPORT_OWNER")


def test_bootstrap_namespace(tmp_path):
    import io
    import zipfile
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("pip/__init__.py", b"# synthetic")
    rejects(lambda: ada.verify_import_ownership([{"id": "wheel:example", "kind": "wheel"}],
            {"wheel:example": output.getvalue()}), "reserved bootstrap", "ADA_BOOTSTRAP_NAMESPACE")


def test_unexpected_installed_file(tmp_path):
    import sys
    venv = tmp_path / "venv"
    site = ada.site_directory(venv)
    site.mkdir(parents=True)
    baseline = ada.site_snapshot(venv)
    (site / "unexpected.py").write_text("pass")
    rejects(lambda: ada.verify_installed_wheels([], {}, venv, baseline),
            "unexpected installed file", "ADA_EXTRA_INSTALLED")


def test_compiled_import_collision():
    import io
    import zipfile
    def payload(name):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr(name, b"synthetic")
        return output.getvalue()
    items = [{"id": "wheel:a", "kind": "wheel"}, {"id": "wheel:b", "kind": "wheel"}]
    blobs = {"wheel:a": payload("namespace/example.py"),
             "wheel:b": payload("namespace/example.abi3.so")}
    rejects(lambda: ada.verify_module_names(items, blobs), "cross-owner import identity", "ADA_IMPORT_IDENTITY")


def test_installed_environment_readonly(tmp_path):
    venv = tmp_path / "venv"
    venv.mkdir()
    launcher = venv / "python"
    launcher.write_text("original")
    try:
        ada.sandbox_installed(["/usr/bin/python3", "-I", "-B", "-c",
                               f"from pathlib import Path; Path({str(launcher)!r}).write_text('changed')"],
                              tmp_path, venv)
    except ValueError as exc:
        assert "sandbox command failed" in str(exc)
    else:
        require(False, "ADA_VENV_READONLY")
    assert launcher.read_text() == "original"


def test_runtime_prefix_available(tmp_path, monkeypatch):
    import sys
    prefix = tmp_path / "hosted-runtime"
    prefix.mkdir()
    marker = prefix / "marker"
    marker.write_text("trusted runtime")
    stage = tmp_path / "stage"
    stage.mkdir()
    monkeypatch.setattr(sys, "base_prefix", str(prefix))
    try:
        output = ada.sandbox(["/usr/bin/python3", "-I", "-B", "-c",
                              f"from pathlib import Path; print(Path({str(marker)!r}).read_text())"], stage)
    except ValueError:
        require(False, "ADA_RUNTIME_PREFIX")
    else:
        require(output.strip() == b"trusted runtime", "ADA_RUNTIME_PREFIX")


def test_candidate_is_untrusted_and_deterministic(bundle):
    from tools.ada.candidate import build_candidate
    root, manifest, policy, approval, signature = bundle
    item = manifest["lock"]["artifacts"][0]
    descriptor = {k: v for k, v in item.items() if k not in ("size", "sha256", "dependencies")}
    first = build_candidate(root, [descriptor], "synthetic/1")
    second = build_candidate(root, [descriptor], "synthetic/1")
    assert ada.canonical(first) == ada.canonical(second)
    rejects(lambda: ada.verify_bundle(root, first, policy, approval, signature, digest(ada.canonical(policy))),
            "unapproved", "ADA_CANDIDATE_APPROVAL")


def entrypoint_payload(tmp_path, text):
    import zipfile
    from tests.unit.test_ada import wheel
    path = wheel(tmp_path / "example-1.0-py3-none-any.whl", name="example", version="1.0")
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("example-1.0.dist-info/entry_points.txt", text)
    return path.read_bytes()


@pytest.mark.parametrize("command, names", [("", set()), ("example = example:main", {"example"})])
def test_empty_gui_section(tmp_path, command, names):
    data = entrypoint_payload(tmp_path, f"[console_scripts]\n{command}\n\n[gui_scripts]\n\n")
    assert ada.wheel_entrypoints(data, {"name": "example"}) == names


def test_gui_execution(tmp_path):
    data = entrypoint_payload(tmp_path, "[gui_scripts]\nlaunch = example:main\n")
    rejects(lambda: ada.wheel_entrypoints(data, {"name": "example"}),
            "unsupported GUI scripts", "ADA_GUI_EXECUTION")


@pytest.mark.parametrize("text, reason", [
    ("[DEFAULT]\nlaunch = example:main\n[gui_scripts]\n", "unsupported GUI scripts"),
    ("[gui_scripts]\n;launch = example:main\n", "ambiguous entry point"),
    ("[console_scripts]\npip = example:main\n[gui_scripts]\n", "unsafe wheel entry point"),
    ("[console_scripts]\nexample = foreign:main\n[gui_scripts]\n", "foreign wheel entry point"),
])
def test_gui_section_cannot_hide_hooks(tmp_path, text, reason):
    data = entrypoint_payload(tmp_path, text)
    with pytest.raises(ValueError, match=reason):
        ada.wheel_entrypoints(data, {"name": "example"})


def test_gui_group_alias(tmp_path):
    data = entrypoint_payload(tmp_path, "[[gui_scripts]]\nlaunch = example:main\n")
    rejects(lambda: ada.wheel_entrypoints(data, {"name": "example"}),
            "ambiguous entry point group", "ADA_GUI_GROUP_ALIAS")


@pytest.mark.parametrize("text", [
    "[[console_scripts]]\npip = example:main\n",
    "[console_scripts]\n;launch = example:main\n",
    "[console_scripts]\nexample = example:main\n  pip = example:main\n",
    "[console_scripts]\nexample = example:main\nexample = example:other\n",
    "[gui_scripts]\n[gui_scripts]\n",
])
def test_ambiguous_entrypoints(tmp_path, text):
    data = entrypoint_payload(tmp_path, text)
    with pytest.raises(ValueError, match="ambiguous|malformed"):
        ada.wheel_entrypoints(data, {"name": "example"})


def test_gui_line_boundary(tmp_path):
    data = entrypoint_payload(tmp_path, "# metadata\u2028[gui_scripts]\u2028launch = example:main\n")
    rejects(lambda: ada.wheel_entrypoints(data, {"name": "example"}),
            "unsupported GUI scripts", "ADA_GUI_LINE_BOUNDARY")
