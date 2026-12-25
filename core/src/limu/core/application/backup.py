"""Backup and restore use cases.

Integrity verification, backup creation and isolated restore drills are
implemented by trusted handlers registered at the application composition root.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from limu.core.application import UseCaseContext, UseCaseResult, check
from limu.core.contracts.isolation import ISOLATION_PROOF_KEY, ISOLATION_RESOURCE_KEY
from limu.core.contracts.operation_types import (
    BACKUP_CREATE,
    BACKUP_VERIFY,
    RESTORE_DRILL,
)
from limu.core.domain.check import CheckResult
from limu.core.domain.operation import ExecutionMode

BACKUP_SCOPE = ("backup.read", "backup.write")
RESTORE_SCOPE = ("backup.read", "restore.write")


def _grant_operation_id(
    context: UseCaseContext, grant_id: Optional[str]
) -> Optional[str]:
    """Return the operation id a grant is bound to, if it can be resolved.

    A grant may be bound to the operation id of the authorization
    request it approved (ADR-025). The executor generates a new id when
    none is passed, which would fail the grant binding. Resolve the
    grant's bound id here so the side effect runs under the same
    operation the grant was issued for; when the grant or its binding
    cannot be resolved, return None and let the grant guard refuse.
    """
    if not grant_id:
        return None
    authorization = getattr(context.executor, "authorization", None)
    get_grant = getattr(authorization, "get_grant", None)
    if get_grant is None:
        return None
    grant = get_grant(grant_id)
    return getattr(grant, "operation_id", None) if grant is not None else None


def _handle_verify_backup(
    _op: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    operations = runtime.operations
    target = args.get("target")
    mode = str(args.get("mode", "basic"))
    checks: List[Dict[str, Any]] = []
    summary: Dict[str, Any] = {"mode": mode}
    artifacts = operations.list_backups()
    summary["backup_count"] = len(artifacts)
    if not artifacts:
        checks.append(
            check(
                "backup.inventory",
                CheckResult.NOT_CHECKED,
                "no backup artifact was found to verify",
            )
        )
    else:
        checks.append(
            check(
                "backup.inventory",
                CheckResult.PASS,
                f"{len(artifacts)} backup artifact(s) found",
            )
        )
    problems = operations.verify_backups()
    summary["problems"] = problems
    checks.append(
        check(
            "backup.integrity",
            CheckResult.FAIL if problems else CheckResult.PASS,
            f"{len(problems)} problem(s)" if problems else "all checksums agree",
        )
    )
    if target:
        try:
            verdict = operations.verify_backup(str(target))
            summary["target"] = verdict
            checks.append(
                check(
                    "backup.target",
                    CheckResult.PASS if verdict.get("valid") else CheckResult.FAIL,
                    str(verdict.get("reason", "")) or "verified",
                )
            )
        except Exception as exc:  # noqa: BLE001 - adapter boundary
            checks.append(check("backup.target", CheckResult.FAIL, str(exc)))
    summary["restore_verified"] = False
    summary["note"] = "integrity was verified; restore availability was NOT tested"
    return {"checks": checks, "summary": summary}


def _handle_create_backup(
    _op: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    artifact = runtime.operations.create_backup(label=args.get("label"))
    return {
        "checks": [
            check(
                "backup.create",
                CheckResult.PASS,
                f"backup {artifact.backup_id} created",
            )
        ],
        "summary": {
            "backup": artifact.to_dict(),
            "restore_verified": artifact.restore_verified,
        },
    }


def _handle_test_restore(
    _op: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    target = str(args["target"])
    container_name = str(args.get("container_name", "hindsight-restore-drill"))
    backup_dir = str(args.get("backup_dir") or "")
    result = runtime.operations.test_restore(
        target,
        container_name=container_name,
        backup_dir=backup_dir or None,
    )
    return {
        "checks": [
            check(
                "restore.drill",
                CheckResult.PASS if result.ok else CheckResult.FAIL,
                result.detail,
            )
        ],
        "summary": {
            "drill": result.report,
            "restore_verified": result.restore_verified,
        },
    }


def verify_backup(
    context: UseCaseContext,
    *,
    target: Optional[str] = None,
    mode: str = "basic",
) -> UseCaseResult:
    """Verify backup integrity without claiming restore availability."""
    outcome = context.executor.run(
        operation_type=BACKUP_VERIFY,
        mode=ExecutionMode.READ_ONLY,
        target=target or mode,
        implementation_args={"target": target, "mode": mode},
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        evidence_type="backup_restore",
        subject="backup integrity",
    )
    return _to_result(outcome)


def create_backup(
    context: UseCaseContext,
    *,
    label: Optional[str] = None,
    mode: str = "basic",
    grant_id: Optional[str] = None,
) -> UseCaseResult:
    """Create a backup under an authorization grant."""
    plan = {
        "operation": "backup.create",
        "target": mode,
        "label": label or "",
        "mode": mode,
    }
    outcome = context.executor.run(
        operation_type=BACKUP_CREATE,
        mode=ExecutionMode.APPLY,
        target=mode,
        implementation_args={"label": label},
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        plan=plan,
        scope=list(BACKUP_SCOPE),
        grant_id=grant_id,
        operation_id=_grant_operation_id(context, grant_id),
        evidence_type="backup_restore",
        subject="backup creation",
    )
    return _to_result(outcome)


def test_restore(
    context: UseCaseContext,
    *,
    target: str,
    mode: str = "basic",
    container_name: str = "hindsight-restore-drill",
    grant_id: Optional[str] = None,
) -> UseCaseResult:
    """Prove a backup can be restored into a disposable target."""
    container_resource = f"container:{container_name}"
    plan = {
        "operation": "restore.drill",
        "target": target,
        "mode": mode,
        "container": container_name,
    }
    outcome = context.executor.run(
        operation_type=RESTORE_DRILL,
        mode=ExecutionMode.ISOLATED_TEST,
        target=target,
        implementation_args={
            "target": target,
            "backup_dir": str(Path.home() / ".hindsight" / "backups" / target),
            "container_name": container_name,
        },
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        plan=plan,
        scope=list(RESTORE_SCOPE),
        grant_id=grant_id,
        operation_id=_grant_operation_id(context, grant_id),
        preconditions=[
            "the restore target is a disposable container",
            "the source deployment is not modified",
        ],
        evidence_type="backup_restore",
        subject="restore drill",
        metadata={
            ISOLATION_PROOF_KEY: context.provider.isolation_proof(container_resource),
            ISOLATION_RESOURCE_KEY: container_resource,
        },
    )
    return _to_result(outcome)


def backup_implementations() -> Dict[str, Any]:
    """Return fixed backup handlers for trusted composition."""
    return {
        "backup.verify.v1": _handle_verify_backup,
        "backup.create.v1": _handle_create_backup,
        "restore.drill.v1": _handle_test_restore,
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


__all__ = ["verify_backup", "create_backup", "test_restore", "backup_implementations"]
