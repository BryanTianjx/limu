"""Regression tests for code-review remediations."""

from __future__ import annotations

import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from limu.core.application import UseCaseContext
from limu.core.application.deployment import build_deployment_plan, plan_deployment
from limu.core.authorization import (
    AuthorizationService,
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from limu.core.authorization.approval import FileApprovalProvider
from limu.core.authorization.store import AuthorizationStore, CorruptStoreError
from limu.core.contracts.event_store import JsonlEventStore
from limu.core.evidence import EvidenceStore
from limu.core.execution import Executor, OperationImplementationRegistry


def _principal(principal_id: str, roles: tuple[PrincipalRole, ...]) -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_id=principal_id,
        display_name=principal_id,
        roles=roles,
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-29T00:00:00Z"
        ),
    )


def test_hindsight_operations_apply_deployment_passes_compose_file_and_project(
    monkeypatch,
) -> None:
    from limu.providers.hindsight import command as command_module
    from limu.providers.hindsight.operations import HindsightOperations
    from limu.providers.hindsight.settings import get_compose_file, get_project_name

    seen: dict[str, object] = {}

    def _fake_compose_up(compose_file: Path, project_name: str, **_kwargs):
        seen["compose_file"] = compose_file
        seen["project_name"] = project_name
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(command_module, "compose_up_cmd", _fake_compose_up)

    outcome = HindsightOperations(mode="basic").apply_deployment("basic")

    assert outcome == {"mode": "basic", "project_name": "hindsight", "started": True}
    assert seen["compose_file"] == get_compose_file("basic")
    assert seen["project_name"] == get_project_name("basic")


def test_plan_deployment_apply_binds_grant_operation_id(tmp_path: Path) -> None:
    store = AuthorizationStore(tmp_path / "auth.json")
    events = JsonlEventStore(tmp_path / "events.jsonl")
    evidence = EvidenceStore(tmp_path / "evidence")
    approval_provider = FileApprovalProvider(secret=b"a" * 32)
    requester = _principal(
        "client:cli", (PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR)
    )
    approver = _principal("local:operator", (PrincipalRole.APPROVER,))

    service = AuthorizationService(
        store=store,
        event_store=events,
        identity_resolver=lambda: requester,
        approver_resolver=lambda: approver,
        approval_provider=approval_provider,
    )

    applied: list[str] = []

    class _FakeOps:
        def plan_deployment(self, mode: str):
            return SimpleNamespace(
                project_name="hindsight",
                compose_file="deploy/compose/basic/hindsight.yaml",
                services=["hindsight"],
                ports={"hindsight": ["8888:8888"]},
                image="ghcr.io/vectorize-io/hindsight:1.3.0",
                error="",
            )

        def apply_deployment(self, mode: str):
            applied.append(mode)
            return {"mode": mode, "started": True}

    ops = _FakeOps()
    plan = build_deployment_plan("basic", ops)
    req = service.request(
        operation_id="op_deploy_bound",
        operation_type="provider.deploy",
        target_id="basic",
        allowed_scope=["deployment.apply"],
        plan=plan,
    )
    grant = service.approve(
        req.request_id, confirmation=service.confirmation_for(req)
    )

    from limu.core.application.deployment import deployment_implementations

    executor = Executor(
        authorization=service,
        evidence=evidence,
        events=events,
        implementation_registry=OperationImplementationRegistry(
            deployment_implementations()
        ),
        implementation_runtime=SimpleNamespace(operations=ops),
    )
    context = UseCaseContext(
        executor=executor,
        operations=ops,
        requested_by=requester.principal_id,
        principal=requester,
    )

    result = plan_deployment(
        context, mode="basic", plan_only=False, grant_id=grant.grant_id
    )

    assert result.refused is False, result.error
    assert result.operation_id == "op_deploy_bound"
    assert applied == ["basic"]


def test_default_stores_follow_xdg_config_home(
    tmp_path: Path, monkeypatch
) -> None:
    xdg = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))

    ev_store = EvidenceStore()
    auth_store = AuthorizationStore()
    event_store = JsonlEventStore()

    assert ev_store.directory == xdg / "limu" / "evidence"
    assert auth_store.path == xdg / "limu" / "authorization.json"
    assert event_store.path == xdg / "limu" / "events" / "operations.jsonl"


