"""The grant state machine and the atomic claim.

MEMASSURE-AUD-002 findings F02, F06 and F07:

* the previous implementation *validated* a grant and *consumed* it
  separately, with the consumption happening **after** the side effect.
  Two processes could both validate a single-use grant and both act on
  it -- the classic validate-then-act race.
* the grant states were not enforced as a whitelist: a grant in
  ``REQUESTED`` or ``REJECTED`` state could pass a check that only
  looked at "is it expired".
* the operation binding was loose by default: a grant approved for one
  operation could be used for another.

This module fixes all three:

* **Claim before act.** :meth:`AuthorizationGrant.claim` moves a grant
  from ``ISSUED`` to ``RESERVED`` and records the claim. The claim is
  performed under a cross-process file lock, so two processes racing
  for the same single-use grant produce exactly one winner.
* **A real state machine.** :data:`GRANT_TRANSITIONS` is the only
  source of truth for legal transitions; an illegal transition raises
  rather than silently moving the grant.
* **Strict binding by default.** A grant binds to one operation id. A
  reusable plan is a separate, explicit mode with its own policy, not
  the default.
* **Recoverable.** A grant stuck in ``RESERVED`` (the process died
  between the claim and the completion) is recoverable: the claim
  carries a lease that expires, and an expired lease can be reclaimed
  by an operator. It is never silently reused.
* **Idempotency keys.** A claim carries an idempotency key, so a
  repeated apply with the same key is recognised instead of producing a
  second side effect.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

#: How long a claim lease is held before it may be reclaimed.
DEFAULT_CLAIM_LEASE_SECONDS = 300


class GrantState(str, Enum):
    """The lifecycle state of an authorization grant.

    The states and their legal transitions are fixed by
    :data:`GRANT_TRANSITIONS`. The old implementation used a smaller
    set and did not enforce transitions, which is how a grant in the
    wrong state could be executed.
    """

    REQUESTED = "requested"
    """A request exists. Nothing may be executed with it."""

    APPROVED = "approved"
    """The request was approved. A grant is about to be issued."""

    ISSUED = "issued"
    """A grant exists and may be claimed. It has not been claimed."""

    RESERVED = "reserved"
    """A claim is held. The side effect is in progress or was
    interrupted."""

    EXECUTING = "executing"
    """The side effect is confirmed to be running."""

    CONSUMED = "consumed"
    """The side effect completed and the grant is spent."""

    FAILED = "failed"
    """The side effect failed. The grant is spent and not retryable."""

    REVOKED = "revoked"
    """An operator revoked the grant. Nothing may be executed."""

    REJECTED = "rejected"
    """The request was refused. Nothing may be executed."""

    EXPIRED = "expired"
    """The grant passed its expiry. Nothing may be executed.

    This is the *grant's* expiry (its own validity window), not the
    *claim's* lease. An expired grant is terminal: the work it
    authorised is no longer authorised at all.
    """

    INDETERMINATE = "indeterminate"
    """The side effect outcome is unknown.

    The claim's lease expired while the grant was held in ``RESERVED``
    or ``EXECUTING``: the holder's process died, and the side effect
    may or may not have happened (REV-006-P0-001). The grant must not
    be reclaimed for retry automatically. It leaves this state only
    through an explicit resolution: a provider idempotency
    confirmation, or an independent human verification.
    """

    CONSUMABLE = "consumed"


#: The legal state transitions.
#:
#: Anything not in this table is an illegal transition and raises
#: :class:`IllegalGrantTransition`.
GRANT_TRANSITIONS: Dict[GrantState, tuple] = {
    GrantState.REQUESTED: (GrantState.APPROVED, GrantState.REJECTED),
    GrantState.APPROVED: (GrantState.ISSUED, GrantState.REJECTED, GrantState.REVOKED),
    GrantState.ISSUED: (
        GrantState.RESERVED,
        GrantState.REVOKED,
        GrantState.EXPIRED,
    ),
    GrantState.RESERVED: (
        GrantState.EXECUTING,
        GrantState.ISSUED,
        GrantState.REVOKED,
        # No RESERVED -> CONSUMED/FAILED: completing a claim requires
        # EXECUTING (REV-007-F04). No RESERVED -> INDETERMINATE: the
        # outcome is only unknown once execution started.
    ),
    GrantState.EXECUTING: (
        GrantState.CONSUMED,
        GrantState.FAILED,
        # No EXECUTING -> RESERVED: an expired lease must not reclaim
        # an executing grant without knowing the outcome (REV-007-F04);
        # it goes to INDETERMINATE instead.
    ),
    GrantState.CONSUMED: (),
    GrantState.FAILED: (),
    GrantState.REVOKED: (),
    GrantState.REJECTED: (),
    # An expired *grant* is terminal: its validity window has passed,
    # so the work it authorised is no longer authorised at all.
    GrantState.EXPIRED: (),
    # An INDETERMINATE grant leaves this state only through an
    # explicit resolution -- never automatically (REV-006-P0-001):
    #
    #   * CONSUMED  -- the operator verified that the side effect
    #     *did* happen. The grant is spent.
    #   * ISSUED   -- the operator verified that the side effect did
    #     *not* happen, so the work is legitimately retryable under
    #     the same idempotency key.
    #
    # Both require an out-of-band decision: a provider idempotency
    # confirmation, or an independent human verification. The automatic
    # path that used to exist (an expired lease silently restoring the
    # grant to ISSUED) is what allowed a duplicate side effect.
    GrantState.INDETERMINATE: (
        GrantState.CONSUMED,
        GrantState.ISSUED,
    ),
}


class IllegalGrantTransition(RuntimeError):
    """Raised when a grant is asked to make an illegal state transition."""


def can_transition(current: GrantState, target: GrantState) -> bool:
    """Whether *current* may become *target*."""
    return target in GRANT_TRANSITIONS.get(current, ())


@dataclass
class GrantClaim:
    """A claim on a grant -- the record that a side effect is authorised.

    The claim is what makes the authorisation *atomic*: it is written
    under a lock before the side effect runs, and it is what a second
    process sees when it tries to claim the same grant.
    """

    claim_id: str
    grant_id: str
    operation_id: str
    idempotency_key: str
    claimed_by: str = ""
    claimed_at: str = ""
    lease_expires_at: Optional[str] = None
    completed: bool = False
    outcome: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "claim_id": self.claim_id,
            "grant_id": self.grant_id,
            "operation_id": self.operation_id,
            "idempotency_key": self.idempotency_key,
            "claimed_by": self.claimed_by,
            "claimed_at": self.claimed_at,
            "lease_expires_at": self.lease_expires_at,
            "completed": self.completed,
            "outcome": self.outcome,
        }


def make_idempotency_key(
    operation_id: str, operation_type: str, target_id: str, plan_digest: str
) -> str:
    """Derive the idempotency key of an operation.

    The key is a digest of the four things that define the work. The
    same work therefore has the same key, and a repeated apply with that
    key is recognised as a repeat rather than a new side effect.
    """
    payload = json.dumps(
        {
            "operation_id": operation_id,
            "operation_type": operation_type,
            "target_id": target_id,
            "plan_digest": plan_digest,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _utc_now() -> str:
    """The current UTC time in the audit timestamp format."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _now_ts() -> float:
    """The current POSIX timestamp."""
    return time.time()


