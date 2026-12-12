#!/bin/bash
set -euo pipefail
ROOT=/var/lib/local-ai/inferssd-eval
CTX="${1:-65536}"
PORT="${2:-8192}"

"$ROOT/bin/inferssd_start_serve.sh" "$CTX" "$PORT"
# Wait for health up to 15 minutes (machine measure + load)
"$ROOT/bin/inferssd_wait_and_sample.sh" "$CTX" "$PORT" 900
