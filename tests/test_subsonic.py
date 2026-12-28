"""Music apps: the Subsonic / OpenSubsonic API at /rest/."""

import hashlib
import time
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from codetta.core.subsonic import Catalog, check_login, make_id, read_id, to_xml, SubsonicError
from codetta.web.app import Settings, create_app
from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: F401 (fixture)


@pytest.fixture
def client(album_dir, tmp_path):  # noqa: F811
    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"))
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):  # the index scans in the background
            if c.get("/api/search", params={"q": "opening"}).json().get("tracks"):
                break
            time.sleep(0.05)
        yield c


def turn_on(c):
    return c.put("/api/subsonic", json={"enabled": True}).json()["password"]


def call(cl, method, pw, **extra):
    salt = "abc123"
    params = {"u": "owner", "t": hashlib.md5((pw + salt).encode()).hexdigest(), "s": salt, "v": "1.16.1",
              "c": "test", "f": "json", **extra}
    r = cl.get(f"/rest/{method}", params=params)
    return r, (r.json()["subsonic-response"] if r.headers["content-type"].startswith("application/json") else None)


def test_off_until_switched_on_and_never_opens_codettas_own_api(client):
    r = client.get("/rest/ping", params={"u": "owner", "p": "x", "f": "json"})
    body = r.json()["subsonic-response"]
    assert body["status"] == "failed" and body["error"]["code"] == 50
    anonymous = TestClient(client.app)
    assert anonymous.get("/api/subsonic").status_code == 401  # the settings need Codetta's sign-in
    assert anonymous.get("/api/browse", params={"path": ""}).status_code == 401
    assert client.get("/api/subsonic").json()["password"] == ""  # off: nothing to show


def test_signing_in_every_way(client):
    pw = turn_on(client)
    assert pw and len(pw) >= 20
    r, body = call(client, "ping", pw)
    assert body["status"] == "ok" and body["openSubsonic"] is True and body["type"] == "codetta"
    ok = lambda **p: client.get("/rest/ping.view", params={"f": "json", **p}).json()["subsonic-response"]  # noqa: E731
    assert ok(u="owner", p=pw)["status"] == "ok"
    assert ok(u="Owner", p="enc:" + pw.encode().hex())["status"] == "ok"
    assert ok(apiKey=pw)["status"] == "ok"
    assert ok(apiKey=pw, u="owner")["error"]["code"] == 43
    assert ok(apiKey="nope")["error"]["code"] == 44
    assert ok(u="owner", p="wrong")["error"]["code"] == 40
    assert ok(u="someone-else", p=pw)["error"]["code"] == 40
    assert ok(u="owner", p=PASSWORD)["error"]["code"] == 40  # the account password never works here


def test_a_new_app_password_signs_every_app_out(client):
    pw = turn_on(client)
    new = client.post("/api/subsonic/password").json()["password"]
    ok = lambda p: client.get("/rest/ping", params={"f": "json", "u": "owner", "p": p}).json()["subsonic-response"]  # noqa: E731
    assert new != pw and ok(new)["status"] == "ok" and ok(pw)["error"]["code"] == 40


def test_too_many_wrong_passwords_lock_out_for_a_while(client):
    pw = turn_on(client)
    for _ in range(8):
        client.get("/rest/ping", params={"u": "owner", "p": "wrong", "f": "json"})
    body = client.get("/rest/ping", params={"u": "owner", "p": pw, "f": "json"}).json()["subsonic-response"]
    assert body["status"] == "failed" and "Too many" in body["error"]["message"]


def test_a_picture_link_never_resets_the_count_of_wrong_passwords(client):
    from urllib.parse import parse_qs, urlsplit
    pw = turn_on(client)
    artist, _, _ = first_song_ids(client, pw)
    url = j(client, "getArtistInfo2", pw, id=artist)["artistInfo2"]["largeImageUrl"]
    picture = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}  # handed out to apps, opens without a password
    for _ in range(6):
        for _ in range(4):
            client.get("/rest/ping", params={"u": "owner", "p": "wrong", "f": "json"})
        client.get("/rest/getCoverArt", params=picture)  # used to wipe the count: endless guessing
    body = client.get("/rest/ping", params={"u": "owner", "p": pw, "f": "json"}).json()["subsonic-response"]
    assert body["status"] == "failed" and "Too many" in body["error"]["message"]


def test_xml_is_the_default(client):
    pw = turn_on(client)
    r = client.get("/rest/ping", params={"u": "owner", "p": pw})
    root = ET.fromstring(r.content)
    assert root.tag == "{http://subsonic.org/restapi}subsonic-response" and root.get("status") == "ok"
    assert root.get("openSubsonic") == "true"


def test_browsing_searching_and_streaming(client):
    pw = turn_on(client)
    _, body = call(client, "getArtists", pw)
    artists = [a for idx in body["artists"]["index"] for a in idx["artist"]]
    assert len(artists) == 1 and artists[0]["albumCount"] == 1
    _, body = call(client, "getArtist", pw, id=artists[0]["id"])
    album = body["artist"]["album"][0]
    _, body = call(client, "getAlbum", pw, id=album["id"])
    songs = body["album"]["song"]
    assert [s["title"] for s in songs] == ["opening", "Middle", "Closing"]  # in track order
    assert {s["suffix"] for s in songs} == {"flac", "mp3", "m4a"} and songs[0]["contentType"] == "audio/flac"
    _, body = call(client, "search3", pw, query="")  # what apps that sync the whole library send
    assert len(body["searchResult3"]["song"]) == 3
    _, body = call(client, "search3", pw, query="midd")
    assert [s["title"] for s in body["searchResult3"]["song"]] == ["Middle"]
    _, body = call(client, "getAlbumList2", pw, type="newest", size=5)
    assert body["albumList2"]["album"][0]["id"] == album["id"]
    _, body = call(client, "getIndexes", pw)
    folder = body["indexes"]["index"][0]["artist"][0]
    _, body = call(client, "getMusicDirectory", pw, id=folder["id"])
    sub = body["directory"]["child"][0]
    _, body = call(client, "getMusicDirectory", pw, id=sub["id"])
    assert len(body["directory"]["child"]) == 3
    # Streaming, with seeking
    r, _ = call(client, "stream", pw, id=songs[0]["id"])
    assert r.status_code == 200 and r.headers["content-type"] == "audio/flac" and r.content[:4] == b"fLaC"
    params = {"u": "owner", "p": pw, "id": songs[0]["id"]}
    part = client.get("/rest/stream", params=params, headers={"Range": "bytes=0-3"})
    assert part.status_code == 206 and part.content == b"fLaC"
    assert r.headers["access-control-allow-origin"] == "*"
    # Covers answer with an image or a "not found" error, never a crash
    r, body = call(client, "getCoverArt", pw, id=album["id"])
    assert r.status_code == 200 and (r.headers["content-type"].startswith("image/") or body["error"]["code"] == 70)


