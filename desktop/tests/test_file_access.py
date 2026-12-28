from __future__ import annotations

from pathlib import Path

import pytest

from desktop.file_access import FileAccessError, list_known_folder, resolve_known_folder


def _make_roots(tmp_path: Path, monkeypatch):
    for folder in ("Desktop", "Documents", "Downloads"):
        (tmp_path / folder).mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))


def test_lists_only_names_and_basic_metadata_in_known_folder(tmp_path, monkeypatch):
    _make_roots(tmp_path, monkeypatch)
    docs = tmp_path / "Documents"
    (docs / "notes.txt").write_text("private contents must not be returned", encoding="utf-8")
    (docs / "Projects").mkdir()

    result = list_known_folder("documents")

    assert result["root"] == "documents"
    assert result["entry_count"] == 2
    assert result["entries"] == [
        {"name": "notes.txt", "kind": "file", "size_bytes": len("private contents must not be returned")},
        {"name": "Projects", "kind": "folder", "size_bytes": None},
    ]
    assert "private contents" not in repr(result)


def test_rejects_absolute_paths_parent_traversal_and_unknown_roots(tmp_path, monkeypatch):
    _make_roots(tmp_path, monkeypatch)
    for root, relative in (
        ("documents", "../Desktop"),
        ("documents", "C:Windows\\\\System32"),
        ("documents", "folder:stream"),
        ("documents", str(tmp_path / "Desktop")),
        ("system", "."),
    ):
        with pytest.raises(FileAccessError):
            resolve_known_folder(root, relative)


def test_listing_is_bounded_to_one_hundred_entries(tmp_path, monkeypatch):
    _make_roots(tmp_path, monkeypatch)
    docs = tmp_path / "Documents"
    for index in range(105):
        (docs / f"file-{index:03}.txt").touch()

    result = list_known_folder("documents")

    assert result["entry_count"] == 30
    assert result["truncated"] is True

from desktop.file_access import preview_known_file


def test_preview_reads_only_bounded_utf8_text(tmp_path, monkeypatch):
    _make_roots(tmp_path, monkeypatch)
    docs = tmp_path / "Documents"
    (docs / "guide.md").write_text("A" * 5000, encoding="utf-8")

    result = preview_known_file("documents", "guide.md")

    assert result["name"] == "guide.md"
    assert result["preview"] == "A" * 4000
    assert result["preview_chars"] == 4000
    assert result["truncated"] is True
    assert result["size_bytes"] == 5000


def test_preview_rejects_sensitive_hidden_binary_and_unsupported_files(tmp_path, monkeypatch):
    _make_roots(tmp_path, monkeypatch)
    docs = tmp_path / "Documents"
    (docs / ".notes.txt").write_text("hidden", encoding="utf-8")
    (docs / "api_token.txt").write_text("sensitive", encoding="utf-8")
    (docs / "image.png").write_bytes(b"not text")
    (docs / "bad.txt").write_bytes(bytes([0xFF, 0xFE]))

    for name in (".notes.txt", "api_token.txt", "image.png", "bad.txt"):
        with pytest.raises(FileAccessError):
            preview_known_file("documents", name)


def test_preview_rejects_oversized_and_nul_containing_files(tmp_path, monkeypatch):
    _make_roots(tmp_path, monkeypatch)
    docs = tmp_path / "Documents"
    (docs / "large.txt").write_bytes(b"x" * (256 * 1024 + 1))
    (docs / "binary.txt").write_bytes(b"hello" + bytes([0]) + b"world")

    for name in ("large.txt", "binary.txt"):
        with pytest.raises(FileAccessError):
            preview_known_file("documents", name)

from desktop.file_access import create_known_text_file


def test_create_known_text_file_is_create_only_and_returns_hash_metadata(tmp_path, monkeypatch):
    _make_roots(tmp_path, monkeypatch)
    content = "# Project notes" + chr(10) + "Hello"
    result = create_known_text_file("documents", "notes.md", content)
    target = tmp_path / "Documents" / "notes.md"

    assert target.read_text(encoding="utf-8") == content
    assert result["created"] is True
    assert result["size_bytes"] == len(content.encode("utf-8"))
    assert len(result["sha256"]) == 64
    with pytest.raises(FileAccessError, match="already exists"):
        create_known_text_file("documents", "notes.md", "overwrite attempt")


def test_create_known_text_file_rejects_unsafe_destinations_and_content(tmp_path, monkeypatch):
    _make_roots(tmp_path, monkeypatch)
    for path, content in (
        ("../outside.md", "hello"),
        ("C:outside.md", "hello"),
        (".hidden.md", "hello"),
        ("api_token.md", "hello"),
        ("notes:stream.md", "hello"),
        ("notes.pdf", "hello"),
        ("new.md", "x" * 4001),
        ("new.txt", "bad" + chr(0) + "content"),
    ):
        with pytest.raises(FileAccessError):
            create_known_text_file("documents", path, content)
