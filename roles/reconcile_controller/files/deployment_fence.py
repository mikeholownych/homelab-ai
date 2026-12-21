#!/usr/bin/python3
"""Host-local deployment transaction. Pins use the JSON subset of YAML."""
import argparse
import base64
import fcntl
import hashlib
import json
import math
import os
import re
import secrets
import tempfile
import time
from pathlib import Path

DIGEST = r"sha256:[0-9a-f]{64}"
SCHEMA = {
    "ai-5820-01": {
        "llama_cpp_container_digest": DIGEST,
        "strata_worker_cli_sha256": r"[0-9a-f]{64}",
        "vllm_top_console_version": r"[0-9]+\.[0-9]+\.[0-9]+",
        "vllm_top_console_commit": r"[0-9a-f]{40}",
        "vllm_top_console_sha256": r"[0-9a-f]{64}",
    },
    "ai-ms-s1-max-01": {
        "hrx_loom_model_revision": r"[0-9a-f]{40}",
        "hrx_loom_card_revision": r"[0-9a-f]{40}",
        "hrx_loom_checkpoint_revision": r"[0-9a-f]{40}",
        "vllm_top_console_version": r"[0-9]+\.[0-9]+\.[0-9]+",
        "vllm_top_console_commit": r"[0-9a-f]{40}",
        "vllm_top_console_sha256": r"[0-9a-f]{64}",
    },
}


