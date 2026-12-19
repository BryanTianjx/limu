"""Cross-process file locking.

REV-009-F009: the project used ``fcntl.flock`` directly in three
places (the event store, the grant claims and the provider's bank
state). ``fcntl`` is POSIX-only, so on native Windows the import
failed and the code could not run at all.

This module states the locking policy once:

* the lock is an exclusive, whole-file lock on a dedicated lock file;
* it is released when the process dies -- a crashed holder must not
  wedge the grant forever;
* it waits for a bounded time and then fails, rather than blocking
  forever;
* on a platform without ``fcntl`` it falls back to an atomic
  lock-file creation (``O_CREAT | O_EXCL``), which is the portable
  equivalent: the winner creates the file, the others wait for it to
  disappear.

The fallback is *weaker* than ``flock`` in one respect: the lock file
can survive a crash, so the waiter may hit its timeout and report the
lock as held. That is the safe direction to fail -- a stale lock stops
the operation rather than letting two of them run.

The point is not to pretend the platforms are identical. It is to
fail in one documented way instead of failing with an ImportError.
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

#: Whether this platform has ``fcntl``.
HAS_FCNTL = True
try:  # pragma: no cover - the branch depends on the platform
    import fcntl  # noqa: F401
except ImportError:  # pragma: no cover - the branch depends on the platform
    HAS_FCNTL = False


def _now_ts() -> float:
    """The current POSIX timestamp."""
    return time.time()


@contextmanager
def file_lock(path: Path, timeout: float = 30.0) -> Iterator[None]:
    """Hold an exclusive lock on *path* for the duration of the block.

    On POSIX this is an ``flock`` on a dedicated lock file. On a
    platform without ``fcntl`` it is an atomic exclusive creation of
    the same file.

    Args:
        path: the lock file.
        timeout: how long to wait for the lock.

    Raises:
        TimeoutError: when the lock cannot be acquired in time.
    """
    if HAS_FCNTL:
        yield from _flock_lock(path, timeout)
    else:  # pragma: no cover - the branch depends on the platform
        yield from _exclusive_create_lock(path, timeout)


def _flock_lock(path: Path, timeout: float) -> Iterator[None]:
    """The POSIX implementation: an ``flock`` on a dedicated file."""
    import fcntl

    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
    deadline = _now_ts() + timeout
    try:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if _now_ts() >= deadline:
                    raise TimeoutError(
                        f"could not acquire the file lock at {path} within "
                        f"{timeout} seconds"
                    ) from None
                time.sleep(0.02)
        yield
    finally:
        try:
            fcntl.flock(handle, fcntl.LOCK_UN)
        finally:
            os.close(handle)


def _exclusive_create_lock(path: Path, timeout: float) -> Iterator[None]:
    """The portable fallback: an atomic exclusive file creation.

    The lock is held by the existence of the file. The winner creates
    it with ``O_CREAT | O_EXCL``; the others poll until it is gone.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = _now_ts() + timeout
    descriptor = -1
    while True:
        try:
            descriptor = os.open(
                str(path), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600
            )
            break
        except FileExistsError:
            if _now_ts() >= deadline:
                raise TimeoutError(
                    f"could not acquire the file lock at {path} within "
                    f"{timeout} seconds; the lock file may be stale"
                ) from None
            time.sleep(0.02)
    try:
        yield
    finally:
        try:
            os.close(descriptor)
        finally:
            try:
                os.unlink(str(path))
            except OSError:
                pass


__all__ = ["HAS_FCNTL", "file_lock"]
