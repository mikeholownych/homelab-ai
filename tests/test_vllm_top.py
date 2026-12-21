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
MINI = "b0-live-ornith15-gpu0"
DEEP = "b0-live-strata-deep-worker"
LOOM = "ms-s1-hrx-loom-qwen4"


@pytest.fixture(scope="module", autouse=True)
def build():
    subprocess.run(["cargo", "build", "--locked", "--manifest-path",
                    ROOT / "vllm-top/Cargo.toml"], check=True)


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
 *10.0.8.5*) echo '[{"memory":{"used_mib":{"tile_0":{"current":2048}}},"power":{"gpu_power_w":{"tile_0":{"current":41}}},"busy":35,"power_cap_w":42,"slots":[{"id":0,"used_tokens":32768,"capacity":65536},{"id":1,"used_tokens":0,"capacity":65536}]},{"memory":{"used_mib":{"tile_0":{"current":4096}}},"power":{"gpu_power_w":{"tile_0":{"current":50}}},"busy":20}]';;
 *) echo '[{"used":1073741824,"total":65868951552,"busy":0,"watts":18,"loom_cap_bytes":59055800320}]';;
esac
""")
    ssh.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    servers = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.headers.get("Authorization") != "Bearer " + token.read_text():
                self.send_error(403)
                return
            self.server.actions.append(self.path)
            body = json.dumps({"worker_id": MINI, "status": "drained"}).encode()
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
                body = (
                    b'aihost_auto_route_selections_total{model="mini",reason="fast"} 7\n'
                    b'aihost_max_tokens_clamped_total 3\n'
                    b'aihost_ttft_seconds_bucket{model="mini",le="60"} 20\n'
                    b'aihost_ttft_seconds_bucket{model="mini",le="+Inf"} 20\n'
                )
                body += getattr(self.server, "extra_metrics", b"")
            elif self.path == "/aiops/incidents":
                body = json.dumps({"incidents": [{"status": "active"}, {"status": "resolved"}]}).encode()
            elif self.path == "/health?strict=true":
                body = json.dumps({"workers": self.server.workers, "scheduler": {"active_work": 2, "queued_work": 3}}).encode()
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    args = [BIN, "--cluster", "--ca-cert", cert, "--token-file", token]
    for workers in ({MINI: {"kv_cache_usage": .25, "prompt_tokens_total": 75, "prompt_tokens_cached_total": 25}, DEEP: {"requests_running": 1},
                     LOOM + "-peer": {}},
                    {LOOM: {"pool_capacity_tokens": 100, "pool_resident_tokens": 42}}):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.workers = {k: {"healthy": True, "engine_stats": v, "model_id": "mini",
                              "drain": {"state": "active"}, "circuit_breaker": "open" if k == MINI else "closed"} for k, v in workers.items()}
        server.actions = []
        server.slow = False
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        args.extend(["--url", f"https://127.0.0.1:{server.server_port}"])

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


def test_cluster(fleet):
    _, run, _ = fleet
    data = run()
    repeat = run()
    for snapshot in (data, repeat):
        for host in snapshot["aiops"]:
            assert host.pop("http_rtt_ms") >= 0
    assert data == repeat
    assert data["errors"] == []
    mini, deep, loom = data["workers"]
    assert [w["id"] for w in data["workers"]] == [MINI, DEEP, LOOM]
    assert (mini["slots"], mini["context_per_slot"], mini["kv_cache_usage"]) == (2, 65536, .25)
    assert data["routing"][0]["selections"] == [{"model": "mini", "reason": "fast", "count": 7}]
    assert data["routing"][0]["max_tokens_clamped_total"] == 3
    assert data["aiops"][0]["active_incidents"] == 1
    assert data["aiops"][0]["open_breakers"] == 1
    assert mini["ttft_lifetime_p95_s"] == 57
    assert all(w["stalled"] is False for w in data["workers"])
    assert deep["gpu"] == 1
    assert loom["pool_resident_tokens"] == 42 and loom["kv_cache_usage"] is None
    arc, _, halo = data["gpus"]
    assert (arc["used_bytes"], arc["power_w"], arc["busy_percent"]) == (2**31, 41, 35)
    assert halo["loom_cap_bytes"] == 59055800320
    assert halo["total_bytes"] == 65868951552 and halo["used_bytes"] == 2**30


def test_partial_timeout(fleet):
    servers, run, _ = fleet
    servers[0].slow = True
    start = time.monotonic()
    data = run()
    assert time.monotonic() - start < 4.9
    assert [w["id"] for w in data["workers"]] == [LOOM]
    assert "ai-5820-01" in data["errors"][0]


def test_invalid_ca_fails_closed(fleet):
    _, run, cert = fleet
    cert.write_text("invalid")
    data = run()
    assert not data["workers"] and len(data["errors"]) == 2


def test_direct_collectors(tmp_path, monkeypatch):
    monkeypatch.delenv("VLLM_API_KEY", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    responses = {
        "/mini/metrics": "llamacpp:requests_processing 1\n",
        "/mini/v1/models": json.dumps({"data": [{"id": "MiniCPM5"}]}),
        "/mini/slots": json.dumps([{"n_ctx": 65536, "n_prompt_tokens": 32768},
                                   {"n_ctx": 65536}]),
        "/loom/metrics": (
            'loom_serve_model_observation{field="pool_capacity",unit="tokens"} 400\n'
            'loom_serve_model_observation{field="pool_resident",unit="tokens"} 100\n'
        ),
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(responses[self.path].encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            data = json.loads(subprocess.check_output(
                [BIN, "--once", "--json", "--url", base + "/mini", "--url", base + "/loom"],
                timeout=4))
        finally:
            server.shutdown()
    assert not data["errors"]
    mini, loom = data["workers"]
    assert mini["kv_cache_usage"] == .25
    assert (loom["pool_capacity_tokens"], loom["pool_resident_tokens"]) == (400, 100)
    assert loom["kv_cache_usage"] is None


def test_gpu_probe(monkeypatch, tmp_path, capsys):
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
        sensors = sysfs(f"/sys/bus/pci/devices/bdf{i}/hwmon/hwmon4")
        sensors.mkdir(parents=True)
        (sensors / "temp2_input").write_text("76000")
        (sensors / "temp2_max").write_text("80000")
        (sensors / "temp10_input").write_text("80000")
        (sensors / "temp10_crit").write_text("100000")

    def stats(args, timeout, **kwargs):
        if args[0] == "curl":
            return json.dumps({"server": {"resources": {"pools": [
                {"memory": {"retained": {"limit_bytes": 59055800320}}}]}}})
        time.sleep(.07)
        return json.dumps({"pci_bdf": "bdf" + args[3]})

    monkeypatch.setattr(subprocess, "check_output", stats)
    monkeypatch.setattr(sys, "argv", [str(script), "intel"])
    monkeypatch.setattr("pathlib.Path", sysfs)
    runpy.run_path(str(script))
    cards = json.loads(capsys.readouterr().out)
    assert [g["busy"] for g in cards] == [100, 100]
    assert (cards[0]["temp_c"], cards[0]["temp_limit_c"]) == (76, 80)
    device = sysfs("/sys/class/drm/card1/device")
    (device / "hwmon/hwmon0").mkdir(parents=True)
    (device / "mem_info_gtt_total").write_text("65868951552")
    (device / "mem_info_gtt_used").write_text("1048576")
    (device / "gpu_busy_percent").write_text("17")
    (device / "hwmon/hwmon0/power1_input").write_text("18000000")
    monkeypatch.setattr(sys, "argv", [str(script), "amd"])
    runpy.run_path(str(script))
    assert json.loads(capsys.readouterr().out) == [
        {"used": 1048576, "total": 65868951552, "busy": 17, "watts": 18,
         "loom_cap_bytes": 59055800320}]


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
        expect(b"engineering/auto")
        os.write(master, b"d")
        expect(b"Confirm action?")
        assert not servers[0].actions
        os.write(master, b"n")
        expect(b"auto")
        assert not servers[0].actions
        os.write(master, b"u")
        expect(b"Confirm action?")
        os.write(master, b"n")
        expect(b"auto")
        os.write(master, b"d")
        expect(b"Confirm action?")
        os.write(master, b"y")
        expect(b"drained")
        assert servers[0].actions == [f"/admin/workers/{MINI}/drain"]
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
    assert "Slot 0: 32,768 / 65,536 [50%]" in text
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


def test_slot_projection(monkeypatch, tmp_path, capsys):
    import runpy
    import sys

    script = ROOT / "vllm-top/src/fleet_gpu.py"
    monkeypatch.chdir(tmp_path)
    for i in range(2):
        path = tmp_path / f"sys/bus/pci/devices/gpu{i}/tile0/gt0/gtidle/idle_residency_ms"
        path.parent.mkdir(parents=True)
        path.write_text("10")
    key = tmp_path / "etc/local-ai/llama/ornith15-gpu0/worker-api-key"
    key.parent.mkdir(parents=True)
    key.write_text(secrets.token_hex())

    def probe(args, **kwargs):
        if args[0] == "xpu-smi":
            return json.dumps({"pci_bdf": "gpu" + args[3]})
        assert "aihost-gateway" in args and "@-" in args
        assert key.read_text() not in " ".join(args)
        return json.dumps([{"id": 0, "n_ctx": 65536, "n_prompt_tokens": 32760,
                            "next_token": [{"n_decoded": 8}], "prompt": "excluded"}])

    monkeypatch.setattr(subprocess, "check_output", probe)
    monkeypatch.setattr(sys, "argv", [str(script), "intel", "slots"])
    with monkeypatch.context() as patch:
        patch.setattr("pathlib.Path", lambda path: tmp_path / str(path).lstrip("/"))
        runpy.run_path(str(script))
    slots = json.loads(capsys.readouterr().out)[0]["slots"]
    assert slots == [{"id": 0, "capacity": 65536, "used_tokens": 32768, "fill_ratio": .5}]


def test_managed_fleet_default_and_staleness(tmp_path):
    path = tmp_path / ".config/vllm-top/fleet.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"workers": [{"id": MINI}]}))
    env = dict(os.environ, HOME=str(tmp_path))
    def run(*args):
        return subprocess.check_output([BIN, *args], env=env, text=True, timeout=4)
    assert "v1.3.0" in run("--once")
    assert json.loads(run("--once", "--json"))["workers"][0]["id"] == MINI
    os.utime(path, (1, 1))
    stale = json.loads(run("--cluster", "--once", "--json"))
    assert not stale["workers"] and "STALE" in stale["errors"][0]
    assert "CLUSTER" not in run("--demo", "--url", "http://127.0.0.1:1")

def test_loom_peer_only_when_local_empty(fleet):
    servers, run, _ = fleet
    local = servers[1].workers[LOOM]
    local["public_model_id"] = "engineering/qwen4-loom"
    local["engine_stats"].update(prompt_tokens_total=0, prompt_tokens_cached_total=0)
    servers[0].workers[LOOM + "-peer"]["engine_stats"].update(
        prompt_tokens_total=100, prompt_tokens_cached_total=45)
    servers[0].extra_metrics = b'aihost_ttft_seconds_bucket{model="engineering/qwen4-loom",le="2"} 10\n'
    data = run()
    w = data["workers"][2]
    assert (w["ttft_lifetime_p95_s"], w["cache_hit_ratio"]) == (1.9, .45)
    assert (data["aiops"][0]["active_work"], data["aiops"][0]["queued_work"]) == (2, 3)
    local["engine_stats"].update(prompt_tokens_total=100, prompt_tokens_cached_total=0)
    servers[1].extra_metrics = servers[0].extra_metrics.replace(b'le="2"', b'le="1"')
    w = run()["workers"][2]
    assert (w["ttft_lifetime_p95_s"], w["cache_hit_ratio"]) == (.95, 0)


def test_decode_timing_routes_and_cap(fleet, tmp_path):
    servers, run, _ = fleet
    servers[0].extra_metrics = (
        f'aihost_inference_inter_token_latency_seconds_sum{{worker_id="{DEEP}"}} 0.25\n'
        f'aihost_inference_inter_token_latency_seconds_count{{worker_id="{DEEP}"}} 20\n'
    ).encode()
    ssh = tmp_path / "ssh"
    ssh.write_text(ssh.read_text().replace("1073741824", str(48 * 2**30)))
    data = run()
    assert data["workers"][1]["decode_avg_tok_s"] == 80
    assert data["routing"][0]["other"] == 7
    assert data["gpus"][2]["loom_cap_status"] == "WARN"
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
            f'aihost_inference_inter_token_latency_seconds_count{{worker_id="{DEEP}"}} {n}\n'
            f'aihost_inference_inter_token_latency_seconds_sum{{worker_id="{DEEP}"}} {seconds}\n'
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
    idle.write_text(json.dumps({"workers": [{"id": DEEP, "decode_tok_s": 0}]}))
    text = subprocess.check_output([BIN, "--replay", idle, "--once"], text=True, timeout=3)
    assert "Decode tok/s" in text and "▁" not in text
