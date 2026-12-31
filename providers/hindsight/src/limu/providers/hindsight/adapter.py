"""The Hindsight provider adapter.

This module is the *implementation* of
:class:`limu.core.contracts.provider.ProviderPort`. It is the only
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

from limu.core.contracts.isolation import (
    IsolationBoundary,
    IsolationProof,
    IsolationProofIssuer,
    IsolationProofState,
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


from limu.core.contracts.provider import (
    MemoryBank,
    ProviderCapabilities,
    ProviderHealth,
    ProviderPort,
)
from limu.core.contracts.version import require_contract_compatibility
from limu.core.domain.check import CheckResult

from .banks import RoutingError
from .client import HindsightAPIError, HindsightClient
from .settings import ProviderSettings, settings


#: The contract version this distribution was built against (ADR-022).
#:
#: The provider adapter is the distribution most likely to be upgraded
#: on its own -- it follows the provider, not the core -- so it
#: refuses an incompatible core explicitly rather than half-working.
REQUIRED_CORE_CONTRACT_VERSION = "1.0"


#: The manifest's isolation boundary names, mapped onto the core's
#: boundary vocabulary. An unknown name falls back to the dedicated
#: test bank, which is the narrowest claim that is still meaningful.
_BOUNDARIES = {
    "dedicated_test_bank": IsolationBoundary.DEDICATED_TEST_BANK,
    "sandbox_namespace": IsolationBoundary.SANDBOX_NAMESPACE,
    "temporary_resource": IsolationBoundary.TEMPORARY_RESOURCE,
}


def _boundary(name: str) -> IsolationBoundary:
    """Map a manifest boundary name onto the core's vocabulary."""
    return _BOUNDARIES.get(name.strip().lower(), IsolationBoundary.DEDICATED_TEST_BANK)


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

        Raises:
            ContractMismatchError: when the core in play speaks a
                different major contract version (ADR-022).
        """
        # ADR-022: the adapter is built against one contract version;
        # an incompatible core is refused rather than half-used.
        require_contract_compatibility(REQUIRED_CORE_CONTRACT_VERSION)

        # Keep settings isolated per adapter instance instead of mutating the
        # module-level singleton across basic/production instances.
        instance_settings = ProviderSettings().apply_mode(mode) if mode else settings
        self.mode = instance_settings.mode
        self.api_url = api_url or instance_settings.api_url
        self.timeout = timeout or instance_settings.timeout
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
            report = run_health(
                mode=self.mode, check_llm=check_llm, client=self._client
            )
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

        The proof is built from two sources, and it needs both:

        * the **live server**: the bank must exist, and the server must
          be reachable;
        * the **provider's own manifest** (the desired-state source of
          record): the bank must be *declared* disposable there.

        Why the manifest and not the server's metadata: Hindsight
        1.3.0's REST bank object carries no ``purpose`` and no ``tags``
        (``CreateBankRequest`` / ``BankListItem`` have neither, and
        ``PATCH /banks/{id}/config`` rejects them). The bank's name is
        never consulted -- a production bank called ``prod-sandbox`` is
        still production -- and a *missing* declaration is a refusal, not
        a permit (ADR-032).

        The rules:

        * the bank must exist and the server must be reachable;
        * the manifest must declare the bank disposable, with a reason;
        * a bank that the routing rules send real traffic to is never
          disposable;
        * anything else is NOT_VERIFIABLE, which refuses the write.

        Hindsight offers banks as the unit of isolation, so a bank is
        the isolation boundary here.
        """
        provider_id = self.provider_id
        # A restore drill uses a disposable container, not a bank. The
        # provider creates and destroys that container for the run, so it
        # can prove the boundary without observing a pre-existing bank.
        # The core passes the container as "container:<name>"; the
        # implementation receives the plain container name.
        if resource_id.startswith("container:"):
            container_name = resource_id[len("container:") :]
            return IsolationProof.proven(
                provider_id=provider_id,
                resource_id=resource_id,
                boundary=IsolationBoundary.TEMPORARY_RESOURCE,
                resource_kind=ResourceKind.UNKNOWN,
                detail=(
                    "the provider creates and destroys the disposable restore "
                    f"drill container {container_name!r}, so its isolation is a "
                    "temporary resource"
                ),
                metadata={"container": container_name},
            )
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

        # The trusted metadata: what the server says about the bank, plus
        # the declaration the provider holds for it.
        tags = {str(t).strip().lower() for t in (target.get("tags") or [])}
        metadata = {
            "name": str(target.get("name") or ""),
            "mission": str(target.get("mission") or ""),
            "server_tags": sorted(tags),
            "memory_units": int(target.get("fact_count", 0) or 0),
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

        declaration = self._isolation_declaration(resource_id)
        metadata["declaration"] = declaration
        if declaration is None:
            return IsolationProof.not_verifiable(
                provider_id=provider_id,
                resource_id=resource_id,
                detail=(
                    f"the provider holds no manifest declaration for bank "
                    f"{resource_id!r}, so it cannot prove that it is a "
                    "disposable test resource"
                ),
                metadata=metadata,
            )

        if not declaration.get("disposable"):
            return IsolationProof.not_verifiable(
                provider_id=provider_id,
                resource_id=resource_id,
                detail=(
                    f"the provider's manifest does not declare bank "
                    f"{resource_id!r} disposable"
                ),
                metadata=metadata,
            )

        # A bank that the routing rules send real traffic to is never
        # disposable, whatever the manifest says. The routing table is
        # the declared fact source (ADR-032), so the check reads it
        # instead of duplicating the rule. If the routing table cannot
        # be read, we cannot know whether the bank carries real traffic,
        # so we must not treat it as disposable (REV-008-F04).
        try:
            routed = self._routed_bank_ids()
        except RoutingError as exc:
            return IsolationProof.not_verifiable(
                provider_id=provider_id,
                resource_id=resource_id,
                detail=(
                    f"the routing table could not be read ({exc}), so the "
                    f"provider cannot determine whether bank {resource_id!r} "
                    f"carries real traffic; it is not treated as disposable"
                ),
                metadata=metadata,
            )
        metadata["routed"] = sorted(routed)
        if resource_id in routed:
            return IsolationProof.not_verifiable(
                provider_id=provider_id,
                resource_id=resource_id,
                detail=(
                    f"bank {resource_id!r} is routed to real traffic, so it "
                    "is never a disposable test resource"
                ),
                metadata=metadata,
            )

        boundary = _boundary(declaration.get("boundary") or "")
        return IsolationProof.proven(
            provider_id=provider_id,
            resource_id=resource_id,
            boundary=boundary,
            resource_kind=ResourceKind.BANK,
            detail=(
                f"the provider's manifest declares bank {resource_id!r} a "
                f"disposable test bank: {declaration.get('reason', '')}"
            ),
            metadata=metadata,
        )

    def _routed_bank_ids(self) -> set:
        """The banks the routing table sends real traffic to.

        A missing or unreadable routing table raises :class:`RoutingError`
        -- it is not the same as "no banks routed". The caller
        (:meth:`isolation_proof_unkeyed`) converts that into a
        NOT_VERIFIABLE proof so that no bank is treated as disposable
        when routing cannot be determined (REV-008-F04).
        """
        from importlib import import_module

        return set(import_module("limu.providers.hindsight.banks").routed_bank_ids())

    def _isolation_declaration(self, resource_id: str) -> Optional[Dict[str, Any]]:
        """The manifest declaration for *resource_id*, or ``None``.

        The manifest tree is the desired-state source of record. A bank
        that is not declared there is not a bank this provider manages,
        so no isolation claim can be made for it.
        """
        # The manifest module is loaded lazily: the manifest tree is an
        # optional part of an installed distribution, and a provider
        # without it must still answer (with a refusal).
        try:
            from importlib import import_module

            load_manifests = import_module(
                "limu.providers.hindsight.banks"
            ).load_manifests
            manifests = load_manifests()
        except Exception:  # noqa: BLE001 - a missing/broken manifest proves nothing
            return None
        for bank in manifests:
            if bank.bank_id == resource_id:
                return {
                    "disposable": bool(bank.isolation_disposable),
                    "reason": bank.isolation_reason,
                    "boundary": bank.isolation_boundary,
                    "manifest_version": bank.version,
                }
        return None

    def isolation_proof(self, resource_id: str) -> IsolationProof:
        """Return the signed isolation proof (F03).

        The adapter signs with the configured key; the verifier is the
        only component that trusts it, and the key is not exposed to
        callers.

        In production mode an unsigned proof must not be presented as
        PROVEN: without a configured key the bank's isolation cannot be
        cryptographically proven, so the proof is downgraded to
        NOT_VERIFIABLE and the write is refused (REV-008-F03).
        """
        proof = _sign_proof(self._isolation_proof_unkeyed(resource_id))
        if (
            self.mode == "production"
            and not proof.proof_mac
            and proof.state is IsolationProofState.PROVEN
        ):
            return IsolationProof.not_verifiable(
                provider_id=self.provider_id,
                resource_id=resource_id,
                detail=(
                    "production mode requires a configured isolation proof key "
                    "(LIMU_ISOLATION_PROOF_KEY or "
                    "LIMU_ISOLATION_PROOF_KEY_FILE); no key is "
                    "configured, so this bank's isolation cannot be "
                    "cryptographically proven"
                ),
                metadata=dict(proof.metadata),
            )
        return proof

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
        from limu.core.domain.redaction import redact_mapping

        from .settings import llm_settings

        try:
            raw = llm_settings(mode=self.mode)
        except FileNotFoundError:
            raw = {}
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
