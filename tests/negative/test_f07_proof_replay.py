"""REV-008-F07: a signed isolation proof is single-use.

Binding the JTI into the MAC (R1/R2) stopped a proof from being
re-signed or having its id swapped after signing. It did not stop a
*captured* proof from being replayed: the same bytes, with a valid MAC,
could authorise a second write.

These tests close that gap. The properties under test:

* a spent JTI is remembered and refuses a second consumption;
* the memory is cross-process, so two processes racing on one JTI
  produce exactly one winner;
* a corrupt cache fails closed rather than being read as "nothing was
  spent";
* the guard refuses the replay and says why;
* the pre-check and the guard do not compete for the same JTI: only
  the guard (the boundary where the write happens) consumes it.
"""

from __future__ import annotations

import json
import multiprocessing
from pathlib import Path

import pytest

from memassure.core.contracts.isolation import (
    ISOLATION_PROOF_KEY,
    IsolationBoundary,
    IsolationProof,
    IsolationProofIssuer,
    ResourceKind,
)
from memassure.core.contracts.proof_replay import (
    ProofReplayCache,
    ReplayCacheError,
)

from test_isolation_guard_forgery import (
    _TARGET,
    _CountingProvider,
    _granted_executor,
    _run,
)

KEY = b"0" * 32


@pytest.fixture()
def cache(tmp_path: Path) -> ProofReplayCache:
    """A replay cache in a temporary directory."""
    return ProofReplayCache(tmp_path / "replay.json")


# ── the cache itself ───────────────────────────────────────────────────


def test_a_fresh_jti_can_be_consumed(cache: ProofReplayCache) -> None:
    """The first consumption succeeds."""
    assert cache.consume("jti-1", expires_at=0.0) is True
    assert cache.is_consumed("jti-1") is True


def test_a_spent_jti_cannot_be_consumed_twice(cache: ProofReplayCache) -> None:
    """The second consumption is refused: this is the replay."""
    assert cache.consume("jti-1", expires_at=0.0) is True
    assert cache.consume("jti-1", expires_at=0.0) is False
    assert cache.is_consumed("jti-1") is True


def test_distinct_jtis_are_independent(cache: ProofReplayCache) -> None:
    """One proof's consumption does not affect another's."""
    assert cache.consume("jti-1", expires_at=0.0) is True
    assert cache.consume("jti-2", expires_at=0.0) is True


def test_an_expired_entry_is_not_counted_as_consumed(cache: ProofReplayCache) -> None:
    """A JTI whose proof has expired can be consumed again.

    The proof is no longer valid, so the expiry check refuses the
    replay; keeping the entry would grow the file without adding
    security.
    """
    import time

    assert cache.consume("jti-old", expires_at=time.time() - 10.0) is True
    assert cache.is_consumed("jti-old") is False
    # The expired entry is dropped, so the id is free again.
    assert cache.consume("jti-old", expires_at=time.time() + 100.0) is True


def test_an_empty_jti_is_a_no_op(cache: ProofReplayCache) -> None:
    """An unsigned proof has no JTI to spend."""
    assert cache.consume("", expires_at=0.0) is True


def test_the_cache_survives_a_restart(cache: ProofReplayCache, tmp_path: Path) -> None:
    """The memory is on disk, so a restart does not forget a spent proof."""
    assert cache.consume("jti-1", expires_at=0.0) is True

    # A fresh cache object over the same file: the same state.
    reopened = ProofReplayCache(tmp_path / "replay.json")
    assert reopened.is_consumed("jti-1") is True
    assert reopened.consume("jti-1", expires_at=0.0) is False


def test_the_cache_file_is_private(tmp_path: Path) -> None:
    """The cache must not be readable by other accounts."""
    cache = ProofReplayCache(tmp_path / "replay.json")
    cache.consume("jti-1", expires_at=0.0)

    mode = (tmp_path / "replay.json").stat().st_mode & 0o777
    assert mode == 0o600, f"the cache is mode {oct(mode)}, expected 0600"


def test_a_corrupt_cache_fails_closed(tmp_path: Path) -> None:
    """A corrupt cache is refused, never read as "nothing was spent"."""
    path = tmp_path / "replay.json"
    path.write_text('{"consumed": [', encoding="utf-8")

    cache = ProofReplayCache(path)
    with pytest.raises(ReplayCacheError):
        cache.consume("jti-1", expires_at=0.0)
    with pytest.raises(ReplayCacheError):
        cache.is_consumed("jti-1")


