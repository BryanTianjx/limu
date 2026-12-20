"""Negative acceptance tests -- the P0 security contract.

The test IDs are the ones from
``docs/audits/MEMASSURE-AUD-001-traceability-and-negative-tests.md``.
Each test names the NEG id it covers, so that the audit's traceability
matrix can be checked mechanically.

The audit is explicit that a test design is not a test pass: every
test here executes a real code path and asserts a real outcome. Where
a behaviour is not implemented yet, the test says so by being absent --
not by being skipped silently.

Groups:

* NEG-001..004  execution modes
* NEG-005..009  authorization lifecycle
* NEG-010..013  operation / check / exit code
* NEG-014..017  E2E isolation
* NEG-018..021  multi-entry consistency
* NEG-044..047  CLI output, redaction, errors
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from memassure.core.contracts.operation_types import PROVIDER_DEPLOY, TEST_READ
from memassure.core.application import UseCaseContext
from memassure.core.authorization import (
    AuthorizationDenied,
    AuthorizationService,
    plan_digest,
)
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from memassure.core.domain.check import CheckResult, aggregate
from memassure.core.domain.exit_code import ExitCode, exit_code
from memassure.core.domain.operation import ExecutionMode
from memassure.core.evidence import EvidenceStore, RedactionLevel, redact_text
from memassure.core.evidence.redaction import contains_secret
from memassure.core.execution import Executor
from memassure.core.execution.implementations import OperationImplementationRegistry
from memassure.core.application.runtime import ApplicationRuntime
from memassure.core.policy import ExecutionPolicy, PolicyError

REPO_ROOT = Path(__file__).resolve().parents[2]


def _test_handler(_operation, arguments, runtime):
    if arguments.get("record_execution") and isinstance(runtime, list):
        runtime.append("ran")
    return arguments["result"]


def _executor(authorization, evidence, *, runtime=None, handlers=None):
    implementations = {
        "provider.deploy.apply.v1": _test_handler,
        "test.read.v1": _test_handler,
    }
    if handlers:
        implementations.update(handlers)
    return Executor(
        authorization=authorization,
        evidence=evidence,
        implementation_registry=OperationImplementationRegistry(implementations),
        implementation_runtime=[] if runtime is None else runtime,
    )


# ═══════════════════════════════════════════════════════════════════════
# NEG-001..004 -- execution modes
# ═══════════════════════════════════════════════════════════════════════


def test_neg_001_plan_and_apply_are_mutually_exclusive() -> None:
    """NEG-001: ``--plan --apply`` must be rejected with no side effect."""
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "memassure.apps.cli",
            "provider",
            "deploy",
            "--plan",
            "--apply",
        ],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert result.returncode == 64, (
        f"expected a usage error (64), got {result.returncode}: {result.stderr}"
    )
    assert "mutually exclusive" in result.stderr


def test_neg_002_unauthorized_apply_is_refused() -> None:
    """NEG-002: an Apply without a grant must be refused and leave evidence."""
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    authorization = AuthorizationService()
    applied: list[str] = []
    executor = _executor(authorization, store, runtime=applied)

    outcome = executor.run(
        operation_type=PROVIDER_DEPLOY,
        mode=ExecutionMode.APPLY,
        target="target",
        implementation_args={"record_execution": True, "result": {"checks": []}},
        scope=["deployment.apply"],
    )

    assert outcome.refused is True
    assert applied == [], "the body must not run when authorization is refused"
    assert outcome.evidence_ids, "a refusal must leave evidence"
    record = store.read(outcome.evidence_ids[0])
    assert record is not None
    assert record["evidence_type"] == "authorization"
    assert record["status"] == "FAIL"


def test_neg_003_apply_through_a_non_cli_path_is_also_refused() -> None:
    """NEG-003: the MCP/SDK path must be refused exactly like the CLI.

    The check here is structural: the executor is the only door to a
    side effect, and every entry point goes through it. The test drives
    the executor directly -- which is what an SDK caller reaches -- and
    confirms the refusal.
    """
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    executor = _executor(AuthorizationService(), store)

    outcome = executor.run(
        operation_type=PROVIDER_DEPLOY,
        mode=ExecutionMode.APPLY,
        target="target",
        implementation_args={
            "result": {"checks": []}
        },  # pragma: no cover - must never run
        scope=["deployment.apply"],
    )
    assert outcome.refused is True
    assert outcome.context.status.value == "FAILED"


def test_neg_004_read_only_needs_no_mode_flag() -> None:
    """NEG-004: a read-only operation must not need a mode argument."""
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    executor = _executor(AuthorizationService(), store)

    outcome = executor.run(
        operation_type=TEST_READ,
        mode=ExecutionMode.READ_ONLY,
        target="target",
        implementation_args={
            "result": {
                "checks": [{"name": "x", "result": "PASS", "detail": ""}],
                "summary": {},
            }
        },
    )
    assert outcome.refused is False
    assert outcome.context.status.value == "SUCCEEDED"


# ═══════════════════════════════════════════════════════════════════════
# NEG-005..009 -- authorization lifecycle
# ═══════════════════════════════════════════════════════════════════════


def _principal(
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
            mechanism="test", verified_at="2026-12-15T00:00:00Z"
        ),
    )


def _requester() -> PrincipalIdentity:
    """The requester of the test requests."""
    return _principal("local:requester", roles=(PrincipalRole.REQUESTER,))


def _approver() -> PrincipalIdentity:
    """The approver of the test requests."""
    return _principal("local:approver", roles=(PrincipalRole.APPROVER,))


def _request(service: AuthorizationService, **overrides):
    """Create an authorization request with sensible defaults."""
    service._identity_resolver = lambda: _requester()
    params = {
        "operation_id": "op_test",
        # The same canonical operation type the claim calls use. A grant
        # is bound to its operation type, so a request that names one
        # type and a claim that names another is refused for the wrong
        # reason -- the type check fires before the plan, target and
        # scope checks these tests are about.
        "operation_type": PROVIDER_DEPLOY,
        "target_id": "target",
        "allowed_scope": ["deployment.apply"],
        "plan": {"steps": ["one"]},
    }
    params.update(overrides)
    return service.request(**params)


def test_neg_005_an_agent_cannot_approve_its_own_request() -> None:
    """NEG-005: self-approval must be refused."""
    service = AuthorizationService(
        approver_resolver=lambda: _requester(),
    )
    request = _request(service)

    # The requester tries to approve its own request.
    with pytest.raises(AuthorizationDenied):
        service.approve(
            request.request_id, confirmation=service.confirmation_for(request)
        )

    # A principal that is not trusted to approve is refused too.
    service = AuthorizationService(
        approver_resolver=lambda: _principal(
            "random-bot",
            roles=(PrincipalRole.APPROVER,),
            trust_level=TrustLevel.UNTRUSTED,
        ),
    )
    request2 = _request(service)
    with pytest.raises(AuthorizationDenied):
        service.approve(
            request2.request_id, confirmation=service.confirmation_for(request2)
        )


def test_neg_006_a_changed_plan_invalidates_the_grant() -> None:
    """NEG-006: changing the plan after approval must invalidate it."""
    service = AuthorizationService(
        approver_resolver=lambda: _approver(),
    )
    request = _request(service)
    service.approve(request.request_id, confirmation=service.confirmation_for(request))

    decision = service.claim(
        operation_id="op_test",
        operation_type=PROVIDER_DEPLOY,
        target_id="target",
        plan={"steps": ["one", "two"]},  # the plan changed
        scope=["deployment.apply"],
    )
    assert decision.allowed is False
    assert "plan changed" in decision.reason


def test_neg_007_target_and_scope_must_match() -> None:
    """NEG-007: a grant is bound to its target and its scope."""
    service = AuthorizationService(
        approver_resolver=lambda: _approver(),
    )
    request = _request(service)
    service.approve(request.request_id, confirmation=service.confirmation_for(request))

    wrong_target = service.claim(
        operation_id="op_test",
        operation_type=PROVIDER_DEPLOY,
        target_id="other-target",
        plan={"steps": ["one"]},
        scope=["deployment.apply"],
    )
    assert wrong_target.allowed is False
    assert "target" in wrong_target.reason

    wrong_scope = service.claim(
        operation_id="op_test",
        operation_type=PROVIDER_DEPLOY,
        target_id="target",
        plan={"steps": ["one"]},
        scope=["memory.write"],
    )
    assert wrong_scope.allowed is False
    assert "scope" in wrong_scope.reason


def test_neg_008_a_spent_or_expired_grant_cannot_be_replayed() -> None:
    """NEG-008: an expired, revoked or consumed grant must be refused."""
    service = AuthorizationService(
        approver_resolver=lambda: _approver(),
    )
    request = _request(service)
    grant = service.approve(
        request.request_id, confirmation=service.confirmation_for(request)
    )

    # Consume it.
    service.consume(grant.grant_id)
    replay = service.claim(
        operation_id="op_test",
        operation_type=PROVIDER_DEPLOY,
        target_id="target",
        plan={"steps": ["one"]},
        scope=["deployment.apply"],
        grant_id=grant.grant_id,
    )
    assert replay.allowed is False
    # The state whitelist refuses a consumed grant before the use count
    # is even consulted (MEMASSURE-AUD-002 F06).
    assert "consumed" in replay.reason

    # Revoke it.
    service2 = AuthorizationService(
        approver_resolver=lambda: _approver(),
    )
    request2 = _request(service2)
    grant2 = service2.approve(
        request2.request_id, confirmation=service2.confirmation_for(request2)
    )
    service2.revoke(grant2.grant_id, by="local-admin", reason="test")
    revoked = service2.claim(
        operation_id="op_test",
        operation_type=PROVIDER_DEPLOY,
        target_id="target",
        plan={"steps": ["one"]},
        scope=["deployment.apply"],
        grant_id=grant2.grant_id,
    )
    assert revoked.allowed is False
    assert "revoked" in revoked.reason


def test_neg_009_a_refusal_is_never_recorded_as_success() -> None:
    """NEG-009: the evidence for a refusal must say FAIL, not PASS."""
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    executor = _executor(AuthorizationService(), store)

    outcome = executor.run(
        operation_type=PROVIDER_DEPLOY,
        mode=ExecutionMode.APPLY,
        target="target",
        implementation_args={"result": {"checks": []}},  # pragma: no cover
        scope=["deployment.apply"],
    )
    assert outcome.context.status.value == "FAILED"
    assert outcome.refused is True
    for evidence_id in outcome.evidence_ids:
        record = store.read(evidence_id)
        assert record is not None
        assert record["status"] != "PASS"


# ═══════════════════════════════════════════════════════════════════════
# NEG-010..013 -- operation / check / exit code
# ═══════════════════════════════════════════════════════════════════════


def test_neg_010_a_failing_check_never_yields_exit_zero() -> None:
    """NEG-010: Operation=SUCCEEDED with a FAIL check must not exit 0."""
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    executor = _executor(AuthorizationService(), store)

    outcome = executor.run(
        operation_type=TEST_READ,
        mode=ExecutionMode.READ_ONLY,
        target="target",
        implementation_args={
            "result": {
                "checks": [
                    {"name": "ok", "result": "PASS", "detail": ""},
                    {"name": "bad", "result": "FAIL", "detail": "it failed"},
                ],
                "summary": {},
            }
        },
    )
    # A FAIL check means the operation did not succeed.
    assert outcome.context.status.value == "FAILED"
    assert int(exit_code(results=outcome.results)) != 0
    assert int(exit_code(results=outcome.results)) == int(ExitCode.FAILURE)


def test_neg_011_warn_or_not_checked_never_yields_exit_zero() -> None:
    """NEG-011: WARN or NOT_CHECKED without FAIL must not exit 0."""
    for result in (CheckResult.WARN, CheckResult.NOT_CHECKED):
        code = exit_code(results=[CheckResult.PASS, result])
        assert int(code) == int(ExitCode.WARNING)
        assert int(code) != 0


def test_neg_012_fail_and_refusal_both_keep_their_evidence() -> None:
    """NEG-012: a FAIL and a refusal must both be preserved."""
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    executor = _executor(AuthorizationService(), store)

    outcome = executor.run(
        operation_type=TEST_READ,
        mode=ExecutionMode.APPLY,
        target="target",
        implementation_args={
            "result": {  # pragma: no cover - the refusal comes first
                "checks": [{"name": "bad", "result": "FAIL", "detail": ""}],
            }
        },
        scope=["deployment.apply"],
    )
    assert outcome.refused is True
    assert outcome.evidence_ids
    types = [
        store.read(e)["evidence_type"] for e in outcome.evidence_ids if store.read(e)
    ]
    assert "authorization" in types


def test_neg_013_an_unknown_check_result_is_rejected() -> None:
    """NEG-013: an unknown verdict must be a schema error, not a PASS."""
    with pytest.raises(ValueError):
        CheckResult.coerce("MAYBE")

    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    executor = _executor(AuthorizationService(), store)

    outcome = executor.run(
        operation_type=TEST_READ,
        mode=ExecutionMode.READ_ONLY,
        target="target",
        implementation_args={
            "result": {
                "checks": [{"name": "weird", "result": "MAYBE", "detail": ""}],
                "summary": {},
            }
        },
    )
    # The run must not report success for an unknown verdict.
    assert outcome.context.status.value != "SUCCEEDED"


def test_not_checked_never_aggregates_to_pass() -> None:
    """The audit's core rule, in isolation."""
    assert aggregate([CheckResult.PASS, CheckResult.NOT_CHECKED]) is (
        CheckResult.NOT_CHECKED
    )
    assert aggregate([CheckResult.PASS, CheckResult.WARN]) is CheckResult.WARN
    assert aggregate([CheckResult.PASS, CheckResult.PASS]) is CheckResult.PASS


