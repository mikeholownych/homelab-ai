#!/bin/bash
# One-shot vLLM tool-call diagnostic on ai-5820-01 GPU 0 (no parser; raw output), then restore.
set -u
LOG=/tmp/window-5820-toolprobe.log
PORT=18123
MODEL=Qwen3.8-27B-INT4
R="runuser -u aihost-runtime -- env XDG_RUNTIME_DIR=/run/user/999 TMPDIR=/var/lib/aihost-runtime/tmp"
exec >>"$LOG" 2>&1
echo "== probe start $(date -u +%FT%TZ)"
restore() {
  echo "== restore $(date -u +%FT%TZ)"
  $R podman stop -t 20 vllm-probe >/dev/null 2>&1; $R podman rm -f vllm-probe >/dev/null 2>&1
  for i in $(seq 1 12); do
    systemctl start aihost-llama-worker1.service 2>/dev/null || true
    sleep 10
    ss -ltn | grep -q ':8000 ' && { echo restored; return 0; }
  done
}
trap restore EXIT
idle=0
for i in $(seq 1 120); do
  n=$(journalctl -u aihost-llama-worker1 --since "-2 min" --no-pager | grep -cE 'launch_slot|print_timing')
  [ "$n" -eq 0 ] && { idle=1; break; }
  sleep 15
done
[ "$idle" = 1 ] || { echo "NOT IDLE"; exit 1; }
systemctl stop aihost-llama-worker1.service; sleep 8
$R podman run -d --name vllm-probe --network host --ipc host --security-opt no-new-privileges \
  --device /dev/dri --group-add keep-groups -e ONEAPI_DEVICE_SELECTOR=level_zero:0 -e ZE_AFFINITY_MASK=0 \
  -v /var/lib/local-ai/models/hf/qwen3.8-27b-int4:/models:ro \
  docker.io/vllm/vllm-openai-xpu:v0.34.0 \
  --model /models --served-model-name "$MODEL" --host 127.0.0.1 --port "$PORT" \
  --max-model-len 8192 --max-num-seqs 8 --gpu-memory-utilization 0.92 >/dev/null
ok=0
for i in $(seq 1 120); do curl -sf -m 3 "http://127.0.0.1:$PORT/v1/models" >/dev/null && { ok=1; break; }; sleep 5; done
[ "$ok" = 1 ] || { echo "NOT READY"; $R podman logs --tail 30 vllm-probe; exit 1; }
python3 - "$PORT" "$MODEL" <<'EOF'
import json, sys, urllib.request
port, model = sys.argv[1], sys.argv[2]
tools = [{"type":"function","function":{"name":"calculator","description":"Evaluate an arithmetic expression.","parameters":{"type":"object","properties":{"expression":{"type":"string"}},"required":["expression"]}}}]
for choice in ("auto","required"):
    body={"model":model,"messages":[{"role":"user","content":"Use the calculator tool to compute 17*19. Call the tool; do not answer directly."}],"tools":tools,"tool_choice":choice,"max_tokens":256,"temperature":0}
    req=urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions",json.dumps(body).encode(),{"content-type":"application/json"})
    d=json.load(urllib.request.urlopen(req,timeout=300))
    m=(d.get("choices") or [{}])[0].get("message") or {}
    print(json.dumps({"choice":choice,"finish":(d.get("choices") or [{}])[0].get("finish_reason"),"content":(m.get("content") or "")[:500],"tool_calls":m.get("tool_calls")}),flush=True)
EOF
echo "== probe done $(date -u +%FT%TZ)"
