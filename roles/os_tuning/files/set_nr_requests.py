"""Apply optional NVMe queue depth after the scheduler task has run."""

import errno
import re
import sys
from pathlib import Path


def apply_depth(queue: Path, depth: int) -> str:
    scheduler = (queue / "scheduler").read_text().split()
    if "[none]" in scheduler or scheduler == ["none"]:
        return "skipped: none"
    target = queue / "nr_requests"
    if int(target.read_text()) == depth:
        return "unchanged"
    try:
        target.write_text(f"{depth}\n")
    except OSError as exc:
        if exc.errno not in (errno.EINVAL, errno.EIO, errno.EOPNOTSUPP):
            raise
        return f"skipped: unsupported nr_requests ({errno.errorcode[exc.errno]})"
    return "updated"


if __name__ == "__main__":
    device, value = sys.argv[1:]
    if not re.fullmatch(r"nvme[0-9]+(?:c[0-9]+)?n[0-9]+", device):
        raise ValueError("Expected an NVMe namespace")
    print(apply_depth(Path("/sys/block") / device / "queue", int(value)))
