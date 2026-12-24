"""ADR-032: the isolation declaration and the E2E grant binding.

Two rules are pinned here, because both were broken in the running
system and both were only visible in a live end-to-end run:

1. **The isolation declaration.** Hindsight 1.3.0's REST bank object
   carries no ``purpose`` and no ``tags`` (``CreateBankRequest`` /
   ``BankListItem`` have neither, and ``PATCH /banks/{id}/config``
   rejects them). The provider therefore proves isolation from the
   *live server* (the bank exists) **and** its own manifest (the bank is
   declared disposable). The bank's name is never consulted.

2. **The E2E grant binding.** A grant is bound to an operation id and to
   a plan digest (ADR-025). The authorization request must therefore
   build the *same* plan as the run, and the run must use the request's
   operation id -- otherwise ``limu agent validate --grant`` can
   never claim anything it was granted.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from limu.core.authorization import plan_digest
from limu.core.application.integration import build_e2e_plan


REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_ROOT = REPO_ROOT / "memory-bank"


# ── 1. the isolation declaration ──────────────────────────────────────


def _manifest(bank_id: str) -> dict:
    path = MANIFEST_ROOT / bank_id / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_the_manifest_schema_accepts_an_isolation_declaration() -> None:
    """The schema must accept ``isolation`` and reject a broken one."""
    from jsonschema import Draft202012Validator

    schema = json.loads(
        (MANIFEST_ROOT / "manifest.schema.json").read_text(encoding="utf-8")
    )
    validator = Draft202012Validator(schema)

    good = _manifest("limu-e2e-test")
    errors = sorted(validator.iter_errors(good), key=lambda e: list(map(str, e.path)))
    assert not errors, f"the e2e manifest does not validate: {errors}"

    broken = json.loads(json.dumps(good))
    broken["isolation"] = {"disposable": "yes"}
    assert list(validator.iter_errors(broken)), (
        "a non-boolean disposable must not validate"
    )


def test_the_e2e_bank_is_declared_disposable_and_the_others_are_not() -> None:
    """Only the synthetic validation bank carries a disposable declaration."""
    from limu.providers.hindsight.banks import load_manifests

    banks = {b.bank_id: b for b in load_manifests()}

    e2e = banks.get("limu-e2e-test")
    assert e2e is not None, "the e2e bank has no manifest"
    assert e2e.isolation_disposable is True
    assert e2e.isolation_reason, "a disposable declaration must state a reason"

    for bank_id, bank in banks.items():
        if bank_id == "limu-e2e-test":
            continue
        assert bank.isolation_disposable is False, (
            f"bank {bank_id!r} claims to be disposable; only the dedicated "
            "synthetic validation bank may"
        )


def test_the_e2e_bank_is_not_in_the_routing_table() -> None:
    """A disposable bank must not sit on any agent's read/write path."""
    routing = (MANIFEST_ROOT / "ROUTING.md").read_text(encoding="utf-8")
    table = [
        line for line in routing.splitlines() if line.startswith("|") and "`" in line
    ]
    for line in table:
        if "limu-e2e-test" not in line:
            continue
        # The only permitted mention is the verification-bank row, which
        # must say that no agent writes to it.
        assert "无 Agent 写入" in line, (
            f"the routing table routes the disposable bank to an agent: {line}"
        )


def test_the_routing_table_is_parsed_into_the_routed_banks(tmp_path) -> None:
    """The runtime rule parses a routing table, so it cannot drift.

    The real routing table is private (AUD-002-011): the product repo keeps
    a sanitized template. This test pins the parser with a synthetic table
    carrying the same bank set, so a change to the parsing rule cannot
    hide a routing drift.
    """
    from limu.providers.hindsight.banks import routed_bank_ids

    table = tmp_path / "ROUTING.md"
    table.write_text(
        "# Routing\n\n"
        "## 路由表\n\n"
        "| Agent / Profile | 主 Bank（写入） | 只读副 Bank（recall） | 说明 |\n"
        "|---|---|---|---|\n"
        "| `a` | `bank-a` | `bank-b`, `bank-c`, `bank-d`, `bank-e` | x |\n",
        encoding="utf-8",
    )

    routed = routed_bank_ids(table)
    assert routed == {
        "bank-a",
        "bank-b",
        "bank-c",
        "bank-d",
        "bank-e",
    }, f"the parsed routing table changed: {sorted(routed)}"
    assert "limu-e2e-test" not in routed, (
        "the disposable validation bank must not be a routed bank"
    )


