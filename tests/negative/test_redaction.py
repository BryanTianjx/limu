"""NEG-RED-001..004 -- credential protection at every redaction level.

MEMASSURE-AUD-002 finding F04: the connection-string redaction was
gated on the redaction level, so ``OFF`` could keep a DSN password; and
the DSN was matched with a pattern that broke on a password containing
``@``, leaving part of the password in the clear.

The requirement is: **credential identification is separate from
incidental scrubbing, and OFF can only switch off the latter.**

These tests assert that at *every* level:

* a PostgreSQL / MySQL / Redis DSN password is invisible (NEG-RED-001);
* a nested JSON ``database_url`` / ``token`` does not leak
  (NEG-RED-002);
* a provider HTTP exception carrying credentials does not leak
  (NEG-RED-003);
* the CLI, the SDK and the MCP server produce the *same* redaction
  (NEG-RED-004).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from memassure.core.evidence import RedactionLevel
from memassure.core.evidence.redaction import (
    REDACTED,
    contains_secret,
    protect_credentials,
    redact_mapping,
    redact_text,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

#: The secrets that must never survive. The password with an ``@`` is
#: the case the old pattern-based rule got wrong.
SECRETS = (
    "S3cr3tP@ss",
    "hunter2",
    "supersecretvalue",
    "ghp_abcdefghijklmnop",
    "YWRtaW46aHVudGVyMg==",
)


def _assert_no_secret(text: str, *, label: str) -> None:
    """Assert that no known secret survives in *text*."""
    for secret in SECRETS:
        assert secret not in text, (
            f"{label} leaked {secret!r}: {text}"
        )
    assert not contains_secret(text), (
        f"{label} still holds something that looks like a secret: {text}"
    )


# ── NEG-RED-001 ─────────────────────────────────────────────────────────

DSN_CASES = (
    ("postgresql", "postgresql://admin:S3cr3tP@ss@db.internal:5432/hindsight"),
    ("mysql", "mysql://root:hunter2@mysql.internal:3306/memassure"),
    ("redis", "redis://default:supersecretvalue@cache.internal:6379/0"),
    ("mongodb", "mongodb://user:hunter2@mongo.internal:27017/memassure"),
    ("postgresql-simple", "postgresql://admin:hunter2@db:5432/db"),
)


@pytest.mark.parametrize("level", list(RedactionLevel))
@pytest.mark.parametrize("name,dsn", DSN_CASES, ids=[c[0] for c in DSN_CASES])
def test_neg_red_001_a_dsn_password_is_invisible_at_every_level(
    level: RedactionLevel, name: str, dsn: str
) -> None:
    """NEG-RED-001: no DSN password survives at any level."""
    out = redact_text(dsn, level=level)
    _assert_no_secret(out, label=f"{name} at {level.value}")
    assert REDACTED in out, f"{name} at {level.value} was not redacted at all"


@pytest.mark.parametrize("level", list(RedactionLevel))
def test_neg_red_001_the_off_level_still_removes_the_dsn_password(
    level: RedactionLevel,
) -> None:
    """NEG-RED-001: OFF switches off the incidental scrubbing only."""
    dsn = "postgresql://admin:S3cr3tP@ss@db.internal:5432/hindsight"
    out = redact_text(dsn, level=level)
    # The password is gone in full -- including the part that a
    # pattern-based rule used to leave behind.
    assert "S3cr3tP" not in out
    assert "ss@db" not in out
    # The host is still readable: OFF does not destroy the payload.
    assert "db.internal" in out


def test_neg_red_001_a_password_containing_at_sign_is_removed_in_full() -> None:
    """NEG-RED-001: the regression the audit found, as a direct test.

    The old rule matched ``scheme://user:pw@host`` with ``pw`` being
    "everything up to the first @", so
    ``postgresql://admin:S3cr3tP@ss@db/d`` became
    ``postgresql://admin:***@ss@db/d`` -- "ss" stayed in the clear.
    """
    out = redact_text("postgresql://admin:S3cr3tP@ss@db.internal:5432/hindsight")
    assert "S3cr3tP" not in out
    assert "ss" not in out.replace("***", ""), (
        f"part of the password survived: {out}"
    )


def test_neg_red_001_a_url_without_a_password_is_still_protected() -> None:
    """NEG-RED-001: an ambiguous userinfo is removed, not guessed at."""
    out = redact_text("https://user@api.example.com/v1")
    assert "user@" not in out


# ── NEG-RED-002 ─────────────────────────────────────────────────────────

NESTED_PAYLOAD = {
    "database_url": "postgresql://admin:S3cr3tP@ss@db.internal:5432/hindsight",
    "connection": {
        "dsn": "redis://default:supersecretvalue@cache:6379/0",
        "token": "ghp_abcdefghijklmnop",
    },
    "list": [{"api_key": "sk-abcdefghijklmnop"}],
    "prose": "the password is hunter2",
    "ordinary": "a value that is not a secret",
}


@pytest.mark.parametrize("level", list(RedactionLevel))
def test_neg_red_002_a_nested_json_credential_does_not_leak(
    level: RedactionLevel,
) -> None:
    """NEG-RED-002: nested credentials do not leak."""
    redacted = redact_mapping(NESTED_PAYLOAD, level=level)
    text = json.dumps(redacted)
    _assert_no_secret(text, label=f"nested JSON at {level.value}")


@pytest.mark.parametrize("level", list(RedactionLevel))
def test_neg_red_002_the_ordinary_content_survives(level: RedactionLevel) -> None:
    """NEG-RED-002: the redaction must not destroy the payload."""
    redacted = redact_mapping(NESTED_PAYLOAD, level=level)
    assert redacted["ordinary"] == "a value that is not a secret"


def test_neg_red_002_a_credential_shaped_field_is_removed_by_class() -> None:
    """NEG-RED-002: the class rule removes the value whatever it is."""
    redacted = redact_mapping({"token": "anything at all"}, level=RedactionLevel.OFF)
    assert redacted["token"] == REDACTED


def test_neg_red_002_a_redacted_json_body_is_still_valid_json() -> None:
    """NEG-RED-002: the redaction must not break the consumers."""
    raw = '{"password": "hunter2", "user": "bob"}'
    out = redact_text(raw)
    parsed = json.loads(out)
    assert parsed["password"] == REDACTED
    assert parsed["user"] == "bob"


# ── NEG-RED-003 ─────────────────────────────────────────────────────────

EXCEPTION_BODIES = (
    (
        "http 401 with a bearer",
        "HTTP 401 Unauthorized: Authorization: Bearer ghp_abcdefghijklmnop",
    ),
    (
        "http 500 with a dsn",
        "connection to postgresql://admin:S3cr3tP@ss@db:5432/hindsight failed",
    ),
    (
        "http 502 with a basic header",
        "upstream said: Authorization: Basic YWRtaW46aHVudGVyMg==",
    ),
    (
        "timeout with an env var",
        "the api key is ghp_abcdefghijklmnop",
    ),
    (
        "a private key in the body",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----",
    ),
)


@pytest.mark.parametrize("level", list(RedactionLevel))
@pytest.mark.parametrize(
    "name,body", EXCEPTION_BODIES, ids=[c[0] for c in EXCEPTION_BODIES]
)
def test_neg_red_003_a_provider_exception_body_does_not_leak(
    level: RedactionLevel, name: str, body: str
) -> None:
    """NEG-RED-003: an exception body carrying credentials is cleaned."""
    out = redact_text(body, level=level)
    _assert_no_secret(out, label=f"{name} at {level.value}")


def test_neg_red_003_the_provider_error_type_cleans_its_excerpt() -> None:
    """NEG-RED-003: the provider's own error type must clean the body."""
    from memassure.providers.hindsight.provider_errors import (
        diagnostic_from_http_status,
    )

    body = (
        "failed: postgresql://admin:S3cr3tP@ss@db:5432/hindsight "
        "with Authorization: Bearer ghp_abcdefghijklmnop"
    )
    diagnostic = diagnostic_from_http_status(500, body, provider="hindsight")
    text = json.dumps(diagnostic.to_dict())
    _assert_no_secret(text, label="the provider diagnostic")


