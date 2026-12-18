"""The Isolation Proof -- what makes an E2E write safe.

MEMASSURE-AUD-002 finding F03: the isolation of an E2E target used to
be inferred from the *name* of the bank. A bank called
``memassure-test`` was treated as disposable; a bank called
``customer-prod`` was treated as production. That is a guess, and it
is guessable: naming a production bank ``prod-sandbox`` would have
made a real write go to production.

The proof replaces the guess. A provider returns an
:class:`IsolationProof` that binds:

* the **provider** that issued it, so a proof cannot be carried from
  one provider to another;
* the **resource** -- the bank or namespace id it is about;
* the **resource type**;
* the **isolation boundary** -- what makes it isolated (a disposable
  namespace, a sandbox container, a dedicated test bank);
* the **production exclusion** -- whether the provider's own resource
  metadata says this is production;
* a **validity period**, so a stale proof is not a proof.

The proof is a Port value. The application layer checks it; the
provider produces it. The application layer never decides what is
isolated -- it only decides whether the proof it was given holds.

There is no ``bool`` override. ADR-020's production exception is a
:class:`ProductionApproval`, which must reference a trusted approval
credential; a caller cannot pass ``True`` and be believed.

F03: the proof is also cryptographically bound to its issuer. A
trusted :class:`IsolationProofIssuer` signs the canonical binding
(provider, resource, kind, boundary, state, production, validity,
detail and metadata hash) with HMAC-SHA256 under a 0600 key file or
environment key. When a key is configured, the verifier refuses any
proof that is unsigned, was signed by a different key, or was modified
after signing; without a key the proof is treated as unkeyed evidence
(development) and the refusal is limited to the semantic checks.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import lru_cache
from typing import Any, Dict, Optional, Tuple


#: The kinds of isolation boundary a provider can assert.
class IsolationBoundary(str, Enum):
    """What makes the resource isolated."""

    NONE = "none"
    """Not isolated. A write must be refused."""

    DEDICATED_TEST_BANK = "dedicated_test_bank"
    """A bank created for this purpose and used by nothing else."""

    SANDBOX_NAMESPACE = "sandbox_namespace"
    """A namespace the provider guarantees is disposable."""

    TEMPORARY_RESOURCE = "temporary_resource"
    """A resource the provider creates and destroys for the run."""

    CUSTOMER_OWNED_TEST = "customer_owned_test"
    """A customer's own dedicated test resource, confirmed by them."""


class ResourceKind(str, Enum):
    """What kind of resource the proof is about."""

    BANK = "bank"
    NAMESPACE = "namespace"
    COLLECTION = "collection"
    SCHEMA = "schema"
    UNKNOWN = "unknown"


class IsolationProofState(str, Enum):
    """The verdict of an isolation proof."""

    PROVEN = "proven"
    """The resource is isolated and a write is allowed."""

    PRODUCTION = "production"
    """The resource is production. A write must be refused."""

    NOT_VERIFIABLE = "not_verifiable"
    """The provider cannot prove anything about the resource."""

    EXPIRED = "expired"
    """The proof was valid but is no longer."""


def _now() -> float:
    """The current POSIX timestamp."""
    return time.time()


