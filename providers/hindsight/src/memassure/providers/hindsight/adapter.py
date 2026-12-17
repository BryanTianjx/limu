"""The Hindsight provider adapter.

This module is the *implementation* of
:class:`memassure.core.contracts.provider.ProviderPort`. It is the only
place in the codebase that knows Hindsight exists.

Two responsibilities:

* adapt the upstream toolkit's health, backup, restore and bank machinery
  into the core's vocabulary (four-value check results, capabilities,
  identity), and
* declare honestly what Hindsight can and cannot do.

The capability declaration matters more than it looks. ADR-020 requires
that an isolated E2E target be *verified*, not merely labelled. Hindsight
offers banks as the unit of isolation, so this adapter declares
``isolated_namespaces=True`` only for a bank that it can prove is
disposable -- and the core checks that flag before any write happens.

Upstream note: the underlying toolkit is maintained at
https://github.com/BryanTianjx/HindsightDeploy and is not an official
Hindsight project. This adapter carries that boundary forward: it does
not claim Hindsight upstream support for any behaviour.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from memassure.core.contracts.isolation import (
    IsolationBoundary,
    IsolationProof,
    IsolationProofIssuer,
    ResourceKind,
)


def _sign_proof(proof: IsolationProof) -> IsolationProof:
    """Sign *proof* when a key is configured; otherwise return it as is.

    The issuer lives with the provider adapter (composition root), not
    with the caller: the key is never passed to the executor or to
    code that constructs isolation proofs (F03).
    """
    issuer = IsolationProofIssuer.load()
    return issuer.issue(proof) if issuer is not None else proof


from memassure.core.contracts.provider import (
    MemoryBank,
    ProviderCapabilities,
    ProviderHealth,
    ProviderPort,
)
from memassure.core.domain.check import CheckResult

from .client import HindsightAPIError, HindsightClient
from .settings import settings


def _result_from_ok(ok: bool) -> CheckResult:
    """Map a legacy boolean verdict onto the four-value vocabulary.

    The upstream toolkit expresses a check as a boolean. That cannot
    distinguish WARN from FAIL, so anything that is not clearly healthy
    becomes ``WARN`` rather than ``PASS`` -- and a genuine failure is
    detected by the caller through the detail text or the exception.
    """
    return CheckResult.PASS if ok else CheckResult.WARN


class HindsightProvider(ProviderPort):
    """Adapter exposing a Hindsight deployment through the Provider Port."""

    def __init__(
        self,
        *,
        mode: Optional[str] = None,
        api_url: Optional[str] = None,
        timeout: Optional[int] = None,
    ) -> None:
        """Create the adapter.

        Args:
            mode: ``basic`` or ``production``. Defaults to the ambient
                settings mode.
            api_url: override the API URL.
            timeout: override the request timeout in seconds.
        """
        if mode:
            settings.apply_mode(mode)
        self.mode = settings.mode
        self.api_url = api_url or settings.api_url
        self.timeout = timeout or settings.timeout
        self._client = HindsightClient(base_url=self.api_url, timeout=self.timeout)

    # ── identity ────────────────────────────────────────────────────────
    @property
    def provider_id(self) -> str:
        """Stable identifier of this provider."""
        return "hindsight"

    @property
    def capabilities(self) -> ProviderCapabilities:
        """What a Hindsight deployment can do.

        ``isolated_namespaces`` is declared because Hindsight banks are a
        real isolation unit: a dedicated test bank is not reachable from
        the production banks, and the E2E use case verifies that before
        it writes.
        """
        return ProviderCapabilities(
            banks=True,
            isolated_namespaces=True,
            synthetic_e2e=True,
            backup=True,
            isolated_restore=True,
            diagnostics=True,
        )

    def identity(self) -> Dict[str, Any]:
        """Identity and version discovery."""
        info: Dict[str, Any] = {
            "provider_id": self.provider_id,
            "mode": self.mode,
            "api_url": self.api_url,
        }
        try:
            health = self._client.health()
            info["status"] = str(health.get("status", "")) or "unknown"
            info["database"] = health.get("database", "")
        except HindsightAPIError as exc:
            info["error"] = str(exc)
            info["status"] = "unreachable"
            return info

        try:
            version_doc = self._client.version()
            info["api_version"] = str(
                version_doc.get("api_version") or version_doc.get("version") or ""
            )
        except HindsightAPIError as exc:
            # The API is reachable but did not answer the version probe.
            info["api_version"] = ""
            info["version_error"] = str(exc)
        return info

    # ── health ──────────────────────────────────────────────────────────
    def health(self, *, check_llm: bool = False) -> ProviderHealth:
        """Health inspection of the whole deployment."""
        from .health import run_health

        try:
            report = run_health(mode=self.mode, check_llm=check_llm)
        except Exception as exc:  # noqa: BLE001 - adapter boundary
            return ProviderHealth(
                result=CheckResult.FAIL,
                detail=f"health inspection failed: {exc}",
                checks=[],
            )

        checks: List[Dict[str, Any]] = []
        worst = CheckResult.PASS
        for check in report.checks:
            result = _result_from_ok(check.ok)
            if check.detail and any(
                token in check.detail.lower()
                for token in ("fail", "error", "unhealthy")
            ):
                result = CheckResult.FAIL
            worst = max(worst, result, key=lambda r: r.severity)
            checks.append(
                {
                    "name": check.name,
                    "result": result.value,
                    "detail": check.detail,
                    "evidence": check.evidence,
                }
            )

        # The version lives on the individual "version" check's evidence,
        # not at the top level of the report.
        version = ""
        for item in report.checks:
            if item.name == "version":
                evidence = item.evidence or {}
                doc = evidence.get("version") or {}
                if isinstance(doc, dict):
                    version = str(doc.get("api_version", "") or "")
                break

        return ProviderHealth(
            result=worst,
            detail="deployment health inspection",
            checks=checks,
            version=version,
        )

    def _isolation_proof_unkeyed(self, resource_id: str) -> IsolationProof:
        """Prove, or refuse to prove, that a bank is isolated.

        The proof comes from the **server's own metadata** about the
        bank -- its tags and its declared purpose -- not from its name.
        A production bank named ``prod-sandbox`` is still production,
        because the name is not consulted at all.

        The rules:

        * the bank must exist and the server must be reachable;
        * a bank tagged ``production`` is production, whatever it is
          called;
        * a bank tagged ``test`` (or ``sandbox`` / ``e2e``) *and*
          declared disposable by the server is isolated;
        * anything else is NOT_VERIFIABLE, which refuses the write.

        Hindsight offers banks as the unit of isolation, so a bank is
        the isolation boundary here.
        """
        provider_id = self.provider_id
        try:
            banks = self._client.list_banks()
        except Exception as exc:  # noqa: BLE001 - an unreachable server proves nothing
            return IsolationProof.not_verifiable(
                provider_id=provider_id,
                resource_id=resource_id,
                detail=(
                    "the provider could not list its banks, so it cannot "
                    f"prove the isolation of {resource_id!r}: {exc}"
                ),
            )

        target = None
        for bank in banks:
            data = bank if isinstance(bank, dict) else getattr(bank, "__dict__", {})
            bank_id = str(data.get("bank_id") or data.get("id") or "")
            if bank_id == resource_id:
                target = data
                break

        if target is None:
            return IsolationProof.not_verifiable(
                provider_id=provider_id,
                resource_id=resource_id,
                detail=(
                    f"the provider does not know a bank called "
                    f"{resource_id!r}, so it cannot prove its isolation"
                ),
            )

        tags = {str(t).strip().lower() for t in (target.get("tags") or [])}
        purpose = str(target.get("purpose") or "")
        purpose_lower = purpose.lower()

        # The trusted metadata: the tags and the declared purpose.
        metadata = {
            "name": str(target.get("name") or ""),
            "purpose": purpose,
            "mission": str(target.get("mission") or ""),
            "tags": sorted(tags),
            "memory_units": int(target.get("memory_units", 0) or 0),
        }

        # Production is decided by the server's metadata, never by the
        # name.
        if "production" in tags or "prod" in tags:
            return IsolationProof.production_resource(
                provider_id=provider_id,
                resource_id=resource_id,
                detail=(f"the provider reports bank {resource_id!r} is production"),
                metadata=metadata,
            )

        disposable_tags = {"test", "sandbox", "e2e", "scratch", "tmp"}
        disposable_purposes = ("test", "sandbox", "e2e", "scratch", "temporary")

        tagged_disposable = bool(tags & disposable_tags)
        purpose_disposable = any(word in purpose_lower for word in disposable_purposes)

        if tagged_disposable and purpose_disposable:
            return IsolationProof.proven(
                provider_id=provider_id,
                resource_id=resource_id,
                boundary=IsolationBoundary.DEDICATED_TEST_BANK,
                resource_kind=ResourceKind.BANK,
                detail=(
                    f"the provider reports bank {resource_id!r} is a "
                    "dedicated test bank"
                ),
                metadata=metadata,
            )

        return IsolationProof.not_verifiable(
            provider_id=provider_id,
            resource_id=resource_id,
            detail=(
                f"the provider's metadata for bank {resource_id!r} does not "
                "establish that it is a disposable test resource"
            ),
            metadata=metadata,
        )

    def isolation_proof(self, resource_id: str) -> IsolationProof:
        """Return the signed isolation proof (F03).

        The adapter signs with the configured key; the verifier is the
        only component that trusts it, and the key is not exposed to
        callers.
        """
        return _sign_proof(self._isolation_proof_unkeyed(resource_id))

    def diagnose(self) -> ProviderHealth:
        """Explain why the deployment is unhealthy."""
        from .health import run_diagnostics

        try:
            items = run_diagnostics(mode=self.mode)
        except Exception as exc:  # noqa: BLE001 - adapter boundary
            return ProviderHealth(
                result=CheckResult.FAIL, detail=f"diagnostics failed: {exc}"
            )

        checks = [
            {
                "name": item.category.value,
                "result": CheckResult.FAIL.value
                if item.category.value in {"AUTHENTICATION", "TLS", "MODEL_NOT_FOUND"}
                else CheckResult.WARN.value,
                "detail": item.summary,
                "evidence": item.to_dict(),
            }
            for item in items
        ]
        worst = CheckResult.PASS
        for check in checks:
            worst = max(
                worst, CheckResult.coerce(check["result"]), key=lambda r: r.severity
            )
        return ProviderHealth(
            result=worst, detail="provider diagnostics", checks=checks
        )

    # ── configuration ───────────────────────────────────────────────────
    def configuration(self) -> Dict[str, Any]:
        """The deployment configuration, already redacted."""
        from memassure.core.domain.redaction import redact_mapping

        from .settings import llm_settings

        raw = llm_settings()
        config = {
            "mode": self.mode,
            "api_url": self.api_url,
            "llm_base_url": raw.get("base_url", ""),
            "llm_model": raw.get("model", ""),
            "llm_api_key": raw.get("api_key", ""),
        }
        return redact_mapping(config)

    # ── banks ───────────────────────────────────────────────────────────
    def list_banks(self) -> List[MemoryBank]:
        """List the deployment's memory banks."""
        try:
            banks = self._client.list_banks()
        except HindsightAPIError:
            return []

        out: List[MemoryBank] = []
        for bank in banks:
            data = bank if isinstance(bank, dict) else getattr(bank, "__dict__", {})
            out.append(
                MemoryBank(
                    bank_id=str(data.get("bank_id") or data.get("id") or ""),
                    name=str(data.get("name", "")),
                    purpose=str(data.get("purpose", "")),
                    mission=str(data.get("mission", "")),
                    tags=list(data.get("tags", []) or []),
                    memory_units=int(data.get("memory_units", 0) or 0),
                )
            )
        return out


__all__ = ["HindsightProvider"]
