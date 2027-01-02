#!/usr/bin/env python3
"""Capture the release-bound EPQ-10 observability verification snapshot.

Collects repository promtool results, rule/dashboard digests, declared SLO and
alert-to-SLO mapping, and live VictoriaMetrics/vmalert/Alertmanager state from
the observability host over read-only SSH. No host mutation is performed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "observability/prometheus/rules/aihost.rules.yml"
RULE_TESTS = ROOT / "observability/prometheus/tests/aihost.rules.test.yml"
DASHBOARD_TEMPLATES = [
    "roles/observability/templates/agentic-itsm.json.j2",
    "roles/observability/templates/aihost-host-overview.json.j2",
    "roles/observability/templates/aihost-inference.json.j2",
    "roles/observability/templates/aihost-host.json.j2",
    "roles/observability/templates/observability-stack-health.json.j2",
    "roles/observability/templates/aihost-slo-executive.json.j2",
    "roles/observability/templates/aihost-security-compliance.json.j2",
]
DEPLOYED_DASHBOARD_DIR = "/etc/local-ai/observability/grafana/dashboards"
PROMTOOL = "/home/mike/.local/bin/promtool"
CORE_JOBS = ["aihost", "aihost_gateway", "alloy", "integrations/unix", "loki", "tempo",
             "victoriametrics", "vmalert"]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, **kwargs)


def ssh_json(host: str, url: str) -> Any:
    script = (
        "python3 -c 'import json,urllib.request,sys; "
        "d=json.load(urllib.request.urlopen(sys.argv[1], timeout=10)); print(json.dumps(d))' " + url
    )
    result = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, script], timeout=30)
    if result.returncode != 0:
        raise RuntimeError(f"live query failed for {url}: {result.stderr.strip()[:300]}")
    return json.loads(result.stdout)


def deployed_dashboard_hashes(host: str) -> dict[str, str]:
    command = (
        f"sudo -n sh -c 'sha256sum {DEPLOYED_DASHBOARD_DIR}/*.json'"
    )
    result = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, command], timeout=30)
    if result.returncode != 0:
        raise RuntimeError(f"cannot hash deployed dashboards: {result.stderr.strip()[:300]}")
    hashes = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2:
            hashes[Path(parts[1]).name] = parts[0]
    return hashes


def valid_mapping(values: Any, targets: dict[str, Any]) -> bool:
    return isinstance(values, list) and bool(values) and all(
        isinstance(value, str) and any(value + suffix in targets for suffix in ("_percent", "_max_seconds"))
        for value in values
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--grafana-host", default="mike@10.0.8.2")
    parser.add_argument("--promtool", default=PROMTOOL)
    args = parser.parse_args(argv)

    head = run(["git", "rev-parse", "HEAD"], cwd=ROOT).stdout.strip()
    spec = yaml.safe_load((ROOT / "spec/aihost-system.spec.yml").read_text(encoding="utf-8"))
    release_digest = spec["release_binding"]["release_manifest_digest"]
    rules_doc = yaml.safe_load(RULES.read_text(encoding="utf-8"))
    alerts = [r["alert"] for g in rules_doc["groups"] for r in g["rules"] if "alert" in r]
    slos = spec.get("observability_slos", {})
    mapping = slos.get("alert_to_slo", {})
    mapped = [a for a in alerts if valid_mapping(mapping.get(a), slos.get("targets", {}))]
    missing = [a for a in alerts if a not in mapped]

    prom_check = run([args.promtool, "check", "rules", str(RULES)], cwd=ROOT)
    prom_test = run([args.promtool, "test", "rules", str(RULE_TESTS)], cwd=ROOT)

    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
                             undefined=jinja2.StrictUndefined)
    template_hashes = {rel: sha256_file(ROOT / rel) for rel in DASHBOARD_TEMPLATES}
    rendered_hashes = {
        Path(rel).name.removesuffix(".j2"): hashlib.sha256(
            env.from_string((ROOT / rel).read_text(encoding="utf-8")).render().encode("utf-8")
        ).hexdigest()
        for rel in DASHBOARD_TEMPLATES
    }
    live_dashboards = deployed_dashboard_hashes(args.grafana_host)
    dashboard_parity = {
        name: {
            "template_sha256": template_hashes.get(f"roles/observability/templates/{name}.j2"),
            "rendered_template_sha256": rendered_hashes.get(name),
            "deployed_sha256": live_dashboards.get(name),
            "match": name in rendered_hashes and rendered_hashes[name] == live_dashboards.get(name),
        }
        for name in sorted(set(rendered_hashes) | set(live_dashboards))
    }

    vm_up = ssh_json(args.grafana_host, "http://127.0.0.1:8428/api/v1/query?query=up")
    up_rows = vm_up.get("data", {}).get("result", [])
    up_series = []
    for row in up_rows:
        metric = row.get("metric", {})
        up_series.append({"job": metric.get("job"), "instance": metric.get("instance"),
                          "value": row.get("value", [None, None])[1]})
    core = [row for row in up_series if row["job"] in CORE_JOBS]
    core_up = [row for row in core if row["value"] == "1"]
    all_up = [row for row in up_series if row["value"] == "1"]

    vrules = ssh_json(args.grafana_host, "http://127.0.0.1:8880/api/v1/rules")
    groups = vrules.get("data", {}).get("groups", [])
    live_rules = [r for g in groups for r in g.get("rules", [])]
    expected_names = sorted(r.get("alert", r.get("record")) for g in rules_doc["groups"] for r in g["rules"])
    live_names = sorted(r.get("name", "") for r in live_rules)
    rule_health = {}
    for rule in live_rules:
        rule_health[rule.get("health")] = rule_health.get(rule.get("health"), 0) + 1
    not_ok = [rule.get("name") for rule in live_rules if rule.get("health") != "ok"]

    valerts = ssh_json(args.grafana_host, "http://127.0.0.1:8880/api/v1/alerts")
    valert_rows = valerts.get("data", {}).get("alerts", [])
    vfiring = sum(1 for a in valert_rows if a.get("state") == "firing")
    vpending = sum(1 for a in valert_rows if a.get("state") == "pending")

    am_status = ssh_json(args.grafana_host, "http://127.0.0.1:9093/api/v2/status")
    am_alerts = ssh_json(args.grafana_host, "http://127.0.0.1:9093/api/v2/alerts")
    am_active = len(am_alerts) if isinstance(am_alerts, list) else -1
    am_version = (am_status.get("versionInfo") or {}).get("version")
    am_cluster = (am_status.get("cluster") or {}).get("status")

    snapshot = {
        "schema_version": "1.0.0",
        "evidence_id": "EPQ-WAVE4-OBSERVABILITY-SNAPSHOT",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "baseline_head": head,
        "release_manifest_digest": release_digest,
        "rules": {
            "path": str(RULES.relative_to(ROOT)),
            "sha256": sha256_file(RULES),
            "rule_count": sum(len(g.get("rules", [])) for g in rules_doc["groups"]),
            "alert_count": len(alerts),
            "rule_names_match": expected_names == live_names,
            "promtool_check_rules": {
                "argv": [args.promtool, "check", "rules", str(RULES.relative_to(ROOT))],
                "exit_code": prom_check.returncode,
                "output": (prom_check.stdout + prom_check.stderr).strip()[:1000],
            },
            "promtool_test_rules": {
                "argv": [args.promtool, "test", "rules", str(RULE_TESTS.relative_to(ROOT))],
                "exit_code": prom_test.returncode,
                "output": (prom_test.stdout + prom_test.stderr).strip()[:1000],
            },
        },
        "dashboards": {
            "template_sha256": template_hashes,
            "rendered_template_sha256": rendered_hashes,
            "deployed_sha256": live_dashboards,
            "parity": dashboard_parity,
            "dashboard_count": len(dashboard_parity),
            "all_seven_match": len(dashboard_parity) == 7 and all(v["match"] for v in dashboard_parity.values()),
            "all_four_match": len(dashboard_parity) == 4 and all(v["match"] for v in dashboard_parity.values()),
        },
        "slo": {
            "targets": slos.get("targets"),
            "alert_count": len(alerts),
            "mapped_alert_count": len(mapped),
            "unmapped_alerts": missing,
            "mapping_sha256": hashlib.sha256(
                json.dumps(mapping, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        },
        "live": {
            "victoriametrics_up": {
                "core_total": len(core), "core_up": len(core_up),
                "all_total": len(up_series), "all_up": len(all_up),
                "series": sorted(up_series, key=lambda row: (row["job"] or "", row["instance"] or "")),
            },
            "vmalert": {
                "groups": len(groups),
                "rules_total": len(live_rules),
                "rule_health": rule_health,
                "unhealthy_rules": not_ok,
                "alerts_total": len(valert_rows),
                "firing": vfiring,
                "pending": vpending,
            },
            "alertmanager": {
                "version": am_version,
                "cluster_status": am_cluster,
                "active_alerts": am_active,
                "firing": 0 if am_active == 0 else None,
                "pending": 0 if am_active == 0 else None,
            },
        },
    }
    telemetry_ok = (
        prom_check.returncode == 0 and prom_test.returncode == 0
        and snapshot["rules"]["rule_count"] == 82
        and len(alerts) == 53 and not missing and set(mapping) == set(alerts)
        and snapshot["dashboards"]["all_seven_match"]
        and len(core) == 10 and len(core_up) == 10
        and len(up_series) == len(all_up)
        and len(live_rules) == 82 and expected_names == live_names and not not_ok
        and vfiring == 0 and vpending == 0
        and am_version == "0.35.1" and am_cluster == "ready" and am_active == 0
    )
    snapshot["telemetry_ok"] = telemetry_ok
    ok = telemetry_ok and bool(release_digest) and spec.get("status") == "active"
    snapshot["ok"] = ok
    snapshot["digest"] = hashlib.sha256(
        json.dumps({k: v for k, v in snapshot.items() if k != "digest"},
                   sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        output.write(json.dumps(snapshot, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "ok": ok, "rules": snapshot["rules"]["rule_count"],
        "core_up": f"{len(core_up)}/{len(core)}", "all_up": f"{len(all_up)}/{len(up_series)}",
        "vmalert_firing": vfiring, "vmalert_pending": vpending,
        "am": f"{am_version}/{am_cluster}", "dashboard_count": snapshot["dashboards"]["dashboard_count"],
        "dashboards_match": snapshot["dashboards"]["all_seven_match"],
        "output": str(args.output),
    }, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
