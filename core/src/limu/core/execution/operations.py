"""The trusted operation registry (REV-007-F02, REV-009-F001, REV-010-F010).

An operation's side-effect capability and implementation identity are
properties of its trusted definition, not of the caller's execution
mode or supplied callable. The implementation identity is a stable
registry key; it is deliberately not inferred from a Python callable's
name, module, code object or path.

The executor still has a legacy callable entry point during the staged
F010 migration. New code must use the implementation identity and
structured arguments; the legacy entry point is removed after all
application use cases have migrated.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, FrozenSet, Iterable, Mapping, Optional

from limu.core.contracts.mode_contract import SideEffect
from limu.core.contracts.operation_types import (
    AGENT_VALIDATE_CONNECTION,
    BACKUP_CREATE,
    BACKUP_VERIFY,
    ENVIRONMENT_DOCTOR,
    ENVIRONMENT_INSPECT,
    MEMORY_E2E,
    MEMORY_RECALL,
    MEMORY_RETAIN,
    MEMORY_UPDATE,
    PROVIDER_BANKS_INSPECT,
    PROVIDER_DEPLOY,
    PROVIDER_DEPLOY_PLAN,
    PROVIDER_DIAGNOSE,
    PROVIDER_INSPECT,
    RESTORE_DRILL,
    TEST_READ,
    WORKFLOW_AUDIT,
    WORKFLOW_LAUNCH,
    WORKFLOW_RELIABILITY,
)


class OperationKind(str, Enum):
    """The historical kind of an operation."""

    READ = "read"
    WRITE = "write"


@dataclass(frozen=True)
class OperationSpec:
    """The trusted definition of one operation type."""

    operation_type: str
    side_effect: SideEffect = SideEffect.WRITE
    implementation_id: Optional[str] = None

    @property
    def kind(self) -> OperationKind:
        return (
            OperationKind.READ
            if self.side_effect in (SideEffect.READ, SideEffect.PURE)
            else OperationKind.WRITE
        )

    @property
    def is_read_only(self) -> bool:
        return self.side_effect in (SideEffect.READ, SideEffect.PURE)


DEFAULT_READ_ONLY_OPERATIONS: FrozenSet[str] = frozenset(
    {
        PROVIDER_INSPECT,
        PROVIDER_DIAGNOSE,
        PROVIDER_BANKS_INSPECT,
        ENVIRONMENT_INSPECT,
        ENVIRONMENT_DOCTOR,
        BACKUP_VERIFY,
        AGENT_VALIDATE_CONNECTION,
        MEMORY_RECALL,
        TEST_READ,
        WORKFLOW_AUDIT,
        WORKFLOW_LAUNCH,
        WORKFLOW_RELIABILITY,
    }
)

DEFAULT_PURE_OPERATIONS: FrozenSet[str] = frozenset({PROVIDER_DEPLOY_PLAN})

# Stable identities are part of the trusted operation contract. These
# identifiers are not executable names and cannot be supplied by a caller.
DEFAULT_IMPLEMENTATION_IDS: Mapping[str, str] = {
    PROVIDER_INSPECT: "provider.inspect.v1",
    PROVIDER_DIAGNOSE: "provider.diagnose.v1",
    PROVIDER_BANKS_INSPECT: "provider.banks.inspect.v1",
    ENVIRONMENT_INSPECT: "environment.inspect.v1",
    ENVIRONMENT_DOCTOR: "environment.doctor.v1",
    BACKUP_VERIFY: "backup.verify.v1",
    AGENT_VALIDATE_CONNECTION: "agent.validate_connection.v1",
    TEST_READ: "test.read.v1",
    WORKFLOW_AUDIT: "workflow.audit.v1",
    WORKFLOW_LAUNCH: "workflow.launch.v1",
    WORKFLOW_RELIABILITY: "workflow.reliability.v1",
    PROVIDER_DEPLOY_PLAN: "provider.deploy.plan.v1",
    PROVIDER_DEPLOY: "provider.deploy.apply.v1",
    BACKUP_CREATE: "backup.create.v1",
    RESTORE_DRILL: "restore.drill.v1",
    MEMORY_E2E: "memory.e2e.v1",
    MEMORY_RECALL: "memory.recall.v1",
    MEMORY_RETAIN: "memory.retain.v1",
    MEMORY_UPDATE: "memory.update.v1",
}


class OperationRegistry:
    """Trusted operation -> capability and implementation identity mapping."""

    def __init__(
        self,
        read_only: Iterable[str] = (),
        pure: Iterable[str] = (),
        implementation_ids: Optional[Mapping[str, str]] = None,
    ) -> None:
        # Single source of truth mapping declared operations to SideEffect.
        # Anything not declared as READ or PURE defaults to WRITE (fail closed).
        side_effects: Dict[str, SideEffect] = {op: SideEffect.READ for op in read_only}
        for op in pure:
            side_effects[op] = SideEffect.PURE
        self._side_effects = side_effects
        self._implementation_ids = dict(implementation_ids or {})

    def is_read_only(self, operation_type: str) -> bool:
        return self.side_effect(operation_type) is SideEffect.READ

    def is_pure(self, operation_type: str) -> bool:
        return self.side_effect(operation_type) is SideEffect.PURE

    def side_effect(self, operation_type: str) -> SideEffect:
        return self._side_effects.get(operation_type, SideEffect.WRITE)

    def implementation_id(self, operation_type: str) -> str:
        """Return the trusted implementation key or fail closed."""
        try:
            return self._implementation_ids[operation_type]
        except KeyError as exc:
            raise ValueError(
                f"operation {operation_type!r} has no trusted implementation "
                "(REV-010-F010)"
            ) from exc

    def spec(self, operation_type: str) -> OperationSpec:
        return OperationSpec(
            operation_type=operation_type,
            side_effect=self.side_effect(operation_type),
            implementation_id=self._implementation_ids.get(operation_type),
        )


def default_operation_registry() -> OperationRegistry:
    """Build the canonical operation contract used by the Executor."""
    return OperationRegistry(
        DEFAULT_READ_ONLY_OPERATIONS,
        DEFAULT_PURE_OPERATIONS,
        DEFAULT_IMPLEMENTATION_IDS,
    )


__all__ = [
    "DEFAULT_IMPLEMENTATION_IDS",
    "DEFAULT_PURE_OPERATIONS",
    "DEFAULT_READ_ONLY_OPERATIONS",
    "OperationKind",
    "OperationRegistry",
    "OperationSpec",
    "default_operation_registry",
]
