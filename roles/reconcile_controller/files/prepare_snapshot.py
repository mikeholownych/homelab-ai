"""Build a pinned controller checkout in its final location before publishing it."""
import ctypes
from contextlib import contextmanager
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import tomllib


def public_cas(source: Path, hosts: list[str]) -> dict[str, bytes]:
    """Read only public CA files, including peers outside this deployment's limit."""
    if not isinstance(hosts, list) or not hosts:
        raise ValueError("Expected gateway CA hosts")
    certs = {}
    for host in hosts:
        if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", host):
            raise ValueError("Invalid gateway CA host")
        name = f"evidence/{host}/gateway-ca.crt"
        path = source / name
        if path.resolve() != source.resolve() / name or not path.is_file():
            raise ValueError(f"Expected regular public CA for {host}")
        data = path.read_bytes()
        if not re.fullmatch(rb"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----\s*", data):
            raise ValueError(f"Expected one public certificate for {host}")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=data.decode("ascii"))
        if context.cert_store_stats()["x509_ca"] != 1:
            raise ValueError(f"Expected a CA certificate for {host}")
        certs[name] = data
    return certs


def readiness_record(root: Path, revision: str, certs: dict[str, bytes]) -> str:
    """Bind the checkout to generated executables ignored by Git."""
    tools = {}
    for name in (".venv/bin/ansible-playbook", "vllm-top/target/release/vllm-top"):
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("Expected a regular controller executable")
        with path.open("rb") as stream:
            tools[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    for name, data in certs.items():
        path = root / name
        if path.resolve() != root / name or not path.is_file() or path.read_bytes() != data:
            raise ValueError("Gateway CA mismatch")
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in certs.items()}
    return json.dumps({"revision": revision, "tools": tools, "gateway_cas": hashes}, sort_keys=True)


def validate(root: Path, revision: str) -> None:
    def output(*argv: str) -> str:
        return subprocess.check_output(argv, cwd=root, text=True).strip()

    if output("git", "rev-parse", "HEAD") != revision or output("git", "status", "--porcelain"):
        raise ValueError("Unexpected controller checkout")
    output(".venv/bin/ansible-playbook", "--version")
    expected = tomllib.loads((root / "vllm-top/Cargo.toml").read_text())["package"]["version"]
    if output("vllm-top/target/release/vllm-top", "--version").split() != ["vllm-top", expected]:
        raise ValueError("Unexpected vllm-top version")


def sync_directory(path: Path) -> None:
    """Persist directory entry changes after atomic publication."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(active: Path, release: Path) -> None:
    # A legacy checkout is a nonempty directory. Linux RENAME_EXCHANGE
    # preserves it for rollback without ever removing the live path.
    link = release.with_name(release.name + ".previous")
    link.symlink_to(release)
    try:
        if active.is_dir() and not active.is_symlink():
            libc = ctypes.CDLL(None, use_errno=True)
            if libc.renameat2(-100, os.fsencode(link), -100, os.fsencode(active), 2):
                raise OSError(ctypes.get_errno(), "Cannot exchange legacy snapshot")
        else:
            os.replace(link, active)
    finally:
        if link.is_symlink():
            link.unlink()
    sync_directory(active.parent)
    if release.parent != active.parent:
        sync_directory(release.parent)


def write_pin(pin: Path, data: bytes) -> None:
    """Replace the approved pin atomically, preserving the previous file on error."""
    with tempfile.NamedTemporaryFile(dir=pin.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, pin)
            sync_directory(pin.parent)
        finally:
            temporary.unlink(missing_ok=True)


@contextmanager
def shared_pin_lock(pin: Path):
    """Serialize every writer of the shared approved pin, across snapshot paths."""
    lock_path = pin.with_name(pin.name + ".publish.lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def publish_with_pin(active: Path, release: Path, pin: Path, revision: str) -> None:
    with shared_pin_lock(pin):
        publish_locked(active, release, pin, revision)


def publish_locked(active: Path, release: Path, pin: Path, revision: str) -> None:
    """Publish only after the pin can be written, restoring it if publication fails."""
    if pin.is_symlink() or (pin.exists() and not pin.is_file()):
        raise ValueError("Expected a regular approved pin")
    previous = pin.read_bytes() if pin.exists() else None
    try:
        write_pin(pin, (revision + "\n").encode())
        publish(active, release)
    except BaseException:
        if active.resolve() == release.resolve():
            raise
        try:
            if previous is None:
                pin.unlink(missing_ok=True)
            else:
                write_pin(pin, previous)
        except OSError:
            logging.exception("Failed to restore approved pin after publication failure")
        raise


def prepare(source: str, revision: str, active: Path, cargo: str, pin: Path, hosts: list[str]) -> bool:
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Expected full snapshot commit")
    certs = public_cas(Path(source), hosts)
    if active.is_symlink():
        current = active.resolve()
        marker = current / ".git/aihost-ready"
        if marker.is_file() and not marker.is_symlink():
            try:
                if marker.read_text() != readiness_record(current, revision, certs):
                    raise ValueError("Controller build receipt mismatch")
                validate(current, revision)
            except (OSError, ValueError, subprocess.CalledProcessError):
                pass
            else:
                with shared_pin_lock(pin):
                    if pin.is_symlink() or (pin.exists() and not pin.is_file()):
                        raise ValueError("Expected a regular approved pin")
                    expected = (revision + "\n").encode()
                    repaired = not pin.exists() or pin.read_bytes() != expected
                    if repaired:
                        write_pin(pin, expected)
                    # A prior publication or pin write may have failed after
                    # rename but before its directory entries were durable.
                    for parent in dict.fromkeys((active.parent, current.parent, pin.parent)):
                        sync_directory(parent)
                    return repaired

    release = Path(tempfile.mkdtemp(dir=active.parent, prefix=active.name + ".release-"))
    try:
        env = dict(os.environ, ANSIBLE_COLLECTIONS_PATH=str(release / ".ansible/collections"))
        for argv, cwd in [
            (["git", "clone", "--no-checkout", "--no-local", "--", source, str(release)], release.parent),
            (["git", "checkout", "--detach", revision], release),
            (["make", "bootstrap-tools"], release),
            ([cargo, "build", "--release", "--locked"], release / "vllm-top"),
        ]:
            subprocess.run(argv, cwd=cwd, check=True, env=env, stdout=sys.stderr)
        for name, data in certs.items():
            path = release / name
            if path.parent.resolve() != path.parent:
                raise ValueError("Unexpected gateway CA directory")
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with path.open("xb") as stream:
                stream.write(data)
        validate(release, revision)
        (release / ".git/aihost-ready").write_text(readiness_record(release, revision, certs))
        publish_with_pin(active, release, pin, revision)
    except BaseException:
        if active.resolve() != release.resolve():
            shutil.rmtree(release)
        raise
    return True


if __name__ == "__main__":
    arguments = sys.argv[1:]
    if len(arguments) != 6:
        raise SystemExit("An explicit pin path is required")
    source, revision, destination, cargo, pin, hosts = arguments
    active = Path(destination).absolute()
    with active.with_name(active.name + ".publish.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        changed = prepare(source, revision, active, cargo, Path(pin), json.loads(hosts))
        print(json.dumps({"changed": changed, "release": str(active.resolve())}))
