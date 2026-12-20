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

from memassure.core.contracts.operation_types import MEMORY_E2E
from memassure.core.authorization import AuthorizationService
from memassure.core.contracts.isolation import (
    ISOLATION_PROOF_KEY,
    IsolationBoundary,
    IsolationProof,
)
from memassure.core.evidence import EvidenceStore
from memassure.core.execution import Executor
from memassure.core.execution.implementations import OperationImplementationRegistry
from memassure.core.execution.guards import (
    GuardPipeline,
    build_default_pipeline,
    REQUIRED_GUARDS,
)
from memassure.core.policy import ExecutionMode


def _executor_with_provider(authorization, store, pipeline, provider):
    def run_e2e(_context, _arguments, runtime):
        return runtime.run_e2e()

    return Executor(
        authorization=authorization,
        evidence=store,
        guards=pipeline,
        implementation_registry=OperationImplementationRegistry(
            {
                "memory.e2e.v1": run_e2e,
            }
        ),
        implementation_runtime=provider,
    )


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


def _expect_tampering_blocked(pipeline: GuardPipeline, tamper_fn, label: str) -> None:
    """A pipeline with language-level immutable state must refuse tampering.

    REV-004-003: the guard registry, the execution order and the
    required set are fixed at construction. An attempt to replace them
    must raise, not silently take effect. This helper asserts the raise
    so a test that tries to tamper is testing the lock, not the
    Executor's backstop.
    """
    try:
        tamper_fn(pipeline)
    except (AttributeError, TypeError, ValueError, KeyError):
        return
    raise AssertionError(
        f"tampering via {label} was not blocked; the pipeline state is still mutable"
    )


def _build_executor(
    store: EvidenceStore,
    provider,
    tamper=None,
    monkeypatch=None,
) -> Executor:
    """Build an executor; optionally tamper the pipeline via *tamper*.

    *tamper* is called with the pipeline (and *monkeypatch*, when
    given, for the class-level result injection).

    *provider* is the trusted runtime the executor dispatches to. It
    is the same object the test asserts on, so a bypass would be seen
    by the test rather than hidden behind a fresh stub.
    """
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal(),
    )
    pipeline = build_default_pipeline(authorization=authorization)
    if tamper is not None:
        if monkeypatch is not None:
            tamper(pipeline, monkeypatch)
        else:
            tamper(pipeline)
    return _executor_with_provider(authorization, store, pipeline, provider)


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
    """REV-004-003 / REV-003-P0-002: emptying the required set is blocked.

    The required set is a private frozenset that is fixed at
    construction. Assigning an empty frozenset must raise, so the
    Executor-side canonical cross-check (REV-003-P0-002) is no longer
    the only thing between an empty required set and a bypass.
    """
    provider = _FakeProvider()
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal(),
    )
    pipeline = build_default_pipeline(authorization=authorization)

    _expect_tampering_blocked(
        pipeline, lambda p: setattr(p, "_required", frozenset()), "required set"
    )

    # Untampered: the pipeline still enforces its canonical guards.
    executor = _executor_with_provider(authorization, store, pipeline, provider)
    outcome = executor.run(
        operation_type=MEMORY_E2E,
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        grant_id="grant_x",
    )
    assert outcome.refused is True
    assert provider.write_calls == 0


# ── tampering: guard registry ──────────────────────────────────────────


def test_mutating_guard_registry_cannot_bypass_execution() -> None:
    """REV-004-003 / REV-003-P0-002: clearing the registry is blocked.

    ``_guards`` is a read-only mapping view, and the pipeline is locked
    after construction. ``_guards.clear()`` must raise, so the
    Executor-side cross-check is backstop rather than the only defence.
    """
    provider = _FakeProvider()
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal(),
    )
    pipeline = build_default_pipeline(authorization=authorization)

    _expect_tampering_blocked(pipeline, lambda p: p._guards.clear(), "guard registry")

    executor = _executor_with_provider(authorization, store, pipeline, provider)
    outcome = executor.run(
        operation_type=MEMORY_E2E,
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        grant_id="grant_x",
    )
    assert outcome.refused is True
    assert provider.write_calls == 0


# ── tampering: execution order ─────────────────────────────────────────


