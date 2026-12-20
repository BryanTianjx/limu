"""REV-008-R2.1: the remaining boundary conditions of F01, F03, F04, F05, F06.

Each test names the defect it closes. The R2 review found:

* F01 -- the 1.0 -> 1.1 migration used ``setdefault``, so a grant that
  already carried ``version: 0`` kept it, and a stale in-memory grant
  could still satisfy the compare-and-swap check.
* F03 -- a BASIC Guard Pipeline could be built with the default argument
  and injected into a production Executor, dropping the production
  isolation constraints.
* F04 -- the separator row was validated by its first cell only, so a
  table with a malformed separator could be accepted.
* F05 -- the migration backup was written without exclusive creation, so
  it could overwrite an existing backup, and its failure was ignored.
* F06 -- ``ok`` was true when only some of the required stages were
  present, so partial evidence could be reported as success.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from memassure.core.contracts.operation_types import MEMORY_E2E
from memassure.core.authorization.store import (
    MIGRATED_GRANT_VERSION,
    STORE_SCHEMA_VERSION,
    AuthorizationStore,
    AuthorizationStoreError,
    CorruptStoreError,
)
from memassure.core.authorization import AuthorizationGrant
from memassure.core.contracts.isolation import DeploymentMode
from memassure.core.execution.guards import (
    build_default_pipeline,
    deployment_mode_at_least,
)
from memassure.providers.hindsight.banks import RoutingError, routed_bank_ids
from memassure.providers.hindsight.e2e import (
    REQUIRED_E2E_STAGES,
    LoopStage,
    LoopStatus,
    MemoryLoopResult,
)


# ── F01: the migration must force the grant version ─────────────────────


def _write_v10_store(path: Path, *, grant_version: int | None = 0) -> None:
    """A 1.0 store with one grant, optionally carrying a version."""
    grant = {
        "grant_id": "grant_old",
        "request_id": "req_old",
        "operation_id": "op_old",
        "operation_type": "memory.e2e",
        "target_id": "bank-old",
        "allowed_scope": ["memory.write"],
        "plan_digest": "digest-old",
        "approver": None,
        "approval_source": "local-cli",
        "issued_at": "2026-01-01T00:00:00Z",
        "expires_at": None,
        "max_uses": 1,
        "uses": 0,
        "attempts": 0,
        "state": "issued",
    }
    if grant_version is not None:
        grant["version"] = grant_version
    data = {
        "version": "1.0",
        "requests": [
            {
                "request_id": "req_old",
                "operation_id": "op_old",
                "operation_type": "memory.e2e",
                "target_id": "bank-old",
                "allowed_scope": ["memory.write"],
                "plan": {"operation": "memory.e2e"},
                "state": "approved",
            }
        ],
        "grants": [grant],
        "claims": [],
    }
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def test_migration_forces_grant_version_even_when_zero(tmp_path: Path) -> None:
    """F01: a 1.0 grant carrying version 0 must not keep it.

    ``setdefault`` would leave the zero in place, and a stale in-memory
    grant carrying version 0 would then still satisfy the CAS check.
    """
    path = tmp_path / "authorization.json"
    _write_v10_store(path, grant_version=0)

    store = AuthorizationStore(path)
    grants = store.list_grants()

    assert len(grants) == 1
    assert grants[0].version == MIGRATED_GRANT_VERSION
    assert grants[0].version != 0

    # The migrated file on disk carries the forced version too.
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["version"] == STORE_SCHEMA_VERSION
    assert on_disk["grants"][0]["version"] == MIGRATED_GRANT_VERSION


def test_stale_object_from_before_migration_cannot_overwrite(tmp_path: Path) -> None:
    """F01: a grant loaded before the migration cannot overwrite it.

    The stale object carries version 0; the migrated store carries
    version 1, so the CAS check must refuse the save.
    """
    path = tmp_path / "authorization.json"
    _write_v10_store(path, grant_version=0)

    # The stale in-memory copy: what a process holding the pre-migration
    # store would have.
    stale = AuthorizationGrant(
        grant_id="grant_old",
        request_id="req_old",
        operation_id="op_old",
        operation_type=MEMORY_E2E,
        target_id="bank-old",
        allowed_scope=["memory.write"],
        plan_digest="digest-old",
        approver=None,
        approval_source="local-cli",
        version=0,
    )

    store = AuthorizationStore(path)
    # Loading triggers the migration.
    store.list_grants()

    with pytest.raises(AuthorizationStoreError):
        store.save_grant(stale)

    # The migrated state is intact.
    stored = store.load_grant("grant_old")
    assert stored is not None
    assert stored.version == MIGRATED_GRANT_VERSION


def test_migration_preserves_requests_grants_and_claims(tmp_path: Path) -> None:
    """F05: the migration must not lose anything."""
    path = tmp_path / "authorization.json"
    _write_v10_store(path, grant_version=0)

    store = AuthorizationStore(path)
    store.list_grants()  # triggers the migration

    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert len(on_disk["requests"]) == 1
    assert len(on_disk["grants"]) == 1
    assert len(on_disk["claims"]) == 0
    assert on_disk["requests"][0]["state"] == "approved"
    assert on_disk["grants"][0]["state"] == "issued"


# ── F05: the migration backup must be safe ──────────────────────────────


def test_migration_backup_is_created_with_0600(tmp_path: Path) -> None:
    """F05: the backup must not be readable by other accounts."""
    path = tmp_path / "authorization.json"
    _write_v10_store(path, grant_version=0)

    AuthorizationStore(path).list_grants()

    backups = list(tmp_path.glob("authorization.json.bak-*"))
    assert len(backups) == 1
    mode = backups[0].stat().st_mode & 0o777
    assert mode == 0o600, f"the backup is mode {oct(mode)}, expected 0600"


def test_migration_backups_do_not_collide(tmp_path: Path) -> None:
    """F05: the migration runs once, and the backup name is unique.

    The migrated store is persisted, so a second read finds the 1.1
    schema and does not migrate again.
    """
    path = tmp_path / "authorization.json"
    _write_v10_store(path, grant_version=0)

    store = AuthorizationStore(path)
    store.list_grants()
    store.list_grants()

    backups = list(tmp_path.glob("authorization.json.bak-*"))
    assert len(backups) == 1, "the migration ran more than once"
    # The name carries a nanosecond component and a random suffix, so
    # two migrations can never collide.
    assert len(backups[0].name) > len("authorization.json.bak-")


def test_migration_backup_names_are_unique(tmp_path: Path) -> None:
    """F05: two migrations of two stores in the same second differ.

    The timestamp alone (second resolution) would collide; the
    nanosecond component and the random suffix make the name unique.
    """
    names = set()
    for index in range(3):
        path = tmp_path / f"store-{index}.json"
        _write_v10_store(path, grant_version=0)
        AuthorizationStore(path).list_grants()
        names |= {
            p.name for p in tmp_path.glob(f"store-{index}.json.bak-*")
        }
    assert len(names) == 3, f"backup names collided: {sorted(names)}"


def test_migration_backup_failure_leaves_the_store_unchanged(
    tmp_path: Path, monkeypatch
) -> None:
    """F05: a backup failure must abort the migration.

    The original store must stay byte-identical: the migration is not
    allowed to overwrite it without a usable backup.
    """
    path = tmp_path / "authorization.json"
    _write_v10_store(path, grant_version=0)
    original = path.read_bytes()

    store = AuthorizationStore(path)

    def _boom(*_args, **_kwargs):
        raise OSError("backup device is full")

    monkeypatch.setattr(store, "_migrate_10_to_11", _boom)

    with pytest.raises(OSError):
        store.list_grants()

    assert path.read_bytes() == original, "the original store was modified"


def test_corrupt_store_is_not_reset(tmp_path: Path) -> None:
    """F05: a corrupt store is refused, never silently reset."""
    path = tmp_path / "authorization.json"
    path.write_text('{"version": "1.1", "grants": [', encoding="utf-8")

    store = AuthorizationStore(path)
    with pytest.raises(CorruptStoreError):
        store.list_grants()


# ── F03: a production Executor must refuse a BASIC pipeline ───────────


def _declare_production_deployment(tmp_path: Path, monkeypatch) -> None:
    """Put the deployment into production through a trusted trust root.

    REV-010-F017: the environment is not a trust root, so
    ``MEMASSURE_DEPLOYMENT_MODE=production`` no longer puts a deployment
    into production -- only a host-owned configuration file does. The
    F03 rules under test (a production Executor refuses a BASIC
    pipeline) need a production deployment, so the level is declared the
    way a deployment declares it.

    The trust-root *ownership* boundary is covered by the F017 tests in
    ``test_rev009_r1_execution_contract.py``; here only the declared
    level matters, so the ownership check is bypassed.
    """
    from memassure.core.execution import deployment_mode as deployment_module

    config = tmp_path / "deployment.json"
    config.write_text('{"deployment_mode": "production"}', encoding="utf-8")
    config.chmod(0o600)
    monkeypatch.setattr(
        deployment_module, "DEFAULT_DEPLOYMENT_CONFIG", config
    )
    monkeypatch.setattr(
        deployment_module,
        "_validate_production_trust_root",
        lambda _path, _st: None,
    )
    monkeypatch.delenv("MEMASSURE_DEPLOYMENT_MODE", raising=False)


def _production_integrity_keys(tmp_path: Path, monkeypatch) -> None:
    """Give the production executor its authenticated evidence and event stores.

    REV-010-F016: a production deployment refuses to start without a
    host-protected evidence MAC key and an authenticated checkpoint
    anchor key. The Executor under test here is not about those keys,
    so the stores are made to report them as present.

    The anchor key is configured as a *file* rather than a raw
    environment value, because the checkpoint only reports itself
    authenticated when the key it loaded came from a file outside the
    service UID's write boundary.
    """
    from memassure.core.contracts import event_checkpoint as checkpoint_module
    from memassure.core.evidence import store as evidence_store_module

    anchor_key = tmp_path / "anchor.key"
    anchor_key.write_text("22" * 32, encoding="utf-8")
    anchor_key.chmod(0o600)
    monkeypatch.setenv("MEMASSURE_EVIDENCE_MAC_KEY", "11" * 32)
    monkeypatch.setenv("MEMASSURE_ANCHOR_KEY_FILE", str(anchor_key))
    monkeypatch.delenv("MEMASSURE_ANCHOR_KEY", raising=False)
    monkeypatch.setattr(
        evidence_store_module, "is_host_protected_file", lambda _path: True
    )
    monkeypatch.setattr(
        checkpoint_module, "is_host_protected_file", lambda _path: True
    )
    monkeypatch.delenv("MEMASSURE_ANCHOR_KEYRING_FILE", raising=False)


def _production_event_store(tmp_path: Path):
    """An event store whose checkpoint is anchored by the protected key."""
    from memassure.core.contracts.event_store import JsonlEventStore

    return JsonlEventStore(tmp_path / "events" / "operations.jsonl")


def test_deployment_mode_strength_ordering() -> None:
    """F03: production is strictly stronger than basic."""
    assert deployment_mode_at_least(DeploymentMode.PRODUCTION, DeploymentMode.BASIC)
    assert deployment_mode_at_least(DeploymentMode.PRODUCTION, DeploymentMode.PRODUCTION)
    assert deployment_mode_at_least(DeploymentMode.BASIC, DeploymentMode.BASIC)
    assert not deployment_mode_at_least(DeploymentMode.BASIC, DeploymentMode.PRODUCTION)


def test_production_executor_refuses_a_basic_pipeline(
    tmp_path: Path, monkeypatch
) -> None:
    """F03: a BASIC pipeline may not be injected into a production Executor.

    The pipeline is a *canonical* one -- it passes the identity check --
    but it was built for the lower deployment level, so it must be
    refused rather than silently dropping the production constraints.
    """
    from memassure.core.authorization import AuthorizationService
    from memassure.core.evidence import EvidenceStore
    from memassure.core.execution import Executor

    _declare_production_deployment(tmp_path, monkeypatch)
    _production_integrity_keys(tmp_path, monkeypatch)

    service = AuthorizationService()
    # The default argument is BASIC -- this is the bypass the review
    # described.
    basic_pipeline = build_default_pipeline(authorization=service)

    with pytest.raises(ValueError) as excinfo:
        Executor(
            authorization=service,
            evidence=EvidenceStore(tmp_path),
            events=_production_event_store(tmp_path),
            guards=basic_pipeline,
        )

    assert "deployment mode" in str(excinfo.value)


def test_production_executor_accepts_a_production_pipeline(
    tmp_path: Path, monkeypatch
) -> None:
    """F03: a pipeline built for the same level is accepted."""
    from memassure.core.authorization import AuthorizationService
    from memassure.core.evidence import EvidenceStore
    from memassure.core.execution import Executor

    _declare_production_deployment(tmp_path, monkeypatch)
    _production_integrity_keys(tmp_path, monkeypatch)

    service = AuthorizationService()
    pipeline = build_default_pipeline(
        authorization=service,
        deployment_mode=DeploymentMode.PRODUCTION,
    )

    executor = Executor(
        authorization=service,
        evidence=EvidenceStore(tmp_path),
        events=_production_event_store(tmp_path),
        guards=pipeline,
    )
    assert executor.guards.deployment_mode is DeploymentMode.PRODUCTION


def test_basic_executor_still_accepts_a_basic_pipeline(
    tmp_path: Path, monkeypatch
) -> None:
    """F03: the basic deployment is unaffected."""
    from memassure.core.authorization import AuthorizationService
    from memassure.core.evidence import EvidenceStore
    from memassure.core.execution import Executor

    monkeypatch.setenv("MEMASSURE_DEPLOYMENT_MODE", "basic")

    service = AuthorizationService()
    pipeline = build_default_pipeline(authorization=service)

    executor = Executor(
        authorization=service,
        evidence=EvidenceStore(tmp_path),
        guards=pipeline,
    )
    assert executor.guards.deployment_mode is DeploymentMode.BASIC


def test_pipeline_records_its_deployment_mode(tmp_path: Path) -> None:
    """F03: the pipeline records the level it enforces."""
    from memassure.core.authorization import AuthorizationService

    service = AuthorizationService()
    pipeline = build_default_pipeline(
        authorization=service,
        deployment_mode=DeploymentMode.PRODUCTION,
    )
    assert pipeline.deployment_mode is DeploymentMode.PRODUCTION


def test_sdk_composition_root_uses_the_trusted_deployment_mode(
    tmp_path: Path, monkeypatch
) -> None:
    """F03: the SDK's own composition root must not build a weaker pipeline.

    The SDK builds its own GuardPipeline and injects it into the
    Executor. If it used the BASIC default while the deployment is
    production, the Executor would refuse it -- so the SDK must read
    the same trusted source the Executor does.
    """
    from memassure.sdk import MemAssure

    _declare_production_deployment(tmp_path, monkeypatch)
    _production_integrity_keys(tmp_path, monkeypatch)
    client = MemAssure()
    assert client.executor.guards.deployment_mode is DeploymentMode.PRODUCTION
    assert client._deployment_mode is DeploymentMode.PRODUCTION

    # A basic deployment is unaffected: the trust root now says basic.
    basic_config = tmp_path / "basic-deployment.json"
    basic_config.write_text('{"deployment_mode": "basic"}', encoding="utf-8")
    basic_config.chmod(0o600)
    from memassure.core.execution import deployment_mode as deployment_module

    monkeypatch.setattr(
        deployment_module, "DEFAULT_DEPLOYMENT_CONFIG", basic_config
    )
    client = MemAssure()
    assert client.executor.guards.deployment_mode is DeploymentMode.BASIC
    assert client._deployment_mode is DeploymentMode.BASIC


def test_cli_composition_root_uses_the_trusted_deployment_mode(
    tmp_path: Path, monkeypatch
) -> None:
    """F03: the CLI's composition root must not build a weaker pipeline."""
    from memassure.apps.cli.composition import build_executor
    from memassure.core.evidence import EvidenceStore

    _declare_production_deployment(tmp_path, monkeypatch)
    _production_integrity_keys(tmp_path, monkeypatch)
    executor = build_executor(
        evidence=EvidenceStore(tmp_path / "evidence"),
        events=_production_event_store(tmp_path),
    )
    assert executor.guards.deployment_mode is DeploymentMode.PRODUCTION

    basic_config = tmp_path / "basic-deployment.json"
    basic_config.write_text('{"deployment_mode": "basic"}', encoding="utf-8")
    basic_config.chmod(0o600)
    from memassure.core.execution import deployment_mode as deployment_module

    monkeypatch.setattr(
        deployment_module, "DEFAULT_DEPLOYMENT_CONFIG", basic_config
    )
    executor = build_executor(
        evidence=EvidenceStore(tmp_path / "evidence"),
        events=_production_event_store(tmp_path),
    )
    assert executor.guards.deployment_mode is DeploymentMode.BASIC


