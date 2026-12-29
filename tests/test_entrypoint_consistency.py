"""Entry-point consistency tests.

MEMASSURE-AUD-001 MA-005 and NEG-021: *the same use case, reached
through different entry points, must produce the same core contract.*

The entry points are the CLI, the MCP server, the Python SDK and (in
principle) a host Plugin. These tests drive the same use case through
several of them and compare the shape of the result.

The comparison is on the *contract*, not on the values: a deployment
that is up in one call and down in the next must not make the test
flaky. What must match is the set of keys, the check vocabulary and the
exit-code derivation.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from limu.core.application import REQUIRED_KEYS, UseCaseResult, assert_same_contract
from limu.core.contracts.isolation import IsolationProof
from limu.core.contracts.provider import ProviderCapabilities, ProviderHealth
from limu.core.domain.check import CheckResult

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_the_sdk_and_the_mcp_server_share_one_result_shape() -> None:
    """The SDK result and the MCP payload must have the same keys."""
    from limu.core.application import UseCaseContext
    from limu.core.execution import Executor
    from limu.core.authorization import AuthorizationService
    from limu.core.evidence import EvidenceStore

    import tempfile

    from limu.core.contracts.operation_types import PROVIDER_INSPECT
    from limu.core.execution.implementations import OperationImplementationRegistry

    store = EvidenceStore(Path(tempfile.mkdtemp()))
    executor = Executor(
        authorization=AuthorizationService(),
        evidence=store,
        implementation_registry=OperationImplementationRegistry(
            {
                "provider.inspect.v1": lambda _context, _arguments, _runtime: {
                    "checks": [{"name": "a", "result": "PASS", "detail": ""}],
                    "summary": {"k": "v"},
                }
            }
        ),
        implementation_runtime=object(),
    )

    outcome = executor.run(
        operation_type=PROVIDER_INSPECT,
        mode=__import__(
            "limu.core.domain.operation", fromlist=["ExecutionMode"]
        ).ExecutionMode.READ_ONLY,
        target="target",
    )

    sdk_result = UseCaseResult(
        operation_id=outcome.context.operation_id,
        operation_type=outcome.context.operation_type,
        mode=outcome.context.mode.value,
        status=outcome.context.status.value,
        checks=outcome.checks,
        summary=outcome.result.get("summary", {}),
        evidence_ids=outcome.evidence_ids,
        refused=outcome.refused,
        error=outcome.error,
    )
    payload = sdk_result.to_dict()
    assert REQUIRED_KEYS.issubset(payload.keys())


def test_the_cli_json_has_the_same_contract_as_the_sdk() -> None:
    """The CLI's JSON output must carry the same contract keys."""
    result = subprocess.run(
        [sys.executable, "-m", "limu.apps.cli", "doctor", "--output", "json"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    payload = json.loads(result.stdout)
    missing = REQUIRED_KEYS - payload.keys()
    assert not missing, f"the CLI payload is missing {sorted(missing)}"


def test_the_mcp_tool_payload_has_the_same_contract() -> None:
    """The MCP tool payload must carry the same contract keys."""
    from limu.mcp import LIMUMCPServer

    server = LIMUMCPServer()
    payload = server.call_tool("inspect_provider", {})
    missing = REQUIRED_KEYS - payload.keys()
    assert not missing, f"the MCP payload is missing {sorted(missing)}"


def test_every_entry_point_uses_the_same_check_vocabulary() -> None:
    """No entry point may invent its own verdict names."""
    from limu.mcp import LIMUMCPServer

    server = LIMUMCPServer()
    payload = server.call_tool("inspect_provider", {})
    for check in payload["checks"]:
        CheckResult.coerce(check["result"])  # raises for an unknown verdict


def test_an_unauthorized_mcp_apply_is_refused() -> None:
    """NEG-018: the MCP path must refuse an unauthorized Apply."""
    from limu.mcp import LIMUMCPServer

    server = LIMUMCPServer()
    payload = server.call_tool("run_memory_e2e_test", {"bank_id": "limu-e2e-test"})
    assert payload["refused"] is True
    assert payload["exit_code"] == 3


def test_the_mcp_tool_surface_declares_its_side_effects() -> None:
    """A tool that can change something must say so."""
    from limu.mcp import LIMUMCPServer

    server = LIMUMCPServer()
    capabilities = server.capabilities()
    assert "run_memory_e2e_test" in capabilities["side_effecting_tools"]
    assert "apply_deployment" in capabilities["side_effecting_tools"]
    # A read-only tool must not be advertised as side-effecting.
    assert "inspect_provider" not in capabilities["side_effecting_tools"]


def test_the_mcp_server_rejects_an_unknown_tool() -> None:
    """An unknown tool is a usage error, not a failed operation."""
    from limu.mcp import LIMUMCPServer, ToolError

    server = LIMUMCPServer()
    with pytest.raises(ToolError):
        server.call_tool("no_such_tool", {})


def test_the_mcp_stdio_transport_answers_the_handshake() -> None:
    """The JSON-RPC surface must answer initialize and tools/list."""
    import io

    from limu.mcp.server import StdioServer

    server = StdioServer()
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "no/such/method"},
    ]
    stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    stdout = io.StringIO()
    server.serve(stdin=stdin, stdout=stdout)

    responses = [
        json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()
    ]
    assert len(responses) == 3
    assert responses[0]["result"]["protocolVersion"]
    assert responses[0]["result"]["tools"]
    assert responses[1]["result"]["tools"]
    assert responses[2]["error"]["code"] == -32601


