"""Three-tier Namespace parsing and server-side access policy.

Implements the R3 Namespace and Bank isolation design:

* ``personal:<slug>``        -> ``personal-<slug>``
* ``project:<project_id>``   -> ``proj-<project_id>``
* ``agent:<host>:<profile>`` -> ``agent-<host>-<profile>``
* ``synthetic:<bank_id>``    -> ``<bank_id>`` (reserved for ``memory.e2e``)

Hindsight 1.3.0 does not enforce ownership, tags, or namespace policies
on the server side. LIMU therefore parses namespaces, resolves canonical
bank IDs, and enforces read/write access on the server side before any
operation touches a Hindsight bank.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from limu.core.contracts.store import (
    atomic_write_text,
    default_layout,
    ensure_secure_dir,
)

#: Strict identifier segment: lowercase alphanumeric with dashes/underscores
#: inside; forbids slashes, dots, whitespace, and path traversal.
_SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")

NAMESPACE_POLICY_VERSION = "1.0"


class NamespaceError(ValueError):
    """Raised when a namespace identifier or policy store is invalid."""


class NamespaceKind(str, Enum):
    """The logical namespace tiers."""

    PERSONAL = "personal"
    PROJECT = "project"
    AGENT = "agent"
    SYNTHETIC = "synthetic"


@dataclass(frozen=True)
class NamespaceRef:
    """A validated logical namespace and its canonical Hindsight bank ID."""

    kind: NamespaceKind
    identifier: str
    canonical_bank_id: str
    raw: str
    host: str = ""
    profile: str = ""


@dataclass(frozen=True)
class NamespaceBinding:
    """Persisted access policy for one logical namespace."""

    namespace: str
    canonical_bank_id: str
    readers: Tuple[str, ...] = ()
    writers: Tuple[str, ...] = ()
    disposable: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "namespace": self.namespace,
            "canonical_bank_id": self.canonical_bank_id,
            "readers": list(self.readers),
            "writers": list(self.writers),
            "disposable": self.disposable,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "NamespaceBinding":
        ns = str(data.get("namespace", "")).strip()
        parsed = parse_namespace(ns)
        bank_id = str(data.get("canonical_bank_id") or parsed.canonical_bank_id).strip()
        if bank_id != parsed.canonical_bank_id:
            raise NamespaceError(
                f"namespace {ns!r} must map to canonical bank {parsed.canonical_bank_id!r}, "
                f"got {bank_id!r}"
            )
        readers = tuple(
            sorted(
                {str(x).strip() for x in (data.get("readers") or []) if str(x).strip()}
            )
        )
        writers = tuple(
            sorted(
                {str(x).strip() for x in (data.get("writers") or []) if str(x).strip()}
            )
        )
        return cls(
            namespace=ns,
            canonical_bank_id=bank_id,
            readers=readers,
            writers=writers,
            disposable=bool(data.get("disposable", False)),
        )


@dataclass(frozen=True)
class NamespaceDecision:
    """Outcome of a namespace access decision."""

    allowed: bool
    reason: str
    namespace: Optional[NamespaceRef] = None
    canonical_bank_id: str = ""
    access: str = ""
    principal_id: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "namespace": self.namespace.raw if self.namespace else "",
            "kind": self.namespace.kind.value if self.namespace else "",
            "canonical_bank_id": self.canonical_bank_id,
            "access": self.access,
            "principal_id": self.principal_id,
        }


def _validate_segment(value: str, *, label: str) -> str:
    cleaned = value.strip()
    if not _SEGMENT_RE.fullmatch(cleaned):
        raise NamespaceError(
            f"invalid {label} {value!r}; must match {_SEGMENT_RE.pattern}"
        )
    return cleaned


def parse_namespace(value: str) -> NamespaceRef:
    """Parse and validate a logical namespace string.

    Accepted formats:
    * ``personal:<slug>``        -> ``personal-<slug>``
    * ``project:<project_id>``   -> ``proj-<project_id>``
    * ``agent:<host>:<profile>`` -> ``agent-<host>-<profile>``
    * ``synthetic:<bank_id>``    -> ``<bank_id>``
    """
    if not isinstance(value, str) or not value.strip():
        raise NamespaceError("namespace must be a non-empty string")
    raw = value.strip()
    parts = raw.split(":")
    kind_str = parts[0]

    if kind_str == NamespaceKind.PERSONAL.value:
        if len(parts) != 2:
            raise NamespaceError(
                f"personal namespace must have form 'personal:<slug>', got {value!r}"
            )
        slug = _validate_segment(parts[1], label="personal slug")
        return NamespaceRef(
            kind=NamespaceKind.PERSONAL,
            identifier=slug,
            canonical_bank_id=f"personal-{slug}",
            raw=f"personal:{slug}",
        )

    if kind_str == NamespaceKind.PROJECT.value:
        if len(parts) != 2:
            raise NamespaceError(
                f"project namespace must have form 'project:<id>', got {value!r}"
            )
        project_id = _validate_segment(parts[1], label="project id")
        return NamespaceRef(
            kind=NamespaceKind.PROJECT,
            identifier=project_id,
            canonical_bank_id=f"proj-{project_id}",
            raw=f"project:{project_id}",
        )

    if kind_str == NamespaceKind.AGENT.value:
        if len(parts) != 3:
            raise NamespaceError(
                f"agent namespace must have form 'agent:<host>:<profile>', got {value!r}"
            )
        host = _validate_segment(parts[1], label="agent host")
        profile = _validate_segment(parts[2], label="agent profile")
        return NamespaceRef(
            kind=NamespaceKind.AGENT,
            identifier=f"{host}:{profile}",
            canonical_bank_id=f"agent-{host}-{profile}",
            raw=f"agent:{host}:{profile}",
            host=host,
            profile=profile,
        )

    if kind_str == NamespaceKind.SYNTHETIC.value:
        if len(parts) != 2:
            raise NamespaceError(
                f"synthetic namespace must have form 'synthetic:<bank_id>', got {value!r}"
            )
        bank_id = _validate_segment(parts[1], label="synthetic bank id")
        return NamespaceRef(
            kind=NamespaceKind.SYNTHETIC,
            identifier=bank_id,
            canonical_bank_id=bank_id,
            raw=f"synthetic:{bank_id}",
        )

    raise NamespaceError(
        f"unknown namespace kind {kind_str!r}; expected one of "
        "personal, project, agent, synthetic"
    )


def canonical_bank_id(namespace: str) -> str:
    """Resolve the canonical Hindsight bank ID for *namespace*."""
    return parse_namespace(namespace).canonical_bank_id


def default_namespace_policy_path() -> Path:
    """Return the user-scope namespace policy store path."""
    return default_layout().user_root / "namespaces.json"


class NamespacePolicyStore:
    """Fail-closed server-side store for Namespace -> Principal access policy."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path is not None else default_namespace_policy_path()

    def _load(self) -> Dict[str, Any]:
        if not self.path.exists():
            return {"version": NAMESPACE_POLICY_VERSION, "namespaces": {}}
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise NamespaceError(
                f"namespace policy store at {self.path} is unreadable: {exc}"
            ) from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise NamespaceError(
                f"namespace policy store at {self.path} is corrupt: {exc}"
            ) from exc
        if not isinstance(data, dict) or not isinstance(data.get("namespaces"), dict):
            raise NamespaceError(
                f"namespace policy store at {self.path} has invalid structure"
            )
        return data

    def _save(self, data: Dict[str, Any]) -> None:
        ensure_secure_dir(self.path.parent, mode=0o700)
        payload = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
        atomic_write_text(self.path, payload, mode=0o600)

    def get_binding(self, namespace: str) -> Optional[NamespaceBinding]:
        parsed = parse_namespace(namespace)
        data = self._load()
        entry = data["namespaces"].get(parsed.raw)
        if entry is None:
            return None
        if not isinstance(entry, dict):
            raise NamespaceError(f"invalid policy entry for {parsed.raw!r}")
        return NamespaceBinding.from_dict({"namespace": parsed.raw, **entry})

    def list_bindings(self) -> List[NamespaceBinding]:
        data = self._load()
        out: List[NamespaceBinding] = []
        for ns, entry in sorted(data["namespaces"].items()):
            if not isinstance(entry, dict):
                raise NamespaceError(f"invalid policy entry for {ns!r}")
            out.append(NamespaceBinding.from_dict({"namespace": ns, **entry}))
        return out

    def grant_access(
        self,
        namespace: str,
        *,
        principal_id: str,
        access: Iterable[str] = ("read", "write"),
    ) -> NamespaceBinding:
        """Grant ``read`` and/or ``write`` access on *namespace* to *principal_id*."""
        parsed = parse_namespace(namespace)
        if parsed.kind is NamespaceKind.SYNTHETIC:
            raise NamespaceError(
                "synthetic namespaces cannot be granted business memory access"
            )
        pid = str(principal_id).strip()
        if not pid:
            raise NamespaceError("principal_id must be non-empty")
        modes = {str(m).strip().lower() for m in access}
        if not modes or not modes <= {"read", "write"}:
            raise NamespaceError(f"invalid access mode(s): {sorted(modes)}")

        data = self._load()
        existing = data["namespaces"].get(parsed.raw)
        if existing is not None:
            binding = NamespaceBinding.from_dict({"namespace": parsed.raw, **existing})
            readers = set(binding.readers)
            writers = set(binding.writers)
        else:
            readers = set()
            writers = set()

        if "read" in modes:
            readers.add(pid)
        if "write" in modes:
            writers.add(pid)
            # Writing implies visibility of what is being written/continued.
            readers.add(pid)

        updated = NamespaceBinding(
            namespace=parsed.raw,
            canonical_bank_id=parsed.canonical_bank_id,
            readers=tuple(sorted(readers)),
            writers=tuple(sorted(writers)),
            disposable=False,
        )
        data["namespaces"][parsed.raw] = updated.to_dict()
        self._save(data)
        return updated

    def revoke_access(
        self,
        namespace: str,
        *,
        principal_id: str,
        access: Iterable[str] = ("read", "write"),
    ) -> Optional[NamespaceBinding]:
        """Revoke ``read`` and/or ``write`` access on *namespace* for *principal_id*."""
        parsed = parse_namespace(namespace)
        pid = str(principal_id).strip()
        if not pid:
            raise NamespaceError("principal_id must be non-empty")
        modes = {str(m).strip().lower() for m in access}
        if not modes or not modes <= {"read", "write"}:
            raise NamespaceError(f"invalid access mode(s): {sorted(modes)}")

        data = self._load()
        existing = data["namespaces"].get(parsed.raw)
        if existing is None:
            return None
        binding = NamespaceBinding.from_dict({"namespace": parsed.raw, **existing})
        readers = set(binding.readers)
        writers = set(binding.writers)
        if "write" in modes:
            writers.discard(pid)
        if "read" in modes:
            readers.discard(pid)
            writers.discard(pid)

        updated = NamespaceBinding(
            namespace=parsed.raw,
            canonical_bank_id=parsed.canonical_bank_id,
            readers=tuple(sorted(readers)),
            writers=tuple(sorted(writers)),
            disposable=binding.disposable,
        )
        data["namespaces"][parsed.raw] = updated.to_dict()
        self._save(data)
        return updated

    def authorize(
        self,
        *,
        principal_id: str,
        namespace: str,
        access: str,
    ) -> NamespaceDecision:
        """Decide whether *principal_id* may perform *access* on *namespace*."""
        mode = str(access).strip().lower()
        if mode not in {"read", "write"}:
            return NamespaceDecision(
                allowed=False,
                reason=f"unsupported namespace access mode {access!r}",
                access=mode,
                principal_id=principal_id,
            )
        if not principal_id or principal_id == "untrusted":
            return NamespaceDecision(
                allowed=False,
                reason="caller principal is untrusted or missing",
                access=mode,
                principal_id=principal_id,
            )

        try:
            parsed = parse_namespace(namespace)
        except NamespaceError as exc:
            return NamespaceDecision(
                allowed=False,
                reason=str(exc),
                access=mode,
                principal_id=principal_id,
            )

        if parsed.kind is NamespaceKind.SYNTHETIC:
            return NamespaceDecision(
                allowed=False,
                reason=(
                    f"namespace {parsed.raw!r} is synthetic/disposable and cannot "
                    "be used for business memory read/write operations"
                ),
                namespace=parsed,
                canonical_bank_id=parsed.canonical_bank_id,
                access=mode,
                principal_id=principal_id,
            )

        try:
            binding = self.get_binding(parsed.raw)
        except NamespaceError as exc:
            return NamespaceDecision(
                allowed=False,
                reason=f"namespace policy error: {exc}",
                namespace=parsed,
                canonical_bank_id=parsed.canonical_bank_id,
                access=mode,
                principal_id=principal_id,
            )

        if binding is not None:
            if binding.disposable:
                return NamespaceDecision(
                    allowed=False,
                    reason=f"namespace {parsed.raw!r} is marked disposable",
                    namespace=parsed,
                    canonical_bank_id=parsed.canonical_bank_id,
                    access=mode,
                    principal_id=principal_id,
                )
            allowed_principals = binding.readers if mode == "read" else binding.writers
            if principal_id in allowed_principals:
                return NamespaceDecision(
                    allowed=True,
                    reason=(
                        f"principal {principal_id!r} holds {mode} access on "
                        f"{parsed.raw!r}"
                    ),
                    namespace=parsed,
                    canonical_bank_id=binding.canonical_bank_id,
                    access=mode,
                    principal_id=principal_id,
                )
            return NamespaceDecision(
                allowed=False,
                reason=(
                    f"principal {principal_id!r} does not hold {mode} access on "
                    f"{parsed.raw!r}"
                ),
                namespace=parsed,
                canonical_bank_id=binding.canonical_bank_id,
                access=mode,
                principal_id=principal_id,
            )

        # Default policies when no explicit policy binding exists:
        if parsed.kind is NamespaceKind.PERSONAL:
            owner_id = f"local:{parsed.identifier}"
            if principal_id == owner_id:
                return NamespaceDecision(
                    allowed=True,
                    reason=f"personal namespace {parsed.raw!r} owner access",
                    namespace=parsed,
                    canonical_bank_id=parsed.canonical_bank_id,
                    access=mode,
                    principal_id=principal_id,
                )
            return NamespaceDecision(
                allowed=False,
                reason=(
                    f"personal namespace {parsed.raw!r} is private to {owner_id!r}; "
                    f"refusing {principal_id!r}"
                ),
                namespace=parsed,
                canonical_bank_id=parsed.canonical_bank_id,
                access=mode,
                principal_id=principal_id,
            )

        if parsed.kind is NamespaceKind.AGENT:
            owner_agent = f"agent:{parsed.host}:{parsed.profile}"
            if principal_id == owner_agent:
                return NamespaceDecision(
                    allowed=True,
                    reason=f"agent self-memory {parsed.raw!r} owner access",
                    namespace=parsed,
                    canonical_bank_id=parsed.canonical_bank_id,
                    access=mode,
                    principal_id=principal_id,
                )
            return NamespaceDecision(
                allowed=False,
                reason=(
                    f"agent namespace {parsed.raw!r} is isolated to {owner_agent!r}; "
                    f"refusing {principal_id!r}"
                ),
                namespace=parsed,
                canonical_bank_id=parsed.canonical_bank_id,
                access=mode,
                principal_id=principal_id,
            )

        # NamespaceKind.PROJECT without explicit binding: fail closed.
        return NamespaceDecision(
            allowed=False,
            reason=(
                f"project namespace {parsed.raw!r} has no authorized binding for "
                f"principal {principal_id!r}"
            ),
            namespace=parsed,
            canonical_bank_id=parsed.canonical_bank_id,
            access=mode,
            principal_id=principal_id,
        )


__all__ = [
    "NAMESPACE_POLICY_VERSION",
    "NamespaceBinding",
    "NamespaceDecision",
    "NamespaceError",
    "NamespaceKind",
    "NamespacePolicyStore",
    "NamespaceRef",
    "canonical_bank_id",
    "default_namespace_policy_path",
    "parse_namespace",
]