def test_ids_and_bad_ids(client):
    pw = turn_on(client)
    _, body = call(client, "getSong", pw, id=make_id("s", "../../etc/passwd"))
    assert body["error"]["code"] == 70
    _, body = call(client, "stream", pw, id="garbage")
    assert body["error"]["code"] == 70
    _, body = call(client, "getMusicDirectory", pw, id=make_id("d", "@deleted"))
    assert body["error"]["code"] == 70
    _, body = call(client, "getAlbum", pw)
    assert body["error"]["code"] == 10
    assert read_id(make_id("s", "Björk/Vespertine/01 – It's Not Up to You.flac")) == ("s", "Björk/Vespertine/01 – It's Not Up to You.flac")


def test_accepted_but_not_kept(client):
    pw = turn_on(client)
    for method in ("scrobble", "star", "unstar", "getStarred2", "getPlaylists", "getUser", "getLicense", "getGenres",
                   "getOpenSubsonicExtensions", "getMusicFolders", "getScanStatus", "getRandomSongs", "getNowPlaying"):
        _, body = call(client, method, pw, id="s-x")
        assert body["status"] == "ok", (method, body)
    _, body = call(client, "nosuchMethod", pw)
    assert body["error"]["code"] == 70


def test_catalog_groups_albums_by_tags_and_folders():
    rows = [("A/Alb/01.flac", 10, 1_700_000_000_000_000_000, {"tags": {"title": ["One"], "album": ["Alb"], "albumartist": ["A"],
                                                                       "tracknumber": ["2"]}, "format": "flac"}),
            ("A/Alb/CD2/01.flac", 10, 1, {"tags": {"title": ["Two"], "album": ["Alb"], "albumartist": ["A"], "discnumber": ["2"],
                                                   "tracknumber": ["1"]}}),
            ("A/Alb/00.flac", 10, 1, {"tags": {"title": ["Zero"], "album": ["Alb"], "albumartist": ["A"], "tracknumber": ["1"]}}),
            ("Loose/x.mp3", 10, 1, {"tags": {"title": ["X"]}}),
            ("Broken.flac", 10, 1, {"tags": {}, "error": "unreadable"})]
    cat = Catalog(rows)
    albums = {a.name: a for a in cat.albums.values()}
    assert set(albums) == {"Alb", "Loose"}  # multi-disc folders are one album; untagged files group by folder
    assert [cat.songs[s].path for s in albums["Alb"].songs] == ["A/Alb/00.flac", "A/Alb/01.flac", "A/Alb/CD2/01.flac"]
    assert len(cat.songs) == 4


def test_login_rules_and_xml_escaping():
    with pytest.raises(SubsonicError):
        check_login({"u": "a", "p": "x"}, "a", "")  # no app password yet: nothing gets in
    xml = to_xml({"status": "ok", "song": [{"title": 'A & "B" <C>'}]})
    assert ET.fromstring(xml).find("{http://subsonic.org/restapi}song").get("title") == 'A & "B" <C>'


def test_xml_stays_readable_with_control_characters_in_tags():
    # Old or badly tagged files carry them (a bell, a form feed). XML allows none, so one such
    # title made a whole album list or search result unreadable for every app using XML.
    body = {"status": "ok", "song": [{"title": "Bad\x07Title", "artist": "Tab\tand\nnewline"}],
            "lyrics": {"value": "verse\x0cchorus\x1b"}, "genres": ["Rock\x01"]}
    root = ET.fromstring(to_xml(body))
    ns = "{http://subsonic.org/restapi}"
    assert root.find(f"{ns}song").get("title") == "BadTitle"
    assert root.find(f"{ns}song").get("artist") == "Tab\tand\nnewline"  # allowed in XML: kept
    assert root.find(f"{ns}lyrics").text == "versechorus"
    assert root.find(f"{ns}genres").text == "Rock"


# --- 0.13: the full integration ------------------------------------------------------------------

def j(cl, method, pw, **extra):
    return call(cl, method, pw, **extra)[1]


def first_song_ids(c, pw):
    artist = j(c, "getArtists", pw)["artists"]["index"][0]["artist"][0]
    album = j(c, "getArtist", pw, id=artist["id"])["artist"]["album"][0]
    songs = j(c, "getAlbum", pw, id=album["id"])["album"]["song"]
    return artist["id"], album["id"], [s["id"] for s in songs]


def test_form_posts_work(client):
    pw = turn_on(client)
    r = client.post("/rest/ping.view", data={"u": "owner", "p": pw, "f": "json"})
    assert r.status_code == 200 and r.json()["subsonic-response"]["status"] == "ok"


def test_a_play_in_codetta_counts_for_its_album_like_one_in_a_music_app(client):
    """An album without a MusicBrainz ID never showed among the most or recently played albums in music apps
    when it was played in Codetta itself."""
    pw = turn_on(client)
    _artist, album, songs = first_song_ids(client, pw)
    song = j(client, "getSong", pw, id=songs[0])["song"]
    assert not song.get("musicBrainzId")
    assert client.post("/api/played", json={"path": song["path"]}).status_code == 200
    for kind in ("frequent", "recent"):
        listed = j(client, "getAlbumList2", pw, type=kind)["albumList2"].get("album", [])
        assert [a["id"] for a in listed] == [album], kind


def test_a_replaced_catalogue_leaves_memory_at_once(client):
    """Each tag edit makes a new catalogue. The old ones stayed until Python's rare deep clean-up, tens of
    megabytes each, and whatever had been worked out from one kept it even longer."""
    import gc
    import time
    import weakref
    pw = turn_on(client)
    cache, index = client.app.state.music_catalog, client.app.state.index
    cache.every = 0
    path = next(iter(index.random_paths(1)))
    gc.collect()
    gc.disable()
    try:
        for n in range(2):
            for url in ("/api/yours", "/api/yours?view=songs", "/api/stats", "/api/search/suggest?q=a", "/api/mixes/options"):
                assert client.get(url).status_code == 200
            j(client, "getGenres", pw)
            j(client, "search3", pw, query="a")
            old = weakref.ref(cache.get())
            assert client.patch("/api/tracks", json={"paths": [path], "changes": {"comment": f"edit {n}"}}).status_code == 200
            end = time.time() + 10
            while old() is not None and time.time() < end:
                cache.get()
                time.sleep(0.05)
            assert old() is None, gc.get_referrers(old())
    finally:
        gc.enable()


def test_going_up_from_a_top_level_folder(client):
    pw = turn_on(client)
    top = j(client, "getIndexes", pw)["indexes"]["index"][0]["artist"][0]
    d = j(client, "getMusicDirectory", pw, id=top["id"])["directory"]
    root = j(client, "getMusicDirectory", pw, id=d["parent"])
    assert root["status"] == "ok" and "parent" not in root["directory"]
    assert any(x["id"] == top["id"] for x in root["directory"]["child"])


