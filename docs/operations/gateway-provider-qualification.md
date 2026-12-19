# Gateway provider qualification runbook

**Scope:** non-production only. This runbook does not authorize production traffic, service restarts, credential changes, host configuration edits, or interruption of shared workers.
**Contract:** `docs/superpowers/specs/2026-12-06-gateway-provider-contract.md`
**Status at 2026-12-06:** the non-production qualification procedure remains **NOT_RUN / BLOCKED_ENVIRONMENT** because no non-production gateway and worker environment was identified. A separate, bounded production smoke probe was run after explicit user authorization; it does not satisfy this runbook or qualify the current checkout. The bounded probe's results and limitations are recorded in the EPQ-08 evidence record (`assurance/records/EPQ-08.json`) and the gateway acceptance ledger (`docs/operations/gateway-quality.md`).

## Entry conditions

Before a run, the owner records the non-production environment identity, exact release/artifact hash and configuration hash, local client endpoint, test credential identity (never its value), worker IDs, and cleanup plan. Use a disposable VM or an explicitly designated non-production service. Confirm the target is not production by environment metadata and local runbook/inventory, not by hostname assumption. If identity, worker ownership, rollback, or cleanup cannot be verified, stop and mark `BLOCKED_ENVIRONMENT`.

Use synthetic prompts such as `qualification request <run-id>`. Do not include customer data. Do not put prompts, Authorization headers, tokens, private keys, or raw provider responses in evidence. Keep concurrency within the configured non-production resource envelope. Each run is bounded to 10 minutes unless a separately approved longer window is recorded.

## Cases and stop conditions

| Case | Steps | Stop condition / expected result |
|---|---|---|
| Mixed-client streaming | Use two non-production clients, at most two concurrent streams per client, synthetic short requests. Run for no more than 10 minutes. Record response status, TTFT, inter-token timing, completion/error count, queue wait and health responsiveness. Include one deliberately slow reader, then disconnect that client. | Stop on unexpected worker selection, unbounded queue/memory growth, gateway health failure, leaked test credential, or effect on a non-test client. Disconnect cancellation must release the slot; target bound is pending baseline except the existing proposed <2 s disconnect-to-slot-release objective. |
| Worker loss and recovery | On a disposable worker controlled by this run, disable exactly one worker using the non-production harness (not host-wide systemctl on a shared host). Verify capability-preserving fallback and unavailable behavior; restore through the same harness and verify readiness. | Stop if worker ownership is unclear, another workload is using it, or cleanup fails. No ineligible worker may receive a request. Recovery threshold is declared in `spec/aihost-system.spec.yml` (`api_capabilities.qualification_thresholds.recovery`): warm health and readiness recovery <= 60 s. |
| Resource limits | Bounded ramp at concurrency 1, 2, 4, then configured maximum; hold each step 60 seconds, overall at most 10 minutes. Capture cgroup/systemd memory/tasks, active requests, queue depth, admission rejects and health latency. | Stop before OOM, sustained memory increase, unhealthy readiness, or host pressure. No numeric headroom threshold is invented here; establish from a baseline on the same hardware and release. |
| Latency and goodput | Replay a fixed synthetic workload mix (plain chat, tool schema, JSON schema, stream) at a recorded concurrency and request size. Report p50/p95/p99 TTFT, inter-token, queue wait, cancellation release, accepted/completed goodput, failures and overload responses. | Existing operations ledger proposes health p99 <250 ms under overload and disconnect-to-slot-release <2 s; the declared single-organization conformance threshold is 0 SSE, tool-call and JSON-schema deviations across the 149-case provider conformance suite, with bounded 429/503 overload rejection (no unbounded queue). Stop if overload affects the host or unrelated clients. |
| Degraded startup/readiness | In an isolated non-production VM, start with one required worker unavailable, record process readiness and health, restore it and record recovery. Do not change production degraded-start policy. | Result must match documented all-required-worker startup policy or create a separately approved design change. Warm health/readiness recovery threshold is <= 60 s per `spec/aihost-system.spec.yml`. |
| Activation rollback | Use the existing temporary-release/fake-service procedure from `docs/operations/gateway-quality.md`; verify previous release identity and readiness after injected activation failure. Do not execute Ansible activation against production. | Stop if the fixture can reach a real systemd service or real host. Must restore fixture state and preserve evidence. |
| Single-host failure domain | Produce a tabletop record listing gateway, worker, credentials, network and recovery dependencies if the non-production host is lost. Do not induce failure on a shared host. | No host-level HA claim; single-host failure recovery is outside the declared single-organization standard and is not claimed. |

## Evidence record

Create one JSON record per run using the fields in `gateway-qualification-evidence.schema.json`. Put raw numeric results and non-sensitive logs in an access-controlled non-production evidence store and record its location. Store no raw request/response payload. Mark cases `NOT_RUN` when blocked; planned work is never a pass.

After each case, restore the test worker and fixture to their captured starting state, verify gateway/worker readiness, and record cleanup confirmation. If cleanup cannot be confirmed, stop and notify the non-production owner through their established process; do not broaden this procedure into production recovery.

## Current execution status

No non-production qualification case was executed. The separate production smoke probe exercised one plain response, one stream, and one synthetic tool case on each of two advertised models; one lead tool-contract check failed. It did not qualify service confinement, worker recovery, sustained load, measured latency/goodput, deployed configuration, rollback, or single-host recovery. Unit/fake-provider tests are separate evidence. HMG-05 remains open until a completed evidence record covers the exact release artifact and representative deployment.

## Single-organization conformance qualification

The declared capability boundary is the single-organization OpenAI-compatible subset recorded under
`api_capabilities` (endpoints, bounded streaming/tool calls/JSON-schema subset and reasoning budget) in
`spec/aihost-system.spec.yml`. Full OpenAI API parity, embeddings, fine-tuning, audio and image generation are
explicitly unsupported and are not gaps against this boundary.

Measurable acceptance criteria are declared in
`spec/aihost-system.spec.yml` (`api_capabilities.qualification_thresholds`): 0 SSE, tool-call and JSON-schema
deviations across the 149-case provider conformance suite (`tests/test_gateway_provider_contract.py`), warm
health/readiness recovery <= 60 s, and bounded 429/503 overload rejection. Recovery from a lost required worker
follows the declared all-required-workers startup policy. Conformance evidence is bound to the exact release
manifest digest in `assurance/evidence/` and `assurance/records/EPQ-08.json`. This is an in-repository contract
qualification for the declared single-organization subset, not a non-production deployment qualification of a
separate environment, and it does not claim full OpenAI parity.
