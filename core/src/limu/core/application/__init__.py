"""Application layer -- the use cases every entry point shares.

SAD-001 §5 puts this layer between the entry points and the domain. It is
the single business kernel: the CLI, the MCP server, the Python SDK and a
host Plugin all call *these* functions, so a rule can only be written
once and cannot drift between entry points (ADR-015, MA-005, NEG-021).

The rules this package enforces:

* every use case runs through :class:`~limu.core.execution.Executor`,
  so the operation context, the authorization gate and the evidence
  record are the same for every entry point;
* every use case returns a :class:`UseCaseResult`, which carries the
  check results and the exit code derivation inputs in one shape;
* no use case imports a provider. The provider is injected.

The use cases are deliberately coarse -- one per capability area, not one
per CLI command. The CLI's job is to parse arguments and render; it has
no business rules of its own (MA-006, NEG-022, NEG-023).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from limu.core.contracts.provider import ProviderPort
from limu.core.domain.check import CheckResult
from limu.core.domain.exit_code import ExitCode, exit_code_from_operation
from limu.core.domain.operation import ExecutionMode

from .contract import REQUIRED_KEYS, assert_same_contract, contract_keys


@dataclass
class UseCaseResult:
    """The shape every use case returns.

    This is the contract that must be identical across entry points
    (NEG-021). The CLI renders it, the MCP server returns it, the SDK
    returns it, and a Plugin gets it -- nobody re-implements it.
    """

    operation_id: str
    operation_type: str
    mode: str
    status: str
    checks: List[Dict[str, Any]] = field(default_factory=list)
    summary: Dict[str, Any] = field(default_factory=dict)
    evidence_ids: List[str] = field(default_factory=list)
    refused: bool = False
    error: str = ""

    @property
    def results(self) -> List[CheckResult]:
        """The check results produced."""
        return [CheckResult.coerce(c["result"]) for c in self.checks if "result" in c]

    @property
    def exit_code(self) -> ExitCode:
        """The exit code this result implies.

        Derived, never asserted. A caller cannot get a zero exit code
        while a check says FAIL.
        """
        if not self.results and self.status not in {"FAILED", "CANCELLED"}:
            # Nothing was checked: that is NOT_CHECKED, not PASS.
            return ExitCode.WARNING
        return exit_code_from_operation(self.status, self.results, refused=self.refused)

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation.

        This is the **one** serialization every entry point uses, so it
        is also the one redaction boundary. The CLI renders it, the MCP
        server returns it, the SDK returns it and a Plugin gets it. A
        credential cannot reach an entry point without passing through
        here, and it cannot pass through here (MEMASSURE-AUD-002 F04:
        "the CLI, the SDK, the MCP server, the logs, the evidence and the
        reports share the same redaction boundary").

        Redaction is strict by default and the credential protection
        within it is unconditional: there is no configuration that
        lets a credential through this method.
        """
        from limu.core.evidence.redaction import (
            RedactionLevel,
            redact_mapping,
        )

        return redact_mapping(
            {
                "schema_version": "1.0",
                "operation_id": self.operation_id,
                "operation_type": self.operation_type,
                "mode": self.mode,
                "status": self.status,
                "checks": list(self.checks),
                "summary": dict(self.summary),
                "evidence_ids": list(self.evidence_ids),
                "refused": self.refused,
                "error": self.error,
                "exit_code": int(self.exit_code),
            },
            level=RedactionLevel.STRICT,
        )


def check(
    name: str, result: CheckResult, detail: str = "", **evidence: Any
) -> Dict[str, Any]:
    """Build one check entry.

    A small helper so that every use case produces checks in the same
    shape.
    """
    entry: Dict[str, Any] = {
        "name": name,
        "result": result.value,
        "detail": detail,
    }
    if evidence:
        entry["evidence"] = evidence
    return entry


