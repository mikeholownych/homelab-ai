#!/bin/bash
# Short quality-only window on ai-5820-01 GPU 0 for one vLLM arm (no benchmark).
set -u
LOG=/tmp/window-5820-vllm-quality.log
PORT=18120
MODEL=Qwen3.8-27B-INT4
R="runuser -u aihost-runtime -- env XDG_RUNTIME_DIR=/run/user/999 TMPDIR=/var/lib/aihost-runtime/tmp"
exec >>"$LOG" 2>&1
echo "== start quality $(date -u +%FT%TZ)"
restore() {
  $R podman stop -t 30 vllm-q >/dev/null 2>&1; $R podman rm -f vllm-q >/dev/null 2>&1
  echo "== restore $(date -u +%FT%TZ)"
  for i in $(seq 1 12); do
    systemctl start aihost-llama-worker1.service 2>/dev/null || true
    sleep 10
    ss -ltn | grep -q ':8000 ' && { echo "restored"; return 0; }
  done
  echo "RESTORE FAILED"
}
trap restore EXIT
idle=0
for i in $(seq 1 40); do
  n=$(journalctl -u aihost-llama-worker1 --since "-6 min" --no-pager | grep -cE 'print_timing|launch_slot|slot update')
  [ "$n" -eq 0 ] && { idle=1; break; }
  sleep 30
done
[ "$idle" = 1 ] || { echo "NOT IDLE"; exit 1; }
systemctl stop aihost-llama-worker1.service; sleep 8
$R podman run -d --name vllm-q --network host --ipc host --security-opt no-new-privileges \
  --device /dev/dri --group-add keep-groups -e ONEAPI_DEVICE_SELECTOR=level_zero:0 -e ZE_AFFINITY_MASK=0 \
  -v /var/lib/local-ai/models/hf/qwen3.8-27b-int4:/models:ro \
  docker.io/vllm/vllm-openai-xpu:v0.34.0 \
  --model /models --served-model-name "$MODEL" --host 127.0.0.1 --port "$PORT" \
  --max-model-len 65536 --max-num-seqs 64 --gpu-memory-utilization 0.92 \
  --enable-auto-tool-choice --tool-call-parser "${PARSER:-hermes}" >/dev/null
ok=0
for i in $(seq 1 240); do curl -sf -m 3 "http://127.0.0.1:$PORT/v1/models" >/dev/null && { ok=1; break; }; sleep 5; done
[ "$ok" = 1 ] || { echo "NOT READY"; $R podman logs --tail 40 vllm-q; exit 1; }
python3 /tmp/engine_quality.py 127.0.0.1 "$PORT" "$MODEL" --label 5820-vllm-int4
echo "== done $(date -u +%FT%TZ)"
