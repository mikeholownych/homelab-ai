"""Run on the gateway. Only change status and a non-secret reload receipt cross stdout."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import runpy
import secrets
import ssl
import sys
import tempfile
import uuid

CLIENTS = Path("/etc/local-ai/orchestrator/clients")
REGISTRY = Path("/var/lib/aihost-gateway/clients.json")
SUPPORTED = {"operator", "workload", "monitoring", "vmalert"}


def vault_operator() -> str:
    """Consume a new Vault version staged by the secret owner. Never write to Vault."""
    config = json.loads(Path("/etc/aihost/vault/platform-credentials.json").read_text())
    helper = runpy.run_path("/usr/local/sbin/aihost-vault-apply-credentials.py")
    request = helper["request"]
    api = config["vault_addr"].rstrip("/") + "/v1/"
    context = ssl.create_default_context(cafile=config["ca_cert"])
    login = {field: Path(config[field + "_file"]).read_text().strip() for field in ("role_id", "secret_id")}
    auth = request(api + "auth/approle/login", context, login)["auth"]
    if not 0 < auth.get("lease_duration", 0) <= 3600 or "root" in auth.get("policies", []):
        raise ValueError
    path, field = helper["SECRETS"]["operator_client"]
    value = request(api + "secret/data/" + path, context, token=auth["client_token"])["data"]["data"][field]
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    return value.strip()


def sync_directory(directory: Path) -> None:
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace(path: Path, data: str) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        try:
            if path == REGISTRY:
                os.fchown(tmp.fileno(), 0, path.stat().st_gid)
                os.fchmod(tmp.fileno(), 0o640)
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
            sync_directory(path.parent)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def pending_clients() -> set[str]:
    """Recover the verification scope of an outstanding reload under the rotation lock."""
    pending = CLIENTS / ".reload-pending"
    if not pending.exists():
        return set()
    parts = pending.read_text().split(":", 2)
    if len(parts) == 3:
        clients = set(parts[2].split(","))
    else:
        # Older receipts contained a generation with an optional nonce.
        clients = set()
        for name in SUPPORTED:
            marker = CLIENTS / (".rotation-" + name)
            if not marker.exists():
                continue
            receipt = json.loads(marker.read_text())
            # Staging can advance individual markers before the global receipt.
            if receipt["id"] == parts[0] or parts[0] in receipt.get("superseded", []):
                clients.add(name)
    if not clients or not clients <= SUPPORTED:
        raise ValueError("Cannot establish pending reload scope")
    return clients


def rotate(names: list[str], managed: set[str], generation: str) -> bool:
    if not pending_clients().issubset(names):
        raise ValueError("Selection omits clients pending reload verification")
    registry = json.loads(REGISTRY.read_text())
    entries = {item["client_id"]: item for item in registry["clients"]}
    updates = {}
    for name in names:
        if name not in SUPPORTED or name not in entries:
            raise ValueError
        path = CLIENTS / (name + ".token")
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise ValueError
        marker = CLIENTS / (".rotation-" + name)
        current = path.read_text().strip()
        receipt = json.loads(marker.read_text()) if marker.exists() else {}
        history = receipt.get("superseded", [])
        if generation in history:
            raise ValueError("Rotation generation has been superseded")
        if receipt and receipt["id"] != generation:
            history = [*history, receipt["id"]]
        if receipt.get("id") == generation and receipt.get("digest") == digest(current):
            candidate = current
        elif name in managed:
            if name != "operator":
                raise ValueError
            candidate = vault_operator()
            if candidate == current:
                raise ValueError("Stage a new operator credential in Vault first")
        else:
            candidate = secrets.token_hex(32)
        if candidate != current or entries[name]["token_sha256"] != digest(candidate):
            updates[name] = (path, marker, current, candidate, history)
    # Reserve the full recovery scope before the first client rename.
    if updates:
        scope = ",".join(sorted(set(names)))
        replace(CLIENTS / ".reload-pending", f"{generation}:{uuid.uuid4().hex}:{scope}")
    for name, (path, marker, current, value, history) in updates.items():
        checksum = digest(value)
        replace(marker, json.dumps({"id": generation, "digest": checksum, "superseded": history}))
        if value != current:
            replace(path, value + "\n")
        entries[name]["token_sha256"] = checksum
    if updates:
        replace(REGISTRY, json.dumps(registry, indent=4, sort_keys=True) + "\n")
    elif (CLIENTS / ".reload-pending").exists():
        # A prior run may have renamed the registry but failed its directory sync.
        sync_directory(CLIENTS)
        sync_directory(REGISTRY.parent)
    return bool(updates)


def complete_reload(expected: str) -> bool:
    """Called under the same directory lock as rotate."""
    pending = CLIENTS / ".reload-pending"
    if not pending.exists() or pending.read_text() != expected:
        return False
    # Older writers could advance markers before the receipt. New writers
    # reserve scope first. Neither ordering proves that staging finished.
    generation = expected.split(":", 1)[0]
    registry = json.loads(REGISTRY.read_text())
    entries = {entry["client_id"]: entry["token_sha256"] for entry in registry["clients"]}
    for name in pending_clients():
        marker_path = CLIENTS / (".rotation-" + name)
        if not marker_path.is_file():
            return False
        marker = json.loads(marker_path.read_text())
        token = CLIENTS / (name + ".token")
        if marker.get("id") != generation or token.is_symlink() or not token.is_file():
            return False
        checksum = digest(token.read_text().strip())
        if marker.get("digest") != checksum or entries.get(name) != checksum:
            return False
    sync_directory(CLIENTS)
    sync_directory(REGISTRY.parent)
    pending.unlink()
    sync_directory(CLIENTS)
    return True


def main(args: list[str]) -> None:
    lock = os.open(CLIENTS, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args[0] == "--complete":
            print("completed" if complete_reload(args[1]) else "superseded")
        else:
            changed = rotate(args[0].split(","), set(args[1].split(",")), args[2])
            pending = CLIENTS / ".reload-pending"
            receipt = pending.read_text() if pending.exists() else ""
            print(json.dumps({"changed": changed, "pending": receipt}))
    finally:
        os.close(lock)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception:  # noqa: BLE001 - defensive blind except is intentional
        raise SystemExit("Credential staging failed")
