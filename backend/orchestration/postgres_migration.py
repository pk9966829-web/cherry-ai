"""Non-destructive, idempotent migration of Part 3 SQLite mission data to PostgreSQL.

This is an operator-run migration tool, not a runtime store replacement. It keeps
SQLite untouched, copies every p3_* table in one PostgreSQL transaction, verifies
row equality/counts, and aborts on conflicting target data. Do not enable multiple
mission API replicas until a native PostgreSQL MissionStore is deployed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql


class MissionMigrationError(RuntimeError):
    """The source schema/data cannot be safely migrated without data loss."""


class _DryRunRollback(Exception):
    """Internal signal to roll back a fully validated dry run."""


_TABLE_PREFIX = "p3_"
_SAFE_DEFAULT = re.compile(r"^(?:NULL|-?\d+(?:\.\d+)?|'(?:[^']|'')*'|\(\s*-?\d+(?:\.\d+)?\s*\))$", re.I)


def _quote_identifier(value: str) -> sql.Identifier:
    if not value or "\x00" in value:
        raise MissionMigrationError("Invalid SQLite schema identifier.")
    return sql.Identifier(value)


def _sqlite_tables(source: sqlite3.Connection) -> list[str]:
    rows = source.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE ? ORDER BY rowid",
        (_TABLE_PREFIX + "%",),
    ).fetchall()
    names = [str(row[0]) for row in rows]
    if not names:
        raise MissionMigrationError("No Part 3 p3_* mission tables were found in the SQLite database.")
    if any(not re.fullmatch(r"p3_[a-zA-Z0-9_]+", name) for name in names):
        raise MissionMigrationError("The source contains an unexpected Part 3 table name.")
    return names


def _table_ddl(source: sqlite3.Connection, table: str) -> sql.Composed:
    columns = source.execute(f"PRAGMA table_info({_quote_pragma_name(table)})").fetchall()
    if not columns:
        raise MissionMigrationError(f"Could not inspect source table {table}.")
    definitions: list[sql.Composable] = []
    primary = sorted((int(row[5]), str(row[1])) for row in columns if int(row[5]) > 0)
    for _cid, name, declared_type, not_null, default, pk_order in columns:
        kind = (declared_type or "TEXT").upper().strip()
        if kind == "INTEGER" and table == "p3_audit_events" and name == "seq" and int(pk_order) == 1:
            pg_type = "BIGSERIAL"
        elif kind in {"INTEGER", "INT", "BIGINT"}:
            pg_type = "BIGINT"
        elif kind in {"REAL", "FLOAT", "DOUBLE"}:
            pg_type = "DOUBLE PRECISION"
        elif kind in {"TEXT", "VARCHAR", "CHAR"}:
            pg_type = "TEXT"
        elif kind in {"BLOB", "BYTEA"}:
            pg_type = "BYTEA"
        else:
            raise MissionMigrationError(f"Unsupported source type {kind!r} in {table}.{name}.")
        parts: list[sql.Composable] = [_quote_identifier(str(name)), sql.SQL(pg_type)]
        if int(pk_order) > 0 and len(primary) == 1:
            parts.append(sql.SQL("PRIMARY KEY"))
        elif bool(not_null):
            parts.append(sql.SQL("NOT NULL"))
        if default is not None:
            default_text = str(default).strip()
            if not _SAFE_DEFAULT.fullmatch(default_text):
                raise MissionMigrationError(f"Unsafe/unrecognized default in {table}.{name}; refusing to translate it.")
            parts.extend((sql.SQL("DEFAULT"), sql.SQL(default_text)))
        definitions.append(sql.SQL(" ").join(parts))
    if len(primary) > 1:
        definitions.append(
            sql.SQL("PRIMARY KEY ({})").format(
                sql.SQL(", ").join(_quote_identifier(name) for _, name in primary)
            )
        )
    foreign_rows = source.execute(f"PRAGMA foreign_key_list({_quote_pragma_name(table)})").fetchall()
    grouped: dict[int, list[tuple[int, str, str, str, str]]] = {}
    for row in foreign_rows:
        grouped.setdefault(int(row[0]), []).append((int(row[1]), str(row[2]), str(row[3]), str(row[4]), str(row[6] or "NO ACTION")))
    for fk_rows in grouped.values():
        fk_rows.sort(key=lambda item: item[0])
        target = fk_rows[0][1]
        from_cols = [_quote_identifier(item[2]) for item in fk_rows]
        to_cols = [_quote_identifier(item[3]) for item in fk_rows]
        action = fk_rows[0][4].upper()
        if action not in {"NO ACTION", "RESTRICT", "CASCADE", "SET NULL", "SET DEFAULT"}:
            raise MissionMigrationError(f"Unsupported foreign key action in {table}.")
        definitions.append(
            sql.SQL("FOREIGN KEY ({}) REFERENCES {} ({}) ON DELETE {}").format(
                sql.SQL(", ").join(from_cols),
                _quote_identifier(target),
                sql.SQL(", ").join(to_cols),
                sql.SQL(action),
            )
        )
    return sql.SQL("CREATE TABLE IF NOT EXISTS {} ({})").format(
        _quote_identifier(table), sql.SQL(", ").join(definitions)
    )


def _quote_pragma_name(name: str) -> str:
    # PRAGMA does not accept bind parameters. Double-quote and escape identifiers.
    return '"' + name.replace('"', '""') + '"'


def _create_indexes(source: sqlite3.Connection, pg: psycopg.Connection[Any], table: str) -> None:
    indexes = source.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL ORDER BY name",
        (table,),
    ).fetchall()
    with pg.cursor() as cur:
        for (statement,) in indexes:
            statement = str(statement).strip()
            if not statement.upper().startswith(("CREATE INDEX ", "CREATE UNIQUE INDEX ")):
                raise MissionMigrationError(f"Unsupported index definition on {table}.")
            # Index SQL is read from the trusted, application-created source schema.
            cur.execute(statement.replace("CREATE UNIQUE INDEX ", "CREATE UNIQUE INDEX IF NOT EXISTS ", 1)
                        .replace("CREATE INDEX ", "CREATE INDEX IF NOT EXISTS ", 1))
        # SQLite implements inline UNIQUE constraints as autoindexes with no SQL text.
        for seq, name, is_unique, origin, _partial in source.execute(
            f"PRAGMA index_list({_quote_pragma_name(table)})"
        ).fetchall():
            if not is_unique or origin != "u":
                continue
            indexed = source.execute(
                f"PRAGMA index_info({_quote_pragma_name(str(name))})"
            ).fetchall()
            names = [str(row[2]) for row in sorted(indexed, key=lambda row: int(row[0]))]
            if not names or any(not value for value in names):
                raise MissionMigrationError(f"Cannot safely translate unique constraint {name} on {table}.")
            index_name = f"cherry_mig_uq_{table}_{int(seq)}"
            cur.execute(
                sql.SQL("CREATE UNIQUE INDEX IF NOT EXISTS {} ON {} ({})").format(
                    _quote_identifier(index_name),
                    _quote_identifier(table),
                    sql.SQL(", ").join(_quote_identifier(value) for value in names),
                )
            )


def _row_key(columns: list[str], pk_columns: list[str], row: tuple[Any, ...]) -> tuple[Any, ...]:
    values = dict(zip(columns, row))
    return tuple(values[name] for name in pk_columns)


def migrate_sqlite_missions_to_postgres(
    sqlite_path: str | Path,
    postgres_dsn: str,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy Part 3 mission tables into PostgreSQL without deleting or rewriting SQLite."""
    source_path = Path(sqlite_path).expanduser().resolve()
    if not source_path.is_file():
        raise MissionMigrationError("The configured SQLite mission database does not exist.")
    if not postgres_dsn or len(postgres_dsn) > 4096:
        raise MissionMigrationError("A valid PostgreSQL DSN is required.")
    source = sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True)
    source.execute("PRAGMA foreign_keys=ON")
    try:
        tables = _sqlite_tables(source)
        report: dict[str, int] = {}
        dry_run_rollback = False
        with psycopg.connect(postgres_dsn) as pg:
            try:
                with pg.transaction():
                    with pg.cursor() as cur:
                        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("cherry_ai_part3_sqlite_migration_v1",))
                    for table in tables:
                        with pg.cursor() as cur:
                            cur.execute(_table_ddl(source, table))
                    for table in tables:
                        info = source.execute(f"PRAGMA table_info({_quote_pragma_name(table)})").fetchall()
                        columns = [str(row[1]) for row in info]
                        pk_columns = [str(row[1]) for row in sorted(info, key=lambda row: int(row[5])) if int(row[5]) > 0]
                        if not pk_columns:
                            raise MissionMigrationError(f"Source table {table} has no primary key; safe idempotent copy is impossible.")
                        rows = source.execute(
                            f"SELECT * FROM {_quote_pragma_name(table)} ORDER BY " +
                            ", ".join(_quote_pragma_name(name) for name in pk_columns)
                        ).fetchall()
                        placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in columns)
                        column_list = sql.SQL(", ").join(_quote_identifier(name) for name in columns)
                        insert = sql.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING RETURNING {}").format(
                            _quote_identifier(table),
                            column_list,
                            placeholders,
                            column_list,
                        )
                        lookup = sql.SQL("SELECT {} FROM {} WHERE {}").format(
                            sql.SQL(", ").join(_quote_identifier(name) for name in columns),
                            _quote_identifier(table),
                            sql.SQL(" AND ").join(
                                sql.SQL("{} = {}").format(_quote_identifier(name), sql.Placeholder())
                                for name in pk_columns
                            ),
                        )
                        with pg.cursor() as cur:
                            for row in rows:
                                cur.execute(insert, row)
                                inserted = cur.fetchone()
                                if inserted is None:
                                    cur.execute(lookup, _row_key(columns, pk_columns, row))
                                    existing = cur.fetchone()
                                    if existing is None or tuple(existing) != tuple(row):
                                        raise MissionMigrationError(
                                            f"Target conflict in {table}; existing row differs from SQLite. No migration changes were committed."
                                        )
                                elif tuple(inserted) != tuple(row):
                                    raise MissionMigrationError(
                                        f"Target read-back mismatch in {table}; no migration changes were committed."
                                    )
                        report[table] = len(rows)
                    for table in tables:
                        _create_indexes(source, pg, table)
                    # Preserve the audit-event AUTOINCREMENT high-water mark.
                    if "p3_audit_events" in tables:
                        with pg.cursor() as cur:
                            cur.execute(
                                "SELECT setval(pg_get_serial_sequence('p3_audit_events', 'seq'), "
                                "GREATEST(COALESCE((SELECT MAX(seq) FROM p3_audit_events), 1), 1), "
                                "EXISTS(SELECT 1 FROM p3_audit_events))"
                            )
                    for table, expected in report.items():
                        with pg.cursor() as cur:
                            cur.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(_quote_identifier(table)))
                            actual = int(cur.fetchone()[0])
                        if actual < expected:
                            raise MissionMigrationError(f"Post-migration row count is short for {table}.")
                    if dry_run:
                        raise _DryRunRollback()
            except _DryRunRollback:
                dry_run_rollback = True
        return {"success": True, "dry_run": dry_run_rollback, "tables": report, "sqlite_unchanged": True}
    finally:
        source.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Safely migrate CHERRY AI Part 3 mission data from SQLite to PostgreSQL.")
    parser.add_argument("--sqlite", default=os.getenv("VOSI_AGENT_DB_PATH", "backend/vosi_agent.db"))
    parser.add_argument("--postgres-dsn", default=os.getenv("VOSI_POSTGRES_DSN", ""))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        result = migrate_sqlite_missions_to_postgres(args.sqlite, args.postgres_dsn, dry_run=args.dry_run)
    except (MissionMigrationError, OSError, sqlite3.Error, psycopg.Error) as exc:
        print(json.dumps({"success": False, "error": str(exc)}))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