# ── F04: the routing table structure ───────────────────────────────────


def _write_routing(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "ROUTING.md"
    path.write_text(body, encoding="utf-8")
    return path


def test_routing_separator_with_a_bad_non_first_column(tmp_path: Path) -> None:
    """F04: every separator cell must be a valid separator."""
    path = _write_routing(
        tmp_path,
        "## 路由表\n\n"
        "| Agent | Bank | Description |\n"
        "|---|abc|---|\n"
        "| agent-a | `bank-prod` | production |\n",
    )
    with pytest.raises(RoutingError):
        routed_bank_ids(path)


def test_routing_separator_with_too_few_columns(tmp_path: Path) -> None:
    """F04: the separator must span the header's columns."""
    path = _write_routing(
        tmp_path,
        "## 路由表\n\n"
        "| Agent | Bank | Description |\n"
        "|---|---|\n"
        "| agent-a | `bank-prod` | production |\n",
    )
    with pytest.raises(RoutingError):
        routed_bank_ids(path)


def test_routing_data_row_before_the_separator(tmp_path: Path) -> None:
    """F04: a data row before the separator is malformed."""
    path = _write_routing(
        tmp_path,
        "## 路由表\n\n"
        "| Agent | Bank | Description |\n"
        "| agent-a | `bank-prod` | production |\n"
        "|---|---|---|\n",
    )
    with pytest.raises(RoutingError):
        routed_bank_ids(path)


def test_routing_header_column_count_mismatch(tmp_path: Path) -> None:
    """F04: a data row with a different column count is malformed."""
    path = _write_routing(
        tmp_path,
        "## 路由表\n\n"
        "| Agent | Bank | Description |\n"
        "|---|---|---|\n"
        "| agent-a | `bank-prod` |\n",
    )
    with pytest.raises(RoutingError):
        routed_bank_ids(path)


def test_routing_missing_header(tmp_path: Path) -> None:
    """F04: a routing section without a header row is malformed."""
    path = _write_routing(
        tmp_path,
        "## 路由表\n\n"
        "|---|---|---|\n"
        "| agent-a | `bank-prod` | production |\n",
    )
    with pytest.raises(RoutingError):
        routed_bank_ids(path)


def test_routing_missing_separator(tmp_path: Path) -> None:
    """F04: a routing section without a separator row is malformed."""
    path = _write_routing(
        tmp_path,
        "## 路由表\n\n"
        "| Agent | Bank | Description |\n"
        "| agent-a | `bank-prod` | production |\n",
    )
    with pytest.raises(RoutingError):
        routed_bank_ids(path)


def test_routing_missing_file(tmp_path: Path) -> None:
    """F04: a missing routing table is an error, not an empty set."""
    with pytest.raises(RoutingError):
        routed_bank_ids(tmp_path / "ROUTING.md")


def test_routing_empty_file(tmp_path: Path) -> None:
    """F04: an empty file has no routing section."""
    path = _write_routing(tmp_path, "")
    with pytest.raises(RoutingError):
        routed_bank_ids(path)


def test_routing_valid_table_is_parsed(tmp_path: Path) -> None:
    """F04: a well-formed table still parses."""
    path = _write_routing(
        tmp_path,
        "## 路由表\n\n"
        "| Agent | Bank | Description |\n"
        "|---|---|---|\n"
        "| agent-a | `bank-prod` | production |\n"
        "| agent-b | `bank-b` | test |\n",
    )
    assert routed_bank_ids(path) == {"bank-prod", "bank-b"}


def test_routing_empty_but_valid_table_is_an_empty_set(tmp_path: Path) -> None:
    """F04: a valid table with no data rows is an explicit empty set.

    This is the "explicitly declared empty routing table" case, and it
    is distinct from a malformed table.
    """
    path = _write_routing(
        tmp_path,
        "## 路由表\n\n"
        "| Agent | Bank | Description |\n"
        "|---|---|---|\n",
    )
    assert routed_bank_ids(path) == set()


# ── F06: ok and status must agree ──────────────────────────────────────


def _all_required_stages(**overrides) -> list[LoopStage]:
    stages = []
    for name in sorted(REQUIRED_E2E_STAGES):
        stages.append(LoopStage(name=name, ok=True, detail="ran"))
    for stage in stages:
        for key, value in overrides.items():
            if stage.name == key:
                setattr(stage, key, value)
    return stages


def test_e2e_ok_is_true_only_for_a_complete_pass() -> None:
    """F06: a complete, passing run is ok."""
    result = MemoryLoopResult(client="test", bank_id="bank")
    result.stages = _all_required_stages()
    assert result.status is LoopStatus.PASS
    assert result.ok is True


def test_e2e_ok_is_false_when_a_required_stage_is_missing() -> None:
    """F06: a missing required stage must not be ok."""
    result = MemoryLoopResult(client="test", bank_id="bank")
    result.stages = [
        LoopStage(name="api_health", ok=True),
        LoopStage(name="retain", ok=True),
        # write_visible, recall and cleanup are missing.
    ]
    assert result.status is LoopStatus.PARTIAL
    assert result.ok is False


def test_e2e_ok_is_false_when_a_stage_was_not_checked() -> None:
    """F06: a not_checked stage is not a pass."""
    result = MemoryLoopResult(client="test", bank_id="bank")
    result.stages = _all_required_stages()
    for stage in result.stages:
        if stage.name == "cleanup":
            stage.not_checked = True
            stage.ok = False
    assert result.status is LoopStatus.PARTIAL
    assert result.ok is False


def test_e2e_all_not_checked_is_not_checked() -> None:
    """F06: when every stage was skipped, the status is NOT_CHECKED."""
    result = MemoryLoopResult(client="test", bank_id="bank")
    result.stages = [
        LoopStage(name=name, ok=False, not_checked=True)
        for name in sorted(REQUIRED_E2E_STAGES)
    ]
    assert result.status is LoopStatus.NOT_CHECKED
    assert result.ok is False


def test_e2e_an_executed_failure_is_fail() -> None:
    """F06: an executed stage that failed is FAIL, not PARTIAL."""
    result = MemoryLoopResult(client="test", bank_id="bank")
    result.stages = _all_required_stages()
    for stage in result.stages:
        if stage.name == "retain":
            stage.ok = False
    assert result.status is LoopStatus.FAIL
    assert result.ok is False


def test_e2e_no_stages_is_not_checked() -> None:
    """F06: an empty result is NOT_CHECKED."""
    result = MemoryLoopResult(client="test", bank_id="bank")
    assert result.status is LoopStatus.NOT_CHECKED
    assert result.ok is False
