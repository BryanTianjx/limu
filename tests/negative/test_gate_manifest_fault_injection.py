"""Fault-injection tests for ci/gate_manifest.py (REV-012 / #23).

The manifest must stay fail-closed when the gate evidence is incomplete,
malformed, or has a failure that a later pass in the same group tries
to overwrite. These tests exercise both the library API and the CLI
exit status that ``ci/gate.sh summary`` relies on.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

import pytest

REPO = Path(__file__).resolve().parents[2]
CI = REPO / "ci"


def _load_manifest():
    spec = importlib.util.spec_from_file_location(
        "gate_manifest_under_test", CI / "gate_manifest.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MANIFEST = _load_manifest()


def _line(name: str, rc: int) -> str:
    return (
        f"{name}\t{rc}\t2026-01-01T00:00:00Z\t"
        f"2026-01-01T00:00:01Z\tfixture command"
    )


def _expected_names() -> List[str]:
    names: List[str] = []
    for line in (CI / "release_gate.sh").read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\s*gate\s+(\S+)", line)
        if match:
            names.append(match.group(1))
    return names


EXPECTED = _expected_names()
assert EXPECTED, "ci/release_gate.sh must define at least one gate command"


def _expected_lines(overrides: Optional[Dict[str, int]] = None) -> List[str]:
    overrides = overrides or {}
    return [_line(name, overrides.get(name, 0)) for name in EXPECTED]


def _write_evidence(tmp_path, lines: List[str], name: str = "evidence"):
    evidence = tmp_path / name / "evidence"
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "commands.tsv").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    return evidence


def _build(evidence, *, expect_complete: bool = False):
    records, errors = MANIFEST.read_commands_with_errors(evidence / "commands.tsv")
    expected = (
        MANIFEST.expected_command_names(CI / "release_gate.sh")
        if expect_complete
        else None
    )
    return MANIFEST.build_manifest(
        records,
        parse_errors=errors,
        expected_commands=expected,
    )


def _cli(evidence: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(CI / "gate_manifest.py"),
            "--evidence-dir",
            str(evidence),
            *args,
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )


def _scoped_expected() -> List[str]:
    """The five commands the ci-release-check job runs."""
    return MANIFEST.expected_command_names(CI / "release_check.sh")


SCOPED = _scoped_expected()
assert SCOPED, "ci/release_check.sh must define at least one gate command"


def _build_scoped(evidence, *, expected: Optional[List[str]] = None):
    records, errors = MANIFEST.read_commands_with_errors(evidence / "commands.tsv")
    return MANIFEST.build_manifest(
        records,
        parse_errors=errors,
        expected_commands=expected if expected is not None else SCOPED,
    )


# ── scoped completeness: a job is held to its own commands ─────────────


def test_scoped_job_passes_when_all_its_commands_pass(tmp_path):
    """The release-check job's five commands, all recorded and passing."""
    evidence = _write_evidence(tmp_path, [_line(name, 0) for name in SCOPED])
    manifest = _build_scoped(evidence)

    assert manifest["release_gate"] == "PASS"
    assert manifest["scope"]["mode"] == "subset"
    # The job's own groups must be PASS, not NOT_CHECKED.
    assert manifest["checks"]["security"] == "PASS"
    assert manifest["checks"]["release_packaging"] == "PASS"
    # Groups the job never runs are reported, never silently absorbed.
    assert set(manifest["scope"]["uncovered_groups"]) == {
        "architecture",
        "provider_contract",
        "package_matrix",
        "backup_restore",
    }
    for group in manifest["scope"]["uncovered_groups"]:
        assert manifest["checks"][group] == "NOT_CHECKED"


def test_scoped_job_fails_when_an_unclassified_command_is_missing(tmp_path):
    """The hole: an expected command matching no group must still block.

    ``supply-chain`` and ``workflow-policy`` classify as unclassified.
    Dropping them from the missing check let completeness pass while a
    required check never executed. This is the regression.
    """
    lines = [_line(name, 0) for name in SCOPED if name != "supply-chain"]
    manifest = _build_scoped(_write_evidence(tmp_path, lines))

    assert manifest["release_gate"] == "INCOMPLETE"
    assert any(
        item["group"] == "unclassified" and "supply-chain" in item["commands"]
        for item in manifest["missing_commands"]
    ), "the missing unclassified command must be reported, not dropped"


