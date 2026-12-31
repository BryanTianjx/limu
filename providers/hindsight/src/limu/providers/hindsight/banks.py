"""Manifest schema validation and Hindsight External Bank lifecycle."""

from __future__ import annotations
import hashlib, json, os, re, tempfile, time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, List, Optional
from jsonschema import Draft202012Validator
from .client import HindsightAPIError, HindsightClient

# REV-009-F009: ``fcntl`` is POSIX-only, so importing it unconditionally
# made this module unusable on native Windows. The flag is detected
# instead, and the lock falls back to an atomic exclusive creation --
# the portable equivalent.
try:  # pragma: no cover - the branch depends on the platform
    import fcntl

    HAS_FCNTL = True
except ImportError:  # pragma: no cover - the branch depends on the platform
    fcntl = None  # type: ignore[assignment]
    HAS_FCNTL = False

# The repository root. This file lives at
# ``providers/hindsight/src/limu/providers/hindsight/banks.py``,
# so the root is six levels up. (The same rule as settings.py.)
ROOT = Path(__file__).resolve().parents[6]

# The manifest tree root. Defaults to the repository's own ``memory-bank/``
# tree, which holds the shipped template declarations. A deployment that
# keeps its real bank declarations -- with real bank ids, missions and
# seeds -- outside the repository points this at that tree, so the
# personal mapping never has to be committed to a shared repository.
MANIFEST_ROOT = Path(
    os.environ.get("LIMU_MANIFEST_ROOT") or (ROOT / "memory-bank")
)
SCHEMA = MANIFEST_ROOT / "manifest.schema.json"
MEMORY_BANK_DIR_ENV = "LIMU_MEMORY_BANK_DIR"


def manifest_root() -> Path:
    """Resolve the memory-bank root, supporting standalone wheel overrides."""
    override = os.environ.get(MEMORY_BANK_DIR_ENV, "").strip()
    return Path(override) if override else MANIFEST_ROOT


def schema_file() -> Path:
    """Resolve ``manifest.schema.json`` under the active manifest root."""
    return manifest_root() / "manifest.schema.json"


def routing_file() -> Path:
    """Resolve ``ROUTING.md`` under the active manifest root."""
    return manifest_root() / "ROUTING.md"


# Provisioning state lives in the user's private state directory. The file
# itself holds memory metadata (bank ids, seed digests, operation ids), so
# it must never be readable by another account on the same host (P2-6).
STATE = Path.home() / ".hindsight/state/provisioning-state.json"
STATE_DIR = STATE.parent

# ── file permission policy (P2-6) ──────────────────────────────────────
STATE_DIR_MODE = 0o700
STATE_FILE_MODE = 0o600
LOCK_FILE_MODE = 0o600


