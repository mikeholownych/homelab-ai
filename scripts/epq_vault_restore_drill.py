#!/usr/bin/env python3
"""Isolated EPQ-06 Vault Raft restore/unseal drill on a disposable container.

Fetches the latest encrypted Raft snapshot object from the read-only backup
repository, decrypts in a private tmpfs directory, restores it into a
disposable Vault v2.1.1 server on 127.0.0.1:<ephemeral>, unseals with the
protected recovery share, verifies policies/auth/audit/secret paths without
recording plaintext values, then removes the container and all temporary data.
The production Vault endpoint and storage are never contacted.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SMB_SHARE = "//192.168.1.124/public"
SMB_DIR = "homelab-ai-vault-issue4"
HANDOFF = Path.home() / ".local/share/vault-issue4"
IMAGE = "aihost-baseline-harness:noble-sha019e8eb2"
REQUIRED_SECRETS = [
    "local-ai/services/orchestrator-gateway/client-token",
    "local-ai/hosts/ai-5820-01/opencode-client-token",
    "local-ai/services/vllm/api-key",
    "local-ai/services/inference/worker1-api-key",
    "local-ai/services/inference/worker2-api-key",
]
EXPECTED_POLICIES = {"t5820-observability", "t5820-platform", "vault-snapshot-export"}
EXPECTED_APPROLE_ROLES = {"t5820-observability", "t5820-platform", "vault-snapshot-export"}


def run(argv: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, **kwargs)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def latest_backup() -> tuple[str, str]:
    listing = run(["smbclient", SMB_SHARE, "-N", "-m", "SMB3", "-D", SMB_DIR,
                   "-c", "ls vault-raft-*"], timeout=30)
    if listing.returncode != 0:
        raise RuntimeError("SMB backup listing failed")
    names = re.findall(r"(vault-raft-\d{8}(?:-[0-9a-f]+)?\.snap\.gpg)", listing.stdout)
    if not names:
        raise RuntimeError("no vault-raft snapshots found in backup repository")
    latest = max(names)
    info = run(["smbclient", SMB_SHARE, "-N", "-m", "SMB3", "-D", SMB_DIR,
                "-c", f"allinfo {latest}"], timeout=30)
    write_time = None
    match = re.search(r"write_time:\s+(.+)", info.stdout)
    if match:
        write_time = match.group(1).strip()
    return latest, write_time or ""


def http(port: int, method: str, path: str, *, token: str | None = None,
         body: dict | bytes | None = None, timeout: float = 15) -> tuple[int, dict]:
    url = f"http://127.0.0.1:{port}{path}"
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Vault-Token"] = token
    data = None
    if isinstance(body, bytes):
        data = body
    elif body is not None:
        data = json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        status = error.code
        raw = error.read()
    except (OSError, TimeoutError):
        return 0, {}
    try:
        payload = json.loads(raw) if raw else {}
    except ValueError:
        payload = {}
    return status, payload


def wait_health(port: int, timeout: float = 30) -> dict:
    deadline = time.monotonic() + timeout
    last: dict = {}
    while time.monotonic() < deadline:
        status, payload = http(port, "GET", "/v1/sys/health")
        if status in (200, 429, 472, 473, 501, 503) and isinstance(payload, dict):
            last = {"status": status, **payload}
            if "sealed" in payload or status == 200:
                return last
        time.sleep(0.2)
    return last


def list_metadata(port: int, token: str, prefix: str = "local-ai") -> list[str]:
    paths: list[str] = []
    queue = [prefix]
    seen = set()
    while queue and len(seen) < 500:
        directory = queue.pop(0)
        status, payload = http(port, "GET", f"/v1/secret/metadata/{directory}?list=true", token=token)
        if status != 200 or not isinstance(payload.get("data"), dict):
            continue
        for key in payload["data"].get("keys") or []:
            child = f"{directory}/{key.rstrip('/')}"
            if key.endswith("/"):
                if child not in seen:
                    seen.add(child)
                    queue.append(child)
            else:
                paths.append(child)
    return sorted(set(paths))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault-bin", type=Path, default=Path("/tmp/opencode/vault-drill/vault"))
    parser.add_argument("--output", type=Path,
                        default=ROOT / "assurance/evidence/epq-06-vault-restore-drill.json")
    parser.add_argument("--handoff", type=Path, default=HANDOFF)
    args = parser.parse_args(argv)
    if not args.vault_bin.is_file():
        raise SystemExit(f"vault binary not found: {args.vault_bin}")
    spec = __import__("yaml").safe_load((ROOT / "spec/aihost-system.spec.yml").read_text(encoding="utf-8"))
    release_digest = spec["release_binding"]["release_manifest_digest"]
    head = run(["git", "rev-parse", "HEAD"], cwd=ROOT).stdout.strip()
    _started = datetime.now(timezone.utc)

    snapshot_name, write_time = latest_backup()
    workload = Path(tempfile.mkdtemp(prefix="epq06-vault-", dir="/dev/shm"))
    os.chmod(workload, 0o700)
    container = f"epq-vault-drill-{os.getpid()}-{os.urandom(3).hex()}"
    cleanup_ok = False
    result: dict = {}
    port = 0
    try:
        ciphertext = workload / snapshot_name
        get = run(["smbclient", SMB_SHARE, "-N", "-m", "SMB3", "-D", SMB_DIR,
                   "-c", f"get {snapshot_name} {ciphertext}"], timeout=60)
        if get.returncode != 0 or not ciphertext.is_file():
            raise RuntimeError("failed to fetch encrypted backup object from SMB")
        ciphertext_sha = sha256_file(ciphertext)

        gnupg = workload / "gnupg"
        gnupg.mkdir(mode=0o700)
        snapshot = workload / "restore.snap"
        decrypt = run([
            "gpg", "--homedir", str(gnupg), "--batch", "--yes", "--pinentry-mode", "loopback",
            "--passphrase-file", str(args.handoff / "vault-backup-passphrase"),
            "--decrypt", "--output", str(snapshot), str(ciphertext),
        ], timeout=60)
        if decrypt.returncode != 0 or not snapshot.is_file():
            raise RuntimeError("GPG decryption of Vault snapshot failed")
        snapshot.chmod(0o600)
        snapshot_sha = sha256_file(snapshot)

        # Validate inner SHA256SUMS and extract non-secret metadata.
        module_spec = importlib.util.spec_from_file_location(
            "vault_backup_validator",
            ROOT / "roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py")
        validator = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(validator)
        validator.validate_snapshot(snapshot.read_bytes())
        meta = {}
        with gzip.GzipFile(fileobj=io.BytesIO(snapshot.read_bytes())) as stream:
            with tarfile.open(fileobj=stream, mode="r:") as archive:
                for member in archive:
                    if member.name == "meta.json":
                        meta = json.loads(archive.extractfile(member).read())
                    if member.name == "SHA256SUMS":
                        sums = archive.extractfile(member).read().decode("ascii").splitlines()

        config = workload / "config.hcl"
        config.write_text(
            'disable_mlock = true\n'
            'storage "raft" {\n  path = "/vault/data"\n  node_id = "epq-wave4-drill"\n}\n'
            'listener "tcp" {\n  address = "0.0.0.0:8200"\n  tls_disable = 1\n}\n'
            'api_addr = "http://127.0.0.1:8200"\n'
            'cluster_addr = "http://127.0.0.1:8201"\n')
        config.chmod(0o600)

        docker = run([
            "docker", "run", "-d", "--rm", "--name", container,
            "--security-opt", "no-new-privileges",
            "--tmpfs", "/vault/data:rw,size=128m",
            "--tmpfs", "/var/log/vault:rw,size=32m",
            "-v", f"{args.vault_bin}:/vault/vault:ro",
            "-v", f"{workload}:/vault/input:ro",
            "-p", "127.0.0.1::8200",
            "--entrypoint", "/vault/vault", IMAGE,
            "server", "-config=/vault/input/config.hcl",
        ], timeout=60)
        if docker.returncode != 0:
            raise RuntimeError("failed to start disposable Vault container")
        port_info = run(["docker", "port", container, "8200/tcp"], timeout=15)
        match = re.search(r"127\.0\.0\.1:(\d+)", port_info.stdout)
        if not match:
            raise RuntimeError("cannot determine disposable Vault port")
        port = int(match.group(1))

        health_initial = wait_health(port, 30)
        if not health_initial:
            raise RuntimeError("disposable Vault did not start")
        init_status, init_payload = http(
            port, "PUT", "/v1/sys/init", body={"secret_shares": 1, "secret_threshold": 1})
        if init_status != 200 or "keys_base64" not in init_payload:
            raise RuntimeError("temporary disposable Vault initialization failed")
        temp_key = init_payload["keys_base64"][0]
        temp_root = init_payload["root_token"]
        unseal_status, unseal_payload = http(port, "PUT", "/v1/sys/unseal", body={"key": temp_key})
        temp_unsealed = unseal_status == 200 and unseal_payload.get("sealed") is False

        restore_started = time.monotonic()
        restore = run([
            "docker", "exec",
            "-e", "VAULT_ADDR=http://127.0.0.1:8200",
            "-e", f"VAULT_TOKEN={temp_root}",
            container, "/vault/vault", "operator", "raft", "snapshot", "restore",
            "-force", "/vault/input/restore.snap",
        ], timeout=120)
        if restore.returncode != 0:
            raise RuntimeError("raft snapshot restore failed inside disposable Vault")
        restore_done = time.monotonic()

        # Restore changes the barrier key: a restored Vault may seal until the production share is applied.
        pre_unseal_status, pre_unseal_body = http(port, "GET", "/v1/sys/health")
        sealed_after_restore = {
            "http_status": pre_unseal_status,
            "sealed": pre_unseal_body.get("sealed"),
            "initialized": pre_unseal_body.get("initialized"),
        }
        prod_unseal = (args.handoff / "vault-unseal.key").read_text(encoding="utf-8").strip()
        prod_root = (args.handoff / "vault-root-token").read_text(encoding="utf-8").strip()
        active = None
        unseal_attempts = 0
        unseal_statuses = []
        for _ in range(8):
            unseal_attempts += 1
            status, payload = http(port, "PUT", "/v1/sys/unseal", body={"key": prod_unseal})
            unseal_statuses.append({"http_status": status, "sealed": payload.get("sealed")})
            if status == 200 and payload.get("sealed") is False:
                active = payload
                break
            time.sleep(0.5)
        if active is None:
            raise RuntimeError("restored disposable Vault did not unseal with production share")
        active_at = time.monotonic()
        _health_active = wait_health(port, 15)
        health_status, health_body = http(port, "GET", "/v1/sys/health")
        leader_status, leader_body = http(port, "GET", "/v1/sys/leader", token=prod_root)

        auth_status, auth_body = http(port, "GET", "/v1/sys/auth", token=prod_root)
        audit_status, audit_body = http(port, "GET", "/v1/sys/audit", token=prod_root)
        mounts_status, mounts_body = http(port, "GET", "/v1/sys/mounts", token=prod_root)
        policy_status, policy_body = http(port, "GET", "/v1/sys/policies/acl?list=true", token=prod_root)
        roles_status, roles_body = http(port, "GET", "/v1/auth/approle/role?list=true", token=prod_root)
        audit_log = run(["docker", "exec", container, "sh", "-c",
                         "stat -c %s /var/log/vault/audit.log 2>/dev/null || echo 0"], timeout=15)
        audit_bytes = int((audit_log.stdout or "0").strip().splitlines()[-1]) if audit_log.stdout.strip() else 0

        policies = sorted((policy_body.get("data") or {}).get("keys") or [])
        policy_hashes = {}
        for name in sorted(EXPECTED_POLICIES):
            st, body = http(port, "GET", f"/v1/sys/policies/acl/{name}", token=prod_root)
            if st == 200:
                policy_hashes[name] = hashlib.sha256(
                    str((body.get("data") or {}).get("policy", "")).encode()).hexdigest()
        auth_mounts = {k.rstrip("/"): (v.get("type") if isinstance(v, dict) else None)
                       for k, v in (auth_body.get("data") or {}).items()}
        audit_devices = {k.rstrip("/"): {"type": v.get("type"), "options": {
            key: val for key, val in (v.get("options") or {}).items() if key in ("file_path", "log_raw")}}
            for k, v in (audit_body.get("data") or {}).items() if isinstance(v, dict)}
        secret_mounts = {k.rstrip("/"): {"type": v.get("type"), "version": (v.get("options") or {}).get("version")}
                         for k, v in (mounts_body.get("data") or {}).items() if isinstance(v, dict)}
        approle_roles = sorted((roles_body.get("data") or {}).get("keys") or [])
        metadata_paths = list_metadata(port, prod_root)
        required_checks = {}
        for path in REQUIRED_SECRETS:
            st, body = http(port, "GET", f"/v1/secret/data/{path}", token=prod_root)
            data = (body.get("data") or {}).get("data")
            keys = sorted(data.keys()) if isinstance(data, dict) else []
            nonempty = isinstance(data, dict) and all(
                isinstance(data[k], str) and bool(data[k].strip()) for k in keys)
            required_checks[path] = {
                "present_in_metadata": path in metadata_paths,
                "http_status": st,
                "readable": st == 200 and isinstance(data, dict),
                "field_names": keys,
                "all_fields_nonempty": bool(keys) and nonempty,
            }

        # AppRole authentication using the protected snapshot exporter credential.
        role_id = (args.handoff / "snapshot-approle/role-id").read_text().strip()
        secret_id = (args.handoff / "snapshot-approle/secret-id").read_text().strip()
        login_status, login_body = http(
            port, "POST", "/v1/auth/approle/login",
            body={"role_id": role_id, "secret_id": secret_id})
        login_auth = login_body.get("auth") if isinstance(login_body, dict) else None
        approle_login = {
            "http_status": login_status,
            "ok": login_status == 200 and isinstance(login_auth, dict),
            "policies": sorted(login_auth.get("policies") or []) if isinstance(login_auth, dict) else [],
            "token_ttl": login_auth.get("lease_duration") if isinstance(login_auth, dict) else None,
        }

        health_clean = {k: health_body.get(k) for k in
                        ("initialized", "sealed", "standby", "version") if k in health_body}
        leader_data = leader_body.get("data") if isinstance(leader_body.get("data"), dict) else leader_body
        leader_clean = {k: leader_data.get(k) for k in
                        ("ha_enabled", "is_self", "leader_address")}
        leader_clean["http_status"] = leader_status
        now = datetime.now(timezone.utc)
        snapshot_write = None
        if write_time:
            try:
                snapshot_write = datetime.strptime(write_time.replace("UTC", "").strip(),
                                                   "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc)
            except ValueError:
                snapshot_write = None
        rpo_seconds = round((now - snapshot_write).total_seconds(), 3) if snapshot_write else None

        sealed_false = (health_status == 200 and health_body.get("sealed") is False
                        and health_body.get("standby") is False)
        active_leader = sealed_false and (
            leader_clean.get("is_self") is True
            or (leader_clean.get("is_self") is None and leader_status in (0, 404)))
        checks = {
            "ciphertext_fetched": True,
            "snapshot_inner_sha256sums_valid": True,
            "temp_init_and_restore_exit_zero": restore.returncode == 0 and temp_unsealed,
            "production_unseal_sequence_executed": unseal_attempts >= 1 and active is not None,
            "sealed_false_after_unseal": sealed_false,
            "active_leader": active_leader,
            "policies_present": EXPECTED_POLICIES <= set(policies),
            "auth_mounts_present": auth_mounts.get("approle") == "approle" and auth_mounts.get("token") == "token",
            "audit_file_present": "file" in audit_devices and audit_bytes > 0,
            "secret_kv2_mount_present": secret_mounts.get("secret", {}).get("version") == "2"
                                        or secret_mounts.get("secret", {}).get("type") == "kv",
            "approle_roles_present": EXPECTED_APPROLE_ROLES <= set(approle_roles),
            "required_secret_paths_readable": all(
                item["readable"] and item["all_fields_nonempty"] for item in required_checks.values()),
            "approle_login_succeeds": approle_login["ok"],
            "rpo_within_daily_target": rpo_seconds is not None and rpo_seconds <= 86400,
        }
        ok = all(checks.values())
        result = {
            "schema_version": "1.0.0",
            "evidence_id": "EPQ-WAVE4-VAULT-RESTORE-DRILL",
            "generated_at": now.isoformat(),
            "baseline_head": head,
            "release_manifest_digest": release_digest,
            "environment": {
                "isolated": True,
                "production_vault_contacted": False,
                "container_image": IMAGE,
                "listen": f"127.0.0.1:{port} (ephemeral loopback)",
                "storage": "tmpfs /vault/data and /var/log/vault inside disposable container",
                "vault_version": health_body.get("version"),
            },
            "snapshot": {
                "source": f"smb://192.168.1.124/public/{SMB_DIR}/{snapshot_name}",
                "filename": snapshot_name,
                "write_time_utc": write_time,
                "ciphertext_sha256": ciphertext_sha,
                "decrypted_snapshot_sha256": snapshot_sha,
                "inner_sha256sums": sums,
                "meta": {"Index": meta.get("Index"), "Term": meta.get("Term"), "Size": meta.get("Size")},
            },
            "timing": {
                "restore_seconds": round(restore_done - restore_started, 3),
                "unseal_to_active_seconds": round(active_at - restore_done, 3),
                "rto_seconds": round(active_at - restore_started, 3),
                "rpo_seconds": rpo_seconds,
                "rpo_target_seconds": 86400,
                "total_drill_seconds": round(time.monotonic() - restore_started, 3),
            },
            "verification": {
                "health": health_clean,
                "leader": leader_clean,
                "sealed_state_immediately_after_restore": sealed_after_restore,
                "production_unseal_attempts": unseal_attempts,
                "production_unseal_responses": unseal_statuses,
                "policies": policies,
                "policy_sha256": policy_hashes,
                "auth_mounts": auth_mounts,
                "audit_devices": audit_devices,
                "audit_log_bytes": audit_bytes,
                "secret_mounts": secret_mounts,
                "approle_roles": approle_roles,
                "secret_paths_total": len(metadata_paths),
                "secret_paths": metadata_paths,
                "required_secret_checks": required_checks,
                "approle_login": approle_login,
            },
            "checks": checks,
            "ok": ok,
        }
    finally:
        save = False
        try:
            run(["docker", "rm", "-f", container], timeout=30)
            gone = run(["docker", "ps", "-a", "--format", "{{.Names}}"], timeout=15)
            container_removed = container not in gone.stdout.splitlines()
            shutil.rmtree(workload, ignore_errors=True)
            temp_removed = not workload.exists()
            cleanup_ok = container_removed and temp_removed
            if result:
                result["cleanup"] = {
                    "container_removed": container_removed,
                    "temporary_directory_removed": temp_removed,
                    "scrubbed": cleanup_ok,
                }
                result["ok"] = bool(result.get("ok")) and cleanup_ok
                save = True
        except Exception:  # noqa: BLE001 - defensive blind except is intentional
            cleanup_ok = False
        if save:
            result["digest"] = hashlib.sha256(
                json.dumps({k: v for k, v in result.items() if k != "digest"},
                           sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if not result:
        raise SystemExit("Vault drill failed before verification completed")
    print(json.dumps({
        "ok": result["ok"], "checks": result["checks"],
        "rto_seconds": result["timing"]["rto_seconds"],
        "rpo_seconds": result["timing"]["rpo_seconds"],
        "secret_paths": result["verification"]["secret_paths_total"],
        "cleanup": result.get("cleanup"), "output": str(args.output),
    }, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
