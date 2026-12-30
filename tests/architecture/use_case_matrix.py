"""Data-driven internal Use Case matrix (M1-02).

Enumerates every internal application use case so tests drive all of them
through the shared ``Executor`` / ``AuthorizationService`` / ``EvidenceStore``
surface rather than sampling entry points ad hoc.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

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
    WORKFLOW_AUDIT,
    WORKFLOW_LAUNCH,
    WORKFLOW_RELIABILITY,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
APPLICATION_DIR = REPO_ROOT / "core" / "src" / "limu" / "core" / "application"


@dataclass(frozen=True)
class UseCaseSpec:
    """One row of the canonical application use-case matrix."""

    use_case: str
    callable_ref: str
    operation_type: Optional[str]
    mode: str  # read_only | plan | apply | isolated_test | none
    side_effecting: bool
    requires_grant: bool
    produces_evidence: bool
    default_kwargs: Dict[str, Any] = field(default_factory=dict)


USE_CASE_MATRIX: Tuple[UseCaseSpec, ...] = (
    UseCaseSpec(
        use_case="doctor",
        callable_ref="limu.core.application.doctor:doctor",
        operation_type=ENVIRONMENT_DOCTOR,
        mode="read_only",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
    ),
    UseCaseSpec(
        use_case="inspect_environment",
        callable_ref="limu.core.application.provider:inspect_environment",
        operation_type=ENVIRONMENT_INSPECT,
        mode="read_only",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
    ),
    UseCaseSpec(
        use_case="inspect_provider",
        callable_ref="limu.core.application.provider:inspect_provider",
        operation_type=PROVIDER_INSPECT,
        mode="read_only",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
    ),
    UseCaseSpec(
        use_case="diagnose_provider",
        callable_ref="limu.core.application.provider:diagnose_provider",
        operation_type=PROVIDER_DIAGNOSE,
        mode="read_only",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
    ),
    UseCaseSpec(
        use_case="inspect_memory_banks",
        callable_ref="limu.core.application.provider:inspect_memory_banks",
        operation_type=PROVIDER_BANKS_INSPECT,
        mode="read_only",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
    ),
    UseCaseSpec(
        use_case="validate_agent_connection",
        callable_ref="limu.core.application.integration:validate_agent_connection",
        operation_type=AGENT_VALIDATE_CONNECTION,
        mode="read_only",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
    ),
    UseCaseSpec(
        use_case="verify_backup",
        callable_ref="limu.core.application.backup:verify_backup",
        operation_type=BACKUP_VERIFY,
        mode="read_only",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
    ),
    UseCaseSpec(
        use_case="create_backup",
        callable_ref="limu.core.application.backup:create_backup",
        operation_type=BACKUP_CREATE,
        mode="apply",
        side_effecting=True,
        requires_grant=True,
        produces_evidence=True,
    ),
    UseCaseSpec(
        use_case="test_restore",
        callable_ref="limu.core.application.backup:test_restore",
        operation_type=RESTORE_DRILL,
        mode="isolated_test",
        side_effecting=True,
        requires_grant=True,
        produces_evidence=True,
        default_kwargs={"target": "backup-probe"},
    ),
    UseCaseSpec(
        use_case="plan_deployment(plan)",
        callable_ref="limu.core.application.deployment:plan_deployment",
        operation_type=PROVIDER_DEPLOY_PLAN,
        mode="plan",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
        default_kwargs={"plan_only": True},
    ),
    UseCaseSpec(
        use_case="plan_deployment(apply)",
        callable_ref="limu.core.application.deployment:plan_deployment",
        operation_type=PROVIDER_DEPLOY,
        mode="apply",
        side_effecting=True,
        requires_grant=True,
        produces_evidence=True,
        default_kwargs={"plan_only": False},
    ),
    UseCaseSpec(
        use_case="run_memory_e2e_test",
        callable_ref="limu.core.application.integration:run_memory_e2e_test",
        operation_type=MEMORY_E2E,
        mode="isolated_test",
        side_effecting=True,
        requires_grant=True,
        produces_evidence=True,
        default_kwargs={"bank_id": "limu-e2e-test"},
    ),
    UseCaseSpec(
        use_case="audit_workflow",
        callable_ref="limu.core.application.workflow:audit_workflow",
        operation_type=WORKFLOW_AUDIT,
        mode="read_only",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
    ),
    UseCaseSpec(
        use_case="launch_workflow",
        callable_ref="limu.core.application.workflow:launch_workflow",
        operation_type=WORKFLOW_LAUNCH,
        mode="read_only",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
    ),
    UseCaseSpec(
        use_case="reliability_workflow",
        callable_ref="limu.core.application.workflow:reliability_workflow",
        operation_type=WORKFLOW_RELIABILITY,
        mode="read_only",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
    ),
    UseCaseSpec(
        use_case="recall_memory",
        callable_ref="limu.core.application.memory:recall_memory",
        operation_type=MEMORY_RECALL,
        mode="read_only",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
        default_kwargs={"namespace": "agent:core:matrix", "query": "probe"},
    ),
    UseCaseSpec(
        use_case="retain_memory",
        callable_ref="limu.core.application.memory:retain_memory",
        operation_type=MEMORY_RETAIN,
        mode="apply",
        side_effecting=True,
        requires_grant=True,
        produces_evidence=True,
        default_kwargs={"namespace": "agent:core:matrix", "content": "probe decision"},
    ),
    UseCaseSpec(
        use_case="update_memory",
        callable_ref="limu.core.application.memory:update_memory",
        operation_type=MEMORY_UPDATE,
        mode="apply",
        side_effecting=True,
        requires_grant=True,
        produces_evidence=True,
        default_kwargs={
            "namespace": "agent:core:matrix",
            "memory_id": "mem-1",
            "state": "invalidated",
        },
    ),
    UseCaseSpec(
        use_case="build_report",
        callable_ref="limu.core.application.report:build_report",
        operation_type=None,
        mode="none",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=False,
    ),
)


def discover_executor_use_cases() -> Tuple[str, ...]:
    """Return every public application function that invokes ``executor.run``."""
    found = []
    for path in sorted(APPLICATION_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        mod = f"limu.core.application.{path.stem}"
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
                src = (
                    ast.get_source_segment(path.read_text(encoding="utf-8"), node) or ""
                )
                if ".executor.run(" in src:
                    found.append(f"{mod}:{node.name}")
    return tuple(sorted(found))


__all__ = ["UseCaseSpec", "USE_CASE_MATRIX", "discover_executor_use_cases"]
