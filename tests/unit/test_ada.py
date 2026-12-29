"""Behavioral tests for the production ADA verifier and installer."""
import base64
import hashlib
import json
import subprocess
import tarfile
import io
from pathlib import Path

import pytest

from tools.ada import assurance as ada


def dump(path, value):
    path.write_bytes(ada.canonical(value))
    return path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def collection(path, name="sample", version="1.0.0", dependencies=None, extra=(), files_override=None):
    files = files_override or {"README.md": b"synthetic fixture\n"}
    entries = [{"name": n, "ftype": "file", "chksum_type": "sha256",
                "chksum_sha256": digest(v), "format": 1} for n, v in files.items()]
    files_json = ada.canonical({"files": entries, "format": 1})
    manifest = {"collection_info": {"namespace": "ada_test", "name": name,
        "version": version, "dependencies": dependencies or {}, "license": ["MIT"]},
        "file_manifest_file": {"name": "FILES.json", "ftype": "file",
         "chksum_type": "sha256", "chksum_sha256": digest(files_json), "format": 1},
        "format": 1}
    with tarfile.open(path, "w:gz") as archive:
        for n, data in {**files, "FILES.json": files_json, "MANIFEST.json": ada.canonical(manifest)}.items():
            member = tarfile.TarInfo(n)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
        for member in extra:
            archive.addfile(member, io.BytesIO(b"x") if member.isfile() else None)
    return path


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    # Synthetic bundles do not represent the repository's controller closure.
    monkeypatch.setattr(ada, "verify_project_requirements", lambda manifest: None)
    root = tmp_path / "artifacts"
    root.mkdir()
    artifact = collection(root / "ada_test-sample-1.0.0.tar.gz")
    private = tmp_path / "test-only-private.pem"
    public = tmp_path / "test-only-public.pem"
    subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", private], check=True,
                   capture_output=True)
    subprocess.run(["openssl", "pkey", "-in", private, "-pubout", "-out", public], check=True,
                   capture_output=True)
    item = {"id": "collection:ada_test.sample", "kind": "collection", "name": "ada_test.sample",
            "version": "1.0.0", "file": artifact.name, "size": artifact.stat().st_size,
            "sha256": digest(artifact.read_bytes()), "source": "test:synthetic",
            "dependencies": [], "direct": True, "license": "MIT", "authenticity": "reviewed-unsigned",
            "platform": "any", "provenance": "synthetic-test"}
    lock = {"schema_version": 1, "resolver": "ada-test/1", "artifacts": [item]}
    manifest = {"schema_version": 1, "lock": lock, "lock_sha256": digest(ada.canonical(lock))}
    policy = {"schema_version": 1, "epoch": 1, "approval_key": public.read_text(),
              "allowed_sources": ["test:synthetic"], "unsigned_digests": [item["sha256"]],
              "revoked_artifacts": [], "revoked_keys": [], "publisher_keys": {}}
    approval = {"schema_version": 1, "policy_sha256": digest(ada.canonical(policy)),
                "manifest_sha256": digest(ada.canonical(manifest)), "epoch": 1,
                "expires": 4102444800, "key_id": digest(public.read_bytes())}
    msg = tmp_path / "message"
    msg.write_bytes(ada.canonical(approval))
    sig = tmp_path / "sig"
    subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", private,
                    "-in", msg, "-out", sig], check=True, capture_output=True)
    return root, manifest, policy, approval, base64.b64encode(sig.read_bytes()).decode()


def verify(b, **kw):
    root, manifest, policy, approval, signature = b
    return ada.verify_bundle(root, manifest, policy, approval, signature,
                             kw.get("policy_pin", digest(ada.canonical(policy))),
                             now=kw.get("now", 1800000000))


def test_approved_bundle_and_storage(bundle):
    root, manifest, *_ = bundle
    assert verify(bundle) == digest(ada.canonical(manifest))
    store = root / "store"
    item = manifest["lock"]["artifacts"][0]
    target = ada.publish(store, root / item["file"], item)
    assert target.read_bytes() == (root / item["file"]).read_bytes()
    assert ada.publish(store, root / item["file"], item) == target
    target.chmod(0o644)
    target.write_bytes(b"x" * item["size"])
    with pytest.raises(ValueError, match="digest"):
        ada.publish(store, root / item["file"], item)


