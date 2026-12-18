"""NEG-GRANT-RETRY-001..006 -- grant claim release, retry and recovery.

MEMASSURE-REV-003-P1-001: the claim lifecycle had an inconsistent
protocol between the grant state, the persisted ``uses`` count and the
idempotency key history:

* ``claim()`` refused *any* prior claim with the same idempotency key,
  including one that had been **released** -- so a released grant could
  never be retried under the key it was first claimed with;
* ``release_claim()`` restored the grant to ``ISSUED`` but did not
  reconcile the ``uses`` count, so a single-use grant could look spent;
* ``claim()`` incremented ``uses`` even though the side effect had not
  happened yet;
* an expired lease had no deterministic recovery path.

The semantics are now explicit:

* ``uses`` counts **completed side effects**, not attempts. It is
  incremented by ``complete_claim`` on success and never rolled back.
* ``attempts`` counts claims, and is incremented by ``claim()``.
* A **released** claim does not block a retry under the same idempotency
  key: the side effect did not happen, so the work is legitimately
  retryable.
* A **completed** claim blocks the retry: the side effect happened.
* An **expired** lease is recoverable and deterministic: the lease time
  decides, and the expired claim is marked ``expired`` -- never
  ``released`` -- so the audit trail distinguishes a recovery after a
  crash from a clean retry.
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

import pytest

from memassure.core.authorization import AuthorizationService
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from memassure.core.authorization.store import AuthorizationStore


def _principal(principal_id: str, roles) -> PrincipalIdentity:
    """A verified principal."""
    return PrincipalIdentity(
        principal_id=principal_id,
        display_name=principal_id,
        roles=tuple(roles),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-15T00:00:00Z"
        ),
    )


def _requester() -> PrincipalIdentity:
    return _principal("local:requester", (PrincipalRole.REQUESTER,))


def _approver() -> PrincipalIdentity:
    return _principal("local:approver", (PrincipalRole.APPROVER,))


def _service(store_path: Path | None = None) -> AuthorizationService:
    """A service whose approver is resolved from a fixed resolver."""
    kwargs = {
        "approver_resolver": lambda: _approver(),
        "identity_resolver": lambda: _requester(),
    }
    if store_path is None:
        return AuthorizationService(**kwargs)
    return AuthorizationService(store=AuthorizationStore(store_path), **kwargs)


def _issued_grant(service: AuthorizationService):
    """A request approved into an issued grant."""
    request = service.request(
        operation_id="op_test",
        operation_type="test.apply",
        target_id="target",
        allowed_scope=["deployment.apply"],
        plan={"steps": ["one"]},
    )
    return service.approve(
        request.request_id, confirmation=service.confirmation_for(request)
    )


def _claim(service: AuthorizationService, grant):
    """Claim the grant for the standard operation."""
    return service.claim(
        operation_id="op_test",
        operation_type="test.apply",
        target_id="target",
        plan={"steps": ["one"]},
        scope=["deployment.apply"],
        grant_id=grant.grant_id,
    )


# ── NEG-GRANT-RETRY-001: same-process retry after release ──────────────


def test_neg_grant_retry_001_a_released_claim_can_be_retried() -> None:
    """NEG-GRANT-RETRY-001: releasing a claim frees the grant for retry.

    The side effect did not happen, so the same idempotency key must
    work again. Before the fix the historical claim blocked it forever.
    """
    service = _service()
    grant = _issued_grant(service)

    first = _claim(service, grant)
    assert first.allowed is True, "the first claim was refused"

    claim_id = first.details["claim_id"]
    released = service.release_claim(claim_id, reason="the body failed")
    assert released is True

    # The same idempotency key, a second time: it must be claimable.
    second = _claim(service, grant)
    assert second.allowed is True, (
        "a released claim blocked the retry; the grant was stranded"
    )
    assert second.details["claim_id"] != claim_id, (
        "the retry reused the released claim id"
    )


def test_neg_grant_retry_001_the_grant_is_not_spent_after_a_release() -> None:
    """NEG-GRANT-RETRY-001: a released grant is not a spent grant.

    ``uses`` counts completed side effects. A released claim produced
    none, so the single-use allowance must be intact.
    """
    workdir = Path(tempfile.mkdtemp())
    store_path = workdir / "authorization.json"
    service = _service(store_path)
    grant = _issued_grant(service)

    decision = _claim(service, grant)
    assert decision.allowed is True
    service.release_claim(decision.details["claim_id"], reason="failed")

    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.state.value == "issued", (
        f"the grant was not restored to ISSUED: {stored.state}"
    )
    assert stored.uses == 0, (
        f"a released claim consumed the use allowance: uses={stored.uses}"
    )


# ── NEG-GRANT-RETRY-002: retry after a process restart ──────────────────


def test_neg_grant_retry_002_a_released_claim_can_be_retried_after_restart() -> None:
    """NEG-GRANT-RETRY-002: the retry works across a process restart.

    The state is persisted, so a new service instance over the same
    store must behave the same as the one that released the claim.
    """
    workdir = Path(tempfile.mkdtemp())
    store_path = workdir / "authorization.json"

    service = _service(store_path)
    grant = _issued_grant(service)
    decision = _claim(service, grant)
    assert decision.allowed is True
    service.release_claim(decision.details["claim_id"], reason="crashed")

    # A new process: a new service over the same store.
    restarted = _service(store_path)
    retry = _claim(restarted, grant)
    assert retry.allowed is True, "the released claim blocked the retry after a restart"


# ── NEG-GRANT-RETRY-003: a completed claim cannot be replayed ───────────


def test_neg_grant_retry_003_a_completed_claim_cannot_be_replayed() -> None:
    """NEG-GRANT-RETRY-003: a completed claim blocks the replay.

    The side effect happened, so the same key must not run it again.
    """
    workdir = Path(tempfile.mkdtemp())
    store_path = workdir / "authorization.json"
    service = _service(store_path)
    grant = _issued_grant(service)

    decision = _claim(service, grant)
    assert decision.allowed is True
    assert (
        service.begin_execution(decision.details["claim_id"], reason="test completion")
        is True
    )
    completed = service.complete_claim(
        decision.details["claim_id"], outcome="succeeded"
    )
    assert completed is True

    replay = _claim(service, grant)
    assert replay.allowed is False, (
        "a completed claim was replayed: the side effect would run twice"
    )

    # And the use count reflects the one completed side effect.
    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.uses == 1, (
        f"the completed side effect was not counted: uses={stored.uses}"
    )


def test_neg_grant_retry_003_uses_counts_only_completed_side_effects() -> None:
    """NEG-GRANT-RETRY-003: ``uses`` counts completions, not attempts."""
    workdir = Path(tempfile.mkdtemp())
    store_path = workdir / "authorization.json"
    service = _service(store_path)
    grant = _issued_grant(service)

    # Three attempts: two released, one completed.
    for _ in range(2):
        decision = _claim(service, grant)
        assert decision.allowed is True
        service.release_claim(decision.details["claim_id"], reason="retry")

    decision = _claim(service, grant)
    assert decision.allowed is True
    service.begin_execution(decision.details["claim_id"], reason="test completion")
    service.complete_claim(decision.details["claim_id"], outcome="succeeded")

    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.uses == 1, (
        f"uses must count completed side effects only, got {stored.uses}"
    )
    assert stored.attempts == 3, f"attempts must count claims, got {stored.attempts}"


# ── NEG-GRANT-RETRY-004: lease expiry recovery ──────────────────────────


def test_neg_grant_retry_004_an_expired_lease_is_recovered() -> None:
    """NEG-GRANT-RETRY-004: an expired lease moves the grant out of RESERVED.

    The holder's process died. The lease time decides, deterministically.

    REV-006-P0-001 changed what the recovery *does*: the grant no
    longer goes back to ``ISSUED`` (which would make the work
    immediately re-runnable and risk a duplicate side effect). It goes
    to ``INDETERMINATE``, and only an explicit resolution can release
    it. See ``test_grant_indeterminate.py`` for the full behaviour.
    """
    workdir = Path(tempfile.mkdtemp())
    store_path = workdir / "authorization.json"
    service = _service(store_path)
    grant = _issued_grant(service)

    # A claim whose lease expires in one second.
    decision = _claim(service, grant)
    assert decision.allowed is True
    claim_id = decision.details["claim_id"]

    # A live lease still holds the grant.
    assert _claim(service, grant).allowed is False, (
        "a live lease did not hold the grant"
    )

    # Expire the lease.
    store = AuthorizationStore(store_path)
    data = store._load()
    for claim in data["claims"]:
        if claim.get("claim_id") == claim_id:
            claim["lease_expires_at"] = "2000-01-01T00:00:00Z"
    store._save(data)

    # The recovery runs: the grant leaves RESERVED, and the retry is
    # refused because the outcome of the side effect is unknown.
    recovered = _claim(service, grant)
    assert recovered.allowed is False, (
        "an expired lease left the grant claimable: the same side effect "
        "could run a second time"
    )

    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.state.value == "indeterminate", (
        f"the recovered grant is {stored.state.value}; it must be "
        "indeterminate until somebody verifies the side effect"
    )


def test_neg_grant_retry_004_an_expired_claim_is_not_a_released_one() -> None:
    """NEG-GRANT-RETRY-004: an expired claim is marked ``expired``.

    It must not be recorded as a clean release: the audit trail has to
    distinguish a recovery after a crash from a retry of work that
    never ran.
    """
    workdir = Path(tempfile.mkdtemp())
    store_path = workdir / "authorization.json"
    service = _service(store_path)
    grant = _issued_grant(service)

    decision = _claim(service, grant)
    claim_id = decision.details["claim_id"]

    store = AuthorizationStore(store_path)
    data = store._load()
    for claim in data["claims"]:
        if claim.get("claim_id") == claim_id:
            claim["lease_expires_at"] = "2000-01-01T00:00:00Z"
    store._save(data)

    _claim(service, grant)

    claims = AuthorizationStore(store_path).list_claims()
    expired = [c for c in claims if c.get("claim_id") == claim_id]
    assert expired, "the expired claim was not recorded"
    assert expired[0].get("outcome") == "expired", (
        f"the expired claim was recorded as {expired[0].get('outcome')!r}"
    )
    assert expired[0].get("released") is not True, (
        "an expired claim was marked as a clean release"
    )


# ── NEG-GRANT-RETRY-005: atomicity of release and use count ─────────────


def test_neg_grant_retry_005_release_and_use_count_are_consistent() -> None:
    """NEG-GRANT-RETRY-005: the grant, the claim and the count agree.

    After a release the grant is ISSUED, the claim is released, and the
    use count is untouched.
    """
    workdir = Path(tempfile.mkdtemp())
    store_path = workdir / "authorization.json"
    service = _service(store_path)
    grant = _issued_grant(service)

    decision = _claim(service, grant)
    claim_id = decision.details["claim_id"]
    service.release_claim(claim_id, reason="failure")

    store = AuthorizationStore(store_path)
    stored = store.load_grant(grant.grant_id)
    claim = store.get_claim(claim_id)

    assert stored is not None and claim is not None
    assert stored.state.value == "issued", "the grant was not restored"
    assert stored.claim_id is None, "the grant still points at the claim"
    assert stored.uses == 0, "the use count was changed by a release"
    assert claim.get("outcome") == "released", "the claim was not released"
    assert claim.get("released") is True, "the released flag was not set"


# ── NEG-GRANT-RETRY-006: no repeat window between the claim and the
# side effect ───────────────────────────────────────────────────────────


def test_neg_grant_retry_006_a_held_claim_blocks_a_second_claim() -> None:
    """NEG-GRANT-RETRY-006: while a claim is live, no second claim wins.

    The window between the claim and the side effect must not allow a
    second execution of the same work.
    """
    service = _service()
    grant = _issued_grant(service)

    first = _claim(service, grant)
    assert first.allowed is True

    second = _claim(service, grant)
    assert second.allowed is False, "a live claim did not block a second claim"


def test_neg_grant_retry_006_a_failed_completion_spends_the_grant() -> None:
    """NEG-GRANT-RETRY-006: a failed completion is not retryable.

    The side effect may have partially happened, so the grant is spent.
    """
    workdir = Path(tempfile.mkdtemp())
    store_path = workdir / "authorization.json"
    service = _service(store_path)
    grant = _issued_grant(service)

    decision = _claim(service, grant)
    assert decision.allowed is True
    service.complete_claim(decision.details["claim_id"], outcome="failed")

    retry = _claim(service, grant)
    assert retry.allowed is False, "a failed completion left the grant retryable"

    stored = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert stored is not None
    assert stored.uses == 0, (
        "a failed completion must not count as a completed side effect"
    )