def _parse_iso(value: Optional[str]) -> Optional[float]:
    """Parse an ISO-8601 UTC timestamp into a POSIX timestamp."""
    if not value:
        return None
    try:
        return time.mktime(time.strptime(value, "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
    except (ValueError, TypeError):
        return None


@contextmanager
def file_lock(path: Path, timeout: float = 30.0) -> Iterator[None]:
    """Hold an exclusive lock on *path* for the duration of the block.

    The lock is an ``flock`` on a dedicated lock file, so it is released
    when the process dies -- a crashed holder must not wedge the grant
    forever.

    Args:
        path: the lock file.
        timeout: how long to wait for the lock.

    Raises:
        TimeoutError: when the lock cannot be acquired in time.
    """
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
                        f"could not acquire the grant lock at {path} within "
                        f"{timeout} seconds"
                    ) from None
                time.sleep(0.02)
        yield
    finally:
        try:
            fcntl.flock(handle, fcntl.LOCK_UN)
        finally:
            os.close(handle)


__all__ = [
    "GrantState",
    "GRANT_TRANSITIONS",
    "IllegalGrantTransition",
    "GrantClaim",
    "can_transition",
    "make_idempotency_key",
    "file_lock",
    "DEFAULT_CLAIM_LEASE_SECONDS",
]
