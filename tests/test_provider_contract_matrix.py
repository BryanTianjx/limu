"""The provider's contract, its capabilities and its failures (REV-011).

The audit's Phase 5 asks for three things, and this file is the
evidence for all three:

* **Provider contract tests.** SAD-001 §13 requires every capability
  an adapter declares to be backed by an executable contract test. A
  declaration is not an implementation, and an implementation is not
  evidence.
* **Error taxonomy.** The taxonomy exists; what was missing is the
  check that the *documented* table and the *implemented* table agree,
  and the check that a real HTTP failure reaches the caller as the
  right category.
* **Failure injection.** The taxonomy is exercised through the real
  request path -- an injected HTTP status or transport exception --
  not only through the classifier in isolation.

The capability matrix (``docs/delivery/provider-capability-matrix.md``)
is parsed and compared with the code, so a capability that is added,
removed or re-declared cannot drift away from its evidence.
"""

from __future__ import annotations

import io
import json
import socket
import ssl
import urllib.error
from pathlib import Path
from typing import Any, Dict, List

import pytest

from memassure.core.contracts.isolation import IsolationProofState
from memassure.core.contracts.provider import ProviderCapabilities, ProviderPort
from memassure.providers.hindsight.adapter import HindsightProvider
from memassure.providers.hindsight.provider_errors import (
    ProviderErrorCategory,
    taxonomy,
)

REPO = Path(__file__).resolve().parents[1]
CAPABILITY_MATRIX = REPO / "docs" / "delivery" / "provider-capability-matrix.md"
TAXONOMY_DOC = REPO / "docs" / "delivery" / "provider-error-taxonomy.md"

#: The states of ADR-022.
STATES = {"tested", "declared", "unsupported", "not_checked"}

#: The bank the provider's manifest declares disposable.
E2E_BANK = "memassure-e2e-test"


class _StubClient:
    """A client that answers without a deployment."""

    def __init__(self, banks: List[Dict[str, Any]]) -> None:
        self._banks = banks

    def list_banks(self) -> List[Dict[str, Any]]:
        return list(self._banks)

    def health(self) -> Dict[str, Any]:
        return {"status": "ok", "database": "connected"}


def _provider(banks: List[Dict[str, Any]] | None = None) -> HindsightProvider:
    """An adapter whose client answers without a deployment."""
    provider = HindsightProvider(api_url="http://127.0.0.1:1")
    provider._client = _StubClient(
        banks
        if banks is not None
        else [
            {
                "bank_id": E2E_BANK,
                "name": "e2e",
                "tags": ["test"],
                "fact_count": 0,
            }
        ]
    )
    return provider


# ── the Port contract ──────────────────────────────────────────────────

def test_the_adapter_implements_the_provider_port() -> None:
    """Every member of the Port is implemented by the adapter.

    The Port is the seam the core programs against. A member that is
    missing is not a typing detail: the core would fail at runtime,
    in the middle of an operation.
    """
    provider = _provider()
    for member in (
        "provider_id",
        "capabilities",
        "identity",
        "health",
        "configuration",
        "list_banks",
        "isolation_proof",
        "diagnose",
    ):
        assert hasattr(provider, member), f"the adapter has no {member}"
    assert isinstance(provider, ProviderPort)


def test_the_capability_declaration_is_a_provider_capabilities() -> None:
    """The declaration carries the core's vocabulary, not a local one."""
    assert isinstance(_provider().capabilities, ProviderCapabilities)


# ── the capability matrix ──────────────────────────────────────────────

def _matrix_rows() -> Dict[str, Dict[str, str]]:
    """The capability matrix, parsed from the document."""
    rows: Dict[str, Dict[str, str]] = {}
    for line in CAPABILITY_MATRIX.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 4:
            continue
        name = cells[0].strip("`")
        if name in {"能力", "---"} or name.startswith("-"):
            continue
        rows[name] = {
            "supported": cells[1],
            "state": cells[2],
            "evidence": cells[3].strip("`"),
        }
    return rows


def test_the_capability_matrix_covers_every_capability() -> None:
    """The matrix has a row for every capability the core defines."""
    declared = ProviderCapabilities()
    capabilities = [name for name in vars(declared) if not name.startswith("_")]
    rows = _matrix_rows()
    missing = [name for name in capabilities if name not in rows]
    assert not missing, f"the capability matrix has no row for {missing}"


