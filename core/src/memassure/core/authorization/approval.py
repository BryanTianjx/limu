"""The approval trust root (REV-006-P0-002).

The finding this module answers: an operator's approval right used to
come from a *session-level environment marker*. Any process in the
session could export ``MEMASSURE_HUMAN_PRESENT``, so the marker proved
only that somebody set a variable -- not that the operator who was
approving had seen the request being approved.

An approval therefore has two independent halves now:

1. **Who** is approving -- the verified local identity (ADR-024,
   ADR-028).
2. **That they saw this request** -- an :class:`ApprovalCredential`
   bound to the request's *challenge*, a digest of the request's own
   content (operation, target, scope and plan).

The credential is *external*: it is a keyed MAC over the challenge,
keyed by a secret that lives in a 0600 file outside the environment.
So it is not inherited by child processes, not carried in an
environment dump, and not visible in an agent's context -- while a
confirmation captured for one request cannot approve another.

The trust root is the secret file. Within a single OS account no
in-process boundary exists (ADR-028 threat model): code running as the
operator can read the operator's files. What this module removes is
the *ambient* authority -- the ability of an unrelated process to
approve by setting a variable.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Protocol, runtime_checkable

from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
    approval_challenge,
)

#: Where the approval secret lives by default.
#:
#: It is deliberately outside the authorization store: the store holds
#: the decisions, this holds the key that makes a decision binding.
DEFAULT_SECRET_PATH = Path.home() / ".memassure" / "approval.key"

#: The environment variable that overrides where the secret lives.
#:
#: An operator may want the key somewhere else -- a secrets mount, a
#: different home. It is *not* the key itself: the key stays in the
#: file. Pointing this at a path does not let anyone else approve.
SECRET_PATH_ENV = "MEMASSURE_APPROVAL_KEY"

#: The environment variable that carries the operator's confirmation.
#:
#: The confirmation is a MAC over the request's challenge. It is *not*
#: enough on its own: the service also requires a verified approver.
APPROVAL_CONFIRMATION_ENV = "MEMASSURE_APPROVAL_CONFIRMATION"


class ApprovalError(RuntimeError):
    """An approval could not be established."""


@dataclass(frozen=True)
class ApprovalCredential:
    """A credential that one approver produced for one request.

    The credential is bound to the request's challenge, so it is
    single-use *for that request*: presenting it against another
    request does not verify.
    """

    request_id: str
    challenge: str
    principal_id: str
    uid: int
    issued_at: str
    mac: str
    """The keyed MAC over the challenge. Never the secret itself."""

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation.

        The MAC is included: it is the credential's public form, and
        the audit needs to show that an approval was bound to this
        request. The secret is not, and never can be.
        """
        return {
            "request_id": self.request_id,
            "challenge": self.challenge,
            "principal_id": self.principal_id,
            "uid": self.uid,
            "issued_at": self.issued_at,
            "mac": self.mac,
        }


@runtime_checkable
class ApprovalProvider(Protocol):
    """The trust root for approvals.

    A provider issues and verifies approval credentials. The service
    never mints one itself, and never accepts one the caller merely
    asserts: it asks the provider to verify it.
    """

    def issue_credential(
        self, *, request_id: str, challenge: str, principal_id: str, uid: int
    ) -> ApprovalCredential:
        """Issue a credential for a request the operator has seen."""
        ...

    def verify_credential(
        self, credential: ApprovalCredential, *, challenge: str
    ) -> bool:
        """Whether the credential was issued by this provider for this
        challenge."""
        ...


