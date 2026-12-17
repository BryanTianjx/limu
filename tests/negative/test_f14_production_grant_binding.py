"""F14: a production approval is valid only with a real, bound grant.

The verifier must query the AuthorizationStore and check the grant's
state, target, operation, scope, plan, approver and expiry. A
caller-constructed approval with a random grant id, a grant for another
target/operation/scope/plan, a revoked/expired grant, or a mismatched
approver must be refused.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence, Tuple

from memassure.core.authorization import AuthorizationService
from memassure.core.authorization.claims import GrantState
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from memassure.core.authorization.store import AuthorizationStore
from memassure.core.contracts.isolation import (
    IsolationProof,
    ProductionApproval,
    decide_isolation,
)
from memassure.core.contracts.operation import plan_digest

_RESOURCE = "prod-bank"
_SCOPE = ["deployment.apply"]
_OTHER_SCOPE = ["memory.write"]


def _principal(
    principal_id: str,
    roles: Sequence[PrincipalRole],
    trust_level: TrustLevel,
) -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_id=principal_id,
        display_name=principal_id,
        roles=tuple(roles),
        trust_level=trust_level,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-17T00:00:00Z"
        ),
    )


def _setup(
    tmp_path,
    *,
    target: str = _RESOURCE,
    scope: Sequence[str] = _SCOPE,
    plan: Optional[Dict[str, Any]] = None,
    operation_id: str = "op_f14",
) -> Tuple[AuthorizationStore, Any, Any, Dict[str, Any]]:
    """Create a requester/approver service, a grant and its plan."""
    requester = _principal(
        "local:requester", (PrincipalRole.REQUESTER,), TrustLevel.IDENTIFIED
    )
    approver = _principal(
        "local:approver",
        (PrincipalRole.APPROVER,),
        TrustLevel.TRUSTED_SESSION,
    )
    store = AuthorizationStore(tmp_path / "auth.json")
    service = AuthorizationService(
        store=store,
        identity_resolver=lambda: requester,
        approver_resolver=lambda: approver,
    )
    plan = plan if plan is not None else {"steps": ["one"]}
    request = service.request(
        operation_id=operation_id,
        operation_type="test.apply",
        target_id=target,
        allowed_scope=list(scope),
        plan=plan,
    )
    grant = service.approve(
        request.request_id, confirmation=service.confirmation_for(request)
    )
    return store, grant, request, plan


def _approval(
    grant: Any, *, resource_id: str = _RESOURCE, approved_by: str = ""
) -> ProductionApproval:
    return ProductionApproval(
        grant_id=grant.grant_id,
        resource_id=resource_id,
        approved_by=approved_by,
    )


def _decide(
    *,
    store: AuthorizationStore,
    grant: Any,
    resource_id: str = _RESOURCE,
    scope: Sequence[str] = _SCOPE,
    plan: Optional[Dict[str, Any]] = None,
    operation_id: str = "op_f14",
    approved_by: str = "",
) -> Any:
    plan = plan if plan is not None else {"steps": ["one"]}
    return decide_isolation(
        proof=IsolationProof.production_resource(
            provider_id="fake", resource_id=resource_id
        ),
        provider_id="fake",
        resource_id=resource_id,
        production_approval=_approval(
            grant, resource_id=resource_id, approved_by=approved_by
        ),
        authorization_store=store,
        operation_id=operation_id,
        scope=list(scope),
        plan_digest=plan_digest(plan),
    )


def test_f14_a_real_grant_backed_approval_is_allowed(tmp_path) -> None:
    store, grant, request, plan = _setup(tmp_path)
    decision = _decide(store=store, grant=grant, operation_id=request.operation_id)
    assert decision.allowed is True
    assert decision.production_approved is True


def test_f14_approval_without_the_store_is_refused(tmp_path) -> None:
    store, grant, request, plan = _setup(tmp_path)
    decision = decide_isolation(
        proof=IsolationProof.production_resource(
            provider_id="fake", resource_id=_RESOURCE
        ),
        provider_id="fake",
        resource_id=_RESOURCE,
        production_approval=_approval(grant),
        operation_id=request.operation_id,
        scope=_SCOPE,
        plan_digest=plan_digest(plan),
    )
    assert decision.allowed is False
    assert "no authorization store" in decision.reason


def test_f14_approval_for_another_target_is_refused(tmp_path) -> None:
    store, grant, request, plan = _setup(
        tmp_path, target="other-bank", operation_id="op_other_target"
    )
    decision = _decide(store=store, grant=grant, operation_id=request.operation_id)
    assert decision.allowed is False
    assert "other-bank" in decision.reason


def test_f14_approval_for_another_operation_is_refused(tmp_path) -> None:
    store, grant, request, plan = _setup(tmp_path, operation_id="op_f14")
    decision = _decide(store=store, grant=grant, operation_id="op_other_operation")
    assert decision.allowed is False
    assert "another operation" in decision.reason


def test_f14_grant_plan_mismatch_is_refused(tmp_path) -> None:
    store, grant, request, plan = _setup(tmp_path, operation_id="op_f14")
    other_plan = {"steps": ["two"]}
    decision = _decide(
        store=store,
        grant=grant,
        operation_id=request.operation_id,
        plan=other_plan,
    )
    assert decision.allowed is False
    assert "different plan" in decision.reason


def test_f14_grant_scope_mismatch_is_refused(tmp_path) -> None:
    store, grant, request, plan = _setup(tmp_path, operation_id="op_f14")
    decision = _decide(
        store=store,
        grant=grant,
        operation_id=request.operation_id,
        scope=_OTHER_SCOPE,
    )
    assert decision.allowed is False
    assert "does not cover scope" in decision.reason


def test_f14_revoked_grant_is_refused(tmp_path) -> None:
    store, grant, request, plan = _setup(tmp_path, operation_id="op_f14")
    grant.state = GrantState.REVOKED
    store.update_grant(grant)
    decision = _decide(store=store, grant=grant, operation_id=request.operation_id)
    assert decision.allowed is False
    assert "revoked" in decision.reason


def test_f14_expired_grant_is_refused(tmp_path) -> None:
    store, grant, request, plan = _setup(tmp_path, operation_id="op_f14")
    grant.expires_at = "2020-01-01T00:00:00Z"
    store.update_grant(grant)
    decision = _decide(store=store, grant=grant, operation_id=request.operation_id)
    assert decision.allowed is False
    assert "expired" in decision.reason


def test_f14_approver_mismatch_is_refused(tmp_path) -> None:
    store, grant, request, plan = _setup(tmp_path, operation_id="op_f14")
    decision = _decide(
        store=store,
        grant=grant,
        operation_id=request.operation_id,
        approved_by="local:forged",
    )
    assert decision.allowed is False
    assert "does not match the grant approver" in decision.reason


def test_f14_unknown_grant_is_refused(tmp_path) -> None:
    store, grant, request, plan = _setup(tmp_path, operation_id="op_f14")
    decision = decide_isolation(
        proof=IsolationProof.production_resource(
            provider_id="fake", resource_id=_RESOURCE
        ),
        provider_id="fake",
        resource_id=_RESOURCE,
        production_approval=ProductionApproval(
            grant_id="grant_does_not_exist", resource_id=_RESOURCE
        ),
        authorization_store=store,
        operation_id=request.operation_id,
        scope=_SCOPE,
        plan_digest=plan_digest(plan),
    )
    assert decision.allowed is False
    assert "no authorization grant" in decision.reason
