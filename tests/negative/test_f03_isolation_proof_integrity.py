"""F03: unsigned or modified isolation proofs are refused when a key is configured.

The proof is bound to its issuer with HMAC-SHA256 over the canonical
binding. The key comes from a 0600 file or the environment and is held
by the issuer/verifier, never by the caller.
"""

from __future__ import annotations

import base64
from dataclasses import replace
import pytest

from memassure.core.contracts.isolation import (
    ISOLATION_PROOF_KEY,
    IsolationBoundary,
    IsolationProof,
    IsolationProofIssuer,
    ResourceKind,
    load_isolation_proof_key,
)
from memassure.core.contracts.isolation import (
    PROOF_KEY_FILE_ENV,
    PROOF_KEY_ENV,
)
from test_isolation_guard_forgery import (
    _TARGET,
    _CountingProvider,
    _granted_executor,
    _run,
)

KEY = b"0" * 32
OTHER_KEY = b"1" * 32


@pytest.fixture()
def proof_key(monkeypatch):
    """Configure a 32-byte proof key and clear the loader cache."""
    monkeypatch.setenv(PROOF_KEY_ENV, base64.b64encode(KEY).decode("ascii"))
    load_isolation_proof_key.cache_clear()
    yield KEY
    load_isolation_proof_key.cache_clear()


def _valid_proof() -> IsolationProof:
    return IsolationProof.proven(
        provider_id="fake",
        resource_id=_TARGET,
        boundary=IsolationBoundary.DEDICATED_TEST_BANK,
        resource_kind=ResourceKind.BANK,
        detail="the provider reports a dedicated test bank",
        metadata={"purpose": "test", "tags": ["test"]},
    )


def test_unsigned_refused_when_a_key_is_configured(tmp_path, proof_key) -> None:
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: _valid_proof()},
    )

    assert outcome.refused is True, (
        "an unsigned isolation proof was accepted while a key is configured"
    )
    assert provider.write_calls == 0


def test_signed_accepted(tmp_path, proof_key) -> None:
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()
    signed = IsolationProofIssuer(proof_key).issue(_valid_proof())

    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: signed},
    )

    assert outcome.refused is False, outcome.error
    assert provider.write_calls == 1


def test_tampered_signed_refused(tmp_path, proof_key) -> None:
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()
    signed = IsolationProofIssuer(proof_key).issue(_valid_proof())
    tampered = replace(signed, resource_id="some-other-bank")

    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: tampered},
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


def test_wrong_key_refused(tmp_path, proof_key) -> None:
    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()
    signed = IsolationProofIssuer(OTHER_KEY).issue(_valid_proof())

    # The proof is signed with OTHER_KEY while the verifier is
    # configured with proof_key: the MAC must not match.
    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: signed},
    )

    assert outcome.refused is True
    assert provider.write_calls == 0


def test_key_file_0600_accepted(tmp_path, proof_key, monkeypatch) -> None:
    key_file = tmp_path / "isolation-proof.key"
    key_file.write_text(base64.b64encode(KEY).decode("ascii"))
    key_file.chmod(0o600)
    monkeypatch.setenv(PROOF_KEY_FILE_ENV, str(key_file))
    monkeypatch.delenv(PROOF_KEY_ENV, raising=False)
    load_isolation_proof_key.cache_clear()

    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()
    signed = IsolationProofIssuer(KEY).issue(_valid_proof())

    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: signed},
    )

    assert outcome.refused is False, outcome.error
    assert provider.write_calls == 1


def test_unsigned_refused_from_file_key(tmp_path, proof_key, monkeypatch) -> None:
    key_file = tmp_path / "isolation-proof.key"
    key_file.write_text(base64.b64encode(KEY).decode("ascii"))
    key_file.chmod(0o600)
    monkeypatch.setenv(PROOF_KEY_FILE_ENV, str(key_file))
    monkeypatch.delenv(PROOF_KEY_ENV, raising=False)
    load_isolation_proof_key.cache_clear()

    executor, grant_id, operation_id = _granted_executor(tmp_path)
    provider = _CountingProvider()

    outcome = _run(
        executor,
        provider,
        grant_id,
        operation_id,
        {ISOLATION_PROOF_KEY: _valid_proof()},
    )

    assert outcome.refused is True
    assert provider.write_calls == 0
