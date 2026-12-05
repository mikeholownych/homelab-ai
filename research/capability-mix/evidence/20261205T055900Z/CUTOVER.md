# Cutover attempt — 2026-12-05 (rolled back)

Authorization: operator chose **vLLM + Gufo now** after the bake-off (`REPORT.md`). This note records the
attempted production cutover, why it was stopped, and the state that was restored.

## Outcome (final, 2026-12-05)

- **5820 GPU 0 (lead): vLLM XPU 0.34 + RedHat INT4 + MTP-3** (`aihost-vllm-worker1`).
  Quality 11/11; `engineering/lead` splits `reasoning_content` from `content`;
  `engineering/interactive` reasons off; tool calls verified.
- **5820 GPU 1 (deep): Strata 0.2.27 / engine 0.1.73** (`aihost-strata-worker`) serving
  the existing IQ1_M pack. Strata is llama-server-shaped (`/props`, `/slots`,
  `/v1/models`, `/metrics/prometheus`, `reasoning_content`), so the existing
  `llama.cpp` adapter applies; no gateway code was needed. 45k measured 1,887
  prefill / 37.7 decode vs 315 / 14.2; quality 11/11; `engineering/deep` tool call
  and `reasoning_content` verified.
- **MS-S1: Gufo 0.40** with UD-Q4_K_M + DFlash2, 11/11, tool call verified.
- Gateways 3/3 and 1/1. The controller reconcile snapshot was pinned at
  `643dfce` (it reverted the engines at 09:01); it is now updated to `ace701d`,
  the commit that ships this state, and the timers are active again.

### Strata service notes

- CLI installed at `/opt/strata` (launcher + `strata.py` + `strata_cli` +
  `strata_control` + `strata_tokenizer` under `tools/` + the private Python).
  `strata_worker_cli_sha256` pins `/opt/strata/bin/strata`.
- Run config `/etc/strata/iq1_m-64k.json` points at the stable pack
  (`/var/lib/local-ai/strata-data/packs/coder-iq1_m`), the GGUF files, and the
  expert profile copied into the data dir. The engine package lives in
  `/root/.local/share/strata`.
- The unit runs as **root** (`strata serve` host process). This is a deliberate
  deviation from the rootless-container model for the other engines: Strata is
  distributed as a signed host CLI/engine, not a container. Revisit if a rootless
  install is required.
- First start after a reboot takes 2-3 minutes (expert load); `TimeoutStartSec`
  is 900 s and the deep route falls back to the vLLM lead.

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

## vLLM-top / Strata telemetry (2026-12-05 09:30-10:00)

- Added a `strata` engine adapter (llama-shaped `/props`, no `/apply-template`) and mapped its
  `llamacpp:` series. The gateway reads Strata's Prometheus at `/metrics/prometheus` (its `/metrics`
  is JSON), so `/health` now publishes `engine: strata` with `requests_running`, `requests_waiting`,
  `kv_cache_usage`, token counters and prefix-cache hit ratio. vllm-top renders the deep worker as
  `deep/strata` with live rates; no vllm-top binary rebuild was needed.
- Gateway release identity is `98b1b24` (Strata stats fix); the controller snapshot is now at
  `3936e35` and the reconcile timers are active.

## MS-S1 reboot incident (09:41-09:55)

The parallel unified-memory tuning candidate (`9c04590`, `amdgpu.gttsize` + `ttm.pages_limit`)
rebooted MS-S1. On boot the Ubuntu default
`kernel.apparmor_restrict_unprivileged_userns=1` returned, so rootless podman could not create its
user namespace (`unshare -Ur` failed with `uid_map: Operation not permitted`); the Gufo container
exited 125 and the gateway sat in activation. A stale `/run/user/999/libpod/tmp/pause.pid` from the
failed starts compounded it.

Recovery: set `kernel.apparmor_restrict_unprivileged_userns=0` in
`/etc/sysctl.d/99-aihost-userns.conf`, clear `/run/user/999/{libpod,containers}`, and restart
`aihost-gufo-worker`. The worker and both gateways recovered (5820 3/3, MS-S1 1/1). Any future OS
tuning reboot must preserve that sysctl (or ship an AppArmor profile that permits podman's userns);
it is not yet in the repo's tuning profile.
