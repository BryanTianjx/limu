"""CLI rendering -- the output and exit-code contract.

ADR-018 fixes the shape of what the CLI emits:

* the canonical machine-output parameter is ``--output json``. There is
  no second parameter meaning the same thing (NEG-046, and the audit's
  MA-014 which found ``--json`` and ``--output json`` coexisting);
* **stdout carries the machine result only**. Progress, diagnostics and
  prompts go to stderr. A JSON consumer must never have to strip
  progress text out of the stream (NEG-044);
* the JSON carries a schema version;
* strict redaction is the default and cannot be turned off for
  credential-class fields (NEG-045);
* the exit code is derived from the result, never asserted by the command.

This module is the *only* place in the CLI that knows how to print. The
commands themselves return a
:class:`~memassure.core.application.UseCaseResult` and call
:func:`emit`.
"""

from __future__ import annotations

import json
import sys
from enum import Enum
from typing import Any, Dict, Optional

from memassure.core.application import UseCaseResult
from memassure.core.domain.exit_code import ExitCode, describe
from memassure.core.evidence.redaction import RedactionLevel, redact_mapping


class OutputFormat(str, Enum):
    """The supported machine-output formats."""

    JSON = "json"
    TEXT = "text"


def parse_output_format(value: str) -> OutputFormat:
    """Parse the ``--output`` value.

    An unknown format is a usage error. It does **not** fall back to
    text (NEG-046): a caller that asked for JSON must not silently get
    prose.

    Raises:
        ValueError: for an unknown format.
    """
    try:
        return OutputFormat(str(value).strip().lower())
    except ValueError:
        raise ValueError(
            f"unknown output format {value!r}; expected one of "
            + ", ".join(f.value for f in OutputFormat)
        ) from None


def emit(
    result: UseCaseResult,
    *,
    output: OutputFormat = OutputFormat.TEXT,
    redaction: RedactionLevel = RedactionLevel.STRICT,
    stream: Optional[Any] = None,
    error_stream: Optional[Any] = None,
) -> ExitCode:
    """Render *result* and return the exit code.

    Args:
        result: the use-case result.
        output: the machine-output format.
        redaction: the redaction level. Strict by default.
        stream: where the machine result goes. Defaults to stdout.
        error_stream: where diagnostics go. Defaults to stderr.

    Returns:
        The exit code implied by the result.
    """
    out = stream if stream is not None else sys.stdout
    err = error_stream if error_stream is not None else sys.stderr

    payload: Dict[str, Any] = redact_mapping(result.to_dict(), level=redaction)

    if output is OutputFormat.JSON:
        # stdout: machine result only.
        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str), file=out)
    else:
        _render_text(payload, out)

    # stderr: the human commentary.
    if result.error:
        print(f"error: {result.error}", file=err)
    for item in result.checks:
        if item.get("result") in {"FAIL", "WARN"}:
            print(
                f"{item.get('result', '').lower()}: {item.get('name', '')}: "
                f"{item.get('detail', '')}",
                file=err,
            )

    return result.exit_code


def _render_text(payload: Dict[str, Any], out: Any) -> None:
    """Render the human-readable form."""
    print(
        f"operation: {payload.get('operation_id', '')} "
        f"[{payload.get('operation_type', '')}]",
        file=out,
    )
    print(f"status:    {payload.get('status', '')}", file=out)
    print(
        f"result:    {payload.get('summary', {}).get('overall', '')}"
        if payload.get("summary")
        else "",
        file=out,
    )
    checks = payload.get("checks", [])
    if checks:
        print("", file=out)
        for item in checks:
            marker = {
                "PASS": "✓",
                "WARN": "!",
                "FAIL": "✗",
                "NOT_CHECKED": "?",
            }.get(item.get("result", ""), "-")
            print(
                f"  {marker} {item.get('result', ''):12} {item.get('name', '')}"
                f" — {item.get('detail', '')}",
                file=out,
            )
    if payload.get("evidence_ids"):
        print("", file=out)
        print("evidence:", file=out)
        for evidence_id in payload["evidence_ids"]:
            print(f"  - {evidence_id}", file=out)


def usage_error(message: str, *, error_stream: Optional[Any] = None) -> ExitCode:
    """Report a usage error and return the usage exit code.

    A usage error is a *different class* from an operation result error
    (PRD-001 §C.6). It goes to stderr, never to stdout, because stdout
    may be parsed as JSON.
    """
    err = error_stream if error_stream is not None else sys.stderr
    print(f"usage error: {message}", file=err)
    return ExitCode.USAGE


def print_help_hint(error_stream: Optional[Any] = None) -> None:
    """Point the operator at the help output."""
    err = error_stream if error_stream is not None else sys.stderr
    print("run 'memassure --help' for usage", file=err)


__all__ = [
    "OutputFormat",
    "parse_output_format",
    "emit",
    "usage_error",
    "print_help_hint",
    "describe",
]