class ManifestError(ValueError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class Bank:
    bank_id: str
    name: str
    purpose: str
    mission: str
    version: int
    manifest_hash: str
    folder: Path
    template: Optional[str]
    seed_enabled: bool
    seed_mode: str
    tags: list[str] = field(default_factory=list)
    ownership: dict[str, str] = field(default_factory=dict)
    #: The isolation boundary declared in the manifest. Hindsight's REST
    #: bank object carries no purpose/tags, so the disposable boundary is
    #: declared locally and checked against the live server.
    isolation_disposable: bool = False
    isolation_reason: str = ""
    isolation_boundary: str = "dedicated_test_bank"

    @property
    def seed_path(self) -> Optional[Path]:
        if not self.template:
            return None
        base = self.folder.resolve()
        path = (base / self.template).resolve()
        if path.parent != base or not path.is_file():
            raise ManifestError(
                f"{self.bank_id}: invalid or missing seed source {self.template}"
            )
        return path


def validate(data: Any, schema_path: Optional[Path] = None) -> None:
    resolved_schema = Path(schema_path) if schema_path is not None else schema_file()
    if not resolved_schema.is_file():
        raise ManifestError(f"Schema not found: {resolved_schema}")
    schema = json.loads(resolved_schema.read_text(encoding="utf-8"))
    errors = sorted(
        Draft202012Validator(schema).iter_errors(data),
        key=lambda e: list(map(str, e.path)),
    )
    if errors:
        raise ManifestError(
            "; ".join(
                f"{'.'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in errors
            )
        )


def load_manifests(root: Optional[Path] = None) -> list[Bank]:
    resolved_root = (Path(root) if root is not None else manifest_root()).resolve()
    if not resolved_root.is_dir():
        raise ManifestError(f"Manifest directory not found: {resolved_root}")
    schema = resolved_root / "manifest.schema.json"
    if not schema.is_file():
        schema = schema_file()
    result = []
    ids = set()
    for folder in sorted(p for p in resolved_root.iterdir() if p.is_dir()):
        file = folder / "manifest.json"
        if not file.is_file():
            continue
        try:
            raw = file.read_bytes()
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError) as exc:
            raise ManifestError(f"{file}: {exc}") from exc
        validate(data, schema)
        bid = data["bank_id"]
        if bid in ids:
            raise ManifestError(f"Duplicate bank_id: {bid}")
        ids.add(bid)
        seed = data["provisioning"]["seed"]
        if seed["source"] != data["template"]:
            raise ManifestError(f"{file}: seed.source must equal template")
        item = Bank(
            bid,
            data["name"],
            data["purpose"],
            data["mission"],
            data["version"],
            digest(raw),
            folder,
            data["template"]
            if seed["enabled"] and seed["mode"] != "disabled"
            else None,
            seed["enabled"],
            seed["mode"],
            data["tags"],
            data["ownership"],
            bool((data.get("isolation") or {}).get("disposable", False)),
            str((data.get("isolation") or {}).get("reason", "")),
            str((data.get("isolation") or {}).get("boundary", "dedicated_test_bank")),
        )
        _ = item.seed_path
        result.append(item)
    return result


STATE_VERSION = 2

# ── provisioning state machine (P2-4) ─────────────────────────────────
# A seed revision that was submitted but never resolved must not stay
# "pending" forever: either the process died between the state write and
# the retain call, or the server lost the operation. Such an entry is
# marked *expired* after this window and surfaced for manual review.
#
# An expired entry is deliberately NOT re-submitted automatically: the
# earlier retain may have landed, so a blind retry would duplicate
# memories. The operator decides (delete the entry to force a re-seed).
SEED_SUBMISSION_TTL_SECONDS = 24 * 60 * 60

# Manifest fields that are PUSHED to the Hindsight server. Everything else in
# the manifest is local governance metadata and is NOT enforced server-side —
# listing them explicitly prevents the impression that the server applies
# them (MEM-07).
# The list is the *measured* server contract of Hindsight 1.3.0, not an
# aspiration: ``CreateBankRequest`` accepts ``name``, ``mission`` and
# ``background``, and nothing else from the manifest. ``purpose`` and
# ``tags`` are NOT server-managed — the server has no such fields
# (ADR-032) — so they belong to the local governance list, next to the
# isolation declaration they feed.
SERVER_MANAGED_FIELDS = ("name", "mission", "background")
LOCAL_GOVERNANCE_FIELDS = (
    "ownership",
    "scope",
    "exclusions",
    "recording_policy",
    "tags",
    "purpose",
    "isolation",
)

#: The routing rules file: the declared fact source of which banks real
#: traffic is routed to.
ROUTING_FILE = MANIFEST_ROOT / "ROUTING.md"


class RoutingError(RuntimeError):
    """The routing table cannot be read or parsed.

    A missing, unreadable or malformed routing table is not the same as
    "no banks are routed": it means we cannot determine which banks
    carry real traffic, so no bank may be treated as disposable on the
    basis of the routing table (REV-008-F04).
    """


#: A Markdown table separator cell: three or more dashes, optionally
#: surrounded by a single colon on either side (``---``, ``:---``,
#: ``---:``, ``:---:``).
_SEPARATOR_CELL = re.compile(r"^:?-{3,}:?$")


def _split_row(stripped: str) -> List[str]:
    """Split a Markdown table row into its cells."""
    return [cell.strip() for cell in stripped.strip("|").split("|")]


def _is_separator_row(cells: List[str]) -> bool:
    """Whether *cells* is a Markdown table separator row.

    Every cell must match the separator pattern. Checking only the
    first cell would accept a row such as ``|---|abc|---|``, which is
    not a valid separator and would leave the table structurally
    broken (REV-008-F04).
    """
    return bool(cells) and all(_SEPARATOR_CELL.match(cell) for cell in cells)


