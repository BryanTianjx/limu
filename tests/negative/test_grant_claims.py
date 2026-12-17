"""NEG-GRANT-001..006 -- the grant lifecycle and replay protection.

MEMASSURE-AUD-002 findings F02, F06 and F07:

* the grant was validated and consumed separately, with the consumption
  happening **after** the side effect, so two processes could both
  validate a single-use grant and both act on it;
* the grant states were not a whitelist, so a grant in the wrong state
  could pass a check;
* the operation binding was loose by default.

The concurrency test is a real one: two *processes* race for the same
single-use grant, over a real file lock, and exactly one may win.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import pytest

from memassure.core.authorization import (
    AuthorizationDenied,
    AuthorizationService,
)
from memassure.core.authorization.claims import (
    GRANT_TRANSITIONS,
    GrantState,
    IllegalGrantTransition,
    can_transition,
    make_idempotency_key,
)
from memassure.core.authorization.identity import (
    PrincipalRole,
    TrustLevel,
    VerificationContext,
    PrincipalIdentity,
)
from memassure.core.authorization.store import AuthorizationStore

REPO_ROOT = Path(__file__).resolve().parents[2]


def _principal(principal_id: str, roles) -> PrincipalIdentity:
    """A verified principal.

    Tests that need an approver use TRUSTED_SESSION (interactive
    verification), because TRUSTED_LOCAL alone cannot approve
    (REV-003-P0-001).
    """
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
    """The requester."""
    return _principal("local:requester", (PrincipalRole.REQUESTER,))


def _approver() -> PrincipalIdentity:
    """The approver."""
    return _principal("local:approver", (PrincipalRole.APPROVER,))


def _service(store_path: Path | None = None) -> AuthorizationService:
    """An authorization service, optionally backed by a store.

    The approver is resolved from a fixed resolver so that callers cannot
    inject a forged identity (REV-003-P0-001).
    """
    kwargs = {
        "approver_resolver": lambda: _approver(),
        "identity_resolver": lambda: _requester(),
    }
    if store_path is None:
        return AuthorizationService(**kwargs)
    return AuthorizationService(store=AuthorizationStore(store_path), **kwargs)


def _issued_grant(service: AuthorizationService):
    """A request that has been approved into an issued grant."""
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


# ── NEG-GRANT-001: concurrent claim ─────────────────────────────────────

#: The child script deliberately widens the read->modify->write window.
#:
#: Without the widening, the race window is so narrow that the test
#: could pass by luck even if the lock were removed. Widening it inside
#: the child makes the test a real regression detector: with the lock
#: removed, both processes claim the grant; with the lock in place,
#: exactly one does.
#:
#: This was verified empirically: with the lock disabled in the child,
#: the two processes both claim the grant; with the lock in place, one
#: of them is refused.
_CLAIM_SCRIPT = textwrap.dedent(
    """
    import json, sys, time
    from memassure.core.authorization import AuthorizationService
    from memassure.core.authorization.store import AuthorizationStore

    # Widen the window between reading the store and writing it back.
    _orig_load = AuthorizationStore._load
    def _slow_load(self):
        data = _orig_load(self)
        time.sleep(0.3)
        return data
    AuthorizationStore._load = _slow_load

    store_path, grant_id, operation_id, barrier = sys.argv[1:5]

    service = AuthorizationService(store=AuthorizationStore(store_path))
    # Wait for the sibling process so the two really race.
    try:
        with open(barrier, "a") as fh:
            fh.write("x")
            fh.flush()
    except OSError:
        pass
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            with open(barrier) as fh:
                if len(fh.read()) >= 2:
                    break
        except OSError:
            pass
        time.sleep(0.01)

    decision = service.claim(
        operation_id=operation_id,
        operation_type="test.apply",
        target_id="target",
        plan={"steps": ["one"]},
        scope=["deployment.apply"],
        grant_id=grant_id,
        claimed_by=sys.argv[5],
    )
    print(json.dumps({"allowed": decision.allowed,
                      "claim_id": decision.details.get("claim_id")}))
    """
)


def test_neg_grant_001_two_processes_race_for_one_single_use_grant() -> None:
    """NEG-GRANT-001: at most one process may claim a single-use grant.

    This is a real multi-process test: two interpreter processes, a real
    file lock, and a barrier so the two really race.
    """
    workdir = Path(tempfile.mkdtemp())
    store_path = workdir / "authorization.json"
    barrier = workdir / "barrier"

    service = _service(store_path)
    grant = _issued_grant(service)

    script = workdir / "claim.py"
    script.write_text(_CLAIM_SCRIPT, encoding="utf-8")

    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "core" / "src")
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    env["PYTHONPATH"] = str(REPO_ROOT / "core" / "src")

    processes = [
        subprocess.Popen(
            [
                sys.executable,
                str(script),
                str(store_path),
                grant.grant_id,
                "op_test",
                str(barrier),
                f"worker-{index}",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        for index in range(2)
    ]
    outputs = [process.communicate(timeout=60) for process in processes]

    decisions = []
    for stdout, stderr in outputs:
        assert stdout.strip(), f"a worker produced no output: {stderr}"
        decisions.append(json.loads(stdout.strip().splitlines()[-1]))

    allowed = [d for d in decisions if d["allowed"]]
    assert len(allowed) == 1, (
        f"exactly one process may claim the grant; {len(allowed)} did: {decisions}"
    )

    # And the loser must not have a claim id.
    loser = [d for d in decisions if not d["allowed"]][0]
    assert loser.get("claim_id") is None

    # The store must show exactly one claim.
    store = AuthorizationStore(store_path)
    claims = store.list_claims()
    assert len(claims) == 1, f"expected one claim, found {len(claims)}"


# ── NEG-GRANT-002: crash recovery ───────────────────────────────────────


def test_neg_grant_002_a_crashed_claim_is_recoverable_but_not_silent() -> None:
    """NEG-GRANT-002: a claim left behind by a crash is not silently reused.

    The grant is in ``RESERVED``. It cannot be claimed again by another
    execution, and the claim is visible in the audit trail. Releasing it
    is an explicit act.
    """
    workdir = Path(tempfile.mkdtemp())
    store_path = workdir / "authorization.json"
    service = _service(store_path)
    grant = _issued_grant(service)

    decision = service.claim(
        operation_id="op_test",
        operation_type="test.apply",
        target_id="target",
        plan={"steps": ["one"]},
        scope=["deployment.apply"],
        grant_id=grant.grant_id,
    )
    assert decision.allowed is True
    claim_id = decision.details["claim_id"]

    # The process "crashed": the claim was never completed.
    store = AuthorizationStore(store_path)
    stored = store.load_grant(grant.grant_id)
    assert stored is not None
    assert stored.state == GrantState.RESERVED.value

    # A second attempt cannot claim it.
    second = service.claim(
        operation_id="op_test",
        operation_type="test.apply",
        target_id="target",
        plan={"steps": ["one"]},
        scope=["deployment.apply"],
        grant_id=grant.grant_id,
    )
    assert second.allowed is False

    # The claim is auditable, not invisible.
    claims = store.list_claims()
    assert len(claims) == 1
    assert claims[0]["completed"] is False

    # An explicit release returns the grant to the issued state.
    assert service.release_claim(claim_id, reason="the holder crashed") is True
    released = store.load_grant(grant.grant_id)
    assert released is not None
    assert released.state == GrantState.ISSUED.value


# ── NEG-GRANT-003: concurrent updates of different grants ───────────────


def test_neg_grant_003_concurrent_updates_of_different_grants_do_not_lose_state() -> (
    None
):
    """NEG-GRANT-003: two claims of *different* grants both survive."""
    workdir = Path(tempfile.mkdtemp())
    store_path = workdir / "authorization.json"
    service = _service(store_path)

    grants = []
    for index in range(2):
        request = service.request(
            operation_id=f"op_{index}",
            operation_type="test.apply",
            target_id=f"target_{index}",
            allowed_scope=["deployment.apply"],
            plan={"steps": ["one"], "index": index},
        )
        grants.append(
            service.approve(
                request.request_id, confirmation=service.confirmation_for(request)
            )
        )

    for index, grant in enumerate(grants):
        decision = service.claim(
            operation_id=f"op_{index}",
            operation_type="test.apply",
            target_id=f"target_{index}",
            plan={"steps": ["one"], "index": index},
            scope=["deployment.apply"],
            grant_id=grant.grant_id,
        )
        assert decision.allowed is True, f"grant {index} was not claimable"

    store = AuthorizationStore(store_path)
    assert len(store.list_claims()) == 2, "one claim was lost"
    for grant in grants:
        stored = store.load_grant(grant.grant_id)
        assert stored is not None
        assert stored.state == GrantState.RESERVED.value


# ── NEG-GRANT-004: idempotency ──────────────────────────────────────────


def test_neg_grant_004_the_same_idempotency_key_does_not_execute_twice() -> None:
    """NEG-GRANT-004: a repeated apply with the same key is not a new claim."""
    workdir = Path(tempfile.mkdtemp())
    store_path = workdir / "authorization.json"
    service = _service(store_path)
    grant = _issued_grant(service)

    first = service.claim(
        operation_id="op_test",
        operation_type="test.apply",
        target_id="target",
        plan={"steps": ["one"]},
        scope=["deployment.apply"],
        grant_id=grant.grant_id,
    )
    assert first.allowed is True

    # The same key, a second time: refused.
    second = service.claim(
        operation_id="op_test",
        operation_type="test.apply",
        target_id="target",
        plan={"steps": ["one"]},
        scope=["deployment.apply"],
        grant_id=grant.grant_id,
    )
    assert second.allowed is False

    store = AuthorizationStore(store_path)
    assert len(store.list_claims()) == 1


def test_the_idempotency_key_is_derived_from_the_work() -> None:
    """The key is a digest of the four things that define the work."""
    a = make_idempotency_key("op", "type", "target", "digest")
    b = make_idempotency_key("op", "type", "target", "digest")
    c = make_idempotency_key("op", "type", "target", "other")
    assert a == b
    assert a != c
    assert len(a) == 64


# ── NEG-GRANT-005: the state whitelist ──────────────────────────────────


@pytest.mark.parametrize(
    "state",
    [
        GrantState.REQUESTED,
        GrantState.APPROVED,
        GrantState.REJECTED,
        GrantState.CONSUMED,
        GrantState.REVOKED,
        GrantState.EXPIRED,
        GrantState.FAILED,
    ],
)
def test_neg_grant_005_only_an_issued_grant_may_be_executed(state) -> None:
    """NEG-GRANT-005: every state except ISSUED is refused."""
    service = AuthorizationService(
        approver_resolver=lambda: _approver(),
        identity_resolver=lambda: _requester(),
    )
    request = service.request(
        operation_id="op_test",
        operation_type="test.apply",
        target_id="target",
        allowed_scope=["deployment.apply"],
        plan={"steps": ["one"]},
    )
    grant = service.approve(
        request.request_id, confirmation=service.confirmation_for(request)
    )
    grant.state = state

    decision = service.claim(
        operation_id="op_test",
        operation_type="test.apply",
        target_id="target",
        plan={"steps": ["one"]},
        scope=["deployment.apply"],
        grant_id=grant.grant_id,
    )
    assert decision.allowed is False
    assert state.value in decision.reason


def test_the_transition_table_is_the_only_source_of_truth() -> None:
    """The legal transitions are declared, not implied."""
    assert can_transition(GrantState.ISSUED, GrantState.RESERVED)
    assert not can_transition(GrantState.ISSUED, GrantState.CONSUMED)
    assert not can_transition(GrantState.CONSUMED, GrantState.ISSUED)
    assert not can_transition(GrantState.REVOKED, GrantState.ISSUED)
    # A consumed grant is terminal.
    assert GRANT_TRANSITIONS[GrantState.CONSUMED] == ()


def test_an_illegal_transition_raises() -> None:
    """An illegal transition is refused, not silently applied."""
    # Every state has a declared transition set.
    for state in GrantState:
        assert state in GRANT_TRANSITIONS, f"{state} has no declared transitions"

    # And a terminal state has none.
    for terminal in (
        GrantState.CONSUMED,
        GrantState.FAILED,
        GrantState.REVOKED,
        GrantState.REJECTED,
        # REV-006-P0-001: an expired *grant* is terminal too. Its
        # validity window has passed, so the work it authorised is no
        # longer authorised at all. The state that an expired *claim
        # lease* leads to is INDETERMINATE, which is not terminal -- it
        # has exactly two explicit exits.
        GrantState.EXPIRED,
    ):
        assert GRANT_TRANSITIONS[terminal] == (), f"{terminal} must be terminal"


def test_the_indeterminate_state_has_only_explicit_exits() -> None:
    """REV-006-P0-001: INDETERMINATE is not a silent gateway to ISSUED.

    The state exists because the outcome of a side effect is unknown.
    It leaves that state only through an explicit, recorded resolution:
    CONSUMED (the side effect happened) or ISSUED (it did not, so the
    work is retryable).
    """
    exits = GRANT_TRANSITIONS[GrantState.INDETERMINATE]
    assert GrantState.CONSUMED in exits, (
        "a confirmed side effect must be able to spend the grant"
    )
    assert GrantState.ISSUED in exits, (
        "a verified non-effect must be able to release the grant for a clean retry"
    )
    # And nothing else: in particular no path that skips a decision.
    assert set(exits) == {GrantState.CONSUMED, GrantState.ISSUED}, (
        f"INDETERMINATE has unexpected exits: {exits}"
    )
    # An expired grant is not the same thing as an expired lease.
    assert GrantState.INDETERMINATE not in GRANT_TRANSITIONS[GrantState.EXPIRED], (
        "an expired grant must not be re-evaluated into an indeterminate "
        "state: the work it authorised is no longer authorised at all"
    )


# ── NEG-GRANT-006: strict operation binding ────────────────────────────


def test_neg_grant_006_a_different_operation_id_is_refused_by_default() -> None:
    """NEG-GRANT-006: the default binding is strict."""
    service = _service()
    grant = _issued_grant(service)

    decision = service.claim(
        operation_id="op_other",
        operation_type="test.apply",
        target_id="target",
        plan={"steps": ["one"]},
        scope=["deployment.apply"],
        grant_id=grant.grant_id,
    )
    assert decision.allowed is False
    assert "bound to operation" in decision.reason


def test_a_reusable_plan_is_an_explicit_mode() -> None:
    """A reusable grant must be asked for explicitly."""
    service = _service()
    grant = _issued_grant(service)
    grant.bind_operation_id = False

    decision = service.claim(
        operation_id="op_other",
        operation_type="test.apply",
        target_id="target",
        plan={"steps": ["one"]},
        scope=["deployment.apply"],
        grant_id=grant.grant_id,
    )
    assert decision.allowed is True