def test_stars_ratings_and_plays_are_kept(client):
    pw = turn_on(client)
    artist, album, songs = first_song_ids(client, pw)
    params = [("u", "owner"), ("p", pw), ("f", "json"), ("id", songs[0]), ("id", songs[1]), ("albumId", album), ("artistId", artist)]
    assert client.get("/rest/star", params=params).json()["subsonic-response"]["status"] == "ok"
    starred = j(client, "getStarred2", pw)["starred2"]
    assert {s["id"] for s in starred["song"]} == {songs[0], songs[1]}
    assert starred["album"][0]["id"] == album and starred["artist"][0]["id"] == artist
    j(client, "unstar", pw, id=songs[1])
    assert [s["id"] for s in j(client, "getStarred2", pw)["starred2"]["song"]] == [songs[0]]
    j(client, "setRating", pw, id=songs[0], rating=5)
    for _ in range(2):
        j(client, "scrobble", pw, id=songs[0], submission="true")
    song = j(client, "getSong", pw, id=songs[0])["song"]
    assert song["starred"] and song["userRating"] == 5 and song["playCount"] == 2 and song["played"]
    assert j(client, "getAlbumList2", pw, type="frequent")["albumList2"]["album"][0]["id"] == album
    assert j(client, "getAlbumList2", pw, type="recent")["albumList2"]["album"][0]["id"] == album
    j(client, "scrobble", pw, id=songs[2], submission="false", c="Symfonium")
    now = j(client, "getNowPlaying", pw)["nowPlaying"]["entry"]
    assert now[0]["id"] == songs[2] and now[0]["playerName"] == "Symfonium"
    top = j(client, "getTopSongs", pw, artist=song["artist"])["topSongs"]["song"]
    assert top[0]["id"] == songs[0]


def test_playlists(client):
    pw = turn_on(client)
    _, _, songs = first_song_ids(client, pw)
    params = [("u", "owner"), ("p", pw), ("f", "json"), ("name", "Road trip"), ("songId", songs[2]), ("songId", songs[0])]
    pl = client.get("/rest/createPlaylist", params=params).json()["subsonic-response"]["playlist"]
    assert pl["name"] == "Road trip" and [e["id"] for e in pl["entry"]] == [songs[2], songs[0]] and pl["songCount"] == 2
    upd = [("u", "owner"), ("p", pw), ("f", "json"), ("playlistId", pl["id"]), ("name", "Trip"), ("songIdToAdd", songs[1]),
           ("songIndexToRemove", "0")]
    client.get("/rest/updatePlaylist", params=upd)
    got = j(client, "getPlaylist", pw, id=pl["id"])["playlist"]
    assert got["name"] == "Trip" and [e["id"] for e in got["entry"]] == [songs[0], songs[1]]
    assert [p["name"] for p in j(client, "getPlaylists", pw)["playlists"]["playlist"] if not p["id"].startswith("mix-")] == ["Trip"]
    j(client, "deletePlaylist", pw, id=pl["id"])
    assert j(client, "getPlaylist", pw, id=pl["id"])["error"]["code"] == 70


def test_a_huge_playlist_number_is_no_such_playlist(client):
    """Bigger than SQLite can store: "not found", never a server error."""
    pw = turn_on(client)
    huge = "9" * 25
    for method, key in (("getPlaylist", "id"), ("deletePlaylist", "id"), ("updatePlaylist", "playlistId"), ("createPlaylist", "playlistId")):
        r = client.get(f"/rest/{method}", params={"u": "owner", "p": pw, "f": "json", key: huge})
        assert r.status_code == 200 and r.json()["subsonic-response"]["status"] == "failed", (method, r.text)
    assert client.get("/api/yours", params={"view": "playlist", "id": huge}).status_code in (404, 422)


def test_play_queue_and_bookmarks(client):
    pw = turn_on(client)
    _, _, songs = first_song_ids(client, pw)
    q = [("u", "owner"), ("p", pw), ("f", "json"), ("id", songs[0]), ("id", songs[1]), ("current", songs[1]), ("position", "4200"),
         ("c", "Narjo")]
    client.get("/rest/savePlayQueue", params=q)
    queue = j(client, "getPlayQueue", pw)["playQueue"]
    assert [e["id"] for e in queue["entry"]] == [songs[0], songs[1]] and queue["current"] == songs[1]
    assert queue["position"] == 4200 and queue["changedBy"] == "Narjo"
    assert j(client, "getPlayQueueByIndex", pw)["playQueueByIndex"]["currentIndex"] == 1
    qi = [("u", "owner"), ("p", pw), ("f", "json"), ("id", songs[2]), ("currentIndex", "0")]
    client.get("/rest/savePlayQueueByIndex", params=qi)
    assert j(client, "getPlayQueue", pw)["playQueue"]["current"] == songs[2]
    j(client, "createBookmark", pw, id=songs[0], position=90000, comment="chapter 2")
    bm = j(client, "getBookmarks", pw)["bookmarks"]["bookmark"]
    assert bm[0]["position"] == 90000 and bm[0]["entry"]["id"] == songs[0]
    j(client, "deleteBookmark", pw, id=songs[0])
    assert j(client, "getBookmarks", pw)["bookmarks"]["bookmark"] == []


def test_stars_follow_a_renamed_file(client):
    pw = turn_on(client)
    _, _, songs = first_song_ids(client, pw)
    path = j(client, "getSong", pw, id=songs[0])["song"]["path"]
    j(client, "star", pw, id=songs[0])
    r = client.post("/api/files/rename", json={"path": path, "name": "Renamed"})
    assert r.status_code == 200, r.text
    for _ in range(200):
        starred = j(client, "getStarred2", pw)["starred2"].get("song", [])
        if starred and starred[0]["path"] != path:
            break
        time.sleep(0.05)
    assert starred and starred[0]["path"].endswith("Renamed.flac")


def test_rich_details_and_extensions(client, album_dir):  # noqa: F811
    from mutagen.flac import FLAC
    f = FLAC(album_dir / "Coda Tester" / "Fixture Album" / "01.flac")
    f["replaygain_track_gain"] = "-7.50 dB"
    f["replaygain_track_peak"] = "0.988"
    f["musicbrainz_trackid"] = "11111111-2222-4333-8444-555555555555"
    f["genre"] = ["Neo Soul", "R&B"]
    f.save()
    pw = turn_on(client)
    j(client, "startScan", pw)  # the file changed behind Codetta's back, as apps would ask
    for _ in range(200):
        _, _, songs = first_song_ids(client, pw)
        song = j(client, "getSong", pw, id=songs[0])["song"]
        if song.get("replayGain"):
            break
        time.sleep(0.05)
    assert song["replayGain"] == {"trackGain": -7.5, "trackPeak": 0.988}
    assert song["musicBrainzId"] == "11111111-2222-4333-8444-555555555555"
    assert [g["name"] for g in song["genres"]] == ["Neo Soul", "R&B"] and song["artists"][0]["name"]
    names = {e["name"] for e in j(client, "getOpenSubsonicExtensions", pw)["openSubsonicExtensions"]}
    assert {"transcodeOffset", "indexBasedQueue", "formPost", "apiKeyAuthentication", "songLyrics"} <= names


