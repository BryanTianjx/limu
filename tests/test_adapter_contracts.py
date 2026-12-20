"""Adapter shape contracts.

The provider adapter translates the upstream toolkit's data structures
into the core's. A translation that reads a key the upstream structure
does not have does not fail loudly -- it silently produces an empty
value. That is how "a successful restore drill is reported as a
failure" and "a failed cleanup is reported as a clean pass" happen.

These tests pin the *shape* of each translation, so that a change in
the upstream structure breaks a test rather than a report.

They run against the upstream modules directly, with no deployment
needed: the assertions are about the contract between the adapter and
the upstream data, not about a live system.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from memassure.providers.hindsight import operations as ops_module
from memassure.providers.hindsight.adapter import HindsightProvider


def _source_of(obj: object) -> str:
    """The source of a function or method."""
    return inspect.getsource(obj)


# ── the upstream result shapes the adapter depends on ──────────────────


def test_the_upstream_drill_report_states_restore_verified() -> None:
    """The drill report has no ``ok`` key; the adapter must not read one."""
    from memassure.providers.hindsight.restore import RestoreManager

    source = _source_of(RestoreManager.drill)
    assert '"restore_verified"' in source, (
        "the drill report is expected to state restore_verified; the "
        "adapter reads that key"
    )
    # The report may nest an "ok" (the preflight sub-report does), but it
    # must not carry a *direct* top-level "ok": the adapter reads the top
    # level, and a nested one would be a different thing entirely.
    import re

    initial = source.split("report_out: Dict[str, Any]")[1]
    # Direct top-level keys are the ones at eight spaces of indentation.
    direct_keys = re.findall(r'^ {8}"([a-z_]+)":', initial, re.MULTILINE)
    assert "ok" not in direct_keys, (
        "the drill report is not expected to carry a top-level 'ok' key; "
        f"its direct keys are {direct_keys}"
    )


def test_the_upstream_verification_report_states_checksum_and_manifest() -> None:
    """The verification report states checksum_ok and manifest_ok."""
    from memassure.providers.hindsight.restore import RestoreManager

    source = _source_of(RestoreManager.verify)
    assert '"checksum_ok"' in source
    assert '"manifest_ok"' in source
    assert '"restore_verified"' in source


def test_the_upstream_backup_artifact_states_directory_and_artifact() -> None:
    """The backup artifact has no ``backup_id`` or ``path`` key."""
    from memassure.providers.hindsight.backup import BackupArtifact

    source = _source_of(BackupArtifact.to_dict)
    assert '"directory"' in source
    assert '"artifact"' in source
    assert '"backup_id"' not in source
    assert '"path"' not in source


def test_the_upstream_health_report_has_no_top_level_version() -> None:
    """The health report carries no top-level version; the check does."""
    from memassure.providers.hindsight.diagnostics import HealthReport

    source = _source_of(HealthReport.to_dict)
    assert '"version"' not in source


def test_the_upstream_memory_loop_reports_the_cleanup_as_a_stage() -> None:
    """The cleanup outcome is a stage plus a flag, not a mapping."""
    from memassure.providers.hindsight.e2e import MemoryLoopResult

    source = _source_of(MemoryLoopResult.to_dict)
    assert '"cleaned"' in source
    assert '"stages"' in source
    assert '"cleanup"' not in source


# ── the adapter's own contract ──────────────────────────────────────────


def test_the_adapter_derives_the_backup_id_from_the_directory() -> None:
    """The adapter must derive the id, because the artifact has none."""
    source = _source_of(ops_module.HindsightOperations.create_backup)
    assert 'data.get("directory"' in source
    assert 'data.get("backup_id"' not in source


def test_the_adapter_derives_the_integrity_verdict_from_both_checks() -> None:
    """The integrity verdict is the conjunction of the two checks."""
    source = _source_of(ops_module.HindsightOperations.verify_backup)
    assert "checksum_ok" in source
    assert "manifest_ok" in source


def test_the_adapter_lifts_the_cleanup_stage_out_of_the_stages() -> None:
    """The cleanup must be lifted, not read from a non-existent key."""
    source = _source_of(ops_module.HindsightOperations.run_e2e)
    assert 'stage.get("name") == "cleanup"' in source
    assert 'data.get("cleanup"' not in source


def test_the_adapter_does_not_read_a_bare_ok_from_the_drill_report() -> None:
    """The drill verdict must come from ``restore_verified``."""
    source = _source_of(ops_module.HindsightOperations.test_restore)
    assert 'report.get("restore_verified"' in source
    assert 'report.get("ok"' not in source


def test_the_provider_extracts_the_version_from_the_version_check() -> None:
    """The version comes from the check's evidence, not the report."""
    source = _source_of(HindsightProvider.health)
    assert 'item.name == "version"' in source
    assert 'report.to_dict().get("version"' not in source


# ── the paths the adapter resolves ──────────────────────────────────────


def test_the_repository_root_resolves_to_the_repository() -> None:
    """Both path roots must point at the repository, not one level off.

    ``settings.py`` and ``banks.py`` resolve the repository root
    independently. They were each wrong by one level at different times,
    so both are asserted here.

    The assertion is about the *structure* the root points at, not the
    directory's name: a clone can live at any path, and a test that
    requires the checkout to be called ``memassure`` fails on a
    correctly-installed copy that is not.
    """
    from memassure.providers.hindsight import banks, settings

    for module in (settings, banks):
        root = module.REPO_ROOT if hasattr(module, "REPO_ROOT") else module.ROOT
        assert (root / "deploy" / "compose").is_dir(), (
            f"{module.__name__} resolved the repository root to {root}, "
            "which has no deploy/compose tree"
        )
        assert (root / "memory-bank").is_dir(), (
            f"{module.__name__} resolved the repository root to {root}, "
            "which has no memory-bank tree"
        )


def test_the_manifest_root_resolves_to_the_manifest_tree() -> None:
    """The manifest root must contain the schema."""
    from memassure.providers.hindsight.banks import MANIFEST_ROOT, SCHEMA

    assert MANIFEST_ROOT.is_dir()
    assert SCHEMA.is_file()


def test_the_compose_file_resolves_to_an_installed_tree() -> None:
    """The Compose file must resolve for both profiles."""
    from memassure.providers.hindsight.settings import get_compose_file

    for mode in ("basic", "production"):
        assert get_compose_file(mode).is_file()
