#!/usr/bin/env python3
"""The machine-readable release gate manifest (REV-011, audit 6.3).

``ci/gate.sh`` records the *real* exit code of every command a CI job
runs, in ``<evidence-dir>/commands.tsv``. That file answers "did this
command work"; it does not answer "was the release gate passed", which
is the question a release decision needs answered by something a
machine can read.

This script turns the recorded commands into that answer::

    {
      "schema_version": "1.1",
      "release_gate": "FAIL",
      "checks": {
        "security": "PASS",
        "architecture": "PASS",
        "provider_contract": "NOT_CHECKED",
        "package_matrix": "NOT_CHECKED",
        "backup_restore": "NOT_CHECKED",
        "release_packaging": "NOT_CHECKED"
      },
      "scope": {
        "mode": "unscoped",
        "required_groups": ["security", "architecture", "provider_contract",
                            "package_matrix", "backup_restore", "release_packaging"],
        "uncovered_groups": []
      }
    }

The rules are the ones the audit stated, and they are the reason the
manifest exists:

1. A P0 security failure fails the whole release gate. The other
   checks may be reported individually, but the release decision is
   "FAIL".
2. **A check that did not run is not a pass.** A gate group with no
   recorded command is ``NOT_CHECKED`` -- never ``PASS``. A pipeline
   that silently skipped a gate must not look like a pipeline that
   passed it.
3. Partially passing distributions do not aggregate into a whole
   pass: every recorded command in a group counts.
4. A group that already failed must stay failed: a later passing
   command in the same group must not overwrite that failure.
5. Malformed, truncated, or non-integer exit-code records are parse
   errors, not silently skipped evidence. They fail the manifest.
6. When completeness is requested (``--expect-complete``,
   ``--expect-complete-from PATH``, or ``GATE_EXPECT_COMPLETE=1``),
   every command in the expected list must be recorded for its group;
   a missing required command makes that group ``NOT_CHECKED`` and the
   gate ``INCOMPLETE``. The expected list defaults to
   ``ci/release_gate.sh``; ``--expect-complete-from`` scopes it to a
   job's own commands. An expected command that matches no group is
   still enforced -- it is reported under ``unclassified`` and blocks
   a ``PASS`` when missing, so a required check cannot be dropped
   from completeness just because it is unclassified. Groups with no
   expected command are out of scope for a scoped gate: they are
   reported ``NOT_CHECKED`` and listed in ``uncovered_groups``, and a
   scoped ``PASS`` says so in ``scope`` rather than reading as a full
   release. A scoped ``PASS`` covers only ``scope.required_groups``;
   the full six-group release is ``ci/release_gate.sh`` and is a
   separate, stricter decision. When completeness is not requested at
   all the manifest is ``scope.mode == "unscoped"``: it still refuses
   a ``PASS`` when any group did not run, but it claims no full or
   subset completeness.

Usage::

    python3 ci/gate_manifest.py --evidence-dir ci-evidence/test
    python3 ci/gate_manifest.py --evidence-dir ci-evidence/release-gate --expect-complete

The manifest is written to ``<evidence-dir>/gate-manifest.json`` and
printed on stdout. The exit status is nonzero for parse errors, a
``FAIL`` gate, or (in complete mode) any non-``PASS`` gate.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

#: The version of the manifest schema itself.
SCHEMA_VERSION = "1.1"

#: The gate groups, in the order the audit defined them.
#:
#: ``security`` is G0 (a failure here fails the whole release gate),
#: the rest are G1..G5.
GATE_GROUPS: Tuple[str, ...] = (
    "security",
    "architecture",
    "provider_contract",
    "package_matrix",
    "backup_restore",
    "release_packaging",
)

#: The group whose failure fails the whole release gate (P0).
P0_GROUP = "security"

#: How a recorded command name maps to a gate group.
#:
#: The mapping is data, not a convention: a new gate command has to
#: be *placed* in a group, and a command that matches nothing is
#: reported as ``unclassified`` rather than quietly ignored. An
#: unclassified command still fails the release gate when it failed --
#: an unknown check that broke must not be reported as a pass.
GROUP_PATTERNS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    (
        "security",
        (
            "bandit",
            "secret",
            "uv-audit",
            "audit-dependencies",
            "negative",
            "security",
            "proof-replay",
            "isolation",
            "guard",
            "replay",
        ),
    ),
    (
        "architecture",
        (
            "ruff",
            "mypy",
            "type-check",
            "compileall",
            "layer",
            "dependency-matrix",
            "architecture",
            "plugin-guard",
        ),
    ),
    (
        "provider_contract",
        (
            "provider",
            "contract",
            "sdk-smoke",
            "mcp",
            "entrypoint",
            "live-hindsight",
        ),
    ),
    (
        "package_matrix",
        (
            "build",
            "install",
            "pep420",
            "wheel",
            "namespace",
            "package",
        ),
    ),
    (
        "backup_restore",
        (
            "backup",
            "restore",
            "drill",
        ),
    ),
    (
        "release_packaging",
        (
            "release",
            "publish",
            "manifest",
            "license",
            "artifact",
            "content",
        ),
    ),
)

#: The value of a check whose commands all passed.
PASS = "PASS"
#: The value of a check with at least one failing command.
FAIL = "FAIL"
#: The value of a check that never ran.
NOT_CHECKED = "NOT_CHECKED"


def classify(name: str) -> str:
    """The gate group a recorded command belongs to.

    The first matching pattern wins, so the order of
    :data:`GROUP_PATTERNS` is the order of precedence. A command that
    matches nothing is ``unclassified``: it is still reported, and a
    failure among the unclassified commands fails the release gate.
    """
    lowered = name.lower()
    for group, patterns in GROUP_PATTERNS:
        if any(pattern in lowered for pattern in patterns):
            return group
    return "unclassified"


def _parse_error(line: int, reason: str, raw: str) -> Dict[str, object]:
    """A parser error record; kept as a dict so the manifest is plain JSON."""
    return {"line": line, "reason": reason, "raw": raw}


def read_commands_with_errors(
    commands_file: Path,
) -> Tuple[List[Dict[str, object]], List[Dict[str, object]]]:
    """Read ``commands.tsv`` and return ``(records, parse_errors)``.

    A line is valid only when it has the five tab-separated fields
    ``name rc started ended command`` and an integer exit code. Blank
    lines are ignored. Anything else is a parse error and is returned,
    not silently dropped: a malformed or truncated record is evidence
    the reader cannot interpret, and an unreadable record must not
    disappear from the gate decision.
    """
    if not commands_file.exists():
        return [], [_parse_error(0, "commands.tsv not found", "")]

    records: List[Dict[str, object]] = []
    errors: List[Dict[str, object]] = []
    for lineno, line in enumerate(
        commands_file.read_text(encoding="utf-8").splitlines(), 1
    ):
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 5:
            errors.append(
                _parse_error(
                    lineno,
                    "missing columns (expected 5 tab-separated fields)",
                    line,
                )
            )
            continue
        try:
            rc = int(parts[1])
        except ValueError:
            errors.append(
                _parse_error(lineno, "exit code is not an integer", line)
            )
            continue
        records.append(
            {
                "name": parts[0],
                "rc": rc,
                "started_at": parts[2],
                "ended_at": parts[3],
                "command": parts[4],
            }
        )
    return records, errors


def read_commands(commands_file: Path) -> List[Dict[str, object]]:
    """Backwards-compatible helper: valid records only.

    New code should use :func:`read_commands_with_errors` so parse
    errors remain visible. This wrapper exists for existing callers and
    deliberately does not hide errors from the CLI.
    """
    return read_commands_with_errors(commands_file)[0]


def expected_command_names(release_gate: Path) -> List[str]:
    """The command names a completeness expectation is required to record.

    Parses the ``gate <name> ...`` lines of the script named by
    ``release_gate``. For the full gate that is ``ci/release_gate.sh``;
    a scoped job passes its own script, so the same list mechanics
    enforce "this job ran every command it runs" without demanding the
    full six-group suite. Loop-formed commands are unrolled in the
    scripts for this reason: a loop variable is not a literal name.
    """
    names: List[str] = []
    for line in release_gate.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\s*gate\s+(\S+)", line)
        if not match:
            continue
        name = match.group(1)
        # `gate "name" ...` records `name`, not the quotes; the loop
        # form in ci/security_supply_check.sh is unrolled for the same
        # reason so the expected list is static and matchable.
        if len(name) > 1 and name[0] == name[-1] and name[0] in "\"'":
            name = name[1:-1]
        names.append(name)
    return names


def build_manifest(
    commands: Sequence[Dict[str, object]],
    *,
    commit: str = "",
    runner: str = "",
    parse_errors: Optional[Sequence[Dict[str, object]]] = None,
    expected_commands: Optional[Sequence[str]] = None,
) -> Dict[str, object]:
    """Build the manifest for *commands*.

    Group states are monotonic: once a group is ``FAIL`` it stays
    ``FAIL`` even if later commands in that group pass. Parse errors
    and (when requested) missing expected commands are reported and
    block a ``PASS``.
    """
    parse_errors = list(parse_errors or [])
    expected = list(expected_commands or [])

    states: Dict[str, str] = {group: NOT_CHECKED for group in GATE_GROUPS}
    failures: Dict[str, List[str]] = {group: [] for group in GATE_GROUPS}
    unclassified: List[str] = []
    unclassified_failures: List[str] = []
    classified: List[Dict[str, object]] = []
    seen_by_group: Dict[str, set] = {group: set() for group in GATE_GROUPS}
    seen_unclassified: set = set()
    duplicate_counts: Dict[Tuple[str, int], int] = {}

    for record in commands:
        name = str(record["name"])
        rc = int(record["rc"])
        key = (name, rc)
        duplicate_counts[key] = duplicate_counts.get(key, 0) + 1

        group = classify(name)
        if group == "unclassified":
            unclassified.append(name)
            seen_unclassified.add(name)
            if rc != 0:
                unclassified_failures.append(name)
            continue

        classified.append({**record, "group": group})
        seen_by_group[group].add(name)
        if rc != 0:
            # A failure is sticky: a later PASS in this group must not
            # overwrite it (REV-012 / #17 candidate 1).
            states[group] = FAIL
            failures[group].append(name)
        elif states[group] != FAIL:
            states[group] = PASS

    missing: List[Dict[str, object]] = []
    if expected:
        expected_by_group: Dict[str, List[str]] = {group: [] for group in GATE_GROUPS}
        unclassified_expected: List[str] = []
        for name in expected:
            group = classify(name)
            if group in expected_by_group:
                expected_by_group[group].append(name)
            else:
                # An expected command that matches no group still has to
                # run. Dropping it here would let completeness pass while
                # a required check never executed -- the exact failure
                # this manifest exists to prevent.
                unclassified_expected.append(name)
        for group, names in expected_by_group.items():
            missing_in_group = [
                name for name in names if name not in seen_by_group[group]
            ]
            if missing_in_group:
                missing.append({"group": group, "commands": missing_in_group})
                if states[group] != FAIL:
                    # The group has evidence, but not the full required
                    # set; it cannot be reported as a complete PASS.
                    states[group] = NOT_CHECKED
        missing_unclassified = [
            name for name in unclassified_expected if name not in seen_unclassified
        ]
        if missing_unclassified:
            missing.append({"group": "unclassified", "commands": missing_unclassified})

    duplicates = [
        {"name": name, "rc": rc, "count": count}
        for (name, rc), count in sorted(duplicate_counts.items())
        if count > 1
    ]

    checks = {group: states[group] for group in GATE_GROUPS}
    # Scope is reported honestly. When completeness was not requested
    # (expected is None) the manifest is "unscoped": every group is
    # still required for a PASS -- a run that did not check a group
    # must not pass -- but the job chose not to gate on it, so it is
    # not a full or subset completeness declaration. When it was
    # requested, the manifest covers exactly the expected commands'
    # groups, and uncovered groups are named rather than absorbed.
    if expected:
        required_groups = sorted(
            {classify(name) for name in expected} & set(GATE_GROUPS)
        )
        scope_mode = "full" if set(required_groups) == set(GATE_GROUPS) else "subset"
    else:
        required_groups = list(GATE_GROUPS)
        scope_mode = "unscoped"
    uncovered_groups = [group for group in GATE_GROUPS if group not in required_groups]

    if (
        parse_errors
        or any(state == FAIL for state in checks.values())
        or unclassified_failures
    ):
        release_gate = FAIL
    elif missing or any(checks[group] == NOT_CHECKED for group in required_groups):
        release_gate = "INCOMPLETE"
    else:
        release_gate = PASS

    return {
        "schema_version": SCHEMA_VERSION,
        "release_gate": release_gate,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "commit": commit,
        "runner": runner,
        "checks": checks,
        "failures": {group: names for group, names in failures.items() if names},
        "unclassified_commands": sorted(unclassified),
        "unclassified_failures": sorted(unclassified_failures),
        "parse_errors": parse_errors,
        "missing_commands": missing,
        "duplicate_records": duplicates,
        "scope": {
            "mode": scope_mode,
            "required_groups": required_groups,
            "uncovered_groups": uncovered_groups,
        },
        "commands": classified,
        "rules": {
            "p0_group": P0_GROUP,
            "not_run_is_not_a_pass": True,
            "unclassified_failure_fails_the_gate": True,
            "parser_errors_fail_closed": True,
            "expected_commands_enforced": bool(expected),
        },
    }


def _git_commit(repo: Path) -> str:
    """The current commit, or an empty string."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def _runner_name() -> str:
    """The runner the run happened on."""
    return os.environ.get("RUNNER_NAME") or os.environ.get("GITHUB_RUNNER") or "local"


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Build the manifest for one evidence directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--evidence-dir",
        default=os.environ.get("EVIDENCE_DIR", "ci-evidence"),
        help="the directory holding commands.tsv",
    )
    parser.add_argument(
        "--output",
        default="",
        help="where to write the manifest (default: <evidence-dir>/gate-manifest.json)",
    )
    parser.add_argument(
        "--expect-complete",
        action="store_true",
        help="require every command in ci/release_gate.sh to be recorded",
    )
    parser.add_argument(
        "--expect-complete-from",
        default=None,
        metavar="PATH",
        help="scope completeness to the 'gate <name>' commands recorded in PATH "
        "(a job's own script) instead of ci/release_gate.sh",
    )
    args = parser.parse_args(argv)

    evidence_dir = Path(args.evidence_dir)
    records, parse_errors = read_commands_with_errors(
        evidence_dir / "commands.tsv"
    )

    expect_complete = (
        args.expect_complete
        or args.expect_complete_from is not None
        or os.environ.get("GATE_EXPECT_COMPLETE") == "1"
    )
    expected_source = (
        Path(args.expect_complete_from)
        if args.expect_complete_from
        else Path(__file__).resolve().parent.parent / "ci" / "release_gate.sh"
    )
    try:
        expected = expected_command_names(expected_source) if expect_complete else None
    except FileNotFoundError:
        print(
            f"error: expected-command list not found: {expected_source}",
            file=sys.stderr,
        )
        return 2
    if expect_complete and not expected:
        print(
            f"error: completeness requested but {expected_source} defines no "
            "'gate <name>' commands; refusing to treat that as no requirement",
            file=sys.stderr,
        )
        return 2

    manifest = build_manifest(
        records,
        commit=_git_commit(Path(__file__).resolve().parent.parent),
        runner=_runner_name(),
        parse_errors=parse_errors,
        expected_commands=expected,
    )

    output = Path(args.output) if args.output else evidence_dir / "gate-manifest.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(manifest, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(manifest, indent=2))
    print(f"gate manifest written to {output}")

    if parse_errors:
        return 1
    if manifest["release_gate"] == FAIL:
        return 1
    if expect_complete and manifest["release_gate"] != PASS:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())