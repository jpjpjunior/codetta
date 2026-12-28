"""Playlist covers: a picture of your own, or the one beside its file, and where they show (core/playlistcovers.py)."""

import io
import os
import shutil
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from codetta.core.engine import MetadataEngine
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR
from tests.test_musicbrainz import PASSWORD

RED, GREEN, TEAL, PLUM = (200, 20, 20), (20, 200, 20), (10, 120, 130), (120, 20, 120)


def picture(rgb, size=(400, 300), fmt="JPEG", **kw):
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, fmt, **kw)
    return buf.getvalue()


def shows(res, rgb):
    assert res.status_code == 200
    with Image.open(io.BytesIO(res.content)) as im:
        return all(abs(a - b) < 24 for a, b in zip(im.convert("RGB").getpixel((im.width // 2, im.height // 2)), rgb, strict=True))


@pytest.fixture
def client(tmp_path):
    engine = MetadataEngine()
    for i, rgb in enumerate((RED, GREEN)):
        d = tmp_path / "music" / "Artist" / f"Album {i}"
        d.mkdir(parents=True)
        shutil.copy2(FIXTURES_DIR / "sample.flac", d / "01.flac")
        engine.update_tags(d / "01.flac", {"title": f"Song {i}", "artist": "Artist", "albumartist": "Artist", "album": f"Album {i}", "tracknumber": "1"})
        engine.update_artwork(d / "01.flac", picture(rgb))
    with TestClient(create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config"))) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):
            if len(c.get("/api/yours", params={"view": "albums"}).json()["albums"]) == 2:
                break
            time.sleep(0.05)
        c.music = tmp_path / "music"
        yield c


def song(i):
    return f"Artist/Album {i}/01.flac"


def listed(c, pid):
    return next(p for p in c.get("/api/yours").json()["playlists"] if p["id"] == pid)


def app(c):
    """Ask as a music app does."""
    pw = c.put("/api/subsonic", json={"enabled": True}).json()["password"]
    ask = {"u": "owner", "p": pw, "f": "json"}
    return lambda what, **kw: c.get(f"/rest/{what}", params={**ask, **kw})


def test_a_picture_of_your_own_or_a_songs(client):
    c, url = client, "/api/playlists/{}/cover"
    pid = c.post("/api/playlists", json={"name": "Mine", "paths": [song(0), song(1)]}).json()["id"]
    url = url.format(pid)
    assert listed(c, pid)["cover"] == "" and listed(c, pid)["first"] == song(0) and c.get(url).status_code == 404
    where = Image.Exif()
    where[0x010E] = "my home address"
    assert c.put(url, content=picture(TEAL, fmt="PNG", exif=where)).status_code == 200
    assert shows(c.get(url), TEAL) and b"my home address" not in c.get(url).content
    first = listed(c, pid)["cover"]
    page = c.get("/api/yours", params={"view": "playlist", "id": pid}).json()
    assert first and page["cover"] == first and page["own_cover"] is True
    assert c.put(url, params={"path": song(1)}).status_code == 200 and shows(c.get(url), GREEN) and listed(c, pid)["cover"] != first
    # Not pictures, nor what's outside the library: the one there stays.
    assert c.put(url, content=b"<svg onload=alert(1)>").status_code == 422 and c.put(url, content=b"").status_code == 422
    assert c.put(url, params={"path": "../../etc/passwd"}).status_code == 400
    assert c.put(url, content=b"x" * (2 * 1024 * 1024)).status_code == 413 and shows(c.get(url), GREEN)
    assert c.delete(url).status_code == 200 and listed(c, pid)["cover"] == ""
    # Gone with its playlist: the next one never inherits it.
    c.put(url, content=picture(TEAL))
    c.delete(f"/api/playlists/{pid}")
    again = c.post("/api/playlists", json={"name": "Next", "paths": []}).json()["id"]
    assert listed(c, again)["cover"] == "" and c.put("/api/playlists/9999/cover", content=picture(TEAL)).status_code == 404


def test_music_apps_show_it(client):
    c, ask = client, app(client)
    pid = c.post("/api/playlists", json={"name": "Mine", "paths": [song(0)]}).json()["id"]
    art = lambda: ask("getPlaylist", id=pid).json()["subsonic-response"]["playlist"]["coverArt"]  # noqa: E731
    assert shows(ask("getCoverArt", id=art(), size=300), RED)  # its first song's album
    c.put(f"/api/playlists/{pid}/cover", content=picture(TEAL))
    mine = art()
    assert mine == f"pl-{pid}~{listed(c, pid)['cover']}" and shows(ask("getCoverArt", id=mine, size=300), TEAL)
    assert ask("getPlaylists").json()["subsonic-response"]["playlists"]["playlist"][0]["coverArt"] == mine
    c.delete(f"/api/playlists/{pid}/cover")
    assert shows(ask("getCoverArt", id=mine, size=300), RED)  # an app that still asks for the old one


def test_a_picture_beside_its_saved_file(client):
    """Navidrome's way (issue #72): Playlists/Rock.jpeg is the cover of Playlists/Rock.m3u8."""
    c, folder = client, client.music / "Playlists"
    pid = c.post("/api/playlists", json={"name": "Rock", "paths": [song(0)]}).json()["id"]
    c.put("/api/playlist-files/settings", json={"folder": "Playlists"})
    assert (folder / "Rock.m3u8").is_file() and listed(c, pid)["cover"] == ""
    (folder / "rock.JPEG").write_bytes(picture(TEAL))
    beside, url = listed(c, pid)["cover"], f"/api/playlists/{pid}/cover"
    assert beside and shows(c.get(url), TEAL) and c.get("/api/yours", params={"view": "playlist", "id": pid}).json()["own_cover"] is False
    (folder / "rock.JPEG").write_bytes(picture(PLUM, size=(500, 500)))  # another picture, same name
    assert listed(c, pid)["cover"] != beside and shows(c.get(url), PLUM)
    c.put(url, content=picture(GREEN))  # one chosen in Codetta wins, and the file stays as it is
    assert shows(c.get(url), GREEN) and (folder / "rock.JPEG").read_bytes() == picture(PLUM, size=(500, 500))
    c.delete(url)
    assert shows(c.get(url), PLUM)
    (folder / "rock.JPEG").write_bytes(b"not a picture")
    assert c.get(url).status_code == 404 and shows(app(c)("getCoverArt", id=f"pl-{pid}~x", size=300), RED)
    (folder / "rock.JPEG").unlink()
    assert listed(c, pid)["cover"] == ""


def test_the_picture_of_a_file_another_player_wrote(client):
    c, folder = client, client.music / "Playlists"
    folder.mkdir()
    (folder / "Rock.m3u8").write_text("#EXTM3U\n../Artist/Album 0/01.flac\n")
    (folder / "Rock.png").write_bytes(picture(TEAL, fmt="PNG"))
    # Imported: the picture comes along, and one chosen since stays when it's imported again.
    pid = c.post("/api/playlist-files/import", json={"paths": ["Playlists/Rock.m3u8"]}).json()["playlists"][0]["id"]
    url = f"/api/playlists/{pid}/cover"
    assert shows(c.get(url), TEAL)
    c.put(url, content=picture(GREEN))
    c.post("/api/playlist-files/import", json={"paths": ["Playlists/Rock.m3u8"]})
    assert shows(c.get(url), GREEN)
    c.delete(url)
    # Saved to the same folder as "Rock (2).m3u8", it still finds the picture by its own name.
    c.put("/api/playlist-files/settings", json={"folder": "Playlists"})
    assert (folder / "Rock (2).m3u8").is_file() and shows(c.get(url), TEAL)


def test_a_picture_that_leads_outside_the_library_isnt_read(client, tmp_path):
    c = client
    secret = tmp_path / "secret.jpg"
    secret.write_bytes(picture(TEAL))
    pid = c.post("/api/playlists", json={"name": "Rock", "paths": [song(0)]}).json()["id"]
    c.put("/api/playlist-files/settings", json={"folder": "Playlists"})
    os.symlink(secret, c.music / "Playlists" / "Rock.jpg")
    assert listed(c, pid)["cover"] == "" and c.get(f"/api/playlists/{pid}/cover").status_code == 404


def test_each_persons_own(client):
    c = client
    pid = c.post("/api/playlists", json={"name": "Rock", "paths": [song(0)]}).json()["id"]
    c.put("/api/playlist-files/settings", json={"folder": "Playlists"})
    (c.music / "Playlists" / "Rock.jpg").write_bytes(picture(TEAL))
    c.post("/api/people", json={"username": "sam", "password": "correct horse 2"})
    sam = TestClient(c.app)
    sam.post("/api/auth/login", json={"username": "sam", "password": "correct horse 2"})
    url = f"/api/playlists/{pid}/cover"
    assert sam.get(url).status_code == 404 and sam.put(url, content=picture(RED)).status_code == 404 and sam.delete(url).status_code == 404
    theirs = sam.post("/api/playlists", json={"name": "Rock", "paths": [song(1)]}).json()["id"]
    assert theirs == pid and listed(sam, theirs)["cover"] == ""  # the same number, and not the owner's picture
    assert sam.put(url, content=picture(RED)).status_code == 200 and shows(sam.get(url), RED) and shows(c.get(url), TEAL)
