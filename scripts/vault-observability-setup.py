#!/usr/bin/env python3
"""One-time, idempotent Vault setup for the observability stack (Grafana secrets).

Creates (or updates) the read-only policy and AppRole ``t5820-observability`` for ``secret/data/local-ai/observability/*``,
generates the three distinct Grafana secrets (``password``, ``secret_key``, ``renderer_token``) directly into
``secret/local-ai/observability/grafana-admin`` when absent (or with --rotate), and writes the AppRole RoleID/SecretID to
protected files under ``<handoff-dir>/observability-approle/`` (mode 0400, directory 0700). No secret value is ever printed:
stdout is a JSON object of booleans. Uses the operator's root token file and CA exactly like roles/vault_post_init.
"""
from __future__ import annotations

import argparse
import http.client
import json
import secrets
import ssl
import stat
import string
import sys
import urllib.error
import urllib.request
from pathlib import Path

POLICY_NAME = "t5820-observability"
POLICY = 'path "secret/data/local-ai/observability/*" { capabilities = ["read"] }\n'
ROLE = {"token_policies": [POLICY_NAME], "token_ttl": 600, "token_max_ttl": 3600, "secret_id_ttl": 0,
        "secret_id_num_uses": 0, "bind_secret_id": True, "token_type": "default"}
KV_PATH = "secret/data/local-ai/observability/grafana-admin"
FIELDS = {"password": 32, "secret_key": 48, "renderer_token": 40}
ALPHABET = string.ascii_letters + string.digits


def new_secrets() -> dict[str, str]:
    """Three independent random values (never derived from each other)."""
    values = {name: "".join(secrets.choice(ALPHABET) for _ in range(length)) for name, length in FIELDS.items()}
    if len(set(values.values())) != len(values):  # astronomically unlikely, but the role refuses duplicates
        return new_secrets()
    return values


def unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate Vault response field")
    return fields


class VaultServerError(SystemExit):
    """A server error may follow a committed write."""


class Vault:
    def __init__(self, address: str, ca: Path, token_file: Path):
        if token_file.stat().st_mode & 0o077:
            raise SystemExit("Vault token file must not be accessible to group or other")
        self.base = address.rstrip("/") + "/v1/"
        self.context = ssl.create_default_context(cafile=str(ca))
        self.token = token_file.read_text(encoding="utf-8").strip()

    def call(self, method: str, path: str, payload=None, allow_missing=False):
        req = urllib.request.Request(self.base + path, method=method, headers={
            "X-Vault-Token": self.token, "Content-Type": "application/json"},
            data=None if payload is None else json.dumps(payload).encode())
        try:
            with urllib.request.urlopen(req, context=self.context, timeout=15) as response:
                raw = response.read()
                try:
                    body = json.loads(raw, object_pairs_hook=unique_fields) if raw else {}
                except (ValueError, RecursionError):
                    raise VaultServerError("Invalid Vault response") from None
                return response.status, body
        except urllib.error.HTTPError as error:
            if allow_missing and error.code == 404:
                return 404, {}
            failure = VaultServerError if error.code >= 500 else SystemExit
            raise failure(f"Vault {method} {path} failed with HTTP {error.code}") from None