def test_cover_sizes(client, album_dir):  # noqa: F811
    import io

    from mutagen.flac import FLAC, Picture
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (1000, 1000), (10, 120, 200)).save(out, "JPEG")
    for name in ("01.flac",):
        f = FLAC(album_dir / "Coda Tester" / "Fixture Album" / name)
        pic = Picture()
        pic.type, pic.mime, pic.data = 3, "image/jpeg", out.getvalue()
        f.clear_pictures()
        f.add_picture(pic)
        f.save()
    pw = turn_on(client)
    j(client, "startScan", pw)
    for _ in range(200):
        _, album, _ = first_song_ids(client, pw)
        r, _ = call(client, "getCoverArt", pw, id=album, size=150)
        if r.headers["content-type"].startswith("image/"):
            break
        time.sleep(0.05)
    assert Image.open(io.BytesIO(r.content)).size == (150, 150)
    r, _ = call(client, "getCoverArt", pw, id=album)
    assert Image.open(io.BytesIO(r.content)).size == (1000, 1000)


def test_streaming_raw_and_converted(client):
    import shutil as sh

    from codetta.core.transcode import Transcoder
    pw = turn_on(client)
    _, _, songs = first_song_ids(client, pw)
    r, _ = call(client, "stream", pw, id=songs[0], format="raw", maxBitRate=64)
    assert r.headers["content-type"] == "audio/flac" and r.content[:4] == b"fLaC"
    ffmpeg = sh.which("ffmpeg")
    if not ffmpeg or "mp3" not in Transcoder(ffmpeg).formats():
        pytest.skip("no ffmpeg with an MP3 encoder here")
    r, _ = call(client, "stream", pw, id=songs[0], format="mp3", maxBitRate=128)
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and len(r.content) > 100
    client.put("/api/subsonic", json={"enabled": True, "transcode": False})
    r, _ = call(client, "stream", pw, id=songs[0], format="mp3", maxBitRate=128)
    assert r.headers["content-type"] == "audio/flac"  # conversion switched off: the original


def test_artist_info_and_settings_card(client):
    pw = turn_on(client)
    artist, _, _ = first_song_ids(client, pw)
    info = j(client, "getArtistInfo2", pw, id=artist)["artistInfo2"]
    url = info["largeImageUrl"]
    assert url.startswith("http") and "getCoverArt" in url and "sig=" in url
    assert "t=" not in url and "p=" not in url and pw not in url  # never the app's sign-in
    from urllib.parse import parse_qs, urlsplit
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    anon = client.get("/rest/getCoverArt", params=q)  # opens without signing in...
    assert anon.status_code == 200
    body = client.get("/rest/getCoverArt", params={**q, "id": artist + "x"})
    assert "error" in body.text  # ...but only that picture
    body = client.get("/rest/getAlbumList2", params={"sig": q["sig"], "f": "json"}).json()["subsonic-response"]
    assert body["status"] == "failed"  # and nothing else
    odd = client.get("/rest/getCoverArt", params={**q, "sig": "é" * 32, "f": "json"})
    assert odd.status_code == 200 and odd.json()["subsonic-response"]["status"] == "failed"  # a wrong link, not a crash
    https = client.get("/rest/getArtistInfo2", params={"u": "owner", "p": pw, "f": "json", "id": artist},
                       headers={"X-Forwarded-Proto": "https"}).json()["subsonic-response"]["artistInfo2"]
    assert https["largeImageUrl"].startswith("https://")
    j(client, "ping", pw, c="Symfonium")
    card = client.get("/api/subsonic").json()
    assert card["transcode"] is True and card["format"] == "mp3"
    assert {x["name"] for x in card["clients"]} == {"Symfonium", "test"}  # the tests' own client says "test"


def test_removing_from_a_playlist_with_a_song_missing_from_the_library(client):
    pw = turn_on(client)
    _, _, songs = first_song_ids(client, pw)
    paths = [j(client, "getSong", pw, id=s)["song"]["path"] for s in songs]
    params = [("u", "owner"), ("p", pw), ("f", "json"), ("name", "Mix")] + [("songId", s) for s in songs]
    pl = client.get("/rest/createPlaylist", params=params).json()["subsonic-response"]["playlist"]
    assert client.post("/api/files/delete", json={"paths": [paths[1]]}).status_code == 200  # the middle song
    for _ in range(200):  # the app's view of the library catches up
        shown = j(client, "getPlaylist", pw, id=pl["id"])["playlist"].get("entry", [])
        if len(shown) == 2:
            break
        time.sleep(0.05)
    assert [e["id"] for e in shown] == [songs[0], songs[2]]
    # The app removes what it shows at index 1: the third song, not the hidden deleted one.
    client.get("/rest/updatePlaylist", params=[("u", "owner"), ("p", pw), ("f", "json"),
                                               ("playlistId", pl["id"]), ("songIndexToRemove", "1")])
    assert [e["id"] for e in j(client, "getPlaylist", pw, id=pl["id"])["playlist"]["entry"]] == [songs[0]]


def test_one_odd_track_number_never_freezes_the_library():
    from codetta.core.subsonic import Catalog, CatalogCache
    cat = Catalog([("A/1.flac", 1, 1, {"tags": {"title": ["X"], "tracknumber": ["①"], "date": ["²⁰²⁰"]}})])
    assert len(cat.songs) == 1
    calls = {"n": 0}

    def rows():
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")
        return [("A/1.flac", 1, calls["n"], {"tags": {"title": ["X"]}})]

    sig = {"v": 1}
    cache = CatalogCache(rows, lambda: sig["v"], every=0)
    assert cache.get()  # first build
    sig["v"] = 2
    cache.get()  # second build fails in the background
    for _ in range(100):
        if not cache._building:
            break
        time.sleep(0.01)
    assert not cache._building  # not stuck: the next change is picked up
    sig["v"] = 3
    cache.get()
    for _ in range(100):
        if cache._sig == 3:
            break
        time.sleep(0.01)
    assert cache._sig == 3


def test_an_app_that_asks_while_codetta_starts_isnt_left_with_an_empty_library():
    """The first request came before the first scan had found anything: "no music" was then kept for seconds."""
    from codetta.core.subsonic import CatalogCache
    files, sig, builds, broken = [], [0], [], [False]

    def rows():
        builds.append(1)
        if broken[0]:
            raise RuntimeError("boom")
        return list(files)

    cache = CatalogCache(rows, lambda: sig[0], every=60.0, scanning=lambda: True, scan_every=60.0)
    assert not cache.get().songs
    cache.get()
    assert len(builds) == 1  # still nothing new: not read again on every request
    files.append(("A/1.flac", 1, 1, {"tags": {"title": ["X"]}}))
    sig[0] = 1
    broken[0] = True
    assert not cache.get().songs  # couldn't read it just now: an empty answer, not an error
    broken[0] = False
    assert len(cache.get().songs) == 1  # the very next request has the music
    sig[0] = 2
    cache.get()
    assert len(builds) == 3  # with music in it, it's kept for its usual while


