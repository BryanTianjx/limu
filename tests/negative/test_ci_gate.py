"""NEG-CI-001..006 -- the CI workflow is a real gate.

MEMASSURE-REV-003-P1-003: several CI checks ended in ``|| true``, so a
failing check never failed the pipeline. A check that cannot fail is
decoration: the pipeline reported success while the thing it was
supposed to verify was broken.

These tests read the workflow and assert that the security-relevant
checks are *blocking*:

* a check may not end in a blanket ``|| true``;
* the one remaining ``|| true`` may only produce a non-gating report,
  and the gating run must come first;
* the type check, the dependency audit and the security scan must have
  no swallowing of their exit status;
* the coverage job must enforce a threshold.

They also pin the tree's own state: mypy must be clean and the bandit
scan must report no HIGH severity finding. Without that, a blocking
gate would be a permanently red pipeline rather than a gate.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _workflow() -> str:
    """The workflow text."""
    return WORKFLOW.read_text(encoding="utf-8")


def _steps() -> list[tuple[str, str]]:
    """Every ``run:`` block in the workflow, as (name, body).

    The workflow is parsed as YAML rather than by regex: a regex misses
    the single-line ``run: ...`` form, and a check that silently skips
    half the steps is not a check.
    """
    import yaml

    document = yaml.safe_load(_workflow())
    steps: list[tuple[str, str]] = []
    for job in document.get("jobs", {}).values():
        for step in job.get("steps", []) or []:
            body = step.get("run")
            if not body:
                continue
            steps.append((str(step.get("name", "")), str(body)))
    return steps


def _tool_available(module: str) -> bool:
    """Whether *module* can be imported in this interpreter.

    The two tree-state tests below run the real tools. When the tool is
    not installed -- a developer running plain ``pytest``, rather than
    the CI job that installs it -- the test is skipped rather than
    failing for the wrong reason.
    """
    import importlib.util

    return importlib.util.find_spec(module) is not None


def _step(name_fragment: str) -> str:
    """The run body of the step whose name contains *name_fragment*."""
    for name, body in _steps():
        if name_fragment.lower() in name.lower():
            return body
    raise AssertionError(f"no step named like {name_fragment!r}")


# ── NEG-CI-001: no blanket "|| true" on a gating step ───────────────────


def test_neg_ci_001_no_step_ends_in_a_blanket_or_true() -> None:
    """NEG-CI-001: a check that cannot fail is not a check.

    A step may not end with ``|| true``. A step that produces a
    *non-gating* artifact may contain it, but only when another step
    already gates the same tool at a stricter level -- that is checked
    separately below.
    """
    offenders: list[str] = []
    for name, body in _steps():
        for line in body.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if stripped.endswith("|| true"):
                offenders.append(f"{name}: {stripped}")
    # The only tolerated occurrence is the full bandit report, which is
    # explicitly a non-gating artifact.
    tolerated = [
        o for o in offenders if "bandit-report-full.json" in o
    ]
    unexpected = [o for o in offenders if o not in tolerated]
    assert not unexpected, (
        "these CI steps swallow their exit status: "
        + "; ".join(unexpected)
    )


def test_neg_ci_001_the_gating_bandit_run_comes_first() -> None:
    """NEG-CI-001: the blocking scan must precede the report run.

    The full MEDIUM/LOW report is generated with ``|| true`` because it
    is an artifact, not a gate. The HIGH-severity run that *does* gate
    must come first, so a HIGH finding fails the job before the
    non-gating report is produced.
    """
    text = _workflow()
    gating = text.find("--severity-level high")
    reporting = text.find("bandit-report-full.json")
    assert gating != -1, "the gating HIGH-severity scan is missing"
    assert reporting != -1, "the full report step is missing"
    assert gating < reporting, (
        "the non-gating report is produced before the gating scan"
    )


# ── NEG-CI-002: the type check blocks ───────────────────────────────────


def test_neg_ci_002_the_type_check_blocks() -> None:
    """NEG-CI-002: mypy's exit status must be the gate."""
    body = _step("Run mypy")
    assert "mypy" in body, "the type check does not run mypy"
    assert "|| true" not in body, (
        "the type check swallows its exit status"
    )


# ── NEG-CI-003: the dependency audit blocks ─────────────────────────────


def test_neg_ci_003_the_dependency_audit_blocks() -> None:
    """NEG-CI-003: a known vulnerability must fail the pipeline."""
    body = _step("Audit dependencies")
    assert "uv audit" in body, "the dependency audit does not run"
    assert "|| true" not in body, (
        "the dependency audit swallows its exit status"
    )


# ── NEG-CI-004: the security scan blocks ────────────────────────────────


def test_neg_ci_004_the_security_scan_blocks() -> None:
    """NEG-CI-004: bandit must gate on HIGH severity."""
    body = _step("Run bandit")
    assert "bandit" in body, "the security scan does not run bandit"
    assert "--severity-level high" in body, (
        "the security scan does not gate on HIGH severity"
    )


# ── NEG-CI-005: the coverage gate is enforced ───────────────────────────


def test_neg_ci_005_the_coverage_threshold_is_enforced() -> None:
    """NEG-CI-005: a coverage gate must have a threshold."""
    body = _step("Enforce the core coverage threshold")
    assert "--fail-under" in body, (
        "the coverage gate has no threshold"
    )
    match = re.search(r"--fail-under=(\d+)", body)
    assert match, "the coverage threshold is not a number"
    assert 0 < int(match.group(1)) <= 100, (
        f"the coverage threshold is out of range: {match.group(1)}"
    )


# ── NEG-CI-006: the tree is clean enough for the gates to be green ─────


@pytest.mark.skipif(
    not (REPO_ROOT / "core" / "src").exists(),
    reason="the source tree is not present",
)
@pytest.mark.skipif(
    not _tool_available("mypy"),
    reason="mypy is not installed in this environment",
)
def test_neg_ci_006_the_type_check_is_clean() -> None:
    """NEG-CI-006: mypy must report no errors.

    A blocking type check on a tree that does not type-check would be a
    permanently failing pipeline, which is not a gate -- it is a wall.
    """
    import subprocess
    import sys

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "core",
            "apps",
            "providers",
            "interfaces",
            "--ignore-missing-imports",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        "the type check does not pass on the current tree: "
        + (result.stdout or result.stderr)[-2000:]
    )


@pytest.mark.skipif(
    not (REPO_ROOT / "core" / "src").exists(),
    reason="the source tree is not present",
)
@pytest.mark.skipif(
    not _tool_available("bandit"),
    reason="bandit is not installed in this environment",
)
def test_neg_ci_006_the_security_scan_has_no_high_finding() -> None:
    """NEG-CI-006: bandit must report no HIGH severity finding.

    Same reasoning: the blocking scan has to be satisfiable, otherwise
    it blocks everything and therefore gates nothing.
    """
    import json
    import subprocess
    import sys

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("TMPDIR", "/tmp")
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "bandit",
                "-r",
                "core",
                "apps",
                "providers",
                "interfaces",
                "--severity-level",
                "high",
                "-f",
                "json",
                "-o",
                "/tmp/_neg_ci_bandit.json",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
    assert result.returncode == 0, (
        "bandit reported a HIGH severity finding: "
        + (result.stdout or result.stderr)[-2000:]
    )
    report = json.loads(Path("/tmp/_neg_ci_bandit.json").read_text())
    high = [
        r for r in report.get("results", [])
        if r.get("issue_severity") == "HIGH"
    ]
    assert not high, (
        "the tree carries HIGH severity findings: "
        + "; ".join(f"{r['filename']}:{r['line_number']}" for r in high)
    )