class UseCaseContext:
    """The collaborators every use case receives.

    A single object so that the use cases have a stable signature and
    the wiring lives in one place.
    """

    def __init__(
        self,
        *,
        executor: Any,
        provider: Optional[ProviderPort] = None,
        operations: Optional[Any] = None,
        requested_by: str = "local-operator",
        provider_factory: Optional[Any] = None,
        operations_factory: Optional[Any] = None,
        principal: Optional[Any] = None,
        identity_provider: Optional[Any] = None,
        runtime: Optional[Any] = None,
    ) -> None:
        """Create the context.

        Args:
            executor: the :class:`~limu.core.execution.Executor`.
            provider: the provider adapter to use.
            operations: the provider operations Port implementation.
            requested_by: the principal on whose behalf operations run.
            provider_factory: a callable returning a provider, used when
                the provider must be built lazily.
            operations_factory: a callable returning the operations Port,
                used when it must be built lazily.
            principal: the verified principal on whose behalf the
                operation runs. The principal guard checks it.
        """
        self.executor = executor
        self._provider = provider
        self._operations = operations
        self.requested_by = requested_by
        self._provider_factory = provider_factory
        self._operations_factory = operations_factory
        self.principal = principal
        self._identity_provider = identity_provider
        self._runtime = runtime

    def trusted_principal(self) -> Any:
        """Return the requester for the operation.

        When an identity provider is configured the requester is resolved
        by it (the trust root), so a caller-supplied principal cannot
        override it. Without a provider, fall back to the supplied
        principal (backward compatible).
        """
        if self._identity_provider is not None:
            return self._identity_provider.resolve_requester()
        return self.principal

    @property
    def provider(self) -> ProviderPort:
        """The provider adapter.

        Raises:
            RuntimeError: when no provider was configured.
        """
        if self._runtime is not None:
            return self._runtime.provider
        if self._provider is None:
            if self._provider_factory is not None:
                self._provider = self._provider_factory()
            else:
                raise RuntimeError(
                    "no provider adapter is configured for this use case"
                )
        return self._provider

    @property
    def operations(self) -> Any:
        """The provider operations Port.

        Raises:
            RuntimeError: when no operations implementation is
                configured.
        """
        if self._runtime is not None:
            return self._runtime.operations
        if self._operations is None:
            if self._operations_factory is not None:
                self._operations = self._operations_factory()
            else:
                raise RuntimeError(
                    "no provider operations are configured for this use case"
                )
        return self._operations

    def mode_for(
        self, *, side_effecting: bool, plan_only: bool = False
    ) -> ExecutionMode:
        """Pick the execution mode for a use case.

        Read-only use cases use :attr:`ExecutionMode.READ_ONLY`; a plan
        request uses :attr:`ExecutionMode.PLAN`; anything that changes
        something uses :attr:`ExecutionMode.APPLY`.
        """
        if plan_only:
            return ExecutionMode.PLAN
        if side_effecting:
            return ExecutionMode.APPLY
        return ExecutionMode.READ_ONLY


def grant_operation_id(
    context: UseCaseContext, grant_id: Optional[str]
) -> Optional[str]:
    """Return the operation id a grant is bound to, if it can be resolved.

    A grant is bound to the operation id of the authorization request it
    approved (ADR-025). Resolving that id lets a caller that only holds
    the grant id run under the bound operation id; when the grant or its
    binding cannot be resolved, return None so the grant guard refuses.
    """
    if not grant_id:
        return None
    authorization = getattr(context.executor, "authorization", None)
    get_grant = getattr(authorization, "get_grant", None)
    if get_grant is None:
        return None
    grant = get_grant(grant_id)
    return getattr(grant, "operation_id", None) if grant is not None else None


__all__ = [
    "REQUIRED_KEYS",
    "UseCaseResult",
    "UseCaseContext",
    "assert_same_contract",
    "check",
    "contract_keys",
    "grant_operation_id",
]