@pytest.mark.parametrize("change,reason", [
    ("pin", "policy"), ("expiry", "expired"), ("signature", "signature"),
    ("revoked", "revoked"), ("source", "source"), ("size", "size"),
    ("digest", "digest"), ("missing", "missing"), ("extra", "unexpected"),
    ("dependency", "dependency"), ("duplicate", "duplicate"),
])
def test_rejections(bundle, change, reason):
    root, manifest, policy, approval, signature = bundle
    if change == "pin":
        with pytest.raises(ValueError, match=reason):
            verify(bundle, policy_pin="0" * 64)
        return
    if change == "expiry":
        with pytest.raises(ValueError, match=reason):
            verify(bundle, now=4102444800)
        return
    if change == "signature":
        with pytest.raises(ValueError, match=reason):
            verify((*bundle[:4], base64.b64encode(b"x" * 64).decode()))
        return
    item = manifest["lock"]["artifacts"][0]
    if change == "revoked":
        policy["revoked_artifacts"].append(item["sha256"])
    elif change == "source":
        item["source"] = "evil:source"
    elif change == "size":
        item["size"] += 1
    elif change == "digest":
        (root / item["file"]).write_bytes(b"x" * item["size"])
    elif change == "missing":
        (root / item["file"]).unlink()
    elif change == "extra":
        (root / "other.tar.gz").write_bytes(b"x")
    elif change == "dependency":
        item["dependencies"].append("collection:missing.dep")
    elif change == "duplicate":
        manifest["lock"]["artifacts"].append(item.copy())
    manifest["lock_sha256"] = digest(ada.canonical(manifest["lock"]))
    # Validate inventory semantics before authorization, without approving the changed bytes.
    with pytest.raises(ValueError, match=reason):
        ada.validate_inventory(root, manifest, policy)


@pytest.mark.parametrize("name,kind", [("../escape", tarfile.REGTYPE), ("/escape", tarfile.REGTYPE),
    ("link", tarfile.SYMTYPE), ("hard", tarfile.LNKTYPE), ("fifo", tarfile.FIFOTYPE)])
def test_archive_rejects_escape(tmp_path, name, kind):
    member = tarfile.TarInfo(name)
    member.type = kind
    member.linkname = "../../escape"
    if kind == tarfile.REGTYPE:
        member.size = 1
    path = collection(tmp_path / "bad.tar.gz", extra=[member])
    with pytest.raises(ValueError):
        ada.inspect_collection(path.read_bytes(), "ada_test.sample", "1.0.0")


def test_duplicate_json_and_invalid_schema():
    with pytest.raises(ValueError, match="duplicate"):
        ada.decode(b'{"a":1,"a":2}')
    with pytest.raises(ValueError):
        ada.validate_manifest({"schema_version": 999})


def test_network_denial_and_failure_preserve_active(tmp_path):
    marker = tmp_path / "active"
    marker.write_text("previous")
    with pytest.raises(ValueError):
        ada.sandbox(["/usr/bin/python3", "-c",
                     "import socket; socket.create_connection(('127.0.0.1',1),1)"], tmp_path)
    with pytest.raises(ValueError):
        ada.sandbox(["/usr/bin/python3", "-c", "raise SystemExit(1)"], tmp_path)
    assert marker.read_text() == "previous"


def reapprove(bundle):
    root, manifest, policy, approval, _ = bundle
    manifest["lock_sha256"] = digest(ada.canonical(manifest["lock"]))
    approval.update(policy_sha256=digest(ada.canonical(policy)),
                    manifest_sha256=digest(ada.canonical(manifest)),
                    epoch=policy["epoch"])
    parent = root.parent
    (parent / "message").write_bytes(ada.canonical(approval))
    subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey",
                    parent / "test-only-private.pem", "-in", parent / "message",
                    "-out", parent / "signature"], check=True, capture_output=True)
    return root, manifest, policy, approval, base64.b64encode((parent / "signature").read_bytes()).decode()


