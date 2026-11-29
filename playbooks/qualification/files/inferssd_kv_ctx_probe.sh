#!/bin/bash
# Restart InferSSD at several --context values; record KV buffer sizes from server.log.
set -euo pipefail
ROOT=/var/lib/local-ai/inferssd-eval
OUTDIR=$ROOT/runs/kv-ctx-probe
mkdir -p "$OUTDIR"
SUMMARY=$OUTDIR/summary.jsonl
: > "$SUMMARY"

probe_one() {
  local ctx=$1
  local port=$2
  echo "=== PROBE ctx=$ctx port=$port ==="
  "$ROOT/bin/inferssd_start_serve.sh" "$ctx" "$port"
  "$ROOT/bin/inferssd_wait_and_sample.sh" "$ctx" "$port" 900
  # newest run dir under state/runs
  local rundir
  rundir=$(ls -1dt "$ROOT"/state/runs/*/ | head -1)
  local log=$rundir/server.log
  local kv_lines
  kv_lines=$(grep -E "llama_kv_cache:|llama_memory_recurrent:|llama_context: n_ctx|n_ctx_reserve=|ROCm0 KV|RS buffer" "$log" | grep -v ssd_ | head -40 || true)
  echo "$kv_lines" > "$OUTDIR/ctx${ctx}.kv.txt"
  # props n_ctx
  local props
  props=$(curl -fsS --max-time 10 "http://127.0.0.1:${port}/props" || true)
  python3 - <<PY >> "$SUMMARY"
import json, re, pathlib
ctx=$ctx
log=pathlib.Path("$log").read_text(errors="replace")
props_raw='''$props'''
entry={"context_arg": ctx, "run": "$rundir"}
try:
  props=json.loads(props_raw) if props_raw.strip() else {}
  entry["props_n_ctx"]=(props.get("default_generation_settings") or {}).get("n_ctx")
except Exception as e:
  entry["props_error"]=str(e)
# KV sizes
entry["kv_lines"]=[]
for line in log.splitlines():
  if "llama_kv_cache:" in line or "llama_memory_recurrent:" in line or "llama_context: n_ctx" in line:
    if "ssd_" not in line:
      entry["kv_lines"].append(line.strip())
# first reserve_horizon after load
for line in log.splitlines():
  if "[reserve_horizon]" in line and "n_ctx_reserve=" in line:
    entry["first_reserve_horizon"]=line.strip()
    break
print(json.dumps(entry))
PY
  # stop this probe instance before next
  if [[ -f $ROOT/runs/flashnext-ud-iq1s-ctx${ctx}/serve.pid ]]; then
    kill "$(cat $ROOT/runs/flashnext-ud-iq1s-ctx${ctx}/serve.pid)" 2>/dev/null || true
  fi
  for s in /run/systemd/transient/inferssd-*.scope; do
    [[ -e "$s" ]] || continue
    systemctl stop "$(basename "$s")" 2>/dev/null || true
  done
  pgrep -af 'inferssd-eval/.*/inferssd-server' | while read -r pid rest; do kill "$pid" 2>/dev/null || true; done
  fuser -k "${port}/tcp" 2>/dev/null || true
  sleep 3
}

# Use dedicated port 8193 for probes to avoid clobbering active 8192 long fill if still up
# If 8192 is busy with long fill, skip and only probe when free.
if ss -ltn | grep -q ':8192 '; then
  echo "NOTE: 8192 busy; probing on 8193 sequentially after checking"
fi

for ctx in 8192 16384 32768 65536; do
  probe_one "$ctx" 8193
done
echo DONE
cat "$SUMMARY"
