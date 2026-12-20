"""The optional Hermes credential mount must not break the base compose file.

An empty bind-mount source is invalid: `docker compose config` fails with
"empty section between colons", which would break the base on every host
that does not set HERMES_AUTH_JSON_HOST. The base file therefore must not
interpolate an empty source; the optional mount lives in an override that
*requires* the variable and fails loudly at config time when it is absent.

This file fails if either property is lost.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_DIR = REPO_ROOT / "deploy" / "compose"
BASE_FILES = sorted(COMPOSE_DIR.glob("*/hindsight.yaml"))
OVERRIDE = COMPOSE_DIR / "basic" / "hindsight.auth-mount.yaml"
DEPLOY_SCRIPT = REPO_ROOT / "deploy" / "scripts" / "deploy.sh"
SYSTEMD_SCRIPT = REPO_ROOT / "deploy" / "scripts" / "systemd-install.sh"

# ${NAME:-} immediately followed by ':' is an empty bind source.
EMPTY_SOURCE = re.compile(r"\$\{[A-Z0-9_]+:-}:")


def test_base_files_have_no_empty_bind_source() -> None:
    assert BASE_FILES, "no base compose files found"
    for path in BASE_FILES:
        text = path.read_text(encoding="utf-8")
        assert not EMPTY_SOURCE.search(text), (
            f"{path.relative_to(REPO_ROOT)} interpolates an empty bind source "
            "(${VAR:-}:/...); docker compose rejects it. Move the optional "
            "mount to an override that requires the variable."
        )


def test_credential_override_requires_the_variable() -> None:
    assert OVERRIDE.is_file(), "optional credential override is missing"
    text = OVERRIDE.read_text(encoding="utf-8")
    assert "${HERMES_AUTH_JSON_HOST:?" in text, (
        "the override must require HERMES_AUTH_JSON_HOST (:?), not default it (:-)"
    )
    assert "auth.json" in text


def _read(path: Path) -> str:
    assert path.is_file(), f"missing: {path}"
    return path.read_text(encoding="utf-8")


def test_deploy_script_wires_the_override() -> None:
    text = _read(DEPLOY_SCRIPT)
    assert "COMPOSE_FILES" in text, "deploy.sh must build the compose file list"
    assert "COMPOSE_FILES[@]" in text, "deploy.sh must pass the list to compose"
    assert "hindsight.auth-mount.yaml" in text, (
        "deploy.sh must include the credential override when the variable is set"
    )
    # set-but-empty must fail closed, not silently skip the mount
    assert "HERMES_AUTH_JSON_HOST+x" in text, (
        "deploy.sh should distinguish unset from set-but-empty"
    )


def test_systemd_installer_wires_the_override() -> None:
    """The unit generator is a second caller: it must not hardcode the base file."""
    text = _read(SYSTEMD_SCRIPT)
    assert "hindsight.auth-mount.yaml" in text, (
        "systemd-install.sh must reference the credential override"
    )
    assert "HERMES_AUTH_JSON_HOST+x" in text, (
        "systemd-install.sh should distinguish unset from set-but-empty"
    )
    assert "COMPOSE_ARGS" in text, (
        "systemd-install.sh must bake the file list into the generated unit"
    )
    assert "-f $COMPOSE_FILE up -d" not in text, (
        "systemd-install.sh still hardcodes the base file in ExecStart"
    )


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker not available")
def test_compose_scenarios_with_real_docker(tmp_path: Path) -> None:
    """Base validates alone; the override validates with a path; unset fails closed."""
    import shutil as _shutil

    for name in ("hindsight.yaml", "hindsight.auth-mount.yaml"):
        _shutil.copy(COMPOSE_DIR / "basic" / name, tmp_path / name)
    # docker reads the env file we pass explicitly; mirror the CI step
    # (.env.example -> .env)
    _shutil.copy(COMPOSE_DIR / "basic" / ".env.example", tmp_path / ".env")
    (tmp_path / "auth.json").write_text("", encoding="utf-8")

    env_file = tmp_path / ".env"

    def compose(
        *args: str,
        extra: dict[str, str] | None = None,
        unset: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        cmd = ["docker", "compose", "--env-file", str(env_file), *args]
        if unset:
            cmd = ["env", "-u", "HERMES_AUTH_JSON_HOST", *cmd]
        elif extra:
            cmd = ["env", *[f"{k}={v}" for k, v in extra.items()], *cmd]
        return subprocess.run(cmd, cwd=tmp_path, capture_output=True, text=True)

    base = ["-f", "hindsight.yaml"]
    override = ["-f", "hindsight.yaml", "-f", "hindsight.auth-mount.yaml"]

    # 1. base alone, variable unset: must be valid
    base_run = compose(*base, "config", "--quiet")
    assert base_run.returncode == 0, base_run.stderr

    # 2. override with the variable set: valid and mounts the credential
    set_run = compose(
        *override,
        "config",
        extra={"HERMES_AUTH_JSON_HOST": str(tmp_path / "auth.json")},
    )
    assert set_run.returncode == 0, set_run.stderr
    rendered = compose(
        *override,
        "config",
        extra={"HERMES_AUTH_JSON_HOST": str(tmp_path / "auth.json")},
    ).stdout
    assert "auth.json" in rendered

    # 3. override without the variable: fails closed with a clear message
    unset_run = compose(*override, "config", "--quiet", unset=True)
    assert unset_run.returncode != 0
    assert "HERMES_AUTH_JSON_HOST" in (unset_run.stderr + unset_run.stdout)
