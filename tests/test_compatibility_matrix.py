"""The compatibility matrix is checked against the code (REV-011).

ADR-017 and ADR-022 make a compatibility statement a piece of
evidence, not a claim:

* the matrix's component versions must be the versions the packaging
  actually declares;
* the contract versions must be the ones the code actually enforces;
* the dependency ranges must be the ones the packaging actually
  declares -- an unbounded dependency is a compatibility statement
  that says nothing at all;
* a combination may only be marked ``tested`` when it pins the exact
  current version of every component, because a declared range is not
  a tested one (ADR-022: "未实测的兼容组合不得标记 Tested");
* an incompatible contract major must be **refused**, not loaded
  silently (ADR-022: "Contract Major 不兼容不得静默加载").

The matrix itself lives in ``compatibility.json`` at the repository
root. Keeping it as data -- and checking it against the code -- is
what makes it evidence rather than prose.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any, Dict

import pytest

from memassure.core.contracts.version import (
    CORE_CONTRACT_VERSION,
    ContractMismatchError,
    contract_major,
    is_contract_compatible,
    require_contract_compatibility,
)

REPO = Path(__file__).resolve().parents[1]
MATRIX_FILE = REPO / "compatibility.json"

#: The five distributions, and the directory each one lives in.
DISTRIBUTIONS: Dict[str, str] = {
    "memassure-core": "core",
    "memassure-cli": "apps/cli",
    "memassure-provider-hindsight": "providers/hindsight",
    "memassure": "interfaces/sdk-python",
    "memassure-mcp": "interfaces/mcp-server",
}

#: The closed vocabulary of ADR-022.
STATES = {"declared", "tested", "unsupported", "not_checked"}


@pytest.fixture(scope="module")
def matrix() -> Dict[str, Any]:
    """The declared compatibility matrix."""
    return json.loads(MATRIX_FILE.read_text(encoding="utf-8"))


def _pyproject(distribution: str) -> Dict[str, Any]:
    """The parsed packaging metadata of *distribution*."""
    path = REPO / DISTRIBUTIONS[distribution] / "pyproject.toml"
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _memassure_dependencies(distribution: str) -> Dict[str, str]:
    """The memassure dependencies of *distribution*, as name -> range.

    A dependency without a range is reported as ``*`` -- unbounded --
    which is what the check below refuses.
    """
    declared = _pyproject(distribution)["project"].get("dependencies", [])
    out: Dict[str, str] = {}
    for requirement in declared:
        if not requirement.startswith("memassure"):
            continue
        # The name is everything up to the first space or comparator;
        # the rest is the range, verbatim.
        match = re.match(r"^([A-Za-z0-9_.\-]+)\s*(.*)$", requirement)
        assert match is not None, f"unreadable requirement: {requirement!r}"
        name = match.group(1)
        spec = match.group(2).strip()
        out[name] = spec if spec else "*"
    return out


# ── the matrix agrees with the packaging ───────────────────────────────


def test_every_distribution_is_in_the_matrix(matrix: Dict[str, Any]) -> None:
    """A distribution that is missing from the matrix is undeclared."""
    assert set(matrix["components"]) == set(DISTRIBUTIONS)


def test_the_matrix_versions_match_the_packaging(matrix: Dict[str, Any]) -> None:
    """The matrix may not claim a version the packaging does not have."""
    for name, entry in matrix["components"].items():
        declared = _pyproject(name)["project"]["version"]
        assert entry["version"] == declared, (
            f"{name}: the matrix says {entry['version']}, the packaging says {declared}"
        )


def test_the_matrix_requires_match_the_packaging(matrix: Dict[str, Any]) -> None:
    """The declared range is the range the packaging enforces."""
    for name, entry in matrix["components"].items():
        assert entry["requires"] == _memassure_dependencies(name), (
            f"{name}: the matrix says {entry['requires']}, the packaging "
            f"says {_memassure_dependencies(name)}"
        )


def test_no_memassure_dependency_is_unbounded(matrix: Dict[str, Any]) -> None:
    """An unbounded dependency says nothing about compatibility.

    The audit asked whether an incompatible dependency is blocked at
    install time. It is not, if the dependency carries no range at
    all: a resolver is free to pick any core, including one from
    another release line.
    """
    for name in DISTRIBUTIONS:
        for dependency, spec in _memassure_dependencies(name).items():
            assert spec != "*", (
                f"{name} depends on {dependency} without a version range"
            )


# ── the matrix agrees with the code ───────────────────────────────────


def test_the_matrix_contract_versions_match_the_code(
    matrix: Dict[str, Any],
) -> None:
    """The contract version in the matrix is the one the code enforces."""
    from memassure.apps.cli.composition import (
        REQUIRED_CORE_CONTRACT_VERSION as CLI_CONTRACT,
    )
    from memassure.mcp import REQUIRED_CORE_CONTRACT_VERSION as MCP_CONTRACT
    from memassure.providers.hindsight.adapter import (
        REQUIRED_CORE_CONTRACT_VERSION as PROVIDER_CONTRACT,
    )
    from memassure.sdk import REQUIRED_CORE_CONTRACT_VERSION as SDK_CONTRACT

    declared = {
        "memassure-core": CORE_CONTRACT_VERSION,
        "memassure-cli": CLI_CONTRACT,
        "memassure-provider-hindsight": PROVIDER_CONTRACT,
        "memassure": SDK_CONTRACT,
        "memassure-mcp": MCP_CONTRACT,
    }
    for name, entry in matrix["components"].items():
        assert entry["contract_version"] == declared[name], (
            f"{name}: the matrix says {entry['contract_version']}, the code "
            f"says {declared[name]}"
        )


def test_the_matrix_contract_version_is_the_published_one(
    matrix: Dict[str, Any],
) -> None:
    """The matrix and the core publish the same contract version."""
    assert matrix["contract_version"] == CORE_CONTRACT_VERSION


# ── the states are honest ─────────────────────────────────────────────


def test_the_states_come_from_the_closed_vocabulary(matrix: Dict[str, Any]) -> None:
    """No state outside ADR-022's four values."""
    for combination in matrix["combinations"]:
        assert combination["state"] in STATES, combination["state"]


