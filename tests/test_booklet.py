"""Tests for the Roon-style Album Booklet & Scans endpoints (/api/album/extras and /api/album/extra)."""
from __future__ import annotations

import io
import shutil

from fastapi.testclient import TestClient
from PIL import Image

from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR


def _jpeg(color=(100, 150, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, "JPEG")
    return buf.getvalue()


def test_album_extras_lists_and_serves_booklets_scans_and_notes(tmp_path):
    music = tmp_path / "music"
    album = music / "Artist" / "Album"
    scans = album / "Scans"
    scans.mkdir(parents=True)
    shutil.copy2(FIXTURES_DIR / "sample.flac", album / "01.flac")
    (album / "cover.jpg").write_bytes(_jpeg((200, 40, 40)))
    (album / "booklet.pdf").write_bytes(b"%PDF-1.4\n%fake booklet\n")
    (album / "rip.log").write_bytes("Exact Audio Copy log — café\n".encode("utf-8"))
    (scans / "back.jpg").write_bytes(_jpeg((40, 40, 200)))
    (album / ".hidden.jpg").write_bytes(_jpeg())  # dotfiles ignored
    (album / "fake.pdf").write_bytes(b"not a pdf")  # bad magic bytes rejected on fetch

    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        r = c.get("/api/album/extras", params={"folder": "Artist/Album"})
        assert r.status_code == 200
        items = r.json()["items"]
        names = [it["label"] for it in items]
        assert "booklet.pdf" in names
        assert "cover.jpg" in names
        assert "Scans/back.jpg" in names
        assert "rip.log" in names
        assert ".hidden.jpg" not in names
        # PDFs rank before images, images before text
        kinds = [it["kind"] for it in items]
        assert kinds.index("pdf") < kinds.index("image") < kinds.index("text")

        # Serve image scan
        ri = c.get("/api/album/extra", params={"path": "Artist/Album/Scans/back.jpg"})
        assert ri.status_code == 200 and ri.headers["content-type"] == "image/jpeg"

        # Serve valid PDF
        rp = c.get("/api/album/extra", params={"path": "Artist/Album/booklet.pdf"})
        assert rp.status_code == 200 and rp.headers["content-type"] == "application/pdf"

        # Reject fake PDF magic bytes
        rf = c.get("/api/album/extra", params={"path": "Artist/Album/fake.pdf"})
        assert rf.status_code == 415

        # Serve plain text / rip log
        rt = c.get("/api/album/extra", params={"path": "Artist/Album/rip.log"})
        assert rt.status_code == 200 and rt.headers["content-type"].startswith("text/plain")
        assert "Exact Audio Copy" in rt.text

        # Reject dotfiles and path traversal
        assert c.get("/api/album/extra", params={"path": "Artist/Album/.hidden.jpg"}).status_code == 404
        assert c.get("/api/album/extra", params={"path": "../etc/passwd"}).status_code in (400, 403, 404)
        assert c.get("/api/album/extras", params={"folder": "../"}).status_code in (400, 403, 404)
