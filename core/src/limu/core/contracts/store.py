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

``PROJECT``  ``.limu/`` inside the user's project directory.
``USER``     ``~/.config/limu/`` -- user-level configuration.
``SYSTEM``   ``/var/lib/limu/`` -- system-level state.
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

    def authorization_file(self) -> Path:
        """The persisted authorization requests and grants store."""
        return self.user_root / "authorization.json"


def default_layout(project_root: Optional[Path] = None) -> StorageLayout:
    """The layout used when the caller does not supply one.

    The project scope is the current working directory. The user scope is
    ``~/.config/limu`` (XDG-style). The system scope is
    ``/var/lib/limu`` but falls back to the user scope when the
    process cannot write to ``/var/lib`` -- an unwritable path must fail
    loudly later, not be silently replaced at layout time.
    """
    project = Path(project_root or Path.cwd())
    xdg_config = os.environ.get("XDG_CONFIG_HOME", "").strip()
    user = (Path(xdg_config) if xdg_config else (Path.home() / ".config")) / "limu"
    system = Path("/var/lib/limu")
    temp = Path(tempfile.gettempdir()) / "limu"
    return StorageLayout(
        project_root=project / ".limu",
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


class DurabilityError(OSError):
    """A directory could not be made durable, and the failure matters.

    Raised when the platform *can* fsync a directory but the attempt
    failed for a reason that is not "this platform does not support
    directory fsync". A permission error, an I/O error or anything
    unexpected lands here.

    The distinction is the point (REL-02). The previous implementation
    returned silently on *any* failure to open the directory, so a
    missing directory, a permission error and a real I/O error were all
    reported as "the write is durable". They are not the same fact, and
    only the first is a platform limitation.
    """


def _unsupported_fsync_errnos() -> frozenset:
    """The errno values that mean "this platform cannot fsync a directory".

    A directory fsync is not available everywhere: Windows has no
    directory handle to fsync, some network filesystems reject it with
    ``EINVAL``, and a filesystem without fsync support returns
    ``ENOSYS``. Those are the only failures that may be ignored --
    everything else is a persistence failure the caller has to hear
    about.
    """
    values = {errno.EINVAL, errno.ENOSYS}
    for name in ("ENOTSUP", "EOPNOTSUPP"):
        value = getattr(errno, name, None)
        if value is not None:
            values.add(value)
    return frozenset(values)


#: Whether this platform has a directory fsync at all.
#:
#: Windows cannot open a directory as a file, so there is nothing to
#: fsync there. On POSIX the call exists and must succeed.
_DIRECTORY_FSYNC_SUPPORTED = os.name == "posix"


def fsync_directory(path: Path) -> None:
    """Fsync a directory so a rename is durable.

    The durability policy is explicit, because "the rename is on disk"
    is a claim the product makes (REV-007-F07):

    * On a platform with no directory fsync (Windows), the call is a
      no-op: there is no guarantee to make.
    * A failure to *open* the directory is never ignored. A missing
      directory, a permission error or an I/O error means the rename
      may not survive a crash, and the caller has to know that.
    * A failure to *fsync* is ignored only when the platform says it
      does not support it. Every other errno is a
      :class:`DurabilityError`.

    Args:
        path: the directory to make durable.

    Raises:
        DurabilityError: when the durability of the write could not
            be established and the failure is not a platform
            limitation.
    """
    if not _DIRECTORY_FSYNC_SUPPORTED:
        # There is no directory fsync on this platform. Nothing can be
        # promised and nothing can fail.
        return

    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as exc:
        raise DurabilityError(
            f"the directory {path} could not be opened for fsync: {exc}. "
            "The durability of the write is not established."
        ) from exc
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno in _unsupported_fsync_errnos():
            # The one ignorable failure: the platform does not support
            # fsync on a directory handle.
            return
        raise DurabilityError(
            f"the directory {path} could not be fsynced: {exc}. "
            "The durability of the write is not established."
        ) from exc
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

    # The temporary file is created with a unique name, in the *same
    # directory* as the target, and with O_EXCL.
    #
    # * unique -- the previous name was derived from the pid alone
    #   ("<name>.<pid>.tmp"), so two threads of the same process
    #   resolved to the same temporary file and truncated each other:
    #   one thread's os.replace could publish the other thread's
    #   half-written content. The pid is not unique inside a process
    #   (REL-01).
    # * same directory -- os.replace is only atomic within a single
    #   filesystem, and the target's own directory is where that
    #   filesystem is.
    # * O_EXCL -- the name is claimed atomically, so two processes
    #   cannot end up writing into the same temporary file.
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp = Path(tmp_name)
    try:
        # Write + flush + fsync the temp file before the rename so a
        # crash cannot leave a renamed-but-empty or partial record
        # (REV-007-F07).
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
        # The temporary file is removed on every path, including the
        # failing ones: a failed write must not leave debris that a
        # later write could pick up.
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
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
    "DurabilityError",
]
