# Cutover attempt — 2026-12-05 (rolled back)

Authorization: operator chose **vLLM + Gufo now** after the bake-off (`REPORT.md`). This note records the
attempted production cutover, why it was stopped, and the state that was restored.

## Outcome

**No production change persists.** Both hosts are serving the pre-cutover engines:

- `ai-5820-01`: `aihost-llama-worker1` (llama.cpp SYCL, Qwen3.8-27B GGUF) + `aihost-llama-worker2`
  (Flash-Next IQ1_M); gateway 3/3 workers.
- `ai-ms-s1-max-01`: `llama-hip-qwen3-8-27b` (llama.cpp HIP, Qwen3.8-27B GGUF); gateway 1/1.
- Inventory, routes, gateway specs and unit files are at commit `7c258b9` (plus this note). The vLLM
  image, INT4 checkpoint, Halogen/Gufo/Strata artifacts stay on disk for the next attempt.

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
