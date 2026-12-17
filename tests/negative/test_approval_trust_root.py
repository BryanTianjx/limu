"""REV-006-P0-002 -- the approval trust root.

The finding: an operator's approval right came from a *session-level
environment marker*. Any process in the session could export
``MEMASSURE_HUMAN_PRESENT``, so the marker proved only that somebody
set a variable -- not that the operator who was approving had seen the
request being approved. The approval was therefore *ambient*: any
process that inherited the environment could approve.

The fix has two independent halves:

1. **Who** is approving -- the verified local identity.
2. **That they saw this request** -- a confirmation of the request's
   *challenge*, a digest of the request's own content, verified against
   a key that lives in a 0600 file rather than in the environment.

These tests pin down that the ambient path is closed, and that the
legitimate path still works.

The tests are reverse-verifiable: removing the confirmation check from
:meth:`AuthorizationService.approve` makes
:func:`test_an_approval_without_a_confirmation_is_refused` fail.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any, Dict

import pytest

from memassure.core.authorization import AuthorizationDenied, AuthorizationService
from memassure.core.authorization.claims import GrantState
from memassure.core.authorization.approval import (
    APPROVAL_CONFIRMATION_ENV,
    ApprovalError,
    FileApprovalProvider,
    confirmation_for,
    resolve_approver_principal,
)
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
    approval_challenge,
)

_OP_TYPE = "memory.e2e"
_TARGET = "bank"
_SCOPE = ["bank:write"]
_PLAN = {
    "operation": "memory.e2e",
    "bank": "bank",
    "probe": "approval-trust",
    "version": 1,
}


def _approver() -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_id="local:approver",
        display_name="approver",
        roles=(PrincipalRole.APPROVER,),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-16T00:00:00Z"
        ),
    )


def _requester() -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_id="client:cli",
        display_name="cli",
        roles=(PrincipalRole.REQUESTER,),
        trust_level=TrustLevel.IDENTIFIED,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-16T00:00:00Z"
        ),
    )


@pytest.fixture()
def provider(tmp_path) -> FileApprovalProvider:
    """An approval provider with an explicit secret (test-only)."""
    return FileApprovalProvider(secret=b"test-secret-not-a-real-key")


def _service(provider, *, approver=None):
    return AuthorizationService(
        approver_resolver=approver or (lambda: _approver()),
        approval_provider=provider,
    )


def _request(service):
    return service.request(
        operation_id="op_approval_001",
        operation_type=_OP_TYPE,
        target_id=_TARGET,
        allowed_scope=list(_SCOPE),
        plan=_PLAN,
        requester=_requester(),
    )


def _confirmation(provider, request) -> str:
    return confirmation_for(
        provider,
        request_id=request.request_id,
        operation_type=request.operation_type,
        target_id=request.target_id,
        plan_digest=request.digest,
    )


# ── the ambient authority ───────────────────────────────────────────────


def test_an_approval_without_a_confirmation_is_refused(provider) -> None:
    """REV-006-P0-002: an approval needs a confirmation.

    The identity alone is not enough. Without the confirmation, the
    approval is refused -- which is what closes the ambient path: a
    process that merely inherited the environment has an identity but
    no confirmation.
    """
    service = _service(provider)
    request = _request(service)

    with pytest.raises(AuthorizationDenied) as excinfo:
        service.approve(request.request_id)

    assert "not confirmed" in str(excinfo.value), (
        f"the refusal does not say why: {excinfo.value}"
    )


def test_a_confirmation_for_another_request_is_refused(provider) -> None:
    """REV-006-P0-002: a confirmation is bound to its request.

    A confirmation captured for one request must not approve another.
    """
    service = _service(provider)
    request = _request(service)

    other = service.request(
        operation_id="op_approval_002",
        operation_type=_OP_TYPE,
        target_id=_TARGET,
        allowed_scope=list(_SCOPE),
        plan={**_PLAN, "probe": "a different operation"},
        requester=_requester(),
    )
    other_confirmation = _confirmation(provider, other)

    with pytest.raises(AuthorizationDenied) as excinfo:
        service.approve(request.request_id, confirmation=other_confirmation)

    assert "does not match" in str(excinfo.value), (
        f"the refusal does not say why: {excinfo.value}"
    )


def test_an_environment_marker_alone_does_not_approve(provider) -> None:
    """REV-006-P0-002: the old environment marker is not enough.

    The marker that used to carry the approval right is set, exactly
    as an inheriting process would set it. The approval is still
    refused, because the marker says nothing about *this* request.
    """
    service = _service(provider)
    request = _request(service)

    os.environ["MEMASSURE_HUMAN_PRESENT"] = "interactive-operator-confirmed"
    try:
        with pytest.raises(AuthorizationDenied):
            service.approve(request.request_id)
    finally:
        os.environ.pop("MEMASSURE_HUMAN_PRESENT", None)


def test_a_random_confirmation_is_refused(provider) -> None:
    """REV-006-P0-002: a guessed confirmation does not work."""
    service = _service(provider)
    request = _request(service)

    with pytest.raises(AuthorizationDenied):
        service.approve(request.request_id, confirmation="not-a-real-mac")


# ── the legitimate path ─────────────────────────────────────────────────


def test_a_correct_confirmation_approves(provider) -> None:
    """REV-006-P0-002: the positive control.

    An operator who confirmed this request's challenge gets a grant.
    The fix must not break the approval flow.
    """
    service = _service(provider)
    request = _request(service)

    grant = service.approve(
        request.request_id, confirmation=_confirmation(provider, request)
    )

    assert grant.grant_id
    assert grant.state is GrantState.ISSUED


def test_the_confirmation_may_come_from_the_environment(provider) -> None:
    """The confirmation may be supplied by the environment.

    It is a *MAC over the challenge*, not a bare flag, so it is still
    bound to the request: an inherited value does not approve a
    different request.
    """
    service = _service(provider)
    request = _request(service)

    os.environ[APPROVAL_CONFIRMATION_ENV] = _confirmation(provider, request)
    try:
        grant = service.approve(request.request_id)
    finally:
        os.environ.pop(APPROVAL_CONFIRMATION_ENV, None)

    assert grant.grant_id


def test_the_challenge_is_derived_from_the_request_content() -> None:
    """The challenge changes when the request changes.

    That is what makes it a binding: it is a digest of the operation,
    the target, the scope and the plan.
    """
    base = approval_challenge(
        request_id="req_1",
        operation_type=_OP_TYPE,
        target_id=_TARGET,
        plan_digest="digest-a",
    )
    same = approval_challenge(
        request_id="req_1",
        operation_type=_OP_TYPE,
        target_id=_TARGET,
        plan_digest="digest-a",
    )
    different_plan = approval_challenge(
        request_id="req_1",
        operation_type=_OP_TYPE,
        target_id=_TARGET,
        plan_digest="digest-b",
    )
    different_target = approval_challenge(
        request_id="req_1",
        operation_type=_OP_TYPE,
        target_id="another-bank",
        plan_digest="digest-a",
    )

    assert base == same
    assert base != different_plan
    assert base != different_target


def test_the_request_carries_its_challenge(provider) -> None:
    """The operator has to be able to see the challenge.

    The request's serialized form carries it, because the CLI prints
    the request and the operator confirms what they see.
    """
    service = _service(provider)
    request = _request(service)

    payload = request.to_dict()
    assert payload["challenge"], "the request carries no challenge"
    assert payload["challenge"] == request.challenge


# ── the trust root itself ───────────────────────────────────────────────


def test_the_secret_file_is_created_with_restrictive_permissions(tmp_path) -> None:
    """The key lives in a 0600 file, not in the environment.

    A world-readable key would give the ambient authority straight
    back.
    """
    secret_path = tmp_path / "approval.key"
    provider = FileApprovalProvider(secret_path=secret_path)

    provider.mac_for("some-challenge")

    assert secret_path.exists()
    mode = secret_path.stat().st_mode
    assert not mode & (stat.S_IRWXG | stat.S_IRWXO), (
        f"the secret is readable by others: {oct(mode)}"
    )


def test_a_readable_secret_is_refused(tmp_path) -> None:
    """A secret that others can read is refused.

    Rather than silently trusting it, the provider says so.
    """
    secret_path = tmp_path / "approval.key"
    secret_path.write_bytes(b"a-secret")
    secret_path.chmod(0o644)

    provider = FileApprovalProvider(secret_path=secret_path)

    with pytest.raises(ApprovalError) as excinfo:
        provider.mac_for("some-challenge")
    assert "0600" in str(excinfo.value)


def test_the_secret_is_not_the_confirmation(provider) -> None:
    """The MAC and the secret are different things.

    The MAC is the public form of the confirmation: it is safe to log,
    to show to the operator, and to compare.
    """
    mac = provider.mac_for("some-challenge")
    assert mac != provider.mac_for("another-challenge")
    assert len(mac) == 64, "the MAC is not a SHA-256 hex digest"
    assert provider.secret_path.name == "approval.key"


def test_the_approver_principal_carries_the_confirmation_proof(provider) -> None:
    """The resolved approver records *that* it was confirmed.

    The audit trail has to show that the approval was bound to the
    request, not merely that somebody approved something.
    """
    service = _service(provider)
    request = _request(service)
    confirmation = _confirmation(provider, request)

    approver = resolve_approver_principal(
        request,
        provider=provider,
        confirmation=confirmation,
        principal=_approver(),
    )

    assert approver.trust_level is TrustLevel.TRUSTED_SESSION
    assert approver.can_approve is True
    assert approver.verification is not None
    assert approver.verification.details["confirmed"] is True
    assert approver.verification.details["challenge"] == request.challenge


def test_the_approver_principal_is_untrusted_without_a_confirmation(
    provider,
) -> None:
    """Without the confirmation, the operator cannot approve.

    The identity is still there -- the operator is who they say they
    are -- but the approval right is not.
    """
    service = _service(provider)
    request = _request(service)

    approver = resolve_approver_principal(
        request,
        provider=provider,
        confirmation="",
        principal=_approver(),
    )

    assert approver.trust_level is TrustLevel.TRUSTED_LOCAL
    assert approver.can_approve is False
    assert approver.verification is not None
    assert approver.verification.details["confirmed"] is False
