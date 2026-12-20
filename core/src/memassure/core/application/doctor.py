"""The doctor use case -- local prerequisites.

This is the one inspection that does not need a running deployment. It
checks the things that must be true before anything else can work: the
Python version, Docker's presence, and the provider's deployment tree.

The deployment-tree check belongs to the provider, because only the
provider knows where its assets are installed. The CLI therefore asks
through the operations Port rather than reaching for a provider module
(ADR-023 §3).
"""
from __future__ import annotations

import shutil
import sys
from typing import Any, Dict, List

from memassure.core.application import UseCaseContext, UseCaseResult, check
from memassure.core.contracts.operation_types import ENVIRONMENT_DOCTOR
from memassure.core.domain.check import CheckResult
from memassure.core.domain.operation import ExecutionMode

#: The minimum Python version the toolkit supports.
MINIMUM_PYTHON = (3, 12)


def doctor(context: UseCaseContext) -> UseCaseResult:
    """Check the local prerequisites.

    Args:
        context: the use-case collaborators.

    Returns:
        The result of the check.
    """

    def body(_op: Any) -> Dict[str, Any]:
        checks: List[Dict[str, Any]] = []

        py_ok = sys.version_info >= MINIMUM_PYTHON
        checks.append(
            check(
                "python",
                CheckResult.PASS if py_ok else CheckResult.FAIL,
                ".".join(str(p) for p in sys.version_info[:3]),
                minimum=".".join(str(p) for p in MINIMUM_PYTHON),
            )
        )

        docker = shutil.which("docker")
        checks.append(
            check(
                "docker",
                CheckResult.PASS if docker else CheckResult.NOT_CHECKED,
                docker or "docker was not found on PATH",
            )
        )

        try:
            tree = context.operations.deployment_tree()
        except Exception as exc:  # noqa: BLE001 - a missing provider is a finding
            tree = {"installed": False, "detail": str(exc)}

        checks.append(
            check(
                "deployment",
                CheckResult.PASS if tree.get("installed") else CheckResult.FAIL,
                tree.get("detail", ""),
                compose_file=tree.get("compose_file", ""),
            )
        )

        return {"checks": checks, "summary": {}}

    outcome = context.executor.run(
        operation_type=ENVIRONMENT_DOCTOR,
        mode=ExecutionMode.READ_ONLY,
        target="local",
        body=body,
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        evidence_type="environment",
        subject="local prerequisites",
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


__all__ = ["doctor", "MINIMUM_PYTHON"]
