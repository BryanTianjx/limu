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