def routed_bank_ids(path: Optional[Path] = None) -> set[str]:
    """The banks the routing table sends real traffic to.

    The routing table is the declared fact source (ADR-032): a bank that
    an agent writes to, or reads from, is never disposable. Parsing the
    table keeps the runtime rule and the document from drifting apart.

    Only the *routing table* section is read: the tables further down
    (the bank inventory, the alias notes) are not routing rules. A row
    that says no agent may write to the bank is not a routing rule
    either, so it is excluded.

    The table is validated in steps -- section, header, separator, data
    rows -- and every structural defect is a :class:`RoutingError`. A
    table that cannot be understood must never be read as "no banks
    are routed" (REV-008-F04).

    Returns:
        The routed bank ids.

    Raises:
        RoutingError: the routing file does not exist, is unreadable, or
            cannot be parsed as a routing table. This is distinct from
            an empty set: an empty set means the table was read and no
            bank was declared as routed; an error means we do not know.
    """
    resolved_path = Path(path) if path is not None else routing_file()
    try:
        text = resolved_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RoutingError(
            f"the routing table at {resolved_path} is unreadable: {exc}. "
            f"Without a readable routing table no bank can be proven to "
            f"be (or not to be) under real-traffic routing, so isolation "
            f"judgements that depend on it are refused."
        ) from exc

    routed: set[str] = set()
    found_routing_table = False

    # Each routing-table section is parsed independently, so a defect in
    # one section cannot be masked by a valid section elsewhere.
    for cells_list in _routing_table_sections(text, resolved_path):
        found_routing_table = True
        routed |= _parse_routing_section(cells_list, resolved_path)

    if not found_routing_table:
        raise RoutingError(
            f"the routing table at {resolved_path} contains no routing table "
            f"section; cannot determine which banks carry real traffic"
        )

    return routed


def _routing_table_sections(text: str, path: Path) -> List[List[List[str]]]:
    """The table rows of every routing-table section in *text*.

    A section starts at a heading that names the routing table and ends
    at the next heading. Each section is returned as its list of rows
    (already split into cells), so the sections can be validated
    independently.

    Raises:
        RoutingError: a section contains a row that is not a table row
            at all, so the structure cannot be determined.
    """
    sections: List[List[List[str]]] = []
    current: Optional[List[List[str]]] = None
    in_routing_table = False

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()
            if any(marker in heading for marker in ("路由表", "Routing table")):
                in_routing_table = True
                current = []
                sections.append(current)
            else:
                in_routing_table = False
                current = None
            continue
        if not in_routing_table or current is None:
            continue
        if not stripped.startswith("|"):
            # A paragraph between the heading and the table is allowed,
            # but a blank line or prose does not end the section; only a
            # new heading does.
            continue
        current.append(_split_row(stripped))

    return sections


