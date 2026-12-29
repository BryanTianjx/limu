"""Deployment planning and execution with distinct trusted PLAN/APPLY handlers."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from limu.core.application import (
    UseCaseContext,
    UseCaseResult,
    check,
    grant_operation_id,
)
from limu.core.contracts.operation_types import (
    PROVIDER_DEPLOY,
    PROVIDER_DEPLOY_PLAN,
)
from limu.core.authorization import plan_digest
from limu.core.domain.check import CheckResult
from limu.core.domain.operation import ExecutionMode

DEPLOY_SCOPE = ("deployment.apply",)
DEPLOY_PLAN_OPERATION = PROVIDER_DEPLOY_PLAN
DEPLOY_APPLY_OPERATION = PROVIDER_DEPLOY


def build_deployment_plan(mode: str, operations: Any) -> Dict[str, Any]:
    """Build the deterministic deployment plan used by authorization."""
    provider_plan = operations.plan_deployment(mode)
    plan: Dict[str, Any] = {
        "operation": "provider.deploy",
        "mode": mode,
        "project_name": provider_plan.project_name,
        "compose_file": provider_plan.compose_file,
        "services": list(provider_plan.services),
        "ports": dict(provider_plan.ports),
        "image": provider_plan.image,
    }
    if provider_plan.error:
        plan["error"] = provider_plan.error
    return plan


def deployment_plan_digest(mode: str, operations: Any) -> str:
    """Return the authorization digest for a deployment plan."""
    return plan_digest(build_deployment_plan(mode, operations))


def _handle_deployment_plan(
    _op: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    mode = str(args.get("mode", "basic"))
    plan = build_deployment_plan(mode, runtime.operations)
    digest = plan_digest(plan)
    return {
        "checks": [
            check(
                "deployment.plan",
                CheckResult.PASS,
                f"plan for mode {mode} computed; nothing was changed",
                plan_digest=digest,
            )
        ],
        "summary": {"plan": plan, "plan_digest": digest, "applied": False},
    }


def _handle_deployment_apply(
    operation: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    mode = str(args.get("mode", "basic"))
    plan = build_deployment_plan(mode, runtime.operations)
    digest = plan_digest(plan)
    checks: List[Dict[str, Any]] = []
    summary: Dict[str, Any] = {
        "plan": plan,
        "plan_digest": digest,
        "applied": False,
    }
    # The authorization digest was computed before the guard pipeline.
    # Re-check the current deployment plan immediately before applying so
    # a changed compose/image/service definition cannot be applied under a
    # grant for a stale plan.
    if digest != operation.plan_digest:
        return {
            "checks": [
                check(
                    "deployment.plan",
                    CheckResult.FAIL,
                    "deployment plan changed after authorization; refusing to apply",
                    authorized_plan_digest=operation.plan_digest,
                    current_plan_digest=digest,
                )
            ],
            "summary": summary,
        }
    try:
        runtime.operations.apply_deployment(mode)
        checks.append(
            check(
                "deployment.apply",
                CheckResult.PASS,
                f"compose project {plan.get('project_name', '')} started",
                plan_digest=digest,
            )
        )
        summary["applied"] = True
    except Exception as exc:  # noqa: BLE001 - adapter boundary
        checks.append(check("deployment.apply", CheckResult.FAIL, str(exc)))
    return {"checks": checks, "summary": summary}


def plan_deployment(
    context: UseCaseContext,
    *,
    mode: str = "basic",
    plan_only: bool = True,
    grant_id: Optional[str] = None,
    operation_id: Optional[str] = None,
) -> UseCaseResult:
    """Plan or apply a provider deployment via distinct operation types."""
    plan = build_deployment_plan(mode, context.operations)
    execution_mode = ExecutionMode.PLAN if plan_only else ExecutionMode.APPLY
    bound_operation_id = (
        None
        if plan_only
        else (operation_id or grant_operation_id(context, grant_id))
    )
    outcome = context.executor.run(
        operation_type=DEPLOY_PLAN_OPERATION if plan_only else DEPLOY_APPLY_OPERATION,
        mode=execution_mode,
        target=mode,
        implementation_args={"mode": mode},
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        plan=plan,
        scope=list(DEPLOY_SCOPE) if not plan_only else [],
        grant_id=grant_id,
        operation_id=bound_operation_id,
        preconditions=[
            "the compose file resolves for the selected mode",
            "the image reference is pinned",
        ],
        evidence_type="execution",
        subject=f"deployment {mode}",
    )
    return _to_result(outcome)


def deployment_implementations() -> Dict[str, Any]:
    """Return separate pure-plan and side-effecting apply handlers."""
    return {
        "provider.deploy.plan.v1": _handle_deployment_plan,
        "provider.deploy.apply.v1": _handle_deployment_apply,
    }


def _to_result(outcome: Any) -> UseCaseResult:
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


__all__ = [
    "plan_deployment",
    "build_deployment_plan",
    "deployment_plan_digest",
    "deployment_implementations",
    "DEPLOY_SCOPE",
]
