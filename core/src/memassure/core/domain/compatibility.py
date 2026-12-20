"""Compatibility and version fingerprinting.

MEMASSURE-AUD-001 MA-008 and MA-009 are the two findings about honest
compatibility reporting, and they are related:

* MA-008 -- a declared support range is not a tested one. The audit insists
  on four distinct states so that "we support Hindsight 0.4.x" cannot be
  read as "we ran the test suite against Hindsight 0.4.x".
* MA-009 -- a report that omits the versions it actually ran against
  cannot be reproduced.

So this module provides:

* :class:`CompatibilityState` -- the four-value vocabulary.
* :class:`VersionFingerprint` -- what was actually running, recorded
  field by field, with :attr:`VersionFingerprint.NOT_CHECKED` for anything
  that could not be determined.

The rule that matters: an unknown value is ``NOT_CHECKED``, never a
guess and never a PASS (NEG-028..NEG-032).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional


class CompatibilityState(str, Enum):
    """How well a component version combination is actually known.

    ``DECLARED``    -- the component says it supports this combination.
    ``TESTED``      -- there is a test record for this exact combination.
    ``UNSUPPORTED`` -- the component says it does not support this.
    ``NOT_CHECKED`` -- nobody has established which of the above it is.
    """

    DECLARED = "declared"
    TESTED = "tested"
    UNSUPPORTED = "unsupported"
    NOT_CHECKED = "not_checked"

    @property
    def is_verified(self) -> bool:
        """True only for a combination backed by an actual test record."""
        return self is CompatibilityState.TESTED


#: Sentinel for a fingerprint field that could not be determined.
NOT_CHECKED_VALUE = "NOT_CHECKED"


@dataclass(frozen=True)
class VersionFingerprint:
    """The versions that were actually in play during a run.

    Every field is optional and defaults to :data:`NOT_CHECKED_VALUE`.
    A report built from this structure therefore always states what it
    does *not* know, which is what makes the compatibility matrix
    honest (NEG-031, NEG-032).
    """

    engine_version: str = NOT_CHECKED_VALUE
    cli_version: str = NOT_CHECKED_VALUE
    contract_version: str = NOT_CHECKED_VALUE
    provider_adapter_version: str = NOT_CHECKED_VALUE
    provider_server_version: str = NOT_CHECKED_VALUE
    image_digest: str = NOT_CHECKED_VALUE
    host_version: str = NOT_CHECKED_VALUE
    mcp_version: str = NOT_CHECKED_VALUE
    plugin_version: str = NOT_CHECKED_VALUE
    os_version: str = NOT_CHECKED_VALUE
    docker_version: str = NOT_CHECKED_VALUE
    deployment_topology: str = NOT_CHECKED_VALUE
    model_provider: str = NOT_CHECKED_VALUE
    model_name: str = NOT_CHECKED_VALUE
    tested_at: str = NOT_CHECKED_VALUE
    operation_id: str = NOT_CHECKED_VALUE
    evidence_id: str = NOT_CHECKED_VALUE
    extras: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        data: Dict[str, Any] = {
            "engine_version": self.engine_version,
            "cli_version": self.cli_version,
            "contract_version": self.contract_version,
            "provider_adapter_version": self.provider_adapter_version,
            "provider_server_version": self.provider_server_version,
            "image_digest": self.image_digest,
            "host_version": self.host_version,
            "mcp_version": self.mcp_version,
            "plugin_version": self.plugin_version,
            "os_version": self.os_version,
            "docker_version": self.docker_version,
            "deployment_topology": self.deployment_topology,
            "model_provider": self.model_provider,
            "model_name": self.model_name,
            "tested_at": self.tested_at,
            "operation_id": self.operation_id,
            "evidence_id": self.evidence_id,
        }
        if self.extras:
            data["extras"] = dict(self.extras)
        return data

    @property
    def has_all_required(self) -> bool:
        """True when every mandatory fingerprint field is known.

        A missing mandatory field means the report cannot claim a complete
        compatibility verification (NEG-031).
        """
        required = (
            self.engine_version,
            self.cli_version,
            self.contract_version,
            self.provider_adapter_version,
            self.provider_server_version,
            self.os_version,
            self.tested_at,
            self.operation_id,
        )
        return all(v != NOT_CHECKED_VALUE and v for v in required)


@dataclass(frozen=True)
class CompatibilityEntry:
    """One row of the compatibility matrix."""

    component: str
    supported_range: str
    observed_version: str
    state: CompatibilityState
    evidence_ref: Optional[str] = None
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "component": self.component,
            "supported_range": self.supported_range,
            "observed_version": self.observed_version,
            "state": self.state.value,
            "evidence_ref": self.evidence_ref,
            "note": self.note,
        }


@dataclass
class CompatibilityMatrix:
    """A collection of compatibility entries plus a summary verdict.

    The matrix never upgrades a state on its own. A row becomes
    ``TESTED`` only when a test record says so; the constructor keeps
    ``DECLARED`` and ``NOT_CHECKED`` apart.
    """

    entries: list[CompatibilityEntry] = field(default_factory=list)

    def add(self, entry: CompatibilityEntry) -> "CompatibilityMatrix":
        """Append an entry."""
        self.entries.append(entry)
        return self

    def state_for(self, component: str) -> CompatibilityState:
        """The recorded state for *component*, or NOT_CHECKED if absent."""
        for entry in self.entries:
            if entry.component == component:
                return entry.state
        return CompatibilityState.NOT_CHECKED

    @property
    def all_tested(self) -> bool:
        """True only when every row is backed by a test record."""
        return bool(self.entries) and all(
            e.state is CompatibilityState.TESTED for e in self.entries
        )

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "entries": [e.to_dict() for e in self.entries],
            "all_tested": self.all_tested,
        }


__all__ = [
    "CompatibilityState",
    "VersionFingerprint",
    "CompatibilityEntry",
    "CompatibilityMatrix",
    "NOT_CHECKED_VALUE",
]