def _parse_routing_section(rows: List[List[str]], path: Path) -> set[str]:
    """Validate one routing-table section and extract its bank ids.

    The order is fixed: the header row comes first, the separator row
    second, and only then the data rows. A data row before the
    separator, a separator with the wrong column count, a separator cell
    that is not a valid Markdown separator, or a data row whose column
    count differs from the header's are all structural defects and are
    refused (REV-008-F04).

    Returns:
        The routed bank ids of this section.

    Raises:
        RoutingError: the section is structurally invalid.
    """
    routed: set[str] = set()

    header: Optional[List[str]] = None
    expected_columns: Optional[int] = None
    seen_separator = False

    for cells in rows:
        if _is_separator_row(cells):
            if header is None:
                raise RoutingError(
                    f"the routing table at {path} has a separator row "
                    f"before a header row; the table is malformed"
                )
            if seen_separator:
                raise RoutingError(
                    f"the routing table at {path} has more than one "
                    f"separator row; the table is malformed"
                )
            # The separator must span the same columns as the header.
            if len(cells) != expected_columns:
                raise RoutingError(
                    f"the routing table at {path} has a separator row with "
                    f"{len(cells)} columns but the header declares "
                    f"{expected_columns}; the table is malformed"
                )
            seen_separator = True
            continue

        if header is None:
            # The header row: it defines the column count.
            header = cells
            expected_columns = len(cells)
            if expected_columns < 3:
                raise RoutingError(
                    f"the routing table at {path} has fewer than 3 "
                    f"columns; expected at least 'Agent / Profile', a "
                    f"bank column and a description column"
                )
            continue

        if not seen_separator:
            raise RoutingError(
                f"the routing table at {path} has a data row before the "
                f"separator row; the table is malformed"
            )

        # Data row: the column count must match the header's.
        if expected_columns is not None and len(cells) != expected_columns:
            raise RoutingError(
                f"the routing table at {path} has a data row with "
                f"{len(cells)} columns but the header declares "
                f"{expected_columns}; the table is malformed"
            )
        # The row is a routing rule unless it says no agent writes to the
        # bank (``无 Agent 写入``).
        if "无 Agent 写入" in "|".join(cells):
            continue
        # Only the two bank columns carry bank ids, and only a
        # backtick-quoted token is a bank id -- a plain description cell
        # is prose.
        for cell in cells[1:3]:
            for token in cell.replace("，", ",").split(","):
                token = token.strip()
                if token.startswith("`") and token.endswith("`"):
                    token = token.strip("`").strip()
                    if token:
                        routed.add(token)

    if header is None:
        raise RoutingError(
            f"the routing table at {path} declares a routing table "
            f"section but has no header row; the table is malformed"
        )
    if not seen_separator:
        raise RoutingError(
            f"the routing table at {path} has a header row but no "
            f"separator row; the table is malformed"
        )

    return routed


def _migrate_state(data: dict) -> dict:
    """Migrate a state file to the current schema version (MEM-05).

    v1 -> v2: the flat ``seeds[bank]`` entry (single revision) became
    ``seeds[bank][sha256]`` (revision keyed by template digest). A v1 entry is
    rewritten under its recorded digest so history is preserved instead of
    being silently dropped.
    """
    version = int(data.get("version", 1) or 1)
    if version >= STATE_VERSION:
        data["version"] = STATE_VERSION
        return data
    seeds = data.get("seeds", {})
    if version < 2 and isinstance(seeds, dict):
        migrated: dict = {}
        for bank_id, entry in seeds.items():
            if isinstance(entry, dict) and "template_sha256" in entry:
                # v1 flat entry -> v2 revision map keyed by the digest
                migrated[bank_id] = {entry["template_sha256"]: dict(entry)}
            elif isinstance(entry, dict):
                # already revision-shaped, keep as-is
                migrated[bank_id] = entry
        data["seeds"] = migrated
    data["version"] = STATE_VERSION
    return data


def load_state(path: Path = STATE) -> dict:
    if not path.exists():
        return {"version": STATE_VERSION, "seeds": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ManifestError(
            f"Invalid state file: {exc}\n"
            f"  state file : {path}\n"
            f"  recovery   : the file is corrupt and cannot be parsed. "
            f"Back it up (e.g. `cp {path} {path}.broken`), then delete it to let "
            f"the next provision rebuild an empty state, or restore a known-good "
            f"copy from a backup. The provisioning state only records which "
            f"seed revisions were already submitted — deleting it may cause a "
            f"seed to be re-submitted (duplicate memories), so prefer restoring "
            f"a backup when one exists."
        ) from exc
    if not isinstance(data, dict) or not isinstance(data.get("seeds", {}), dict):
        raise ManifestError(
            f"Invalid state structure in {path}: expected a JSON object with a "
            f"'seeds' object. Back the file up, then delete it to rebuild an "
            f"empty state (re-submitted seeds may duplicate memories), or "
            f"restore a known-good copy from a backup."
        )
    return _migrate_state(data)


def _is_managed_state_dir(directory: Path) -> bool:
    """True when *directory* is a directory this toolkit may tighten.

    The state directory is tightened to 0700 because it holds memory
    metadata. Tightening it must never touch a directory the toolkit does
    not own — chmod'ing a shared directory such as ``/tmp`` to 0700 would
    lock every other account on the host out of it. Only a directory that
    is either the default state directory or a private, toolkit-created
    one is managed.
    """
    try:
        resolved = directory.resolve()
    except OSError:
        return False
    if resolved == STATE_DIR.resolve():
        return True
    # A dedicated, non-shared directory (e.g. under tmp_path in a test or
    # a user-chosen private path) is safe to tighten. Shared system
    # directories are not.
    shared = {
        Path(tempfile.gettempdir()).resolve(),
        Path("/tmp").resolve(),
        Path("/var/tmp").resolve(),
        Path.home().resolve(),
        Path("/").resolve(),
    }
    return resolved not in shared


def ensure_state_dir(path: Path) -> Path:
    """Create the state directory with 0700 and tighten an existing one.

    The state directory holds memory metadata (bank ids, seed digests,
    operation ids). A directory created earlier with a wider mode (0755 by
    default umask) would keep exposing that content to every account on the
    host, so an existing directory is tightened as well — same precedent as
    ``BackupManager.ensure_directory`` (P2-6).

    A directory the toolkit does not own (a shared system directory such as
    ``/tmp``) is created but *not* tightened — see :func:`_is_managed_state_dir`.
    """
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)
    if _is_managed_state_dir(directory):
        try:
            os.chmod(directory, STATE_DIR_MODE)
        except OSError:
            pass
    return directory


