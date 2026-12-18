"""Covers kept as image files (cover.jpg…) next to songs that have none inside: shown everywhere a
cover is, and "Save covers as files" can take the covers out of the songs (one undo puts them back)."""

import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codetta.core.engine import MetadataEngine
from codetta.core.foldercovers import FolderCovers
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR
from tests.test_subsonic import call, turn_on

JPG = (FIXTURES_DIR / "cover.jpg").read_bytes()
PNG = (FIXTURES_DIR / "cover.png").read_bytes()
PASSWORD = "correct horse battery"


def song(folder, name="01.flac", art=None, tags=None):
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy2(FIXTURES_DIR / "sample.flac", folder / name)
    e = MetadataEngine()
    e.update_artwork(folder / name, art)
    e.update_tags(folder / name, tags or {"album": folder.name, "albumartist": "Artist", "artist": "Artist", "title": name})


@pytest.fixture
def lib(tmp_path):
    music = tmp_path / "music"
    song(music / "Artist/Files Album")  # no cover inside, cover.jpg beside it
    song(music / "Artist/Files Album", "02.flac")
    (music / "Artist/Files Album/cover.jpg").write_bytes(JPG)
    song(music / "Artist/Disc Album/CD1")  # the cover is in the album folder above
    (music / "Artist/Disc Album/folder.png").write_bytes(PNG)
    song(music / "Artist/Booklet Only")  # a scan isn't a cover
    (music / "Artist/Booklet Only/booklet-01.jpg").write_bytes(JPG)
    for n in ("01.flac", "02.flac", "03.flac"):  # covers inside, to take out
        song(music / "Artist/Embedded Album", n, JPG)
    return music


@pytest.fixture
def client(lib, tmp_path):
    with TestClient(create_app(Settings(music_dir=lib, config_dir=tmp_path / "config"))) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):  # the index scans in the background
            if c.get("/api/search", params={"q": "Files Album"}).json().get("tracks"):
                break
            time.sleep(0.05)
        yield c


def tracks(c, folder):
    return {t["name"]: t for t in c.get("/api/browse", params={"path": folder}).json()["tracks"]}


def test_finding_the_picture(lib):
    covers = FolderCovers(lib)
    assert covers.for_track("Artist/Files Album/01.flac")["file"] == "Artist/Files Album/cover.jpg"
    assert covers.for_track("Artist/Disc Album/CD1/01.flac")["file"] == "Artist/Disc Album/folder.png"
    assert covers.for_track("Artist/Booklet Only/01.flac") is None
    (lib / "Artist/Booklet Only/cover.jpg").write_bytes(b"not a picture")  # broken: shows nothing, not a broken image
    covers.forget()
    assert covers.for_track("Artist/Booklet Only/01.flac") is None
    (lib / "Artist/Booklet Only/cover.jpg").unlink()
    (lib / "Artist/Files Album/folder.jpg").write_bytes(PNG)  # cover beats folder
    covers.forget()
    assert covers.for_track("Artist/Files Album/01.flac")["file"] == "Artist/Files Album/cover.jpg"
    track = {"tags": {}}
    assert covers.fill("Artist/Files Album/01.flac", track)["art"]["file"] and "art" not in track  # never changed in place


def test_songs_without_a_cover_inside_show_the_folders(client):
    t = tracks(client, "Artist/Files Album")["01.flac"]
    assert t["art"]["file"] == "Artist/Files Album/cover.jpg" and t["art"]["hash"]
    res = client.get("/api/art", params={"path": t["path"]})
    assert res.status_code == 200 and res.content == JPG
    assert client.get("/api/art", params={"path": t["path"], "size": 64}).headers["content-type"] == "image/jpeg"
    disc = tracks(client, "Artist/Disc Album/CD1")["01.flac"]
    assert client.get("/api/art", params={"path": disc["path"]}).content == PNG
    assert tracks(client, "Artist/Booklet Only")["01.flac"]["art"] is None
    assert client.get("/api/art", params={"path": "Artist/Booklet Only/01.flac"}).status_code == 404
    # Search and the folder grid know it too.
    found = client.get("/api/search", params={"q": "Files Album"}).json()["tracks"]
    assert found and all(x["art"] and x["art"]["file"] for x in found)


def test_a_picture_added_later_shows_up(client, lib):
    assert tracks(client, "Artist/Booklet Only")["01.flac"]["art"] is None
    (lib / "Artist/Booklet Only/front.jpg").write_bytes(JPG)
    t = tracks(client, "Artist/Booklet Only")["01.flac"]
    assert t["art"]["file"] == "Artist/Booklet Only/front.jpg"


def test_music_apps_get_the_folders_cover(client):
    pw = turn_on(client)
    _, body = call(client, "getAlbumList2", pw, type="alphabeticalByName", size=50)
    albums = {a["name"]: a for a in body["albumList2"]["album"]}
    assert albums["Files Album"].get("coverArt")
    r, _ = call(client, "getCoverArt", pw, id=albums["Files Album"]["coverArt"])
    assert r.status_code == 200 and r.content == JPG


