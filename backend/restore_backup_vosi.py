#!/usr/bin/env python3
"""Restore a verified CHERRY AI backup into a new, isolated directory.

This tool never restores into the live /data volume. The destination must not
already exist. Operator must separately validate staged data before a controlled
maintenance-window cutover.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from verify_backup_vosi import verify_backup

def _safe_member_name(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if "\\" in name or path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] != "vosi":
        raise ValueError("Backup contains an unsafe archive path.")
    allowed_exact = {"vosi", "vosi/manifest.json", "vosi/databases", "vosi/account_uploads"}
    allowed_prefixes = ("vosi/databases/", "vosi/account_uploads/")
    if name not in allowed_exact and not name.startswith(allowed_prefixes):
        raise ValueError("Backup contains an unsupported archive entry.")
    return path


def restore_to_new_directory(archive_path: Path, destination: Path) -> dict:
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError("Restore destination must not exist; refusing to overwrite data.")
    archive_path = Path(archive_path).resolve(strict=True)
    parent = destination.parent.resolve(strict=True)
    if not parent.is_dir():
        raise ValueError("Restore destination parent must be a directory.")

    verification = verify_backup(archive_path)
    # Reserve the destination atomically so a concurrently created path cannot
    # be replaced by the final rename. Its permissions keep staging private.
    destination.mkdir(mode=0o700)
    staging = Path(tempfile.mkdtemp(prefix=".cherry-restore-", dir=destination))
    try:
        data_root = staging / "data"
        data_root.mkdir(mode=0o700)
        with tarfile.open(archive_path, "r:gz") as archive:
            for member in archive.getmembers():
                path = _safe_member_name(member.name)
                if member.isdir():
                    continue
                if not member.isfile():
                    raise ValueError("Restore supports regular files only.")
                relative = Path(*path.parts[1:])
                target = data_root / relative
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                # Parent components are created only beneath fresh staging; no
                # archive symlink/hardlink entries are accepted by the verifier.
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError("Could not read archive member.")
                with source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)
                os.chmod(target, 0o600)
        os.chmod(data_root, 0o700)
        # The destination was reserved with mkdir; publish its data subtree
        # atomically only after the complete copy has succeeded.
        os.replace(data_root, destination / "data")
        return {
            "destination": str(destination),
            "databases_verified": verification["databases_verified"],
            "upload_files": verification["upload_files"],
            "live_data_modified": False,
        }
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(destination, ignore_errors=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--destination", required=True, type=Path, help="New isolated restore directory; must not exist.")
    args = parser.parse_args()
    print(json.dumps(restore_to_new_directory(args.archive, args.destination), sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"CHERRY AI isolated restore failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