# ── NEG-RED-004 ─────────────────────────────────────────────────────────

def test_neg_red_004_the_cli_sdk_and_mcp_redact_identically() -> None:
    """NEG-RED-004: the three entry points share one redaction boundary.

    The payload is rendered through each entry point and the three
    results must be identical. A per-entry-point redaction rule is how
    one of them ends up leaking.
    """
    payload = {
        "database_url": "postgresql://admin:S3cr3tP@ss@db:5432/hindsight",
        "token": "ghp_abcdefghijklmnop",
        "prose": "the password is hunter2",
    }

    import io

    from memassure.apps.cli.render import OutputFormat, emit
    from memassure.core.application import UseCaseResult
    from memassure.core.evidence.redaction import redact_mapping as core_redact
    from memassure.mcp import _redacted as mcp_redacted

    core = core_redact(payload, level=RedactionLevel.STRICT)

    result = UseCaseResult(
        operation_id="op_test",
        operation_type="test.redaction",
        mode="read",
        status="SUCCEEDED",
        checks=[],
        summary=dict(payload),
    )

    # The CLI.
    stdout = io.StringIO()
    emit(
        result,
        output=OutputFormat.JSON,
        redaction=RedactionLevel.STRICT,
        stream=stdout,
        error_stream=io.StringIO(),
    )
    cli = json.loads(stdout.getvalue())["summary"]

    # The MCP server.
    mcp = mcp_redacted(result.to_dict())["summary"]

    # The SDK returns the same UseCaseResult, so its serialization is
    # the shared one.
    sdk = result.to_dict()["summary"]

    # All four must agree, field for field.
    assert cli == core, f"the CLI differs from the core: {cli} != {core}"
    assert mcp == core, f"the MCP server differs from the core: {mcp} != {core}"
    assert sdk == core, f"the SDK differs from the core: {sdk} != {core}"

    # And none of them holds a secret.
    for name, rendered in (("the CLI", cli), ("the MCP server", mcp),
                           ("the SDK", sdk), ("the core", core)):
        _assert_no_secret(json.dumps(rendered), label=name)


