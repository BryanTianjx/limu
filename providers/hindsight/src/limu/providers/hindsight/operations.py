"""The Hindsight adapter for the provider operations Port.

The upstream toolkit's backup, restore, deployment, diagnostics and E2E
machinery becomes reachable through the Port from here. The application
layer calls these methods; it never names this module.

The conversions are deliberate:

* the upstream backup artifact becomes a :class:`BackupResult` with
  ``restore_verified=False``. Integrity is not restorability, and the
  field says so.
* the upstream restore drill becomes a :class:`RestoreResult` whose
  ``restore_verified`` is set only when the drill actually succeeded.
* the upstream memory loop becomes an :class:`E2EResult` whose cleanup
  outcome is carried separately, so a cleanup failure cannot be hidden
  behind an otherwise successful run.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from limu.core.contracts.operations import (
    BackupResult,
    DeploymentPlan,
    E2EResult,
    RestoreResult,
)

from .settings import (
    api_url_for_mode,
    get_compose_file,
    get_project_name,
    settings,
)


class HindsightOperations:
    """The Hindsight implementation of the provider operations Port."""

    def __init__(self, *, mode: Optional[str] = None) -> None:
        """Create the adapter.

        Args:
            mode: the deployment profile. Defaults to the ambient mode.
        """
        self.mode = mode or settings.mode
        self.api_url = (
            api_url_for_mode(self.mode)
            if mode in {"basic", "production"}
            else settings.api_url
        )
        # Allow environment override for external/forwarded Hindsight instances
        # running on a non-default port (e.g. 18888 instead of 8888).
        override = (
            os.environ.get("HINDSIGHT_API_URL")
            or os.environ.get("LIMU_API_URL")
            or ""
        ).strip()
        if override:
            self.api_url = override

    # ── backup ───────────────────────────────────────────────────────────
    def create_backup(self, *, label: Optional[str] = None) -> BackupResult:
        """Create a backup of the deployment."""
        from .backup import BackupManager

        manager = BackupManager(mode=self.mode)
        artifact = manager.create(label=label)
        data = artifact.to_dict()
        # The artifact reports ``directory`` and ``artifact``; it has no
        # ``backup_id`` or ``path``. The identifier is the directory name.
        directory = str(data.get("directory", ""))
        return BackupResult(
            backup_id=Path(directory).name if directory else "",
            path=str(data.get("artifact", "")),
            checksum=str(data.get("checksum", "") or ""),
            restore_verified=bool(data.get("restore_verified", False)),
            detail="backup created; restorability was not tested",
            metadata=data,
        )

    def list_backups(self) -> List[Dict[str, Any]]:
        """List the available backups."""
        from .backup import BackupManager

        manager = BackupManager(mode=self.mode)
        out: List[Dict[str, Any]] = []
        for artifact in manager.list_backups():
            data = artifact.to_dict()
            directory = str(data.get("directory", ""))
            out.append(
                {
                    "backup_id": Path(directory).name if directory else "",
                    "path": str(data.get("artifact", "")),
                    "directory": directory,
                    "checksum": data.get("checksum"),
                    "size_bytes": data.get("size_bytes", 0),
                    "restore_verified": bool(data.get("restore_verified", False)),
                }
            )
        return out

    def verify_backups(self) -> List[Dict[str, Any]]:
        """Report the integrity problems of the available backups."""
        from .backup import BackupManager

        manager = BackupManager(mode=self.mode)
        return manager.problems()

    def verify_backup(self, target: str) -> Dict[str, Any]:
        """Verify one backup artifact."""
        from pathlib import Path

        from .restore import RestoreManager

        restorer = RestoreManager(mode=self.mode)
        report = restorer.verify(Path(target))
        # The verification report states the outcome as ``checksum_ok``
        # and ``manifest_ok``; it has no ``valid`` key. The integrity
        # verdict is the conjunction of the two, and restorability stays
        # false unless a drill proved it.
        report["valid"] = bool(
            report.get("checksum_ok", False) and report.get("manifest_ok", False)
        )
        report["reason"] = str(
            report.get("checksum_error", "")
            or report.get("manifest_error", "")
            or (
                "checksum and manifest agree"
                if report["valid"]
                else "the backup did not verify"
            )
        )
        report["restore_verified"] = bool(report.get("restore_verified", False))
        return report

    def test_restore(
        self,
        target: str,
        *,
        container_name: str = "hindsight-restore-drill",
        backup_dir: Optional[str] = None,
    ) -> RestoreResult:
        """Restore into an isolated container and report whether it worked."""
        from pathlib import Path

        from .restore import RestoreManager

        restorer = RestoreManager(mode=self.mode)
        target_path = Path(backup_dir) if backup_dir else Path(target)
        report = restorer.drill(target_path, container_name=container_name)
        # The drill report states the outcome as ``restore_verified``; it
        # has no ``ok`` key. Reading ``ok`` would always yield False and
        # a successful drill would be reported as a failure.
        ok = bool(report.get("restore_verified", False))
        detail = str(
            report.get("error", "")
            or ("the restore drill succeeded" if ok else "the restore drill failed")
        )
        return RestoreResult(
            ok=ok,
            detail=detail,
            restore_verified=ok,
            report=report,
        )

    # ── deployment ───────────────────────────────────────────────────────
    def plan_deployment(self, mode: str) -> DeploymentPlan:
        """Compute the deployment plan for *mode*."""
        plan = DeploymentPlan(
            mode=mode,
            project_name=get_project_name(mode),
            compose_file="",
            services=[],
        )
        try:
            compose_path = get_compose_file(mode)
        except Exception as exc:  # noqa: BLE001 - a missing tree is a finding
            plan.error = str(exc)
            return plan

        plan.compose_file = str(compose_path)
        try:
            import yaml

            compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - a broken file is a finding
            plan.error = str(exc)
            return plan

        services = (compose or {}).get("services", {}) or {}
        plan.services = sorted(services.keys())
        for name, spec in services.items():
            ports = (spec or {}).get("ports", []) or []
            if ports:
                plan.ports[name] = ports
            image = (spec or {}).get("image")
            if image and not plan.image:
                plan.image = image
        return plan

    def apply_deployment(self, mode: str) -> Dict[str, Any]:
        """Start the Compose project for *mode*."""
        from .command import compose_up_cmd

        compose_up_cmd(get_compose_file(mode), get_project_name(mode))
        return {
            "mode": mode,
            "project_name": get_project_name(mode),
            "started": True,
        }

    # ── e2e ──────────────────────────────────────────────────────────────
    def run_e2e(
        self,
        *,
        bank_id: str,
        host: str,
        write_probe: bool,
        cleanup: bool,
        timeout: float,
        base_url: str = "",
    ) -> E2EResult:
        """Run the end-to-end memory loop."""
        from .e2e import run_memory_loop

        url = base_url or self.api_url
        result = run_memory_loop(
            base_url=url,
            bank_id=bank_id,
            client=host,
            write_probe=write_probe,
            cleanup=cleanup,
            timeout=timeout,
        )
        data = result.to_dict()

        # The upstream result reports the cleanup as a *stage* plus a
        # ``cleaned`` flag; it does not carry a separate ``cleanup``
        # mapping. Reading ``data["cleanup"]`` would therefore always
        # yield an empty dict, and a failed cleanup would be reported as
        # a clean pass -- exactly what ADR-020 forbids. The cleanup
        # stage is lifted out here so the application layer can report
        # it as its own evidence.
        stages = list(data.get("stages", []) or [])
        cleanup_stage: Dict[str, Any] = {}
        for stage in stages:
            if stage.get("name") == "cleanup":
                cleanup_stage = dict(stage)
                break

        cleaned = bool(data.get("cleaned", False))
        cleanup_info: Dict[str, Any] = {
            "ok": cleaned,
            "detail": cleanup_stage.get("detail", ""),
            "requested": cleanup,
        }
        if cleanup and not cleanup_stage:
            # Cleanup was requested but no cleanup stage ran. That is a
            # gap in the evidence, not a success.
            cleanup_info["ok"] = False
            cleanup_info["detail"] = "cleanup was requested but no cleanup stage ran"

        return E2EResult(
            stages=stages,
            cleanup=cleanup_info,
            detail=str(data.get("detail", "") or ""),
        )

    # ── environment ──────────────────────────────────────────────────────
    def deployment_tree(self) -> Dict[str, Any]:
        """Report whether the deployment assets are installed."""
        try:
            compose_path = get_compose_file(self.mode)
        except Exception as exc:  # noqa: BLE001 - a missing tree is a finding
            return {"installed": False, "compose_file": "", "detail": str(exc)}
        return {
            "installed": True,
            "compose_file": str(compose_path),
            "detail": str(compose_path),
        }

    # ── shared memory operations ─────────────────────────────────────────
    def _client(self, *, base_url: str = "", timeout: float = 60.0) -> Any:
        from .client import HindsightClient

        return HindsightClient(base_url=base_url or self.api_url, timeout=timeout)

    def recall_memory(
        self,
        *,
        bank_id: str,
        query: str,
        budget: str = "mid",
    ) -> Dict[str, Any]:
        """Recall facts from *bank_id* via Hindsight REST."""
        return self._client().recall(bank_id=bank_id, query=query, budget=budget)

    def retain_memory(
        self,
        *,
        bank_id: str,
        content: str,
        context: str = "general",
        tags: Optional[List[str]] = None,
        async_write: bool = False,
    ) -> Dict[str, Any]:
        """Retain a memory item into *bank_id* via Hindsight REST."""
        return self._client().retain(
            bank_id=bank_id,
            content=content,
            context=context,
            tags=tags,
            async_=async_write,
        )

    def update_memory(
        self,
        *,
        bank_id: str,
        memory_id: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Update or invalidate a memory unit in *bank_id* via Hindsight REST."""
        return self._client().update_memory(
            bank_id=bank_id,
            memory_id=memory_id,
            payload=payload,
        )

    # ── diagnostics ──────────────────────────────────────────────────────
    def diagnose_status(self, status_code: int, body: str = "") -> List[Dict[str, Any]]:
        """Classify an observed provider failure."""
        from .health import run_diagnostics

        items = run_diagnostics(mode=self.mode, status_code=status_code, body=body)
        return [item.to_dict() for item in items]


__all__ = ["HindsightOperations"]