def test_revocation_and_stale_policy_cannot_be_replayed(bundle):
    root, manifest, policy, approval, signature = bundle
    old_pin = digest(ada.canonical(policy))
    policy["epoch"] += 1
    policy["revoked_artifacts"].append(manifest["lock"]["artifacts"][0]["sha256"])
    with pytest.raises(ValueError, match="policy"):
        verify(bundle, policy_pin=old_pin)
    renewed = reapprove(bundle)
    with pytest.raises(ValueError, match="revoked"):
        verify(renewed)


def test_untrusted_and_revoked_publisher(bundle):
    _, manifest, policy, _, _ = bundle
    item = manifest["lock"]["artifacts"][0]
    item.update(authenticity="publisher-verified", publisher_key="1" * 64, publisher_signature="eA==")
    with pytest.raises(ValueError, match="untrusted"):
        verify(reapprove(bundle))
    public = policy["approval_key"]
    key = digest(public.encode())
    policy["publisher_keys"][key] = public
    policy["revoked_keys"].append(key)
    item["publisher_key"] = key
    with pytest.raises(ValueError, match="revoked"):
        verify(reapprove(bundle))


def test_sandbox_positive_and_host_write_denied(tmp_path):
    writable = tmp_path / "stage"
    writable.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("unchanged")
    output = ada.sandbox(["/usr/bin/python3", "-I", "-c",
        "from pathlib import Path; Path('ok').write_text('ok'); print('ready')"], writable)
    assert output.strip() == b"ready"
    with pytest.raises(ValueError, match="sandbox command failed"):
        ada.sandbox(["/usr/bin/python3", "-I", "-c",
            f"from pathlib import Path; Path({str(outside)!r}).write_text('bad')"], writable)
    assert outside.read_text() == "unchanged"


def test_real_ansible_offline_collection_install(bundle):
    import sys
    root, manifest, policy, approval, signature = bundle
    assert verify(bundle)
    stage = root.parent / "stage"
    stage.mkdir()
    artifact = manifest["lock"]["artifacts"][0]
    (stage / artifact["file"]).write_bytes(ada.artifact_bytes(root / artifact["file"], artifact))
    (stage / "ansible.cfg").write_text("[defaults]\ncollections_scan_sys_path = false\n")
    # The test uses the already-installed, trusted test interpreter only.
    env = {"ANSIBLE_CONFIG": str(stage / "ansible.cfg"),
           "ANSIBLE_COLLECTIONS_PATH": str(stage / "collections"),
           "ANSIBLE_COLLECTIONS_SCAN_SYS_PATH": "false"}
    ada.sandbox([sys.executable, "-I", "-B", "-c",
        "from ansible.cli.galaxy import main; import sys; sys.exit(main())",
        "collection", "install", "--offline", "--no-deps", "-p",
        stage / "collections", stage / artifact["file"]], stage, env=env,
        readonly=[str(Path(sys.executable).parent.parent)])
    installed = stage / "collections/ansible_collections/ada_test/sample/MANIFEST.json"
    assert ada.decode(installed.read_bytes())["collection_info"]["version"] == "1.0.0"
    ada.verify_installed_collection(ada.artifact_bytes(root / artifact["file"], artifact),
                                    artifact, stage / "collections")


def test_concurrent_cas_and_symlink_rejection(bundle):
    from concurrent.futures import ThreadPoolExecutor
    root, manifest, *_ = bundle
    item = manifest["lock"]["artifacts"][0]
    store = root.parent / "cas"
    with ThreadPoolExecutor(max_workers=4) as pool:
        targets = list(pool.map(lambda _: ada.publish(store, root / item["file"], item), range(8)))
    assert len(set(targets)) == 1
    link = root.parent / "link"
    link.symlink_to(root / item["file"])
    with pytest.raises(OSError):
        ada.publish(store, link, item)


