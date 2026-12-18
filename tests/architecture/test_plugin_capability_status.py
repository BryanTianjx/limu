"""REV-007-F17 / MEMASSURE-AUD-002 F19 -- the Host Plugin is PLANNED.

The repository must not claim a host-plugin capability that does not
exist. These tests guard the status and the absence of a plugin
distribution, installer, or entry point, so a future implementation
must add them deliberately (with tests) instead of overclaiming.
"""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PLUGINS = REPO / "plugins"


def test_plugin_readme_states_planned_not_implemented() -> None:
    readme = (PLUGINS / "README.md").read_text(encoding="utf-8")
    upper = readme.upper()
    assert "PLANNED" in upper
    assert "NOT IMPLEMENTED" in upper
    assert "NO PLUGIN PACKAGE" in upper
    assert "DO NOT CLAIM A WORKING HOST-PLUGIN CAPABILITY" in upper


def test_no_plugin_distribution_or_installer_exists() -> None:
    assert not list(PLUGINS.rglob("pyproject.toml")), (
        "plugins/ contains a package manifest; a plugin distribution would "
        "need its own tests and a CI job before it can be claimed"
    )
    assert not list(PLUGINS.rglob("setup.py"))
    assert not list(PLUGINS.rglob("setup.cfg"))


def test_integration_readme_does_not_claim_a_working_plugin() -> None:
    text = (REPO / "integrations/hermes/README.md").read_text(encoding="utf-8").lower()
    assert "will live" in text
    assert "implemented" not in text
    assert "shipped" not in text
    assert "working plugin" not in text


def test_no_plugin_entry_point_in_package_metadata() -> None:
    for pyproject in REPO.rglob("pyproject.toml"):
        text = pyproject.read_text(encoding="utf-8").lower()
        assert "memassure-plugin" not in text, (
            f"{pyproject} declares a plugin distribution; it must be built, "
            "installed, and tested before it can be claimed"
        )
        assert "host-plugin" not in text