def test_arvio_music_tab(client):
    """Every call ARVIO's Music tab makes (its SubsonicSource.kt, token sign-in, JSON), read the way it reads them."""
    pw = turn_on(client)
    ok = lambda method, **p: call(client, method, pw, **p)[1]  # noqa: E731
    assert ok("ping")["status"] == "ok"
    for shelf in ("newest", "recent", "frequent", "random", "alphabeticalByName"):
        assert ok("getAlbumList2", type=shelf, size="50")["status"] == "ok"
    albums = ok("getAlbumList2", type="newest", size="50")["albumList2"]["album"]
    assert albums and all(a["id"] and a["name"] and a["artist"] for a in albums)
    artists = [a for i in ok("getArtists")["artists"]["index"] for a in i["artist"]]
    assert artists and all(a["id"] and a["name"] for a in artists)
    their_albums = ok("getArtist", id=albums[0]["artistId"])["artist"]["album"]
    assert any(a["id"] == albums[0]["id"] for a in their_albums)
    songs = ok("getAlbum", id=albums[0]["id"])["album"]["song"]
    assert songs and all(s["id"] and s["title"] and s["duration"] >= 0 and s["albumId"] for s in songs)
    found = ok("search3", query="opening", artistCount="12", albumCount="24", songCount="40")["searchResult3"]
    assert found["song"]
    assert ok("getSimilarSongs", id=songs[0]["id"], count="50")["status"] == "ok"
    assert ok("scrobble", id=songs[0]["id"], submission="true")["status"] == "ok"
    r, body = call(client, "getCoverArt", pw, id=songs[0].get("coverArt") or songs[0]["albumId"], size="600")
    assert r.status_code == 200 and (r.headers["content-type"].startswith("image/") or body["error"]["code"] == 70)
    r, _ = call(client, "stream", pw, id=songs[0]["id"])
    assert r.status_code == 200 and r.headers["content-type"].startswith("audio/")


def test_the_log_says_what_each_app_uses_once_and_what_codetta_cannot_answer(client, caplog):
    """Enough to see why an app doesn't do what's expected (which requests it makes, which ones
    Codetta doesn't know), without a record of anyone's listening: no songs, no times after the first."""
    import logging
    pw = turn_on(client)
    with caplog.at_level(logging.INFO, logger="codetta"):
        for _ in range(3):
            call(client, "ping", pw, c="Narjo <1.2>\n")
        call(client, "getSimilarSongs2", pw, c="Narjo <1.2>\n", id="s-nothing")
        _, d = call(client, "getSonicMatches", pw, c="Narjo <1.2>\n")
        call(client, "odd<name>=1", pw)
    lines = [r.getMessage() for r in caplog.records if "Music app" in r.getMessage()]
    assert lines.count("Music app Narjo 1.2 uses ping") == 1  # once, however often it's asked
    assert "Music app Narjo 1.2 uses getSimilarSongs2" in lines
    assert d["status"] == "failed"
    assert "Music app Narjo 1.2 asked for getSonicMatches, which Codetta doesn't answer" in lines
    assert "Music app test asked for oddname1, which Codetta doesn't answer" in lines and not any("uses odd" in line for line in lines)
    assert not any(c in line for line in lines for c in "\n<>=") and not any("s-nothing" in line or pw in line for line in lines)


def test_search_puts_the_closest_names_first(tmp_path):
    """Apps and voice skills (AskNavidrome, for Alexa) often take the first result: "Drake" has to
    be Drake, not "Birdman feat. Drake", which comes first alphabetically."""
    import shutil

    from codetta.core.engine import MetadataEngine
    from codetta.web.app import Settings, create_app
    from tests.conftest import FIXTURES_DIR

    music = tmp_path / "music"
    for artist, album, title in (("Birdman feat. Drake", "Money to Blow", "Money to Blow"),
                                 ("Drake", "ICEMAN", "Make Them Cry"), ("Drakeo", "Thank You", "Ice")):
        folder = music / artist / album
        folder.mkdir(parents=True)
        shutil.copy2(FIXTURES_DIR / "sample.flac", folder / "01.flac")
        MetadataEngine().update_tags(folder / "01.flac", {"album": album, "albumartist": artist, "artist": artist, "title": title})
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config"))) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": "correct horse battery"})
        pw = turn_on(c)
        for _ in range(200):
            _, body = call(c, "search3", pw, query="drake")
            if len(body["searchResult3"].get("artist", [])) == 3:
                break
            time.sleep(0.05)
        found = body["searchResult3"]
        assert [a["name"] for a in found["artist"]] == ["Drake", "Drakeo", "Birdman feat. Drake"]
        assert found["album"][0]["name"] == "ICEMAN"
        _, body = call(c, "search3", pw, query="iceman")
        assert body["searchResult3"]["album"][0]["name"] == "ICEMAN"
        _, body = call(c, "search3", pw, query="ice")
        assert body["searchResult3"]["song"][0]["title"] == "Ice"


def test_a_genre_spelled_several_ways_is_one_genre_in_music_apps(album_dir, tmp_path):  # noqa: F811
    """Files that disagree on a genre's spelling ("Hip-Hop", "Hip Hop", "hiphop") show one genre in an
    app, named the way most of them spell it, and asking for any spelling finds every song."""
    from codetta.core.engine import MetadataEngine
    engine = MetadataEngine()
    for f, genre in zip(sorted((album_dir / "Coda Tester" / "Fixture Album").iterdir()), ["Hip-Hop", "Hip-Hop", "hiphop; Soul"]):
        engine.update_tags(f, {"genre": genre})
    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"))
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):
            if c.get("/api/search", params={"q": "opening"}).json().get("tracks"):
                break
            time.sleep(0.05)
        pw = turn_on(c)
        _, body = call(c, "getGenres", pw)
        got = {g["value"]: g["songCount"] for g in body["genres"]["genre"]}
        assert got == {"Hip-Hop": 3, "Soul": 1}
        _, body = call(c, "getSongsByGenre", pw, genre="Hip Hop", count=10)
        assert len(body["songsByGenre"]["song"]) == 3
        _, body = call(c, "getAlbumList2", pw, type="byGenre", genre="HIPHOP")
        assert len(body["albumList2"]["album"]) == 1


def test_catalog_cache_serializes_initial_build_and_throttles_while_scanning():
    import threading
    from codetta.core.subsonic import CatalogCache

    builds = []
    started = threading.Event()
    release = threading.Event()

    def rows():
        builds.append(1)
        started.set()
        release.wait(timeout=2)
        return [("A/1.flac", 1, 1, {"tags": {"title": ["X"]}})]  # an empty library is looked at again at once

    sig = [1]
    is_scanning = [True]
    cache = CatalogCache(rows, lambda: sig[0], every=0.0, scanning=lambda: is_scanning[0], scan_every=60.0)
    results = []
    threads = [threading.Thread(target=lambda: results.append(cache.get())) for _ in range(5)]
    for t in threads:
        t.start()
    assert started.wait(timeout=2)
    time.sleep(0.05)
    release.set()
    for t in threads:
        t.join(timeout=2)
    assert len(builds) == 1 and len(results) == 5 and len({id(c) for c in results}) == 1

    # While scanning is True, signature changes don't trigger a rebuild before scan_every elapses.
    sig[0] = 2
    assert cache.get() is results[0]
    assert len(builds) == 1


