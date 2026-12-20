"""Regression tests for SQLite covering indexes, FolderCovers.batch(), Catalog memos, and /api/yours ETag/304."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from codetta.core.foldercovers import FolderCovers
from codetta.core.index import LibraryIndex
from codetta.web.app import Settings, create_app
from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: F401 (fixture)


def test_sqlite_covering_indexes_used(tmp_path: Path):
    idx = LibraryIndex(tmp_path / "music", tmp_path / "index.sqlite3", lambda _p, _r: {})
    try:
        plan_fmt = " ".join(
            str(r[-1]) for r in idx.db.execute(
                "EXPLAIN QUERY PLAN SELECT path FROM files WHERE 1 AND (fmt = ?) AND (bits >= ?) ORDER BY nkey",
                ("flac", 24),
            ).fetchall()
        )
        assert "files_fmt_bits" in plan_fmt

        plan_lyr = " ".join(
            str(r[-1]) for r in idx.db.execute(
                "EXPLAIN QUERY PLAN SELECT path FROM files WHERE 1 AND (has_lyrics = 0) ORDER BY nkey"
            ).fetchall()
        )
        assert "files_missing_lyrics" in plan_lyr

        plan_rg = " ".join(
            str(r[-1]) for r in idx.db.execute(
                "EXPLAIN QUERY PLAN SELECT path FROM files WHERE 1 AND (has_rg = 0) ORDER BY nkey"
            ).fetchall()
        )
        assert "files_missing_rg" in plan_rg
    finally:
        idx.db.close()


def test_folder_covers_batch_deduplicates_folder_lookups(tmp_path: Path, monkeypatch):
    album = tmp_path / "Artist" / "Album"
    album.mkdir(parents=True)
    (album / "cover.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    fc = FolderCovers(tmp_path)
    calls: list[str] = []
    real_look = fc._look

    def spy_look(folder: str):
        calls.append(folder)
        return real_look(folder)

    monkeypatch.setattr(fc, "_look", spy_look)
    for_track, fill = fc.batch()
    for i in range(10):
        rel = f"Artist/Album/{i + 1:02d}.flac"
        out = fill(rel, {"path": rel, "art": None})
        assert out["art"] is not None
        assert for_track(rel) is not None
    assert calls == ["Artist/Album"]


def test_yours_albums_etag_304(album_dir, tmp_path: Path):  # noqa: F811
    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"))
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):
            if c.get("/api/yours", params={"view": "albums"}).json().get("albums"):
                break
            time.sleep(0.05)

        r1 = c.get("/api/yours", params={"view": "albums"})
        assert r1.status_code == 200
        etag = r1.headers.get("etag")
        assert etag and etag.startswith('W/"albums-')

        r2 = c.get("/api/yours", params={"view": "albums"}, headers={"If-None-Match": etag})
        assert r2.status_code == 304
        assert r2.content == b""
