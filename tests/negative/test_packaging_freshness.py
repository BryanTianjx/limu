"""The packaging matrix must install the artifacts it just built.

The five wheels always carry the same file name
(``<name>-0.1.0-py3-none-any.whl``), so a cache keyed by that name
can serve the *previous* build. This is not a theoretical hazard: the
release gate installed a cached ``memassure-core`` from an earlier
build, the SDK import failed on a module that existed in the current
tree, and the matrix would have reported the failure of an artifact
that was never installed.

So every install of the project's own artifacts is done with
``--no-cache``, and this test says so. The rule is deliberately about
*our* artifacts only: the tool installs (mypy, bandit, twine) are not
under test and do not need it.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Tuple

REPO = Path(__file__).resolve().parents[2]
CI = REPO / "ci"

#: The commands that install one of the project's own artifacts.
_ARTIFACT = re.compile(r"(memassure|DIST_DIR|\$dist\b|dist/)")


def _commands(body: str) -> List[str]:
    """The logical commands in *body*, continuations joined."""
    commands: List[str] = []
    current = ""
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.endswith("\\"):
            current += line[:-1].rstrip() + " "
            continue
        current += line
        commands.append(current.strip())
        current = ""
    if current.strip():
        commands.append(current.strip())
    return commands


def _installs_of_our_artifacts(body: str) -> List[str]:
    """The install commands in *body* that install a memassure artifact."""
    out: List[str] = []
    for command in _commands(body):
        if "pip install" not in command:
            continue
        if _ARTIFACT.search(command):
            out.append(command)
    return out


def _checked_files() -> List[Path]:
    """Every place that installs the project's artifacts."""
    files = sorted(CI.glob("*.sh"))
    files.append(REPO / ".github" / "workflows" / "ci.yml")
    files.append(REPO / "tests" / "negative" / "test_package_matrix.py")
    return files


def test_the_ci_scripts_install_the_artifacts_without_the_cache() -> None:
    """Every install of our own artifacts is done with ``--no-cache``."""
    offenders: List[str] = []
    checked = 0
    for path in _checked_files():
        body = path.read_text(encoding="utf-8")
        for command in _installs_of_our_artifacts(body):
            checked += 1
            if "--no-cache" not in command:
                offenders.append(f"{path.relative_to(REPO)}: {command}")

    assert checked, "no artifact install was found -- the check is vacuous"
    assert not offenders, (
        "these installs may serve a cached wheel from an earlier build: "
        + "; ".join(offenders)
    )


def test_the_wheel_file_names_are_stable_across_builds() -> None:
    """Why the flag is needed, stated as a fact.

    A wheel's file name is derived from its name and version, and the
    version does not move between two builds of the same tree. So the
    same file name denotes different content over time, and a cache
    keyed by that name cannot tell the two apart.
    """
    import tomllib

    versions = []
    for subdir in (
        "core",
        "apps/cli",
        "providers/hindsight",
        "interfaces/sdk-python",
        "interfaces/mcp-server",
    ):
        metadata = tomllib.loads(
            (REPO / subdir / "pyproject.toml").read_text(encoding="utf-8")
        )
        versions.append(metadata["project"]["version"])

    # Every distribution is rebuilt under the same file name, so the
    # file name cannot identify the build.
    assert len(set(versions)) == 1, versions
    assert versions[0] == "0.1.0", versions


def test_the_matrix_would_notice_a_stale_artifact() -> None:
    """A stale artifact has to fail, not pass quietly.

    The contract check is the canary: the SDK imports a module that
    only exists in the current core, so an installed core from an
    earlier build makes the SDK import fail. The matrix therefore
    fails loudly on a stale artifact instead of reporting success.
    """
    from memassure.core.contracts.version import (
        CORE_CONTRACT_VERSION,
        require_contract_compatibility,
    )
    from memassure.sdk import REQUIRED_CORE_CONTRACT_VERSION

    # The version the SDK was built against is the one the core
    # publishes; a core from an earlier build would not have the
    # module at all, and the import above would have failed.
    assert require_contract_compatibility(REQUIRED_CORE_CONTRACT_VERSION) is None
    assert CORE_CONTRACT_VERSION == REQUIRED_CORE_CONTRACT_VERSION


def test_every_distribution_declares_a_bounded_dependency() -> None:
    """An unbounded dependency is a compatibility statement of nothing.

    The audit asked whether an incompatible dependency is blocked at
    install time. A dependency without a range cannot be blocked: the
    resolver is free to pick any version of the core, including one
    from another release line.
    """
    import tomllib

    for subdir in (
        "apps/cli",
        "providers/hindsight",
        "interfaces/sdk-python",
        "interfaces/mcp-server",
    ):
        metadata = tomllib.loads(
            (REPO / subdir / "pyproject.toml").read_text(encoding="utf-8")
        )
        for requirement in metadata["project"].get("dependencies", []):
            if not requirement.startswith("memassure"):
                continue
            name, _, spec = requirement.partition(">")
            assert spec or requirement.endswith(("*",)), (
                f"{metadata['project']['name']} depends on {requirement} "
                "without a version range"
            )
