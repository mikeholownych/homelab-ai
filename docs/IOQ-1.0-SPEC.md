# IOQ-1.0 — Inference Optimization Qualification Specification

**Status:** Foundation draft (repository-only; non-authoritative proposals).
**Builds on:** EPQ-1.0 (`spec/aihost-system.spec.yml`, signed release manifest, EPQ-01..EPQ-16 assurance case)
and CAIS (`docs/design/07-capability-aware-scheduling.md`, `docs/operations/cais.md`).

IOQ-1.0 defines how continuous optimization proposals are generated, measured, replayed and
promoted without weakening the EPQ-1.0 release-integrity or CAIS capability-qualification
boundaries. Every IOQ candidate is a **recommendation**, never an authorization.

## 1. Work packages

| ID | Work package | Scope |
|---|---|---|
| IOQ-01 | Baseline and candidate identity contract | Bind proposals to the authoritative system-spec digest and signed release manifest digest; snapshot target host/pool/worker identity before measurement. |
| IOQ-02 | Capacity-surface qualification dataset | Collect context × concurrency surfaces (TTFT, decode throughput, memory/thermal snapshots, structured-output validity) for active workers; derive qualified admission envelopes. |
| IOQ-03 | Candidate schema and fixture corpus | Versioned `schemas/ioq-candidate.schema.json` with recommendation-only authorization invariants and valid/invalid contract fixtures. |
| IOQ-04 | Offline replay and rescore engine | Deterministically re-evaluate raw capacity/evaluation artifacts with no network or model access; detect tampering and threshold drift. |
| IOQ-05 | Admission-envelope calibration | Map measured capacity surfaces into `orchestrator_runtime/admission.py` concurrency ceilings and KV-byte-per-token estimates without editing production inventory automatically. |
| IOQ-06 | Routing-policy evaluation | Compare baseline vs candidate route/alias/fallback policies through the gateway; require zero CAIS or protocol regressions before recommendation. |
| IOQ-07 | KV-cache affinity and slot reuse | Evaluate prefix-cache retention and slot persistence effects; bound memory/thermal impact and preserve tenant isolation. |
| IOQ-08 | Engine flag experiment registry | Track pinned engine-flag mutations (quantization, KV type, context, batching) with rollback mutations and provenance. |
| IOQ-09 | Reasoning-budget allocation | Measure bounded reasoning budget trade-offs against accepted-task efficiency and CAIS pass rate; never exceed worker hard caps. |
| IOQ-10 | Speculative decoding evaluation | Qualify speculative decoding candidates (draft model/MTP/ngram) for quality neutrality, throughput, memory and accept-rate stability. |
| IOQ-11 | OS-tuning candidate evaluation | Evaluate OS/GPU tuning candidates against paired baselines with energy, thermal and latency ceilings plus rollback verification. |
| IOQ-12 | Accepted Task Efficiency scoring | Compute the canonical $E_{task}$ objective and publish per-candidate metric reports from replayable raw evidence. |
| IOQ-13 | Hard promotion-gate enforcement | Machine-check zero CAIS regressions, power/thermal bounds and net accepted-work gain; refuse promotion when any gate fails. |
| IOQ-14 | CAIS regression guard and separation of duties | Enforce recommendation-only mode and prove the optimization loop cannot grant/suspend/revoke CAIS qualifications or write authoritative CAIS/inventory state. |
| IOQ-15 | Signed recommendation provenance and rollback | Bind accepted candidates to the offline Ed25519 release ceremony, generate reviewable diffs and verify the mandatory rollback mutation. |
| IOQ-16 | IOQ-1.0 assurance case and continuous re-qualification | Track IOQ evidence, expiry/re-qualification triggers and release-gate status alongside EPQ-1.0 without self-approval. |

## 2. Objective function: Accepted Task Efficiency ($E_{task}$)

Candidates are ranked by **net accepted work per unit of constrained resource**, not raw
throughput. For a paired baseline/candidate evaluation over task set $T$:

$$
E_{task} =
\frac{\sum_{i \in T} w_i \cdot q_i \cdot A_i}
{\sum_{i \in T} w_i \cdot \left(t_{wall,i} + \lambda_{retry} r_i + \lambda_{energy} e_i + \lambda_{thermal} \Delta T_i\right)}
$$

Where:

- $A_i \in \{0, 1\}$ is whether the task result was **accepted** by the same hidden/oracle
  contract used for the capability (CAIS outcome must agree; failed or infra-error tasks are
  not accepted work);
- $q_i \in [0, 1]$ is the structured-output/tool-call quality score (schema validity and
  contract compliance; schema validity below 100% invalidates the cell);
- $w_i$ is the declared task weight from the evaluation suite;
- $t_{wall,i}$ is measured wall-clock time in seconds (or milliseconds with consistent units);
- $r_i$ is the retry count and $\lambda_{retry}$ is its declared penalty;
- $e_i$ is normalized energy consumption (joules or Wh relative to baseline) and
  $\lambda_{energy}$ is the energy penalty;
- $\Delta T_i$ is positive thermal excursion above baseline in °C and $\lambda_{thermal}$ is
  its penalty.

The baseline envelope $E_{task,base}$ is measured in the same run window with the same
prompts, seeds, sampling settings and worker identity. Net accepted-work gain is
$(E_{task,cand} - E_{task,base}) / E_{task,base}$.