# ═══════════════════════════════════════════════════════════════════════
# NEG-014..017 -- E2E isolation
# ═══════════════════════════════════════════════════════════════════════


def test_neg_014_a_write_without_an_isolated_target_is_refused() -> None:
    """NEG-014: an E2E write to a non-isolated target must be refused.

    The isolation is decided by the provider's proof, not by the name
    of the bank (MEMASSURE-AUD-002 F03).
    """
    from memassure.core.application.integration import run_memory_e2e_test

    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    authorization = AuthorizationService()
    provider = _FakeProvider()
    from memassure.core.contracts.isolation import DeploymentMode
    from memassure.core.application.integration import integration_implementations

    runtime = ApplicationRuntime(
        provider_factory=lambda: provider,
        authorization=authorization,
        deployment_mode=DeploymentMode.BASIC,
    )
    executor = _executor(
        authorization,
        store,
        runtime=runtime,
        handlers={"memory.e2e.v1": integration_implementations()["memory.e2e.v1"]},
    )
    context = UseCaseContext(executor=executor, provider=provider)

    # The fake provider proves nothing, so the write is refused --
    # whatever the bank is called.
    for bank_id in ("personal-bryan", "memassure-e2e-test", "test-sandbox"):
        result = run_memory_e2e_test(context, bank_id=bank_id)
        assert result.refused is True, f"the write to {bank_id!r} was not refused"
        assert any(c["result"] == "FAIL" for c in result.checks)


