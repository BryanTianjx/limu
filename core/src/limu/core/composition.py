"""Entry-agnostic Core Composition Root factory (M1-03).

Builds the canonical ``AuthorizationService``, ``EvidenceStore``,
``JsonlEventStore``, ``NamespacePolicyStore``, ``GuardPipeline``,
``Executor``, and ``UseCaseContext`` in a single place so CLI, SDK, MCP,
and future in-process host integrations cannot drift.

Architecture rule: this module belongs to ``core`` and MUST NEVER import
any concrete ``limu.providers.*``, ``limu.apps.*``, ``limu.sdk.*``, or
``limu.mcp.*`` module. Concrete provider/operations factories are injected
by the entry composition root.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from limu.core.application import UseCaseContext
from limu.core.application.implementations import application_implementations
from limu.core.application.runtime import ApplicationRuntime
from limu.core.authorization import (
    AuthorizationService,
    AuthorizationStore,
    FileApprovalProvider,
    PrincipalRole,
    TrustedIdentityProvider,
    resolve_approver_principal,
    resolve_client_principal,
    resolve_local_principal,
)
from limu.core.contracts.event_store import JsonlEventStore
from limu.core.contracts.namespace import NamespacePolicyStore
from limu.core.contracts.version import require_contract_compatibility
from limu.core.evidence import EvidenceStore
from limu.core.execution import Executor, OperationImplementationRegistry
from limu.core.execution.deployment_mode import resolve_deployment_mode
from limu.core.execution.guards import GuardPipeline, build_default_pipeline

REQUIRED_CORE_CONTRACT_VERSION = "1.0"


def build_core_context(
    *,
    provider_factory: Optional[Callable[[], Any]] = None,
    operations_factory: Optional[Callable[[], Any]] = None,
    provider: Optional[Any] = None,
    operations: Optional[Any] = None,
    authorization_channel: str = "core",
    requested_by: str = "local-operator",
    requester_resolver: Optional[Callable[[], Any]] = None,
    approver_resolver: Optional[Callable[..., Any]] = None,
    approval_provider: Optional[FileApprovalProvider] = None,
    authorization: Optional[AuthorizationService] = None,
    authorization_store: Optional[AuthorizationStore] = None,
    evidence: Optional[EvidenceStore] = None,
    events: Optional[JsonlEventStore] = None,
    namespace_policy: Optional[NamespacePolicyStore] = None,
    provider_id: str = "hindsight",
    require_audit_trail: Optional[bool] = None,
    guards: Optional[GuardPipeline] = None,
    executor: Optional[Executor] = None,
) -> UseCaseContext:
    """Assemble collaborators and trusted operation handlers for any entry point."""
    require_contract_compatibility(REQUIRED_CORE_CONTRACT_VERSION)

    deployment = resolve_deployment_mode()
    deployment_mode = deployment.mode

    selected_evidence = evidence or EvidenceStore()
    selected_events = events if events is not None else JsonlEventStore()
    selected_namespace_policy = namespace_policy or NamespacePolicyStore()
    selected_approval = approval_provider or FileApprovalProvider()

    selected_requester = requester_resolver or (
        lambda: resolve_client_principal(authorization_channel)
    )

    def _default_approver(request: Any = None, confirmation: Any = None) -> Any:
        if request is None:
            raise RuntimeError(
                "the request being approved was not supplied to the "
                "approver resolver"
            )
        return resolve_approver_principal(
            request,
            provider=selected_approval,
            confirmation=confirmation,
            principal=resolve_local_principal(
                roles=[PrincipalRole.APPROVER], require_interactive=True
            ),
        )

    selected_auth = authorization or AuthorizationService(
        store=authorization_store or AuthorizationStore(),
        identity_resolver=selected_requester,
        approver_resolver=approver_resolver or _default_approver,
        approval_provider=selected_approval,
        event_store=selected_events,
    )

    selected_provider_factory = provider_factory or (
        (lambda: provider) if provider is not None else None
    )
    selected_operations_factory = operations_factory or (
        (lambda: operations) if operations is not None else None
    )
    if selected_provider_factory is None:
        raise ValueError("build_core_context requires provider or provider_factory")
    if selected_operations_factory is None:
        raise ValueError("build_core_context requires operations or operations_factory")

    runtime = ApplicationRuntime(
        provider_factory=selected_provider_factory,
        operations_factory=selected_operations_factory,
        authorization=selected_auth,
        deployment_mode=deployment_mode,
    )

    implementations = application_implementations()
    selected_guards = guards or build_default_pipeline(
        authorization=selected_auth,
        provider_id=provider_id,
        deployment_mode=deployment_mode,
    )
    selected_executor = executor or Executor(
        authorization=selected_auth,
        evidence=selected_evidence,
        events=selected_events,
        guards=selected_guards,
        require_audit_trail=require_audit_trail,
        implementation_registry=OperationImplementationRegistry(implementations),
        implementation_runtime=runtime,
        namespace_policy=selected_namespace_policy,
    )

    return UseCaseContext(
        executor=selected_executor,
        requested_by=requested_by,
        principal=selected_requester(),
        identity_provider=TrustedIdentityProvider(
            requester_resolver=selected_requester
        ),
        runtime=runtime,
    )


__all__ = ["REQUIRED_CORE_CONTRACT_VERSION", "build_core_context"]
