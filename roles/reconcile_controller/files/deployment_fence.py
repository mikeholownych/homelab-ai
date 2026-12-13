#!/usr/bin/python3
"""Host-local deployment transaction. Pins use the JSON subset of YAML."""
import argparse
import base64
import fcntl
import hashlib
import json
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
    },
    "ai-ms-s1-max-01": {
        "hrx_loom_model_revision": r"[0-9a-f]{40}",
        "hrx_loom_card_revision": r"[0-9a-f]{40}",
        "hrx_loom_checkpoint_revision": r"[0-9a-f]{40}",
    },
}


def write(path: Path, content: dict) -> None:
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
        json.dump(content, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)


def read(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


class Deployment:
    def __init__(self, runtime: Path, config: Path, host: str):
        self.schema = SCHEMA[host]
        self.lease = runtime / "manual-deploy.json"
        self.override = config / "pins.override.yml"
        self.golden = config / "pins.golden.yml"

    def checked(self, pins: dict) -> dict:
        if not isinstance(pins, dict) or not all(
            key in self.schema and isinstance(value, str) and re.fullmatch(self.schema[key], value)
            for key, value in pins.items()
        ):
            raise ValueError("Invalid worker pins")
        return pins

    def run(self, operation: str, *, now: int, ttl: int = 1800, owner: str = "",
            operator: str = "", renew: bool = False, pins: dict | None = None) -> str | dict:
        self.lease.parent.mkdir(mode=0o755, exist_ok=True)
        with (self.lease.parent / "manual-deploy.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lease = read(self.lease)
            if lease and not now < lease["expires"] <= now + 7200:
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
                write(self.lease, {
                    "owner": token,
                    "operator": lease.get("operator") or identity,
                    "expires": max(now + ttl, lease.get("expires", 0)),
                })
                return token
            if operation != "scheduled" and (not owner or owner != lease.get("owner")):
                raise ValueError("Deployment lease lost")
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
                write(self.golden, effective)
                self.override.unlink()
                self.lease.unlink()
            return effective


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("host", choices=SCHEMA)
    parser.add_argument("operation", choices=("reserve", "check", "scheduled", "manual", "verify", "promote"))
    parser.add_argument("--renew", action="store_true")
    parser.add_argument("--ttl", type=int, default=1800)
    parser.add_argument("--owner", default="")
    parser.add_argument("--pins", default="e30=")
    args = parser.parse_args()
    state = Deployment(Path("/run/aihost"), Path("/etc/aihost"), args.host)
    print(json.dumps(state.run(
        args.operation, now=int(time.time()), ttl=args.ttl, owner=args.owner,
        operator=os.environ.get("AIHOST_OPERATOR_KEY", ""), renew=args.renew,
        pins=json.loads(base64.b64decode(args.pins, validate=True)),
    )))
