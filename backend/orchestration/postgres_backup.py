"""Verified custom-format PostgreSQL backup and non-destructive restore tooling.

Passwords are removed from subprocess arguments and supplied through a
short-lived mode-0600 pgpass file. Restore is allowed only into an empty target
database; the source database is never modified.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo


class PostgresBackupError(RuntimeError):
    """Backup archive or restore validation failed safely."""


def _connection_details(dsn: str) -> tuple[str, dict[str, str | None]]:
    if not isinstance(dsn, str) or not dsn.strip() or len(dsn) > 4096:
        raise PostgresBackupError("A valid PostgreSQL DSN is required.")
    try:
        details = conninfo_to_dict(dsn.strip())
    except Exception as exc:
        raise PostgresBackupError("The PostgreSQL DSN is invalid.") from exc
    password = details.pop("password", None)
    safe_dsn = make_conninfo(**details)
    return safe_dsn, {
        "host": details.get("host"),
        "port": details.get("port"),
        "dbname": details.get("dbname"),
        "user": details.get("user"),
        "password": password,
    }


def _client_major(executable: str) -> int:
    if shutil.which(executable) is None:
        raise PostgresBackupError(
            f"{executable} is required. Install PostgreSQL client utilities first."
        )
    try:
        completed = subprocess.run(
            [executable, "--version"], check=True, capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PostgresBackupError(f"Could not determine the {executable} client version.") from exc
    match = re.search(r"PostgreSQL\)\s+(\d+)", completed.stdout)
    if not match:
        raise PostgresBackupError(f"Could not parse the {executable} client version.")
    return int(match.group(1))


def _ensure_client_compatibility(dsn: str) -> None:
    """Require matching client/server major versions for reliable restore SQL."""
    try:
        with psycopg.connect(dsn) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SHOW server_version_num")
                server_major = int(cursor.fetchone()[0]) // 10000
    except Exception as exc:
        raise PostgresBackupError("Could not determine the PostgreSQL server version.") from exc
    for executable in ("pg_dump", "pg_restore"):
        client_major = _client_major(executable)
        if client_major != server_major:
            raise PostgresBackupError(
                f"{executable} major version {client_major} does not match PostgreSQL server major {server_major}; "
                "install matching PostgreSQL client utilities."
            )


def _pgpass_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace(":", "\\:")


def _run_client(
    executable: str,
    arguments: list[str],
    *,
    dsn: str | None = None,
    timeout_seconds: int = 1800,
) -> None:
    if shutil.which(executable) is None:
        raise PostgresBackupError(
            f"{executable} is required. Install the PostgreSQL client utilities first."
        )
    environment = os.environ.copy()
    temporary_directory: tempfile.TemporaryDirectory[str] | None = None
    if dsn:
        safe_dsn, details = _connection_details(dsn)
        arguments = [safe_dsn if item == "__DSN__" else item for item in arguments]
        password = details.get("password")
        if password:
            temporary_directory = tempfile.TemporaryDirectory(prefix="cherry-pgpass-")
            passfile = Path(temporary_directory.name) / "pgpass"
            line = ":".join(
                _pgpass_escape(str(details.get(name) or "*"))
                for name in ("host", "port", "dbname", "user", "password")
            )
            passfile.write_text(line + "\n", encoding="utf-8")
            os.chmod(passfile, 0o600)
            environment["PGPASSFILE"] = str(passfile)
    try:
        completed = subprocess.run(
            [executable, *arguments],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=environment,
        )
        if completed.returncode != 0:
            raise PostgresBackupError(
                f"{executable} failed with exit code {completed.returncode}; "
                "credentials and command output were withheld."
            )
    except subprocess.TimeoutExpired as exc:
        raise PostgresBackupError(f"{executable} exceeded its {timeout_seconds}-second timeout.") from exc
    except OSError as exc:
        raise PostgresBackupError(f"Could not start {executable}.") from exc
    finally:
        if temporary_directory is not None:
            temporary_directory.cleanup()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def backup_postgres_database(
    dsn: str,
    output_path: str | Path,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Create an atomic custom-format archive and a checksum manifest."""
    _ensure_client_compatibility(dsn)
    _safe_dsn, details = _connection_details(dsn)
    output = Path(output_path).expanduser().resolve()
    manifest_path = Path(str(output) + ".manifest.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    if not overwrite and (output.exists() or manifest_path.exists()):
        raise PostgresBackupError("Backup destination already exists; pass overwrite=True to replace it.")

    fd, temporary_name = tempfile.mkstemp(prefix=".cherry-backup-", suffix=".dump", dir=str(output.parent))
    os.close(fd)
    temporary_archive = Path(temporary_name)
    try:
        _run_client(
            "pg_dump",
            ["--no-password", "--format=custom", "--no-owner", "--no-acl", "--file", str(temporary_archive), "--dbname", "__DSN__"],
            dsn=dsn,
        )
        _run_client("pg_restore", ["--list", str(temporary_archive)])
        os.chmod(temporary_archive, 0o600)
        manifest = {
            "schema_version": 1,
            "format": "postgresql-custom",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "database": details.get("dbname"),
            "size_bytes": temporary_archive.stat().st_size,
            "sha256": _sha256(temporary_archive),
        }
        manifest_tmp = manifest_path.with_name(manifest_path.name + ".tmp")
        manifest_tmp.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        os.chmod(manifest_tmp, 0o600)
        os.replace(temporary_archive, output)
        os.replace(manifest_tmp, manifest_path)
        return {"success": True, "archive": str(output), "manifest": str(manifest_path), **manifest}
    finally:
        if temporary_archive.exists():
            temporary_archive.unlink(missing_ok=True)


def verify_postgres_backup(
    archive_path: str | Path,
    manifest_path: str | Path | None = None,
) -> dict[str, Any]:
    """Verify archive checksum, size, manifest contract and pg_restore readability."""
    archive = Path(archive_path).expanduser().resolve()
    manifest_file = Path(manifest_path).expanduser().resolve() if manifest_path else Path(str(archive) + ".manifest.json")
    if not archive.is_file() or not manifest_file.is_file():
        raise PostgresBackupError("Backup archive or checksum manifest is missing.")
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PostgresBackupError("Backup checksum manifest is invalid.") from exc
    if manifest.get("schema_version") != 1 or manifest.get("format") != "postgresql-custom":
        raise PostgresBackupError("Unsupported PostgreSQL backup manifest.")
    if archive.stat().st_size != manifest.get("size_bytes") or _sha256(archive) != manifest.get("sha256"):
        raise PostgresBackupError("Backup checksum or file size does not match its manifest.")
    _run_client("pg_restore", ["--list", str(archive)])
    return {
        "valid": True,
        "archive": str(archive),
        "size_bytes": archive.stat().st_size,
        "sha256": manifest["sha256"],
        "created_at": manifest["created_at"],
        "database": manifest.get("database"),
    }


def restore_postgres_backup(
    archive_path: str | Path,
    target_dsn: str,
) -> dict[str, Any]:
    """Restore into an empty target database and validate the mission schema."""
    archive = Path(archive_path).expanduser().resolve()
    verification = verify_postgres_backup(archive)
    _ensure_client_compatibility(target_dsn)
    _safe_dsn, _details = _connection_details(target_dsn)
    try:
        with psycopg.connect(target_dsn) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT "
                    "(SELECT COUNT(*) FROM information_schema.tables "
                    " WHERE table_schema NOT LIKE 'pg_%' AND table_schema <> 'information_schema') + "
                    "(SELECT COUNT(*) FROM information_schema.schemata "
                    " WHERE schema_name NOT LIKE 'pg_%' " + " AND schema_name NOT IN ('information_schema', 'public'))"
                )
                existing_objects = int(cursor.fetchone()[0])
    except Exception as exc:
        raise PostgresBackupError("Could not connect to the restore target database.") from exc
    if existing_objects:
        raise PostgresBackupError("Restore target is not empty; refusing to overwrite existing database objects.")

    _run_client(
        "pg_restore",
        ["--no-password", "--exit-on-error", "--no-owner", "--no-acl", "--dbname", "__DSN__", str(archive)],
        dsn=target_dsn,
    )
    try:
        from .postgres_store import PostgresMissionStore

        store = PostgresMissionStore(target_dsn)
        with store._connect() as conn:
            mission_count = int(conn.execute("SELECT COUNT(*) FROM p3_missions").fetchone()[0])
            audit_count = int(conn.execute("SELECT COUNT(*) FROM p3_audit_events").fetchone()[0])
    except Exception as exc:
        raise PostgresBackupError(
            "Archive restored, but the target failed CHERRY AI mission-schema validation."
        ) from exc
    return {
        "success": True,
        "archive": str(archive),
        "target_database": conninfo_to_dict(target_dsn).get("dbname"),
        "missions_restored": mission_count,
        "audit_events_restored": audit_count,
        "backup_sha256": verification["sha256"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify and restore CHERRY AI PostgreSQL mission backups.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    backup_parser = subparsers.add_parser("backup")
    backup_parser.add_argument("--postgres-dsn", default=os.getenv("VOSI_ORCHESTRATION_POSTGRES_DSN") or os.getenv("VOSI_DISTRIBUTED_DATABASE_URL", ""))
    backup_parser.add_argument("--output", required=True)
    backup_parser.add_argument("--overwrite", action="store_true")
    verify_parser = subparsers.add_parser("verify")
    verify_parser.add_argument("--archive", required=True)
    restore_parser = subparsers.add_parser("restore")
    restore_parser.add_argument("--archive", required=True)
    restore_parser.add_argument("--target-dsn", default=os.getenv("VOSI_ORCHESTRATION_POSTGRES_DSN") or os.getenv("VOSI_DISTRIBUTED_DATABASE_URL", ""))
    args = parser.parse_args()
    try:
        if args.command == "backup":
            result = backup_postgres_database(args.postgres_dsn, args.output, overwrite=args.overwrite)
        elif args.command == "verify":
            result = verify_postgres_backup(args.archive)
        else:
            result = restore_postgres_backup(args.archive, args.target_dsn)
    except (PostgresBackupError, OSError, psycopg.Error) as exc:
        print(json.dumps({"success": False, "error": str(exc)}))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