def test_mutating_guard_order_cannot_bypass_execution() -> None:
    """REV-004-003 / REV-003-P0-002: clearing the order is blocked.

    ``_order`` is a tuple and the pipeline is locked, so ``_order.clear()``
    must raise rather than empty the execution order.
    """
    provider = _FakeProvider()
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal(),
    )
    pipeline = build_default_pipeline(authorization=authorization)

    _expect_tampering_blocked(pipeline, lambda p: p._order.clear(), "execution order")

    executor = _executor_with_provider(authorization, store, pipeline, provider)
    outcome = executor.run(
        operation_type=MEMORY_E2E,
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        grant_id="grant_x",
    )
    assert outcome.refused is True
    assert provider.write_calls == 0


# ── copy semantics ─────────────────────────────────────────────────────


def test_pipeline_properties_are_read_only_views() -> None:
    """REV-004-003: the exposed state is read-only, not a mutable copy.

    REV-003-P0-002 called these "copies, not live views". The stronger
    guarantee now is a read-only view: a caller cannot mutate the
    exposed object at all (a dict copy could still be mutated by the
    caller, and a live view would leak state). ``guards`` and
    ``guard_identities`` are ``MappingProxyType``; ``order`` is a tuple;
    ``required`` is a frozenset. Every mutation attempt raises.
    """
    from memassure.core.execution.guards import DEFAULT_GUARD_ORDER

    guards = {name: lambda _c: None for name in DEFAULT_GUARD_ORDER}
    pipeline = GuardPipeline(
        guards=guards,
        order=list(DEFAULT_GUARD_ORDER),
        required=list(REQUIRED_GUARDS),
    )

    guards_view = pipeline.guards
    order_view = pipeline.order
    required_view = pipeline.required

    # The views themselves cannot be mutated.
    for view, _what in (
        (guards_view, "guards"),
        (order_view, "order"),
        (required_view, "required"),
    ):
        with pytest.raises((AttributeError, TypeError)):
            if hasattr(view, "clear"):
                view.clear()
            elif hasattr(view, "pop"):
                view.pop(next(iter(view)), None)
            else:
                view.append("principal")  # type: ignore[attr-defined]

    # required is a frozenset: no mutating methods at all.
    assert isinstance(required_view, frozenset)
    assert not hasattr(required_view, "clear")
    assert not hasattr(required_view, "pop")
    assert not hasattr(required_view, "add")

    # The pipeline's own state is unchanged by the failed attempts.
    assert pipeline.guards == guards
    assert pipeline.order == tuple(DEFAULT_GUARD_ORDER)
    assert pipeline.required == frozenset(REQUIRED_GUARDS)


# ── canonical set ──────────────────────────────────────────────────────


def test_required_guards_is_a_fixed_canonical_set() -> None:
    """REQUIRED_GUARDS is the source of truth and cannot be empty."""
    assert REQUIRED_GUARDS
    assert "grant" in REQUIRED_GUARDS
    assert "isolation" in REQUIRED_GUARDS


# ── provider never called after tampering ──────────────────────────────


def test_provider_is_never_called_after_pipeline_tampering() -> None:
    """REV-003-P0-002 / REV-004-003: no tampering can reach the writer.

    Each tampering mode must be *blocked at the language level* (raise)
    rather than take effect. After each blocked attempt the pipeline is
    still the untampered default and behaves normally; the provider is
    never reached through a tampered pipeline because no tampering
    succeeds.
    """
    provider = _FakeProvider()

    tamper_modes = [
        ("required", lambda p: setattr(p, "_required", frozenset())),
        ("guards", lambda p: p._guards.clear()),
        ("order", lambda p: p._order.clear()),
    ]

    for name, tamper in tamper_modes:
        store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
        authorization = AuthorizationService(
            approver_resolver=lambda: _approver_principal(),
        )
        pipeline = build_default_pipeline(authorization=authorization)
        _expect_tampering_blocked(pipeline, tamper, f"{name} tampering")

        # Untampered pipeline still refuses the unsafe operation
        # (not_verifiable isolation), so no write happens.
        executor = _executor_with_provider(authorization, store, pipeline, provider)
        outcome = executor.run(
            operation_type=MEMORY_E2E,
            mode=ExecutionMode.ISOLATED_TEST,
            target="bank",
            grant_id="grant_x",
        )
        assert outcome.refused is True, f"not refused under {name} tampering"
        assert provider.write_calls == 0, f"provider wrote under {name} tampering"


# ── guard implementation replacement (REV-004-001) ─────────────────────


def _replace_guard_implementation(pipeline: GuardPipeline, name: str) -> None:
    """Try to replace a guard implementation with a permissive lambda.

    REV-004-003: the guard registry is a read-only view and the pipeline
    is locked, so this assignment raises. Tests use it through
    ``_expect_tampering_blocked``; a direct call that is expected to
    succeed would fail, because the replacement is now impossible.
    """
    from memassure.core.execution.guards import GuardVerdict

    pipeline._guards[name] = lambda _context: GuardVerdict.ALLOW