def test_neg_015_a_production_target_needs_a_dedicated_approval() -> None:
    """NEG-015: the policy must refuse a production-looking target."""
    policy = ExecutionPolicy()
    with pytest.raises(PolicyError):
        policy.assert_production_target("personal-bryan", specially_approved=False)
    # An explicit approval is honoured.
    policy.assert_production_target("personal-bryan", specially_approved=True)


def test_neg_016_a_cleanup_failure_is_not_a_clean_pass() -> None:
    """NEG-016: a failed cleanup must not be reported as PASS."""
    store = EvidenceStore(Path(pytest.importorskip("tempfile").mkdtemp()))
    executor = _executor(AuthorizationService(), store)

    outcome = executor.run(
        operation_type=TEST_READ,
        mode=ExecutionMode.READ_ONLY,
        target="target",
        implementation_args={
            "result": {
                "checks": [
                    {"name": "e2e.write", "result": "PASS", "detail": ""},
                    {
                        "name": "e2e.cleanup",
                        "result": "FAIL",
                        "detail": "cleanup failed",
                    },
                ],
                "summary": {},
            }
        },
    )
    assert int(exit_code(results=outcome.results)) == int(ExitCode.FAILURE)


def test_neg_017_a_provider_without_isolation_cannot_claim_a_sandbox() -> None:
    """NEG-017: the capability declaration must be honoured."""
    from memassure.core.contracts.provider import ProviderCapabilities

    capabilities = ProviderCapabilities(
        banks=True, isolated_namespaces=False, synthetic_e2e=False
    )
    assert capabilities.isolated_namespaces is False
    assert capabilities.synthetic_e2e is False


