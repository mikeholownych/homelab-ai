"""Read-only GPU probe embedded in the binary and run on the monitored host."""
import concurrent.futures
import json
import subprocess
import sys
import time
from pathlib import Path


def read(path: Path) -> int:
    return int(path.read_text().strip())


def limits(device: Path) -> dict:
    def sensor(name: str, scale: int) -> float | None:
        try:
            return read(next(device.glob(f"hwmon/hwmon*/{name}"))) / scale
        except (OSError, ValueError, StopIteration):
            return None

    # Xe sensor numbering is sparse. Select the sensor closest to its own limit.
    values = {"power_cap_w": sensor("power1_cap", 1000000)}
    hottest = None
    for path in sorted(device.glob("hwmon/hwmon*/temp*_input")):
        base = path.name.removesuffix("_input")
        temp = sensor(path.name, 1000)
        if temp is None:
            continue
        limit = sensor(base + "_max", 1000) or sensor(base + "_crit", 1000)
        ratio = temp / limit if limit and limit > 0 else -1
        if hottest is None or (ratio, temp) > hottest:
            hottest = (ratio, temp)
            values.update(temp_c=temp, temp_limit_c=limit)
    return {k: v for k, v in values.items() if v is not None}


def slot_counts() -> list[dict] | None:
    # Keep credentials and request content on the worker. Do not follow redirects.
    try:
        path = Path("/etc/local-ai/llama/minicpm5-gpu0/worker-api-key")
        try:
            key = path.read_text().strip()
        except PermissionError:
            key = subprocess.check_output(["sudo", "-n", "cat", str(path)],
                                          timeout=.25, text=True).strip()
        if not key or any(c.isspace() for c in key):
            return None
        # Match the role's gateway-identity loopback probe. Pass the header on stdin.
        response = subprocess.check_output(
            ["sudo", "-n", "-u", "aihost-gateway", "--", "/usr/bin/curl", "-q",
             "--noproxy", "*", "-fsS", "--max-time", "0.6", "--max-filesize", "4000000",
             "-H", "@-", "http://127.0.0.1:8002/slots"],
            input=("Authorization: Bearer " + key + "\n").encode(), timeout=.8,
            stderr=subprocess.DEVNULL)
        rows = []
        for idx, slot in enumerate(json.loads(response)):
            nxt = slot.get("next_token") or {}
            if isinstance(nxt, list):
                nxt = nxt[0]
            capacity = int(slot["n_ctx"])
            used = int(slot.get("n_prompt_tokens", 0)) + int(nxt.get("n_decoded", 0))
            if capacity <= 0 or used < 0:
                return None
            rows.append(dict(id=int(slot.get("id", idx)), used_tokens=used,
                             capacity=capacity, fill_ratio=used / capacity))
        return rows
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError,
            subprocess.SubprocessError):
        return None


def intel(index: int) -> dict:
    # Match by PCI address because DRM card numbering can change across boots.
    idle = Path("/sys/bus/pci/devices")
    counters = list(idle.glob("*/tile0/gt0/gtidle/idle_residency_ms"))
    before = {p: read(p) for p in counters}
    start = time.monotonic()
    stats = json.loads(subprocess.check_output(
        ["xpu-smi", "stats", "-d", str(index), "-j"], timeout=1))
    path = idle / stats["pci_bdf"] / "tile0/gt0/gtidle/idle_residency_ms"
    delta = read(path) - before[path]
    elapsed = (time.monotonic() - start) * 1000
    if elapsed >= 50 and delta >= 0:
        stats["busy"] = max(0, min(100, 100 * (1 - delta / elapsed)))
    stats.update(limits(idle / stats["pci_bdf"]))
    return stats


def loom_cap_bytes() -> int | None:
    """Read the live Loom retained-memory ceiling from its /v1/status endpoint."""
    try:
        response = subprocess.check_output(
            ["curl", "-q", "--noproxy", "*", "-fsS", "--max-time", "0.8",
             "http://127.0.0.1:18080/v1/status"],
            timeout=1.0, stderr=subprocess.DEVNULL)
        document = json.loads(response)
        pools = ((document.get("server") or {}).get("resources") or {}).get("pools") or []
        for pool in pools:
            retained = ((pool or {}).get("memory") or {}).get("retained") or {}
            limit = retained.get("limit_bytes")
            if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
                return limit
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        pass
    return None


def amd() -> dict:
    device = next(Path("/sys/class/drm").glob("card*/device/mem_info_gtt_total")).parent
    power = next(device.glob("hwmon/hwmon*/power1_average"), None)
    if power is None:
        power = next(device.glob("hwmon/hwmon*/power1_input"), None)
    row = dict(used=read(device / "mem_info_gtt_used"),
               total=read(device / "mem_info_gtt_total"),
               busy=read(device / "gpu_busy_percent"),
               watts=read(power) / 1e6 if power else None, **limits(device))
    cap = loom_cap_bytes()
    if cap is not None:
        row["loom_cap_bytes"] = cap
    return row


if sys.argv[1] == "amd":
    print(json.dumps([amd()]))
else:
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        slots = pool.submit(slot_counts) if sys.argv[2:] == ["slots"] else None
        cards = list(pool.map(intel, (0, 1)))
        if slots:
            cards[0]["slots"] = slots.result()
        print(json.dumps(cards))