def test_replacing_principal_guard_cannot_bypass_execution() -> None:
    """REV-004-001 / REV-004-003: replacing the principal guard is blocked."""
    provider = _FakeProvider()
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal(),
    )
    pipeline = build_default_pipeline(authorization=authorization)

    _expect_tampering_blocked(
        pipeline,
        lambda p: _replace_guard_implementation(p, "principal"),
        "principal guard replacement",
    )

    executor = _executor_with_provider(authorization, store, pipeline, provider)
    outcome = executor.run(
        operation_type=MEMORY_E2E,
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        grant_id="grant_x",
    )
    assert outcome.refused is True
    assert provider.write_calls == 0


def test_replacing_isolation_guard_cannot_bypass_execution() -> None:
    """REV-004-001 / REV-004-003: replacing the isolation guard is blocked."""
    provider = _FakeProvider()
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal(),
    )
    pipeline = build_default_pipeline(authorization=authorization)

    _expect_tampering_blocked(
        pipeline,
        lambda p: _replace_guard_implementation(p, "isolation"),
        "isolation guard replacement",
    )

    executor = _executor_with_provider(authorization, store, pipeline, provider)
    outcome = executor.run(
        operation_type=MEMORY_E2E,
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        grant_id="grant_x",
    )
    assert outcome.refused is True
    assert provider.write_calls == 0


def test_replacing_grant_guard_cannot_bypass_execution() -> None:
    """REV-004-001 / REV-004-003: replacing the grant guard is blocked."""
    provider = _FakeProvider()
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal(),
    )
    pipeline = build_default_pipeline(authorization=authorization)

    _expect_tampering_blocked(
        pipeline,
        lambda p: _replace_guard_implementation(p, "grant"),
        "grant guard replacement",
    )

    executor = _executor_with_provider(authorization, store, pipeline, provider)
    outcome = executor.run(
        operation_type=MEMORY_E2E,
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        grant_id="grant_x",
    )
    assert outcome.refused is True
    assert provider.write_calls == 0


# ── guard execution order tampering (REV-004-002) ──────────────────────


def _reorder_guard_order(pipeline: GuardPipeline) -> None:
    """Try to reorder guards: grant before isolation (wrong order).

    REV-004-003: ``_order`` is a tuple and the pipeline is locked, so
    rebinding it raises. Used through ``_expect_tampering_blocked``.
    """
    pipeline._order = [
        "principal",
        "grant",
        "target",
        "isolation",
        "scope",
        "idempotency",
    ]


def test_reordering_guard_order_cannot_bypass_execution() -> None:
    """REV-004-002 / REV-004-003: reordering guards is blocked."""
    provider = _FakeProvider()
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal(),
    )
    pipeline = build_default_pipeline(authorization=authorization)

    _expect_tampering_blocked(pipeline, _reorder_guard_order, "guard order reordering")

    executor = _executor_with_provider(authorization, store, pipeline, provider)
    outcome = executor.run(
        operation_type=MEMORY_E2E,
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        grant_id="grant_x",
    )
    assert outcome.refused is True
    assert provider.write_calls == 0


# ── duplicate / forged results (REV-004-002 / REV-004-003) ─────────────


def _duplicate_guard_result(pipeline: GuardPipeline, monkeypatch) -> None:
    """Inject a duplicate result for one guard via the class.

    REV-004-003: an instance's ``run`` cannot be rebound (slots), so the
    injection is done by replacing the method on the class for the
    duration of the test. The point is the Executor-side integrity
    check: a duplicated result must still refuse execution.
    """
    from memassure.core.execution.guards import GuardResult, GuardVerdict

    original_run = pipeline.run

    def duplicated_run(_self, context):
        results = original_run(context)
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

    monkeypatch.setattr(type(pipeline), "run", duplicated_run)


