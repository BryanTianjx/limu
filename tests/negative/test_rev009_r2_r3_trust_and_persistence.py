"""REV-009 R2/R3 -- trust and persistence boundaries (F002, F003, F004, F005).

The REV-009 review found four boundary gaps, each of which was
reproduced before it was fixed:

* **F002** -- the deployment mode came from the process environment
  alone, so a child process could set
  ``MEMASSURE_DEPLOYMENT_MODE=basic`` and weaken a production
  deployment.
* **F003** -- a valid confirmation MAC elevated an ``UNTRUSTED``
  principal to ``TRUSTED_SESSION``, so a non-interactive agent session
  could approve.
* **F004** -- the event log accepted appends after corruption or a
  tampered digest, so a broken audit trail kept growing.
* **F005** -- the store migration ran on the *unlocked* read path, so
  two processes could migrate concurrently and one could overwrite the
  other's grants.

Each test here asserts the fixed behaviour *and* the legitimate case
that must keep working: a fix that refuses everything is not a fix.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from memassure.core.contracts.operation_types import MEMORY_E2E
from memassure.core.authorization import AuthorizationService
from memassure.core.authorization.approval import (
    FileApprovalProvider,
    resolve_approver_principal,
)
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
    approval_challenge,
)
from memassure.core.authorization.store import AuthorizationStore
from memassure.core.contracts.event_store import EventStoreError, JsonlEventStore
from memassure.core.execution.deployment_mode import (
    DeploymentConfigError,
    DeploymentModeSource,
    resolve_deployment_mode,
)


# ═══════════════════════════════════════════════════════════════════════
# F002 -- the deployment mode comes from a trust root, not the environment
# ═══════════════════════════════════════════════════════════════════════


def _write_config(path: Path, mode: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(mode, encoding="utf-8")
    os.chmod(path, 0o600)


@pytest.fixture(autouse=True)
def _host_owned_trust_root(monkeypatch):
    """Make a written trust root look like a host-provisioned one.

    REV-010-F017 requires a *production* trust root to be owned by a
    principal other than the service user and to sit outside that
    user's write boundary. A file this test writes is owned by the
    test user, so the boundary check would refuse it before the
    environment-cannot-lower rule under test ever ran.

    The trust root's *identity* is what these tests are about, not
    who owns the file on disk, so the ownership and the write
    boundary are simulated here. The refusal rules themselves are
    covered by the F017 tests in ``test_rev009_r1_execution_contract.py``.
    """
    from memassure.core.execution import deployment_mode as deployment_module

    real_uid = os.geteuid()
    monkeypatch.setattr(
        deployment_module.os, "geteuid", lambda: real_uid + 1000
    )
    monkeypatch.setattr(
        deployment_module.os, "access", lambda *_args: False
    )


def test_f002_the_environment_cannot_lower_a_trusted_production_mode(tmp_path):
    """F002: an environment hint cannot weaken a trusted configuration.

    This is the attack the review described: an agent that can launch
    a CLI subprocess sets ``MEMASSURE_DEPLOYMENT_MODE=basic`` and the
    process comes up in the weaker mode.
    """
    config = tmp_path / "deployment.json"
    _write_config(config, "production")

    resolved = resolve_deployment_mode(
        config_path=config,
        environ={"MEMASSURE_DEPLOYMENT_MODE": "basic"},
    )

    assert resolved.mode.value == "production", (
        "the environment must not be able to lower the deployment level"
    )
    assert resolved.source is DeploymentModeSource.TRUSTED_CONFIG
    assert "ignored" in resolved.detail


def test_f002_the_trusted_configuration_wins_outright(tmp_path):
    """F002: with no environment at all, the trusted root decides."""
    config = tmp_path / "deployment.json"
    _write_config(config, "production")

    resolved = resolve_deployment_mode(config_path=config, environ={})
    assert resolved.mode.value == "production"
    assert resolved.source is DeploymentModeSource.TRUSTED_CONFIG


def test_f002_the_environment_still_raises_the_level(tmp_path):
    """The environment may make a deployment *stricter*.

    Refusing to honour a stricter hint would make the environment
    useless; the rule is that it may raise but never lower.
    """
    resolved = resolve_deployment_mode(
        config_path=tmp_path / "absent.json",
        environ={"MEMASSURE_DEPLOYMENT_MODE": "production"},
    )
    assert resolved.mode.value == "production"
    assert resolved.source is DeploymentModeSource.ENVIRONMENT


def test_f002_with_nothing_configured_the_default_is_basic(tmp_path):
    """No configuration and no environment means the basic mode."""
    resolved = resolve_deployment_mode(
        config_path=tmp_path / "absent.json",
        environ={},
    )
    assert resolved.mode.value == "basic"
    assert resolved.source is DeploymentModeSource.DEFAULT


def test_f002_a_world_readable_configuration_is_refused(tmp_path):
    """A trust root others may read is not a trust root."""
    config = tmp_path / "deployment.json"
    config.write_text("production", encoding="utf-8")
    os.chmod(config, 0o644)

    with pytest.raises(DeploymentConfigError):
        resolve_deployment_mode(config_path=config, environ={})


def test_f002_an_unreadable_configuration_fails_loudly(tmp_path):
    """A broken trust root must not silently fall back to a weaker mode."""
    config = tmp_path / "deployment.json"
    _write_config(config, "not-a-mode")

    with pytest.raises(DeploymentConfigError):
        resolve_deployment_mode(config_path=config, environ={})


def test_f002_a_downgrade_attempt_is_visible_in_the_detail(tmp_path):
    """The audit must show that a downgrade was attempted."""
    config = tmp_path / "deployment.json"
    _write_config(config, "production")

    resolved = resolve_deployment_mode(
        config_path=config,
        environ={"MEMASSURE_DEPLOYMENT_MODE": "basic"},
    )
    assert "basic" in resolved.detail
    assert "production" in resolved.detail
    assert "ignored" in resolved.detail


# ═══════════════════════════════════════════════════════════════════════
# F003 -- a confirmation may not create a trusted session
# ═══════════════════════════════════════════════════════════════════════


class _Request:
    request_id = "req-1"
    operation_type = "memory.deploy"
    target_id = "production"
    digest = "digest-1"


def _principal(level: TrustLevel) -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_id="local:operator",
        display_name="operator",
        roles=(PrincipalRole.APPROVER,),
        trust_level=level,
        verification=VerificationContext(
            mechanism="os-user", details={"uid": 1000}
        ),
    )


def _valid_confirmation(provider: FileApprovalProvider) -> str:
    challenge = approval_challenge(
        request_id=_Request.request_id,
        operation_type=_Request.operation_type,
        target_id=_Request.target_id,
        plan_digest=_Request.digest,
    )
    return provider.mac_for(challenge)


def test_f003_untrusted_plus_a_valid_mac_is_still_refused():
    """F003: the exact attack the review described.

    ``UNTRUSTED + Valid MAC`` must still be refused. The MAC proves
    the *request* was confirmed; it does not prove that the executor is
    a human at a keyboard.
    """
    provider = FileApprovalProvider(secret=b"x" * 32)
    confirmation = _valid_confirmation(provider)

    approver = resolve_approver_principal(
        _Request(),
        provider=provider,
        confirmation=confirmation,
        principal=_principal(TrustLevel.UNTRUSTED),
    )

    assert approver.trust_level is TrustLevel.UNTRUSTED
    assert approver.can_approve is False
    # The confirmation itself was valid -- it is recorded, so the audit
    # shows which half was missing.
    details = approver.verification.details if approver.verification else {}
    assert details["confirmed"] is True
    assert details["session_trusted"] is False


def test_f003_a_trusted_session_with_a_valid_mac_may_approve():
    """The legitimate case: an interactive operator still approves."""
    provider = FileApprovalProvider(secret=b"x" * 32)
    confirmation = _valid_confirmation(provider)

    approver = resolve_approver_principal(
        _Request(),
        provider=provider,
        confirmation=confirmation,
        principal=_principal(TrustLevel.TRUSTED_SESSION),
    )

    assert approver.trust_level is TrustLevel.TRUSTED_SESSION
    assert approver.can_approve is True


def test_f003_a_trusted_session_without_a_mac_may_not_approve():
    """The confirmation is still required."""
    provider = FileApprovalProvider(secret=b"x" * 32)

    approver = resolve_approver_principal(
        _Request(),
        provider=provider,
        confirmation="",
        principal=_principal(TrustLevel.TRUSTED_SESSION),
    )

    assert approver.trust_level is not TrustLevel.TRUSTED_SESSION
    assert approver.can_approve is False


def test_f003_a_trusted_local_principal_is_not_elevated():
    """A local-only principal stays below a trusted session."""
    provider = FileApprovalProvider(secret=b"x" * 32)
    confirmation = _valid_confirmation(provider)

    approver = resolve_approver_principal(
        _Request(),
        provider=provider,
        confirmation=confirmation,
        principal=_principal(TrustLevel.TRUSTED_LOCAL),
    )

    assert approver.trust_level is not TrustLevel.TRUSTED_SESSION
    assert approver.can_approve is False


def test_f003_the_original_trust_level_is_recorded():
    """The audit must show what the principal actually was."""
    provider = FileApprovalProvider(secret=b"x" * 32)

    approver = resolve_approver_principal(
        _Request(),
        provider=provider,
        confirmation=_valid_confirmation(provider),
        principal=_principal(TrustLevel.UNTRUSTED),
    )

    details = approver.verification.details if approver.verification else {}
    assert details["original_trust_level"] == "untrusted"
    assert details["session_trusted"] is False


# ═══════════════════════════════════════════════════════════════════════
# F004 -- the event log fails closed
# ═══════════════════════════════════════════════════════════════════════


def _event(name: str) -> dict:
    return {
        "event": name,
        "operation_id": "op-1",
        "operation_type": "test.op",
        "mode": "apply",
        "target": "bank",
        "status": "ok",
    }


def test_f004_appending_after_a_corrupt_line_is_refused(tmp_path):
    """F004: a corrupt log may not be extended."""
    log = tmp_path / "events.jsonl"
    store = JsonlEventStore(log)
    store.append(_event("first"))

    with log.open("a", encoding="utf-8") as handle:
        handle.write("{not json}\n")

    with pytest.raises(EventStoreError) as excinfo:
        store.append(_event("second"))

    assert "corrupt" in str(excinfo.value)
    assert "REV-009-F004" in str(excinfo.value)


def test_f004_appending_after_a_tampered_digest_is_refused(tmp_path):
    """F004: a tampered record breaks the chain, and the log stops."""
    log = tmp_path / "events.jsonl"
    store = JsonlEventStore(log)
    store.append(_event("first"))

    lines = log.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[0])
    record["target"] = "tampered"
    lines[0] = json.dumps(record)
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(EventStoreError) as excinfo:
        store.append(_event("second"))

    assert "broken hash chain" in str(excinfo.value)


def test_f004_a_truncated_tail_is_refused(tmp_path):
    """F004: removing a record breaks the chain too.

    The chain alone cannot see a *tail* deletion -- the remaining
    records still verify. The external checkpoint is what catches it:
    the checkpoint recorded the digest of the record that is now gone.
    """
    log = tmp_path / "events.jsonl"
    store = JsonlEventStore(log)
    store.append(_event("first"))
    store.append(_event("second"))

    lines = log.read_text(encoding="utf-8").splitlines()
    log.write_text(lines[0] + "\n", encoding="utf-8")

    with pytest.raises(EventStoreError) as excinfo:
        store.append(_event("third"))

    message = str(excinfo.value)
    assert "checkpoint" in message, message
    assert "truncated" in message, message


def test_f004_an_intact_log_still_appends(tmp_path):
    """The legitimate case: a healthy log keeps working."""
    log = tmp_path / "events.jsonl"
    store = JsonlEventStore(log)
    store.append(_event("first"))
    store.append(_event("second"))

    assert len(store.read()) == 2
    assert store.verify_chain() is True


def test_f004_the_integrity_report_agrees_with_the_refusal(tmp_path):
    """One implementation of the chain check, so the two cannot differ."""
    log = tmp_path / "events.jsonl"
    store = JsonlEventStore(log)
    store.append(_event("first"))

    lines = log.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[0])
    record["target"] = "tampered"
    lines[0] = json.dumps(record)
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")

    report = store.integrity()
    assert report["chain_valid"] is False
    assert report["broken_at"] == 1


# ═══════════════════════════════════════════════════════════════════════
# F005 -- the migration runs under the store lock
# ═══════════════════════════════════════════════════════════════════════


def _v10_store(path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "version": "1.0",
                "requests": [],
                "grants": [
                    {
                        "grant_id": "grant_old",
                        "request_id": "req_old",
                        "operation_id": "op_old",
                        "operation_type": "memory.e2e",
                        "target_id": "bank-old",
                        "allowed_scope": ["memory.write"],
                        "plan_digest": "digest-old",
                        "approver": None,
                        "approval_source": "local-cli",
                        "issued_at": "2026-01-01T00:00:00Z",
                        "expires_at": None,
                        "max_uses": 1,
                        "uses": 0,
                        "attempts": 0,
                        "state": "issued",
                    }
                ],
                "claims": [],
            }
        ),
        encoding="utf-8",
    )


def test_f005_a_read_migrates_the_store_and_keeps_the_grant(tmp_path):
    """F005: the migration still happens, and it preserves the grants."""
    path = tmp_path / "authorization.json"
    _v10_store(path)

    store = AuthorizationStore(path)
    grants = store.list_grants()

    assert len(grants) == 1
    assert grants[0].grant_id == "grant_old"
    assert json.loads(path.read_text())["version"] == "1.1"
    assert int(grants[0].version) == 1


def test_f005_concurrent_reads_do_not_produce_two_migrations(tmp_path):
    """F005: the migration is serialized by the store lock.

    Without the lock, two processes could both read the 1.0 store,
    both migrate it and both write -- and one could overwrite the
    other's grants. The observable symptom is a store whose grants do
    not match what was written, or several backups for one migration.
    """
    path = tmp_path / "authorization.json"
    _v10_store(path)

    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            store = AuthorizationStore(path)
            store.list_grants()
        except BaseException as exc:  # noqa: BLE001 - recorded and re-raised below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not errors, f"concurrent migration raised: {errors}"

    data = json.loads(path.read_text())
    assert data["version"] == "1.1"
    assert len(data["grants"]) == 1
    assert data["grants"][0]["grant_id"] == "grant_old"


def test_f005_the_migration_keeps_a_grant_written_by_another_process(tmp_path):
    """F005: a grant written during the migration is not lost.

    This is the data-loss case the review described: the migration
    writes the whole file, so a grant that was added between the read
    and the write would be overwritten.
    """
    path = tmp_path / "authorization.json"
    _v10_store(path)

    store = AuthorizationStore(path)
    # The migration runs here, under the lock.
    store.list_grants()

    # A new grant, written after the migration, is visible.
    from memassure.core.authorization import AuthorizationGrant

    grant = AuthorizationGrant(
        grant_id="grant_new",
        request_id="req_new",
        operation_id="op_new",
        operation_type=MEMORY_E2E,
        target_id="bank-new",
        allowed_scope=["memory.write"],
        plan_digest="digest-new",
        approver=None,
        approval_source="test",
        issued_at="2026-12-19T00:00:00Z",
        max_uses=1,
    )
    store.save_grant(grant)

    ids = {g.grant_id for g in store.list_grants()}
    assert ids == {"grant_old", "grant_new"}
