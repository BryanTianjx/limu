"""The Policy Port -- what the executor needs from execution policy.

MEMASSURE-AUD-002 finding F09: the execution layer directly imported the
concrete :class:`~memassure.core.policy.ExecutionPolicy`.

This port declares exactly what an execution needs: whether a mode may
be entered at all, and whether it needs an authorization grant.
Nothing else.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class PolicyPort(Protocol):
    """The execution policy boundary."""

    def validate_mode(self, mode: str) -> None:
        """Raise when *mode* is not permitted."""
        ...

    def requires_grant(self, mode: str) -> bool:
        """Whether *mode* needs an authorization grant."""
        ...


__all__ = ["PolicyPort"]
