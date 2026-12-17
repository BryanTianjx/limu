"""NEG-CI-001..006 -- the CI workflow is a real gate.

MEMASSURE-REV-003-P1-003: several CI checks ended in ``|| true``, so a
failing check never failed the pipeline. A check that cannot fail is
decoration: the pipeline reported success while the thing it was
supposed to verify was broken.

These tests read the workflow and assert that the security-relevant
checks are *blocking*:

* a check may not end in a blanket ``|| true``;
* the security scan separates its two responsibilities: one run gates
  the build on HIGH severity, the other produces the full MEDIUM/LOW
  report without gating -- and the non-gating run says so with
  bandit's own ``--exit-zero`` rather than by swallowing the exit
  status;
* the type check, the dependency audit and the security scan must have
  no swallowing of their exit status;
* the coverage job must enforce a threshold;
* the packaging matrix proves that each distribution installs and
  imports *on its own*, in its own virtual environment.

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

#: The five distributions the packaging matrix has to prove individually.
DISTRIBUTIONS = [
    "memassure-core",
    "memassure-cli",
    "memassure-provider-hindsight",
    "memassure",
    "memassure-mcp",
]


def _workflow() -> str:
    """The workflow text."""
    return WORKFLOW.read_text(encoding="utf-8")


def _document() -> dict:
    """The parsed workflow."""
    import yaml

    return yaml.safe_load(_workflow())


def _steps() -> list[tuple[str, str]]:
    """Every ``run:`` block in the workflow, as (name, body).

    The workflow is parsed as YAML rather than by regex: a regex misses
    the single-line ``run: ...`` form, and a check that silently skips
    half the steps is not a check.
    """
    steps: list[tuple[str, str]] = []
    for job in _document().get("jobs", {}).values():
        for step in job.get("steps", []) or []:
            body = step.get("run")
            if not body:
                continue
            steps.append((str(step.get("name", "")), str(body)))
    return steps


def _commands(body: str) -> list[str]:
    """The logical commands in a run block.

    A YAML block scalar preserves the shell's line continuations, so
    one command can span several lines. The lines are joined back into
    one string per invocation -- that is the unit the assertions read,
    because a flag is only meaningful as part of its command.
    """
    commands: list[str] = []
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


def _bandit_runs() -> list[str]:
    """The bandit invocations of the security-scan step, in order."""
    body = _step("Run bandit")
    return [c for c in _commands(body) if "bandit" in c and c.startswith("uv ")]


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

    The full MEDIUM/LOW report is a non-gating artifact. The
    HIGH-severity run that *does* gate must come first, so a HIGH
    finding fails the job before the non-gating report is produced.
    """
    text = _workflow()
    gating = text.find("--severity-level high")
    reporting = text.find("bandit-report-full.json")
    assert gating != -1, "the gating HIGH-severity scan is missing"
    assert reporting != -1, "the full report step is missing"
    assert gating < reporting, (
        "the non-gating report is produced before the gating scan"
    )


# ── NEG-CI-001b: the two bandit runs have separate responsibilities ──────


def test_neg_ci_001b_the_bandit_gate_blocks_on_high_severity() -> None:
    """NEG-CI-001b: exactly one bandit run gates the build.

    The gate is the severity level, not a blanket "|| true": bandit
    exits non-zero when it finds a HIGH severity finding, and the
    gating run must let that exit status through.
    """
    runs = _bandit_runs()
    assert len(runs) >= 2, (
        f"the security scan must separate the gate from the report, "
        f"found {len(runs)} bandit run(s)"
    )
    gates = [r for r in runs if "--severity-level high" in r]
    assert len(gates) == 1, (
        "exactly one bandit run may gate the build, found "
        f"{len(gates)}: {gates}"
    )
    gate = gates[0]
    assert "--exit-zero" not in gate, (
        "the gating scan must not disable bandit's exit status"
    )
    assert "bandit-report.json" in gate, (
        "the gating scan does not write the gating report"
    )
    assert "|| true" not in gate, (
        "the gating scan swallows its exit status"
    )


def test_neg_ci_001b_the_full_report_run_does_not_gate() -> None:
    """NEG-CI-001b: the full report must not fail the job.

    The report keeps the MEDIUM and LOW findings reviewable. It must
    not gate the build, and it must not do so by swallowing the exit
    status -- that is the "|| true" shape this pipeline forbids.
    bandit's own ``--exit-zero`` says it directly: bandit exits 0
    even when it found something.
    """
    runs = _bandit_runs()
    reports = [r for r in runs if "bandit-report-full.json" in r]
    assert len(reports) == 1, (
        f"expected exactly one full-report run, found {len(reports)}"
    )
    report = reports[0]
    assert "--exit-zero" in report, (
        "the full report must use bandit's --exit-zero so that it "
        "does not fail the job without swallowing the exit status"
    )
    assert "|| true" not in report, (
        "the full report must not swallow its exit status"
    )
    assert "--severity-level" not in report, (
        "the full report must not be severity-filtered: its purpose "
        "is to keep the MEDIUM and LOW findings reviewable"
    )


