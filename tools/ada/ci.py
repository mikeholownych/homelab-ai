"""Consume an independently pinned release asset. Never resolve or fetch packages."""
import hashlib
import io
import os
from pathlib import Path
import stat
import tarfile
import zipfile

from . import assurance as ada

DOCUMENTS = ("manifest.json", "policy.json", "approval.json", "approval.sig")
MAX_PACKET = 512 * 1024 * 1024


def unpack(packet, pin, directory):
    data = ada.bounded_read(packet, MAX_PACKET)
    ada.check(ada.valid_hash(pin) and ada.digest(data) == pin, "CI packet digest")
    directory.mkdir(mode=0o700)
    (directory / "artifacts").mkdir()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = archive.infolist()
        ada.check(len(files) <= 4096 and sum(f.file_size for f in files) <= MAX_PACKET,
                  "CI packet size")
        for item in files:
            name = ada.safe_path(item.orig_filename)
            ada.check(name in DOCUMENTS or (name.startswith("artifacts/") and name.count("/") == 1),
                      "CI packet path")
            ada.check(stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG), "CI file type")
            limit = ada.MAX_ARTIFACT if name.startswith("artifacts/") else 8 * 1024 * 1024
            ada.check(item.file_size <= limit, "CI member size")
            with (directory / name).open("xb") as output:
                output.write(archive.read(item))


def envelope(directory):
    docs = [ada.decode(ada.bounded_read(directory / name, 8 * 1024 * 1024))
            for name in DOCUMENTS[:3]]
    signature = ada.bounded_read(directory / "approval.sig", 1024).decode("ascii").strip()
    return (*docs, signature)


def _entries(directory):
    """Bind launchers, collection namespace, installed payloads and evidence across steps."""
    ada.check(directory.resolve(strict=True) == directory, "generation path")
    entries = {}
    for path in directory.rglob("*"):
        name = path.relative_to(directory).as_posix()
        if path.is_symlink():
            value = ["link", os.readlink(path)]
        elif path.is_dir():
            value = ["directory"]
        else:
            value = ["file", ada.digest(ada.bounded_read(path, ada.MAX_EXTRACTED))]
        entries[name] = [path.lstat().st_mode, *value]
    return entries


def seal(directory):
    return hashlib.sha256(ada.canonical(_entries(directory))).hexdigest()


def verify_runtimes(blobs, artifacts):
    """Read only already authenticated and structurally inspected archives."""
    import yaml
    from packaging.specifiers import SpecifierSet

    for key, item in artifacts.items():
        if item["kind"] != "collection":
            continue
        with tarfile.open(fileobj=io.BytesIO(blobs[key]), mode="r:gz") as archive:
            if "meta/runtime.yml" not in archive.getnames():
                continue
            runtime = archive.getmember("meta/runtime.yml")
            ada.check(runtime.isfile() and runtime.size <= 1024 * 1024, "collection runtime size")
            metadata = yaml.safe_load(archive.extractfile(runtime))
        ada.check(isinstance(metadata, dict), "collection runtime metadata")
        if "requires_ansible" in metadata:
            supported = SpecifierSet(metadata["requires_ansible"])
            # Noble uses the sealed controller, Resolute uses its distro Core.
            versions = (artifacts["wheel:ansible-core"]["version"], "2.20.1")
            ada.check(all(version in supported for version in versions), "incompatible collection runtime")


def verify_ci(bundle, policy_pin, workspace):
    manifest, policy, approval, signature = envelope(bundle)
    blobs = ada.verify_authenticated(bundle / "artifacts", manifest, policy, approval, signature, policy_pin)
    ada.check(manifest["lock"]["resolver"] == ada.CI_RESOLVER, "not CI approval")
    artifacts = {item["id"]: item for item in manifest["lock"]["artifacts"]}
    ada.verify_collections(artifacts, workspace)
    declared = ada.verify_pins(artifacts, workspace, ("tools/ada/controller-ci.lock",))
    ada.verify_pins(artifacts, workspace, ("requirements-gateway-test.lock", "requirements-quality.lock"))
    ada.check(declared == {k for k in artifacts if k.startswith("wheel:")}, "CI wheel closure")
    verify_runtimes(blobs, artifacts)
    return manifest, blobs


def verify_generation(base, policy_pin, expected, workspace):
    bundle = base / "bundle"
    generation = base / "generation"
    manifest, _ = verify_ci(bundle, policy_pin, workspace)
    evidence = ada.decode(ada.bounded_read(generation / "installation-evidence.json", 8 * 1024 * 1024))
    ada.verify_evidence(evidence, manifest, policy_pin, ada.source_revision())
    if not (seal(generation) == expected):
        # Diagnostic only. Never use the sidecar as authority for admission.
        raw = ada.bounded_read(base / "entries.json", 8 * 1024 * 1024)
        ada.check(ada.digest(raw) == expected, "CI generation changed (invalid diagnostic index)")
        before = ada.decode(raw)
        after = _entries(generation)
        changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        raise ValueError(f"CI generation changed ({len(changed)} entries): {ascii(changed[:3])[:400]}")
    ada.check((workspace / ".venv").resolve(strict=True) == generation / "venv", "CI interpreter")
    ada.check(os.environ.get("ANSIBLE_COLLECTIONS_PATH") == str(generation / "collections")
              and os.environ.get("ANSIBLE_COLLECTIONS_SCAN_SYS_PATH") == "false", "CI collection search")


def prepare(base, packet_pin, policy_pin, workspace):
    bundle = base / "bundle"
    unpack(base / "packet.zip", packet_pin, bundle)
    revision = ada.source_revision()
    manifest, blobs = verify_ci(bundle, policy_pin, workspace)
    generation = base / "generation"
    ada._install_verified(blobs, manifest, policy_pin, generation, "venv", revision)
    proof = workspace / ".ada-ci-proof"
    proof.mkdir(mode=0o700)
    for name in DOCUMENTS:
        (proof / name).write_bytes(ada.bounded_read(bundle / name, 8 * 1024 * 1024))
    (workspace / ".venv").symlink_to(generation / "venv", target_is_directory=True)
    # Isolated Python children can ignore PYTHONDONTWRITEBYTECODE. Prevent
    # incidental writes before hashing modes and contents. The seal remains
    # mandatory because the owner can still change permissions.
    for path in generation.rglob("*"):
        mode = path.lstat().st_mode
        if not stat.S_ISLNK(mode):
            path.chmod(stat.S_IMODE(mode) & ~0o222)
    generation.chmod(0o500)
    index = ada.canonical(_entries(generation))
    with (base / "entries.json").open("xb") as output:
        output.write(index)
    return ada.digest(index)


if __name__ == "__main__":
    base = Path(os.environ["RUNNER_TEMP"]) / "ada"
    pin = os.environ["ADA_POLICY_PIN"]
    result = prepare(base, os.environ["ADA_PACKET_SHA256"], pin, ada.ROOT)
    with open(os.environ["GITHUB_ENV"], "a") as output:
        print(f"ADA_CI_SEAL={result}", f"ADA_POLICY_PIN={pin}",
              f"ANSIBLE_COLLECTIONS_PATH={base}/generation/collections",
              "ANSIBLE_COLLECTIONS_SCAN_SYS_PATH=false", "PYTHONDONTWRITEBYTECODE=1",
              "PIP_NO_INDEX=1", "PIP_NO_CACHE_DIR=1", "PYTHON_BIN=/usr/bin/python3",
              sep="\n", file=output)
    with open(os.environ["GITHUB_PATH"], "a") as output:
        print(base / "generation/venv/bin", file=output)
