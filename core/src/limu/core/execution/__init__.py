"""Execution runtime -- preflight, plan, run, verify, record.

SAD-001 §4 L4 names the stages: Preflight, Plan, Authorization
Enforcement, Execution, Verification, Event Recording, Secret Access,
Process Management.

This module implements the *orchestration* of those stages. It is where
the cross-cutting rules are applied in one place, so that every entry
point gets the same sequence:

1. preflight -- can this operation run at all here?
2. plan -- compute what would change; produce a plan and its digest.
3. authorize -- if the mode has side effects, validate the grant.
4. execute -- run the body.
5. verify -- turn the body's outcome into check results.
6. record -- write the event and the evidence.

The body is a callable the caller supplies. This module never imports a
provider or a host: it only knows about the operation model, the
authorization service, the policy and the evidence store.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional

from limu.core.authorization import AuthorizationDenied
from limu.core.authorization.identity import PrincipalIdentity
from limu.core.contracts.authorization import AuthorizationPort
from limu.core.contracts.mode_contract import (
    ModeContractViolation,
    SideEffect,
    assert_body_is_plannable,
    contract_for,
)
from limu.core.contracts.operation import plan_digest
from limu.core.contracts.namespace import NamespacePolicyStore
from limu.core.contracts.operation_types import (
    MEMORY_RECALL,
    MEMORY_RETAIN,
    MEMORY_UPDATE,
)
from limu.core.contracts.policy import PolicyPort
from limu.core.contracts.store import EventStorePort
from limu.core.policy import ExecutionPolicy, PolicyError
from limu.core.contracts.evidence import EvidencePort
from limu.core.domain.check import CheckResult
from limu.core.domain.operation import ExecutionMode, OperationContext
from limu.core.execution.guards import (
    _REQUIRED_GUARDS_CANONICAL,
    DeploymentMode,
    GuardContext,
    GuardPipeline,
    GuardResult,
    GuardVerdict,
    build_default_pipeline,
    namespace_guard,
)
from limu.core.execution.deployment_mode import (
    DeploymentModeSource,
    resolve_deployment_mode,
)
from limu.core.execution.operations import default_operation_registry
from limu.core.execution.implementations import OperationImplementationRegistry


@dataclass
class ExecutionOutcome:
    """The result of running one operation."""

    context: OperationContext
    result: Dict[str, Any] = field(default_factory=dict)
    checks: List[Dict[str, Any]] = field(default_factory=list)
    evidence_ids: List[str] = field(default_factory=list)
    refused: bool = False
    error: str = ""

    @property
    def results(self) -> List[CheckResult]:
        """The check results produced by the operation."""
        return [
            CheckResult.coerce(c.get("result")) for c in self.checks if "result" in c
        ]

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "operation": self.context.to_dict(),
            "result": dict(self.result),
            "checks": list(self.checks),
            "evidence_ids": list(self.evidence_ids),
            "refused": self.refused,
            "error": self.error,
        }


def _default_guards(authorization: AuthorizationPort) -> Dict[str, Any]:
    """The guards the executor uses when none are injected.

    The isolation guard is present but *conditional*: it requires the
    isolation proof only when the operation supplies one or when the
    mode is an isolated test. An operation that does not act on an
    isolated target has no proof to check, and refusing every ordinary
    operation would be wrong.

    The deployment mode comes from the same trusted source the
    Executor uses -- the host-owned deployment configuration, resolved
    by :func:`resolve_deployment_mode` -- so this helper can never hand
    back a pipeline that is weaker than the deployment's own level
    (REV-008-F03). The environment is not a trust root
    (REV-010-F017), so it is not consulted here.
    """
    from limu.core.execution.deployment_mode import resolve_deployment_mode
    from limu.core.execution.guards import (
        build_default_pipeline,
    )

    pipeline = build_default_pipeline(
        authorization=authorization,
        require_isolated=False,
        deployment_mode=resolve_deployment_mode().mode,
    )
    return dict(pipeline.guards)


class Executor:
    """Runs operations under the shared policy, authorization and evidence rules."""

    def __init__(
        self,
        *,
        authorization: AuthorizationPort,
        evidence: EvidencePort,
        policy: Optional[PolicyPort] = None,
        events: Optional[EventStorePort] = None,
        guards: Optional[GuardPipeline] = None,
        require_audit_trail: Optional[bool] = None,
        implementation_registry: Optional[OperationImplementationRegistry] = None,
        implementation_runtime: Optional[Any] = None,
        replay_cache: Optional[Any] = None,
        namespace_policy: Optional[NamespacePolicyStore] = None,
    ) -> None:
        """Create the executor.

        Args:
            authorization: the authorization port. The concrete service
                satisfies it structurally; a test may inject a stub.
            evidence: the evidence port.
            policy: the policy port.
            events: the optional event store port.
            guards: the Guard Pipeline. When it is not given, the
                default pipeline is built over *authorization*, so the
                executor always has one and the body can never run
                without it (MEMASSURE-AUD-002 F05).
            require_audit_trail: whether a side-effecting operation
                must have an event store. REV-009-F004: an operation
                that changes something and leaves no audit trail is the
                gap the trail exists to close.
                The default follows the *deployment mode*: a production
                executor always requires one and refuses a write
                without it. A basic (development) executor does not
                require one, because requiring it there would break
                the read-only and unit-test paths that legitimately run
                without an audit log -- and it would make the rule
                unenforceable in the one place it matters least.

                Passing it explicitly overrides the default in either
                direction, so a deployment can opt into the stricter
                rule in basic mode.
            replay_cache: the :class:`ProofReplayCache` that records
                the spent isolation proof ids, so a signed proof
                authorises one write and cannot be replayed
                (REV-008-F07). ``None`` uses the default user-scope
                cache; a deployment with its own state directory can
                supply its own.
        """
        self.authorization = authorization
        self.evidence = evidence
        self.policy = policy or ExecutionPolicy()
        self.events = events
        #
        # F03 (REV-008): the deployment mode comes from a trusted
        # composition root (the environment), never from caller-supplied
        # metadata or a caller-supplied pipeline. It is resolved *once*
        # here, and every path below is checked against it: a pipeline
        # built for a lower level than this one is refused.
        #
        # A production deployment therefore cannot be given a BASIC
        # pipeline -- neither through the default construction nor by
        # injecting one explicitly (REV-008-F03).
        #
        # REV-009-F002: the mode now comes from the *deployment trust
        # root* -- a protected configuration file -- and not from the
        # process environment alone. The environment can raise the
        # level but never lower it, so an agent that can set
        # ``LIMU_DEPLOYMENT_MODE=basic`` for a child process cannot
        # weaken a deployment the trusted root declared production.
        #
        # M1-08: the environment could also name *where* the trust root
        # lives (``LIMU_DEPLOYMENT_CONFIG``), which replaced it
        # rather than lowering the level -- the same effect by a
        # different route. That variable is now a fallback, consulted
        # only when the default trust root does not exist.
        self._deployment = resolve_deployment_mode()
        self._deployment_mode = self._deployment.mode
        if self._deployment_mode is DeploymentMode.PRODUCTION:
            if self._deployment.source is not DeploymentModeSource.TRUSTED_CONFIG:
                raise ValueError(
                    "production deployment requires a host-owned trusted "
                    "deployment configuration; environment-only production "
                    "mode is not a trust root (REV-010-F017)"
                )
            if not bool(
                getattr(self.evidence, "has_protected_authenticity_key", False)
            ):
                raise ValueError(
                    "production deployment requires an EvidenceStore with "
                    "a host-protected evidence MAC key (REV-010-F016)"
                )
            if self.events is None:
                raise ValueError(
                    "production deployment requires an authenticated event "
                    "store with a checkpoint anchor key (REV-010-F016)"
                )
            if not bool(getattr(self.events, "has_authenticated_checkpoint", False)):
                raise ValueError(
                    "production deployment requires an event checkpoint "
                    "anchor MAC key stored outside the service UID write "
                    "boundary (REV-010-F016)"
                )
        # REV-009-F004: the audit-trail requirement is a property of
        # the deployment, resolved once here rather than discovered at
        # run time. A production executor refuses a side-effecting
        # operation without an event store.
        # Production auditability is a non-overridable deployment
        # invariant. The constructor flag may strengthen BASIC mode, but
        # must never disable the production requirement (REV-010-F011).
        self._require_audit_trail = (
            self._deployment_mode is DeploymentMode.PRODUCTION
            or bool(require_audit_trail)
        )
        # F01: only the canonical pipeline built for this authorization
        # may execute. An injected pipeline with the same guard names
        # but different implementations, or a reordered one, is refused.
        if guards is None:
            # Same option set as the historical default: the isolation
            # guard is present but conditional (require_isolated=False),
            # so ordinary operations without a proof still run.
            self.guards = build_default_pipeline(
                authorization=authorization,
                require_isolated=False,
                deployment_mode=self._deployment_mode,
                replay_cache=replay_cache,
            )
        else:
            self.guards = self._trusted_pipeline(guards, authorization=authorization)
        # F02: the grant requirement comes from the trusted operation
        # registry and the mode, never from the injectable policy.
        self._operations = default_operation_registry()
        if implementation_registry is not None and not isinstance(
            implementation_registry, OperationImplementationRegistry
        ):
            raise TypeError(
                "implementation_registry must be a trusted "
                "OperationImplementationRegistry (REV-010-F010)"
            )
        # The registry snapshots its handler mapping at construction time.
        # It is injected only by the trusted composition root; run() never
        # accepts an implementation or a handler from the caller.
        self._implementation_registry = implementation_registry
        self._implementation_runtime = implementation_runtime
        self._namespace_policy = namespace_policy or NamespacePolicyStore()
        if implementation_registry is not None and implementation_runtime is None:
            raise ValueError(
                "a trusted implementation runtime is required when the "
                "implementation registry is enabled (REV-010-F010)"
            )

    def _trusted_pipeline(
        self, candidate: GuardPipeline, authorization
    ) -> GuardPipeline:
        """Return *candidate* only if it is a canonical pipeline.

        The check is membership in the per-authorization canonical set
        built by :func:`build_default_pipeline`, not guard names: a
        look-alike that returns ALLOW under the same names is a different
        object, and a pipeline built for a different authorization is
        refused. Build options (allowed targets, isolation requirement,
        provider) do not make a pipeline untrusted -- they configure the
        canonical guards rather than replace them.

        The pipeline must also enforce at least the Executor's own
        deployment level. A BASIC pipeline does not enforce the
        production constraints -- a proof key is mandatory, unsigned
        proofs are refused, only trusted issuers are accepted -- so
        injecting one into a production Executor would silently drop
        those constraints (REV-008-F03).

        Raises:
            ValueError: when the pipeline is not canonical, or when it
                was built for a lower deployment level than this
                Executor requires.
        """
        from limu.core.execution.guards import (
            deployment_mode_at_least,
            is_canonical_pipeline,
        )

        if not is_canonical_pipeline(authorization, candidate):
            raise ValueError(
                "refusing an untrusted GuardPipeline: build it with "
                "build_default_pipeline(authorization)"
            )
        candidate_mode = getattr(candidate, "deployment_mode", None)
        if candidate_mode is None:
            raise ValueError(
                "refusing a GuardPipeline that does not declare its "
                "deployment mode; build it with build_default_pipeline()"
            )
        if not deployment_mode_at_least(candidate_mode, self._deployment_mode):
            raise ValueError(
                f"refusing a GuardPipeline built for deployment mode "
                f"{candidate_mode.value!r} in a "
                f"{self._deployment_mode.value!r} deployment: the pipeline "
                f"does not enforce this deployment's security constraints "
                f"(REV-008-F03)"
            )
        return candidate

    def _requires_grant(self, mode: ExecutionMode, operation_type: str) -> bool:
        """Whether *operation_type* in *mode* needs a grant.

        F02: APPLY/ISOLATED_TEST always need a grant; the injectable
        policy is never consulted for this decision.

        REV-009-F001: the grant requirement is now derived from the
        *mode contract* and the *declared side effect* of the
        operation type, so it cannot be talked out of. An operation
        whose declared side effect is ``WRITE`` needs a grant in every
        mode, including ``READ_ONLY`` and ``PLAN``: the grant is what
        authorises the write, not the mode the caller labelled it
        with.
        """
        contract = contract_for(mode)
        if contract.requires_grant:
            return True
        declared = self._operations.side_effect(operation_type)
        if declared is SideEffect.WRITE:
            # A write operation always needs a grant. The mode may not
            # lower that.
            return True
        return False

    def _mode_contract_violation(
        self,
        *,
        mode: ExecutionMode,
        operation_type: str,
        subject: Optional[str],
    ) -> Optional[ExecutionOutcome]:
        """Check the mode contract before anything runs.

        REV-009-F001: the operation type's *declared* side effect (from
        the trusted registry) must be permitted by the contract of the
        mode. A write operation cannot run in ``READ_ONLY`` or
        ``PLAN``, and a non-pure operation cannot run in ``PLAN``.

        The declaration lives in trusted code, so the caller cannot
        declare ``memory.deploy`` to be pure and slip a write through
        a PLAN.

        Returns an ``ExecutionOutcome`` refusal when the pair violates
        the contract, or ``None`` when it is permitted.
        """
        contract = contract_for(mode)
        declared = self._operations.side_effect(operation_type)
        if contract.permits(declared):
            return None

        reason = (
            f"the operation {operation_type!r} declares the side effect "
            f"{declared.value!r}, which the {mode.value!r} mode does not "
            f"permit (permitted: "
            + ", ".join(sorted(e.value for e in contract.permitted_side_effects))
            + "); refusing to run the body (REV-009-F001)"
        )
        context = OperationContext(
            operation_type=operation_type,
            mode=mode,
            target=subject or "",
            requested_by="unknown",
        )
        context.mark_failed(result_ref="mode-contract")
        self._record_event(context, "mode_contract_violation", {"reason": reason})
        ev = self.evidence.build(
            operation_id=context.operation_id,
            evidence_type="authorization",
            subject=subject or "",
            status=CheckResult.FAIL,
            payload={
                "reason": reason,
                "operation_type": operation_type,
                "mode": mode.value,
                "declared_side_effect": declared.value,
            },
        )
        self.evidence.write(ev)
        # REV-009-F007: the refusal event carries the evidence id and
        # its record hash, so the chain binds the operation to the
        # evidence content -- an evidence record that is swapped or
        # edited afterwards breaks the event that referenced it.
        context.add_evidence(ev.evidence_id)
        evidence_hashes = self._evidence_hashes(context)
        self._record_event(
            context,
            "mode_contract_violation",
            {
                "reason": reason,
                "evidence_ids": list(context.evidence_refs),
                "evidence_hashes": evidence_hashes,
            },
        )
        return ExecutionOutcome(
            context=context,
            refused=True,
            error=reason,
            checks=[
                {
                    "name": "mode.contract",
                    "result": CheckResult.FAIL.value,
                    "detail": reason,
                }
            ],
            evidence_ids=list(context.evidence_refs),
        )

    def run(
        self,
        *,
        operation_type: str,
        mode: ExecutionMode,
        target: str,
        implementation_args: Optional[Mapping[str, Any]] = None,
        requested_by: str = "unknown",
        plan: Optional[Any] = None,
        scope: Optional[List[str]] = None,
        grant_id: Optional[str] = None,
        preconditions: Optional[List[str]] = None,
        evidence_type: str = "execution",
        subject: Optional[str] = None,
        principal: Optional[PrincipalIdentity] = None,
        principal_provider: Optional[Any] = None,
        metadata: Optional[Dict[str, Any]] = None,
        operation_id: Optional[str] = None,
    ) -> ExecutionOutcome:
        """Run one operation end to end.

        Args:
            operation_type: what kind of operation this is.
            mode: the execution mode.
            target: what the operation acts on.
            requested_by: the principal asking for it.
            plan: the plan this operation would execute; bound into the
                authorization check.
            scope: the capabilities this operation needs.
            grant_id: the authorization grant to use, if any.
            preconditions: human-readable preconditions for the record.
            evidence_type: the evidence class to file under.
            subject: the evidence subject; defaults to *target*.
            principal: the verified principal asking for the operation.
                The principal guard checks it.
            metadata: extra facts the guards may need -- the isolation
                proof in particular.
            operation_id: the operation id to use. It is generated when
                it is not given. A caller that has already issued an
                authorization request must pass the *same* id, because
                the grant is bound to it (ADR-025).

        Returns:
            The outcome. A refusal is returned, not raised, so that the
            caller can render it as evidence and exit with the REFUSED
            code rather than crashing.
        """
        # F010: every operation resolves to an immutable implementation identity
        # and a handler supplied by the trusted composition root. There is no
        # caller-provided callable path and no unregistered-operation fallback.
        if self._implementation_registry is None:
            raise LookupError(
                "no trusted operation implementation registry is configured "
                "(REV-010-F010)"
            )
        implementation_id = self._operations.implementation_id(operation_type)
        implementation_handler = self._implementation_registry.resolve(
            implementation_id
        )

        context = OperationContext(
            operation_type=operation_type,
            mode=mode,
            target=target,
            requested_by=requested_by,
            preconditions=list(preconditions or []),
            # Only pass the id when the caller supplied one: passing
            # None would override the context's own generated id with
            # None.
            **({"operation_id": operation_id} if operation_id else {}),
        )

        # ── 1. preflight ──────────────────────────────────────────────
        try:
            self.policy.validate_mode(mode)
        except PolicyError as exc:
            context.mark_failed(result_ref="preflight")
            self._record_event(context, "preflight_blocked", {"reason": str(exc)})
            return ExecutionOutcome(
                context=context,
                refused=True,
                error=str(exc),
                checks=[
                    {
                        "name": "preflight",
                        "result": CheckResult.FAIL.value,
                        "detail": str(exc),
                    }
                ],
            )

        # ── 2. plan ───────────────────────────────────────────────────
        #
        # REV-009-F001: the mode contract is checked *before* the plan
        # digest is computed and long before the body runs. A body
        # whose declared side effect the mode does not permit never
        # executes -- the refusal is written as evidence, so the gap is
        # auditable rather than silent.
        contract_refusal = self._mode_contract_violation(
            mode=mode,
            operation_type=operation_type,
            subject=subject or target,
        )
        if contract_refusal is not None:
            return contract_refusal

        # REV-009-F004: a side-effecting operation must have an audit
        # trail. The event store is optional for a read-only or plan
        # operation -- those change nothing -- but an operation that
        # writes without one leaves no record that it wrote. The
        # refusal happens *before* the body runs, so nothing is
        # changed and then forgotten.
        if (
            self.events is None
            and self._require_audit_trail
            and contract_for(mode).permits(SideEffect.WRITE)
        ):
            reason = (
                "this executor has no event store, so a side-effecting "
                "operation would leave no audit trail; refusing to run the "
                "body (REV-009-F004). Inject an EventStorePort on the "
                "production composition root."
            )
            context.mark_failed(result_ref="audit-trail")
            ev = self.evidence.build(
                operation_id=context.operation_id,
                evidence_type="authorization",
                subject=subject or target,
                status=CheckResult.FAIL,
                payload={
                    "reason": reason,
                    "operation_type": operation_type,
                    "mode": mode.value,
                },
            )
            path = self.evidence.write(ev)
            context.add_evidence(ev.evidence_id)
            return ExecutionOutcome(
                context=context,
                refused=True,
                error=reason,
                checks=[
                    {
                        "name": "audit.trail",
                        "result": CheckResult.FAIL.value,
                        "detail": reason,
                    }
                ],
                evidence_ids=list(context.evidence_refs),
            )

        effective_plan = (
            plan
            if plan is not None
            else {"operation": operation_type, "target": target}
        )
        digest = plan_digest(effective_plan)
        context.plan_digest = digest
        if mode is ExecutionMode.PLAN:
            context.mark_planned()
            self._record_event(context, "planned", {"plan_digest": digest})

        resolved_principal = (
            principal_provider.resolve_requester()
            if principal_provider is not None
            else principal
        )
        caller_metadata = dict(metadata or {})
        if (
            operation_type in {MEMORY_RECALL, MEMORY_RETAIN, MEMORY_UPDATE}
            or "namespace" in caller_metadata
        ):
            ns_context = GuardContext(
                operation_id=context.operation_id,
                operation_type=operation_type,
                mode=mode.value,
                target=target,
                plan=effective_plan,
                scope=list(scope or []),
                requested_by=context.requested_by,
                grant_id=grant_id,
                principal=resolved_principal,
                metadata=caller_metadata,
            )
            ns_verdict = namespace_guard(
                self._namespace_policy,
                read_only_operations=frozenset({MEMORY_RECALL}),
            )(ns_context)
            for key in ("namespace_decision", "resolved_bank_id"):
                if key in ns_context.metadata:
                    context.metadata[key] = ns_context.metadata[key]
            if "namespace" in caller_metadata:
                context.metadata["namespace"] = caller_metadata["namespace"]
            if ns_verdict is not GuardVerdict.ALLOW:
                reason = ns_context.guard_reasons.get(
                    "namespace", "namespace access refused"
                )
                context.mark_awaiting_authorization()
                self._record_event(
                    context,
                    "namespace_refused",
                    {
                        "reason": reason,
                        "namespace_decision": ns_context.metadata.get(
                            "namespace_decision", {}
                        ),
                    },
                )
                ev = self.evidence.build(
                    operation_id=context.operation_id,
                    evidence_type="authorization",
                    subject=subject or target,
                    status=CheckResult.FAIL,
                    payload={
                        "reason": reason,
                        "namespace_decision": ns_context.metadata.get(
                            "namespace_decision", {}
                        ),
                        "operation_type": operation_type,
                        "mode": mode.value,
                    },
                )
                path = self.evidence.write(ev)
                context.add_evidence(ev.evidence_id)
                context.mark_failed(result_ref=str(path))
                return ExecutionOutcome(
                    context=context,
                    refused=True,
                    error=reason,
                    checks=[
                        {
                            "name": "guard.namespace",
                            "result": CheckResult.FAIL.value,
                            "detail": reason,
                        }
                    ],
                    evidence_ids=list(context.evidence_refs),
                )

        # ── 3. the Guard Pipeline (claim before act) ───────────────────
        #
        # Every guard runs, in the canonical order, before the body.
        # A guard that is missing, raises or returns an unknown verdict
        # refuses the side effect: there is no permissive default
        # (MEMASSURE-AUD-002 F05).
        claim_id = None
        if self._requires_grant(mode, operation_type):
            guard_context = GuardContext(
                operation_id=context.operation_id,
                operation_type=operation_type,
                mode=mode.value,
                target=target,
                plan=effective_plan,
                scope=list(scope or []),
                requested_by=context.requested_by,
                grant_id=grant_id,
                principal=(
                    principal_provider.resolve_requester()
                    if principal_provider is not None
                    else principal
                ),
                metadata=dict(metadata or {}),
            )
            guard_results = self.guards.run(guard_context)

            # The guards' own findings travel into the operation
            # context. In particular the isolation verdict the guard
            # computed (not one the caller supplied) is what the audit
            # and the report read (REV-006-P0-003). This happens before
            # the refusal branch, so a refused operation carries the
            # verdict too.
            for key, value in guard_context.metadata.items():
                if key not in context.metadata:
                    context.metadata[key] = value

            # Independently verify that every required guard produced a
            # result. An empty or incomplete result list means a required
            # check did not execute, and the side effect must not proceed
            # (REV-003-P0-002).
            missing_results = self.guards.required_results_present(guard_results)
            if missing_results:
                reason = "required guards did not produce a result: " + ", ".join(
                    repr(m) for m in missing_results
                )
                context.mark_awaiting_authorization()
                self._record_event(
                    context,
                    "guard_incomplete",
                    {"missing_guards": missing_results},
                )
                ev = self.evidence.build(
                    operation_id=context.operation_id,
                    evidence_type="authorization",
                    subject=subject or target,
                    status=CheckResult.FAIL,
                    payload={
                        "missing_guards": missing_results,
                        "operation_type": operation_type,
                        "mode": mode.value,
                    },
                )
                path = self.evidence.write(ev)
                context.add_evidence(ev.evidence_id)
                context.mark_failed(result_ref=str(path))
                return ExecutionOutcome(
                    context=context,
                    refused=True,
                    error=reason,
                    checks=[
                        {
                            "name": f"guard.{name}",
                            "result": CheckResult.FAIL.value,
                            "detail": "required guard did not produce a result",
                        }
                        for name in missing_results
                    ],
                    evidence_ids=list(context.evidence_refs),
                )

            # Independent cross-check against the canonical required guard
            # set. Even if a tampered pipeline lies about its required
            # set, the Executor verifies every canonical required guard
            # actually produced a result before any side effect runs
            # (REV-003-P0-002).
            produced_names = {r.name for r in guard_results}
            canonically_missing = [
                name
                for name in _REQUIRED_GUARDS_CANONICAL
                if name not in produced_names
            ]
            if canonically_missing:
                reason = (
                    "canonical required guards did not produce a result: "
                    + ", ".join(repr(m) for m in canonically_missing)
                )
                context.mark_awaiting_authorization()
                self._record_event(
                    context,
                    "guard_incomplete",
                    {"missing_guards": canonically_missing},
                )
                ev = self.evidence.build(
                    operation_id=context.operation_id,
                    evidence_type="authorization",
                    subject=subject or target,
                    status=CheckResult.FAIL,
                    payload={
                        "missing_guards": canonically_missing,
                        "operation_type": operation_type,
                        "mode": mode.value,
                    },
                )
                path = self.evidence.write(ev)
                context.add_evidence(ev.evidence_id)
                context.mark_failed(result_ref=str(path))
                return ExecutionOutcome(
                    context=context,
                    refused=True,
                    error=reason,
                    checks=[
                        {
                            "name": f"guard.{name}",
                            "result": CheckResult.FAIL.value,
                            "detail": "required guard did not produce a result",
                        }
                        for name in canonically_missing
                    ],
                    evidence_ids=list(context.evidence_refs),
                )

            # ── guard pipeline trust integrity ──────────────────────────
            # REV-004: verify not just that every required guard produced
            # a result, but that each result came from the trusted guard
            # implementation, in canonical order, with no duplicates or
            # forged results. A tampered pipeline cannot bypass execution.
            integrity_refusal = self._verify_guard_pipeline_integrity(
                guard_results=guard_results,
                context=context,
                operation_type=operation_type,
                mode=mode,
                subject=subject or target,
            )
            if integrity_refusal is not None:
                return integrity_refusal

            denied = [r for r in guard_results if not r.allowed]
            if denied:
                reason = "; ".join(f"{r.name}: {r.reason}" for r in denied)
                context.mark_awaiting_authorization()
                self._record_event(
                    context,
                    "guard_refused",
                    {"guards": [r.to_dict() for r in guard_results]},
                )
                ev = self.evidence.build(
                    operation_id=context.operation_id,
                    evidence_type="authorization",
                    subject=subject or target,
                    status=CheckResult.FAIL,
                    payload={
                        "guards": [r.to_dict() for r in guard_results],
                        "operation_type": operation_type,
                        "mode": mode.value,
                    },
                )
                path = self.evidence.write(ev)
                context.add_evidence(ev.evidence_id)
                context.mark_failed(result_ref=str(path))
                return ExecutionOutcome(
                    context=context,
                    refused=True,
                    error=reason,
                    checks=[
                        {
                            "name": f"guard.{r.name}",
                            "result": (
                                CheckResult.PASS.value
                                if r.allowed
                                else CheckResult.FAIL.value
                            ),
                            "detail": r.reason,
                        }
                        for r in guard_results
                    ],
                    evidence_ids=list(context.evidence_refs),
                )

            context.authorization_ref = grant_id
            claim_id = guard_context.claim_id
            if claim_id:
                context.metadata["claim_id"] = claim_id
            if guard_context.idempotency_key:
                context.metadata["idempotency_key"] = guard_context.idempotency_key

        # ── 4. execute ────────────────────────────────────────────────
        context.mark_running()
        self._record_event(context, "started", {})
        executing = False
        if claim_id:
            # F04: the claim must be EXECUTING before the side effect.
            # Only then is a body failure treated as an unknown outcome;
            # a pre-execution failure can still release the claim.
            executing = self._begin_execution(claim_id)
            if not executing:
                context.mark_failed(result_ref="claim-state")
                self._record_event(
                    context,
                    "execution_refused",
                    {"reason": "claim is not in a state that may start execution"},
                )
                return ExecutionOutcome(
                    context=context,
                    refused=True,
                    error="the claim is not in a state that may start execution",
                    checks=[
                        {
                            "name": "execution",
                            "result": CheckResult.FAIL.value,
                            "detail": "claim is not EXECUTING",
                        }
                    ],
                )
        try:
            result = (
                implementation_handler(
                    context,
                    dict(implementation_args or {}),
                    self._implementation_runtime,
                )
                or {}
            )
        except AuthorizationDenied as exc:
            if claim_id:
                if executing:
                    # The side effect may have happened before the
                    # denial: the outcome is unknown, not "not executed".
                    self._indeterminate(claim_id, str(exc))
                else:
                    self.authorization.release_claim(claim_id, reason=str(exc))
            context.mark_failed(result_ref="authorization")
            self._record_event(context, "authorization_denied", {"reason": str(exc)})
            return ExecutionOutcome(
                context=context,
                refused=True,
                error=str(exc),
                checks=[
                    {
                        "name": "authorization",
                        "result": CheckResult.FAIL.value,
                        "detail": str(exc),
                    }
                ],
            )
        except Exception as exc:  # noqa: BLE001 - the boundary must not leak
            # F04: after begin_execution the outcome is unknown, so the
            # grant becomes INDETERMINATE rather than being released.
            # Releasing would re-activate a grant whose side effect may
            # have happened and allow a duplicate side effect.
            if claim_id:
                if executing:
                    self._indeterminate(claim_id, str(exc))
                else:
                    self.authorization.release_claim(claim_id, reason=str(exc))
            context.mark_failed(result_ref="exception")
            self._record_event(context, "failed", {"error": str(exc)})
            ev = self.evidence.build(
                operation_id=context.operation_id,
                evidence_type=evidence_type,
                subject=subject or target,
                status=CheckResult.FAIL,
                payload={"error": str(exc), "operation_type": operation_type},
            )
            path = self.evidence.write(ev)
            context.add_evidence(ev.evidence_id)
            return ExecutionOutcome(
                context=context,
                error=str(exc),
                checks=[
                    {
                        "name": "execution",
                        "result": CheckResult.FAIL.value,
                        "detail": str(exc),
                    }
                ],
                evidence_ids=list(context.evidence_refs),
            )

        # ── 5. verify ────────────────────────────────────────────────
        #
        # REV-009-F001: in PLAN mode the body's *result* is checked for
        # mutation markers before it is accepted. A plan that reports
        # having applied, created or deleted something is not a plan --
        # it is a side effect that slipped through the mode. The
        # refusal is written as evidence.
        if mode is ExecutionMode.PLAN:
            try:
                assert_body_is_plannable(result)
            except ModeContractViolation as exc:
                context.mark_failed(result_ref="mode-contract")
                self._record_event(
                    context,
                    "mode_contract_violation",
                    {"reason": str(exc)},
                )
                ev = self.evidence.build(
                    operation_id=context.operation_id,
                    evidence_type="authorization",
                    subject=subject or target,
                    status=CheckResult.FAIL,
                    payload={
                        "reason": str(exc),
                        "operation_type": operation_type,
                        "mode": mode.value,
                    },
                )
                path = self.evidence.write(ev)
                context.add_evidence(ev.evidence_id)
                return ExecutionOutcome(
                    context=context,
                    refused=True,
                    error=str(exc),
                    checks=[
                        {
                            "name": "mode.contract",
                            "result": CheckResult.FAIL.value,
                            "detail": str(exc),
                        }
                    ],
                    evidence_ids=list(context.evidence_refs),
                )

        checks = list(result.get("checks", []))
        verdict_error = ""
        for check in checks:
            if "result" in check:
                # An unknown verdict is a schema error, not a silent PASS
                # (NEG-013). It is recorded as a failure of the check,
                # not raised out of the executor: the operation itself
                # completed, and the caller deserves a result that says
                # what went wrong.
                try:
                    CheckResult.coerce(check["result"])
                except ValueError as exc:
                    verdict_error = str(exc)
                    check["result"] = CheckResult.FAIL.value
                    check["detail"] = (
                        f"{check.get('detail', '')} | {verdict_error}".strip(" |")
                    )

        # ── 6. record ────────────────────────────────────────────────
        overall = _worst(checks)
        if verdict_error:
            overall = CheckResult.FAIL
        ev = self.evidence.build(
            operation_id=context.operation_id,
            evidence_type=evidence_type,
            subject=subject or target,
            status=overall,
            payload={
                "operation_type": operation_type,
                "mode": mode.value,
                "checks": checks,
                "result": result.get("summary", {}),
                "plan_digest": digest,
            },
            source={"engine": "limu-core"},
        )
        path = self.evidence.write(ev)
        context.add_evidence(ev.evidence_id)

        if overall is CheckResult.FAIL:
            # The operation ran, but a check failed. The distinction
            # matters: the *status* says the work did not succeed, while
            # the check list says which check failed (NEG-010).
            context.mark_failed(result_ref=str(path))
        else:
            context.mark_succeeded(result_ref=str(path))

        # The claim is completed here, *after* the side effect. A
        # successful side effect consumes the grant; a failed check
        # spends it too, because the side effect may have partially
        # happened.
        if claim_id:
            self.authorization.complete_claim(
                claim_id,
                outcome="succeeded" if overall is not CheckResult.FAIL else "failed",
            )
            context.metadata["claim_id"] = claim_id

        self._record_event(
            context,
            "completed",
            {
                "status": context.status.value,
                # REV-009-F007: bind the evidence to the chain. The
                # event's digest now covers the evidence id *and* the
                # evidence record's own content hash, so an evidence
                # record that is edited or swapped after the fact
                # breaks the event that referenced it. Without this the
                # chain covered the operation's status but not the
                # evidence it produced.
                "evidence_ids": list(context.evidence_refs),
                "evidence_hashes": self._evidence_hashes(context),
            },
        )
        return ExecutionOutcome(
            context=context,
            result=result,
            checks=checks,
            evidence_ids=list(context.evidence_refs),
        )

    def _evidence_hashes(self, context: OperationContext) -> Dict[str, str]:
        """The content hash of each evidence record of this operation.

        REV-009-F007: the evidence id identifies *which* record; the
        record hash identifies *what it said*. Both are needed: an id
        alone can be pointed at a different record.

        A record that cannot be read contributes no hash rather than a
        wrong one -- the event still records the id, and the missing
        hash is itself the signal that something is wrong.
        """
        hashes: Dict[str, str] = {}
        reader = getattr(self.evidence, "read", None)
        if reader is None:
            return hashes
        for evidence_id in context.evidence_refs:
            try:
                record = reader(evidence_id)
            except Exception:  # noqa: BLE001 - an unreadable record is not fatal
                continue
            if isinstance(record, dict):
                digest = record.get("record_hash")
                if isinstance(digest, str) and digest:
                    hashes[evidence_id] = digest
        return hashes

    # ── guard pipeline trust integrity (REV-004) ──────────────────────

    def _verify_guard_pipeline_integrity(
        self,
        *,
        guard_results: List[GuardResult],
        context: OperationContext,
        operation_type: str,
        mode: ExecutionMode,
        subject: str,
    ) -> Optional[ExecutionOutcome]:
        """Verify guard pipeline trust integrity before any side effect.

        Checks:

        * every required guard produced a result (already cross-checked
          against REQUIRED_GUARDS);
        * each result came from the trusted guard implementation captured
          at pipeline build time (guard_id comparison, REV-004-001);
        * required guards executed in canonical order
          (REV-004-002);
        * no duplicate results (a duplicated guard is a forged one);
        * no extra results from unregistered guards (a forged result).

        Returns an ExecutionOutcome refusal when integrity fails, or
        None when all checks pass. A refusal is recorded as evidence
        and the side effect never runs.
        """
        guard_identities = self.guards.guard_identities

        # 1. No duplicate results — a duplicated guard result means the
        # pipeline ran the same guard twice, which breaks ordering and
        # can hide a refusal behind an ALLOW.
        produced_by_name: Dict[str, GuardResult] = {}
        for r in guard_results:
            if r.name in produced_by_name:
                return self._refuse_for_guard_integrity(
                    context=context,
                    reason=(
                        f"guard {r.name!r} produced multiple results; "
                        "execution order integrity is broken"
                    ),
                    failing_guards=[r.name],
                    operation_type=operation_type,
                    mode=mode,
                    subject=subject,
                )
            produced_by_name[r.name] = r

        # 2. No forged/extra results — every result name must be a
        # required guard. An unregistered guard result is forged.
        for r in guard_results:
            if r.name not in _REQUIRED_GUARDS_CANONICAL:
                return self._refuse_for_guard_integrity(
                    context=context,
                    reason=(
                        f"guard {r.name!r} is not a required guard; "
                        "unregistered guard result is forged"
                    ),
                    failing_guards=[r.name],
                    operation_type=operation_type,
                    mode=mode,
                    subject=subject,
                )

        # 3. Each required guard's implementation id must match the
        # trusted identity captured at pipeline build time. A replaced
        # guard implementation (e.g. a lambda returning ALLOW) has a
        # different id() and is refused.
        for name in _REQUIRED_GUARDS_CANONICAL:
            if name not in produced_by_name:
                continue  # handled by the missing-guards check above
            result = produced_by_name[name]
            trusted_id = guard_identities.get(name)
            if result.guard_id is None or result.guard_id != trusted_id:
                return self._refuse_for_guard_integrity(
                    context=context,
                    reason=(
                        f"guard {name!r} implementation was replaced; "
                        f"expected id {trusted_id}, "
                        f"got {result.guard_id}"
                    ),
                    failing_guards=[name],
                    operation_type=operation_type,
                    mode=mode,
                    subject=subject,
                )

        # 4. Execution order must match the canonical order: every
        # required guard must appear in the results, and the required
        # guards must appear in the same relative order as
        # REQUIRED_GUARDS. Reordered guards change authorization
        # semantics (e.g. grant consumed before isolation verified).
        #
        # REQUIRED_GUARDS is the order source, not DEFAULT_GUARD_ORDER:
        # when a deployment adds an extra required guard, the order
        # check must follow the required set.
        required_in_order = list(_REQUIRED_GUARDS_CANONICAL)
        result_names_in_order = [
            r.name for r in guard_results if r.name in _REQUIRED_GUARDS_CANONICAL
        ]
        if required_in_order != result_names_in_order:
            return self._refuse_for_guard_integrity(
                context=context,
                reason=(
                    "guard execution order does not match canonical order; "
                    f"expected {required_in_order}, got {result_names_in_order}"
                ),
                failing_guards=result_names_in_order,
                operation_type=operation_type,
                mode=mode,
                subject=subject,
            )

        return None

    def _refuse_for_guard_integrity(
        self,
        *,
        context: OperationContext,
        reason: str,
        failing_guards: List[str],
        operation_type: str,
        mode: ExecutionMode,
        subject: str,
    ) -> ExecutionOutcome:
        """Record and return a guard-integrity refusal (REV-004).

        The refusal is written as evidence before returning, so the
        audit trail records that a tampered pipeline was rejected.
        """
        context.mark_awaiting_authorization()
        self._record_event(
            context,
            "guard_integrity_violation",
            {"reason": reason, "guards": failing_guards},
        )
        ev = self.evidence.build(
            operation_id=context.operation_id,
            evidence_type="authorization",
            subject=subject,
            status=CheckResult.FAIL,
            payload={
                "reason": reason,
                "guards": failing_guards,
                "operation_type": operation_type,
                "mode": mode.value,
            },
        )
        path = self.evidence.write(ev)
        context.add_evidence(ev.evidence_id)
        context.mark_failed(result_ref=str(path))
        return ExecutionOutcome(
            context=context,
            refused=True,
            error=reason,
            checks=[
                {
                    "name": f"guard.{name}",
                    "result": CheckResult.FAIL.value,
                    "detail": "guard pipeline integrity violation",
                }
                for name in failing_guards
            ],
            evidence_ids=list(context.evidence_refs),
        )

    def _begin_execution(self, claim_id: str) -> bool:
        """Mark a claim EXECUTING before the side effect.

        Fails closed when the authorization port does not expose the
        execution-state transition: a grant that may not be tracked
        must not be executed.
        """
        begin = getattr(self.authorization, "begin_execution", None)
        if begin is None:
            return False
        return bool(begin(claim_id, reason="operation body"))

    def _indeterminate(self, claim_id: str, reason: str) -> bool:
        """Record that an executing claim's outcome is unknown."""
        mark = getattr(self.authorization, "indeterminate_claim", None)
        if mark is None:
            return False
        return bool(mark(claim_id, reason=reason))

    def _record_event(
        self, context: OperationContext, event: str, payload: Dict[str, Any]
    ) -> None:
        """Persist one audit event.

        A critical audit event that cannot be persisted must not be
        silently dropped (MEMASSURE-AUD-002 F11). The store raises;
        the exception propagates, so the caller sees that the audit
        trail is broken.

        REV-009-F004: the event store is no longer optional for a
        side-effecting operation. A production operation that changed
        something and left no audit trail is exactly the gap the
        audit trail exists to close, so an Executor without an event
        store refuses a write. Read-only and plan operations may run
        without one -- they changed nothing.

        REV-009-F007: the evidence this operation produced travels
        with the completion event. The event's digest then covers the
        evidence id and the evidence record's own hash, which is what
        binds the evidence to the chain: an evidence record that is
        swapped or edited afterwards breaks the event that referenced
        it.
        """
        if self.events is None:
            return
        self.events.append(
            {
                "event": event,
                "operation_id": context.operation_id,
                "operation_type": context.operation_type,
                "mode": context.mode.value,
                "target": context.target,
                "status": context.status.value,
                "timestamp": _now(),
                **payload,
            }
        )


def _now() -> str:
    """The current UTC time in the audit timestamp format."""
    import time

    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _worst(checks: List[Dict[str, Any]]) -> CheckResult:
    """Reduce check dicts to one verdict.

    An empty check list means nothing was verified, which is
    ``NOT_CHECKED`` rather than ``PASS``.
    """
    results = [CheckResult.coerce(c["result"]) for c in checks if "result" in c]
    if not results:
        return CheckResult.NOT_CHECKED
    return max(results, key=lambda r: r.severity)


__all__ = [
    "Executor",
    "ExecutionOutcome",
    "OperationImplementationRegistry",
]
