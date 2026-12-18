# Aihost defect remediation • 15 December 2026

Baseline `6133646`. Scope covers the 517 reported cases in the [case register](2026-12-15-defect-register.md). The review was open when planning began. Counts describe reports, including overlaps. No case is closed by this plan. SDD means specification-driven development here.

## Delivery rules

1. Work in batch order. Each batch owns a contract and can span several pull requests. Take one failure family and one targeted test file per step, usually 1–4 IDs. Lead with High, then Medium and Low within each dependency group. Finish a prerequisite before relying on its outputs. Carry unresolved IDs visibly as blocked. Independent work may proceed if it consumes none of the blocked behavior.
2. Recheck HEAD, local changes and each cited line. Preserve untracked material. Create a versioned spec under `docs/superpowers/specs/` for each batch before changing behavior. Include the IDs, actors, inputs, permitted transitions, durable state, compatibility, failure response, operator signal and rollback trigger. Write Given/When/Then examples for every ID including a passing control. Resolve ambiguous expected behavior with the contract owner before coding. Cross-link the spec, register and tests.
3. Use XERJ before unfamiliar code changes. Select a reviewed, safe source directory and verify its revision. Use an existing matching index only when provenance is known. Otherwise choose a fresh nonoverlapping prefix per repo and revision, e.g. `ahfix6133646runtime` for a reviewed runtime-only snapshot. Never index secrets, eval, held-out material, agent state or unreviewed trees. Never overwrite another index. Run the following with the actual values.

```sh
xerj autoindex "$SAFE_SOURCE" --prefix "$PREFIX"
xerj def "$SYMBOL" --prefix "$PREFIX"
xerj search "$QUERY" --prefix "$PREFIX"
git grep -n -F "$SYMBOL" -- "$SOURCE_DIR"
```

   Use the table search terms to locate a definition, its caller, an analogous working implementation and a test. Verify against disk including local edits. Record prefix, revision, query, file:line and why the reference fits or differs. Keep separate prefixes for peer repos. No rerank. Follow AGENTS.md feedback rules after use, dry-run first and keep private details out of reports. If indexing is unsafe, record the gap and use local inspection for triage until a safe reference is available.

4. **Red** — Reproduce each reported failure with a deterministic test on the starting SHA. Use temporary state, fake clocks, barriers, simulated service control and synthetic provider replies. Assert the externally visible result and side effects. Record node ID, command and failure reason. An import error or unrelated failure does not qualify. When already green, verify fixture fidelity and identify the intervening change or unresolved assumption.
5. **Green and refactor** — Make the smallest change satisfying the spec. Run the same test, then its containing file in a separate bounded step using `.venv/bin/pytest tests/test_NAME.py -q --tb=short`. Use the actual path from the register when applicable. Add a negative control and retry, restart or concurrency case where relevant. Refactor only after green and repeat the file. Keep unrelated changes separate. No default full-suite runs.
6. **Review and close** — Record per ID the spec example, source revision, test node, red and green evidence, fix SHA, reviewer, rollout requirement and outcome. States progress from Open through Specified, Red, Green, Reviewed and, where required, Deployed and Verified. A duplicate requires a canonical ID and proof the same regression covers both triggers. A superseded report needs current passing evidence and review. Blocked and unreproduced cases remain open. Reconcile all 517 rows and any later additions before declaring completion.

## Ordered batches

Each row gives the required observable result and an initial XERJ query. The linked register supplies individual failure inputs and original references. Treat historical test files as starting points only.

