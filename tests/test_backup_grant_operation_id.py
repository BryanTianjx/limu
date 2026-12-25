from types import SimpleNamespace

from limu.core.application import UseCaseContext
from limu.core.application.backup import create_backup, test_restore as run_test_restore


class _Grant:
    def __init__(self, operation_id: str) -> None:
        self.operation_id = operation_id


class _Authorization:
    def __init__(self) -> None:
        self.grants = {
            "g1": _Grant("op_grant"),
            "g2": _Grant("op_restore"),
        }

    def get_grant(self, grant_id: str):
        return self.grants.get(grant_id)


class _Provider:
    def isolation_proof(self, resource: str) -> dict:
        return {"resource": resource, "issuer": "limu-local", "signature": "test"}


class _Executor:
    def __init__(self) -> None:
        self.authorization = _Authorization()
        self.calls = []

    def run(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            context=SimpleNamespace(
                operation_id=kwargs["operation_id"],
                operation_type=kwargs["operation_type"],
                mode=SimpleNamespace(value=kwargs["mode"].value),
                status=SimpleNamespace(value="SUCCEEDED"),
            ),
            checks=[],
            result={"summary": {}},
            evidence_ids=[],
            refused=False,
            error="",
        )


def _context() -> tuple[_Executor, UseCaseContext]:
    executor = _Executor()
    return executor, UseCaseContext(executor=executor, provider=_Provider())


def test_create_backup_runs_under_grant_bound_operation_id() -> None:
    executor, context = _context()
    result = create_backup(
        context, label="rev012-drill", mode="basic", grant_id="g1"
    )
    assert executor.calls[0]["operation_id"] == "op_grant"
    assert result.operation_id == "op_grant"


def test_restore_drill_runs_under_grant_bound_operation_id() -> None:
    executor, context = _context()
    result = run_test_restore(
        context,
        target="backup-1",
        mode="basic",
        container_name="hindsight-restore-drill",
        grant_id="g2",
    )
    assert executor.calls[0]["operation_id"] == "op_restore"
    assert result.operation_id == "op_restore"