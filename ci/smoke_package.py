"""Install-one-distribution smoke test.

Usage: python ci/smoke_package.py <distribution>
The distribution must already be installed in the current environment.
"""

import subprocess
import sys


def check_cli() -> None:
    from memassure.apps.cli import main

    assert callable(main), main
    proc = subprocess.run(["memassure", "--help"], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "Usage" in proc.stdout, proc.stdout[:400]


def check_provider() -> None:
    from memassure.providers.hindsight.adapter import HindsightProvider

    assert callable(HindsightProvider), HindsightProvider


def check_sdk() -> None:
    from memassure.sdk import MemAssure

    client = MemAssure()
    for name in (
        "inspect_provider",
        "generate_report",
        "request_authorization",
        "approve_authorization",
        "hosts",
    ):
        assert hasattr(client, name), name


def check_mcp() -> None:
    from memassure.mcp import MemAssureMCPServer
    from memassure.mcp.server import StdioServer

    server = MemAssureMCPServer()
    tools = server.list_tools()
    assert tools, "no tools registered"
    names = [tool.get("name") for tool in tools]
    assert "inspect_environment" in names, names
    assert callable(server.call_tool)
    reply = StdioServer(server).handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    )
    assert reply["result"]["tools"], reply


def main() -> int:
    dist = sys.argv[1]
    checks = {
        "memassure-core": lambda: None,
        "memassure-cli": check_cli,
        "memassure-provider-hindsight": check_provider,
        "memassure": check_sdk,
        "memassure-mcp": check_mcp,
    }
    if dist not in checks:
        raise SystemExit(f"unknown distribution: {dist}")
    checks[dist]()
    print(f"smoke ok: {dist}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
