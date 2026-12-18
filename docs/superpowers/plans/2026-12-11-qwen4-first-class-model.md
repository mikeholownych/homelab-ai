# qwen4 First-Class Model Qualification Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Qualify qwen4 (`hrx-loom` on `ms-s1`) and promote it to first-class model parity on T5820.

**Architecture:** Compare existing inventory, gateway, adapter, and observability contracts; make only evidence-backed targeted changes in an isolated worktree. Validate in bounded gates before any deployment or live probes.

**Tech Stack:** Ansible, Python, pytest, Prometheus/Grafana, XERJ.

**Spec:** User-provided master objective in the current conversation.

## Global Constraints

- Never run `make test`, `make quality`, or unbounded pytest; use targeted test files and `make syntax` only.
- Never poll reconciliation locks or timers; check once and stop that gate if active.
- Keep live probes to one request or fixed batches of at most eight.
- Preserve existing dirty checkout and untracked evidence.
- Do not deploy unless exact desired commit/artifact identity is established.

## Review Focus

- Token parameter normalization across providers: pin in gateway adapter contract tests.
- Large-context routing and context metadata: pin in routing/config tests.
- Admission and circuit breaker behavior under bounded concurrency: pin in existing unit tests.
- Bounded metric labels and idle fallbacks: pin with observability-as-code checks if observability changes.
- Reconciliation/deployed artifact drift: verify once per host before rollout.

---

### Gate 1: Reference Audit and Targeted TDD

**Files:** Existing inventory, gateway/runtime, tests, Prometheus rules, Grafana templates; modify only files proven necessary.

- [ ] Query project XERJ index and cite file:line references; use Git inspection for uncommitted work.
- [ ] Compare T5820 and ms-s1 model, token-limit, context, admission/circuit-breaker and observability contracts.
- [ ] Write failing targeted unit tests before implementation for each confirmed gap.
- [ ] Implement minimal typed changes and run only affected pytest files plus `make syntax`.

### Gate 2: Read-Only Host Snapshot

**Files:** None.

- [ ] Check ms-s1 service, release identity, OOM/queue state, and reconciliation lock once.
- [ ] Check T5820 service, release identity, OOM/queue state, and reconciliation lock once.
- [ ] Stop if either host has active scheduled reconciliation or identity drift.

### Gate 3: Controlled T5820 Rollout

**Files:** None unless evidence requires a reviewed inventory update first.

- [ ] Confirm inventory release identifiers match the exact reviewed commit.
- [ ] Deploy through the repository Ansible playbook only after Gate 2 passes.
- [ ] Run one `systemctl status` and one bounded `journalctl -n 50` check.

### Gate 4: Bounded Qualification and Evidence

**Files:** Read-only JSON evidence and SHA256SUMS under the established evidence location.

- [ ] Run bounded 16-token completion probe and verify HTTP 200 plus `finish_reason=stop`.
- [ ] Run one >38k-token context probe through T5820 to ms-s1 hrx-loom.
- [ ] Run four concurrent requests and verify clean admission/recovery with no RESOURCE_EXHAUSTED or 503.
- [ ] If observability changed, rebuild dashboards and run only `tests/test_observability_as_code.py`.
- [ ] Record exact commands, outputs, artifact hashes, and unresolved limitations.