class FileApprovalProvider:
    """An approval provider keyed by a secret file.

    The secret is 32 random bytes in a file with mode 0600, created on
    first use. It is deliberately *not* in the environment: an
    environment variable is inherited by every descendant process and
    is routinely captured in logs and agent context, which is exactly
    how the ambient authority arose in the first place.

    Args:
        secret_path: where the secret lives.
        secret: an explicit secret, for tests. When it is given, the
            file is neither read nor written.
    """

    def __init__(
        self,
        *,
        secret_path: Optional[Path] = None,
        secret: Optional[bytes] = None,
    ) -> None:
        if secret_path is not None:
            self._secret_path = Path(secret_path)
        else:
            override = os.environ.get(SECRET_PATH_ENV, "")
            self._secret_path = Path(override) if override else DEFAULT_SECRET_PATH
        self._explicit_secret = secret

    # ── the secret ──────────────────────────────────────────────────────
    @property
    def secret_path(self) -> Path:
        """Where the secret lives."""
        return self._secret_path

    def _secret(self) -> bytes:
        """The secret bytes, creating the file on first use."""
        if self._explicit_secret is not None:
            return self._explicit_secret
        if self._secret_path.exists():
            self._check_permissions()
            return self._secret_path.read_bytes()
        return self._create_secret()

    def _create_secret(self) -> bytes:
        """Create the secret file with restrictive permissions.

        REV-009-F010: the file is created with ``O_EXCL`` and
        ``O_NOFOLLOW``, so:

        * an existing file is never overwritten -- a symlink or a file
          that appeared between the existence check and the open
          cannot be followed, and the key cannot be silently replaced;
        * the mode is 0600 from the first byte, so the secret is never
          briefly world-readable.

        The previous implementation used ``O_TRUNC``, which meant a
        race between the check and the open could truncate an existing
        key, and a symlink at that path would be written through.
        """
        secret = os.urandom(32)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        # O_NOFOLLOW: refuse to write through a symlink. It is not
        # available on every platform, so it is added when present.
        flags |= getattr(os, "O_NOFOLLOW", 0)
        try:
            self._secret_path.parent.mkdir(parents=True, exist_ok=True)
            # Create with 0600 from the start: a secret that is briefly
            # world-readable is a secret that is already leaked.
            fd = os.open(
                self._secret_path,
                flags,
                0o600,
            )
            with os.fdopen(fd, "wb") as handle:
                handle.write(secret)
        except FileExistsError as exc:
            # Another process created the secret between the check and
            # the open. Its secret is the real one; ours is discarded.
            raise ApprovalError(
                f"the approval secret at {self._secret_path} was created "
                "concurrently by another process; refusing to replace it"
            ) from exc
        except OSError as exc:
            raise ApprovalError(
                f"the approval secret could not be created at "
                f"{self._secret_path}: {exc}"
            ) from exc
        return secret

    def _check_permissions(self) -> None:
        """Refuse a secret that others can read.

        A world-readable secret is not a secret: it would give the
        ambient authority back.
        """
        try:
            mode = self._secret_path.stat().st_mode
        except OSError as exc:  # pragma: no cover - stat on a known path
            raise ApprovalError(
                f"the approval secret at {self._secret_path} is unreadable: {exc}"
            ) from exc
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise ApprovalError(
                f"the approval secret at {self._secret_path} is readable by "
                "others; it must be mode 0600 (chmod 600 "
                f"{self._secret_path})"
            )

    # ── the provider ────────────────────────────────────────────────────
    def mac_for(self, challenge: str) -> str:
        """The MAC of a challenge under this provider's secret."""
        return hmac.new(
            self._secret(),
            challenge.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def issue_credential(
        self, *, request_id: str, challenge: str, principal_id: str, uid: int
    ) -> ApprovalCredential:
        """Issue a credential for a request the operator has seen."""
        return ApprovalCredential(
            request_id=request_id,
            challenge=challenge,
            principal_id=principal_id,
            uid=uid,
            issued_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            mac=self.mac_for(challenge),
        )

    def verify_credential(
        self, credential: ApprovalCredential, *, challenge: str
    ) -> bool:
        """Whether the credential was issued for this challenge."""
        if credential.challenge != challenge:
            # The credential belongs to a different request.
            return False
        expected = self.mac_for(challenge)
        return hmac.compare_digest(credential.mac, expected)


def confirmation_for(
    provider: FileApprovalProvider,
    *,
    request_id: str,
    operation_type: str,
    target_id: str,
    plan_digest: str,
) -> str:
    """The confirmation an operator supplies for a request.

    This is what the operator reads and confirms. It is the MAC of the
    request's challenge, so it is valid for that request and no other.

    Args:
        provider: the provider that holds the secret.
        request_id: the request being approved.
        operation_type: the kind of operation.
        target_id: what the operation acts on.
        plan_digest: the digest of the plan.

    Returns:
        The confirmation string.
    """
    challenge = approval_challenge(
        request_id=request_id,
        operation_type=operation_type,
        target_id=target_id,
        plan_digest=plan_digest,
    )
    return provider.mac_for(challenge)


def resolve_approver_principal(
    request: Any,
    *,
    provider: Optional[FileApprovalProvider] = None,
    confirmation: Optional[str] = None,
    principal: Optional[PrincipalIdentity] = None,
) -> PrincipalIdentity:
    """Resolve the approver of a request, with its confirmation checked.

    This is the *request-aware* approver resolver: it produces the
    identity only when the operator's confirmation matches this
    request's challenge. Without a matching confirmation the result
    comes back :attr:`TrustLevel.TRUSTED_LOCAL`, which cannot approve.

    The approver must be a ``TRUSTED_SESSION`` principal: an interactive
    TTY with the operator's human-presence marker
    (``MEMASSURE_HUMAN_PRESENT=interactive-operator-confirmed``). A
    non-interactive/agent session is not allowed to approve
    (REV-003-P0-001, ADR-019). The environment marker on its own is
    never enough; the confirmation is the MAC produced by
    ``auth confirm`` and binds the approval to this request.

    REV-009-F003: the confirmation and the session are **two
    independent facts**, and the trust level is the *conjunction* of
    both -- it is never an elevation of one into the other:

    * the confirmation proves *that this request was confirmed* -- it is
      a keyed MAC over the request's challenge;
    * the session proves *that a human is present* -- it comes from the
      operating system's interactive-session check plus the
      human-presence marker.

    The previous implementation computed the final trust level from the
    confirmation alone, so an ``UNTRUSTED`` principal (a non-interactive
    agent session) with a valid MAC was elevated to
    ``TRUSTED_SESSION`` and could approve. The confirmation says the
    *request* was confirmed; it does not say the *executor* is a human
    at a keyboard. A process that inherited a confirmation could
    therefore approve.

    Now the original principal's trust level is preserved and checked:
    a confirmation can only *complete* a session trust level, never
    create one.

    Args:
        request: the request being approved.
        provider: the approval provider. Defaults to the file-backed
            one.
        confirmation: the operator's confirmation (the MAC, not the
            challenge). When it is ``None``, the environment is
            consulted.
        principal: the identity to base the result on. Defaults to the
            local operating-system identity, resolved interactively.

    Returns:
        The approver. Its trust level says whether the approval is
        established.
    """
    provider = provider or FileApprovalProvider()

    if principal is None:
        from memassure.core.authorization.identity import (
            resolve_local_principal,
        )

        principal = resolve_local_principal(
            roles=[PrincipalRole.APPROVER], require_interactive=True
        )

    if confirmation is None:
        confirmation = os.environ.get(APPROVAL_CONFIRMATION_ENV, "")

    challenge = approval_challenge(
        request_id=request.request_id,
        operation_type=request.operation_type,
        target_id=request.target_id,
        plan_digest=request.digest,
    )

    confirmed = False
    reason = "the approval was not confirmed"
    if confirmation:
        expected = provider.mac_for(challenge)
        if hmac.compare_digest(confirmation, expected):
            confirmed = True
            reason = "the operator confirmed this request's challenge"
        else:
            reason = "the confirmation does not match this request's challenge"

    # ── REV-009-F003: the two halves, and only their conjunction ──
    #
    # The original trust level is *preserved and inspected*. A
    # confirmation cannot lift an UNTRUSTED principal into a trusted
    # session: the MAC proves the request was confirmed, not that the
    # executor is a human at the keyboard.
    original_level = principal.trust_level
    session_trusted = original_level is TrustLevel.TRUSTED_SESSION

    if confirmed and session_trusted:
        level = TrustLevel.TRUSTED_SESSION
    elif original_level is TrustLevel.UNTRUSTED:
        # An untrusted session stays untrusted. The confirmation was
        # valid, but the executor is not a trusted human session, so
        # the result cannot approve anything.
        level = TrustLevel.UNTRUSTED
        reason = (
            f"{reason}; but the executing session is not a trusted "
            "interactive session "
            f"(trust level {original_level.value}), so the confirmation "
            "alone does not establish approval (REV-009-F003)"
        )
    else:
        level = TrustLevel.TRUSTED_LOCAL
        if confirmed:
            reason = (
                f"{reason}; but the executing session is "
                f"{original_level.value}, not an interactive trusted "
                "session, so the confirmation alone does not establish "
                "approval (REV-009-F003)"
            )

    uid = 0
    if principal.verification is not None:
        uid = int(principal.verification.details.get("uid", 0) or 0)
    details = {
        "uid": uid,
        "challenge": challenge,
        "confirmed": confirmed,
        # The *session* trust is recorded separately from the
        # confirmation, so the audit shows which of the two facts was
        # missing when an approval was refused.
        "session_trusted": session_trusted,
        "original_trust_level": original_level.value,
        "reason": reason,
    }
    return PrincipalIdentity(
        principal_id=principal.principal_id,
        display_name=principal.display_name,
        roles=principal.roles,
        trust_level=level,
        verification=VerificationContext(
            mechanism="os-user+approval-challenge",
            verified_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            # The digest of the authentication context: the confirmation
            # is bound to the request, so the context digest is too.
            context_digest=hashlib.sha256(challenge.encode("utf-8")).hexdigest(),
            details=details,
        ),
    )


__all__ = [
    "ApprovalCredential",
    "ApprovalError",
    "ApprovalProvider",
    "APPROVAL_CONFIRMATION_ENV",
    "DEFAULT_SECRET_PATH",
    "FileApprovalProvider",
    "confirmation_for",
    "resolve_approver_principal",
]