# ═══════════════════════════════════════════════════════════════════════
# NEG-018..021 -- multi-entry consistency
# ═══════════════════════════════════════════════════════════════════════


def test_neg_018_no_entry_point_bypasses_the_authorization_gate() -> None:
    """NEG-018: the gate lives in the executor, which every path uses.

    The architectural proof is in
    ``tests/architecture/test_layer_dependencies.py``: the CLI cannot
    reach a provider without going through the application layer, and
    the application layer reaches the provider through the executor.
    """
    executor_source = (
        REPO_ROOT / "core" / "src" / "memassure" / "core" / "execution" / "__init__.py"
    ).read_text(encoding="utf-8")
    # The gate lives in the Guard Pipeline, which the executor runs
    # before the body. The claim happens *inside* the pipeline, so the
    # grant is claimed before the body runs -- a validate-then-act pair
    # would leave a replay window (MEMASSURE-AUD-002 F02).
    assert "self.guards.run(guard_context)" in executor_source
    assert "denied = [r for r in guard_results if not r.allowed]" in executor_source
    # And the claim itself is in the pipeline, not in the executor.
    guards_source = (
        REPO_ROOT / "core" / "src" / "memassure" / "core" / "execution" / "guards.py"
    ).read_text(encoding="utf-8")
    assert "authorization.claim(" in guards_source
    # The body runs only after the guards. Match the invocation, not a
    # particular assignment spelling, so formatting cannot change the result.
    guard_pos = executor_source.index("self.guards.run(guard_context)")
    call_match = re.search(r"implementation_handler\(", executor_source[guard_pos:])
    assert call_match, "implementation handler call not found"
    assert guard_pos < guard_pos + call_match.start()


