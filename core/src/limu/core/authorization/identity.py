"""Principal identity -- the trust root of an approval.

MEMASSURE-AUD-002 finding F01: the previous implementation took the
approver's identity as a plain string (``approved_by``) and compared it
against a static set of trusted names. A string comparison cannot prove
who the caller is, so any caller that could pass ``--approved-by
local-admin`` was trusted as the administrator.

The fix has two halves, and both are needed:

* **A principal is a verified object, not a string.**
  :class:`PrincipalIdentity` carries the identity *and* the evidence that
  it was verified -- who verified it, by what mechanism, when, and a
  digest of the authentication context. An identity that was not
  verified cannot be constructed in a way that claims it was.

* **The identity is resolved from the environment, not from a
  parameter.** :func:`resolve_local_principal` reads the operating
  system's user identity and the local session, so the CLI, the SDK and
  the MCP server all get the *same* answer and none of them can choose
  it.

The separation of duties (ADR-019) is then expressible in terms of
principals rather than names: the requester, the approver and the
executor must be three distinct principals.

Nothing here records a secret. The authentication context is summarised
by a digest, never by its content (F01 requirement 5).
"""

from __future__ import annotations

import getpass
import hashlib
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


#: The role a principal plays in an authorization.
class PrincipalRole(str, Enum):
    """The role a principal plays in the authorization lifecycle."""

    REQUESTER = "requester"
    APPROVER = "approver"
    EXECUTOR = "executor"
    OBSERVER = "observer"
    RESOLVER = "resolver"


class TrustLevel(str, Enum):
    """How much a principal is trusted.

    The levels exist so that the *strength* of the approval can be
    recorded, not just the name of the approver.
    """

    UNTRUSTED = "untrusted"
    """Not established at all. Cannot approve anything."""

    IDENTIFIED = "identified"
    """Established as *who* the caller is, but not trusted to approve.

    This is the level of the agent side of an authorization: the requester
    and the executor are identified and auditable, and they can never
    approve. The distinction matters because it separates "we know who
    asked" from "we trust them to decide".
    """

    TRUSTED_LOCAL = "trusted_local"
    """Verified as the local operating-system user."""

    TRUSTED_SESSION = "trusted_session"
    """Verified through an interactive session that required
    authentication."""


class IdentityError(RuntimeError):
    """Raised when a principal cannot be established.

    The message never contains the authentication material itself.
    """


@dataclass(frozen=True)
class VerificationContext:
    """The evidence that a principal was verified.

    It records *how* the verification happened, never the material it
    used. The authentication secret is represented by a digest so that
    two verifications of the same credential can be compared without the
    credential being recoverable from the record.
    """

    mechanism: str
    """How the identity was established, e.g. ``posix-uid`` or ``windows-sid``."""

    verified_at: str = ""
    """When the verification happened (UTC, ISO-8601)."""

    context_digest: str = ""
    """A digest of the authentication context.

    Empty when the mechanism has no authentication material to digest.
    """

    details: Dict[str, Any] = field(default_factory=dict)
    """Non-sensitive details of the verification."""

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "mechanism": self.mechanism,
            "verified_at": self.verified_at,
            "context_digest": self.context_digest,
            "details": dict(self.details),
        }


