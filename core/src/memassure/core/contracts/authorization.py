"""The Authorization Port -- what the executor needs from authorization.

MEMASSURE-AUD-002 finding F09: the execution layer directly imported the
concrete :class:`~memassure.core.authorization.AuthorizationService`, so
there was no structural boundary between "run an operation" and "who
may approve it".

This port declares exactly what an execution needs: claim a grant
before acting, and complete or release the claim afterwards. Nothing
else. A composition root injects a real implementation; a test can
inject a stub.

The concrete authorization service satisfies this port structurally;
it does not need to subclass anything.
"""

from __future__ import annotations

from typing import Any, Optional, Protocol, runtime_checkable


@runtime_checkable
class AuthorizationPort(Protocol):
    """The authorization boundary an operation crosses before acting."""

    def claim(
        self,
        *,
        operation_id: str,
        operation_type: str,
        target_id: str,
        plan: Any,
        scope: list,
        grant_id: Optional[str] = None,
        claimed_by: str = "",
    ) -> Any:
        """Atomically claim the authorization grant for an operation.

        The decision's truth value (``allowed``) says whether the claim
        succeeded, and ``details["claim_id"]`` carries the claim id.
        The claim happens before the body runs.
        """
        ...

    def complete_claim(self, claim_id: str, *, outcome: str = "succeeded") -> bool:
        """Finish a claim and move the grant to its terminal state."""
        ...

    def release_claim(self, claim_id: str, *, reason: str = "") -> bool:
        """Release a claim without consuming the grant (the failure path)."""
        ...

    def begin_execution(self, claim_id: str, *, reason: str = "") -> bool:
        """Move a reserved claim to EXECUTING before the side effect.

        After this point a release is refused: the outcome may be
        unknown. Implementations must refuse any state that is not
        RESERVED (or already EXECUTING, idempotently).
        """
        ...

    def indeterminate_claim(self, claim_id: str, *, reason: str) -> bool:
        """Record that an executing claim's outcome is unknown.

        Moves the grant to INDETERMINATE and keeps its claim binding.
        Only a trusted resolution may leave that state.
        """
        ...


import hashlib
import json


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


__all__ = ["AuthorizationPort", "make_idempotency_key"]
