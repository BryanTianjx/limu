"""Host registry -- the seam between the core and the agent hosts.

ADR-014 requires a separate adapter per host, and SAD-001 §5 requires
that the application layer not import an adapter. The resolution is a
registry: the host implementations register themselves, and the core
resolves a host id through the registry.

The registry lives in the core because it is part of the *contract*,
not of any host. A host implementation (in an integration distribution)
calls :func:`register_host` at import time, and the core looks the host
up by id.

The fallback for an unregistered host is the generic adapter in
:mod:`memassure.core.application.hosts`, which reports
``NOT_CHECKED`` rather than pretending the host is healthy.
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional

from memassure.core.contracts.host import HostPort

#: The registry of host adapters, keyed by host id.
_REGISTRY: Dict[str, Callable[[], HostPort]] = {}


def register_host(host_id: str, factory: Callable[[], HostPort]) -> None:
    """Register a host adapter factory.

    Args:
        host_id: the host identifier, e.g. ``hermes``.
        factory: a callable that returns the adapter. A factory rather
            than an instance, so that a host whose configuration path
            depends on the environment is resolved at use time.
    """
    _REGISTRY[host_id] = factory


def unregister_host(host_id: str) -> None:
    """Remove a host adapter from the registry."""
    _REGISTRY.pop(host_id, None)


def registered_hosts() -> List[str]:
    """The host ids that have an adapter registered."""
    return sorted(_REGISTRY)


def resolve_host(host_id: str) -> Optional[HostPort]:
    """Build the adapter for *host_id*, or ``None`` if there is none."""
    factory = _REGISTRY.get(host_id)
    if factory is None:
        return None
    return factory()


__all__ = [
    "register_host",
    "unregister_host",
    "registered_hosts",
    "resolve_host",
]
