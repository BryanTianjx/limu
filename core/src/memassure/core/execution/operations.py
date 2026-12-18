"""The trusted operation registry (REV-007-F02).

An operation's side-effect capability is a property of the operation
definition, not of the caller's execution mode or of an injectable
policy. :class:`OperationRegistry` is the trusted mapping from an
operation type to whether it can change state.

The defaults list the inspection/verification verbs that genuinely do
not write. Every other operation is ``WRITE`` and therefore requires a
grant, even in ``READ_ONLY`` mode: a write must not be able to masquerade
as a read (NEG-REV007-007/009). A composition root that needs a new
read-only operation adds it here in trusted code, not at the Executor
call site, because a caller that can construct the Executor can also
construct a permissive registry.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import FrozenSet, Iterable


class SideEffect(str, Enum):
    READ = "read"
    WRITE = "write"


@dataclass(frozen=True)
class OperationSpec:
    """The trusted definition of one operation type."""

    operation_type: str
    side_effect: SideEffect = SideEffect.WRITE


#: Inspection/verification operations that do not change state.
DEFAULT_READ_ONLY_OPERATIONS: FrozenSet[str] = frozenset(
    {
        "provider.inspect",
        "provider.diagnose",
        "provider.banks.inspect",
        "environment.inspect",
        "environment.doctor",
        "backup.verify",
        "agent.validate_connection",
        "test.read",
    }
)


class OperationRegistry:
    """The trusted operation -> side-effect mapping."""

    def __init__(self, read_only: Iterable[str] = ()) -> None:
        self._read_only: FrozenSet[str] = frozenset(read_only)

    def is_read_only(self, operation_type: str) -> bool:
        """Whether *operation_type* is trusted not to change state."""
        return operation_type in self._read_only

    def spec(self, operation_type: str) -> OperationSpec:
        return OperationSpec(
            operation_type=operation_type,
            side_effect=(
                SideEffect.READ
                if operation_type in self._read_only
                else SideEffect.WRITE
            ),
        )


def default_operation_registry() -> OperationRegistry:
    """The registry the Executor uses unless trusted code replaces it.

    The registry is deliberately not a constructor argument: an object
    that can construct an Executor can construct a permissive one, and
    the security decision must not depend on that.
    """
    return OperationRegistry(DEFAULT_READ_ONLY_OPERATIONS)
