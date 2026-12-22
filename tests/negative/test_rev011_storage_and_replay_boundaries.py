"""REV-011: the storage and replay boundaries the audit found open.

The MemAssure engineering audit (2026-12-22) raised three findings
about the durability layer that the code still did not satisfy. Each
one is a property, and each one is now stated as a test:

* **REL-01** -- an atomic write uses a *unique* temporary file. The
  old name was derived from the pid alone, so two threads of one
  process wrote into the same file and truncated each other; one
  thread's rename could publish the other's half-written content.
* **REL-02** -- a directory fsync failure is reported, not swallowed.
  Only "this platform cannot fsync a directory" is ignorable; a
  missing directory, a permission error and an I/O error are three
  different facts, and none of them means "the write is durable".
* **SEC-13** -- the replay cache's lock file is a private, self-owned
  regular file inside a private directory. A lock that is a symlink,
  another user's file, or writable by others provides no exclusion at
  all, so it is refused rather than used.
"""

from __future__ import annotations

import errno
import os
import stat
import threading
from pathlib import Path
from typing import List

import pytest

import memassure.core.contracts.store as store_module
from memassure.core.contracts.proof_replay import (
    ProofReplayCache,
    ReplayCacheError,
)
from memassure.core.contracts.store import (
    DurabilityError,
    atomic_write_text,
    fsync_directory,
)


def _leftover_temporaries(directory: Path) -> List[str]:
    """The temporary files a write left behind in *directory*."""
    return sorted(
        entry.name
        for entry in directory.iterdir()
        if entry.name.endswith(".tmp") and entry.name != ""
    )


# ── REL-01: the temporary file must be unique ──────────────────────────


def test_each_write_uses_its_own_temporary_file(tmp_path, monkeypatch) -> None:
    """Two writes to one target must not share a temporary file.

    The name used to be ``<name>.<pid>.tmp``: unique across
    processes, but *not* across threads of one process. The recorded
    sources of the two renames must therefore differ.
    """
    target = tmp_path / "record.json"
    sources: List[str] = []
    real_replace = os.replace

    def _recording_replace(src, dst, **kwargs):
        sources.append(str(src))
        return real_replace(src, dst, **kwargs)

    monkeypatch.setattr(os, "replace", _recording_replace)

    atomic_write_text(target, "one")
    atomic_write_text(target, "two")

    assert len(sources) == 2, sources
    assert sources[0] != sources[1], (
        "both writes used the same temporary file: " + ", ".join(sources)
    )
    # The temporary file has to live in the target's own directory,
    # because os.replace is only atomic within one filesystem.
    for source in sources:
        assert Path(source).parent == tmp_path, source


