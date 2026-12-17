#!/bin/sh
# Node-exporter textfile bridge: per-device GPU thermals from hwmon plus
# reconciliation health, and a debounced thermal severity state machine
# (ok/warning/critical) that alerts operators below the benchmark abort
# guardrail. Runs via aihost-metrics.timer.
set -eu

MODE="${1:-all}"
case "$MODE" in
    all|gateway) ;;
    *) printf "usage: %s [all|gateway]\n" "$0" >&2; exit 2 ;;
esac

# Installed via copy, so no Jinja markers here: runtime values come from the
# role-templated config file with safe defaults when it is absent.
ENV_FILE="${AIHOST_MONITORING_ENV:-/etc/local-ai/monitoring.env}"
if [ -f "$ENV_FILE" ]; then
    # shellcheck disable=SC1090
    . "$ENV_FILE"
fi

OUT_DIR="${MONITORING_METRICS_TEXTFILE_DIR:-/var/lib/local-ai/metrics}"
OUT_FILE="$OUT_DIR/gpu.prom"
LOG_DIR="${MONITORING_LOG_DIR:-/var/log/local-ai/monitoring}"
ALERT_LOG_DIR="${MONITORING_ALERT_LOG_DIR:-/var/log/local-ai/alerts}"
STATE_DIR="${MONITORING_GPU_TEMP_STATE_DIR:-/var/lib/local-ai/monitoring}"
ALERT_ENABLED="${MONITORING_GPU_TEMP_ALERT_ENABLED:-true}"
WARN_C="${MONITORING_GPU_TEMP_WARN_C:-75}"
CRIT_C="${MONITORING_GPU_TEMP_CRIT_C:-85}"
# A sensor that publishes its own kernel limit (hwmon tempN_crit) is judged against
# min(configured threshold, limit - margin): the kernel limit can only make alerting stricter,
# never looser, so alerts keep firing below the benchmark abort guardrail.
WARN_MARGIN_C="${MONITORING_GPU_TEMP_WARN_MARGIN_C:-25}"
CRIT_MARGIN_C="${MONITORING_GPU_TEMP_CRIT_MARGIN_C:-15}"
STATE_FILE="$STATE_DIR/gpu-temp.state"
ALERT_ENV_FILE="/etc/local-ai/alert.env"
# Default hwmon tree; overridable so the script is exercisable without real
# GPU hardware (e.g. a chroot or harness exposing a stub hwmon tree).
HWMON_ROOT="${AIHOST_HWMON_ROOT:-/sys/class/hwmon}"

mkdir -p "$OUT_DIR" "$LOG_DIR" "$ALERT_LOG_DIR" "$STATE_DIR"
TMP="$OUT_FILE.$$"

PCI_ROOT="${AIHOST_PCI_ROOT:-/sys/bus/pci/devices}"

# Prometheus label values must be plain and stable: keep [A-Za-z0-9_./:-] only.
lbl() { printf '%s' "$1" | tr -c 'A-Za-z0-9_./:-' '_'; }

if [ "$MODE" = "all" ]; then
max_c=""
sev=0
trigger=""
limit_lines=""
temp_lines=""
gpu_max_lines=""
info_lines=""
energy_lines=""
power_instant_lines=""
busy_lines=""
cap_lines=""
fan_lines=""
idle_lines=""
freq_lines=""
throttle_lines=""
throttle_thermal_lines=""
throttle_power_lines=""
pcie_width_lines=""
pcie_max_width_lines=""
pcie_speed_lines=""
pcie_slot_width_lines=""
pcie_slot_max_width_lines=""
pcie_slot_speed_lines=""
vram_total_lines=""
vram_used_lines=""
worker_vram_lines=""
fault_lines=""
rss_file_lines=""
model_size_lines=""
model_cached_lines=""

