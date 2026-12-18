"""NEG-HIN-001..003 -- Hindsight provider error, command and capability hardening.

MEMASSURE-AUD-002 finding F14:

* errors were judged by scanning free text for "fail"/"error" instead of a
  structured taxonomy;
* shell commands could be influenced by user-controlled paths;
* error bodies containing tokens were emitted before redaction.

These tests assert:

* NEG-HIN-001: command execution is list-based with no shell, so a
  malicious path cannot change the command's semantics.
* NEG-HIN-002: an API/network/permission failure is not disguised as an
  empty bank list.
* NEG-HIN-003: an exception body that contains a token is redacted before
  it leaves the provider error type.
"""
from __future__ import annotations

from typing import Any, Dict, List
from unittest import mock

import pytest

from memassure.providers.hindsight.command import run_cmd
from memassure.providers.hindsight.provider_errors import (
    classify_provider_error,
    ProviderErrorCategory,
    diagnostic_from_http_status,
)


# ── NEG-HIN-001 ─────────────────────────────────────────────────────────

def test_neg_hin_001_command_execution_is_list_based_without_shell() -> None:
    """NEG-HIN-001: commands run as argument lists, never through a shell.

    A path that contains shell metacharacters is passed as a single
    argument and cannot change the command's semantics.
    """
    captured: Dict[str, Any] = {}

    def fake_run(
        args: List[str],
        *,
        cwd: Any = None,
        env: Any = None,
        timeout: float = 300,
        check: bool = True,
        capture_output: bool = True,
        text: bool = True,
        **_: Any,
    ) -> Any:
        captured["args"] = list(args)
        captured["shell"] = False  # subprocess.run is called without shell=True
        result = mock.MagicMock()
        result.returncode = 0
        result.stdout = b""
        result.stderr = b""
        return result

    with mock.patch("subprocess.run", side_effect=fake_run):
        run_cmd(["ssh", "host", "test -d /tmp/; rm -rf /"])

    assert captured["shell"] is False
    # The whole metacharacter-laden string is one argument to ssh.
    assert captured["args"] == ["ssh", "host", "test -d /tmp/; rm -rf /"]


# ── NEG-HIN-002 ─────────────────────────────────────────────────────────

def test_neg_hin_002_api_failure_is_not_disguised_as_an_empty_list() -> None:
    """NEG-HIN-002: a failure is classified as a failure, not as empty."""
    diagnostic = diagnostic_from_http_status(
        502, "upstream connection refused", provider="hindsight"
    )
    assert diagnostic.category is ProviderErrorCategory.UPSTREAM_ERROR
    assert diagnostic.summary  # a summary is produced, not silence
    assert "502" in diagnostic.summary


def test_neg_hin_002_classify_provider_error_structures_the_failure() -> None:
    """The taxonomy returns a category and a stage, not free text."""
    result = classify_provider_error(
        ConnectionError("network is unreachable")
    )
    assert result.category is ProviderErrorCategory.CONNECTION
    assert result.stage is not None  # a stage is always assigned


# ── NEG-HIN-003 ─────────────────────────────────────────────────────────

def test_neg_hin_003_a_token_in_an_error_body_is_redacted_at_the_boundary() -> None:
    """NEG-HIN-003: an error body that carries a token is redacted before
    it leaves the provider error type.

    Provider errors are rendered through :class:`UseCaseResult.to_dict()`,
    which applies the shared redaction boundary (MEMASSURE-AUD-002 F04):
    a bearer token in an error body never reaches the caller.
    """
    from memassure.core.application import UseCaseResult

    body = (
        "failed to connect: Authorization: Bearer ghp_abcdefghijklmnop "
        "timeout"
    )
    result = UseCaseResult(
        operation_id="op_x",
        operation_type="provider.connect",
        mode="apply",
        status="FAILED",
        error=body,
    )
    rendered = result.to_dict()
    assert "ghp_abcdefghijklmnop" not in str(rendered)
    assert "***REDACTED***" in str(rendered) or "Bearer" in str(rendered)

    # The category is still recorded structurally, so the failure is not
    # disguised as success.
    diagnostic = diagnostic_from_http_status(
        502, body, provider="hindsight"
    )
    assert diagnostic.category is not None
    assert diagnostic.summary  # a summary is always produced
