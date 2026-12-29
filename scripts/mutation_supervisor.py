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
                fd = os.pidfd_open(pid)
            except ProcessLookupError:
                continue
            try:
                if pid in descendants():
                    signal.pidfd_send_signal(fd, signal.SIGKILL)
            except ProcessLookupError:
                pass
            finally:
                os.close(fd)
        while True:
            try:
                pid, _ = os.waitpid(-1, os.WNOHANG)
                if not pid:
                    break
            except ChildProcessError:
                return True
        time.sleep(0.02)
    return False


def main():
    libc = ctypes.CDLL(None, use_errno=True)
    if not sys.platform.startswith("linux") or libc.prctl(36, 1, 0, 0, 0) != 0:
        print("Mutation process containment unavailable", file=sys.stderr)
        return 125
    try:
        fd = os.pidfd_open(os.getpid())
        os.close(fd)
        if not hasattr(signal, "pidfd_send_signal"):
            raise OSError("pidfd signaling unavailable")
    except (OSError, AttributeError) as exc:
        print(str(exc), file=sys.stderr)
        return 125
    interrupted = []
    def interrupt(sig, _frame):
        interrupted.append(sig)
        raise InterruptedError("supervisor interrupted")
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGINT, interrupt)
    code = 125
    try:
        proc = subprocess.Popen(sys.argv[2:], start_new_session=True)
        code = proc.wait(timeout=int(sys.argv[1]))
        if code < 0:
            print(f"Mutation child terminated by {signal.Signals(-code).name}", file=sys.stderr)
            code = 128 - code
    except subprocess.TimeoutExpired:
        code = 124
    except (InterruptedError, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
    finally:
        # Defer signals until descendant cleanup has completed.
        deferred = []
        def defer(sig, _frame):
            deferred.append(sig)
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, defer)
        try:
            cleaned = cleanup()
        except Exception as exc:
            print(f"Mutation descendant cleanup error: {exc}", file=sys.stderr)
            cleaned = False
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, interrupt)
        if interrupted or deferred:
            code = 128 + (interrupted or deferred)[0]
        if not cleaned:
            print("Mutation descendant cleanup failed", file=sys.stderr)
            code = 125
    return code if 0 <= code <= 255 else 125


if __name__ == "__main__":
    sys.exit(main())
