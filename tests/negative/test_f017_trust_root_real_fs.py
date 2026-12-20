"""Real-filesystem tests for the REV-010-F017 production trust-root validator.

The existing F017 tests monkeypatch ``os.geteuid`` and ``os.access`` to
manufacture the ownership and writability conditions. These tests aim to
exercise the validator against the real filesystem instead.

Two of the three cases are fully mock-free: the allow path uses the real
root-owned ``/etc/hostname`` with a real ``stat``, and the ownership deny
uses a real self-owned file with a real ``stat``.

The writability case is the one exception: without root we cannot create
a file owned by another UID inside a writable directory, so the service
identity (the only dimension that cannot be produced without privileged
access) is shifted by a constant for that single case. That substitution
is labeled here and in the test; the W_OK decision itself is real
``os.access`` on a real, writable path. This does not claim mock-free
coverage for the identity dimension.
"""

from __future__ import annotations

import os
import pathlib
import tempfile

import pytest

from memassure.core.execution.deployment_mode import (
    DeploymentConfigError,
    _validate_production_trust_root,
)


def _write_secret(path: pathlib.Path) -> None:
    path.write_text("{}", encoding="utf-8")
    path.chmod(0o600)


def test_root_owned_non_writable_file_is_accepted():
    """A host-owned file outside the write boundary is a valid trust root.

    Real ``/etc/hostname``: owned by root (uid 0), mode 0644, and /etc is
    not writable by the runner user. Nothing is mocked.
    """
    candidate = pathlib.Path("/etc/hostname")
    if not candidate.exists():
        pytest.skip("/etc/hostname not present")
    stat = candidate.stat()
    if stat.st_uid == os.geteuid():
        pytest.skip("running as root: the ownership boundary is not exercised")
    if os.access(candidate, os.W_OK):
        pytest.skip("/etc/hostname is writable by this user")
    _validate_production_trust_root(candidate, stat)  # must not raise


def test_self_owned_file_is_refused():
    """A file the service user owns can rewrite itself, so it is refused."""
    with tempfile.TemporaryDirectory() as tmp:
        candidate = pathlib.Path(tmp) / "deployment.json"
        _write_secret(candidate)
        with pytest.raises(DeploymentConfigError) as excinfo:
            _validate_production_trust_root(candidate, candidate.stat())
    assert "owned by a different host principal" in str(excinfo.value)


def test_writable_trust_root_is_refused():
    """A file writable by the service user is refused even if not self-owned.

    The service identity is shifted by a constant so the ownership branch
    passes; the refusal must then come from the real ``os.access`` W_OK
    check on a real, writable path.
    """
    with tempfile.TemporaryDirectory() as tmp:
        candidate = pathlib.Path(tmp) / "deployment.json"
        _write_secret(candidate)
        real_euid = os.geteuid
        os.geteuid = lambda: real_euid() + 1  # isolate the writability branch
        try:
            with pytest.raises(DeploymentConfigError) as excinfo:
                _validate_production_trust_root(candidate, candidate.stat())
        finally:
            os.geteuid = real_euid
    assert "writable by the service user" in str(excinfo.value)
