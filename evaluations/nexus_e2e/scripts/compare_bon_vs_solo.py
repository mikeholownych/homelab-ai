#!/usr/bin/env python3
"""Write bon_vs_solo.md from solo-*.summary.json and bonN-*.summary.json."""
from __future__ import annotations

import argparse
from pathlib import Path

if __package__:
    from .comparison_summary import read_summary, require_same_tasks
else:
    from comparison_summary import read_summary, require_same_tasks


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--evidence-dir", required=True, type=Path)
    ap.add_argument("--solo-arm", default="solo-lead-1")
    ap.add_argument("--bon-arm", default="bon3-lead")
    ap.add_argument("--repair-summary", default=None, type=Path,
                    help="Optional Stage 1 sequential-repair summary JSON for comparison")
    args = ap.parse_args()
    evid = args.evidence_dir
    solo_p = evid / f"{args.solo_arm}.summary.json"
    bon_p = evid / f"{args.bon_arm}.summary.json"
    if not solo_p.is_file() or not bon_p.is_file():
        raise SystemExit(f"need {solo_p.name} and {bon_p.name}")
    solo = read_summary(solo_p, expected_arm=args.solo_arm)
    bon = read_summary(bon_p, expected_arm=args.bon_arm)
    corpus = solo.get("corpus")
    single = corpus.get("max_attempts") if isinstance(corpus, dict) else None
    if type(single) is not int or single != 1:
        raise SystemExit("single-sample solo requires corpus.max_attempts=1")
    if args.repair_summary and not args.repair_summary.is_file():
        raise SystemExit(f"missing repair summary {args.repair_summary}")
    repair = read_summary(args.repair_summary) if args.repair_summary else None
    if repair is not None:
        repair_corpus = repair.get("corpus")
        attempts = repair_corpus.get("max_attempts") if isinstance(repair_corpus, dict) else None
        if type(attempts) is not int or attempts < 2:
            raise SystemExit("sequential repair requires corpus.max_attempts >= 2")
    require_same_tasks(solo, bon, repair)
    lines = [
        "# Best-of-n vs solo (execution-gated)",
        "",
        f"Evidence: `{evid}`",
        "",
        "| Arm | Accepted % | Oracle coverage % | Mean tokens | Mean secs | Mean samples / attempts |",
        "|-----|------------|-------------------|-------------|-----------|-------------------------|",
        f"| {args.solo_arm} (max_attempts=1) | {solo.get('accepted_rate')} | n/a | {solo.get('mean_tokens_per_task')} | {solo.get('mean_secs_per_task')} | 1 |",
        f"| {args.bon_arm} (n={bon.get('n')}, max_attempts={bon.get('max_attempts', 'unknown')}) | {bon.get('accepted_rate')} | {bon.get('oracle_coverage_rate')} | {bon.get('mean_tokens_per_task')} | {bon.get('mean_secs_per_task')} | {bon.get('mean_samples_run')} samples |",
    ]
    if repair is not None:
        lines.append(
            f"| {repair['arm']} (max_attempts={attempts}, {repair.get('n_trials')} trials) | "
            f"{repair.get('accepted_rate')} | n/a | {repair.get('mean_tokens_per_task')} | {repair.get('mean_secs_per_task')} | "
            f"up to {attempts} attempts |"
        )
    delta = bon["accepted_rate"] - solo["accepted_rate"]
    lines += [
        "",
        f"BoN minus single-attempt solo = {delta:+.1f} percentage points.",
        "",
        "Selection uses the first sample that passes the hidden oracle.",
    ]
    if repair is not None:
        gap = bon["accepted_rate"] - repair["accepted_rate"]
        verdict = "BoN leads" if gap > 0 else "Sequential repair leads" if gap < 0 else "Tie"
        lines += [
            "",
            f"**{verdict} on acceptance.** BoN minus sequential repair = {gap:+.1f} percentage points.",
        ]
        bon_tokens = bon.get("mean_tokens_per_task")
        repair_tokens = repair.get("mean_tokens_per_task")
        if bon_tokens is None or repair_tokens is None:
            lines.append("Mean token difference unavailable.")
        else:
            lines.append(f"BoN minus sequential repair = {bon_tokens - repair_tokens:+g} mean tokens per task.")
    dest = evid / "bon_vs_solo.md"
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
