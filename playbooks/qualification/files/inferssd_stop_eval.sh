#!/bin/bash
# Stop only InferSSD eval processes (not the calling ansible shell).
set -euo pipefail
PORT="${1:-8192}"
ROOT=/var/lib/local-ai/inferssd-eval

# Only signal processes for this evaluation root and port. Never trust a
# stale pidfile or stop another application's listener.
[[ $PORT =~ ^[0-9]{1,5}$ ]] || exit 64
wait_for=()
for file in "$ROOT"/runs/flashnext-ud-iq1s-ctx*/serve.pid; do
  [[ -r "$file" ]] || continue
  read -r pid < "$file" || continue
  [[ $pid =~ ^[1-9][0-9]*$ && -r /proc/$pid/cmdline ]] || continue
  mapfile -d '' -t argv < "/proc/$pid/cmdline" || continue
  [[ ${argv[1]:-} == "$ROOT"/releases/*/venv/bin/inferssd && ${argv[2]:-} == serve ]] || continue
  [[ " ${argv[*]} " == *" --port $PORT "* ]] || continue
  if kill -TERM "$pid"; then
    wait_for+=("--pid=$pid")
  fi
done
if (( ${#wait_for[@]} )); then
  timeout 6 tail "${wait_for[@]}" -f /dev/null
fi
listeners=$(ss -H -ltn "sport = :$PORT")
if [[ -n $listeners ]]; then
  echo "Refusing to replace an occupied listener" >&2
  exit 1
fi