def wheel(path, name="ansible-core", version="2.21.3", requires=()):
    import csv
    import zipfile
    normalized = name.replace("-", "_")
    info = f"{normalized}-{version}.dist-info"
    files = {
        f"{normalized}/__init__.py": b"# synthetic test package\n",
        f"{info}/METADATA": (f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n" +
                            "".join(f"Requires-Dist: {r}\n" for r in requires)).encode(),
        f"{info}/WHEEL": b"Wheel-Version: 1.0\nGenerator: ada-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    if name == "ansible-core":
        files[f"{normalized}/__init__.py"] = b"def main():\n    print('synthetic launcher')\n"
        files[f"{info}/entry_points.txt"] = b"[console_scripts]\nansible-galaxy = ansible_core:main\n"
    records = io.StringIO()
    writer = csv.writer(records, lineterminator="\n")
    for key, value in files.items():
        code = base64.urlsafe_b64encode(hashlib.sha256(value).digest()).rstrip(b"=").decode()
        writer.writerow([key, "sha256=" + code, len(value)])
    writer.writerow([f"{info}/RECORD", "", ""])
    files[f"{info}/RECORD"] = records.getvalue().encode()
    with zipfile.ZipFile(path, "w") as archive:
        for key, value in files.items():
            archive.writestr(key, value)
    return path


def test_full_offline_install_and_atomic_failure(bundle, monkeypatch):
    monkeypatch.setattr(ada, "verify_project_requirements", lambda manifest: None)
    root, manifest, policy, approval, signature = bundle
    old = root / manifest["lock"]["artifacts"][0]["file"]
    old.unlink()
    path = wheel(root / "ansible_core-2.21.3-py3-none-any.whl")
    item = {"id": "wheel:ansible-core", "kind": "wheel", "name": "ansible-core",
            "version": "2.21.3", "file": path.name, "size": path.stat().st_size,
            "sha256": digest(path.read_bytes()), "source": "test:synthetic",
            "dependencies": [], "direct": True, "license": "MIT",
            "authenticity": "reviewed-unsigned", "platform": "current", "provenance": "synthetic-test"}
    manifest["lock"]["artifacts"] = [item]
    policy["unsigned_digests"] = [item["sha256"]]
    bundle = reapprove(bundle)
    root, manifest, policy, approval, signature = bundle
    monkeypatch.setattr(ada, "source_revision", lambda: "test-only-source")
    destination = root.parent / "generation"
    evidence = ada.install(root, manifest, policy, approval, signature,
                           digest(ada.canonical(policy)), destination, "custom-venv")
    assert (destination / "custom-venv/bin/python").exists()
    assert evidence["source_revision"] == "test-only-source"
    assert ada.decode((destination / "installation-evidence.json").read_bytes()) == evidence
    with pytest.raises(ValueError, match="destination exists"):
        ada.install(root, manifest, policy, approval, signature,
                    digest(ada.canonical(policy)), destination, "custom-venv")
    assert not list(root.parent.glob(".ada-stage-*"))


def test_missing_wheel_dependency_is_rejected(bundle):
    root, manifest, policy, *_ = bundle
    (root / manifest["lock"]["artifacts"][0]["file"]).unlink()
    path = wheel(root / "ansible_core-2.21.3-py3-none-any.whl", requires=["missing-package>=1"])
    item = manifest["lock"]["artifacts"][0]
    item.update(id="wheel:ansible-core", kind="wheel", name="ansible-core", version="2.21.3",
                file=path.name, size=path.stat().st_size, sha256=digest(path.read_bytes()), platform="current")
    policy["unsigned_digests"] = [item["sha256"]]
    with pytest.raises(ValueError, match="dependency"):
        verify(reapprove(bundle))


def test_failed_install_leaves_no_generation(bundle, monkeypatch):
    root, manifest, policy, approval, signature = bundle
    # A missing controller wheel must fail before any staging or activation.
    monkeypatch.setattr(ada, "source_revision", lambda: "test-only-source")
    destination = root.parent / "generation"
    with pytest.raises(ValueError, match="ansible-core"):
        ada.install(root, manifest, policy, approval, signature,
                    digest(ada.canonical(policy)), destination)
    assert not destination.exists()
    assert not list(root.parent.glob(".ada-stage-*"))
