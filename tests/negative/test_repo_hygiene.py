"""NEG-REPO-001..002 -- no personal runtime data or stale legacy artifacts.

MEMASSURE-AUD-002 finding F18:

* personal runtime data (hardcoded host paths, credential files) was baked
  into deploy/config files instead of being parameterized;
* no automated guard existed to prevent secrets or PII from being committed.

These tests assert:

* NEG-REPO-001 -- the repository contains no secret/PII patterns (API keys,
  tokens, passwords, hardcoded host paths) in committed source, config or
  documentation files.
* NEG-REPO-002 -- deploy/compose files do not hardcode personal host paths;
  any host-specific credential path is supplied via an environment variable
  with a safe empty default.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Patterns that indicate a secret or credential value (not just a name).
#: Requires an actual assigned value (not None, not empty, not a type
#: annotation). Secret *names* (e.g. ``HINDSIGHT_API_LLM_API_KEY``) are
#: fine; secret *values* are not.
SECRET_PATTERNS = [
    re.compile(
        r"(?i)(api[_-]?key|secret|password|passwd|token|access[_-]?key)\\s*[:=]\\s*"
        r'["\\']?(?!None|""|\\'\\'|null|\\$\\{|replace)[A-Za-z0-9+/=]{8,}["\\']?'
    ),
    re.compile(r"(?i)(sk-[A-Za-z0-9]{20,})"),
    re.compile(r"(?i)(ghp_[A-Za-z0-9]{20,})"),
    re.compile(r"(?i)(eyJ[A-Za-z0-9+/=]{20,}\\.[A-Za-z0-9+/=]{20,})"),  # JWT-like
]

#: Patterns that indicate a hardcoded personal host path.
PERSONAL_PATH_PATTERNS = [
    re.compile(r"/home/(administrator|bryan|root|ubuntu|ec2-user)/"),
    re.compile(r"/Users/[A-Za-z0-9._-]+/"),
    re.compile(r"C:\\\\Users\\\\"),
]

#: File extensions to scan.
SCAN_EXTENSIONS = (
    ".py",
    ".md",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".sh",
    ".env.example",
)

#: Paths to skip (test files that intentionally contain secret patterns as
#  negative-test fixtures, and the redaction module itself).
SKIP_PATHS = {
    "tests/negative/test_redaction.py",
    "tests/negative/test_mcp_schema.py",
    "tests/negative/test_package_matrix.py",
    "tests/negative/test_isolation_proof.py",
    "tests/negative/test_event_and_state.py",
    "tests/negative/test_provider_hardening.py",
    "core/src/limu/core/evidence/redaction.py",
}


def _iter_scan_files() -> list[Path]:
    """All scannable files under the repo root."""
    files: list[Path] = []
    for ext in SCAN_EXTENSIONS:
        files.extend(REPO_ROOT.rglob(f"*{ext}"))
    # Also scan files without extensions that look like config.
    for pattern in ("Dockerfile*", "Makefile", "*.cfg", "*.ini"):
        files.extend(REPO_ROOT.rglob(pattern))
    return [f for f in files if f.is_file()]


def _should_skip(path: Path) -> bool:
    rel = path.relative_to(REPO_ROOT).as_posix()
    # Skip anything under .venv/, .git/, node_modules, dist, build.
    parts = Path(rel).parts
    if any(p in (".venv", ".git", "node_modules", "dist", "build") for p in parts):
        return True
    if rel in SKIP_PATHS:
        return True
    return False


# ── NEG-REPO-001 ─────────────────────────────────────────────────────────


def test_neg_repo_001_no_secret_patterns_in_committed_files() -> None:
    """NEG-REPO-001: no secret or credential values in committed files.

    Secret *names* (e.g. ``HINDSIGHT_API_LLM_API_KEY``) are fine; secret
    *values* (actual keys, tokens, passwords) are not. Example placeholder
    values like ``replace_with_your_key`` are also fine because they are
    obviously not real credentials.
    """
    violations: list[tuple[Path, int, str]] = []

    for path in _iter_scan_files():
        if _should_skip(path):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except (OSError, UnicodeError):
            continue

        for line_no, line in enumerate(text.splitlines(), start=1):
            # Skip lines that are obviously placeholders, comments about
            # patterns, or Python type annotations (no real value).
            low = line.lower()
            if "replace_with" in low:
                continue
            if "example" in low and ("key" in low or "secret" in low):
                continue
            if "optional[" in low or "= none" in low or '= ""' in low or "= ''" in low:
                continue
            for pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    violations.append((path, line_no, line.strip()[:120]))
                    break

    assert not violations, (
        "secret or credential values found in committed files:\\n"
        + "\\n".join(f"  {p.relative_to(REPO_ROOT)}:{n}: {l}" for p, n, l in violations)
    )


def test_neg_repo_001_no_jwt_or_bearer_tokens_in_docs() -> None:
    """NEG-REPO-001: no JWTs or bearer tokens in documentation."""
    token_pattern = re.compile(r"(?i)(bearer\\s+|jwt\\s+)?[A-Za-z0-9+/=]{40,}")
    for path in REPO_ROOT.rglob("*.md"):
        if _should_skip(path):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except (OSError, UnicodeError):
            continue
        for line_no, line in enumerate(text.splitlines(), start=1):
            if "replace_with" in line.lower():
                continue
            # Skip lines that look like code or file paths, not tokens.
            if "/" in line or ".py" in line:
                continue
            # Skip git commit SHAs (40 hex chars) — references, not tokens.
            if re.search(r"\\b[0-9a-f]{40}\\b", line):
                continue
            if token_pattern.search(line):
                # Allow long base64 strings that are clearly hashes/digests,
                # not tokens.
                if "sha256" in line.lower() or "digest" in line.lower():
                    continue
                raise AssertionError(
                    f"possible token in {path.relative_to(REPO_ROOT)}:{line_no}: "
                    f"{line.strip()[:120]}"
                )


# ── NEG-REPO-002 ─────────────────────────────────────────────────────────


def test_neg_repo_002_no_hardcoded_personal_host_paths_in_compose() -> None:
    """NEG-REPO-002: deploy/compose files must not hardcode personal host
    paths.

    Host-specific paths (credential files, auth tokens, personal config)
    must be supplied via environment variables with safe empty defaults,
    never baked into the compose YAML.
    """
    violations: list[tuple[Path, int, str]] = []

    for path in REPO_ROOT.rglob("deploy/compose/**/*.y*ml"):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except (OSError, UnicodeError):
            continue

        for line_no, line in enumerate(text.splitlines(), start=1):
            for pattern in PERSONAL_PATH_PATTERNS:
                if pattern.search(line):
                    violations.append((path, line_no, line.strip()[:120]))
                    break

    assert not violations, (
        "hardcoded personal host paths found in compose files:\\n"
        + "\\n".join(f"  {p.relative_to(REPO_ROOT)}:{n}: {l}" for p, n, l in violations)
    )


def test_neg_repo_002_no_auth_json_or_credentials_committed() -> None:
    """NEG-REPO-002: no auth.json or credentials.json files are committed."""
    for name in ("auth.json", "credentials.json"):
        matches = list(REPO_ROOT.rglob(name))
        # Filter out anything under .venv/, .git/, node_modules.
        matches = [
            m
            for m in matches
            if not any(
                p in (".venv", ".git", "node_modules")
                for p in m.relative_to(REPO_ROOT).parts
            )
        ]
        assert not matches, (
            f"credential file committed: {matches[0].relative_to(REPO_ROOT)}"
        )


# ── NEG-REPO-003 (AUD-002-011 / F18) ────────────────────────────────────

#: Product-repo templates that must stay sanitized: no personal runtime
#: data, no private bank/profile mapping, no removed toolkit references.
PERSONAL_RUNTIME_PATHS = (
    "memory-bank/personal-bryan/seed.md",
    "memory-bank/personal-bryan/manifest.json",
    "memory-bank/hermes-ops/seed.md",
    "memory-bank/hermes-ops/manifest.json",
    "memory-bank/ROUTING.md",
)

PERSONAL_DATA_PATTERNS = (
    r"Bryan",
    r"/home/",
    r"api\\.groq\\.com",
    r"openrouter",
    r"8000 TPM",
    r"nas24501-codec",
    r"wifi-codec",
    r"protocol-knowledge",
    r"personal-bryan",
    r"hermes-ops",
    r"toolkit/",
    r"hindsight-memory",
)


def test_neg_repo_003_personal_runtime_data_is_not_in_product_repo() -> None:
    """NEG-REPO-003: the product repo keeps sanitized templates only.

    The private deployment repo owns personal runtime data, bank routing
    and the provisioning toolkit. If a personal value or a removed
    toolkit reference returns, this test fails.
    """
    for rel in PERSONAL_RUNTIME_PATHS:
        path = REPO_ROOT / rel
        assert path.exists(), f"missing sanitized template: {rel}"
        text = path.read_text(encoding="utf-8")
        hits = [p for p in PERSONAL_DATA_PATTERNS if re.search(p, text, re.I)]
        assert not hits, f"{rel} contains personal/runtime references: {hits}"


def test_neg_repo_003_private_operational_report_is_not_in_product_repo() -> None:
    """Private host-specific evaluation reports stay in the private deployment repo."""
    private_only_paths = ("memory-bank/quality-eval.md",)
    for rel in private_only_paths:
        assert not (REPO_ROOT / rel).exists(), (
            f"private operational artifact must not be committed: {rel}"
        )


def test_neg_repo_003_deploy_scripts_do_not_reference_removed_toolkit() -> None:
    """NEG-REPO-003: deploy scripts must not reference the removed toolkit."""
    for name in ("deploy.sh", "systemd-install.sh"):
        path = REPO_ROOT / "deploy" / "scripts" / name
        assert "toolkit/scripts/hindsight_backup_cron.sh" not in path.read_text()