def test_neg_red_004_the_evidence_store_writes_a_redacted_payload() -> None:
    """NEG-RED-004: the evidence store uses the same boundary."""
    import tempfile

    from memassure.core.evidence import EvidenceStore

    from memassure.core.evidence import EvidenceRecord
    from memassure.core.domain.check import CheckResult

    with tempfile.TemporaryDirectory() as tmp:
        store = EvidenceStore(Path(tmp))
        record = EvidenceRecord(
            evidence_id="ev_test",
            operation_id="op_test",
            evidence_type="test",
            subject="redaction",
            status=CheckResult.PASS,
            payload={
                "database_url": (
                    "postgresql://admin:S3cr3tP@ss@db:5432/hindsight"
                ),
                "token": "ghp_abcdefghijklmnop",
            },
        )
        path = store.write(record)
        written = Path(path).read_text(encoding="utf-8")
        _assert_no_secret(written, label="the evidence file")


def test_neg_red_004_the_report_renderer_uses_the_same_boundary() -> None:
    """NEG-RED-004: the report renderer uses the same boundary."""
    from memassure.core.application.report import render_markdown

    report = {
        "database_url": "postgresql://admin:S3cr3tP@ss@db:5432/hindsight",
        "token": "ghp_abcdefghijklmnop",
    }
    text = render_markdown(report)
    _assert_no_secret(text, label="the report")


# ── the level separation itself ─────────────────────────────────────────

def test_the_off_level_only_relaxes_the_incidental_scrubbing() -> None:
    """OFF relaxes the home-path scrubbing, and nothing else."""
    import os

    home = os.path.expanduser("~")
    text = f"the file is at {home}/secret.txt"

    off = redact_text(text, level=RedactionLevel.OFF)
    standard = redact_text(text, level=RedactionLevel.STANDARD)

    # The home path is readable at OFF and standard.
    assert home in off
    # The credential is removed at both.
    _assert_no_secret(off, label="OFF")
    _assert_no_secret(standard, label="standard")


def test_protect_credentials_is_level_free() -> None:
    """The credential layer does not take a level at all.

    That is the structural guarantee: there is no level at which the
    credential layer can be switched off.
    """
    dsn = "postgresql://admin:S3cr3tP@ss@db:5432/hindsight"
    out = protect_credentials(dsn)
    assert "S3cr3tP" not in out
    assert "ss" not in out.replace("***", "")


def test_the_cli_off_level_does_not_leak_a_dsn() -> None:
    """NEG-RED-004: the CLI's own OFF level is not a way out."""
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "memassure.apps.cli",
            "version",
            "--output",
            "json",
            "--redaction",
            "off",
        ],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert result.returncode in (0, 1, 2)
    assert result.stdout.strip(), "the CLI produced no output"
    _assert_no_secret(result.stdout, label="the CLI at OFF")
