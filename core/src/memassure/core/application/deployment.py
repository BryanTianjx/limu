"""Deployment planning and execution.

The deployment use case is the clearest example of the Plan / Apply split
that the audit requires (MA-001):

* in ``PLAN`` mode it computes what would change and produces a plan
  with a digest. It changes nothing.
* in ``APPLY`` mode it executes an approved plan, and the executor
  requires a grant whose ``plan_digest`` matches the plan being applied.

The plan is deliberately a *description*, not a script. What it contains
is what the operator needs to decide, plus enough structure that a
change to any of it changes the digest and invalidates the approval.

**The digest must be reproducible.** The plan is computed from the
deployment assets, not from anything that varies between two runs of the
same command, so the operator can:

1. run ``memassure provider deploy --plan`` and read the plan digest,
2. ``memassure auth request`` with that same plan,
3. ``memassure auth approve`` it,
4. run ``memassure provider deploy --apply --grant <id>``.

and have the grant match. That is why the plan contains no timestamps,
no generated identifiers and no absolute temporary paths: anything that
changed between step 1 and step 4 would silently invalidate the
approval.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from memassure.core.application import UseCaseContext, UseCaseResult, check
from memassure.core.contracts.operation_types import PROVIDER_DEPLOY, PROVIDER_DEPLOY_PLAN
from memassure.core.authorization import plan_digest
from memassure.core.domain.check import CheckResult
from memassure.core.domain.operation import ExecutionMode

#: The scope a deployment apply needs authorized.
DEPLOY_SCOPE = ("deployment.apply",)

#: The operation type of the *plan* half of a deployment.
#:
#: REV-009-F001: the plan and the apply are two different operations.
#: The plan is declared pure (it only describes what would change), so
#: it may run in PLAN mode; the apply is a write, so it needs a grant.
#: Before this split, both used ``provider.deploy`` and the mode alone
#: decided whether a grant was needed.
DEPLOY_PLAN_OPERATION = PROVIDER_DEPLOY_PLAN

#: The operation type of the *apply* half of a deployment.
DEPLOY_APPLY_OPERATION = PROVIDER_DEPLOY


def build_deployment_plan(mode: str, operations: Any) -> Dict[str, Any]:
    """Compute the deployment plan for *mode*.

    The plan is a description of the deployment that would result. It
    contains the parts a reviewer needs to check: the profile, the
    services, the ports and the image reference.

    The provider computes it; the application layer only shapes it into
    the plan structure that the authorization digest is computed over.
    """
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
    """The digest of the deployment plan for *mode*.

    Exposed so that the CLI can print the digest the operator needs to
    put into the authorization request, and so that the request and the
    apply agree on what "the plan" is.
    """
    return plan_digest(build_deployment_plan(mode, operations))


def plan_deployment(
    context: UseCaseContext,
    *,
    mode: str = "basic",
    plan_only: bool = True,
    grant_id: Optional[str] = None,
) -> UseCaseResult:
    """Plan or apply a provider deployment.

    Args:
        context: the use-case collaborators.
        mode: the deployment profile.
        plan_only: when true, compute the plan and change nothing.
        grant_id: the authorization grant covering the apply.

    Returns:
        The result of the operation.
    """
    plan = build_deployment_plan(mode, context.operations)
    digest = plan_digest(plan)
    execution_mode = ExecutionMode.PLAN if plan_only else ExecutionMode.APPLY

    def body(_op: Any) -> Dict[str, Any]:
        if plan_only:
            plan_checks = [
                check(
                    "deployment.plan",
                    CheckResult.PASS,
                    f"plan for mode {mode} computed; nothing was changed",
                    plan_digest=digest,
                )
            ]
            return {
                "checks": plan_checks,
                "summary": {"plan": plan, "plan_digest": digest, "applied": False},
            }

        checks: List[Dict[str, Any]] = []
        summary: Dict[str, Any] = {
            "plan": plan,
            "plan_digest": digest,
            "applied": False,
        }

        try:
            context.operations.apply_deployment(mode)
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
            checks.append(
                check("deployment.apply", CheckResult.FAIL, str(exc))
            )
        return {"checks": checks, "summary": summary}

    outcome = context.executor.run(
        # REV-009-F001: the plan and the apply are distinct operation
        # types, so the Executor can tell from the *trusted registry*
        # whether the operation may run in this mode. The plan is
        # pure; the apply is a write and needs a grant.
        operation_type=(
            DEPLOY_PLAN_OPERATION if plan_only else DEPLOY_APPLY_OPERATION
        ),
        mode=execution_mode,
        target=mode,
        body=body,
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        plan=plan,
        scope=list(DEPLOY_SCOPE) if not plan_only else [],
        grant_id=grant_id,
        preconditions=[
            "the compose file resolves for the selected mode",
            "the image reference is pinned",
        ],
        evidence_type="execution",
        subject=f"deployment {mode}",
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


__all__ = [
    "plan_deployment",
    "build_deployment_plan",
    "deployment_plan_digest",
    "DEPLOY_SCOPE",
]