def test_duplicate_guard_result_cannot_bypass_execution(
    monkeypatch,
) -> None:
    """REV-004-002: a duplicated guard result refuses execution."""
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline, mp) -> None:
        _duplicate_guard_result(pipeline, mp)

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        provider,
        tamper=tamper,
        monkeypatch=monkeypatch,
    )

    outcome = executor.run(
        operation_type=MEMORY_E2E,
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


def _inject_forged_result(pipeline: GuardPipeline, monkeypatch) -> None:
    """Inject a result from an unregistered guard via the class.

    REV-004-003: instance ``run`` cannot be rebound (slots). The
    injection replaces the class method for the test; the Executor's
    unregistered-name check must still refuse.
    """
    from memassure.core.execution.guards import GuardResult, GuardVerdict

    original_run = pipeline.run

    def forged_run(_self, context):
        results = original_run(context)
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

    monkeypatch.setattr(type(pipeline), "run", forged_run)


def test_forged_guard_result_cannot_bypass_execution(monkeypatch) -> None:
    """REV-004-003: a result from an unregistered guard refuses execution."""
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline, mp) -> None:
        _inject_forged_result(pipeline, mp)

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        provider,
        tamper=tamper,
        monkeypatch=monkeypatch,
    )

    outcome = executor.run(
        operation_type=MEMORY_E2E,
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


# ── all tampering modes: provider write count is always 0 ──────────────


def test_all_tampering_modes_provider_write_calls_zero(monkeypatch) -> None:
    """REV-004-005: under every tampering mode, provider writes zero times.

    Immutable-state tampering must be blocked at the language level
    (raise). Result-forgery tampering is done at the class level and must
    still be caught by the Executor. Either way the provider must not
    write.
    """
    provider = _FakeProvider()

    # A class: tampering with the pipeline's immutable state.
    blocked_modes = [
        ("required_clear", lambda p: setattr(p, "_required", frozenset())),
        ("guards_clear", lambda p: p._guards.clear()),
        ("order_clear", lambda p: p._order.clear()),
        ("principal_replace", lambda p: _replace_guard_implementation(p, "principal")),
        ("isolation_replace", lambda p: _replace_guard_implementation(p, "isolation")),
        ("grant_replace", lambda p: _replace_guard_implementation(p, "grant")),
        ("order_reorder", _reorder_guard_order),
    ]
    for name, tamper in blocked_modes:
        store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
        authorization = AuthorizationService(
            approver_resolver=lambda: _approver_principal(),
        )
        pipeline = build_default_pipeline(authorization=authorization)
        _expect_tampering_blocked(pipeline, tamper, name)
        executor = _executor_with_provider(authorization, store, pipeline, provider)
        provider.write_calls = 0
        outcome = executor.run(
            operation_type=MEMORY_E2E,
            mode=ExecutionMode.ISOLATED_TEST,
            target="bank",
            grant_id="grant_x",
        )
        assert outcome.refused is True, f"not refused under {name} tampering"
        assert provider.write_calls == 0, f"provider wrote under {name} tampering"

    # B class: forging run() results, injected at the class level.
    for name, helper in (
        ("duplicate_result", _duplicate_guard_result),
        ("forged_result", _inject_forged_result),
        ("dropped_result", _drop_one_guard_result),
    ):
        provider.write_calls = 0
        store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
        authorization = AuthorizationService(
            approver_resolver=lambda: _approver_principal(),
        )
        pipeline = build_default_pipeline(authorization=authorization)
        helper(pipeline, monkeypatch)
        executor = _executor_with_provider(authorization, store, pipeline, provider)
        outcome = executor.run(
            operation_type=MEMORY_E2E,
            mode=ExecutionMode.ISOLATED_TEST,
            target="bank",
            grant_id="grant_x",
        )
        assert outcome.refused is True, f"not refused under {name} tampering"
        assert provider.write_calls == 0, f"provider wrote under {name} tampering"


# ── positive control: untampered pipeline still allows valid execution ─


def test_untampered_pipeline_allows_valid_execution(tmp_path) -> None:
    """REV-005-001 forward control: with a real grant, an untampered pipeline
    claims the grant and executes the side effect exactly once.

    This is the positive control that pairs with the negative tampering tests:
    if the integrity gate is removed, this test succeeds; if the grant is
    invalid/absent, the grant guard refuses.
    """
    executor, provider, grant_id, operation_id = _granted_executor(tmp_path)
    outcome = _run_granted(executor, provider, grant_id, operation_id)

    assert outcome.refused is False, (
        f"untampered pipeline refused valid execution: {outcome.error}"
    )
    assert provider.write_calls == 1, (
        "the provider's write path was not reached for valid execution"
    )


# ── missing guard: the order check must not skip it ────────────────────


def _drop_one_guard_result(pipeline: GuardPipeline, monkeypatch) -> None:
    """Drop one required guard's result via the class.

    REV-004-003: instance ``run`` cannot be rebound (slots). The
    injection replaces the class method; the order check must still
    refuse because a required guard produced no result.
    """
    original_run = pipeline.run

    def dropping_run(_self, context):
        results = original_run(context)
        return [r for r in results if r.name != "isolation"]

    monkeypatch.setattr(type(pipeline), "run", dropping_run)


def test_a_dropped_guard_result_is_refused(monkeypatch) -> None:
    """REV-004-002: dropping a required guard's result refuses execution.

    The order check must not silently skip a required guard that
    produced no result.
    """
    provider = _FakeProvider()

    def tamper(pipeline: GuardPipeline, mp) -> None:
        _drop_one_guard_result(pipeline, mp)

    executor = _build_executor(
        EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp())),
        provider,
        tamper=tamper,
        monkeypatch=monkeypatch,
    )

    outcome = executor.run(
        operation_type=MEMORY_E2E,
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


# ── REV-004-006: the refusal is recorded as evidence ───────────────────


def test_the_integrity_refusal_is_recorded_as_evidence(monkeypatch) -> None:
    """REV-004-006: a forged pipeline leaves a verifiable record."""
    provider = _FakeProvider()
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal(),
    )
    pipeline = build_default_pipeline(authorization=authorization)
    # Forge a result at the class level (the instance cannot be
    # rebound); the integrity check must refuse and record evidence.
    _inject_forged_result(pipeline, monkeypatch)
    executor = _executor_with_provider(authorization, store, pipeline, provider)

    outcome = executor.run(
        operation_type=MEMORY_E2E,
        mode=ExecutionMode.ISOLATED_TEST,
        target="bank",
        grant_id="grant_x",
    )

    assert outcome.refused is True
    assert provider.write_calls == 0

    # The refusal produced evidence, and the evidence says FAIL.
    assert outcome.evidence_ids, "the integrity refusal wrote no evidence"
    for evidence_id in outcome.evidence_ids:
        record = store.read(evidence_id)
        assert record is not None, f"evidence {evidence_id} was not written"
        assert record["status"] != "PASS", "the integrity refusal was recorded as PASS"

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


