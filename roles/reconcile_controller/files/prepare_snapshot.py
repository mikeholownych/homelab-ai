"""Build a pinned controller checkout in its final location before publishing it."""
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib


def readiness_record(root: Path, revision: str) -> str:
    """Bind the checkout to generated executables ignored by Git."""
    tools = {}
    for name in (".venv/bin/ansible-playbook", "vllm-top/target/release/vllm-top"):
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("Expected a regular controller executable")
        with path.open("rb") as stream:
            tools[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return json.dumps({"revision": revision, "tools": tools}, sort_keys=True)


def validate(root: Path, revision: str) -> None:
    def output(*argv: str) -> str:
        return subprocess.check_output(argv, cwd=root, text=True).strip()

    if output("git", "rev-parse", "HEAD") != revision or output("git", "status", "--porcelain"):
        raise ValueError("Unexpected controller checkout")
    output(".venv/bin/ansible-playbook", "--version")
    expected = tomllib.loads((root / "vllm-top/Cargo.toml").read_text())["package"]["version"]
    if output("vllm-top/target/release/vllm-top", "--version").split() != ["vllm-top", expected]:
        raise ValueError("Unexpected vllm-top version")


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


def prepare(source: str, revision: str, active: Path, cargo: str) -> bool:
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Expected full snapshot commit")
    if active.is_symlink():
        current = active.resolve()
        marker = current / ".git/aihost-ready"
        if marker.is_file() and not marker.is_symlink():
            try:
                if marker.read_text() != readiness_record(current, revision):
                    raise ValueError("Controller build receipt mismatch")
                validate(current, revision)
            except (OSError, ValueError, subprocess.CalledProcessError):
                pass
            else:
                return False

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
        validate(release, revision)
        (release / ".git/aihost-ready").write_text(readiness_record(release, revision))
        publish(active, release)
    except Exception:
        if active.resolve() != release:
            shutil.rmtree(release)
        raise
    return True


if __name__ == "__main__":
    source, revision, destination, cargo = sys.argv[1:]
    active = Path(destination).absolute()
    with active.with_name(active.name + ".publish.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        changed = prepare(source, revision, active, cargo)
        print(json.dumps({"changed": changed, "release": str(active.resolve())}))
