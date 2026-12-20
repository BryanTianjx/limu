"""REV-006-P0-003 -- the isolation guard must not trust the caller.

The finding: the isolation guard read a caller-supplied mapping out of
the operation metadata and believed it::

    decision = context.metadata.get("isolation")
    if isinstance(decision, dict):
        if decision.get("allowed") is True:
            return GuardVerdict.ALLOW

So any code that could reach ``Executor.run`` could assert
``{"isolation": {"allowed": True}}`` and the guard would wave the write
through -- no proof, no provider binding, no resource binding, no
expiry check, no production approval.

The guard now verifies the *proof* itself: the provider's own assertion
that a resource is disposable. These tests pin down that a caller
cannot forge a permit, and that the legitimate path still works.

The tests are reverse-verifiable: restoring the old boolean check makes
:func:`test_a_caller_supplied_allowed_mapping_is_refused` fail.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import pytest

from memassure.core.authorization import AuthorizationService
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from memassure.core.contracts.isolation import (
    ISOLATION_DECISION_KEY,
    ISOLATION_PROOF_KEY,
    IsolationBoundary,
    IsolationProof,
    IsolationProofState,
    ProductionApproval,
)
from memassure.core.evidence import EvidenceStore
from memassure.core.execution import Executor, ExecutionMode
from memassure.core.execution.implementations import OperationImplementationRegistry
from memassure.core.execution.guards import build_default_pipeline

_OP_TYPE = "memory.e2e"
_TARGET = "bank"
_SCOPE = ["bank:write"]
_PLAN = {
    "operation": "memory.e2e",
    "bank": "bank",
    "probe": "isolation-forgery",
    "version": 1,
}


def _executor_with_provider(authorization, evidence, pipeline, provider):
    def write(_context, _arguments, runtime):
        return runtime.write()

    return Executor(
        authorization=authorization,
        evidence=evidence,
        guards=pipeline,
        implementation_registry=OperationImplementationRegistry(
            {
                "memory.e2e.v1": write,
            }
        ),
        implementation_runtime=provider,
    )


def _principal(principal_id: str, roles) -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_id=principal_id,
        display_name=principal_id,
        roles=tuple(roles),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-16T00:00:00Z"
        ),
    )


def _approver() -> PrincipalIdentity:
    return _principal("local:approver", (PrincipalRole.APPROVER,))


def _requester() -> PrincipalIdentity:
    return _principal("client:cli", (PrincipalRole.REQUESTER,))


def _granted_executor(tmp_path, *, provider_id: str = "fake"):
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver(),
        identity_resolver=lambda: _requester(),
    )
    operation_id = "op_isolation_001"
    request = authorization.request(
        operation_id=operation_id,
        operation_type=_OP_TYPE,
        target_id=_TARGET,
        allowed_scope=list(_SCOPE),
        plan=_PLAN,
    )
    grant_id = authorization.approve(
        request.request_id, confirmation=authorization.confirmation_for(request)
    ).grant_id
    pipeline = build_default_pipeline(
        authorization=authorization, provider_id=provider_id
    )
    evidence = EvidenceStore(Path(tmp_path) / "evidence.jsonl")
    # The trusted runtime is a constructor argument (REV-010-F010): an
    # Executor with a registry but no runtime is refused outright. The
    # placeholder here is never reached -- ``_run`` recomposes the
    # Executor with the real counting provider before executing.
    executor = _executor_with_provider(
        authorization, evidence, pipeline, _CountingProvider()
    )
    return executor, grant_id, operation_id


class _CountingProvider:
    """A provider whose write path the test counts."""

    provider_id = "fake"

    def __init__(self) -> None:
        self.write_calls = 0

    def write(self) -> None:
        """The side effect."""
        self.write_calls += 1


def _run(executor, provider, grant_id, operation_id, metadata):
    # Recompose a test Executor with the provider runtime injected at
    # construction time; never mutate the Executor's private runtime.
    executor = _executor_with_provider(
        executor.authorization,
        executor.evidence,
        executor.guards,
        provider,
    )
    return executor.run(
        operation_type=_OP_TYPE,
        mode=ExecutionMode.ISOLATED_TEST,
        target=_TARGET,
        scope=list(_SCOPE),
        plan=_PLAN,
        grant_id=grant_id,
        operation_id=operation_id,
        principal=_requester(),
        metadata=metadata,
    )


# ── the forgery ─────────────────────────────────────────────────────────


def test_a_caller_supplied_allowed_mapping_is_refused(tmp_path) -> None:
    """REV-006-P0-003: the old boolean permit no longer works.

    This is the exact shape the audit named. It is refused, and the
    provider's write path is never reached.
    """
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {"isolation": {"allowed": True, "provider_id": "fake", "resource_id": _TARGET}},
    )

    assert outcome.refused is True, (
        "the caller-supplied 'allowed' mapping was believed: a forged "
        "isolation permit let the side effect through"
    )
    assert provider.write_calls == 0, (
        "the provider's write path was reached with a forged permit"
    )


def test_a_caller_supplied_isolated_flag_is_refused(tmp_path) -> None:
    """REV-006-P0-003: the other caller-controlled shortcut is gone too.

    The old guard also accepted a bare ``isolated: True``.
    """
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    outcome = _run(executor, provider, grant_id, operation_id, {"isolated": True})

    assert outcome.refused is True
    assert provider.write_calls == 0


def test_a_caller_supplied_decision_mapping_is_refused(tmp_path) -> None:
    """REV-006-P0-003: the *decision* key is not trusted either.

    A caller cannot pre-write the verdict the guard is supposed to
    compute; the guard overwrites it with its own.
    """
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {
            ISOLATION_DECISION_KEY: {
                "allowed": True,
                "state": "proven",
                "reason": "caller says so",
            }
        },
    )

    assert outcome.refused is True, "a caller-supplied decision was believed"
    assert provider.write_calls == 0


def test_a_caller_supplied_proof_for_another_resource_is_refused(tmp_path) -> None:
    """REV-006-P0-003: a proof is bound to its resource.

    A valid proof about *another* bank must not let a write to this one
    through -- that is how a proof gets reused across banks.
    """
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    proof = IsolationProof.proven(
        provider_id="fake",
        resource_id="some-other-bank",
        boundary=IsolationBoundary.DEDICATED_TEST_BANK,
    )
    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: proof},
    )

    assert outcome.refused is True, (
        "a proof about another resource let the write through"
    )
    assert provider.write_calls == 0


def test_a_caller_supplied_proof_from_another_provider_is_refused(tmp_path) -> None:
    """REV-006-P0-003: a proof is bound to its provider."""
    executor, grant_id, operation_id = _granted_executor(
        tmp_path, provider_id="hindsight"
    )
    provider = _CountingProvider()

    proof = IsolationProof.proven(
        provider_id="some-other-provider",
        resource_id=_TARGET,
        boundary=IsolationBoundary.DEDICATED_TEST_BANK,
    )
    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: proof},
    )

    assert outcome.refused is True, (
        "a proof from another provider let the write through"
    )
    assert provider.write_calls == 0


def test_an_expired_proof_is_refused(tmp_path) -> None:
    """REV-006-P0-003: an expired proof does not authorise a write."""
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    proof = IsolationProof.proven(
        provider_id="fake",
        resource_id=_TARGET,
        boundary=IsolationBoundary.DEDICATED_TEST_BANK,
        ttl_seconds=-1.0,
    )
    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: proof},
    )

    assert outcome.refused is True, "an expired proof let the write through"
    assert provider.write_calls == 0


def test_a_not_verifiable_proof_is_refused(tmp_path) -> None:
    """REV-006-P0-003: a provider that cannot prove isolation refuses.

    The provider is the only thing that knows whether a resource is
    disposable. When it says "I cannot tell", the answer is no.
    """
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    proof = IsolationProof.not_verifiable(
        provider_id="fake",
        resource_id=_TARGET,
        detail="the provider cannot determine this",
    )
    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: proof},
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


def test_a_production_proof_needs_a_production_approval(tmp_path) -> None:
    """REV-006-P0-003: production is not writable by default.

    A production proof without a production approval is refused.
    """
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    proof = IsolationProof.production_resource(
        provider_id="fake",
        resource_id=_TARGET,
        detail="this is the customer's production data",
    )
    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: proof},
    )

    assert outcome.refused is True, (
        "a production resource was written without a production approval"
    )
    assert provider.write_calls == 0


def test_a_production_approval_for_another_resource_is_refused(tmp_path) -> None:
    """REV-006-P0-003: a production approval is bound to its resource."""
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    proof = IsolationProof.production_resource(
        provider_id="fake",
        resource_id=_TARGET,
        detail="production",
    )
    approval = ProductionApproval(grant_id="grant_x", resource_id="other-bank")
    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: proof, "production_approval": approval},
    )

    assert outcome.refused is True, (
        "a production approval for another resource let the write through"
    )
    assert provider.write_calls == 0


# ── the legitimate path ─────────────────────────────────────────────────


def test_a_valid_proof_allows_the_write(tmp_path) -> None:
    """REV-006-P0-003: the positive control.

    A genuine proof, issued by the provider about the right resource,
    still authorises the write exactly once. The fix must not break
    the isolated-test path.
    """
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    proof = IsolationProof.proven(
        provider_id="fake",
        resource_id=_TARGET,
        boundary=IsolationBoundary.DEDICATED_TEST_BANK,
    )
    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: proof},
    )

    assert outcome.refused is False, (
        f"a valid isolation proof was refused: {outcome.error}"
    )
    assert provider.write_calls == 1


def test_a_valid_production_proof_with_its_approval_allows_the_write(
    tmp_path,
) -> None:
    """REV-006-P0-003: production with a matching approval is allowed."""
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    proof = IsolationProof.production_resource(
        provider_id="fake",
        resource_id=_TARGET,
        detail="production, explicitly approved",
    )
    approval = ProductionApproval(grant_id=grant_id, resource_id=_TARGET)
    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: proof, "production_approval": approval},
    )

    assert outcome.refused is False, (
        f"a valid production approval was refused: {outcome.error}"
    )
    assert provider.write_calls == 1


def test_the_verified_verdict_is_recorded_for_the_audit(tmp_path) -> None:
    """The guard's own verdict is what the audit records.

    Not the caller's word: the verdict the guard computed, with the
    provider and resource it verified against.

    The verdict is recorded on the execution context, not in the
    caller's own metadata mapping: the caller supplied the proof, so
    the caller must not also get to write the verdict.
    """
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    proof = IsolationProof.not_verifiable(
        provider_id="fake",
        resource_id=_TARGET,
        detail="the provider cannot determine this",
    )
    metadata: Dict[str, Any] = {ISOLATION_PROOF_KEY: proof}
    outcome = _run(executor, provider, grant_id, operation_id, metadata)

    assert outcome.refused is True
    recorded = outcome.context.metadata.get(ISOLATION_DECISION_KEY)
    assert recorded is not None, (
        "the guard recorded no verdict: the refusal cannot be audited"
    )
    assert recorded["allowed"] is False
    assert recorded["provider_id"] == "fake"
    assert recorded["resource_id"] == _TARGET
    assert recorded["state"] == IsolationProofState.NOT_VERIFIABLE.value
    assert recorded["reason"], "the refusal carries no reason"

    # And the caller's own mapping was not the source of it.
    assert ISOLATION_DECISION_KEY not in metadata, (
        "the verdict was written into the caller's metadata mapping: the "
        "caller could have pre-written it"
    )


def test_the_refusal_reason_reaches_the_result(tmp_path) -> None:
    """The refusal says *why*.

    An operator who cannot tell a production target from an expired
    proof cannot act on the refusal.
    """
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    proof = IsolationProof.production_resource(
        provider_id="fake",
        resource_id=_TARGET,
        detail="production",
    )
    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: proof},
    )

    assert outcome.refused is True
    assert "production" in outcome.error.lower(), (
        f"the refusal does not say why: {outcome.error!r}"
    )
