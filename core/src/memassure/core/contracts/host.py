"""The agent-host Port.

ADR-014 requires a *separate* host adapter per host, each with its own
compatibility declaration. Hosts differ in how they install skills, how
they configure MCP servers and how they express plugin metadata, so the
core must not assume a single native mechanism.

The Port therefore asks the host what it supports rather than telling it
what to do:

* :meth:`HostPort.discover` -- what the host is and which version it is.
* :meth:`HostPort.supports` -- which native mechanisms are available.
* :meth:`HostPort.install_skill` -- install using the host's own
  mechanism, if it has one.

ADR-012 adds the rule that a skill must pass the host's *native* format
validation. A host that does not understand a non-standard metadata field
must still accept the skill, so extra metadata is optional by contract
(NEG-025).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

from memassure.core.domain.check import CheckResult


@dataclass(frozen=True)
class HostCapabilities:
    """Which native mechanisms a host actually offers."""

    skill_install: bool = False
    """The host can install a skill directory natively."""

    mcp_config: bool = False
    """The host can register an MCP server."""

    plugin_install: bool = False
    """The host has a plugin/package mechanism."""

    native_metadata: bool = False
    """The host understands arbitrary skill metadata fields."""


@dataclass
class HostInfo:
    """What was discovered about a host."""

    host_id: str
    version: str = ""
    capabilities: HostCapabilities = field(default_factory=HostCapabilities)
    config_path: Optional[str] = None
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "host_id": self.host_id,
            "version": self.version,
            "capabilities": {
                "skill_install": self.capabilities.skill_install,
                "mcp_config": self.capabilities.mcp_config,
                "plugin_install": self.capabilities.plugin_install,
                "native_metadata": self.capabilities.native_metadata,
            },
            "config_path": self.config_path,
            "detail": self.detail,
        }


@dataclass
class HostCheck:
    """One integration check against a host."""

    name: str
    result: CheckResult
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "name": self.name,
            "result": self.result.value,
            "detail": self.detail,
        }


@runtime_checkable
class HostPort(Protocol):
    """The seam every agent host implements."""

    @property
    def host_id(self) -> str:
        """Stable identifier, e.g. ``hermes``."""
        ...

    def discover(self) -> HostInfo:
        """Discover the host: presence, version, native mechanisms."""
        ...

    def check_integration(self, provider_endpoint: str) -> List[HostCheck]:
        """Check how the host is wired to a memory provider."""
        ...

    def install_skill(self, skill_dir: str, *, dry_run: bool = False) -> Dict[str, Any]:
        """Install a skill using the host's native mechanism."""
        ...


__all__ = [
    "HostPort",
    "HostCapabilities",
    "HostInfo",
    "HostCheck",
]