def rotate_renderer(vault: Vault) -> None:
    """Update only the renderer token at the version just read."""
    status, response = vault.call("GET", KV_PATH)
    try:
        record = response["data"]
        version = record["metadata"]["version"]
        values = record["data"]
        current = [values[key] for key in FIELDS]
    except (KeyError, TypeError):
        raise SystemExit("Missing Grafana secret or version") from None
    if (status != 200 or type(version) is not int or version < 1
            or not all(isinstance(value, str) and value.strip() for value in current)
            or len(set(current)) != len(current)):
        raise SystemExit("Invalid Grafana secret or version")
    token = "".join(secrets.choice(ALPHABET) for _ in range(FIELDS["renderer_token"]))
    if token in current:
        raise SystemExit("Renderer token collision")
    expected = dict(values, renderer_token=token)
    message = "Renderer write may have succeeded. Verify Vault state before retrying."
    try:
        status, _ = vault.call("POST", KV_PATH, {"options": {"cas": version}, "data": expected})
    except (VaultServerError, http.client.HTTPException, OSError, ValueError):
        raise SystemExit(message) from None
    if status not in (200, 204):
        raise SystemExit(message)
    try:
        status, response = vault.call("GET", KV_PATH)
        record = response["data"]
        observed = record["metadata"]["version"]
        verified = (status == 200 and type(observed) is int and observed == version + 1
                    and json.dumps(record["data"], sort_keys=True, allow_nan=False)
                    == json.dumps(expected, sort_keys=True, allow_nan=False))
    except (SystemExit, http.client.HTTPException, OSError, ValueError, KeyError, TypeError):
        raise SystemExit(message) from None
    if not verified:
        raise SystemExit(message)


def write_private(path: Path, value: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    if path.exists():
        path.chmod(0o600)
    path.write_text(value + "\n", encoding="utf-8")
    path.chmod(stat.S_IRUSR)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault-addr", default="https://10.0.8.254:8200")
    parser.add_argument("--ca-cert", type=Path, required=True)
    parser.add_argument("--root-token-file", type=Path)
    parser.add_argument("--handoff-dir", type=Path)
    parser.add_argument("--token-file", type=Path, help="scoped Vault token for renderer rotation only")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rotate-renderer", action="store_true", help="replace only the existing renderer token")
    mode.add_argument("--rotate", action="store_true", help="replace the three Grafana secrets even if present")
    args = parser.parse_args()
    if args.rotate_renderer:
        if not args.token_file or args.root_token_file or args.handoff_dir:
            parser.error("renderer rotation requires --token-file and excludes setup credentials")
        if not args.vault_addr.startswith("https://"):
            parser.error("renderer rotation requires HTTPS")
        rotate_renderer(Vault(args.vault_addr, args.ca_cert, args.token_file))
        print(json.dumps({"renderer_rotated": True}))
        return 0
    if args.token_file or not args.root_token_file or not args.handoff_dir:
        parser.error("setup requires --root-token-file and --handoff-dir and excludes --token-file")
    vault = Vault(args.vault_addr, args.ca_cert, args.root_token_file)
    result = {"policy_written": False, "role_written": False, "secret_written": False, "approle_files_written": False}
    vault.call("PUT", f"sys/policies/acl/{POLICY_NAME}", {"policy": POLICY})
    result["policy_written"] = True
    vault.call("POST", f"auth/approle/role/{POLICY_NAME}", ROLE)
    result["role_written"] = True
    status, record = vault.call("GET", KV_PATH, allow_missing=True)
    if status == 404 or args.rotate:
        # A concurrent setup or rotation must never lose its encryption key.
        version = 0
        if status != 404:
            try:
                version = record["data"]["metadata"]["version"]
            except (KeyError, TypeError):
                raise SystemExit("Invalid Grafana version") from None
            if status != 200 or type(version) is not int or version < 1:
                raise SystemExit("Invalid Grafana version")
        vault.call("POST", KV_PATH, {"options": {"cas": version}, "data": new_secrets()})
        result["secret_written"] = True
    approle_dir = args.handoff_dir / "observability-approle"
    if not (approle_dir / "role-id").exists() or not (approle_dir / "secret-id").exists():
        _, role_id = vault.call("GET", f"auth/approle/role/{POLICY_NAME}/role-id")
        _, secret_id = vault.call("POST", f"auth/approle/role/{POLICY_NAME}/secret-id", {})
        write_private(approle_dir / "role-id", role_id["data"]["role_id"])
        write_private(approle_dir / "secret-id", secret_id["data"]["secret_id"])
        result["approle_files_written"] = True
    json.dump(result, sys.stdout)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
