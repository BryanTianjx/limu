"""Host discovery -- the seam between the core and an agent host.

ADR-014 requires a separate adapter per host. This module resolves a
host id to an adapter through the *registry* in
:mod:`memassure.core.contracts.registry`, so the core never imports a
host implementation.

The fallback is a *generic* adapter that reports the host as unknown
rather than pretending. That matters: an unknown host is
``NOT_CHECKED``, not a PASS.
"""

from __future__ import annotations

from typing import Any, Dict, List

from memassure.core.contracts.host import HostPort
from memassure.core.contracts.registry import (
    registered_hosts,
    register_host,
    resolve_host,
)


def discover_host(host: str) -> HostPort:
    """Return the adapter for *host*.

    Args:
        host: the host id, e.g. ``hermes``, ``cursor``, ``codex``.

    Returns:
        The host adapter, or the generic adapter when the host is not
        registered.
    """
    adapter = resolve_host(host)
    if adapter is not None:
        return adapter
    return _GenericHostAdapter(host)


def available_hosts() -> List[str]:
    """The host ids this installation knows about."""
    return registered_hosts()


class _GenericHostAdapter:
    """A host adapter for a host nothing is known about.

    It reports ``NOT_CHECKED`` for everything, because an unexamined
    host is not a healthy host.
    """

    def __init__(self, host_id: str) -> None:
        self._host_id = host_id

    @property
    def host_id(self) -> str:
        """The host id."""
        return self._host_id

    def discover(self) -> Any:
        """Report the host as not present."""
        from memassure.core.contracts.host import HostCapabilities, HostInfo

        return HostInfo(
            host_id=self._host_id,
            version="",
            capabilities=HostCapabilities(),
            detail=f"no adapter is registered for host {self._host_id!r}",
        )

    def check_integration(self, provider_endpoint: str) -> List[Any]:
        """Report the integration as not checked."""
        from memassure.core.contracts.host import HostCheck
        from memassure.core.domain.check import CheckResult

        return [
            HostCheck(
                name="integration",
                result=CheckResult.NOT_CHECKED,
                detail=(
                    f"host {self._host_id!r} has no registered adapter; "
                    "the integration was not checked"
                ),
            )
        ]

    def install_skill(self, skill_dir: str, *, dry_run: bool = False) -> Dict[str, Any]:
        """Refuse to install into an unknown host."""
        return {
            "installed": False,
            "reason": f"no adapter is registered for host {self._host_id!r}",
            "dry_run": dry_run,
        }


__all__ = ["discover_host", "available_hosts", "register_host"]
