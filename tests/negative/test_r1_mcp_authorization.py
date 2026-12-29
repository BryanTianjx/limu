"""R1-02 / R1-03: MCP authorization contract and negative tests.

Covers:
1. R1-02: MCP side-effecting tool schemas expose ``grant_id`` and
   ``operation_id`` consistently, tool annotations match
   ``OperationRegistry``, and the ``F02`` vs ``NEG-018`` boundary is
   verified (missing ``grant_id`` on ``apply_deployment`` / ``create_backup`` /
   ``verify_restore`` fails at schema validation; missing ``grant_id`` on
   ``run_memory_e2e_test`` fails closed at the Executor gate without ever
   invoking the provider).
2. R1-03: Through ``LIMUMCPServer.call_tool`` and ``StdioServer.handle``,
   expired grants, replayed single-use grants, revoked grants, mismatched
   ``operation_id``/target/plan, and approver==executor privilege
   escalation are all refused before any provider side effect occurs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from limu.core.application.backup import BACKUP_SCOPE, RESTORE_SCOPE
from limu.core.application.deployment import DEPLOY_SCOPE, build_deployment_plan
from limu.core.application.integration import E2E_SCOPE, build_e2e_plan
from limu.core.authorization import (
    AuthorizationDenied,
    AuthorizationService,
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from limu.core.authorization.approval import FileApprovalProvider
from limu.core.authorization.store import AuthorizationStore
from limu.core.contracts.isolation import IsolationBoundary, IsolationProof
from limu.core.contracts.operation_types import (
    AGENT_VALIDATE_CONNECTION,
    BACKUP_CREATE,
    BACKUP_VERIFY,
    ENVIRONMENT_INSPECT,
    MEMORY_E2E,
    PROVIDER_BANKS_INSPECT,
    PROVIDER_DEPLOY,
    PROVIDER_DEPLOY_PLAN,
    PROVIDER_DIAGNOSE,
    PROVIDER_INSPECT,
    RESTORE_DRILL,
)
from limu.core.contracts.operations import (
    BackupResult,
    DeploymentPlan,
    E2EResult,
    RestoreResult,
)
from limu.core.contracts.provider import ProviderCapabilities, ProviderHealth
from limu.core.domain.check import CheckResult
from limu.core.evidence import EvidenceStore
from limu.core.execution.operations import default_operation_registry
from limu.mcp import LIMUMCPServer, ToolError
from limu.mcp.server import StdioServer
from limu.sdk import LIMU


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


class _CountingProvider:
    provider_id = "hindsight"
    capabilities = ProviderCapabilities(
        banks=True,
        isolated_namespaces=True,
        synthetic_e2e=True,
        backup=True,
        isolated_restore=True,
        diagnostics=True,
    )

    def identity(self) -> Dict[str, Any]:
        return {"provider_id": "hindsight", "api_version": "1.0", "status": "ok"}

    def health(self, *, check_llm: bool = False) -> ProviderHealth:
        return ProviderHealth(result=CheckResult.PASS, detail="ok")

    def configuration(self) -> Dict[str, Any]:
        return {"provider_id": "hindsight"}

    def list_banks(self) -> List[Any]:
        return []

    def isolation_proof(self, resource_id: str) -> IsolationProof:
        return IsolationProof.proven(
            provider_id="hindsight",
            resource_id=resource_id,
            boundary=IsolationBoundary.DEDICATED_TEST_BANK,
            detail="dedicated test target",
        )

    def diagnose(self) -> ProviderHealth:
        return ProviderHealth(result=CheckResult.PASS, detail="ok")


class _CountingOperations:
    def __init__(self) -> None:
        self.side_effect_calls: List[tuple[str, Any]] = []

    def plan_deployment(self, mode: str) -> DeploymentPlan:
        return DeploymentPlan(
            mode=mode,
            project_name="hindsight",
            compose_file="deploy/compose/basic/hindsight.yaml",
            services=["hindsight"],
            ports={"hindsight": ["8888:8888"]},
            image="ghcr.io/vectorize-io/hindsight:1.3.0",
        )

    def apply_deployment(self, mode: str) -> Dict[str, Any]:
        self.side_effect_calls.append(("apply_deployment", mode))
        return {"mode": mode, "started": True}

    def create_backup(self, *, label: str | None = None) -> BackupResult:
        self.side_effect_calls.append(("create_backup", label))
        return BackupResult(
            backup_id="bk_test",
            path="/tmp/bk_test.zip",
            checksum="abc",
            restore_verified=False,
        )

    def test_restore(
        self,
        target: str,
        *,
        container_name: str = "hindsight-restore-drill",
        backup_dir: str | None = None,
    ) -> RestoreResult:
        self.side_effect_calls.append(("test_restore", target))
        return RestoreResult(ok=True, detail="drill ok", restore_verified=True)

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
        self.side_effect_calls.append(("run_e2e", bank_id))
        return E2EResult(
            stages=[{"name": "write", "ok": True, "detail": "ok"}],
            cleanup={"ok": True, "detail": "ok", "requested": cleanup},
            detail="ok",
        )


def _setup_mcp(tmp_path: Path, monkeypatch, *, clock_ts: float = 1_800_000_000.0):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    store_path = tmp_path / "xdg" / "limu" / "authorization.json"
    approval_provider = FileApprovalProvider(secret=b"r1-test-secret-0123456789abcdef")
    requester = _principal(
        "client:mcp", (PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR)
    )
    approver = _principal("local:operator", (PrincipalRole.APPROVER,))

    now = [clock_ts]
    store = AuthorizationStore(store_path)
    auth = AuthorizationService(
        store=store,
        identity_resolver=lambda: requester,
        approver_resolver=lambda: approver,
        approval_provider=approval_provider,
        clock=lambda: now[0],
    )
    ops = _CountingOperations()
    client = LIMU(
        mode="basic",
        requested_by="mcp-client",
        authorization_channel="mcp",
        provider_factory=_CountingProvider,
        operations_factory=lambda: ops,
        authorization=auth,
        evidence=EvidenceStore(tmp_path / "xdg" / "limu" / "evidence"),
    )
    server = LIMUMCPServer(client=client)
    return server, client, auth, store_path, ops, approver, approval_provider, now


# ── R1-02: MCP Schema & OperationRegistry consistency ──────────────────


def test_r1_02_mcp_tool_annotations_and_schemas_match_operation_registry(
    tmp_path: Path, monkeypatch
) -> None:
    server, *_ = _setup_mcp(tmp_path, monkeypatch)
    registry = default_operation_registry()

    tool_to_operation = {
        "inspect_environment": ENVIRONMENT_INSPECT,
        "inspect_provider": PROVIDER_INSPECT,
        "diagnose_provider": PROVIDER_DIAGNOSE,
        "inspect_memory_banks": PROVIDER_BANKS_INSPECT,
        "validate_agent_connection": AGENT_VALIDATE_CONNECTION,
        "verify_restore": RESTORE_DRILL,
        "run_memory_e2e_test": MEMORY_E2E,
        "plan_deployment": PROVIDER_DEPLOY_PLAN,
        "apply_deployment": PROVIDER_DEPLOY,
        "create_backup": BACKUP_CREATE,
    }
    descriptors = {tool["name"]: tool for tool in server.list_tools()}

    for tool_name, op_type in tool_to_operation.items():
        tool = descriptors[tool_name]
        is_read_or_pure = registry.is_read_only(op_type) or registry.is_pure(op_type)
        assert tool["annotations"]["sideEffecting"] is (not is_read_or_pure), tool_name
        assert tool["annotations"]["requiresGrant"] is (not is_read_or_pure), tool_name

    # All four side-effecting tools expose both grant_id and operation_id.
    for tool_name in (
        "run_memory_e2e_test",
        "apply_deployment",
        "create_backup",
        "verify_restore",
    ):
        props = descriptors[tool_name]["inputSchema"]["properties"]
        assert props["grant_id"]["type"] == "string", tool_name
        assert props["operation_id"]["type"] == "string", tool_name

    # Schema-enforced tools fail before reaching any handler.
    for tool_name, args in (
        ("apply_deployment", {}),
        ("create_backup", {}),
        ("verify_restore", {"target": "bk_1"}),
    ):
        with pytest.raises(ToolError):
            server.call_tool(tool_name, args)


def test_r1_02_run_memory_e2e_without_grant_refuses_without_touching_provider(
    tmp_path: Path, monkeypatch
) -> None:
    server, _client, _auth, _store_path, ops, *_ = _setup_mcp(tmp_path, monkeypatch)

    payload = server.call_tool("run_memory_e2e_test", {"bank_id": "limu-e2e-test"})

    assert payload["refused"] is True
    assert payload["exit_code"] == 3
    assert ops.side_effect_calls == []


# ── R1-03: Expired, replayed, revoked, mismatched & privilege escalation ─


def test_r1_03_mcp_refuses_expired_grant_and_never_calls_provider(
    tmp_path: Path, monkeypatch
) -> None:
    server, _client, auth, _store_path, ops, *_ = _setup_mcp(
        tmp_path, monkeypatch, clock_ts=1_700_000_000.0
    )
    plan = build_deployment_plan("basic", ops)
    req = auth.request(
        operation_id="op_expired",
        operation_type=PROVIDER_DEPLOY,
        target_id="basic",
        allowed_scope=list(DEPLOY_SCOPE),
        plan=plan,
    )
    grant = auth.approve(
        req.request_id,
        expires_in_seconds=-60,  # already expired relative to real wall clock
        confirmation=auth.confirmation_for(req),
    )

    payload = server.call_tool(
        "apply_deployment",
        {"grant_id": grant.grant_id, "operation_id": req.operation_id},
    )
    assert payload["refused"] is True
    assert payload["exit_code"] == 3
    assert ops.side_effect_calls == []


def test_r1_03_mcp_refuses_single_use_grant_replay(
    tmp_path: Path, monkeypatch
) -> None:
    server, _client, auth, _store_path, ops, *_ = _setup_mcp(
        tmp_path, monkeypatch, clock_ts=4_000_000_000.0
    )
    plan = build_deployment_plan("basic", ops)
    req = auth.request(
        operation_id="op_once",
        operation_type=PROVIDER_DEPLOY,
        target_id="basic",
        allowed_scope=list(DEPLOY_SCOPE),
        plan=plan,
    )
    grant = auth.approve(
        req.request_id,
        max_uses=1,
        expires_in_seconds=3600,
        confirmation=auth.confirmation_for(req),
    )

    first = server.call_tool(
        "apply_deployment",
        {"grant_id": grant.grant_id, "operation_id": req.operation_id},
    )
    assert first["refused"] is False, first
    assert first["exit_code"] == 0
    assert ops.side_effect_calls == [("apply_deployment", "basic")]

    replay = server.call_tool(
        "apply_deployment",
        {"grant_id": grant.grant_id, "operation_id": req.operation_id},
    )
    assert replay["refused"] is True
    assert replay["exit_code"] == 3
    assert ops.side_effect_calls == [("apply_deployment", "basic")]


def test_r1_03_mcp_refuses_grant_revoked_in_another_process(
    tmp_path: Path, monkeypatch
) -> None:
    server, _client, auth, store_path, ops, approver, approval_provider, _ = _setup_mcp(
        tmp_path, monkeypatch, clock_ts=4_000_000_000.0
    )
    plan = build_deployment_plan("basic", ops)
    req = auth.request(
        operation_id="op_revoked",
        operation_type=PROVIDER_DEPLOY,
        target_id="basic",
        allowed_scope=list(DEPLOY_SCOPE),
        plan=plan,
    )
    grant = auth.approve(
        req.request_id,
        expires_in_seconds=3600,
        confirmation=auth.confirmation_for(req),
    )

    # Another process revokes the grant after the MCP server already started.
    external_auth = AuthorizationService(
        store=AuthorizationStore(store_path),
        approver_resolver=lambda: approver,
        approval_provider=approval_provider,
    )
    external_auth.revoke(grant.grant_id, by="local:operator", reason="revoked")

    payload = server.call_tool(
        "apply_deployment",
        {"grant_id": grant.grant_id, "operation_id": req.operation_id},
    )
    assert payload["refused"] is True
    assert payload["exit_code"] == 3
    assert ops.side_effect_calls == []


def test_r1_03_mcp_refuses_self_approval_and_approver_as_executor(
    tmp_path: Path, monkeypatch
) -> None:
    server, _client, _auth, store_path, ops, _approver, approval_provider, _ = (
        _setup_mcp(tmp_path, monkeypatch, clock_ts=4_000_000_000.0)
    )
    mcp_principal = _principal(
        "client:mcp",
        (PrincipalRole.REQUESTER, PrincipalRole.APPROVER, PrincipalRole.EXECUTOR),
    )

    # 1. Self-approval is refused at approve().
    self_auth = AuthorizationService(
        store=AuthorizationStore(store_path),
        identity_resolver=lambda: mcp_principal,
        approver_resolver=lambda: mcp_principal,
        approval_provider=approval_provider,
    )
    plan = build_deployment_plan("basic", ops)
    req = self_auth.request(
        operation_id="op_self",
        operation_type=PROVIDER_DEPLOY,
        target_id="basic",
        allowed_scope=list(DEPLOY_SCOPE),
        plan=plan,
    )
    with pytest.raises(AuthorizationDenied):
        self_auth.approve(
            req.request_id, confirmation=self_auth.confirmation_for(req)
        )

    # 2. Even if an on-disk grant was approved by client:mcp (e.g. forged or
    # different requester), client:mcp cannot claim & execute its own approval.
    other_requester = _principal("client:cli", (PrincipalRole.REQUESTER,))
    cross_auth = AuthorizationService(
        store=AuthorizationStore(store_path),
        identity_resolver=lambda: other_requester,
        approver_resolver=lambda: mcp_principal,
        approval_provider=approval_provider,
        clock=lambda: 4_000_000_000.0,
    )
    req2 = cross_auth.request(
        operation_id="op_esc",
        operation_type=PROVIDER_DEPLOY,
        target_id="basic",
        allowed_scope=list(DEPLOY_SCOPE),
        plan=plan,
    )
    grant2 = cross_auth.approve(
        req2.request_id,
        expires_in_seconds=3600,
        confirmation=cross_auth.confirmation_for(req2),
    )

    payload = server.call_tool(
        "apply_deployment",
        {"grant_id": grant2.grant_id, "operation_id": req2.operation_id},
    )
    assert payload["refused"] is True
    assert payload["exit_code"] == 3
    assert ops.side_effect_calls == []


def test_r1_03_mcp_refuses_mismatched_operation_id_and_target_on_backup_restore(
    tmp_path: Path, monkeypatch
) -> None:
    server, _client, auth, _store_path, ops, *_ = _setup_mcp(
        tmp_path, monkeypatch, clock_ts=4_000_000_000.0
    )

    backup_plan = {
        "operation": "backup.create",
        "target": "basic",
        "label": "daily",
        "mode": "basic",
    }
    bk_req = auth.request(
        operation_id="op_bk_1",
        operation_type=BACKUP_CREATE,
        target_id="basic",
        allowed_scope=list(BACKUP_SCOPE),
        plan=backup_plan,
    )
    bk_grant = auth.approve(
        bk_req.request_id,
        expires_in_seconds=3600,
        confirmation=auth.confirmation_for(bk_req),
    )

    wrong_op = server.call_tool(
        "create_backup",
        {
            "label": "daily",
            "grant_id": bk_grant.grant_id,
            "operation_id": "op_other",
        },
    )
    assert wrong_op["refused"] is True
    assert wrong_op["exit_code"] == 3
    assert ops.side_effect_calls == []

    restore_plan = {
        "operation": "restore.drill",
        "target": "bk_allowed",
        "mode": "basic",
        "container": "hindsight-restore-drill",
    }
    rs_req = auth.request(
        operation_id="op_rs_1",
        operation_type=RESTORE_DRILL,
        target_id="bk_allowed",
        allowed_scope=list(RESTORE_SCOPE),
        plan=restore_plan,
    )
    rs_grant = auth.approve(
        rs_req.request_id,
        expires_in_seconds=3600,
        confirmation=auth.confirmation_for(rs_req),
    )

    wrong_target = server.call_tool(
        "verify_restore",
        {
            "target": "bk_other",
            "grant_id": rs_grant.grant_id,
            "operation_id": "op_rs_1",
        },
    )
    assert wrong_target["refused"] is True
    assert wrong_target["exit_code"] == 3
    assert ops.side_effect_calls == []

    # Stdio JSON-RPC surface returns -32602 on missing required grant_id and
    # structured refusal when grant binding fails.
    stdio = StdioServer(server)
    missing_resp = stdio.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "create_backup", "arguments": {}},
        }
    )
    assert missing_resp is not None
    assert missing_resp["error"]["code"] == -32602

    e2e_plan = build_e2e_plan("limu-e2e-test", "hermes", True, True)
    e2e_req = auth.request(
        operation_id="op_e2e_1",
        operation_type=MEMORY_E2E,
        target_id="limu-e2e-test",
        allowed_scope=list(E2E_SCOPE),
        plan=e2e_plan,
    )
    e2e_grant = auth.approve(
        e2e_req.request_id,
        expires_in_seconds=-3_000_000_000,
        confirmation=auth.confirmation_for(e2e_req),
    )
    expired_resp = stdio.handle(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "run_memory_e2e_test",
                "arguments": {
                    "bank_id": "limu-e2e-test",
                    "grant_id": e2e_grant.grant_id,
                    "operation_id": "op_e2e_1",
                },
            },
        }
    )
    assert expired_resp is not None
    assert expired_resp["result"]["refused"] is True
    assert expired_resp["result"]["exit_code"] == 3
    assert ops.side_effect_calls == []
