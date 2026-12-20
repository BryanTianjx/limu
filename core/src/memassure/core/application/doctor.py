"""The doctor use case -- local prerequisites."""

from __future__ import annotations

import shutil
import sys
from typing import Any, Dict, List, Tuple

from memassure.core.application import UseCaseContext, UseCaseResult, check
from memassure.core.contracts.operation_types import ENVIRONMENT_DOCTOR
from memassure.core.domain.check import CheckResult
from memassure.core.domain.operation import ExecutionMode

MINIMUM_PYTHON: Tuple[int, int] = (3, 12)


def _handle_doctor(_op: Any, _args: Dict[str, Any], runtime: Any) -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []
    py_ok = sys.version_info >= MINIMUM_PYTHON
    checks.append(
        check(
            "python",
            CheckResult.PASS if py_ok else CheckResult.FAIL,
            ".".join(str(part) for part in sys.version_info[:3]),
            minimum=".".join(str(part) for part in MINIMUM_PYTHON),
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
        tree = runtime.operations.deployment_tree()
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


def doctor(context: UseCaseContext) -> UseCaseResult:
    """Check local prerequisites through the trusted execution boundary."""
    outcome = context.executor.run(
        operation_type=ENVIRONMENT_DOCTOR,
        mode=ExecutionMode.READ_ONLY,
        target="local",
        implementation_args={},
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


def doctor_implementations() -> Dict[str, Any]:
    """Return the fixed local doctor handler."""
    return {"environment.doctor.v1": _handle_doctor}


__all__ = ["doctor", "MINIMUM_PYTHON", "doctor_implementations"]
