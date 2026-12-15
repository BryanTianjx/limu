"""NEG-AUTH-001..004 -- the approval trust boundary.

MEMASSURE-AUD-002 finding F01: the approver's identity used to be a
caller-supplied string, so any caller could declare itself a trusted
approver.

These tests assert the four negative cases the audit requires:

* NEG-AUTH-001 -- an agent claiming to be the operator must be refused.
* NEG-AUTH-002 -- a forged ``approved_by`` parameter must not elevate
  privilege.
* NEG-AUTH-003 -- the requester and the approver must be distinct
  principals.
* NEG-AUTH-004 -- an approval with no trusted identity context must be
  refused.

And the positive case, because a trust boundary that refuses everything
is not a trust boundary.
"""
from __future__ import annotations

import pytest

from memassure.core.authorization import (
    AuthorizationDenied,
    AuthorizationService,
)
from memassure.core.authorization.identity import (
    IdentityError,
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
    assert_separation_of_duties,
    resolve_client_principal,
    resolve_local_principal,
    untrusted_principal,
)


def _verified(
    principal_id: str,
    *,
    roles=(PrincipalRole.REQUESTER, PrincipalRole.APPROVER),
    trust_level: TrustLevel = TrustLevel.TRUSTED_SESSION,
) -> PrincipalIdentity:
    """A principal with a verification context."""
    return PrincipalIdentity(
        principal_id=principal_id,
        display_name=principal_id,
        roles=tuple(roles),
        trust_level=trust_level,
        verification=VerificationContext(
            mechanism="test",
            verified_at="2026-12-15T00:00:00Z",
            details={"test": True},
        ),
    )


def _request(service: AuthorizationService, *, requester=None):
    """Create a request with a distinct requester."""
    return service.request(
        operation_id="op_test",
        operation_type="test.apply",
        target_id="target",
        allowed_scope=["deployment.apply"],
        plan={"steps": ["one"]},
        requester=requester or _verified("local:requester"),
    )


# ── NEG-AUTH-001 ─────────────────────────────────────────────────────────
def test_neg_auth_001_an_agent_claiming_to_be_the_operator_is_refused() -> None:
    """NEG-AUTH-001: an unverified self-declaration cannot approve."""
    service = AuthorizationService()
    request = _request(service)

    # The agent claims to be the operator, but it carries no verified
    # identity -- its trust level is untrusted.
    claiming_agent = PrincipalIdentity(
        principal_id="local-admin",
        display_name="local-admin",
        roles=(PrincipalRole.REQUESTER, PrincipalRole.APPROVER),
        trust_level=TrustLevel.UNTRUSTED,
        verification=None,
    )
    service = AuthorizationService(
        approver_resolver=lambda: claiming_agent,
    )
    with pytest.raises(AuthorizationDenied):
        service.approve(request.request_id)

    # The same is true when it carries a verification of an untrusted
    # mechanism.
    forged = PrincipalIdentity(
        principal_id="local-admin",
        display_name="local-admin",
        roles=(PrincipalRole.APPROVER,),
        trust_level=TrustLevel.UNTRUSTED,
        verification=VerificationContext(mechanism="self-declared"),
    )
    service = AuthorizationService(
        approver_resolver=lambda: forged,
    )
    with pytest.raises(AuthorizationDenied):
        service.approve(request.request_id)


# ── NEG-AUTH-002 ─────────────────────────────────────────────────────────
def test_neg_auth_002_a_forged_approved_by_parameter_elevates_nothing() -> None:
    """NEG-AUTH-002: there is no ``approved_by`` parameter any more."""
    service = AuthorizationService()
    request = _request(service)

    with pytest.raises(TypeError):
        service.approve(request.request_id, approved_by="local-admin")  # type: ignore[call-arg]

    # And the caller cannot inject an approver through the request
    # either: the request carries a principal, and the requester's
    # identity is not the approver's.
    service = AuthorizationService(
        approver_resolver=lambda: _verified("local:requester"),
    )
    with pytest.raises(AuthorizationDenied):
        service.approve(request.request_id)


def test_neg_auth_002_the_cli_has_no_approved_by_option() -> None:
    """NEG-AUTH-002: the entry point must not offer the parameter."""
    import inspect

    from memassure.apps.cli import main as cli_main

    source = inspect.getsource(cli_main)
    assert "--approved-by" not in source, (
        "the CLI must not offer a caller-controlled approver identity"
    )


# ── NEG-AUTH-003 ─────────────────────────────────────────────────────────
def test_neg_auth_003_the_requester_and_the_approver_must_differ() -> None:
    """NEG-AUTH-003: self-approval is refused."""
    same = _verified("local:same-person")
    service = AuthorizationService(
        approver_resolver=lambda: same,
    )
    request = _request(service, requester=same)
    # The same principal is both requester and approver.
    with pytest.raises(AuthorizationDenied) as excinfo:
        service.approve(request.request_id)
    assert "separation of duties" in str(excinfo.value)


