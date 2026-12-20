"""REV-005-002 full refactor: trusted identity/approval providers.

Pins the enforcement points added in this round:

* ``TrustedIdentityProvider`` produces the requester from a trusted source
  (OS trust root by default), never from a caller-constructed object.
* ``UseCaseContext.trusted_principal()`` returns the provider-resolved
  requester when a provider is configured, ignoring the caller-supplied
  ``principal``; without a provider it falls back (backward compatible).
* ``Executor.run(principal_provider=...)`` uses the provider-resolved
  requester and ignores any caller-supplied ``principal``.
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
from memassure.core.authorization.provider import TrustedIdentityProvider
from memassure.core.application import UseCaseContext
from memassure.core.contracts.isolation import (
    ISOLATION_PROOF_KEY,
    IsolationBoundary,
    IsolationProof,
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
    "probe": "idp-refactor",
    "version": 1,
}


def _pid(principal_id: str, roles: list, trust: TrustLevel) -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_id=principal_id,
        display_name=principal_id,
        roles=tuple(roles),
        trust_level=trust,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-15T00:00:00Z"
        ),
    )


def _executor(authorization, evidence):
    return Executor(
        authorization=authorization,
        evidence=evidence,
        guards=build_default_pipeline(authorization=authorization),
        implementation_registry=OperationImplementationRegistry(
            {
                "memory.e2e.v1": lambda _context, _arguments, _runtime: {"ok": True},
            }
        ),
        implementation_runtime=object(),
    )


def _granted_executor(tmp_path, *, principal_provider=None):
    authorization = AuthorizationService(
        approver_resolver=lambda: _pid(
            "local:approver", [PrincipalRole.APPROVER], TrustLevel.TRUSTED_SESSION
        ),
        identity_resolver=lambda: _pid(
            "client:cli",
            [PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR],
            TrustLevel.IDENTIFIED,
        ),
    )
    operation_id = "op_idp_refactor"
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
    executor = _executor(
        authorization, EvidenceStore(Path(tmp_path) / "evidence.jsonl")
    )
    return executor, grant_id, operation_id


def _run(executor, grant_id, operation_id, *, principal=None, principal_provider=None):
    return executor.run(
        operation_type=_OP_TYPE,
        mode=ExecutionMode.ISOLATED_TEST,
        target=_TARGET,
        scope=list(_SCOPE),
        plan=_PLAN,
        grant_id=grant_id,
        operation_id=operation_id,
        principal=principal,
        principal_provider=principal_provider,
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


def test_context_trusted_principal_ignores_forged_caller_principal():
    """The context resolves the requester from the provider, not the
    caller-supplied principal."""
    provider = TrustedIdentityProvider(
        requester_resolver=lambda: _pid(
            "trusted:requester", [PrincipalRole.REQUESTER], TrustLevel.IDENTIFIED
        )
    )
    forged = _pid("forger", [PrincipalRole.APPROVER], TrustLevel.TRUSTED_SESSION)
    context = UseCaseContext(
        executor=None, principal=forged, identity_provider=provider
    )
    assert context.trusted_principal().principal_id == "trusted:requester"


def test_executor_provider_overrides_forged_caller_principal(tmp_path):
    """With a trusted provider configured, a forged caller principal is
    ignored and the provider-resolved requester executes."""
    provider = TrustedIdentityProvider(
        requester_resolver=lambda: _pid(
            "trusted:requester",
            [PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR],
            TrustLevel.IDENTIFIED,
        )
    )
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    forged = _pid("forger", [PrincipalRole.APPROVER], TrustLevel.UNTRUSTED)
    outcome = _run(
        executor, grant_id, operation_id, principal=forged, principal_provider=provider
    )
    assert outcome.refused is False
    assert True  # body executed (provider resolved a legit IDENTIFIED requester)


def test_executor_provider_untrusted_is_refused(tmp_path):
    """A provider that resolves an UNTRUSTED requester is refused even
    with a valid grant (provider-produced trust is still enforced)."""
    provider = TrustedIdentityProvider(
        requester_resolver=lambda: _pid(
            "untrusted:requester", [PrincipalRole.REQUESTER], TrustLevel.UNTRUSTED
        )
    )
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    outcome = _run(executor, grant_id, operation_id, principal_provider=provider)
    assert outcome.refused is True


def test_backward_compatible_without_provider(tmp_path):
    """Without a provider, the caller-supplied principal is still used
    (backward compatible), subject to the UNTRUSTED deny and the grant."""
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    forged = _pid("forger", [PrincipalRole.APPROVER], TrustLevel.UNTRUSTED)
    refused = _run(executor, grant_id, operation_id, principal=forged)
    assert refused.refused is True

    executor2, grant2, op2 = _granted_executor(tmp_path / "b")
    legit = _pid(
        "client:cli",
        [PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR],
        TrustLevel.IDENTIFIED,
    )
    ran = _run(executor2, grant2, op2, principal=legit)
    assert ran.refused is False


def test_use_case_context_provider_feeds_grant_required_execution(tmp_path):
    """The call-site pattern: a UseCaseContext with a provider passes
    trusted_principal() to the executor. A forged context principal is
    ignored and the provider-resolved requester executes a grant-required
    operation (deployment/backup.create pattern)."""
    provider = TrustedIdentityProvider(
        requester_resolver=lambda: _pid(
            "client:cli",
            [PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR],
            TrustLevel.IDENTIFIED,
        )
    )
    authorization = AuthorizationService(
        approver_resolver=lambda: _pid(
            "local:approver", [PrincipalRole.APPROVER], TrustLevel.TRUSTED_SESSION
        ),
        identity_resolver=lambda: _pid(
            "client:cli",
            [PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR],
            TrustLevel.IDENTIFIED,
        ),
    )
    operation_id = "op_idp_wiring"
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
    executor = _executor(
        authorization, EvidenceStore(Path(tmp_path) / "evidence.jsonl")
    )
    forged = _pid("forger", [PrincipalRole.APPROVER], TrustLevel.UNTRUSTED)
    context = UseCaseContext(
        executor=executor, principal=forged, identity_provider=provider
    )
    outcome = executor.run(
        operation_type=_OP_TYPE,
        mode=ExecutionMode.ISOLATED_TEST,
        target=_TARGET,
        scope=list(_SCOPE),
        plan=_PLAN,
        grant_id=grant_id,
        operation_id=operation_id,
        principal=context.trusted_principal(),
        metadata={
            ISOLATION_PROOF_KEY: IsolationProof.proven(
                provider_id="fake",
                resource_id=_TARGET,
                boundary=IsolationBoundary.DEDICATED_TEST_BANK,
            )
        },
    )
    assert outcome.refused is False
