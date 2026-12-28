#!/usr/bin/env python3
"""Linux-only child subreaper for bounded, disposable mutation commands."""
import ctypes
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def descendants():
    parents = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
            parents[int(entry.name)] = int(stat[stat.rfind(")") + 2:].split()[1])
        except (OSError, ValueError, IndexError):
            continue
    found = {os.getpid()}
    while True:
        children = {pid for pid, parent in parents.items() if parent in found}
        if children <= found:
            return found - {os.getpid()}
        found |= children


def cleanup():
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        children = descendants()
        for pid in children:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        while True:
            try:
                pid, _ = os.waitpid(-1, os.WNOHANG)
                if not pid:
                    break
            except ChildProcessError:
                break
        if not descendants():
            return True
        time.sleep(0.02)
    return False


def main():
    libc = ctypes.CDLL(None, use_errno=True)
    if not sys.platform.startswith("linux") or libc.prctl(36, 1, 0, 0, 0) != 0:
        print("Mutation process containment unavailable", file=sys.stderr)
        return 125
    def interrupt(_sig, _frame):
        raise InterruptedError("supervisor interrupted")
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGINT, interrupt)
    code = 125
    try:
        proc = subprocess.Popen(sys.argv[2:], start_new_session=True)
        code = proc.wait(timeout=int(sys.argv[1]))
    except subprocess.TimeoutExpired:
        code = 124
    except (InterruptedError, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
    finally:
        if not cleanup():
            print("Mutation descendant cleanup failed", file=sys.stderr)
            code = 125
    return code if 0 <= code <= 255 else 125


if __name__ == "__main__":
    sys.exit(main())
