"""The Guard Pipeline -- the single gate every side effect passes through.

MEMASSURE-AUD-002 findings F05 and F16: there was no proof that every
side-effect path ran the same checks in the same order, and some
critical E2E failures were downgraded to WARN -- so a failed write
probe could still aggregate into a "successful" run.

This module makes the gate **explicit and structural**:

* :class:`Guard` is a Port. The concrete guards are injected, so a
  policy decision is made in one place and an entry point cannot
  bypass it.
* :data:`DEFAULT_GUARD_ORDER` is the default execution order. Every
  guard that runs, runs in this order.
* :data:`REQUIRED_GUARDS` is the *canonical* set, and the Executor
  verifies the executed order against it -- not against the default
  order. The two differ when a deployment adds an extra required
  guard, and it is the required set that decides what "correct order"
  means (REV-004-002).
* A guard that is **missing**, **raises** or returns an **unknown**
  verdict refuses the side effect. There is no permissive default:
  a guard that does not know is a guard that says no.
* The claim happens **inside** the pipeline, before the body, so the
  authorization guard and the claim cannot be separated again.

The order matters and is not arbitrary:

1. ``principal`` -- is the caller identified and trusted?
2. ``target`` -- is this the target the operation is allowed to touch?
3. ``isolation`` -- is this a verified isolated target?
4. ``scope`` -- does the grant cover the capabilities this needs?
5. ``grant`` -- the atomic claim of the authorization (ADR-025).
6. ``idempotency`` -- is this work already done?

The claim is last among the *checks* because the earlier ones are
cheap and do not consume anything: a request that fails the target
check must not burn a grant.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import weakref
from enum import Enum
from types import MappingProxyType
from typing import (
    Any,
    Callable,
    Dict,
    FrozenSet,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

from limu.core.contracts.authorization import (
    AuthorizationPort,
    make_idempotency_key,
)
from limu.core.contracts.isolation import (
    ISOLATION_DECISION_KEY,
    ISOLATION_PROOF_KEY,
    ISOLATION_RESOURCE_KEY,
    DeploymentMode,
    IsolationProof,
    load_isolation_proof_key,
    verify_isolation_proof,
)
from limu.core.contracts.proof_replay import (
    ProofReplayCache,
    ReplayCacheError,
)
from limu.core.contracts.operation import plan_digest
from limu.core.contracts.namespace import (
    NamespaceError,
    NamespacePolicyStore,
    parse_namespace,
)
from limu.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
)
from limu.core.domain.operation import ExecutionMode


class GuardVerdict(str, Enum):
    """What a guard decided."""

    ALLOW = "allow"
    DENY = "deny"


class GuardFailure(str, Enum):
    """Why a guard refused.

    The distinction between the reasons is not cosmetic: a *missing*
    guard, a *raising* guard and an *unknown* verdict are three
    different failures of the pipeline itself, and the audit requires
    that all three refuse the side effect.
    """

    REFUSED = "refused"
    """The guard ran and said no."""

    MISSING = "missing"
    """A required guard was not registered."""

    RAISED = "raised"
    """The guard raised an exception."""

    UNKNOWN = "unknown"
    """The guard returned something that is not a verdict."""


@dataclass
class GuardResult:
    """One guard's decision.

    ``guard_id`` is the ``id()`` of the guard function object that
    actually executed. The Executor cross-checks this against the
    identities captured when the pipeline was built, so a replaced or
    forged guard implementation cannot pass as the trusted one
    (REV-004-001).

    ``index`` is the position at which the guard executed. It records
    the execution sequence for the audit trail; the Executor's order
    check compares the *sequence of guard names* against
    :data:`REQUIRED_GUARDS`, so a guard that was skipped or duplicated
    cannot pass (REV-004-002).
    """

    name: str
    verdict: GuardVerdict
    reason: str = ""
    failure: Optional[GuardFailure] = None
    details: Dict[str, Any] = field(default_factory=dict)
    guard_id: Optional[int] = None
    index: Optional[int] = None

    @property
    def allowed(self) -> bool:
        """Whether this guard permits the side effect."""
        return self.verdict is GuardVerdict.ALLOW

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "name": self.name,
            "verdict": self.verdict.value,
            "reason": self.reason,
            "failure": self.failure.value if self.failure else None,
            "details": dict(self.details),
            "guard_id": self.guard_id,
            "index": self.index,
        }


@dataclass
class GuardContext:
    """What a guard is asked to decide about.

    It carries everything a guard may need, so a guard never has to
    reach into the executor's internals.
    """

    operation_id: str
    operation_type: str
    mode: str
    target: str
    plan: Any
    scope: List[str]
    requested_by: str
    grant_id: Optional[str] = None
    principal: Optional[PrincipalIdentity] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    #: The claim taken by the grant guard, if it ran.
    claim_id: Optional[str] = None
    idempotency_key: Optional[str] = None
    #: Why a guard refused, keyed by guard name.
    #:
    #: A guard that refuses without a reason cannot be audited: the
    #: operator cannot tell a production target from an expired proof.
    #: The pipeline reads and clears these entries after each guard
    #: runs, so a reason belongs to exactly one guard.
    guard_reasons: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "operation_id": self.operation_id,
            "operation_type": self.operation_type,
            "mode": self.mode,
            "target": self.target,
            "scope": list(self.scope),
            "requested_by": self.requested_by,
            "grant_id": self.grant_id,
            "claim_id": self.claim_id,
            "idempotency_key": self.idempotency_key,
            "metadata": dict(self.metadata),
        }


#: A guard: it receives the context and returns a verdict.
Guard = Callable[[GuardContext], GuardVerdict]


#: The default execution order.
#:
#: A guard that is not in this list does not run, and a guard in this
#: list that is not registered is a *missing* guard -- which refuses.
#:
#: This is the *default*, not the authority: the Executor verifies the
#: executed order against :data:`REQUIRED_GUARDS` (REV-004-002).
DEFAULT_GUARD_ORDER: Sequence[str] = (
    "principal",
    "target",
    "isolation",
    "scope",
    "grant",
    "idempotency",
)

#: The authoritative required-guard set, in the order they must run.
#:
#: This is the *private* source of truth. It is a tuple, so it cannot be
#: mutated in place, and the module-level :data:`REQUIRED_GUARDS` name is
#: only a **view** of it: rebinding that name does not change the
#: authority. The Executor reads this constant directly, so a caller
#: that rebinds ``guards.REQUIRED_GUARDS`` -- or
#: ``execution.REQUIRED_GUARDS`` -- cannot shrink the required set and
#: bypass the checks (REV-004-003).
#:
#: The set is not configurable away: a deployment that drops a guard
#: refuses every side effect rather than running it unchecked.
_REQUIRED_GUARDS_CANONICAL: Sequence[str] = DEFAULT_GUARD_ORDER

#: The guards that must be present for a side-effecting operation, in
#: the order they must run.
#:
#: This is a convenience view of :data:`_REQUIRED_GUARDS_CANONICAL`.
#: Treat it as read-only: the enforcement reads the canonical constant,
#: not this name.
REQUIRED_GUARDS: Sequence[str] = _REQUIRED_GUARDS_CANONICAL


class GuardPipeline:
    """Runs the guards, in order, and decides whether to proceed.

    The pipeline is the only place a side effect may be authorised.

    REV-004-003: the pipeline's state is language-level immutable after
    construction. ``_guards`` is a ``MappingProxyType``, ``_order`` a
    ``tuple``, ``_required`` a ``frozenset`` and ``_guard_identities`` a
    ``MappingProxyType`` -- none of them can be mutated in place. The
    ``__slots__`` and the post-construction lock on ``__setattr__``
    prevent the attributes from being rebound, so ``pipeline._guards =
    {}`` and ``pipeline._order = []`` both raise instead of taking
    effect. The Executor-side cross-check remains as defence in depth
    (a pipeline that escapes the class entirely cannot exist here),
    but it is no longer the only thing standing between an attacker and
    a bypass.
    """

    __slots__ = (
        "_guards",
        "_order",
        "_required",
        "_guard_identities",
        "_deployment_mode",
        "_locked",
    )

    def __init__(
        self,
        *,
        guards: Optional[Dict[str, Guard]] = None,
        order: Optional[Sequence[str]] = None,
        required: Optional[Sequence[str]] = None,
        deployment_mode: DeploymentMode = DeploymentMode.BASIC,
    ) -> None:
        """Create the pipeline.

        Args:
            guards: the registered guards, by name.
            order: the order to run them in. Defaults to
                :data:`DEFAULT_GUARD_ORDER`.
            required: additional guards that must run. These are added
                to :data:`REQUIRED_GUARDS`, never subtracted from it --
                the canonical required guard set cannot be reduced by a
                caller (REV-003-P0-002).
            deployment_mode: the deployment security level this pipeline
                enforces. It is recorded on the pipeline so an Executor
                can refuse a pipeline built for a lower level than its
                own (REV-008-F03).

        Raises:
            ValueError: when a required guard is not registered, or when
                a required guard is not present in the execution order.
        """
        # Build mutable copies while the pipeline is still unlocked.
        # The required set cannot be reduced; a caller may only add
        # guards to it. Frozen before the lock, so external code cannot
        # shrink it after construction (REV-003-P0-002 / REV-004-003).
        mutable_guards: Dict[str, Guard] = dict(guards or {})
        mutable_order: List[str] = list(order or DEFAULT_GUARD_ORDER)
        mutable_required: FrozenSet[str] = frozenset(_REQUIRED_GUARDS_CANONICAL)
        if required is not None:
            mutable_required = mutable_required | frozenset(required)
        mutable_identities: Dict[str, int] = {
            name: id(guard)
            for name, guard in mutable_guards.items()
            if name in mutable_required
        }

        # Publish as immutable containers, then lock the instance. The
        # lock is the last statement of __init__.
        self._guards: Mapping[str, Guard] = MappingProxyType(mutable_guards)
        self._order: Tuple[str, ...] = tuple(mutable_order)
        self._required: FrozenSet[str] = mutable_required
        self._guard_identities: Mapping[str, int] = MappingProxyType(mutable_identities)
        self._deployment_mode: DeploymentMode = DeploymentMode(deployment_mode)

        missing = [
            name for name in _REQUIRED_GUARDS_CANONICAL if name not in self._guards
        ]
        if missing:
            raise ValueError(
                "required guards are not registered: "
                + ", ".join(repr(m) for m in missing)
            )
        not_in_order = [
            name for name in _REQUIRED_GUARDS_CANONICAL if name not in self._order
        ]
        if not_in_order:
            raise ValueError(
                "required guards are not in the execution order: "
                + ", ".join(repr(m) for m in not_in_order)
            )

        # Lock: after this, no attribute of the pipeline can be rebound.
        # The constructors above used the unlocked slot; anything later
        # is rejected (REV-004-003).
        object.__setattr__(self, "_locked", True)

    def __setattr__(self, name: str, value: Any) -> None:
        """Reject any rebinding of the pipeline's state.

        The pipeline's configuration is fixed at construction time:
        the guard set, the execution order and the required set are
        security decisions, not mutable runtime state (REV-004-003).
        Construction must go through ``object.__setattr__`` or the
        values would be rejected too.
        """
        if getattr(self, "_locked", False) and name in self.__slots__:
            raise AttributeError(
                f"GuardPipeline.{name} is immutable after construction; "
                "build a new GuardPipeline instead of mutating this one"
            )
        object.__setattr__(self, name, value)

    @property
    def guards(self) -> Mapping[str, Guard]:
        """The registered guards, as a read-only view.

        The mapping proxy cannot be mutated in place; a caller that wants
        a mutable copy can ``dict(...)`` it. The pipeline itself is
        locked after construction (REV-004-003).
        """
        return self._guards

    @property
    def order(self) -> Tuple[str, ...]:
        """The execution order, as a tuple (immutable)."""
        return self._order

    @property
    def required(self) -> FrozenSet[str]:
        """The immutable required guard set."""
        return self._required

    @property
    def deployment_mode(self) -> DeploymentMode:
        """The deployment security level this pipeline enforces.

        Recorded at construction time so an Executor can refuse a
        pipeline built for a lower level than its own trusted
        configuration (REV-008-F03).
        """
        return self._deployment_mode

    @property
    def guard_identities(self) -> Mapping[str, int]:
        """The trusted guard identities, as a read-only view.

        The Executor uses this to verify each executed guard is the
        original implementation, not a replacement
        (REV-004-001).
        """
        return self._guard_identities

    def missing_guards(self) -> List[str]:
        """The required guards that are not registered."""
        return [name for name in self._required if name not in self._guards]

    def run(self, context: GuardContext) -> List[GuardResult]:
        """Run every guard, in order, and return their decisions.

        A guard that refuses does not stop the chain: the remaining
        guards still run, so the audit record shows *every* reason the
        operation was refused, not only the first.

        A guard that raises is recorded as a failure and refuses.

        A guard that returns something that is not a verdict is
        recorded as an unknown verdict and refuses. An unknown verdict
        is never treated as a permit.
        """
        results: List[GuardResult] = []

        # Run the missing guards first (they produce DENY results), then
        # the registered guards in order.
        index = 0
        for name in self.missing_guards():
            results.append(
                GuardResult(
                    name=name,
                    verdict=GuardVerdict.DENY,
                    reason=(
                        f"the {name!r} guard is not registered; a side effect "
                        "must not run without it"
                    ),
                    failure=GuardFailure.MISSING,
                    index=index,
                )
            )
            index += 1

        for name in self._order:
            guard = self._guards.get(name)
            if guard is None:
                # Already reported as missing above.
                continue

            try:
                verdict = guard(context)
            except Exception as exc:  # noqa: BLE001 - a raising guard refuses
                results.append(
                    GuardResult(
                        name=name,
                        verdict=GuardVerdict.DENY,
                        reason=f"the {name!r} guard raised: {exc}",
                        failure=GuardFailure.RAISED,
                        index=index,
                        guard_id=id(guard),
                    )
                )
                index += 1
                continue

            if not isinstance(verdict, GuardVerdict):
                results.append(
                    GuardResult(
                        name=name,
                        verdict=GuardVerdict.DENY,
                        reason=(
                            f"the {name!r} guard returned {verdict!r}, which "
                            "is not a verdict; an unknown verdict is not a permit"
                        ),
                        failure=GuardFailure.UNKNOWN,
                        index=index,
                        guard_id=id(guard),
                    )
                )
                index += 1
                continue

            # A guard may explain its refusal through the context's
            # reason channel. The channel is drained here, after each
            # guard, so a reason belongs to exactly this guard and a
            # stale reason from an earlier guard cannot be mistaken
            # for this one's.
            reason = ""
            if context.guard_reasons:
                reason = "; ".join(
                    value for value in context.guard_reasons.values() if value
                )
                context.guard_reasons.clear()
            if not reason:
                reason = (
                    "the guard allowed the side effect"
                    if verdict is GuardVerdict.ALLOW
                    else f"the {name!r} guard refused the side effect"
                )

            results.append(
                GuardResult(
                    name=name,
                    verdict=verdict,
                    reason=reason,
                    index=index,
                    guard_id=id(guard),
                )
            )
            index += 1

        return results

    def required_results_present(self, results: List[GuardResult]) -> List[str]:
        """The required guards that did not produce a result.

        Empty when every required guard ran and returned a verdict. A
        non-empty list means the pipeline is incomplete: some required
        check did not execute, and the side effect must not proceed.
        """
        produced = {r.name for r in results}
        return [name for name in self._required if name not in produced]


# ── the built-in guards ─────────────────────────────────────────────────


def principal_guard(*, required_roles: Sequence[PrincipalRole] = ()) -> Guard:
    """The guard that checks the caller is identified and trusted.

    A side effect needs a *requester*. Whether it also needs an
    *approver* depends on the operation: an approval is what the
    grant guard checks, not this one.
    """

    def guard(context: GuardContext) -> GuardVerdict:
        principal = context.principal
        if principal is None:
            return GuardVerdict.DENY
        # An untrusted principal is refused even if it carries a
        # verification object and approver roles: the trust level is a
        # separate assertion from "is_verified" (which only checks that a
        # verification object is present), and a caller-constructed
        # principal must not be able to act while untrusted
        # (REV-005-002). Approval itself is still the grant guard's
        # job, resolved by the trusted approver.
        if principal.trust_level is TrustLevel.UNTRUSTED:
            return GuardVerdict.DENY
        if not principal.is_verified:
            return GuardVerdict.DENY
        if required_roles and not any(
            principal.has_role(role) for role in required_roles
        ):
            return GuardVerdict.DENY
        return GuardVerdict.ALLOW

    return guard


def target_guard(
    *,
    allowed_targets: Optional[Sequence[str]] = None,
) -> Guard:
    """The guard that checks the target.

    When *allowed_targets* is given, the target must be one of them.
    An empty list means "no target is allowed", which is fail closed.
    """

    def guard(context: GuardContext) -> GuardVerdict:
        if allowed_targets is None:
            return GuardVerdict.ALLOW
        if context.target in allowed_targets:
            return GuardVerdict.ALLOW
        return GuardVerdict.DENY

    return guard


def isolation_guard(
    *,
    require_isolated: bool = True,
    provider_id: str = "",
    authorization_store: Any = None,
    deployment_mode: DeploymentMode = DeploymentMode.BASIC,
    replay_cache: Any = None,
) -> Guard:
    """The guard that checks the target is a verified isolated target.

    REV-006-P0-003: this guard used to read a caller-supplied
    ``{"isolation": {"allowed": true}}`` mapping out of the operation
    metadata and believe it. That is a boolean the caller controls: any
    code that could reach ``Executor.run`` could assert that the target
    was isolated and the guard would wave it through.

    The guard now does the verification itself, from the *proof*:

    * the proof must be present;
    * the proof must be about the provider that will be written to;
    * the proof must be about the resource that is being written to;
    * the proof must not have expired;
    * the proof must actually say the resource is isolated;
    * a production resource needs a ProductionApproval that is backed by
      a valid, unexpired, unspent grant in the authorization store,
      bound to this target/operation/scope/plan and approved by someone
      other than the requester. Without the store or with a mismatched
      grant, the production write is refused (REV-007-F14).

    The caller may still supply the proof -- it comes from the
    provider, and the provider is the only thing that knows whether a
    resource is disposable. But the caller cannot supply the *verdict*:
    the guard computes it.

    The requirement is conditional in one direction only:

    * when the operation supplies a proof -- that is, it went through
      the isolation check -- the proof is verified exactly as it was
      made;
    * when the operation supplies no proof at all, the guard requires
      one only for an isolated-test mode, because that is the mode
      whose whole purpose is to write to a disposable target.

    It never turns a refusal into a permit: a proof that does not hold
    is always a refusal. And it never believes a proof it did not
    verify: ``require_isolated=False`` only relaxes the *presence*
    requirement, never the verification of a proof that is present.

    ``deployment_mode`` comes from a trusted composition root (the
    Executor's configuration), never from caller-supplied metadata. In
    production deployment mode an isolation proof key is mandatory and
    unsigned proofs are refused (REV-008-F03).

    ``replay_cache`` is the :class:`ProofReplayCache` that records the
    spent proof ids. It defaults to the user-scope cache; a test or a
    deployment with its own state directory can supply its own. The
    cache is what makes a signed proof single-use (REV-008-F07).
    """

    def guard(context: GuardContext) -> GuardVerdict:
        proof = context.metadata.get(ISOLATION_PROOF_KEY)
        if proof is None:
            # No proof at all. An isolated-test mode must have one.
            if require_isolated and (context.mode == ExecutionMode.ISOLATED_TEST.value):
                return GuardVerdict.DENY
            return GuardVerdict.ALLOW

        if not isinstance(proof, IsolationProof):
            # A caller cannot hand the guard a dict that says "allowed".
            return GuardVerdict.DENY

        # A proof that was supplied is *always* verified. The
        # ``require_isolated`` flag decides whether a proof is
        # mandatory; it never decides whether a supplied proof is
        # believed.
        try:
            proof_key = load_isolation_proof_key()
        except ValueError as exc:
            # A malformed key is a configuration fault: refuse rather
            # than fail open (F03).
            context.guard_reasons["isolation"] = (
                f"isolation proof key is not usable: {exc}"
            )
            return GuardVerdict.DENY
        verdict = verify_isolation_proof(
            proof=proof,
            provider_id=provider_id or proof.provider_id,
            resource_id=context.metadata.get(ISOLATION_RESOURCE_KEY, context.target),
            production_approval=context.metadata.get("production_approval"),
            proof_key=proof_key,
            authorization_store=authorization_store,
            operation_id=context.operation_id,
            scope=context.scope,
            plan_digest=plan_digest(context.plan),
            deployment_mode=deployment_mode,
        )
        # The verified verdict is what the audit records. The caller
        # cannot set it: it is overwritten here with the verdict the
        # guard actually computed.
        context.metadata[ISOLATION_DECISION_KEY] = verdict.to_dict()
        if not verdict.allowed:
            # The refusal says why. A guard that refuses without a
            # reason cannot be audited: the operator cannot tell a
            # production target from an expired proof.
            context.guard_reasons["isolation"] = verdict.reason
            return GuardVerdict.DENY

        # ── REV-008-F07: the proof is spent here ──────────────────────
        #
        # The proof authorised *this* write. Spending its JTI here --
        # at the guard boundary, where the side effect is about to
        # happen -- is what makes it single-use: a captured proof
        # cannot authorise a second write.
        #
        # The consumption happens after the MAC was verified, so an
        # unsigned or forged proof never reaches the cache, and it
        # happens in the guard rather than in the E2E pre-check, so
        # the two verifications of one run do not compete for the
        # same JTI.
        if not _consume_proof_jti(proof, context, replay_cache):
            return GuardVerdict.DENY

        return GuardVerdict.ALLOW

    return guard


def _consume_proof_jti(
    proof: IsolationProof, context: GuardContext, replay_cache: Any = None
) -> bool:
    """Spend the proof's JTI, refusing a replay.

    An unsigned proof has no JTI to spend: there is nothing to replay
    *identically*, and the deployment-level rules already decide
    whether an unsigned proof is acceptable (REV-008-F03). Such a
    proof is therefore not consumed here.

    Args:
        proof: the verified proof.
        context: the guard context, for the refusal reason.
        replay_cache: the cache to use. The default is the user-scope
            cache.

    Returns:
        True when the proof may be used, False when it was already
        spent (a replay) or the cache could not be used safely.
    """
    if not proof.proof_jti:
        return True

    try:
        cache = replay_cache if replay_cache is not None else ProofReplayCache()
        if cache.consume(proof.proof_jti, expires_at=proof.expires_at):
            return True
    except ReplayCacheError as exc:
        # A cache that cannot be read safely must not be treated as
        # "nothing was spent": that would let every captured proof be
        # replayed. Fail closed.
        context.guard_reasons["isolation"] = (
            f"the proof replay cache is not usable: {exc}"
        )
        return False

    context.guard_reasons["isolation"] = (
        f"the isolation proof {proof.proof_jti!r} has already been used; "
        f"a signed isolation proof authorises one write and cannot be "
        f"replayed (REV-008-F07)"
    )
    return False


def scope_guard() -> Guard:
    """The guard that checks the requested scope is non-empty and bounded.

    An operation that asks for no scope at all is refused: a side
    effect with no declared capability is a side effect nobody
    authorised.
    """

    def guard(context: GuardContext) -> GuardVerdict:
        if not context.scope:
            return GuardVerdict.DENY
        return GuardVerdict.ALLOW

    return guard


def grant_guard(authorization: AuthorizationPort) -> Guard:
    """The guard that atomically claims the authorization grant.

    This is where the claim happens (ADR-025). The claim is taken
    **before** the body runs, so two processes racing for the same
    single-use grant produce exactly one winner.
    """

    def guard(context: GuardContext) -> GuardVerdict:
        claimer_id = (
            context.principal.principal_id
            if context.principal is not None and context.principal.principal_id
            else context.requested_by
        )
        decision = authorization.claim(
            operation_id=context.operation_id,
            operation_type=context.operation_type,
            target_id=context.target,
            plan=context.plan,
            scope=list(context.scope),
            grant_id=context.grant_id,
            claimed_by=claimer_id,
        )
        if not decision.allowed:
            return GuardVerdict.DENY
        context.claim_id = decision.details.get("claim_id")
        context.metadata.setdefault("authorization_reason", decision.reason)
        return GuardVerdict.ALLOW

    return guard


def namespace_guard(
    policy_store: Optional[NamespacePolicyStore] = None,
    *,
    read_only_operations: FrozenSet[str] = frozenset(),
) -> Guard:
    """Enforce logical Namespace parsing, isolation, and read/write policy.

    Always overwrites ``metadata["resolved_bank_id"]`` and
    ``metadata["namespace_decision"]`` with the guard's server-side
    decision so a caller cannot inject a bank ID or a forged permit.
    """
    store = policy_store or NamespacePolicyStore()

    def guard(context: GuardContext) -> GuardVerdict:
        # Clear any caller-supplied resolution keys so a refusal or fallback
        # cannot accidentally observe unverified metadata.
        context.metadata.pop("resolved_bank_id", None)
        context.metadata.pop("namespace_decision", None)

        principal = context.principal
        if (
            principal is None
            or principal.trust_level is TrustLevel.UNTRUSTED
            or not principal.is_verified
        ):
            context.guard_reasons["namespace"] = (
                "caller principal is missing, untrusted, or unverified"
            )
            return GuardVerdict.DENY

        raw_ns = str(context.metadata.get("namespace") or context.target or "").strip()
        try:
            parsed = parse_namespace(raw_ns)
        except NamespaceError as exc:
            context.guard_reasons["namespace"] = str(exc)
            return GuardVerdict.DENY

        access = (
            "read"
            if (
                context.mode == ExecutionMode.READ_ONLY.value
                or context.operation_type in read_only_operations
            )
            else "write"
        )
        decision = store.authorize(
            principal_id=principal.principal_id,
            namespace=parsed.raw,
            access=access,
        )
        context.metadata["namespace_decision"] = decision.to_dict()
        if not decision.allowed:
            context.guard_reasons["namespace"] = decision.reason
            return GuardVerdict.DENY

        context.metadata["resolved_bank_id"] = decision.canonical_bank_id
        return GuardVerdict.ALLOW

    return guard


def idempotency_guard() -> Guard:
    """The guard that derives and checks the idempotency key.

    The key is derived from the four things that define the work, so
    the same work always has the same key. A repeat of work that was
    already claimed is refused by the grant guard; this guard makes
    the key available and refuses an operation that has none.
    """

    def guard(context: GuardContext) -> GuardVerdict:
        digest = plan_digest(context.plan)
        context.idempotency_key = make_idempotency_key(
            context.operation_id,
            context.operation_type,
            context.target,
            digest,
        )
        if not context.idempotency_key:
            return GuardVerdict.DENY
        return GuardVerdict.ALLOW

    return guard


#: Canonical pipelines, keyed by authorization and build options, so
#: that the pipeline an Executor trusts is the same object the caller
#: built (REV-007-F01). A look-alike built separately is a different
#: object and is refused; tampering with the canonical pipeline's guards
#: also changes the identity and is refused.
_CANONICAL_PIPELINES: "weakref.WeakKeyDictionary[Any, Dict[tuple, GuardPipeline]]" = (
    weakref.WeakKeyDictionary()
)


def build_default_pipeline(
    *,
    authorization: AuthorizationPort,
    allowed_targets: Optional[Sequence[str]] = None,
    require_isolated: bool = True,
    provider_id: str = "",
    deployment_mode: DeploymentMode = DeploymentMode.BASIC,
    replay_cache: Any = None,
) -> GuardPipeline:
    """Build the pipeline with the built-in guards.

    Args:
        authorization: the *** port that claims the grants.
        allowed_targets: the targets that may be acted on. ``None``
            means "no target restriction".
        require_isolated: whether the isolation proof is required.
        provider_id: the provider that will be written to. The
            isolation guard verifies that the proof was issued by this
            provider; when it is empty, the proof's own provider is
            used (REV-006-P0-003).
        deployment_mode: whether this is a production or basic
            deployment. Comes from the trusted composition root, never
            from caller-supplied metadata (REV-008-F03).
        replay_cache: the :class:`ProofReplayCache` that records the
            spent proof ids, so a signed proof can be used once
            (REV-008-F07). ``None`` uses the default user-scope cache.

    Returns:
        The pipeline. Repeated builds for the same authorization and
        options return the same object, so the Executor's trust check
        compares identity rather than re-creating guards.
    """
    key = (
        allowed_targets,
        require_isolated,
        provider_id,
        deployment_mode,
        id(replay_cache) if replay_cache is not None else None,
    )
    per_authorization = _CANONICAL_PIPELINES.get(authorization)
    if per_authorization is None:
        per_authorization = {}
        _CANONICAL_PIPELINES[authorization] = per_authorization
    cached = per_authorization.get(key)
    if cached is not None:
        return cached
    pipeline = GuardPipeline(
        guards={
            "principal": principal_guard(),
            "target": target_guard(allowed_targets=allowed_targets),
            "isolation": isolation_guard(
                require_isolated=require_isolated,
                provider_id=provider_id,
                authorization_store=(
                    getattr(authorization, "_store", None)
                    or getattr(authorization, "store", None)
                    or authorization
                ),
                deployment_mode=deployment_mode,
                replay_cache=replay_cache,
            ),
            "scope": scope_guard(),
            "grant": grant_guard(authorization),
            "idempotency": idempotency_guard(),
        },
        deployment_mode=deployment_mode,
    )
    per_authorization[key] = pipeline
    return pipeline


#: The deployment security levels, ordered from least to most
#: restrictive. A pipeline built for a lower level than the Executor's
#: trusted configuration is refused (REV-008-F03).
_DEPLOYMENT_MODE_STRENGTH = {
    DeploymentMode.BASIC: 0,
    DeploymentMode.PRODUCTION: 1,
}


def deployment_mode_at_least(
    candidate: DeploymentMode, required: DeploymentMode
) -> bool:
    """Whether *candidate* enforces at least the level of *required*.

    A BASIC pipeline does not enforce the production constraints (a
    proof key is mandatory, unsigned proofs are refused), so it may not
    be injected into a production Executor (REV-008-F03).
    """
    return (
        _DEPLOYMENT_MODE_STRENGTH[DeploymentMode(candidate)]
        >= (_DEPLOYMENT_MODE_STRENGTH[DeploymentMode(required)])
    )


def is_canonical_pipeline(
    authorization: AuthorizationPort, candidate: GuardPipeline
) -> bool:
    """Whether *candidate* is a pipeline built by :func:`build_default_pipeline`
    for *authorization*.

    The check is membership in the per-authorization canonical set, so a
    look-alike with the same guard names but different implementations,
    or a pipeline built for a different authorization, is refused. Build
    options (allowed targets, isolation requirement, provider) do not
    make a pipeline untrusted: they are configuration of the canonical
    guards, not a replacement of them.
    """
    per_authorization = _CANONICAL_PIPELINES.get(authorization)
    if per_authorization is None:
        return False
    return any(candidate is pipeline for pipeline in per_authorization.values())


__all__ = [
    "Guard",
    "GuardContext",
    "GuardFailure",
    "GuardPipeline",
    "GuardResult",
    "GuardVerdict",
    "DEFAULT_GUARD_ORDER",
    "REQUIRED_GUARDS",
    "principal_guard",
    "target_guard",
    "isolation_guard",
    "scope_guard",
    "grant_guard",
    "idempotency_guard",
    "namespace_guard",
    "build_default_pipeline",
]
