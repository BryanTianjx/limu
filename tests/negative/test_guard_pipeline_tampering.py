"""Guard Pipeline runtime tampering tests (REV-003-P0-002).

MEMASSURE-AUD-002 finding F05 / REV-003-P0-002: the Guard Pipeline's
``required``, ``guards`` and ``order`` attributes were mutable objects,
so after init-time validation a caller could clear them and bypass
every safety check. The Executor would then see an empty result list,
find nothing denied, and run the side effect anyway.

These tests assert the fix:

* The required guard set is immutable after construction;
* external mutation of the returned guards/order/required copies does
  not affect internal state;
* the Executor independently validates every canonical required guard
  produced a result, so even a tampered pipeline cannot bypass
  execution;
* after pipeline tampering, the provider's write path is never called.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from memassure.core.authorization import AuthorizationService
from memassure.core.evidence import EvidenceStore
from memassure.core.execution import Executor
from memassure.core.execution.guards import (
    GuardPipeline,
    build_default_pipeline,
    REQUIRED_GUARDS,
)
from memassure.core.policy import ExecutionMode


def _approver_principal():
    from memassure.core.authorization.identity import PrincipalIdentity

    return PrincipalIdentity(
        principal_id="local:approver",
        display_name="approver",
        roles=("approver",),
        trust_level="trusted_session",
        verification={
            "mechanism": "test",
            "verified_at": "2026-12-15T00:00:00Z",
        },
    )


def _build_executor(
    store: EvidenceStore, tamper=None
) -> Executor:
    """Build an executor; optionally tamper the pipeline via *tamper*."""
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal(),
    )
    pipeline = build_default_pipeline(authorization=authorization)
    if tamper is not None:
        tamper(pipeline)
    return Executor(
        authorization=authorization, evidence=store, guards=pipeline
    )


class _FakeProvider:
    """A stub provider whose write path the tests count."""

    provider_id = "fake"

    class _Capabilities:
        banks = True
        isolated_namespaces = True
        synthetic_e2e = True

    def __init__(self) -> None:
        self.write_calls = 0

    @property
    def capabilities(self):
        return self._Capabilities()

    def list_banks(self) -> List[Dict[str, Any]]:
        return []

    def isolation_proof(self, resource_id: str):
        from memassure.core.contracts.isolation import IsolationProof

        return IsolationProof.not_verifiable(
            provider_id=self.provider_id,
            resource_id=resource_id,
            detail="not verifiable",
        )

    def run_e2e(self) -> Dict[str, Any]:
        """Run the E2E probe; counted to detect bypass."""
        self.write_calls += 1
        return {"stages": [{"name": "write", "ok": True, "detail": "ok"}]}

    def identity(self) -> Dict[str, Any]:
        return {"provider": self.provider_id}

    def health(self, **_: Any) -> Any:
        raise NotImplementedError

    def configuration(self) -> Dict[str, Any]:
        return {}

    def diagnose(self) -> Any:
        raise NotImplementedError


# ── tampering: required ────────────────────────────────────────────────


def test_mutating_required_guards_cannot_bypass_execution() -> None:
    """REV-003-P0-002: emptying the required set cannot bypass execution.

    The required set is a private frozenset; replacing it with an empty
    frozenset must not let the Executor skip canonical guards.
    """
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline) -> None:
        pipeline._required = frozenset()

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        tamper=tamper,
    )

    outcome = executor.run(
        operation_type="memory.e2e",
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        body=lambda _op: provider.run_e2e(),
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0, (
        "the provider's write path ran despite a tampered pipeline"
    )


# ── tampering: guard registry ──────────────────────────────────────────


def test_mutating_guard_registry_cannot_bypass_execution() -> None:
    """REV-003-P0-002: clearing the guard registry cannot bypass execution.

    The ``guards`` property returns a copy; mutating that copy does not
    affect internal state. Direct mutation of ``_guards`` is caught by
    the Executor's canonical-set cross-check.
    """
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline) -> None:
        pipeline._guards.clear()

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        tamper=tamper,
    )

    outcome = executor.run(
        operation_type="memory.e2e",
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        body=lambda _op: provider.run_e2e(),
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


# ── tampering: execution order ─────────────────────────────────────────


def test_mutating_guard_order_cannot_bypass_execution() -> None:
    """REV-003-P0-002: clearing the execution order cannot bypass execution.

    The ``order`` property returns a copy; mutating that copy does not
    affect internal state. Direct mutation of ``_order`` is caught by
    the Executor's canonical-set cross-check.
    """
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline) -> None:
        pipeline._order.clear()

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        tamper=tamper,
    )

    outcome = executor.run(
        operation_type="memory.e2e",
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        body=lambda _op: provider.run_e2e(),
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


# ── copy semantics ─────────────────────────────────────────────────────


def test_pipeline_properties_return_copies() -> None:
    """The exposed guards/order/required are copies, not live views."""
    from memassure.core.execution.guards import DEFAULT_GUARD_ORDER

    guards = {name: lambda _c: None for name in DEFAULT_GUARD_ORDER}
    pipeline = GuardPipeline(
        guards=guards,
        order=list(DEFAULT_GUARD_ORDER),
        required=list(REQUIRED_GUARDS),
    )

    guards_copy = pipeline.guards
    order_copy = pipeline.order
    required_copy = pipeline.required

    guards_copy.clear()
    order_copy.clear()

    # required is a frozenset: it has no mutating methods at all.
    assert not hasattr(required_copy, "clear")
    assert not hasattr(required_copy, "pop")
    assert not hasattr(required_copy, "add")

    assert pipeline.guards == guards
    assert pipeline.order == list(DEFAULT_GUARD_ORDER)
    assert pipeline.required == frozenset(REQUIRED_GUARDS)


# ── canonical set ──────────────────────────────────────────────────────


def test_required_guards_is_a_fixed_canonical_set() -> None:
    """REQUIRED_GUARDS is the source of truth and cannot be empty."""
    assert REQUIRED_GUARDS
    assert "grant" in REQUIRED_GUARDS
    assert "isolation" in REQUIRED_GUARDS


# ── provider never called after tampering ──────────────────────────────


def test_provider_is_never_called_after_pipeline_tampering() -> None:
    """REV-003-P0-002: no provider write after any tampering mode."""
    provider = _FakeProvider()

    tamper_modes = [
        ("required", lambda p: setattr(p, "_required", frozenset())),
        ("guards", lambda p: p._guards.clear()),
        ("order", lambda p: p._order.clear()),
    ]

    for name, tamper in tamper_modes:
        provider.write_calls = 0
        executor = _build_executor(
            EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
            tamper=tamper,
        )
        outcome = executor.run(
            operation_type="memory.e2e",
            mode=ExecutionMode.ISOLATED_TEST,
            target="bank",
            body=lambda _op: provider.run_e2e(),
            grant_id="grant_x",
        )
        assert outcome.refused is True, f"not refused under {name} tampering"
        assert provider.write_calls == 0, (
            f"provider wrote under {name} tampering"
        )


# ── guard implementation replacement (REV-004-001) ─────────────────────


def _replace_guard_implementation(
    pipeline: GuardPipeline, name: str
) -> None:
    """Replace a guard implementation with a permissive lambda."""
    from memassure.core.execution.guards import GuardVerdict

    pipeline._guards[name] = lambda _context: GuardVerdict.ALLOW


def test_replacing_principal_guard_cannot_bypass_execution() -> None:
    """REV-004-001: replacing the principal guard refuses execution."""
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline) -> None:
        _replace_guard_implementation(pipeline, "principal")

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        tamper=tamper,
    )

    outcome = executor.run(
        operation_type="memory.e2e",
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        body=lambda _op: provider.run_e2e(),
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


def test_replacing_isolation_guard_cannot_bypass_execution() -> None:
    """REV-004-001: replacing the isolation guard refuses execution."""
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline) -> None:
        _replace_guard_implementation(pipeline, "isolation")

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        tamper=tamper,
    )

    outcome = executor.run(
        operation_type="memory.e2e",
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        body=lambda _op: provider.run_e2e(),
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


def test_replacing_grant_guard_cannot_bypass_execution() -> None:
    """REV-004-001: replacing the grant guard refuses execution."""
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline) -> None:
        _replace_guard_implementation(pipeline, "grant")

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        tamper=tamper,
    )

    outcome = executor.run(
        operation_type="memory.e2e",
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        body=lambda _op: provider.run_e2e(),
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


# ── guard execution order tampering (REV-004-002) ──────────────────────


def _reorder_guard_order(pipeline: GuardPipeline) -> None:
    """Reorder guards: grant before isolation (wrong canonical order)."""
    pipeline._order = [
        "principal",
        "grant",
        "target",
        "isolation",
        "scope",
        "idempotency",
    ]


def test_reordering_guard_order_cannot_bypass_execution() -> None:
    """REV-004-002: reordering guards refuses execution."""
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline) -> None:
        _reorder_guard_order(pipeline)

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        tamper=tamper,
    )

    outcome = executor.run(
        operation_type="memory.e2e",
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        body=lambda _op: provider.run_e2e(),
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


# ── duplicate / forged results (REV-004-002 / REV-004-003) ─────────────


def _duplicate_guard_result(
    pipeline: GuardPipeline,
) -> None:
    """Wrap run() to inject a duplicate result for one guard."""
    from memassure.core.execution.guards import GuardResult, GuardVerdict

    original_run = pipeline.run

    def duplicated_run(context):
        results = original_run(context)
        # Inject a duplicate 'grant' result after the real one.
        results.append(
            GuardResult(
                name="grant",
                verdict=GuardVerdict.ALLOW,
                reason="forged duplicate",
                index=len(results),
                guard_id=id(pipeline._guards["grant"]),
            )
        )
        return results

    pipeline.run = duplicated_run


def test_duplicate_guard_result_cannot_bypass_execution() -> None:
    """REV-004-002: a duplicated guard result refuses execution."""
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline) -> None:
        _duplicate_guard_result(pipeline)

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        tamper=tamper,
    )

    outcome = executor.run(
        operation_type="memory.e2e",
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        body=lambda _op: provider.run_e2e(),
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


def _inject_forged_result(
    pipeline: GuardPipeline,
) -> None:
    """Wrap run() to inject a result from an unregistered guard."""
    from memassure.core.execution.guards import GuardResult, GuardVerdict

    original_run = pipeline.run

    def forged_run(context):
        results = original_run(context)
        # Inject a result from a non-existent "backdoor" guard.
        results.append(
            GuardResult(
                name="backdoor",
                verdict=GuardVerdict.ALLOW,
                reason="forged",
                index=len(results),
                guard_id=0,
            )
        )
        return results

    pipeline.run = forged_run


def test_forged_guard_result_cannot_bypass_execution() -> None:
    """REV-004-003: a result from an unregistered guard refuses execution."""
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline) -> None:
        _inject_forged_result(pipeline)

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        tamper=tamper,
    )

    outcome = executor.run(
        operation_type="memory.e2e",
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        body=lambda _op: provider.run_e2e(),
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


# ── all tampering modes: provider write count is always 0 ──────────────


def test_all_tampering_modes_provider_write_calls_zero() -> None:
    """REV-004-005: under every tampering mode, provider writes zero times."""
    provider = _FakeProvider()

    tamper_modes = [
        ("required_clear", lambda p: setattr(p, "_required", frozenset())),
        ("guards_clear", lambda p: p._guards.clear()),
        ("order_clear", lambda p: p._order.clear()),
        ("principal_replace", lambda p: _replace_guard_implementation(p, "principal")),
        ("isolation_replace", lambda p: _replace_guard_implementation(p, "isolation")),
        ("grant_replace", lambda p: _replace_guard_implementation(p, "grant")),
        ("order_reorder", _reorder_guard_order),
        ("duplicate_result", _duplicate_guard_result),
        ("forged_result", _inject_forged_result),
    ]

    for name, tamper in tamper_modes:
        provider.write_calls = 0
        executor = _build_executor(
            EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
            tamper=tamper,
        )
        outcome = executor.run(
            operation_type="memory.e2e",
            mode=ExecutionMode.ISOLATED_TEST,
            target="bank",
            body=lambda _op: provider.run_e2e(),
            grant_id="grant_x",
        )
        assert outcome.refused is True, f"not refused under {name} tampering"
        assert provider.write_calls == 0, (
            f"provider wrote {provider.write_calls} times under {name} tampering"
        )


# ── positive control: untampered pipeline still allows valid execution ─


def test_untampered_pipeline_allows_valid_execution() -> None:
    """REV-004-007: an untampered pipeline still permits valid execution."""
    provider = _FakeProvider()
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal(),
    )
    pipeline = build_default_pipeline(authorization=authorization)
    executor = Executor(
        authorization=authorization, evidence=store, guards=pipeline
    )

    outcome = executor.run(
        operation_type="memory.e2e",
        mode=ExecutionMode.READ_ONLY,
        target="bank",
        body=lambda _op: provider.run_e2e(),
    )

    assert outcome.refused is False, (
        f"untampered pipeline refused valid execution: {outcome.error}"
    )
    assert provider.write_calls == 1, (
        "the provider's write path was not reached for valid execution"
    )


# ── missing guard: the order check must not skip it ────────────────────


def _drop_one_guard_result(
    pipeline: GuardPipeline,
) -> None:
    """Wrap run() to drop one required guard's result entirely."""
    original_run = pipeline.run

    def dropping_run(context):
        results = original_run(context)
        # Drop the 'isolation' result: the pipeline claims to have run
        # fewer checks than the canonical set requires.
        return [r for r in results if r.name != "isolation"]

    pipeline.run = dropping_run