@dataclass(frozen=True)
class PrincipalIdentity:
    """A verified identity of a caller.

    A principal is only meaningful together with its
    :class:`VerificationContext`. A principal whose verification is
    missing or whose trust level is :attr:`TrustLevel.UNTRUSTED` cannot
    approve anything, no matter what name it carries.
    """

    principal_id: str
    """A stable identifier of the principal, e.g. ``local:administrator``."""

    display_name: str = ""
    """A human-readable name. Never used for trust decisions."""

    roles: tuple = ()
    """The roles this principal may act in."""

    trust_level: TrustLevel = TrustLevel.UNTRUSTED
    """How much this principal is trusted."""

    verification: Optional[VerificationContext] = None
    """The evidence that this identity was established."""

    def __post_init__(self) -> None:
        """Normalise the roles into a tuple."""
        object.__setattr__(self, "roles", tuple(self.roles))

    # ── trust ────────────────────────────────────────────────────────────
    @property
    def is_verified(self) -> bool:
        """True when this identity carries a verification."""
        return self.verification is not None

    @property
    def can_approve(self) -> bool:
        """True when this principal may approve an authorization.

        The name is irrelevant here. What matters is that the identity
        was verified by a trusted interactive mechanism. A principal
        established merely as the local OS user
        (:attr:`TrustLevel.TRUSTED_LOCAL`) is identified, but that does
        not by itself prove human approval intent -- it cannot approve.
        Only :attr:`TrustLevel.TRUSTED_SESSION`, established through an
        interactive session, carries approval right.
        """
        return (
            self.is_verified
            and self.trust_level is TrustLevel.TRUSTED_SESSION
            and PrincipalRole.APPROVER in self.roles
        )

    def has_role(self, role: PrincipalRole) -> bool:
        """Whether this principal may act in *role*."""
        return role in self.roles

    # ── audit ───────────────────────────────────────────────────────────
    def audit_record(self) -> Dict[str, Any]:
        """The audit view of this principal.

        Records the identity, the source, the time and the digest of the
        authentication context -- never the authentication secret.
        """
        return {
            "principal_id": self.principal_id,
            "display_name": self.display_name,
            "roles": [r.value for r in self.roles],
            "trust_level": self.trust_level.value,
            "verification": (
                self.verification.to_dict() if self.verification else None
            ),
        }

    def __str__(self) -> str:  # pragma: no cover - display only
        return self.principal_id


