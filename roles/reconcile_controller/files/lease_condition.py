"""Controller user-unit condition. Only a verified lease may skip without error."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from deployment_fence import SCHEMA


def probe(host: str) -> str:
    script = Path(__file__).with_name("deployment_fence.py")
    with tempfile.TemporaryDirectory() as directory:
        subprocess.run([
            ".venv/bin/ansible", host, "-i", "inventory/production/hosts.yml", "--become",
            "--tree", directory, "-m", "ansible.builtin.script", "-a",
            f"{script} {host} check executable=/usr/bin/python3",
        ], check=True, timeout=45, stdout=subprocess.DEVNULL)
        result = json.loads((Path(directory) / host).read_text())
        return json.loads(result["stdout"])


def condition(host: str) -> int:
    if host not in SCHEMA:
        return 255
    try:
        return {"allow": 0, "skip": 1}.get(probe(host), 255)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return 255


if __name__ == "__main__":
    result = condition(sys.argv[1])
    if result == 1:
        print("lease-skip")
    sys.exit(result)
