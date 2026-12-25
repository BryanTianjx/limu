"""The release gate manifest is a real gate (REV-011, audit 6.3).

``ci/gate.sh`` records the exit code of every command a job runs. The
manifest turns those records into the answer a release decision needs:
what did each gate group decide, and did the release gate pass?

The properties under test:

* **A check that did not run is not a pass.** A group with no
  recorded command is ``NOT_CHECKED``. A pipeline that silently
  skipped a gate must not look like a pipeline that passed it.
* **A P0 security failure fails the whole release gate**, whatever
  the other groups reported.
* **Partially passing distributions do not aggregate into a whole
  pass**: every recorded command in a group counts.
* An unclassified command that failed still fails the gate: an
  unknown check that broke is not a check that passed.
* The manifest is actually produced -- by the CI scripts, in both CI
  systems -- and the release gate really exercises every group.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

REPO = Path(__file__).resolve().parents[2]
CI = REPO / "ci"


def _load_manifest_module() -> Any:
    """The ``ci/gate_manifest.py`` module, loaded by path."""
    spec = importlib.util.spec_from_file_location(
        "memassure_gate_manifest", CI / "gate_manifest.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MANIFEST = _load_manifest_module()


def _commands(*specs: tuple[str, int]) -> List[Dict[str, object]]:
    """The recorded commands for a run."""
    return [
        {"name": name, "rc": rc, "started_at": "", "ended_at": "", "command": ""}
        for name, rc in specs
    ]


# ── the rules ──────────────────────────────────────────────────────────


def test_a_check_that_never_ran_is_not_a_pass() -> None:
    """An empty run reports every group as NOT_CHECKED."""
    manifest = MANIFEST.build_manifest([])

    assert manifest["checks"] == {
        group: "NOT_CHECKED" for group in MANIFEST.GATE_GROUPS
    }
    assert manifest["release_gate"] != "PASS", (
        "a run that checked nothing must not pass the release gate"
    )


def test_a_p0_security_failure_fails_the_release_gate() -> None:
    """A failing security command fails the gate outright."""
    manifest = MANIFEST.build_manifest(
        _commands(
            ("security-bandit", 1),
            ("architecture-ruff", 0),
            ("package-install-core", 0),
        )
    )

    assert manifest["checks"]["security"] == "FAIL"
    assert manifest["release_gate"] == "FAIL"
    # The failure is reported with the command that caused it.
    assert "security-bandit" in manifest["failures"]["security"]


def test_a_failing_command_fails_its_own_group() -> None:
    """A failing command in a group fails that group."""
    manifest = MANIFEST.build_manifest(
        _commands(("architecture-ruff", 0), ("architecture-mypy", 1))
    )

    assert manifest["checks"]["architecture"] == "FAIL"
    assert manifest["checks"]["security"] == "NOT_CHECKED"


def test_a_fully_covered_run_passes_the_gate() -> None:
    """Every group covered and passing means the gate passes."""
    commands = _commands(
        ("security-bandit", 0),
        ("architecture-ruff", 0),
        ("provider-adapter-contracts", 0),
        ("package-install-core", 0),
        ("backup-restore-upgrade", 0),
        ("release-licenses", 0),
    )
    manifest = MANIFEST.build_manifest(commands)

    assert all(state == "PASS" for state in manifest["checks"].values()), manifest
    assert manifest["release_gate"] == "PASS"


def test_an_unclassified_failure_fails_the_gate() -> None:
    """A failure nobody classified is still a failure."""
    manifest = MANIFEST.build_manifest(_commands(("something-unknown", 1)))

    assert manifest["release_gate"] == "FAIL"
    assert "something-unknown" in manifest["unclassified_commands"]


def test_the_manifest_schema_is_stable() -> None:
    """The manifest has the fields a consumer reads."""
    manifest = MANIFEST.build_manifest(_commands(("security-bandit", 0)))

    assert manifest["schema_version"] == "1.1"
    assert set(manifest["checks"]) == set(MANIFEST.GATE_GROUPS)
    for state in manifest["checks"].values():
        assert state in {"PASS", "FAIL", "NOT_CHECKED"}, state
    # A manifest must say what scope its PASS covers, so a scoped pass
    # cannot be read as a full six-group release.
    assert set(manifest["scope"]) == {"mode", "required_groups", "uncovered_groups"}
    # No completeness requested -> unscoped; a full expected list ->
    # full; a partial one -> subset.
    assert manifest["scope"]["mode"] in {"full", "subset", "unscoped"}


# ── the manifest is really produced ────────────────────────────────────


def test_the_gate_script_produces_the_manifest() -> None:
    """``ci/gate.sh`` writes the manifest when a job finishes.

    A manifest nobody produces is a document, not a gate.
    """
    body = (CI / "gate.sh").read_text(encoding="utf-8")
    assert "gate_manifest.py" in body, (
        "the CI gate script does not produce the release gate manifest"
    )


def test_the_manifest_is_written_next_to_the_evidence(tmp_path) -> None:
    """The script writes the manifest and exits successfully."""
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    (evidence / "commands.tsv").write_text(
        "security-bandit\t0\t2026-12-22T00:00:00Z\t2026-12-22T00:00:01Z\tbandit\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            sys.executable,
            str(CI / "gate_manifest.py"),
            "--evidence-dir",
            str(evidence),
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr

    manifest = json.loads((evidence / "gate-manifest.json").read_text(encoding="utf-8"))
    assert manifest["checks"]["security"] == "PASS"
    assert manifest["release_gate"] == "INCOMPLETE", (
        "the other groups did not run, so the gate cannot be a pass"
    )


def test_the_release_gate_exercises_every_group() -> None:
    """Every gate group has at least one real command behind it.

    A group with no command would be reported as NOT_CHECKED forever,
    which is honest but useless: the release gate is supposed to
    cover G0..G5.
    """
    body = (CI / "release_gate.sh").read_text(encoding="utf-8")
    names = [
        line.split()[1]
        for line in body.splitlines()
        if line.strip().startswith("gate ")
    ]
    assert names, "the release gate runs no commands"

    covered = {MANIFEST.classify(name) for name in names}
    missing = [group for group in MANIFEST.GATE_GROUPS if group not in covered]
    assert not missing, (
        "these gate groups have no command in ci/release_gate.sh: " + ", ".join(missing)
    )


# ── both CI systems run it ─────────────────────────────────────────────


def test_both_ci_systems_run_the_release_gate() -> None:
    """The manifest is produced in GitHub Actions *and* in Forgejo."""
    github = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "ci/release_gate.sh" in github, (
        "the GitHub workflow does not run the release gate"
    )

    forgejo = (REPO / ".forgejo" / "workflows" / "ci-release-gate.yml").read_text(
        encoding="utf-8"
    )
    assert "ci/release_gate.sh" in forgejo, (
        "the Forgejo workflow does not run the release gate"
    )


@pytest.mark.parametrize(
    "workflow",
    [
        ".forgejo/workflows/ci-test.yml",
        ".forgejo/workflows/ci-security.yml",
        ".forgejo/workflows/ci-quality.yml",
        ".forgejo/workflows/ci-package.yml",
        ".forgejo/workflows/ci-integration.yml",
        ".forgejo/workflows/ci-release-check.yml",
        ".forgejo/workflows/ci-release-gate.yml",
    ],
)
def test_every_forgejo_job_produces_its_manifest(workflow: str) -> None:
    """Every Forgejo job produces a manifest.

    A job produces one either by calling ``summary`` itself or by
    running a ``ci/*.sh`` script that calls it -- the scripts source
    ``ci/gate.sh`` and end with ``summary`` themselves. A job that
    does neither produces no manifest, and the release gate cannot
    then tell "the check passed" from "the check never ran".
    """
    body = (REPO / workflow).read_text(encoding="utf-8")
    if "summary" in body:
        return

    scripts = re.findall(r"bash ci/([a-z0-9_]+\.sh)", body)
    assert scripts, f"{workflow} neither calls the gate summary nor runs a ci script"
    for script in scripts:
        script_body = (CI / script).read_text(encoding="utf-8")
        assert "summary" in script_body, (
            f"{workflow} runs ci/{script}, which does not call the gate "
            "summary, so that job produces no manifest"
        )
