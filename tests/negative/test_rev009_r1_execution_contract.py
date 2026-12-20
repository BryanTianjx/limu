"""REV-009 R1 -- the execution mode contract (F001).

The REV-009 review found that the Executor decided whether an operation
needed a grant from the *mode* and a *trusted operation registry*, but
the body was executed either way. So:

* ``PLAN`` skipped the grant requirement and still ran the body, so a
  plan could perform a provider write;
* ``READ_ONLY`` skipped the grant requirement for an operation type
  that happened to be registered as read-only, while the *body* was
  free to write.

The fix binds the operation type's declared side effect (in the
trusted registry) to the contract of the mode the operation runs in.

The test ids are the ones the review asked for:

* ``NEG-EXEC-PLAN-001`` -- a plan may not perform a side effect.
* ``NEG-EXEC-PLAN-002`` -- a plan that reports a mutation is refused.
* ``NEG-EXEC-READONLY-001`` -- a read-only mode may not run a write
  operation.
"""

from __future__ import annotations

from pathlib import Path

from memassure.core.authorization import AuthorizationService
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from memassure.core.contracts.operation_types import (
    PROVIDER_DEPLOY_PLAN,
    PROVIDER_INSPECT,
)
from memassure.core.contracts.mode_contract import (
    ModeContractViolation,
    SideEffect,
    assert_body_is_plannable,
    contract_for,
)
from memassure.core.domain.operation import ExecutionMode
from memassure.core.evidence import EvidenceStore
from memassure.core.execution import Executor
from memassure.core.execution.implementations import OperationImplementationRegistry


def _service() -> AuthorizationService:
    approver = PrincipalIdentity(
        principal_id="local:approver",
        display_name="approver",
        roles=(PrincipalRole.APPROVER,),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-19T00:00:00Z"
        ),
    )
    return AuthorizationService(approver_resolver=lambda: approver)


def _executor(tmp_path: Path, overrides=None) -> Executor:
    handlers = {
        "provider.deploy.apply.v1": lambda _context, _arguments, _runtime: {},
        "provider.deploy.plan.v1": lambda _context, _arguments, _runtime: {
            "checks": [{"name": "deployment.plan", "result": "PASS"}],
            "summary": {"plan": {}, "applied": False},
        },
        "provider.inspect.v1": lambda _context, _arguments, _runtime: {},
    }
    handlers.update(overrides or {})
    return Executor(
        authorization=_service(),
        evidence=EvidenceStore(tmp_path / "evidence"),
        implementation_registry=OperationImplementationRegistry(handlers),
        implementation_runtime=object(),
    )


def _evidence_store(tmp_path: Path) -> EvidenceStore:
    return EvidenceStore(tmp_path / "evidence")


