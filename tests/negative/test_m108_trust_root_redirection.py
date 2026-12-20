"""M1-08 -- the environment may not replace the deployment trust root.

REV-009-F002 moved the deployment mode from the process environment to
a protected configuration file, and the intent was that *the environment
could only raise the level, never lower it*::

    MEMASSURE_DEPLOYMENT_MODE=basic     # ignored: the root says production
    MEMASSURE_DEPLOYMENT_MODE=production  # honoured: stricter

``MEMASSURE_DEPLOYMENT_MODE`` does behave that way. But the sibling
variable ``MEMASSURE_DEPLOYMENT_CONFIG``, which names *where* the trust
root lives, did not: it **replaced** the trust root. A process that
could set it pointed it at another 0600 file declaring ``basic``, and
the resolved mode became ``basic`` even though the real trust root
declared ``production``.

The environment did not lower the level -- it swapped in a weaker
claimant. That is the same failure the F002 fix was meant to close, one
variable further along.

M1-08 closes it: the environment variable is a **fallback only**. It is
consulted when the default trust root does not exist, and then the
source is ``environment`` so the audit shows that no trusted root was in
force. When the default trust root *does* exist, the variable is
ignored -- and the attempt is recorded in the detail.

The tests follow the usual three-part shape: the malicious case, an
equivalent-but-different encoding of it, and the legitimate case that
must keep working. A fix that refuses everything is not a fix.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from memassure.core.execution.deployment_mode import (
    DEFAULT_DEPLOYMENT_CONFIG,
    DeploymentConfigError,
    DeploymentModeSource,
    resolve_deployment_mode,
)


def _write_config(path: Path, mode: str) -> None:
    """Write a trust root the way a deployment would: 0600."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(mode, encoding="utf-8")
    os.chmod(path, 0o600)


def _write_json_config(path: Path, mode: str) -> None:
    """The same trust root in the JSON form the parser also accepts."""
    _write_config(path, json.dumps({"deployment_mode": mode}))


@pytest.fixture(autouse=True)
def _host_owned_trust_root(monkeypatch):
    """Make a written trust root look like a host-provisioned one.

    REV-010-F017 requires a *production* trust root to be owned by a
    principal other than the service user and to sit outside that
    user's write boundary. A file this test writes is owned by the
    test user, so the boundary check would refuse it before the
    redirection rules under test ever ran.

    The trust root's *identity* is what these tests are about, not
    who owns the file on disk, so the ownership and the write
    boundary are simulated here: a distinct effective UID and no
    writable path for it. The refusal rules themselves are covered
    by the F017 tests in ``test_rev009_r1_execution_contract.py``.
    """
    from memassure.core.execution import deployment_mode as deployment_module

    real_uid = os.geteuid()
    monkeypatch.setattr(
        deployment_module.os, "geteuid", lambda: real_uid + 1000
    )
    monkeypatch.setattr(
        deployment_module.os, "access", lambda *_args: False
    )


# ═══════════════════════════════════════════════════════════════════════
# The malicious case: the environment redirects the trust root
# ═══════════════════════════════════════════════════════════════════════


def test_m108_the_environment_cannot_redirect_a_production_trust_root(
    tmp_path, monkeypatch
):
    """M1-08: the exact attack -- point the root elsewhere to downgrade it.

    The real trust root says ``production``. The environment points at a
    different 0600 file that says ``basic``. The resolved mode must stay
    ``production``.
    """
    real_root = tmp_path / "real" / "deployment.json"
    _write_config(real_root, "production")

    fake_root = tmp_path / "fake" / "deployment.json"
    _write_config(fake_root, "basic")

    monkeypatch.setenv("MEMASSURE_DEPLOYMENT_CONFIG", str(fake_root))
    monkeypatch.setattr(
        "memassure.core.execution.deployment_mode.DEFAULT_DEPLOYMENT_CONFIG",
        real_root,
    )

    resolved = resolve_deployment_mode()

    assert resolved.mode.value == "production", (
        "the environment must not be able to replace the trust root and "
        f"downgrade the deployment; got {resolved.mode.value!r}"
    )
    assert resolved.source is DeploymentModeSource.TRUSTED_CONFIG