# ── REV-005-001: a real Grant baseline for the integrity tests ──────────
#
# The previous forgery tests used grant_id="grant_x" and never created a
# grant, so provider.write_calls == 0 could have come from the Grant
# Guard refusing an unknown grant, not from the integrity check refusing
# a tampered pipeline. The helpers below issue a REAL grant through the
# resolver-bound approval path, bound to the exact operation/target/
# scope/plan the Executor will claim, and satisfy the isolated-test
# isolation guard with an explicit allowed decision. Under that baseline
# the ONLY thing that can refuse a forged/duplicated result is the
# Executor's integrity check.
#
# Grants are single-use, so each test builds its own fresh grant and
# runs once; the "integrity disabled" case is its own test (not a second
# run of the same grant) to keep the grant unconsumed.

_GATE_OP_TYPE = "memory.e2e"
_GATE_TARGET = "bank"
_GATE_SCOPE = ["bank:write"]
_GATE_PLAN = {
    "operation": "memory.e2e",
    "bank": "bank",
    "probe": "integrity-baseline",
    "version": 1,
}


def _requester_principal():
    from memassure.core.authorization.identity import (
        PrincipalIdentity,
        PrincipalRole,
        TrustLevel,
        VerificationContext,
    )

    return PrincipalIdentity(
        principal_id="client:cli",
        display_name="cli",
        roles=(PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR),
        trust_level=TrustLevel.IDENTIFIED,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-15T00:00:00Z"
        ),
    )


def _approver_principal_enum():
    from memassure.core.authorization.identity import (
        PrincipalIdentity,
        PrincipalRole,
        TrustLevel,
        VerificationContext,
    )

    return PrincipalIdentity(
        principal_id="local:approver",
        display_name="approver",
        roles=(PrincipalRole.APPROVER,),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-15T00:00:00Z"
        ),
    )


def _granted_executor(tmp_path, tamper=None, monkeypatch=None, suffix=""):
    """Build an Executor with a REAL grant bound to the gate operation."""
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver_principal_enum(),
        identity_resolver=lambda: _requester_principal(),
    )
    operation_id = "op_guard_integrity_baseline" + suffix
    request = authorization.request(
        operation_id=operation_id,
        operation_type=_GATE_OP_TYPE,
        target_id=_GATE_TARGET,
        allowed_scope=list(_GATE_SCOPE),
        plan=_GATE_PLAN,
    )
    grant = authorization.approve(
        request.request_id, confirmation=authorization.confirmation_for(request)
    )
    pipeline = build_default_pipeline(authorization=authorization)
    if tamper is not None:
        if monkeypatch is not None:
            tamper(pipeline, monkeypatch)
        else:
            tamper(pipeline)
    provider = _FakeProvider()
    executor = _executor_with_provider(
        authorization,
        EvidenceStore(Path(tmp_path) / f"evidence{suffix}.jsonl"),
        pipeline,
        provider,
    )
    return executor, provider, grant.grant_id, operation_id


