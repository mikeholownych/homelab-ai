#!/usr/bin/env python3
"""Write agentic-itsm secrets into HashiCorp Vault KV v2.

Reads secrets from a protected JSON file (mode 0600) produced by the secret
generation / extraction step, and writes them under
``secret/local-ai/services/agentic-itsm``. Creates (or updates) a read-only
ACL policy and an AppRole so the control-plane deploy playbooks can retrieve
the secrets at runtime via AppRole authentication.

No secret value is ever printed to stdout or logs.
"""

from __future__ import annotations

import json
import ssl
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

VAULT_ADDR = "https://10.0.8.254:8200"
CA_CERT = Path("/etc/aihost/vault-ca.crt")
KV_PATH = "local-ai/services/agentic-itsm"
POLICY_NAME = "t5820-agentic-itsm"
APPROLE_NAME = "t5820-agentic-itsm"

POLICY = (
    f'path "secret/data/{KV_PATH}" {{ capabilities = ["read"] }}\n'
    f'path "secret/metadata/{KV_PATH}" {{ capabilities = ["read"] }}\n'
)

# Fields required by the deploy playbooks.
REQUIRED_KEYS = [
    "ITSM_PG_MIGRATOR_PASSWORD",
    "ITSM_PG_APP_PASSWORD",
    "ITSM_JWT_SECRET",
    "ITSM_WEBHOOK_BEARER_TOKEN",
    "LLM_BEARER_TOKEN",
    "CONSOLE_PASSWORD_HASH",
    "CONSOLE_SESSION_SECRET",
    "CONSOLE_ADMIN_USERNAME",
    "CONSOLE_DEFAULT_TENANT",
    "CONSOLE_LOGIN_PASSWORD",
]


class VaultError(RuntimeError):
    pass


class Vault:
    def __init__(self, address: str, ca_file: Path, token_file: Path) -> None:
        for path, label in ((ca_file, "CA certificate"), (token_file, "root token")):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
                raise VaultError(f"{label} source must be a regular file")
        if token_file.stat().st_mode & 0o077:
            raise VaultError("root token source must not be accessible to group or other")
        self.base = address.rstrip("/") + "/v1/"
        self.context = ssl.create_default_context(cafile=str(ca_file))
        self.token = token_file.read_text(encoding="utf-8").strip()
        if not self.token:
            raise VaultError("root token source is empty")

    def request(self, method: str, path: str, payload=None, allow_missing=False):
        headers = {"X-Vault-Token": self.token, "Content-Type": "application/json"}
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, context=self.context, timeout=15) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as error:
            if allow_missing and error.code == 404:
                return 404, {}
            raise VaultError(f"Vault {method} {path} failed with HTTP {error.code}") from None
        except (urllib.error.URLError, TimeoutError, ssl.SSLError) as error:
            raise VaultError(f"Vault API operation failed ({type(error).__name__})") from None


def ensure_policy(vault: Vault) -> None:
    vault.request("PUT", f"sys/policies/acl/{POLICY_NAME}", {"policy": POLICY})


def ensure_approle(vault: Vault) -> None:
    config = {
        "token_policies": [POLICY_NAME],
        "token_ttl": 600,
        "token_max_ttl": 3600,
        "secret_id_ttl": 0,
        "secret_id_num_uses": 0,
        "bind_secret_id": True,
        "token_type": "default",
    }
    vault.request("POST", f"auth/approle/role/{APPROLE_NAME}", config)


def write_secrets(vault: Vault, values: dict[str, str]) -> None:
    if "LLM_BEARER_TOKEN" not in values or not values["LLM_BEARER_TOKEN"]:
        raise VaultError("Missing required secret key: LLM_BEARER_TOKEN")
    # Read-modify-write: preserve any existing keys in the KV secret and add
    # (or refresh) the supplied values, so LLM_BEARER_TOKEN can be added
    # without clobbering the other keys already stored there.
    _, existing = vault.request("GET", f"secret/data/{KV_PATH}", allow_missing=True)
    merged: dict[str, str] = {}
    if isinstance(existing.get("data"), dict):
        inner = existing["data"].get("data", {})
        if isinstance(inner, dict):
            merged.update({k: str(v) for k, v in inner.items()})
    merged.update(values)
    payload = {"data": merged}
    vault.request("POST", f"secret/data/{KV_PATH}", payload)


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: vault-agentic-itsm-secrets.py <root-token-file> [secrets-json]", file=sys.stderr)
        return 2
    token_file = Path(sys.argv[1])
    secrets_file = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("/tmp/agentic-itsm-vault-secrets.json")

    if not token_file.exists():
        print(f"ERROR: root token file not found: {token_file}", file=sys.stderr)
        return 1
    if not secrets_file.exists():
        print(f"ERROR: secrets file not found: {secrets_file}", file=sys.stderr)
        return 1

    with open(secrets_file) as fh:
        values = json.load(fh)

    vault = Vault(VAULT_ADDR, CA_CERT, token_file)
    try:
        ensure_policy(vault)
        ensure_approle(vault)
        write_secrets(vault, values)
    except VaultError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1

    print(json.dumps({"agentic_itsm_secrets_written": True, "kv_path": KV_PATH,
                      "policy": POLICY_NAME, "approle": APPROLE_NAME}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
