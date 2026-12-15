"""Port contracts -- the stable seams between the core and the outside world.

SAD-001 §5 draws the dependency arrow one way: the Application layer
depends on *abstractions*, and *adapters* implement them. These
abstractions are the Ports.

Three families:

* :mod:`memassure.core.contracts.provider` -- the memory provider seam
  (ADR-003). Hindsight is the first and only implementation.
* :mod:`memassure.core.contracts.host` -- the agent-host seam (ADR-014).
  Hermes, Cursor, Codex each implement it.
* :mod:`memassure.core.contracts.store` -- the persistence seam (ADR-010).
  Files, JSONL and evidence directories, no business database.

A Port is a Protocol, not an abstract base class. The core never imports
an implementation, so the implementation can live in another distribution
with its own version number and still satisfy the contract.
"""
from __future__ import annotations

__all__ = ["provider", "host", "store"]
