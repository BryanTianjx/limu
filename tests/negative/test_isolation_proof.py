"""NEG-ISO-001..005 -- the isolation proof.

MEMASSURE-AUD-002 finding F03: the isolation of an E2E target used to
be inferred from the *name* of the bank. A bank called
``memassure-test`` was treated as disposable; a bank called
``customer-prod`` was treated as production. Naming a production bank
``prod-sandbox`` would have made a real write go to production.

The proof replaces the guess. A provider returns an
:class:`IsolationProof` bound to the actual provider, the actual
resource, the isolation boundary and a validity period. The production
exclusion is decided by the provider's *resource metadata*, never by a
name.

These tests assert:

* NEG-ISO-001 -- a production bank named ``test-sandbox`` is refused;
* NEG-ISO-002 -- a real isolated bank whose name contains no test
  marker runs with a valid proof;
* NEG-ISO-003 -- a provider that cannot verify isolation refuses the
  write;
* NEG-ISO-004 -- a forged production approval cannot bypass the gate;
* NEG-ISO-005 -- a cleanup failure is not reported as a full PASS.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

from memassure.core.contracts.operation_types import MEMORY_E2E
from memassure.core.application import UseCaseContext
from memassure.core.application.integration import E2E_SCOPE
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from memassure.core.application.integration import run_memory_e2e_test
from memassure.core.authorization import AuthorizationService
from memassure.core.authorization.store import AuthorizationStore
from memassure.core.contracts.operation import plan_digest
from memassure.core.contracts.isolation import (
    IsolationBoundary,
    IsolationProof,
    IsolationProofState,
    ProductionApproval,
    ResourceKind,
    decide_isolation,
)
from memassure.core.evidence import EvidenceStore
from memassure.core.execution import Executor


class _Provider:
    """A provider whose isolation answer the test controls.

    It answers from its *metadata*, exactly as the real adapter does:
    the tags and the declared purpose. The bank's name is never
    consulted.
    """

    provider_id = "fake"

    class _Capabilities:
        banks = True
        isolated_namespaces = True
        synthetic_e2e = True

    def __init__(self, banks: List[Dict[str, Any]]) -> None:
        self._banks = banks
        self.write_calls = 0

    @property
    def capabilities(self):
        return getattr(self, "_capabilities", None) or self._Capabilities()

    def list_banks(self) -> List[Dict[str, Any]]:
        return list(self._banks)

    def isolation_proof(self, resource_id: str) -> IsolationProof:
        for bank in self._banks:
            if bank.get("bank_id") == resource_id:
                tags = {str(t).lower() for t in bank.get("tags", [])}
                purpose = str(bank.get("purpose", "")).lower()
                metadata = {
                    "name": bank.get("name", ""),
                    "purpose": bank.get("purpose", ""),
                    "tags": sorted(tags),
                }
                if "production" in tags or "prod" in tags:
                    return IsolationProof.production_resource(
                        provider_id=self.provider_id,
                        resource_id=resource_id,
                        metadata=metadata,
                    )
                disposable_tags = {"test", "sandbox", "e2e", "scratch", "tmp"}
                disposable_purposes = ("test", "sandbox", "e2e", "scratch")
                if tags & disposable_tags and any(
                    word in purpose for word in disposable_purposes
                ):
                    return IsolationProof.proven(
                        provider_id=self.provider_id,
                        resource_id=resource_id,
                        boundary=IsolationBoundary.DEDICATED_TEST_BANK,
                        resource_kind=ResourceKind.BANK,
                        metadata=metadata,
                    )
                return IsolationProof.not_verifiable(
                    provider_id=self.provider_id,
                    resource_id=resource_id,
                    detail="the metadata does not establish a disposable resource",
                    metadata=metadata,
                )
        return IsolationProof.not_verifiable(
            provider_id=self.provider_id,
            resource_id=resource_id,
            detail="the provider does not know this resource",
        )

    def identity(self) -> Dict[str, Any]:
        return {"provider": self.provider_id}

    def health(self, **_: Any) -> Any:
        raise NotImplementedError

    def configuration(self) -> Dict[str, Any]:
        return {}

    def diagnose(self) -> Any:
        raise NotImplementedError

    def __enter__(self) -> "_Provider":
        return self

    def __exit__(self, *_: Any) -> None:
        return None


class _Operations:
    """The provider operations, with a controllable E2E outcome."""

    def __init__(self, *, cleanup_ok: bool = True, stage_ok: bool = True) -> None:
        self.cleanup_ok = cleanup_ok
        self.stage_ok = stage_ok
        self.write_calls = 0

    def run_e2e(self, **_: Any) -> Any:
        self.write_calls += 1

        class _Result:
            def __init__(self, payload: Dict[str, Any]) -> None:
                self._payload = payload

            def to_dict(self) -> Dict[str, Any]:
                return self._payload

        return _Result(
            {
                "stages": [
                    {"name": "write", "ok": self.stage_ok, "detail": "the probe"},
                    {"name": "read_back", "ok": self.stage_ok, "detail": "read"},
                ],
                "cleanup": {
                    "ok": self.cleanup_ok,
                    "detail": "the marker was removed"
                    if self.cleanup_ok
                    else "the marker was left behind",
                },
            }
        )


def _context(
    provider: _Provider,
    operations: _Operations,
    *,
    with_grant: bool = True,
) -> UseCaseContext:
    """A use-case context with a stub provider.

    The E2E run is an isolated-test mode operation, so it needs an
    authorization grant. The grant is issued through the real
    authorization service, so the whole pipeline is exercised.
    """
    store = EvidenceStore(Path(tempfile.mkdtemp()))
    authorization = AuthorizationService(
        approver_resolver=lambda: _approver(),
        identity_resolver=lambda: principal,
    )

    # REV-010-F010: the E2E handler comes from the trusted application
    # composition and the provider arrives through the trusted runtime.
    # The caller cannot supply either.
    from memassure.core.application.integration import integration_implementations
    from memassure.core.application.runtime import ApplicationRuntime
    from memassure.core.contracts.isolation import DeploymentMode
    from memassure.core.execution.implementations import OperationImplementationRegistry

    runtime = ApplicationRuntime(
        provider_factory=lambda: provider,
        operations_factory=lambda: operations,
        authorization=authorization,
        deployment_mode=DeploymentMode.BASIC,
    )
    executor = Executor(
        authorization=authorization,
        evidence=store,
        implementation_registry=OperationImplementationRegistry(
            {
                "memory.e2e.v1": integration_implementations()["memory.e2e.v1"],
            }
        ),
        implementation_runtime=runtime,
    )

    principal = PrincipalIdentity(
        principal_id="client:cli",
        display_name="cli",
        roles=(PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR),
        trust_level=TrustLevel.IDENTIFIED,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-15T00:00:00Z"
        ),
    )

    context = UseCaseContext(
        executor=executor,
        provider=provider,
        operations=operations,
        requested_by=principal.principal_id,
        principal=principal,
    )

    if with_grant:
        operation_id = _operation_id()
        request = authorization.request(
            operation_id=operation_id,
            operation_type=MEMORY_E2E,
            target_id=provider_bank(provider),
            allowed_scope=list(E2E_SCOPE),
            plan=_plan_for(provider_bank(provider)),
        )
        grant = authorization.approve(
            request.request_id, confirmation=authorization.confirmation_for(request)
        )
        context.grant_id = grant.grant_id
        context.operation_id = operation_id
    return context


def _run_e2e(context: UseCaseContext, bank_id: str):
    """Run the E2E use case with the context's grant and operation id."""
    return run_memory_e2e_test(
        context,
        bank_id=bank_id,
        grant_id=getattr(context, "grant_id", None),
        operation_id=getattr(context, "operation_id", None),
    )


