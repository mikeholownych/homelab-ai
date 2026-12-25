#!/usr/bin/env python3
"""Initialize only an uninitialized Vault and save recovery material privately."""
from __future__ import annotations

import argparse
import json
import os
import ssl
import stat
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path


class InitError(RuntimeError):
    pass


def sync_directory(directory: Path) -> None:
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def atomic_private_write(path: Path, content: bytes) -> bool:
    if path.is_symlink():
        raise InitError("Refusing to replace a recovery-material symlink")
    if path.exists():
        if not stat.S_ISREG(path.stat().st_mode):
            raise InitError("Recovery-material targets must be regular files")
        if path.read_bytes() == content and stat.S_IMODE(path.stat().st_mode) == 0o400:
            return False
        raise InitError("Refusing to overwrite existing recovery material")
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            os.fchmod(output.fileno(), 0o400)
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        # Another operator may publish after the initial existence check.
        try:
            os.link(temporary, path)
        except FileExistsError:
            raise InitError("Refusing to overwrite existing recovery material") from None
    finally:
        Path(temporary).unlink(missing_ok=True)
    sync_directory(path.parent)
    return True


def read_health(address: str, ca_file: Path) -> dict:
    context = ssl.create_default_context(cafile=str(ca_file))
    request = urllib.request.Request(address.rstrip("/") + "/v1/sys/health")
    try:
        with urllib.request.urlopen(request, context=context, timeout=10) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code in (501, 503):
            try:
                return json.loads(error.read())
            except json.JSONDecodeError:
                pass
        raise InitError(f"Vault health check failed with HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, ssl.SSLError) as error:
        raise InitError(f"Vault health check failed ({type(error).__name__})") from None


def validate_handoff(handoff: Path) -> None:
    info = handoff.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise InitError("Recovery handoff path must be a directory, not a symlink")
    if info.st_uid != os.geteuid():
        raise InitError("Recovery handoff directory must be owned by the executing operator")
    if stat.S_IMODE(info.st_mode) != 0o700:
        raise InitError("Recovery handoff directory must have mode 0700")


def resume_record(handoff: Path) -> dict:
    validate_handoff(handoff)
    try:
        fd = os.open(handoff / "vault-init-record.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise InitError("Cannot open saved recovery record") from error
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o400):
            raise InitError("Saved recovery record must be an operator-owned regular file with mode 0400")
        record = json.load(stream)
    return persist_record(record, handoff)


def persist_record(record: dict, handoff: Path) -> dict:
    validate_handoff(handoff)
    shares = record.get("unseal_keys_b64")
    if not isinstance(shares, list) or len(shares) != 1 or not isinstance(shares[0], str) or not shares[0].strip():
        raise InitError("Vault init response did not contain the configured single unseal share")
    root_token = record.get("root_token")
    if not isinstance(root_token, str) or not root_token.strip():
        raise InitError("Vault init response did not contain a root token")
    record_path = handoff / "vault-init-record.json"
    encoded = (json.dumps(record, separators=(",", ":")) + "\n").encode("utf-8")
    changed = atomic_private_write(record_path, encoded)
    changed = atomic_private_write(handoff / "vault-unseal.key", (shares[0] + "\n").encode()) or changed
    changed = atomic_private_write(handoff / "vault-root-token", (root_token + "\n").encode()) or changed
    if not changed:
        # A previous run may have published all files but failed the final directory sync.
        sync_directory(handoff)
    return {"changed": changed, "recovery_material_saved": True}


def preflight_init_handoff(handoff: Path) -> None:
    """Prove private recovery files can be atomically persisted before init."""
    try:
        validate_handoff(handoff)

        for name in ("vault-init-record.json", "vault-unseal.key", "vault-root-token"):
            target = handoff / name
            if target.exists() or target.is_symlink():
                raise InitError("Existing recovery material is present; refusing to overwrite it")

        fd, temporary_name = tempfile.mkstemp(prefix=".vault-init-preflight-", dir=handoff)
        temporary = Path(temporary_name)
        promoted = temporary.with_name(temporary.name + ".renamed")
        published = False
        staged = True
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), 0o400)
                stream.write(b"vault recovery persistence preflight\n")
                stream.flush()
                os.fsync(stream.fileno())
            sync_directory(handoff)
            # Exercise the same exclusive publication primitive before init.
            os.link(temporary, promoted)
            published = True
            temporary.unlink()
            staged = False
            sync_directory(handoff)
            promoted.unlink()
            published = False
            sync_directory(handoff)
        finally:
            # A failed link leaves the destination owned by another writer.
            if published:
                promoted.unlink(missing_ok=True)
            if staged:
                temporary.unlink(missing_ok=True)
    except InitError:
        raise
    except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
        raise InitError(
            f"Recovery handoff persistence preflight failed ({type(error).__name__})"
        ) from None


def initialize(address: str, ca_file: Path, vault_binary: str, handoff: Path, run=subprocess.run) -> dict:
    health = read_health(address, ca_file)
    if not isinstance(health, dict) or not isinstance(health.get("initialized"), bool):
        raise InitError("Vault initialization state is ambiguous; refusing initialization")
    if health["initialized"]:
        raise InitError("Vault is already initialized; refusing to initialize or reset it")
    if health.get("sealed") is not True:
        raise InitError("Vault uninitialized seal state is ambiguous; refusing initialization")
    if (handoff / "vault-init-record.json").exists() or (handoff / "vault-root-token").exists() or (handoff / "vault-unseal.key").exists():
        raise InitError("Existing recovery material is present; refusing to overwrite it")
    preflight_init_handoff(handoff)
    environment = os.environ.copy()
    environment.pop("VAULT_TOKEN", None)
    environment.pop("VAULT_NAMESPACE", None)
    environment["VAULT_ADDR"] = address
    environment["VAULT_CACERT"] = str(ca_file)
    environment.pop("VAULT_SKIP_VERIFY", None)
    try:
        result = run(
            [vault_binary, "operator", "init", "-key-shares=1", "-key-threshold=1", "-format=json"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env=environment,
            timeout=60,
        )
        record = json.loads(result.stdout)
    except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
        raise InitError(f"Vault initialization did not complete cleanly ({type(error).__name__})") from None
    return persist_record(record, handoff)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vault-addr", required=True)
    parser.add_argument("--ca-cert", required=True)
    parser.add_argument("--vault-bin", default="/usr/local/bin/vault")
    parser.add_argument("--handoff-dir", required=True)
    parser.add_argument("--resume-record", action="store_true")
    args = parser.parse_args()
    handoff = Path(args.handoff_dir)
    if args.resume_record:
        result = resume_record(handoff)
    else:
        result = initialize(args.vault_addr, Path(args.ca_cert), args.vault_bin, handoff)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
        print(f"Vault initialization handoff failed safely: {error}", file=__import__("sys").stderr)
        raise SystemExit(1)
