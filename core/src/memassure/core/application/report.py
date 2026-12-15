"""Report generation -- a *consumer* of evidence, never a trigger.

MA-006 and NEG-022 are explicit: *Report Generate must not implicitly
start a provider diagnosis.* A report that ran its own checks would
produce a different answer every time it was asked, and the operator
could no longer tell whether the report reflects the deployment or the
moment the report was written.

So this module only reads what already exists:

* the evidence records written by previous operations,
* the operation log,
* the version fingerprint.

If there is no evidence for a check, the report says ``NOT_CHECKED``.
It does not go and look.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from memassure.core.domain.check import CheckResult, aggregate
from memassure.core.domain.compatibility import (
    CompatibilityEntry,
    CompatibilityMatrix,
    CompatibilityState,
    VersionFingerprint,
)

#: The report schema version. Reports carry it so a consumer can tell
#: the shape it is parsing (ADR-018 §2).
REPORT_SCHEMA_VERSION = "1.0"


def build_report(
    *,
    evidence_store: Any,
    operation_id: Optional[str] = None,
    fingerprint: Optional[VersionFingerprint] = None,
    title: str = "MemAssure diagnostic report",
    subject: str = "",
) -> Dict[str, Any]:
    """Build a report from the evidence that already exists.

    Args:
        evidence_store: the store to read from.
        operation_id: restrict the report to one operation. When omitted,
            every stored record is included.
        fingerprint: the version fingerprint to record.
        title: the report title.
        subject: what the report is about.

    Returns:
        The report as a dictionary.
    """
    records: List[Dict[str, Any]] = []
    try:
        if operation_id:
            for record in evidence_store.list_records():
                if record.get("operation_id") == operation_id:
                    records.append(record)
        else:
            records = list(evidence_store.list_records())
    except Exception:  # noqa: BLE001 - a missing store is not a crash
        records = []

    checks: List[Dict[str, Any]] = []
    for record in records:
        payload = record.get("sanitized_payload", {}) or {}
        for item in payload.get("checks", []) or []:
            entry = {
                "name": item.get("name", "check"),
                "result": item.get("result", "NOT_CHECKED"),
                "detail": item.get("detail", ""),
                "evidence_id": record.get("evidence_id"),
                "operation_id": record.get("operation_id"),
            }
            checks.append(entry)

    results: List[CheckResult] = []
    for entry in checks:
        try:
            results.append(CheckResult.coerce(entry["result"]))
        except ValueError:
            results.append(CheckResult.NOT_CHECKED)

    overall = aggregate(results) if results else CheckResult.NOT_CHECKED

    matrix = build_compatibility_matrix(fingerprint)

    report: Dict[str, Any] = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "title": title,
        "subject": subject,
        "overall_result": overall.value,
        "operation_id": operation_id or "all",
        "checks": checks,
        "evidence_ids": [r.get("evidence_id") for r in records],
        "not_checked": [c for c in checks if c["result"] == "NOT_CHECKED"],
        "residual_risks": _residual_risks(overall, checks, matrix),
        "version_fingerprint": (fingerprint or VersionFingerprint()).to_dict(),
        "compatibility": matrix.to_dict(),
    }
    return report


def build_compatibility_matrix(
    fingerprint: Optional[VersionFingerprint] = None,
) -> CompatibilityMatrix:
    """Build the compatibility matrix from the version fingerprint.

    A row is only ``TESTED`` when the fingerprint actually knows the
    version. An unknown version yields ``NOT_CHECKED``, never a guess
    (NEG-028, NEG-030).
    """
    matrix = CompatibilityMatrix()
    fp = fingerprint or VersionFingerprint()

    rows = [
        ("engine", ">=0.1.0", fp.engine_version),
        ("cli", ">=0.1.0", fp.cli_version),
        ("contract", "1.0", fp.contract_version),
        ("provider-adapter", ">=0.1.0", fp.provider_adapter_version),
        ("provider-server", "any", fp.provider_server_version),
        ("host", "any", fp.host_version),
        ("mcp", "any", fp.mcp_version),
        ("os", "linux", fp.os_version),
        ("docker", "any", fp.docker_version),
    ]
    for component, supported, observed in rows:
        if observed == "NOT_CHECKED" or not observed:
            state = CompatibilityState.NOT_CHECKED
        elif component in {"engine", "cli", "contract", "provider-adapter"}:
            state = CompatibilityState.DECLARED
        else:
            state = CompatibilityState.NOT_CHECKED
        matrix.add(
            CompatibilityEntry(
                component=component,
                supported_range=supported,
                observed_version=observed,
                state=state,
            )
        )
    return matrix


def render_markdown(report: Dict[str, Any]) -> str:
    """Render a report as Markdown.

    JSON is the machine-readable fact; Markdown is the human-readable
    presentation of the same facts (ADR-006).
    """
    lines: List[str] = []
    lines.append(f"# {report.get('title', 'MemAssure report')}")
    lines.append("")
    lines.append(f"- Overall result: **{report.get('overall_result', 'NOT_CHECKED')}**")
    lines.append(f"- Schema version: `{report.get('schema_version', '?')}`")
    lines.append(f"- Operation: `{report.get('operation_id', '?')}`")
    lines.append("")

    lines.append("## Checks")
    lines.append("")
    checks = report.get("checks", [])
    if not checks:
        lines.append("_No checks were recorded._")
    else:
        lines.append("| Result | Check | Detail |")
        lines.append("|---|---|---|")
        for item in checks:
            lines.append(
                f"| {item.get('result', '')} | {item.get('name', '')} "
                f"| {item.get('detail', '')} |"
            )
    lines.append("")

    lines.append("## Version fingerprint")
    lines.append("")
    fingerprint = report.get("version_fingerprint", {})
    for key, value in sorted(fingerprint.items()):
        lines.append(f"- `{key}`: {value}")
    lines.append("")

    lines.append("## Residual risks and unchecked items")
    lines.append("")
    risks = report.get("residual_risks", [])
    if not risks:
        lines.append("_None recorded._")
    else:
        for risk in risks:
            lines.append(f"- {risk}")
    lines.append("")
    return "\n".join(lines)


def write_report(report: Dict[str, Any], directory: Path, *, stem: str = "report") -> Path:
    """Write a report as JSON and Markdown into *directory*."""
    from memassure.core.contracts.store import atomic_write_text
    from memassure.core.evidence.redaction import redact_mapping

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)

    import json

    safe = redact_mapping(report)
    json_path = atomic_write_text(
        directory / f"{stem}.json",
        json.dumps(safe, indent=2, ensure_ascii=False, default=str) + "\n",
    )
    atomic_write_text(directory / f"{stem}.md", render_markdown(report))
    return json_path


def _residual_risks(
    overall: CheckResult,
    checks: List[Dict[str, Any]],
    matrix: CompatibilityMatrix,
) -> List[str]:
    """The residual risks the report must disclose (FR-EVD-005)."""
    risks: List[str] = []
    not_checked = [c for c in checks if c.get("result") == "NOT_CHECKED"]
    if not_checked:
        risks.append(
            f"{len(not_checked)} check(s) were not performed: "
            + ", ".join(sorted({c.get("name", "?") for c in not_checked}))
        )
    if overall is CheckResult.WARN:
        risks.append("at least one check reported a warning")
    if overall is CheckResult.FAIL:
        risks.append("at least one check failed")
    if overall is CheckResult.NOT_CHECKED:
        risks.append("no check produced a definitive result")
    untested = [
        e.component for e in matrix.entries
        if e.state is not CompatibilityState.TESTED
    ]
    if untested:
        risks.append(
            "the following components are not backed by a test record: "
            + ", ".join(untested)
        )
    return risks


__all__ = [
    "build_report",
    "render_markdown",
    "write_report",
    "build_compatibility_matrix",
    "REPORT_SCHEMA_VERSION",
]