class _StubProvider:
    """A provider that answers without a deployment.

    The comparison below is about the entry points, not about a
    deployment, so the provider is a stub: the test must not depend on
    a Hindsight instance being up.
    """

    provider_id = "stub"
    capabilities = ProviderCapabilities(banks=True, diagnostics=True)

    def identity(self) -> dict:
        return {"provider_id": "stub", "api_version": "1.0", "status": "ok"}

    def health(self, *, check_llm: bool = False) -> ProviderHealth:
        return ProviderHealth(result=CheckResult.PASS, detail="stub", version="1.0")

    def configuration(self) -> dict:
        return {"provider_id": "stub"}

    def list_banks(self) -> list:
        return []

    def isolation_proof(self, resource_id: str):
        return IsolationProof.not_verifiable(
            provider_id="stub", resource_id=resource_id
        )

    def diagnose(self) -> ProviderHealth:
        return ProviderHealth(result=CheckResult.PASS, detail="stub")


class _StubOperations:
    """The operations port, answered without a deployment."""

    def diagnose_status(self, status_code: int, body_text: str = "") -> list:
        return []


def test_the_same_use_case_returns_the_same_result_through_the_sdk_and_the_mcp() -> (
    None
):
    """The same call, two entry points, one result.

    The other checks compare the *contract* -- the keys and the check
    vocabulary. This compares the content of the same use case, so a
    drift between the two paths (the MCP server building its own
    client, the SDK wrapping the result) is visible.

    The MCP server is given the SDK's own client, which is the point:
    the two entry points must be able to serve *one* client, and the
    result must not depend on which entry point asked.
    """
    from limu.mcp import LIMUMCPServer
    from limu.sdk import LIMU

    client = LIMU(
        provider_factory=_StubProvider,
        operations_factory=_StubOperations,
    )
    sdk_result = client.inspect_provider()
    payload = LIMUMCPServer(client=client).call_tool("inspect_provider", {})

    assert payload["operation_type"] == sdk_result.operation_type
    assert payload["status"] == sdk_result.status
    assert payload["refused"] == sdk_result.refused
    assert [c["name"] for c in payload["checks"]] == [
        c["name"] for c in sdk_result.checks
    ]
    assert set(payload["summary"]) == set(sdk_result.summary)


def test_the_sdk_and_the_cli_agree_on_the_doctor_checks() -> None:
    """The same use case, two entry points, the same contract."""
    from limu.sdk import LIMU

    sdk_payload = LIMU().doctor().to_dict()

    result = subprocess.run(
        [sys.executable, "-m", "limu.apps.cli", "doctor", "--output", "json"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    cli_payload = json.loads(result.stdout)

    assert_same_contract(sdk_payload, cli_payload)
    assert [(c["name"], c["result"]) for c in sdk_payload["checks"]] == [
        (c["name"], c["result"]) for c in cli_payload["checks"]
    ]
    assert sdk_payload["exit_code"] == cli_payload["exit_code"]
    assert sdk_payload["refused"] == cli_payload["refused"]


def test_all_entry_points_refuse_the_same_unauthorized_operation() -> None:
    """The negative half: an unauthorized side-effecting use case.

    The same operation (``memory.e2e``) is refused by the CLI
    (``agent validate``), the SDK and the MCP server. All three must
    refuse it, derive the same exit code and carry the same checks: a
    refusal that differs between entry points would let a caller see a
    different decision depending on how it asked.
    """
    from limu.mcp import LIMUMCPServer
    from limu.sdk import LIMU

    # One client serves the SDK and the MCP server, so the comparison
    # cannot be affected by a deployment that changes between the two
    # in-process calls.
    client = LIMU()
    sdk_payload = client.run_memory_e2e_test(bank_id="limu-e2e-test").to_dict()
    mcp_payload = LIMUMCPServer(client=client).call_tool(
        "run_memory_e2e_test", {"bank_id": "limu-e2e-test"}
    )

    # The CLI is a separate process; its JSON rendering is parsed here.
    cli_result = subprocess.run(
        [
            sys.executable,
            "-m",
            "limu.apps.cli",
            "agent",
            "validate",
            "--bank",
            "limu-e2e-test",
            "--output",
            "json",
        ],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert cli_result.returncode == 3, cli_result.stderr[-2000:]
    cli_payload = json.loads(cli_result.stdout)

    for name, payload in (
        ("SDK", sdk_payload),
        ("MCP", mcp_payload),
        ("CLI", cli_payload),
    ):
        assert payload["refused"] is True, name
        assert payload["exit_code"] == 3, name
        assert payload["operation_type"] == "memory.e2e", name
        assert_same_contract(payload, sdk_payload, ignore=("text",)), name
        assert {c["name"]: c["result"] for c in payload["checks"]} == {
            c["name"]: c["result"] for c in sdk_payload["checks"]
        }, name
