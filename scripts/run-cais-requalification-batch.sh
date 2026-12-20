#!/usr/bin/env bash
# Detached, sequential CAIS requalification batch for active workers whose inventory evidence expires 2026-12-31.
#
# Usage:
#   scripts/run-cais-requalification-batch.sh --dry-run [--worker WORKER_ID ...] [--pair WORKER_KEY:CAPABILITY ...] [--skip-pair WORKER:capability ...]
#   scripts/run-cais-requalification-batch.sh [--worker WORKER_ID ...] [--pair WORKER_KEY:CAPABILITY ...] [--skip-pair WORKER:capability ...] [--force-foreground]
#
# --worker selects active workers whose inventory evidence expires on or before 2026-12-31.
# --pair explicitly selects worker/capability pairs even if their evidence expiry was already refreshed.
#
# The live path must run inside tmux or screen so multi-hour engx corpora survive SSH disconnects. It acquires
# deployment leases on both inference hosts for the whole batch and releases them in an EXIT trap. Qualification
# tokens are streamed from the gateway host over SSH into run_qualification.py and are never written to disk.
# Bundles and logs are written under evaluations/cais/results/batch-<UTC timestamp>/; ledger mutations are never
# performed automatically (the final cais_cli assess/grant commands are printed for human PR review only).
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-.venv/bin/python}"
if [[ ! -x "$PY" ]]; then
  echo "error: Python interpreter '$PY' is missing or not executable (run make bootstrap-tools)" >&2
  exit 2
fi

ORIGINAL_ARGS=("$@")
DRY_RUN=0
FORCE_FOREGROUND=0
WORKER_FILTERS=()
PAIR_FILTERS=()
SKIP_PAIRS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --force-foreground)
      FORCE_FOREGROUND=1
      shift
      ;;
    --worker)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "error: --worker requires a worker id" >&2
        exit 2
      fi
      WORKER_FILTERS+=("$2")
      shift 2
      ;;
    --worker=*)
      WORKER_FILTERS+=("${1#--worker=}")
      shift
      ;;
    --pair)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "error: --pair requires WORKER_KEY:CAPABILITY" >&2
        exit 2
      fi
      PAIR_FILTERS+=("$2")
      shift 2
      ;;
    --pair=*)
      PAIR_FILTERS+=("${1#--pair=}")
      shift
      ;;
    --skip-pair)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "error: --skip-pair requires WORKER_KEY:CAPABILITY" >&2
        exit 2
      fi
      SKIP_PAIRS+=("$2")
      shift 2
      ;;
    --skip-pair=*)
      SKIP_PAIRS+=("${1#--skip-pair=}")
      shift
      ;;
    -h|--help)
      sed -n '2,15p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "error: unknown argument $1" >&2
      exit 2
      ;;
  esac
done

if (( ! DRY_RUN && ! FORCE_FOREGROUND )) && [[ -z "${TMUX:-}" && -z "${STY:-}" ]]; then
  arg_string=""
  for arg in "${ORIGINAL_ARGS[@]}"; do
    arg_string+=" $(printf '%q' "$arg")"
  done
  inner="scripts/run-cais-requalification-batch.sh${arg_string} 2>&1 | tee /tmp/cais-requal.log"
  inner_quoted="'${inner//\'/\'\\\'\'}'"
  echo "This CAIS batch can run for hours and must survive SSH disconnect. Launch it inside tmux:" >&2
  printf '  tmux new-session -d -s cais-requal -c %q "tmux set-option -t cais-requal remain-on-exit on; bash -o pipefail -c %s; echo EXIT=\\$?; exec bash"\n' \
    "$ROOT" "$inner_quoted" >&2
  echo "  tmux attach -t cais-requal" >&2
  echo "  tail -f /tmp/cais-requal.log" >&2
  echo "Or pass --force-foreground to override this guard." >&2
  exit 2
fi

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BATCH_DIR="evaluations/cais/results/batch-${TIMESTAMP}"
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/cais-requal.XXXXXX")"
PLAN_FILE="$TMP_DIR/plan.tsv"
PROFILE_DIR="$TMP_DIR/profiles"
LEASE_FILE="$TMP_DIR/leases.json"
mkdir -p "$PROFILE_DIR"

