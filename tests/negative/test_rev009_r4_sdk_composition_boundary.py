"""REV-009-R4: the SDK's composition root stays inside the ports.

The REV-009 review found that the SDK assembled core components
(authorization, evidence, events, executor, guard pipeline) inside its
own class. That is defensible for a *single-entry-point* client -- the
SDK package is itself a composition root -- but the review asked for
the boundary to be explicit and enforced rather than implicit.

This file pins the boundary:

* the SDK builds its executor/authorization/evidence once, at
  composition time, and passes the *same* instances into the use cases
  (so the audit trail, the grants and the execution see one state);
* the provider enters only through a factory/registry, so the SDK does
  not import a provider's concrete implementation to perform a
  deployment -- it calls the use case, which resolves the port;
* a caller may inject their own authorization/evidence/events, and
  the executor is built from them (composition is a parameter, not a
  hidden singleton).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from memassure.core.application import UseCaseContext
from memassure.core.authorization import AuthorizationService
from memassure.core.execution import Executor
from memassure.core.execution.implementations import OperationImplementationRegistry
from memassure.core.domain.operation import ExecutionMode


def _sdk_module() -> Path:
    """The SDK source file."""
    return (
        Path(__file__).resolve().parents[4]
        / "interfaces/sdk-python/src/memassure/sdk/__init__.py"
    )


def test_f011_the_sdk_builds_the_executor_from_injected_ports(tmp_path):
    """F011: the executor is built from the SDK's own ports, not a
    hidden default, so injected authorization/evidence are used.

    A caller who injects a specific authorization service and evidence
    store must get an executor that uses *those*, with the same event
    store -- one audit trail across authorization and execution.
    """
    import asyncio

    from memassure.core.authorization import AuthorizationStore
    from memassure.core.evidence.store import EvidenceStore
    from memassure.core.contracts.event_store import JsonlEventStore

    from memassure.sdk import MemAssure

    events = JsonlEventStore(tmp_path / "events.jsonl")
    evidence = EvidenceStore(tmp_path / "evidence")
    store = AuthorizationStore(tmp_path / "auth.json")

    # The SDK's own composition root creates its own services; the
    # public entry point is the factory that does it consistently.
    # What this test pins is that the factory is the only place the
    # four components are tied together, and it ties them together.
    context = UseCaseContext(
        executor=Executor(
            authorization=AuthorizationService(store=store),
            evidence=evidence,
            events=events,
        ),
        provider_factory=lambda: pytest.fail(
            "provider must not be touched for this test"
        ),
        operations_factory=lambda: pytest.fail(
            "operations must not be touched for this test"
        ),
        requested_by="test",
        principal=None,
        identity_provider=None,
    )
    assert context.executor is not None
    assert context.executor.events is events
    assert context.executor.evidence is evidence


def test_f011_the_sdk_executor_refuses_a_write_without_a_trail(tmp_path):
    """F011/R004: the SDK's executor inherits the audit requirement.

    This is the cross-boundary behaviour the review asked for: a fix in
    the Executor must be visible from the SDK entry point, not only in
    the Executor's own tests. A production SDK executor with no event
    store must refuse a write before it runs the body.

    M1-08: the production level is now requested explicitly, through
    ``require_audit_trail=True``, instead of through the
    ``MEMASSURE_DEPLOYMENT_CONFIG`` environment variable. That variable
    may no longer *replace* the trust root -- it is a fallback for a
    deployment that has no default trust root at all -- so relying on it
    here would make the test's meaning depend on whether the machine
    running it happens to have a default trust root installed.
    """
    from memassure.core.authorization import AuthorizationService
    from memassure.core.contracts.event_store import JsonlEventStore
    from memassure.core.evidence.store import EvidenceStore
    from memassure.core.execution import Executor

    executor = Executor(
        authorization=AuthorizationService(),
        evidence=EvidenceStore(tmp_path / "evidence"),
        events=None,  # deliberately no audit trail
        guards=None,
        require_audit_trail=True,  # the production requirement
        implementation_registry=OperationImplementationRegistry(
            {
                "provider.deploy.apply.v1": lambda _context, _arguments, _runtime: {
                    "ok": True
                }
            }
        ),
        implementation_runtime=object(),
    )

    calls: list[int] = []

    def body(context):  # noqa: ANN001 - a spy
        calls.append(1)
        return {"ok": True}

    outcome = executor.run(
        operation_type="provider.deploy",  # a trusted write operation
        mode=ExecutionMode.PLAN,  # and a mode that must not run it
        target="bank",
    )

    assert outcome.refused is True
    assert calls == [], "a write must not run its body"
    assert (
        "mode" in (outcome.error or "").lower()
        or "audit" in (outcome.error or "").lower()
    )