# llama.cpp workers memory-map their GGUF weights (Flash-Next maps far more than it keeps resident), so a page-cache
# eviction turns into major faults and stalls on the next request. Observed per worker, identified by its --port:
# faults and file-backed residency of the process, how much of each mapped model file the page cache holds,
# and resident GPU memory from Linux DRM fdinfo (xe: drm-resident-vram0; amdgpu: prefer drm-resident-gtt on APUs).
PROC_ROOT="${AIHOST_PROC_ROOT:-/proc}"
# Aggregate resident GPU memory across *all* DRM clients (llama.cpp, Strata and engine
# children), not just llama-server processes. Deduplicate fds/processes by (pdev, client-id)
# so inherited fds cannot double count, then sum distinct clients per PCI device.
all_vram_lines="$(grep -H -E '^drm-(pdev|client-id|resident-vram0|resident-vram|resident-gtt):' \
    "$PROC_ROOT"/[0-9]*/fdinfo/* 2>/dev/null | awk '
    {
        idx = index($0, ":")
        if (!idx) next
        source = substr($0, 1, idx - 1)
        line = substr($0, idx + 1)
        if (source != current_file) {
            finish()
            current_file = source
            split(source, seg, "/fdinfo/")
            fd = seg[2]
            split(seg[1], path, "/")
            pid = path[length(path)]
        }
        if (line ~ /^drm-pdev:/) { split(line, f, /[ \t]+/); pdev = f[2] }
        else if (line ~ /^drm-client-id:/) { split(line, f, /[ \t]+/); cid = f[2] }
        else if (line ~ /^drm-resident-vram0:/ || line ~ /^drm-resident-vram:/) {
            split(line, f, /[ \t]+/); v = f[2] + 0; if (v > vram) vram = v
        } else if (line ~ /^drm-resident-gtt:/) {
            split(line, f, /[ \t]+/); gtt = f[2] + 0
        }
    }
    function finish() {
        if (pdev != "") {
            client = (cid != "" ? cid : pid ":" fd)
            mem = (gtt > vram) ? gtt : vram
            if (mem > 0) {
                key = pdev SUBSEP client
                if (mem > max_mem[key]) max_mem[key] = mem
            }
        }
        pdev = ""; cid = ""; vram = 0; gtt = 0
    }
    END {
        finish()
        for (key in max_mem) {
            split(key, parts, SUBSEP)
            sum[parts[1]] += max_mem[key] * 1024
        }
        for (d in sum) printf "%s %.0f\n", d, sum[d]
    }
' 2>/dev/null || true)"
for p in "$PROC_ROOT"/[0-9]*; do
    [ "$(cat "$p/comm" 2>/dev/null)" = "llama-server" ] || continue
    port="$(tr '\0' '\n' <"$p/cmdline" 2>/dev/null | awk 'prev == "--port" {print; exit} {prev = $0}')"
    [ -n "$port" ] || continue
    port="$(lbl "$port")"
    majflt="$(sed 's/^.*) //' "$p/stat" 2>/dev/null | awk '{print $10}')"
    [ -n "$majflt" ] && fault_lines="$fault_lines