def save_state(data: dict, path: Path = STATE) -> None:
    """Atomically write the state file, private from the moment it exists.

    The temporary file is created with mode 0600 *at creation time* — never
    with the ambient umask and never "written first, chmod'ed later". The
    old order left a window in which the seed metadata was world-readable
    (typically 0644) on the same host (P2-6). ``os.replace`` keeps the
    atomic-replace semantics.
    """
    ensure_state_dir(path)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, STATE_FILE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        os.chmod(path, STATE_FILE_MODE)
    except OSError:
        pass


@contextmanager
def state_lock(path: Path = STATE) -> Iterator[None]:
    """Exclusive advisory lock so concurrent provisions do not interleave.

    Holds an ``fcntl.flock`` on ``<state>.lock`` for the duration of the
    block; the lock file itself is harmless and stays in place. Prevents two
    processes from both deciding to create the same bank or re-seeding the
    same template (MEM-03 / MEM-06).

    The lock file and its directory are created 0600/0700 so the lock (and
    the state it guards) is not exposed to other accounts on the host
    (P2-6).

    REV-009-F009: on a platform without ``fcntl`` the lock is taken by an
    atomic exclusive creation of the same file instead. The winner creates
    it; the others wait for it to be removed. The semantics are the same
    (mutual exclusion, released on exit); the fallback is weaker in one
    respect -- a lock file left behind by a crash makes the next acquirer
    wait, which is the safe direction to fail.
    """
    lock_path = path.with_suffix(path.suffix + ".lock")
    ensure_state_dir(lock_path)
    if HAS_FCNTL:
        fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT, LOCK_FILE_MODE)
        with os.fdopen(fd, "w") as lf:
            try:
                os.chmod(lock_path, LOCK_FILE_MODE)
            except OSError:
                pass
            fcntl.flock(lf, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)
        return

    # Portable fallback: the lock is the existence of the file.
    deadline = time.time() + 30.0
    while True:
        try:
            fd = os.open(
                lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, LOCK_FILE_MODE
            )
            break
        except FileExistsError:
            if time.time() >= deadline:
                raise TimeoutError(
                    f"could not acquire the provisioning lock at {lock_path} "
                    "within 30 seconds; the lock file may be stale"
                ) from None
            time.sleep(0.02)
    try:
        try:
            os.chmod(lock_path, LOCK_FILE_MODE)
        except OSError:
            pass
        yield
    finally:
        try:
            os.close(fd)
        finally:
            try:
                os.unlink(lock_path)
            except OSError:
                pass


@dataclass
class BankResult:
    bank_id: str
    creation: str = "pending"
    initialization: str = "pending"
    seed: str = "not_requested"
    verification: str = "pending"
    fact_count: Optional[int] = None
    drift: list[dict] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self):
        return self.__dict__


