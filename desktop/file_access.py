"""Least-privilege access to known Windows user folders.

Only directory metadata is returned. The helper never reads file contents,
follows a symlink outside the selected root, or accepts arbitrary absolute paths.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any


KNOWN_FOLDERS = {
    "desktop": "Desktop",
    "documents": "Documents",
    "downloads": "Downloads",
}
MAX_ENTRIES = 30


class FileAccessError(ValueError):
    """Raised when a requested folder is outside the supported safe boundary."""


def resolve_known_folder(root: str, relative_path: str = ".") -> Path:
    if not isinstance(root, str) or root not in KNOWN_FOLDERS:
        raise FileAccessError("Choose Desktop, Documents, or Downloads as the folder root.")
    if not isinstance(relative_path, str) or len(relative_path) > 512:
        raise FileAccessError("Folder path must be a short relative path.")
    from pathlib import PureWindowsPath
    windows_candidate = PureWindowsPath(relative_path)
    candidate = Path(relative_path)
    if windows_candidate.is_absolute() or windows_candidate.drive or candidate.is_absolute() or any(part in {"..", ""} for part in candidate.parts) or any(ch in relative_path for ch in '< >:"|?*'.replace(" ", "")) or any(ord(ch) < 32 for ch in relative_path):
        if relative_path not in {"", "."}:
            raise FileAccessError("Absolute paths and parent-folder traversal are not allowed.")
    try:
        base = (Path.home() / KNOWN_FOLDERS[root]).resolve(strict=True)
        if not base.is_dir():
            raise FileAccessError("The selected known folder is not a directory.")
        target = (base if relative_path in {"", "."} else base.joinpath(candidate)).resolve(strict=True)
    except OSError as exc:
        raise FileAccessError("The selected known folder or subfolder does not exist or cannot be accessed.") from exc
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise FileAccessError("The requested folder resolves outside the selected known folder.") from exc
    if not target.is_dir():
        raise FileAccessError("The selected path is not a directory.")
    return target


MAX_PREVIEW_BYTES = 256 * 1024
MAX_PREVIEW_CHARS = 4000
PREVIEW_EXTENSIONS = {".txt", ".md", ".csv", ".log"}
SENSITIVE_NAME_PARTS = ("secret", "password", "credential", "token", "private", "id_rsa", "apikey", "api_key")


def resolve_known_file(root: str, relative_path: str) -> Path:
    if not isinstance(root, str) or root not in KNOWN_FOLDERS:
        raise FileAccessError("Choose Desktop, Documents, or Downloads as the file root.")
    if not isinstance(relative_path, str) or not relative_path or len(relative_path) > 512:
        raise FileAccessError("Choose one file using a short relative path.")
    from pathlib import PureWindowsPath
    windows_candidate = PureWindowsPath(relative_path)
    candidate = Path(relative_path)
    if windows_candidate.is_absolute() or windows_candidate.drive or candidate.is_absolute() or ".." in windows_candidate.parts or ".." in candidate.parts or any(ch in relative_path for ch in '< >:"|?*'.replace(" ", "")) or any(ord(ch) < 32 for ch in relative_path):
        raise FileAccessError("Absolute paths and parent-folder traversal are not allowed.")
    if not candidate.name or candidate.name in {"", "."}:
        raise FileAccessError("A file name is required.")
    try:
        base = (Path.home() / KNOWN_FOLDERS[root]).resolve(strict=True)
        current = base
        for part in candidate.parts:
            current = current / part
            if current.is_symlink():
                raise FileAccessError("Symbolic links are not supported for file preview.")
        target = current.resolve(strict=True)
        target.relative_to(base)
    except FileAccessError:
        raise
    except (OSError, ValueError) as exc:
        raise FileAccessError("The selected file does not exist or cannot be accessed inside the known folder.") from exc
    if not target.is_file():
        raise FileAccessError("The selected path is not a regular file.")
    if target.suffix.casefold() not in PREVIEW_EXTENSIONS:
        raise FileAccessError("Preview is limited to TXT, Markdown, CSV, and LOG text files.")
    name = target.name.casefold()
    if name.startswith(".") or any(part in name for part in SENSITIVE_NAME_PARTS):
        raise FileAccessError("This filename is blocked from preview because it may contain secrets.")
    try:
        size = target.stat().st_size
    except OSError as exc:
        raise FileAccessError("The selected file metadata could not be read.") from exc
    if size > MAX_PREVIEW_BYTES:
        raise FileAccessError("The selected file is larger than the 256 KB preview limit.")
    return target


def preview_known_file(root: str, relative_path: str) -> dict[str, Any]:
    target = resolve_known_file(root, relative_path)
    try:
        raw = target.read_bytes()
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FileAccessError("Only UTF-8 text files can be previewed.") from exc
    except OSError as exc:
        raise FileAccessError("Windows could not read the selected text file.") from exc
    if chr(0) in text:
        raise FileAccessError("Binary-like files cannot be previewed as text.")
    return {
        "root": root,
        "relative_path": relative_path,
        "name": target.name[:180],
        "size_bytes": len(raw),
        "preview": text[:MAX_PREVIEW_CHARS],
        "preview_chars": min(len(text), MAX_PREVIEW_CHARS),
        "truncated": len(text) > MAX_PREVIEW_CHARS,
    }


def list_known_folder(root: str, relative_path: str = ".") -> dict[str, Any]:
    target = resolve_known_folder(root, relative_path)
    entries: list[dict[str, Any]] = []
    try:
        children = sorted(target.iterdir(), key=lambda item: item.name.casefold())
    except OSError as exc:
        raise FileAccessError("Windows could not list the selected folder.") from exc

    for item in children[:MAX_ENTRIES]:
        try:
            if item.is_symlink():
                kind = "symlink"
                size = None
            elif item.is_dir():
                kind = "folder"
                size = None
            elif item.is_file():
                kind = "file"
                size = item.stat(follow_symlinks=False).st_size
            else:
                kind = "other"
                size = None
            entries.append({"name": item.name[:180], "kind": kind, "size_bytes": size})
        except OSError:
            entries.append({"name": item.name[:255], "kind": "unavailable", "size_bytes": None})

    return {
        "root": root,
        "relative_path": relative_path if relative_path not in {"", "."} else ".",
        "entry_count": len(entries),
        "truncated": len(children) > MAX_ENTRIES,
        "entries": entries,
    }


def create_known_text_file(root: str, relative_path: str, content: str) -> dict[str, Any]:
    """Atomically create a new TXT/Markdown file; never overwrite an existing target."""
    import hashlib
    import os
    import tempfile
    from pathlib import PureWindowsPath

    if not isinstance(root, str) or root not in KNOWN_FOLDERS:
        raise FileAccessError("Choose Desktop, Documents, or Downloads as the destination root.")
    if not isinstance(relative_path, str) or not 1 <= len(relative_path) <= 512:
        raise FileAccessError("Choose one new file using a short relative path.")
    if not isinstance(content, str) or not 1 <= len(content) <= MAX_PREVIEW_CHARS:
        raise FileAccessError("New text files must contain 1 to 4,000 characters.")
    if chr(0) in content or any(ord(ch) < 32 and ord(ch) not in {9, 10, 13} for ch in content):
        raise FileAccessError("File content contains unsupported control characters.")
    windows_candidate = PureWindowsPath(relative_path)
    candidate = Path(relative_path)
    if windows_candidate.is_absolute() or windows_candidate.drive or candidate.is_absolute() or ".." in windows_candidate.parts or ".." in candidate.parts or any(ch in relative_path for ch in '< >:"|?*'.replace(" ", "")) or any(ord(ch) < 32 for ch in relative_path):
        raise FileAccessError("Absolute paths and parent-folder traversal are not allowed.")
    if candidate.suffix.casefold() not in {".txt", ".md"} or candidate.name.startswith("."):
        raise FileAccessError("New files are limited to visible TXT and Markdown filenames.")
    name = candidate.name.casefold()
    if any(part in name for part in SENSITIVE_NAME_PARTS):
        raise FileAccessError("This filename is blocked because it may be used for secrets.")
    try:
        base = (Path.home() / KNOWN_FOLDERS[root]).resolve(strict=True)
        parent = base
        for part in candidate.parts[:-1]:
            parent = parent / part
            if parent.is_symlink():
                raise FileAccessError("Symbolic-link folders are not supported.")
        parent = parent.resolve(strict=True)
        parent.relative_to(base)
    except FileAccessError:
        raise
    except (OSError, ValueError) as exc:
        raise FileAccessError("The destination folder does not exist inside the selected known folder.") from exc
    if not parent.is_dir():
        raise FileAccessError("The destination parent is not a folder.")
    target = parent / candidate.name
    if target.exists() or target.is_symlink():
        raise FileAccessError("The destination already exists; overwriting is disabled.")
    raw = content.encode("utf-8")
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=str(parent), prefix=".cherry-ai-", suffix=".tmp", delete=False
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        # On Windows, os.rename fails if the destination already exists.
        # The temporary file is on the same volume, so the final rename is atomic.
        os.rename(str(temporary_path), str(target))
        temporary_path = None
    except FileExistsError as exc:
        raise FileAccessError("The destination already exists; overwriting is disabled.") from exc
    except OSError as exc:
        raise FileAccessError("Windows could not safely create the new text file.") from exc
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
    return {
        "root": root,
        "relative_path": relative_path,
        "created": True,
        "size_bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