def test_authorization_service_refreshes_cross_process_and_fails_on_corrupt_store(
    tmp_path: Path,
) -> None:
    store_path = tmp_path / "auth.json"
    approval_provider = FileApprovalProvider(secret=b"b" * 32)
    requester = _principal(
        "client:mcp", (PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR)
    )
    approver = _principal("local:operator", (PrincipalRole.APPROVER,))

    long_lived_mcp = AuthorizationService(
        store=AuthorizationStore(store_path),
        identity_resolver=lambda: requester,
        approver_resolver=lambda: approver,
        approval_provider=approval_provider,
    )
    cli_side = AuthorizationService(
        store=AuthorizationStore(store_path),
        identity_resolver=lambda: requester,
        approver_resolver=lambda: approver,
        approval_provider=approval_provider,
    )

    req = long_lived_mcp.request(
        operation_id="op_cross_proc",
        operation_type="provider.deploy",
        target_id="basic",
        allowed_scope=["deployment.apply"],
        plan={"operation": "provider.deploy", "mode": "basic"},
    )
    grant = cli_side.approve(
        req.request_id, confirmation=cli_side.confirmation_for(req)
    )

    # Long-lived instance must see the out-of-band approval and subsequent revocation.
    assert long_lived_mcp.get_grant(grant.grant_id) is not None
    cli_side.revoke(grant.grant_id, by="local:operator", reason="test revoke")
    refreshed = long_lived_mcp.get_grant(grant.grant_id)
    assert refreshed is not None
    assert refreshed.state.value == "revoked"

    corrupt_path = tmp_path / "corrupt.json"
    corrupt_path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(CorruptStoreError):
        AuthorizationService(store=AuthorizationStore(corrupt_path))


def test_hindsight_provider_does_not_mutate_global_settings_and_env_is_atomic(
    tmp_path: Path, monkeypatch
) -> None:
    from limu.providers.hindsight.adapter import HindsightProvider
    from limu.providers.hindsight.operations import HindsightOperations
    from limu.providers.hindsight.settings import (
        DEPLOY_DIR_ENV,
        get_compose_file,
        save_env_file,
        settings,
    )

    original_mode = settings.mode
    original_url = settings.api_url

    prod = HindsightProvider(mode="production")
    basic = HindsightProvider(mode="basic")
    prod_ops = HindsightOperations(mode="production")

    assert prod.mode == "production"
    assert prod.api_url == "http://127.0.0.1:8889"
    assert basic.mode == "basic"
    assert basic.api_url == "http://127.0.0.1:8888"
    assert prod_ops.api_url == "http://127.0.0.1:8889"
    assert settings.mode == original_mode
    assert settings.api_url == original_url

    env_path = tmp_path / "profile.env"
    save_env_file(env_path, {"HINDSIGHT_IMAGE_TAG": "1.3.0"})
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600

    deploy_dir = tmp_path / "deploy"
    (deploy_dir / "compose" / "basic").mkdir(parents=True)
    compose = deploy_dir / "compose" / "basic" / "hindsight.yaml"
    compose.write_text("name: hindsight\nservices: {}\n", encoding="utf-8")
    monkeypatch.setenv(DEPLOY_DIR_ENV, str(deploy_dir))
    assert get_compose_file("basic") == compose


def test_banks_supports_memory_bank_dir_override(tmp_path: Path, monkeypatch) -> None:
    import json
    import shutil

    from limu.providers.hindsight.banks import (
        MEMORY_BANK_DIR_ENV,
        SCHEMA,
        load_manifests,
        routed_bank_ids,
    )

    mb_dir = tmp_path / "memory-bank"
    (mb_dir / "proj-alpha").mkdir(parents=True)
    shutil.copy2(SCHEMA, mb_dir / "manifest.schema.json")
    (mb_dir / "ROUTING.md").write_text(
        "# Routing table\n\n"
        "| Agent / Profile | Primary | Read-only | Note |\n"
        "|---|---|---|---|\n"
        "| `codex` | `proj-alpha` | — | shared project |\n",
        encoding="utf-8",
    )
    (mb_dir / "proj-alpha" / "seed.md").write_text("# Alpha\n", encoding="utf-8")
    (mb_dir / "proj-alpha" / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "version": 1,
                "bank_id": "proj-alpha",
                "name": "Project Alpha",
                "purpose": "project_knowledge",
                "mission": "Shared knowledge",
                "ownership": {"type": "project", "project_id": "alpha"},
                "scope": ["architecture"],
                "exclusions": ["secrets"],
                "template": "seed.md",
                "tags": ["project"],
                "provisioning": {
                    "bank_policy": "ensure_present",
                    "seed": {
                        "enabled": True,
                        "source": "seed.md",
                        "mode": "once_per_seed_revision",
                    },
                },
                "recording_policy": {
                    "require_source_and_date": True,
                    "require_verification_status": True,
                    "separate_facts_from_hypotheses": True,
                    "prefer_updates_over_duplicate_entries": True,
                },
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv(MEMORY_BANK_DIR_ENV, str(mb_dir))
    banks = load_manifests()
    assert [b.bank_id for b in banks] == ["proj-alpha"]
    assert routed_bank_ids() == {"proj-alpha"}
