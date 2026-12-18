"""Plan digest -- a pure function.

A plan digest binds an authorization grant to the exact plan it
covers. It is a pure function of the plan, so it lives here in the
contracts layer: the execution layer needs it to build the grant, and
the authorization layer needs it to verify the grant. Neither layer
imports the other for it.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def plan_digest(plan: Any) -> str:
    """The digest of a plan.

    Two plans with the same content produce the same digest, so a grant
    approved for a plan matches the plan that is applied -- even when
    the request and the apply happen in different processes.
    """
    canonical = json.dumps(
        plan, sort_keys=True, ensure_ascii=False, default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = ["plan_digest"]
