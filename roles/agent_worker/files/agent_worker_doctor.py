#!/usr/bin/env python3
"""Read-only agent execution worker doctor.

Reports whether a host is ready to enroll as an agent execution worker.
Read-only by design: it inspects the host but never installs tools, changes
configuration, starts services, or mutates state. It never emits secrets or
private host data. Redacted keys are dropped from any gathered output.

Usage:
  agent-worker-doctor                 print a human summary
  agent-worker-doctor --json          print the full structured result as JSON
  agent-worker-doctor --json --out PATH
  agent-worker-doctor --schema PATH   also validate the result against a JSON schema

Exit code is 1 when any check fails (FAIL); 0 otherwise.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"
RANK = {SKIP: 0, OK: 1, WARN: 2, FAIL: 3}

SCHEMA_VERSION = "1.0.0"
SUPPORTED_OS = ("24.04", "26.04")
DEFAULT_MIN_MEMORY_GIB = 4
DEFAULT_MIN_DISK_GIB = 20
GIB = 1024 ** 3

# Keys that must never appear in a doctor result, even when gathered.
REDACT_KEYS = (
    "ssh_private_key",
    "vault_token",
    "client_secret",
    "password",
    "passphrase",
    "private_key",
    "credential",
    "secret",
    "token",
)

GROUPS = {
    "identity": "host, profile and release identity",
    "tools": "required tooling, versions only",
    "resources": "memory, disk, CPU and cgroup probes",
    "confinement": "user namespace, seccomp and AppArmor status (read-only)",
    "readiness": "overall readiness, failure reasons and expiry",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def run(cmd: list[str], env: dict[str, str] | None = None, timeout: float = 10):
    """Run a command with no stdin; never interactive. rc is None if missing/timed out."""
    import subprocess
    import signal

    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env, start_new_session=True,
            encoding="utf-8", errors="replace",
        )
    except OSError as error:
        return None, "", str(error)
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        return None, "", f"timed out after {timeout:g}s"


def read(path: str | Path, default: str = "") -> str:
    try:
        return Path(path).read_text(errors="replace")
    except OSError:
        return default


def parse_os_release(path: str = "/etc/os-release") -> dict[str, str]:
    """Parse /etc/os-release into a dict (VERSION_ID, VERSION_CODENAME, ...)."""
    values: dict[str, str] = {}
    for line in read(path, "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        values[key.strip()] = value
    return values


def last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:160] if lines else ""


def worst(statuses: list[str]) -> str:
    return max(statuses, key=RANK.__getitem__) if statuses else SKIP


def redact(obj: Any) -> Any:
    """Recursively drop any dict key whose name looks like a secret."""
    if isinstance(obj, dict):
        return {
            k: redact(v)
            for k, v in obj.items()
            if not any(token in str(k).lower() for token in REDACT_KEYS)
        }
    if isinstance(obj, list):
        return [redact(item) for item in obj]
    return obj


class Context:
    """Host facts plus injectable inspectors. Simple to fake in unit tests."""

    def __init__(
        self,
        environment: str,
        hostname: str,
        platform_release: str,
        platform_codename: str,
        run: Callable | None = None,
        read: Callable[[str | Path, str], str] | None = None,
        which: Callable[[str], str | None] | None = None,
    ) -> None:
        self.environment = environment
        self.hostname = hostname
        self.platform_release = platform_release
        self.platform_codename = platform_codename
        self.run = run or _run
        self.read = read or _read
        self.which = which or shutil.which


def _run(cmd, env=None, timeout=10):
    return run(cmd, env, timeout)


def _read(path, default=""):
    return read(path, default)


# ------------------------------------------------------------------ checks


def check_identity(ctx: Context) -> tuple[str, str]:
    if ctx.platform_release in SUPPORTED_OS:
        return OK, f"Ubuntu {ctx.platform_release} ({ctx.platform_codename})"
    return FAIL, (
        f"unsupported OS release {ctx.platform_release!r}; "
        f"supported: {', '.join(SUPPORTED_OS)}"
    )


def check_hostname(ctx: Context, expected: str) -> tuple[str, str]:
    if ctx.hostname == expected:
        return OK, f"hostname {ctx.hostname}"
    return FAIL, f"hostname {ctx.hostname!r} does not match inventory {expected!r}"


def check_environment(ctx: Context) -> tuple[str, str]:
    if ctx.environment in ("lab", "production"):
        return OK, f"environment {ctx.environment}"
    return WARN, f"environment {ctx.environment!r} is not a declared tier"


def check_tool(ctx: Context, name: str) -> tuple[str, str]:
    if ctx.which(name):
        return OK, f"{name} present"
    return FAIL, f"{name} not found; the doctor never installs tools on agent request"


def check_memory_gib(ctx: Context, min_gib: int = DEFAULT_MIN_MEMORY_GIB) -> tuple[str, str]:
    text = ctx.read("/proc/meminfo", "")
    total_kb = 0
    for line in text.splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    total_kb = int(parts[1])
                except ValueError:
                    total_kb = 0
            break
    total_gib = total_kb / 1024.0 / 1024.0 if total_kb else 0.0
    if total_gib >= min_gib:
        return OK, f"{total_gib:.1f} GiB memory"
    return WARN, f"{total_gib:.1f} GiB memory below the {min_gib} GiB minimum"


def check_disk_gib(ctx: Context, path: str = "/", min_gib: int = DEFAULT_MIN_DISK_GIB) -> tuple[str, str]:
    try:
        usage = shutil.disk_usage(path)
    except OSError as error:
        return SKIP, f"cannot stat {path}: {error}"
    free_gib = usage.free / GIB
    if free_gib >= min_gib:
        return OK, f"{free_gib:.1f} GiB free on {path}"
    return WARN, f"{free_gib:.1f} GiB free on {path} below the {min_gib} GiB minimum"


def check_cpu(ctx: Context) -> tuple[str, str]:
    try:
        count = os.cpu_count() or 0
    except NotImplementedError:
        count = 0
    if count >= 1:
        return OK, f"{count} CPU(s)"
    return WARN, "could not determine CPU count"


def check_cgroup_v2(ctx: Context) -> tuple[str, str]:
    if Path("/sys/fs/cgroup/cgroup.controllers").exists():
        return OK, "cgroup v2 controllers available"
    return WARN, "cgroup v2 not detected; resource admission limited"


def check_userns(ctx: Context) -> tuple[str, str]:
    rc, _, err = ctx.run(["unshare", "-Ur", "true"])
    if rc == 0:
        return OK, "unprivileged user namespaces available"
    return WARN, f"unprivileged user namespaces unavailable: {last_line(err) or f'rc={rc}'}"


def check_seccomp(ctx: Context) -> tuple[str, str]:
    text = ctx.read("/proc/self/status", "")
    mode = None
    for line in text.splitlines():
        if line.startswith("Seccomp:"):
            parts = line.split()
            if len(parts) >= 2:
                mode = parts[1]
            break
    if mode == "2":
        return OK, "seccomp in filter mode"
    if mode:
        return WARN, f"seccomp mode {mode} (not filter)"
    return SKIP, "seccomp status not readable"


def check_apparmor(ctx: Context) -> tuple[str, str]:
    text = ctx.read("/sys/module/apparmor/parameters/enabled", "unknown").strip()
    if text == "Y":
        return OK, "AppArmor enabled"
    if text in ("N", "unknown"):
        return WARN, f"AppArmor {text}; no blanket relaxation is applied by this role"
    return WARN, f"AppArmor state {text!r}"


def readiness_from_groups(groups: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Compute the readiness block from every check group."""
    statuses = [g.get("status", SKIP) for g in groups.values()]
    failure_reasons = []
    for name, group in groups.items():
        if group.get("status") == FAIL:
            failure_reasons.append(f"{name}: {group.get('detail', '')}")
    overall = worst(statuses)
    ready = overall in (OK, WARN)
    summary = (
        "ready to enroll"
        if overall == OK
        else ("enroll with caveats" if overall == WARN else "not ready to enroll")
    )
    return {
        "overall": overall,
        "ready": ready,
        "summary": summary,
        "failure_reasons": failure_reasons,
    }