def test_subsonic_defers_catalog_and_keeps_song_base_lazy(client, monkeypatch):
    from codetta.core.subsonic import CatalogCache

    pw = turn_on(client)
    seen_cats = []
    real_get = CatalogCache.get

    def spy_get(self):
        cat = real_get(self)
        seen_cats.append(cat)
        return cat

    monkeypatch.setattr(CatalogCache, "get", spy_get)
    # ping / getLicense / getMusicFolders / getScanStatus / getUser don't build or fetch the catalog.
    for m in ("ping", "getLicense", "getMusicFolders", "getScanStatus", "getUser"):
        _, body = call(client, m, pw)
        assert body["status"] == "ok"
    assert seen_cats == []

    # getGenres and getLyrics (miss) don't materialize Song._base across the catalog.
    _, g = call(client, "getGenres", pw)
    assert "genres" in g
    _, lyr = call(client, "getLyrics", pw, title="Nonexistent Song")
    assert lyr["lyrics"] == {}
    cat = seen_cats[0]
    assert all(s._base is None for s in cat.songs.values())

    # Empty search caches results without materializing Song._text or Song._base.
    a1 = cat.search("")
    a2 = cat.search("")
    assert a1 is a2
    assert all(s._text is None and s._base is None for s in cat.songs.values())


def test_a_music_app_gets_artist_jpg_from_a_deeper_folder(tmp_path):
    """Discussion #51: with every connection off, a music app got an album cover for the artist
    unless artist.jpg was in a top-level folder with their exact name."""
    import io
    import shutil

    from PIL import Image

    from codetta.core.engine import MetadataEngine
    from tests.conftest import FIXTURES_DIR
    album = tmp_path / "music" / "FLAC" / "Beatles, The" / "Help!"
    album.mkdir(parents=True)
    shutil.copy(FIXTURES_DIR / "sample.flac", album / "01.flac")
    MetadataEngine().update_tags(album / "01.flac", {"artist": "The Beatles", "albumartist": "The Beatles", "album": "Help!", "title": "Opening"})
    Image.new("RGB", (300, 300), (0, 0, 255)).save(album / "cover.jpg")
    Image.new("RGB", (300, 300), (255, 0, 0)).save(album.parent / "artist.jpg")
    app = create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config"))
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):
            if c.get("/api/search", params={"q": "opening"}).json().get("tracks"):
                break
            time.sleep(0.05)
        pw = turn_on(c)
        artist = j(c, "getArtists", pw)["artists"]["index"][0]["artist"][0]
        assert artist["name"] == "The Beatles" and artist["coverArt"] == artist["id"]
        r, _ = call(c, "getCoverArt", pw, id=artist["coverArt"], size=100)
        red, _green, blue = Image.open(io.BytesIO(r.content)).convert("RGB").getpixel((50, 50))
        assert red > 200 and blue < 60  # the artist, not the album
        web = c.get("/api/artists/picture", params={"name": "The Beatles"})
        assert web.status_code == 200 and web.content == (album.parent / "artist.jpg").read_bytes()


def test_now_playing_includes_codettas_own_player(client, monkeypatch):
    """What Codetta's player plays shows as now playing beside music apps, until it's paused or goes quiet
    (a closed tab). Nothing playing: no "entry" at all, which is how Homepage's widget tells."""
    from codetta.core import listening as core

    pw = turn_on(client)
    _, _, songs = first_song_ids(client, pw)
    a, b = songs[:2]
    first, second = read_id(a)[1], read_id(b)[1]
    assert j(client, "getNowPlaying", pw)["nowPlaying"] == {}

    def save(current, **more):
        body = {"paths": [first, second], "current": current, "device": "Codetta on Mac", **more}
        assert client.put("/api/queue", json=body).status_code == 200

    def now():
        return [(e["id"], e["playerName"], e["minutesAgo"]) for e in j(client, "getNowPlaying", pw)["nowPlaying"].get("entry", [])]

    clock = [time.time()]
    monkeypatch.setattr(core.time, "time", lambda: clock[0])
    save(0)  # a page from before the update doesn't say: nothing shown
    assert now() == []
    save(0, playing=True)
    assert now() == [(a, "Codetta on Mac", 0)]
    for _ in range(4):  # it says so again as it plays, and has been playing since it started
        clock[0] += 60
        save(0, playing=True)
    assert now() == [(a, "Codetta on Mac", 4)]
    save(1, playing=True)  # the next song takes its place
    assert now() == [(b, "Codetta on Mac", 0)]
    save(1, playing=False)
    assert j(client, "getNowPlaying", pw)["nowPlaying"] == {}
    save(1, playing=True)
    clock[0] += 120  # the tab was closed
    assert now() == []


