"""Black-box tests for the Rust binary. No production sockets or credentials."""
import json
import os
import secrets
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "vllm-top/target/debug/vllm-top"
WORKER_A = "worker-a"
WORKER_B = "worker-b"
WORKER_C = "worker-c"
PEER_C = "worker-c-peer"
GIB = 1 << 30


@pytest.fixture(scope="module", autouse=True)
def build():
    subprocess.run(["cargo", "build", "--locked", "--manifest-path",
                    ROOT / "vllm-top/Cargo.toml"], check=True)


def worker_entry(pool, engine, model, public, endpoint, stats, *, slots=1, ctx=65536,
                 breaker="closed", status="healthy", healthy=True):
    return {
        "status": status,
        "healthy": healthy,
        "pool": pool,
        "engine": engine,
        "model_id": model,
        "public_model_id": public,
        "endpoint": endpoint,
        "role": "production",
        "valid_until": "2027-01-01T00:00:00+00:00",
        "capacity": {"ctx_per_slot": ctx, "slots_total": slots, "concurrency_limit": slots},
        "drain": {"state": "active", "since": None, "inflight": 0},
        "circuit_breaker": breaker,
        "engine_stats": stats,
    }


@pytest.fixture
def fleet(tmp_path, monkeypatch):
    key, cert, token = [tmp_path / name for name in ("key", "ca", "token")]
    token.write_text(secrets.token_hex())
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
                    "ec_paramgen_curve:P-256", "-nodes", "-keyout", key, "-out", cert,
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-addext", "basicConstraints=critical,CA:FALSE"],
                   check=True, stderr=subprocess.DEVNULL)
    ssh = tmp_path / "ssh"
    ssh.write_text("""#!/bin/sh
case "$*" in
 *host-a.example*) echo '[{"gpu":0,"device":"GPU A","used_bytes":2147483648,"total_bytes":34359738368,"busy_percent":35,"power_w":41,"temp_c":50,"temp_limit_c":80,"power_cap_w":40},{"gpu":1,"device":"GPU A","used_bytes":4294967296,"total_bytes":34359738368,"busy_percent":20,"power_w":50,"power_cap_w":60}]';;
 *) echo '[{"gpu":0,"device":"GPU B","used_bytes":1073741824,"total_bytes":65868951552,"busy_percent":0,"power_w":18}]';;
esac
""")
    ssh.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    servers = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.headers.get("Authorization") != "Bearer " + token.read_text():
                self.send_error(403)
                return
            self.server.actions.append(self.path)
            wid = self.path.split("/")[3]
            body = json.dumps({"worker_id": wid, "status": "drained"}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Authorization") != "Bearer " + token.read_text():
                self.send_error(403)
                return
            if self.server.slow:
                time.sleep(5)
                return
            if self.path == "/metrics":
                body = getattr(self.server, "base_metrics", b"")
                body += getattr(self.server, "extra_metrics", b"")
            elif self.path == "/aiops/incidents":
                body = json.dumps({"incidents": [{"status": "active"}, {"status": "resolved"}]}).encode()
            elif self.path == "/health?strict=true":
                body = json.dumps({"status": "healthy", "ready": True, "workers": self.server.workers,
                                   "scheduler": {"active_work": 2, "queued_work": 3}}).encode()
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    for _ in range(2):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.workers = {}
        server.actions = []
        server.slow = False
        server.extra_metrics = b""
        server.base_metrics = b""
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()

    servers[0].workers = {
        WORKER_A: worker_entry("pool-a", "engine-a", "model-a", "engineering/test-a",
                               "http://127.0.0.1:8002",
                               {"requests_running": 0, "requests_waiting": 0,
                                "kv_cache_usage": .25, "prompt_tokens_total": 75,
                                "prompt_tokens_cached_total": 25,
                                "generation_tokens_total": 0, "generation_seconds_total": 0,
                                "requests_completed_total": 0}, slots=1, breaker="open"),
        WORKER_B: worker_entry("pool-b", "engine-b", "model-b", "engineering/test-b",
                               "http://127.0.0.1:8001",
                               {"requests_running": 1, "requests_waiting": 0,
                                "kv_cache_usage": .1, "prompt_tokens_total": 10,
                                "prompt_tokens_cached_total": 0,
                                "generation_tokens_total": 5, "generation_seconds_total": 1,
                                "requests_completed_total": 1}, slots=1),
        PEER_C: worker_entry("pool-c", "engine-c", "model-c", "engineering/test-c",
                             "https://host-b.example:8443", {}, slots=1),
    }
    servers[1].workers = {
        WORKER_C: worker_entry("pool-c", "engine-c", "model-c", "engineering/test-c",
                               "http://127.0.0.1:18080",
                               {"requests_running": 0, "requests_waiting": 0,
                                "pool_capacity_tokens": 100, "pool_resident_tokens": 42,
                                "provider_prompt_tokens_total": 100,
                                "prompt_tokens_cached_total": 45,
                                "generation_tokens_total": 50,
                                "generation_seconds_total": 1,
                                "requests_completed_total": 1}, slots=1, ctx=8192),
    }
    servers[0].base_metrics = (
        f'aihost_worker_info{{worker_id="{WORKER_A}",pool="pool-a",engine="engine-a",model="model-a",gpu="0"}} 1\n'
        f'aihost_worker_info{{worker_id="{WORKER_B}",pool="pool-b",engine="engine-b",model="model-b",gpu="1"}} 1\n'
        f'aihost_worker_info{{worker_id="{PEER_C}",pool="pool-c",engine="engine-c",model="model-c",gpu="host-b/integrated-gpu-0"}} 1\n'
        'aihost_auto_route_selections_total{model="model-a",reason="fast"} 7\n'
        'aihost_max_tokens_clamped_total 3\n'
        'aihost_ttft_seconds_bucket{model="engineering/test-a",le="60"} 20\n'
        'aihost_ttft_seconds_bucket{model="engineering/test-a",le="+Inf"} 20\n'
    ).encode()
    servers[1].base_metrics = (
        f'aihost_worker_info{{worker_id="{WORKER_C}",pool="pool-c",engine="engine-c",model="model-c",gpu="integrated-gpu-0"}} 1\n'
        'aihost_ttft_seconds_bucket{model="engineering/test-c",le="2"} 10\n'
        'aihost_ttft_seconds_bucket{model="engineering/test-c",le="+Inf"} 10\n'
    ).encode()

    config = tmp_path / "fleet.toml"
    config.write_text(
        'poll_ms = 2000\nhistory = 240\n\n'
        '[[hosts]]\nname = "host-a"\naddress = "host-a.example:8443"\n\n'
        '[[hosts]]\nname = "host-b"\naddress = "host-b.example:8443"\n'
    )
    args = [
        BIN, "--cluster", "--config", str(config),
        "--url", f"https://127.0.0.1:{servers[0].server_port}",
        "--url", f"https://127.0.0.1:{servers[1].server_port}",
        "--ca-cert", str(cert), "--token-file", str(token),
    ]

    def run():
        result = subprocess.run([*args, "--once", "--json"], text=True,
                                capture_output=True, timeout=6, check=True)
        assert token.read_text() not in result.stdout + result.stderr
        return json.loads(result.stdout)

    run.args = args
    yield servers, run, cert
    for server in servers:
        server.shutdown()
        server.server_close()


def test_cluster_discovers_workers_dynamically(fleet):
    _, run, _ = fleet
    data = run()
    repeat = run()
    for snapshot in (data, repeat):
        for host in snapshot["aiops"]:
            assert host.pop("http_rtt_ms") >= 0
    assert data == repeat
    assert data["errors"] == []
    workers = data["workers"]
    assert [w["id"] for w in workers] == [WORKER_A, WORKER_B, WORKER_C]
    assert [w["host"] for w in workers] == ["host-a", "host-a", "host-b"]
    assert [w["gpu"] for w in workers] == [0, 1, 0]
    assert [w["gpu_assignment"] for w in workers] == ["0", "1", "integrated-gpu-0"]
    assert all(w["status"] == "healthy" and w["healthy"] is True for w in workers)
    a, b, c = workers
    assert (a["slots"], a["context_per_slot"], a["kv_cache_usage"]) == (1, 65536, .25)
    assert (a["pool"], a["engine"], a["model_id"]) == ("pool-a", "engine-a", "model-a")
    assert data["routing"][0]["selections"] == [{"model": "model-a", "reason": "fast", "count": 7}]
    assert data["routing"][0]["max_tokens_clamped_total"] == 3
    assert data["aiops"][0]["active_incidents"] == 1
    assert data["aiops"][0]["open_breakers"] == 1
    assert a["ttft_lifetime_p95_s"] == 57
    assert all(w["stalled"] is False for w in workers)
    assert b["gpu"] == 1
    assert c["pool_resident_tokens"] == 42 and c["kv_cache_usage"] is None
    assert c["ttft_lifetime_p95_s"] == 1.9
    arc0, arc1, halo = data["gpus"]
    assert (arc0["used_bytes"], arc0["power_w"], arc0["busy_percent"]) == (2 * GIB, 41, 35)
    assert arc0["power_warning"] is True and arc1["power_warning"] is False
    assert halo["total_bytes"] == 65868951552 and halo["used_bytes"] == GIB


def test_live_health_changes_update_workers_without_config(fleet):
    servers, run, _ = fleet
    servers[0].workers["worker-d"] = worker_entry(
        "pool-d", "engine-d", "model-d", "engineering/test-d", "http://127.0.0.1:8009",
        {"requests_running": 0, "requests_waiting": 0, "kv_cache_usage": 0.0,
         "prompt_tokens_total": 1, "prompt_tokens_cached_total": 0,
         "generation_tokens_total": 0, "generation_seconds_total": 0,
         "requests_completed_total": 0})
    ids = [w["id"] for w in run()["workers"]]
    assert "worker-d" in ids
    del servers[0].workers["worker-d"]
    servers[0].workers[WORKER_B]["status"] = "stopped"
    servers[0].workers[WORKER_B]["expected_state"] = "stopped"
    ids = [w["id"] for w in run()["workers"]]
    assert "worker-d" not in ids and WORKER_B not in ids


def test_partial_timeout(fleet):
    servers, run, _ = fleet
    servers[0].slow = True
    start = time.monotonic()
    data = run()
    assert time.monotonic() - start < 5.9
    assert [w["id"] for w in data["workers"]] == [WORKER_C]
    assert "host-a" in data["errors"][0]


def test_invalid_ca_fails_closed(fleet):
    _, run, cert = fleet
    cert.write_text("invalid")
    data = run()
    assert not data["workers"] and len(data["errors"]) == 2


def test_endpoint_only_config_rejects_static_workers(tmp_path):
    config = tmp_path / "fleet.toml"
    config.write_text(
        '[[hosts]]\nname = "host-a"\naddress = "gateway-a.example:8443"\n'
        '[[hosts.workers]]\nid = "worker-a"\nname = "model-x"\ngpu = 0\n'
    )
    result = subprocess.run([BIN, "--cluster", "--config", str(config), "--once", "--json"],
                            text=True, capture_output=True, timeout=5)
    assert result.returncode != 0
    assert "workers" in result.stderr


def test_direct_collectors(tmp_path, monkeypatch):
    monkeypatch.delenv("VLLM_API_KEY", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    responses = {
        "/engine-a/metrics": "llamacpp:requests_processing 1\n",
        "/engine-a/v1/models": json.dumps({"data": [{"id": "model-x"}]}),
        "/engine-a/slots": json.dumps([{"n_ctx": 65536, "n_prompt_tokens": 32768},
                                       {"n_ctx": 65536}]),
        "/engine-b/metrics": (
            'loom_serve_model_observation{field="pool_capacity",unit="tokens"} 400\n'
            'loom_serve_model_observation{field="pool_resident",unit="tokens"} 100\n'
        ),
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(responses[self.path].encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            data = json.loads(subprocess.check_output(
                [BIN, "--once", "--json", "--url", base + "/engine-a", "--url", base + "/engine-b"],
                timeout=4))
        finally:
            server.shutdown()
    assert not data["errors"]
    first, second = data["workers"]
    assert first["kv_cache_usage"] == .25
    assert (second["pool_capacity_tokens"], second["pool_resident_tokens"]) == (400, 100)
    assert second["kv_cache_usage"] is None


def test_gpu_probe_auto_detects_intel_and_amd(monkeypatch, tmp_path, capsys):
    import runpy
    import sys

    script = ROOT / "vllm-top/src/fleet_gpu.py"
    monkeypatch.chdir(tmp_path)
    real_path = Path

    def sysfs(path):
        return real_path(str(path).lstrip("/"))

    for i in range(2):
        idle = sysfs(f"/sys/bus/pci/devices/bdf{i}/tile0/gt0/gtidle/idle_residency_ms")
        idle.parent.mkdir(parents=True)
        idle.write_text("100")
        resource = sysfs(f"/sys/bus/pci/devices/bdf{i}/resource")
        resource.write_text("0x0000000000000000 0x00000007ffffffff 0x0\n")
        sensors = sysfs(f"/sys/bus/pci/devices/bdf{i}/hwmon/hwmon4")
        sensors.mkdir(parents=True)
        (sensors / "temp2_input").write_text("76000")
        (sensors / "temp2_max").write_text("80000")
        (sensors / "temp10_input").write_text("80000")
        (sensors / "temp10_crit").write_text("100000")

    def stats(args, timeout):
        if args[:2] == ["xpu-smi", "discovery"]:
            return json.dumps({"device_list": [
                {"device_id": 0, "device_name": "GPU A", "device_type": "GPU", "pci_bdf_address": "bdf0"},
                {"device_id": 1, "device_name": "GPU A", "device_type": "GPU", "pci_bdf_address": "bdf1"},
            ]})
        if args[:2] == ["xpu-smi", "stats"]:
            time.sleep(.07)
            idx = int(args[3])
            return json.dumps({"device_index": idx, "pci_bdf": f"bdf{idx}",
                               "memory": {"used_mib": {"tile_0": {"current": 1024 * (idx + 1)}}},
                               "power": {"gpu_power_w": {"tile_0": {"current": 40 + idx}}}})
        raise OSError("unexpected command")

    monkeypatch.setattr(subprocess, "check_output", stats)
    monkeypatch.setattr(sys, "argv", [str(script)])
    monkeypatch.setattr("pathlib.Path", sysfs)
    runpy.run_path(str(script), run_name="__main__")
    cards = json.loads(capsys.readouterr().out)
    assert [g["gpu"] for g in cards] == [0, 1]
    assert [g["used_bytes"] for g in cards] == [1024 * 1048576, 2048 * 1048576]
    assert [g["total_bytes"] for g in cards] == [32 * GIB, 32 * GIB]
    assert [g["busy"] if "busy" in g else g["busy_percent"] for g in cards] == [100, 100]
    assert (cards[0]["temp_c"], cards[0]["temp_limit_c"]) == (76, 80)

    def amd_stats(args, timeout):
        if args[:2] == ["xpu-smi", "discovery"]:
            return json.dumps({"device_list": []})
        raise OSError("unexpected command")

    device = sysfs("/sys/class/drm/card1/device")
    (device / "hwmon/hwmon0").mkdir(parents=True)
    (device / "mem_info_gtt_total").write_text("65868951552")
    (device / "mem_info_gtt_used").write_text("1048576")
    (device / "gpu_busy_percent").write_text("17")
    (device / "hwmon/hwmon0/power1_input").write_text("18000000")
    monkeypatch.setattr(subprocess, "check_output", amd_stats)
    runpy.run_path(str(script), run_name="__main__")
    assert json.loads(capsys.readouterr().out) == [
        {"gpu": 0, "device": "GPU", "used_bytes": 1048576, "total_bytes": 65868951552,
         "busy_percent": 17, "power_w": 18}]


def test_cluster_terminal_confirmation(fleet):
    import pty
    import select
    import termios

    servers, run, _ = fleet
    master, slave = pty.openpty()
    termios.tcsetwinsize(slave, (35, 130))

    def expect(label):
        end = time.monotonic() + 4
        buf = b""
        while time.monotonic() < end:
            if select.select([master], [], [], .1)[0]:
                buf += os.read(master, 16384)
                if label in buf:
                    return
        pytest.fail(f"terminal did not render {label!r}")

    proc = subprocess.Popen([*run.args, "--poll-ms", "10000"],
                            stdin=slave, stdout=slave, stderr=slave)
    try:
        expect(b"requests")
        os.write(master, b"d")
        expect(b"Confirm action?")
        assert not servers[0].actions
        os.write(master, b"n")
        expect(b"requests")
        assert not servers[0].actions
        os.write(master, b"u")
        expect(b"Confirm action?")
        os.write(master, b"n")
        expect(b"requests")
        os.write(master, b"d")
        expect(b"Confirm action?")
        os.write(master, b"y")
        expect(b"Esc/R close")
        assert servers[0].actions == [f"/admin/workers/{WORKER_A}/drain"]
        assert not servers[1].actions
        os.write(master, b"q")
        assert proc.wait(timeout=3) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(slave)
        os.close(master)


def test_record_and_offline_replay(fleet, tmp_path):
    servers, run, _ = fleet
    path = tmp_path / "record.jsonl"
    frame = json.loads(subprocess.check_output(
        [*run.args, "--once", "--json", "--record", path], timeout=4))
    assert frame == json.loads(path.read_text())
    assert path.stat().st_mode & 0o777 == 0o600
    for server in servers:
        server.shutdown()
    for theme in ("default", "high-contrast", "mono"):
        result = subprocess.check_output(
            [BIN, "--replay", path, "--once", "--json", "--theme", theme], timeout=2)
        assert json.loads(result) == frame
    text = subprocess.check_output([BIN, "--replay", path, "--once"], text=True, timeout=2)
    assert "Cache 25.0%" in text
    assert "POWER" in text


def test_offline_hotkeys_and_snapshot(tmp_path):
    import pty
    import re
    import select
    import termios

    frame = {"workers": [{"id": "one", "name": "FIRST"}, {"id": "two", "name": "SECOND"}],
             "gpus": [], "errors": [], "routing": [], "aiops": []}
    recording = tmp_path / "offline.jsonl"
    recording.write_text(json.dumps(frame) + "\n" + json.dumps(frame) + "\n")
    master, slave = pty.openpty()
    termios.tcsetwinsize(slave, (24, 88))

    def read_until(pattern):
        end = time.monotonic() + 3
        buf = b""
        while time.monotonic() < end:
            if select.select([master], [], [], .1)[0]:
                buf += os.read(master, 16384)
                match = re.search(pattern, buf)
                if match:
                    return match.group()
        pytest.fail("offline terminal output missing")

    proc = subprocess.Popen([BIN, "--replay", recording, "--poll-ms", "10000", "--theme", "mono"],
                            stdin=slave, stdout=slave, stderr=slave)
    try:
        read_until(b"SECOND")
        os.write(master, b"2")
        read_until("◆".encode())
        os.write(master, b" ")
        read_until(b"FROZEN")
        os.write(master, b"s")
        path = Path(read_until(rb"/tmp/vllm-top-snapshot-\d+\.json").decode())
        try:
            assert json.loads(path.read_text()) == frame
            assert path.stat().st_mode & 0o777 == 0o600
        finally:
            path.unlink()
        os.write(master, b"q")
        assert proc.wait(timeout=3) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(slave)
        os.close(master)


def test_managed_fleet_default_and_staleness(tmp_path):
    path = tmp_path / ".config/vllm-top/fleet.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"workers": [{"id": WORKER_A}]}))
    env = dict(os.environ, HOME=str(tmp_path))
    def run(*args):
        return subprocess.check_output([BIN, *args], env=env, text=True, timeout=4)
    assert "v1.4.0" in run("--once")
    assert json.loads(run("--once", "--json"))["workers"][0]["id"] == WORKER_A
    os.utime(path, (1, 1))
    stale = json.loads(run("--cluster", "--once", "--json"))
    assert not stale["workers"] and "STALE" in stale["errors"][0]
    assert "CLUSTER" not in run("--demo", "--url", "http://127.0.0.1:1")


def test_decode_timing_routes_and_gpu_warnings(fleet):
    servers, run, _ = fleet
    servers[0].extra_metrics = (
        f'aihost_inference_inter_token_latency_seconds_sum{{worker_id="{WORKER_B}"}} 0.25\n'
        f'aihost_inference_inter_token_latency_seconds_count{{worker_id="{WORKER_B}"}} 20\n'
    ).encode()
    data = run()
    assert data["workers"][1]["decode_avg_tok_s"] == 80
    assert data["routing"][0]["other"] == 7
    assert data["gpus"][0]["power_warning"] is True
    assert data["workers"][0]["ttft_p95_s"] is None


def test_live_itl_delta_and_idle_spark(fleet, tmp_path):
    import pty
    import select
    import termios

    servers, run, _ = fleet
    recording = tmp_path / "turn.jsonl"
    master, slave = pty.openpty()
    termios.tcsetwinsize(slave, (35, 130))

    def counters(n, seconds):
        servers[0].extra_metrics = (
            f'aihost_inference_inter_token_latency_seconds_count{{worker_id="{WORKER_B}"}} {n}\n'
            f'aihost_inference_inter_token_latency_seconds_sum{{worker_id="{WORKER_B}"}} {seconds}\n'
        ).encode()

    counters(100, 4)
    proc = subprocess.Popen([*run.args, "--poll-ms", "300", "--record", recording],
                            stdin=slave, stdout=slave, stderr=slave)
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if select.select([master], [], [], .05)[0]:
                os.read(master, 16384)
            if recording.exists() and recording.read_bytes().count(b"\n"):
                counters(120, 4.25)
                if recording.read_bytes().count(b"\n") >= 3:
                    break
        os.write(master, b"q")
        assert proc.wait(timeout=3) == 0
        frames = [json.loads(line) for line in recording.read_text().splitlines()]
        assert len(frames) >= 3
        assert frames[-1]["workers"][1]["last_decode_tok_s"] == 80
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(slave)
        os.close(master)

    idle = tmp_path / "idle.json"
    idle.write_text(json.dumps({"workers": [{"id": WORKER_B, "decode_tok_s": 0}]}))
    text = subprocess.check_output([BIN, "--replay", idle, "--once"], text=True, timeout=3)
    assert "Decode tok/s" in text and "▁" not in text
