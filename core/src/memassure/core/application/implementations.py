"""Canonical trusted handler mapping for application composition roots."""

from __future__ import annotations

from typing import Any, Dict


def application_implementations() -> Dict[str, Any]:
    """Return every application operation handler under its stable ID.

    Both the CLI and SDK composition roots use this single mapping so their
    executable operation surface cannot drift.
    """
    from memassure.core.application.provider import provider_implementations
    from memassure.core.application.backup import backup_implementations
    from memassure.core.application.deployment import deployment_implementations
    from memassure.core.application.workflow import workflow_implementations
    from memassure.core.application.doctor import doctor_implementations
    from memassure.core.application.integration import integration_implementations

    implementations = provider_implementations()
    implementations.update(backup_implementations())
    implementations.update(deployment_implementations())
    implementations.update(workflow_implementations())
    implementations.update(doctor_implementations())
    implementations.update(integration_implementations())
    return implementations


__all__ = ["application_implementations"]
