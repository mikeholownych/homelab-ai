#!/usr/bin/env python3
"""Synchronize committed Grafana dashboard JSON from the provisioned role templates.

    python observability/tools/build_dashboards.py            # write observability/grafana/dashboards/*.json
    python observability/tools/build_dashboards.py --check    # exit 1 if the committed files differ

The Jinja2 templates under roles/observability/templates are the source of truth because they
are what Ansible deploys. Every expression only uses metrics that exist
(tests/test_observability_as_code.py enforces that), and every panel carries a unit and a
plain-language description of what it does and does not tell you.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "roles" / "observability" / "templates"
OUT = Path(__file__).resolve().parents[1] / "grafana" / "dashboards"
COMMITTED = (
    "aihost-host-overview",
    "aihost-inference",
    "aihost-host",
    "observability-stack-health",
    "aihost-slo-executive",
    "aihost-security-compliance",
    "agentic-itsm",
)


def template_board(uid: str) -> dict:
    raw = (TEMPLATES / f"{uid}.json.j2").read_text()
    if "{% raw %}" in raw:
        raw = raw.split("{% raw %}", 1)[1].rsplit("{% endraw %}", 1)[0]
    return json.loads(raw)


def render() -> dict[str, str]:
    return {
        f"{uid}.json": json.dumps(template_board(uid), indent=2, sort_keys=True) + "\n"
        for uid in COMMITTED
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    files = render()
    if args.check:
        stale = [n for n, text in files.items() if not (OUT / n).exists() or (OUT / n).read_text() != text]
        print("dashboards are up to date" if not stale else f"stale dashboards: {stale}")
        sys.exit(1 if stale else 0)
    OUT.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (OUT / name).write_text(text)
        print("wrote", OUT / name)
