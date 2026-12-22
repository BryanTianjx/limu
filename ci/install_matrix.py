#!/usr/bin/env python3
"""The install/uninstall matrix checks (REV-011, G4).

The five distributions are shipped separately, so the interesting
question is not "does everything install together" -- that is the easy
case -- but what happens when one of them is *not* there:

* uninstalling the MCP server must leave the other four working;
* uninstalling the Hindsight provider must leave the SDK and the MCP
  server working, because they depend on it *lazily* and at runtime:
  the SDK must import, construct and refuse the use case that needs a
  provider with a message that names the missing distribution, not a
  raw traceback from deep inside the import machinery.

This is the audit's question about the MCP server, asked and answered:
it does not hide a dependency on the provider, and it does not fail
with an internal error when the provider is absent.

Usage::

    python ci/install_matrix.py <state>

The states are ``all-present``, ``mcp-removed``, ``provider-removed``
and ``provider-restored``. The script exits non-zero when a state does
not hold.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path
from typing import List, Sequence, Tuple

#: The modules each distribution contributes, with the symbol that has
#: to be there for the distribution to count as usable.
DISTRIBUTIONS: Tuple[Tuple[str, str, str], ...] = (
    ("memassure-core", "memassure.core.domain.check", "CheckResult"),
    ("memassure-cli", "memassure.apps.cli", "main"),
    (
        "memassure-provider-hindsight",
        "memassure.providers.hindsight.adapter",
        "HindsightProvider",
    ),
    ("memassure", "memassure.sdk", "MemAssure"),
    ("memassure-mcp", "memassure.mcp", "MemAssureMCPServer"),
)


class CheckFailed(RuntimeError):
    """A state of the matrix does not hold."""


def _import(module: str, symbol: str) -> None:
    """Import *module* and require *symbol* in it."""
    mod = importlib.import_module(module)
    if not hasattr(mod, symbol):
        raise CheckFailed(f"{module} has no {symbol}")


def _must_not_import(module: str) -> None:
    """Require that *module* is NOT importable."""
    try:
        importlib.import_module(module)
    except ImportError:
        return
    raise CheckFailed(f"{module} is still importable, but it should not be")


def _cli_runs() -> None:
    """The CLI's console script still runs.

    The executable is looked up next to the interpreter that is running
    this script -- the virtual environment's ``bin`` directory -- and
    not on ``PATH``. The check is about *this* environment's CLI, so
    the CLI has to be this environment's.
    """
    executable = Path(sys.executable).parent / "memassure"
    if not executable.exists():
        raise CheckFailed(f"the memassure console script is missing at {executable}")
    result = subprocess.run(
        [str(executable), "--help"], capture_output=True, text=True, timeout=120
    )
    if result.returncode != 0:
        raise CheckFailed(
            f"the memassure console script failed: {result.stderr[-400:]}"
        )
    if "Usage" not in result.stdout:
        raise CheckFailed("the memassure console script printed no usage")


def _all_distributions_import() -> None:
    """Every distribution that should be present imports."""
    for _dist, module, symbol in DISTRIBUTIONS:
        _import(module, symbol)


def _sdk_still_works_without_a_provider() -> None:
    """The SDK imports, constructs, and reports a missing provider clearly.

    This is the property that makes the provider *optional* in the
    packaging sense: the SDK's dependency on the provider is resolved
    when a use case needs it, and the failure names the distribution
    to install.
    """
    from memassure.sdk import MemAssure

    client = MemAssure()
    try:
        client.inspect_provider()
    except ImportError as exc:
        message = str(exc)
        if "memassure-provider-hindsight" not in message:
            raise CheckFailed(
                "the missing-provider error does not name the distribution to "
                f"install: {message}"
            ) from exc
        return
    raise CheckFailed(
        "the SDK used a provider that is not installed: the dependency is "
        "not optional in the way the packaging claims"
    )


def _mcp_reports_the_missing_provider() -> None:
    """The MCP server reports a missing provider as a usage error.

    The MCP server must not hide the problem and must not die on it:
    the caller is told what is missing, through a tool error that
    carries no traceback and no provider payload.
    """
    from memassure.mcp import MemAssureMCPServer, ToolError

    server = MemAssureMCPServer()
    try:
        server.call_tool("inspect_provider", {})
    except ToolError as exc:
        message = str(exc)
        if "memassure-provider-hindsight" not in message:
            raise CheckFailed(
                f"the MCP error does not name the distribution to install: {message}"
            ) from exc
        if "Traceback" in message:
            raise CheckFailed("the MCP error carries a traceback: " + message) from exc
        return
    except ImportError as exc:
        raise CheckFailed(
            "the MCP server let a missing provider escape as an unhandled "
            f"exception: {exc}"
        ) from exc
    raise CheckFailed("the MCP server ran a provider tool with no provider installed")


def _states() -> dict:
    """The checks for each state."""
    return {
        "all-present": _all_distributions_import,
        "mcp-removed": lambda: (
            _must_not_import("memassure.mcp"),
            _import("memassure.core.domain.check", "CheckResult"),
            _import("memassure.apps.cli", "main"),
            _import("memassure.providers.hindsight.adapter", "HindsightProvider"),
            _import("memassure.sdk", "MemAssure"),
            _cli_runs(),
        ),
        "provider-removed": lambda: (
            _must_not_import("memassure.providers.hindsight.adapter"),
            _import("memassure.core.domain.check", "CheckResult"),
            _import("memassure.apps.cli", "main"),
            _import("memassure.sdk", "MemAssure"),
            _sdk_still_works_without_a_provider(),
        ),
        "provider-absent": lambda: (
            _must_not_import("memassure.providers.hindsight.adapter"),
            _import("memassure.core.domain.check", "CheckResult"),
            _import("memassure.apps.cli", "main"),
            _import("memassure.sdk", "MemAssure"),
            _import("memassure.mcp", "MemAssureMCPServer"),
            _sdk_still_works_without_a_provider(),
            _mcp_reports_the_missing_provider(),
        ),
        "provider-restored": lambda: (
            _all_distributions_import(),
            _cli_runs(),
        ),
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Run the checks for one state."""
    args: List[str] = list(argv if argv is not None else sys.argv[1:])
    if not args:
        print("usage: install_matrix.py <state>", file=sys.stderr)
        return 2
    state = args[0]
    states = _states()
    if state not in states:
        print(
            f"unknown state {state!r}; known states: {', '.join(sorted(states))}",
            file=sys.stderr,
        )
        return 2
    try:
        states[state]()
    except CheckFailed as exc:
        print(f"FAIL [{state}] {exc}", file=sys.stderr)
        return 1
    except ImportError as exc:
        print(f"FAIL [{state}] unexpected import error: {exc}", file=sys.stderr)
        return 1
    print(f"OK [{state}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