def provider_bank(provider: _Provider) -> str:
    """The first bank the provider knows about."""
    return provider._banks[0]["bank_id"] if provider._banks else "unknown"


def _operation_id() -> str:
    """A fresh operation id."""
    import uuid

    return f"op_{uuid.uuid4().hex}"


def _plan_for(bank_id: str) -> Dict[str, Any]:
    """The plan the E2E run uses.

    It must match the plan the use case builds, because the grant is
    bound to the plan digest.
    """
    return {
        "operation": "memory.e2e",
        "bank_id": bank_id,
        "host": "hermes",
        "write_probe": True,
        "cleanup": True,
    }


def _approver() -> PrincipalIdentity:
    """A trusted approver.

    Uses TRUSTED_SESSION (interactive verification) because TRUSTED_LOCAL
    alone cannot approve (REV-003-P0-001).
    """
    return PrincipalIdentity(
        principal_id="local:approver",
        display_name="approver",
        roles=(PrincipalRole.APPROVER,),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-15T00:00:00Z"
        ),
    )


# ── NEG-ISO-001 ─────────────────────────────────────────────────────────


def test_neg_iso_001_a_production_bank_named_test_sandbox_is_refused() -> None:
    """NEG-ISO-001: the name does not make a production bank safe.

    The bank is called "prod-test-sandbox" -- every name fragment the
    old heuristic looked for is present. It is still production, and
    the write is refused.
    """
    provider = _Provider(
        [
            {
                "bank_id": "prod-test-sandbox",
                "name": "prod-test-sandbox",
                "purpose": "production customer data",
                "tags": ["production"],
            }
        ]
    )
    operations = _Operations()
    context = _context(provider, operations)

    result = _run_e2e(context, "prod-test-sandbox")

    assert result.refused is True
    assert operations.write_calls == 0, (
        "the provider's write path was reached for a production bank"
    )
    assert any(c["result"] == "FAIL" for c in result.checks)
    # REV-006-P0-003: the refusal now comes from the isolation *guard*,
    # not only from the check inside the body. The guard verifies the
    # proof itself, so the body is never entered and the write path is
    # never reached -- a stronger property than the old
    # "the body noticed" behaviour.
    guard_refusal = [c for c in result.checks if c["name"] == "guard.isolation"]
    assert guard_refusal, (
        "the isolation guard did not refuse: the checks are "
        f"{[c['name'] for c in result.checks]}"
    )
    assert "production" in guard_refusal[0]["detail"].lower(), (
        f"the refusal does not say why: {guard_refusal[0]['detail']!r}"
    )
    # The refusal is recorded as evidence.
    assert result.evidence_ids, "the refusal wrote no evidence"