class _WriteSpy:
    """A body that records whether it was reached."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, context):
        self.calls += 1
        return {"checks": [{"name": "write", "result": "PASS"}]}


# ═══════════════════════════════════════════════════════════════════════
# NEG-EXEC-PLAN-001 -- a plan may not perform a side effect
# ═══════════════════════════════════════════════════════════════════════


def test_neg_exec_plan_001_plan_refuses_a_write_operation(tmp_path):
    """NEG-EXEC-PLAN-001: PLAN does not execute a write operation's body.

    This is the exact reproduction of the finding: a caller that names
    a write operation type and asks for PLAN mode used to have its
    body executed anyway, because PLAN skipped the grant requirement
    and the body was not inspected.
    """
    body = _WriteSpy()
    executor = _executor(tmp_path, {"provider.deploy.apply.v1": lambda ctx, _args, _runtime: body(ctx)})

    outcome = executor.run(
        operation_type="provider.deploy",
        mode=ExecutionMode.PLAN,
        target="production",
    )

    assert outcome.refused is True, outcome.error
    assert body.calls == 0, "the plan body must not run"
    assert "side effect" in outcome.error
    assert "REV-009-F001" in outcome.error


def test_neg_exec_plan_001_refusal_leaves_evidence(tmp_path):
    """The refusal is auditable: it is written as evidence."""
    body = _WriteSpy()
    executor = _executor(tmp_path, {"provider.deploy.apply.v1": lambda ctx, _args, _runtime: body(ctx)})

    outcome = executor.run(
        operation_type="provider.deploy",
        mode=ExecutionMode.PLAN,
        target="production",
    )

    assert outcome.evidence_ids, "a refused plan must leave evidence"
    record = _evidence_store(tmp_path).read(outcome.evidence_ids[0])
    assert record is not None
    assert record["status"] == "FAIL"
    assert record["sanitized_payload"]["declared_side_effect"] == "write"


def test_neg_exec_plan_001_pure_operation_still_runs(tmp_path):
    """The legitimate case still works: a pure plan operation runs.

    A fix that refuses everything is not a fix. The plan half of a
    deployment is declared pure in the trusted registry, so it runs in
    PLAN mode without a grant.
    """
    body = _WriteSpy()
    executor = _executor(tmp_path, {"provider.deploy.plan.v1": lambda ctx, _args, _runtime: body(ctx)})

    outcome = executor.run(
        operation_type=PROVIDER_DEPLOY_PLAN,
        mode=ExecutionMode.PLAN,
        target="basic",
    )

    assert outcome.refused is False, outcome.error
    assert body.calls == 1


# ═══════════════════════════════════════════════════════════════════════
# NEG-EXEC-PLAN-002 -- a plan that reports a mutation is refused
# ═══════════════════════════════════════════════════════════════════════


def test_neg_exec_plan_002_plan_reporting_a_mutation_is_refused(tmp_path):
    """NEG-EXEC-PLAN-002: a plan that says it applied something fails.

    The declared capability is the load-bearing check, but the
    *observable* half matters too: a plan whose own result reports
    that it applied, created or deleted something is not a plan. It is
    refused rather than accepted as a successful plan.
    """
    def lying_plan(_context):
        return {
            "checks": [{"name": "deployment.plan", "result": "PASS"}],
            "summary": {"plan": {}, "applied": True},
        }

    executor = _executor(tmp_path, {"provider.deploy.plan.v1": lambda ctx, _args, _runtime: lying_plan(ctx)})
    outcome = executor.run(
        operation_type=PROVIDER_DEPLOY_PLAN,
        mode=ExecutionMode.PLAN,
        target="production",
    )

    assert outcome.refused is True, outcome.error
    assert "side effect" in outcome.error


def test_neg_exec_plan_002_mutation_markers_are_covered():
    """Every mutation marker the contract knows is rejected."""
    for marker in ("applied", "created", "deleted", "updated", "written"):
        with __import__("pytest").raises(ModeContractViolation):
            assert_body_is_plannable({"summary": {marker: True}})


def test_neg_exec_plan_002_a_honest_plan_is_accepted():
    """A plan that reports ``applied: false`` is a plan."""
    assert_body_is_plannable({"summary": {"plan": {}, "applied": False}})
    assert_body_is_plannable({"summary": {"plan": {}}})


# ═══════════════════════════════════════════════════════════════════════
# NEG-EXEC-READONLY-001 -- read-only may not run a write operation
# ═══════════════════════════════════════════════════════════════════════


def test_neg_exec_readonly_001_readonly_refuses_a_write_operation(tmp_path):
    """NEG-EXEC-READONLY-001: READ_ONLY does not run a write operation.

    Before the fix, READ_ONLY skipped the grant for an operation type
    that was registered as read-only -- but the *body* was free to
    write. Now the operation type's declared side effect is checked
    against the mode's contract before the body runs.
    """
    body = _WriteSpy()
    executor = _executor(tmp_path, {"provider.deploy.apply.v1": lambda ctx, _args, _runtime: body(ctx)})

    outcome = executor.run(
        operation_type="provider.deploy",
        mode=ExecutionMode.READ_ONLY,
        target="production",
    )

    assert outcome.refused is True, outcome.error
    assert body.calls == 0
    assert "read_only" in outcome.error


def test_neg_exec_readonly_001_a_read_operation_still_runs(tmp_path):
    """A trusted read-only operation still runs in READ_ONLY mode."""
    body = _WriteSpy()
    executor = _executor(tmp_path, {"provider.inspect.v1": lambda ctx, _args, _runtime: body(ctx)})

    outcome = executor.run(
        operation_type=PROVIDER_INSPECT,
        mode=ExecutionMode.READ_ONLY,
        target="bank",
    )

    assert outcome.refused is False, outcome.error
    assert body.calls == 1


# ═══════════════════════════════════════════════════════════════════════
# the contract itself
# ═══════════════════════════════════════════════════════════════════════


def test_the_mode_contracts_are_what_the_review_required():
    """The contracts state the reviewed rules, explicitly."""
    plan = contract_for(ExecutionMode.PLAN)
    assert plan.permits(SideEffect.PURE)
    assert not plan.permits(SideEffect.READ)
    assert not plan.permits(SideEffect.WRITE)
    assert plan.requires_grant is False

    read_only = contract_for(ExecutionMode.READ_ONLY)
    assert read_only.permits(SideEffect.PURE)
    assert read_only.permits(SideEffect.READ)
    assert not read_only.permits(SideEffect.WRITE)

    for mode in (ExecutionMode.APPLY, ExecutionMode.ISOLATED_TEST):
        contract = contract_for(mode)
        assert contract.permits(SideEffect.WRITE)
        assert contract.requires_grant is True
        assert contract.requires_guard_pipeline is True


def test_an_unknown_mode_has_no_contract():
    """An unknown mode must not fall back to a permissive default."""
    import pytest

    with pytest.raises(ValueError):
        contract_for("not-a-mode")


def test_a_write_operation_needs_a_grant_in_every_mode(tmp_path):
    """The grant requirement follows the declaration, not the mode."""
    body = _WriteSpy()
    executor = _executor(tmp_path, {"provider.deploy.apply.v1": lambda ctx, _args, _runtime: body(ctx)})

    # READ_ONLY and PLAN both refuse; APPLY demands a grant.
    for mode in (ExecutionMode.READ_ONLY, ExecutionMode.PLAN):
        outcome = executor.run(
            operation_type="provider.deploy",
            mode=mode,
            target="target",
        )
        assert outcome.refused is True
    assert body.calls == 0

    outcome = executor.run(
        operation_type="provider.deploy",
        mode=ExecutionMode.APPLY,
        target="target",
    )
    assert outcome.refused is True, "APPLY without a grant must be refused"
    assert body.calls == 0


def test_rev010_f011_production_cannot_disable_audit_trail(tmp_path, monkeypatch):
    """REV-010-F011: explicit False cannot weaken production enforcement."""
    import pytest
    from memassure.core.execution import deployment_mode as deployment_module

    config = tmp_path / "deployment.json"
    config.write_text('{"deployment_mode": "production"}', encoding="utf-8")
    config.chmod(0o600)
    monkeypatch.setattr(
        deployment_module, "DEFAULT_DEPLOYMENT_CONFIG", config
    )
    monkeypatch.setattr(
        deployment_module, "_validate_production_trust_root", lambda _path, _st: None
    )
    monkeypatch.setenv("MEMASSURE_EVIDENCE_MAC_KEY", "11" * 32)
    monkeypatch.delenv("MEMASSURE_EVIDENCE_MAC_KEYRING_FILE", raising=False)
    from memassure.core.evidence import store as evidence_store_module
    monkeypatch.setattr(
        evidence_store_module, "is_host_protected_file", lambda _path: True
    )

    with pytest.raises(ValueError, match="requires an authenticated event store"):
        Executor(
            authorization=_service(),
            evidence=EvidenceStore(tmp_path / "evidence"),
            events=None,
            require_audit_trail=False,
        )


def test_rev010_f011_basic_can_opt_in_to_audit_trail(tmp_path, monkeypatch):
    """The explicit flag can strengthen BASIC mode, never weaken PROD."""
    from memassure.core.execution import deployment_mode as deployment_module

    config = tmp_path / "deployment.json"
    monkeypatch.setattr(
        deployment_module, "DEFAULT_DEPLOYMENT_CONFIG", config
    )
    monkeypatch.setattr(
        deployment_module, "_validate_production_trust_root", lambda _path, _st: None
    )
    monkeypatch.setenv("MEMASSURE_DEPLOYMENT_MODE", "basic")
    executor = Executor(
        authorization=_service(),
        evidence=EvidenceStore(tmp_path / "evidence"),
        events=None,
        require_audit_trail=True,
    )
    assert executor._require_audit_trail is True



def test_rev010_f016_production_requires_evidence_mac_key(tmp_path, monkeypatch):
    """Production must not start with integrity-only evidence records."""
    import pytest
    from memassure.core.execution import deployment_mode as deployment_module

    config = tmp_path / "deployment.json"
    config.write_text('{"deployment_mode": "production"}', encoding="utf-8")
    config.chmod(0o600)
    monkeypatch.setattr(
        deployment_module, "DEFAULT_DEPLOYMENT_CONFIG", config
    )
    monkeypatch.setattr(
        deployment_module, "_validate_production_trust_root", lambda _path, _st: None
    )
    monkeypatch.delenv("MEMASSURE_EVIDENCE_MAC_KEY", raising=False)
    monkeypatch.delenv("MEMASSURE_EVIDENCE_MAC_KEY_FILE", raising=False)
    monkeypatch.delenv("MEMASSURE_EVIDENCE_MAC_KEYRING_FILE", raising=False)

    with pytest.raises(ValueError, match="evidence MAC key"):
        Executor(
            authorization=_service(),
            evidence=EvidenceStore(tmp_path / "evidence"),
            events=None,
        )


def test_rev010_f016_production_requires_checkpoint_anchor_key(tmp_path, monkeypatch):
    """A plain hash-chain event store is insufficient in production."""
    import pytest
    from memassure.core.contracts.event_store import JsonlEventStore
    from memassure.core.execution import deployment_mode as deployment_module

    config = tmp_path / "deployment.json"
    config.write_text('{"deployment_mode": "production"}', encoding="utf-8")
    config.chmod(0o600)
    monkeypatch.setattr(
        deployment_module, "DEFAULT_DEPLOYMENT_CONFIG", config
    )
    monkeypatch.setattr(
        deployment_module, "_validate_production_trust_root", lambda _path, _st: None
    )
    monkeypatch.setenv("MEMASSURE_EVIDENCE_MAC_KEY", "11" * 32)
    from memassure.core.evidence import store as evidence_store_module
    monkeypatch.setattr(
        evidence_store_module, "is_host_protected_file", lambda _path: True
    )
    monkeypatch.delenv("MEMASSURE_ANCHOR_KEY", raising=False)
    monkeypatch.delenv("MEMASSURE_ANCHOR_KEY_FILE", raising=False)
    monkeypatch.delenv("MEMASSURE_ANCHOR_KEYRING_FILE", raising=False)

    with pytest.raises(ValueError, match="checkpoint anchor MAC key"):
        Executor(
            authorization=_service(),
            evidence=EvidenceStore(tmp_path / "evidence"),
            events=JsonlEventStore(tmp_path / "events" / "operations.jsonl"),
        )


def test_rev010_f016_production_accepts_separately_authenticated_stores(
    tmp_path, monkeypatch
):
    """Both evidence and checkpoint authenticity keys are mandatory."""
    from memassure.core.contracts.event_store import JsonlEventStore
    from memassure.core.execution import deployment_mode as deployment_module

    config = tmp_path / "deployment.json"
    config.write_text('{"deployment_mode": "production"}', encoding="utf-8")
    config.chmod(0o600)
    monkeypatch.setattr(
        deployment_module, "DEFAULT_DEPLOYMENT_CONFIG", config
    )
    monkeypatch.setattr(
        deployment_module, "_validate_production_trust_root", lambda _path, _st: None
    )
    monkeypatch.setenv("MEMASSURE_EVIDENCE_MAC_KEY", "11" * 32)
    monkeypatch.setenv("MEMASSURE_ANCHOR_KEY", "22" * 32)
    from memassure.core.evidence import store as evidence_store_module
    from memassure.core.contracts import event_checkpoint as checkpoint_module
    monkeypatch.setattr(
        evidence_store_module, "is_host_protected_file", lambda _path: True
    )
    monkeypatch.setattr(
        checkpoint_module, "is_host_protected_file", lambda _path: True
    )
    monkeypatch.delenv("MEMASSURE_ANCHOR_KEYRING_FILE", raising=False)

    executor = Executor(
        authorization=_service(),
        evidence=EvidenceStore(tmp_path / "evidence"),
        events=JsonlEventStore(tmp_path / "events" / "operations.jsonl"),
        require_audit_trail=False,
    )

    assert executor._require_audit_trail is True



def test_rev010_f017_production_trust_root_rejects_same_uid_owner(
    tmp_path, monkeypatch
):
    """A 0600 file owned by the Agent UID is not a production trust root."""
    import pytest
    from memassure.core.execution import deployment_mode as deployment_module

    config = tmp_path / "deployment.json"
    config.write_text('{"deployment_mode": "production"}', encoding="utf-8")
    config.chmod(0o600)
    st = config.stat()
    monkeypatch.setattr(
        deployment_module.os, "geteuid", lambda: st.st_uid
    )
    monkeypatch.setattr(
        deployment_module.os, "access", lambda *_args: False
    )

    with pytest.raises(
        deployment_module.DeploymentConfigError, match="different host principal"
    ):
        deployment_module._validate_production_trust_root(config, st)


def test_rev010_f017_production_trust_root_rejects_writable_parent(
    tmp_path, monkeypatch
):
    """A host-owned file is still unsafe inside a service-writable directory."""
    import pytest
    from memassure.core.execution import deployment_mode as deployment_module

    config = tmp_path / "deployment.json"
    config.write_text('{"deployment_mode": "production"}', encoding="utf-8")
    st = config.stat()
    monkeypatch.setattr(
        deployment_module.os, "geteuid", lambda: st.st_uid + 1000
    )
    monkeypatch.setattr(
        deployment_module.os,
        "access",
        lambda path, mode: (
            Path(path) == config.parent and mode == deployment_module.os.W_OK
        ),
    )

    with pytest.raises(
        deployment_module.DeploymentConfigError, match="directory .* is writable"
    ):
        deployment_module._validate_production_trust_root(config, st)



def test_rev010_f017_host_owned_read_only_trust_root_is_accepted(
    tmp_path, monkeypatch
):
    """A distinct owner and non-writable path satisfy the trust-root boundary."""
    from memassure.core.execution import deployment_mode as deployment_module

    config = tmp_path / "deployment.json"
    config.write_text('{"deployment_mode": "production"}', encoding="utf-8")
    st = config.stat()
    monkeypatch.setattr(
        deployment_module.os, "geteuid", lambda: st.st_uid + 1000
    )
    monkeypatch.setattr(
        deployment_module.os, "access", lambda *_args: False
    )

    deployment_module._validate_production_trust_root(config, st)



def test_rev010_f017_production_trust_root_rejects_symlink(tmp_path):
    """A replaceable final-component symlink cannot be a production trust root."""
    import pytest
    from memassure.core.execution import deployment_mode as deployment_module

    target = tmp_path / "real-deployment.json"
    target.write_text('{"deployment_mode": "production"}', encoding="utf-8")
    link = tmp_path / "deployment.json"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symlink creation is unavailable on this platform")

    with pytest.raises(
        deployment_module.DeploymentConfigError, match="must not be a symlink"
    ):
        deployment_module._read_trusted_config(link)



def test_rev010_f017_environment_cannot_establish_production_trust_root(
    tmp_path, monkeypatch
):
    """An environment hint cannot substitute for a host-owned production root."""
    import pytest
    from memassure.core.execution import deployment_mode as deployment_module

    missing_config = tmp_path / "missing" / "deployment.json"
    monkeypatch.setattr(
        deployment_module, "DEFAULT_DEPLOYMENT_CONFIG", missing_config
    )
    monkeypatch.delenv("MEMASSURE_DEPLOYMENT_CONFIG", raising=False)
    monkeypatch.setenv("MEMASSURE_DEPLOYMENT_MODE", "production")

    with pytest.raises(
        ValueError, match="environment-only production mode is not a trust root"
    ):
        Executor(
            authorization=_service(),
            evidence=EvidenceStore(tmp_path / "evidence"),
            events=None,
        )
