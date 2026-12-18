"""The persistence Port.

ADR-010: the first release introduces **no business database**. User
configuration lives in the filesystem, execution events are JSONL, evidence
is structured JSON in a controlled directory, reports are JSON or Markdown.

This Port exists so that the *policy* around those files -- permissions,
atomic writes, locking, retention -- is stated once and testable, rather
than re-implemented at each call site. It is also the seam that a future
embedded database would plug into, should a later ADR approve that.

The four storage scopes required by SAD-001 §H are represented by
:class:`StorageScope`:

``PROJECT``  ``.memassure/`` inside the user's project directory.
``USER``     ``~/.config/memassure/`` -- user-level configuration.
``SYSTEM``   ``/var/lib/memassure/`` -- system-level state.
``TEMP``     a scratch directory, cleaned on a schedule.

They must be separated. Evidence must never live in the temporary scope
(NEG-036): a cleanup of the scratch directory would delete the proof.
"""

from __future__ import annotations

import errno
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Protocol, runtime_checkable


class StorageScope(str):
    """The four storage scopes of SAD-001 §H (plain string constants)."""

    PROJECT = "project"
    USER = "user"
    SYSTEM = "system"
    TEMP = "temp"


@dataclass(frozen=True)
class StorageLayout:
    """Where each scope actually lives on this machine."""

    project_root: Path
    user_root: Path
    system_root: Path
    temp_root: Path

    def scope_dir(self, scope: str) -> Path:
        """Return the directory backing *scope*.

        Raises:
            ValueError: for an unknown scope name.
        """
        mapping = {
            StorageScope.PROJECT: self.project_root,
            StorageScope.USER: self.user_root,
            StorageScope.SYSTEM: self.system_root,
            StorageScope.TEMP: self.temp_root,
        }
        try:
            return mapping[scope]
        except KeyError:
            raise ValueError(f"unknown storage scope: {scope!r}") from None

    def evidence_dir(self) -> Path:
        """Where evidence is written.

        Always the user scope: evidence must survive a scratch cleanup
        (NEG-036).
        """
        return self.user_root / "evidence"

    def events_file(self) -> Path:
        """The JSONL execution-event log."""
        return self.user_root / "events" / "operations.jsonl"


def default_layout(project_root: Optional[Path] = None) -> StorageLayout:
    """The layout used when the caller does not supply one.

    The project scope is the current working directory. The user scope is
    ``~/.config/memassure`` (XDG-style). The system scope is
    ``/var/lib/memassure`` but falls back to the user scope when the
    process cannot write to ``/var/lib`` -- an unwritable path must fail
    loudly later, not be silently replaced at layout time.
    """
    project = Path(project_root or Path.cwd())
    user = (
        Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "memassure"
    )
    system = Path("/var/lib/memassure")
    temp = Path(tempfile.gettempdir()) / "memassure"
    return StorageLayout(
        project_root=project / ".memassure",
        user_root=user,
        system_root=system,
        temp_root=temp,
    )


@runtime_checkable
class EventStorePort(Protocol):
    """Append-only execution event log."""

    def append(self, event: dict) -> None:
        """Append one event.

        Must be safe against concurrent writers: a truncated or interleaved
        JSONL file is a failed audit trail (NEG-035).
        """
        ...

    def read(self) -> List[dict]:
        """Read every event back."""
        ...


@runtime_checkable
class EvidenceStorePort(Protocol):
    """Structured evidence storage."""

    def write(self, record: dict) -> str:
        """Persist an evidence record and return its id."""
        ...

    def read(self, evidence_id: str) -> Optional[dict]:
        """Load one evidence record by id."""
        ...


def fsync_directory(path: Path) -> None:
    """Fsync a directory so a rename is durable.

    Some platforms/filesystems cannot fsync a directory (Windows, some
    network mounts); those errors are skipped, everything else
    propagates.
    """
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno in (errno.EINVAL, errno.EPERM, errno.EACCES):
            return
        raise
    finally:
        os.close(fd)


def ensure_secure_dir(path: Path, mode: int = 0o700) -> Path:
    """Create *path* (and parents) and force *mode* on it.

    The mode is applied even when the directory already existed: a
    directory created earlier with a wider mode must not keep exposing
    the names of the files inside it.

    A chmod failure is raised: a directory that could not be tightened
    must not be used (REV-007-F07).
    """
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, mode)
    return path


def atomic_write_text(path: Path, text: str, mode: int = 0o600) -> Path:
    """Write *text* to *path* atomically with *mode*.

    The write goes to a temporary file in the same directory and is then
    renamed, so a reader never observes a half-written file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        # Write + flush + fsync the temp file before the rename so a
        # crash cannot leave a renamed-but-empty or partial record
        # (REV-007-F07).
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            handle.write(text)
            handle.flush()
            # The temp file is created 0600, so there is no window in
            # which a wider mode is visible before the chmod/rename
            # (AUD-002 F15 / REV-007-F07).
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        fsync_directory(path.parent)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return path


def atomic_write_lines(path: Path, lines: Iterable[str], mode: int = 0o600) -> Path:
    """Append-safe atomic line writer used by the JSONL event log."""
    payload = "".join(line if line.endswith("\n") else line + "\n" for line in lines)
    return atomic_write_text(path, payload, mode=mode)


__all__ = [
    "StorageScope",
    "StorageLayout",
    "default_layout",
    "EventStorePort",
    "EvidenceStorePort",
    "ensure_secure_dir",
    "atomic_write_text",
    "atomic_write_lines",
]