def test_a_routed_bank_is_never_proved_disposable() -> None:
    """The runtime check: a routed bank is refused even if it claims to be."""
    from limu.core.contracts.isolation import IsolationProofState
    from limu.providers.hindsight.adapter import HindsightProvider

    provider = HindsightProvider.__new__(HindsightProvider)
    provider.mode = "basic"
    provider.api_url = "http://127.0.0.1:1"
    provider.timeout = 1

    # The declaration lookup is stubbed so the *routing* rule is what is
    # under test: the bank claims to be disposable, and it is routed.
    provider._isolation_declaration = lambda _rid: {
        "disposable": True,
        "reason": "claimed disposable",
        "boundary": "dedicated_test_bank",
    }
    provider._routed_bank_ids = lambda: {"personal-bryan"}

    # The server is unreachable, so the proof is refused before the
    # routing check. Serve the bank to reach it.
    class _Client:
        def list_banks(self):
            return [{"bank_id": "personal-bryan", "name": "personal-bryan"}]

    provider._client = _Client()
    proof = provider._isolation_proof_unkeyed("personal-bryan")
    assert proof.state is IsolationProofState.NOT_VERIFIABLE
    assert "routed" in proof.detail, proof.detail


def test_a_bank_without_a_declaration_is_not_provable_as_isolated() -> None:
    """No declaration means no proof -- never a permit."""
    from limu.core.contracts.isolation import IsolationProofState
    from limu.providers.hindsight.adapter import HindsightProvider

    provider = HindsightProvider.__new__(HindsightProvider)
    provider.mode = "basic"
    provider.api_url = "http://127.0.0.1:1"  # unreachable on purpose
    provider.timeout = 1

    # An unreachable server proves nothing, and the declaration is not
    # consulted to override that.
    proof = provider._isolation_proof_unkeyed("limu-e2e-test")
    assert proof.state is IsolationProofState.NOT_VERIFIABLE


def test_the_isolation_declaration_is_read_from_the_manifest() -> None:
    """The provider's declaration lookup returns the manifest's claim."""
    from limu.providers.hindsight.adapter import HindsightProvider

    provider = HindsightProvider.__new__(HindsightProvider)
    provider.mode = "basic"
    provider.api_url = "http://127.0.0.1:1"
    provider.timeout = 1

    declared = provider._isolation_declaration("limu-e2e-test")
    assert declared is not None, "the e2e bank has no declaration"
    assert declared["disposable"] is True
    assert declared["reason"]
    assert declared["boundary"] == "dedicated_test_bank"

    missing = provider._isolation_declaration("no-such-bank")
    assert missing is None, "an undeclared bank must have no declaration"


# ── 2. the E2E plan and operation binding ──────────────────────────────


def test_the_e2e_plan_is_deterministic_and_describes_only_the_work() -> None:
    """The plan must be stable across runs and free of run-specific ids."""
    first = build_e2e_plan("limu-e2e-test", "hermes", True, True)
    second = build_e2e_plan("limu-e2e-test", "hermes", True, True)
    assert first == second
    assert plan_digest(first) == plan_digest(second)

    # No marker, no verdict, no timestamp: the digest must be
    # reproducible for the operator (ADR-025).
    serialized = json.dumps(first, sort_keys=True)
    assert "marker" not in serialized
    assert "isolation" not in serialized
    assert "timestamp" not in serialized


def test_the_authorization_request_builds_the_same_plan_as_the_run() -> None:
    """The CLI's request plan must equal the run's plan, digest included."""
    import inspect

    import limu.apps.cli as cli_module

    source = inspect.getsource(cli_module.auth_request)
    assert "build_e2e_plan" in source, (
        "the authorization request does not build the E2E plan; the grant's "
        "plan digest could never match the run's"
    )


def test_the_validate_command_accepts_the_operation_id() -> None:
    """The run must be able to use the operation the grant is bound to."""
    import inspect

    import limu.apps.cli as cli_module

    source = inspect.getsource(cli_module.agent_validate)
    assert "--operation-id" in source
    assert "operation_id=operation_id" in source, (
        "the operation id is not passed to the run, so a grant bound to it "
        "can never be claimed"
    )


def test_the_sdk_exposes_the_operation_id_too() -> None:
    """The SDK and the CLI must agree on the binding (REV-007 F16)."""
    import inspect

    from limu.sdk import MemAssure

    signature = inspect.signature(MemAssure.run_memory_e2e_test)
    assert "operation_id" in signature.parameters


def test_the_mcp_tool_accepts_the_operation_id() -> None:
    """The MCP surface is a third entry point: it needs the same binding.

    A grant is bound to the operation that requested it (ADR-025). Without
    ``operation_id`` in the tool schema, a grant passed over MCP could
    never be claimed -- the same defect the CLI and the SDK had.
    """
    from limu.mcp import MemAssureMCPServer

    schema = None
    for tool in MemAssureMCPServer().list_tools():
        if tool["name"] == "run_memory_e2e_test":
            schema = tool["inputSchema"]
            break
    assert schema is not None, "the e2e tool is missing"
    properties = schema.get("properties", {})
    assert "operation_id" in properties, (
        "the MCP e2e tool cannot pass the operation id a grant is bound to"
    )
    assert properties["operation_id"]["type"] == "string"


def test_the_mcp_tool_rejects_a_non_string_operation_id() -> None:
    """The new property is schema-validated like every other one."""
    from limu.mcp import MemAssureMCPServer, ToolError

    server = MemAssureMCPServer()
    with pytest.raises(ToolError):
        server.call_tool(
            "run_memory_e2e_test",
            {"bank_id": "test-bank", "operation_id": 123},
        )