@dataclass
class DeploymentReport:
    banks: list[BankResult] = field(default_factory=list)
    api_healthy: Optional[bool] = None
    generated_at: str = field(default_factory=now)

    def to_dict(self):
        rows = [b.to_dict() for b in self.banks]
        return {
            "report_version": "1.0",
            "generated_at": self.generated_at,
            "api_healthy": self.api_healthy,
            "summary": {
                "total": len(rows),
                "created": sum(x["creation"] == "created" for x in rows),
                "existing": sum(x["creation"] == "existing" for x in rows),
                "initialized": sum(
                    x["initialization"] in {"completed", "matched", "updated"}
                    for x in rows
                ),
                "verified": sum(x["verification"] == "passed" for x in rows),
                "failed": sum(
                    bool(x["error"]) or x["verification"] == "failed" for x in rows
                ),
                "drifted": sum(bool(x["drift"]) for x in rows),
            },
            "banks": rows,
        }


def _parse_timestamp(value: Any) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp written by :func:`now`."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _entry_age_seconds(entry: dict) -> Optional[float]:
    """Age of a state entry, measured from its last update."""
    for key in ("updated_at", "submitted_at", "created_at"):
        stamp = _parse_timestamp(entry.get(key))
        if stamp is not None:
            return (datetime.now(timezone.utc) - stamp).total_seconds()
    return None


def seed_refresh(client: HindsightClient, state: dict) -> None:
    """Advance every submitted seed revision towards its terminal state.

    Three things happen here (P2-4):

    * a *submitted* entry is polled through its ``operation_id``;
    * a *submitting* entry — written before the retain call, so a crash
      between the two leaves it behind — is expired once it is older than
      :data:`SEED_SUBMISSION_TTL_SECONDS`;
    * a *submitted* entry whose operation the server no longer knows is
      expired as well, so it cannot stay pending forever.
    """
    for bid, revisions in state.get("seeds", {}).items():
        for entry in revisions.values():
            if not isinstance(entry, dict):
                continue
            status = entry.get("status")
            if status == "submitting":
                age = _entry_age_seconds(entry)
                if age is not None and age > SEED_SUBMISSION_TTL_SECONDS:
                    entry["status"] = "expired"
                    entry["expired_at"] = now()
                    entry["error"] = (
                        "the provision process stopped before the seed "
                        "was submitted; the retain may or may not have "
                        "landed — review before re-seeding"
                    )
                continue
            if status != "submitted" or not entry.get("operation_id"):
                continue
            try:
                op = client.operation(bid, entry["operation_id"])
            except HindsightAPIError as exc:
                entry["last_poll_error"] = str(exc)
                age = _entry_age_seconds(entry)
                if age is not None and age > SEED_SUBMISSION_TTL_SECONDS:
                    entry["status"] = "expired"
                    entry["expired_at"] = now()
                    entry["error"] = (
                        f"operation {entry['operation_id']} could not be "
                        f"resolved within {SEED_SUBMISSION_TTL_SECONDS}s"
                    )
                continue
            op_status = str(op.get("status", "")).lower()
            if op_status in {"completed", "complete", "succeeded", "success"}:
                entry["status"] = "completed"
                entry["completed_at"] = now()
            elif op_status in {"failed", "error", "cancelled", "not_found", "unknown"}:
                entry["status"] = "failed"
                entry["error"] = op
            elif op_status in {"expired", "timed_out", "timeout"}:
                entry["status"] = "expired"
                entry["expired_at"] = now()
                entry["error"] = op
            else:
                age = _entry_age_seconds(entry)
                if age is not None and age > SEED_SUBMISSION_TTL_SECONDS:
                    entry["status"] = "expired"
                    entry["expired_at"] = now()
                    entry["error"] = (
                        f"operation {entry['operation_id']} was still "
                        f"{op_status!r} after "
                        f"{SEED_SUBMISSION_TTL_SECONDS}s"
                    )
                    continue
            entry["last_operation_status"] = op_status
            entry["updated_at"] = now()


