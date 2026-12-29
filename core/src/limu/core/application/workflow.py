"""Workflow use cases -- combinations of use cases, not new logic.

MA-006 and NEG-023: *a workflow must not copy a business rule*. The
workflows here are compositions: each step calls a use case and the
workflow aggregates the results. There is no diagnostic logic in this
module, only ordering and aggregation.

The PRD names three workflows:

* ``audit`` -- the environment and provider inspection.
* ``launch`` -- the deployment plan and the readiness checks.
* ``reliability`` -- the backup integrity and the restore verification.

A workflow's result is the aggregate of its steps. The exit code is
derived from the aggregated checks, so a workflow cannot report success
when one of its steps failed.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from limu.core.application import UseCaseContext, UseCaseResult
from limu.core.contracts.operation_types import (
    WORKFLOW_AUDIT,
    WORKFLOW_LAUNCH,
    WORKFLOW_RELIABILITY,
)
from limu.core.domain.check import CheckResult
from limu.core.domain.operation import ExecutionMode


def _aggregate(
    steps: List[tuple[str, UseCaseResult]],
    *,
    operation_type: str,
    context: UseCaseContext,
) -> UseCaseResult:
    """Combine several use-case results into one workflow result.

    The workflow runs inside the executor like any other operation, so
    the workflow itself has an operation id and produces evidence.
    """
    checks: List[Dict[str, Any]] = []
    summary: Dict[str, Any] = {"steps": {}}

    for name, result in steps:
        summary["steps"][name] = {
            "status": result.status,
            "exit_code": int(result.exit_code),
            "evidence_ids": list(result.evidence_ids),
        }
        for item in result.checks:
            checks.append(
                {
                    "name": f"{name}.{item.get('name', 'check')}",
                    "result": item.get("result", "NOT_CHECKED"),
                    "detail": item.get("detail", ""),
                }
            )
        if result.error:
            checks.append(
                {
                    "name": f"{name}.error",
                    "result": CheckResult.FAIL.value,
                    "detail": result.error,
                }
            )

    outcome = context.executor.run(
        operation_type=operation_type,
        mode=ExecutionMode.READ_ONLY,
        target=operation_type,
        implementation_args={"checks": checks, "summary": summary},
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        evidence_type="validation",
        subject=operation_type,
    )
    return UseCaseResult(
        operation_id=outcome.context.operation_id,
        operation_type=outcome.context.operation_type,
        mode=outcome.context.mode.value,
        status=outcome.context.status.value,
        checks=outcome.checks,
        summary=outcome.result.get("summary", {}),
        evidence_ids=outcome.evidence_ids,
        refused=outcome.refused,
        error=outcome.error,
    )


def audit_workflow(
    context: UseCaseContext, *, check_llm: bool = False
) -> UseCaseResult:
    """The environment and provider audit."""
    from limu.core.application.provider import (
        inspect_environment,
        inspect_memory_banks,
        inspect_provider,
    )

    steps = [
        ("environment", inspect_environment(context, check_llm=check_llm)),
        ("provider", inspect_provider(context, check_llm=check_llm)),
        ("banks", inspect_memory_banks(context)),
    ]
    return _aggregate(steps, operation_type=WORKFLOW_AUDIT, context=context)


def launch_workflow(context: UseCaseContext, *, mode: str = "basic") -> UseCaseResult:
    """The deployment readiness workflow: plan first, then the environment."""
    from limu.core.application.deployment import plan_deployment
    from limu.core.application.provider import inspect_environment

    steps = [
        ("plan", plan_deployment(context, mode=mode, plan_only=True)),
        ("environment", inspect_environment(context)),
    ]
    return _aggregate(steps, operation_type=WORKFLOW_LAUNCH, context=context)


def reliability_workflow(
    context: UseCaseContext,
    *,
    mode: str = "basic",
    restore_target: Optional[str] = None,
) -> UseCaseResult:
    """The reliability workflow: read-only backup inventory and integrity check.

    When *restore_target* is given, that target's checksum and manifest
    are verified too. Actual restore drills are side-effecting and must
    be invoked explicitly via ``test_restore`` with an authorization grant
    (PRD-001 §E).
    """
    from limu.core.application.backup import verify_backup

    steps = [
        ("backup", verify_backup(context, target=restore_target, mode=mode)),
    ]
    return _aggregate(steps, operation_type=WORKFLOW_RELIABILITY, context=context)


def _handle_workflow_aggregate(
    _op: Any, args: Dict[str, Any], _runtime: Any
) -> Dict[str, Any]:
    """Return the already-computed workflow aggregation as structured data."""
    checks = args.get("checks", [])
    summary = args.get("summary", {})
    if not isinstance(checks, list) or not isinstance(summary, dict):
        raise TypeError("workflow aggregate arguments have an invalid shape")
    return {"checks": checks, "summary": summary}


def workflow_implementations() -> Dict[str, Any]:
    """Return the trusted handlers for the three workflow operation types."""
    return {
        "workflow.audit.v1": _handle_workflow_aggregate,
        "workflow.launch.v1": _handle_workflow_aggregate,
        "workflow.reliability.v1": _handle_workflow_aggregate,
    }


#: The workflows the CLI exposes.
WORKFLOWS: Dict[str, Callable[..., UseCaseResult]] = {
    "audit": audit_workflow,
    "launch": launch_workflow,
    "reliability": reliability_workflow,
}


def workflow_catalogue() -> List[Dict[str, Any]]:
    """Describe the workflows, their steps and their preconditions."""
    return [
        {
            "name": "audit",
            "steps": ["environment", "provider", "banks"],
            "mode": "read_only",
            "preconditions": ["the provider endpoint is reachable"],
        },
        {
            "name": "launch",
            "steps": ["plan", "environment"],
            "mode": "read_only",
            "preconditions": ["the compose file resolves for the profile"],
        },
        {
            "name": "reliability",
            "steps": ["backup"],
            "mode": "read_only",
            "preconditions": ["a backup directory is configured"],
        },
    ]


__all__ = [
    "audit_workflow",
    "launch_workflow",
    "reliability_workflow",
    "workflow_catalogue",
    "WORKFLOWS",
    "workflow_implementations",
]
