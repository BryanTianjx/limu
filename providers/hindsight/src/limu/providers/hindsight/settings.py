"""Deployment settings for the Hindsight provider adapter.

This is the provider-side replacement for the old ``hindsight_deploy.app``
module. It resolves:

* which Compose file and Compose project a mode uses,
* where the Hindsight API lives,
* which ``.env`` carries the LLM provider settings.

Two rules are inherited from the upstream toolkit and must not be lost:

* the Compose project name must match the ``name:`` inside the Compose
  file, or a second stack comes up with different volume names;
* the health probe must test the LLM provider the deployment *actually*
  uses, which means reading the same ``.env`` the Compose file reads --
  not a hard-coded default.

The paths are resolved relative to the installed distribution, so a
wheel install still finds its ``deploy/`` tree.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

from limu.core.contracts.store import atomic_write_text

#: The repository root, found by walking up from this file.
#:
#: The file lives at
#: ``providers/hindsight/src/limu/providers/hindsight/settings.py``,
#: so the repository root is six levels up.
REPO_ROOT = Path(__file__).resolve().parents[6]

#: The deployment tree root. Defaults to the repository's own ``deploy/``
#: tree, so a self-contained checkout works without configuration.
#:
#: A deployment that keeps its Compose files outside the repository -- for
#: example a private host directory holding the real ``.env`` -- points this
#: at that tree. The override is an *input*, not a trust root: it says where
#: the files are, and the deployment mode (the trust root) is resolved
#: separately in :mod:`limu.core.execution.deployment_mode`.
DEPLOY_ROOT = Path(os.environ.get("LIMU_DEPLOY_ROOT") or (REPO_ROOT / "deploy"))
COMPOSE_ROOT = DEPLOY_ROOT / "compose"

#: Optional override for wheel installations that keep ``deploy/`` outside
#: site-packages.
DEPLOY_DIR_ENV = "LIMU_DEPLOY_DIR"

#: Where a Hindsight deployment keeps its own state, when the caller does
#: not override it.
DEFAULT_HOME_DIR = Path.home() / ".hindsight"


@dataclass
class ProviderSettings:
    """Everything the provider adapter needs to find and reach a deployment."""

    mode: str = "basic"
    home_dir: Path = field(default_factory=lambda: DEFAULT_HOME_DIR)
    compose_command: str = "docker compose"
    api_url: str = "http://127.0.0.1:8888"
    timeout: int = 120
    env_file_mode: str = "0600"

    # ── derived paths ───────────────────────────────────────────────────
    @property
    def compose_dir(self) -> Path:
        """Directory holding the Compose files."""
        return self.home_dir / "compose"

    @property
    def data_dir(self) -> Path:
        """Provider data directory."""
        return self.home_dir / "data"

    @property
    def backup_dir(self) -> Path:
        """Where backups are written."""
        return self.home_dir / "backups"

    @property
    def state_dir(self) -> Path:
        """Where provider state is written."""
        return self.home_dir / "state"

    def apply_mode(self, mode: str) -> "ProviderSettings":
        """Switch to the *mode* deployment profile.

        The two profiles use different ports, so they can coexist on one
        machine. An explicit ``LIMU_API_URL`` or ``HINDSIGHT_API_URL``
        override takes precedence so an existing external/forwarded
        instance can be inspected without changing the compose defaults.
        """
        if mode not in {"basic", "production"}:
            raise ValueError(f"unknown deployment mode: {mode}")
        self.mode = mode
        override = (
            os.environ.get("LIMU_API_URL")
            or os.environ.get("HINDSIGHT_API_URL")
            or ""
        ).strip()
        if override:
            self.api_url = override
        elif mode == "production":
            self.api_url = "http://127.0.0.1:8889"
        else:
            self.api_url = "http://localhost:18888"
        return self

    def env_file(self) -> Path:
        """The ``.env`` that sits beside the Compose file."""
        return get_compose_file(self.mode).parent / ".env"


#: The process-wide settings object, matching the upstream behaviour.
settings = ProviderSettings()


def compose_root() -> Path:
    """Resolve the base directory containing ``compose/<mode>/hindsight.yaml``."""
    override = os.environ.get(DEPLOY_DIR_ENV, "").strip()
    if override:
        base = Path(override)
        return base / "compose" if (base / "compose").is_dir() else base
    return COMPOSE_ROOT


def get_compose_file(mode: str) -> Path:
    """Resolve the Compose file for *mode*.

    Raises:
        ValueError: for an unknown mode.
        FileNotFoundError: when the deployment tree is not installed.
    """
    root = compose_root()
    if mode == "basic":
        path = root / "basic" / "hindsight.yaml"
    elif mode == "production":
        path = root / "production" / "hindsight.yaml"
    else:
        raise ValueError(f"unknown deployment mode: {mode}")
    if not path.exists():
        raise FileNotFoundError(
            f"compose file not found at {path}; set {DEPLOY_DIR_ENV} or install "
            "from the repository checkout"
        )
    return path


def get_project_name(mode: str) -> str:
    """The Compose project name for *mode*.

    Must match the ``name:`` inside the Compose file, otherwise a second
    stack is created with different volume names and the data does not
    line up.
    """
    return "hindsight" if mode == "basic" else "hindsight-prod"


def api_url_for_mode(mode: str) -> str:
    """Return the default Hindsight API URL for *mode*."""
    if mode == "production":
        return "http://127.0.0.1:8889"
    if mode == "basic":
        return "http://127.0.0.1:8888"
    raise ValueError(f"unknown deployment mode: {mode}")


def load_env_file(env_path: Path) -> Dict[str, str]:
    """Parse a ``.env`` file into a dictionary.

    A missing file yields an empty dictionary rather than an error: the
    caller decides whether the absence is fatal.
    """
    env: Dict[str, str] = {}
    try:
        text = Path(env_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return env
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip()
    return env


def save_env_file(env_path: Path, env: Dict[str, str], mode: str = "0600") -> Path:
    """Write a ``.env`` file atomically with restrictive permissions.

    The permission mode is parsed from *mode* (octal string) and falls
    back to ``0600`` when it cannot be parsed. The process umask is never
    allowed to decide the permission of a credential file.
    """
    env_path = Path(env_path)
    payload = "\n".join(f"{k}={v}" for k, v in sorted(env.items())) + "\n"
    try:
        file_mode = int(mode, 8)
    except (ValueError, TypeError):
        file_mode = 0o600
    return atomic_write_text(env_path, payload, mode=file_mode)


def llm_settings(
    env_file: Optional[Path] = None, *, mode: Optional[str] = None
) -> Dict[str, str]:
    """Read the LLM provider settings from the deployment's ``.env``.

    The health check must probe the provider the deployment actually
    uses, so it reads the same file the Compose file reads.
    """
    if env_file is not None:
        path = Path(env_file)
    elif mode is not None:
        path = get_compose_file(mode).parent / ".env"
    else:
        path = settings.env_file()
    env = load_env_file(path)
    return {
        "base_url": env.get("HINDSIGHT_API_LLM_BASE_URL", ""),
        "api_key": env.get("HINDSIGHT_API_LLM_API_KEY", ""),
        "model": env.get("HINDSIGHT_API_LLM_MODEL", ""),
    }


__all__ = [
    "ProviderSettings",
    "settings",
    "DEPLOY_DIR_ENV",
    "compose_root",
    "get_compose_file",
    "get_project_name",
    "api_url_for_mode",
    "load_env_file",
    "save_env_file",
    "llm_settings",
    "REPO_ROOT",
    "COMPOSE_ROOT",
]