def test_a_malformed_cache_fails_closed(tmp_path: Path) -> None:
    """A cache whose 'consumed' section is not a mapping is refused."""
    path = tmp_path / "replay.json"
    path.write_text(json.dumps({"version": "1.0", "consumed": []}), encoding="utf-8")

    cache = ProofReplayCache(path)
    with pytest.raises(ReplayCacheError):
        cache.consume("jti-1", expires_at=0.0)


def test_an_unreadable_cache_fails_closed(tmp_path: Path, monkeypatch) -> None:
    """An unreadable cache is refused rather than ignored."""
    path = tmp_path / "replay.json"
    path.write_text(json.dumps({"version": "1.0", "consumed": {}}), encoding="utf-8")

    def _boom(*_args, **_kwargs):
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "read_text", _boom)
    cache = ProofReplayCache(path)
    with pytest.raises(ReplayCacheError):
        cache.consume("jti-1", expires_at=0.0)


# ── cross-process ──────────────────────────────────────────────────────


def _consume_in_a_child(path: str, jti: str, queue) -> None:
    """Consume *jti* in a separate process and report the outcome."""
    cache = ProofReplayCache(Path(path))
    try:
        queue.put(cache.consume(jti, expires_at=0.0))
    except Exception as exc:  # pragma: no cover - reported to the parent
        queue.put(f"error: {exc}")


def test_two_processes_race_for_one_jti(tmp_path: Path) -> None:
    """Exactly one process may consume a given JTI.

    This is the property that makes the protection meaningful: an
    in-process set would not stop two *processes* from replaying the
    same captured proof.
    """
    path = tmp_path / "replay.json"
    cache = ProofReplayCache(path)
    cache.consume("jti-race", expires_at=0.0)  # create the file

    ctx = multiprocessing.get_context("spawn")
    queue = ctx.Queue()
    children = [
        ctx.Process(target=_consume_in_a_child, args=(str(path), "jti-race", queue))
        for _ in range(2)
    ]
    for child in children:
        child.start()
    for child in children:
        child.join(timeout=30)

    outcomes = [queue.get(timeout=5) for _ in children]
    # Both processes see the JTI as already spent, so neither consumes it.
    assert outcomes == [False, False], outcomes


def test_two_processes_race_for_a_fresh_jti(tmp_path: Path) -> None:
    """Of two processes racing for a fresh JTI, exactly one wins."""
    path = tmp_path / "replay.json"

    ctx = multiprocessing.get_context("spawn")
    queue = ctx.Queue()
    children = [
        ctx.Process(target=_consume_in_a_child, args=(str(path), "jti-new", queue))
        for _ in range(2)
    ]
    for child in children:
        child.start()
    for child in children:
        child.join(timeout=30)

    outcomes = [queue.get(timeout=5) for _ in children]
    assert sorted(outcomes) == [False, True], outcomes


# ── the guard ──────────────────────────────────────────────────────────


def _signed_proof() -> IsolationProof:
    """A signed proof for the guard tests."""
    proof = IsolationProof.proven(
        provider_id="fake",
        resource_id=_TARGET,
        boundary=IsolationBoundary.DEDICATED_TEST_BANK,
        resource_kind=ResourceKind.BANK,
        detail="the provider reports a dedicated test bank",
        metadata={"purpose": "test"},
    )
    return IsolationProofIssuer(KEY).issue(proof)


def test_the_guard_refuses_a_replayed_proof(tmp_path, monkeypatch) -> None:
    """The second write with the same proof is refused.

    The guard is the boundary where the write happens, so this is where
    the proof is spent.
    """
    import base64

    from memassure.core.contracts.isolation import (
        PROOF_KEY_ENV,
        load_isolation_proof_key,
    )

    monkeypatch.setenv(PROOF_KEY_ENV, base64.b64encode(KEY).decode("ascii"))
    load_isolation_proof_key.cache_clear()

    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()
    signed = _signed_proof()

    first = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: signed},
    )
    assert first.refused is False, first.error
    assert provider.write_calls == 1

    # The same proof, a second time: the replay.
    second = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: signed},
    )
    assert second.refused is True
    assert "already been used" in second.error
    assert provider.write_calls == 1, "the replayed proof reached the write"