def test_neg_ci_001b_the_two_bandit_runs_are_separate_invocations() -> None:
    """NEG-CI-001b: the gate and the report are two runs, not one.

    Merging them into a single invocation would either drop the
    severity filter from the gate or drop the MEDIUM/LOW findings from
    the report.
    """
    runs = _bandit_runs()
    assert len(runs) == 2, (
        "the security scan must run bandit exactly twice -- once to "
        f"gate, once to report -- found {len(runs)} runs"
    )
    gate, report = runs
    assert gate != report, "the gate and the report are the same command"
    assert "bandit-report.json" in gate, "the gate does not write its report"
    assert "bandit-report-full.json" in report, (
        "the report run does not write the full report"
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


# ── NEG-CI-007: the packaging matrix proves independence ───────────────


def test_neg_ci_007_each_distribution_gets_its_own_virtualenv() -> None:
    """NEG-CI-007: every distribution is installed into its own venv.

    A shared install directory proves nothing about independence: the
    last wheel installed wins the namespace, and a broken distribution
    is masked by its siblings. Each distribution therefore gets its own
    virtual environment, named after that distribution.
    """
    body = _step("Install each distribution into its own venv")
    # Every distribution is named in the install loop.
    for dist in DISTRIBUTIONS:
        assert f'"{dist}:' in body, (
            f"{dist} is not installed into a virtual environment of its own"
        )
    # The venv path is derived per distribution, not fixed.
    assert '/tmp/pkg-${dist}' in body, (
        "the virtual environment path is not derived per distribution"
    )
    # The dependency resolution has to run for real: --no-deps would
    # let a broken dependency declaration pass unnoticed.
    assert "--no-deps" not in body, (
        "the per-distribution install must not skip dependency resolution"
    )
    # One venv per distribution, installed into that venv.
    assert body.count("uv venv") == 1, (
        "the per-distribution install must create one venv per distribution"
    )
    assert '"$venv/bin/python"' in body, (
        "the per-distribution install must install into its own venv"
    )
    # The venvs are distinct directories, not one shared target.
    assert "--target" not in body, (
        "the per-distribution install must use a virtual environment, "
        "not a shared target directory"
    )


def test_neg_ci_007_each_distribution_is_smoke_checked_in_its_own_venv() -> None:
    """NEG-CI-007: the smoke check runs inside the distribution's venv.

    An import performed in the workspace's own environment proves
    nothing about the wheel: it may be importing the source tree
    instead. The smoke check must therefore use the venv that holds
    the wheel.
    """
    body = _step("Smoke-check each distribution in its own venv")
    for dist in DISTRIBUTIONS:
        assert f"/tmp/pkg-{dist}/bin/python" in body, (
            f"{dist} is not smoke-checked inside its own virtual environment"
        )
    # The CLI has an executable entry point; importing the module is
    # not the same as running the console script.
    assert "--help" in body, (
        "the CLI smoke check does not exercise the executable entry point"
    )
    assert "/tmp/pkg-memassure-cli/bin/memassure" in body, (
        "the CLI smoke check does not run the memassure console script"
    )
    # Each distribution's own public symbol is imported in its own venv.
    for symbol in (
        "CheckResult",
        "main",
        "HindsightProvider",
        "MemAssure",
        "MemAssureMCPServer",
    ):
        assert symbol in body, (
            f"the smoke check does not exercise {symbol}"
        )


def test_neg_ci_007_the_namespace_check_uses_a_per_order_directory() -> None:
    """NEG-CI-007: each install order gets its own target directory.

    Sharing one directory between the two matrix legs would let the
    first leg's state satisfy the second leg's assertions -- the second
    leg would prove nothing at all.
    """
    body = _step("Install in matrix order")
    assert "${{ matrix.order }}" in body, (
        "the namespace check does not vary with the install order"
    )
    assert "/tmp/pep420-install" not in body, (
        "the two install orders still share one target directory"
    )
    # Both orders must still be exercised.
    for order in ("core-cli-provider-sdk-mcp", "mcp-sdk-provider-cli-core"):
        assert order in body, f"the install order {order} is missing"
    # The namespace check itself: the root has to stay an implicit
    # namespace package, and every distribution has to import.
    assert "memassure.__file__ is None" in body, (
        "the namespace check does not assert the implicit namespace"
    )
    for module in (
        "memassure.core.domain.check",
        "memassure.apps.cli",
        "memassure.providers.hindsight.adapter",
        "memassure.sdk",
        "memassure.mcp",
    ):
        assert module in body, (
            f"the namespace check does not import {module}"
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