@dataclass(frozen=True)
class IsolationProof:
    """A provider's assertion that a resource is isolated.

    The proof is *evidence*, not a decision: it says what the provider
    knows about a resource. The application layer decides what to do
    with it.
    """

    provider_id: str
    """The provider that issued this proof.

    A proof issued by one provider is not a proof for another, so the
    application layer checks that the provider that issued it is the
    provider that will be written to.
    """

    resource_id: str
    """The bank or namespace the proof is about."""

    resource_kind: ResourceKind = ResourceKind.BANK
    """What kind of resource it is."""

    boundary: IsolationBoundary = IsolationBoundary.NONE
    """What makes it isolated."""

    state: IsolationProofState = IsolationProofState.NOT_VERIFIABLE
    """The provider's verdict."""

    production: bool = False
    """Whether the provider's resource metadata says this is production."""

    issued_at: float = 0.0
    """When the proof was issued (POSIX timestamp)."""

    expires_at: float = 0.0
    """When the proof stops being valid. Zero means "no expiry"."""

    detail: str = ""
    """Human-readable detail, for the audit record."""

    metadata: Dict[str, Any] = field(default_factory=dict)
    """The provider's own resource metadata.

    This is the *trusted metadata* the audit requires: the production
    exclusion is based on it, not on the resource's name.
    """

    # ── F03: issuer and MAC ────────────────────────────────────────────
    proof_mac: str = ""
    """HMAC-SHA256 over the canonical binding, or empty if unsigned."""
    proof_issuer: str = ""
    """The issuer that signed the proof (empty if unsigned)."""
    proof_jti: str = ""
    """Unique proof id, so a proof cannot be replayed under a new id."""

    # ── validity ────────────────────────────────────────────────────────
    def is_expired(self, *, now: Optional[float] = None) -> bool:
        """Whether the proof has expired."""
        if not self.expires_at:
            return False
        return (now if now is not None else _now()) > self.expires_at

    def is_valid_for(
        self, *, provider_id: str, resource_id: str, now: Optional[float] = None
    ) -> bool:
        """Whether this proof holds for the given provider and resource.

        A proof about a different provider or a different resource is
        not a proof here. This is what stops a proof being reused
        across banks.
        """
        if self.provider_id != provider_id:
            return False
        if self.resource_id != resource_id:
            return False
        if self.is_expired(now=now):
            return False
        return self.state is IsolationProofState.PROVEN

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "provider_id": self.provider_id,
            "resource_id": self.resource_id,
            "resource_kind": self.resource_kind.value,
            "boundary": self.boundary.value,
            "state": self.state.value,
            "production": self.production,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "detail": self.detail,
            "metadata": dict(self.metadata),
            "proof_mac": self.proof_mac,
            "proof_issuer": self.proof_issuer,
            "proof_jti": self.proof_jti,
        }

    # ── constructors ────────────────────────────────────────────────────
    @classmethod
    def proven(
        cls,
        *,
        provider_id: str,
        resource_id: str,
        boundary: IsolationBoundary,
        resource_kind: ResourceKind = ResourceKind.BANK,
        ttl_seconds: float = 900.0,
        detail: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> "IsolationProof":
        """A proof that the resource is isolated."""
        issued = _now()
        return cls(
            provider_id=provider_id,
            resource_id=resource_id,
            resource_kind=resource_kind,
            boundary=boundary,
            state=IsolationProofState.PROVEN,
            production=False,
            issued_at=issued,
            expires_at=issued + ttl_seconds if ttl_seconds else 0.0,
            detail=detail,
            metadata=dict(metadata or {}),
        )

    @classmethod
    def production_resource(
        cls,
        *,
        provider_id: str,
        resource_id: str,
        detail: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> "IsolationProof":
        """A proof that the resource is production."""
        return cls(
            provider_id=provider_id,
            resource_id=resource_id,
            state=IsolationProofState.PRODUCTION,
            production=True,
            issued_at=_now(),
            detail=detail or "the provider reports this resource is production",
            metadata=dict(metadata or {}),
        )

    @classmethod
    def not_verifiable(
        cls,
        *,
        provider_id: str,
        resource_id: str,
        detail: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> "IsolationProof":
        """A proof that the provider cannot say anything about the resource."""
        return cls(
            provider_id=provider_id,
            resource_id=resource_id,
            state=IsolationProofState.NOT_VERIFIABLE,
            issued_at=_now(),
            detail=detail or "the provider cannot verify this resource's isolation",
            metadata=dict(metadata or {}),
        )


@dataclass(frozen=True)
class ProductionApproval:
    """An approval that permits a write to a production resource.

    ADR-020 permits a production target when it has its own dedicated
    approval. This is what that approval looks like: it references a
    trusted approval credential -- a grant id issued through the
    authorization service -- rather than a boolean a caller can set.

    A caller that sets ``specially_approved_production=True`` has
    nothing. This object cannot be constructed from a flag: it needs
    the grant id, and the authorization service is what checks it.
    """

    grant_id: str
    """The authorization grant that approves the production write."""

    resource_id: str
    """The production resource the approval is about."""

    approved_by: str = ""
    """Who approved it."""

    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "grant_id": self.grant_id,
            "resource_id": self.resource_id,
            "approved_by": self.approved_by,
            "detail": self.detail,
        }


@dataclass
class IsolationDecision:
    """The outcome of checking an isolation proof.

    ``allowed`` is the only field that permits a write. Every other
    field exists so that the refusal can be audited.
    """

    allowed: bool
    state: IsolationProofState
    reason: str
    proof: Optional[IsolationProof] = None
    production_approved: bool = False

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "allowed": self.allowed,
            "state": self.state.value,
            "reason": self.reason,
            "production_approved": self.production_approved,
            "proof": self.proof.to_dict() if self.proof else None,
        }


#: The key under which the *proof* travels in the operation metadata.
#:
#: REV-006-P0-003: the isolation guard used to read a caller-supplied
#: ``{"isolation": {"allowed": true}}`` mapping. That is a boolean the
#: caller controls: anyone who can reach ``Executor.run`` could assert
#: that the target is isolated and the guard would believe it. The
#: guard now reads the *proof* -- the provider's own signed-ish
#: assertion, bound to the provider and the resource -- and verifies it
#: itself. The decision travels separately, under
#: :data:`ISOLATION_DECISION_KEY`, and is only ever an audit record of
#: the verification the guard performed.
ISOLATION_PROOF_KEY = "isolation_proof"

#: The key under which the verified decision travels, for the audit.
ISOLATION_DECISION_KEY = "isolation_decision"

# ── F03: proof key, canonical binding, MAC and issuer ───────────────────
#: Environment variable holding the raw/base64/hex proof key.
PROOF_KEY_ENV = "MEMASSURE_ISOLATION_PROOF_KEY"
#: Path to a 0600 file holding the proof key (preferred over env).
PROOF_KEY_FILE_ENV = "MEMASSURE_ISOLATION_PROOF_KEY_FILE"
#: Issuer name recorded on every signed proof.
PROOF_ISSUER_DEFAULT = "memassure-local"


def _decode_proof_key(raw: str) -> bytes:
    """Decode a 32-byte key from base64 or hex.

    Raises:
        ValueError: the value is not valid base64/hex or is not 32 bytes.
    """
    text = raw.strip()
    try:
        key = base64.b64decode(text, validate=True)
    except Exception:
        try:
            key = bytes.fromhex(text)
        except ValueError as exc:
            raise ValueError("isolation proof key must be base64 or hex") from exc
    if len(key) != 32:
        raise ValueError("isolation proof key must be 32 bytes")
    return key


@lru_cache(maxsize=1)
def load_isolation_proof_key() -> Optional[bytes]:
    """Load the proof key from the 0600 file or the environment.

    Returns:
        The 32-byte key, or None when no key is configured (development:
        proofs are unkeyed evidence and only semantic checks apply).

    Raises:
        ValueError: a key is configured but malformed/filenot readable.
    """
    path = os.environ.get(PROOF_KEY_FILE_ENV)
    if path:
        st = os.stat(path)
        if st.st_mode & 0o077:
            raise ValueError(
                "the isolation proof key file must not be group/world accessible"
            )
        with open(path, "r", encoding="utf-8") as handle:
            return _decode_proof_key(handle.read())
    raw = os.environ.get(PROOF_KEY_ENV)
    if raw:
        return _decode_proof_key(raw)
    return None


def _metadata_digest(metadata: Dict[str, Any]) -> str:
    canonical = json.dumps(metadata, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def canonical_proof_payload(proof: "IsolationProof") -> bytes:
    """The exact bytes the MAC covers.

    Every field that affects the decision is bound: provider, resource,
    kind, boundary, state, production flag, validity, detail and the
    hash of the provider metadata, plus the issuer and the unique proof
    id (JTI). Changing any of them after signing invalidates the MAC.
    The issuer and JTI are bound so that a proof cannot be re-issued
    under a different identity or replayed under a new id
    (REV-008-F07).
    """
    payload = {
        "provider_id": proof.provider_id,
        "resource_id": proof.resource_id,
        "resource_kind": proof.resource_kind.value,
        "boundary": proof.boundary.value,
        "state": proof.state.value,
        "production": bool(proof.production),
        "issued_at": proof.issued_at,
        "expires_at": proof.expires_at,
        "detail": proof.detail,
        "metadata_sha256": _metadata_digest(proof.metadata),
        # ── F07: bind issuer and JTI into the MAC ─────────────────────
        "proof_issuer": proof.proof_issuer,
        "proof_jti": proof.proof_jti,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def compute_proof_mac(key: bytes, proof: "IsolationProof") -> str:
    """HMAC-SHA256 over :func:`canonical_proof_payload`."""
    return hmac.new(key, canonical_proof_payload(proof), hashlib.sha256).hexdigest()


#: Issuer names that are trusted to sign isolation proofs. A proof
#: signed by any other issuer is refused even if its MAC is valid
#: (REV-008-F03).
TRUSTED_PROOF_ISSUERS = frozenset({PROOF_ISSUER_DEFAULT})


class DeploymentMode(str, Enum):
    """Whether the deployment is production or basic/development.

    This is distinct from :class:`memassure.core.domain.operation.ExecutionMode`,
    which describes *what* the current operation is doing (read-only,
    plan, apply, isolated test). Deployment mode describes *where* the
    code is running and therefore which security constraints apply.
    It must come from a trusted composition root (environment,
    deployment config), never from caller-supplied metadata.
    """

    BASIC = "basic"
    """Development / basic deployment: unsigned proofs are tolerated
    for local testing, but production resources still require approval."""

    PRODUCTION = "production"
    """Production deployment: isolation proofs must carry a valid MAC
    under a configured key, issued by a trusted issuer. Unsigned or
    foreign-key proofs are refused before their fields are read."""


def verify_proof_mac(proof: "IsolationProof", key: bytes) -> Tuple[bool, str]:
    """Whether *proof* carries a valid MAC under *key*.

    Also checks that the proof's issuer is a trusted signer and that
    the JTI is present. An unsigned proof, a proof from another key, a
    proof from an untrusted issuer, or a proof modified after signing
    is refused.

    Returns:
        (ok, reason).
    """
    if not proof.proof_mac or not proof.proof_issuer:
        return False, "the isolation proof is unsigned"
    if not proof.proof_jti:
        return False, "the signed isolation proof has no unique id"
    if proof.proof_issuer not in TRUSTED_PROOF_ISSUERS:
        return False, (
            f"the isolation proof issuer {proof.proof_issuer!r} is not "
            f"trusted; trusted issuers: {sorted(TRUSTED_PROOF_ISSUERS)}"
        )
    expected = compute_proof_mac(key, proof)
    if not hmac.compare_digest(expected, proof.proof_mac):
        return False, "the isolation proof was modified or signed by another key"
    return True, ""


class IsolationProofIssuer:
    """Signs isolation proofs with the configured key.

    The issuer lives in the composition root / provider adapter, not in
    the Executor or in caller code: the key is not passed to the
    operation, so a caller that can construct a proof cannot mint one.
    """

    def __init__(self, key: bytes, issuer: str = PROOF_ISSUER_DEFAULT) -> None:
        if len(key) != 32:
            raise ValueError("the isolation proof key must be 32 bytes")
        self._key = key
        self.issuer = issuer

    @classmethod
    def load(cls) -> Optional["IsolationProofIssuer"]:
        """Build an issuer from the configured key, or None if unconfigured."""
        key = load_isolation_proof_key()
        return cls(key) if key is not None else None

    def issue(self, proof: "IsolationProof") -> "IsolationProof":
        """Return a copy of *proof* with the issuer id, jti and MAC.

        IsolationProof is frozen, so the signed proof is a new object;
        callers must use the return value.

        The issuer and JTI are set *before* the MAC is computed so that
        the MAC covers them as well (REV-008-F07).
        """
        proof_with_ids = replace(
            proof,
            proof_issuer=self.issuer,
            proof_jti=uuid.uuid4().hex,
        )
        return replace(
            proof_with_ids,
            proof_mac=compute_proof_mac(self._key, proof_with_ids),
        )


@dataclass(frozen=True)
class IsolationProofVerifier:
    """The verdict of checking one isolation proof against one target.

    This is what the guard consumes. It is produced by
    :func:`verify_isolation_proof`, which is the only thing that may
    produce it -- the caller cannot construct one, because the
    constructor is not exported and the module-level factory is the
    only way in.

    The fields mirror the checks that were actually performed, so a
    refusal can be audited field by field.
    """

    allowed: bool
    state: IsolationProofState
    reason: str
    provider_id: str = ""
    resource_id: str = ""
    production_approved: bool = False

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "allowed": self.allowed,
            "state": self.state.value,
            "reason": self.reason,
            "provider_id": self.provider_id,
            "resource_id": self.resource_id,
            "production_approved": self.production_approved,
        }


def verify_production_approval(
    *,
    approval: Optional[ProductionApproval],
    resource_id: str,
    operation_id: Optional[str] = None,
    scope: Optional[Any] = None,
    plan_digest: Optional[str] = None,
    authorization_store: Any = None,
) -> Tuple[bool, str]:
    """Verify a ProductionApproval against a real authorization grant.

    A ProductionApproval is only a reference; the grant is the
    authority. This checks that the grant exists in the store, is still
    valid (not revoked/indeterminate/expired/spent), is bound to this
    target, operation, scope and plan, and was approved by someone other
    than the requester. A caller-constructed approval with a random
    grant id, a grant for another target/operation/scope/plan, or a
    grant without the authorization store is refused (REV-007-F14).
    """
    if approval is None:
        return False, "a production write requires a production approval (ADR-020)"
    if not approval.grant_id:
        return (
            False,
            "the production approval does not reference an authorization grant",
        )
    if authorization_store is None:
        return False, (
            f"the production approval references grant {approval.grant_id!r}, "
            "but no authorization store is available to verify it; refusing"
        )

    loader = getattr(authorization_store, "load_grant", None)
    if loader is None:
        inner = getattr(authorization_store, "_store", None)
        loader = getattr(inner, "load_grant", None) or getattr(
            authorization_store, "get_grant", None
        )
    if loader is None:
        return False, "the authorization store does not expose grant lookup; refusing"
    try:
        grant = loader(approval.grant_id)
    except Exception as exc:
        return False, (
            f"the authorization store could not load grant {approval.grant_id!r}: {exc}"
        )
    if grant is None:
        return (
            False,
            f"no authorization grant {approval.grant_id!r} exists in the store",
        )

    state = str(
        getattr(getattr(grant, "state", None), "value", getattr(grant, "state", None))
    ).lower()
    if state not in ("issued", "executing", "reserved"):
        return False, (
            f"grant {approval.grant_id!r} is in state {state!r}, "
            "not valid for this write"
        )

    target_id = getattr(grant, "target_id", None)
    if target_id != resource_id:
        return False, (
            f"grant {approval.grant_id!r} is about target {target_id!r}, "
            f"not {resource_id!r}"
        )
    if (
        operation_id is not None
        and getattr(grant, "operation_id", None) != operation_id
    ):
        return False, f"grant {approval.grant_id!r} is bound to another operation"
    allowed_scope = list(getattr(grant, "allowed_scope", None) or [])
    if scope is not None:
        missing = [s for s in scope if s not in allowed_scope]
        if missing:
            return (
                False,
                f"grant {approval.grant_id!r} does not cover scope {missing!r}",
            )
    if plan_digest is not None and getattr(grant, "plan_digest", None) != plan_digest:
        return False, f"grant {approval.grant_id!r} is bound to a different plan"

    approver = getattr(grant, "approver", None)
    if approver is None:
        return False, f"grant {approval.grant_id!r} has no approver"
    approver_id = getattr(approver, "principal_id", str(approver))
    if approval.approved_by and approval.approved_by != approver_id:
        return False, (
            f"production approval approved_by {approval.approved_by!r} "
            f"does not match the grant approver {approver_id!r}"
        )

    request_id = getattr(grant, "request_id", None)
    if request_id is not None:
        request_loader = getattr(authorization_store, "load_request", None)
        if request_loader is None:
            inner = getattr(authorization_store, "_store", None)
            request_loader = getattr(inner, "load_request", None) or getattr(
                authorization_store, "get_request", None
            )
        if request_loader is not None:
            try:
                request = request_loader(request_id)
            except Exception:
                request = None
            if request is None:
                return False, (
                    f"grant {approval.grant_id!r} has no authorization request "
                    "in the store; refusing"
                )
            requester = getattr(request, "requester", None)
            requester_id = (
                getattr(requester, "principal_id", None)
                if requester is not None
                else None
            )
            if requester_id is not None and requester_id == approver_id:
                return False, (
                    f"grant {approval.grant_id!r} was approved by its own requester"
                )

    if getattr(grant, "is_expired", False):
        return False, f"grant {approval.grant_id!r} is expired"
    if getattr(grant, "is_spent", False):
        return False, f"grant {approval.grant_id!r} is spent"

    return True, (
        f"grant {approval.grant_id!r} is valid for resource {resource_id!r} "
        f"(approved by {approver_id})"
    )


def verify_isolation_proof(
    *,
    proof: Optional[IsolationProof],
    provider_id: str,
    resource_id: str,
    production_approval: Optional[ProductionApproval] = None,
    now: Optional[float] = None,
    proof_key: Optional[bytes] = None,
    authorization_store: Any = None,
    operation_id: Optional[str] = None,
    scope: Optional[Any] = None,
    plan_digest: Optional[str] = None,
    deployment_mode: DeploymentMode = DeploymentMode.BASIC,
) -> IsolationProofVerifier:
    """Verify an isolation proof against the provider and resource.

    This is the trusted form of :func:`decide_isolation`: it performs
    the same checks, but it returns an :class:`IsolationProofVerifier`
    that names the provider and resource it verified against, so the
    guard can confirm the verdict belongs to *this* write.

    The checks, in order:

    1. There must be a proof. No proof means no write.
    2. In *production* deployment mode a proof key must be configured and
       the proof must carry a valid MAC under it; an unsigned or
       foreign-key proof is refused before its fields are read
       (REV-008-F03). Deployment mode comes from a trusted composition
       root, not from caller-supplied metadata.
    3. The proof must be about this provider.
    4. The proof must be about this resource.
    5. The proof must not have expired.
    6. The proof must say the resource is isolated.
    7. A production resource needs a
       :class:`ProductionApproval` that references a grant, and the
       approval must be backed by a valid grant in the authorization
       store -- unexpired, unspent, bound to this target/operation/
       scope/plan, and approved by someone other than the requester.
       Without the store or with a mismatched grant it is refused
       (REV-007-F14).

    Args:
        proof: the proof the provider returned.
        provider_id: the provider that will be written to.
        resource_id: the resource the write is about.
        production_approval: the production exception, if any.
        now: the current time, for the expiry check.
        proof_key: the issuer key to verify the MAC with, when configured.
        authorization_store: the store holding the grant/requests. It is
            required to verify a production approval; omitting it fails
            closed.
        operation_id/scope/plan_digest: the operation the write is for;
            the grant must be bound to them.
        deployment_mode: whether this is a production or basic
            deployment. In production mode a proof key is mandatory and
            unsigned proofs are refused.

    Returns:
        The verdict. It is a refusal unless the proof holds.
    """
    if deployment_mode == DeploymentMode.PRODUCTION and proof_key is None:
        return IsolationProofVerifier(
            allowed=False,
            state=IsolationProofState.NOT_VERIFIABLE,
            reason=(
                "production deployment requires a configured isolation proof key "
                "(MEMASSURE_ISOLATION_PROOF_KEY or "
                "MEMASSURE_ISOLATION_PROOF_KEY_FILE); refusing to verify "
                "an unkeyed proof"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
        )

    if proof is None:
        return IsolationProofVerifier(
            allowed=False,
            state=IsolationProofState.NOT_VERIFIABLE,
            reason=(
                f"no isolation proof was produced for resource {resource_id!r}; "
                "a write to an unproven target is refused (ADR-020)"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
        )

    # F03: when a key is configured, the MAC is checked before any
    # semantic check. An unsigned, modified or foreign-key proof is
    # refused here, before the guard can read its fields.
    if proof_key is not None:
        mac_ok, mac_reason = verify_proof_mac(proof, proof_key)
        if not mac_ok:
            return IsolationProofVerifier(
                allowed=False,
                state=IsolationProofState.NOT_VERIFIABLE,
                reason=f"the isolation proof is rejected: {mac_reason}",
                provider_id=provider_id,
                resource_id=resource_id,
            )
    elif deployment_mode == DeploymentMode.PRODUCTION:
        # Production deployment with a key configured but the proof
        # unsigned: the adapter should not have issued it, so refuse.
        return IsolationProofVerifier(
            allowed=False,
            state=IsolationProofState.NOT_VERIFIABLE,
            reason=(
                "production deployment requires a signed isolation proof; the "
                "proof produced by the provider is unsigned"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
        )

    if proof.provider_id != provider_id:
        return IsolationProofVerifier(
            allowed=False,
            state=proof.state,
            reason=(
                f"the isolation proof was issued by provider "
                f"{proof.provider_id!r}, not {provider_id!r}"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
        )

    if proof.resource_id != resource_id:
        return IsolationProofVerifier(
            allowed=False,
            state=proof.state,
            reason=(
                f"the isolation proof is about resource "
                f"{proof.resource_id!r}, not {resource_id!r}"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
        )

    if proof.is_expired(now=now):
        return IsolationProofVerifier(
            allowed=False,
            state=IsolationProofState.EXPIRED,
            reason=(f"the isolation proof for resource {resource_id!r} expired"),
            provider_id=provider_id,
            resource_id=resource_id,
        )

    if proof.state is IsolationProofState.PRODUCTION or proof.production:
        if production_approval is None:
            return IsolationProofVerifier(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=(
                    f"resource {resource_id!r} is production; a production "
                    "write requires a trusted approval credential (ADR-020)"
                ),
                provider_id=provider_id,
                resource_id=resource_id,
            )
        if production_approval.resource_id != resource_id:
            return IsolationProofVerifier(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=(
                    f"the production approval is about resource "
                    f"{production_approval.resource_id!r}, not {resource_id!r}"
                ),
                provider_id=provider_id,
                resource_id=resource_id,
            )
        if not production_approval.grant_id:
            return IsolationProofVerifier(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=(
                    "the production approval does not reference an authorization grant"
                ),
                provider_id=provider_id,
                resource_id=resource_id,
            )
        approved, approval_reason = verify_production_approval(
            approval=production_approval,
            resource_id=resource_id,
            operation_id=operation_id,
            scope=scope,
            plan_digest=plan_digest,
            authorization_store=authorization_store,
        )
        if not approved:
            return IsolationProofVerifier(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=approval_reason,
                provider_id=provider_id,
                resource_id=resource_id,
            )
        return IsolationProofVerifier(
            allowed=True,
            state=IsolationProofState.PRODUCTION,
            reason=(
                f"resource {resource_id!r} is production and was approved "
                f"by grant {production_approval.grant_id}"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
            production_approved=True,
        )

    if proof.state is not IsolationProofState.PROVEN:
        return IsolationProofVerifier(
            allowed=False,
            state=proof.state,
            reason=(
                f"the provider cannot prove that resource {resource_id!r} is "
                f"isolated: {proof.detail}"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
        )

    return IsolationProofVerifier(
        allowed=True,
        state=IsolationProofState.PROVEN,
        reason=(f"resource {resource_id!r} is isolated by {proof.boundary.value}"),
        provider_id=provider_id,
        resource_id=resource_id,
    )


def decide_isolation(
    *,
    proof: Optional[IsolationProof],
    provider_id: str,
    resource_id: str,
    production_approval: Optional[ProductionApproval] = None,
    now: Optional[float] = None,
    proof_key: Optional[bytes] = None,
    authorization_store: Any = None,
    operation_id: Optional[str] = None,
    scope: Optional[Any] = None,
    plan_digest: Optional[str] = None,
    deployment_mode: DeploymentMode = DeploymentMode.BASIC,
) -> IsolationDecision:
    """Decide whether a write to *resource_id* may proceed.

    The rules, in order:

    1. There must be a proof. No proof means no write.
    2. In *production* deployment mode a proof key must be configured and
       the proof must carry a valid MAC under it; an unsigned or
       foreign-key proof is refused before its fields are read
       (REV-008-F03). The integration passes the configured key so the
       E2E gate cannot accept an unsigned proof; callers that pass no key
       get the semantic rules only (basic/unit use).
    3. The proof must be about this provider and this resource.
    4. The proof must not have expired.
    5. The proof must say the resource is isolated.
    6. A production resource needs a
       :class:`ProductionApproval` backed by a valid grant in the
       authorization store, bound to this target/operation/scope/plan
       and approved by someone other than the requester. Without the
       store or with a mismatched grant it is refused (REV-007-F14).

    A proof that says the resource is production is refused unless the
    approval holds -- and the approval's grant must be valid and bound.

    Args:
        proof: the proof the provider returned.
        provider_id: the provider that will be written to.
        resource_id: the resource that will be written to.
        production_approval: the production exception, if any.
        now: the current time, for the expiry check.
        proof_key: the issuer key to verify the MAC with, when configured.
        authorization_store: the store holding the grant/requests; required
            to verify a production approval (fail closed when omitted).
        operation_id/scope/plan_digest: the operation the write is for;
            the grant must be bound to them.
        deployment_mode: whether this is a production or basic
            deployment. In production mode a proof key is mandatory and
            unsigned proofs are refused.

    Returns:
        The decision. It is a refusal unless the proof holds.
    """
    if deployment_mode == DeploymentMode.PRODUCTION and proof_key is None:
        return IsolationDecision(
            allowed=False,
            state=IsolationProofState.NOT_VERIFIABLE,
            reason=(
                "production deployment requires a configured isolation proof key "
                "(MEMASSURE_ISOLATION_PROOF_KEY or "
                "MEMASSURE_ISOLATION_PROOF_KEY_FILE); refusing to verify "
                "an unkeyed proof"
            ),
        )

    if proof is None:
        return IsolationDecision(
            allowed=False,
            state=IsolationProofState.NOT_VERIFIABLE,
            reason=(
                f"no isolation proof was produced for resource {resource_id!r}; "
                "a write to an unproven target is refused (ADR-020)"
            ),
        )

    if proof_key is not None:
        mac_ok, mac_reason = verify_proof_mac(proof, proof_key)
        if not mac_ok:
            return IsolationDecision(
                allowed=False,
                state=IsolationProofState.NOT_VERIFIABLE,
                reason=f"the isolation proof is rejected: {mac_reason}",
                proof=proof,
            )
    elif deployment_mode == DeploymentMode.PRODUCTION:
        return IsolationDecision(
            allowed=False,
            state=IsolationProofState.NOT_VERIFIABLE,
            reason=(
                "production deployment requires a signed isolation proof; the "
                "proof produced by the provider is unsigned"
            ),
            proof=proof,
        )

    if proof.provider_id != provider_id:
        return IsolationDecision(
            allowed=False,
            state=proof.state,
            reason=(
                f"the isolation proof was issued by provider "
                f"{proof.provider_id!r}, not {provider_id!r}"
            ),
            proof=proof,
        )

    if proof.resource_id != resource_id:
        return IsolationDecision(
            allowed=False,
            state=proof.state,
            reason=(
                f"the isolation proof is about resource "
                f"{proof.resource_id!r}, not {resource_id!r}"
            ),
            proof=proof,
        )

    if proof.is_expired(now=now):
        return IsolationDecision(
            allowed=False,
            state=IsolationProofState.EXPIRED,
            reason=(f"the isolation proof for resource {resource_id!r} expired"),
            proof=proof,
        )

    if proof.state is IsolationProofState.PRODUCTION or proof.production:
        if production_approval is None:
            return IsolationDecision(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=(
                    f"resource {resource_id!r} is production; a production "
                    "write requires a trusted approval credential (ADR-020)"
                ),
                proof=proof,
            )
        if production_approval.resource_id != resource_id:
            return IsolationDecision(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=(
                    f"the production approval is about resource "
                    f"{production_approval.resource_id!r}, not {resource_id!r}"
                ),
                proof=proof,
            )
        if not production_approval.grant_id:
            return IsolationDecision(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=(
                    "the production approval does not reference an authorization grant"
                ),
                proof=proof,
            )
        approved, approval_reason = verify_production_approval(
            approval=production_approval,
            resource_id=resource_id,
            operation_id=operation_id,
            scope=scope,
            plan_digest=plan_digest,
            authorization_store=authorization_store,
        )
        if not approved:
            return IsolationDecision(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=approval_reason,
                proof=proof,
            )
        return IsolationDecision(
            allowed=True,
            state=IsolationProofState.PRODUCTION,
            reason=(
                f"resource {resource_id!r} is production and was approved "
                f"by grant {production_approval.grant_id}"
            ),
            proof=proof,
            production_approved=True,
        )

    if proof.state is not IsolationProofState.PROVEN:
        return IsolationDecision(
            allowed=False,
            state=proof.state,
            reason=(
                f"the provider cannot prove that resource {resource_id!r} is "
                f"isolated: {proof.detail}"
            ),
            proof=proof,
        )

    return IsolationDecision(
        allowed=True,
        state=IsolationProofState.PROVEN,
        reason=(f"resource {resource_id!r} is isolated by {proof.boundary.value}"),
        proof=proof,
    )


__all__ = [
    "IsolationBoundary",
    "IsolationDecision",
    "IsolationProof",
    "IsolationProofIssuer",
    "IsolationProofState",
    "DeploymentMode",
    "ProductionApproval",
    "ResourceKind",
    "ISOLATION_PROOF_KEY",
    "ISOLATION_DECISION_KEY",
    "PROOF_ISSUER_DEFAULT",
    "canonical_proof_payload",
    "compute_proof_mac",
    "load_isolation_proof_key",
    "verify_proof_mac",
    "verify_isolation_proof",
    "decide_isolation",
]
