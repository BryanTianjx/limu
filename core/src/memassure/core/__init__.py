"""MemAssure core -- the domain, contracts, application and runtime layers.

This distribution (``memassure-core``) contains everything that does not
depend on a specific provider, agent host or delivery format. It is the
part of MemAssure that other distributions import.

Layer map (SAD-001 §4):

===============  ==========================================================
``domain``       the vocabulary: operation, check result, exit code,
                 compatibility. Imports nothing from ``memassure.*``.
``contracts``    the Ports: provider, host, store.
``application``  the use cases. The single business kernel.
``execution``    the orchestration: preflight, plan, authorize, run,
                 verify, record.
``authorization`` the grant lifecycle.
``policy``       the rules that hold regardless of entry point.
``evidence``     redaction and the evidence store.
===============  ==========================================================

The import direction is enforced by
``tests/architecture/test_layer_dependencies.py``.
"""

from __future__ import annotations

__all__ = ["__version__"]


def _resolve_version() -> str:
    """Read the version from the installed distribution metadata.

    The version lives in ``pyproject.toml`` as the single source of
    truth; it is read from the package metadata so the two cannot drift.
    """
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("memassure-core")
    except PackageNotFoundError:
        return "0.1.0"


__version__ = _resolve_version()