def test_scoped_job_fails_when_a_classified_command_is_missing(tmp_path):
    lines = [_line(name, 0) for name in SCOPED if name != "secret-scan"]
    manifest = _build_scoped(_write_evidence(tmp_path, lines))

    assert manifest["checks"]["security"] == "NOT_CHECKED"
    assert manifest["release_gate"] == "INCOMPLETE"


def test_scoped_job_fails_when_one_of_its_commands_fails(tmp_path):
    lines = [_line(name, 0) for name in SCOPED]
    lines.append(_line("artifact-inventory", 1))
    manifest = _build_scoped(_write_evidence(tmp_path, lines))

    assert manifest["checks"]["release_packaging"] == "FAIL"
    assert manifest["release_gate"] == "FAIL"


def test_scoped_and_full_scope_are_different_requirements(tmp_path):
    """The same evidence is PASS scoped and INCOMPLETE for the full gate.

    This is what stops "scoped" from quietly meaning "full but relaxed":
    scoping comes from the expected list, not from a global switch.
    """
    evidence = _write_evidence(tmp_path, [_line(name, 0) for name in SCOPED])

    scoped = _build_scoped(evidence)
    full = _build(
        evidence,
        expect_complete=True,
    )

    assert scoped["release_gate"] == "PASS"
    assert full["release_gate"] == "INCOMPLETE"
    assert full["scope"]["mode"] == "full"
    assert set(full["scope"]["uncovered_groups"]) == set()


def test_unscoped_manifest_requires_all_groups_but_claims_no_scope(tmp_path):
    """Without a completeness request the manifest is honest about it.

    It still refuses to PASS when a group did not run (a run that
    checked nothing must not pass), but it must not label itself a
    full or subset completeness declaration -- that claim belongs to a
    job that explicitly asked for completeness.
    """
    evidence = _write_evidence(tmp_path, [_line("security-bandit", 0)])
    manifest = _build(evidence)  # no expect_complete

    assert manifest["scope"]["mode"] == "unscoped"
    assert set(manifest["scope"]["required_groups"]) == set(MANIFEST.GATE_GROUPS)
    assert manifest["scope"]["uncovered_groups"] == []
    assert manifest["release_gate"] == "INCOMPLETE"


def test_full_scope_still_requires_every_group(tmp_path):
    """The full gate is not weakened by the scoped path existing."""
    lines = [
        line
        for name, line in zip(EXPECTED, _expected_lines(), strict=False)
        if not name.startswith("architecture")
    ]
    manifest = _build(_write_evidence(tmp_path, lines), expect_complete=True)

    assert manifest["checks"]["architecture"] == "NOT_CHECKED"
    assert manifest["release_gate"] == "INCOMPLETE"


def test_cli_scoped_expected_file_missing_fails_closed(tmp_path):
    """A typo in the expected-list path must not silently mean 'no gate'."""
    missing = tmp_path / "no_such_script.sh"
    result = _cli(
        _write_evidence(tmp_path / "ev", [_line(name, 0) for name in SCOPED]),
        "--expect-complete-from",
        str(missing),
    )
    assert result.returncode == 2, result.stdout + result.stderr
    assert "not found" in (result.stderr + result.stdout)


def test_cli_scoped_expected_list_with_no_commands_fails_closed(tmp_path):
    """An empty expected list must not become 'no requirement'."""
    empty = tmp_path / "empty.sh"
    empty.write_text("#!/usr/bin/env bash\necho nothing gated here\n", encoding="utf-8")
    result = _cli(
        _write_evidence(tmp_path / "ev", [_line(name, 0) for name in SCOPED]),
        "--expect-complete-from",
        str(empty),
    )
    assert result.returncode == 2, result.stdout + result.stderr
    assert "no 'gate <name>' commands" in (result.stderr + result.stdout)


