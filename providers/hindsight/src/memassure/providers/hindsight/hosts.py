"""Host registration for the Hindsight provider distribution.

The host adapters live in the provider distribution because that is
where the knowledge of a host's configuration layout belongs. They are
*registered* with the core's registry rather than imported by the core,
which is what keeps the dependency arrow pointing the right way
(ADR-023 §3).

Importing this module registers the hosts. The CLI does it once at
start-up, so that ``memassure agent check --host hermes`` finds the
Hermes adapter without the core importing it.
"""

from __future__ import annotations

from typing import Callable, Dict

from memassure.core.contracts.host import HostPort
from memassure.core.contracts.registry import register_host


def _hermes() -> HostPort:
    """Build the Hermes adapter."""
    from .host_adapters import HermesAdapter

    return HermesAdapter()


def _cursor() -> HostPort:
    """Build the Cursor adapter."""
    from .host_adapters import CursorAdapter

    return CursorAdapter()


def _codex() -> HostPort:
    """Build the Codex adapter."""
    from .host_adapters import CodexAdapter

    return CodexAdapter()


def _generic_mcp() -> HostPort:
    """Build the generic MCP adapter."""
    from .host_adapters import GenericMcpAdapter

    return GenericMcpAdapter()


#: The hosts this distribution provides.
HOST_FACTORIES: Dict[str, Callable[[], HostPort]] = {
    "hermes": _hermes,
    "cursor": _cursor,
    "codex": _codex,
    "mcp": _generic_mcp,
}


def register_all() -> None:
    """Register every host this distribution provides."""
    for host_id, factory in HOST_FACTORIES.items():
        register_host(host_id, factory)


register_all()


__all__ = ["register_all", "HOST_FACTORIES"]