def test_mounted_libraries_are_music_folders_and_indexes_filter_by_id(tmp_path, monkeypatch):
    """Each mounted library gets a stable ID derived from its name ("Music" is always 1),
    musicFolderId=1 means everything when there are no loose folders, and musicFolderId filters
    getIndexes, getArtists, getAlbumList2, search3, getRandomSongs, getStarred2, and getSongsByGenre
    (including guest-only artists)."""
    import os
    import shutil
    from codetta.core.engine import MetadataEngine
    from tests.conftest import FIXTURES_DIR

    music, config = tmp_path / "music", tmp_path / "config"
    lib1, lib2 = music / "Library One", music / "Library Two"
    engine = MetadataEngine()
    for base, artist, track_artists, album_tag in (
        (lib1, "Ana Lund", ["Ana Lund", "Guest Star"], "First Light"),
        (lib2, "Bo Reyes", ["Bo Reyes"], "Night Bus"),
    ):
        d = base / artist / album_tag
        d.mkdir(parents=True)
        shutil.copy2(FIXTURES_DIR / "sample.flac", d / "01.flac")
        engine.update_tags(d / "01.flac", {
            "title": f"{artist} Song", "artist": track_artists, "albumartist": artist,
            "album": album_tag, "genre": "Electronic", "tracknumber": "1/1", "discnumber": None,
        })

    real_ismount = os.path.ismount
    mounts = {os.path.abspath(lib1), os.path.abspath(lib2)}
    monkeypatch.setattr(os.path, "ismount", lambda p: os.path.abspath(os.fspath(p)) in mounts or real_ismount(p))

    def index_map(body, key="indexes"):
        return {g["name"]: [a["name"] for a in g["artist"]] for g in body[key]["index"]}

    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        for _ in range(200):
            if c.get("/api/yours").json().get("songs") == 2:
                break
            time.sleep(0.05)
        pw = turn_on(c)

        _, mf = call(c, "getMusicFolders", pw)
        folders = mf["musicFolders"]["musicFolder"]
        assert [f["name"] for f in folders] == ["Library One", "Library Two"]
        id1, id2 = folders[0]["id"], folders[1]["id"]
        assert id1 > 1 and id2 > 1 and id1 != id2
        _, usr = call(c, "getUser", pw)
        assert usr["user"]["folder"] == [id1, id2]

        # Backwards compatibility: existing apps with musicFolderId=1 saved get everything when no loose folders exist
        _, compat_idx = call(c, "getIndexes", pw, musicFolderId=1)
        assert index_map(compat_idx) == {"A": ["Ana Lund"], "B": ["Bo Reyes"]}
        _, compat_ar = call(c, "getArtists", pw, musicFolderId=1)
        assert index_map(compat_ar, "artists") == {"A": ["Ana Lund"], "B": ["Bo Reyes"]}
        _, compat_al = call(c, "getAlbumList2", pw, type="alphabeticalByName", musicFolderId=1)
        assert [a["name"] for a in compat_al["albumList2"]["album"]] == ["First Light", "Night Bus"]
        _, compat_sr = call(c, "search3", pw, query="", musicFolderId=1)
        assert [r["name"] for r in compat_sr["searchResult3"]["artist"]] == ["Ana Lund", "Bo Reyes", "Guest Star"]

        # getIndexes
        _, all_idx = call(c, "getIndexes", pw)
        assert index_map(all_idx) == {"A": ["Ana Lund"], "B": ["Bo Reyes"]}
        _, one_idx = call(c, "getIndexes", pw, musicFolderId=id1)
        assert index_map(one_idx) == {"A": ["Ana Lund"]}
        ana_dir_id = one_idx["indexes"]["index"][0]["artist"][0]["id"]
        _, dir_body = call(c, "getMusicDirectory", pw, id=ana_dir_id)
        assert [child["title"] for child in dir_body["directory"]["child"]] == ["First Light"]
        _, two_idx = call(c, "getIndexes", pw, musicFolderId=id2)
        assert index_map(two_idx) == {"B": ["Bo Reyes"]}
        _, missing = call(c, "getIndexes", pw, musicFolderId=99)
        assert missing["status"] == "failed" and missing["error"]["code"] == 70

        # getArtists
        _, ar1 = call(c, "getArtists", pw, musicFolderId=id1)
        assert index_map(ar1, "artists") == {"A": ["Ana Lund"]}
        _, ar2 = call(c, "getArtists", pw, musicFolderId=id2)
        assert index_map(ar2, "artists") == {"B": ["Bo Reyes"]}

        # getAlbumList2
        _, al1 = call(c, "getAlbumList2", pw, type="alphabeticalByName", musicFolderId=id1)
        assert [a["name"] for a in al1["albumList2"]["album"]] == ["First Light"]
        _, al2 = call(c, "getAlbumList2", pw, type="alphabeticalByName", musicFolderId=id2)
        assert [a["name"] for a in al2["albumList2"]["album"]] == ["Night Bus"]

        # search3 (including guest-only artist on Library One)
        _, sr1 = call(c, "search3", pw, query="Song", musicFolderId=id1)
        assert [s["title"] for s in sr1["searchResult3"]["song"]] == ["Ana Lund Song"]
        _, sr2 = call(c, "search3", pw, query="Song", musicFolderId=id2)
        assert [s["title"] for s in sr2["searchResult3"]["song"]] == ["Bo Reyes Song"]
        _, sr1_all = call(c, "search3", pw, query="", musicFolderId=id1)
        assert [r["name"] for r in sr1_all["searchResult3"]["artist"]] == ["Ana Lund", "Guest Star"]
        _, sr2_all = call(c, "search3", pw, query="", musicFolderId=id2)
        assert [r["name"] for r in sr2_all["searchResult3"]["artist"]] == ["Bo Reyes"]

        # getRandomSongs & getSongsByGenre
        _, rnd1 = call(c, "getRandomSongs", pw, size=10, musicFolderId=id1)
        assert [s["title"] for s in rnd1["randomSongs"]["song"]] == ["Ana Lund Song"]
        _, gen2 = call(c, "getSongsByGenre", pw, genre="Electronic", musicFolderId=id2)
        assert [s["title"] for s in gen2["songsByGenre"]["song"]] == ["Bo Reyes Song"]

        # getStarred2: star songs, albums, and artists (including guest-only artist), then filter by musicFolderId
        all_sr = call(c, "search3", pw, query="")[1]["searchResult3"]
        for s in all_sr["song"]:
            call(c, "star", pw, id=s["id"])
        for a in all_sr["album"]:
            call(c, "star", pw, albumId=a["id"])
        for r in all_sr["artist"]:
            call(c, "star", pw, artistId=r["id"])
        _, st1 = call(c, "getStarred2", pw, musicFolderId=id1)
        assert sorted(r["name"] for r in st1["starred2"]["artist"]) == ["Ana Lund", "Guest Star"]
        assert [a["name"] for a in st1["starred2"]["album"]] == ["First Light"]
        assert [s["title"] for s in st1["starred2"]["song"]] == ["Ana Lund Song"]
        _, st2 = call(c, "getStarred2", pw, musicFolderId=id2)
        assert [r["name"] for r in st2["starred2"]["artist"]] == ["Bo Reyes"]
        assert [a["name"] for a in st2["starred2"]["album"]] == ["Night Bus"]
        assert [s["title"] for s in st2["starred2"]["song"]] == ["Bo Reyes Song"]
        _, st_compat = call(c, "getStarred2", pw, musicFolderId=1)
        assert sorted(r["name"] for r in st_compat["starred2"]["artist"]) == ["Ana Lund", "Bo Reyes", "Guest Star"]

        # Mixed layout: adding a loose folder at /music root adds "Music" as ID 1 WITHOUT shifting id1/id2!
        (music / "Cara Diaz").mkdir()
        _, mixed_mf = call(c, "getMusicFolders", pw)
        assert mixed_mf["musicFolders"]["musicFolder"] == [
            {"id": 1, "name": "Music"},
            {"id": id1, "name": "Library One"},
            {"id": id2, "name": "Library Two"},
        ]
        _, loose_idx = call(c, "getIndexes", pw, musicFolderId=1)
        assert index_map(loose_idx) == {"C": ["Cara Diaz"]}

def test_song_includes_bit_depth_for_lossless_only(client):
    pw = turn_on(client)
    _, _, songs = first_song_ids(client, pw)
    song = j(client, "getSong", pw, id=songs[0])["song"]
    assert song["bitDepth"] == 16
    cat = Catalog([("A/B/01.mp3", 1000, 1.0, {"tags": {"title": ["T"], "artist": ["A"], "album": ["B"]}, "duration": 10, "bits": None})])
    lossy = next(iter(cat.songs.values()))
    assert "bitDepth" not in cat.song_out(lossy)