def test_cli_scoped_pass_and_fail(tmp_path):
    good = _write_evidence(tmp_path / "good", [_line(name, 0) for name in SCOPED])
    result = _cli(
        good,
        "--expect-complete-from",
        str(CI / "release_check.sh"),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        json.loads((good / "gate-manifest.json").read_text())["release_gate"] == "PASS"
    )

    bad = _write_evidence(
        tmp_path / "bad", [_line(name, 0) for name in SCOPED if name != "supply-chain"]
    )
    result = _cli(
        bad,
        "--expect-complete-from",
        str(CI / "release_check.sh"),
    )
    assert result.returncode != 0
    assert (
        json.loads((bad / "gate-manifest.json").read_text())["release_gate"]
        == "INCOMPLETE"
    )


def test_release_check_workflow_drives_the_script_not_inline_gates() -> None:
    """The Forgejo job must call ci/release_check.sh, not re-declare gates.

    If the workflow re-listed the five commands inline while the script
    kept its own list, the two could drift and the manifest's scope would
    describe a different job than the one that ran.
    """
    workflow = (REPO / ".forgejo/workflows/ci-release-check.yml").read_text(
        encoding="utf-8"
    )
    assert "bash ci/release_check.sh" in workflow, (
        "ci-release-check.yml must run ci/release_check.sh so the manifest "
        "scope and the executed commands come from one source"
    )
    # The inline gate names must be gone; they now live in the script.
    for name in (
        "gate supply-chain",
        "gate secret-scan",
        "gate workflow-policy",
        "gate artifact-count",
        "gate artifact-inventory",
    ):
        assert name not in workflow, (
            f"ci-release-check.yml still runs {name!r} inline; move it into "
            "ci/release_check.sh so scope and execution cannot drift"
        )