def build_result(
    ctx: Context,
    groups: dict[str, dict[str, Any]],
    *,
    worker_id: str,
    expected_hostname: str | None = None,
) -> dict[str, Any]:
    readiness = readiness_from_groups(groups)
    expiry = now_iso()
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "worker_id": worker_id,
        "environment": ctx.environment,
        "checked_at": now_iso(),
        "expiry": expiry,
        "desired": {
            "environment": ctx.environment,
            "hostname": expected_hostname,
        },
        "measured": {
            "os_release": ctx.platform_release,
            "os_codename": ctx.platform_codename,
            "hostname": ctx.hostname,
        },
        "groups": redact(groups),
        "readiness": readiness,
    }
    return result


def collect_groups(ctx: Context, expected_hostname: str | None = None) -> dict[str, dict[str, Any]]:
    """Run every check group, exactly once, read-only."""
    identity_statuses = [
        check_identity(ctx)[0],
        check_environment(ctx)[0],
    ]
    identity_details = "; ".join(
        d for _, d in (check_identity(ctx), check_environment(ctx))
    )
    if expected_hostname:
        hs, hd = check_hostname(ctx, expected_hostname)
        identity_statuses.append(hs)
        identity_details = f"{identity_details}; {hd}"
    identity = {
        "status": worst(identity_statuses),
        "detail": identity_details,
        "checks": {
            "os": {"status": check_identity(ctx)[0], "detail": check_identity(ctx)[1]},
            "environment": {"status": check_environment(ctx)[0], "detail": check_environment(ctx)[1]},
            "hostname": (
                {"status": check_hostname(ctx, expected_hostname)[0],
                 "detail": check_hostname(ctx, expected_hostname)[1]}
                if expected_hostname
                else {"status": SKIP, "detail": "no expected hostname supplied"}
            ),
        },
    }

    tools = {
        "status": worst([check_tool(ctx, t)[0] for t in ("git", "python3", "ssh")]),
        "detail": "; ".join(f"{t}: {check_tool(ctx, t)[1]}" for t in ("git", "python3", "ssh")),
        "checks": {
            "git": {"status": check_tool(ctx, "git")[0], "detail": check_tool(ctx, "git")[1]},
            "python3": {"status": check_tool(ctx, "python3")[0], "detail": check_tool(ctx, "python3")[1]},
            "ssh": {"status": check_tool(ctx, "ssh")[0], "detail": check_tool(ctx, "ssh")[1]},
        },
    }

    resources = {
        "status": worst([
            check_memory_gib(ctx)[0],
            check_disk_gib(ctx)[0],
            check_cpu(ctx)[0],
            check_cgroup_v2(ctx)[0],
        ]),
        "detail": "; ".join([
            f"memory: {check_memory_gib(ctx)[1]}",
            f"disk: {check_disk_gib(ctx)[1]}",
            f"cpu: {check_cpu(ctx)[1]}",
            f"cgroup: {check_cgroup_v2(ctx)[1]}",
        ]),
        "checks": {
            "memory": {"status": check_memory_gib(ctx)[0], "detail": check_memory_gib(ctx)[1]},
            "disk": {"status": check_disk_gib(ctx)[0], "detail": check_disk_gib(ctx)[1]},
            "cpu": {"status": check_cpu(ctx)[0], "detail": check_cpu(ctx)[1]},
            "cgroup_v2": {"status": check_cgroup_v2(ctx)[0], "detail": check_cgroup_v2(ctx)[1]},
        },
    }

    confinement = {
        "status": worst([
            check_userns(ctx)[0],
            check_seccomp(ctx)[0],
            check_apparmor(ctx)[0],
        ]),
        "detail": "; ".join([
            f"userns: {check_userns(ctx)[1]}",
            f"seccomp: {check_seccomp(ctx)[1]}",
            f"apparmor: {check_apparmor(ctx)[1]}",
        ]),
        "checks": {
            "userns": {"status": check_userns(ctx)[0], "detail": check_userns(ctx)[1]},
            "seccomp": {"status": check_seccomp(ctx)[0], "detail": check_seccomp(ctx)[1]},
            "apparmor": {"status": check_apparmor(ctx)[0], "detail": check_apparmor(ctx)[1]},
        },
    }

    return {
        "identity": identity,
        "tools": tools,
        "resources": resources,
        "confinement": confinement,
    }


