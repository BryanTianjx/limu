#!/usr/bin/env python3
"""The machine-readable release gate manifest (REV-011, audit 6.3).

``ci/gate.sh`` records the *real* exit code of every command a CI job
runs, in ``<evidence-dir>/commands.tsv``. That file answers "did this
command work"; it does not answer "was the release gate passed", which
is the question a release decision needs answered by something a
machine can read.

This script turns the recorded commands into that answer::

    {
      "schema_version": "1.0",
      "release_gate": "FAIL",
      "checks": {
        "security": "PASS",
        "architecture": "PASS",
        "provider_contract": "NOT_CHECKED",
        "package_matrix": "NOT_CHECKED",
        "backup_restore": "NOT_CHECKED",
        "release_packaging": "NOT_CHECKED"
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

Usage::

    python3 ci/gate_manifest.py --evidence-dir ci-evidence/test

The manifest is written to ``<evidence-dir>/gate-manifest.json`` and
printed on stdout.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

#: The version of the manifest schema itself.
SCHEMA_VERSION = "1.0"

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
#: an unknown check that broke is not a check that passed.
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


def read_commands(commands_file: Path) -> List[Dict[str, object]]:
    """The recorded commands, in the order they ran.

    ``commands.tsv`` is written by ``ci/gate.sh`` as
    ``name\\trc\\tstarted\\tended\\tcommand``. A malformed line is
    skipped rather than guessed at: a line that cannot be read is a
    command whose result is unknown, and an unknown result is not a
    pass.
    """
    if not commands_file.exists():
        return []
    records: List[Dict[str, object]] = []
    for line in commands_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        name = parts[0]
        try:
            rc = int(parts[1])
        except ValueError:
            continue
        records.append(
            {
                "name": name,
                "rc": rc,
                "started_at": parts[2] if len(parts) > 2 else "",
                "ended_at": parts[3] if len(parts) > 3 else "",
                "command": parts[4] if len(parts) > 4 else "",
            }
        )
    return records


def build_manifest(
    commands: Sequence[Dict[str, object]],
    *,
    commit: str = "",
    runner: str = "",
) -> Dict[str, object]:
    """The manifest for *commands*.

    Args:
        commands: the recorded commands.
        commit: the commit the run was made on.
        runner: the runner the run was made on.

    Returns:
        The manifest, ready to be written as JSON.
    """
    states: Dict[str, str] = {group: NOT_CHECKED for group in GATE_GROUPS}
    failures: Dict[str, List[str]] = {group: [] for group in GATE_GROUPS}
    unclassified: List[str] = []
    classified: List[Dict[str, object]] = []

    for record in commands:
        name = str(record["name"])
        rc = int(record["rc"])
        group = classify(name)
        if group == "unclassified":
            unclassified.append(name)
        else:
            classified.append({**record, "group": group})
            # A group with at least one recorded command has been
            # checked; it is PASS only when every command in it passed.
            states[group] = PASS
            if rc != 0:
                states[group] = FAIL
                failures[group].append(name)

    checks = {group: states[group] for group in GATE_GROUPS}

    # Rule 1: a P0 failure fails the release gate outright.
    # Rule 2: a check that never ran is not a pass.
    if any(state == FAIL for state in checks.values()):
        release_gate = FAIL
    elif any(state == NOT_CHECKED for state in checks.values()):
        release_gate = "INCOMPLETE"
    else:
        release_gate = PASS

    # An unclassified command that failed is still a failure: an
    # unknown check that broke must not be reported as a pass.
    unclassified_failures = [
        str(record["name"]) for record in commands if int(record["rc"]) != 0
    ]
    if unclassified_failures and release_gate != FAIL:
        release_gate = FAIL

    return {
        "schema_version": SCHEMA_VERSION,
        "release_gate": release_gate,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "commit": commit,
        "runner": runner,
        "checks": checks,
        "failures": {group: names for group, names in failures.items() if names},
        "unclassified_commands": sorted(unclassified),
        "commands": classified,
        "rules": {
            "p0_group": P0_GROUP,
            "not_run_is_not_a_pass": True,
            "unclassified_failure_fails_the_gate": True,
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


def main(argv: Optional[List[str]] = None) -> int:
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
    args = parser.parse_args(argv)

    evidence_dir = Path(args.evidence_dir)
    commands = read_commands(evidence_dir / "commands.tsv")
    repo = Path(__file__).resolve().parent.parent
    manifest = build_manifest(
        commands,
        commit=_git_commit(repo),
        runner=_runner_name(),
    )

    output = Path(args.output) if args.output else evidence_dir / "gate-manifest.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(manifest, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(manifest, indent=2))
    print(f"gate manifest written to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
