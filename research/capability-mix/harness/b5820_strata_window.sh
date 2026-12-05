#!/bin/bash
# Bounded research window on ai-5820-01, GPU 1: stop only llama-worker2, let Strata build its
# pack from the deployed IQ1_M files and serve it on one B65, benchmark over HTTP, restore.
# The controller's reconcile timer is paused by the caller. Trap always restarts worker2.
set -u
LOG=/tmp/window-5820-strata.log
PORT=18122
DATA=/home/mike/strata-window
SRC=/var/lib/local-ai/models/gguf/flashnext-gsq-coder/IQ1_M
exec >>"$LOG" 2>&1
echo "== start strata $(date -u +%FT%TZ)"
restore() {
  echo "== restore $(date -u +%FT%TZ)"
  /tmp/bin/strata launch --stop --data-dir "$DATA" >/dev/null 2>&1 || true
  umount "$DATA" >/dev/null 2>&1 || true
  pkill -f "strata.*18122" >/dev/null 2>&1 || true
  for i in $(seq 1 12); do
    systemctl start aihost-llama-worker2.service 2>/dev/null || true
    sleep 10
    ss -ltn | grep -q ':8001 ' && { echo "restored: worker2 active on 8001"; return 0; }
  done
  echo "RESTORE FAILED: worker2 not listening on 8001"
}
trap restore EXIT

idle=0
for i in $(seq 1 40); do
  n=$(journalctl -u aihost-llama-worker2 --since "-6 min" --no-pager | grep -cE 'print_timing|launch_slot|slot update')
  [ "$n" -eq 0 ] && { idle=1; echo "idle confirmed"; break; }
  echo "busy ($n), waiting"; sleep 30
done
[ "$idle" = 1 ] || { echo "NOT IDLE: refusing"; exit 1; }

systemctl stop aihost-llama-worker2.service
sleep 8
mkdir -p /var/lib/local-ai/strata-data "$DATA"
mountpoint -q "$DATA" || mount --bind /var/lib/local-ai/strata-data "$DATA"

# First launch downloads the Intel engine package and builds the pack (minutes), then serves.
timeout 2700 /tmp/bin/strata launch --model-path "$SRC" --backend intel --gpu 1 \
  --data-dir "$DATA" --context 64k --vision off --tune skip --access local \
  --port "$PORT" --no-api-key --mtp auto --no-tui --yes
echo "launch returned $? $(date -u +%FT%TZ)"

ok=0
for i in $(seq 1 120); do
  curl -sf -m 3 "http://127.0.0.1:$PORT/v1/models" >/dev/null && { ok=1; break; }
  sleep 5
done
[ "$ok" = 1 ] || { echo "STRATA NEVER READY"; tail -60 "$DATA"/logs/* 2>/dev/null; exit 1; }
MODEL=$(curl -s "http://127.0.0.1:$PORT/v1/models" | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d["data"][0]["id"])')
echo "serving $MODEL"

if [ "${QUALITY_ONLY:-0}" = 1 ]; then
  python3 /tmp/engine_quality.py 127.0.0.1 "$PORT" "$MODEL" --label 5820-strata-iq1m
else
  python3 /tmp/engine_bench.py "$PORT" "$MODEL" --host 127.0.0.1 \
    --depths 1000,16000,45000 --max-tokens 64 --tools --coherence 128 --label 5820-strata-iq1m
fi
echo "== done $(date -u +%FT%TZ)"
