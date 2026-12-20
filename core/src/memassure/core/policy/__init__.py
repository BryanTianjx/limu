"""Policy -- the rules that must hold no matter which entry point asks.

SAD-001 §8.1 defines the execution modes; this module turns them into
enforceable rules. The important property is that the rules live *here*,
not in the CLI: the CLI, the MCP server, the SDK and a Plugin all resolve
to the same policy object, which is what MA-005 and NEG-018 demand.

Two policies are implemented:

* :class:`ExecutionPolicy` -- what a given mode is permitted to do, and
  whether an authorization grant is required.
* :class:`GovernancePolicy` -- bank-level recording rules (who may write
  what into a memory bank). This is the local governance layer of the
  three-layer boundary: desired state (manifest), server state (mission)
  and governance state (ownership / exclusions / recording policy) are
  distinct, and only the third is enforced locally.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List

from memassure.core.domain.operation import ExecutionMode


class PolicyError(RuntimeError):
    """Raised when a policy forbids an operation."""


@dataclass(frozen=True)
class ExecutionPolicy:
    """What each execution mode permits.

    ``read_only`` never mutates. ``plan`` computes and never mutates.
    ``apply`` mutates and therefore requires a valid grant.
    ``isolated_test`` mutates, but only inside a verified isolated
    target, and still requires a grant (ADR-020).
    """

    require_grant_for_apply: bool = True
    require_grant_for_isolated_test: bool = True
    allow_read_only: bool = True
    allow_plan: bool = True
    allow_apply: bool = True
    allow_isolated_test: bool = True
    require_isolation_for_test: bool = True

    def mode_allowed(self, mode: ExecutionMode) -> bool:
        """Whether *mode* may be entered at all."""
        return {
            ExecutionMode.READ_ONLY: self.allow_read_only,
            ExecutionMode.PLAN: self.allow_plan,
            ExecutionMode.APPLY: self.allow_apply,
            ExecutionMode.ISOLATED_TEST: self.allow_isolated_test,
        }[mode]

    def requires_grant(self, mode: ExecutionMode) -> bool:
        """Whether *mode* needs an authorization grant."""
        if mode is ExecutionMode.APPLY:
            return self.require_grant_for_apply
        if mode is ExecutionMode.ISOLATED_TEST:
            return self.require_grant_for_isolated_test
        return False

    def validate_mode(self, mode: ExecutionMode) -> None:
        """Raise if *mode* is not permitted.

        Raises:
            PolicyError: when the mode is disabled by policy.
        """
        if not self.mode_allowed(mode):
            raise PolicyError(f"execution mode {mode.value!r} is not permitted")

    def assert_isolation(self, isolated: bool, target: str) -> None:
        """Require a verified isolated target before a test write.

        ADR-020: if isolation cannot be proven, the operation must refuse
        to write rather than proceed and hope (NEG-014, NEG-017).

        Raises:
            PolicyError: when *isolated* is False.
        """
        if self.require_isolation_for_test and not isolated:
            raise PolicyError(
                f"target {target!r} is not a verified isolated target; "
                "refusing to write (ADR-020)"
            )

    def assert_production_target(
        self, target: str, *, specially_approved: bool
    ) -> None:
        """Refuse a production target unless it was separately approved.

        Raises:
            PolicyError: when the target is production and no special
                approval was given.
        """
        if not specially_approved and _looks_production(target):
            raise PolicyError(
                f"target {target!r} looks like a production bank; "
                "writing to it requires a dedicated approval"
            )


_PRODUCTION_MARKERS = (
    "prod",
    "production",
    "personal-bryan",
    "live",
)


def _looks_production(target: str) -> bool:
    """Heuristic marker check for production-looking bank ids."""
    lowered = (target or "").lower()
    return any(marker in lowered for marker in _PRODUCTION_MARKERS)


@dataclass
class GovernancePolicy:
    """Bank-level recording rules, enforced locally.

    These rules are *declarative*: they come from a bank's manifest and
    are evaluated by this module. The memory server does not enforce them
    and neither should pretend to -- the ``drift`` output distinguishes
    server-managed fields from locally managed ones for exactly that
    reason.
    """

    bank_id: str = ""
    owner: str = ""
    scope: List[str] = field(default_factory=list)
    exclusions: List[str] = field(default_factory=list)
    recording_policy: str = ""
    write_allowed: bool = True
    read_allowed: bool = True

    @classmethod
    def from_manifest(cls, manifest: Dict[str, Any]) -> "GovernancePolicy":
        """Build a policy from a bank manifest.

        The manifest's ``governance`` block is where the local rules live.
        """
        gov = manifest.get("governance", {}) or {}
        return cls(
            bank_id=manifest.get("bank_id", ""),
            owner=gov.get("ownership", "") or gov.get("owner", ""),
            scope=list(gov.get("scope", []) or []),
            exclusions=list(gov.get("exclusions", []) or []),
            recording_policy=gov.get("recording_policy", "") or "",
        )

    def admits_write(self, actor: str, content: str) -> "GovernanceDecision":
        """Decide whether *actor* may write *content* into this bank."""
        if not self.write_allowed:
            return GovernanceDecision.deny("the bank does not accept writes")
        for pattern in self.exclusions:
            if pattern and re.search(pattern, content, re.IGNORECASE):
                return GovernanceDecision.deny(
                    f"content matches an exclusion pattern: {pattern}"
                )
        if self.scope:
            if not any(re.search(p, content, re.IGNORECASE) for p in self.scope):
                return GovernanceDecision.deny(
                    "content is outside the bank's declared recording scope"
                )
        return GovernanceDecision.allow("write admitted by local governance policy")

    def admits_read(self, actor: str) -> "GovernanceDecision":
        """Decide whether *actor* may read from this bank."""
        if not self.read_allowed:
            return GovernanceDecision.deny("the bank does not accept reads")
        return GovernanceDecision.allow("read admitted by local governance policy")

    def scope_summary(self) -> Dict[str, Any]:
        """A summary of the declared rules, for reports."""
        return {
            "bank_id": self.bank_id,
            "owner": self.owner,
            "scope": list(self.scope),
            "exclusions": list(self.exclusions),
            "recording_policy": self.recording_policy,
        }


@dataclass
class GovernanceDecision:
    """The outcome of a governance evaluation."""

    allowed: bool
    reason: str
    rule: str = ""

    @classmethod
    def allow(cls, reason: str, rule: str = "") -> "GovernanceDecision":
        """Build an allowing decision."""
        return cls(allowed=True, reason=reason, rule=rule)

    @classmethod
    def deny(cls, reason: str, rule: str = "") -> "GovernanceDecision":
        """Build a refusing decision."""
        return cls(allowed=False, reason=reason, rule=rule)

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {"allowed": self.allowed, "reason": self.reason, "rule": self.rule}


__all__ = [
    "ExecutionPolicy",
    "GovernancePolicy",
    "GovernanceDecision",
    "PolicyError",
]
