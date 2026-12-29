"""The provider operations Port.

ADR-003 requires that provider differences be expressed by the adapter,
and SAD-001 §5 requires that the application layer depend only on
abstractions. The :class:`~limu.core.contracts.provider.ProviderPort`
covers identity, health, configuration and banks. This module adds the
*operations* the application layer needs -- backup, restore, deployment,
diagnostics and the end-to-end memory loop -- behind their own Ports.

Each method is declared with the capability it requires, so the
application layer can check :class:`ProviderCapabilities` before it
calls and degrade honestly when the provider cannot do it (ADR-020:
*if isolation cannot be proven, refuse to write*).

The provider adapter implements these methods. The application layer
calls them through the Port and never names a concrete adapter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable


@dataclass
class BackupResult:
    """The outcome of creating a backup."""

    backup_id: str
    path: str
    checksum: str = ""
    restore_verified: bool = False
    detail: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "backup_id": self.backup_id,
            "path": self.path,
            "checksum": self.checksum,
            "restore_verified": self.restore_verified,
            "detail": self.detail,
            "metadata": dict(self.metadata),
        }


@dataclass
class RestoreResult:
    """The outcome of a restore verification."""

    ok: bool
    detail: str = ""
    restore_verified: bool = False
    report: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "ok": self.ok,
            "detail": self.detail,
            "restore_verified": self.restore_verified,
            "report": dict(self.report),
        }


@dataclass
class DeploymentPlan:
    """A description of a deployment, before it is applied."""

    mode: str
    project_name: str
    compose_file: str
    services: List[str] = field(default_factory=list)
    ports: Dict[str, Any] = field(default_factory=dict)
    image: str = ""
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "mode": self.mode,
            "project_name": self.project_name,
            "compose_file": self.compose_file,
            "services": list(self.services),
            "ports": dict(self.ports),
            "image": self.image,
            "error": self.error,
        }


@dataclass
class E2EResult:
    """The outcome of an end-to-end memory loop."""

    stages: List[Dict[str, Any]] = field(default_factory=list)
    cleanup: Dict[str, Any] = field(default_factory=dict)
    detail: str = ""

    @property
    def ok(self) -> bool:
        """True when every stage ran and succeeded.

        A stage that did not run (``not_checked``) is not a PASS and
        makes the overall result not fully verified (REV-007-F11).
        """
        return bool(self.stages) and all(
            stage.get("ok") and not stage.get("not_checked") for stage in self.stages
        )

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "stages": list(self.stages),
            "cleanup": dict(self.cleanup),
            "detail": self.detail,
        }


@runtime_checkable
class ProviderOperationsPort(Protocol):
    """Operations a provider supports, behind a capability contract."""

    def create_backup(self, *, label: Optional[str] = None) -> BackupResult:
        """Create a backup."""
        ...

    def list_backups(self) -> List[Dict[str, Any]]:
        """List the available backups."""
        ...

    def verify_backups(self) -> List[Dict[str, Any]]:
        """Report the integrity problems of the available backups."""
        ...

    def verify_backup(self, target: str) -> Dict[str, Any]:
        """Verify one backup artifact."""
        ...

    def test_restore(
        self, target: str, *, container_name: str = "hindsight-restore-drill"
    ) -> RestoreResult:
        """Restore into an isolated target and report whether it worked."""
        ...

    def plan_deployment(self, mode: str) -> DeploymentPlan:
        """Compute a deployment plan."""
        ...

    def apply_deployment(self, mode: str) -> Dict[str, Any]:
        """Apply a deployment plan."""
        ...

    def recall_memory(
        self,
        *,
        bank_id: str,
        query: str,
        budget: str = "mid",
    ) -> Dict[str, Any]:
        """Recall facts from *bank_id*."""
        ...

    def retain_memory(
        self,
        *,
        bank_id: str,
        content: str,
        context: str = "general",
        tags: Optional[List[str]] = None,
        async_write: bool = False,
    ) -> Dict[str, Any]:
        """Store one memory item into *bank_id*."""
        ...

    def update_memory(
        self,
        *,
        bank_id: str,
        memory_id: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Update or invalidate one memory unit in *bank_id*."""
        ...

    def run_e2e(
        self,
        *,
        bank_id: str,
        host: str,
        write_probe: bool,
        cleanup: bool,
        timeout: float,
    ) -> E2EResult:
        """Run the end-to-end memory loop."""
        ...

    def diagnose_status(self, status_code: int, body: str) -> List[Dict[str, Any]]:
        """Classify an observed provider failure."""
        ...

    def deployment_tree(self) -> Dict[str, Any]:
        """Report whether the provider's deployment assets are installed.

        Returns a mapping with ``installed`` (bool), ``compose_file``
        (str) and ``detail`` (str). The check belongs to the provider
        because only the provider knows where its assets live.
        """
        ...


__all__ = [
    "ProviderOperationsPort",
    "BackupResult",
    "RestoreResult",
    "DeploymentPlan",
    "E2EResult",
]