def test_scoped_expected_list_is_static_and_covers_the_job(tmp_path):
    """The job's expected list must be literal names, not loop output.

    A loop in the script would make the expected list a placeholder
    that matches nothing, turning the hard gate into a permanent
    INCOMPLETE -- or, worse, be silently dropped.
    """
    body = (CI / "release_check.sh").read_text(encoding="utf-8")
    code_lines = [
        line
        for line in body.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert not any(line.lstrip().startswith("for ") for line in code_lines), (
        "ci/release_check.sh must not loop over gate names; the manifest "
        "parses literal `gate <name>` lines"
    )
    assert len(SCOPED) == 5
    assert set(SCOPED) == {
        "supply-chain",
        "secret-scan",
        "workflow-policy",
        "artifact-count",
        "artifact-inventory",
    }


def test_first_failure_is_not_erased_by_a_later_pass(tmp_path):
    lines = _expected_lines({"security-bandit": 1})
    lines.append(_line("security-bandit", 0))
    manifest = _build(_write_evidence(tmp_path, lines), expect_complete=True)

    assert manifest["checks"]["security"] == "FAIL"
    assert manifest["release_gate"] == "FAIL"
    assert "security-bandit" in manifest["failures"]["security"]


def test_malformed_record_is_visible_and_fails(tmp_path):
    lines = _expected_lines()
    lines.append("security-bandit\tnot-a-number\t2026-01-01T00:00:00Z\t2026-01-01T00:00:01Z\tfixture")
    manifest = _build(_write_evidence(tmp_path, lines))

    assert manifest["parse_errors"], "malformed record must be recorded"
    assert manifest["parse_errors"][0]["reason"] == "exit code is not an integer"
    assert manifest["release_gate"] == "FAIL"


def test_truncated_record_is_visible_and_fails(tmp_path):
    lines = _expected_lines()
    lines.append("security-bandit\t0\t2026-01-01T00:00:00Z\t2026-01-01T00:00:01Z")
    manifest = _build(_write_evidence(tmp_path, lines))

    assert manifest["parse_errors"], "truncated record must be recorded"
    assert "missing columns" in manifest["parse_errors"][0]["reason"]
    assert manifest["release_gate"] == "FAIL"


def test_missing_required_command_is_not_a_group_pass(tmp_path):
    lines = [
        line
        for name, line in zip(EXPECTED, _expected_lines(), strict=False)
        if name != "security-bandit"
    ]
    manifest = _build(_write_evidence(tmp_path, lines), expect_complete=True)

    assert manifest["checks"]["security"] == "NOT_CHECKED"
    assert manifest["release_gate"] == "INCOMPLETE"
    assert any(
        item["group"] == "security" and "security-bandit" in item["commands"]
        for item in manifest["missing_commands"]
    )


def test_unknown_exit_code_fails(tmp_path):
    lines = _expected_lines({"security-bandit": 999})
    manifest = _build(_write_evidence(tmp_path, lines), expect_complete=True)

    assert manifest["checks"]["security"] == "FAIL"
    assert manifest["release_gate"] == "FAIL"
    assert "security-bandit" in manifest["failures"]["security"]


def test_duplicate_records_are_recorded_and_do_not_hide_failure(tmp_path):
    lines = _expected_lines({"security-bandit": 1})
    lines.append(_line("security-bandit", 1))
    manifest = _build(_write_evidence(tmp_path, lines), expect_complete=True)

    assert manifest["checks"]["security"] == "FAIL"
    assert manifest["release_gate"] == "FAIL"
    assert any(
        item["name"] == "security-bandit" and item["count"] == 2
        for item in manifest["duplicate_records"]
    )


def test_duplicate_passes_still_allow_a_complete_pass(tmp_path):
    lines = _expected_lines()
    lines.append(_line("architecture-layer-rules", 0))
    manifest = _build(_write_evidence(tmp_path, lines), expect_complete=True)

    assert manifest["checks"]["architecture"] == "PASS"
    assert manifest["release_gate"] == "PASS"
    assert any(
        item["name"] == "architecture-layer-rules" and item["count"] == 2
        for item in manifest["duplicate_records"]
    )


def test_empty_group_is_not_checked(tmp_path):
    lines = [
        line
        for name, line in zip(EXPECTED, _expected_lines(), strict=False)
        if not name.startswith("architecture")
    ]
    manifest = _build(_write_evidence(tmp_path, lines))

    assert manifest["checks"]["architecture"] == "NOT_CHECKED"
    assert manifest["release_gate"] == "INCOMPLETE"


def test_cli_passes_for_a_complete_pass(tmp_path):
    evidence = _write_evidence(tmp_path, _expected_lines())
    result = _cli(evidence, "--expect-complete")

    assert result.returncode == 0, result.stdout + result.stderr
    manifest = json.loads((evidence / "gate-manifest.json").read_text())
    assert manifest["release_gate"] == "PASS"


def test_cli_fails_for_missing_required_command(tmp_path):
    lines = [
        line
        for name, line in zip(EXPECTED, _expected_lines(), strict=False)
        if name != "security-bandit"
    ]
    evidence = _write_evidence(tmp_path, lines)
    result = _cli(evidence, "--expect-complete")

    assert result.returncode != 0
    manifest = json.loads((evidence / "gate-manifest.json").read_text())
    assert manifest["release_gate"] == "INCOMPLETE"


def test_cli_exits_non_zero_for_a_failing_gate(tmp_path):
    evidence = _write_evidence(tmp_path, _expected_lines({"security-bandit": 1}))
    result = _cli(evidence, "--expect-complete")

    assert result.returncode != 0, (
        "the CLI reported a FAIL gate with exit code 0, so CI would "
        "publish a failing gate as a successful job"
    )
    manifest = json.loads((evidence / "gate-manifest.json").read_text())
    assert manifest["release_gate"] == "FAIL"


def test_cli_fails_for_a_malformed_record(tmp_path):
    lines = _expected_lines()
    lines.append("security-bandit\tnot-a-number\t2026-01-01T00:00:00Z\t2026-01-01T00:00:01Z\tfixture")
    evidence = _write_evidence(tmp_path, lines)
    result = _cli(evidence, "--expect-complete")

    assert result.returncode != 0
    manifest = json.loads((evidence / "gate-manifest.json").read_text())
    assert manifest["parse_errors"]
    assert manifest["release_gate"] == "FAIL"