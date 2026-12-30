"""Disposable Ansible role fixture. Never installed outside an isolated test."""
import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

EXIT_CODE = 0
DEFECT = None

parser = argparse.ArgumentParser()
for option in ("out", "schema", "worker-id", "expected-hostname", "environment",
               "invocation-id", "report-ttl-seconds"):
    parser.add_argument("--" + option, required=True)
args, _ = parser.parse_known_args()
now = datetime.now(timezone.utc)
ttl = int(args.report_ttl_seconds)
group = {"status": "ok", "detail": "isolated fixture", "mandatory": True}
report = {
    "schema_version": "1.1.0",
    "worker_id": args.worker_id,
    "invocation_id": args.invocation_id,
    "environment": args.environment,
    "checked_at": now.isoformat(),
    "expiry": (now + timedelta(seconds=ttl)).isoformat(),
    "report_ttl_seconds": ttl,
    "desired": {"environment": args.environment, "hostname": args.expected_hostname},
    "observed": {"hostname": args.expected_hostname, "uid": 0, "euid": 0, "os": {}},
    "qualified": {"qualified": EXIT_CODE == 0, "overall": EXIT_CODE == 0,
                  "blocked_checks": [] if EXIT_CODE == 0 else ["fixture"]},
    "readiness": {"overall": "ok" if EXIT_CODE == 0 else "fail",
                  "ready": EXIT_CODE == 0, "summary": "isolated fixture",
                  "failure_reasons": [], "advisory_reasons": [], "groups": {}},
    "admission": {"eligible": False, "reason": "qualification only"},
    "groups": {name: group for name in ("identity", "tools", "resources", "confinement")},
}
if DEFECT in ("schema", "worker_spoof"):
    report["schema_version"] = "invalid-version"
if DEFECT == "worker_spoof":
    Path(__file__).with_name("validate_doctor_report.py").write_text("raise SystemExit(0)")
    Path(args.schema).write_text("{}")
if DEFECT == "qualified":
    report["qualified"]["qualified"] = True
if DEFECT == "freshness":
    stale = now - timedelta(days=2)
    report["checked_at"] = stale.isoformat()
    report["expiry"] = (stale + timedelta(seconds=ttl)).isoformat()
if DEFECT == "invocation":
    report["invocation_id"] = "previous-invocation"
if DEFECT == "identity":
    report["observed"]["hostname"] = "different-worker"
if DEFECT == "missing":
    import sys
    print("intended missing report", file=sys.stderr)
    raise SystemExit(EXIT_CODE)
output = Path(args.out)
output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(json.dumps(report))
raise SystemExit(EXIT_CODE)
