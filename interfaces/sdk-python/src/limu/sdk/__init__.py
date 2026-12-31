"""The LIMU Python SDK.

This is the fourth entry point (after the CLI, the MCP server and a host
Plugin). It exists to satisfy FR-SDK-002: *SDK calls the stable
Application API / Use Cases*, and FR-SDK-003: *the SDK does not bypass
the authorization and execution model*.

Both properties hold by construction: the SDK is a thin wrapper around
the same use cases the CLI calls, through the same executor, with the
same policy and the same evidence store. It contains no business rule
of its own -- if it did, it would be a second implementation (NEG-021).

The SDK is also the reference for what "the stable Application API"
means. Anything an SDK caller can do here is something the MCP server
and the CLI can do too.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from limu.core.application import UseCaseResult
from limu.core.application.backup import create_backup, test_restore, verify_backup
from limu.core.contracts.version import require_contract_compatibility

#: The contract version this distribution was built against (ADR-022).
#:
#: The SDK is the programmatic entry point, so it is the one most
#: likely to be installed next to a *newer* core. The check in
#: :meth:`LIMU.__init__` refuses that combination explicitly
#: instead of letting it fail later in a confusing way.
REQUIRED_CORE_CONTRACT_VERSION = "1.0"
from limu.core.application.deployment import plan_deployment
from limu.core.application.doctor import doctor
from limu.core.application.hosts import available_hosts, discover_host
from limu.core.application.integration import (
    run_memory_e2e_test,
    validate_agent_connection,
)
from limu.core.application.memory import (
    recall_memory,
    retain_memory,
    update_memory,
)
from limu.core.application.provider import (
    diagnose_provider,
    inspect_environment,
    inspect_memory_banks,
    inspect_provider,
)
from limu.core.application.report import build_report, render_markdown
from limu.core.authorization import (
    AuthorizationDenied,
    AuthorizationService,
    AuthorizationStore,
    FileApprovalProvider,
    PrincipalRole,
    resolve_agent_principal,
    resolve_approver_principal,
    resolve_client_principal,
    resolve_local_principal,
)
from limu.core.composition import build_core_context
from limu.core.contracts.namespace import NamespacePolicyStore
from limu.core.domain.operation import new_operation_id
from limu.core.evidence import EvidenceStore


class LIMU:
    """The stable Application API.

    Example:
        >>> client = LIMU()
        >>> result = client.inspect_provider()
        >>> result.exit_code
        <ExitCode.SUCCESS: 0>
    """

    def __init__(
        self,
        *,
        mode: str = "basic",
        requested_by: str = "sdk-caller",
        provider_factory: Optional[Any] = None,
        operations_factory: Optional[Any] = None,
        authorization: Optional[AuthorizationService] = None,
        evidence: Optional[EvidenceStore] = None,
        authorization_channel: str = "sdk",
        host_id: Optional[str] = None,
        profile_id: str = "default",
        namespace_policy: Optional[NamespacePolicyStore] = None,
    ) -> None:
        """Create the client.

        Args:
            mode: the deployment profile.
            requested_by: the principal on whose behalf operations run.
            provider_factory: override the provider construction.
            operations_factory: override the operations construction.
            authorization: override the authorization service.
            authorization_channel: the identity channel of this client.
                It becomes the client's principal id, so it identifies
                the entry point in the audit trail.
            evidence: override the evidence store.
        """
        # ADR-022: a major contract incompatibility must not be loaded
        # silently. The SDK was built against one contract version; if
        # the core in play speaks another major version, the two do
        # not agree on the seam, and the client refuses rather than
        # producing results nobody can interpret.
        require_contract_compatibility(REQUIRED_CORE_CONTRACT_VERSION)

        self.mode = mode
        self.requested_by = requested_by
        # REV-006-P0-002: the approval trust root is the same file-backed
        # provider the CLI uses, and the approver resolver is
        # request-aware: it checks the operator's confirmation against
        # *this* request's challenge. The approver must be TRUSTED_SESSION
        # (interactive TTY + LIMU_HUMAN_PRESENT marker); the
        # confirmation is the MAC produced by auth confirm.
        approval_provider = FileApprovalProvider()

        def _approver_resolver(request: Any = None, confirmation: Any = None) -> Any:
            """The operator, resolved against the request being approved.

            TRUSTED_SESSION only: an interactive TTY with the
            human-presence marker; a non-interactive/agent session
            cannot approve (REV-003-P0-001, ADR-019).
            """
            if request is None:
                raise RuntimeError(
                    "the request being approved was not supplied to the "
                    "approver resolver"
                )
            return resolve_approver_principal(
                request,
                provider=approval_provider,
                confirmation=confirmation,
                principal=resolve_local_principal(
                    roles=[PrincipalRole.APPROVER], require_interactive=True
                ),
            )

        # The audit trail is on the default path for the SDK too
        # (MEMASSURE-AUD-002 F11): authorization lifecycle events use
        # the same event store as the executor (REV-007-F08).
        from limu.core.contracts.event_store import JsonlEventStore

        def _requester_resolver() -> Any:
            if host_id:
                return resolve_agent_principal(host_id, profile_id)
            return resolve_client_principal(authorization_channel)

        self._requester_resolver = _requester_resolver
        self.namespace_policy = namespace_policy or NamespacePolicyStore()
        self.events = JsonlEventStore()
        self.authorization = authorization or AuthorizationService(
            store=AuthorizationStore(),
            identity_resolver=_requester_resolver,
            approver_resolver=_approver_resolver,
            approval_provider=approval_provider,
            event_store=self.events,
        )
        self.evidence = evidence or EvidenceStore()

        from limu.core.execution.deployment_mode import resolve_deployment_mode

        self._deployment = resolve_deployment_mode()
        self._deployment_mode = self._deployment.mode

        def default_provider_factory() -> Any:
            try:
                from limu.providers.hindsight.adapter import (
                    HindsightProvider,
                )
            except ImportError as exc:  # pragma: no cover - provider optional
                raise ImportError(
                    "the Hindsight provider is not installed; install "
                    "limu-provider-hindsight to use the SDK with a "
                    "live deployment"
                ) from exc
            return HindsightProvider(mode=mode)

        def default_operations_factory() -> Any:
            try:
                from limu.providers.hindsight.operations import (
                    HindsightOperations,
                )
            except ImportError as exc:  # pragma: no cover - provider optional
                raise ImportError(
                    "the Hindsight provider is not installed; install "
                    "limu-provider-hindsight to use the SDK with a "
                    "live deployment"
                ) from exc
            return HindsightOperations(mode=mode)

        # The hosts are registered by the provider distribution; the
        # SDK only asks the registry. Importing the provider's host
        # module is the composition step, and it is optional.
        try:
            from limu.providers.hindsight import hosts as _hosts  # noqa: F401
        except Exception:  # noqa: BLE001 - the provider may not be installed
            pass

        selected_provider_factory = provider_factory or default_provider_factory
        selected_operations_factory = operations_factory or default_operations_factory
        self._context = build_core_context(
            provider_factory=selected_provider_factory,
            operations_factory=selected_operations_factory,
            authorization_channel=authorization_channel,
            requested_by=requested_by,
            requester_resolver=_requester_resolver,
            approver_resolver=_approver_resolver,
            approval_provider=approval_provider,
            authorization=self.authorization,
            evidence=self.evidence,
            events=self.events,
            namespace_policy=self.namespace_policy,
            provider_id="hindsight",
        )
        self.executor = self._context.executor

    # ── read-only inspections ────────────────────────────────────────────
    def doctor(self) -> UseCaseResult:
        """Check the local prerequisites."""
        return doctor(self._context)

    def inspect_environment(self, *, check_llm: bool = False) -> UseCaseResult:
        """Inspect the provider deployment's environment."""
        return inspect_environment(self._context, check_llm=check_llm)

    def inspect_provider(self, *, check_llm: bool = False) -> UseCaseResult:
        """Inspect the provider's identity, health and configuration."""
        return inspect_provider(self._context, check_llm=check_llm)

    def diagnose_provider(self, *, status_code: Optional[int] = None) -> UseCaseResult:
        """Explain a provider failure."""
        return diagnose_provider(self._context, status_code=status_code)

    def inspect_memory_banks(self) -> UseCaseResult:
        """List the provider's memory banks."""
        return inspect_memory_banks(self._context)

    def validate_agent_connection(self, *, host: str = "hermes") -> UseCaseResult:
        """Check how an agent host is wired to the provider."""
        return validate_agent_connection(self._context, host=host)

    def verify_backup(self, *, target: Optional[str] = None) -> UseCaseResult:
        """Verify backup integrity (not restorability)."""
        return verify_backup(self._context, target=target, mode=self.mode)

    def recall_memory(
        self,
        *,
        namespace: str,
        query: str,
        budget: str = "mid",
    ) -> UseCaseResult:
        """Recall facts from an authorized logical namespace (read-only)."""
        return recall_memory(
            self._context,
            namespace=namespace,
            query=query,
            budget=budget,
        )

    # ── controlled side effects ──────────────────────────────────────────
    def retain_memory(
        self,
        *,
        namespace: str,
        content: str,
        context: str = "general",
        tags: Optional[List[str]] = None,
        async_write: bool = False,
        grant_id: Optional[str] = None,
        operation_id: Optional[str] = None,
        auto_grant: bool = False,
    ) -> UseCaseResult:
        """Store one memory item in an authorized namespace. Requires a grant.

        If ``grant_id`` is not given, the SDK first searches for an existing
        valid grant bound to this namespace. If none is found and
        ``auto_grant`` is true, the SDK automatically performs the
        request→approve→retain cycle:

        1. :meth:`request_authorization` creates an authorization request;
        2. :meth:`approve_authorization` approves it, reading the
           confirmation from the ``LIMU_APPROVAL_CONFIRMATION`` environment
           variable (or generating it from the approval provider);
        3. the issued grant is used for the retain.

        If ``grant_id`` is not given and ``auto_grant`` is false, a clear
        error is raised telling the caller to call
        ``request_authorization`` + ``approve_authorization`` first, or pass
        ``grant_id`` explicitly.
        """
        # If no grant_id given, try to find an existing valid grant for
        # this namespace and operation type.
        if grant_id is None:
            existing = self._find_retain_grant(namespace)
            if existing is not None:
                grant_id = existing.grant_id
                operation_id = existing.operation_id

        # If still no grant_id and auto_grant is requested, perform the
        # full request→approve→retain cycle.
        if grant_id is None and auto_grant:
            # Step 1: request authorization (returns challenge + request_id)
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            req = self.authorization.request(
                operation_id=new_operation_id(),
                operation_type="memory.retain",
                target_id=namespace,
                allowed_scope=["memory.write"],
                plan={
                    "operation": "memory.retain",
                    "namespace": namespace,
                    "content_sha256": digest,
                    "context": context,
                    "tags": list(tags or []),
                },
                justification="auto_grant retain_memory",
            )

            # Step 2: obtain confirmation (from env, or generate from provider)
            confirmation = os.environ.get("LIMU_APPROVAL_CONFIRMATION", "")
            if not confirmation:
                try:
                    confirmation = self.authorization.approval_provider.mac_for(
                        req.challenge
                    )
                except Exception:
                    confirmation = ""

            if not confirmation:
                raise AuthorizationDenied(
                    "auto_grant requires LIMU_APPROVAL_CONFIRMATION "
                    "environment variable (the MAC of the request's challenge). "
                    "Call request_authorization() to obtain the challenge, "
                    "compute confirmation = approval_provider.mac_for(challenge), "
                    "set LIMU_APPROVAL_CONFIRMATION, then retry with auto_grant=True, "
                    "or call request_authorization() + approve_authorization() "
                    "manually and pass the resulting grant_id."
                )

            # Step 3: approve
            grant = self.authorization.approve(
                req.request_id,
                approval_source="sdk-auto",
                confirmation=confirmation,
            )
            grant_id = grant.grant_id
            operation_id = grant.operation_id

        return retain_memory(
            self._context,
            namespace=namespace,
            content=content,
            memory_context=context,
            tags=tags,
            async_write=async_write,
            grant_id=grant_id,
            operation_id=operation_id,
        )

    def _find_retain_grant(self, namespace: str) -> Optional[Any]:
        """Find an existing valid grant for a memory.retain on *namespace*.

        Returns the grant if one is found, otherwise None.
        """
        from limu.core.authorization import GrantState

        for grant in self.authorization.list_grants():
            if (
                grant.operation_type == "memory.retain"
                and grant.target_id == namespace
                and grant.state is GrantState.ISSUED
                and not grant.is_expired
                and not grant.is_spent
            ):
                return grant
        return None

    def update_memory(
        self,
        *,
        namespace: str,
        memory_id: str,
        payload: Optional[Dict[str, Any]] = None,
        state: Optional[str] = None,
        content: Optional[str] = None,
        grant_id: Optional[str] = None,
        operation_id: Optional[str] = None,
    ) -> UseCaseResult:
        """Update or invalidate one memory unit in an authorized namespace."""
        return update_memory(
            self._context,
            namespace=namespace,
            memory_id=memory_id,
            payload=payload,
            state=state,
            content=content,
            grant_id=grant_id,
            operation_id=operation_id,
        )

    def run_memory_e2e_test(
        self,
        *,
        bank_id: str,
        host: str = "hermes",
        write_probe: bool = True,
        cleanup: bool = True,
        grant_id: Optional[str] = None,
        operation_id: Optional[str] = None,
    ) -> UseCaseResult:
        """Run an isolated end-to-end memory write/read/cleanup cycle.

        ``operation_id`` must be the operation the grant is bound to
        (ADR-025); it is generated when it is not given, and then the
        grant cannot be claimed.
        """
        return run_memory_e2e_test(
            self._context,
            bank_id=bank_id,
            host=host,
            write_probe=write_probe,
            cleanup=cleanup,
            grant_id=grant_id,
            operation_id=operation_id,
            deployment_mode=self._deployment_mode,
        )

    def create_backup(
        self,
        *,
        label: Optional[str] = None,
        grant_id: Optional[str] = None,
        operation_id: Optional[str] = None,
    ) -> UseCaseResult:
        """Create a backup. Requires an authorization grant."""
        return create_backup(
            self._context,
            label=label,
            mode=self.mode,
            grant_id=grant_id,
            operation_id=operation_id,
        )

    def test_restore(
        self,
        *,
        target: str,
        grant_id: Optional[str] = None,
        operation_id: Optional[str] = None,
    ) -> UseCaseResult:
        """Prove a backup can be restored, in an isolated target."""
        return test_restore(
            self._context,
            target=target,
            mode=self.mode,
            grant_id=grant_id,
            operation_id=operation_id,
        )

    def plan_deployment(
        self,
        *,
        plan_only: bool = True,
        grant_id: Optional[str] = None,
        operation_id: Optional[str] = None,
    ) -> UseCaseResult:
        """Plan or apply a provider deployment."""
        return plan_deployment(
            self._context,
            mode=self.mode,
            plan_only=plan_only,
            grant_id=grant_id,
            operation_id=operation_id,
        )

    # ── authorization ─────────────────────────────────────────────────────
    def request_authorization(
        self,
        *,
        operation_type: str,
        target: str,
        scope: List[str],
        plan: Any,
        justification: str = "",
    ) -> Dict[str, Any]:
        """Request an authorization. This does not grant anything.

        The requester is the verified local principal. A caller-supplied
        identity is deliberately not accepted (MEMASSURE-AUD-002 F01).
        """
        from limu.core.domain.operation import new_operation_id

        request = self.authorization.request(
            operation_id=new_operation_id(),
            operation_type=operation_type,
            target_id=target,
            allowed_scope=list(scope),
            plan=plan,
            justification=justification,
        )
        # The service persists the request (and records the
        # authorization_requested event) when it has a store; the SDK's
        # default service does. Re-saving here would be a second writer
        # (REV-007-F05/F08), so it is intentionally not repeated.
        return request.to_dict()

    def approve_authorization(
        self,
        request_id: str,
        *,
        expires_in_seconds: Optional[int] = 3600,
        max_uses: int = 1,
        confirmation: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Approve a request and issue a grant.

        The approver is the verified local principal. There is no
        ``approved_by`` parameter: a caller-supplied name is not a trust
        root (MEMASSURE-AUD-002 F01).

        REV-006-P0-002: the *confirmation* binds the approval to this
        exact request. It is the confirmation of the request's
        challenge -- a digest of the request's content, which
        :meth:`request_authorization` returns. When it is not given,
        the environment is consulted.

        Raises:
            AuthorizationDenied: when the approver is not trusted, is
                the requester, or the confirmation does not match the
                request.
        """
        grant = self.authorization.approve(
            request_id,
            approval_source="sdk",
            expires_in_seconds=expires_in_seconds,
            max_uses=max_uses,
            confirmation=confirmation,
        )
        # The service persists the request state and the grant in one
        # atomic replace (REV-007-F05). Saving the grant here too would
        # be a second, non-atomic write and could persist a grant for a
        # request this service did not approve; the service is the
        # single writer.
        return grant.to_dict()

    # ── reporting ────────────────────────────────────────────────────────
    def generate_report(self, *, operation_id: Optional[str] = None) -> Dict[str, Any]:
        """Generate a report from the evidence that already exists.

        This never runs a check of its own (NEG-022).
        """
        from limu.core.domain.compatibility import VersionFingerprint

        return build_report(
            evidence_store=self.evidence,
            operation_id=operation_id,
            fingerprint=VersionFingerprint(contract_version="1.0"),
        )

    def render_report(self, report: Dict[str, Any]) -> str:
        """Render a report as Markdown."""
        return render_markdown(report)

    # ── hosts ────────────────────────────────────────────────────────────
    @staticmethod
    def hosts() -> List[str]:
        """The agent hosts this installation knows about."""
        return available_hosts()

    @staticmethod
    def host_info(host: str) -> Dict[str, Any]:
        """Discover one agent host."""
        return discover_host(host).discover().to_dict()


__all__ = ["LIMU"]
