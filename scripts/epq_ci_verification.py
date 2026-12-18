#!/usr/bin/env python3
"""Execute the release CI verification checks and emit a canonical receipt."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_counts(text: str) -> dict:
    counts: dict[str, int] = {}
    for match in re.finditer(r"(\d+)\s+(passed|failed|skipped|deselected|error|errors)", text):
        counts[match.group(2)] = int(match.group(1))
    return counts


def execute(argv: list[str], env: dict[str, str], *, timeout: int) -> dict:
    started = datetime.now(timezone.utc)
    try:
        proc = subprocess.run(argv, cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout)
        exit_code = proc.returncode
        stdout, stderr = proc.stdout, proc.stderr
        timed_out = False
    except subprocess.TimeoutExpired as error:
        exit_code = 124
        stdout = (error.stdout or "") if isinstance(error.stdout, str) else ""
        stderr = (error.stderr or "") if isinstance(error.stderr, str) else ""
        timed_out = True
    finished = datetime.now(timezone.utc)
    combined = stdout + ("\n" + stderr if stderr else "")
    tail = "\n".join(combined.strip().splitlines()[-12:])
    counts = parse_counts(combined)
    line = next((ln.strip() for ln in reversed(combined.splitlines()) if "passed" in ln or "failed" in ln or "error" in ln), "")
    return {
        "argv": argv,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "duration_seconds": round((finished - started).total_seconds(), 3),
        "output_sha256": sha256_text(combined),
        "tail": tail,
        "result_line": line,
        "counts": counts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path,
                        default=ROOT / "assurance/evidence/epq-13-ci-verification.json")
    parser.add_argument("--skip-fast-gate", action="store_true",
                        help="run only the bounded make-epq/static checks (not for final evidence)")
    args = parser.parse_args(argv)
    env = os.environ.copy()
    env["PATH"] = os.pathsep.join([
        str(ROOT / ".venv/bin"), "/home/mike/.local/bin", "/home/mike/go/bin", env.get("PATH", ""),
    ])
    env["PYTHONHASHSEED"] = "0"
    env["PY_COLORS"] = "0"
    gitleaks = shutil.which("gitleaks", path=env["PATH"]) or "/home/mike/go/bin/gitleaks"
    promtool = shutil.which("promtool", path=env["PATH"]) or "/home/mike/.local/bin/promtool"
    python = str(ROOT / ".venv/bin/python")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()
    spec = __import__("yaml").safe_load((ROOT / "spec/aihost-system.spec.yml").read_text(encoding="utf-8"))
    release_manifest_digest = spec["release_binding"]["release_manifest_digest"]
    tracker = json.loads((ROOT / "assurance/EPQ-1.0-tracker.json").read_text(encoding="utf-8"))

    checks = {}
    checks["gitleaks_secret_scan"] = execute(
        [gitleaks, "dir", ".", "--config", ".gitleaks.toml", "--no-banner", "--redact", "--exit-code", "1"],
        env, timeout=300)
    checks["promtool_check_rules"] = execute(
        [promtool, "check", "rules", "observability/prometheus/rules/aihost.rules.yml"], env, timeout=120)
    checks["promtool_test_rules"] = execute(
        [promtool, "test", "rules", "observability/prometheus/tests/aihost.rules.test.yml"], env, timeout=120)
    checks["dashboards_diff_check"] = execute(
        [python, "observability/tools/build_dashboards.py", "--check"], env, timeout=120)
    checks["rules_diff_check"] = execute(
        [python, "observability/tools/render_rules.py", "--check"], env, timeout=120)
    checks["verify_release_manifest"] = execute(
        [python, "scripts/verify-release-manifest.py"], env, timeout=180)
    checks["make_epq"] = execute(["make", "epq"], env, timeout=900)
    if args.skip_fast_gate:
        checks["fast_gate_suite"] = {
            "argv": [], "exit_code": None, "timed_out": False,
            "output_sha256": None, "counts": {}, "result_line": "skipped",
            "tail": "skipped by --skip-fast-gate",
        }
    else:
        checks["fast_gate_suite"] = execute(
            [str(ROOT / ".venv/bin/pytest"), "tests/test_*.py", "-q", "--tb=short",
             "-m", "not hardware and not integration and not slow",
             "-k", "not test_docker_users_group_transition_probe_passes"],
            env, timeout=1800)

    fast = checks["fast_gate_suite"]
    make_epq = checks["make_epq"]
    expected_fast = fast.get("counts", {}).get("passed", 0)
    all_exit_zero = all(
        item.get("exit_code") == 0 for name, item in checks.items()
        if name != "fast_gate_suite" or not args.skip_fast_gate
    )
    fast_ok = args.skip_fast_gate or (fast.get("exit_code") == 0 and expected_fast >= 3500
                                      and fast.get("counts", {}).get("failed", 0) == 0)
    ok = all_exit_zero and fast_ok and tracker.get("satisfied") == 16 and tracker.get("total") == 16

    receipt = {
        "schema_version": "1.0.0",
        "evidence_id": "EPQ-WAVE4-CI-VERIFICATION",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "commit": head,
        "release_manifest_digest": release_manifest_digest,
        "spec_sha256": sha256_file(ROOT / "spec/aihost-system.spec.yml"),
        "inputs_sha256": {
            rel: sha256_file(ROOT / rel) for rel in (
                "Makefile",
                ".github/workflows/fast-gate.yml",
                "observability/prometheus/rules/aihost.rules.yml",
                "roles/observability/templates/aihost-host-overview.json.j2",
                "roles/observability/templates/aihost-inference.json.j2",
                "roles/observability/templates/aihost-host.json.j2",
                "roles/observability/templates/observability-stack-health.json.j2",
                "tests/test_system_spec.py",
                "tests/test_release_manifest.py",
                "tests/test_assurance_case.py",
            )
        },
        "assurance_state": {"satisfied": tracker.get("satisfied"), "total": tracker.get("total")},
        "checks": checks,
        "fast_gate": {
            "exit_code": fast.get("exit_code"),
            "tests_passed": fast.get("counts", {}).get("passed"),
            "tests_failed": fast.get("counts", {}).get("failed", 0),
            "tests_skipped": fast.get("counts", {}).get("skipped", 0),
            "tests_deselected": fast.get("counts", {}).get("deselected", 0),
            "output_sha256": fast.get("output_sha256"),
            "result_line": fast.get("result_line"),
        },
        "make_epq": {
            "exit_code": make_epq.get("exit_code"),
            "tests_passed": make_epq.get("counts", {}).get("passed"),
            "output_sha256": make_epq.get("output_sha256"),
            "result_line": make_epq.get("result_line"),
        },
        "ok": ok,
    }
    receipt["digest"] = hashlib.sha256(
        json.dumps({k: v for k, v in receipt.items() if k != "digest"},
                   sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "ok": ok, "commit": head, "release_manifest_digest": release_manifest_digest,
        "checks_exit": {name: item.get("exit_code") for name, item in checks.items()},
        "fast_gate": receipt["fast_gate"], "make_epq": receipt["make_epq"],
        "output": str(args.output),
    }, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
