"""Writing files so that a crash leaves the old one or the new one, never a half."""

from __future__ import annotations

import contextlib
import os
import secrets
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from stackweight.repo.errors import Busy, Damaged

__all__ = ["locked", "read_bytes", "write_atomic"]

_WAIT: Final = 0.05


def write_atomic(path: Path, data: bytes, *, durable: bool = True) -> None:
    """Replace ``path`` with ``data`` in one step.

    The bytes go to a file beside it, which then takes its name. ``durable`` also waits for the
    disk, so a power cut cannot leave the new name on an empty file.

    Raises:
        Damaged: The file cannot be written.
    """
    part = path.with_name(f"{path.name}.{secrets.token_hex(4)}.part")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with part.open("xb") as handle:
            handle.write(data)
            handle.flush()
            if durable:
                os.fsync(handle.fileno())
        os.replace(part, path)
        if durable:
            _sync_folder(path.parent)
    except OSError as exc:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        msg = f"cannot write {path}: {exc.strerror or exc}"
        raise Damaged(msg) from None


def _sync_folder(folder: Path) -> None:
    """Make a rename last, where the system can: Windows does it by itself."""
    if os.name == "nt":  # pragma: no cover - a folder cannot be opened there
        return
    handle = os.open(folder, os.O_RDONLY)
    try:
        with contextlib.suppress(OSError):  # some file systems cannot
            os.fsync(handle)
    finally:
        os.close(handle)


def read_bytes(path: Path) -> bytes | None:
    """Return a file's bytes, or ``None`` when it is not there.

    Raises:
        Damaged: It is there and cannot be read.
    """
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        msg = f"cannot read {path}: {exc.strerror or exc}"
        raise Damaged(msg) from None


def _try_lock(handle: int) -> bool:
    try:
        if os.name == "nt":  # pragma: no cover - only there
            import msvcrt

            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined,unused-ignore]
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


@contextlib.contextmanager
def locked(path: Path, *, wait: float = 10.0) -> Iterator[None]:
    """Hold a lock that the system lets go of when the process ends, however it ends.

    Raises:
        Busy: Another run still holds it after ``wait`` seconds.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        msg = f"cannot write {path}: {exc.strerror or exc}"
        raise Damaged(msg) from None
    try:
        until = time.monotonic() + wait
        while not _try_lock(handle):
            if time.monotonic() >= until:
                msg = "another stackweight command is working in this project"
                raise Busy(msg, hint="Wait for it to finish, then run this again.")
            time.sleep(_WAIT)
        yield
    finally:
        # Closing lets go of the lock. The file stays: removing it could split the lock in two.
        os.close(handle)