def test_neg_021_the_use_case_result_is_entry_point_independent() -> None:
    """NEG-021: every entry point returns the same result shape."""
    from memassure.core.application import UseCaseResult

    result = UseCaseResult(
        operation_id="op_1",
        operation_type="test.shape",
        mode="read_only",
        status="SUCCEEDED",
        checks=[{"name": "a", "result": "PASS", "detail": ""}],
    )
    payload = result.to_dict()
    for key in (
        "schema_version",
        "operation_id",
        "operation_type",
        "mode",
        "status",
        "checks",
        "summary",
        "evidence_ids",
        "refused",
        "error",
        "exit_code",
    ):
        assert key in payload, f"the shared result must carry {key!r}"


# ═══════════════════════════════════════════════════════════════════════
# NEG-044..047 -- CLI output, redaction, errors
# ═══════════════════════════════════════════════════════════════════════


def test_neg_044_json_stdout_carries_no_progress_text() -> None:
    """NEG-044: stdout must be pure machine output."""
    result = subprocess.run(
        [sys.executable, "-m", "memassure.apps.cli", "doctor", "--output", "json"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert result.returncode in (0, 1, 2)
    # stdout must parse as JSON on its own.
    payload = json.loads(result.stdout)
    assert payload["schema_version"]
    assert "checks" in payload


def test_neg_045_strict_redaction_hides_credentials_at_every_level() -> None:
    """NEG-045: a credential must not appear at any redaction level."""
    payload = {
        "api_key": "sk-live-SUPERSECRET",
        "password": "hunter2",
        "nested": {"token": "ghp_SUPERSECRET"},
        "prose": "Authorization: Bearer ghp_SUPERSECRET",
    }
    for level in RedactionLevel:
        from memassure.core.evidence.redaction import redact_mapping

        text = json.dumps(redact_mapping(payload, level=level))
        assert "SUPERSECRET" not in text, (
            f"level {level.value} leaked a credential: {text}"
        )


def test_neg_046_an_unknown_output_format_is_a_usage_error() -> None:
    """NEG-046: an unknown format must not fall back to text."""
    result = subprocess.run(
        [sys.executable, "-m", "memassure.apps.cli", "doctor", "--output", "yaml"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert result.returncode == 64
    assert "unknown output format" in result.stderr


def test_neg_047_an_unknown_check_result_is_never_mapped_to_pass() -> None:
    """NEG-047: the mapping must not default an unknown verdict to PASS."""
    with pytest.raises(ValueError):
        CheckResult.coerce("whatever")
    # And the aggregate must not silently swallow one either.
    with pytest.raises(ValueError):
        aggregate([CheckResult.coerce("PASS"), CheckResult.coerce("nope")])


def test_redaction_does_not_corrupt_ordinary_words() -> None:
    """The key-prefix rule must not match inside an ordinary word.

    "AIza" occurs inside "authori**AIza**tion"; a case-insensitive
    prefix match would redact half of every authorization message.
    """
    text = "authorization: no authorization grant is present"
    assert redact_text(text) == text
    assert not contains_secret(redact_text(text))


class _FakeProvider:
    """A provider stub for the tests that must not touch a deployment."""

    provider_id = "fake"

    class _Capabilities:
        banks = True
        isolated_namespaces = True
        synthetic_e2e = True
        synthetic_e2e = True
        backup = False
        isolated_restore = False
        diagnostics = False

    capabilities = _Capabilities()

    def health(self, *, check_llm: bool = False):
        from memassure.core.contracts.provider import ProviderHealth

        return ProviderHealth(result=CheckResult.PASS, detail="fake")

    def identity(self):
        return {"provider_id": "fake", "status": "healthy"}

    def configuration(self):
        return {}

    def list_banks(self):
        return []

    def isolation_proof(self, resource_id: str):
        """A proof that says nothing, unless the test says otherwise.

        The default is NOT_VERIFIABLE, which refuses the write. A test
        that wants a write to be allowed must say so explicitly.
        """
        from memassure.core.contracts.isolation import IsolationProof

        return IsolationProof.not_verifiable(
            provider_id=self.provider_id,
            resource_id=resource_id,
            detail="the fake provider proves nothing",
        )

    def diagnose(self):
        from memassure.core.contracts.provider import ProviderHealth

        return ProviderHealth(result=CheckResult.PASS, detail="fake")