def test_neg_auth_003_the_approver_and_the_executor_must_differ() -> None:
    """NEG-AUTH-003: the executor must be a third principal."""
    requester = _verified("local:requester")
    approver = _verified("local:approver")
    executor = _verified("local:approver")

    with pytest.raises(IdentityError):
        assert_separation_of_duties(
            requester=requester, approver=approver, executor=executor
        )


# ── NEG-AUTH-004 ─────────────────────────────────────────────────────────
def test_neg_auth_004_an_approval_without_a_trusted_identity_is_refused() -> None:
    """NEG-AUTH-004: no trusted identity context, no approval."""
    service = AuthorizationService()
    request = _request(service)

    service = AuthorizationService(
        approver_resolver=lambda: untrusted_principal("no identity"),
    )
    with pytest.raises(AuthorizationDenied):
        service.approve(request.request_id)


def test_neg_auth_004_the_untrusted_principal_cannot_approve() -> None:
    """NEG-AUTH-004: the untrusted principal is not an approver."""
    principal = untrusted_principal("test")
    assert principal.can_approve is False
    assert principal.is_verified is True
    assert principal.trust_level is TrustLevel.UNTRUSTED


# ── the positive path ────────────────────────────────────────────────────
def test_a_verified_local_principal_can_approve() -> None:
    """The trust boundary must permit a legitimate approval."""
    service = AuthorizationService(
        approver_resolver=lambda: _verified("local:approver"),
    )
    request = _request(service)
    grant = service.approve(request.request_id)

    assert grant.approver is not None
    assert grant.approver.principal_id == "local:approver"
    assert grant.approval_source == "local-cli"


def test_the_approval_records_the_verification_context_but_no_secret() -> None:
    """The audit record carries the verification, never the material."""
    service = AuthorizationService(
        approver_resolver=lambda: _verified("local:approver"),
    )
    request = _request(service)
    grant = service.approve(request.request_id)

    record = grant.to_dict()
    assert record["approver"]["principal_id"] == "local:approver"
    assert record["approver"]["trust_level"] == "trusted_session"
    assert record["approver"]["verification"]["mechanism"] == "test"

    # The whole record must be free of anything that looks like a
    # credential.
    import json

    text = json.dumps(record).lower()
    for forbidden in ("password", "api_key", "secret", "bearer "):
        assert forbidden not in text


def test_the_local_principal_is_resolved_from_the_environment() -> None:
    """The identity comes from the operating system, not a parameter."""
    principal = resolve_local_principal()
    assert principal.principal_id.startswith("local:")
    assert principal.is_verified is True
    # Whether it may approve depends on the session, but it is always
    # identified.
    assert principal.trust_level in (
        TrustLevel.TRUSTED_SESSION,
        TrustLevel.UNTRUSTED,
    )


def test_a_non_interactive_session_is_not_trusted_to_approve() -> None:
    """A CI runner or an agent harness must not be able to approve."""
    principal = resolve_local_principal(require_interactive=True)
    assert principal.can_approve is False
    assert principal.trust_level is TrustLevel.UNTRUSTED


# ── the client side ─────────────────────────────────────────────────────


def test_the_client_principal_is_identified_but_cannot_approve() -> None:
    """The agent side is identified, and never trusted to approve."""
    principal = resolve_client_principal("mcp")
    assert principal.principal_id == "client:mcp"
    assert principal.trust_level is TrustLevel.IDENTIFIED
    assert principal.can_approve is False
    assert principal.has_role(PrincipalRole.REQUESTER)
    assert principal.has_role(PrincipalRole.EXECUTOR)
    assert not principal.has_role(PrincipalRole.APPROVER)


def test_the_client_channel_cannot_be_chosen_by_the_agent() -> None:
    """The channel is fixed by the composition root, not by the caller."""
    # The MCP server builds its client with the "mcp" channel; an agent
    # calling it cannot ask for a different identity.
    from memassure.mcp import MemAssureMCPServer

    server = MemAssureMCPServer()
    assert server.client.authorization._identity_resolver().principal_id == (
        "client:mcp"
    )


def test_separation_of_duties_is_enforced_by_the_service() -> None:
    """The service refuses an approval by the requester."""
    service = AuthorizationService()
    client = resolve_client_principal("cli")
    request = service.request(
        operation_id="op_test",
        operation_type="test.apply",
        target_id="target",
        allowed_scope=["deployment.apply"],
        plan={"steps": ["one"]},
        requester=client,
    )

    # The client cannot approve its own request.
    client_service = AuthorizationService(
        approver_resolver=lambda: client,
    )
    client_service._requests[request.request_id] = request
    with pytest.raises(AuthorizationDenied):
        client_service.approve(request.request_id)

    # A verified local operator can.
    operator_service = AuthorizationService(
        approver_resolver=lambda: _verified("local:operator"),
    )
    operator_service._requests[request.request_id] = request
    grant = operator_service.approve(request.request_id)
    assert grant.approver is not None
    assert grant.approver.principal_id != client.principal_id
