"""Publish a notifier token only if its destination still matches the pre-read snapshot."""
import base64
import fcntl
import hashlib
import os
from pathlib import Path
import stat
import sys
import tempfile


def install(path: Path, expected: str, data: bytes) -> bool:
    if not data.strip():
        raise ValueError("Empty notifier credential")
    directory = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = "missing"
        if path.is_symlink():
            raise ValueError("Unexpected notifier link")
        if path.exists():
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Unexpected notifier file")
            previous = path.read_bytes()
            if (previous == data and stat.S_IMODE(info.st_mode) == 0o600
                    and (info.st_uid, info.st_gid) == (os.geteuid(), os.getegid())):
                os.fsync(directory)
                return False
            current = hashlib.sha256(previous).hexdigest()
        if current != expected:
            raise ValueError("Concurrent notifier update")
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            try:
                os.fchown(tmp.fileno(), os.geteuid(), os.getegid())
                os.fchmod(tmp.fileno(), 0o600)
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
                os.replace(tmp.name, path)
                os.fsync(directory)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        return True
    finally:
        os.close(directory)


if __name__ == "__main__":
    changed = install(Path(sys.argv[1]), sys.argv[2], base64.b64decode(sys.stdin.buffer.read(), validate=True))
    print("changed" if changed else "unchanged")
