#!/bin/bash
# Bounded research window on ai-5820-01, GPU 0: stop only llama-worker1, run upstream vLLM XPU
# with the INT4 checkpoint (MTP on, then off), benchmark at agent depths, restore worker1.
# The controller's reconcile timer is paused by the caller. Runs as root via systemd-run; the
# trap always restarts worker1. Production unit files are never modified.
set -u
LOG=/tmp/window-5820-vllm.log
PORT=18120
MODEL=Qwen3.8-27B-INT4
R="runuser -u aihost-runtime -- env XDG_RUNTIME_DIR=/run/user/999 TMPDIR=/var/lib/aihost-runtime/tmp"
exec >>"$LOG" 2>&1
echo "== start vllm $(date -u +%FT%TZ)"

restore() {
  echo "== restore $(date -u +%FT%TZ)"
  $R podman stop -t 30 vllm-window >/dev/null 2>&1
  $R podman rm -f vllm-window >/dev/null 2>&1
  for i in $(seq 1 12); do
    systemctl start aihost-llama-worker1.service 2>/dev/null || true
    sleep 10
    ss -ltn | grep -q ':8000 ' && { echo "restored: worker1 active on 8000"; return 0; }
  done
  echo "RESTORE FAILED: worker1 not listening on 8000"
}
trap restore EXIT

idle=0
for i in $(seq 1 120); do
  n=$(journalctl -u aihost-llama-worker1 --since "-2 min" --no-pager | grep -cE 'launch_slot|print_timing')
  [ "$n" -eq 0 ] && { idle=1; echo "idle confirmed"; break; }
  echo "busy journal=$n"; sleep 15
done
[ "$idle" = 1 ] || { echo "NOT IDLE: aborting"; exit 1; }

systemctl stop aihost-llama-worker1.service
sleep 8

start_vllm() { # $1 extra args string
  $R podman run -d --name vllm-window --network host --ipc host \
    --security-opt no-new-privileges --device /dev/dri --group-add keep-groups \
    -e ONEAPI_DEVICE_SELECTOR=level_zero:0 -e ZE_AFFINITY_MASK=0 \
    -e VLLM_WORKER_MULTIPROC_METHOD=spawn \
    -v /var/lib/local-ai/models/hf/qwen3.8-27b-int4:/models:ro \
    docker.io/vllm/vllm-openai-xpu:v0.34.0 \
    --model /models --served-model-name "$MODEL" --host 127.0.0.1 --port "$PORT" \
    --max-model-len 65536 --max-num-seqs 64 --gpu-memory-utilization 0.92 \
    --enable-auto-tool-choice --tool-call-parser hermes $1
}

wait_ready() {
  for i in $(seq 1 240); do
    curl -sf -m 3 "http://127.0.0.1:$PORT/v1/models" >/dev/null && return 0
    sleep 5
  done
  return 1
}

bench() { # $1 label
  python3 /tmp/engine_bench.py "$PORT" "$MODEL" --host 127.0.0.1 \
    --depths 1000,16000,45000,65000 --max-tokens 64 --tools --coherence 256 --label "$1"
}

echo "== arm: MTP3"
start_vllm '--speculative-config {"method":"qwen3_5_mtp","num_speculative_tokens":3}'
if ! wait_ready; then
  echo "MTP3 (qwen3_5_mtp) not ready; retrying method=mtp"; $R podman logs --tail 40 vllm-window
  $R podman stop -t 30 vllm-window >/dev/null 2>&1; $R podman rm -f vllm-window >/dev/null 2>&1; sleep 8
  start_vllm '--speculative-config {"method":"mtp","num_speculative_tokens":3}'
fi
if wait_ready; then
  echo "mtp3 ready $(date -u +%FT%TZ)"
  bench 5820-vllm-int4-mtp3
else
  echo "MTP3 NEVER READY"; $R podman logs --tail 60 vllm-window
fi
$R podman stop -t 30 vllm-window >/dev/null 2>&1; $R podman rm -f vllm-window >/dev/null 2>&1
sleep 10

echo "== arm: no MTP"
start_vllm ""
if wait_ready; then
  echo "nomtp ready $(date -u +%FT%TZ)"
  bench 5820-vllm-int4-nomtp
else
  echo "NO-MTP NEVER READY"; $R podman logs --tail 60 vllm-window
fi

echo "== done $(date -u +%FT%TZ)"
