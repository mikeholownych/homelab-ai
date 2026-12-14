"""Run on the gateway. Only the change indicator crosses stdout."""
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

CLIENTS = Path("/etc/local-ai/orchestrator/clients")
REGISTRY = Path("/var/lib/aihost-gateway/clients.json")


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
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def rotate(names: list[str], managed: set[str], generation: str) -> bool:
    registry = json.loads(REGISTRY.read_text())
    entries = {item["client_id"]: item for item in registry["clients"]}
    updates = {}
    for name in names:
        if name not in {"operator", "workload", "monitoring", "vmalert"} or name not in entries:
            raise ValueError
        path = CLIENTS / (name + ".token")
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise ValueError
        marker = CLIENTS / (".rotation-" + name)
        current = path.read_text().strip()
        receipt = json.loads(marker.read_text()) if marker.exists() else {}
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
            updates[name] = (path, marker, current, candidate)
    for name, (path, marker, current, value) in updates.items():
        checksum = digest(value)
        replace(marker, json.dumps({"id": generation, "digest": checksum}))
        if value != current:
            replace(path, value + "\n")
        entries[name]["token_sha256"] = checksum
    if updates:
        replace(CLIENTS / ".reload-pending", generation)
        replace(REGISTRY, json.dumps(registry, indent=4, sort_keys=True) + "\n")
    return bool(updates)


if __name__ == "__main__":
    try:
        lock = os.open(CLIENTS, os.O_DIRECTORY | os.O_NOFOLLOW)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print("changed" if rotate(sys.argv[1].split(","), set(sys.argv[2].split(",")), sys.argv[3]) else "current")
    except Exception:
        raise SystemExit("Credential staging failed")