def _run_granted(executor, provider, grant_id, operation_id, **overrides):
    kwargs = dict(
        operation_type=_GATE_OP_TYPE,
        mode=ExecutionMode.ISOLATED_TEST,
        target=_GATE_TARGET,
        scope=list(_GATE_SCOPE),
        plan=_GATE_PLAN,
        grant_id=grant_id,
        operation_id=operation_id,
        principal=_requester_principal(),
        # REV-006-P0-003: the operation carries the *proof*, not a
        # verdict. The isolation guard verifies the proof itself, so a
        # valid isolated-test proof satisfies the guard and integrity
        # is the only blocker left.
        metadata={
            ISOLATION_PROOF_KEY: IsolationProof.proven(
                provider_id="fake",
                resource_id=_GATE_TARGET,
                boundary=IsolationBoundary.DEDICATED_TEST_BANK,
            )
        },
    )
    kwargs.update(overrides)
    return executor.run(**kwargs)


def test_authorized_untampered_executes_exactly_once(tmp_path):
    """REV-005-001 positive control: with a real grant, an untampered
    pipeline claims the grant and executes the side effect exactly once."""
    executor, provider, grant_id, operation_id = _granted_executor(tmp_path)
    outcome = _run_granted(executor, provider, grant_id, operation_id)
    assert outcome.refused is False
    assert provider.write_calls == 1


def test_forged_result_with_valid_grant_refused(monkeypatch, tmp_path):
    """REV-005-001: with a REAL grant and valid isolation, a forged guard
    result is refused and writes zero times -- and the refusal is the
    integrity check, not the grant (the grant is valid; isolation allowed;
    the injected result is ALLOW)."""

    def tamper(pipeline, mp):
        _inject_forged_result(pipeline, mp)

    executor, provider, grant_id, operation_id = _granted_executor(
        tmp_path, tamper=tamper, monkeypatch=monkeypatch
    )
    outcome = _run_granted(executor, provider, grant_id, operation_id)
    assert outcome.refused is True
    assert provider.write_calls == 0


def test_forged_result_executes_when_integrity_disabled(monkeypatch, tmp_path):
    """REV-005-001 reverse: the SAME forged pipeline, with only the
    integrity gate disabled and a FRESH valid grant, executes the side
    effect exactly once. This proves the integrity check is what refuses
    the forged result -- not the grant or isolation."""

    def tamper(pipeline, mp):
        _inject_forged_result(pipeline, mp)

    executor, provider, grant_id, operation_id = _granted_executor(
        tmp_path, tamper=tamper, monkeypatch=monkeypatch
    )
    monkeypatch.setattr(executor, "_verify_guard_pipeline_integrity", lambda **kw: None)
    outcome = _run_granted(executor, provider, grant_id, operation_id)
    assert outcome.refused is False
    assert provider.write_calls == 1


def test_duplicate_result_with_valid_grant_refused(monkeypatch, tmp_path):
    """REV-005-001: same baseline for a duplicated guard result."""

    def tamper(pipeline, mp):
        _duplicate_guard_result(pipeline, mp)

    executor, provider, grant_id, operation_id = _granted_executor(
        tmp_path, tamper=tamper, monkeypatch=monkeypatch
    )
    outcome = _run_granted(executor, provider, grant_id, operation_id)
    assert outcome.refused is True
    assert provider.write_calls == 0


def test_duplicate_result_executes_when_integrity_disabled(monkeypatch, tmp_path):
    """REV-005-001 reverse for a duplicated result."""

    def tamper(pipeline, mp):
        _duplicate_guard_result(pipeline, mp)

    executor, provider, grant_id, operation_id = _granted_executor(
        tmp_path, tamper=tamper, monkeypatch=monkeypatch
    )
    monkeypatch.setattr(executor, "_verify_guard_pipeline_integrity", lambda **kw: None)
    outcome = _run_granted(executor, provider, grant_id, operation_id)
    assert outcome.refused is False
    assert provider.write_calls == 1
