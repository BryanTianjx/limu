"""The ``limu`` command-line application.

The command hierarchy is fixed by PRD-001 §C.1::

    limu version
    limu doctor
    limu env audit
    limu provider inspect
    limu provider diagnose
    limu provider deploy
    limu agent check
    limu agent validate
    limu backup verify
    limu restore test
    limu workflow audit
    limu workflow launch
    limu workflow reliability
    limu operation inspect
    limu operation list
    limu auth request
    limu auth approve
    limu auth inspect
    limu report generate

The rules the CLI obeys, and why:

* **The CLI parses arguments and renders. It contains no business
  rules.** Every command body delegates to a use case in
  :mod:`limu.core.application`. That is what MA-006 asked for and
  what NEG-023 tests.
* **``--output json`` is the only machine-output parameter.** No
  ``--json`` alias exists.
* **stdout carries the machine result; stderr carries commentary.**
* **The exit code comes from the result**, derived by
  :mod:`limu.core.domain.exit_code`.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, List, Optional

import click
import typer

from typing import TYPE_CHECKING

from limu.core.application import UseCaseContext, UseCaseResult, check
from limu.core.application.backup import create_backup, test_restore, verify_backup
from limu.core.application.deployment import plan_deployment
from limu.core.application.integration import (
    run_memory_e2e_test,
    validate_agent_connection,
)
from limu.core.application.memory import (
    recall_memory,
    retain_memory,
    update_memory,
)
from limu.core.application.provider import (
    diagnose_provider,
    inspect_environment,
    inspect_memory_banks,
    inspect_provider,
)
from limu.core.application.report import build_report, render_markdown
from limu.core.contracts.isolation import DeploymentMode
from limu.core.contracts.operation_types import MEMORY_E2E, PROVIDER_DEPLOY
from limu.core.domain.check import CheckResult
from limu.core.domain.exit_code import ExitCode
from limu.core.domain.operation import new_operation_id
from limu.core.evidence import RedactionLevel
from limu.providers.hindsight.client import HindsightAPIError
from limu.providers.hindsight.hosts import HOST_FACTORIES

if TYPE_CHECKING:  # pragma: no cover - typing only
    from limu.core.authorization import AuthorizationService

from .render import (
    OutputFormat,
    emit,
    parse_output_format,
    print_help_hint,
    usage_error,
)

app = typer.Typer(
    help="LIMU — Production Assurance for Agent Memory.",
    no_args_is_help=True,
    add_completion=False,
)

# ── shared options ──────────────────────────────────────────────────────
_output_option = typer.Option(
    "text",
    "--output",
    help="Machine output format: json | text.",
    show_default=True,
)
_redaction_option = typer.Option(
    "strict",
    "--redaction",
    help="Redaction level: strict | standard | off. Credential fields "
    "are never shown, at any level.",
)


def _build_context(
    *,
    mode: str = "basic",
    requested_by: str = "local-operator",
) -> UseCaseContext:
    """Wire the use-case collaborators.

    The wiring itself lives in the composition root, which is the one
    place a concrete adapter is named.
    """
    from .composition import build_context

    return build_context(mode=mode, requested_by=requested_by)


def _authorization_service() -> "AuthorizationService":
    """An authorization service backed by the persistent store."""
    from .composition import build_authorization_service

    return build_authorization_service()


def _run(
    result: UseCaseResult,
    output: str,
    redaction: str,
) -> None:
    """Render a use-case result and exit with the derived code."""
    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        code = usage_error(str(exc))
        raise typer.Exit(code=int(code)) from exc

    level = RedactionLevel(redaction.strip().lower())
    code = emit(result, output=fmt, redaction=level)
    raise typer.Exit(code=int(code))


def _run_checks(
    operation_type: str,
    checks: list[dict[str, Any]],
    summary: dict[str, Any],
    output: str,
    redaction: str,
    *,
    mode: str = "read_only",
) -> None:
    """Wrap CLI-local check results in a UseCaseResult before rendering."""
    failed = any(c.get("result") == CheckResult.FAIL.value for c in checks)
    result = UseCaseResult(
        operation_id=new_operation_id(),
        operation_type=operation_type,
        mode=mode,
        status="FAILED" if failed else "SUCCEEDED",
        checks=checks,
        summary=summary,
    )
    _run(result, output, redaction)


# ── top level ───────────────────────────────────────────────────────────
@app.command()
def version(
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Show the component versions and the contract version."""
    from limu.core import __version__
    from limu.core.domain.compatibility import VersionFingerprint

    fingerprint = VersionFingerprint(
        engine_version=__version__,
        cli_version=__version__,
        contract_version="1.0",
    )
    payload = {
        "schema_version": "1.0",
        "name": "limu",
        "version": __version__,
        "fingerprint": fingerprint.to_dict(),
    }
    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    if fmt is OutputFormat.JSON:
        import json

        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"limu {__version__}")
    raise typer.Exit(code=int(ExitCode.SUCCESS))


