"""CLI exit codes -- the process-level summary.

ADR-018 fixes the mapping. The important property is that the exit code is
*derived*, never asserted: a command does not get to say "exit 0" while its
checks contain a FAIL.

The mapping (ADR-018 §6):

======  ==========================================================
Code    Meaning
======  ==========================================================
0       all required checks PASS, or execution succeeded and verified
1       execution raised, or a check FAILed
2       no FAIL, but a WARN or NOT_CHECKED is present
3       preflight blocked, or authorisation was refused
======  ==========================================================

Usage errors are a separate class (they are not operation results at all)
and use a distinct code so that a caller can tell "you invoked me wrongly"
from "the thing I checked is not fine".

The precedence when several conditions co-occur is fixed here and covered
by negative tests NEG-010, NEG-011, NEG-012:

    refusal (3) > failure (1) > warning (2) > success (0)

Refusal outranks failure because a refused operation never ran: reporting
"1, something failed" would imply an attempt happened. Failure outranks
warning because a FAIL is a strictly stronger statement than a WARN.
"""
from __future__ import annotations

from enum import IntEnum
from typing import Iterable

from .check import CheckResult


class ExitCode(IntEnum):
    """Process exit codes defined by ADR-018."""

    SUCCESS = 0
    FAILURE = 1
    WARNING = 2
    REFUSED = 3
    USAGE = 64


def exit_code(
    *,
    results: Iterable[CheckResult] = (),
    operation_failed: bool = False,
    refused: bool = False,
) -> ExitCode:
    """Derive the exit code from the facts of a run.

    Args:
        results: every check result produced by the run.
        operation_failed: the operation itself raised or ended in a failed
            state (distinct from a check reporting FAIL).
        refused: preflight blocked the operation, or authorisation was
            refused. The operation did not run.

    Returns:
        The exit code implied by those facts.

    Raises:
        ValueError: if *results* is empty and none of the flags is set.
            There is no honest "success" for a run that produced no
            verdict at all.
    """
    items = list(results)
    if not items and not operation_failed and not refused:
        raise ValueError(
            "cannot derive an exit code from no results and no failure"
        )

    if refused:
        return ExitCode.REFUSED
    if operation_failed:
        return ExitCode.FAILURE
    if any(r is CheckResult.FAIL for r in items):
        return ExitCode.FAILURE
    if any(r in (CheckResult.WARN, CheckResult.NOT_CHECKED) for r in items):
        return ExitCode.WARNING
    return ExitCode.SUCCESS


def describe(code: ExitCode) -> str:
    """A short human-readable label for *code*."""
    return {
        ExitCode.SUCCESS: "success",
        ExitCode.FAILURE: "failure",
        ExitCode.WARNING: "warning or incomplete",
        ExitCode.REFUSED: "refused or blocked",
        ExitCode.USAGE: "usage error",
    }[code]


def exit_code_from_operation(
    status: "object",
    results: Iterable[CheckResult] = (),
    *,
    refused: bool = False,
) -> ExitCode:
    """Derive an exit code from an operation status plus its checks.

    The status is consulted only for "did the operation itself fail". A
    status of ``SUCCEEDED`` with a FAILed check still yields
    :attr:`ExitCode.FAILURE` -- that is exactly the case MEMASSURE-AUD-001
    NEG-010 calls out, and the reason the two models are not merged.
    """
    failed = getattr(status, "value", str(status)) in {
        "FAILED",
        "CANCELLED",
    }
    return exit_code(results=results, operation_failed=failed, refused=refused)


__all__ = ["ExitCode", "exit_code", "exit_code_from_operation", "describe"]