aihost_llama_worker_major_faults_total{port=\"$port\"} $majflt"
    rss_file="$(awk '/^RssFile:/ {print $2 * 1024}' "$p/status" 2>/dev/null || true)"
    [ -n "$rss_file" ] && rss_file_lines="$rss_file_lines
aihost_llama_worker_resident_file_bytes{port=\"$port\"} $rss_file"
    if [ -d "$p/fdinfo" ]; then
        worker_vram_info="$(awk '
            FNR == 1 {
                if (pdev && mem > 0) {
                    if (mem > max_mem[pdev]) max_mem[pdev] = mem
                }
                pdev = ""; vram = 0; gtt = 0; mem = 0
            }
            /^drm-pdev:/ { pdev = $2 }
            /^drm-resident-vram0:/ { vram = $2 * 1024 }
            /^drm-resident-vram:/ { vram = $2 * 1024 }
            /^drm-resident-gtt:/ { gtt = $2 * 1024 }
            {
                # APU / unified-memory hosts keep weights in GTT; discrete cards use VRAM.
                mem = (gtt > vram) ? gtt : vram
            }
            END {
                if (pdev && mem > 0) {
                    if (mem > max_mem[pdev]) max_mem[pdev] = mem
                }
                for (d in max_mem) {
                    printf "%s %.0f\n", d, max_mem[d]
                }
            }
        ' "$p"/fdinfo/* 2>/dev/null || true)"
        if [ -n "$worker_vram_info" ]; then
            while read -r wpdev wvram; do
                [ -n "$wpdev" ] && [ -n "$wvram" ] || continue
                worker_vram_lines="$worker_vram_lines
aihost_llama_worker_vram_resident_bytes{port=\"$port\",bdf=\"$(lbl "$wpdev")\"} $wvram"
            done <<EOF_VRAM
$worker_vram_info
EOF_VRAM
        fi
    fi
    command -v fincore >/dev/null 2>&1 || continue
    while read -r f; do
        [ -n "$f" ] || continue
        # The path is as the container sees it; the process's own root resolves it on the host.
        res_size="$(fincore --bytes --noheadings --output RES,SIZE "$p/root$f" 2>/dev/null || true)"
        res="$(printf '%s' "$res_size" | awk 'NF == 2 {print $1}')"
        size="$(printf '%s' "$res_size" | awk 'NF == 2 {print $2}')"
        if [ -z "$res" ] || [ -z "$size" ]; then continue; fi
        model_cached_lines="$model_cached_lines
aihost_llama_model_file_cached_bytes{port=\"$port\",file=\"$(lbl "$(basename "$f")")\"} $res"
        model_size_lines="$model_size_lines
aihost_llama_model_file_size_bytes{port=\"$port\",file=\"$(lbl "$(basename "$f")")\"} $size"
    done <<EOF_MAPS
$(awk '$6 ~ /[.]gguf$/ {print $6}' "$p/maps" 2>/dev/null | sort -u)
EOF_MAPS
done

# One entry per GPU (Intel xe/i915 or AMD amdgpu), ordered by PCI address so the `gpu` ordinal is stable
# across reboots (hwmonN is not).
gpus="$(for d in "$HWMON_ROOT"/hwmon*; do
    [ -f "$d/name" ] || continue
    case "$(cat "$d/name")" in xe|i915|amdgpu)
        bdf="$(basename "$(readlink -f "$d/device" 2>/dev/null)" 2>/dev/null || true)"
        [ -n "$bdf" ] && printf '%s %s\n' "$bdf" "$d"
    ;; esac
done | sort)"

ord=0
while read -r bdf d; do
    [ -n "$bdf" ] || continue
    drv="$(cat "$d/name")"
    info_lines="$info_lines
aihost_gpu_info{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\",driver=\"$drv\"} 1"
    gpu_max=""
    for t in "$d"/temp*_input; do
        [ -f "$t" ] || continue
        base="${t%_input}"
        # amdgpu often exposes a single unlabeled (or "edge") die temp; map bare temp1 → edge
        # so dashboards that already know "edge"/"pkg" keep working.
        sensor="temp$(basename "$base" | sed 's/^temp//')"
        if [ -f "${base}_label" ]; then
            sensor="$(cat "${base}_label")"
        elif [ "$drv" = "amdgpu" ] && [ "$(basename "$base")" = "temp1" ]; then
            sensor="edge"
        fi
        c="$(awk 'NR == 1 && /^-?[0-9]+$/ {print $1/1000}' "$t" 2>/dev/null)" || continue
        [ -n "$c" ] || continue
        temp_lines="$temp_lines
aihost_gpu_temperature_celsius{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\",sensor=\"$(lbl "$sensor")\"} $c"
        gpu_max="$(awk -v a="${gpu_max:-$c}" -v b="$c" 'BEGIN{print (b>a)?b:a}')"
        w="$WARN_C"; k="$CRIT_C"
        if [ -f "${base}_crit" ] && \
            lim="$(awk 'NR == 1 && /^[0-9]+$/ && $1 > 0 {print $1/1000}' "${base}_crit" 2>/dev/null)" && \
            [ -n "$lim" ]; then
            limit_lines="$limit_lines
aihost_gpu_temperature_limit_celsius{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\",sensor=\"$(lbl "$sensor")\"} $lim"
            w="$(awk -v a="$WARN_C" -v l="$lim" -v m="$WARN_MARGIN_C" 'BEGIN{x=l-m; print (x<a)?x:a}')"
            k="$(awk -v a="$CRIT_C" -v l="$lim" -v m="$CRIT_MARGIN_C" 'BEGIN{x=l-m; print (x<a)?x:a}')"
        fi
        level="$(awk -v c="$c" -v w="$w" -v k="$k" 'BEGIN{print (c>=k)?2:((c>=w)?1:0)}')"
        if [ "$level" -gt "$sev" ]; then
            sev="$level"
            trigger="gpu$ord/$(lbl "$sensor")"
        fi
    done
    if [ -n "$gpu_max" ]; then
        gpu_max_lines="$gpu_max_lines
aihost_gpu_temperature_max_celsius{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} $gpu_max"
        max_c="$(awk -v a="${max_c:-$gpu_max}" -v b="$gpu_max" 'BEGIN{print (b>a)?b:a}')"
    fi
    # Cumulative energy (microjoules -> joules): rate() of it is the real average power.
    for e in "$d"/energy*_input; do
        [ -f "$e" ] || continue
        base="${e%_input}"; dom="$(basename "$base")"
        [ -f "${base}_label" ] && dom="$(cat "${base}_label")"
        energy_lines="$energy_lines
aihost_gpu_energy_joules_total{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\",domain=\"$(lbl "$dom")\"} $(awk "BEGIN{printf \"%.6f\", $(cat "$e")/1000000}")"
    done
    if [ -f "$d/power1_cap" ]; then
        cap_lines="$cap_lines
aihost_gpu_power_cap_watts{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} $(awk "BEGIN{print $(cat "$d/power1_cap")/1000000}")"
    fi
    # amdgpu publishes instantaneous package power (microwatts); Intel xe uses energy*_input + rate().
    if [ "$drv" = "amdgpu" ]; then
        pw=""
        if [ -f "$d/power1_average" ]; then
            pw="$(cat "$d/power1_average")"
        elif [ -f "$d/power1_input" ]; then
            pw="$(cat "$d/power1_input")"
        fi
        if [ -n "$pw" ]; then
            power_instant_lines="$power_instant_lines
aihost_gpu_power_watts{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} $(awk "BEGIN{print $pw/1000000}")"
        fi
        if [ -f "$d/freq1_input" ]; then
            freq_lines="$freq_lines
aihost_gpu_actual_frequency_hertz{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\",gt=\"sclk\"} $(cat "$d/freq1_input")"
        fi
        if [ -f "$PCI_ROOT/$bdf/gpu_busy_percent" ]; then
            busy_lines="$busy_lines
aihost_gpu_busy_percent{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} $(cat "$PCI_ROOT/$bdf/gpu_busy_percent")"
        fi
    fi
    if [ -f "$d/fan1_input" ]; then
        fan_lines="$fan_lines
aihost_gpu_fan_speed_rpm{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} $(cat "$d/fan1_input")"
    fi
    # Xe GT activity: time spent in RC6 idle (ms -> s) is a counter, so 1 - rate(idle_seconds) is utilisation.
    for gt in "$PCI_ROOT/$bdf"/tile0/gt*; do
        [ -f "$gt/gtidle/idle_residency_ms" ] || continue
        gtn="$(basename "$gt")"
        idle_lines="$idle_lines
aihost_gpu_gt_idle_residency_seconds_total{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\",gt=\"$(lbl "$gtn")\"} $(awk "BEGIN{printf \"%.3f\", $(cat "$gt/gtidle/idle_residency_ms")/1000}")"
        if [ -f "$gt/freq0/act_freq" ]; then
            freq_lines="$freq_lines
aihost_gpu_actual_frequency_hertz{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\",gt=\"$(lbl "$gtn")\"} $(awk "BEGIN{print $(cat "$gt/freq0/act_freq")*1000000}")"
        fi
        if [ -f "$gt/freq0/throttle/status" ]; then
            throttle_lines="$throttle_lines
aihost_gpu_throttle_status{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\",gt=\"$(lbl "$gtn")\"} $(cat "$gt/freq0/throttle/status")"
        fi
        if [ -f "$gt/freq0/throttle/reason_thermal" ]; then
            throttle_thermal_lines="$throttle_thermal_lines
aihost_gpu_throttle_reason_thermal{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\",gt=\"$(lbl "$gtn")\"} $(cat "$gt/freq0/throttle/reason_thermal")"
        fi
        if [ -f "$gt/freq0/throttle/reason_pl1" ]; then
            throttle_power_lines="$throttle_power_lines
aihost_gpu_throttle_reason_power{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\",gt=\"$(lbl "$gtn")\"} $(cat "$gt/freq0/throttle/reason_pl1")"
        fi
    done
    if [ -f "$PCI_ROOT/$bdf/current_link_width" ]; then
        pcie_width_lines="$pcie_width_lines
aihost_gpu_pcie_link_width{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} $(cat "$PCI_ROOT/$bdf/current_link_width")"
    fi
    if [ -f "$PCI_ROOT/$bdf/max_link_width" ]; then
        pcie_max_width_lines="$pcie_max_width_lines
aihost_gpu_pcie_max_link_width{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} $(cat "$PCI_ROOT/$bdf/max_link_width")"
    fi
    if [ -f "$PCI_ROOT/$bdf/current_link_speed" ]; then
        speed="$(awk '{print $1}' "$PCI_ROOT/$bdf/current_link_speed" 2>/dev/null || true)"
        if [ -n "$speed" ]; then
            pcie_speed_lines="$pcie_speed_lines
aihost_gpu_pcie_link_speed_gts{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} $speed"
        fi
    fi
    # Physical motherboard slot link (card onboard switch to host root port):
    pdev="$(readlink -f "$PCI_ROOT/$bdf" 2>/dev/null || true)"
    bridge="$(readlink -f "$pdev/../.." 2>/dev/null || true)"
    if [ -n "$bridge" ] && [ -f "$bridge/current_link_width" ]; then
        pcie_slot_width_lines="$pcie_slot_width_lines
aihost_gpu_slot_pcie_link_width{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} $(cat "$bridge/current_link_width")"
    fi
    if [ -n "$bridge" ] && [ -f "$bridge/max_link_width" ]; then
        pcie_slot_max_width_lines="$pcie_slot_max_width_lines
aihost_gpu_slot_pcie_max_link_width{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} $(cat "$bridge/max_link_width")"
    fi
    if [ -n "$bridge" ] && [ -f "$bridge/current_link_speed" ]; then
        slot_speed="$(awk '{print $1}' "$bridge/current_link_speed" 2>/dev/null || true)"
        if [ -n "$slot_speed" ]; then
            pcie_slot_speed_lines="$pcie_slot_speed_lines
aihost_gpu_slot_pcie_link_speed_gts{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} $slot_speed"
        fi
    fi
    # Device memory pool: discrete cards use PCI BAR2 VRAM; amdgpu APUs keep weights in GTT
    # (mem_info_gtt_* >> mem_info_vram_*), so export GTT under the existing vram_* series names.
    vram_total=""
    vram_used=""
    if [ "$drv" = "amdgpu" ] && [ -f "$PCI_ROOT/$bdf/mem_info_gtt_total" ]; then
        gtt_total="$(cat "$PCI_ROOT/$bdf/mem_info_gtt_total")"
        vram_sys="$(cat "$PCI_ROOT/$bdf/mem_info_vram_total" 2>/dev/null || echo 0)"
        if [ -n "$gtt_total" ] && [ "$gtt_total" -gt "${vram_sys:-0}" ] 2>/dev/null; then
            vram_total="$gtt_total"
            vram_used="$(cat "$PCI_ROOT/$bdf/mem_info_gtt_used" 2>/dev/null || echo 0)"
        elif [ -f "$PCI_ROOT/$bdf/mem_info_vram_total" ]; then
            vram_total="$(cat "$PCI_ROOT/$bdf/mem_info_vram_total")"
            vram_used="$(cat "$PCI_ROOT/$bdf/mem_info_vram_used" 2>/dev/null || echo 0)"
        fi
    elif [ -f "$PCI_ROOT/$bdf/resource" ]; then
        # Total on-card physical VRAM (BAR2 aperture size from PCI resource, e.g. 32 GiB on B65):
        vram_total="$(awk '
            {
                start = strtonum($1); end = strtonum($2)
                if (end >= start) {
                    size = end - start + 1
                    if (size >= 1073741824 && size > max_size) max_size = size
                }
            }
            END { if (max_size > 0) printf "%.0f", max_size }
        ' "$PCI_ROOT/$bdf/resource" 2>/dev/null || true)"
        if [ -n "$vram_total" ] && [ "$vram_total" -gt 0 ] 2>/dev/null; then
            # Aggregate resident VRAM across all DRM clients for this GPU:
            vram_used="$(printf '%s\n' "$all_vram_lines" | awk -v target="$(lbl "$bdf")" '
                $1 == target { total += $2 }
                END { printf "%.0f", total }
            ')"
        fi
    fi
    if [ -n "$vram_total" ] && [ "$vram_total" -gt 0 ] 2>/dev/null; then
        vram_total_lines="$vram_total_lines
aihost_gpu_vram_total_bytes{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} $vram_total"
        vram_used_lines="$vram_used_lines
aihost_gpu_vram_used_bytes{gpu=\"$ord\",bdf=\"$(lbl "$bdf")\"} ${vram_used:-0}"
    fi
    ord=$((ord + 1))
done <<EOF_GPUS
$gpus
EOF_GPUS

case "$sev" in
    2) severity="critical" ;;
    1) severity="warning" ;;
    *) severity="ok" ;;
esac

prev=""
if [ -f "$STATE_FILE" ]; then
    prev="$(cat "$STATE_FILE")"
fi
measurement_file="$STATE_DIR/gpu-temp.measured"
available=1
if [ -z "$max_c" ]; then
    # Missing telemetry cannot clear a previous alarm or establish a healthy reading.
    available=0
    # Fall back to notification state on upgrade until the first reading.
    measured="$prev"
    if [ -f "$measurement_file" ]; then
        measured="$(cat "$measurement_file")"
    fi
    case "$measured" in
        warning|critical) severity="$measured" ;;
        *) severity=unknown ;;
    esac
else
    printf '%s\n' "$severity" >"$measurement_file.$$"
    mv "$measurement_file.$$" "$measurement_file"
fi
if [ "$ALERT_ENABLED" = true ] && [ "$available" = 1 ] && [ "$severity" != "$prev" ]; then
    ts="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    if [ "$severity" = "critical" ]; then
        printf '%s unit=aihost-gpu-thermal state=critical temperature_c=%s sensor=%s\n' "$ts" "$max_c" "$trigger" >>"$ALERT_LOG_DIR/alerts.log"
        if [ -f "$ALERT_ENV_FILE" ]; then
            # shellcheck disable=SC1090
            . "$ALERT_ENV_FILE"
            if [ -n "${AIHOST_ALERT_COMMAND:-}" ]; then
                # Deliberate exec-by-name: no shell interpolation of content.
                # Context carries severity + peak temperature to the operator hook.
                "$AIHOST_ALERT_COMMAND" "aihost-gpu-thermal" "$ts" "state=critical temperature_c=$max_c"
            fi
        fi
    elif [ "$severity" = "warning" ]; then
        printf '%s unit=aihost-gpu-thermal state=warning temperature_c=%s sensor=%s\n' "$ts" "$max_c" "$trigger" >>"$ALERT_LOG_DIR/alerts.log"
    fi
    if [ "$severity" = "ok" ] && [ "$prev" = "critical" ]; then
        printf '%s unit=aihost-gpu-thermal state=recovered temperature_c=%s\n' "$ts" "$max_c" >>"$ALERT_LOG_DIR/alerts.log"
    fi
    printf '%s\n' "$severity" >"$STATE_FILE"
fi

family() { # family <name> <type> <help> <lines>: a family is emitted only when it has samples
    [ -n "$4" ] || return 0
    echo "# HELP $1 $3"
    echo "# TYPE $1 $2"
    printf '%s\n' "$4" | sed '/^$/d'
}

{
    family aihost_gpu_info gauge "GPU identity; gpu is the ordinal by PCI address, bdf the stable PCI address." "$info_lines"
    family aihost_gpu_temperature_celsius gauge "Temperature of one GPU sensor (pkg, vram, per-channel vram, ...) in celsius." "$temp_lines"
    family aihost_gpu_temperature_limit_celsius gauge "Kernel-reported critical limit of one GPU sensor in celsius; limit minus temperature is the headroom." "$limit_lines"
    family aihost_gpu_temperature_max_celsius gauge "Hottest sensor on each GPU in celsius; the thermal alert thresholds apply to this." "$gpu_max_lines"
    family aihost_gpu_energy_joules_total counter "Cumulative energy drawn by a GPU power domain in joules; rate() gives watts." "$energy_lines"
    family aihost_gpu_power_watts gauge "Instantaneous GPU package power in watts (amdgpu hwmon); prefer rate(energy) when both exist." "$power_instant_lines"
    family aihost_gpu_power_cap_watts gauge "Configured GPU power cap in watts." "$cap_lines"
    family aihost_gpu_busy_percent gauge "GPU busy percent from amdgpu gpu_busy_percent sysfs (0-100)." "$busy_lines"
    family aihost_gpu_fan_speed_rpm gauge "GPU fan speed in revolutions per minute." "$fan_lines"
    family aihost_gpu_gt_idle_residency_seconds_total counter "Cumulative seconds a GPU graphics tile spent in RC6 idle; 1 - rate() is utilisation." "$idle_lines"
    family aihost_gpu_actual_frequency_hertz gauge "Actual graphics tile frequency in hertz." "$freq_lines"
    family aihost_gpu_throttle_status gauge "GPU graphics tile throttling status (0=normal, 1=throttled)." "$throttle_lines"
    family aihost_gpu_throttle_reason_thermal gauge "GPU throttling due to thermal condition (0=no, 1=yes)." "$throttle_thermal_lines"
    family aihost_gpu_throttle_reason_power gauge "GPU throttling due to power limit (0=no, 1=yes)." "$throttle_power_lines"
    family aihost_gpu_slot_pcie_link_width gauge "Current PCIe physical slot link width (host root port to onboard bridge)." "$pcie_slot_width_lines"
    family aihost_gpu_slot_pcie_max_link_width gauge "Maximum supported PCIe physical slot link width." "$pcie_slot_max_width_lines"
    family aihost_gpu_slot_pcie_link_speed_gts gauge "Current PCIe physical slot link speed in GT/s." "$pcie_slot_speed_lines"
    family aihost_gpu_pcie_link_width gauge "Current PCIe internal endpoint link width (onboard bridge to graphics tile)." "$pcie_width_lines"
    family aihost_gpu_pcie_max_link_width gauge "Maximum supported PCIe internal endpoint link width." "$pcie_max_width_lines"
    family aihost_gpu_pcie_link_speed_gts gauge "Current PCIe internal endpoint link speed in GT/s." "$pcie_speed_lines"
    family aihost_llama_worker_major_faults_total counter "Major page faults of one llama.cpp worker process; a rising rate means mapped weights are being read back from disk." "$fault_lines"
    family aihost_llama_worker_resident_file_bytes gauge "File-backed resident memory of one llama.cpp worker process (mapped model weights in use) in bytes." "$rss_file_lines"
    family aihost_llama_model_file_size_bytes gauge "Size of one model file memory-mapped by a llama.cpp worker in bytes." "$model_size_lines"
    family aihost_llama_model_file_cached_bytes gauge "Bytes of one mapped model file held in the host page cache; cached / size is its residency." "$model_cached_lines"
    family aihost_gpu_vram_total_bytes gauge "Total GPU memory pool in bytes (discrete: BAR2 VRAM; amdgpu APU: GTT when larger than dedicated VRAM)." "$vram_total_lines"
    family aihost_gpu_vram_used_bytes gauge "Current resident GPU memory in bytes (discrete: worker DRM VRAM; amdgpu APU: mem_info_gtt_used)." "$vram_used_lines"
    family aihost_llama_worker_vram_resident_bytes gauge "Current resident GPU memory allocated by a llama.cpp worker in bytes (DRM fdinfo: vram or gtt)." "$worker_vram_lines"

    family aihost_gpu_temperature_available gauge "Whether a GPU temperature reading is available." "aihost_gpu_temperature_available $available"
    echo "# HELP aihost_gpu_thermal_severity Peak severity (0=ok, 1=warning, 2=critical). Alarms are held during sensor loss."
    echo "# TYPE aihost_gpu_thermal_severity gauge"
    case "$severity" in
        ok)       echo "aihost_gpu_thermal_severity 0" ;;
        warning)  echo "aihost_gpu_thermal_severity 1" ;;
        critical) echo "aihost_gpu_thermal_severity 2" ;;
    esac

    echo "# HELP aihost_reconciliation_timer_active Whether aihost-reconcile.timer is enabled+active."
    echo "# TYPE aihost_reconciliation_timer_active gauge"
    if systemctl is-active --quiet aihost-reconcile.timer 2>/dev/null; then
        echo "aihost_reconciliation_timer_active 1"
    else
        echo "aihost_reconciliation_timer_active 0"
    fi

    echo "# HELP aihost_metrics_last_success_timestamp_seconds Unix time this file was last written; alert when it stops advancing."
    echo "# TYPE aihost_metrics_last_success_timestamp_seconds gauge"
    echo "aihost_metrics_last_success_timestamp_seconds $(date +%s)"
} >"$TMP"

mv "$TMP" "$OUT_FILE"
fi

# Bridge local orchestrator gateway metrics into textfile collection when available.
GATEWAY_METRICS_URL="${MONITORING_GATEWAY_METRICS_URL:-http://127.0.0.1:8010/metrics}"
GATEWAY_FILE="$OUT_DIR/gateway.prom"
TMP_GW="$GATEWAY_FILE.$$"
# Publish the scrape result and its samples together. Discard partial responses.
if command -v curl >/dev/null 2>&1 && curl -s -f -m 3 "$GATEWAY_METRICS_URL" >"$TMP_GW" 2>/dev/null \
    && awk '
        # Only this collector may declare or emit its scrape result.
        /^[[:space:]]*(#[[:space:]]*(HELP|TYPE)[[:space:]]+)?aihost_gateway_metrics_scrape_success([[:space:]]|\{|$)/ {
            invalid=1
            exit
        }
        /^[[:space:]]*(#|$)/ {next}
        /^aihost_/ {seen=1}
        !/^[a-zA-Z_:][a-zA-Z0-9_:]*(\{.*\})?[[:space:]]+([-+]?([0-9]+([.][0-9]*)?|[.][0-9]+)([eE][-+]?[0-9]+)?|[-+]?Inf|NaN)[[:space:]]*$/ {
            invalid=1
            exit
        }
        END {exit (invalid || !seen)}
    ' "$TMP_GW"; then
    gateway_success=1
else
    gateway_success=0
    : >"$TMP_GW"
fi
{
    echo
    echo "# HELP aihost_gateway_metrics_scrape_success Whether the local gateway returned metrics."
    echo "# TYPE aihost_gateway_metrics_scrape_success gauge"
    echo "aihost_gateway_metrics_scrape_success $gateway_success"
    echo "# HELP aihost_gateway_metrics_last_success_timestamp_seconds Unix time of the latest gateway metrics bridge attempt."
    echo "# TYPE aihost_gateway_metrics_last_success_timestamp_seconds gauge"
    echo "aihost_gateway_metrics_last_success_timestamp_seconds $(date +%s)"
} >>"$TMP_GW"
mv "$TMP_GW" "$GATEWAY_FILE"

# Loom binds to loopback and has no built-in remote auth/TLS. Scrape its metrics locally and expose
# the same Prometheus families through node_exporter's existing, firewall-restricted textfile path.
HRX_LOOM_METRICS_URL="${MONITORING_HRX_LOOM_METRICS_URL:-}"
HRX_LOOM_FILE="$OUT_DIR/hrx-loom.prom"
if [ -n "$HRX_LOOM_METRICS_URL" ] && command -v curl >/dev/null 2>&1; then
    TMP_LOOM="$HRX_LOOM_FILE.$$"
    TMP_LOOM_OUT="$HRX_LOOM_FILE.out.$$"
    if curl -s -f -m 3 "$HRX_LOOM_METRICS_URL" >"$TMP_LOOM" 2>/dev/null \
        && grep -q '^loom_serve_model_' "$TMP_LOOM"; then
        {
            echo "# HELP aihost_hrx_loom_metrics_scrape_success Whether a ready HRX Loom metrics payload was collected."
            echo "# TYPE aihost_hrx_loom_metrics_scrape_success gauge"
            echo "aihost_hrx_loom_metrics_scrape_success 1"
            cat "$TMP_LOOM"
            echo "# HELP aihost_hrx_loom_metrics_scrape_timestamp_seconds Unix time of the latest Loom metrics scrape attempt."
            echo "# TYPE aihost_hrx_loom_metrics_scrape_timestamp_seconds gauge"
            echo "aihost_hrx_loom_metrics_scrape_timestamp_seconds $(date +%s)"
        } >"$TMP_LOOM_OUT"
    else
        {
            echo "# HELP aihost_hrx_loom_metrics_scrape_success Whether a ready HRX Loom metrics payload was collected."
            echo "# TYPE aihost_hrx_loom_metrics_scrape_success gauge"
            echo "aihost_hrx_loom_metrics_scrape_success 0"
            echo "# HELP aihost_hrx_loom_metrics_scrape_timestamp_seconds Unix time of the latest Loom metrics scrape attempt."
            echo "# TYPE aihost_hrx_loom_metrics_scrape_timestamp_seconds gauge"
            echo "aihost_hrx_loom_metrics_scrape_timestamp_seconds $(date +%s)"
        } >"$TMP_LOOM_OUT"
    fi
    rm -f "$TMP_LOOM"
    mv "$TMP_LOOM_OUT" "$HRX_LOOM_FILE"
else
    rm -f "$HRX_LOOM_FILE"
fi
