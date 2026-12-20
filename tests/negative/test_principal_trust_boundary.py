"""Principal trust boundary at the execution layer (REV-005-002).

A caller can construct a PrincipalIdentity with any trust_level /
verification / roles it likes. This file pins down what that may and
may not achieve:

* an UNTRUSTED principal is refused even when it carries a verification
  object and approver roles and even when a valid grant exists
  (principal_guard no longer trusts "verification is not None" alone);
* a forged TRUSTED_SESSION principal passed to Executor is not itself an
  approval -- executing a grant-required operation still needs a real,
  resolver-approved grant, so a forged principal without one refuses;
* a legitimate IDENTIFIED requester with a real grant still executes.

Approval itself remains the grant guard's job, resolved by the trusted
approver (never a caller-supplied approver).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from memassure.core.authorization import AuthorizationService
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from memassure.core.contracts.isolation import (
    ISOLATION_PROOF_KEY,
    IsolationBoundary,
    IsolationProof,
)
from memassure.core.evidence import EvidenceStore
from memassure.core.execution import Executor, ExecutionMode
from memassure.core.execution.guards import build_default_pipeline
from memassure.core.execution.implementations import OperationImplementationRegistry


_OP_TYPE = "memory.e2e"
_TARGET = "bank"
_SCOPE = ["bank:write"]
_PLAN = {
    "operation": "memory.e2e",
    "bank": "bank",
    "probe": "principal-trust",
    "version": 1,
}


def _principal(
    principal_id: str,
    roles: List[PrincipalRole],
    trust_level: TrustLevel,
    *,
    with_verification: bool = True,
) -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_id=principal_id,
        display_name=principal_id,
        roles=tuple(roles),
        trust_level=trust_level,
        verification=(
            VerificationContext(mechanism="test", verified_at="2026-12-15T00:00:00Z")
            if with_verification
            else None
        ),
    )


def _approver() -> PrincipalIdentity:
    return _principal(
        "local:approver", [PrincipalRole.APPROVER], TrustLevel.TRUSTED_SESSION
    )


def _requester() -> PrincipalIdentity:
    return _principal(
        "client:cli",
        [PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR],
        TrustLevel.IDENTIFIED,
    )


def _granted_executor(tmp_path, principal: PrincipalIdentity, *, grant: bool = True):
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver(),
        identity_resolver=lambda: _requester(),
    )
    operation_id = "op_principal_trust"
    grant_id = None
    if grant:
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
    pipeline = build_default_pipeline(authorization=authorization)

    def run_e2e(_context, _arguments, runtime):
        return runtime.run_e2e()

    executor = Executor(
        authorization=authorization,
        evidence=EvidenceStore(Path(tmp_path) / "evidence.jsonl"),
        guards=pipeline,
        implementation_registry=OperationImplementationRegistry(
            {
                "memory.e2e.v1": run_e2e,
            }
        ),
        # The trusted runtime is a constructor argument (REV-010-F010).
        # The placeholder is never reached: ``_run`` recomposes the
        # Executor with the real provider before executing.
        implementation_runtime=_Provider(),
    )
    return executor, grant_id, operation_id


class _Provider:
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

    def isolation_proof(self, resource_id: str):
        from memassure.core.contracts.isolation import IsolationProof

        return IsolationProof.not_verifiable(
            provider_id=self.provider_id,
            resource_id=resource_id,
            detail="not verifiable",
        )

    def run_e2e(self) -> Dict[str, Any]:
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


def _run(executor, provider, grant_id, operation_id, principal):
    # Recompose a test Executor with the provider runtime injected at
    # construction time; never mutate the Executor's private runtime.
    def run_e2e(_context, _arguments, runtime):
        return runtime.run_e2e()

    executor = Executor(
        authorization=executor.authorization,
        evidence=executor.evidence,
        guards=executor.guards,
        implementation_registry=OperationImplementationRegistry(
            {
                "memory.e2e.v1": run_e2e,
            }
        ),
        implementation_runtime=provider,
    )
    return executor.run(
        operation_type=_OP_TYPE,
        mode=ExecutionMode.ISOLATED_TEST,
        target=_TARGET,
        scope=list(_SCOPE),
        plan=_PLAN,
        grant_id=grant_id,
        operation_id=operation_id,
        principal=principal,
        # REV-006-P0-003: the operation carries the *proof*, not a
        # verdict. The isolation guard verifies the proof itself.
        metadata={
            ISOLATION_PROOF_KEY: IsolationProof.proven(
                provider_id="fake",
                resource_id=_TARGET,
                boundary=IsolationBoundary.DEDICATED_TEST_BANK,
            )
        },
    )


def test_untrusted_principal_refused_even_with_valid_grant(tmp_path):
    """REV-005-002: a forged UNTRUSTED principal carrying a verification
    object and APPROVER role is refused by the principal guard, even with
    a valid grant -- it must not execute."""
    executor, grant_id, operation_id = _granted_executor(
        tmp_path, _principal("attacker", [PrincipalRole.APPROVER], TrustLevel.UNTRUSTED)
    )
    provider = _Provider()
    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        _principal("attacker", [PrincipalRole.APPROVER], TrustLevel.UNTRUSTED),
    )
    assert outcome.refused is True
    assert provider.write_calls == 0


def test_forged_trusted_session_principal_alone_cannot_execute(tmp_path):
    """REV-005-002: a forged TRUSTED_SESSION+APPROVER principal is not an
    approval. With no real grant, a grant-required operation still
    refuses -- constructing the principal object grants nothing."""
    forged = _principal(
        "forger",
        [PrincipalRole.REQUESTER, PrincipalRole.APPROVER],
        TrustLevel.TRUSTED_SESSION,
    )
    executor, _, operation_id = _granted_executor(tmp_path, forged, grant=False)
    provider = _Provider()
    outcome = _run(executor, provider, None, operation_id, forged)
    assert outcome.refused is True
    assert provider.write_calls == 0


def test_identified_requester_with_valid_grant_executes(tmp_path):
    """REV-005-002 positive: a legitimate IDENTIFIED requester with a real
    grant still executes (the fix must not break the requester model)."""
    executor, grant_id, operation_id = _granted_executor(tmp_path, _requester())
    provider = _Provider()
    outcome = _run(executor, provider, grant_id, operation_id, _requester())
    assert outcome.refused is False
    assert provider.write_calls == 1