# Host/SSH/base/CA mapping is explicit so a worker is always qualified through the gateway that serves it.
# The current active fleet is ai-5820-01 (10.0.8.5) and ai-ms-s1-max-01 (10.0.8.6).
lease_cleanup() {
  set +e
  if [[ -f "$LEASE_FILE" ]]; then
    "$PY" - "$LEASE_FILE" >/dev/null 2>&1 <<'PY' || true
import json, subprocess, sys
from pathlib import Path

lease_path = Path(sys.argv[1])
try:
    leases = json.loads(lease_path.read_text(encoding="utf-8"))
except Exception:
    raise SystemExit(0)
addrs = {"ai-5820-01": "10.0.8.5", "ai-ms-s1-max-01": "10.0.8.6"}
script = Path("roles/reconcile_controller/files/deployment_fence.py").read_bytes()
for host, entry in leases.items():
    addr = entry.get("addr") or addrs.get(host)
    owners = entry.get("owners") or []
    if not addr or not owners:
        continue
    for owner in reversed(owners):
        subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", f"mike@{addr}",
             f"sudo /usr/bin/python3 - {host} cancel --owner {owner}"],
            input=script, capture_output=True, timeout=60)
lease_path.unlink(missing_ok=True)
PY
  fi
}

cleanup() {
  local status=$?
  set +e
  lease_cleanup
  # A dry-run keeps its generated profile paths so the printed commands are directly reproducible.
  if (( ! DRY_RUN )); then
    rm -rf "$TMP_DIR"
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

# Build deterministic run plan and per-worker profiles from the committed spec/catalog/host_vars.
SKIP_PAIRS_ENV="$(printf '%s\n' "${SKIP_PAIRS[@]}")" \
PAIR_FILTERS_ENV="$(printf '%s\n' "${PAIR_FILTERS[@]}")" \
"$PY" - "$PLAN_FILE" "$PROFILE_DIR" "${WORKER_FILTERS[@]}" <<'PY'
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

root = Path.cwd()
plan_path = Path(sys.argv[1])
profile_dir = Path(sys.argv[2])
filters = list(sys.argv[3:])
skip_pairs = {value.strip() for value in os.environ.get("SKIP_PAIRS_ENV", "").splitlines() if value.strip()}
pair_filters = {value.strip() for value in os.environ.get("PAIR_FILTERS_ENV", "").splitlines() if value.strip()}
expiry = datetime.fromisoformat("2026-12-31T00:00:00+00:00")
root_ca = root / "evidence"

spec = yaml.safe_load((root / "spec/aihost-system.spec.yml").read_text(encoding="utf-8"))
catalog = json.loads((root / "inventory/production/cais/capabilities.json").read_text(encoding="utf-8"))
workers = spec.get("workers") if isinstance(spec, dict) else None
if not isinstance(workers, dict):
    raise SystemExit("spec/aihost-system.spec.yml has no workers mapping")

capabilities = catalog.get("capabilities") if isinstance(catalog, dict) else None
if not isinstance(capabilities, dict) or not capabilities:
    raise SystemExit("inventory/production/cais/capabilities.json defines no capabilities")

all_active: dict[str, dict] = {}
active: dict[str, dict] = {}
for key, worker in workers.items():
    if not isinstance(worker, dict) or not isinstance(key, str) or "/" not in key:
        continue
    if worker.get("lifecycle") != "active" or worker.get("state") != "running":
        continue
    raw_valid = worker.get("valid_until")
    if not isinstance(raw_valid, str):
        continue
    try:
        valid_until = datetime.fromisoformat(raw_valid.replace("Z", "+00:00"))
    except ValueError:
        continue
    if valid_until.tzinfo is None:
        valid_until = valid_until.replace(tzinfo=timezone.utc)
    all_active[key] = worker
    if valid_until <= expiry:
        active[key] = worker

if pair_filters:
    selected: dict[str, dict] = {}
    for pair in pair_filters:
        key, sep, capability = pair.partition(":")
        if not sep or key not in all_active or capability not in capabilities:
            raise SystemExit(f"unknown or non-active --pair value: {pair}")
        selected[key] = all_active[key]
    if filters:
        selected = {
            key: worker for key, worker in selected.items()
            if key in filters or str(worker.get("worker_id") or key.split("/", 1)[1]) in filters
        }
    active = selected
    if not active:
        raise SystemExit("no active workers matched --pair/--worker filters")
else:
    if filters:
        selected = {}
        for key, worker in active.items():
            worker_id = str(worker.get("worker_id") or key.split("/", 1)[1])
            if key in filters or worker_id in filters:
                selected[key] = worker
        known = {key for key in active} | {str(w.get("worker_id") or key.split("/", 1)[1]) for key, w in active.items()}
        unknown = [value for value in filters if value not in known]
        if unknown:
            raise SystemExit(f"unknown or non-active worker filter(s): {', '.join(unknown)}")
        active = selected
    if not active:
        raise SystemExit("no active workers found expiring on or before 2026-12-31")

corpus_map = {"engx-base": "base", "engx-hard": "hard"}
profile_fields = (
    "model_id", "artifact_digest", "runtime_image_digest", "engine", "topology",
    "hardware_class", "reasoning_budget",
)
host_addrs = {"ai-5820-01": "10.0.8.5", "ai-ms-s1-max-01": "10.0.8.6"}
host_vars_cache: dict[str, dict] = {}
rows: list[list[str]] = []
valid_pairs: set[str] = set()

for key, worker in active.items():
    host, default_id = key.split("/", 1)
    worker_id = str(worker.get("worker_id") or default_id)
    if host not in host_addrs:
        raise SystemExit(f"worker {key} is on unsupported host {host!r}")
    host_vars = host_vars_cache.get(host)
    if host_vars is None:
        path = root / "inventory/production/host_vars" / f"{host}.yml"
        host_vars = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        host_vars_cache[host] = host_vars
    alias = worker.get("public_model_id")
    if not isinstance(alias, str) or not alias:
        raise SystemExit(f"worker {key} has no public_model_id/alias")
    aliases = host_vars.get("orchestrator_gateway_model_aliases") or {}
    alias_spec = aliases.get(alias) if isinstance(aliases, dict) else None
    reasoning = alias_spec.get("reasoning") if isinstance(alias_spec, dict) else None
    if not isinstance(reasoning, dict):
        reasoning = {"mode": "off", "answer_allowance": 8192}
    # The gateway WorkerRecord is built from host_vars orchestrator_gateway_workers, not the summary spec.
    # Use that exact inventory identity (model_id/engine/topology/hardware_class, including the peer alias
    # model_id) so the CAIS profile digest and run_qualification /v1/models identity check both bind to
    # what production actually serves.
    inventory_workers = {
        str(item.get("worker_id")): item
        for item in (host_vars.get("orchestrator_gateway_workers") or [])
        if isinstance(item, dict) and item.get("worker_id")
    }
    inventory_worker = inventory_workers.get(worker_id)
    if inventory_worker is None or inventory_worker.get("state") == "stopped":
        raise SystemExit(f"active worker {key} is missing from host_vars orchestrator_gateway_workers")
    profile = {field: inventory_worker.get(field) for field in profile_fields}
    missing = [field for field in ("model_id", "artifact_digest", "runtime_image_digest", "engine",
                                   "topology", "hardware_class") if not profile.get(field)]
    if missing:
        raise SystemExit(f"worker {key} inventory profile is missing required field(s): {', '.join(missing)}")
    profile["reasoning"] = dict(reasoning)
    profile_path = profile_dir / f"{host}__{worker_id}.json"
    profile_path.write_text(json.dumps(profile, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    profile_path.chmod(0o600)
    addr = host_addrs[host]
    base = f"https://{addr}:8443"
    ca = root_ca / host / "gateway-ca.crt"
    if not ca.exists():
        raise SystemExit(f"gateway CA missing for {host}: {ca}")

    for capability, definition in capabilities.items():
        criteria = definition.get("criteria") if isinstance(definition, dict) else None
        if not isinstance(criteria, dict):
            raise SystemExit(f"capability {capability} has no criteria")
        corpus = corpus_map.get(str(criteria.get("suite_id")))
        if corpus is None:
            raise SystemExit(f"capability {capability} uses unsupported suite_id {criteria.get('suite_id')!r}")
        match = re.search(r"-a(\d+)-t(\d+)$", str(criteria.get("suite_version") or ""))
        if not match:
            raise SystemExit(f"capability {capability} suite_version is not aN-tN encoded: {criteria.get('suite_version')!r}")
        max_attempts, max_tokens = match.group(1), match.group(2)
        artifact_digest = str(worker.get("artifact_digest") or "")
        pair = f"{key}:{capability}"
        valid_pairs.add(pair)
        if pair_filters and pair not in pair_filters:
            continue
        rows.append([
            key, worker_id, host, addr, base, str(ca.relative_to(root)),
            str(profile_path), alias, capability, corpus, "2", max_attempts, max_tokens, artifact_digest,
            "1" if pair in skip_pairs else "0",
        ])

unknown_skips = sorted(pair for pair in skip_pairs if pair not in valid_pairs)
if unknown_skips:
    raise SystemExit(f"unknown --skip-pair value(s): {', '.join(unknown_skips)}")
plan_path.write_text("\n".join("\t".join(row) for row in rows) + "\n", encoding="utf-8")
skipped_count = sum(1 for row in rows if row[-1] == "1")
print(f"# planned runs: {len(rows) - skipped_count} across {len(active)} active worker(s); skipped: {skipped_count}", file=sys.stderr)
PY

acquire_leases() {
  "$PY" - "$LEASE_FILE" <<'PY'
import json, subprocess, sys
from pathlib import Path

lease_path = Path(sys.argv[1])
hosts = {"ai-5820-01": "10.0.8.5", "ai-ms-s1-max-01": "10.0.8.6"}
script = Path("roles/reconcile_controller/files/deployment_fence.py").read_bytes()
leases: dict[str, dict] = {}
for host, addr in hosts.items():
    result = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", f"mike@{addr}",
         f"sudo /usr/bin/python3 - {host} reserve --ttl 7200"],
        input=script, capture_output=True, timeout=60)
    if result.returncode != 0:
        raise SystemExit(f"lease reserve failed for {host}: {result.stderr.decode()[:500]}")
    try:
        owner = json.loads(result.stdout.decode().strip())
    except Exception as exc:
        raise SystemExit(f"lease reserve for {host} returned invalid JSON: {exc}") from exc
    if not isinstance(owner, str) or not owner:
        raise SystemExit(f"lease reserve for {host} returned no owner token")
    leases[host] = {"addr": addr, "owners": [owner]}
    print(f"lease acquired for {host} (owner redacted, ttl=7200s)")
lease_path.write_text(json.dumps(leases, sort_keys=True) + "\n", encoding="utf-8")
lease_path.chmod(0o600)
PY
}

renew_leases() {
  "$PY" - "$LEASE_FILE" <<'PY'
import json, subprocess, sys
from pathlib import Path

lease_path = Path(sys.argv[1])
leases = json.loads(lease_path.read_text(encoding="utf-8"))
script = Path("roles/reconcile_controller/files/deployment_fence.py").read_bytes()
for host, entry in leases.items():
    addr = entry["addr"]
    owner = entry["owners"][-1]
    result = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", f"mike@{addr}",
         f"sudo /usr/bin/python3 - {host} reserve --ttl 7200 --owner {owner}"],
        input=script, capture_output=True, timeout=60)
    if result.returncode != 0:
        raise SystemExit(f"lease renewal failed for {host}: {result.stderr.decode()[:500]}")
    try:
        new_owner = json.loads(result.stdout.decode().strip())
    except Exception as exc:
        raise SystemExit(f"lease renewal for {host} returned invalid JSON: {exc}") from exc
    if not isinstance(new_owner, str) or not new_owner:
        raise SystemExit(f"lease renewal for {host} returned no owner token")
    entry["owners"].append(new_owner)
    print(f"lease renewed for {host} (owner redacted, ttl=7200s)")
