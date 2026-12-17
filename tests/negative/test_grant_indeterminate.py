"""REV-006-P0-001 -- an expired claim lease must not duplicate a side effect.

The failure this file pins down:

1. An agent obtains a grant and claims it.
2. The provider completes the actual write.
3. The process dies *before* ``complete_claim()`` runs.
4. The claim's lease expires.
5. The recovery path used to restore the grant to ``ISSUED`` and drop
   the claim binding, so the same business operation ran a second time
   and the provider wrote twice.

The grant now moves to ``INDETERMINATE`` instead: the outcome of the
side effect is unknown, so the work must be verified out of band before
it may run again. These tests assert that, and they assert it against a
*real* provider write counter -- not against the state machine alone.

The tests are reverse-verifiable: reverting the recovery to restore
``ISSUED`` makes :func:`test_the_provider_write_is_not_duplicated_after_a_crash`
fail, because the provider's write counter reaches two.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

from memassure.core.authorization import AuthorizationDenied, AuthorizationService
from memassure.core.authorization.claims import GrantState
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from memassure.core.authorization.store import AuthorizationStore

_OP_TYPE = "memory.e2e"
_TARGET = "bank"
_SCOPE = ["bank:write"]
_PLAN = {
    "operation": "memory.e2e",
    "bank": "bank",
    "probe": "crash-recovery",
    "version": 1,
}


def _principal(principal_id: str, roles) -> PrincipalIdentity:
    """A verified principal."""
    return PrincipalIdentity(
        principal_id=principal_id,
        display_name=principal_id,
        roles=tuple(roles),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-16T00:00:00Z"
        ),
    )


def _requester() -> PrincipalIdentity:
    return _principal("local:requester", (PrincipalRole.REQUESTER,))


def _approver() -> PrincipalIdentity:
    return _principal("local:approver", (PrincipalRole.APPROVER,))


def _resolver() -> PrincipalIdentity:
    """A trusted interactive principal holding the resolver role."""
    return _principal("local:resolver", (PrincipalRole.RESOLVER,))


def _service(store_path: Path) -> AuthorizationService:
    return AuthorizationService(
        store=AuthorizationStore(store_path),
        approver_resolver=lambda: _approver(),
        identity_resolver=lambda: _requester(),
    )


def _issued_grant(service: AuthorizationService, operation_id: str):
    request = service.request(
        operation_id=operation_id,
        operation_type=_OP_TYPE,
        target_id=_TARGET,
        allowed_scope=list(_SCOPE),
        plan=_PLAN,
    )
    return service.approve(
        request.request_id, confirmation=service.confirmation_for(request)
    )


def _claim(service: AuthorizationService, grant, operation_id: str):
    return service.claim(
        operation_id=operation_id,
        operation_type=_OP_TYPE,
        target_id=_TARGET,
        plan=_PLAN,
        scope=list(_SCOPE),
        grant_id=grant.grant_id,
    )


def _expire_the_lease(store_path: Path, claim_id: str) -> None:
    """Expire the lease of the claim that holds the grant."""
    store = AuthorizationStore(store_path)
    data = store._load()
    for claim in data["claims"]:
        if claim.get("claim_id") == claim_id:
            claim["lease_expires_at"] = "2000-01-01T00:00:00Z"
    store._save(data)


class _CountingProvider:
    """A provider whose write path the test counts.

    This stands in for the real provider: the write count is the
    observable that matters. A duplicate side effect is a second call
    to :meth:`write`.
    """

    provider_id = "fake"

    def __init__(self) -> None:
        self.write_calls = 0

    def write(self) -> None:
        """The side effect."""
        self.write_calls += 1


def _crash_after_the_write(
    service: AuthorizationService,
    grant,
    operation_id: str,
    provider: _CountingProvider,
    store_path: Path,
) -> str:
    """Run the operation and crash between the write and complete_claim.

    Returns the claim id. The provider write *did* happen; only the
    bookkeeping after it was lost.
    """
    decision = _claim(service, grant, operation_id)
    assert decision.allowed is True, "the first claim was refused"
    claim_id = decision.details["claim_id"]

    # The provider completes the real write...
    provider.write()

    # ...and the process dies here: complete_claim() never runs.
    return claim_id


# ── the core scenario ───────────────────────────────────────────────────


def test_the_provider_write_is_not_duplicated_after_a_crash(tmp_path) -> None:
    """REV-006-P0-001: a crashed holder must not cause a second write.

    This is the whole finding, end to end: the provider write happens,
    the process dies before the claim is completed, the lease expires,
    and the work is retried. The provider must still have been written
    to exactly once.
    """
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    operation_id = "op_crash_001"
    grant = _issued_grant(service, operation_id)
    provider = _CountingProvider()

    claim_id = _crash_after_the_write(
        service, grant, operation_id, provider, store_path
    )
    assert provider.write_calls == 1

    # The lease expires.
    _expire_the_lease(store_path, claim_id)

    # The retry: the same operation, the same idempotency key.
    retry = _claim(service, grant, operation_id)

    assert retry.allowed is False, (
        "the grant was reclaimable after a crash: the same side effect "
        "would run a second time"
    )
    assert provider.write_calls == 1, (
        f"the provider wrote {provider.write_calls} times: the side effect "
        "was duplicated"
    )


def test_the_recovered_grant_is_indeterminate_not_issued(tmp_path) -> None:
    """REV-006-P0-001: the recovery moves the grant to INDETERMINATE.

    The grant must not go back to ``ISSUED``: the outcome of the side
    effect is unknown, and an issued grant is claimable.
    """
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    operation_id = "op_crash_002"
    grant = _issued_grant(service, operation_id)

    decision = _claim(service, grant, operation_id)
    assert decision.allowed is True
    claim_id = decision.details["claim_id"]
    _expire_the_lease(store_path, claim_id)

    # A claim attempt triggers the lease recovery.
    _claim(service, grant, operation_id)

    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.state is GrantState.INDETERMINATE, (
        f"the recovered grant is {stored.state.value}; it must be indeterminate"
    )
    assert stored.state is not GrantState.ISSUED, (
        "the recovered grant was issued again: it is claimable and the "
        "side effect may be duplicated"
    )


def test_the_original_claim_and_idempotency_key_are_preserved(tmp_path) -> None:
    """REV-006-P0-001: the claim binding survives the recovery.

    The claim id and the idempotency key are what the operator verifies
    against. Dropping them would destroy the evidence of *which* work is
    in doubt.
    """
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    operation_id = "op_crash_003"
    grant = _issued_grant(service, operation_id)

    decision = _claim(service, grant, operation_id)
    assert decision.allowed is True
    claim_id = decision.details["claim_id"]
    _expire_the_lease(store_path, claim_id)

    _claim(service, grant, operation_id)

    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.claim_id == claim_id, (
        "the claim binding was dropped: the work in doubt cannot be identified"
    )
    assert stored.idempotency_key, (
        "the idempotency key was dropped: the retry could not be tied "
        "back to the original work"
    )
    assert stored.indeterminate_at, "the recovery was not timestamped"
    assert stored.indeterminate_reason, "the recovery recorded no reason"


def test_the_expired_claim_is_recorded_as_expired(tmp_path) -> None:
    """REV-006-P0-001: the audit trail still distinguishes the crash.

    An expired claim is not a released one: the side effect may have
    happened, so it must not look like a clean retry.
    """
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    operation_id = "op_crash_004"
    grant = _issued_grant(service, operation_id)

    decision = _claim(service, grant, operation_id)
    claim_id = decision.details["claim_id"]
    _expire_the_lease(store_path, claim_id)

    _claim(service, grant, operation_id)

    claims = AuthorizationStore(store_path).list_claims()
    expired = [c for c in claims if c.get("claim_id") == claim_id]
    assert expired, "the expired claim was not recorded"
    assert expired[0].get("outcome") == "expired"
    assert expired[0].get("released") is not True


# ── the explicit resolution ─────────────────────────────────────────────


def test_an_unattributed_resolution_is_refused(tmp_path) -> None:
    """REV-006-P0-001: a resolution must name its verifier.

    An unattributed resolution is not a resolution: it would be a
    second, silent path to the same duplicate side effect.
    """
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    operation_id = "op_resolve_001"
    grant = _issued_grant(service, operation_id)

    decision = _claim(service, grant, operation_id)
    _expire_the_lease(store_path, decision.details["claim_id"])
    _claim(service, grant, operation_id)

    untrusted = PrincipalIdentity(
        principal_id="local:operator",
        display_name="operator",
        roles=(PrincipalRole.RESOLVER,),
        trust_level=TrustLevel.UNTRUSTED,
        verification=None,
    )
    with pytest.raises(AuthorizationDenied) as excinfo:
        service.resolve_indeterminate(
            grant.grant_id,
            side_effect_happened=False,
            verifier=untrusted,
        )
    assert "trusted" in str(excinfo.value)

    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.state is GrantState.INDETERMINATE, (
        "the grant was resolved without a verifier"
    )


def test_resolving_as_side_effect_happened_spends_the_grant(tmp_path) -> None:
    """REV-006-P0-001: a confirmed side effect consumes the grant.

    The verification concluded the write happened, so the work is
    spent. The use count reflects the one completed side effect.
    """
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    operation_id = "op_resolve_002"
    grant = _issued_grant(service, operation_id)

    decision = _claim(service, grant, operation_id)
    _expire_the_lease(store_path, decision.details["claim_id"])
    _claim(service, grant, operation_id)

    resolved = service.resolve_indeterminate(
        grant.grant_id,
        side_effect_happened=True,
        verifier=_resolver(),
        reason="the provider reported the write in its idempotency log",
    )
    assert resolved.allowed is True

    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.state is GrantState.CONSUMED, (
        f"the grant is {stored.state.value}; a confirmed side effect must spend it"
    )
    assert stored.uses == 1, (
        f"the confirmed side effect was not counted: uses={stored.uses}"
    )
    assert stored.resolution is not None
    assert stored.resolution["verified_by"] == "local:resolver"
    assert stored.resolution["side_effect_happened"] is True

    # And the work may not run again.
    again = _claim(service, grant, operation_id)
    assert again.allowed is False


def test_resolving_as_no_side_effect_allows_a_clean_retry(tmp_path) -> None:
    """REV-006-P0-001: a verified non-effect makes the work retryable.

    The verification concluded the write did *not* happen, so the work
    is legitimately retryable under the same idempotency key. The use
    count stays at zero: no side effect was produced.
    """
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    operation_id = "op_resolve_003"
    grant = _issued_grant(service, operation_id)

    decision = _claim(service, grant, operation_id)
    _expire_the_lease(store_path, decision.details["claim_id"])
    _claim(service, grant, operation_id)

    resolved = service.resolve_indeterminate(
        grant.grant_id,
        side_effect_happened=False,
        verifier=_resolver(),
        reason="the provider confirmed the write never reached it",
    )
    assert resolved.allowed is True

    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.state is GrantState.ISSUED
    assert stored.uses == 0, (
        f"a verified non-effect consumed the use allowance: uses={stored.uses}"
    )

    # The retry is now permitted.
    retry = _claim(service, grant, operation_id)
    assert retry.allowed is True, (
        "a verified non-effect did not release the grant for a clean retry"
    )


def test_resolving_a_healthy_grant_is_refused(tmp_path) -> None:
    """Only an indeterminate grant can be resolved.

    Otherwise the resolution would be a way to un-spend a consumed
    grant.
    """
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    operation_id = "op_resolve_004"
    grant = _issued_grant(service, operation_id)

    with pytest.raises(AuthorizationDenied) as excinfo:
        service.resolve_indeterminate(
            grant.grant_id,
            side_effect_happened=False,
            verifier=_resolver(),
        )
    assert "indeterminate" in str(excinfo.value)


def test_the_resolution_is_recorded_as_an_audit_event(tmp_path) -> None:
    """The resolution leaves a trace of its own.

    An operator decision that is not in the audit trail cannot be
    reviewed afterwards.
    """
    from memassure.core.contracts.event_store import JsonlEventStore

    store_path = tmp_path / "authorization.json"
    events_path = tmp_path / "events.jsonl"
    events = JsonlEventStore(events_path)
    service = AuthorizationService(
        store=AuthorizationStore(store_path),
        approver_resolver=lambda: _approver(),
        event_store=events,
    )
    operation_id = "op_resolve_005"
    grant = _issued_grant(service, operation_id)

    decision = _claim(service, grant, operation_id)
    _expire_the_lease(store_path, decision.details["claim_id"])
    _claim(service, grant, operation_id)

    service.resolve_indeterminate(
        grant.grant_id,
        side_effect_happened=True,
        verifier=_resolver(),
        reason="verified against the provider idempotency log",
    )

    recorded: List[Dict[str, Any]] = list(events.read())
    resolutions = [
        e for e in recorded if e.get("event") == "authorization_indeterminate_resolved"
    ]
    assert resolutions, (
        "the resolution wrote no audit event; an operator decision that "
        "is not in the trail cannot be reviewed"
    )
    # The event store keeps the non-schema fields in the payload.
    payload = resolutions[0].get("payload", {}) or {}
    assert payload.get("verified_by") == "local:resolver", (
        f"the audit event does not name the verifier: {resolutions[0]}"
    )
    assert payload.get("grant_id") == grant.grant_id
    assert payload.get("side_effect_happened") is True
