#!/bin/bash
set -euo pipefail
ROOT=/var/lib/local-ai/inferssd-eval
CTX="${1:-65536}"
PORT="${2:-8192}"
MAX_WAIT="${3:-900}"
RUN=$ROOT/runs/flashnext-ud-iq1s-ctx${CTX}
PID=$(cat "$RUN/serve.pid")
SAMPLE_DIR=$RUN/samples
mkdir -p "$SAMPLE_DIR"

sample() {
  local tag=$1
  local out=$SAMPLE_DIR/${tag}.txt
  {
    echo "ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "tag=$tag"
    awk '/^(MemTotal|MemAvailable|SwapTotal|SwapFree|Cached|Buffers|Committed_AS|AnonPages|Mapped):/{print}' /proc/meminfo
    for f in /sys/class/drm/card*/device/mem_info_gtt_used \
             /sys/class/drm/card*/device/mem_info_gtt_total \
             /sys/class/drm/card*/device/mem_info_vram_used \
             /sys/class/drm/card*/device/mem_info_vram_total \
             /sys/class/drm/card*/device/gpu_busy_percent; do
      [[ -r "$f" ]] && echo "$f=$(cat "$f")"
    done
    if [[ -r /proc/$PID/status ]]; then
      awk '/^(Name|Pid|VmRSS|VmSize|VmSwap|Threads):/{print}' /proc/$PID/status
      # cgroup memory if available
      cg=$(awk -F: '/memory/{print $3; exit}' /proc/$PID/cgroup 2>/dev/null || true)
      if [[ -n "${cg:-}" ]]; then
        for base in /sys/fs/cgroup "$cg" /sys/fs/cgroup"$cg"; do
          [[ -r "$base/memory.current" ]] && echo "cgroup_memory.current=$(cat "$base/memory.current")"
          [[ -r "$base/memory.max" ]] && echo "cgroup_memory.max=$(cat "$base/memory.max")"
          [[ -r "$base/memory.swap.current" ]] && echo "cgroup_memory.swap.current=$(cat "$base/memory.swap.current")"
          [[ -r "$base/memory.swap.max" ]] && echo "cgroup_memory.swap.max=$(cat "$base/memory.swap.max")"
        done
      fi
    fi
    # child processes
    pgrep -P "$PID" -l 2>/dev/null || true
    ps -o pid,ppid,rss,vsz,pcpu,pmem,comm --ppid "$PID" 2>/dev/null || true
    # iostat-ish for model path device
    if command -v iostat >/dev/null; then
      iostat -dxm 1 1 2>/dev/null | tail -20 || true
    fi
    # amd-smi if present
    if command -v amd-smi >/dev/null; then
      timeout 5 amd-smi metric --usage --mem-usage 2>/dev/null | head -80 || true
    fi
  } > "$out"
  echo "sampled $out"
}

# One foreground deadline owns both sampling and readiness. A failed probe
# cannot leave a sampler running after the caller exits.
[[ $MAX_WAIT =~ ^[1-9][0-9]{0,3}$ ]] && (( MAX_WAIT <= 900 )) || exit 64
deadline=$((SECONDS + MAX_WAIT))
ok=0
for ((i=0; SECONDS < deadline && i < MAX_WAIT; i++)); do
  if ! kill -0 "$PID" 2>/dev/null; then
    echo "PROCESS_DIED"
    tail -100 "$RUN/serve.stderr" || true
    exit 2
  fi
  sample "t$(printf '%04d' "$i")"
  if curl -fsS --max-time 2 "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1 ||
     curl -fsS --max-time 2 "http://127.0.0.1:${PORT}/v1/models" >/dev/null 2>&1; then
    ok=1
    break
  fi
  remaining=$((deadline - SECONDS))
  (( remaining > 0 )) || break
  timeout "$((remaining < 10 ? remaining : 10))" tail --pid="$PID" -f /dev/null || test "$?" -eq 124
done
sample "ready_or_timeout"

echo "HEALTH_OK=$ok"
curl -sS --max-time 5 "http://127.0.0.1:${PORT}/health" | head -c 2000 || true
echo
curl -sS --max-time 5 "http://127.0.0.1:${PORT}/v1/models" | head -c 4000 || true
echo
curl -sS --max-time 5 "http://127.0.0.1:${PORT}/props" | head -c 8000 || true
echo
# Capture last log lines for backend ID
tail -200 "$RUN/serve.stdout" > "$RUN/serve.stdout.tail"
tail -400 "$RUN/serve.stderr" > "$RUN/serve.stderr.tail"
# Find InferSSD run logs under home
find "$ROOT" -type f \( -name '*.log' -o -name '*.json' \) -mmin -30 2>/dev/null | head -50 > "$RUN/recent_files.txt" || true
ls -la "$ROOT/state" 2>/dev/null || true
ls -la "$ROOT/state/runs" 2>/dev/null || true
# Grep backend/HIP hints from stderr/stdout
grep -E -i 'rocm|hip|vulkan|cuda|backend|gpu|device|ggml|expert|ssd|context|kv|n_ctx|cgroup|memory|offload|vram|gtt' \
  "$RUN/serve.stderr" "$RUN/serve.stdout" 2>/dev/null | tail -200 > "$RUN/backend_hints.txt" || true
test "$ok" -eq 1