def test_the_guard_refuses_a_replay_across_two_executors(
    tmp_path, monkeypatch
) -> None:
    """The spent proof is refused even by a different Executor.

    The memory is on disk, not in the process, so a fresh Executor --
    the way a second CLI invocation would be -- sees the spent proof.
    """
    import base64

    from memassure.core.contracts.isolation import (
        PROOF_KEY_ENV,
        load_isolation_proof_key,
    )

    monkeypatch.setenv(PROOF_KEY_ENV, base64.b64encode(KEY).decode("ascii"))
    load_isolation_proof_key.cache_clear()

    signed = _signed_proof()

    executor_a, grant_a, operation_a = _granted_executor(tmp_path / "a")
    provider_a = _CountingProvider()
    first = _run(
        executor_a, provider_a, grant_a, operation_a, {ISOLATION_PROOF_KEY: signed}
    )
    assert first.refused is False, first.error

    executor_b, grant_b, operation_b = _granted_executor(tmp_path / "b")
    provider_b = _CountingProvider()
    second = _run(
        executor_b, provider_b, grant_b, operation_b, {ISOLATION_PROOF_KEY: signed}
    )
    assert second.refused is True
    assert "already been used" in second.error
    assert provider_b.write_calls == 0


def test_an_unsigned_proof_is_not_consumed(tmp_path, monkeypatch) -> None:
    """An unsigned proof has no JTI, so nothing is spent.

    Whether an unsigned proof is acceptable at all is the deployment
    mode's decision (REV-008-F03), not the replay cache's. With no key
    configured the proof is accepted on the semantic rules, and
    nothing is recorded against it.
    """
    import base64

    from memassure.core.contracts.isolation import (
        PROOF_KEY_ENV,
        load_isolation_proof_key,
    )

    # No key at all: the proof is judged on the semantic rules.
    monkeypatch.setenv(PROOF_KEY_ENV, base64.b64encode(KEY).decode("ascii"))
    load_isolation_proof_key.cache_clear()
    monkeypatch.delenv(PROOF_KEY_ENV, raising=False)
    load_isolation_proof_key.cache_clear()

    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()
    unsigned = IsolationProof.proven(
        provider_id="fake",
        resource_id=_TARGET,
        boundary=IsolationBoundary.DEDICATED_TEST_BANK,
        resource_kind=ResourceKind.BANK,
        detail="unsigned",
    )

    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: unsigned},
    )

    assert outcome.refused is False, outcome.error
    assert provider.write_calls == 1
    # Nothing was recorded for this proof: an unsigned proof has no
    # JTI, so there was nothing to spend. (Other tests in this file
    # did spend their own JTIs into the same session-scoped cache.)
    assert unsigned.proof_jti == ""
    cache = ProofReplayCache()
    assert "" not in cache.list_consumed()


def test_tampering_with_the_jti_breaks_the_mac(monkeypatch) -> None:
    """F07: the JTI is inside the MAC, so swapping it breaks the proof.

    This is the binding half of F07. The consumption half is above.
    """
    import base64
    from dataclasses import replace

    from memassure.core.contracts.isolation import (
        PROOF_KEY_ENV,
        load_isolation_proof_key,
        verify_proof_mac,
    )

    monkeypatch.setenv(PROOF_KEY_ENV, base64.b64encode(KEY).decode("ascii"))
    load_isolation_proof_key.cache_clear()

    signed = _signed_proof()
    ok, _ = verify_proof_mac(signed, KEY)
    assert ok is True

    swapped = replace(signed, proof_jti="a-different-jti")
    ok, reason = verify_proof_mac(swapped, KEY)
    assert ok is False
    assert "modified" in reason


def test_tampering_with_the_issuer_breaks_the_mac(monkeypatch) -> None:
    """F07: the issuer is inside the MAC too."""
    import base64
    from dataclasses import replace

    from memassure.core.contracts.isolation import (
        PROOF_KEY_ENV,
        load_isolation_proof_key,
        verify_proof_mac,
    )

    monkeypatch.setenv(PROOF_KEY_ENV, base64.b64encode(KEY).decode("ascii"))
    load_isolation_proof_key.cache_clear()

    signed = _signed_proof()
    swapped = replace(signed, proof_issuer="someone-else")
    ok, reason = verify_proof_mac(swapped, KEY)
    assert ok is False
    assert "not trusted" in reason or "modified" in reason
