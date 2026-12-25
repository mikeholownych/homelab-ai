#!/usr/bin/env python3
"""Render the deployed vmalert rule template into the checked-in promtool rules file."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "roles/observability/templates/vmalert-recording-rules.yml.j2"
OUTPUT = ROOT / "observability/prometheus/rules/aihost.rules.yml"


_MONITORING_DEFAULTS = yaml.safe_load(
    (ROOT / "roles/observability/defaults/main.yml").read_text())


def render() -> str:
    env = jinja2.Environment()
    env.filters["bool"] = bool
    # The template sits inside a {% raw %} block so that Prometheus
    # go-template syntax ({{ $labels.* }} / {{ $value }}) is not touched by
    # Jinja. The observability GPU temperature thresholds are the only Jinja
    # variables that must still be substituted; pass them explicitly so the
    # checked-in rules file carries concrete thresholds (valid YAML) instead
    # of literal {{ ... }} tokens that promtool/YAML reject.
    rendered = env.from_string(TEMPLATE.read_text()).render(
        observability_vllm_recording_rules_enabled=False,
        observability_monitoring_gpu_temp_warn_threshold_c=_MONITORING_DEFAULTS["observability_monitoring_gpu_temp_warn_threshold_c"],
        observability_monitoring_gpu_temp_crit_threshold_c=_MONITORING_DEFAULTS["observability_monitoring_gpu_temp_crit_threshold_c"],
    ).rstrip() + "\n"
    document = yaml.safe_load(rendered)
    if not isinstance(document, dict) or not isinstance(document.get("groups"), list):
        raise ValueError("rendered rules are not a valid groups document")
    return rendered


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail when checked-in rules drift from the template")
    parser.add_argument("--write", action="store_true", help="rewrite the checked-in rules file from the template")
    args = parser.parse_args(argv)
    if args.check == args.write:
        parser.error("select exactly one of --check or --write")
    rendered = render()
    if args.write:
        OUTPUT.write_text(rendered)
        print(f"wrote {OUTPUT.relative_to(ROOT)}")
        return 0
    actual = OUTPUT.read_text() if OUTPUT.exists() else ""
    if actual != rendered:
        print(f"{OUTPUT.relative_to(ROOT)} is out of sync with {TEMPLATE.relative_to(ROOT)}", file=sys.stderr)
        return 1
    print(f"{OUTPUT.relative_to(ROOT)} matches {TEMPLATE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