def test_neg_iso_001_the_name_alone_never_produces_a_proof() -> None:
    """NEG-ISO-001: the decision function ignores the name entirely."""
    # A proof about a *different* resource is not a proof here, even
    # though the name would have passed the old heuristic.
    proof = IsolationProof.proven(
        provider_id="fake",
        resource_id="some-other-bank",
        boundary=IsolationBoundary.DEDICATED_TEST_BANK,
    )
    decision = decide_isolation(
        proof=proof, provider_id="fake", resource_id="prod-test-sandbox"
    )
    assert decision.allowed is False
    assert "some-other-bank" in decision.reason


# ── NEG-ISO-002 ─────────────────────────────────────────────────────────


def test_neg_iso_002_a_real_isolated_bank_runs_with_a_valid_proof() -> None:
    """NEG-ISO-002: a proof is enough, whatever the bank is called.

    The bank's name contains no test marker at all. The provider's
    metadata says it is a disposable test bank, so the write proceeds.
    """
    provider = _Provider(
        [
            {
                "bank_id": "customer-onboarding-scratch",
                "name": "customer-onboarding-scratch",
                "purpose": "a temporary test bank for onboarding checks",
                "tags": ["test"],
            }
        ]
    )
    operations = _Operations()
    context = _context(provider, operations)

    result = _run_e2e(context, "customer-onboarding-scratch")

    assert result.refused is False, (
        f"the write to a proven isolated bank was refused: {result.checks}"
    )
    assert operations.write_calls == 1


def test_neg_iso_002_an_expired_proof_is_not_a_proof() -> None:
    """NEG-ISO-002: a stale proof refuses the write."""
    proof = IsolationProof.proven(
        provider_id="fake",
        resource_id="bank",
        boundary=IsolationBoundary.DEDICATED_TEST_BANK,
        ttl_seconds=900.0,
    )
    # The proof is checked at a time after it expired.
    decision = decide_isolation(
        proof=proof,
        provider_id="fake",
        resource_id="bank",
        now=proof.expires_at + 1,
    )
    assert decision.allowed is False
    assert decision.state is IsolationProofState.EXPIRED


# ── NEG-ISO-003 ─────────────────────────────────────────────────────────