## 2a. Nexus Code task-outcome telemetry and verified acceptance

IOQ-1.0 optionally joins gateway evidence with sanitized Nexus Code task-outcome
telemetry to ground acceptance in actual code verification, not just HTTP-level success.
Outcome events are JSONL records keyed by `request_id` and carry only boolean/numeric
flags — never raw code diffs, test stdout/stderr, file paths, or prompt/response text:

| Field | Type | Default | Meaning |
|-------|------|---------|---------|
| `request_id` | string | (join key) | Matches the gateway `evidence-chain.jsonl` `request_id` for the same turn. |
| `tests_passed` | bool\|null | null | Whether the unit/test suite passed for the completed task. |
| `lint_passed` | bool\|null | null | Whether the linter/type check passed for the completed task. |
| `user_reverted_diff` | bool | false | Whether the user reverted the assistant's diff after delivery. |
| `human_intervention_required` | bool | false | Whether a human had to step in to complete or fix the task. |

Any free-text fields (`diff`, `stdout`, `stderr`, `prompt`, `response`, `file_path`,
etc.) are dropped during parsing and never written into the corpus.

A turn counts as **accepted** only when all of the following hold:

- Gateway execution succeeded: `http_status == 200` and `tool_call_valid == true`.
- Code verification did not fail: `tests_passed is not False` **and**
  `lint_passed is not False` **and** `not user_reverted_diff`.

When a gateway record joins with a Nexus Code outcome event, the record is annotated
`outcome_linked: true` and carries the sanitized `task_outcome` object. Failed
verification (`tests_passed is False`, `lint_passed is False`,
`user_reverted_diff is True`, or `human_intervention_required is True`) adds to the
turn's `retry_or_compaction` / `retry_penalty`, so silent logic hallucinations that
returned HTTP `200` still lower $E_{task}$ accurately.

Per-pool and overall `outcome_coverage_rate` (fraction of records linked to a Nexus
Code outcome event) and `verified_code_pass_rate` (fraction of linked records where
both `tests_passed` and `lint_passed` are true) are reported in `baseline_overall`,
`baseline_by_pool`, and `baseline_by_workload`.

## 2b. Pre-routing rejection classification

Gateway records that failed pre-routing (e.g. `401`/`403` authentication rejections
or health probes with an empty `selected_pool`) are classified under
`selected_pool = "unrouted_rejected"` instead of `"unknown"`, so real worker pools
(`ornith15`, `loom`, `deep`, `lead`) are not diluted by unauthenticated traffic.
When `--exclude-unrouted` is supplied, these records are dropped entirely instead of
being bucketed.

## 3. Hard promotion gates

A candidate may be **recommended for promotion** only when all hard gates pass; otherwise it
remains rejected or candidate-only:

1. **Zero CAIS regressions** — every capability qualification suite used in the baseline
   must retain its pass outcome and required qualification scope; no previously qualified
   capability may drop below its threshold (`cais_pass_rate` regression must be 0).
2. **Power ceiling** — measured power increase is **<= +5%** versus the paired baseline.
3. **Thermal ceiling** — measured temperature increase is **<= +3°C** versus the paired
   baseline (and no thermal/throttle ceiling breach).
4. **Net accepted-work gain** — $E_{task}$ must improve by **>= +3%** versus the paired
   baseline.
5. **Integrity gates** — candidate schema valid, exact baseline spec/release digest match,
   rollback mutation present, replayable raw evidence, and no schema-validity drop
   (structured JSON/tool-call validity remains 100%).

A candidate that improves throughput but violates any hard gate is not promotable. Human
review may tighten these thresholds per subsystem; never loosen them without a reviewed PR
to the IOQ specification and CAIS catalog.

## 4. Strict separation of duties

The optimization loop is deliberately **not** an authority for production changes:

- **No self-approved CAIS grants.** IOQ tooling runs in `authorization.mode =
  "recommendation_only"` with `requires_cais_grant: true` and
  `requires_offline_signature: true` enforced by `schemas/ioq-candidate.schema.json`.
  Qualification changes must go exclusively through `cais_cli grant` (or reviewed
  `reinstate`/`revoke`) against the authoritative directory
  `inventory/production/cais/`, followed by a reviewed PR and independent re-score. The
  optimization loop may not edit `inventory/production/cais/ledger.jsonl` or
  `inventory/production/cais/capabilities.json`.
- **No production inventory mutation.** The loop may not write
  `inventory/production/**`, `profiles/**`, or `spec/aihost-system.spec.yml`. It emits
  proposal objects (`mutation` + mandatory `rollback_mutation`); an operator applies
  reviewed changes through the normal git/Ansible pipeline.
- **No release manifest signing.** The optimization loop cannot read or hold the offline
  Ed25519 private key and cannot sign release manifests or `evidence/releases/` bundles.
  Re-sealing a release bundle is the operator-held offline ceremony documented in
  `docs/release-integrity.md` and `docs/security/key-custody-and-rotation.md`.
- **Summary of separation of duties.** The optimization loop cannot self-approve CAIS
  grants, mutate `inventory/production/`, or sign release manifests.
- **Independent verification.** Raw measurements are replayable offline (`rescore`), and
  promotion evidence is reviewed by a second approver, preserving the EPQ-1.0 and CAIS
  separation between evidence generation, scoring, decision and signing.