def test_m108_the_redirection_attempt_is_visible_in_the_audit(
    tmp_path, monkeypatch
):
    """The attempt must be visible, not silently dropped.

    A downgrade that leaves no trace is a downgrade that will be
    investigated never.
    """
    real_root = tmp_path / "real" / "deployment.json"
    _write_config(real_root, "production")

    fake_root = tmp_path / "fake" / "deployment.json"
    _write_config(fake_root, "basic")

    monkeypatch.setenv("MEMASSURE_DEPLOYMENT_CONFIG", str(fake_root))
    monkeypatch.setattr(
        "memassure.core.execution.deployment_mode.DEFAULT_DEPLOYMENT_CONFIG",
        real_root,
    )

    resolved = resolve_deployment_mode()

    assert "MEMASSURE_DEPLOYMENT_CONFIG" in resolved.detail
    assert "ignored" in resolved.detail
    assert str(fake_root) in resolved.detail


def test_m108_the_redirection_is_refused_even_when_the_fake_is_stricter(
    tmp_path, monkeypatch
):
    """The environment may not replace the root in *either* direction.

    It would be no better to let the environment install a
    ``production`` root over a ``basic`` one: the point of a trust root
    is that *one* party decides, not that the environment gets a vote
    in either direction.
    """
    real_root = tmp_path / "real" / "deployment.json"
    _write_config(real_root, "basic")

    fake_root = tmp_path / "fake" / "deployment.json"
    _write_config(fake_root, "production")

    monkeypatch.setenv("MEMASSURE_DEPLOYMENT_CONFIG", str(fake_root))
    monkeypatch.setattr(
        "memassure.core.execution.deployment_mode.DEFAULT_DEPLOYMENT_CONFIG",
        real_root,
    )

    resolved = resolve_deployment_mode()

    assert resolved.mode.value == "basic", (
        "the environment must not replace the trust root in either "
        f"direction; got {resolved.mode.value!r}"
    )
    assert resolved.source is DeploymentModeSource.TRUSTED_CONFIG


# ═══════════════════════════════════════════════════════════════════════
# The equivalent-but-different encoding
# ═══════════════════════════════════════════════════════════════════════


def test_m108_the_redirection_is_refused_for_the_json_form_too(
    tmp_path, monkeypatch
):
    """The trust root has two accepted encodings; both are protected.

    The parser accepts a bare mode or a JSON object. A redirection
    attempt must be refused whichever form the *real* root uses -- and
    whichever form the *fake* one uses.
    """
    real_root = tmp_path / "real" / "deployment.json"
    _write_json_config(real_root, "production")

    fake_root = tmp_path / "fake" / "deployment.json"
    _write_json_config(fake_root, "basic")

    monkeypatch.setenv("MEMASSURE_DEPLOYMENT_CONFIG", str(fake_root))
    monkeypatch.setattr(
        "memassure.core.execution.deployment_mode.DEFAULT_DEPLOYMENT_CONFIG",
        real_root,
    )

    resolved = resolve_deployment_mode()

    assert resolved.mode.value == "production"
    assert resolved.source is DeploymentModeSource.TRUSTED_CONFIG


def test_m108_an_explicit_config_path_wins_over_the_environment(
    tmp_path, monkeypatch
):
    """An explicit path is how a deployment declares a non-default root.

    The environment must not interfere with it either.
    """
    explicit = tmp_path / "explicit.json"
    _write_config(explicit, "production")

    fake_root = tmp_path / "fake.json"
    _write_config(fake_root, "basic")
    monkeypatch.setenv("MEMASSURE_DEPLOYMENT_CONFIG", str(fake_root))

    resolved = resolve_deployment_mode(config_path=explicit, environ={})

    assert resolved.mode.value == "production"
    assert resolved.source is DeploymentModeSource.TRUSTED_CONFIG


