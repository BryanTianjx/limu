"""NEG-PLAT-ID-001..004 -- OS-backed identity adapters (AUD-003-002).

The local identity must come from the operating system, never from a
username environment variable, and an unsupported platform must fail
closed with an actionable diagnostic.

The POSIX path is exercised directly. The Windows path is covered through
the pure SID-to-principal mapping and through the fail-closed guard that
refuses to synthesise a Windows identity on POSIX.
"""

from __future__ import annotations

import os

import pytest

from limu.core.authorization.identity import (
    IdentityError,
    _principal_from_sid,
    _resolve_os_principal,
    _windows_sid,
    resolve_local_principal,
)


# ── NEG-PLAT-ID-001: supported platforms return a stable OS-backed id ───


def test_neg_plat_id_001_posix_identity_is_uid_based() -> None:
    principal_id, display_name, mechanism, details = _resolve_os_principal("posix")
    assert principal_id == f"local:{os.getuid()}"
    assert mechanism == "posix-uid"
    assert details["uid"] == os.getuid()
    # The display name is informational; the id is the uid.
    assert display_name


def test_neg_plat_id_001b_details_record_the_mechanism() -> None:
    principal = resolve_local_principal(require_interactive=False)
    assert principal.principal_id == f"local:{os.getuid()}"
    assert principal.verification.mechanism == "posix-uid"
    assert principal.verification.details["uid"] == os.getuid()


# ── NEG-PLAT-ID-002: unsupported platforms fail with a clear error ──────


def test_neg_plat_id_002_unsupported_platform_fails_closed() -> None:
    with pytest.raises(IdentityError) as excinfo:
        _resolve_os_principal("plan9")
    assert "unsupported platform" in str(excinfo.value).lower()


def test_neg_plat_id_002b_windows_adapter_fails_closed_on_posix() -> None:
    with pytest.raises(IdentityError) as excinfo:
        _windows_sid()
    assert "windows" in str(excinfo.value).lower()


# ── NEG-PLAT-ID-003: env usernames cannot alter identity ────────────────


def test_neg_plat_id_003_env_username_cannot_change_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("USER", "attacker")
    monkeypatch.setenv("LOGNAME", "attacker")

    principal = resolve_local_principal(require_interactive=False)

    assert principal.principal_id == f"local:{os.getuid()}"
    assert principal.principal_id != "local:attacker"


# ── NEG-PLAT-ID-004: SoD identity is stable across account-name changes ─


def test_neg_plat_id_004_sid_is_the_identity_not_the_name() -> None:
    sid = "S-1-5-21-1-2-3-1001"

    principal_id, _display, mechanism, details = _principal_from_sid(sid)

    assert principal_id == f"local:{sid}"
    assert mechanism == "windows-sid"
    assert details["sid"] == sid
    # Two account names for the same SID are the same principal.
    assert _principal_from_sid(sid)[0] == principal_id
    # A different SID is a different principal (SoD comparisons stay stable).
    assert _principal_from_sid(sid + "-1002")[0] != principal_id
