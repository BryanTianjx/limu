"""The Evidence Port -- what the executor needs from evidence storage.

MEMASSURE-AUD-002 finding F09: the execution layer directly imported the
concrete :class:`~memassure.core.evidence.store.EvidenceStore`.

This port declares exactly what an execution needs: build an evidence
record and persist it. Nothing else.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Protocol, runtime_checkable


@runtime_checkable
class EvidencePort(Protocol):
    """The evidence boundary an operation crosses when it leaves a trace."""

    def build(
        self,
        *,
        operation_id: str,
        evidence_type: str,
        subject: str,
        status: Any,
        payload: Optional[Dict[str, Any]] = None,
        source: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Build an evidence record without writing it."""
        ...

    def write(self, record: Any) -> Any:
        """Persist an evidence record and return its path or id."""
        ...


__all__ = ["EvidencePort"]