def test_only_the_current_combination_is_tested(matrix: Dict[str, Any]) -> None:
    """A tested combination pins the exact current version of everything.

    ADR-022's negative acceptance test: an untested combination must
    not be marked ``tested``. The only combination the suite actually
    exercises is the one the current tree makes.
    """
    current = {name: _pyproject(name)["project"]["version"] for name in DISTRIBUTIONS}
    for combination in matrix["combinations"]:
        if combination["state"] != "tested":
            continue
        assert combination["components"] == current, (
            f"the combination {combination['id']} is marked tested but does "
            f"not pin the current versions {current}"
        )


def test_the_tested_combination_has_evidence(matrix: Dict[str, Any]) -> None:
    """A tested combination says what tested it."""
    for combination in matrix["combinations"]:
        if combination["state"] == "tested":
            assert combination.get("evidence"), (
                f"the tested combination {combination['id']} names no evidence"
            )


# ── an incompatible contract is refused, not loaded ────────────────────


def test_the_rule_is_the_major_version() -> None:
    """A minor move is not a contract change; a major move is."""
    assert is_contract_compatible("1.0", "1.9") is True
    assert is_contract_compatible("1.0", "2.0") is False
    assert contract_major("1.0") == 1


def test_an_incompatible_contract_is_refused() -> None:
    """The refusal is explicit and says what to do."""
    with pytest.raises(ContractMismatchError) as excinfo:
        require_contract_compatibility("1.0", "2.0")

    message = str(excinfo.value)
    assert "1.0" in message and "2.0" in message
    assert "not supported" in message


def test_a_compatible_contract_is_accepted() -> None:
    """The check does not fire on the supported combination."""
    require_contract_compatibility("1.0", "1.4")
    require_contract_compatibility("1.0", CORE_CONTRACT_VERSION)


@pytest.mark.parametrize(
    "target",
    [
        "memassure.sdk:MemAssure",
        "memassure.mcp:MemAssureMCPServer",
        "memassure.apps.cli.composition:build_context",
        "memassure.providers.hindsight.adapter:HindsightProvider",
    ],
)
def test_no_entry_point_loads_against_an_incompatible_core(
    target: str, monkeypatch
) -> None:
    """ADR-022: a major contract incompatibility must not load silently.

    Every entry point -- the SDK, the MCP server, the CLI and the
    provider adapter -- refuses a core that speaks a different major
    contract version, instead of running against a seam it was not
    built for.
    """
    import importlib

    module_name, _, attribute = target.partition(":")
    module = importlib.import_module(module_name)

    monkeypatch.setattr("memassure.core.contracts.version.CORE_CONTRACT_VERSION", "2.0")

    with pytest.raises(ContractMismatchError):
        getattr(module, attribute)()
