#!/bin/bash
# Bounded research window on ai-ms-s1-max-01: stop the production HIP worker, run one
# candidate engine on the same GPU, benchmark it, restore the worker. Runs as root via
# systemd-run; the trap always restores. Production unit files are never modified.
#
#   ms_s1_window.sh halogen|gufo
#
set -u
ENGINE="${1:?engine}"
case "$ENGINE" in
  halogen) PORT=18130; MODEL=halogen-qwen3.8-27b ;;
  gufo)    PORT=18131; MODEL=Qwen3.8-27B ;;
  *) echo "unknown engine $ENGINE"; exit 2 ;;
esac
LOG="/tmp/window-ms-s1-$ENGINE.log"
R="runuser -u aihost-runtime -- env XDG_RUNTIME_DIR=/run/user/999 TMPDIR=/var/lib/local-ai/podman-aihost-runtime/tmp"
exec >>"$LOG" 2>&1
echo "== start $ENGINE $(date -u +%FT%TZ)"

restore() {
  echo "== restore $(date -u +%FT%TZ)"
  $R podman stop -t 20 "test-$ENGINE" >/dev/null 2>&1
  $R podman rm -f "test-$ENGINE" >/dev/null 2>&1
  for i in $(seq 1 12); do
    systemctl start llama-hip-qwen3-8-27b.service 2>/dev/null || true
    sleep 10
    ss -ltn | grep -q ':8101 ' && { echo "restored: worker active on 8101"; return 0; }
  done
  echo "RESTORE FAILED: worker not listening on 8101"
}
trap restore EXIT

# Idle gate: 6 minutes with no slot activity in the production worker journal.
idle=0
for i in $(seq 1 120); do
  n=$(journalctl -u llama-hip-qwen3-8-27b --since "-2 min" --no-pager | grep -cE 'launch_slot|print_timing')
  a=$(curl -s -m 3 http://127.0.0.1:8010/health 2>/dev/null | python3 -c 'import sys,json; print((json.load(sys.stdin).get("scheduler") or {}).get("active_work",0))' 2>/dev/null || echo 1)
  [ "$n" -eq 0 ] && [ "$a" = 0 ] && { idle=1; echo "idle confirmed"; break; }
  echo "busy journal=$n active=$a"; sleep 15
done
[ "$idle" = 1 ] || { echo "NOT IDLE: aborting"; exit 1; }

systemctl stop llama-hip-qwen3-8-27b.service
sleep 8

case "$ENGINE" in
  halogen)
    $R podman run -d --name "test-$ENGINE" --network host \
      --device /dev/kfd --device /dev/dri --group-add keep-groups \
      --security-opt seccomp=unconfined --ipc=host --ulimit memlock=-1:-1 \
      -e HALOGEN_API_PORT=$PORT -e HALOGEN_KV_SLOTS=1 -e HALOGEN_SLOT_CTX=65536 \
      -e HALOGEN_MAX_TOKENS_CAP=65536 -e HALOGEN_QUEUE_TIMEOUT=7200 -e HALOGEN_CACHE_MB=8192 \
      -v /var/lib/local-ai/models/halogen/qwen38-27b-ht4:/models:ro \
      -v /var/lib/local-ai/models/halogen/qwen38-27b-ht4/tokenizer:/tokenizer:ro \
      ghcr.io/peonist-ai/halogen-flash-server:0.21.0
    ;;
  gufo)
    $R podman run -d --name "test-$ENGINE" --network host \
      --userns=keep-id:uid=999,gid=999 --group-add keep-groups \
      --device /dev/kfd --device /dev/dri --ipc=host --ulimit memlock=-1 \
      -v /var/lib/local-ai/models:/models:ro \
      -v gufo-window-ext:/home/gufo/.local/share/gufo/extensions \
      ghcr.io/gufo-org/toolboxes/gufo-runtime:latest \
      gufo serve --host 127.0.0.1 --port $PORT llm \
        --model /models/gguf/qwen3.8-27b/Qwen3.8-27B-UD-Q4_K_M.gguf \
        --served-model-name Qwen3.8-27B --context 65536 --sessions 1 \
        --speculative dflash2 \
        --dflash-model /models/gguf/qwen38-dflash2/Qwen3.8-27B-DFlash2-Q4_K_M.gguf \
        --think off
    ;;
esac

ok=0
for i in $(seq 1 180); do
  if [ "$ENGINE" = gufo ]; then
    curl -sf -m 3 "http://127.0.0.1:$PORT/ready" >/dev/null && { ok=1; break; }
  else
    curl -sf -m 3 "http://127.0.0.1:$PORT/health" >/dev/null && { ok=1; break; }
  fi
  sleep 4
done
[ "$ok" = 1 ] || { echo "ENGINE NEVER READY"; $R podman logs --tail 40 "test-$ENGINE"; exit 1; }
echo "ready $(date -u +%FT%TZ)"

if [ "${QUALITY_ONLY:-0}" = 1 ]; then
  python3 /tmp/engine_quality.py 127.0.0.1 "$PORT" "$MODEL" --label "sans1-$ENGINE"
else
  python3 /tmp/engine_bench.py "$PORT" "$MODEL" --host 127.0.0.1 \
    --depths 1000,16000,45000,65000 --max-tokens 64 --tools --coherence 256 --label "sans1-$ENGINE"
  python3 /tmp/engine_quality.py 127.0.0.1 "$PORT" "$MODEL" --label "sans1-$ENGINE"
fi

echo "== done $(date -u +%FT%TZ)"
