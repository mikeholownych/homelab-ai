#!/bin/bash
set -euo pipefail
ROOT=/var/lib/local-ai/inferssd-eval
CTX="${1:-65536}"
PORT="${2:-8192}"

# Stop prior eval listeners only (loopback eval port + known eval server binary)
if [[ -f "$ROOT/runs/flashnext-ud-iq1s-ctx${CTX}/serve.pid" ]]; then
  old=$(cat "$ROOT/runs/flashnext-ud-iq1s-ctx${CTX}/serve.pid" || true)
  if [[ -n "${old:-}" ]]; then
    kill "$old" 2>/dev/null || true
  fi
fi
# Stop any transient InferSSD scopes from this eval
for s in /run/systemd/transient/inferssd-*.scope; do
  [[ -e "$s" ]] || continue
  systemctl stop "$(basename "$s")" 2>/dev/null || true
done
# Kill only the eval binary path
pgrep -af 'inferssd-eval/.*/inferssd-server' | while read -r pid rest; do
  kill "$pid" 2>/dev/null || true
done
fuser -k "${PORT}/tcp" 2>/dev/null || true
sleep 2

"$ROOT/bin/inferssd_start_serve.sh" "$CTX" "$PORT"
# Wait for health up to 15 minutes (machine measure + load)
"$ROOT/bin/inferssd_wait_and_sample.sh" "$CTX" "$PORT" 900