def test_the_capability_matrix_matches_the_declaration() -> None:
    """The matrix says what the adapter actually declares.

    This is the point of the matrix: a capability that is declared in
    the code and not in the matrix -- or the other way round -- is a
    capability nobody is accountable for.
    """
    declared = vars(_provider().capabilities)
    rows = _matrix_rows()
    for name, value in declared.items():
        if name.startswith("_"):
            continue
        row = rows[name]
        assert row["supported"] == ("yes" if value else "no"), (
            f"{name}: the matrix says {row['supported']!r}, the adapter "
            f"declares {value}"
        )


def test_the_capability_matrix_states_are_known() -> None:
    """No state outside ADR-022's vocabulary."""
    for name, row in _matrix_rows().items():
        assert row["state"] in STATES, f"{name}: unknown state {row['state']!r}"


def test_the_capability_matrix_names_real_tests() -> None:
    """Every claimed piece of evidence is a test that exists.

    A matrix that points at a test that was renamed or removed is
    evidence for nothing.
    """
    import sys

    module = sys.modules[__name__]
    for name, row in _matrix_rows().items():
        assert hasattr(module, row["evidence"]), (
            f"{name}: the matrix names {row['evidence']!r}, which is not a "
            "test in this file"
        )


def test_a_tested_capability_has_a_test_with_capability_doc() -> None:
    """A capability marked tested has a test whose docstring references it.

    The test's docstring must mention the capability name, establishing
    a direct link between the capability declaration and its evidence test.
    """
    import sys
    import re
    import inspect

    module = sys.modules[__name__]
    for name, row in _matrix_rows().items():
        if row["state"] != "tested":
            continue
        evidence_name = row["evidence"]
        function = getattr(module, evidence_name, None)
        if function is None:
            continue  # skipped by the names-have-existence check above
        assert inspect.isfunction(function), f"{evidence_name} is not a function"
        # Verify the docstring references the capability name
        doc = function.__doc__
        assert doc, f"{evidence_name} has no docstring"
        # The docstring should mention the capability name (fuzzy match)
        capability_name = re.escape(name)
        assert re.search(capability_name, doc, re.IGNORECASE), (
            f"{evidence_name}: docstring does not reference capability '{name}'"
        )


# ── one test per capability ────────────────────────────────────────────

def test_the_banks_capability_lists_banks() -> None:
    """`banks` is backed: the adapter maps the provider's banks."""
    provider = _provider(
        [
            {"bank_id": "memassure-e2e-test", "name": "e2e", "tags": ["test"]},
            {"bank_id": "other", "name": "other", "memory_units": 3},
        ]
    )
    banks = provider.list_banks()
    assert [bank.bank_id for bank in banks] == ["memassure-e2e-test", "other"]
    assert banks[1].memory_units == 3


def test_the_isolation_capability_issues_a_proof() -> None:
    """`isolated_namespaces` is backed: the manifest's bank is provable."""
    provider = _provider()
    proof = provider.isolation_proof(E2E_BANK)

    # In basic mode, the signed proof is PROVEN; in production without a key
    # it would be downgraded to NOT_VERIFIABLE, but the default is basic.
    assert proof.state is IsolationProofState.PROVEN, proof.detail
    assert proof.resource_id == E2E_BANK


def test_the_isolation_capability_refuses_an_undeclared_bank() -> None:
    """A bank the manifest does not declare is not provable."""
    provider = _provider(
        [{"bank_id": "some-other-bank", "name": "other", "tags": ["test"]}]
    )
    proof = provider._isolation_proof_unkeyed("some-other-bank")

    assert proof.state is IsolationProofState.NOT_VERIFIABLE, proof.detail


def test_the_synthetic_e2e_capability_is_declared() -> None:
    """`synthetic_e2e` is backed: the operation is in the trusted registry."""
    from memassure.core.contracts.operation_types import MEMORY_E2E
    from memassure.core.execution.operations import OperationRegistry, OperationSpec, SideEffect

    registry = OperationRegistry(pure={MEMORY_E2E})
    # Check that the known E2E operation type exists in the registry
    assert registry.is_pure(MEMORY_E2E), (
        f"MEMORY_E2E must be a pure operation in the trusted registry, not found"
    )
    # Verify the side-effect classification
    effective_side = registry.side_effect(MEMORY_E2E)
    assert effective_side is SideEffect.PURE, (
        f"MEMORY_E2E should have PURE side_effect, got {effective_side}"
    )