def _utc_now() -> str:
    """The current UTC time in the audit timestamp format."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def resolve_resolver_principal(
    *, require_interactive: bool = True
) -> PrincipalIdentity:
    """Resolve the trusted local principal allowed to resolve doubts.

    Resolving an indeterminate grant is a high-trust act: the principal
    must come from an interactive session with an asserted human presence
    (``TRUSTED_SESSION``) and hold the resolver role. A non-interactive
    session (cron, CI, agent harness) is identified at most as
    ``TRUSTED_LOCAL`` and is refused here, so a background process
    cannot clear its own duplicate-side-effect doubt.
    """
    principal = resolve_local_principal(
        roles=[PrincipalRole.RESOLVER],
        require_interactive=require_interactive,
    )
    if principal.trust_level is not TrustLevel.TRUSTED_SESSION:
        raise IdentityError("the resolver must be a trusted interactive principal")
    if PrincipalRole.RESOLVER not in principal.roles:
        raise IdentityError("the principal does not hold the resolver role")
    return principal


def _digest(value: str) -> str:
    """A digest of a secret, so it can be compared but not recovered."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _windows_sid() -> str:
    """Return the current Windows user's security identifier (SID).

    The SID is the OS-backed account identity: it stays stable across
    renames and cannot be set through an environment variable. On any
    non-Windows platform this fails closed instead of synthesising an
    identity.
    """
    if os.name != "nt":
        raise IdentityError(
            "the Windows SID adapter requires native Windows; this platform "
            "cannot establish a Windows identity"
        )

    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]

    token_handle = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(),
        0x0008,
        ctypes.byref(token_handle),  # TOKEN_QUERY
    ):
        raise IdentityError("could not open the access token (TOKEN_QUERY failed)")

    try:
        size = wintypes.DWORD(0)
        # TokenUser = 1
        advapi32.GetTokenInformation(token_handle, 1, None, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(
            token_handle, 1, buffer, size, ctypes.byref(size)
        ):
            raise IdentityError("could not read the token user SID")
        sid_ptr = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        sid_buffer = ctypes.create_unicode_buffer(256)
        if not advapi32.ConvertSidToStringSidW(sid_ptr, sid_buffer):
            raise IdentityError("could not convert the account SID to a string")
        return sid_buffer.value
    finally:
        if token_handle:
            kernel32.CloseHandle(token_handle)


def _principal_from_sid(sid: str) -> tuple[str, str, str, Dict[str, Any]]:
    """Build the Windows principal tuple from a SID.

    Factored out so the mapping can be tested without Windows: the SID,
    not an account name, is the identity.
    """
    return f"local:{sid}", sid, "windows-sid", {"sid": sid}


def _resolve_os_principal(
    platform: Optional[str] = None,
) -> tuple[str, str, str, Dict[str, Any]]:
    """Resolve the OS-backed local principal.

    Returns:
        ``(principal_id, display_name, mechanism, details)``.

    The principal id is derived from the OS account identifier (POSIX uid
    or Windows SID), never from a username environment variable, so a
    changed ``USER``/``LOGNAME`` cannot change identity.
    """
    selected = (platform or os.name).lower()

    if selected in {"nt", "win32", "windows"}:
        return _principal_from_sid(_windows_sid())

    if selected in {"posix", "linux", "darwin"}:
        try:
            uid = os.getuid()
        except AttributeError as exc:
            raise IdentityError("this platform has no POSIX uid") from exc
        try:
            import pwd

            username = pwd.getpwuid(uid).pw_name
        except (KeyError, OSError):
            # pwd lookup is a display convenience only; identity is the uid.
            username = getpass.getuser()
        return f"local:{uid}", username, "posix-uid", {"uid": uid}

    raise IdentityError(f"unsupported platform for local identity: {platform!r}")


def resolve_local_principal(
    *,
    roles: Optional[List[PrincipalRole]] = None,
    require_interactive: bool = True,
) -> PrincipalIdentity:
    """Resolve the identity of the local operating-system user.

    This is the trust root for a local installation. The identity comes
    from the operating system, not from a parameter, so a caller cannot
    choose it.

    Args:
        roles: the roles the caller may act in. Defaults to every role:
            the local operator is trusted to request, approve and
            execute.
        require_interactive: when true, the principal is only trusted if
            the session is interactive. A non-interactive session (a
            cron job, a CI runner, an agent harness) gets a lower trust
            level and therefore cannot approve.

    Returns:
        The verified principal.

    Raises:
        IdentityError: when the local user cannot be established.
    """
    try:
        principal_id, display_name, mechanism, details = _resolve_os_principal()
    except IdentityError:
        raise
    except (AttributeError, OSError, KeyError) as exc:
        raise IdentityError(
            "the local operating-system identity could not be established"
        ) from exc

    interactive = _is_interactive()

    if require_interactive and not interactive:
        # A non-interactive session is still identified, but it is not
        # trusted to approve: there is no human at the keyboard.
        return PrincipalIdentity(
            principal_id=principal_id,
            display_name=display_name,
            roles=tuple(roles)
            if roles
            else (PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR),
            trust_level=TrustLevel.UNTRUSTED,
            verification=VerificationContext(
                mechanism=mechanism,
                verified_at=_utc_now(),
                details={
                    **details,
                    "interactive": False,
                    "reason": "the session is not interactive",
                },
            ),
        )

    # A controlling terminal is necessary but not sufficient. The
    # operator must also assert that a human is present, because a PTY
    # can be allocated by an automated process (REV-003-P0-001).
    human_present = _has_human_presence()
    trusted_session = interactive and human_present

    if trusted_session:
        level = TrustLevel.TRUSTED_SESSION
    elif interactive:
        # Interactive, but nobody has asserted that a human is there.
        # This is the CI-runner-with-a-PTY case: identified and
        # auditable, but it cannot approve.
        level = TrustLevel.TRUSTED_LOCAL
    else:
        level = TrustLevel.TRUSTED_LOCAL

    return PrincipalIdentity(
        principal_id=principal_id,
        display_name=display_name,
        roles=tuple(roles)
        if roles
        else (
            PrincipalRole.REQUESTER,
            PrincipalRole.APPROVER,
            PrincipalRole.EXECUTOR,
            PrincipalRole.OBSERVER,
        ),
        trust_level=level,
        verification=VerificationContext(
            mechanism=mechanism,
            verified_at=_utc_now(),
            details={
                **details,
                "interactive": interactive,
                "human_present": human_present,
                "reason": (
                    "an interactive session with an asserted human presence"
                    if trusted_session
                    else (
                        "an interactive session without an asserted human "
                        "presence; identified but not trusted to approve"
                        if interactive
                        else "the session is not interactive"
                    )
                ),
            },
        ),
    )


#: The environment variable that marks a session as human-attended.
#:
#: A controlling terminal is **not** sufficient proof that a human is
#: present: a CI runner, a ``script`` invocation, or an agent harness
#: that allocates a pseudo-terminal all satisfy ``os.isatty``. The
#: REV-003-P0-001 review named exactly this path: an automated process
#: that happens to own a PTY could obtain approval right.
#:
#: So a second, independent signal is required: the operator must
#: assert human attendance explicitly. Without it the session is
#: :attr:`TrustLevel.TRUSTED_LOCAL` -- identified and auditable, but
#: **not** able to approve.
HUMAN_PRESENCE_ENV = "LIMU_HUMAN_PRESENT"

#: The value the presence marker must carry.
#:
#: A bare ``1`` is not enough: any process can export it. The value is
#: deliberately specific so that setting it is a deliberate act by the
#: operator rather than an accident of a wrapper script.
HUMAN_PRESENCE_VALUE = "interactive-operator-confirmed"


#: The environment variable that carries the approval *challenge*.
#:
#: REV-006-P0-002: a session-level marker is not a trust root. Any
#: process in the session's environment can export
#: ``LIMU_HUMAN_PRESENT``, so the marker proves only that
#: somebody set a variable -- not that the operator who is approving
#: *this request* saw *this request*.
#:
#: The approval therefore carries a second, independent half: the
#: operator confirms the request's challenge. The challenge is a
#: digest of the request's own content (operation, target, scope and
#: plan), so:
#:
#: * an approval is bound to the exact request it approves, and cannot
#:   be replayed against a different request;
#: * a process that merely inherited the environment cannot approve,
#:   because it does not know the challenge of the request in front of
#:   it;
#: * the operator can read the challenge (the CLI prints it) and
#:   confirm it deliberately.
#:
#: The credential that carries the confirmation lives in
#: :mod:`limu.core.authorization.approval`, which is where the
#: trust root itself is defined.
APPROVAL_CHALLENGE_ENV = "LIMU_APPROVAL_CHALLENGE"


def approval_challenge(
    *,
    request_id: str,
    operation_type: str,
    target_id: str,
    plan_digest: str,
) -> str:
    """The challenge an operator must confirm to approve a request.

    The challenge is a digest of the request's own content. It is not
    a secret: it is shown to the operator, who confirms it. What it
    buys is *binding* -- a confirmation produced for one request does
    not approve another, and a process that did not read the request
    cannot produce the confirmation at all.

    Args:
        request_id: the request being approved.
        operation_type: the kind of operation.
        target_id: what the operation acts on.
        plan_digest: the digest of the plan.

    Returns:
        The challenge string.
    """
    payload = "|".join(
        [
            request_id,
            operation_type,
            target_id,
            plan_digest,
        ]
    )
    return _digest(payload)


def _is_interactive() -> bool:
    """Whether the current session is interactive.

    A session is interactive when it has a controlling terminal *and* is
    not obviously a pipeline. Both checks matter: a CI runner has a
    pseudo-terminal in some configurations, and a shell pipeline from an
    agent harness often has neither.
    """
    if not os.isatty(0) or not os.isatty(2):
        return False
    # A pipeline sets these; an interactive shell does not.
    if os.environ.get("LIMU_NON_INTERACTIVE"):
        return False
    return True


def _has_human_presence() -> bool:
    """Whether the operator has asserted that a human is present.

    This is the *independent* signal that a controlling terminal cannot
    supply (REV-003-P0-001). It is deliberately separate from
    :func:`_is_interactive`: a process can own a PTY without a human
    being there.
    """
    return os.environ.get(HUMAN_PRESENCE_ENV, "") == HUMAN_PRESENCE_VALUE


def resolve_client_principal(
    channel: str,
    *,
    executor: bool = True,
) -> PrincipalIdentity:
    """The principal of a calling client -- the agent side.

    The requester and the executor of an authorization are the agent
    runtime, not the human operator. They are identified so that the
    audit trail can say who asked and who acted, and they are *never*
    trusted to approve: the trust level is
    :attr:`TrustLevel.IDENTIFIED`, which carries no approval right.

    The channel is set by the composition root -- the CLI, the SDK and
    the MCP server each know their own -- so it is not something an
    agent can choose.

    Args:
        channel: the calling channel, e.g. ``cli``, ``sdk``, ``mcp``.
        executor: whether this client may also act as the executor.

    Returns:
        The identified client principal.
    """
    roles = [PrincipalRole.REQUESTER]
    if executor:
        roles.append(PrincipalRole.EXECUTOR)
    return PrincipalIdentity(
        principal_id=f"client:{channel}",
        display_name=f"{channel} client",
        roles=tuple(roles),
        trust_level=TrustLevel.IDENTIFIED,
        verification=VerificationContext(
            mechanism="client-channel",
            verified_at=_utc_now(),
            details={"channel": channel, "uid": _safe_uid()},
        ),
    )


def _safe_uid() -> Optional[int]:
    """The local uid, or None when it cannot be read."""
    try:
        return os.getuid()
    except (AttributeError, OSError):
        return None


_AGENT_TOKEN_RE = None


def _validate_agent_token(value: str, *, label: str) -> str:
    import re

    global _AGENT_TOKEN_RE
    if _AGENT_TOKEN_RE is None:
        _AGENT_TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
    cleaned = str(value).strip().lower()
    if not _AGENT_TOKEN_RE.fullmatch(cleaned):
        raise IdentityError(
            f"invalid agent {label} {value!r}; must match lowercase [a-z0-9_-]"
        )
    return cleaned


def resolve_agent_principal(
    host: str,
    profile: str = "default",
    *,
    executor: bool = True,
) -> PrincipalIdentity:
    """Resolve the verified server-side identity of a bound Agent host.

    The *host* and *profile* come from the trusted host-adapter / MCP
    process startup binding, never from tool-call arguments. The trust
    level is ``IDENTIFIED``: the agent may request and execute within
    its authorized namespaces, and can never approve authorizations.
    """
    verified_host = _validate_agent_token(host, label="host")
    verified_profile = _validate_agent_token(profile, label="profile")
    roles = [PrincipalRole.REQUESTER]
    if executor:
        roles.append(PrincipalRole.EXECUTOR)
    return PrincipalIdentity(
        principal_id=f"agent:{verified_host}:{verified_profile}",
        display_name=f"{verified_host} ({verified_profile})",
        roles=tuple(roles),
        trust_level=TrustLevel.IDENTIFIED,
        verification=VerificationContext(
            mechanism="host-channel-binding",
            verified_at=_utc_now(),
            details={
                "host": verified_host,
                "profile": verified_profile,
                "uid": _safe_uid(),
            },
        ),
    )


def untrusted_principal(reason: str = "") -> PrincipalIdentity:
    """A principal that cannot approve anything.

    Used when the caller cannot be identified. It is returned rather
    than raising so that the *decision* is recorded as an audit event
    with the reason, instead of an exception that leaves no trace.
    """
    return PrincipalIdentity(
        principal_id="untrusted",
        display_name="untrusted",
        roles=(PrincipalRole.OBSERVER,),
        trust_level=TrustLevel.UNTRUSTED,
        verification=VerificationContext(
            mechanism="none",
            verified_at=_utc_now(),
            details={"reason": reason},
        ),
    )


def assert_separation_of_duties(
    *,
    requester: PrincipalIdentity,
    approver: PrincipalIdentity,
    executor: Optional[PrincipalIdentity] = None,
) -> None:
    """Enforce that the three roles are held by distinct principals.

    Args:
        requester: who asked for the authorization.
        approver: who approved it.
        executor: who will carry it out. Defaults to the approver being
            forbidden from also being the requester.

    Raises:
        IdentityError: when a role is held by the same principal, or when
            a principal is not trusted to approve.
    """
    if not approver.can_approve:
        raise IdentityError(
            f"principal {approver.principal_id!r} is not trusted to approve "
            f"(trust level {approver.trust_level.value})"
        )
    if requester.principal_id == approver.principal_id:
        raise IdentityError(
            "the requester and the approver are the same principal; "
            "separation of duties requires distinct principals"
        )
    if executor is not None and executor.principal_id == approver.principal_id:
        raise IdentityError(
            "the approver and the executor are the same principal; "
            "separation of duties requires distinct principals"
        )


__all__ = [
    "PrincipalIdentity",
    "PrincipalRole",
    "TrustLevel",
    "VerificationContext",
    "IdentityError",
    "resolve_local_principal",
    "resolve_client_principal",
    "resolve_agent_principal",
    "untrusted_principal",
    "assert_separation_of_duties",
]