lease_path.write_text(json.dumps(leases, sort_keys=True) + "\n", encoding="utf-8")
lease_path.chmod(0o600)
PY
}

if (( DRY_RUN )); then
  echo "# CAIS requalification batch dry-run (no SSH, leases, or mutations)"
  echo "# planned output log: $BATCH_DIR/summary.log"
  echo "# generated profiles (kept for dry-run inspection): $PROFILE_DIR"
  while IFS=$'\t' read -r worker_key worker_id host ssh_host base ca profile alias capability corpus reps max_attempts max_tokens artifact_digest skip_pair; do
    [[ -z "$worker_key" ]] && continue
    if [[ "$skip_pair" == "1" ]]; then
      echo "# SKIPPED (already completed): ${worker_key}:${capability}"
      continue
    fi
    digest12="${artifact_digest#sha256:}"
    digest12="${digest12:0:12}"
    echo "# worker=$worker_key alias=$alias capability=$capability corpus=$corpus"
    echo "ssh -n -o BatchMode=yes -o ConnectTimeout=10 mike@${ssh_host} \"sudo cat /etc/local-ai/orchestrator/clients/qualification.token\" | env SSL_CERT_FILE=${ca} ${PY} evaluations/cais/run_qualification.py run --base ${base} --token-file - --model ${alias} --profile ${profile} --capability ${capability} --corpus ${corpus} --reps ${reps} --max-attempts ${max_attempts} --max-tokens ${max_tokens} --out ${BATCH_DIR}"
    echo "${PY} evaluations/cais/run_qualification.py rescore ${BATCH_DIR}/${capability}-${digest12}-<timestamp>.json"
  done < "$PLAN_FILE"
  echo "# Planned human-review commands after a successful batch (never auto-applied):"
  while IFS=$'\t' read -r worker_key worker_id host ssh_host base ca profile alias capability corpus reps max_attempts max_tokens artifact_digest skip_pair; do
    [[ -z "$worker_key" ]] && continue
    [[ "$skip_pair" == "1" ]] && continue
    digest12="${artifact_digest#sha256:}"
    digest12="${digest12:0:12}"
    bundle_glob="${BATCH_DIR}/${capability}-${digest12}-<timestamp>.json"
    echo "${PY} -m orchestrator_runtime.cais_cli assess inventory/production/cais --bundle ${bundle_glob}"
    echo "${PY} -m orchestrator_runtime.cais_cli grant inventory/production/cais --bundle ${bundle_glob} --authority mike"
  done < "$PLAN_FILE"
  exit 0
