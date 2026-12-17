"""F08: authorization lifecycle events reach the audit trail on the
default CLI and SDK composition paths."""

from __future__ import annotations

import memassure.apps.cli.composition as composition
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from memassure.core.contracts.event_store import JsonlEventStore
from memassure.sdk import MemAssure


def _client() -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_id="client:cli",
        display_name="client:cli",
        roles=(PrincipalRole.REQUESTER,),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-17T00:00:00Z"
        ),
    )


def test_default_cli_composition_writes_authorization_events(
    tmp_path, monkeypatch
) -> None:
    """The default CLI path must not build the service without an event
    source (REV-007-F08)."""
    events = JsonlEventStore(tmp_path / "events.jsonl")
    monkeypatch.setattr(composition, "build_event_store", lambda: events)

    service = composition.build_authorization_service(store_path=tmp_path / "auth.json")

    assert service._events is events
    # Test-only: the trusted identity source for this process is the CLI
    # client; the request itself cannot supply a requester (REV-007-F13).
    service._identity_resolver = lambda: _client()

    request = service.request(
        operation_id="op_f08",
        operation_type="memory.write",
        target_id="bank-test",
        allowed_scope=["memory.write"],
        plan={"operation": "memory.write"},
    )

    names = [event["event"] for event in events.read()]
    assert "authorization_requested" in names
    assert any(
        event["event"] == "authorization_requested"
        and event.get("payload", {}).get("request_id") == request.request_id
        for event in events.read()
    )


def test_sdk_shares_the_event_store_with_authorization() -> None:
    client = MemAssure()

    assert client.authorization._events is client.events
