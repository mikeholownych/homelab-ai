#!/bin/bash
set -euo pipefail
ROOT=/var/lib/local-ai/inferssd-eval
REL=$ROOT/releases/261122.341-4cb86d291ae7
COMPAT=$ROOT/libcompat
MODEL1=$ROOT/models/Qwen3.8-Flash-Next-UD-IQ1_S/UD-IQ1_S/Qwen3.8-Flash-Next-UD-IQ1_S-00001-of-00003.gguf
CTX="${1:-65536}"
PORT="${2:-8192}"
RUN=$ROOT/runs/flashnext-ud-iq1s-ctx${CTX}
mkdir -p "$RUN" "$ROOT/bin"

cat > "$ROOT/bin/inferssd" <<'WRAP'
#!/bin/sh
export INFERSSD_HOME="${INFERSSD_HOME:-/var/lib/local-ai/inferssd-eval}"
export INFERSSD_RESOURCES="${INFERSSD_RESOURCES:-/var/lib/local-ai/inferssd-eval/releases/261122.341-4cb86d291ae7/engine-resources.json}"
export PATH="/var/lib/local-ai/inferssd-eval/releases/261122.341-4cb86d291ae7/venv/bin:$PATH"
export LD_LIBRARY_PATH="/var/lib/local-ai/inferssd-eval/libcompat:${LD_LIBRARY_PATH:-}"
exec /var/lib/local-ai/inferssd-eval/releases/261122.341-4cb86d291ae7/venv/bin/inferssd "$@"
WRAP
chmod 755 "$ROOT/bin/inferssd"

# Stop leftovers from prior eval runs only
if [[ -f "$RUN/serve.pid" ]]; then
  old=$(cat "$RUN/serve.pid" || true)
  if [[ -n "${old:-}" ]] && kill -0 "$old" 2>/dev/null; then
    kill "$old" 2>/dev/null || true
    sleep 2
    kill -9 "$old" 2>/dev/null || true
  fi
fi
# Also stop any process listening on our eval port
fuser -k "${PORT}/tcp" 2>/dev/null || true
sleep 1

{
  echo "ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  awk '/^(MemTotal|MemAvailable|SwapTotal|SwapFree|Cached|Buffers|Committed_AS):/{print}' /proc/meminfo
  for f in /sys/class/drm/card*/device/mem_info_gtt_used \
           /sys/class/drm/card*/device/mem_info_gtt_total \
           /sys/class/drm/card*/device/mem_info_vram_used \
           /sys/class/drm/card*/device/mem_info_vram_total; do
    [[ -r "$f" ]] && echo "$f=$(cat "$f")"
  done
  systemctl is-active llama-hip-qwen3-8-27b.service || true
  df -B1 /var/lib/local-ai | tail -1
} > "$RUN/mem_before.txt"

export INFERSSD_HOME=$ROOT
nohup "$ROOT/bin/inferssd" serve \
  --resources "$REL/engine-resources.json" \
  -m "$MODEL1" \
  --host 127.0.0.1 \
  --port "$PORT" \
  --context "$CTX" \
  >"$RUN/serve.stdout" 2>"$RUN/serve.stderr" &
echo $! > "$RUN/serve.pid"
echo "STARTED_PID=$(cat "$RUN/serve.pid") RUN=$RUN PORT=$PORT CTX=$CTX"
echo "MODEL1=$MODEL1"
ls -la "$MODEL1"
test -x "$REL/venv/bin/inferssd"
test -f "$REL/engine-resources.json"