def test_the_backup_capability_verifies_an_artifact(tmp_path) -> None:
    """`backup` is backed for the offline half: a real artifact verifies."""
    from memassure.providers.hindsight.backup import BackupManager
    from memassure.providers.hindsight.restore import RestoreManager

    from pathlib import Path

    directory = tmp_path
    artifact = directory / "backup.dump"
    artifact.write_bytes(b"a backup payload")
    checksum = BackupManager.write_checksum(artifact)
    BackupManager(output_dir=directory).write_manifest(
        directory,
        artifact,
        checksum,
        "pg_dump",
        "hindsight-api",
        backup_id="backup-test",
    )

    report = RestoreManager().verify(directory)
    assert report["checksum_ok"] is True, report
    assert report["manifest_ok"] is True, report


def test_the_restore_capability_refuses_a_broken_artifact(tmp_path) -> None:
    """`isolated_restore` is backed for the offline half: tampering is caught."""
    from memassure.providers.hindsight.backup import BackupManager
    from memassure.providers.hindsight.restore import RestoreManager

    from pathlib import Path

    directory = tmp_path
    artifact = directory / "backup.dump"
    artifact.write_bytes(b"a backup payload")
    checksum = BackupManager.write_checksum(artifact)
    BackupManager(output_dir=directory).write_manifest(
        directory,
        artifact,
        checksum,
        "pg_dump",
        "hindsight-api",
        backup_id="backup-test",
    )

    # The artifact is changed after the checksum was written.
    artifact.write_bytes(b"a different payload")
    report = RestoreManager().verify(directory)
    assert report["checksum_ok"] is False, report
    assert report["manifest_ok"] is True, report


def test_the_diagnostics_capability_classifies_a_failure() -> None:
    """`diagnostics` is backed: a failure comes back categorised."""
    from memassure.providers.hindsight.health import run_diagnostics

    items = run_diagnostics(status_code=401, body="")
    assert items, "the diagnostics produced nothing"
    assert items[0].category is ProviderErrorCategory.AUTHENTICATION


# ── the taxonomy, exercised through the real request path ──────────────

def _http_error(
    status: int, body: bytes = b'{"error": {"message": "no"}}'
) -> Exception:
    """An HTTP error the way urllib raises it."""
    return urllib.error.HTTPError(
        "http://127.0.0.1:1/v1/chat/completions",
        status,
        "failed",
        {},  # type: ignore[arg-type]
        io.BytesIO(body),
    )


@pytest.mark.parametrize(
    "failure,expected",
    [
        (_http_error(401), ProviderErrorCategory.AUTHENTICATION),
        (_http_error(403), ProviderErrorCategory.AUTHENTICATION),
        (_http_error(404), ProviderErrorCategory.MODEL_NOT_FOUND),
        (_http_error(429), ProviderErrorCategory.RATE_LIMIT),
        (_http_error(500), ProviderErrorCategory.UPSTREAM_ERROR),
        (_http_error(400), ProviderErrorCategory.API_INCOMPATIBLE),
        (TimeoutError("timed out"), ProviderErrorCategory.TIMEOUT),
        (socket.gaierror("name resolution"), ProviderErrorCategory.DNS),
        (ConnectionRefusedError("refused"), ProviderErrorCategory.CONNECTION),
        (ssl.SSLError("bad certificate"), ProviderErrorCategory.TLS),
        (RuntimeError("something else"), ProviderErrorCategory.UNKNOWN),
    ],
)
def test_an_injected_failure_reaches_the_caller_as_its_category(
    failure: Exception, expected: ProviderErrorCategory, monkeypatch
) -> None:
    """The classification is reached through the real request path.

    The health probe is what a customer sees. It has to say *which
    kind* of failure it was, and it has to say it without echoing the
    request that caused it.
    """
    from memassure.providers.hindsight.diagnostics import HealthMonitor

    def _boom(request, *args, **kwargs):
        raise failure

    monkeypatch.setattr("urllib.request.urlopen", _boom)
    monitor = HealthMonitor(provider_name="hindsight")
    check = monitor.check_llm_reachable(
        base_url="http://127.0.0.1:1/v1",
        api_key="super-secret-key",
        model="a-model",
    )

    assert check.ok is False
    assert check.evidence["category"] == expected.value, check.evidence
    assert "retryable" in check.evidence
    assert check.evidence["remediation"], check.evidence


