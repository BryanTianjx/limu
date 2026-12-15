"""Operation context -- the unit of work every entry point runs.

SAD-001 §7 requires every meaningful engineering operation to carry the
same context, and FR-SEC-001 requires a unique ``operation_id`` per
operation. The audit (MA-001) adds the requirement that the *mode* is a
semantic property of the operation rather than a CLI flag: the same Use
Case reached through MCP must enforce the same rule as the same Use Case
reached through a terminal.

Hence:

* :class:`ExecutionMode` -- READ_ONLY, PLAN, APPLY, ISOLATED_TEST.
* :class:`OperationStatus` -- the lifecycle.
* :class:`OperationContext` -- the context itself, including the
  authorization reference and the evidence references collected so far.

The context is created *before* the work starts, and its status moves
forward explicitly. It is the thing that evidence records and audit entries
point at, which is what makes "Operation and Evidence are linked" (SAD
§13, auditable) checkable rather than aspirational.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class ExecutionMode(str, Enum):
    """What an operation is allowed to do to the world.

    ``READ_ONLY`` inspects. ``PLAN`` computes what would change and changes
    nothing. ``APPLY`` performs an approved change. ``ISOLATED_TEST``
    performs a write against a verified isolated target (ADR-020).
    """

    READ_ONLY = "read_only"
    PLAN = "plan"
    APPLY = "apply"
    ISOLATED_TEST = "isolated_test"

    @property
    def has_side_effects(self) -> bool:
        """True for modes that may change state."""
        return self in (ExecutionMode.APPLY, ExecutionMode.ISOLATED_TEST)


class OperationStatus(str, Enum):
    """The execution lifecycle of an operation (SAD-001 §B.1)."""

    PENDING = "PENDING"
    PLANNED = "PLANNED"
    AWAITING_AUTHORIZATION = "AWAITING_AUTHORIZATION"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"

    @property
    def is_terminal(self) -> bool:
        """True once the operation can no longer change status."""
        return self in (
            OperationStatus.SUCCEEDED,
            OperationStatus.FAILED,
            OperationStatus.CANCELLED,
        )


#: The legal operation status transitions.
#:
#: MEMASSURE-AUD-002 F13: the status could move freely, so a terminal
#: operation could go back to running and the audit trail could claim
#: an operation finished and then continued. This table is the only
#: source of truth, and a transition that is not in it is refused.
OPERATION_TRANSITIONS: Dict[OperationStatus, tuple] = {
    OperationStatus.PENDING: (
        OperationStatus.PLANNED,
        OperationStatus.AWAITING_AUTHORIZATION,
        OperationStatus.RUNNING,
        OperationStatus.FAILED,
        OperationStatus.CANCELLED,
    ),
    OperationStatus.PLANNED: (
        OperationStatus.AWAITING_AUTHORIZATION,
        OperationStatus.RUNNING,
        OperationStatus.FAILED,
        OperationStatus.CANCELLED,
    ),
    OperationStatus.AWAITING_AUTHORIZATION: (
        OperationStatus.RUNNING,
        OperationStatus.FAILED,
        OperationStatus.CANCELLED,
    ),
    OperationStatus.RUNNING: (
        OperationStatus.SUCCEEDED,
        OperationStatus.FAILED,
        OperationStatus.CANCELLED,
    ),
    # The terminal states have no outgoing transition. A finished
    # operation is finished.
    OperationStatus.SUCCEEDED: (),
    OperationStatus.FAILED: (),
    OperationStatus.CANCELLED: (),
}


class IllegalOperationTransition(RuntimeError):
    """Raised when an operation is asked to make an illegal transition.

    The message names the states, so the audit record shows what was
    attempted.
    """


def can_transition(current: OperationStatus, target: OperationStatus) -> bool:
    """Whether *current* may become *target*."""
    return target in OPERATION_TRANSITIONS.get(current, ())


def new_operation_id() -> str:
    """Return a fresh unique operation identifier."""
    return f"op_{uuid.uuid4().hex}"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@dataclass
class OperationContext:
    """The shared context of one engineering operation.

    Every entry point builds one of these before doing work, so that the
    authorization decision, the execution and the evidence all refer to
    the same identifier.
    """

    operation_type: str
    mode: ExecutionMode
    target: str = ""
    requested_by: str = "unknown"
    operation_id: str = field(default_factory=new_operation_id)
    status: OperationStatus = OperationStatus.PENDING
    preconditions: List[str] = field(default_factory=list)
    authorization_ref: Optional[str] = None
    plan_digest: Optional[str] = None
    started_at: str = field(default_factory=_now)
    completed_at: Optional[str] = None
    result_ref: Optional[str] = None
    evidence_refs: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    # ── lifecycle ───────────────────────────────────────────────────────
    def transition_to(self, target: OperationStatus) -> "OperationContext":
        """Move to *target*, refusing an illegal transition.

        The transition matrix is the only source of truth. A terminal
        operation cannot move again (MEMASSURE-AUD-002 F13).

        Raises:
            IllegalOperationTransition: when the move is not legal.
        """
        if self.status is target:
            return self
        if not can_transition(self.status, target):
            raise IllegalOperationTransition(
                f"an operation in {self.status.value} cannot move to "
                f"{target.value}"
            )
        self.status = target
        return self

    def mark_running(self) -> "OperationContext":
        """Move to RUNNING."""
        return self.transition_to(OperationStatus.RUNNING)

    def mark_planned(self) -> "OperationContext":
        """Move to PLANNED (a plan was produced, nothing was changed)."""
        return self.transition_to(OperationStatus.PLANNED)

    def mark_awaiting_authorization(self) -> "OperationContext":
        """Move to AWAITING_AUTHORIZATION."""
        return self.transition_to(OperationStatus.AWAITING_AUTHORIZATION)

    def mark_succeeded(self, result_ref: Optional[str] = None) -> "OperationContext":
        """Move to SUCCEEDED and stamp the completion time."""
        self.transition_to(OperationStatus.SUCCEEDED)
        self.completed_at = _now()
        if result_ref is not None:
            self.result_ref = result_ref
        return self

    def mark_failed(self, result_ref: Optional[str] = None) -> "OperationContext":
        """Move to FAILED and stamp the completion time."""
        self.transition_to(OperationStatus.FAILED)
        self.completed_at = _now()
        if result_ref is not None:
            self.result_ref = result_ref
        return self

    def mark_cancelled(self) -> "OperationContext":
        """Move to CANCELLED and stamp the completion time."""
        self.transition_to(OperationStatus.CANCELLED)
        self.completed_at = _now()
        return self

    # ── evidence ────────────────────────────────────────────────────────
    def add_evidence(self, evidence_id: str) -> "OperationContext":
        """Link an evidence record to this operation."""
        if evidence_id not in self.evidence_refs:
            self.evidence_refs.append(evidence_id)
        return self

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "operation_id": self.operation_id,
            "operation_type": self.operation_type,
            "mode": self.mode.value,
            "target": self.target,
            "requested_by": self.requested_by,
            "status": self.status.value,
            "preconditions": list(self.preconditions),
            "authorization_ref": self.authorization_ref,
            "plan_digest": self.plan_digest,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "result_ref": self.result_ref,
            "evidence_refs": list(self.evidence_refs),
            "metadata": dict(self.metadata),
        }


__all__ = [
    "ExecutionMode",
    "OperationStatus",
    "OperationContext",
    "new_operation_id",
]
