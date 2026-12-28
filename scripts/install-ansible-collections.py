#!/usr/bin/env python3
"""Retry transient Galaxy outages while retaining the pinned requirements."""
from pathlib import Path
import subprocess
import sys
import time


def main():
    command = [str(Path(sys.executable).parent / "ansible-galaxy"), "collection", "install", "--no-cache", "-r", "requirements.yml"]
    for attempt in range(3):
        try:
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, timeout=180)
        except subprocess.TimeoutExpired:
            if attempt == 2:
                return 1
            print("Galaxy request timed out; retrying", file=sys.stderr, flush=True)
        else:
            print(result.stdout, end="", flush=True)
            if result.returncode == 0:
                return 0
            transient = any(s in result.stdout.lower() for s in
                            ("http code: 503", "http code: 502", "http code: 429",
                             "connection timed out", "temporary failure"))
            if not transient or attempt == 2:
                return result.returncode
        time.sleep(5 * (attempt + 1))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
