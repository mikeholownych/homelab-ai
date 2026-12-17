"""Controller user-unit condition. Skip leased hosts and busy controller locks."""
import fcntl
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from deployment_fence import SCHEMA


def probe(host: str) -> str:
    script = Path(__file__).with_name("deployment_fence.py")
    plugins = Path(__file__).with_name("callback_plugins")
    with tempfile.TemporaryDirectory() as directory:
        result_path = Path(directory) / "result.json"
        env = os.environ.copy()
        env["ANSIBLE_CALLBACK_PLUGINS"] = str(plugins)
        env["ANSIBLE_CALLBACKS_ENABLED"] = "host_result"
        env["ANSIBLE_LOAD_CALLBACK_PLUGINS"] = "true"
        # One ad-hoc call. A ControlPersist master stays in the oneshot cgroup and systemd reports it as leftover.
        env["ANSIBLE_SSH_ARGS"] = "-o ControlMaster=no -o ControlPersist=no"
        env["AIHOST_HOST_RESULT"] = str(result_path)
        subprocess.run([
            ".venv/bin/ansible", host, "-i", "inventory/production/hosts.yml", "--become",
            "-m", "ansible.builtin.script", "-a",
            f"{script} {host} check executable=/usr/bin/python3",
        ], check=True, timeout=45, stdout=subprocess.DEVNULL, env=env)
        result = json.loads(result_path.read_text())
        return json.loads(result["stdout"])


def condition(host: str) -> int:
    if host not in SCHEMA:
        return 255
    try:
        return {"allow": 0, "skip": 1}.get(probe(host), 255)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return 255


def lock_condition(path: Path) -> int:
    """Advisory preflight only. Recovery and reconciliation still lock independently."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o640)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return 255
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 1
        finally:
            os.close(fd)
    except OSError:
        return 255
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--lock"]:
        status = lock_condition(Path(sys.argv[2])) if len(sys.argv) == 3 else 255
        if status:
            print("controller lock busy" if status == 1 else "invalid controller lock", file=sys.stderr)
        sys.exit(status)
    result = condition(sys.argv[1])
    if result == 1:
        print("lease-skip")
    sys.exit(result)
