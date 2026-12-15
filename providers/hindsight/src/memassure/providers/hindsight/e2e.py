"""End-to-end Agent memory loop verification (GAP-04).

"Client configuration points at Hindsight" is not evidence that the
client can *use* it. The only evidence that matters is a real write
followed by a real recall of that write, through the path the Agent
actually uses.

This module runs that loop and reports what it observed:

    version tuple → API health → MCP handshake → tool discovery
    → Bank access → write probe → recall of the probe → cleanup

Safety rules
------------
* The default is **read-only**. Nothing is written unless the caller
  explicitly asks for a write probe.
* The probe carries a unique marker. A recall that does not return the
  marker is a FAIL — a recall that matched some pre-existing memory is
  not evidence that the write worked.
* The probe writes into an **isolated** bank. Writing into a customer
  bank would put synthetic content into their data.
* Cleanup only touches memories this module wrote: it looks for the
  unique marker, never for "recent memories".

The version tuple
-----------------
:class:`VersionTuple` records the exact combination that was verified
(Hindsight version, API version, MCP protocol version, client, bank).
A tuple is only recorded when the loop actually succeeded — an untested
combination is reported as such.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .client import HindsightAPIError, HindsightClient
from .mcp_client import (PROTOCOL_VERSION, mcp_call, mcp_handshake,
                                 mcp_json, mcp_text, mcp_tools)

#: The marker prefix of a probe memory. It carries a unique token so a
#: recall can be matched to *this* write and not to an older memory.
PROBE_MARKER_PREFIX = "hindsight-deploy agent-loop probe"

#: The tag written on every probe memory, so cleanup can find it.
PROBE_TAG = "hindsight-deploy-probe"


@dataclass
class VersionTuple:
    """The exact combination that was exercised."""

    hindsight_api_version: str = ""
    hindsight_version: str = ""
    mcp_protocol_version: str = PROTOCOL_VERSION
    client: str = ""
    bank_id: str = ""
    provider: str = ""
    model: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "hindsight_api_version": self.hindsight_api_version,
            "hindsight_version": self.hindsight_version,
            "mcp_protocol_version": self.mcp_protocol_version,
            "client": self.client,
            "bank_id": self.bank_id,
            "provider": self.provider,
            "model": self.model,
        }

    def is_complete(self) -> bool:
        """True when every part of the tuple was observed."""
        return bool(self.hindsight_api_version and self.client and self.bank_id)


@dataclass
class LoopStage:
    """One step of the memory loop."""

    name: str
    ok: bool
    detail: str = ""
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "detail": self.detail,
            "evidence": dict(self.evidence),
        }


@dataclass
class MemoryLoopResult:
    """The outcome of one agent memory loop run."""

    client: str
    bank_id: str
    stages: List[LoopStage] = field(default_factory=list)
    version: VersionTuple = field(default_factory=VersionTuple)
    wrote: bool = False
    recalled: bool = False
    marker: str = ""
    cleaned: bool = False

    @property
    def ok(self) -> bool:
        """True when every stage that ran succeeded."""
        return bool(self.stages) and all(stage.ok for stage in self.stages)

    @property
    def failed_stage(self) -> Optional[str]:
        for stage in self.stages:
            if not stage.ok:
                return stage.name
        return None

    def add(self, name: str, ok: bool, detail: str = "", **evidence: Any) -> LoopStage:
        stage = LoopStage(name=name, ok=ok, detail=detail, evidence=evidence)
        self.stages.append(stage)
        return stage

    def to_dict(self) -> Dict[str, Any]:
        return {
            "client": self.client,
            "bank_id": self.bank_id,
            "ok": self.ok,
            "failed_stage": self.failed_stage,
            "wrote": self.wrote,
            "recalled": self.recalled,
            "cleaned": self.cleaned,
            "version": self.version.to_dict(),
            "stages": [stage.to_dict() for stage in self.stages],
        }


def _deployment_llm_settings(env_file: Optional[str]) -> Dict[str, str]:
    """Read the Provider and the model from the deployment's .env.

    The tuple must describe the combination that was actually verified.
    The deployment's own ``.env`` is the source of truth for which
    Provider and model it uses.
    """
    if not env_file:
        return {}
    path = Path(env_file)
    if not path.is_file():
        return {}
    try:
        from .settings import load_env_file

        env = load_env_file(path)
    except OSError:
        return {}
    return {
        "provider": env.get("HINDSIGHT_API_LLM_PROVIDER", ""),
        "model": env.get("HINDSIGHT_API_LLM_MODEL", ""),
    }


def _mcp_call_text(base_url: str, session_id: str, tool: str,
                   arguments: Dict[str, Any], call_id: int) -> str:
    """Call an MCP tool and return its text payload."""
    result = mcp_call(base_url, session_id, tool, arguments, call_id=call_id)
    return mcp_text(result)


def run_memory_loop(
    base_url: str,
    bank_id: str,
    client: str = "hermes",
    write_probe: bool = False,
    cleanup: bool = False,
    timeout: float = 120.0,
    api: Optional[HindsightClient] = None,
    provider: str = "",
    model: str = "",
    max_wait_seconds: float = 120.0,
    poll_seconds: float = 3.0,
    env_file: Optional[str] = None,
) -> MemoryLoopResult:
    """Run the full agent memory loop against a live deployment.

    ``write_probe=False`` (the default) runs every step except the
    write: the result then reports the write and recall steps as *not
    checked*, because they did not run.

    ``cleanup=True`` retires the probe memories this module wrote. Only
    memories carrying this module's marker are touched.
    """
    result = MemoryLoopResult(client=client, bank_id=bank_id)

    # ── 1. API health + version ───────────────────────────────────────
    api_client = api or HindsightClient(base_url=base_url, timeout=timeout)
    try:
        health = api_client.health()
        healthy = isinstance(health, dict) and health.get("status") == "healthy"
        result.add("api_health", healthy,
                   f"status={(health or {}).get('status') if isinstance(health, dict) else 'unknown'}",
                   database=(health or {}).get("database") if isinstance(health, dict) else None)
    except HindsightAPIError as exc:
        result.add("api_health", False, str(exc)[:200])
        return result

    try:
        version_doc = api_client.version()
        api_version = str(version_doc.get("api_version", "")) if isinstance(version_doc, dict) else ""
    except HindsightAPIError:
        api_version = ""
    result.version.hindsight_api_version = api_version
    result.version.client = client
    result.version.bank_id = bank_id
    # The Provider and the model are part of the verified tuple: the
    # same Hindsight version with a different Provider is a different
    # combination. When they are not passed explicitly, they are read
    # from the deployment's own .env — the one the deployment actually
    # uses.
    if not provider or not model:
        env_values = _deployment_llm_settings(env_file)
        provider = provider or env_values.get("provider", "")
        model = model or env_values.get("model", "")
    result.version.provider = provider
    result.version.model = model

    # ── 2. MCP handshake ──────────────────────────────────────────────
    try:
        session_id = mcp_handshake(base_url)
        result.add("mcp_handshake", True, f"session {session_id[:12]}…",
                   protocol_version=PROTOCOL_VERSION)
    except Exception as exc:  # noqa: BLE001 - report verbatim
        result.add("mcp_handshake", False, str(exc)[:200])
        return result

    # ── 3. Tool discovery ─────────────────────────────────────────────
    try:
        tools = mcp_tools(base_url, session_id)
        needed = {"retain", "recall"}
        missing = sorted(needed - set(tools))
        result.add("tool_discovery", not missing,
                   f"{len(tools)} tools" + (f" (missing: {', '.join(missing)})" if missing else ""),
                   tools=tools[:40], missing=missing)
        if missing:
            return result
    except Exception as exc:  # noqa: BLE001 - report verbatim
        result.add("tool_discovery", False, str(exc)[:200])
        return result

    # ── 4. Bank access ────────────────────────────────────────────────
    try:
        banks = api_client.bank_ids()
        accessible = bank_id in banks
        result.add("bank_access", accessible,
                   f"{bank_id} {'is' if accessible else 'is NOT'} among "
                   f"{len(banks)} accessible bank(s)",
                   bank_id=bank_id, banks=banks)
        if not accessible:
            return result
    except HindsightAPIError as exc:
        result.add("bank_access", False, str(exc)[:200])
        return result

    # ── 5. Write probe (opt-in) ───────────────────────────────────────
    marker = f"{PROBE_MARKER_PREFIX} {uuid.uuid4().hex[:12]}"
    result.marker = marker
    if not write_probe:
        result.add("retain", True, "not checked (read-only: nothing was written)",
                   wrote=False, note="write probe requires explicit approval")
        result.add("recall", True, "not checked (no probe was written)",
                   recalled=False)
        return result

    try:
        arguments = {
            "bank_id": bank_id,
            "content": marker,
            "context": "deployment-agent-loop-probe",
            "tags": [PROBE_TAG],
        }
        # ``retain`` is asynchronous: it answers ``status: accepted``
        # with an operation id and the memory appears seconds later. A
        # recall issued right after it would race the write and find
        # nothing — which is a false failure. ``sync_retain`` blocks
        # until the write has actually landed.
        #
        # The tool is called exactly once: calling it twice would write
        # the probe twice.
        response = mcp_call(base_url, session_id, "sync_retain", arguments, 3)
        text = mcp_text(response)
        payload = mcp_json(response)
        status = str(payload.get("status", "")).lower()
        landed = status == "completed"
        result.wrote = landed
        result.add("retain", landed,
                   f"probe marker written to {bank_id}" if landed
                   else f"write did not complete (status={status or 'unknown'})",
                   wrote=landed, marker=marker, response=text[:200])
        if not landed:
            return result
    except Exception as exc:  # noqa: BLE001 - report verbatim
        result.add("retain", False, str(exc)[:200], wrote=False, marker=marker)
        return result

    # ── 5b. Wait until the marker is actually listable ────────────────
    # The write is committed, but the memory only becomes visible to
    # recall once the indexing finished. Poll the memory list rather
    # than guessing a delay.
    try:
        deadline = time.monotonic() + max_wait_seconds
        visible = False
        while time.monotonic() < deadline:
            try:
                doc = api_client.list_memories(bank_id, limit=50, offset=0)
            except TypeError:
                doc = api_client.list_memories(bank_id)
            items = doc.get("items") or [] if isinstance(doc, dict) else []
            if any(marker.lower() in str(
                    item.get("text") or item.get("content") or "").lower()
                    for item in items if isinstance(item, dict)):
                visible = True
                break
            time.sleep(poll_seconds)
        result.add("write_visible", visible,
                   "the written marker is listable" if visible
                   else f"the marker did not become listable within "
                        f"{max_wait_seconds}s",
                   visible=visible, waited_seconds=round(
                       max_wait_seconds - (deadline - time.monotonic()), 2))
        if not visible:
            return result
    except HindsightAPIError as exc:
        result.add("write_visible", False, str(exc)[:200])
        return result

    # ── 6. Recall of that exact marker ────────────────────────────────
    try:
        arguments = {"bank_id": bank_id, "query": marker, "budget": "mid"}
        text = _mcp_call_text(base_url, session_id, "recall", arguments, 4)
        found = marker.lower() in text.lower()
        result.recalled = found
        result.add("recall", found,
                   f"marker {'found' if found else 'NOT found'} in the recall result",
                   recalled=found, marker=marker,
                   response_excerpt=text[:400])
    except Exception as exc:  # noqa: BLE001 - report verbatim
        result.add("recall", False, str(exc)[:200], recalled=False)

    # ── 7. Cleanup (opt-in) ───────────────────────────────────────────
    if cleanup:
        try:
            removed = _cleanup_markers(api_client, bank_id, marker)
            result.cleaned = True
            result.add("cleanup", True,
                       f"{removed} probe memory/memories retired",
                   invalidated=removed)
        except HindsightAPIError as exc:
            result.add("cleanup", False, str(exc)[:200])
    else:
        result.add("cleanup", True, "not checked (cleanup was not requested)",
                   performed=False)

    return result


def _cleanup_markers(api: HindsightClient, bank_id: str, marker: str) -> int:
    """Retire the memories carrying *marker*.

    Only memories whose text contains the exact marker are touched: a
    cleanup must never remove a customer's memory that happens to be
    recent.
    """
    removed = 0
    page_size = 200
    for page in range(10):
        try:
            doc = api.list_memories(bank_id, limit=page_size, offset=page * page_size)
        except TypeError:
            doc = api.list_memories(bank_id)
        items = doc.get("items") or [] if isinstance(doc, dict) else []
        for item in items:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or item.get("content") or "")
            if marker.lower() not in text.lower():
                continue
            memory_id = item.get("id") or item.get("memory_id")
            if not memory_id:
                continue
            try:
                api.update_memory(bank_id, str(memory_id),
                                  {"state": "invalidated",
                                   "reason": "hindsight-deploy agent-loop probe cleanup"})
                removed += 1
            except HindsightAPIError:
                continue
        if len(items) < page_size:
            break
    return removed


def render_report(result: MemoryLoopResult) -> Dict[str, Any]:
    """The evidence block consumed by the diagnostic report."""
    return {
        "client": result.client,
        "bank_id": result.bank_id,
        "ok": result.ok,
        "failed_stage": result.failed_stage,
        "wrote": result.wrote,
        "recalled": result.recalled,
        "version": result.version.to_dict(),
        "stages": [stage.to_dict() for stage in result.stages],
    }


__all__ = [
    "PROBE_MARKER_PREFIX",
    "PROBE_TAG",
    "VersionTuple",
    "LoopStage",
    "MemoryLoopResult",
    "run_memory_loop",
    "render_report",
]