def test_concurrent_writes_to_one_target_do_not_corrupt_it(tmp_path) -> None:
    """Threads writing the same target must not tear the file.

    This is the failure the pid-only temporary name caused: one
    thread truncated the file another thread was still writing, and
    the rename published a half-written record.
    """
    target = tmp_path / "record.json"
    payloads = [f"payload-{index}-" + ("x" * 2000) for index in range(8)]
    barrier = threading.Barrier(len(payloads))
    errors: List[BaseException] = []

    def _writer(payload: str) -> None:
        try:
            # Every writer starts writing at the same moment.
            barrier.wait(timeout=30)
            atomic_write_text(target, payload)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [
        threading.Thread(target=_writer, args=(payload,)) for payload in payloads
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert not errors, errors
    content = target.read_text(encoding="utf-8")
    # The published file is one whole payload, never a mixture.
    assert content in payloads, content[:120]
    # And no writer left its temporary file behind.
    assert _leftover_temporaries(tmp_path) == []


def test_a_failed_write_leaves_no_temporary_file(tmp_path, monkeypatch) -> None:
    """A write that fails half-way must not leave debris behind."""
    target = tmp_path / "record.json"

    def _boom(_fd):
        raise OSError(errno.EIO, "simulated I/O error")

    monkeypatch.setattr(os, "fsync", _boom)

    with pytest.raises(OSError):
        atomic_write_text(target, "payload")

    assert _leftover_temporaries(tmp_path) == []
    assert not target.exists()


def test_a_successful_write_is_complete_and_private(tmp_path) -> None:
    """The ordinary path still works: the content is whole, mode 0600."""
    target = tmp_path / "record.json"
    atomic_write_text(target, "payload")

    assert target.read_text(encoding="utf-8") == "payload"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


# ── REL-02: a directory fsync failure must be reported ────────────────


def test_a_directory_that_cannot_be_opened_is_reported(tmp_path, monkeypatch) -> None:
    """A permission error on the directory is not a platform limitation."""
    real_open = os.open

    def _refusing_open(path, flags, *args, **kwargs):
        if str(path) == str(tmp_path):
            raise PermissionError(errno.EACCES, "permission denied")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", _refusing_open)

    with pytest.raises(DurabilityError):
        fsync_directory(tmp_path)


def test_a_missing_directory_is_reported(tmp_path, monkeypatch) -> None:
    """A directory that is not there cannot make the rename durable."""
    missing = tmp_path / "not-there"

    with pytest.raises(DurabilityError):
        fsync_directory(missing)


def test_an_unsupported_platform_is_not_an_error(tmp_path, monkeypatch) -> None:
    """EINVAL means "this platform cannot fsync a directory"."""

    def _unsupported(_fd):
        raise OSError(errno.EINVAL, "invalid argument")

    monkeypatch.setattr(os, "fsync", _unsupported)

    # No exception: the platform limitation is the one ignorable case.
    fsync_directory(tmp_path)


def test_an_io_error_while_fsyncing_is_reported(tmp_path, monkeypatch) -> None:
    """An I/O error is a persistence failure, not a platform limitation."""

    def _io_error(_fd):
        raise OSError(errno.EIO, "input/output error")

    monkeypatch.setattr(os, "fsync", _io_error)

    with pytest.raises(DurabilityError):
        fsync_directory(tmp_path)


def test_an_atomic_write_surfaces_a_durability_failure(tmp_path, monkeypatch) -> None:
    """The write reports that the rename could not be made durable."""

    def _not_durable(_path):
        raise DurabilityError("the directory could not be fsynced")

    monkeypatch.setattr(store_module, "fsync_directory", _not_durable)

    with pytest.raises(DurabilityError):
        atomic_write_text(tmp_path / "record.json", "payload")


# ── SEC-13: the replay cache's lock must be a real exclusion ──────────


def _cache_in(directory: Path) -> ProofReplayCache:
    """A replay cache whose lock lives in *directory*."""
    return ProofReplayCache(directory / "replay.json")


def test_the_lock_directory_is_tightened_before_the_lock_is_created(
    tmp_path,
) -> None:
    """A wide-permission directory must not keep exposing the cache.

    The lock file is created inside the cache's directory, so that
    directory has to be private *before* the lock appears in it.
    """
    directory = tmp_path / "state"
    directory.mkdir(mode=0o755)
    os.chmod(directory, 0o755)

    cache = _cache_in(directory)
    assert cache.consume("jti-1", expires_at=0.0) is True

    assert stat.S_IMODE(directory.stat().st_mode) == 0o700, (
        "the cache directory is mode "
        f"{oct(stat.S_IMODE(directory.stat().st_mode))}, expected 0700"
    )


def test_the_lock_file_is_private(tmp_path) -> None:
    """The lock file itself is created 0600."""
    cache = _cache_in(tmp_path)
    cache.consume("jti-1", expires_at=0.0)

    lock = tmp_path / "replay.json.lock"
    assert lock.exists(), "the lock file was not created"
    assert stat.S_IMODE(lock.stat().st_mode) == 0o600


def test_a_symlinked_lock_file_is_refused(tmp_path) -> None:
    """A symlink at the lock path must not be used as the lock."""
    victim = tmp_path / "victim.txt"
    victim.write_text("untouched", encoding="utf-8")
    lock = tmp_path / "replay.json.lock"
    lock.symlink_to(victim)

    cache = _cache_in(tmp_path)
    with pytest.raises(ReplayCacheError):
        cache.consume("jti-1", expires_at=0.0)

    assert victim.read_text(encoding="utf-8") == "untouched"


def test_a_lock_that_is_not_a_regular_file_is_refused(tmp_path) -> None:
    """A directory at the lock path cannot provide exclusion."""
    lock = tmp_path / "replay.json.lock"
    lock.mkdir()

    cache = _cache_in(tmp_path)
    with pytest.raises(ReplayCacheError):
        cache.consume("jti-1", expires_at=0.0)


def test_a_world_writable_lock_file_is_refused(tmp_path) -> None:
    """A lock others may write to is no exclusion at all."""
    lock = tmp_path / "replay.json.lock"
    lock.write_text("", encoding="utf-8")
    os.chmod(lock, 0o666)

    cache = _cache_in(tmp_path)
    with pytest.raises(ReplayCacheError):
        cache.consume("jti-1", expires_at=0.0)


def test_a_lock_file_owned_by_another_user_is_refused(tmp_path, monkeypatch) -> None:
    """A lock belonging to somebody else must not be used."""
    cache = _cache_in(tmp_path)
    real_getuid = os.getuid
    monkeypatch.setattr(os, "getuid", lambda: real_getuid() + 1)

    with pytest.raises(ReplayCacheError):
        cache.consume("jti-1", expires_at=0.0)


def test_a_private_self_owned_lock_still_works(tmp_path) -> None:
    """The ordinary case is unaffected by the hardening."""
    cache = _cache_in(tmp_path)
    assert cache.consume("jti-1", expires_at=0.0) is True
    assert cache.consume("jti-1", expires_at=0.0) is False
    assert cache.is_consumed("jti-1") is True
