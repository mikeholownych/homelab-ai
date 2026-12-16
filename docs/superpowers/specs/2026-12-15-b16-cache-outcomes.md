# B16 cache and outcome contracts

D025, D256, D319–320, D372–374 and D437–438 require warm and cold routing to agree for retries, previous outcomes, canary affinity, retired model aliases and route reloads. D376 permits custom automatic rule IDs. D255, D375 and D439 prohibit storing provider actions. D258 expires entries before LRU eviction.

D028–029, D257, D321–325 and D440 require fresh correlation IDs on cache hits with original serving headers and attribution. Only the first durable report per retained client/request pair counts. Repeated matching reports are idempotent and conflicting reports rejected. Failed evidence writes must leave counters and subsequent routing unchanged.

XERJ ahb07drain82173 located the older cache lookup at runtime.py:1335. Current orchestrator_runtime/runtime.py:1428–1475 and :1833–1841 bind request context and serving metadata. Lines 873–912 serialize client-scoped reports after evidence acknowledgement. Lines 701–703 already invalidate the cache on reload. Line 1030 supplies a default reason for custom automatic rules. orchestrator_runtime/cache.py:279–311 rejects actions and purges expired entries before LRU eviction. docs/design/07-capability-aware-scheduling.md:385–390 documents the bounded deduplication scope. Ten regressions failed initially. All 21 tests in tests/test_response_cache.py passed, including simultaneous matching and contradictory reports with one evidence event. No live requests.

Replaying a completion with the same client and request ID must preserve its first serving attribution and recorded outcome while retained, including on cache hits.

### D255, D375 and D439 legacy function transcripts

The cache exclusion at orchestrator_runtime/cache.py:108–116 must cover legacy functions and function_call requests, assistant function proposals and function or function_call_output results even with forced caching. These result roles also appear at orchestrator_runtime/runtime.py:1433. A forced cache lookup must still accept an ordinary deterministic request with function_call set to none and no declarations.

XERJ ahb07drain82173 returned runtime.py:767 for report_outcome and missed is_cacheable. Verified the current implementation on disk. Five new forced-cache regressions failed before the change. All 28 tests in tests/test_response_cache.py passed after updating orchestrator_runtime/cache.py:109–119, including the cases at tests/test_response_cache.py:40–59.

XERJ ahb07drain82173 located the cache eligibility call at runtime.py:1298 in its snapshot. Extend tests/test_gateway_release_identity.py:234–276 to require both production IDs to end in the staged SHA-256 and reject cache.py drift during preflight and sealed verification.

## B16 regression replay

A hit must preserve serving headers independently of feedback registration.
After a failed evidence write, a fresh request referencing the original ID
must still route to lead with the cache cleared.

Replayed the current tests against an isolated archive of 6133646 using
`PYTHONPATH="$base" PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_response_cache.py -q --tb=short -k 'not loom_dependency'`.
19 failed, 9 passed and one dependency test was deselected. All three escalation
cases failed, including reload_configuration. The separate header test failed
on X-AIHost-Context-Limit. In the current checkout
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_response_cache.py -q --tb=short`
passed all 29 tests. This verifies local behavior only.

### D438 late cache publication

A completion dispatched before a route reload may finish normally. If its cache write arrives after publication, subsequent requests must still use the new pool. A rejected reload preserves both the active route and its cache. Verify the first request after reload and an actual hit on the next request.

XERJ ahb07drain82173 located the earlier key at runtime.py:1330. At 525dd89, orchestrator_runtime/runtime.py:753–755 rotates the namespace before clearing entries, :1514 binds it to the key and :1896–1901 writes the result. In an isolated archive removing only line 753, tests/test_response_cache.py:289 returned lead after an accepted switch to deep. The rejected reload control passed. With the rotation intact both passed. Line 267 also verifies repeated hits after retry, feedback and reload before comparing with a cold request.

PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_response_cache.py -q --tb=short passed all 31 tests. Read-only Ansible SHA-256 checks from the gateway MainPID working directories on both hosts matched local cache.py (5cb4ea7d68c7) and runtime.py (b471eb334fb1). The reload experiment ran locally only.

### D028–029 and D321–325 outcome isolation

Two clients may reuse an ID on cache hits for different pools. Each report must retain its own serving identity in evidence, metrics and route selection. A failed evidence append must allow a subsequent successful retry to change routing exactly once.

XERJ ahb07drain82173 found report_outcome at runtime.py:767 in the older snapshot. At 363b3ae orchestrator_runtime/runtime.py:928–974 records evidence before counting and scopes retained outcomes by client. The cache path at :1521–1545 restores serving headers and remembers the hit. tests/test_response_cache.py:404 and :428 exercise real completions, evidence, metrics and subsequent pool selection.

Against 6133646, python -m pytest tests/test_response_cache.py -q --tb=short -k 'shared_id or outcome or feedback or cache_hit or replayed_completion' reproduced eight failures. Cached IDs returned not_found, the context header was absent, a failed write retained fail, and all four competing reports were accepted. PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_response_cache.py -q --tb=short passed all 32 tests locally. No live feedback was submitted.

### D320 and D374 compatibility lookup isolation

XERJ ahb07drain82173 located cache_key in runtime.py:1330. The current runtime scopes exact lookups by client and session at orchestrator_runtime/runtime.py:1536–1546. The optional get_semantic compatibility API has no session argument. It must skip scoped entries even when prompt text is identical, preserve scoped exact hits and return only a matching unscoped entry. Exercise both entries together, with the scoped response most recent.

### B16 controller and proposed source replay

All 23 ledger entries map to tests/test_response_cache.py. In isolated
archives, run `python -m pytest tests/test_response_cache.py -q --tb=short -W error -k 'not loom_dependency_restart_notifications'`.
Only the separate Loom restart fixture at line 152 was deselected.
Runtime, cache and test module paths were checked inside each archive.

Controller 13a4a7a7 passed 31 cases and failed the D320/D374 follow-up
at tests/test_response_cache.py:517. An unscoped semantic query returned
the session's candidate response at similarity 1.0. Replacing only
orchestrator_runtime/cache.py with 678d0829 passed all 32 selected cases,
as did proposed source 62890736. Lines 518–522 also verify that exact
scoped access survives and an unscoped match returns the production answer.

A search for get_semantic( in orchestrator_runtime and orchestrator_gateway
found only the definition in both revisions. This reproduces a compatibility
API defect in isolation. It does not establish a live cross-session response.
Gateway rollout and installed verification remain open.