def test_timed_lrc_beats_plain_embedded_lyrics_in_subsonic(client, album_dir):  # noqa: F811
    from mutagen.flac import FLAC
    song_file = album_dir / "Coda Tester" / "Fixture Album" / "01.flac"
    lrc_file = song_file.with_suffix(".lrc")
    f = FLAC(song_file)
    f["lyrics"] = ["Plain first line\nPlain second line"]
    f.save()
    lrc_file.write_text("[00:01.00]Synced line one\n[00:05.50]Synced line two\n", encoding="utf-8")
    pw = turn_on(client)
    _, _, songs = first_song_ids(client, pw)
    got = j(client, "getLyricsBySongId", pw, id=songs[0])["lyricsList"]["structuredLyrics"]
    assert len(got) == 1 and got[0]["synced"] is True
    assert [line["value"] for line in got[0]["line"]] == ["Synced line one", "Synced line two"]
    # Plain .lrc does not beat plain embedded lyrics
    lrc_file.write_text("Plain sidecar\nLine two\n", encoding="utf-8")
    got = j(client, "getLyricsBySongId", pw, id=songs[0])["lyricsList"]["structuredLyrics"]
    assert got[0]["synced"] is False and got[0]["line"][0]["value"] == "Plain first line"
    # Timed embedded lyrics beat a timed .lrc
    f["lyrics"] = ["[00:02.00]Embedded synced one\n[00:04.00]Embedded synced two"]
    f.save()
    lrc_file.write_text("[00:01.00]Sidecar synced\n[00:05.00]Sidecar two\n", encoding="utf-8")
    got = j(client, "getLyricsBySongId", pw, id=songs[0])["lyricsList"]["structuredLyrics"]
    assert got[0]["synced"] is True and got[0]["line"][0]["value"] == "Embedded synced one"


def test_artist_and_album_info_return_wikipedia_bios_when_enabled(album_dir, tmp_path):  # noqa: F811
    import urllib.parse
    from codetta.core.engine import MetadataEngine

    artist_mbid = "11111111-1111-1111-1111-111111111111"
    rg_mbid = "22222222-2222-2222-2222-222222222222"
    rel_mbid = "33333333-3333-3333-3333-333333333333"
    engine = MetadataEngine()
    for p in sorted((album_dir / "Coda Tester" / "Fixture Album").iterdir()):
        engine.update_tags(p, {
            "musicbrainz_albumartistid": artist_mbid,
            "musicbrainz_releasegroupid": rg_mbid,
            "musicbrainz_albumid": rel_mbid,
        })

    calls = []

    def fake_mb(url):
        calls.append(url)
        path = urllib.parse.urlparse(url).path
        if path.endswith(f"/artist/{artist_mbid}"):
            return {"id": artist_mbid, "name": "Coda Tester", "relations": [
                {"type": "wikidata", "url": {"resource": "https://www.wikidata.org/wiki/Q1001"}}]}
        if path.endswith(f"/release/{rel_mbid}"):
            return {"id": rel_mbid, "release-group": {"id": rg_mbid, "title": "Fixture Album"}}
        if path.endswith(f"/release-group/{rg_mbid}"):
            return {"id": rg_mbid, "relations": [
                {"type": "wikidata", "url": {"resource": "https://www.wikidata.org/wiki/Q2002"}}]}
        return None

    def fake_wiki(url):
        calls.append(url)
        if url.endswith("/Q1001.json"):
            return {"entities": {"Q1001": {"sitelinks": {"enwiki": {"title": "Coda Tester"}, "eswiki": {"title": "Coda Tester (ES)"}}}}}
        if url.endswith("/Q2002.json"):
            return {"entities": {"Q2002": {"sitelinks": {"enwiki": {"title": "Fixture Album"}}}}}
        if "en.wikipedia.org" in url and "Coda_Tester" in url:
            return {"extract": "Coda Tester is a test artist."}
        if "es.wikipedia.org" in url and "Coda_Tester_%28ES%29" in url:
            return {"extract": "Coda Tester es un artista de prueba."}
        if "en.wikipedia.org" in url and "Fixture_Album" in url:
            return {"extract": "Fixture Album is a studio album."}
        return None

    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"), fetch_mb=fake_mb, fetch_wiki=fake_wiki)
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):
            if c.get("/api/search", params={"q": "opening"}).json().get("tracks"):
                break
            time.sleep(0.05)
        pw = turn_on(c)
        artist, album, _ = first_song_ids(c, pw)
        # Connections off by default: empty bio/notes, zero network calls
        assert j(c, "getArtistInfo2", pw, id=artist)["artistInfo2"]["biography"] == ""
        assert j(c, "getAlbumInfo2", pw, id=album)["albumInfo"]["notes"] == ""
        assert not calls
        # Turn on MusicBrainz + Wikipedia: bios populate and honor Accept-Language
        c.put("/api/connections", json={"enabled": {"musicbrainz": True, "wikipedia": True}})
        assert j(c, "getArtistInfo2", pw, id=artist)["artistInfo2"]["biography"] == "Coda Tester is a test artist."
        es = c.get("/rest/getArtistInfo2", params={"u": "owner", "p": pw, "f": "json", "id": artist},
                   headers={"Accept-Language": "es-MX,es;q=0.9"}).json()["subsonic-response"]["artistInfo2"]
        assert es["biography"] == "Coda Tester es un artista de prueba."
        assert j(c, "getAlbumInfo2", pw, id=album)["albumInfo"]["notes"] == "Fixture Album is a studio album."


def test_get_avatar_serves_uploaded_profile_picture(client):
    import io
    from PIL import Image
    pw = turn_on(client)
    _, body = call(client, "getAvatar", pw, username="owner")
    assert body["status"] == "failed" and body["error"]["code"] == 70
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (20, 140, 220)).save(buf, "JPEG")
    data = buf.getvalue()
    assert client.put("/api/account/avatar", content=data).status_code == 200
    r, _ = call(client, "getAvatar", pw, username="owner")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content == data
    r2, _ = call(client, "getAvatar", pw)
    assert r2.status_code == 200 and r2.content == data


def test_get_user_scrobbling_enabled_reflects_lastfm(album_dir, tmp_path):  # noqa: F811
    from tests.test_lastfm import FakeLastfm, KEY, SECRET
    lfm = FakeLastfm()
    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"), lastfm_post=lfm)
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        pw = turn_on(c)
        assert j(c, "getUser", pw)["user"]["scrobblingEnabled"] is False
        c.put("/api/connections", json={"enabled": {"lastfm": True}})
        assert c.put("/api/lastfm/app", json={"key": KEY, "secret": SECRET}).status_code == 200
        assert c.post("/api/lastfm/connect").status_code == 200
        lfm.approved = True
        assert c.post("/api/lastfm/finish").status_code == 200
        assert j(c, "getUser", pw)["user"]["scrobblingEnabled"] is True
        c.put("/api/connections", json={"enabled": {"lastfm": False}})
        assert j(c, "getUser", pw)["user"]["scrobblingEnabled"] is False



def test_a_missing_music_folder_isnt_an_empty_library(tmp_path):
    """The drive is unplugged: getIndexes says so, instead of "ok" with no artists (which an app that keeps
    its own list would take as everything being gone)."""
    music = tmp_path / "music"
    (music / "Ana Lund").mkdir(parents=True)
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        pw = turn_on(c)
        for asked in ({}, {"musicFolderId": 1}):
            assert call(c, "getIndexes", pw, **asked)[1]["status"] == "ok"
        music.rename(tmp_path / "unplugged")
        for asked in ({}, {"musicFolderId": 1}):
            _, body = call(c, "getIndexes", pw, **asked)
            assert body["status"] == "failed" and "index" not in body.get("indexes", {})
        (tmp_path / "unplugged").rename(music)
        assert call(c, "getIndexes", pw)[1]["status"] == "ok"