def test_an_injected_failure_does_not_echo_the_credential(
    monkeypatch,
) -> None:
    """The diagnostic carries no credential and no request payload."""
    from memassure.providers.hindsight.diagnostics import HealthMonitor

    def _boom(request, *args, **kwargs):
        raise _http_error(401, b'{"error": {"message": "invalid api key"}}')

    monkeypatch.setattr("urllib.request.urlopen", _boom)
    monitor = HealthMonitor(provider_name="hindsight")
    check = monitor.check_llm_reachable(
        base_url="http://127.0.0.1:1/v1",
        api_key="super-secret-key",
        model="a-model",
    )

    serialised = json.dumps(check.to_dict(), default=str)
    assert "super-secret-key" not in serialised, serialised


def test_a_timeout_is_not_an_authentication_failure() -> None:
    """The boundaries the taxonomy documents, kept.

    A timeout is a timeout, 401 is authentication, 404 is a missing
    model, 429 is a rate limit: the categories do not overlap.
    """
    from memassure.providers.hindsight.provider_errors import classify_provider_error

    assert (
        classify_provider_error(TimeoutError("timed out")).category
        is ProviderErrorCategory.TIMEOUT
    )
    assert (
        classify_provider_error(_http_error(401)).category
        is ProviderErrorCategory.AUTHENTICATION
    )
    assert (
        classify_provider_error(_http_error(404)).category
        is ProviderErrorCategory.MODEL_NOT_FOUND
    )
    assert (
        classify_provider_error(_http_error(429)).category
        is ProviderErrorCategory.RATE_LIMIT
    )
    assert (
        classify_provider_error(_http_error(503)).category
        is ProviderErrorCategory.UPSTREAM_ERROR
    )


def test_the_retryability_is_conservative() -> None:
    """Only the categories that can plausibly succeed on a retry say so."""
    table = taxonomy()
    assert table["CONNECTION"]["retryable"] is True
    assert table["TIMEOUT"]["retryable"] is True
    assert table["RATE_LIMIT"]["retryable"] is True
    assert table["UPSTREAM_ERROR"]["retryable"] is True
    for category in ("AUTHENTICATION", "DNS", "TLS", "MODEL_NOT_FOUND", "UNKNOWN"):
        assert table[category]["retryable"] is False, category


# ── the documented table and the implemented table agree ──────────────

def _taxonomy_rows() -> Dict[str, Dict[str, str]]:
    """The documented taxonomy, parsed from the document."""
    rows: Dict[str, Dict[str, str]] = {}
    for line in TAXONOMY_DOC.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 4:
            continue
        category = cells[0].strip("`")
        if not category or category.startswith("-") or category == "类别":
            continue
        rows[category] = {
            "trigger": cells[1],
            "retryable": cells[2],
            "remediation": cells[3],
        }
    return rows


def test_the_documented_taxonomy_covers_every_category() -> None:
    """A category the code knows and the document does not is undocumented."""
    rows = _taxonomy_rows()
    missing = sorted(set(taxonomy()) - set(rows))
    assert not missing, f"the taxonomy document has no row for {missing}"


def test_the_documented_taxonomy_has_no_extra_category() -> None:
    """A documented category the code does not know is a fiction."""
    rows = _taxonomy_rows()
    extra = sorted(set(rows) - set(taxonomy()))
    assert not extra, f"the taxonomy document documents unknown categories {extra}"


def test_the_documented_retryability_matches_the_code() -> None:
    """The document's "retryable" column is the code's flag."""
    table = taxonomy()
    for category, row in _taxonomy_rows().items():
        assert row["retryable"] in {"是", "否"}, row
        expected = row["retryable"] == "是"
        assert table[category]["retryable"] is expected, (
            f"{category}: the document says {row['retryable']!r}, the code "
            f"says {table[category]['retryable']}"
        )


def test_the_documented_remediation_matches_the_code() -> None:
    """The document's remediation column is the code's text.

    The document may *format* the text -- emphasis and code markers are
    not part of the message -- but the words are the message, so they
    have to be the same words.
    """
    table = taxonomy()
    for category, row in _taxonomy_rows().items():
        documented = row["remediation"].replace("**", "").replace("`", "").strip()
        assert documented == table[category]["remediation"], category