| Batch | Reports | Contract and acceptance check | Search terms |
|---|---:|---|---|
| [B01](2026-12-15-defect-register.md#b01) | 7 | Build and release identity. Rebuild from locks in isolation. Exercise actual tuning writes in disposable fixtures and surface cleanup failures. Reject missing dependencies and mismatched commit or artifact identities. | `release digest requirements` |
| [B02](2026-12-15-defect-register.md#b02) | 9 | Evidence log. Append after a torn tail and failed rotation. Verify every retained record and an explicit discontinuity on reopen. | `evidence rotate append` |
| [B03](2026-12-15-defect-register.md#b03) | 23 | Backups. Restore into an empty directory and compare manifests, anchors and data. Corrupt copies never count toward retention. Repeat same-day exports. | `snapshot restore retention` |
| [B04](2026-12-15-defect-register.md#b04) | 15 | Vault and credentials. Exercise clean bootstrap, existing state, concurrent rotation and failed publication. Preserve the last usable credential and verified export. | `approle rotate snapshot` |
| [B05](2026-12-15-defect-register.md#b05) | 16 | Controller and leases. Interrupt checkout, dependency install and handoff. Only the current owner may publish a complete revision. Reject stale recaps and clock drift. | `reconcile lease recap` |
| [B06](2026-12-15-defect-register.md#b06) | 4 | Activation journal. Require observed stop, correct invocation and matching live files before terminal success. Preserve recoverability on malformed receipts. | `Activation recover InvocationID` |
| [B07](2026-12-15-defect-register.md#b07) | 16 | Persistent state. Inject contention and reordered writes. Preserve last committed data, retry dirty state and bound request latency. | `sqlite save state` |
| [B08](2026-12-15-defect-register.md#b08) | 34 | Quota and reload. Charge each admitted request once across alias, pool and retry paths. Failed saves and reloads preserve balances and last valid configuration. | `quota reload dirty` |
| [B09](2026-12-15-defect-register.md#b09) | 29 | Admission and drain. Race arrivals with drain, cancellation and evidence errors. No leaked slots, lost requests or successful unpersisted drains. | `admission drain release` |
| [B10](2026-12-15-defect-register.md#b10) | 25 | Lifecycle and deadlines. Bound queues and upstream work. Shutdown accounts for every pending operation. Listener failure exits unsuccessfully. | `shutdown streaming timeout` |
| [B11](2026-12-15-defect-register.md#b11) | 19 | Managed services. Render enabled and disabled configurations twice. Preserve unmanaged files. Confirm credential reload, drain before restart and exclusive worker placement. | `worker restart drain` |
| [B12](2026-12-15-defect-register.md#b12) | 26 | Candidate transactions. Interrupt every phase and resume. Require exact production identity, complete worker detail and independent restoration evidence before success. | `candidate restored_verified` |
| [B13](2026-12-15-defect-register.md#b13) | 43 | Host validation. Use paired real-shaped and simulated fixtures. Require matching device, applied network configuration, storage tag behavior, mount, enforced settings and fresh measurements. Missing evidence cannot pass. | `validate hardware physical` |
| [B14](2026-12-15-defect-register.md#b14) | 12 | Accelerator and model artifacts. Verify device execution and exact artifact paths, hashes and rendered download URLs. Reject renamed or incomplete bundles. | `sycl model stamp` |
| [B15](2026-12-15-defect-register.md#b15) | 26 | Eligibility and failover. Recheck queued work against current health, capacity and attestation. Reject stale peers and invalid breaker recovery samples. | `worker eligible circuit` |
| [B16](2026-12-15-defect-register.md#b16) | 23 | Cache and outcomes. Compare warm and cold routing under changed retry context. Preserve correlation and apply each outcome once. | `cache outcome affinity` |
| [B17](2026-12-15-defect-register.md#b17) | 33 | Provider streams. Replay split frames, malformed calls, empty deltas and conflicting terminal events. Emit only validated calls and one terminal outcome. | `tool_calls finish_reason` |
| [B18](2026-12-15-defect-register.md#b18) | 20 | Responses and compaction. Round-trip chained turns and pending calls through failover. Reject empty or truncated compaction without losing history. | `previous_response_id compact` |
| [B19](2026-12-15-defect-register.md#b19) | 6 | Registry consistency. Reject partial configuration and preserve pending usage and telemetry across reload. | `registry reload` |
| [B20](2026-12-15-defect-register.md#b20) | 40 | Benchmark integrity. Interrupt producers, simulate thermal abort and compare timing and counts with raw samples. Incomplete runs cannot qualify. | `benchmark abort latency` |
| [B21](2026-12-15-defect-register.md#b21) | 41 | Qualification. Reject empty selections, failed oracles, malformed arguments and wrong identities. Require the intended task, worker and complete output. | `qualification oracle tools` |
| [B22](2026-12-15-defect-register.md#b22) | 34 | Observability. Render current inventory, replay outage and idle fixtures, verify alert identity and query fallback. Distinguish absent evidence from healthy zero traffic. | `worker_info alert dashboard` |
| [B23](2026-12-15-defect-register.md#b23) | 16 | Watchdog and incidents. Replay lost telemetry, exhausted budgets, failed remediation and out-of-order alerts. Bound retries and preserve actionable notifications. | `watchdog incident remediation` |

## First delivery and checkpoints

Start B01 with D005 in isolation. Specify the expected result for an exact commit and a deliberately changed artifact. Locate the verifier and its caller, capture the undefined-name failure, then require a matching commit to succeed and a changed gateway file to fail the Git comparison at `tests/test_gateway_release_identity.py:39–41`. Keep the manifest digest branch as a separate control. Inspect `tests/test_gateway_release_identity.py` for the closest fixture. Split dependency reconstruction into a separate change before using that environment as evidence.

B02 precedes B03 because restoration relies on chain boundaries. B04–B06 precede deployment of runtime changes. B07 feeds B08–B10 and B19. B09 and B11 gate candidate recovery in B12. B13–B14 establish the worker facts used in B15. B16–B18 require routing and lifecycle controls. Repeat B08 balance tests after B19. Use B20–B21 to evaluate corrected paths only after their own negative controls pass. B22 must demonstrate current alert inputs before B23 automation is enabled. Keep unverified automation out of rollout decisions throughout.

For B06 use `tests/test_gateway_activation_journal.py` with temporary paths. Hold stop completion pending for D514. Delay restart while the old release ID remains healthy for D515. Replace a restored file during verification for D516. Truncate the previous receipt for D517. In each case assert no premature terminal receipt, then exercise completion or explicit manual recovery and repeat recovery to check idempotence.

## Release boundary

Keep source verification, rendered Ansible behavior, artifact verification and installed acceptance separate. For service changes capture the previous known-good digest, configuration, state backup and rollback evidence before rollout. Validate rendered tasks and handlers twice in isolation. For dashboard edits regenerate with `python3 observability/tools/build_dashboards.py` and check both outputs. For persistent formats prove backward readability or rehearse restoration before migration.

Deployment is outside this planning task. When authorized, check `systemctl is-active aihost-reconcile.service` once and stop on active reconciliation or transfer. Use host-limited, role-tagged Ansible and verify inventory against the installed digest. Respect GPU ownership, MS-S1 remote-only inference, authenticated endpoints and secret handling in AGENTS.md. Check service status and the last 50 journal lines once after changes. Use at most eight requests per bounded probe. Stop promotion on unexpected process changes, lost state, incorrect identity, missing evidence or degraded readiness. Restore the verified prior version through managed rollback when authorized, verify it independently, and leave failed recovery open for intervention. No timer polling or implicit qualification ramps.

Final acceptance requires a reviewed disposition for every register entry, no unresolved blockers, and installed evidence for every production-dependent claim. Track new discoveries separately from this baseline.
