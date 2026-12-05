# Cutover attempt — 2026-12-05 (rolled back)

Authorization: operator chose **vLLM + Gufo now** after the bake-off (`REPORT.md`). This note records the
attempted production cutover, why it was stopped, and the state that was restored.

## Outcome (final, 2026-12-05)

- **MS-S1 is cut over to Gufo** (commit `85c117b`, `inference_service` role): `aihost-gufo-worker`,
  Qwen3.8-27B UD-Q4_K_M + DFlash2, 11/11 quality, tool call verified through the 5820 gateway
  (`engineering/interactive-rocm` -> calculator 17*19). ufw keeps 8101 reachable only from 10.0.8.5.
- **The 5820 lead stays on llama.cpp SYCL.** vLLM itself is healthy (11/11 thinking off, 3.5x decode),
  but vLLM 0.34 **renames `reasoning_content` to `reasoning`**; the gateway only reads
  `reasoning_content`, so the reasoning-on lead route returned the trace inline. That needs a small
  gateway normalization (plus a release id) before the lead can move.
- 5820 deep stays on llama.cpp; Strata needs a gateway engine adapter.
- The 5820 lead, gateway spec and routes are back at the pre-cutover state; gateway 3/3. MS-S1 1/1.
- The vLLM image, INT4 checkpoint, Gufo/Halogen/Strata artifacts and the `inference_service` role stay
  in the tree for the next attempt.

## What was attempted

A generic `inference_service` role was written to run the measured engines from an explicit argv
(vLLM worker on GPU 0, Gufo on MS-S1), with inventory and gateway worker-spec updates for the vLLM
artifact (`sha256:fd5c287e…`, `engine: vllm`, `--tool-call-parser qwen3_coder`, MTP-3) and a verified
capability record. The 5820 play was run with `--limit ai-5820-01 --tags engines`.

## Failures, in order

1. **Template directive join.** `ReadWritePaths=… /run/user/999` and `PrivateTmp=true` rendered as
   one line (`…/run/user/999PrivateTmp=true`) because Jinja `trim_blocks` dropped the newline after
   `{% endfor %}`. systemd failed with `226/NAMESPACE`. Fixed with a blank line.
2. **systemd quoting of JSON.** `--speculative-config {"method":"qwen3_5_mtp",…}` reached vLLM as
   `{method:qwen3_5_mtp,…}`; systemd consumed the double quotes. Fixed by single-quoting argv items
   that contain a double quote.
3. **Wrong success signal.** The playbook's `wait_for 127.0.0.1:8000` was satisfied by the **old**
   llama worker (still listening while the new unit crash-looped), so the play reached the timeout
   rather than failing at the real error. The vLLM unit was not healthy at any point.
4. **Reconcile interference.** The controller's `aihost-reconcile.timer` converged the host during the
   attempt and restored the old worker / removed the uncommitted vLLM unit. A cutover deployed from an
   uncommitted working tree is not stable against the scheduled converge.

The host was restored from `/tmp/rollback-aihost-llama-worker1.service`; the vLLM unit and its env
file (which held the worker key) were removed; `llama-sycl-worker1` is up and healthy.

## What the next attempt needs

1. Land the role/inventory/gateway changes **in a commit** first; run the same play against the
   committed tree so the reconcile timer converges to the same state.
2. Use the existing `vllm_xpu` role (it already handles worker config, API key, readiness and
   recovery records) rather than a new generic role, or finish and test the generic role offline
   (unit rendering + a start with the old worker stopped) before any production run.
3. Make the deployment gate on the **new unit's** readiness (`/v1/models` with the worker key), not on
   a TCP port that the old engine can still hold; stop and verify the old unit is gone first.
4. Keep the vLLM start command in the exact form measured: positional model path, `--max-num-seqs 64`,
   `--tool-call-parser qwen3_coder`, `--speculative-config` JSON, `--api-key` from the environment.
5. For Gufo, decide the auth boundary before the run: loopback plus a gateway hop, a bearer proxy, or
   the documented ufw-only bind (8101 from 10.0.8.5). The measured worker is otherwise ready.

The performance/quality decision is unchanged; only the deployment path failed.
