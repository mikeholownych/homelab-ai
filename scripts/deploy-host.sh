#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
host=${1:-}
deployment_scope=${2:-full}
case "$host" in
    ai-5820-01) profile=t5820; unit=aihost-reconcile ;;
    ai-ms-s1-max-01) profile=ms-s1; unit=aihost-reconcile-ai-ms-s1-max-01 ;;
    *) echo "Use scripts/deploy-host.sh <host> [--gateway-only]" >&2; exit 2 ;;
esac
case "$deployment_scope" in
    full) playbook=playbooks/site.yml ;;
    --gateway-only) playbook=playbooks/gateway-only.yml ;;
    *) echo "Use scripts/deploy-host.sh <host> [--gateway-only]" >&2; exit 2 ;;
esac
if [[ $# -gt 2 ]]; then
    echo "Use scripts/deploy-host.sh <host> [--gateway-only]" >&2
    exit 2
fi
mkdir -p .ansible
exec 9>".ansible/deploy-$host.lock"
flock -n 9 || { echo "Deployment already running for $host" >&2; exit 1; }
git diff --quiet HEAD -- || { echo "Deployment requires clean tracked sources" >&2; exit 1; }
digest=$(.venv/bin/python roles/orchestrator_gateway/files/gateway-artifact.py . \
    roles/orchestrator_gateway/files/gateway-requirements.lock --digest)
pins=$(.venv/bin/python - "$host" "$profile" "$digest" <<'PY'
import json
import sys
from pathlib import Path

import yaml

from filter_plugins.worker_limits import pins_match_routes, valid_worker_limits
from roles.reconcile_controller.files.deployment_fence import SCHEMA

host, profile, digest = sys.argv[1:]
values = yaml.safe_load(Path("roles/hrx_loom/defaults/main.yml").read_text())
values.update(yaml.safe_load(Path(f"inventory/production/host_vars/{host}.yml").read_text()))
release = f"{profile}-gateway-sha256-{digest}"
if (values["orchestrator_gateway_release_id"] != release
        or not values["orchestrator_gateway_release_dir"].endswith("/" + release)):
    sys.exit("Gateway artifact disagrees with inventory")
pins = {key: values[key] for key in SCHEMA[host]}
approval = Path(f".ansible/{profile}-approved-pins.yml")
approved = yaml.safe_load(approval.read_text()) if approval.exists() else {"reliability_pins": pins}
if approved != {"reliability_pins": pins}:
    sys.exit("Approved pins disagree with inventory")
if not valid_worker_limits(host, values) or not pins_match_routes(pins, values["orchestrator_gateway_workers"]):
    sys.exit("Unsafe worker limits or gateway routes")
print(json.dumps(approved))
PY
)
echo "Deploying $(git rev-parse HEAD) to $host with gateway $digest"

ctl() { timeout 30s systemctl --user "$@"; }
idle() {
    local state
    state=$(ctl show -p ActiveState --value "$1")
    [[ $state == inactive || $state == failed ]] || { echo "$1 is $state" >&2; exit 1; }
}
paused=()
restore() {
    local status=$? item
    for item in "${paused[@]}"; do
        ctl start "$item" || status=1
    done
    exit "$status"
}
pause() {
    local state
    state=$(ctl show -p ActiveState --value "$1")
    case "$state" in
        active) paused+=("$1"); ctl stop "$1" ;;
        inactive) ;;
        *) echo "Unexpected state $state for $1" >&2; exit 1 ;;
    esac
}
trap restore EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP
if systemctl is-active aihost-reconcile.service; then
    exit 1
else
    case $? in 3|4) ;; *) exit 1 ;; esac
fi
idle "$unit.service"
idle aihost-watchdog.service
pause "$unit.timer"
watchdog=$(ctl show -p ExecStart --value aihost-watchdog.service)
if [[ $watchdog == *"$host"* ]]; then
    pause aihost-watchdog.timer
fi
if [[ $profile == t5820 ]]; then
    pause aihost-worker-watchdog.service
fi
idle "$unit.service"
idle aihost-watchdog.service

# Promotion consumes the validation facts and lease token from this same invocation.
timeout --kill-after=15s 6600s .venv/bin/ansible-playbook "$playbook" \
    --limit "$host" --tags fence,converge,validate,promote \
    -e deploy_mode=manual -e reliability_lease_ttl=7200 -e reliability_lease_renew=true -e "$pins"

timeout 120s .venv/bin/ansible-playbook playbooks/status.yml --limit "$host" \
    -e require_promotion=true -e "$pins"