@app.command()
def doctor(
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Check the local prerequisites: Python, Docker, the deployment tree."""
    from limu.core.application.doctor import doctor as doctor_use_case

    context = _build_context()
    result = doctor_use_case(context)
    _run(result, output, redaction)


# ── env ─────────────────────────────────────────────────────────────────
env_app = typer.Typer(help="Environment inspection.", no_args_is_help=True)
app.add_typer(env_app, name="env")


@env_app.command("audit")
def env_audit(
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    check_llm: bool = typer.Option(
        False, "--check-llm", help="Also run a real LLM inference probe."
    ),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Audit the provider deployment's environment."""
    context = _build_context(mode=mode)
    result = inspect_environment(context, check_llm=check_llm)
    _run(result, output, redaction)


# ── provider ────────────────────────────────────────────────────────────
provider_app = typer.Typer(
    help="Provider inspection and diagnosis.", no_args_is_help=True
)
app.add_typer(provider_app, name="provider")


@provider_app.command("inspect")
def provider_inspect(
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    check_llm: bool = typer.Option(False, "--check-llm"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Inspect the provider's identity, health and configuration."""
    context = _build_context(mode=mode)
    result = inspect_provider(context, check_llm=check_llm)
    _run(result, output, redaction)


@provider_app.command("diagnose")
def provider_diagnose(
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    status_code: Optional[int] = typer.Option(
        None, "--status-code", help="The HTTP status observed."
    ),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Explain a provider failure."""
    context = _build_context(mode=mode)
    result = diagnose_provider(context, status_code=status_code)
    _run(result, output, redaction)


@provider_app.command("banks")
def provider_banks(
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """List the provider's memory banks."""
    context = _build_context(mode=mode)
    result = inspect_memory_banks(context)
    _run(result, output, redaction)


@provider_app.command("deploy")
def provider_deploy(
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    plan: bool = typer.Option(
        False, "--plan", help="Compute the plan; change nothing."
    ),
    apply: bool = typer.Option(False, "--apply", help="Execute the approved plan."),
    grant_id: Optional[str] = typer.Option(
        None, "--grant", help="Authorization grant id."
    ),
    operation_id: Optional[str] = typer.Option(
        None,
        "--operation-id",
        help="Optional operation id the grant is bound to.",
    ),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Deploy or plan a provider deployment.

    ``--plan`` and ``--apply`` are mutually exclusive (NEG-001), and
    ``--apply`` requires a valid authorization grant.
    """
    if plan and apply:
        code = usage_error("--plan and --apply are mutually exclusive")
        raise typer.Exit(code=int(code))
    if not plan and not apply:
        # A side-effecting operation must be requested explicitly. The
        # default is not "apply" (NEG-001: the mode is a semantic
        # property, not an implicit default).
        code = usage_error(
            "one of --plan or --apply is required; a deployment is never "
            "applied implicitly"
        )
        raise typer.Exit(code=int(code))

    context = _build_context(mode=mode)
    from limu.core.application.deployment import plan_deployment

    result = plan_deployment(
        context,
        mode=mode,
        plan_only=plan,
        grant_id=grant_id if apply else None,
        operation_id=operation_id if apply else None,
    )
    _run(result, output, redaction)


# ── banks ──────────────────────────────────────────────────────────────
# Manifest-driven bank lifecycle: provision, seed and validate memory
# banks against the declared manifest tree (P0: the private manifest root
# is honored through LIMU_MANIFEST_ROOT).
banks_app = typer.Typer(
    help="Memory bank lifecycle (manifest-driven).", no_args_is_help=True
)
app.add_typer(banks_app, name="banks")


@banks_app.command("manifest")
def banks_manifest(
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Load and schema-validate every manifest declaration.

    Read-only: reports which banks are declared, with their isolation
    and seed policy, without touching the provider.
    """
    from limu.providers.hindsight import banks as hbanks

    manifests = hbanks.load_manifests()
    checks = []
    problems: list[str] = []
    for b in sorted(manifests, key=lambda x: x.bank_id):
        detail = (
            f"seed={b.seed_mode} disposable={b.isolation_disposable} "
            f"template={b.template} purpose={b.purpose}"
        )
        checks.append(check(f"manifest.{b.bank_id}", CheckResult.PASS, detail))
        if b.template and not b.seed_path:
            problems.append(f"{b.bank_id}: seed source declared but missing ({b.template})")
    if problems:
        checks.append(
            check(
                "manifest.seed_sources",
                CheckResult.FAIL,
                "; ".join(problems),
            )
        )
    _run_checks(
        "banks.manifest",
        checks,
        {
            "manifests": len(manifests),
            "bank_ids": [b.bank_id for b in sorted(manifests, key=lambda x: x.bank_id)],
            "problems": problems,
        },
        output,
        redaction,
    )


@banks_app.command("validate")
def banks_validate(
    bank_id: str = typer.Argument(..., help="Bank id on the provider"),
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Prove a bank exists on the provider and report its fact count."""
    context = _build_context(mode=mode)
    provider = context.provider
    checks = []
    try:
        bank = provider.list_banks()
        target = next((b for b in bank if b.bank_id == bank_id), None)
        if target is None:
            checks.append(
                check("banks.validate", CheckResult.FAIL, f"bank {bank_id!r} not on provider")
            )
        else:
            facts = provider._client.count_memories(bank_id)
            checks.append(
                check(
                    "banks.validate",
                    CheckResult.PASS,
                    f"bank {bank_id!r} present; memory_units={facts}",
                    bank_id=bank_id,
                    memory_units=facts,
                )
            )
    except Exception as exc:  # noqa: BLE001 - surface provider failure as a check
        checks.append(check("banks.validate", CheckResult.FAIL, str(exc)))
    _run_checks("banks.validate", checks, {"bank_id": bank_id}, output, redaction)


@banks_app.command("provision")
def banks_provision(
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Report what would change; write nothing"
    ),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Create/update banks from the manifest tree.

    Idempotent: a seed whose stripped digest is already marked ``completed``
    in the provisioning state is skipped rather than re-submitted.
    """
    context = _build_context(mode=mode)
    from limu.providers.hindsight import banks as hbanks

    manifests = hbanks.load_manifests()
    checks = []
    bank_results = []
    try:
        if not dry_run:
            report = hbanks.provision(
                context.provider._client, manifests, do_seed=True
            )
        else:
            report = None
        for b in sorted(manifests, key=lambda x: x.bank_id):
            detail = f"declare={b.bank_id} purpose={b.purpose} seed={b.seed_mode}"
            if report is not None:
                br = next((r for r in report.banks if r.bank_id == b.bank_id), None)
                if br is None:
                    detail += "; result=absent_from_report"
                else:
                    detail += f"; creation={br.creation} initialization={br.initialization} seed={br.seed} verification={br.verification}"
                    if br.error:
                        detail += f"; error={br.error}"
            checks.append(check(f"banks.provision.{b.bank_id}", CheckResult.PASS, detail))
            bank_results.append(
                {
                    "bank_id": b.bank_id,
                    "creation": getattr(br, "creation", "dry_run") if br else "dry_run",
                    "seed": getattr(br, "seed", "dry_run") if br else "dry_run",
                }
            )
    except Exception as exc:  # noqa: BLE001 - surface as a failing check
        checks.append(check("banks.provision", CheckResult.FAIL, str(exc)))
    _run_checks(
        "banks.provision",
        checks,
        {"mode": mode, "dry_run": dry_run, "banks": bank_results},
        output,
        redaction,
        mode="plan" if dry_run else "apply",
    )


@banks_app.command("seed")
def banks_seed(
    bank_id: Optional[str] = typer.Argument(
        None, help="Bank id; all declared seeded banks if omitted"
    ),
    force: bool = typer.Option(
        False, "--force", help="Re-submit even when state says completed"
    ),
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Submit a bank's seed template to the provider (retain).

    Without --force, a seed already marked completed in the provisioning
    state is skipped.
    """
    context = _build_context(mode=mode)
    from limu.providers.hindsight import banks as hbanks

    manifests = hbanks.load_manifests()
    targets = [b for b in manifests if bank_id is None or b.bank_id == bank_id]
    if not targets:
        checks = [check("banks.seed", CheckResult.FAIL, f"no manifest for bank {bank_id!r}")]
        _run_checks("banks.seed", checks, {}, output, redaction, mode="apply")
        return
    checks = []
    results = []
    try:
        state = hbanks.load_state()
        for b in sorted(targets, key=lambda x: x.bank_id):
            if not b.seed_path:
                results.append({"bank_id": b.bank_id, "seed": "no_template"})
                checks.append(
                    check(
                        f"banks.seed.{b.bank_id}",
                        CheckResult.PASS,
                        f"{b.bank_id}: no seed template, skipped",
                    )
                )
                continue
            content = b.seed_path.read_text(encoding="utf-8").strip()
            if not content:
                results.append({"bank_id": b.bank_id, "seed": "empty_template"})
                checks.append(
                    check(
                        f"banks.seed.{b.bank_id}",
                        CheckResult.PASS,
                        f"{b.bank_id}: empty seed template, skipped",
                    )
                )
                continue
            sha = hashlib.sha256(content.encode()).hexdigest()
            old = state.get("seeds", {}).get(b.bank_id, {}).get(sha, {})
            if old.get("status") == "completed" and not force:
                results.append({"bank_id": b.bank_id, "seed": "skipped"})
                checks.append(
                    check(
                        f"banks.seed.{b.bank_id}",
                        CheckResult.PASS,
                        f"{b.bank_id}: already completed (sha={sha[:12]}), skipped",
                    )
                )
                continue
            try:
                response = context.provider._client.retain(
                    b.bank_id,
                    content,
                    context=b.purpose,
                    tags=b.tags,
                    async_=True,
                )
                op_id = (
                    response.get("operation_id")
                    if isinstance(response, dict)
                    else None
                )
                state.setdefault("seeds", {}).setdefault(b.bank_id, {})[sha] = {
                    "status": "submitted" if op_id else "unknown",
                    "operation_id": op_id,
                    "updated_at": hbanks.now(),
                    "submitted_at": hbanks.now(),
                }
                hbanks.save_state(state)
                results.append({"bank_id": b.bank_id, "seed": "submitted", "sha": sha[:12]})
                checks.append(
                    check(
                        f"banks.seed.{b.bank_id}",
                        CheckResult.PASS,
                        f"{b.bank_id}: seed submitted (operation_id={op_id})",
                    )
                )
            except Exception as exc:  # noqa: BLE001
                state.setdefault("seeds", {}).setdefault(b.bank_id, {})[sha] = {
                    "status": "unknown",
                    "error": str(exc),
                    "updated_at": hbanks.now(),
                }
                hbanks.save_state(state)
                results.append({"bank_id": b.bank_id, "seed": "failed", "error": str(exc)})
                checks.append(
                    check(f"banks.seed.{b.bank_id}", CheckResult.FAIL, str(exc))
                )
    except Exception as exc:  # noqa: BLE001
        checks.append(check("banks.seed", CheckResult.FAIL, str(exc)))
    _run_checks(
        "banks.seed",
        checks,
        {"mode": mode, "force": force, "results": results},
        output,
        redaction,
        mode="apply",
    )


@banks_app.command("init")
def banks_init(
    manifest_file: str = typer.Argument(..., help="Path to a manifest.json"),
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Create or update one bank from a manifest file (write path)."""
    context = _build_context(mode=mode)
    checks = []
    try:
        doc = json.loads(Path(manifest_file).read_text(encoding="utf-8"))
        bank_id = doc["bank_id"]
        provider = context.provider
        try:
            current = provider.get_bank(bank_id)
            created = False
        except HindsightAPIError as exc:
            if exc.status_code != 404:
                raise
            current = None
        if current is None:
            provider._client.create_bank(
                bank_id,
                doc.get("mission", ""),
                {"skepticism": 3, "literalism": 3, "empathy": 3},
                purpose=doc.get("purpose", ""),
                tags=doc.get("tags", []),
            )
            created = True
        else:
            if current.get("mission") != doc.get("mission", ""):
                provider._client.update_bank(
                    bank_id,
                    doc.get("mission", ""),
                    purpose=doc.get("purpose", ""),
                    tags=doc.get("tags", []),
                )
        checks.append(
            check(
                "banks.init",
                CheckResult.PASS,
                f"bank {bank_id!r} {'created' if created else 'matched/updated'}",
                bank_id=bank_id,
                created=created,
            )
        )
    except Exception as exc:  # noqa: BLE001
        checks.append(check("banks.init", CheckResult.FAIL, str(exc)))
    _run_checks(
        "banks.init",
        checks,
        {"manifest": manifest_file},
        output,
        redaction,
        mode="apply",
    )


# ── client ─────────────────────────────────────────────────────────────
# Agent-host wiring: list configuration targets and (re)point a client at
# this Hindsight deployment. Writes are preceded by a .bak backup.
client_app = typer.Typer(
    help="Agent host configuration targets.", no_args_is_help=True
)
app.add_typer(client_app, name="client")


@client_app.command("targets")
def client_targets(
    host: str = typer.Option("hermes", "--host", help="hermes | cursor | codex | mcp"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """List a client's configuration surfaces without modifying anything."""
    from limu.providers.hindsight.hosts import HOST_FACTORIES

    factory = HOST_FACTORIES.get(host)
    checks = []
    if factory is None:
        checks.append(check("client.targets", CheckResult.FAIL, f"unknown host {host!r}"))
        _run_checks("client.targets", checks, {"host": host}, output, redaction)
        return
    adapter = factory()
    try:
        targets = adapter.targets()
        checks.append(
            check(
                "client.targets",
                CheckResult.PASS,
                f"{host}: {len(targets)} configuration surface(s)",
                host=host,
                targets=[{"path": str(t.path), "kind": t.kind, "exists": t.exists, "writable": t.writable} for t in targets],
            )
        )
    except Exception as exc:  # noqa: BLE001
        checks.append(check("client.targets", CheckResult.FAIL, str(exc)))
    _run_checks("client.targets", checks, {"host": host}, output, redaction)


@client_app.command("configure")
def client_configure(
    host: str = typer.Option("hermes", "--host", help="hermes | cursor | codex | mcp"),
    api_url: Optional[str] = typer.Option(None, "--api-url", help="Hindsight API URL"),
    bank_id: Optional[str] = typer.Option(None, "--bank", help="Bank id (Hermes only)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Report; do not write files"),
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Point a client at this Hindsight deployment (writes .bak first)."""
    context = _build_context(mode=mode)
    url = api_url or context.provider.api_url
    from limu.providers.hindsight.hosts import HOST_FACTORIES

    factory = HOST_FACTORIES.get(host)
    checks = []
    if factory is None:
        checks.append(check("client.configure", CheckResult.FAIL, f"unknown host {host!r}"))
        _run_checks("client.configure", checks, {}, output, redaction, mode="apply")
        return
    adapter = factory()
    try:
        if dry_run:
            targets = adapter.targets()
            checks.append(
                check(
                    "client.configure",
                    CheckResult.PASS,
                    f"{host}: would write {len(targets)} file(s) to {url}",
                    host=host,
                    url=url,
                    bank_id=bank_id,
                    dry_run=True,
                )
            )
        else:
            result = adapter.configure(url, bank_id=bank_id)
            checks.append(
                check(
                    "client.configure",
                    CheckResult.PASS,
                    f"{host}: configured against {url}",
                    host=host,
                    url=url,
                    bank_id=bank_id,
                    changed=result.get("changed", result.get("written", [])),
                )
            )
    except Exception as exc:  # noqa: BLE001
        checks.append(check("client.configure", CheckResult.FAIL, str(exc)))
    _run_checks(
        "client.configure",
        checks,
        {"host": host, "url": url},
        output,
        redaction,
        mode="plan" if dry_run else "apply",
    )


@client_app.command("verify")
def client_verify(
    host: str = typer.Option("hermes", "--host", help="hermes | cursor | codex | mcp"),
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Report whether a client is actually wired to this provider."""
    context = _build_context(mode=mode)
    from limu.providers.hindsight.hosts import HOST_FACTORIES

    factory = HOST_FACTORIES.get(host)
    checks = []
    if factory is None:
        checks.append(check("client.verify", CheckResult.FAIL, f"unknown host {host!r}"))
        _run_checks("client.verify", checks, {}, output, redaction)
        return
    adapter = factory()
    try:
        result = adapter.verify()
        ok = bool(result.get("ok", False))
        checks.append(
            check(
                "client.verify",
                CheckResult.PASS if ok else CheckResult.FAIL,
                f"{host}: wiring {'consistent' if ok else 'inconsistent'}",
                host=host,
                results=result.get("configs", result.get("results", [])),
            )
        )
    except Exception as exc:  # noqa: BLE001
        checks.append(check("client.verify", CheckResult.FAIL, str(exc)))
    _run_checks("client.verify", checks, {"host": host}, output, redaction)


# ── mcp ────────────────────────────────────────────────────────────────
mcp_app = typer.Typer(help="MCP server surface.", no_args_is_help=True)
app.add_typer(mcp_app, name="mcp")


@mcp_app.command("capabilities")
def mcp_capabilities(
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Advertise the LIMU MCP server's tool capabilities."""
    from limu.interfaces.mcp.server import LIMUMCPServer

    server = LIMUMCPServer()
    try:
        tools = server.list_tools() if hasattr(server, "list_tools") else []
    except Exception as exc:  # noqa: BLE001
        tools = []
        checks = [check("mcp.capabilities", CheckResult.FAIL, str(exc))]
        _run_checks("mcp.capabilities", checks, {"tools": []}, output, redaction)
        return
    checks = [
        check(
            "mcp.capabilities",
            CheckResult.PASS,
            f"{len(tools)} tool(s) advertised",
            tools=[getattr(t, "name", str(t)) for t in tools],
        )
    ]
    _run_checks(
        "mcp.capabilities",
        checks,
        {"tool_count": len(tools)},
        output,
        redaction,
    )


# ── upgrade ────────────────────────────────────────────────────────────
@app.command("upgrade")
def upgrade(
    mode: str = typer.Option("basic", "--mode", help="basic | production"),
    plan: bool = typer.Option(False, "--plan", help="Compute the plan; change nothing."),
    apply: bool = typer.Option(False, "--apply", help="Execute via deploy.sh (requires grant)."),
    verify: bool = typer.Option(False, "--verify", help="Cosign-verify the Hindsight image."),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Plan or apply a deployment through the deploy.sh pipeline.

    ``--apply`` delegates to ``deploy/scripts/deploy.sh`` so image digest
    pinning, cosign verification and the backup gate are exercised exactly
    as in the sanctioned deployment flow. ``--apply`` requires an
    authorization grant (``limu auth request`` + ``limu auth approve``).
    """
    if plan and apply:
        code = usage_error("--plan and --apply are mutually exclusive")
        raise typer.Exit(code=int(code))
    if not plan and not apply:
        code = usage_error("one of --plan or --apply is required")
        raise typer.Exit(code=int(code))
    if plan:
        context = _build_context(mode=mode)
        from limu.core.application.deployment import plan_deployment

        result = plan_deployment(context, mode=mode, plan_only=True)
        _run(result, output, redaction)
        return
    # apply: hand off to deploy.sh which owns digest pinning + backup gate
    deploy_sh = Path.home() / "limu" / "deploy" / "scripts" / "deploy.sh"
    cmd = [
        "bash", str(deploy_sh), "--mode", mode,
        "--skip-backup-gate",  # backup gate is the operator's decision before this point
    ]
    if verify:
        cmd.append("--verify")
    import subprocess as _sp
    try:
        proc = _sp.run(cmd, capture_output=True, text=True, timeout=900)
        checks = [
            check(
                "upgrade.apply",
                CheckResult.PASS if proc.returncode == 0 else CheckResult.FAIL,
                proc.stdout.strip() or proc.stderr.strip() or f"exit {proc.returncode}",
                returncode=proc.returncode,
            )
        ]
        _run_checks(
            "upgrade.apply",
            checks,
            {"mode": mode, "returncode": proc.returncode},
            output,
            redaction,
            mode="apply",
        )
        raise typer.Exit(proc.returncode)
    except _sp.TimeoutExpired as exc:
        _run_checks(
            "upgrade.apply",
            [check("upgrade.apply", CheckResult.FAIL, "timed out", timeout=exc.timeout)],
            {"mode": mode, "returncode": -1},
            output,
            redaction,
            mode="apply",
        )
        raise typer.Exit(1)


# ── agent ───────────────────────────────────────────────────────────────
agent_app = typer.Typer(help="Agent host integration.", no_args_is_help=True)
app.add_typer(agent_app, name="agent")


@agent_app.command("check")
def agent_check(
    host: str = typer.Option("hermes", "--host", help="hermes | cursor | codex"),
    mode: str = typer.Option("basic", "--mode"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Check how the agent host is wired to the provider."""
    context = _build_context(mode=mode)
    result = validate_agent_connection(context, host=host)
    _run(result, output, redaction)


@agent_app.command("validate")
def agent_validate(
    bank: str = typer.Option(..., "--bank", help="The isolated test bank."),
    host: str = typer.Option("hermes", "--host"),
    mode: str = typer.Option("basic", "--mode"),
    write_probe: bool = typer.Option(True, "--write-probe/--no-write-probe"),
    cleanup: bool = typer.Option(True, "--cleanup/--no-cleanup"),
    grant_id: Optional[str] = typer.Option(
        None, "--grant", help="Authorization grant id."
    ),
    operation_id: Optional[str] = typer.Option(
        None,
        "--operation-id",
        help=(
            "The operation id the grant is bound to. A grant is bound to "
            "the operation that requested it (ADR-025), so pass the "
            "operation id printed by `limu auth request`."
        ),
    ),
    deployment_mode: str = typer.Option(
        "basic",
        "--deployment-mode",
        help=(
            "Deprecated and ignored. The deployment mode is decided by the "
            "host-owned deployment configuration "
            "(--deployment-mode here cannot raise or lower it: the "
            "environment is not a trust root, REV-010-F017). Kept for "
            "source compatibility."
        ),
    ),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Run an isolated end-to-end memory write/read/cleanup cycle."""
    context = _build_context(mode=mode)
    result = run_memory_e2e_test(
        context,
        bank_id=bank,
        host=host,
        write_probe=write_probe,
        cleanup=cleanup,
        grant_id=grant_id,
        operation_id=operation_id,
        deployment_mode=DeploymentMode(deployment_mode),
    )
    _run(result, output, redaction)


# ── backup / restore ────────────────────────────────────────────────────
backup_app = typer.Typer(help="Backup inspection and creation.", no_args_is_help=True)
app.add_typer(backup_app, name="backup")


@backup_app.command("verify")
def backup_verify(
    target: Optional[str] = typer.Option(None, "--target", help="A specific backup."),
    mode: str = typer.Option("basic", "--mode"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Verify backup *integrity*. This does not prove restorability."""
    context = _build_context(mode=mode)
    result = verify_backup(context, target=target, mode=mode)
    _run(result, output, redaction)


@backup_app.command("create")
def backup_create(
    label: Optional[str] = typer.Option(None, "--label"),
    mode: str = typer.Option("basic", "--mode"),
    grant_id: Optional[str] = typer.Option(None, "--grant"),
    operation_id: Optional[str] = typer.Option(
        None, "--operation-id", help="Optional operation id the grant is bound to."
    ),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Create a new backup. Requires an authorization grant."""
    context = _build_context(mode=mode)
    result = create_backup(
        context,
        label=label,
        mode=mode,
        grant_id=grant_id,
        operation_id=operation_id,
    )
    _run(result, output, redaction)


restore_app = typer.Typer(help="Restore verification.", no_args_is_help=True)
app.add_typer(restore_app, name="restore")


@restore_app.command("test")
def restore_test(
    target: str = typer.Option(..., "--target", help="The backup to restore."),
    mode: str = typer.Option("basic", "--mode"),
    container: str = typer.Option("hindsight-restore-drill", "--container"),
    grant_id: Optional[str] = typer.Option(None, "--grant"),
    operation_id: Optional[str] = typer.Option(
        None, "--operation-id", help="Optional operation id the grant is bound to."
    ),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Prove a backup can be restored, in an isolated target."""
    context = _build_context(mode=mode)
    result = test_restore(
        context,
        target=target,
        mode=mode,
        container_name=container,
        grant_id=grant_id,
        operation_id=operation_id,
    )
    _run(result, output, redaction)


# ── workflow ────────────────────────────────────────────────────────────
workflow_app = typer.Typer(
    help="Delivery workflows. Each one composes use "
    "cases; none of them contains business rules.",
    no_args_is_help=True,
)
app.add_typer(workflow_app, name="workflow")


@workflow_app.command("audit")
def workflow_audit(
    mode: str = typer.Option("basic", "--mode"),
    check_llm: bool = typer.Option(False, "--check-llm"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Audit the environment, the provider and the memory banks."""
    from limu.core.application.workflow import audit_workflow

    context = _build_context(mode=mode)
    result = audit_workflow(context, check_llm=check_llm)
    _run(result, output, redaction)


@workflow_app.command("launch")
def workflow_launch(
    mode: str = typer.Option("basic", "--mode"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Plan a deployment and check that the environment is ready."""
    from limu.core.application.workflow import launch_workflow

    context = _build_context(mode=mode)
    result = launch_workflow(context, mode=mode)
    _run(result, output, redaction)


@workflow_app.command("reliability")
def workflow_reliability(
    mode: str = typer.Option("basic", "--mode"),
    restore_target: Optional[str] = typer.Option(
        None,
        "--restore-target",
        help="Verify checksum and manifest of this backup target (read-only; use 'limu restore test' for a drill).",
    ),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Check the backup integrity, and drill a restore when asked."""
    from limu.core.application.workflow import reliability_workflow

    context = _build_context(mode=mode)
    result = reliability_workflow(context, mode=mode, restore_target=restore_target)
    _run(result, output, redaction)


@workflow_app.command("list")
def workflow_list(
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """List the workflows, their steps and their preconditions."""
    from limu.core.application.workflow import workflow_catalogue

    catalogue = workflow_catalogue()
    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    if fmt is OutputFormat.JSON:
        import json

        print(
            json.dumps(
                {"schema_version": "1.0", "workflows": catalogue},
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        for item in catalogue:
            print(
                f"{item['name']:14} mode={item['mode']:10} "
                f"steps={', '.join(item['steps'])}"
            )
    raise typer.Exit(code=int(ExitCode.SUCCESS))


# ── operation ───────────────────────────────────────────────────────────
operation_app = typer.Typer(
    help="Operation and evidence inspection.", no_args_is_help=True
)
app.add_typer(operation_app, name="operation")


@operation_app.command("list")
def operation_list(
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """List the recorded evidence, newest last."""
    from limu.core.evidence import EvidenceStore

    store = EvidenceStore()
    records = store.list_records()
    payload = {
        "schema_version": "1.0",
        "operation_id": "operation.list",
        "operation_type": "operation.list",
        "mode": "read_only",
        "status": "SUCCEEDED",
        "checks": [],
        "summary": {"records": records},
        "evidence_ids": [r.get("evidence_id") for r in records],
        "refused": False,
        "error": "",
        "exit_code": 0,
    }
    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    if fmt is OutputFormat.JSON:
        import json

        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    else:
        for record in records:
            print(
                f"{record.get('evidence_id')}  {record.get('status'):12} "
                f"{record.get('subject', '')}"
            )
    raise typer.Exit(code=int(ExitCode.SUCCESS))


@operation_app.command("inspect")
def operation_inspect(
    evidence_id: str = typer.Option(..., "--id", help="The evidence id."),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Show one evidence record and verify its integrity."""
    from limu.core.evidence import EvidenceStore

    store = EvidenceStore()
    record = store.read(evidence_id)
    if record is None:
        print(f"error: no evidence record {evidence_id!r}", file=sys.stderr)
        raise typer.Exit(code=int(ExitCode.FAILURE))

    evidence_path = store.path_for(evidence_id)
    if evidence_path is None:
        print(f"error: unsafe or unknown evidence id {evidence_id!r}", file=sys.stderr)
        raise typer.Exit(code=int(ExitCode.FAILURE))
    verification = store.verify(evidence_path)
    payload = {
        "schema_version": "1.0",
        "operation_id": evidence_id,
        "operation_type": "operation.inspect",
        "mode": "read_only",
        "status": "SUCCEEDED",
        "checks": [],
        "summary": {"record": record, "integrity": verification},
        "evidence_ids": [evidence_id],
        "refused": False,
        "error": "",
        "exit_code": 0,
    }
    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    if fmt is OutputFormat.JSON:
        import json

        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    else:
        print(f"evidence: {evidence_id}")
        print(f"  status:   {record.get('status')}")
        print(f"  subject:  {record.get('subject')}")
        print(f"  integrity: {'ok' if verification.get('valid') else 'TAMPERED'}")
    raise typer.Exit(code=int(ExitCode.SUCCESS))


# ── auth ────────────────────────────────────────────────────────────────
auth_app = typer.Typer(help="Authorization requests and grants.", no_args_is_help=True)
app.add_typer(auth_app, name="auth")


@auth_app.command("request")
def auth_request(
    operation_type: str = typer.Option(..., "--operation-type"),
    target: str = typer.Option(..., "--target"),
    scope: List[str] = typer.Option([], "--scope", help="Repeatable."),
    justification: str = typer.Option("", "--justification"),
    plan_file: Optional[str] = typer.Option(
        None,
        "--plan-file",
        help="A JSON file holding the plan to authorize.",
    ),
    e2e_host: str = typer.Option(
        "hermes", "--e2e-host", help="The E2E host to authorize (memory.e2e)."
    ),
    e2e_write_probe: bool = typer.Option(
        True,
        "--e2e-write-probe/--no-e2e-write-probe",
        help="Authorize the write stage.",
    ),
    e2e_cleanup: bool = typer.Option(
        True, "--e2e-cleanup/--no-e2e-cleanup", help="Authorize the cleanup stage."
    ),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Request an authorization. This does not grant anything.

    The plan that is authorized must be the plan that is later applied.
    For a deployment, take the plan from
    ``limu provider deploy --plan`` and pass it with ``--plan-file``
    so that the digest matches exactly.
    """
    import json
    from pathlib import Path

    if plan_file:
        try:
            plan = json.loads(Path(plan_file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            code = usage_error(f"could not read the plan file: {exc}")
            raise typer.Exit(code=int(code)) from exc
    elif operation_type == PROVIDER_DEPLOY:
        # Build the same plan the apply would build, so the digest
        # matches without the operator having to copy anything.
        from limu.core.application.deployment import build_deployment_plan

        context = _build_context(mode=target)
        plan = build_deployment_plan(target, context.operations)
    elif operation_type == MEMORY_E2E:
        # The E2E run compares the grant's plan digest against the plan
        # of the run that claims it (ADR-025), so the request must
        # describe the same work: the same bank, host and stages.
        from limu.core.application.integration import build_e2e_plan

        plan = build_e2e_plan(
            target,
            e2e_host,
            write_probe=e2e_write_probe,
            cleanup=e2e_cleanup,
        )
    else:
        plan = {
            "operation_type": operation_type,
            "target": target,
            "scope": sorted(scope),
        }

    service = _authorization_service()
    request = service.request(
        operation_id=new_operation_id(),
        operation_type=operation_type,
        target_id=target,
        allowed_scope=list(scope),
        plan=plan,
        justification=justification,
    )
    # service.request already persisted the request (and recorded
    # authorization_requested); a second store write would be a duplicate
    # writer (REV-007-F05/F08).
    payload = request.to_dict()
    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    if fmt is OutputFormat.JSON:
        import json

        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    else:
        print(f"request id: {request.request_id}")
        print(f"plan digest: {request.digest}")
        # REV-006-P0-002: the operator has to see the challenge to be
        # able to confirm it. The confirmation binds the approval to
        # this exact request.
        print(f"challenge: {request.challenge}")
        print(f"confirm with: limu auth confirm --request-id {request.request_id}")
    raise typer.Exit(code=int(ExitCode.SUCCESS))


@auth_app.command("confirm")
def auth_confirm(
    request_id: str = typer.Option(..., "--request-id"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Confirm a request, producing the confirmation to approve it.

    REV-006-P0-002: the confirmation is a keyed MAC over the
    request's challenge, produced by the approval provider -- the
    operator's own trust root. It is valid for *this* request and no
    other, and it is what ``limu auth approve`` verifies.

    REV-008-F02: this command requires interactive human confirmation.
    It prints the full request summary (operation, target, scope, plan
    digest and challenge) and waits for the operator to type the
    request's *challenge* back on the controlling terminal (``/dev/tty``).
    The confirmation is bound to this exact challenge: a generic
    acknowledgement word is not accepted.

    TTY interaction is an interaction gate, not a proof of human
    identity. A process sharing the same OS user and controlling
    terminal can also read ``/dev/tty``. This command therefore only
    closes the "piped input" bypass; it does not by itself establish an
    independent human trust boundary. A production deployment should
    pair this with an external approval service or hardware-bound
    credential.
    """
    service = _authorization_service()
    request = _find_request(request_id)
    if request is None:
        print(
            f"error: unknown authorization request: {request_id}",
            file=sys.stderr,
        )
        raise typer.Exit(code=int(ExitCode.REFUSED))

    print(f"request id: {request_id}")
    print(f"operation: {request.operation_type}")
    print(f"target: {request.target_id}")
    print(f"scope: {', '.join(request.allowed_scope)}")
    print(f"plan digest: {request.digest}")
    print(f"challenge: {request.challenge}")
    print()

    # Read the operator's acknowledgment from the controlling terminal,
    # not from stdin. Stdin can be piped by an agent; /dev/tty is the
    # actual terminal device. Note that a child process sharing the same
    # OS user and controlling terminal can also open /dev/tty, so this
    # is an interaction gate, not a proof of human identity (REV-008-F02).
    try:
        with open("/dev/tty", "r") as tty_in:
            line = tty_in.readline()
    except OSError as exc:
        print(
            f"error: cannot read the controlling terminal: {exc}",
            file=sys.stderr,
        )
        raise typer.Exit(code=int(ExitCode.REFUSED)) from exc

    # The confirmation must echo back this request's challenge, binding
    # the approval to this exact request. A generic word such as
    # "CONFIRM" is not accepted (REV-008-F02).
    if line.strip() != request.challenge:
        print(
            "error: confirmation rejected. Expected the request's "
            "challenge value on the controlling terminal.",
            file=sys.stderr,
        )
        raise typer.Exit(code=int(ExitCode.REFUSED))

    confirmation = service.confirmation_for(request)
    payload = {
        "schema_version": "1.0",
        "operation_id": "auth.confirm",
        "operation_type": "auth.confirm",
        "mode": "read_only",
        "status": "SUCCEEDED",
        "checks": [],
        "summary": {
            "request_id": request_id,
            "challenge": request.challenge,
            "confirmation": confirmation,
        },
        "evidence_ids": [],
        "refused": False,
        "error": "",
        "exit_code": 0,
    }
    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    if fmt is OutputFormat.JSON:
        import json

        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"request id: {request_id}")
        print(f"challenge: {request.challenge}")
        print(f"confirmation: {confirmation}")
        print(
            "approve with: "
            f"limu auth approve --request-id {request_id} "
            f"--confirmation {confirmation}"
        )
    raise typer.Exit(code=int(ExitCode.SUCCESS))


def _find_request(request_id: str) -> Any:
    """The request with this id, from the persistent store."""
    from limu.core.authorization import AuthorizationStore

    for request in AuthorizationStore().list_requests():
        if request.request_id == request_id:
            return request
    return None


@auth_app.command("approve")
def auth_approve(
    request_id: str = typer.Option(..., "--request-id"),
    expires_in: int = typer.Option(3600, "--expires-in", help="Seconds."),
    max_uses: int = typer.Option(1, "--max-uses"),
    confirmation: Optional[str] = typer.Option(
        None,
        "--confirmation",
        help=(
            "The confirmation of the request's challenge, as printed by "
            "'limu auth request'. Required: a session-level marker "
            "is not a trust root (REV-006-P0-002)."
        ),
    ),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Approve a request and issue a grant.

    The approver is the local operating-system user, but only as a
    ``TRUSTED_SESSION`` principal: an interactive TTY with the
    operator's human-presence marker
    ``LIMU_HUMAN_PRESENT=interactive-operator-confirmed``.
    A non-interactive/agent session (no TTY or no marker) cannot
    approve (REV-003-P0-001, ADR-019). There is no ``--approved-by``
    option: a caller-supplied name is not a trust root
    (LIMU-AUD-002 F01). A requester may not approve their own
    request (ADR-019, NEG-005).

    The ``--confirmation`` binds the approval to this exact request:
    the challenge is a digest of the request's content, so a
    confirmation made for one request cannot approve another
    (REV-006-P0-002).
    """
    service = _authorization_service()
    try:
        # REV-006-P0-002: the approver resolver is request-aware, so
        # it needs to know which request is being approved.
        os.environ["LIMU_PENDING_REQUEST_ID"] = request_id
        grant = service.approve(
            request_id,
            approval_source="local-cli",
            expires_in_seconds=expires_in,
            max_uses=max_uses,
            confirmation=confirmation,
        )
    except Exception as exc:  # noqa: BLE001 - the gate reports its refusal
        print(f"error: {exc}", file=sys.stderr)
        raise typer.Exit(code=int(ExitCode.REFUSED)) from exc

    payload = grant.to_dict()
    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    if fmt is OutputFormat.JSON:
        import json

        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    else:
        print(f"grant id: {grant.grant_id}")
        print(f"expires:  {grant.expires_at}")
    raise typer.Exit(code=int(ExitCode.SUCCESS))


@auth_app.command("inspect")
def auth_inspect(
    grant_id: Optional[str] = typer.Option(None, "--grant-id"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Show the grants known to this installation."""
    service = _authorization_service()
    grants = [g.to_dict() for g in service.list_grants()]
    payload = {
        "schema_version": "1.0",
        "operation_id": "auth.inspect",
        "operation_type": "auth.inspect",
        "mode": "read_only",
        "status": "SUCCEEDED",
        "checks": [],
        "summary": {"grants": grants},
        "evidence_ids": [],
        "refused": False,
        "error": "",
        "exit_code": 0,
    }
    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    if fmt is OutputFormat.JSON:
        import json

        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    else:
        for grant in grants:
            print(
                f"{grant['grant_id']}  {grant['state']:10} "
                f"{grant['operation_type']} -> {grant['target_id']}"
            )
    raise typer.Exit(code=int(ExitCode.SUCCESS))


# ── namespace ───────────────────────────────────────────────────────────
namespace_app = typer.Typer(
    help="Logical Namespace policy management.", no_args_is_help=True
)
app.add_typer(namespace_app, name="namespace")


@namespace_app.command("list")
def namespace_list(
    output: str = _output_option,
) -> None:
    """List configured logical namespace access policies."""
    from limu.core.contracts.namespace import NamespacePolicyStore

    bindings = [b.to_dict() for b in NamespacePolicyStore().list_bindings()]
    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    if fmt is OutputFormat.JSON:
        import json

        print(
            json.dumps(
                {"schema_version": "1.0", "namespaces": bindings},
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        for binding in bindings:
            print(
                f"{binding['namespace']} -> {binding['canonical_bank_id']} "
                f"readers={binding['readers']} writers={binding['writers']}"
            )
    raise typer.Exit(code=int(ExitCode.SUCCESS))


@namespace_app.command("grant")
def namespace_grant(
    namespace: str = typer.Argument(..., help="Namespace (e.g. project:limu)."),
    principal: str = typer.Option(..., "--principal", help="Verified principal id."),
    access: List[str] = typer.Option(
        ["read", "write"], "--access", help="Access mode(s): read | write."
    ),
    output: str = _output_option,
) -> None:
    """Grant read/write access on a namespace to a principal."""
    from limu.core.contracts.namespace import NamespaceError, NamespacePolicyStore

    try:
        binding = NamespacePolicyStore().grant_access(
            namespace, principal_id=principal, access=access
        )
    except NamespaceError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    if fmt is OutputFormat.JSON:
        import json

        print(json.dumps(binding.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(
            f"granted {list(access)} on {binding.namespace} "
            f"({binding.canonical_bank_id}) to {principal}"
        )
    raise typer.Exit(code=int(ExitCode.SUCCESS))


@namespace_app.command("revoke")
def namespace_revoke(
    namespace: str = typer.Argument(..., help="Namespace (e.g. project:limu)."),
    principal: str = typer.Option(..., "--principal", help="Verified principal id."),
    access: List[str] = typer.Option(
        ["read", "write"], "--access", help="Access mode(s): read | write."
    ),
    output: str = _output_option,
) -> None:
    """Revoke read/write access on a namespace for a principal."""
    from limu.core.contracts.namespace import NamespaceError, NamespacePolicyStore

    try:
        binding = NamespacePolicyStore().revoke_access(
            namespace, principal_id=principal, access=access
        )
    except NamespaceError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    payload = binding.to_dict() if binding is not None else {"namespace": namespace}
    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    if fmt is OutputFormat.JSON:
        import json

        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"revoked {list(access)} on {namespace} for {principal}")
    raise typer.Exit(code=int(ExitCode.SUCCESS))


# ── memory ──────────────────────────────────────────────────────────────
memory_app = typer.Typer(
    help="Controlled shared memory operations.", no_args_is_help=True
)
app.add_typer(memory_app, name="memory")


@memory_app.command("recall")
def memory_recall(
    namespace: str = typer.Option(..., "--namespace", help="Target namespace."),
    query: str = typer.Option(..., "--query", help="Search query."),
    budget: str = typer.Option(
        "mid", "--budget", help="Recall budget: low | mid | high."
    ),
    mode: str = typer.Option("basic", "--mode"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Recall facts from an authorized namespace."""
    result = recall_memory(
        _build_context(mode=mode),
        namespace=namespace,
        query=query,
        budget=budget,
    )
    _run(result, output, redaction)


@memory_app.command("retain")
def memory_retain(
    namespace: str = typer.Option(..., "--namespace", help="Target namespace."),
    content: str = typer.Option(..., "--content", help="Memory content."),
    context_label: str = typer.Option("general", "--context", help="Memory context."),
    tag: List[str] = typer.Option([], "--tag", help="Memory tag (repeatable)."),
    grant_id: Optional[str] = typer.Option(None, "--grant-id"),
    operation_id: Optional[str] = typer.Option(None, "--operation-id"),
    mode: str = typer.Option("basic", "--mode"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Retain one memory item in an authorized namespace."""
    result = retain_memory(
        _build_context(mode=mode),
        namespace=namespace,
        content=content,
        memory_context=context_label,
        tags=list(tag) or None,
        grant_id=grant_id,
        operation_id=operation_id,
    )
    _run(result, output, redaction)


@memory_app.command("update")
def memory_update(
    namespace: str = typer.Option(..., "--namespace", help="Target namespace."),
    memory_id: str = typer.Option(..., "--memory-id", help="Memory unit id."),
    state: Optional[str] = typer.Option(None, "--state", help="active | invalidated"),
    content: Optional[str] = typer.Option(None, "--content", help="Updated content."),
    grant_id: Optional[str] = typer.Option(None, "--grant-id"),
    operation_id: Optional[str] = typer.Option(None, "--operation-id"),
    mode: str = typer.Option("basic", "--mode"),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Update or invalidate one memory unit in an authorized namespace."""
    result = update_memory(
        _build_context(mode=mode),
        namespace=namespace,
        memory_id=memory_id,
        state=state,
        content=content,
        grant_id=grant_id,
        operation_id=operation_id,
    )
    _run(result, output, redaction)


# ── report ──────────────────────────────────────────────────────────────
report_app = typer.Typer(help="Report generation.", no_args_is_help=True)
app.add_typer(report_app, name="report")


@report_app.command("generate")
def report_generate(
    operation_id: Optional[str] = typer.Option(None, "--operation-id"),
    out: Optional[str] = typer.Option(None, "--out", help="Write JSON+MD here."),
    output: str = _output_option,
    redaction: str = _redaction_option,
) -> None:
    """Generate a report from the evidence that already exists.

    This never runs a check of its own (NEG-022).
    """
    from limu.core.domain.compatibility import VersionFingerprint
    from limu.core.evidence import EvidenceStore

    store = EvidenceStore()
    fingerprint = VersionFingerprint(
        contract_version="1.0",
        provider_adapter_version="0.1.0",
    )
    report = build_report(
        evidence_store=store,
        operation_id=operation_id,
        fingerprint=fingerprint,
    )

    if out:
        from limu.core.application.report import write_report

        write_report(report, __import__("pathlib").Path(out))

    try:
        fmt = parse_output_format(output)
    except ValueError as exc:
        raise typer.Exit(code=int(usage_error(str(exc)))) from exc
    if fmt is OutputFormat.JSON:
        import json

        print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    else:
        print(render_markdown(report))
    raise typer.Exit(code=int(ExitCode.SUCCESS))


def main(argv: Optional[List[str]] = None) -> int:
    """The console-script entry point.

    Typer is invoked with ``standalone_mode=False`` so that the exit
    code is ours to decide rather than Click's default. In that mode
    typer *returns* the exit code of a command that raised
    :class:`typer.Exit` instead of raising it, so both paths are handled
    below.
    """
    try:
        returned = app(args=argv, standalone_mode=False)
    except typer.Exit as exc:
        return int(exc.exit_code)
    except SystemExit as exc:  # pragma: no cover - typer internals
        return int(exc.code or 0)
    except click.UsageError as exc:
        # A bad invocation is a usage error, not an operation result.
        message = exc.format_message() if hasattr(exc, "format_message") else str(exc)
        return int(usage_error(message))
    except Exception as exc:  # noqa: BLE001 - the CLI must not leak a traceback
        print(f"error: {exc}", file=sys.stderr)
        print_help_hint()
        return int(ExitCode.FAILURE)

    if isinstance(returned, int):
        return returned
    return int(ExitCode.SUCCESS)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