fi

mkdir -p "$BATCH_DIR"
LOG="$BATCH_DIR/summary.log"
: > "$LOG"
exec > >(tee -a "$LOG") 2>&1

echo "=== CAIS requalification batch $TIMESTAMP ==="
echo "batch_dir=$BATCH_DIR"
if ! acquire_leases; then
  echo "ERROR: could not acquire deployment leases; no qualification runs started" >&2
  exit 1
fi

successful_bundles=()
failed_runs=0
while IFS=$'\t' read -r worker_key worker_id host ssh_host base ca profile alias capability corpus reps max_attempts max_tokens artifact_digest skip_pair; do
  [[ -z "$worker_key" ]] && continue
  if [[ "$skip_pair" == "1" ]]; then
    echo "SKIPPED (already completed): ${worker_key}:${capability}"
    continue
  fi
  echo "=== [$(date -u +%Y-%m-%dT%H:%M:%SZ)] worker=$worker_key alias=$alias capability=$capability ==="
  if ! renew_leases; then
    echo "RESULT worker=$worker_key capability=$capability status=FAIL stage=lease_renew"
    exit 1
  fi
  set +e
  run_output="$(
    ssh -n -o BatchMode=yes -o ConnectTimeout=10 "mike@${ssh_host}" \
      "sudo cat /etc/local-ai/orchestrator/clients/qualification.token" | \
      env SSL_CERT_FILE="$ca" "$PY" evaluations/cais/run_qualification.py run \
        --base "$base" --token-file - --model "$alias" --profile "$profile" \
        --capability "$capability" --corpus "$corpus" --reps "$reps" \
        --max-attempts "$max_attempts" --max-tokens "$max_tokens" --out "$BATCH_DIR" 2>&1
  )"
  run_rc=$?
  set -e
  printf '%s\n' "$run_output"
  if (( run_rc != 0 )); then
    echo "RESULT worker=$worker_key capability=$capability status=FAIL stage=run rc=$run_rc"
    failed_runs=$((failed_runs + 1))
    continue
  fi
  bundle="$(printf '%s\n' "$run_output" | sed -n 's/^BUNDLE //p' | tail -n 1)"
  if [[ -z "$bundle" || ! -f "$bundle" ]]; then
    echo "RESULT worker=$worker_key capability=$capability status=FAIL stage=run reason=bundle_missing"
    failed_runs=$((failed_runs + 1))
    continue
  fi
  set +e
  rescore_output="$("$PY" evaluations/cais/run_qualification.py rescore "$bundle" 2>&1)"
  rescore_rc=$?
  set -e
  printf '%s\n' "$rescore_output"
  if (( rescore_rc != 0 )); then
    echo "RESULT worker=$worker_key capability=$capability status=FAIL stage=rescore rc=$rescore_rc bundle=$bundle"
    failed_runs=$((failed_runs + 1))
    continue
  fi
  echo "RESULT worker=$worker_key capability=$capability status=PASS bundle=$bundle"
  successful_bundles+=("$bundle")
done < "$PLAN_FILE"

echo "=== Batch summary ==="
echo "successful=${#successful_bundles[@]} failed=$failed_runs batch_dir=$BATCH_DIR"
echo "=== Human review commands (cais_cli assess/grant are NOT executed automatically) ==="
for bundle in "${successful_bundles[@]}"; do
  echo "${PY} -m orchestrator_runtime.cais_cli assess inventory/production/cais --bundle ${bundle}"
  echo "${PY} -m orchestrator_runtime.cais_cli grant inventory/production/cais --bundle ${bundle} --authority mike"
done
if (( failed_runs > 0 )); then
  exit 1
fi
