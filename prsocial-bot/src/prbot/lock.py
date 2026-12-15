"""Single-instance lock.

Two bots that share one Chromium profile corrupt it: the second launch
dies with "Failed to create a ProcessSingleton".  The lock makes sure only
one process works on a state directory at a time.
"""
from __future__ import annotations

import errno
import fcntl
import os
import time
from typing import Any, Optional

from .util import get_logger

log = get_logger("lock")


class InstanceLock:
    """An exclusive lock on the state directory."""

    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        self.fd: Optional[int] = None

    def acquire(self, wait_sec: float = 0.0) -> bool:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        deadline = time.time() + max(0.0, wait_sec)
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    os.ftruncate(self.fd, 0)
                    os.write(self.fd, ("pid=%d started=%s\n" % (os.getpid(), time.ctime())).encode())
                except OSError:
                    pass
                log.info("instance lock taken: %s", self.path)
                return True
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN):
                    raise
                if time.time() >= deadline:
                    log.warning("another instance is already working on %s", self.path)
                    return False
                log.info("another instance holds %s, waiting %.0fs", self.path, max(0.0, deadline - time.time()))
                time.sleep(1.0)

    def release(self) -> None:
        if self.fd is None:
            return
        try:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    def __enter__(self) -> "InstanceLock":
        return self

    def __exit__(self, *exc: Any) -> None:  # noqa: ANN401
        self.release()