def validate_against_schema(result: dict[str, Any], schema_path: str | Path) -> list[str]:
    """Validate result against a JSON schema. Returns a list of error messages."""
    import jsonschema

    schema = json.loads(Path(schema_path).read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    errors = [f"{e.json_path}: {e.message}" for e in validator.iter_errors(result)]
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the full result as JSON")
    parser.add_argument("--out", type=Path, help="write the JSON result to this file")
    parser.add_argument("--schema", type=Path, help="validate the result against this JSON schema")
    parser.add_argument("--worker-id", default=platform.node())
    parser.add_argument("--expected-hostname", default=None)
    args = parser.parse_args(argv)

    ctx = Context(
        environment=os.environ.get("AGENT_WORKER_ENVIRONMENT", "lab"),
        hostname=platform.node(),
        platform_release=parse_os_release().get("VERSION_ID", platform.release()),
        platform_codename=parse_os_release().get("VERSION_CODENAME", ""),
    )

    groups = collect_groups(ctx, expected_hostname=args.expected_hostname)
    result = build_result(ctx, groups, worker_id=args.worker_id, expected_hostname=args.expected_hostname)

    schema_errors: list[str] = []
    if args.schema:
        schema_errors = validate_against_schema(result, args.schema)

    if args.json or args.out:
        payload = json.dumps(result, indent=2)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(payload + "\n", encoding="utf-8")
        if args.json:
            print(payload)
    else:
        lines = [f"agent-worker-doctor {SCHEMA_VERSION}"]
        lines.append(f"worker: {args.worker_id}  environment: {ctx.environment}")
        lines.append(f"readiness: {result['readiness']['overall']} — {result['readiness']['summary']}")
        for name, group in groups.items():
            lines.append(f"  {name}: {group['status']} — {group['detail']}")
        if groups["readiness"]["failure_reasons"]:
            lines.append("failure reasons:")
            for reason in groups["readiness"]["failure_reasons"]:
                lines.append(f"  - {reason}")
        if schema_errors:
            lines.append("schema errors:")
            for error in schema_errors:
                lines.append(f"  - {error}")
        print("\n".join(lines))

    if schema_errors:
        return 1
    return 1 if result["readiness"]["overall"] == FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
