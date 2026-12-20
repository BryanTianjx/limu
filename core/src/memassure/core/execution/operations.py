"""The trusted operation registry (REV-007-F02, REV-009-F001).

An operation's side-effect capability is a property of the operation
definition, not of the caller's execution mode or of an injectable
policy. :class:`OperationRegistry` is the trusted mapping from an
operation type to the side effect it is allowed to have.

The defaults list the inspection/verification verbs that genuinely do
not write. Every other operation is ``WRITE`` and therefore requires a
grant, even in ``READ_ONLY`` mode: a write must not be able to masquerade
as a read (NEG-REV007-007/009). A composition root that needs a new
read-only operation adds it here in trusted code, not at the Executor
call site, because a caller that can construct the Executor can also
construct a permissive registry.

REV-009-F001 adds the second half of that rule. The registry now binds
not only "does this type write" but "what side effect does this type
*declare*", and the Executor checks the declaration against the
contract of the mode the operation runs in:

* an operation type declared ``PURE`` may run in ``PLAN``;
* an operation type declared ``READ`` may run in ``READ_ONLY``;
* an operation type declared ``WRITE`` may only run in ``APPLY`` or
  ``ISOLATED_TEST``.

So a caller can neither pair a write operation type with a "read-only"
mode, nor pair a write operation type with a PLAN mode: the pair is
refused before the body runs. The declaration lives in trusted code, so
a caller cannot declare ``memory.deploy`` to be pure.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import FrozenSet, Iterable

from memassure.core.contracts.mode_contract import SideEffect
from memassure.core.contracts.operation_types import (
    AGENT_VALIDATE_CONNECTION,
    BACKUP_VERIFY,
    ENVIRONMENT_DOCTOR,
    ENVIRONMENT_INSPECT,
    PROVIDER_BANKS_INSPECT,
    PROVIDER_DIAGNOSE,
    PROVIDER_DEPLOY_PLAN,
    PROVIDER_INSPECT,
    TEST_READ,
    WORKFLOW_AUDIT,
    WORKFLOW_LAUNCH,
    WORKFLOW_RELIABILITY,
)


class OperationKind(str, Enum):
    """The historical kind of an operation.

    Kept for the callers that distinguish read from write; the
    authoritative capability is :attr:`OperationSpec.side_effect`.
    """

    READ = "read"
    WRITE = "write"


@dataclass(frozen=True)
class OperationSpec:
    """The trusted definition of one operation type."""

    operation_type: str
    side_effect: SideEffect = SideEffect.WRITE

    @property
    def kind(self) -> OperationKind:
        """The read/write kind of this operation."""
        return (
            OperationKind.READ
            if self.side_effect in (SideEffect.READ, SideEffect.PURE)
            else OperationKind.WRITE
        )

    @property
    def is_read_only(self) -> bool:
        """Whether this operation may run without a grant."""
        return self.side_effect in (SideEffect.READ, SideEffect.PURE)


#: Inspection/verification operations that do not change state.
#:
#: M1-01: the names come from
#: :mod:`memassure.core.contracts.operation_types`, so the call sites
#: and this registry cannot drift apart. The three workflow operation
#: types are here because a workflow only aggregates the results of
#: the use cases it calls and writes nothing of its own -- before
#: M1-01 they were missing, so every workflow was treated as a write
#: and refused by the mode contract.
DEFAULT_READ_ONLY_OPERATIONS: FrozenSet[str] = frozenset(
    {
        PROVIDER_INSPECT,
        PROVIDER_DIAGNOSE,
        PROVIDER_BANKS_INSPECT,
        ENVIRONMENT_INSPECT,
        ENVIRONMENT_DOCTOR,
        BACKUP_VERIFY,
        AGENT_VALIDATE_CONNECTION,
        TEST_READ,
        WORKFLOW_AUDIT,
        WORKFLOW_LAUNCH,
        WORKFLOW_RELIABILITY,
    }
)

#: Operations that only compute a description and change nothing.
#:
#: These are the operations that may run in ``PLAN`` mode. The list is
#: explicit rather than derived: "computes a plan" is a claim about a
#: specific operation, and an operation nobody declared pure must not
#: be treated as pure by accident.
DEFAULT_PURE_OPERATIONS: FrozenSet[str] = frozenset(
    {
        PROVIDER_DEPLOY_PLAN,
    }
)


class OperationRegistry:
    """The trusted operation -> side-effect mapping."""

    def __init__(
        self,
        read_only: Iterable[str] = (),
        pure: Iterable[str] = (),
    ) -> None:
        self._read_only: FrozenSet[str] = frozenset(read_only)
        self._pure: FrozenSet[str] = frozenset(pure)

    def is_read_only(self, operation_type: str) -> bool:
        """Whether *operation_type* is trusted not to change state."""
        return operation_type in self._read_only

    def is_pure(self, operation_type: str) -> bool:
        """Whether *operation_type* is trusted to only compute."""
        return operation_type in self._pure

    def side_effect(self, operation_type: str) -> SideEffect:
        """The declared side effect of *operation_type*.

        An operation nobody declared is ``WRITE``: the safe default is
        the restrictive one, so an undeclared operation cannot be run
        in a mode that permits no change.
        """
        if operation_type in self._pure:
            return SideEffect.PURE
        if operation_type in self._read_only:
            return SideEffect.READ
        return SideEffect.WRITE

    def spec(self, operation_type: str) -> OperationSpec:
        return OperationSpec(
            operation_type=operation_type,
            side_effect=self.side_effect(operation_type),
        )


def default_operation_registry() -> OperationRegistry:
    """The registry the Executor uses unless trusted code replaces it.

    The registry is deliberately not a constructor argument: an object
    that can construct an Executor can construct a permissive one, and
    the security decision must not depend on that.
    """
    return OperationRegistry(DEFAULT_READ_ONLY_OPERATIONS, DEFAULT_PURE_OPERATIONS)


__all__ = [
    "DEFAULT_PURE_OPERATIONS",
    "DEFAULT_READ_ONLY_OPERATIONS",
    "OperationKind",
    "OperationRegistry",
    "OperationSpec",
    "default_operation_registry",
]
