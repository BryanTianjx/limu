"""M1-02: Data-driven runtime verification across every internal Use Case."""

from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path
from typing import Any, Dict, List

import pytest

from limu.core.application import REQUIRED_KEYS, UseCaseResult
from limu.core.authorization import (
    AuthorizationService,
    AuthorizationStore,
    FileApprovalProvider,
    resolve_agent_principal,
)
from limu.core.composition import build_core_context
from limu.core.contracts.event_store import JsonlEventStore
from limu.core.contracts.namespace import NamespacePolicyStore
from limu.core.contracts.operations import (
    BackupResult,
    DeploymentPlan,
    E2EResult,
    RestoreResult,
)
from limu.core.contracts.provider import ProviderCapabilities, ProviderHealth
from limu.core.domain.check import CheckResult
from limu.core.domain.operation import ExecutionMode
from limu.core.evidence import EvidenceStore


def _load_matrix_module() -> Any:
    path = Path(__file__).resolve().parents[1] / "architecture" / "use_case_matrix.py"
    spec = importlib.util.spec_from_file_location("use_case_matrix", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


_matrix_mod = _load_matrix_module()
USE_CASE_MATRIX = _matrix_mod.USE_CASE_MATRIX
UseCaseSpec = _matrix_mod.UseCaseSpec
discover_executor_use_cases = _matrix_mod.discover_executor_use_cases


class _MatrixProvider:
    provider_id = "hindsight"
    capabilities = ProviderCapabilities(
        banks=True,
        isolated_namespaces=True,
        synthetic_e2e=True,
        backup=True,
        isolated_restore=True,
        diagnostics=True,
    )

    def identity(self) -> Dict[str, Any]:
        return {"provider_id": "hindsight", "api_version": "1.0", "status": "healthy"}

    def health(self, *, check_llm: bool = False) -> ProviderHealth:
        return ProviderHealth(result=CheckResult.PASS, detail="ok")

    def configuration(self) -> Dict[str, Any]:
        return {"provider_id": "hindsight", "mode": "basic"}

    def list_banks(self) -> List[Any]:
        return []

    def is_isolated_target(self, target: str) -> bool:
        return False

    def isolation_proof(self, target: str) -> None:
        return None


class _MatrixOperations:
    def __init__(self) -> None:
        self.side_effects: List[str] = []

    def create_backup(self, *, label: str | None = None) -> BackupResult:
        self.side_effects.append("create_backup")
        return BackupResult(backup_id="b1", path="/tmp/b1", checksum="abc")

    def list_backups(self) -> List[Dict[str, Any]]:
        return []

    def verify_backups(self) -> List[Dict[str, Any]]:
        return []

    def verify_backup(self, target: str) -> Dict[str, Any]:
        return {"ok": True}

    def test_restore(
        self, target: str, *, container_name: str = "hindsight-restore-drill"
    ) -> RestoreResult:
        self.side_effects.append("test_restore")
        return RestoreResult(target=target, container_name=container_name)

    def plan_deployment(self, mode: str) -> DeploymentPlan:
        return DeploymentPlan(
            mode=mode,
            project_name="hindsight",
            compose_file="/tmp/compose.yaml",
            services=["hindsight"],
        )

    def apply_deployment(self, mode: str) -> Dict[str, Any]:
        self.side_effects.append("apply_deployment")
        return {"ok": True}

    def run_e2e(self, **kwargs: Any) -> E2EResult:
        self.side_effects.append("run_e2e")
        return E2EResult(stages=[], cleanup={"ok": True, "requested": True})

    def diagnose_status(self, status_code: int, body: str) -> List[Dict[str, Any]]:
        return []

    def deployment_tree(self) -> Dict[str, Any]:
        return {"installed": True, "compose_file": "/tmp/compose.yaml", "detail": "ok"}

    def recall_memory(
        self, *, bank_id: str, query: str, budget: str = "mid"
    ) -> Dict[str, Any]:
        return {"bank_id": bank_id, "results": [], "total": 0}

    def retain_memory(self, **kwargs: Any) -> Dict[str, Any]:
        self.side_effects.append("retain_memory")
        return {"id": "mem-1", "stored": True}

    def update_memory(self, **kwargs: Any) -> Dict[str, Any]:
        self.side_effects.append("update_memory")
        return {"id": "mem-1", "updated": True}


def _load_callable(ref: str) -> Any:
    mod_name, func_name = ref.split(":", 1)
    return getattr(importlib.import_module(mod_name), func_name)


def _assert_matrix_row(spec: UseCaseSpec, tmp_path: Path) -> None:
    if spec.operation_type is None:
        return
    ops = _MatrixOperations()
    evidence = EvidenceStore(tmp_path / "evidence")
    events = JsonlEventStore(tmp_path / "events.jsonl")
    policy = NamespacePolicyStore(tmp_path / "namespaces.json")
    auth = AuthorizationService(
        store=AuthorizationStore(tmp_path / "auth.json"),
        identity_resolver=lambda: resolve_agent_principal("core", "matrix"),
        approval_provider=FileApprovalProvider(secret_path=tmp_path / "approval.key"),
        event_store=events,
    )
    context = build_core_context(
        provider=_MatrixProvider(),
        operations=ops,
        requested_by="agent:core:matrix",
        requester_resolver=lambda: resolve_agent_principal("core", "matrix"),
        authorization=auth,
        evidence=evidence,
        events=events,
        namespace_policy=policy,
    )
    recorded_ops: List[str] = []
    orig_run = context.executor.run

    def _spy_run(**kwargs: Any) -> Any:
        recorded_ops.append(kwargs["operation_type"])
        return orig_run(**kwargs)

    context.executor.run = _spy_run  # type: ignore[method-assign]
    fn = _load_callable(spec.callable_ref)
    result: UseCaseResult = fn(context, **spec.default_kwargs)

    assert recorded_ops, f"{spec.use_case} never invoked executor.run"
    assert recorded_ops[-1] == spec.operation_type
    assert result.operation_type == spec.operation_type
    payload = result.to_dict()
    assert REQUIRED_KEYS.issubset(payload.keys())

    if spec.side_effecting:
        assert spec.requires_grant is True
        assert result.refused is True, f"{spec.use_case} must refuse without grant"
        assert ops.side_effects == [], (
            f"{spec.use_case} leaked side effects without grant"
        )
    else:
        assert result.refused is False, (
            f"{spec.use_case} unexpectedly refused: {result.error}"
        )
        assert ops.side_effects == []

    if spec.produces_evidence:
        assert result.evidence_ids, f"{spec.use_case} must produce evidence"
        if evidence.path_for(result.evidence_ids[-1]) is None:
            raise AssertionError(f"missing persisted evidence for {spec.use_case}")


def test_every_application_executor_use_case_is_in_matrix() -> None:
    """Completeness guard: new Executor-backed use cases cannot bypass USE_CASE_MATRIX."""
    discovered = set(discover_executor_use_cases())
    registered = {spec.callable_ref for spec in USE_CASE_MATRIX if spec.operation_type}
    missing = sorted(discovered - registered)
    assert not missing, f"Executor use cases missing from USE_CASE_MATRIX: {missing}"


@pytest.mark.parametrize("spec", USE_CASE_MATRIX, ids=lambda s: s.use_case)
def test_use_case_runtime_matrix_contract(spec: UseCaseSpec, tmp_path: Path) -> None:
    _assert_matrix_row(spec, tmp_path)


def test_matrix_negative_self_tests_fail_when_contract_violated(tmp_path: Path) -> None:
    """Negative self-check: undeclared operations fail closed & mismatched specs fail assertions."""
    ops = _MatrixOperations()
    context = build_core_context(
        provider=_MatrixProvider(),
        operations=ops,
        authorization=AuthorizationService(
            store=AuthorizationStore(tmp_path / "auth.json")
        ),
        evidence=EvidenceStore(tmp_path / "evidence"),
        events=JsonlEventStore(tmp_path / "events.jsonl"),
        namespace_policy=NamespacePolicyStore(tmp_path / "namespaces.json"),
    )
    # 1. Unknown operation type defaults to WRITE and is refused in READ_ONLY mode.
    with pytest.raises(ValueError, match="no trusted implementation"):
        context.executor.run(
            operation_type="synthetic.undeclared",
            mode=ExecutionMode.READ_ONLY,
            target="probe",
        )

    # 2. A spec claiming a write use case is non-side-effecting must fail matrix validation.
    bogus = UseCaseSpec(
        use_case="bogus_retain",
        callable_ref="limu.core.application.memory:retain_memory",
        operation_type="memory.retain",
        mode="apply",
        side_effecting=False,
        requires_grant=False,
        produces_evidence=True,
        default_kwargs={"namespace": "agent:core:matrix", "content": "x"},
    )
    with pytest.raises(AssertionError, match="unexpectedly refused"):
        _assert_matrix_row(bogus, tmp_path / "sub")