def drift(client: HindsightClient, banks: list[Bank]) -> list[dict]:
    server = set(client.bank_ids())
    out = []
    for b in banks:
        row: dict = {
            "bank_id": b.bank_id,
            "present": b.bank_id in server,
            "drift": [],
            # MEM-07: make the boundary explicit — these manifest fields are
            # governance metadata held locally and are NOT enforced by the
            # server, so a user must not read them as active permissions.
            "server_managed_fields": list(SERVER_MANAGED_FIELDS),
            "unmanaged_manifest_fields": list(LOCAL_GOVERNANCE_FIELDS),
        }
        if not row["present"]:
            row["drift"].append(
                {"field": "bank", "desired": "present", "actual": "missing"}
            )
        else:
            actual = client.get_bank(b.bank_id).get("mission")
            if actual != b.mission:
                row["drift"].append(
                    {"field": "mission", "desired": b.mission, "actual": actual}
                )
        out.append(row)
    return out


def provision(
    client: HindsightClient,
    banks: list[Bank],
    state_path: Path = STATE,
    do_seed: bool = True,
) -> DeploymentReport:
    with state_lock(state_path):
        state = load_state(state_path)
        seed_refresh(client, state)
        report = DeploymentReport(api_healthy=client.is_healthy())
        for b in banks:
            r = BankResult(b.bank_id)
            report.banks.append(r)
            try:
                try:
                    current = client.get_bank(b.bank_id)
                    r.creation = "existing"
                except HindsightAPIError as exc:
                    if exc.status_code != 404:
                        raise
                    client.create_bank(
                        b.bank_id,
                        b.mission,
                        {"skepticism": 3, "literalism": 3, "empathy": 3},
                        purpose=b.purpose,
                        tags=b.tags,
                    )
                    current = client.get_bank(b.bank_id)
                    r.creation = "created"
                if current.get("mission") != b.mission:
                    client.update_bank(
                        b.bank_id, b.mission, purpose=b.purpose, tags=b.tags
                    )
                    r.initialization = "updated"
                else:
                    r.initialization = "matched"
                if do_seed and b.seed_path:
                    content = b.seed_path.read_text(encoding="utf-8").strip()
                    if content:
                        sha = digest(content.encode())
                        old = state.get("seeds", {}).get(b.bank_id, {}).get(sha, {})
                        status = old.get("status")
                        if status == "completed":
                            r.seed = "skipped"
                        elif status == "submitted":
                            r.seed = "pending_confirmation"
                        elif status in {"submitting", "unknown", "expired"}:
                            # The outcome of the earlier attempt is unknown, so
                            # the seed is NOT re-submitted automatically: a
                            # blind retry would duplicate memories that may
                            # already have landed. The operator resolves it
                            # (delete the state entry to force a re-seed).
                            r.seed = "manual_review_required"
                        else:
                            state.setdefault("seeds", {}).setdefault(b.bank_id, {})[
                                sha
                            ] = {
                                "status": "submitting",
                                "updated_at": now(),
                                "submitted_at": now(),
                                "manifest_version": b.version,
                            }
                            save_state(state, state_path)
                            try:
                                response = client.retain(
                                    b.bank_id,
                                    content,
                                    context=b.purpose,
                                    tags=b.tags,
                                    async_=True,
                                )
                            except HindsightAPIError:
                                state["seeds"][b.bank_id][sha]["status"] = "unknown"
                                save_state(state, state_path)
                                raise
                            op_id = (
                                response.get("operation_id")
                                if isinstance(response, dict)
                                else None
                            )
                            if op_id:
                                state["seeds"][b.bank_id][sha].update(
                                    {
                                        "status": "submitted",
                                        "operation_id": op_id,
                                        "accepted_response": response,
                                        "updated_at": now(),
                                        "submitted_at": now(),
                                    }
                                )
                                r.seed = "submitted"
                            else:
                                # API accepted the request but gave no operation id: we
                                # cannot track it to completion, so mark it unknown and
                                # surface it for manual review rather than pretending it
                                # is tracked (MEM-04).
                                state["seeds"][b.bank_id][sha].update(
                                    {
                                        "status": "unknown",
                                        "accepted_response": response,
                                        "updated_at": now(),
                                    }
                                )
                                r.seed = "manual_review_required"
                            save_state(state, state_path)
                r.fact_count = client.count_memories(b.bank_id)
                r.verification = "passed"
            except (HindsightAPIError, OSError, ManifestError) as exc:
                r.error = str(exc)
                r.verification = "failed"
            if r.seed == "not_requested" and do_seed and b.seed_path is None:
                r.seed = "disabled"
        save_state(state, state_path)
        return report
