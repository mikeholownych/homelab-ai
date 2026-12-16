# B17 provider streams

D024 requires both HTTP gateways to time only deltas carrying content, reasoning or tool output. Role, empty, usage and terminal frames must preserve the timing baseline. The request average and Prometheus histogram must agree. Preserve frame delivery independently of timing.

A tool fragment containing only index, type or empty strings must leave timing untouched. Nonempty tool IDs, names and argument fragments count as output.

XERJ drain417926481 located the original ASGI timing state at asgi.py:413. orchestrator_gateway/asgi.py:429 and server.py:515 now share chat_contract.py:8–31. orchestrator_runtime/runtime.py:2622–2627 consumes the average. vllm-top/src/fleet/telemetry.rs:122–132 reads the exported sum and count directly, so no display conversion is needed. tests/test_tiered_quotas.py:380–436 reproduced five and seven intervals for three output frames. Both transports now report two intervals totaling six seconds and a three-second average under the controlled clock. All 27 tests passed offline.

## Provider SSE assembly

Both provider transports require integer choice index zero. A metadata-only usage trailer must preserve prior token counts.

D240/D305/D363/D436/D496 require the first terminal choice to close the choice stream. Reject later choices before callback delivery while accepting usage trailers and DONE. D364/D435 require a stable ID per nonnegative integer tool index while supporting split names and arguments. D499 requires empty usage trailers to preserve earlier exact counts. XERJ tenstream48165 located _complete_stream, checked locally at orchestrator_runtime/stream_adapter.py:298–364. Exercise the transport through tests/test_gateway_provider_adapter_contract.py:82.

Seven regressions failed before the change. tests/test_gateway_provider_adapter_contract.py:207–249 checks callback counts and reconstructed output. orchestrator_runtime/stream_adapter.py:16–40 validates fragments and :359–386 closes choice delivery while accepting usage. A null terminal delta remains equivalent to an empty delta.

## Runtime tool delivery

D241–243, D306, D308–311, D358–362, D432–434 and D491–493 require generation to commit on a tool fragment and publication to wait for the entire validated result. Validate every call independently of finish reason, including unique nonblank IDs, function type, name and JSON object arguments. Retain formatting repair. Reject malformed terminals with 502. Preserve filter and length outcomes and suppress executable calls on incomplete responses. XERJ ahb07drain82173 located runtime telemetry. Local orchestrator_runtime/runtime.py:2227–2264,2417–2456,2510–2593 establishes delivery order and orchestrator_gateway/chat_contract.py:284–299 defines replayable history.

All 17 initial cases failed before remediation. A disconnect during deferred delivery also reproduced a false success count. tests/test_orchestrator_runtime.py:1389 onward covers the 18 regressions. orchestrator_runtime/runtime.py:2254–2265 commits the route, :2445–2475 enforces terminal validation, and :2617–2655 publishes inspected calls before recording success. orchestrator_runtime/reasoning.py:125–131 preserves filtered termination. The targeted runtime file passed all 137 cases.

## Cancellation and reasoning

D307 requires a deadline check after dequeue even for DONE. A frame arriving exactly at the deadline has no remaining budget and must time out before delivery (orchestrator_runtime/stream_adapter.py:94–100,344 and tests/test_streaming_backpressure.py:237–260). D494–495 require one terminal failure with incomplete items for a connected Responses client after partial cancellation, including when the cancellation flag is already set. XERJ drain417926481 located ASGI delivery. Local orchestrator_gateway/asgi.py:535–550 skips cancellation before orchestrator_gateway/responses.py:282–287 can finalize items. D497 requires reasoning and withheld tool output to contribute to estimates, preserving exact provider counts per orchestrator_runtime/runtime.py:2507–2516 and token_budget.py:44–68. D498 requires carrying the effective thinking flag across peer translation at orchestrator_runtime/stream_adapter.py:178–202 without disclosing internal controls or unrequested reasoning.

Four cases initially failed in tests/test_streaming_backpressure.py:298–352. Both cancellation variants now emit one failure after partial text, peer reasoning follows the effective toggle, and twelve reasoning characters produce three estimated tokens while exact usage wins. Lines 355–367 cover withheld calls counted without delivery. All 19 tests passed locally including queue deadline and socket disconnect coverage. Starlette emitted a TestClient dependency deprecation warning.

### D499 partial usage trailers

XERJ ahb07drain82173 returned runtime.py:2325 for completion_tokens. On disk orchestrator_runtime/token_budget.py:44–83 accepts nonnegative integer counts and excludes Booleans. The shallow merge at orchestrator_runtime/stream_adapter.py:392–393 must preserve earlier exact counts across malformed replacements and partial detail objects. Later valid counts including zero still take precedence.

