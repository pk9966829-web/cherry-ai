#!/usr/bin/env python3
"""Create a secret-free VOSI backup using SQLite's online backup API."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from verify_backup_vosi import verify_backup

DATA_DIR = Path(os.getenv("VOSI_BACKUP_DATA_DIR", "/data")).resolve()
OUTPUT_DIR = Path(os.getenv("VOSI_BACKUP_OUTPUT_DIR", "/backups")).resolve()
UPLOAD_DIR = Path(os.getenv("VOSI_ACCOUNT_UPLOAD_DIR", str(DATA_DIR / "account_uploads")))
MAX_DATABASE_BYTES = 2 * 1024 * 1024 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024 * 1024
DATABASES = {
    "agent": Path(os.getenv("VOSI_AGENT_DB_PATH", str(DATA_DIR / "vosi_agent.db"))),
    "companion": Path(os.getenv("VOSI_COMPANION_DB_PATH", str(DATA_DIR / "vosi_companion.sqlite3"))),
    "screen": Path(os.getenv("VOSI_SCREEN_DB_PATH", str(DATA_DIR / "screen_ai.db"))),
}


def _inside_data_dir(path: Path, label: str) -> Path:
    if path.is_symlink():
        raise RuntimeError(f"{label} must not be a symbolic link.")
    resolved = path.resolve()
    try:
        resolved.relative_to(DATA_DIR)
    except ValueError as exc:
        raise RuntimeError(f"{label} must be stored inside the persistent data directory.") from exc
    return resolved


def snapshot_database(source: Path, destination: Path) -> int:
    """Take a consistent SQLite snapshot and verify its integrity."""
    if source.is_symlink():
        raise RuntimeError(f"Database source {source.name} must not be a symbolic link.")
    if not source.exists():
        return 0
    if not source.is_file():
        raise RuntimeError(f"Database source {source.name} is not a regular file.")
    if source.stat().st_size > MAX_DATABASE_BYTES:
        raise RuntimeError(f"Database source {source.name} exceeds the backup size limit.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(destination, timeout=30)
    try:
        src.backup(dst)
        check = dst.execute("PRAGMA integrity_check").fetchone()
        if not check or check[0] != "ok":
            raise RuntimeError(f"SQLite integrity check failed for {source.name}.")
        snapshot_size = destination.stat().st_size
        if snapshot_size > MAX_DATABASE_BYTES:
            raise RuntimeError(f"Database snapshot {source.name} exceeds the backup size limit.")
        return snapshot_size
    finally:
        dst.close()
        src.close()


def copy_uploads_safely(source: Path, destination: Path, max_bytes: int) -> tuple[bool, int]:
    """Copy regular upload files only; never follow symlinks outside the data volume."""
    if source.is_symlink():
        raise RuntimeError("Account upload directory must not be a symbolic link.")
    if not source.exists():
        return False, 0
    if not source.is_dir():
        raise RuntimeError("Account upload path is not a directory.")
    source = _inside_data_dir(source, "Account upload directory")
    destination.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    for current, directories, files in os.walk(source, topdown=True, followlinks=False):
        current_path = Path(current)
        safe_directories = []
        for name in directories:
            candidate = current_path / name
            if candidate.is_symlink() or not candidate.is_dir():
                raise RuntimeError("Account uploads contain an unsupported directory entry.")
            safe_directories.append(name)
            (destination / candidate.relative_to(source)).mkdir(parents=True, exist_ok=True)
        directories[:] = safe_directories
        for name in files:
            candidate = current_path / name
            if candidate.is_symlink() or not candidate.is_file():
                raise RuntimeError("Account uploads contain an unsupported file entry.")
            size = candidate.stat().st_size
            if total_bytes + size > max_bytes:
                raise RuntimeError("Account uploads exceed the remaining backup size limit.")
            total_bytes += size
            target = destination / candidate.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate, target, follow_symlinks=False)
    return True, total_bytes


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    archive = OUTPUT_DIR / f"vosi-backup-{stamp}.tar.gz"
    temporary_archive = OUTPUT_DIR / f".vosi-backup-{uuid4().hex}.tar.gz"
    with tempfile.TemporaryDirectory(prefix="vosi-backup-") as temp:
        root = Path(temp) / "vosi"
        root.mkdir()
        entries = []
        database_bytes = 0
        for name, configured in DATABASES.items():
            candidate = configured if configured.is_absolute() else DATA_DIR / configured
            source = _inside_data_dir(candidate, f"{name} database") if candidate.exists() else candidate
            if candidate.is_symlink():
                raise RuntimeError(f"{name} database must not be a symbolic link.")
            if source.exists():
                if not source.is_file():
                    raise RuntimeError(f"{name} database path is not a regular file.")
                relative = f"databases/{name}.sqlite3"
                database_bytes += snapshot_database(source, root / relative)
                entries.append({"name": name, "file": relative})
        if database_bytes > MAX_TOTAL_BYTES:
            raise RuntimeError("Database snapshots exceed the total backup size limit.")
        uploads_included, _upload_bytes = copy_uploads_safely(
            UPLOAD_DIR, root / "account_uploads", MAX_TOTAL_BYTES - database_bytes
        )
        manifest = {
            "format": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "databases": entries,
            "account_uploads_included": uploads_included,
            "secrets_included": False,
        }
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        try:
            archive_path = shutil.make_archive(
                str(temporary_archive.with_suffix("").with_suffix("")),
                "gztar",
                root_dir=root.parent,
                base_dir=root.name,
            )
            os.chmod(archive_path, 0o600)
            verify_backup(archive_path)
            os.replace(archive_path, archive)
        finally:
            Path(str(temporary_archive.with_suffix("").with_suffix("")) + ".tar.gz").unlink(missing_ok=True)

    print(json.dumps({
        "backup": str(archive),
        "databases": [item["name"] for item in entries],
        "uploads_included": uploads_included,
    }))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"VOSI backup failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