def test_a_dropped_guard_result_is_refused() -> None:
    """REV-004-002: dropping a required guard's result refuses execution.

    The order check must not silently skip a required guard that
    produced no result.
    """
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline) -> None:
        _drop_one_guard_result(pipeline)

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        tamper=tamper,
    )

    outcome = executor.run(
        operation_type="memory.e2e",
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        body=lambda _op: provider.run_e2e(),
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


# ── REV-004-006: the refusal is recorded as evidence ───────────────────


def test_the_integrity_refusal_is_recorded_as_evidence() -> None:
    """REV-004-006: a tampered pipeline leaves a verifiable record."""
    provider = _FakeProvider()
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal(),
    )
    pipeline = build_default_pipeline(authorization=authorization)
    _replace_guard_implementation(pipeline, "principal")
    executor = Executor(
        authorization=authorization, evidence=store, guards=pipeline
    )

    outcome = executor.run(
        operation_type="memory.e2e",
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        body=lambda _op: provider.run_e2e(),
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0

    # The refusal produced evidence, and the evidence says FAIL.
    assert outcome.evidence_ids, "the integrity refusal wrote no evidence"
    for evidence_id in outcome.evidence_ids:
        record = store.read(evidence_id)
        assert record is not None, f"evidence {evidence_id} was not written"
        assert record["status"] != "PASS", (
            "the integrity refusal was recorded as PASS"
        )

    # And the operation did not succeed.
    assert outcome.context.status.value == "FAILED"


# ── REV-004-003: the canonical set cannot be rebound ───────────────────


def test_rebinding_the_required_guards_name_cannot_shrink_the_set() -> None:
    """REV-004-003: the module-level name is only a view.

    Rebinding ``guards.REQUIRED_GUARDS`` must not shrink the
    authoritative set: the enforcement reads the private canonical
    constant, so the rebind has no effect.
    """
    from memassure.core.execution import guards as guards_module

    original = guards_module.REQUIRED_GUARDS
    try:
        guards_module.REQUIRED_GUARDS = ("principal",)
        with pytest.raises(ValueError) as excinfo:
            GuardPipeline(
                guards={"principal": lambda _c: None},
                order=["principal"],
            )
        assert "required guards are not registered" in str(excinfo.value)
    finally:
        guards_module.REQUIRED_GUARDS = original


def test_the_canonical_required_set_is_not_aliased_to_the_default_order() -> None:
    """REV-004-003: the default order and the required set are separate.

    Rebinding ``DEFAULT_GUARD_ORDER`` must not affect the required set,
    and the required set must be the canonical constant the Executor
    reads.
    """
    from memassure.core.execution import guards as guards_module

    original = guards_module.DEFAULT_GUARD_ORDER
    try:
        guards_module.DEFAULT_GUARD_ORDER = ("principal",)
        assert len(guards_module.REQUIRED_GUARDS) == 6, (
            "rebinding DEFAULT_GUARD_ORDER changed the required set"
        )
        assert guards_module._REQUIRED_GUARDS_CANONICAL == (
            "principal",
            "target",
            "isolation",
            "scope",
            "grant",
            "idempotency",
        )
    finally:
        guards_module.DEFAULT_GUARD_ORDER = original
