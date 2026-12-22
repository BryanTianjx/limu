"""JTI consumption: making a signed isolation proof single-use.

REV-008-F07 closed the *binding* gap: the issuer and the unique proof
id (JTI) are part of the MAC payload, so a proof cannot be re-signed
under another identity or have its JTI swapped after signing.

Binding is not consumption, though. A MAC-bound JTI still leaves this
property open:

    capture one signed proof -> replay it for a second write

The proof is a *short-lived, single-use authorisation of one write*.
Nothing about it says "this proof may be used N times", and a proof
that authorises a write twice authorises two writes. The JTI is the
proof's own identity, so remembering the JTIs that have been spent is
what turns the signature from "authentic" into "non-replayable".

Design:

* The cache is a file in the user scope, next to the other MemAssure
  state. It survives a restart, so a proof captured before a restart
  cannot be replayed after it.
* Consumption is atomic and cross-process: two processes that race on
  the same JTI produce exactly one winner. The loser is told the proof
  was already used.
* Entries are dropped once the proof's own expiry has passed. A JTI is
  only replayable inside its validity window, so keeping spent JTIs
  forever would grow the file without bound and would not add
  security.
* The cache is only consulted for *signed* proofs. An unsigned proof
  has no JTI to remember, and the deployment-level rules already
  refuse unsigned proofs where that matters (REV-008-F03).

The cache is deliberately *not* the authorization store: it holds no
grant state, no claims and no identity. It is a small set of spent
identifiers with their expiry times.
"""

from __future__ import annotations

import json
import os
import stat
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from memassure.core.contracts.store import atomic_write_text, ensure_secure_dir

#: The cache schema version. Bumped when the on-disk shape changes.
REPLAY_CACHE_VERSION = "1.0"


def _current_uid() -> Optional[int]:
    """The uid of this process, or None when the platform has none.

    A platform without uid numbers cannot answer "is this lock file
    mine?", and the check is skipped there rather than guessed.
    """
    getter = getattr(os, "getuid", None)
    if getter is None:
        return None
    try:
        return int(getter())
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def default_replay_cache_path() -> Path:
    """Where the replay cache lives by default.

    The user scope, next to the evidence and the authorization store. It
    must survive a restart, so the temporary scope is not an option.

    The location is *derived*, never taken from the environment. The
    cache records which proofs have been spent, so pointing it at
    another file would empty the memory and make every captured proof
    replayable -- the same trust-root redirection the deployment mode
    had (REV-009-F002 / M1-08). A caller that needs a different
    location passes it to :class:`ProofReplayCache` explicitly, which
    is a code-level decision rather than an ambient one.
    """
    from memassure.core.contracts.store import default_layout

    return default_layout().user_root / "proof-replay-cache.json"


class ReplayCacheError(RuntimeError):
    """The replay cache could not be used safely.

    Raised when the cache file exists but cannot be read or parsed.
    Treating that as "nothing was consumed" would make every replay
    check fail open, so the caller must refuse the write instead.
    """


