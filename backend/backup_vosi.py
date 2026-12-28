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

DATA_DIR = Path(os.getenv("VOSI_BACKUP_DATA_DIR", "/data")).resolve()
OUTPUT_DIR = Path(os.getenv("VOSI_BACKUP_OUTPUT_DIR", "/backups")).resolve()
UPLOAD_DIR = Path(os.getenv("VOSI_ACCOUNT_UPLOAD_DIR", str(DATA_DIR / "account_uploads"))).resolve()
DATABASES = {
    "agent": Path(os.getenv("VOSI_AGENT_DB_PATH", str(DATA_DIR / "vosi_agent.db"))),
    "companion": Path(os.getenv("VOSI_COMPANION_DB_PATH", str(DATA_DIR / "vosi_companion.sqlite3"))),
    "screen": Path(os.getenv("VOSI_SCREEN_DB_PATH", str(DATA_DIR / "screen_ai.db"))),
}

def snapshot_database(source: Path, destination: Path) -> None:
    """Backup a SQLite database using the online backup API and ensure connections are closed.
    This avoids Windows file‑lock issues that arise when connections remain open.
    """
    if not source.is_file():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Open source in read‑only mode and destination for writing.
    src = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(destination, timeout=30)
    try:
        src.backup(dst)
        # Verify integrity of the backed‑up database.
        check = dst.execute("PRAGMA integrity_check").fetchone()
        if not check or check[0] != "ok":
            raise RuntimeError(f"SQLite integrity check failed for {source.name}: {check}")
    finally:
        # Explicitly close both connections.
        dst.close()
        src.close()

def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive = OUTPUT_DIR / f"vosi-backup-{stamp}.tar.gz"
    with tempfile.TemporaryDirectory(prefix="vosi-backup-") as temp:
        root = Path(temp) / "vosi"
        root.mkdir()
        entries = []
        for name, configured in DATABASES.items():
            source = configured if configured.is_absolute() else DATA_DIR / configured
            if source.exists():
                relative = f"databases/{name}.sqlite3"
                snapshot_database(source, root / relative)
                entries.append({"name": name, "file": relative})
        if UPLOAD_DIR.is_dir():
            shutil.copytree(UPLOAD_DIR, root / "account_uploads", dirs_exist_ok=True)
        manifest = {
            "format": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "databases": entries,
            "account_uploads_included": (root / "account_uploads").is_dir(),
            "secrets_included": False,
        }
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        # Create the tar.gz archive directly in the output directory using shutil.make_archive.
        archive_base = OUTPUT_DIR / f"vosi-backup-{stamp}"
        archive_path = shutil.make_archive(str(archive_base), 'gztar', root_dir=root.parent, base_dir=root.name)
        archive = Path(archive_path)
        os.chmod(archive, 0o600)
        # Remove the temporary source directory to avoid file locks during cleanup.
        shutil.rmtree(root, ignore_errors=True)


    print(json.dumps({"backup": str(archive), "databases": [x["name"] for x in entries], "uploads_included": UPLOAD_DIR.is_dir()}))
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"VOSI backup failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