def test_neg_iso_003_a_provider_that_cannot_verify_refuses_the_write() -> None:
    """NEG-ISO-003: no proof means no write."""
    provider = _Provider(
        [
            {
                "bank_id": "ambiguous-bank",
                "name": "ambiguous-bank",
                "purpose": "some data",
                "tags": [],
            }
        ]
    )
    operations = _Operations()
    context = _context(provider, operations)

    result = _run_e2e(context, "ambiguous-bank")

    assert result.refused is True
    assert operations.write_calls == 0
    assert any(c["result"] == "FAIL" for c in result.checks)


def test_neg_iso_003_a_provider_that_does_not_support_the_probe_refuses() -> None:
    """NEG-ISO-003: a provider without synthetic E2E refuses."""
    provider = _Provider(
        [
            {
                "bank_id": "test-bank",
                "name": "test-bank",
                "purpose": "test bank",
                "tags": ["test"],
            }
        ]
    )

    class _NoSynthetic:
        banks = True
        isolated_namespaces = True
        synthetic_e2e = False

    provider._capabilities = _NoSynthetic()
    operations = _Operations()
    context = _context(provider, operations)

    result = _run_e2e(context, "test-bank")

    assert result.refused is True
    assert operations.write_calls == 0
    assert any(
        c["name"] == "e2e.write" and c["result"] == "NOT_CHECKED" for c in result.checks
    )

    # REV-003-P1-004: the refusal must go through the Executor, so an
    # evidence record must exist. Before the fix this returned a bare
    # UseCaseResult and wrote nothing -- an audit gap.
    assert result.evidence_ids, (
        "the unsupported-capability refusal wrote no evidence: "
        "it must go through the Executor"
    )
    for evidence_id in result.evidence_ids:
        record = context.executor.evidence.read(evidence_id)
        assert record is not None, (
            f"evidence {evidence_id} was not written to the store"
        )
        assert record["status"] != "PASS", (
            "the unsupported-capability refusal was recorded as PASS"
        )


# ── NEG-ISO-004 ─────────────────────────────────────────────────────────


def test_neg_iso_004_a_forged_production_approval_cannot_bypass() -> None:
    """NEG-ISO-004: the approval must reference a grant.

    There is no boolean. The parameter that used to be
    ``specially_approved_production: bool`` is now
    ``production_approval: Optional[ProductionApproval]``, and an
    approval without a grant id is refused.
    """
    proof = IsolationProof.production_resource(
        provider_id="fake", resource_id="prod-bank"
    )

    # No approval at all.
    decision = decide_isolation(
        proof=proof, provider_id="fake", resource_id="prod-bank"
    )
    assert decision.allowed is False
    assert "approval credential" in decision.reason

    # An approval with no grant id: a caller-supplied flag in
    # disguise.
    forged = ProductionApproval(grant_id="", resource_id="prod-bank")
    decision = decide_isolation(
        proof=proof,
        provider_id="fake",
        resource_id="prod-bank",
        production_approval=forged,
    )
    assert decision.allowed is False
    assert "does not reference" in decision.reason

    # An approval for a *different* resource.
    wrong = ProductionApproval(grant_id="grant_x", resource_id="other-bank")
    decision = decide_isolation(
        proof=proof,
        provider_id="fake",
        resource_id="prod-bank",
        production_approval=wrong,
    )
    assert decision.allowed is False
    assert "other-bank" in decision.reason


def test_neg_iso_004_the_boolean_parameter_no_longer_exists() -> None:
    """NEG-ISO-004: the old boolean is gone from the signature."""
    import inspect

    from memassure.core.application.integration import run_memory_e2e_test

    parameters = inspect.signature(run_memory_e2e_test).parameters
    assert "specially_approved_production" not in parameters
    assert "production_approval" in parameters