class ProofReplayCache:
    """The set of proof ids that have already been spent.

    A proof is *consumed* when a write it authorises actually happens.
    Consuming the same JTI twice is refused, which is what makes the
    proof single-use.

    Args:
        path: where the cache file lives. The default is the user
            scope.
    """

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path else default_replay_cache_path()

    # ── the file ─────────────────────────────────────────────────────────
    def _load(self) -> Dict[str, Any]:
        """Read the cache, distinguishing missing from corrupt.

        Raises:
            ReplayCacheError: the file exists but cannot be parsed.
        """
        if not self.path.exists():
            return {"version": REPLAY_CACHE_VERSION, "consumed": {}}
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ReplayCacheError(
                f"the proof replay cache at {self.path} is unreadable: {exc}"
            ) from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ReplayCacheError(
                f"the proof replay cache at {self.path} is corrupt: {exc}. "
                f"Refusing to reuse it: treating a corrupt cache as empty "
                f"would let every spent proof be replayed."
            ) from exc
        if not isinstance(data, dict):
            raise ReplayCacheError(
                f"the proof replay cache at {self.path} does not contain a "
                f"JSON object; refusing to reuse it."
            )
        data.setdefault("version", REPLAY_CACHE_VERSION)
        consumed = data.get("consumed")
        if not isinstance(consumed, dict):
            raise ReplayCacheError(
                f"the proof replay cache at {self.path} has a malformed "
                f"'consumed' section; refusing to reuse it."
            )
        return data

    def _save(self, data: Dict[str, Any]) -> None:
        """Write the cache atomically at 0600."""
        ensure_secure_dir(self.path.parent)
        payload = json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n"
        atomic_write_text(self.path, payload, mode=0o600)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """A cross-process read-modify-write transaction on the cache.

        The lock is an ``flock`` on a dedicated file, so it is released
        when the process dies: a crashed holder must not wedge the
        cache forever.

        The lock file is part of the trust boundary, not just a
        convenience (SEC-13):

        * its directory is tightened to 0700 *before* the lock is
          created. A lock inside a world-readable directory tells
          every user on the machine which cache is being used, and
          lets them prepare a race against it.
        * it is opened with ``O_NOFOLLOW``, so a symlink planted at
          the lock path cannot redirect the lock.
        * it must be a regular file, owned by this user, and not
          writable by anyone else. A lock file that fails any of
          those checks is refused rather than used: an exclusion that
          somebody else can interfere with is not an exclusion.
        """
        import fcntl

        # The directory is secured before the lock file is created.
        # ``ensure_secure_dir`` also tightens a directory that already
        # existed, which is the case that matters: a directory created
        # with a wide mode by an earlier version (or by an operator)
        # must not keep exposing the cache.
        ensure_secure_dir(self.path.parent)

        lock_path = self.path.with_name(self.path.name + ".lock")
        flags = os.O_CREAT | os.O_RDWR
        # O_NOFOLLOW: refuse to open the lock through a symlink. It is
        # not available on every platform, so it is added when present.
        flags |= getattr(os, "O_NOFOLLOW", 0)
        try:
            handle = os.open(str(lock_path), flags, 0o600)
        except OSError as exc:
            raise ReplayCacheError(
                f"the proof replay lock at {lock_path} could not be "
                f"opened: {exc}. Refusing to use the cache."
            ) from exc
        try:
            self._assert_lock_file_is_trustworthy(lock_path)
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield
        finally:
            os.close(handle)

    @staticmethod
    def _assert_lock_file_is_trustworthy(lock_path: Path) -> None:
        """Refuse a lock file that cannot provide exclusion.

        The lock is what makes the read-modify-write transaction
        atomic across processes. If the lock file is a symlink, or
        belongs to another user, or is writable by anyone else, then
        another party can interfere with the exclusion, and the
        "consume a JTI exactly once" property is no longer the
        property of the cache.

        Args:
            lock_path: the lock file that was just opened.

        Raises:
            ReplayCacheError: when the lock file is not a private,
                self-owned regular file.
        """
        try:
            info = lock_path.lstat()
        except OSError as exc:
            raise ReplayCacheError(
                f"the proof replay lock at {lock_path} could not be "
                f"inspected: {exc}. Refusing to use the cache."
            ) from exc

        if not stat.S_ISREG(info.st_mode):
            raise ReplayCacheError(
                f"the proof replay lock at {lock_path} is not a regular "
                "file; refusing to use it"
            )

        current_uid = _current_uid()
        if current_uid is not None and info.st_uid != current_uid:
            raise ReplayCacheError(
                f"the proof replay lock at {lock_path} belongs to another "
                "user; refusing to use it"
            )

        if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise ReplayCacheError(
                f"the proof replay lock at {lock_path} is writable by "
                "others; refusing to use it"
            )

    # ── the API ──────────────────────────────────────────────────────────
    def is_consumed(self, jti: str) -> bool:
        """Whether *jti* has already been spent.

        An entry whose expiry has passed is not counted: the proof it
        belonged to is no longer valid, so replaying it is refused by
        the expiry check, not by the replay check.

        Raises:
            ReplayCacheError: the cache cannot be read safely.
        """
        if not jti:
            return False
        data = self._load()
        consumed = data.get("consumed", {})
        entry = consumed.get(jti)
        if entry is None:
            return False
        expires_at = float(entry.get("expires_at", 0.0) or 0.0)
        if expires_at and expires_at <= time.time():
            return False
        return True

    def consume(self, jti: str, *, expires_at: float = 0.0) -> bool:
        """Spend *jti*. Returns False when it was already spent.

        The consumption is atomic across processes: two processes racing
        on the same JTI produce exactly one winner.

        Args:
            jti: the proof's unique id.
            expires_at: when the proof expires. The entry is dropped
                after that time, so the cache does not grow without
                bound.

        Returns:
            True when this call spent the JTI, False when it was
            already spent.

        Raises:
            ReplayCacheError: the cache cannot be read or written
                safely.
        """
        if not jti:
            # An unsigned proof has no JTI. There is nothing to spend,
            # so the call is a no-op rather than an error: the
            # deployment-level rules decide whether an unsigned proof
            # is acceptable at all.
            return True

        with self._locked():
            data = self._load()
            consumed: Dict[str, Any] = data.setdefault("consumed", {})
            now = time.time()

            # Drop the entries whose proofs have expired: they can no
            # longer be replayed anyway.
            for key in [
                key
                for key, entry in consumed.items()
                if float(entry.get("expires_at", 0.0) or 0.0)
                and float(entry.get("expires_at", 0.0) or 0.0) <= now
            ]:
                consumed.pop(key, None)

            existing = consumed.get(jti)
            if existing is not None:
                existing_expiry = float(existing.get("expires_at", 0.0) or 0.0)
                if not existing_expiry or existing_expiry > now:
                    # Still inside the proof's validity window: this is
                    # a replay.
                    return False

            consumed[jti] = {
                "consumed_at": now,
                "expires_at": float(expires_at or 0.0),
            }
            self._save(data)
            return True

    def list_consumed(self) -> List[str]:
        """The JTI ids currently recorded as spent (for the audit)."""
        data = self._load()
        return sorted(data.get("consumed", {}).keys())

    def clear(self) -> None:
        """Forget every consumed JTI.

        Only for operator-driven recovery (for example, after the
        cache has been inspected). It makes every previously spent
        proof replayable again, so it is never called by the runtime.
        """
        with self._locked():
            self._save({"version": REPLAY_CACHE_VERSION, "consumed": {}})


__all__ = [
    "REPLAY_CACHE_VERSION",
    "ProofReplayCache",
    "ReplayCacheError",
    "default_replay_cache_path",
]
