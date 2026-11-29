#!/bin/bash
# Stop only InferSSD eval processes (not the calling ansible shell).
set -uo pipefail
PORT="${1:-8192}"
ROOT=/var/lib/local-ai/inferssd-eval

for s in /run/systemd/transient/inferssd-*.scope; do
  [[ -e "$s" ]] || continue
  systemctl stop "$(basename "$s")" 2>/dev/null || true
done

# Kill by executable path match only
while read -r pid cmd; do
  case "$cmd" in
    "$ROOT"/*|/var/lib/local-ai/inferssd-eval/*)
      kill "$pid" 2>/dev/null || true
      ;;
  esac
done < <(ps -eo pid=,args=)

# Clear leftover PID files' processes if still alive
for pidfile in "$ROOT"/runs/*/serve.pid; do
  [[ -f "$pidfile" ]] || continue
  pid=$(cat "$pidfile" 2>/dev/null || true)
  if [[ -n "${pid:-}" ]] && kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
  fi
done

fuser -k "${PORT}/tcp" 2>/dev/null || true
sleep 2
echo "stopped_eval_port_${PORT}"
ss -ltn | grep ":${PORT} " || echo "port_free"
