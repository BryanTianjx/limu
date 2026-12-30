"""R3: Namespace isolation, server-side agent identity, shared memory, and host adapters.

Verifies offline:
1. Namespace parsing & traversal rejection + canonical Hindsight bank mapping.
2. Server-side agent principal resolution (``limu-mcp --host ... --profile ...``)
   and rejection of caller-claimed ``agent_id`` / ``bank_id`` fields.
3. Fail-closed ``namespace_guard`` for ``READ_ONLY`` (``memory.recall``) and
   ``APPLY`` (``memory.retain``, ``memory.update``), including:
   - ``synthetic:*`` refusal for business memory operations,
   - ``personal:*`` and ``agent:*`` default isolation,
   - ``project:*`` fail-closed before explicit grant,
   - caller-injected ``resolved_bank_id`` overwrite,
   - corrupt ``namespaces.json`` fail-closed behavior.
4. Full multi-agent shared memory cycle (Hermes -> Codex -> Cursor -> Hermes)
   backed by an in-memory ``FakeOperations`` backend, followed by namespace
   write revocation and audit/evidence verification.
5. Refactored ``CursorAdapter``, ``CodexAdapter``, and ``HermesAdapter``
   wiring into ``limu-mcp`` rather than direct upstream ``/mcp/`` bypasses.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from limu.apps.cli import main as cli_main
from limu.core.application.memory import (
    MEMORY_RETAIN_SCOPE,
    MEMORY_UPDATE_SCOPE,
    build_memory_retain_plan,
    build_memory_update_plan,
)
from limu.core.authorization import (
    AuthorizationDenied,
    AuthorizationService,
    AuthorizationStore,
    FileApprovalProvider,
    IdentityError,
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
    resolve_agent_principal,
)
from limu.core.contracts.event_store import JsonlEventStore
from limu.core.contracts.namespace import (
    NamespaceError,
    NamespaceKind,
    NamespacePolicyStore,
    canonical_bank_id,
    parse_namespace,
)
from limu.core.contracts.operation_types import (
    MEMORY_RECALL,
    MEMORY_RETAIN,
    MEMORY_UPDATE,
)
from limu.core.contracts.operations import (
    BackupResult,
    DeploymentPlan,
    E2EResult,
    RestoreResult,
)
from limu.core.contracts.provider import ProviderCapabilities, ProviderHealth
from limu.core.domain.check import CheckResult
from limu.core.domain.exit_code import ExitCode
from limu.core.domain.operation import new_operation_id
from limu.core.evidence import EvidenceStore
from limu.mcp import LIMUMCPServer, ToolError
from limu.mcp.server import build_stdio_server
from limu.providers.hindsight import host_adapters
from limu.sdk import LIMU


def _approver(principal_id: str = "local:operator") -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_id=principal_id,
        display_name=principal_id,
        roles=(PrincipalRole.APPROVER,),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-29T00:00:00Z"
        ),
    )


class _FakeProvider:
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

    def is_isolated_target(self, target: str) -> bool:
        return False

    def isolation_proof(self, target: str) -> None:
        return None


class _FakeMemoryOperations:
    """In-memory Hindsight REST stand-in recording every bank operation."""

    def __init__(self) -> None:
        self.banks: Dict[str, List[Dict[str, Any]]] = {}
        self.calls: List[Dict[str, Any]] = []
        self._counter = 0

    def create_backup(self, *, label: str | None = None) -> BackupResult:
        return BackupResult(backup_id="b", path="", checksum="", restore_verified=False)

    def list_backups(self) -> List[Dict[str, Any]]:
        return []

    def verify_backups(self) -> List[Dict[str, Any]]:
        return []

    def verify_backup(self, target: str) -> Dict[str, Any]:
        return {"ok": True}

    def test_restore(
        self, target: str, *, container_name: str = "hindsight-restore-drill"
    ) -> RestoreResult:
        return RestoreResult(
            target=target, container_name=container_name, restore_verified=False
        )

    def plan_deployment(self, mode: str) -> DeploymentPlan:
        return DeploymentPlan(mode=mode, commands=[], checks=[])

    def apply_deployment(self, mode: str) -> Dict[str, Any]:
        return {"ok": True}

    def run_e2e(self, **kwargs: Any) -> E2EResult:
        return E2EResult(stages=[], cleanup={"ok": True, "requested": True})

    def diagnose_status(self, status_code: int, body: str) -> List[Dict[str, Any]]:
        return []

    def deployment_tree(self) -> Dict[str, Any]:
        return {"installed": True, "compose_file": "", "detail": "fake"}

    def recall_memory(
        self, *, bank_id: str, query: str, budget: str = "mid"
    ) -> Dict[str, Any]:
        self.calls.append(
            {"op": "recall", "bank_id": bank_id, "query": query, "budget": budget}
        )
        items = [
            m
            for m in self.banks.get(bank_id, [])
            if m.get("state", "active") != "invalidated"
            and (query.lower() in m["content"].lower() or query == "*")
        ]
        return {"bank_id": bank_id, "results": items, "total": len(items)}

    def retain_memory(
        self,
        *,
        bank_id: str,
        content: str,
        context: str = "general",
        tags: List[str] | None = None,
        async_write: bool = False,
    ) -> Dict[str, Any]:
        self._counter += 1
        memory_id = f"mem-{self._counter}"
        entry = {
            "id": memory_id,
            "content": content,
            "context": context,
            "tags": list(tags or []),
            "state": "active",
            "async": async_write,
        }
        self.banks.setdefault(bank_id, []).append(entry)
        self.calls.append(
            {
                "op": "retain",
                "bank_id": bank_id,
                "memory_id": memory_id,
                "content": content,
                "async": async_write,
            }
        )
        return {
            "id": memory_id,
            "bank_id": bank_id,
            "stored": True,
            "async": async_write,
        }

    def update_memory(
        self, *, bank_id: str, memory_id: str, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        self.calls.append(
            {
                "op": "update",
                "bank_id": bank_id,
                "memory_id": memory_id,
                "payload": dict(payload),
            }
        )
        for item in self.banks.get(bank_id, []):
            if item["id"] == memory_id:
                item.update(payload)
                return {"id": memory_id, "bank_id": bank_id, "updated": dict(item)}
        raise KeyError(f"memory {memory_id!r} not found in {bank_id!r}")


def _build_agent_mcp(
    tmp_path: Path,
    *,
    host: str,
    profile: str,
    ops: _FakeMemoryOperations,
    policy_store: NamespacePolicyStore,
) -> tuple[LIMU, LIMUMCPServer, AuthorizationService]:
    auth_store = AuthorizationStore(tmp_path / "auth.json")
    approval_provider = FileApprovalProvider(secret_path=tmp_path / "approval.key")
    events = JsonlEventStore(tmp_path / "events.jsonl")
    evidence = EvidenceStore(tmp_path / "evidence")
    auth = AuthorizationService(
        store=auth_store,
        identity_resolver=lambda: resolve_agent_principal(host, profile),
        approver_resolver=lambda req=None, conf=None: _approver("local:operator"),
        approval_provider=approval_provider,
        event_store=events,
    )
    client = LIMU(
        mode="basic",
        requested_by=f"agent:{host}:{profile}",
        provider_factory=_FakeProvider,
        operations_factory=lambda: ops,
        authorization=auth,
        evidence=evidence,
        authorization_channel="mcp",
        host_id=host,
        profile_id=profile,
        namespace_policy=policy_store,
    )
    # Keep event log aligned in the temporary workspace for assertions.
    client.events = events
    client.executor.events = events
    return client, LIMUMCPServer(client=client), auth


def _issue_grant(
    auth: AuthorizationService,
    *,
    operation_type: str,
    namespace: str,
    scope: List[str],
    plan: Dict[str, Any],
) -> tuple[str, str]:
    req = auth.request(
        operation_id=new_operation_id(),
        operation_type=operation_type,
        target_id=namespace,
        allowed_scope=scope,
        plan=plan,
        justification="R3 test authorization",
    )
    conf = auth.confirmation_for(req)
    grant = auth.approve(
        req.request_id,
        approval_source="test",
        expires_in_seconds=600,
        max_uses=1,
        confirmation=conf,
    )
    return req.operation_id, grant.grant_id


# ── 1. Namespace parsing & canonical mapping ─────────────────────────────


def test_namespace_parsing_and_canonical_banks() -> None:
    p = parse_namespace("personal:alice")
    assert p.kind is NamespaceKind.PERSONAL
    assert p.canonical_bank_id == "personal-alice"

    proj = parse_namespace("project:limu_core-1")
    assert proj.kind is NamespaceKind.PROJECT
    assert proj.canonical_bank_id == "proj-limu_core-1"

    ag = parse_namespace("agent:hermes:dev-1")
    assert ag.kind is NamespaceKind.AGENT
    assert ag.canonical_bank_id == "agent-hermes-dev-1"
    assert ag.host == "hermes"
    assert ag.profile == "dev-1"

    assert canonical_bank_id("synthetic:e2e-bank") == "e2e-bank"

    for invalid in (
        "",
        "personal:",
        "project:../etc",
        "project:foo/bar",
        "project:UpperCase",
        "agent:hermes",
        "agent:hermes:one:two",
        "unknown:abc",
        "proj-raw-bank",
    ):
        with pytest.raises(NamespaceError):
            parse_namespace(invalid)


# ── 2. Server-side agent identity binding ────────────────────────────────


def test_server_side_agent_principal_and_mcp_startup_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("LIMU_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("LIMU_USER_STATE_DIR", str(tmp_path / "user"))

    principal = resolve_agent_principal("hermes", "work_profile")
    assert principal.principal_id == "agent:hermes:work_profile"
    assert principal.trust_level is TrustLevel.IDENTIFIED
    assert not principal.can_approve

    with pytest.raises(IdentityError):
        resolve_agent_principal("../evil", "default")
    with pytest.raises(IdentityError):
        resolve_agent_principal("codex", "bad/profile")

    stdio = build_stdio_server(["--host", "codex", "--profile", "runner1"])
    requester = stdio.server.client.authorization._identity_resolver()
    assert requester.principal_id == "agent:codex:runner1"

    # Caller-supplied agent_id or bank_id must be rejected at MCP input schema.
    with pytest.raises(ToolError):
        stdio.server.call_tool(
            "memory_recall",
            {"namespace": "project:limu", "query": "arch", "agent_id": "hermes"},
        )
    with pytest.raises(ToolError):
        stdio.server.call_tool(
            "memory_recall",
            {"namespace": "project:limu", "query": "arch", "bank_id": "proj-other"},
        )

    # An agent principal cannot approve its own authorization request.
    auth = stdio.server.client.authorization
    req = auth.request(
        operation_id=new_operation_id(),
        operation_type=MEMORY_RETAIN,
        target_id="project:limu",
        allowed_scope=list(MEMORY_RETAIN_SCOPE),
        plan=build_memory_retain_plan("project:limu", "secret decision"),
    )
    self_auth = AuthorizationService(
        store=auth._store,
        identity_resolver=lambda: principal,
        approver_resolver=lambda _r=None, _c=None: PrincipalIdentity(
            principal_id=principal.principal_id,
            display_name="forged",
            roles=(PrincipalRole.APPROVER,),
            trust_level=TrustLevel.TRUSTED_SESSION,
            verification=VerificationContext(
                mechanism="test", verified_at="2026-12-29T00:00:00Z"
            ),
        ),
    )
    with pytest.raises(AuthorizationDenied):
        self_auth.approve(req.request_id, approval_source="agent")


# ── 3. Isolation & fail-closed guards ────────────────────────────────────


def test_namespace_guard_isolation_and_fail_closed(tmp_path: Path) -> None:
    ops = _FakeMemoryOperations()
    policy = NamespacePolicyStore(tmp_path / "namespaces.json")
    client, mcp, auth = _build_agent_mcp(
        tmp_path, host="hermes", profile="dev", ops=ops, policy_store=policy
    )

    # Synthetic namespaces are always refused for business memory ops.
    res_synth = mcp.call_tool(
        "memory_recall", {"namespace": "synthetic:e2e-bank", "query": "*"}
    )
    assert res_synth["refused"] is True
    assert res_synth["exit_code"] == int(ExitCode.REFUSED)
    assert ops.calls == []

    # Raw bank IDs without namespace prefix are refused.
    res_raw = mcp.call_tool("memory_recall", {"namespace": "proj-limu", "query": "*"})
    assert res_raw["refused"] is True
    assert res_raw["exit_code"] == int(ExitCode.REFUSED)
    assert ops.calls == []

    # Private personal namespace rejects agent principal.
    res_personal = mcp.call_tool(
        "memory_recall", {"namespace": "personal:alice", "query": "*"}
    )
    assert res_personal["refused"] is True
    assert res_personal["exit_code"] == int(ExitCode.REFUSED)

    # Agent self-namespace works for owner (agent:hermes:dev) and refuses codex.
    res_own_agent = mcp.call_tool(
        "memory_recall", {"namespace": "agent:hermes:dev", "query": "*"}
    )
    assert res_own_agent["refused"] is False
    assert res_own_agent["summary"]["bank_id"] == "agent-hermes-dev"

    res_other_agent = mcp.call_tool(
        "memory_recall", {"namespace": "agent:codex:default", "query": "*"}
    )
    assert res_other_agent["refused"] is True
    assert res_other_agent["exit_code"] == int(ExitCode.REFUSED)

    # Project namespace without explicit policy fails closed.
    res_proj_denied = mcp.call_tool(
        "memory_recall", {"namespace": "project:limu", "query": "*"}
    )
    assert res_proj_denied["refused"] is True
    assert res_proj_denied["exit_code"] == int(ExitCode.REFUSED)

    # Caller-injected resolved_bank_id in Executor metadata cannot bypass guard.
    outcome = client.executor.run(
        operation_type=MEMORY_RECALL,
        mode=client._context.mode_for(side_effecting=False),
        target="project:limu",
        implementation_args={"namespace": "project:limu", "query": "*"},
        requested_by="agent:hermes:dev",
        principal=resolve_agent_principal("hermes", "dev"),
        metadata={
            "namespace": "project:limu",
            "resolved_bank_id": "hijacked-bank",
            "namespace_decision": {"allowed": True},
        },
    )
    assert outcome.refused is True
    assert outcome.context.metadata.get("resolved_bank_id") is None
    assert ops.calls[-1]["bank_id"] == "agent-hermes-dev"

    # Corrupt namespaces.json fails closed instead of falling back to defaults.
    (tmp_path / "namespaces.json").write_text("{corrupt json", encoding="utf-8")
    res_corrupt = mcp.call_tool(
        "memory_recall", {"namespace": "agent:hermes:dev", "query": "*"}
    )
    assert res_corrupt["refused"] is True
    assert res_corrupt["exit_code"] == int(ExitCode.REFUSED)


# ── 4. Multi-agent shared workflow & revocation (R4 core flow offline) ───


def test_r3_multi_agent_shared_memory_and_revocation(tmp_path: Path) -> None:
    ops = _FakeMemoryOperations()
    policy = NamespacePolicyStore(tmp_path / "namespaces.json")
    ns = "project:limu_alpha"

    policy.grant_access(ns, principal_id="agent:hermes:dev", access=("read", "write"))
    policy.grant_access(
        ns, principal_id="agent:codex:default", access=("read", "write")
    )
    policy.grant_access(
        ns, principal_id="agent:cursor:default", access=("read", "write")
    )

    hermes_client, hermes_mcp, hermes_auth = _build_agent_mcp(
        tmp_path, host="hermes", profile="dev", ops=ops, policy_store=policy
    )
    _, codex_mcp, codex_auth = _build_agent_mcp(
        tmp_path, host="codex", profile="default", ops=ops, policy_store=policy
    )
    _, cursor_mcp, cursor_auth = _build_agent_mcp(
        tmp_path, host="cursor", profile="default", ops=ops, policy_store=policy
    )

    # Unauthorized write (missing grant) must refuse with 0 backend writes.
    no_grant = hermes_mcp.call_tool(
        "memory_retain",
        {"namespace": ns, "content": "unapproved decision"},
    )
    assert no_grant["refused"] is True
    assert no_grant["exit_code"] == int(ExitCode.REFUSED)
    assert ops.calls == []

    # Step 1: Hermes writes architecture decision.
    d1 = "ADR: use LIMU three-tier namespaces for shared memory"
    op1, g1 = _issue_grant(
        hermes_auth,
        operation_type=MEMORY_RETAIN,
        namespace=ns,
        scope=list(MEMORY_RETAIN_SCOPE),
        plan=build_memory_retain_plan(ns, d1, context="architecture", tags=["adr"]),
    )
    r1 = hermes_mcp.call_tool(
        "memory_retain",
        {
            "namespace": ns,
            "content": d1,
            "context": "architecture",
            "tags": ["adr"],
            "grant_id": g1,
            "operation_id": op1,
        },
    )
    assert r1["refused"] is False
    assert r1["exit_code"] == int(ExitCode.SUCCESS)
    assert r1["summary"]["bank_id"] == "proj-limu_alpha"
    mem1_id = r1["summary"]["response"]["id"]

    # Step 2: Codex recalls Hermes decision and retains implementation note.
    codex_read = codex_mcp.call_tool(
        "memory_recall", {"namespace": ns, "query": "three-tier namespaces"}
    )
    assert codex_read["refused"] is False
    assert len(codex_read["summary"]["results"]) == 1

    d2 = "Impl: namespace_guard enforced inside Executor.run"
    op2, g2 = _issue_grant(
        codex_auth,
        operation_type=MEMORY_RETAIN,
        namespace=ns,
        scope=list(MEMORY_RETAIN_SCOPE),
        plan=build_memory_retain_plan(ns, d2, context="implementation"),
    )
    r2 = codex_mcp.call_tool(
        "memory_retain",
        {
            "namespace": ns,
            "content": d2,
            "context": "implementation",
            "grant_id": g2,
            "operation_id": op2,
        },
    )
    assert r2["refused"] is False

    # Step 3: Cursor recalls and updates first memory unit.
    cursor_read = cursor_mcp.call_tool(
        "memory_recall", {"namespace": ns, "query": "namespace_guard"}
    )
    assert cursor_read["refused"] is False
    assert len(cursor_read["summary"]["results"]) == 1

    upd_payload = {"content": d1 + " (verified by cursor)"}
    op3, g3 = _issue_grant(
        cursor_auth,
        operation_type=MEMORY_UPDATE,
        namespace=ns,
        scope=list(MEMORY_UPDATE_SCOPE),
        plan=build_memory_update_plan(ns, mem1_id, payload=upd_payload),
    )
    r3 = cursor_mcp.call_tool(
        "memory_update",
        {
            "namespace": ns,
            "memory_id": mem1_id,
            "content": upd_payload["content"],
            "grant_id": g3,
            "operation_id": op3,
        },
    )
    assert r3["refused"] is False

    # Step 4: New Hermes session recalls Cursor's update.
    _, hermes_mcp_2, _ = _build_agent_mcp(
        tmp_path, host="hermes", profile="dev", ops=ops, policy_store=policy
    )
    hermes_reread = hermes_mcp_2.call_tool(
        "memory_recall", {"namespace": ns, "query": "verified by cursor"}
    )
    assert hermes_reread["refused"] is False
    assert len(hermes_reread["summary"]["results"]) == 1

    # Step 5: Revoke Cursor's write permission -> write refuses even with valid grant!
    policy.revoke_access(ns, principal_id="agent:cursor:default", access=("write",))
    cursor_read_after = cursor_mcp.call_tool(
        "memory_recall", {"namespace": ns, "query": "verified by cursor"}
    )
    assert cursor_read_after["refused"] is False  # read still allowed

    op4, g4 = _issue_grant(
        cursor_auth,
        operation_type=MEMORY_RETAIN,
        namespace=ns,
        scope=list(MEMORY_RETAIN_SCOPE),
        plan=build_memory_retain_plan(ns, "after revoke"),
    )
    calls_before = len(ops.calls)
    r4 = cursor_mcp.call_tool(
        "memory_retain",
        {
            "namespace": ns,
            "content": "after revoke",
            "grant_id": g4,
            "operation_id": op4,
        },
    )
    assert r4["refused"] is True
    assert r4["exit_code"] == int(ExitCode.REFUSED)
    assert len(ops.calls) == calls_before

    # Step 6: Audit events record the namespace refusal.
    events = list(hermes_client.events.read_events())
    assert any(e.get("event") == "namespace_refused" for e in events)
    assert any(e.get("event") == "completed" for e in events)


# ── 5. Refactored Host Adapters ──────────────────────────────────────────


def test_host_adapters_configure_limu_mcp_and_reject_direct_bypass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(host_adapters, "HOME", tmp_path)

    # Cursor: removes legacy direct hindsight /mcp/ bypass and installs limu-mcp.
    cursor_path = tmp_path / ".cursor" / "mcp.json"
    cursor_path.parent.mkdir(parents=True, exist_ok=True)
    cursor_path.write_text(
        json.dumps(
            {"mcpServers": {"hindsight": {"url": "http://127.0.0.1:8888/mcp/"}}}
        ),
        encoding="utf-8",
    )
    cursor = host_adapters.CursorAdapter()
    assert cursor.verify()["ok"] is False
    cursor.configure("http://127.0.0.1:8888", profile="work")
    cursor_verify = cursor.verify()
    assert cursor_verify["ok"] is True
    assert "hindsight" not in cursor_verify["servers"]
    assert Path(cursor_verify["limu_servers"]["limu"]["command"]).name == "limu-mcp"
    assert cursor_verify["limu_servers"]["limu"]["args"] == [
        "--host",
        "cursor",
        "--profile",
        "work",
        "--mode",
        "basic",
    ]

    # Codex: removes legacy server-everything placeholder, preserves other tables.
    codex_path = tmp_path / ".codex" / "config.toml"
    codex_path.parent.mkdir(parents=True, exist_ok=True)
    codex_path.write_text(
        'model = "o3"\n\n'
        "[mcp_servers.hindsight]\n"
        'command = "npx"\n'
        'args = ["-y", "@modelcontextprotocol/server-everything"]\n'
        'url = "http://127.0.0.1:8888/mcp/"\n\n'
        "[features]\n"
        "fast = true\n",
        encoding="utf-8",
    )
    codex = host_adapters.CodexAdapter()
    assert codex.verify()["ok"] is False
    codex.configure("http://127.0.0.1:8888", profile="dev")
    codex_verify = codex.verify()
    assert codex_verify["ok"] is True
    assert Path(codex_verify["limu_servers"]["limu"]["command"]).name == "limu-mcp"
    assert "[features]" in codex_path.read_text(encoding="utf-8")
    assert "server-everything" not in codex_path.read_text(encoding="utf-8")

    # Hermes: updates existing hindsight/config.json AND configures config.yaml with limu-mcp.
    hermes_hindsight = (
        tmp_path / ".hermes" / "profiles" / "alpha" / "hindsight" / "config.json"
    )
    hermes_hindsight.parent.mkdir(parents=True, exist_ok=True)
    hermes_hindsight.write_text(json.dumps({"mode": "embedded"}), encoding="utf-8")
    hermes = host_adapters.HermesAdapter()
    hermes.configure("http://127.0.0.1:8888")
    hermes_verify = hermes.verify()
    assert hermes_verify["ok"] is True
    assert len(hermes_verify["mcp_configs"]) == 2
    assert any(c["path"].endswith("config.yaml") for c in hermes_verify["mcp_configs"])
    assert (
        json.loads(hermes_hindsight.read_text(encoding="utf-8"))["api_url"]
        == "http://127.0.0.1:8888"
    )


# ── 6. CLI namespace & memory smoke ──────────────────────────────────────


def test_cli_namespace_commands_and_fail_closed_memory_recall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("LIMU_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("LIMU_USER_STATE_DIR", str(tmp_path / "user"))

    rc_grant = cli_main(
        [
            "namespace",
            "grant",
            "project:cli_demo",
            "--principal",
            "agent:hermes:default",
            "--access",
            "read",
            "--output",
            "json",
        ]
    )
    assert rc_grant == int(ExitCode.SUCCESS)
    granted = json.loads(capsys.readouterr().out)
    assert granted["canonical_bank_id"] == "proj-cli_demo"
    assert granted["readers"] == ["agent:hermes:default"]

    rc_list = cli_main(["namespace", "list", "--output", "json"])
    assert rc_list == int(ExitCode.SUCCESS)
    listed = json.loads(capsys.readouterr().out)
    assert len(listed["namespaces"]) == 1

    # Local CLI caller (`client:cli`) lacks access on project:cli_demo -> REFUSED (3).
    rc_recall = cli_main(
        [
            "memory",
            "recall",
            "--namespace",
            "project:cli_demo",
            "--query",
            "test",
            "--output",
            "json",
        ]
    )
    assert rc_recall == int(ExitCode.REFUSED)
    recall_payload = json.loads(capsys.readouterr().out)
    assert recall_payload["refused"] is True
    assert recall_payload["checks"][0]["name"] == "guard.namespace"


def test_stdio_server_emits_mcp_call_tool_result_envelope(tmp_path: Path) -> None:
    from limu.mcp.server import StdioServer

    ops = _FakeMemoryOperations()
    policy = NamespacePolicyStore(tmp_path / "namespaces.json")
    ns = "project:wire_check"
    policy.grant_access(ns, principal_id="agent:hermes:dev", access=("read", "write"))
    _, mcp, auth = _build_agent_mcp(
        tmp_path, host="hermes", profile="dev", ops=ops, policy_store=policy
    )
    stdio = StdioServer(mcp)

    # Denied call sets content, structuredContent, and isError=True.
    denied = stdio.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "memory_recall",
                "arguments": {"namespace": "PMem", "query": "x"},
            },
        }
    )
    assert denied is not None
    res_d = denied["result"]
    assert res_d["isError"] is True
    assert res_d["content"][0]["type"] == "text"
    assert res_d["structuredContent"]["refused"] is True

    # Authorized async retain forwards async=True and sets isError=False.
    content = "stdio wire envelope decision"
    op_id, grant_id = _issue_grant(
        auth,
        operation_type=MEMORY_RETAIN,
        namespace=ns,
        scope=list(MEMORY_RETAIN_SCOPE),
        plan=build_memory_retain_plan(ns, content),
    )
    allowed = stdio.handle(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "memory_retain",
                "arguments": {
                    "namespace": ns,
                    "content": content,
                    "async": True,
                    "grant_id": grant_id,
                    "operation_id": op_id,
                },
            },
        }
    )
    assert allowed is not None
    res_a = allowed["result"]
    assert res_a["isError"] is False
    assert res_a["content"][0]["type"] == "text"
    assert res_a["structuredContent"]["summary"]["response"]["async"] is True
    assert ops.calls[-1]["async"] is True
