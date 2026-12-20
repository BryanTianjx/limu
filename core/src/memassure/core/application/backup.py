"""Backup and restore use cases.

The distinction the audit insists on (PRD-001 §E, R11-T13): **backup
integrity and restore availability are different claims.** A checksum
proves the file is intact; only a drill proves the backup can be
restored. So this module keeps them apart:

* :func:`verify_backup` -- integrity only. Read-only.
* :func:`test_restore` -- a real restore into an isolated target. A
  controlled side effect, and therefore gated.
* :func:`create_backup` -- writes a new backup. Gated.

A report that says "backup verified" without saying "restore verified"
is not allowed to imply the second.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from memassure.core.application import UseCaseContext, UseCaseResult, check
from memassure.core.contracts.operation_types import BACKUP_CREATE, BACKUP_VERIFY, RESTORE_DRILL
from memassure.core.domain.check import CheckResult
from memassure.core.domain.operation import ExecutionMode

#: The scope names a backup or restore operation needs authorized.
BACKUP_SCOPE = ("backup.read", "backup.write")
RESTORE_SCOPE = ("backup.read", "restore.write")


def verify_backup(
    context: UseCaseContext,
    *,
    target: Optional[str] = None,
    mode: str = "basic",
) -> UseCaseResult:
    """Verify the *integrity* of backups.

    This does not prove that a backup can be restored. It proves that the
    artifact and its checksum agree.
    """
    def body(_op: Any) -> Dict[str, Any]:
        operations = context.operations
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
                verdict = operations.verify_backup(target)
                summary["target"] = verdict
                checks.append(
                    check(
                        "backup.target",
                        CheckResult.PASS if verdict.get("valid") else CheckResult.FAIL,
                        str(verdict.get("reason", "")) or "verified",
                    )
                )
            except Exception as exc:  # noqa: BLE001 - adapter boundary
                checks.append(
                    check("backup.target", CheckResult.FAIL, str(exc))
                )

        summary["restore_verified"] = False
        summary["note"] = (
            "integrity was verified; restore availability was NOT tested"
        )
        return {"checks": checks, "summary": summary}

    outcome = context.executor.run(
        operation_type=BACKUP_VERIFY,
        mode=ExecutionMode.READ_ONLY,
        target=target or mode,
        body=body,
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
    """Create a new backup.

    This writes to the deployment's backup directory, so it needs a grant.
    """
    plan = {"operation": "backup.create", "label": label or "", "mode": mode}

    def body(_op: Any) -> Dict[str, Any]:
        artifact = context.operations.create_backup(label=label)
        checks = [
            check(
                "backup.create",
                CheckResult.PASS,
                f"backup {artifact.backup_id} created",
            )
        ]
        return {
            "checks": checks,
            "summary": {
                "backup": artifact.to_dict(),
                "restore_verified": artifact.restore_verified,
            },
        }

    outcome = context.executor.run(
        operation_type=BACKUP_CREATE,
        mode=ExecutionMode.APPLY,
        target=mode,
        body=body,
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        plan=plan,
        scope=list(BACKUP_SCOPE),
        grant_id=grant_id,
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
    """Prove a backup can be restored -- in an isolated target.

    The drill restores into a throwaway container, never over the
    production deployment (ADR-020).
    """
    plan = {
        "operation": "restore.drill",
        "target": target,
        "mode": mode,
        "container": container_name,
    }

    def body(_op: Any) -> Dict[str, Any]:
        result = context.operations.test_restore(
            target, container_name=container_name
        )
        checks = [
            check(
                "restore.drill",
                CheckResult.PASS if result.ok else CheckResult.FAIL,
                result.detail,
            )
        ]
        return {
            "checks": checks,
            "summary": {
                "drill": result.report,
                "restore_verified": result.restore_verified,
            },
        }

    outcome = context.executor.run(
        operation_type=RESTORE_DRILL,
        mode=ExecutionMode.ISOLATED_TEST,
        target=target,
        body=body,
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        plan=plan,
        scope=list(RESTORE_SCOPE),
        grant_id=grant_id,
        preconditions=[
            "the restore target is a disposable container",
            "the source deployment is not modified",
        ],
        evidence_type="backup_restore",
        subject="restore drill",
    )
    return _to_result(outcome)


def _to_result(outcome: Any) -> UseCaseResult:
    """Convert an execution outcome into the shared use-case result."""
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


__all__ = ["verify_backup", "create_backup", "test_restore"]