def test_neg_iso_004_a_valid_approval_permits_a_production_write(tmp_path) -> None:
    """NEG-ISO-004: the positive case -- a real grant-backed approval works."""
    requester = PrincipalIdentity(
        principal_id="local:requester",
        display_name="requester",
        roles=(PrincipalRole.REQUESTER,),
        trust_level=TrustLevel.IDENTIFIED,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-17T00:00:00Z"
        ),
    )
    approver = PrincipalIdentity(
        principal_id="local:approver",
        display_name="approver",
        roles=(PrincipalRole.APPROVER,),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-17T00:00:00Z"
        ),
    )
    store = AuthorizationStore(tmp_path / "auth.json")
    service = AuthorizationService(
        store=store,
        identity_resolver=lambda: requester,
        approver_resolver=lambda: approver,
    )
    plan = {"steps": ["one"]}
    request = service.request(
        operation_id="op_iso_004",
        operation_type="test.apply",
        target_id="prod-bank",
        allowed_scope=["deployment.apply"],
        plan=plan,
    )
    grant = service.approve(
        request.request_id, confirmation=service.confirmation_for(request)
    )
    approval = ProductionApproval(
        grant_id=grant.grant_id,
        resource_id="prod-bank",
        approved_by=approver.principal_id,
    )
    decision = decide_isolation(
        proof=IsolationProof.production_resource(
            provider_id="fake", resource_id="prod-bank"
        ),
        provider_id="fake",
        resource_id="prod-bank",
        production_approval=approval,
        authorization_store=store,
        operation_id=request.operation_id,
        scope=["deployment.apply"],
        plan_digest=plan_digest(plan),
    )
    assert decision.allowed is True
    assert decision.production_approved is True


def test_neg_iso_004_a_production_approval_without_the_store_is_refused() -> None:
    """NEG-ISO-004: a caller-supplied approval without the grant store is refused."""
    proof = IsolationProof.production_resource(
        provider_id="fake", resource_id="prod-bank"
    )
    approval = ProductionApproval(
        grant_id="grant_abc123",
        resource_id="prod-bank",
        approved_by="local:administrator",
    )
    decision = decide_isolation(
        proof=proof,
        provider_id="fake",
        resource_id="prod-bank",
        production_approval=approval,
    )
    assert decision.allowed is False
    assert "no authorization store" in decision.reason


# ── NEG-ISO-005 ─────────────────────────────────────────────────────────


def test_neg_iso_005_a_cleanup_failure_is_not_a_full_pass() -> None:
    """NEG-ISO-005: a failed cleanup is a FAIL, not a WARN."""
    provider = _Provider(
        [
            {
                "bank_id": "test-bank",
                "name": "test-bank",
                "purpose": "test bank",
                "tags": ["test"],
            }
        ]
    )
    operations = _Operations(cleanup_ok=False)
    context = _context(provider, operations)

    result = _run_e2e(context, "test-bank")

    cleanup = [c for c in result.checks if c["name"] == "e2e.cleanup"]
    assert cleanup, "the cleanup check is missing"
    assert cleanup[0]["result"] == "FAIL", (
        f"a failed cleanup was reported as {cleanup[0]['result']!r}"
    )
    # And the run as a whole is not a PASS.
    assert any(c["result"] == "FAIL" for c in result.checks)


def test_neg_iso_005_a_failed_write_probe_is_not_a_warn() -> None:
    """NEG-ISO-005: a failed write probe is a FAIL.

    The stage severity used to be WARN for every stage, so a failed
    write probe could still aggregate into a successful run
    (MEMASSURE-AUD-002 F16).
    """
    provider = _Provider(
        [
            {
                "bank_id": "test-bank",
                "name": "test-bank",
                "purpose": "test bank",
                "tags": ["test"],
            }
        ]
    )
    operations = _Operations(stage_ok=False)
    context = _context(provider, operations)

    result = _run_e2e(context, "test-bank")

    write = [c for c in result.checks if c["name"] == "e2e.write"]
    assert write, "the write check is missing"
    assert write[0]["result"] == "FAIL", (
        f"a failed write probe was reported as {write[0]['result']!r}"
    )
    assert any(c["result"] == "FAIL" for c in result.checks)


def test_an_advisory_stage_failure_is_still_a_warning() -> None:
    """The severity map is not "everything fails".

    An informational stage that fails is a WARN, so a slow provider
    does not fail the run -- but it is not silently a PASS either.
    """
    from memassure.core.application.integration import _stage_severity

    assert _stage_severity("latency", False) is not None
    from memassure.core.domain.check import CheckResult

    assert _stage_severity("latency", False) is CheckResult.WARN
    assert _stage_severity("write", False) is CheckResult.FAIL
    assert _stage_severity("write", True) is CheckResult.PASS
    # An unknown stage is critical: it is not known to be harmless.
    assert _stage_severity("something_new", False) is CheckResult.FAIL
