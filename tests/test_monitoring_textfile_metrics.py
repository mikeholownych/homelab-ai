"""The host textfile exporter must emit valid, unambiguous Prometheus exposition for a real-looking GPU tree."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.test_orchestrator_metrics_contract import validate_exposition

SCRIPT = Path(__file__).resolve().parents[1] / "roles/monitoring/files/write-textfile-metrics.sh"


def _gpu(root: Path, pci: Path, hwmon: str, bdf: str, temps: dict[str, int], energy_uj: int, idle_ms: int, mhz: int,
         limits: dict[str, int] | None = None):
    dev = pci / bdf
    (dev / "tile0/gt0/gtidle").mkdir(parents=True)
    (dev / "tile0/gt0/gtidle/idle_residency_ms").write_text(f"{idle_ms}\n")
    (dev / "tile0/gt0/freq0").mkdir(parents=True)
    (dev / "tile0/gt0/freq0/act_freq").write_text(f"{mhz}\n")
    h = root / hwmon
    h.mkdir(parents=True)
    (h / "name").write_text("xe\n")
    (h / "device").symlink_to(dev)
    for n, (label, milli) in enumerate(temps.items(), start=1):
        (h / f"temp{n}_input").write_text(f"{milli}\n")
        (h / f"temp{n}_label").write_text(f"{label}\n")
        if limits and label in limits:
            (h / f"temp{n}_crit").write_text(f"{limits[label]}\n")
    (h / "energy1_input").write_text(f"{energy_uj}\n")
    (h / "energy1_label").write_text("card\n")
    (h / "power1_cap").write_text("150000000\n")
    (h / "fan1_input").write_text("0\n")


def _run(tmp_path: Path, warn="75", crit="85", hot: dict[str, int] | None = None, limits: dict[str, int] | None = None) -> str:
    hw, pci = tmp_path / "hwmon", tmp_path / "pci"
    # hwmon numbering deliberately reversed relative to PCI order: the gpu ordinal must follow the PCI address.
    _gpu(hw, pci, "hwmon4", "0000:93:00.0", {"pkg": 38000, "vram": 40000, "vram_ch_0": 36000, **(hot or {})}, 2_000_000, 1000, 1200, limits)
    _gpu(hw, pci, "hwmon3", "0000:51:00.0", {"pkg": 30000, "vram": 32000, "vram_ch_0": 31000}, 12_345_678, 3504771, 2400, limits)
    out = tmp_path / "out"
    env_file = tmp_path / "monitoring.env"
    env_file.write_text(f"MONITORING_METRICS_TEXTFILE_DIR={out}\nMONITORING_LOG_DIR={tmp_path}/log\nMONITORING_ALERT_LOG_DIR={tmp_path}/alerts\n"
                        f"MONITORING_GPU_TEMP_STATE_DIR={tmp_path}/state\nMONITORING_GPU_TEMP_WARN_C={warn}\nMONITORING_GPU_TEMP_CRIT_C={crit}\n")
    env = {**os.environ, "AIHOST_MONITORING_ENV": str(env_file), "AIHOST_HWMON_ROOT": str(hw), "AIHOST_PCI_ROOT": str(pci)}
    subprocess.run(["sh", str(SCRIPT)], check=True, env=env, capture_output=True, text=True)
    return (out / "gpu.prom").read_text()


def test_output_is_valid_exposition_with_unique_unambiguous_series(tmp_path):
    types = validate_exposition(_run(tmp_path))
    assert types["aihost_gpu_energy_joules_total"] == "counter"
    assert types["aihost_gpu_gt_idle_residency_seconds_total"] == "counter"
    assert types["aihost_gpu_temperature_celsius"] == "gauge"


def test_gpu_ordinal_follows_pci_address_not_hwmon_number_and_sensors_are_distinct(tmp_path):
    text = _run(tmp_path)
    assert 'aihost_gpu_temperature_celsius{gpu="0",bdf="0000:51:00.0",sensor="pkg"} 30' in text
    assert 'aihost_gpu_temperature_celsius{gpu="1",bdf="0000:93:00.0",sensor="vram"} 40' in text
    assert 'aihost_gpu_info{gpu="0",bdf="0000:51:00.0",driver="xe"} 1' in text
    assert 'aihost_gpu_temperature_max_celsius{gpu="1",bdf="0000:93:00.0"} 40' in text
    assert "hwmon" not in text, "unstable hwmonN names must not leak into labels"


def test_counters_carry_exact_kernel_values_in_base_units(tmp_path):
    text = _run(tmp_path)
    assert 'aihost_gpu_energy_joules_total{gpu="0",bdf="0000:51:00.0",domain="card"} 12.345678' in text   # microjoules -> joules
    assert 'aihost_gpu_gt_idle_residency_seconds_total{gpu="0",bdf="0000:51:00.0",gt="gt0"} 3504.771' in text   # ms -> s
    assert 'aihost_gpu_actual_frequency_hertz{gpu="0",bdf="0000:51:00.0",gt="gt0"} 2400000000' in text
    assert 'aihost_gpu_power_cap_watts{gpu="0",bdf="0000:51:00.0"} 150' in text


def test_the_hottest_sensor_still_drives_the_thermal_severity(tmp_path):
    assert "aihost_gpu_thermal_severity 0" in _run(tmp_path)
    warm = tmp_path / "warm"
    warm.mkdir()
    assert "aihost_gpu_thermal_severity 1" in _run(warm, warn="39", crit="85")      # hottest sensor is 40 C


def test_freshness_timestamp_is_present_and_a_missing_gpu_tree_yields_valid_output(tmp_path):
    text = _run(tmp_path)
    assert "aihost_metrics_last_success_timestamp_seconds " in text
    empty = tmp_path / "none"
    empty.mkdir()
    out = tmp_path / "o2"
    env_file = tmp_path / "m2.env"
    env_file.write_text(f"MONITORING_METRICS_TEXTFILE_DIR={out}\nMONITORING_LOG_DIR={tmp_path}/l2\nMONITORING_ALERT_LOG_DIR={tmp_path}/a2\nMONITORING_GPU_TEMP_STATE_DIR={tmp_path}/s2\n")
    subprocess.run(["sh", str(SCRIPT)], check=True, capture_output=True, text=True,
                   env={**os.environ, "AIHOST_MONITORING_ENV": str(env_file), "AIHOST_HWMON_ROOT": str(empty), "AIHOST_PCI_ROOT": str(empty)})
    validate_exposition((out / "gpu.prom").read_text())


def test_hrx_loom_metrics_are_bridged_through_the_existing_textfile_collector(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    out = tmp_path / "metrics"
    env_file = tmp_path / "monitoring.env"
    env_file.write_text(
        f"MONITORING_METRICS_TEXTFILE_DIR={out}\nMONITORING_LOG_DIR={tmp_path}/log\n"
        f"MONITORING_ALERT_LOG_DIR={tmp_path}/alerts\nMONITORING_GPU_TEMP_STATE_DIR={tmp_path}/state\n"
        "MONITORING_HRX_LOOM_METRICS_URL=http://127.0.0.1:18080/metrics\n"
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    mock = bin_dir / "curl"
    mock.write_text(
        '#!/bin/sh\n'
        'case "$*" in\n'
        '  *127.0.0.1:18080/metrics*)\n'
        '    printf "%s\\n" "# HELP loom_serve_model_active_requests Current active Loom requests." '
        '"# TYPE loom_serve_model_active_requests gauge" '
        '"loom_serve_model_active_requests{model=\\\"Qwen/Qwen4-35B-A3B\\\"} 0" ;;\n'
        '  *) exit 22 ;;\n'
        'esac\n'
    )
    mock.chmod(0o755)
    subprocess.run(
        ["sh", str(SCRIPT)], check=True, capture_output=True, text=True,
        env={**os.environ, "AIHOST_MONITORING_ENV": str(env_file), "AIHOST_HWMON_ROOT": str(empty),
             "AIHOST_PCI_ROOT": str(empty), "PATH": f"{bin_dir}:{os.environ['PATH']}"},
    )
    text = (out / "hrx-loom.prom").read_text()
    validate_exposition(text)
    assert "aihost_hrx_loom_metrics_scrape_success 1" in text
    assert 'loom_serve_model_active_requests{model="Qwen/Qwen4-35B-A3B"} 0' in text


def test_hrx_loom_scrape_failure_replaces_stale_metrics_with_failure_state(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    out = tmp_path / "metrics"
    out.mkdir()
    old = out / "hrx-loom.prom"
    old.write_text("loom_serve_model_active_requests 9\\n")
    env_file = tmp_path / "monitoring.env"
    env_file.write_text(
        f"MONITORING_METRICS_TEXTFILE_DIR={out}\nMONITORING_LOG_DIR={tmp_path}/log\n"
        f"MONITORING_ALERT_LOG_DIR={tmp_path}/alerts\nMONITORING_GPU_TEMP_STATE_DIR={tmp_path}/state\n"
        "MONITORING_HRX_LOOM_METRICS_URL=http://127.0.0.1:18080/metrics\n"
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    mock = bin_dir / "curl"
    mock.write_text("#!/bin/sh\\nexit 22\\n")
    mock.chmod(0o755)
    subprocess.run(
        ["sh", str(SCRIPT)], check=True, capture_output=True, text=True,
        env={**os.environ, "AIHOST_MONITORING_ENV": str(env_file), "AIHOST_HWMON_ROOT": str(empty),
             "AIHOST_PCI_ROOT": str(empty), "PATH": f"{bin_dir}:{os.environ['PATH']}"},
    )
    text = old.read_text()
    validate_exposition(text)
    assert "aihost_hrx_loom_metrics_scrape_success 0" in text
    assert "loom_serve_model_active_requests" not in text


REAL_LIMITS = {"pkg": 100_000, "vram": 105_000, "vram_ch_0": 105_000}      # what the Xe hwmon reports on this host


def test_kernel_limits_are_exported_for_headroom_dashboards(tmp_path):
    text = _run(tmp_path, limits=REAL_LIMITS)
    validate_exposition(text)
    assert 'aihost_gpu_temperature_limit_celsius{gpu="0",bdf="0000:51:00.0",sensor="pkg"} 100' in text
    assert 'aihost_gpu_temperature_limit_celsius{gpu="1",bdf="0000:93:00.0",sensor="vram"} 105' in text


def test_a_kernel_limit_can_never_loosen_the_configured_thresholds(tmp_path):
    # vram limit 105 gives a derived 80/90, but the configured 75/85 is stricter and must win:
    # alerts keep firing below the 90 C benchmark abort guardrail.
    assert "aihost_gpu_thermal_severity 1" in _run(tmp_path / "a", hot={"vram": 78_000}, limits=REAL_LIMITS)
    assert "aihost_gpu_thermal_severity 2" in _run(tmp_path / "b", hot={"vram": 86_000}, limits=REAL_LIMITS)
    assert "aihost_gpu_thermal_severity 0" in _run(tmp_path / "c", hot={"vram": 70_000}, limits=REAL_LIMITS)


def test_a_lower_kernel_limit_tightens_the_alert_for_that_sensor_only(tmp_path):
    # Limit 60 C -> effective warn min(75, 35)=35 and critical min(85, 45)=45: 50 C is critical for this
    # sensor even though the global thresholds would call it fine.
    text = _run(tmp_path, hot={"pkg": 50_000}, limits={"pkg": 60_000})
    assert "aihost_gpu_thermal_severity 2" in text
    assert "aihost_gpu_thermal_severity 0" in _run(tmp_path / "other", hot={"pkg": 50_000})        # no limit -> global thresholds


def test_the_alert_log_names_the_sensor_that_set_the_severity(tmp_path):
    _run(tmp_path, hot={"vram": 90_000}, limits=REAL_LIMITS)
    log = (tmp_path / "alerts" / "alerts.log").read_text()
    assert "state=critical" in log and "sensor=gpu1/vram" in log, log


def _worker(proc: Path, pid: int, comm: str, port: str, majflt: int, rss_file_kb: int, model: bytes) -> None:
    p = proc / str(pid)
    (p / "root/models/m").mkdir(parents=True)
    (p / "root/models/m/weights-00001-of-00002.gguf").write_bytes(model)
    (p / "comm").write_text(f"{comm}\n")
    (p / "cmdline").write_bytes(b"\0".join([b"/app/llama-server", b"-m", b"/models/m/weights-00001-of-00002.gguf",
                                            b"--port", port.encode(), b"--metrics"]) + b"\0")
    # comm in parentheses may contain spaces; majflt is field 12 of the whole line.
    (p / "stat").write_text(f"{pid} ({comm}) S 1 1 1 0 -1 4194560 15224766 0 {majflt} 0 5 6 0 0 20 0 9 0 100 0 0\n")
    (p / "status").write_text(f"Name:\t{comm}\nVmRSS:\t{rss_file_kb * 3} kB\nRssAnon:\t{rss_file_kb * 2} kB\nRssFile:\t{rss_file_kb} kB\n")
    (p / "maps").write_text("7f00-7f10 r--s 00000000 00:2a 77 /models/m/weights-00001-of-00002.gguf\n"
                            "7f10-7f20 r--s 00001000 00:2a 77 /models/m/weights-00001-of-00002.gguf\n"
                            "7f20-7f30 r-xp 00000000 00:2a 78 /opt/intel/lib/libintlc.so.5\n")


def test_llama_workers_report_faults_residency_and_page_cache_of_mapped_weights(tmp_path):
    proc = tmp_path / "proc"
    # util-linux fincore prints "RES SIZE" in bytes for these flags; a stub keeps the test independent of whether the
    # controller ships util-linux-extra, and of what the page cache happens to hold.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "fincore").write_text('#!/bin/sh\n[ "$*" = "--bytes --noheadings --output RES,SIZE $5" ] || exit 2\n'
                                     'echo "  40960 $(wc -c <"$5")"\n')
    (bin_dir / "fincore").chmod(0o755)
    _worker(proc, 4242, "llama-server", "8003", 12, 4652460, b"\0" * 65536)
    _worker(proc, 4243, "python3", "9000", 99, 1, b"\0" * 4096)          # not a llama.cpp worker: ignored
    # A worker that exits mid-scan leaves only some of its /proc files; the writer must still succeed.
    (proc / "4244").mkdir()
    (proc / "4244/comm").write_text("llama-server\n")
    (proc / "4244/cmdline").write_bytes(b"llama-server\0--port\08001\0")
    out = tmp_path / "out"
    env_file = tmp_path / "monitoring.env"
    env_file.write_text(f"MONITORING_METRICS_TEXTFILE_DIR={out}\nMONITORING_LOG_DIR={tmp_path}/log\nMONITORING_ALERT_LOG_DIR={tmp_path}/a\n"
                        f"MONITORING_GPU_TEMP_STATE_DIR={tmp_path}/state\n")
    empty = tmp_path / "none"
    empty.mkdir()
    subprocess.run(["sh", str(SCRIPT)], check=True, capture_output=True, text=True,
                   env={**os.environ, "AIHOST_MONITORING_ENV": str(env_file), "AIHOST_HWMON_ROOT": str(empty),
                        "AIHOST_PCI_ROOT": str(empty), "AIHOST_PROC_ROOT": str(proc),
                        "PATH": f"{bin_dir}:{os.environ['PATH']}"})
    text = (out / "gpu.prom").read_text()
    types = validate_exposition(text)
    assert types["aihost_llama_worker_major_faults_total"] == "counter"
    assert 'aihost_llama_worker_major_faults_total{port="8003"} 12' in text
    assert 'aihost_llama_worker_resident_file_bytes{port="8003"} 4764119040' in text
    # One series per mapped file, however many mappings it has; shared libraries are not model files.
    assert text.count("aihost_llama_model_file_size_bytes{") == 1
    assert 'aihost_llama_model_file_size_bytes{port="8003",file="weights-00001-of-00002.gguf"} 65536' in text
    assert 'aihost_llama_model_file_cached_bytes{port="8003",file="weights-00001-of-00002.gguf"} 40960' in text
    assert 'port="9000"' not in text
    assert 'aihost_llama_worker_resident_file_bytes{port="8001"}' not in text


def test_amdgpu_apu_exports_gtt_power_busy_and_edge_temp(tmp_path):
    """Strix Halo / amdgpu: GTT is the usable pool; power and busy come from hwmon/sysfs."""
    hw, pci = tmp_path / "hwmon", tmp_path / "pci"
    bdf = "0000:bd:00.0"
    dev = pci / bdf
    dev.mkdir(parents=True)
    (dev / "mem_info_vram_total").write_text("536870912\n")
    (dev / "mem_info_vram_used").write_text("191553536\n")
    (dev / "mem_info_gtt_total").write_text("65868955648\n")
    (dev / "mem_info_gtt_used").write_text("20311793664\n")
    (dev / "gpu_busy_percent").write_text("12\n")
    h = hw / "hwmon6"
    h.mkdir(parents=True)
    (h / "name").write_text("amdgpu\n")
    (h / "device").symlink_to(dev)
    (h / "temp1_label").write_text("edge\n")
    (h / "temp1_input").write_text("22000\n")
    (h / "power1_average").write_text("8415000\n")
    (h / "freq1_input").write_text("600000000\n")

    proc = tmp_path / "proc"
    _worker(proc, 1001, "llama-server", "8101", 1, 1000, b"\0" * 4096)
    fd = proc / "1001/fdinfo"
    fd.mkdir()
    (fd / "7").write_text(
        "pos:\t0\ndrm-driver:\tamdgpu\ndrm-pdev:\t0000:bd:00.0\n"
        "drm-resident-vram:\t3356 KiB\ndrm-resident-gtt:\t19819536 KiB\n"
    )

    out = tmp_path / "out"
    env_file = tmp_path / "monitoring.env"
    env_file.write_text(
        f"MONITORING_METRICS_TEXTFILE_DIR={out}\nMONITORING_LOG_DIR={tmp_path}/log\n"
        f"MONITORING_ALERT_LOG_DIR={tmp_path}/a\nMONITORING_GPU_TEMP_STATE_DIR={tmp_path}/state\n"
    )
    subprocess.run(
        ["sh", str(SCRIPT)],
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "AIHOST_MONITORING_ENV": str(env_file),
            "AIHOST_HWMON_ROOT": str(hw),
            "AIHOST_PCI_ROOT": str(pci),
            "AIHOST_PROC_ROOT": str(proc),
        },
    )
    text = (out / "gpu.prom").read_text()
    types = validate_exposition(text)
    assert types["aihost_gpu_power_watts"] == "gauge"
    assert types["aihost_gpu_busy_percent"] == "gauge"
    assert 'aihost_gpu_info{gpu="0",bdf="0000:bd:00.0",driver="amdgpu"} 1' in text
    assert 'aihost_gpu_temperature_celsius{gpu="0",bdf="0000:bd:00.0",sensor="edge"} 22' in text
    assert 'aihost_gpu_power_watts{gpu="0",bdf="0000:bd:00.0"} 8.415' in text
    assert 'aihost_gpu_busy_percent{gpu="0",bdf="0000:bd:00.0"} 12' in text
    assert 'aihost_gpu_vram_total_bytes{gpu="0",bdf="0000:bd:00.0"} 65868955648' in text
    assert 'aihost_gpu_vram_used_bytes{gpu="0",bdf="0000:bd:00.0"} 20311793664' in text
    # 19819536 KiB → bytes
    assert 'aihost_llama_worker_vram_resident_bytes{port="8101",bdf="0000:bd:00.0"} 20295204864' in text


def test_gpu_vram_total_and_worker_resident_metrics(tmp_path):
    proc = tmp_path / "proc"
    hw, pci = tmp_path / "hwmon", tmp_path / "pci"
    _gpu(hw, pci, "hwmon3", "0000:51:00.0", {"pkg": 30000, "vram": 32000, "vram_ch_0": 31000}, 12_345_678, 3504771, 2400)
    _gpu(hw, pci, "hwmon4", "0000:93:00.0", {"pkg": 38000, "vram": 40000, "vram_ch_0": 36000}, 2_000_000, 1000, 1200)

    # BAR2 32 GiB aperture in /sys/bus/pci/devices/<bdf>/resource:
    bar2_line = "0x0000003800000000 0x0000003fffffffff 0x000000000014220c\n"
    (pci / "0000:51:00.0/resource").write_text(f"0x0 0x0 0x0\n{bar2_line}")
    (pci / "0000:93:00.0/resource").write_text(f"0x0 0x0 0x0\n{bar2_line}")

    _worker(proc, 1001, "llama-server", "8000", 5, 1000, b"\0" * 4096)
    _worker(proc, 1002, "llama-server", "8001", 8, 1000, b"\0" * 4096)

    # DRM fdinfo for worker 1 (port 8000 on GPU 0) and worker 2 (port 8001 on GPU 1):
    fd1 = proc / "1001/fdinfo"
    fd1.mkdir()
    (fd1 / "3").write_text("pos:\t0\ndrm-driver:\txe\ndrm-pdev:\t0000:51:00.0\ndrm-resident-vram0:\t23343984 KiB\n")

    fd2 = proc / "1002/fdinfo"
    fd2.mkdir()
    (fd2 / "3").write_text("pos:\t0\ndrm-driver:\txe\ndrm-pdev:\t0000:93:00.0\ndrm-resident-vram0:\t32922788 KiB\n")

    out = tmp_path / "out"
    env_file = tmp_path / "monitoring.env"
    env_file.write_text(f"MONITORING_METRICS_TEXTFILE_DIR={out}\nMONITORING_LOG_DIR={tmp_path}/log\nMONITORING_ALERT_LOG_DIR={tmp_path}/a\n"
                        f"MONITORING_GPU_TEMP_STATE_DIR={tmp_path}/state\n")

    subprocess.run(["sh", str(SCRIPT)], check=True, capture_output=True, text=True,
                   env={**os.environ, "AIHOST_MONITORING_ENV": str(env_file), "AIHOST_HWMON_ROOT": str(hw),
                        "AIHOST_PCI_ROOT": str(pci), "AIHOST_PROC_ROOT": str(proc)})
    text = (out / "gpu.prom").read_text()
    types = validate_exposition(text)
    assert types["aihost_gpu_vram_total_bytes"] == "gauge"
    assert types["aihost_gpu_vram_used_bytes"] == "gauge"
    assert types["aihost_llama_worker_vram_resident_bytes"] == "gauge"

    assert 'aihost_gpu_vram_total_bytes{gpu="0",bdf="0000:51:00.0"} 34359738368' in text
    assert 'aihost_gpu_vram_total_bytes{gpu="1",bdf="0000:93:00.0"} 34359738368' in text

    # 23343984 KiB = 23904239616 bytes
    assert 'aihost_llama_worker_vram_resident_bytes{port="8000",bdf="0000:51:00.0"} 23904239616' in text
    assert 'aihost_gpu_vram_used_bytes{gpu="0",bdf="0000:51:00.0"} 23904239616' in text

    # 32922788 KiB = 33712934912 bytes
    assert 'aihost_llama_worker_vram_resident_bytes{port="8001",bdf="0000:93:00.0"} 33712934912' in text
    assert 'aihost_gpu_vram_used_bytes{gpu="1",bdf="0000:93:00.0"} 33712934912' in text



def test_strata_drm_client_vram_is_aggregated_deduplicated_and_llama_worker_metric_stays_scoped(tmp_path):
    proc = tmp_path / "proc"
    hw, pci = tmp_path / "hwmon", tmp_path / "pci"
    _gpu(hw, pci, "hwmon3", "0000:51:00.0", {"pkg": 30000, "vram": 32000, "vram_ch_0": 31000}, 12, 1, 1)
    _gpu(hw, pci, "hwmon4", "0000:93:00.0", {"pkg": 38000, "vram": 40000, "vram_ch_0": 36000}, 12, 1, 1)
    bar2_line = "0x0000003800000000 0x0000003fffffffff 0x000000000014220c\n"
    (pci / "0000:51:00.0/resource").write_text(f"0x0 0x0 0x0\n{bar2_line}")
    (pci / "0000:93:00.0/resource").write_text(f"0x0 0x0 0x0\n{bar2_line}")

    _worker(proc, 1001, "llama-server", "8000", 1, 100, b"\0" * 4096)
    fd1 = proc / "1001/fdinfo"; fd1.mkdir()
    (fd1 / "3").write_text("drm-driver:\txe\ndrm-client-id:\t11\ndrm-pdev:\t0000:51:00.0\ndrm-resident-vram0:\t1000 KiB\n")

    # Strata engine process: comm is not llama-server, so it must still contribute to device VRAM,
    # while the llama-worker metric stays limited to llama-server processes. Duplicate fds and an
    # inherited fd from another PID share one DRM client-id and must be counted once.
    strata = proc / "2002"
    (strata / "fdinfo").mkdir(parents=True)
    (strata / "comm").write_text("strata\n")
    (strata / "cmdline").write_bytes(b"/opt/strata/strata.py\0--port\08001\0")
    (strata / "fdinfo/4").write_text(
        "drm-driver:\txe\ndrm-client-id:\t78\ndrm-pdev:\t0000:93:00.0\ndrm-resident-vram0:\t30020068 KiB\n")
    (strata / "fdinfo/5").write_text(
        "drm-driver:\txe\ndrm-client-id:\t78\ndrm-pdev:\t0000:93:00.0\ndrm-resident-vram0:\t100 KiB\n")
    inherited = proc / "2003"
    (inherited / "fdinfo").mkdir(parents=True)
    (inherited / "comm").write_text("python3\n")
    (inherited / "fdinfo/6").write_text(
        "drm-driver:\txe\ndrm-client-id:\t78\ndrm-pdev:\t0000:93:00.0\ndrm-resident-vram0:\t30020068 KiB\n")

    out = tmp_path / "out"
    env_file = tmp_path / "monitoring.env"
    env_file.write_text(f"MONITORING_METRICS_TEXTFILE_DIR={out}\nMONITORING_LOG_DIR={tmp_path}/log\n"
                        f"MONITORING_ALERT_LOG_DIR={tmp_path}/a\nMONITORING_GPU_TEMP_STATE_DIR={tmp_path}/state\n")
    subprocess.run(["sh", str(SCRIPT)], check=True, capture_output=True, text=True,
                   env={**os.environ, "AIHOST_MONITORING_ENV": str(env_file), "AIHOST_HWMON_ROOT": str(hw),
                        "AIHOST_PCI_ROOT": str(pci), "AIHOST_PROC_ROOT": str(proc)})
    text = (out / "gpu.prom").read_text()
    validate_exposition(text)
    assert 'aihost_gpu_vram_used_bytes{gpu="0",bdf="0000:51:00.0"} 1024000' in text
    # 30,020,068 KiB * 1024 = 30,740,549,632 bytes; duplicate client fds/processes are not summed.
    assert 'aihost_gpu_vram_used_bytes{gpu="1",bdf="0000:93:00.0"} 30740549632' in text
    assert 'aihost_llama_worker_vram_resident_bytes{port="8000",bdf="0000:51:00.0"} 1024000' in text
    assert 'port="8001"' not in text


@pytest.fixture(autouse=True)
def offline_metrics(tmp_path, monkeypatch):
    monkeypatch.setenv("AIHOST_PROC_ROOT", str(tmp_path / "empty-proc"))
    stub = tmp_path / "curl"
    stub.write_text("#!/bin/sh\nexit 22\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")


def collect(tmp_path, enabled=True):
    import yaml
    from jinja2 import Environment, StrictUndefined

    role = SCRIPT.parents[1]
    settings = yaml.safe_load((role / "defaults/main.yml").read_text())
    settings.update(monitoring_metrics_textfile_dir=tmp_path / "out", monitoring_log_dir=tmp_path / "log",
                    monitoring_alert_log_dir=tmp_path / "alerts", monitoring_gpu_temp_state_dir=tmp_path / "state",
                    monitoring_gpu_temp_alert_enabled=enabled)
    template = Environment(undefined=StrictUndefined).from_string((role / "templates/monitoring.env.j2").read_text())
    config = tmp_path / "monitoring.env"
    config.write_text(template.render(**settings))
    env = dict(os.environ, AIHOST_MONITORING_ENV=str(config), AIHOST_HWMON_ROOT=str(tmp_path / "hwmon"),
               AIHOST_PCI_ROOT=str(tmp_path / "pci"))
    subprocess.run(["sh", str(SCRIPT)], check=True, env=env, capture_output=True, timeout=10)
    text = (tmp_path / "out/gpu.prom").read_text()
    validate_exposition(text)
    return text


def test_sensor_loss_preserves_critical_until_real_recovery(tmp_path):
    state = tmp_path / "state/gpu-temp.state"
    state.parent.mkdir()
    state.write_text("critical\n")
    missing = collect(tmp_path)
    assert state.read_text().strip() == "critical"
    assert "aihost_gpu_thermal_severity 2" in missing
    assert "aihost_gpu_temperature_available 0" in missing
    log = tmp_path / "alerts/alerts.log"
    assert not log.exists()
    _gpu(tmp_path / "hwmon", tmp_path / "pci", "hwmon1", "0000:51:00.0", {"pkg": 30000}, 1, 1, 1)
    assert "aihost_gpu_temperature_available 1" in collect(tmp_path)
    assert state.read_text().strip() == "ok"
    assert log.read_text().count("state=recovered") == 1


def test_disabled_notifications_preserve_temperature_metrics(tmp_path):
    _gpu(tmp_path / "hwmon", tmp_path / "pci", "hwmon1", "0000:51:00.0", {"pkg": 80000}, 1, 1, 1)
    assert "aihost_gpu_thermal_severity 1" in collect(tmp_path, enabled=False)
    log = tmp_path / "alerts/alerts.log"
    assert not log.exists()
    collect(tmp_path)
    assert "state=warning" in log.read_text()


def test_failed_gateway_scrape_replaces_old_samples(tmp_path):
    stub = tmp_path / "curl"
    sample = "aihost_gateway_metrics_scrape_success_total 42"
    stub.write_text(f"#!/bin/sh\necho '{sample}'\n")
    collect(tmp_path)
    path = tmp_path / "out/gateway.prom"
    assert sample in path.read_text()
    for command in ("echo partial; exit 22", "exit 0", "echo unavailable", "echo aihost_bad",
                    "echo aihost_valid 1; echo aihost_bad invalid",
                    "echo aihost_gateway_metrics_scrape_success 0",
                    "echo aihost_valid 1; echo '# TYPE aihost_gateway_metrics_scrape_success gauge'",
                    "echo aihost_valid 1; echo '# HELP aihost_gateway_metrics_scrape_success stale'"):
        stub.write_text(f"#!/bin/sh\n{command}\n")
        collect(tmp_path)
        failed = path.read_text()
        assert sample not in failed and "partial" not in failed
        assert "aihost_gateway_metrics_scrape_success 0" in failed
        assert "aihost_gateway_metrics_scrape_success 1" not in failed
        validate_exposition(failed)
    stub.write_text(f"#!/bin/sh\necho '{sample}'\n")
    collect(tmp_path)
    assert "aihost_gateway_metrics_scrape_success 1" in path.read_text()


@pytest.mark.parametrize("temperature,expected", [(90000, "2"), (30000, None)])
def test_sensor_loss_after_muted_measurement(tmp_path, temperature, expected):
    state = tmp_path / "state/gpu-temp.state"
    state.parent.mkdir()
    state.write_text("critical\n" if expected is None else "ok\n")
    hwmon = tmp_path / "hwmon"
    _gpu(hwmon, tmp_path / "pci", "hwmon1", "0000:51:00.0", {"pkg": temperature}, 1, 1, 1)
    collect(tmp_path, enabled=False)
    hwmon.rename(tmp_path / "offline")
    missing = collect(tmp_path)
    assert "aihost_gpu_temperature_available 0" in missing
    samples = [line for line in missing.splitlines() if line.startswith("aihost_gpu_thermal_severity ")]
    assert samples == ([] if expected is None else [f"aihost_gpu_thermal_severity {expected}"])
    assert not (tmp_path / "alerts/alerts.log").exists()


def test_invalid_gpu_limit_uses_configured_thresholds(tmp_path):
    hwmon = tmp_path / "hwmon"
    _gpu(hwmon, tmp_path / "pci", "hwmon1", "0000:51:00.0", {"pkg": 90000}, 1, 1, 1)
    (hwmon / "hwmon1/temp1_crit").write_text("unavailable\n")
    text = collect(tmp_path)
    assert "aihost_gpu_thermal_severity 2" in text
    assert "aihost_gpu_temperature_limit_celsius{" not in text
    assert "state=critical" in (tmp_path / "alerts/alerts.log").read_text()


def test_gateway_only_mode_is_lightweight_and_emits_fresh_timestamp(tmp_path):
    out = tmp_path / "metrics"
    env_file = tmp_path / "monitoring.env"
    env_file.write_text(
        f"MONITORING_METRICS_TEXTFILE_DIR={out}\nMONITORING_LOG_DIR={tmp_path}/log\n"
        f"MONITORING_ALERT_LOG_DIR={tmp_path}/alerts\nMONITORING_GPU_TEMP_STATE_DIR={tmp_path}/state\n"
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    mock = bin_dir / "curl"
    mock.write_text(
        '#!/bin/sh\n'
        'case "$*" in\n'
        '  *127.0.0.1:8010/metrics*)\n'
        '    printf "# HELP aihost_worker_health_status Worker health.\\n# TYPE aihost_worker_health_status gauge\\naihost_worker_health_status{worker_id=\\"w1\\"} 1\\n" ;;\n'
        '  *) exit 22 ;;\n'
        'esac\n'
    )
    mock.chmod(0o755)
    # Deliberately point the hardware roots at paths that do not exist: gateway-only must not scan them.
    empty = tmp_path / "missing-hw"
    subprocess.run(
        ["sh", str(SCRIPT), "gateway"], check=True, capture_output=True, text=True,
        env={**os.environ, "AIHOST_MONITORING_ENV": str(env_file), "AIHOST_HWMON_ROOT": str(empty),
             "AIHOST_PCI_ROOT": str(empty), "AIHOST_PROC_ROOT": str(empty),
             "PATH": f"{bin_dir}:{os.environ['PATH']}"},
    )
    assert not (out / "gpu.prom").exists()
    gateway = (out / "gateway.prom").read_text()
    validate_exposition(gateway)
    assert "aihost_gateway_metrics_scrape_success 1" in gateway
    assert "aihost_gateway_metrics_last_success_timestamp_seconds " in gateway
    assert 'aihost_worker_health_status{worker_id="w1"} 1' in gateway
    bad = subprocess.run(
        ["sh", str(SCRIPT), "unsupported"], capture_output=True, text=True,
        env={**os.environ, "AIHOST_MONITORING_ENV": str(env_file)},
    )
    assert bad.returncode == 2