def write(path: Path, content: dict) -> None:
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
        try:
            json.dump(content, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(stream.name, path)
        except Exception:
            Path(stream.name).unlink(missing_ok=True)
            raise


def sync_directory(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


def read_lease(path: Path) -> dict:
    if path.is_symlink():
        raise ValueError("Invalid deployment lease")
    if not path.exists():
        return {}
    lease = read(path)
    if (not isinstance(lease, dict) or not isinstance(lease.get("owner"), str)
            or not lease["owner"] or type(lease.get("expires")) is not int or lease["expires"] <= 0):
        raise ValueError("Invalid deployment lease")
    if "boot_deadline" in lease:
        deadline = lease["boot_deadline"]
        if type(deadline) not in (int, float) or deadline <= 0 or not math.isfinite(deadline):
            raise ValueError("Invalid deployment lease deadline")
    return lease


def convert_lease_deadlines(lease: dict, now: int, elapsed: float) -> None:
    """Preserve cancellation deadlines across mixed legacy and boot-clock renewals."""
    current = lease
    while True:
        if "boot_deadline" not in current:
            current["boot_deadline"] = elapsed + (current["expires"] - now)
        if "previous" not in current:
            return
        previous = current["previous"]
        if "boot_deadline" in previous:
            expired = previous["boot_deadline"] <= elapsed
        else:
            expired = previous["expires"] <= now
        if expired:
            del current["previous"]
            return
        current = previous


class Deployment:
    def __init__(self, runtime: Path, config: Path, host: str):
        self.schema = SCHEMA[host]
        self.lease = runtime / "manual-deploy.json"
        self.override = config / "pins.override.yml"
        self.golden = config / "pins.golden.yml"
        self.journal = config / ".pins-promotion.json"

    def checked(self, pins: dict) -> dict:
        if not isinstance(pins, dict) or not all(
            key in self.schema and isinstance(value, str) and re.fullmatch(self.schema[key], value)
            for key, value in pins.items()
        ):
            raise ValueError("Invalid worker pins")
        return pins

    def restore_promotion(self, prior: dict) -> None:
        """Keep the journal until both original names are durable."""
        override = self.checked(prior["override"])
        golden = None if prior["golden"] is None else self.checked(prior["golden"])
        if golden is None:
            self.golden.unlink(missing_ok=True)
        else:
            write(self.golden, golden)
        write(self.override, override)
        sync_directory(self.golden.parent)
        if self.journal.exists():
            self.journal.unlink()
            sync_directory(self.golden.parent)

    def run(self, operation: str, *, now: int | None = None, ttl: int = 1800, owner: str = "",
            operator: str = "", renew: bool = False, pins: dict | None = None) -> str | dict:
        self.lease.parent.mkdir(mode=0o755, exist_ok=True)
        with (self.lease.parent / "manual-deploy.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lease = read_lease(self.lease)
            if self.journal.exists():
                self.restore_promotion(read(self.journal))
            # Resume a boot-local journal left by an older helper.
            if "promotion" in lease:
                self.restore_promotion(lease.pop("promotion"))
                write(self.lease, lease)
            # /run is boot-local. CLOCK_BOOTTIME includes suspend but ignores wall clock steps.
            elapsed = time.clock_gettime(time.CLOCK_BOOTTIME) if now is None else None
            if now is None:
                now = int(time.time())
            if elapsed is not None and "boot_deadline" in lease:
                expired = elapsed >= lease["boot_deadline"]
            else:
                expired = bool(lease) and now >= lease["expires"]
            if expired:
                self.lease.unlink()
                lease = {}
            if operation == "check":
                return "skip" if lease else "allow"
            if operation == "scheduled" and lease:
                raise ValueError("Manual deployment in progress")
            if operation == "reserve":
                if not 60 <= ttl <= 7200:
                    raise ValueError("TTL outside 60..7200 seconds")
                identity = hashlib.sha256(operator.encode()).hexdigest() if operator else ""
                if lease:
                    original = owner and secrets.compare_digest(owner, lease["owner"])
                    retry = (
                        not owner and renew and identity
                        and secrets.compare_digest(identity, lease.get("operator", ""))
                    )
                    if not (original or retry):
                        raise ValueError("Manual deployment in progress")
                token = secrets.token_hex(16)
                reservation = {
                    "preflight": True,
                    "owner": token,
                    "operator": lease.get("operator") or identity,
                    "expires": max(now + ttl, lease.get("expires", 0)),
                }
                if elapsed is not None:
                    deadline = elapsed + ttl
                    if lease:
                        convert_lease_deadlines(lease, now, elapsed)
                        deadline = max(deadline, lease["boot_deadline"])
                    reservation["boot_deadline"] = deadline
                if lease:
                    # A pending renewal may itself need to roll back to a staged
                    # owner. Keep its full receipt until manual staging commits.
                    reservation["previous"] = lease
                write(self.lease, reservation)
                return token
            if operation != "scheduled" and (not owner or owner != lease.get("owner")):
                raise ValueError("Deployment lease lost")
            if operation == "cancel":
                if not lease.get("preflight"):
                    raise ValueError("Deployment has passed preflight")
                if "previous" in lease:
                    write(self.lease, lease["previous"])
                else:
                    self.lease.unlink()
                return "cancelled"
            if operation == "manual" and lease.pop("preflight", False):
                lease.pop("previous", None)
                write(self.lease, lease)
            golden = self.checked(read(self.golden))
            override = self.checked(read(self.override))
            if operation == "manual" and pins != {} and pins is not None:
                override = self.checked(pins)
                write(self.override, override)
            effective = golden | override
            if operation in ("verify", "promote") and effective != pins:
                raise ValueError("Deployment pins changed during convergence")
            if operation == "promote":
                if not override:
                    raise ValueError("No matching validated candidate")
                prior = {
                    "golden": golden if self.golden.exists() else None,
                    "override": override,
                }
                # The pins outlive /run. Persist their undo record separately
                # from the boot-local owner, before either pin file changes.
                write(self.journal, prior)
                sync_directory(self.journal.parent)
                try:
                    write(self.golden, effective)
                    self.override.unlink()
                    sync_directory(self.golden.parent)
                    self.lease.unlink()
                    self.journal.unlink()
                    sync_directory(self.journal.parent)
                except Exception:
                    if not self.lease.exists():
                        write(self.lease, lease)
                    if not self.journal.exists():
                        write(self.journal, prior)
                        sync_directory(self.journal.parent)
                    self.restore_promotion(prior)
                    raise
            return effective


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("host", choices=SCHEMA)
    parser.add_argument("operation", choices=("reserve", "cancel", "check", "scheduled", "manual", "verify", "promote"))
    parser.add_argument("--renew", action="store_true")
    parser.add_argument("--ttl", type=int, default=1800)
    parser.add_argument("--owner", default="")
    parser.add_argument("--pins", default="e30=")
    args = parser.parse_args()
    state = Deployment(Path("/run/aihost"), Path("/etc/aihost"), args.host)
    print(json.dumps(state.run(
        args.operation, ttl=args.ttl, owner=args.owner,
        operator=os.environ.get("AIHOST_OPERATOR_KEY", ""), renew=args.renew,
        pins=json.loads(base64.b64decode(args.pins, validate=True)),
    )))
