#!/usr/bin/env python3
"""Verify a VOSI backup archive before any restore operation."""
from __future__ import annotations

import json
import sqlite3
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath


_ALLOWED_DATABASES = {"agent", "companion", "screen"}
_MAX_MEMBERS = 100_000
_MAX_MANIFEST_BYTES = 64 * 1024
_MAX_DATABASE_BYTES = 2 * 1024 * 1024 * 1024
_MAX_TOTAL_BYTES = 8 * 1024 * 1024 * 1024


def verify_backup(archive_path: str | Path) -> dict:
    """Validate archive paths, manifest, database integrity, and expected contents."""
    archive_path = Path(archive_path)
    with tarfile.open(archive_path, "r:gz") as archive:
        members = archive.getmembers()
        if not members or len(members) > _MAX_MEMBERS:
            raise ValueError("Backup archive has an invalid number of entries.")
        by_name = {}
        total_size = 0
        for member in members:
            path = PurePosixPath(member.name)
            if "\\" in member.name or path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] != "vosi":
                raise ValueError("Backup archive contains an unsafe path.")
            if member.name in by_name:
                raise ValueError("Backup archive contains duplicate paths.")
            if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                raise ValueError("Backup archive contains an unsupported link or special file.")
            if not (member.isdir() or member.isfile()):
                raise ValueError("Backup archive contains an unsupported entry type.")
            total_size += member.size
            if total_size > _MAX_TOTAL_BYTES:
                raise ValueError("Backup archive exceeds the verification size limit.")
            by_name[member.name] = member

        manifest_member = by_name.get("vosi/manifest.json")
        if not manifest_member or not manifest_member.isfile() or manifest_member.size > _MAX_MANIFEST_BYTES:
            raise ValueError("Backup manifest is missing or too large.")
        manifest_stream = archive.extractfile(manifest_member)
        if manifest_stream is None:
            raise ValueError("Backup manifest could not be read.")
        manifest = json.load(manifest_stream)
        if (
            not isinstance(manifest, dict)
            or set(manifest) != {"format", "created_at", "databases", "account_uploads_included", "secrets_included"}
            or type(manifest.get("format")) is not int
            or manifest.get("format") != 1
            or manifest.get("secrets_included") is not False
            or not isinstance(manifest.get("created_at"), str)
            or not 1 <= len(manifest["created_at"]) <= 64
            or not isinstance(manifest.get("databases"), list)
            or len(manifest["databases"]) > len(_ALLOWED_DATABASES)
            or not isinstance(manifest.get("account_uploads_included"), bool)
        ):
            raise ValueError("Backup manifest is invalid or does not guarantee secret exclusion.")

        declared = set()
        for entry in manifest["databases"]:
            if not isinstance(entry, dict) or set(entry) != {"name", "file"} or entry.get("name") not in _ALLOWED_DATABASES:
                raise ValueError("Backup manifest contains an unsupported database entry.")
            name = entry["name"]
            expected_path = f"databases/{name}.sqlite3"
            if name in declared or entry.get("file") != expected_path:
                raise ValueError("Backup manifest contains duplicate or invalid database paths.")
            declared.add(name)
            member = by_name.get(f"vosi/{expected_path}")
            if not member or not member.isfile() or member.size > _MAX_DATABASE_BYTES:
                raise ValueError(f"Backup database {name} is missing or exceeds the size limit.")
            with tempfile.TemporaryDirectory(prefix="vosi-verify-") as temp:
                snapshot = Path(temp) / f"{name}.sqlite3"
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError(f"Backup database {name} could not be read.")
                with source, snapshot.open("wb") as target:
                    while chunk := source.read(1024 * 1024):
                        target.write(chunk)
                connection = None
                try:
                    connection = sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)
                    integrity = connection.execute("PRAGMA integrity_check").fetchone()
                except sqlite3.DatabaseError as exc:
                    raise ValueError(f"Backup database {name} is not a valid SQLite database.") from exc
                finally:
                    if connection is not None:
                        connection.close()
                if not integrity or integrity[0] != "ok":
                    raise ValueError(f"Backup database {name} failed its integrity check.")

        database_members = {
            name.removeprefix("vosi/databases/").removesuffix(".sqlite3")
            for name, member in by_name.items()
            if name.startswith("vosi/databases/") and member.isfile()
        }
        if database_members != declared:
            raise ValueError("Backup contains undeclared database files.")

        upload_members = [
            name for name, member in by_name.items()
            if name.startswith("vosi/account_uploads/") and member.isfile()
        ]
        upload_directory_present = "vosi/account_uploads" in by_name or bool(upload_members)
        if manifest["account_uploads_included"] != upload_directory_present:
            raise ValueError("Backup upload contents do not match the manifest.")
        allowed_directories = {"vosi", "vosi/databases", "vosi/account_uploads"}
        for name, member in by_name.items():
            if member.isdir():
                if name not in allowed_directories and not name.startswith("vosi/account_uploads/"):
                    raise ValueError("Backup archive contains unexpected directories.")
            elif name != "vosi/manifest.json" and not name.startswith("vosi/databases/") and not name.startswith("vosi/account_uploads/"):
                raise ValueError("Backup archive contains unexpected files.")

        return {
            "format": manifest["format"],
            "created_at": manifest["created_at"],
            "databases_verified": sorted(declared),
            "upload_files": len(upload_members),
            "secrets_included": False,
        }


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python verify_backup_vosi.py <backup.tar.gz>", file=sys.stderr)
        return 2
    result = verify_backup(sys.argv[1])
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"VOSI backup verification failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