tests/test_gateway_provider_adapter_contract.py:271–280 reproduced loss of all three top-level counts and cached_tokens before the change. The merge at orchestrator_runtime/stream_adapter.py:16–27,405–408 now preserves them. All 21 local provider adapter tests passed.

### D495 terminal payload

A failure after interleaved reasoning, text and function arguments must retain the emitted item IDs in order and mark all three partial items incomplete in the serialized event. Exercise failure serialization independently of ASGI cancellation.

### Independent tool validation checks

Check the terminal result independently of early tool publication. A malformed call must fail with HTTP 502 even under stop or content_filter. Missing identity fields must also fail. Verify callback suppression separately, including on filtered valid calls.

The [B10 final poll replay](2026-12-15-b10-lifecycle.md#d428429-final-poll) includes the runtime tool tests. All 22 tool cases failed on 6133646 and passed locally. Eleven invalid inputs returned ok on baseline. These checks cover runtime results and callbacks. The following endpoint replay covers Responses events separately.

### D491–493 Responses events

Exercise the ASGI endpoint through the runtime with a streaming provider. Reject malformed tool arguments under both tool_calls and stop with a single response.failed and no argument or item events. A filtered valid call must finish incomplete with content_filter and no call. A valid unfiltered call must still reach the client exactly once.

Ran `python -m pytest tests/test_streaming_backpressure.py -q --tb=short -k responses_tool_terminal` with the working tests in the 6133646 archive. Three cases failed. The baseline published tool events before failure under tool_calls and emitted response.completed for both malformed stop and filtered calls. The valid call passed. The local file passed all 38 cases including the control. This uses an in-process ASGI client, real runtime and simulated provider.

### Provider SSE termination and fragment identity

Reject late text even when the same frame also changes length to stop. Never forward the conflicting frame. At a shared index, two named fragments with different IDs must fail before the second reaches a callback. Repeating an identical ID must allow normal name and argument reconstruction.

Ran `python -m pytest tests/test_gateway_provider_adapter_contract.py -q --tb=short -k 'terminal_choice or invalid_tool_fragment or split_tool or requires_integer or usage_details or usage_trailers or conflicting_tool'` against the working test file in the isolated 6133646 archive. Thirteen cases failed. The matching-ID control passed. Locally `.venv/bin/pytest tests/test_gateway_provider_adapter_contract.py -q --tb=short` passed all 24 tests. The SSE fixture uses a loopback HTTP server with scripted frames.

### D024 sparse output

A stream with one output delta has a first-token time but no inter-token interval. A length termination before any output has neither measurement. Test both transports with usage-only and terminal frames and check the recorded request alongside both histograms.

A worker connection reset before output must produce a failed stream record with no token timings. Record the exception class without its potentially sensitive message. Preserve the gateway error event.

Replayed `python -m pytest tests/test_tiered_quotas.py -q --tb=short -k stream_timing_ignores` with the working test file against 6133646. Seven cases failed and empty ASGI passed. Before the runtime change both reset cases lacked request records locally. After sharing the failure recorder, `.venv/bin/pytest tests/test_tiered_quotas.py -q --tb=short` passed 42 cases with one Starlette deprecation warning. These tests use an in-process ASGI client and loopback synchronous server.

### D024 buffered tool timing

For both transports, a reasoning delta followed by buffered tool fragments and one validated call produces exactly one interval. Measure it through publication of the inspected call. Partial arguments must never reach the client or add timing samples.

XERJ drain417926481 returned no exact histogram hit. At a92f79c, orchestrator_runtime/runtime.py:2316–2328 buffers tool fragments and :2678–2690 publishes the validated call. orchestrator_gateway/asgi.py:434 and server.py:518 use chat_contract.py:20–43. tests/test_tiered_quotas.py:419–508 checks the delivered call, histogram and request telemetry.

Against 6133646, python -m pytest tests/test_tiered_quotas.py -q --tb=short -k stream_timing_ignores gave nine failures and one pass. The tool scenarios recorded three and five intervals. Both now record one eight-second interval under the fixture clock. PYTHONPATH=/tmp/b23-red.oE82dzRt/deps .venv/bin/pytest tests/test_tiered_quotas.py -q --tb=short passed 45 tests. Both running gateway working directories matched local SHA-256 hashes for asgi.py (b8b13d8ddfe5), server.py (1e0add1c75ba) and chat_contract.py (ae149faccaee). Streaming tests ran locally.

### Interleaved calls and terminal trailers

D364 and D435 require independent assembly by index when fragments arrive in reverse order. A conflicting ID in the second fragment of a frame must prevent the entire frame reaching the callback. For D240, D305, D363, D436 and D496, usage trailers cannot reopen a terminal stream. D499 permits empty usage after exact counts without changing a length finish.

XERJ tenstream48165 found _complete_stream at stream_adapter.py:213. Verified orchestrator_runtime/stream_adapter.py:16–52 and :369–423 on 0f29649. Replaying tests/test_gateway_provider_adapter_contract.py:303 and :328 with python -m pytest tests/test_gateway_provider_adapter_contract.py -q --tb=short -k 'interleaved_tool_ids or cannot_reopen' on 6133646 reproduced three failures. The valid interleaving control passed. The current .venv/bin/pytest tests/test_gateway_provider_adapter_contract.py -q --tb=short passed all 28 cases against local fixtures. Ansible verified SHA-256 5e6d0335b834334b043566e27e5f30a3132abe62266f55f0d1e48259929f0ff6 for stream_adapter.py in both running gateway working directories.

### Atomic delivery of multiple calls

For D242, D308, D310, D358, D362, D432–433 and D491–492 a valid first call must remain withheld if the second call fails validation, including when the provider reports stop. With two valid calls, the client must receive both in order exactly once and the final message must contain the same repaired arguments.

XERJ ahb07drain82173 returned runtime.py:2245 in the earlier snapshot. At 3cc9a00 orchestrator_runtime/runtime.py:72–92 validates each call, :2355–2362 repairs arguments, :2512–2529 rejects malformed calls and suppresses incomplete output, and :2678–2690 delivers inspected calls. tests/test_orchestrator_runtime.py:1591 verifies both finish reasons and admission release.

On 6133646, python -m pytest tests/test_orchestrator_runtime.py -q --tb=short -k 'parallel_tool_delivery or malformed_calls or incomplete_tool_generation or tool_fragment_prevents or unusable_call or nonscalar_finish or authority_rejection_prevents or tool_delivery_disconnect' yielded 26 failures and two passing valid-call controls. Both malformed second-call cases reached the callback. PYTHONPATH=/tmp/b23-red.oE82dzRt/deps .venv/bin/pytest tests/test_orchestrator_runtime.py -q --tb=short passed 160 tests locally. Read-only Ansible checks matched the checkout SHA-256 hashes of runtime.py (b471eb334fb1) and reasoning.py (05614107c624) in both running gateway working directories.

### Streaming cancellation and quota evidence

D307 must close both upstream objects on timeout. D494–495 require one terminal event and no retained worker slot. D497 requires estimated and exact reasoning token counts to reach client, pool and model usage exactly once. D498 covers both reasoning field names under both thinking settings.

XERJ tenstream48165 returned no remaining hit. At 3429271 orchestrator_runtime/stream_adapter.py:56–73 retains either spelling internally but exposes only explicitly enabled reasoning_content. Lines 354–365 enforce the deadline. token_budget.py:44–71 and runtime.py:2569–2577 account for generated tokens. tests/test_streaming_backpressure.py:247,335,365,383 cover cleanup, terminal uniqueness, privacy and all three quota totals.

On 6133646, python -m pytest tests/test_streaming_backpressure.py -q --tb=short -k 'expiry_during_queue or connected_responses or peer_preserves or reasoning_only or failed_stream_marks' reproduced nine failures with four passing controls. PYTHONPATH=/tmp/b23-red.oE82dzRt/deps .venv/bin/pytest tests/test_streaming_backpressure.py -q --tb=short passed 42 locally. Ansible verified matching SHA-256 hashes for token_budget.py (fb951049ac8c) and responses.py (4175d8c5ddaa) in both running gateways' working directories.

### D240, D364 and D499 ambiguous JSON members

Reject duplicate object keys at every depth before a provider response can replace an earlier finish reason, tool ID or usage count. Both regular and SSE decoding must raise ProviderError. The ambiguous frame must never reach the callback. XERJ tenstream48165 located _complete_stream at historical line 213. Current decoders are in orchestrator_runtime/stream_adapter.py:249,375.

### D311, D360 and D434 nested argument integrity

The JSON string inside function.arguments must reject duplicate keys at any depth, nonfinite numeric overflow and values beyond parser recursion or integer limits. Return 502 with no tool delivery or held admission slot. Preserve deadline tests when provider decoding supplies keyword arguments. XERJ ahb07drain82173 located the historical runtime call site at runtime.py:2081. Current repair at orchestrator_runtime/runtime.py:2392–2397 precedes validation at :93 and :2546.

### Tool argument replay on 16 December 2026

In the [B10 runtime replay](2026-12-15-b10-lifecycle.md#d428-and-d429-transport-replay-on-16-december-2026),
installed source 442f1a78 returned ok for duplicate nested keys and numeric
overflow. A 5,000-digit integer and 10,000 nested arrays returned no
http_status. These four cases failed with and without the isolated
transport patch. Proposed source 8cf2764a passed all 13 parameter cases
at tests/test_orchestrator_runtime.py:1446–1462, including HTTP 502,
zero published chunks and no retained slot. This was an offline replay.

### Runtime replay and parser dependency

D241–243, D306, D308–311, D358–362 and D432–434 map to
tests/test_orchestrator_runtime.py:1441–1485,1575–1595. Both archives used
13a4a7a7 host variables for the router fixture. The harness checked paths
for the runtime, stream adapter and test module after pytest returned.

`python -m pytest tests/test_orchestrator_runtime.py -q --tb=short -W error -k 'malformed_calls or nonscalar_finish or tool_fragment or incomplete_tool_generation or unusable_call'`

Controller 13a4a7a7 passed 22 cases and failed four at lines 1452–1462
(duplicate keys, overflow, oversized integer and excessive nesting).
Applying only the runtime.py diff from 2021db5b failed at import because
the controller stream_adapter.py lacks _unique_fields. Adding the adapter
from 0d7f7eae to that isolated patch passed all 26 selected cases. The
complete proposed source at 0d7f7eae also passed 26 with 143 deselected.
Keep both modules together in the gateway artifact. No live requests ran.

### D240, D305, D363–364, D435–436, D496 and D499 adapter replay

`python -m pytest tests/test_gateway_provider_adapter_contract.py -q --tb=short -W error`
used loopback fixtures and mocked provider replies. Both source archives
passed terminal delivery, conflicting tool IDs, split names and usage
trailer checks at tests/test_gateway_provider_adapter_contract.py:228–339.

Controller 13a4a7a7 passed 28 cases and failed all six duplicate-field
cases at lines 342–366. Streaming and nonstreaming replies with repeated
finish reasons, tool IDs or prompt token counts failed to raise ProviderError.
Applying only the stream_adapter.py diff from 458a4413 to the controller
archive passed all 34 cases. Proposed revision 5c1e00ee also passed 34.
The decoder uses _unique_fields at orchestrator_runtime/stream_adapter.py:16,256,386
in that revision. Each run verified the loaded adapter, runtime and test
paths under its own archive. Installed gateway verification remains open.

### D307, D491–495 and D497–498 backpressure replay

`python -m pytest tests/test_streaming_backpressure.py -q --tb=short -W error`
passed 47 cases on controller source 13a4a7a7, including the eight mapped
defects at tests/test_streaming_backpressure.py:257,345,375,393,519,544.
Two additional cases at lines 647–672 showed that cancellation or deadline
expiry during the start callback still caused a reader thread to be constructed.

Applying only c6e979ae's stream_adapter.py change to that archive passed
all 49 cases. The budget check immediately after on_start() prevented reader
construction and reads, and both response and connection closed once.
Proposed e9cad455 also passed all 49. All three runs checked ASGI, runtime,
adapter and test module paths inside their respective archives. These were
isolated checks. The gateway rollout and installed replay are pending.

### D024 timing replay on 16 December

The file-backed pytest harness ran tests/test_tiered_quotas.py with
`-q --tb=short -W error -vv` against isolated archives. All 11 stream timing
cases passed on both 13a4a7a7 and 29a83a6f (tests/test_tiered_quotas.py:417–510,550).
The stale shutdown multiprocessing case also passed in both archives.
The controller passed 51 of 53 cases. Its two failures involved duplicate
drain fields (duplicate-drained and duplicate-worker, B09, 42f676a2).
The proposed revision passed all 53. This completes isolated replay coverage
of the 33 B17 reports. Installed replay and independent review remain open.

### D311, D360 and D434 portable nesting bound

Both installed interpreters accepted 10,000 nested arrays on 16 December.
For provider function arguments, allow up to 128 simultaneously open JSON
objects and arrays including the required root object. This explicit limit
leaves room for nested structured inputs while keeping validation independent
of interpreter recursion settings. Ignore delimiters inside escaped strings.
Reject the 129th container before decoding, release admission and return
HTTP 502 without tool delivery. XERJ located the historical runtime at
runtime.py:2245. The current argument decoder is in
orchestrator_runtime/runtime.py:99–103 at bb7c90b0.
