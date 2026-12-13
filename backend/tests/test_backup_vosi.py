import json
import sqlite3
import tarfile
import io
import os

import pytest

import backup_vosi
from verify_backup_vosi import verify_backup


def test_backup_contains_integrity_checked_databases_and_account_uploads(tmp_path, monkeypatch):
    data = tmp_path / "data"
    output = tmp_path / "backups"
    uploads = data / "account_uploads"
    uploads.mkdir(parents=True)
    (uploads / "screen.jpg").write_bytes(b"private-screen-frame")

    db_paths = {}
    for name in ("agent", "companion", "screen"):
        path = data / f"{name}.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE sample (value TEXT)")
            db.execute("INSERT INTO sample VALUES (?)", (name,))
        db_paths[name] = path

    monkeypatch.setattr(backup_vosi, "DATA_DIR", data)
    monkeypatch.setattr(backup_vosi, "OUTPUT_DIR", output)
    monkeypatch.setattr(backup_vosi, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(backup_vosi, "DATABASES", db_paths)

    assert backup_vosi.main() == 0
    archives = list(output.glob("vosi-backup-*.tar.gz"))
    assert len(archives) == 1
    with tarfile.open(archives[0], "r:gz") as archive:
        names = set(archive.getnames())
        assert "vosi/manifest.json" in names
        assert "vosi/account_uploads/screen.jpg" in names
        manifest = json.load(archive.extractfile("vosi/manifest.json"))
        assert {item["name"] for item in manifest["databases"]} == set(db_paths)
        assert manifest["secrets_included"] is False
        for name in db_paths:
            member = archive.extractfile(f"vosi/databases/{name}.sqlite3")
            restored = tmp_path / f"{name}-restored.sqlite3"
            restored.write_bytes(member.read())
            with sqlite3.connect(restored) as db:
                assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                assert db.execute("SELECT value FROM sample").fetchone()[0] == name



def test_backup_verifier_checks_database_integrity_and_manifest(tmp_path, monkeypatch):
    data = tmp_path / "data"
    output = tmp_path / "backups"
    uploads = data / "account_uploads"
    uploads.mkdir(parents=True)
    database_path = data / "agent.sqlite3"
    with sqlite3.connect(database_path) as db:
        db.execute("CREATE TABLE sample (value TEXT)")
        db.execute("INSERT INTO sample VALUES ('verified')")

    monkeypatch.setattr(backup_vosi, "DATA_DIR", data)
    monkeypatch.setattr(backup_vosi, "OUTPUT_DIR", output)
    monkeypatch.setattr(backup_vosi, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(backup_vosi, "DATABASES", {"agent": database_path})

    assert backup_vosi.main() == 0
    archive = next(output.glob("vosi-backup-*.tar.gz"))
    result = verify_backup(archive)
    assert result["databases_verified"] == ["agent"]
    assert result["upload_files"] == 0
    assert result["secrets_included"] is False
    if os.name == "posix":
        import stat
        assert stat.S_IMODE(archive.stat().st_mode) == 0o600


def test_backup_verifier_rejects_path_traversal(tmp_path):
    archive_path = tmp_path / "malicious.tar.gz"
    payload = b"not a valid backup"
    with tarfile.open(archive_path, "w:gz") as archive:
        member = tarfile.TarInfo("vosi/../../outside.txt")
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))

    with pytest.raises(ValueError, match="unsafe path"):
        verify_backup(archive_path)


