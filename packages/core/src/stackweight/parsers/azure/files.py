"""Read the files a template refers to, only from inside the stack and within limits."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import Origin
from stackweight.parsers.azure.blanks import EvalError, clean_text
from stackweight.parsers.azure.limits import MAX_FILE_BYTES, MAX_LOADED_BYTES

__all__ = ["StackFiles", "join_path"]


def join_path(file: str, relative: str) -> str:
    """Return ``relative`` as written in ``file``, as a path from the stack root.

    Raises:
        EvalError: When it leads out of the stack.
    """
    parts: list[str] = [] if relative.startswith("/") else list(PurePosixPath(file).parent.parts)
    for part in relative.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part != "..":
            parts.append(part)
        elif parts:
            parts.pop()
        else:
            raise EvalError(f"{relative} is outside the stack")
    return "/".join(parts)


class StackFiles:
    """The files of one stack root, read once each."""

    def __init__(self, root: Path) -> None:
        """Read files under ``root`` only."""
        self.root = root.resolve()
        self.read: set[str] = set()
        self.warnings: list[StackWarning] = []
        self._warned: set[tuple[str, str, Origin]] = set()
        self._bytes = 0
        self._raw: dict[str, bytes] = {}

    def exists(self, path: str) -> bool:
        """Whether ``path``, from the stack root, is a file inside the stack."""
        return self._inside(path) is not None

    def _inside(self, path: str) -> Path | None:
        try:
            full = (self.root / path).resolve()
            return full if full.is_relative_to(self.root) and full.is_file() else None
        except (OSError, ValueError):  # a name the file system cannot hold
            return None

    def names(self, folder: str) -> list[str]:
        """Return the names of the files in a folder of the stack, in order.

        Raises:
            EvalError: When there is no such folder in the stack.
        """
        try:
            full = (self.root / folder).resolve()
            if full.is_relative_to(self.root) and full.is_dir():
                return sorted(f.name for f in full.iterdir() if f.is_file() and not f.is_symlink())
        except (OSError, ValueError):  # a name the file system cannot hold
            pass
        raise EvalError(f"folder {folder} is not in the stack")

    def data(self, path: str) -> bytes:
        """Return a file's bytes.

        Raises:
            EvalError: When there is no such file in the stack, or it is too large.
        """
        if path not in self._raw:
            full = self._inside(path)
            if full is None:
                raise EvalError(f"file {path} is not in the stack")
            size = full.stat().st_size
            if size > MAX_FILE_BYTES or self._bytes + size > MAX_LOADED_BYTES:
                raise EvalError(f"file {path} is too large to read")
            self._bytes += size
            self._raw[path] = full.read_bytes()
            self.read.add(path)
        return self._raw[path]

    def text(self, path: str) -> str:
        """Return a UTF-8 file's text.

        Raises:
            EvalError: When it cannot be read as text.
        """
        raw = self.data(path)
        try:
            encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
            return clean_text(raw.decode(encoding))
        except UnicodeDecodeError:
            raise EvalError(f"file {path} is not text") from None

    def warn(
        self,
        code: str,
        message: str,
        file: str,
        line: int | None = None,
        what: str | None = None,
    ) -> None:
        """Record a problem and where it is, once."""
        origin = Origin(file=file, line=line)
        if (code, message, origin) not in self._warned:
            self._warned.add((code, message, origin))
            self.warnings.append(StackWarning(code=code, message=message, origin=origin, what=what))