def test_taking_covers_out_of_the_songs_and_undo(client, lib):
    e = MetadataEngine()
    d = client.post("/api/covers/export", json={"folder": "Artist/Embedded Album", "strip": True}).json()
    assert d["stripping"] == 3 and d["strip_bytes"] == 3 * len(JPG)
    assert all(e.read_artwork(lib / f"Artist/Embedded Album/0{n}.flac") for n in (1, 2, 3))  # a preview changes nothing
    r = client.post("/api/covers/export", json={"folder": "Artist/Embedded Album", "strip": True, "dry_run": False}).json()
    assert (r["written"], r["stripped"]) == (1, 3)
    assert (lib / "Artist/Embedded Album/cover.jpg").read_bytes() == JPG
    assert not any(e.read_artwork(lib / f"Artist/Embedded Album/0{n}.flac") for n in (1, 2, 3))
    t = tracks(client, "Artist/Embedded Album")["01.flac"]
    assert t["art"]["file"] == "Artist/Embedded Album/cover.jpg"  # still shown, from the file
    assert client.get("/api/art", params={"path": t["path"]}).content == JPG
    entry = client.get("/api/activity").json()[0]
    assert entry["message"] == "Exported covers: 1 album, taken out of 3 songs" and entry["can_undo"]
    client.post(f"/api/activity/{entry['id']}/undo")  # one undo: the covers go back in, the file goes
    assert all(e.read_artwork(lib / f"Artist/Embedded Album/0{n}.flac").data == JPG for n in (1, 2, 3))
    assert not (lib / "Artist/Embedded Album/cover.jpg").exists()


def test_covers_stay_in_when_another_picture_would_show(client, lib):
    (lib / "Artist/Embedded Album/cover.png").write_bytes(PNG)  # a different picture that wins over folder.jpg
    d = client.post("/api/covers/export", json={"folder": "Artist/Embedded Album", "name": "folder", "strip": True}).json()
    assert d["stripping"] == 0 and d["preview"][0]["strip_blocked"] == "cover.png"


def test_a_song_with_its_own_cover_keeps_it(client, lib):
    MetadataEngine().update_artwork(lib / "Artist/Embedded Album/03.flac", PNG)  # not the album's picture
    r = client.post("/api/covers/export", json={"folder": "Artist/Embedded Album", "strip": True, "dry_run": False}).json()
    assert r["stripped"] == 2
    assert MetadataEngine().read_artwork(lib / "Artist/Embedded Album/03.flac").data == PNG


def test_an_existing_different_cover_file_keeps_the_songs_covers(client, lib):
    (lib / "Artist/Embedded Album/cover.jpg").write_bytes(PNG)
    d = client.post("/api/covers/export", json={"folder": "Artist/Embedded Album", "strip": True}).json()
    assert d["preview"][0]["status"] == "exists" and d["stripping"] == 0


def test_music_apps_get_a_thumbnail_made_before_without_opening_anything(client, monkeypatch):
    """A cover a music app saw once comes straight from the cover cache after that: neither the song
    nor the folder's picture is read again (scrolling a grid of albums stays light on the disk)."""
    pw = turn_on(client)
    _, body = call(client, "getAlbumList2", pw, type="alphabeticalByName", size=50)
    albums = {a["name"]: a for a in body["albumList2"]["album"]}
    first = {n: call(client, "getCoverArt", pw, id=albums[n]["coverArt"], size=32)[0].content
             for n in ("Embedded Album", "Files Album")}
    opened = []
    real = Path.read_bytes
    monkeypatch.setattr(MetadataEngine, "read_artwork", lambda self, p: opened.append(p))
    monkeypatch.setattr(Path, "read_bytes", lambda self: opened.append(self) if self.suffix in (".jpg", ".png") and "cover-cache" not in str(self) else real(self))
    for name, before in first.items():
        r, _ = call(client, "getCoverArt", pw, id=albums[name]["coverArt"], size=32)
        assert r.status_code == 200 and r.content == before and r.headers["content-type"] == "image/jpeg"
    assert opened == []


def test_the_page_gets_a_folder_pictures_thumbnail_without_reading_it_again(client, monkeypatch):
    path = tracks(client, "Artist/Files Album")["01.flac"]["path"]
    before = client.get("/api/art", params={"path": path, "size": 32}).content
    real = Path.read_bytes
    read = []
    monkeypatch.setattr(Path, "read_bytes", lambda self: read.append(self) if self.name == "cover.jpg" else real(self))
    assert client.get("/api/art", params={"path": path, "size": 32}).content == before
    assert read == []


def test_per_pass_seen_avoids_repeated_folder_stats(lib, monkeypatch):
    covers = FolderCovers(lib)
    look_calls = []
    real_look = covers._look

    def counting_look(folder):
        look_calls.append(folder)
        return real_look(folder)

    monkeypatch.setattr(covers, "_look", counting_look)
    seen = {}
    for n in ("01.flac", "02.flac"):
        assert covers.fill(f"Artist/Files Album/{n}", {"tags": {}}, seen)["art"]["file"] == "Artist/Files Album/cover.jpg"
    assert look_calls == ["Artist/Files Album"]
