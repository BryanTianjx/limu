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