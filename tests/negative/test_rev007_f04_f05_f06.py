"""REV-007 F04/F05/F06 negative tests.

F04: a grant in EXECUTING or any terminal state may not be released,
so a body failure after the side effect started cannot re-activate the
grant and duplicate the work.
F05: one request produces at most one grant, even under concurrent
approvers, and repeat approval is idempotent.
F06: an indeterminate grant is resolved only by a trusted interactive
principal holding the resolver role, never by a free-text label, the
requester, or the approver.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from memassure.core.authorization import (
    AuthorizationDenied,
    AuthorizationService,
)
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from memassure.core.authorization.store import AuthorizationStore


def _principal(
    principal_id: str,
    roles,
    trust: TrustLevel = TrustLevel.TRUSTED_SESSION,
) -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_id=principal_id,
        display_name=principal_id,
        roles=tuple(roles),
        trust_level=trust,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-15T00:00:00Z"
        ),
    )


def _requester() -> PrincipalIdentity:
    return _principal("local:requester", (PrincipalRole.REQUESTER,))


def _approver(name: str = "local:approver") -> PrincipalIdentity:
    return _principal(name, (PrincipalRole.APPROVER,))


def _resolver() -> PrincipalIdentity:
    return _principal("local:resolver", (PrincipalRole.RESOLVER,))


def _service(store_path: Path) -> AuthorizationService:
    return AuthorizationService(
        store=AuthorizationStore(store_path),
        approver_resolver=lambda: _approver(),
        identity_resolver=lambda: _requester(),
    )


PLAN = {"steps": ["one"]}


def _approved_grant(service: AuthorizationService, operation_id: str):
    request = service.request(
        operation_id=operation_id,
        operation_type="test.apply",
        target_id="target",
        allowed_scope=["deployment.apply"],
        plan=PLAN,
    )
    return service.approve(
        request.request_id, confirmation=service.confirmation_for(request)
    )


def _claim(service: AuthorizationService, grant, operation_id: str):
    return service.claim(
        operation_id=operation_id,
        operation_type=grant.operation_type,
        target_id=grant.target_id,
        plan=PLAN,
        scope=grant.allowed_scope,
        grant_id=grant.grant_id,
    )


def _indeterminate(service: AuthorizationService, grant, operation_id: str):
    """Put the grant in INDETERMINATE the way a crash between the
    side effect and the completion report would."""
    decision = _claim(service, grant, operation_id)
    assert decision.allowed is True
    assert service.begin_execution(decision.details["claim_id"]) is True
    assert (
        service.indeterminate_claim(
            decision.details["claim_id"], reason="process died before reporting"
        )
        is True
    )
    return decision


def _grant_by_claim(store_path: Path, claim_id: str):
    for grant in AuthorizationStore(store_path).list_grants():
        if grant.claim_id == claim_id:
            return grant
    raise AssertionError(f"no grant bound to claim {claim_id}")


# ── F04: releases after the side effect started / in terminal states ─────


def test_release_after_consumed_is_refused(tmp_path):
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    grant = _approved_grant(service, "op_consumed")
    claim = _claim(service, grant, "op_consumed")
    assert service.begin_execution(claim.details["claim_id"]) is True
    assert (
        service.complete_claim(claim.details["claim_id"], outcome="succeeded") is True
    )

    assert service.release_claim(claim.details["claim_id"]) is False
    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None and stored.state.value == "consumed"

    # The work may not run again under the same grant.
    again = _claim(service, grant, "op_consumed")
    assert again.allowed is False


def test_release_after_indeterminate_is_refused(tmp_path):
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    grant = _approved_grant(service, "op_indet")
    claim = _indeterminate(service, grant, "op_indet")

    assert service.release_claim(claim.details["claim_id"]) is False
    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None and stored.state.value == "indeterminate"

    # Only an explicit resolution may leave INDETERMINATE.
    assert _claim(service, grant, "op_indet").allowed is False

    resolved = service.resolve_indeterminate(
        grant.grant_id,
        side_effect_happened=False,
        verifier=_resolver(),
        reason="provider confirmed the write never reached it",
    )
    assert resolved.allowed is True
    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None and stored.state.value == "issued"
    assert stored.uses == 0

    # Retry is allowed once, and spends the grant once.
    grant = AuthorizationStore(store_path).load_grant(grant.grant_id)
    again = _claim(service, grant, "op_indet")
    assert again.allowed is True
    assert service.begin_execution(again.details["claim_id"]) is True
    assert (
        service.complete_claim(again.details["claim_id"], outcome="succeeded") is True
    )
    assert service.release_claim(again.details["claim_id"]) is False


def test_release_after_failed_is_refused(tmp_path):
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    grant = _approved_grant(service, "op_failed")
    claim = _claim(service, grant, "op_failed")
    assert service.begin_execution(claim.details["claim_id"]) is True
    assert service.complete_claim(claim.details["claim_id"], outcome="failed") is True

    assert service.release_claim(claim.details["claim_id"]) is False
    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None and stored.state.value == "failed"


def test_release_between_begin_and_complete_is_refused(tmp_path):
    """The core F04 attack: the body failed after it started."""
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    grant = _approved_grant(service, "op_started")
    claim = _claim(service, grant, "op_started")
    assert service.begin_execution(claim.details["claim_id"]) is True

    # Any failure after begin_execution must be indeterminate, not released.
    assert (
        service.indeterminate_claim(claim.details["claim_id"], reason="body raised")
        is True
    )
    assert service.release_claim(claim.details["claim_id"]) is False


def test_complete_replay_cannot_change_terminal(tmp_path):
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    grant = _approved_grant(service, "op_replay")
    claim = _claim(service, grant, "op_replay")
    assert service.begin_execution(claim.details["claim_id"]) is True
    assert (
        service.complete_claim(claim.details["claim_id"], outcome="succeeded") is True
    )

    # A replayed completion must not increment uses or move the state.
    assert (
        service.complete_claim(claim.details["claim_id"], outcome="succeeded") is False
    )
    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.state.value == "consumed"
    assert stored.uses == 1


def test_release_reserved_is_allowed_and_spends_nothing(tmp_path):
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    grant = _approved_grant(service, "op_pre")
    claim = _claim(service, grant, "op_pre")  # still RESERVED: not started
    assert service.release_claim(claim.details["claim_id"]) is True
    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None and stored.state.value == "issued"
    assert stored.uses == 0


# ── F05: one grant per request, atomic approval ──────────────────────────


def test_store_approve_concurrent_single_grant(tmp_path):
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    request = service.request(
        operation_id="op_conc",
        operation_type="test.apply",
        target_id="target",
        allowed_scope=["deployment.apply"],
        plan=PLAN,
    )
    # Build two distinct grants out of band; only one may persist.
    from dataclasses import replace

    template = _approved_grant(service, "op_template")
    grant_a = replace(
        template,
        grant_id="grant-a",
        request_id=request.request_id,
        operation_id="op_conc",
        approver=_approver("local:approver-a"),
    )
    grant_b = replace(
        template,
        grant_id="grant-b",
        request_id=request.request_id,
        operation_id="op_conc",
        approver=_approver("local:approver-b"),
    )

    barrier = threading.Barrier(2)
    results: list[tuple[object, bool]] = []

    def race(store_instance, grant):
        barrier.wait()
        results.append(store_instance.approve_request(request.request_id, grant))

    t1 = threading.Thread(target=race, args=(AuthorizationStore(store_path), grant_a))
    t2 = threading.Thread(target=race, args=(AuthorizationStore(store_path), grant_b))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert sum(1 for _, created in results if created) == 1
    stored_grants = [
        g
        for g in AuthorizationStore(store_path).list_grants()
        if g.request_id == request.request_id
    ]
    assert len(stored_grants) == 1
    # The loser returns the winner's grant, not its own.
    loser = next(g for g, created in results if not created)
    assert loser.grant_id == stored_grants[0].grant_id


def test_store_approve_repeat_is_idempotent(tmp_path):
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    request = service.request(
        operation_id="op_idem",
        operation_type="test.apply",
        target_id="target",
        allowed_scope=["deployment.apply"],
        plan=PLAN,
    )
    from dataclasses import replace

    template = _approved_grant(service, "op_idem_template")
    grant = replace(
        template,
        grant_id="grant-idem",
        request_id=request.request_id,
        operation_id="op_idem",
    )
    store = AuthorizationStore(store_path)
    first, created_first = store.approve_request(request.request_id, grant)
    second, created_second = store.approve_request(request.request_id, grant)
    assert created_first is True
    assert created_second is False
    assert first.grant_id == second.grant_id == "grant-idem"
    assert (
        len([g for g in store.list_grants() if g.request_id == request.request_id]) == 1
    )


# ── F06: trusted resolver identity ───────────────────────────────────────


def test_resolve_requires_trusted_verifier(tmp_path):
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    grant = _approved_grant(service, "op_untrusted")
    _indeterminate(service, grant, "op_untrusted")

    untrusted = _principal(
        "local:operator",
        (PrincipalRole.RESOLVER,),
        trust=TrustLevel.UNTRUSTED,
    )
    with pytest.raises(AuthorizationDenied) as excinfo:
        service.resolve_indeterminate(
            grant.grant_id,
            side_effect_happened=False,
            verifier=untrusted,
        )
    assert "trusted" in str(excinfo.value)

    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None and stored.state.value == "indeterminate"


def test_resolve_requires_resolver_role(tmp_path):
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    grant = _approved_grant(service, "op_norole")
    _indeterminate(service, grant, "op_norole")

    not_a_resolver = _principal("local:operator", (PrincipalRole.REQUESTER,))
    with pytest.raises(AuthorizationDenied) as excinfo:
        service.resolve_indeterminate(
            grant.grant_id,
            side_effect_happened=False,
            verifier=not_a_resolver,
        )
    assert "resolver role" in str(excinfo.value)


def test_resolve_rejects_requester_and_approver(tmp_path):
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    grant = _approved_grant(service, "op_conflict")
    _indeterminate(service, grant, "op_conflict")

    # The requester, with the resolver role and a trusted session, is
    # still the work's requester and may not clear its own doubt.
    requester_as_resolver = _principal(
        "local:requester", (PrincipalRole.REQUESTER, PrincipalRole.RESOLVER)
    )
    with pytest.raises(AuthorizationDenied):
        service.resolve_indeterminate(
            grant.grant_id,
            side_effect_happened=False,
            verifier=requester_as_resolver,
        )

    # So is the approver.
    approver_as_resolver = _principal(
        "local:approver", (PrincipalRole.APPROVER, PrincipalRole.RESOLVER)
    )
    with pytest.raises(AuthorizationDenied):
        service.resolve_indeterminate(
            grant.grant_id,
            side_effect_happened=False,
            verifier=approver_as_resolver,
        )


def test_resolve_replay_is_refused_and_stable(tmp_path):
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    grant = _approved_grant(service, "op_replay_resolve")
    _indeterminate(service, grant, "op_replay_resolve")

    first = service.resolve_indeterminate(
        grant.grant_id,
        side_effect_happened=False,
        verifier=_resolver(),
        reason="provider confirmed no side effect",
    )
    assert first.allowed is True

    # A replayed resolution must not re-issue or re-spend anything.
    with pytest.raises(AuthorizationDenied):
        service.resolve_indeterminate(
            grant.grant_id,
            side_effect_happened=True,
            verifier=_resolver(),
            reason="replay",
        )
    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.state.value == "issued"
    assert stored.uses == 0
    assert stored.resolution is not None
    assert stored.resolution["verifier_principal"]["principal_id"] == "local:resolver"


def test_resolution_records_full_verifier_principal(tmp_path):
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    grant = _approved_grant(service, "op_audit")
    _indeterminate(service, grant, "op_audit")
    service.resolve_indeterminate(
        grant.grant_id,
        side_effect_happened=True,
        verifier=_resolver(),
        reason="provider idempotency log shows the write",
    )
    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.resolution is not None
    verifier_principal = stored.resolution["verifier_principal"]
    assert stored.resolution["verified_by"] == "local:resolver"
    assert verifier_principal["principal_id"] == "local:resolver"
    assert verifier_principal["trust_level"] == TrustLevel.TRUSTED_SESSION.value
    assert "resolver" in [str(r) for r in verifier_principal["roles"]]