# ═══════════════════════════════════════════════════════════════════════
# The legitimate cases that must keep working
# ═══════════════════════════════════════════════════════════════════════


def test_m108_the_default_trust_root_still_decides(tmp_path, monkeypatch):
    """The normal case: the default root declares the mode."""
    real_root = tmp_path / "deployment.json"
    _write_config(real_root, "production")

    monkeypatch.delenv("MEMASSURE_DEPLOYMENT_CONFIG", raising=False)
    monkeypatch.setattr(
        "memassure.core.execution.deployment_mode.DEFAULT_DEPLOYMENT_CONFIG",
        real_root,
    )

    resolved = resolve_deployment_mode()

    assert resolved.mode.value == "production"
    assert resolved.source is DeploymentModeSource.TRUSTED_CONFIG


def test_m108_the_environment_may_still_raise_the_level(tmp_path, monkeypatch):
    """``MEMASSURE_DEPLOYMENT_MODE=production`` still works.

    M1-08 removes the *redirection* path; it must not remove the
    *raising* path, which is not an attack -- it makes the deployment
    stricter.
    """
    monkeypatch.delenv("MEMASSURE_DEPLOYMENT_CONFIG", raising=False)
    monkeypatch.setattr(
        "memassure.core.execution.deployment_mode.DEFAULT_DEPLOYMENT_CONFIG",
        tmp_path / "absent.json",
    )

    resolved = resolve_deployment_mode(
        environ={"MEMASSURE_DEPLOYMENT_MODE": "production"}
    )

    assert resolved.mode.value == "production"
    assert resolved.source is DeploymentModeSource.ENVIRONMENT


def test_m108_the_environment_fallback_is_still_honoured_without_a_root(
    tmp_path, monkeypatch
):
    """With no trust root at all, the environment may name a fallback.

    The point of the fallback is that a deployment without the default
    root can still declare itself -- and the source says ``environment``,
    so the audit shows that no trusted root was in force.
    """
    fallback = tmp_path / "fallback.json"
    _write_config(fallback, "production")

    monkeypatch.setenv("MEMASSURE_DEPLOYMENT_CONFIG", str(fallback))
    monkeypatch.setattr(
        "memassure.core.execution.deployment_mode.DEFAULT_DEPLOYMENT_CONFIG",
        tmp_path / "absent.json",
    )

    resolved = resolve_deployment_mode()

    assert resolved.mode.value == "production"
    assert resolved.source is DeploymentModeSource.ENVIRONMENT, (
        "a fallback named by the environment is not a trusted root; the "
        "audit must say so"
    )
    assert "fallback" in resolved.detail


def test_m108_the_default_path_is_unchanged(tmp_path, monkeypatch):
    """The default trust root keeps its location and its permissions.

    M1-08 changes *who may choose* the path, not where it lives.
    REV-010-F017 moves it to the host-owned ``/etc/memassure`` so that
    the service user can read it but never write it.
    """
    assert DEFAULT_DEPLOYMENT_CONFIG == Path("/etc/memassure/deployment.json")

    monkeypatch.setattr(
        "memassure.core.execution.deployment_mode.DEFAULT_DEPLOYMENT_CONFIG",
        tmp_path / "absent.json",
    )
    resolved = resolve_deployment_mode(environ={})
    assert resolved.mode.value == "basic"
    assert resolved.source is DeploymentModeSource.DEFAULT


def test_m108_an_unusable_trust_root_still_fails_loudly(tmp_path, monkeypatch):
    """A broken trust root must not fall back to a weaker mode."""
    real_root = tmp_path / "deployment.json"
    _write_config(real_root, "not-a-mode")

    monkeypatch.setenv("MEMASSURE_DEPLOYMENT_CONFIG", str(tmp_path / "other.json"))
    monkeypatch.setattr(
        "memassure.core.execution.deployment_mode.DEFAULT_DEPLOYMENT_CONFIG",
        real_root,
    )

    try:
        resolve_deployment_mode()
    except DeploymentConfigError:
        return
    raise AssertionError("an unusable trust root must raise, not fall back")
