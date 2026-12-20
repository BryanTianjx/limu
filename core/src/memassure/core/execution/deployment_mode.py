"""The deployment trust root -- where the deployment mode really comes from.

REV-009-F002: the deployment mode was read from
``os.environ.get("MEMASSURE_DEPLOYMENT_MODE", "basic")`` in three
places (the Executor, the CLI composition root and the SDK composition
root). The REV-008-R2.1 work had already made the three *agree* with
each other, which fixed the inconsistency -- but it did not make the
source *trustworthy*.

The environment is not a trust root. Every descendant process inherits
it, every wrapper script can set it, and an agent that can launch a
CLI subprocess can set it too. So an attacker who can influence the
environment of a production CLI invocation could set::

    MEMASSURE_DEPLOYMENT_MODE=basic

and the process would come up in the *weaker* mode: unsigned isolation
proofs tolerated, a BASIC guard pipeline accepted, no audit trail
required for a write.

This module separates two things that were conflated:

* **the trusted configuration root** -- a file whose permissions say
  who may set the deployment level, defaulting to a host-owned file
  under /etc/memassure that is not writable by the service UID;
* **the process environment** -- a *hint*, used only when no trusted
  root exists, and never allowed to *lower* a level the trusted root
  established.

The rules:

1. The trusted root wins. When it says ``production``, the process is
   in production mode whatever the environment says.
2. The environment can only *raise* the level, never lower it. An
   environment that says ``production`` is honoured (it makes the
   process stricter); an environment that says ``basic`` cannot weaken
   a trusted root that says ``production``.
3. When neither is configured, the deployment is ``basic`` -- the
   restrictive default for a project that has not declared itself
   production.
4. The resolved level and its *source* are recorded, so the audit says
   where the level came from and a downgrade attempt is visible.

M1-08 added a rule about a *second* environment variable. The first
fix made the level come from a file, but it also let the environment
say *where that file is*::

    MEMASSURE_DEPLOYMENT_CONFIG=/somewhere/else/deployment.json

and that variable **replaced** the trust root. A process that could set
it pointed it at another 0600 file declaring ``basic``, and the
resolved mode became ``basic`` even though the real trust root said
``production``. The environment did not lower the level -- it swapped
in a weaker claimant, which has the same effect.

So the variable is now a **fallback**: it is consulted only when the
default trust root does not exist, and then the source is recorded as
``environment`` -- the audit shows that no trusted root was in force.
When the default trust root *does* exist, the variable is ignored and
the attempt is recorded in the detail. A fallback cannot replace a
trust root that is already there.

The mode is resolved **once**, at composition time, and passed into
the Executor and the guard pipeline explicitly. A caller cannot change
it later, and a caller cannot supply it as an argument to ``run()``.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Mapping, Optional

from memassure.core.contracts.isolation import DeploymentMode

#: The environment variable that carries the deployment mode.
#:
#: REV-009-F002: this is a *hint*, not a trust root. It can raise the
#: level but never lower it -- see :func:`resolve_deployment_mode`.
DEPLOYMENT_MODE_ENV = "MEMASSURE_DEPLOYMENT_MODE"

#: The environment variable that points at the trusted configuration root.
#:
#: M1-08: this variable may **not** replace the trust root. Before
#: M1-08 it did, and that was a downgrade path: a process that could
#: set this variable pointed it at another 0600 file declaring
#: ``basic``, and the resolved mode became ``basic`` even though the
#: real trust root declared ``production``. The environment did not
#: lower the level -- it swapped in a weaker claimant.
#:
#: It is now a **fallback only**: it is consulted *only* when the
#: default trust root does not exist. When the default exists, it is
#: ignored and the attempt is recorded in the audit detail.
DEPLOYMENT_CONFIG_ENV = "MEMASSURE_DEPLOYMENT_CONFIG"

#: Where the trusted configuration root lives by default.
#:
#: Production trust root: provisioned by the host administrator and
#: readable, but not writable, by the unprivileged MemAssure service user.
DEFAULT_DEPLOYMENT_CONFIG = Path("/etc/memassure/deployment.json")


class DeploymentModeSource(str, Enum):
    """Where a resolved deployment mode came from.

    Recorded in the audit so a downgrade attempt is visible: an
    environment that tried to weaken a trusted root shows up as
    ``ENVIRONMENT`` with the trusted level still in force.
    """

    TRUSTED_CONFIG = "trusted_config"
    """The protected configuration root decided."""

    ENVIRONMENT = "environment"
    """The process environment decided (no trusted root was configured)."""

    DEFAULT = "default"
    """Neither was configured; the restrictive default applies."""


@dataclass(frozen=True)
class ResolvedDeploymentMode:
    """A deployment mode and where it came from."""

    mode: DeploymentMode
    source: DeploymentModeSource
    detail: str = ""

    @property
    def is_production(self) -> bool:
        """Whether this is a production deployment."""
        return self.mode is DeploymentMode.PRODUCTION

    def to_dict(self) -> dict:
        """JSON-friendly representation."""
        return {
            "mode": self.mode.value,
            "source": self.source.value,
            "detail": self.detail,
        }


def _environment_config_path(environ: Mapping[str, str]) -> Optional[Path]:
    """The fallback trust root named by the environment, if any.

    M1-08: this is a *fallback*, never a replacement. It is consulted
    only when the default trust root does not exist; see
    :func:`resolve_deployment_mode`.
    """
    override = str(environ.get(DEPLOYMENT_CONFIG_ENV, "")).strip()
    return Path(override) if override else None


def _config_path() -> Path:
    """Where the trusted configuration root is by default.

    M1-08: the environment no longer participates in choosing this
    path. The default trust root is a fixed location; a deployment that
    needs it elsewhere passes ``config_path`` explicitly.
    """
    return DEFAULT_DEPLOYMENT_CONFIG


def _read_trusted_config(path: Path) -> Optional[DeploymentMode]:
    """The deployment mode the trusted configuration root declares.

    Returns ``None`` when the file does not exist. A file that exists
    but cannot be read, or that declares an unknown mode, is an error:
    it is refused rather than silently ignored, because a deployment
    that cannot read its own trust root must not fall back to the
    weaker level.

    Raises:
        DeploymentConfigError: the file exists but is unusable.
    """
    if not path.exists():
        return None
    if path.is_symlink():
        raise DeploymentConfigError(
            f"the deployment configuration at {path} must not be a symlink"
        )
    try:
        st = path.stat()
    except OSError as exc:
        raise DeploymentConfigError(
            f"the deployment configuration at {path} cannot be inspected: {exc}"
        ) from exc
    mode = st.st_mode
    if mode & (stat.S_IWGRP | stat.S_IXGRP | stat.S_IRWXO):
        raise DeploymentConfigError(
            f"the deployment configuration at {path} has unsafe "
            "group/world permissions; use root-owned 0640 with a "
            "dedicated read-only service group"
        )
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DeploymentConfigError(
            f"the deployment configuration at {path} cannot be read: {exc}"
        ) from exc
    value = raw.strip()
    if not value:
        raise DeploymentConfigError(
            f"the deployment configuration at {path} is empty; it must "
            f"declare a deployment mode"
        )
    # Accept both a bare mode and a small JSON object.
    candidate = value
    if value.startswith("{"):
        import json

        try:
            document = json.loads(value)
        except ValueError as exc:
            raise DeploymentConfigError(
                f"the deployment configuration at {path} is not valid JSON: {exc}"
            ) from exc
        if not isinstance(document, dict):
            raise DeploymentConfigError(
                f"the deployment configuration at {path} must be a JSON object"
            )
        candidate = str(document.get("deployment_mode", "")).strip()
    try:
        resolved_mode = DeploymentMode(candidate)
    except ValueError as exc:
        raise DeploymentConfigError(
            f"the deployment configuration at {path} declares an unknown "
            f"deployment mode {candidate!r}; expected 'basic' or 'production'"
        ) from exc
    if resolved_mode is DeploymentMode.PRODUCTION:
        _validate_production_trust_root(path, st)
    return resolved_mode


def _validate_production_trust_root(path: Path, st: os.stat_result) -> None:
    """Require a host-owned trust root outside the service user's write boundary.

    A 0600 file owned by the same UID as the Agent is not a trust root:
    the Agent can rewrite it. Production configuration must be owned by
    another principal and neither the file nor any parent directory may
    be writable by the effective service user.
    """
    get_euid = getattr(os, "geteuid", None)
    if get_euid is None:
        raise DeploymentConfigError(
            "production trust-root isolation requires a POSIX service identity"
        )
    if st.st_uid == get_euid():
        raise DeploymentConfigError(
            f"production trust root {path} must be owned by a different "
            "host principal than the MemAssure service user (REV-010-F017)"
        )
    resolved_path = path.resolve(strict=True)
    if os.access(resolved_path, os.W_OK):
        raise DeploymentConfigError(
            f"production trust root {path} is writable by the service user "
            "(REV-010-F017)"
        )
    for directory in (resolved_path.parent, *resolved_path.parent.parents):
        if os.access(directory, os.W_OK):
            raise DeploymentConfigError(
                f"production trust-root directory {directory} is writable "
                "by the service user (REV-010-F017)"
            )


def resolve_deployment_mode(
    *,
    config_path: Optional[Path] = None,
    environ: Optional[dict] = None,
) -> ResolvedDeploymentMode:
    """Resolve the deployment mode and its source.

    The rules, in order:

    1. An explicitly supplied ``config_path`` is the trust root.
    2. Otherwise the default trust root is
       :data:`DEFAULT_DEPLOYMENT_CONFIG`. It decides, and the
       environment cannot override it.
    3. The environment variable
       :data:`DEPLOYMENT_CONFIG_ENV` is a **fallback only**: it is
       consulted *only* when the default trust root does not exist.
       When the default exists, the variable is ignored and the
       attempt is recorded in the audit detail.
    4. With no trust root at all, the environment may still *raise*
       the level above the restrictive default -- but never lower it.
    5. With neither, the level is ``basic``.

    M1-08: rule 3 is the fix for the trust-root redirection. Before
    it, :data:`DEPLOYMENT_CONFIG_ENV` *replaced* the trust root, so a
    process that could set it pointed it at another 0600 file
    declaring ``basic`` and the resolved mode became ``basic`` even
    though the real trust root declared ``production``. The
    environment did not lower the level -- it swapped in a weaker
    claimant. A fallback cannot do that: with the default trust root
    present, the environment no longer names anything.

    Args:
        config_path: where the trusted configuration root is. Defaults
            to :data:`DEFAULT_DEPLOYMENT_CONFIG`. An explicit path is
            the way a deployment with a non-default location declares
            its trust root -- the environment is not.
        environ: the environment to read. Defaults to ``os.environ``.

    Returns:
        The resolved mode and where it came from.

    Raises:
        DeploymentConfigError: the trusted configuration root exists but
            cannot be used. The deployment must not silently continue
            at a weaker level than it was configured for.
    """
    env = os.environ if environ is None else environ
    explicit = config_path is not None
    path = config_path if config_path is not None else _config_path()

    trusted = _read_trusted_config(path)
    if trusted is not None:
        env_hint = str(env.get(DEPLOYMENT_MODE_ENV, "")).strip().lower()
        detail = (
            f"the deployment mode is {trusted.value!r}, declared by the "
            f"trusted configuration at {path}"
        )
        if env_hint and env_hint != trusted.value:
            detail += (
                f"; the environment suggested {env_hint!r} and was ignored "
                "(a trusted configuration cannot be lowered by the "
                "environment, REV-009-F002)"
            )
        # M1-08: an environment that points elsewhere is a redirection
        # attempt. The trust root already decided, so the pointer is
        # ignored -- and the attempt is visible in the audit.
        redirected = _environment_config_path(env)
        if not explicit and redirected is not None and redirected != path:
            detail += (
                f"; {DEPLOYMENT_CONFIG_ENV} pointed at {redirected} and was "
                "ignored (the environment may not replace the trust root, "
                "M1-08)"
            )
        return ResolvedDeploymentMode(
            mode=trusted,
            source=DeploymentModeSource.TRUSTED_CONFIG,
            detail=detail,
        )

    # No trust root at the default location. The environment may name a
    # fallback, but it is a fallback: the source says so, so the audit
    # shows that no trusted root was in force.
    if not explicit:
        fallback = _environment_config_path(env)
        if fallback is not None:
            fallback_mode = _read_trusted_config(fallback)
            if fallback_mode is not None:
                return ResolvedDeploymentMode(
                    mode=fallback_mode,
                    source=DeploymentModeSource.ENVIRONMENT,
                    detail=(
                        f"declared by {DEPLOYMENT_CONFIG_ENV} at {fallback}; "
                        f"no trusted configuration was found at {path}, so the "
                        "environment named a fallback (M1-08: a fallback is "
                        "not a trust root)"
                    ),
                )

    env_hint = str(env.get(DEPLOYMENT_MODE_ENV, "")).strip().lower()
    if env_hint:
        try:
            mode = DeploymentMode(env_hint)
        except ValueError as exc:
            raise DeploymentConfigError(
                f"{DEPLOYMENT_MODE_ENV} declares an unknown deployment mode "
                f"{env_hint!r}; expected 'basic' or 'production'"
            ) from exc
        return ResolvedDeploymentMode(
            mode=mode,
            source=DeploymentModeSource.ENVIRONMENT,
            detail=(
                f"declared by {DEPLOYMENT_MODE_ENV}; no trusted configuration "
                f"was found at {path}, so the environment decided"
            ),
        )

    return ResolvedDeploymentMode(
        mode=DeploymentMode.BASIC,
        source=DeploymentModeSource.DEFAULT,
        detail=(
            f"no trusted configuration at {path} and no {DEPLOYMENT_MODE_ENV}; "
            "defaulting to the basic deployment mode"
        ),
    )


class DeploymentConfigError(RuntimeError):
    """The deployment configuration is unusable.

    Raised instead of falling back to a weaker level: a deployment
    that cannot read its own trust root must fail loudly (REV-009-F002).
    """


__all__ = [
    "DEPLOYMENT_CONFIG_ENV",
    "DEPLOYMENT_MODE_ENV",
    "DEFAULT_DEPLOYMENT_CONFIG",
    "DeploymentConfigError",
    "DeploymentModeSource",
    "ResolvedDeploymentMode",
    "resolve_deployment_mode",
]
