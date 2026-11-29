#!/bin/bash
# Follow-up: retest ~60k fill at --context 65536 with production llama stopped,
# then restore production. Isolates co-resident GPU pressure from -b/-ub=n_ctx OOM.
set -euo pipefail
ROOT=/var/lib/local-ai/inferssd-eval
RUN=$ROOT/runs/followup-60k-noprod
CTX=65536
PORT=8192
TARGET_TOKENS="${1:-55000}"
mkdir -p "$RUN"
PROD=llama-hip-qwen3-8-27b.service

restore_prod() {
  echo "RESTORE_PROD $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  systemctl start "$PROD" || true
  # wait up to 3 minutes for listen
  for i in $(seq 1 36); do
    if ss -ltn | grep -q ':8101 '; then
      echo "PROD_LISTEN_OK"
      systemctl is-active "$PROD" || true
      return 0
    fi
    sleep 5
  done
  echo "PROD_LISTEN_TIMEOUT"
  systemctl status "$PROD" --no-pager -l | head -40 || true
  return 1
}

trap 'restore_prod' EXIT

{
  echo "ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "target_tokens=$TARGET_TOKENS"
  systemctl is-active "$PROD" || true
  awk '/^(MemAvailable|SwapFree|AnonPages):/{print}' /proc/meminfo
  for f in /sys/class/drm/card*/device/mem_info_gtt_used \
           /sys/class/drm/card*/device/mem_info_gtt_total \
           /sys/class/drm/card*/device/gpu_busy_percent; do
    [[ -r "$f" ]] && echo "$f=$(cat "$f")"
  done
} > "$RUN/before.txt"

echo "STOP_PROD"
systemctl stop "$PROD"
sleep 5
ss -ltn | grep ':8101 ' && echo "WARN_8101_STILL_UP" || echo "8101_free"

# Sample free GTT with prod down
{
  echo "ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  awk '/^(MemAvailable|SwapFree|AnonPages):/{print}' /proc/meminfo
  for f in /sys/class/drm/card*/device/mem_info_gtt_used \
           /sys/class/drm/card*/device/gpu_busy_percent; do
    [[ -r "$f" ]] && echo "$f=$(cat "$f")"
  done
} > "$RUN/after_prod_stop.txt"

"$ROOT/bin/inferssd_stop_eval.sh" "$PORT" || true
"$ROOT/bin/inferssd_start_serve.sh" "$CTX" "$PORT"
"$ROOT/bin/inferssd_wait_and_sample.sh" "$CTX" "$PORT" 900

# Capture load / KV / cmdline
LOG=$(ls -1dt "$ROOT"/state/runs/*/server.log | head -1)
grep -E 'ggml_cuda_init|Device 0|CPU_Mapped|ROCm0 model|llama_kv_cache: size|llama_context: n_ctx |vram.reserve|defer expert|offloaded' \
  "$LOG" | grep -v ssd_ | head -60 > "$RUN/load_hints.txt" || true
pgrep -af 'inferssd-eval/.*/inferssd-server' | head -3 > "$RUN/cmdline.txt" || true

python3 "$ROOT/bin/inferssd_fill_only.py" \
  --base "http://127.0.0.1:${PORT}" \
  --out "$RUN/measure_${TARGET_TOKENS}.json" \
  --target-tokens "$TARGET_TOKENS" \
  --timeout 14400 \
  | tee "$RUN/measure_summary.txt"

# Post samples + failure hints
{
  echo "ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  awk '/^(MemAvailable|SwapFree|AnonPages):/{print}' /proc/meminfo
  for f in /sys/class/drm/card*/device/mem_info_gtt_used \
           /sys/class/drm/card*/device/gpu_busy_percent; do
    [[ -r "$f" ]] && echo "$f=$(cat "$f")"
  done
  curl -fsS --max-time 5 "http://127.0.0.1:${PORT}/health" || echo HEALTH_DOWN
} > "$RUN/after_measure.txt"

grep -E 'OOM|graph_reserve|abort|prompt eval time|eval time|new prompt|truncated|ubatch' \
  "$LOG" | grep -v ssd_ | tail -80 > "$RUN/server_tail_hints.txt" || true

# Stop InferSSD before restoring prod (trap also restores)
"$ROOT/bin/inferssd_stop_eval.sh" "$PORT" || true
# Explicit restore (trap will also run)
restore_prod
trap - EXIT
echo FOLLOWUP_DONE
