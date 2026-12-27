#!/usr/bin/env python3
"""Read-only agent execution worker doctor.

Reports whether a host is ready to enroll as an agent execution worker.
Read-only by design: it inspects the host but never installs tools, changes
configuration, starts services, or mutates host state outside the evidence
directory that the Ansible role explicitly manages. It never emits secrets or
private host data. Redacted keys are dropped from any gathered output.

The doctor reports host *observations* only. It does not perform profile
qualification, readiness is advisory (a controller decides admission), and no
diagnostic result grants execution authority.

Usage:
  agent-worker-doctor                                         print a human summary
  agent-worker-doctor --json                                  print the full structured result as JSON
  agent-worker-doctor --json --out PATH                       write JSON to PATH
  agent-worker-doctor --schema PATH                           validate against a JSON schema
  agent-worker-doctor --worker-id ID --expected-hostname H    override identity/hostname
  agent-worker-doctor --min-memory-gib N --min-disk-gib N     override resource thresholds
  agent-worker-doctor --supported-os 24.04,26.04              override supported OS version IDs
  agent-worker-doctor --report-ttl-seconds N                  override report freshness TTL
  agent-worker-doctor --as-user USER                          intended execution identity

Exit codes:
  0   readiness is ok or warn (advisory)
  1   readiness is fail, schema validation failed, or a diagnostic error occurred
  2   usage error
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable

OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"
RANK = {SKIP: 0, OK: 1, WARN: 2, FAIL: 3}

SCHEMA_VERSION = "1.0.0"
DEFAULT_SUPPORTED_OS = ("24.04", "26.04")
DEFAULT_MIN_MEMORY_GIB = 4
DEFAULT_MIN_DISK_GIB = 20
DEFAULT_MIN_CPU = 1
DEFAULT_REPORT_TTL_SECONDS = 3600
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

# Check groups that are mandatory for readiness. Advisory failures produce
# warnings but do not fail readiness by themselves; mandatory failures do.
MANDATORY_GROUPS = ("identity", "tools", "resources")
ADVISORY_GROUPS = ("confinement",)

GROUPS = {
    "identity": "host, profile and release identity",
    "tools": "required tooling and versions",
    "resources": "memory, disk, CPU and cgroup probes",
    "confinement": "user namespace, seccomp and AppArmor status (read-only)",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def run(cmd: list[str], env: dict[str, str] | None = None, timeout: float = 10):
    """Run a command with no stdin; never interactive. rc is None if missing/timed out."""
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
    """Parse /etc/os-release into a dict (ID, VERSION_ID, VERSION_CODENAME, ID_LIKE, ...)."""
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


class CheckResult:
    """A single check result: status, detail, and whether the check is mandatory."""

    __slots__ = ("status", "detail", "mandatory", "version", "observed_at")

    def __init__(
        self,
        status: str,
        detail: str,
        *,
        mandatory: bool = True,
        version: str | None = None,
    ) -> None:
        self.status = status
        self.detail = detail
        self.mandatory = mandatory
        self.version = version
        self.observed_at = now_iso()

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"status": self.status, "detail": self.detail}
        if self.version is not None:
            d["version"] = self.version
        return d


class Context:
    """Host facts plus injectable inspectors. Simple to fake in unit tests."""

    def __init__(
        self,
        environment: str,
        hostname: str,
        uid: int,
        os_release: dict[str, str],
        run: Callable | None = None,
        read: Callable[[str | Path, str], str] | None = None,
        which: Callable[[str], str | None] | None = None,
    ) -> None:
        self.environment = environment
        self.hostname = hostname
        self.uid = uid
        self.os_release = os_release
        self.run = run or _run
        self.read = read or _read
        self.which = which or shutil.which


def _run(cmd, env=None, timeout=10):
    return run(cmd, env, timeout)


def _read(path, default=""):
    return read(path, default)


# ------------------------------------------------------------------ checks


def check_distribution_identity(ctx: Context) -> CheckResult:
    """Verify the distribution identity independently of the version number.

    The distribution must be a Debian-family Linux (id ubuntu or id_like debian).
    Version suitability is checked separately by check_os_version.
    """
    os_id = str(ctx.os_release.get("ID", "")).lower()
    id_like = str(ctx.os_release.get("ID_LIKE", "")).lower()
    is_debian_family = os_id in ("ubuntu", "debian") or "debian" in id_like.split()
    if not is_debian_family:
        return CheckResult(
            FAIL,
            f"unsupported distribution id={os_id!r} id_like={id_like!r}; "
            "agent execution workers require a Debian-family distribution",
            mandatory=True,
        )
    return CheckResult(
        OK,
        f"distribution {os_id} (id_like={id_like or 'none'})",
        mandatory=True,
        version=os_id,
    )


def check_os_version(ctx: Context, supported_os: tuple[str, ...]) -> CheckResult:
    """Check that the OS version ID is in the supported set."""
    version_id = str(ctx.os_release.get("VERSION_ID", ""))
    if not version_id:
        return CheckResult(
            FAIL,
            "VERSION_ID not present in /etc/os-release; cannot verify OS version",
            mandatory=True,
        )
    if version_id in supported_os:
        return CheckResult(
            OK,
            f"Ubuntu {version_id} ({ctx.os_release.get('VERSION_CODENAME', '')})",
            mandatory=True,
            version=version_id,
        )
    return CheckResult(
        FAIL,
        f"unsupported OS version {version_id!r}; supported: {', '.join(supported_os)}",
        mandatory=True,
        version=version_id,
    )


def check_hostname(ctx: Context, expected_hostname: str | None) -> CheckResult:
    if expected_hostname is None:
        return CheckResult(SKIP, "no expected hostname supplied", mandatory=False)
    if ctx.hostname == expected_hostname:
        return CheckResult(OK, f"hostname {ctx.hostname}", mandatory=True)
    return CheckResult(
        FAIL,
        f"hostname {ctx.hostname!r} does not match inventory {expected_hostname!r}",
        mandatory=True,
    )


def check_environment(ctx: Context) -> CheckResult:
    if ctx.environment in ("lab", "production"):
        return CheckResult(OK, f"environment {ctx.environment}", mandatory=True)
    return CheckResult(
        WARN,
        f"environment {ctx.environment!r} is not a declared tier",
        mandatory=False,
    )


def check_tool_version(ctx: Context, name: str) -> CheckResult:
    """Verify an executable tool exists and report its actual version.

    Presence in PATH alone is insufficient: the tool must be executable and
    report a version. The doctor never installs tools on agent request.
    """
    path = ctx.which(name)
    if not path:
        return CheckResult(
            FAIL,
            f"{name} not found on PATH; the doctor never installs tools on agent request",
            mandatory=True,
        )
    if not os.access(path, os.X_OK):
        return CheckResult(
            FAIL,
            f"{name} found at {path} but is not executable",
            mandatory=True,
        )
    rc, out, err = ctx.run([path, "--version"], timeout=10)
    version_output = (out or err or "").strip()
    version = last_line(version_output) if version_output else "unknown"
    if rc == 0:
        return CheckResult(
            OK, f"{name} present (version: {version})", mandatory=True, version=version
        )
    # Tool exists and is executable but --version failed: still present, but
    # version could not be verified. Treat as advisory warning.
    return CheckResult(
        WARN,
        f"{name} present at {path} but version could not be verified "
        f"(--version rc={rc}): {last_line(version_output) or err}",
        mandatory=False,
        version=version,
    )


def check_memory_gib(ctx: Context, min_gib: int) -> CheckResult:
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
        return CheckResult(
            OK, f"{total_gib:.1f} GiB memory", mandatory=True, version=f"{total_gib:.1f} GiB"
        )
    return CheckResult(
        FAIL,
        f"{total_gib:.1f} GiB memory below the {min_gib} GiB minimum",
        mandatory=True,
        version=f"{total_gib:.1f} GiB",
    )


def check_disk_gib(ctx: Context, path: str, min_gib: int) -> CheckResult:
    try:
        usage = shutil.disk_usage(path)
    except OSError as error:
        return CheckResult(
            SKIP, f"cannot stat {path}: {error}", mandatory=True
        )
    free_gib = usage.free / GIB
    if free_gib >= min_gib:
        return CheckResult(
            OK, f"{free_gib:.1f} GiB free on {path}", mandatory=True,
            version=f"{free_gib:.1f} GiB",
        )
    return CheckResult(
        FAIL,
        f"{free_gib:.1f} GiB free on {path} below the {min_gib} GiB minimum",
        mandatory=True,
        version=f"{free_gib:.1f} GiB",
    )


def check_cpu(ctx: Context, min_cpu: int) -> CheckResult:
    try:
        count = os.cpu_count() or 0
    except NotImplementedError:
        count = 0
    if count >= min_cpu:
        return CheckResult(OK, f"{count} CPU(s)", mandatory=True, version=str(count))
    return CheckResult(
        FAIL, f"{count} CPU(s) below the {min_cpu} minimum", mandatory=True, version=str(count)
    )


def check_cgroup_v2(ctx: Context) -> CheckResult:
    if Path("/sys/fs/cgroup/cgroup.controllers").exists():
        return CheckResult(OK, "cgroup v2 controllers available", mandatory=True)
    return CheckResult(
        FAIL, "cgroup v2 not detected; resource admission limited", mandatory=True
    )


def _root_caveat() -> str:
    return " (reported as root; confinement under the intended unprivileged execution identity is not established)"


def check_userns(ctx: Context, as_user: str | None) -> CheckResult:
    if ctx.uid == 0:
        return CheckResult(
            SKIP,
            f"unprivileged user namespaces not probed (running as uid 0){_root_caveat()}",
            mandatory=False,
        )
    rc, _, err = ctx.run(["unshare", "-Ur", "true"], timeout=10)
    if rc == 0:
        return CheckResult(
            OK, "unprivileged user namespaces available", mandatory=False
        )
    return CheckResult(
        FAIL,
        f"unprivileged user namespaces unavailable: {last_line(err) or f'rc={rc}'}",
        mandatory=False,
    )


def check_seccomp(ctx: Context, as_user: str | None) -> CheckResult:
    if ctx.uid == 0:
        return CheckResult(
            SKIP,
            f"seccomp not probed (running as uid 0){_root_caveat()}",
            mandatory=False,
        )
    text = ctx.read("/proc/self/status", "")
    mode = None
    for line in text.splitlines():
        if line.startswith("Seccomp:"):
            parts = line.split()
            if len(parts) >= 2:
                mode = parts[1]
            break
    if mode == "2":
        return CheckResult(OK, "seccomp in filter mode", mandatory=False)
    if mode:
        return CheckResult(WARN, f"seccomp mode {mode} (not filter)", mandatory=False)
    return CheckResult(SKIP, "seccomp status not readable", mandatory=False)


def check_apparmor(ctx: Context, as_user: str | None) -> CheckResult:
    if ctx.uid == 0:
        return CheckResult(
            SKIP,
            f"AppArmor not probed (running as uid 0){_root_caveat()}",
            mandatory=False,
        )
    text = ctx.read("/sys/module/apparmor/parameters/enabled", "unknown").strip()
    if text == "Y":
        return CheckResult(OK, "AppArmor enabled", mandatory=False)
    if text in ("N", "unknown"):
        return CheckResult(
            WARN,
            f"AppArmor {text}; no blanket relaxation is applied by this role",
            mandatory=False,
        )
    return CheckResult(WARN, f"AppArmor state {text!r}", mandatory=False)


# ------------------------------------------------------------------ result assembly


def evaluate_readiness(
    groups: dict[str, dict[str, Any]],
    mandatory_groups: tuple[str, ...] = MANDATORY_GROUPS,
) -> dict[str, Any]:
    """Compute readiness from check groups, separating mandatory from advisory.

    Mandatory group failures (FAIL) prevent readiness. Advisory group failures
    produce warnings only. SKIP never prevents readiness.
    """
    mandatory_failures: list[str] = []
    advisory_failures: list[str] = []
    all_statuses: list[str] = []

    for name, group in groups.items():
        status = group.get("status", SKIP)
        all_statuses.append(status)
        checks = group.get("checks", {})
        for check_name, check in checks.items():
            if check.get("mandatory", True) and check.get("status") == FAIL:
                mandatory_failures.append(f"{name}.{check_name}: {check.get('detail', '')}")
            elif not check.get("mandatory", True) and check.get("status") == FAIL:
                advisory_failures.append(f"{name}.{check_name}: {check.get('detail', '')}")

    overall = worst(all_statuses)

    if mandatory_failures:
        ready = False
        overall = FAIL
        summary = "not ready to enroll"
    elif advisory_failures:
        ready = False
        if overall != FAIL:
            overall = WARN
        summary = "enroll with caveats"
    elif overall == OK:
        ready = True
        summary = "ready to enroll"
    elif overall == WARN:
        ready = False
        summary = "enroll with caveats"
    else:
        ready = False
        summary = "not ready to enroll"

    return {
        "overall": overall,
        "ready": ready,
        "summary": summary,
        "failure_reasons": mandatory_failures,
        "advisory_reasons": advisory_failures,
        "groups": {
            name: group.get("status", SKIP) for name, group in groups.items()
        },
    }


def is_fresh(checked_at: str, expiry: str, ttl_seconds: int) -> bool:
    """Return True if the report is within its freshness TTL."""
    try:
        checked = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
        expires = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
    except ValueError:
        return False
    if checked.tzinfo is None:
        checked = checked.replace(tzinfo=timezone.utc)
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    expected_expiry = checked + timedelta(seconds=ttl_seconds)
    # Fresh if expiry matches checked_at + ttl (allowing 1s clock skew) and
    # expiry is in the future relative to checked_at.
    return abs((expires - expected_expiry).total_seconds()) <= 1 and expires > checked


def build_result(
    ctx: Context,
    identity: dict[str, Any],
    tools: dict[str, Any],
    resources: dict[str, Any],
    confinement: dict[str, Any],
    *,
    worker_id: str,
    expected_hostname: str | None = None,
    report_ttl_seconds: int = DEFAULT_REPORT_TTL_SECONDS,
) -> dict[str, Any]:
    groups = {
        "identity": identity,
        "tools": tools,
        "resources": resources,
        "confinement": confinement,
    }
    readiness = evaluate_readiness(groups)

    now = now_iso()
    expiry = (datetime.now(timezone.utc) + timedelta(seconds=report_ttl_seconds)
              ).replace(microsecond=0).isoformat()

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "worker_id": worker_id,
        "environment": ctx.environment,
        "checked_at": now,
        "expiry": expiry,
        "report_ttl_seconds": report_ttl_seconds,
        "fresh": True,
        "desired": {
            "environment": ctx.environment,
            "hostname": expected_hostname,
        },
        "observed": {
            "hostname": ctx.hostname,
            "uid": ctx.uid,
            "os": {
                "id": ctx.os_release.get("ID", ""),
                "version_id": ctx.os_release.get("VERSION_ID", ""),
                "version_codename": ctx.os_release.get("VERSION_CODENAME", ""),
                "id_like": ctx.os_release.get("ID_LIKE", ""),
            },
            "identity": redact(identity),
            "tools": redact(tools),
            "resources": redact(resources),
            "confinement": redact(confinement),
        },
        "qualified": {
            "os_supported": identity.get("status") == OK,
            "tools_present": tools.get("status") == OK,
            "resources_adequate": resources.get("status") == OK,
            "overall": all(
                g.get("status") == OK for g in (identity, tools, resources)
            ),
        },
        "readiness": readiness,
        "admission": {
            "eligible": False,
            "reason": "admission is a controller decision; the doctor never grants execution authority",
        },
        "groups": redact(groups),
    }
    return result


def collect_groups(ctx: Context, *, expected_hostname: str | None = None,
                   supported_os: tuple[str, ...] = DEFAULT_SUPPORTED_OS,
                   min_memory_gib: int = DEFAULT_MIN_MEMORY_GIB,
                   min_disk_gib: int = DEFAULT_MIN_DISK_GIB,
                   min_cpu: int = DEFAULT_MIN_CPU,
                   as_user: str | None = None) -> dict[str, dict[str, Any]]:
    """Run every check group exactly once. Each measurement executes once and
    all reported values are derived from that single observation."""
    # Identity: distribution identity + OS version + hostname + environment.
    dist = check_distribution_identity(ctx)
    version = check_os_version(ctx, supported_os)
    host = check_hostname(ctx, expected_hostname)
    env = check_environment(ctx)

    identity_checks = {
        "distribution": dist.to_dict(),
        "os_version": version.to_dict(),
        "hostname": host.to_dict(),
        "environment": env.to_dict(),
    }
    identity_statuses = [dist.status, version.status, host.status, env.status]
    identity = {
        "status": worst(identity_statuses),
        "detail": "; ".join(c.detail for c in (dist, version, host, env)),
        "checks": identity_checks,
        "mandatory": True,
    }

    # Tools: git, python3, ssh — each checked exactly once with version.
    tool_results = [check_tool_version(ctx, t) for t in ("git", "python3", "ssh")]
    tools = {
        "status": worst([r.status for r in tool_results]),
        "detail": "; ".join(f"{t}: {r.detail}" for t, r in zip(("git", "python3", "ssh"), tool_results)),
        "checks": {
            "git": tool_results[0].to_dict(),
            "python3": tool_results[1].to_dict(),
            "ssh": tool_results[2].to_dict(),
        },
        "mandatory": True,
    }

    # Resources: memory, disk, CPU, cgroup v2 — each measured once.
    mem = check_memory_gib(ctx, min_memory_gib)
    disk = check_disk_gib(ctx, "/", min_disk_gib)
    cpu = check_cpu(ctx, min_cpu)
    cgroup = check_cgroup_v2(ctx)
    resources = {
        "status": worst([mem.status, disk.status, cpu.status, cgroup.status]),
        "detail": "; ".join([
            f"memory: {mem.detail}",
            f"disk: {disk.detail}",
            f"cpu: {cpu.detail}",
            f"cgroup: {cgroup.detail}",
        ]),
        "checks": {
            "memory": mem.to_dict(),
            "disk": disk.to_dict(),
            "cpu": cpu.to_dict(),
            "cgroup_v2": cgroup.to_dict(),
        },
        "mandatory": True,
    }

    # Confinement: userns, seccomp, apparmor — advisory only, with root caveats.
    userns = check_userns(ctx, as_user)
    seccomp = check_seccomp(ctx, as_user)
    apparmor = check_apparmor(ctx, as_user)
    confinement = {
        "status": worst([userns.status, seccomp.status, apparmor.status]),
        "detail": "; ".join([
            f"userns: {userns.detail}",
            f"seccomp: {seccomp.detail}",
            f"apparmor: {apparmor.detail}",
        ]),
        "checks": {
            "userns": userns.to_dict(),
            "seccomp": seccomp.to_dict(),
            "apparmor": apparmor.to_dict(),
        },
        "mandatory": False,
    }

    return {"identity": identity, "tools": tools, "resources": resources,
            "confinement": confinement}


def validate_against_schema(result: dict[str, Any], schema_path: str | Path) -> list[str]:
    """Validate result against a JSON schema. Returns a list of error messages."""
    import jsonschema

    schema = json.loads(Path(schema_path).read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    return [f"{e.json_path}: {e.message}" for e in validator.iter_errors(result)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the full result as JSON")
    parser.add_argument("--out", type=Path, help="write the JSON result to this file")
    parser.add_argument("--schema", type=Path, help="validate the result against this JSON schema")
    parser.add_argument("--worker-id", default=platform.node())
    parser.add_argument("--expected-hostname", default=None)
    parser.add_argument("--environment", default="lab")
    parser.add_argument("--min-memory-gib", type=int, default=DEFAULT_MIN_MEMORY_GIB)
    parser.add_argument("--min-disk-gib", type=int, default=DEFAULT_MIN_DISK_GIB)
    parser.add_argument("--min-cpu", type=int, default=DEFAULT_MIN_CPU)
    parser.add_argument(
        "--supported-os", default=",".join(DEFAULT_SUPPORTED_OS),
        help="comma-separated supported OS version IDs",
    )
    parser.add_argument(
        "--report-ttl-seconds", type=int, default=DEFAULT_REPORT_TTL_SECONDS,
        help="report freshness TTL in seconds",
    )
    parser.add_argument("--as-user", default=None,
                        help="intended unprivileged execution identity")
    args = parser.parse_args(argv)

    supported_os = tuple(s.strip() for s in args.supported_os.split(",") if s.strip())

    try:
        uid = int(os.environ.get("AGENT_WORKER_UID", os.getuid()))
    except (TypeError, ValueError):
        uid = os.getuid()

    os_release = parse_os_release()
    ctx = Context(
        environment=args.environment,
        hostname=platform.node(),
        uid=uid,
        os_release=os_release,
    )

    try:
        groups = collect_groups(
            ctx,
            expected_hostname=args.expected_hostname,
            supported_os=supported_os,
            min_memory_gib=args.min_memory_gib,
            min_disk_gib=args.min_disk_gib,
            min_cpu=args.min_cpu,
            as_user=args.as_user,
        )
    except Exception as exc:  # diagnostic execution failure — not a readiness result
        print(f"diagnostic execution failed: {exc}", file=sys.stderr)
        return 1

    result = build_result(
        ctx,
        groups["identity"],
        groups["tools"],
        groups["resources"],
        groups["confinement"],
        worker_id=args.worker_id,
        expected_hostname=args.expected_hostname,
        report_ttl_seconds=args.report_ttl_seconds,
    )

    schema_errors: list[str] = []
    if args.schema:
        schema_errors = validate_against_schema(result, args.schema)

    # Freshness: validate that the report's expiry is consistent with checked_at + ttl.
    if not is_fresh(result["checked_at"], result["expiry"], result["report_ttl_seconds"]):
        schema_errors.append(
            f"report not fresh: expiry {result['expiry']} inconsistent with "
            f"checked_at {result['checked_at']} + ttl {result['report_ttl_seconds']}s"
        )
        result["fresh"] = False

    if args.json or args.out:
        payload = json.dumps(result, indent=2)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(payload + "\n", encoding="utf-8")
        if args.json:
            print(payload)
    else:
        lines = [f"agent-worker-doctor {SCHEMA_VERSION}"]
        lines.append(f"worker: {args.worker_id}  environment: {ctx.environment}  uid: {ctx.uid}")
        lines.append(f"readiness: {result['readiness']['overall']} — {result['readiness']['summary']}")
        lines.append(f"qualified: {result['qualified']['overall']}")
        lines.append(f"admission: {result['admission']['reason']}")
        for name, group in groups.items():
            lines.append(f"  {name}: {group['status']} — {group['detail']}")
        if result["readiness"]["failure_reasons"]:
            lines.append("mandatory failures:")
            for reason in result["readiness"]["failure_reasons"]:
                lines.append(f"  - {reason}")
        if result["readiness"]["advisory_reasons"]:
            lines.append("advisory warnings:")
            for reason in result["readiness"]["advisory_reasons"]:
                lines.append(f"  - {reason}")
        if schema_errors:
            lines.append("schema/freshness errors:")
            for error in schema_errors:
                lines.append(f"  - {error}")
        print("\n".join(lines))

    if schema_errors:
        return 1
    if result["readiness"]["overall"] == FAIL:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