def test_backup_refuses_symlinked_uploads(tmp_path, monkeypatch):
    data = tmp_path / "data"
    output = tmp_path / "backups"
    uploads = data / "account_uploads"
    uploads.mkdir(parents=True)
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("must never enter backup", encoding="utf-8")
    link = uploads / "linked-secret.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is not available on this runner.")

    monkeypatch.setattr(backup_vosi, "DATA_DIR", data)
    monkeypatch.setattr(backup_vosi, "OUTPUT_DIR", output)
    monkeypatch.setattr(backup_vosi, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(backup_vosi, "DATABASES", {})

    with pytest.raises(RuntimeError, match="symbolic link|unsupported file entry"):
        backup_vosi.main()
    assert not list(output.glob("vosi-backup-*.tar.gz"))


def test_backup_verifier_rejects_unknown_manifest_fields(tmp_path):
    archive_path = tmp_path / "unexpected-manifest.tar.gz"
    manifest = {
        "format": 1,
        "created_at": "2026-12-12T00:00:00+00:00",
        "databases": [],
        "account_uploads_included": False,
        "secrets_included": False,
        "unexpected_secret_field": "must not be accepted",
    }
    payload = json.dumps(manifest).encode("utf-8")
    with tarfile.open(archive_path, "w:gz") as archive:
        root = tarfile.TarInfo("vosi")
        root.type = tarfile.DIRTYPE
        archive.addfile(root)
        item = tarfile.TarInfo("vosi/manifest.json")
        item.size = len(payload)
        archive.addfile(item, io.BytesIO(payload))

    with pytest.raises(ValueError, match="manifest is invalid"):
        verify_backup(archive_path)


def test_backup_rejects_database_directory_instead_of_silently_skipping(tmp_path, monkeypatch):
    data = tmp_path / "data"
    output = tmp_path / "backups"
    data.mkdir()
    invalid_database = data / "agent.sqlite3"
    invalid_database.mkdir()
    monkeypatch.setattr(backup_vosi, "DATA_DIR", data)
    monkeypatch.setattr(backup_vosi, "OUTPUT_DIR", output)
    monkeypatch.setattr(backup_vosi, "UPLOAD_DIR", data / "account_uploads")
    monkeypatch.setattr(backup_vosi, "DATABASES", {"agent": invalid_database})

    with pytest.raises(RuntimeError, match="not a regular file"):
        backup_vosi.main()
    assert not list(output.glob("vosi-backup-*.tar.gz"))


def test_backup_enforces_total_upload_size_before_publishing(tmp_path, monkeypatch):
    data = tmp_path / "data"
    output = tmp_path / "backups"
    uploads = data / "account_uploads"
    uploads.mkdir(parents=True)
    (uploads / "large.bin").write_bytes(b"12345")
    monkeypatch.setattr(backup_vosi, "DATA_DIR", data)
    monkeypatch.setattr(backup_vosi, "OUTPUT_DIR", output)
    monkeypatch.setattr(backup_vosi, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(backup_vosi, "DATABASES", {})
    monkeypatch.setattr(backup_vosi, "MAX_TOTAL_BYTES", 4)

    with pytest.raises(RuntimeError, match="remaining backup size limit"):
        backup_vosi.main()
    assert not list(output.glob("vosi-backup-*.tar.gz"))



def test_isolated_restore_rehydrates_verified_backup_without_touching_live_data(tmp_path, monkeypatch):
    import restore_backup_vosi

    data = tmp_path / "data"
    output = tmp_path / "backups"
    uploads = data / "account_uploads"
    uploads.mkdir(parents=True)
    (uploads / "receipt.txt").write_text("upload-content", encoding="utf-8")
    db_paths = {}
    for name in ("agent", "companion", "screen"):
        path = data / f"{name}.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE marker (value TEXT)")
            db.execute("INSERT INTO marker VALUES (?)", (f"db-{name}",))
        db_paths[name] = path

    monkeypatch.setattr(backup_vosi, "DATA_DIR", data)
    monkeypatch.setattr(backup_vosi, "OUTPUT_DIR", output)
    monkeypatch.setattr(backup_vosi, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(backup_vosi, "DATABASES", db_paths)
    assert backup_vosi.main() == 0
    archive = next(output.glob("vosi-backup-*.tar.gz"))

    live_sentinel = data / "live-sentinel.txt"
    live_sentinel.write_text("must-not-be-overwritten", encoding="utf-8")
    destination = tmp_path / "isolated-restore"
    result = restore_backup_vosi.restore_to_new_directory(archive, destination)

    assert result["live_data_modified"] is False
    assert result["databases_verified"] == ["agent", "companion", "screen"]
    assert (destination / "data" / "account_uploads" / "receipt.txt").read_text(encoding="utf-8") == "upload-content"
    for name in db_paths:
        restored = destination / "data" / "databases" / f"{name}.sqlite3"
        with sqlite3.connect(restored) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert db.execute("SELECT value FROM marker").fetchone()[0] == f"db-{name}"
    assert live_sentinel.read_text(encoding="utf-8") == "must-not-be-overwritten"


def test_isolated_restore_refuses_existing_destination(tmp_path):
    import restore_backup_vosi

    destination = tmp_path / "existing"
    destination.mkdir()
    sentinel = destination / "keep.txt"
    sentinel.write_text("preserve", encoding="utf-8")
    archive = tmp_path / "not-used.tar.gz"
    with pytest.raises(ValueError, match="must not exist"):
        restore_backup_vosi.restore_to_new_directory(archive, destination)
    assert sentinel.read_text(encoding="utf-8") == "preserve"
