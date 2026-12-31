"""Provider-level diagnostics -- the health and diagnosis entry points.

The upstream toolkit keeps the health monitor in one module and the
error taxonomy in another. This module is the thin, stable seam the
adapter and the application layer use, so that neither has to know the
monitor's internal shape.

Two entry points:

* :func:`run_health` -- the deployment health snapshot (containers, API,
  database, version, optionally a real LLM inference probe).
* :func:`run_diagnostics` -- the error taxonomy and the boundary report,
  used when something is wrong and the operator needs to know *what kind*
  of wrong it is.

Both return the upstream data structures unchanged. The translation into
the core's four-value vocabulary happens in the adapter, not here.
"""

from __future__ import annotations

from typing import List, Optional

from .diagnostics import Check, HealthMonitor, HealthReport
from .provider_errors import (
    ProviderDiagnostic,
    ProviderErrorCategory,
    diagnostic_from_http_status,
    taxonomy,
    unknown_diagnostic,
)
from .settings import llm_settings


def run_health(
    *,
    mode: str = "basic",
    check_llm: bool = False,
    llm_base_url: Optional[str] = None,
    llm_api_key: Optional[str] = None,
    llm_model: Optional[str] = None,
    client: Optional[object] = None,
) -> HealthReport:
    """Run the deployment health checks.

    When *check_llm* is set and no explicit provider settings are given,
    the provider settings are read from the deployment's own ``.env`` --
    the health check must probe the provider the deployment actually
    uses, not a hard-coded default.
    """
    monitor = HealthMonitor(mode=mode, client=client)  # type: ignore[arg-type]
    if check_llm and llm_base_url is None:
        env = llm_settings(mode=mode)
        llm_base_url = env.get("base_url") or None
        llm_api_key = env.get("api_key") or None
        llm_model = env.get("model") or None
    return monitor.run(
        check_llm=check_llm,
        llm_base_url=llm_base_url,
        llm_api_key=llm_api_key,
        llm_model=llm_model,
    )


def run_diagnostics(
    *,
    mode: str = "basic",
    status_code: Optional[int] = None,
    body: str = "",
) -> List[ProviderDiagnostic]:
    """Produce the diagnostics for a provider problem.

    With *status_code*, the error is classified from the HTTP response.
    Without it, the deployment's database boundary and the error taxonomy
    are reported, which is what an operator needs when the problem is
    "the stack is up but something is not working".
    """
    if status_code is not None:
        return [diagnostic_from_http_status(status_code, body)]

    from .database import describe_database_boundary

    boundary = describe_database_boundary(mode)
    return [
        ProviderDiagnostic(
            category=ProviderErrorCategory.UNKNOWN,
            summary=(
                "deployment boundary: "
                f"{boundary.get('database_kind', 'unknown')} database, "
                f"{boundary.get('mode', mode)} topology"
            ),
            remediation=(
                "verify the deployment .env matches the compose profile in use"
            ),
            evidence=boundary,
        ),
        unknown_diagnostic(
            "no HTTP status was supplied; the taxonomy below lists the "
            "classifications a provider failure can receive",
            provider="hindsight",
        ),
    ]


__all__ = [
    "run_health",
    "run_diagnostics",
    "taxonomy",
    "HealthMonitor",
    "HealthReport",
    "Check",
    "ProviderDiagnostic",
]
