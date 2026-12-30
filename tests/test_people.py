"""Listeners: other people who play from Codetta with their own favourites, plays, playlists,
queue and ListenBrainz, in the page and in music apps, and can't change anything."""

import hashlib
import json
import time

import pytest
from fastapi.testclient import TestClient

from codetta.web.app import Settings, create_app
from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: F401 (fixture)

SONG = "Coda Tester/Fixture Album/01.flac"
LISTENER_PW = "listener pass 1"


class FakeLB:
    def __init__(self):
        self.calls = []

    def __call__(self, url, headers, body):
        self.calls.append((url, headers.get("Authorization"), body))
        if url.endswith("/validate-token"):
            return 200, json.dumps({"valid": True, "user_name": headers["Authorization"][-4:]}).encode()
        return 200, b'{"status": "ok"}'


@pytest.fixture
def env(album_dir, tmp_path):  # noqa: F811
    lb = FakeLB()
    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"), listenbrainz_post=lb)
    with TestClient(app) as owner:
        owner.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):  # the index scans in the background
            if owner.get("/api/search", params={"q": "opening"}).json().get("tracks"):
                break
            time.sleep(0.05)
        person = owner.post("/api/people", json={"username": "sam", "password": LISTENER_PW}).json()
        sam = TestClient(app)
        assert sam.post("/api/auth/login", json={"username": "sam", "password": LISTENER_PW}).status_code == 200
        yield {"owner": owner, "sam": sam, "app": app, "person": person, "config": tmp_path / "config",
               "music": album_dir, "lb": lb}


def rest(c, method, user, pw, **extra):
    salt = "s4lt"
    params = {"u": user, "t": hashlib.md5((pw + salt).encode()).hexdigest(), "s": salt, "v": "1.16.1",
              "c": "test", "f": "json", **extra}
    r = c.get(f"/rest/{method}", params=params)
    return r.json()["subsonic-response"] if r.headers["content-type"].startswith("application/json") else r


def opening_song(c, user, pw):
    """The song's ID, once music apps can see it: their view of the library may be a few seconds old, and on
    a slow machine it's first made while the library is still being read."""
    end = time.time() + 15
    while not (found := rest(c, "search3", user, pw, query="opening")["searchResult3"].get("song")):
        assert time.time() < end, "music apps never saw the song"
        time.sleep(0.1)
    return found[0]["id"]


def test_adding_and_signing_in(env):
    owner, sam = env["owner"], env["sam"]
    assert sam.get("/api/auth/status").json()["role"] == "listener"
    assert owner.get("/api/auth/status").json()["role"] == "owner"
    listed = owner.get("/api/people").json()
    assert [p["username"] for p in listed["people"]] == ["sam"] and listed["available"]
    assert "password_hash" not in listed["people"][0] and "app_password" not in listed["people"][0]
    for name in ("Owner", "SAM"):  # nobody twice, the owner included
        assert owner.post("/api/people", json={"username": name, "password": "whatever 12"}).status_code == 422
    assert sam.get("/api/people").status_code == 403  # only the owner sees who's here
    stored = json.loads((env["config"] / "people.json").read_text())
    assert stored["people"][0]["password_hash"].startswith("scrypt$") and LISTENER_PW not in json.dumps(stored)
    assert oct((env["config"] / "people.json").stat().st_mode & 0o777) == "0o600"
    assert TestClient(env["app"]).post("/api/auth/login", json={"username": "sam", "password": "wrong one 1"}).status_code == 401


def test_a_listener_plays_but_never_changes_anything(env):
    sam = env["sam"]
    assert sam.get("/api/browse", params={"path": "Coda Tester/Fixture Album"}).status_code == 200
    assert sam.get("/api/stream", params={"path": SONG}).status_code == 200
    assert sam.get("/api/albums/info", params={"folder": "Coda Tester/Fixture Album"}).status_code == 200  # an album's description
    assert sam.patch("/api/tracks", json={"paths": [SONG], "changes": {"title": "Mine"}}).status_code == 403
    assert sam.post("/api/files/delete", json={"paths": [SONG]}).status_code == 403
    assert sam.get("/api/browse", params={"path": "@deleted"}).status_code == 403
    assert sam.get("/api/inbox").status_code == 403
    assert sam.get("/api/subsonic").status_code == 403  # the owner's music-app password
    assert (env["music"] / SONG).exists()


def test_everyones_listening_is_their_own(env):
    owner, sam = env["owner"], env["sam"]
    assert sam.post("/api/yours/star", json={"paths": [SONG]}).status_code == 200
    sam.post("/api/played", json={"path": SONG})
    sam.post("/api/playlists", json={"name": "Sam's", "paths": [SONG]})
    owner.post("/api/playlists", json={"name": "Owner's", "paths": [SONG]})
    mine = owner.get("/api/yours").json()
    theirs = sam.get("/api/yours").json()
    assert [p["name"] for p in mine["playlists"]] == ["Owner's"]
    assert [p["name"] for p in theirs["playlists"]] == ["Sam's"]
    assert owner.get("/api/yours", params={"view": "starred"}).json()["tracks"] == []
    assert [t["path"] for t in sam.get("/api/yours", params={"view": "starred"}).json()["tracks"]] == [SONG]
    assert (env["config"] / "people" / env["person"]["id"] / "listening.sqlite3").exists()


def test_a_moved_file_keeps_everyones_stars(env):
    owner, sam = env["owner"], env["sam"]
    sam.post("/api/yours/star", json={"paths": [SONG]})
    (env["music"] / "Elsewhere").mkdir()
    assert owner.post("/api/files/move", json={"paths": [SONG], "to": "Elsewhere"}).status_code == 200
    assert [t["path"] for t in sam.get("/api/yours", params={"view": "starred"}).json()["tracks"]] == ["Elsewhere/01.flac"]


def test_music_apps_sign_in_as_each_person(env):
    owner, sam = env["owner"], env["sam"]
    owner_pw = owner.put("/api/subsonic", json={"enabled": True}).json()["password"]
    mine = sam.get("/api/me/music-apps").json()
    assert mine["username"] == "sam" and mine["password"] and mine["password"] != owner_pw
    pw = mine["password"]
    assert rest(owner, "ping", "sam", pw)["status"] == "ok"
    assert rest(owner, "ping", "sam", owner_pw)["error"]["code"] == 40  # not with the owner's password
    assert rest(owner, "ping", "owner", pw)["error"]["code"] == 40
    assert rest(owner, "ping", "nobody", pw)["error"]["code"] == 40
    by_key = owner.get("/rest/ping", params={"apiKey": pw, "f": "json"}).json()["subsonic-response"]
    assert by_key["status"] == "ok"
    user = rest(owner, "getUser", "sam", pw)["user"]
    assert user["username"] == "sam" and not user["adminRole"] and user["downloadRole"] and user["streamRole"]
    assert rest(owner, "getUser", "owner", owner_pw)["user"]["adminRole"]
    assert rest(owner, "startScan", "sam", pw)["error"]["code"] == 50
    song_id = opening_song(owner, "sam", pw)
    assert rest(owner, "star", "sam", pw, id=song_id)["status"] == "ok"
    assert rest(owner, "getStarred2", "sam", pw)["starred2"].get("song")
    assert not rest(owner, "getStarred2", "owner", owner_pw)["starred2"].get("song")
    assert rest(owner, "download", "sam", pw, id=song_id).status_code == 200  # offline in apps
    new = sam.post("/api/me/music-apps/password").json()["password"]
    assert new != pw and rest(owner, "ping", "sam", pw)["error"]["code"] == 40
    assert owner.get("/api/me/music-apps").status_code == 404  # the owner's are in Music apps & server


def test_their_own_listenbrainz(env):
    owner, sam, lb = env["owner"], env["sam"], env["lb"]
    out = sam.put("/api/listenbrainz", json={"token": "t" * 32 + "SAM1"}).json()
    assert out["has_token"] and out["user_name"] == "SAM1"
    assert not owner.get("/api/listenbrainz").json()["has_token"]
    sam.post("/api/played", json={"path": SONG})
    for _ in range(100):
        if any("submit-listens" in u for u, _, _ in lb.calls):
            break
        time.sleep(0.05)
    sent = [(auth, body) for u, auth, body in lb.calls if "submit-listens" in u]
    assert sent and all(auth.endswith("SAM1") for auth, _ in sent)


def test_the_owner_chooses_the_listenbrainz_server(env):
    owner, sam, lb = env["owner"], env["sam"], env["lb"]
    assert sam.put("/api/listenbrainz", json={"token": "t" * 32 + "SAM1", "url": "http://koito:8080"}).status_code == 403
    assert not sam.get("/api/listenbrainz").json()["has_token"]
    bad = owner.put("/api/listenbrainz", json={"url": "ftp://koito"})
    assert bad.status_code == 422 and "should look like" in bad.json()["detail"]
    out = owner.put("/api/listenbrainz", json={"url": "http://koito:8080/1/"}).json()
    assert out["url"] == "http://koito:8080" and not out["url_locked"]
    assert lb.calls == []  # connection off: nothing leaves the server
    owner.put("/api/connections", json={"enabled": {"listenbrainz": True}})
    out = owner.put("/api/listenbrainz", json={"token": "t" * 36}).json()
    assert out["has_token"] and lb.calls[-1][0] == "http://koito:8080/1/validate-token"
    out = sam.put("/api/listenbrainz", json={"token": "t" * 32 + "SAM1"}).json()
    assert out["has_token"] and out["url"] == "http://koito:8080"
    assert lb.calls[-1][0] == "http://koito:8080/1/validate-token"
    assert owner.put("/api/listenbrainz", json={"url": ""}).json()["url"] == "https://api.listenbrainz.org"


def test_passwords(env):
    owner, sam, app = env["owner"], env["sam"], env["app"]
    other = TestClient(app)
    other.post("/api/auth/login", json={"username": "sam", "password": LISTENER_PW})
    res = sam.post("/api/auth/password", json={"current_password": LISTENER_PW, "new_password": "a new one 22"})
    assert res.status_code == 200
    assert sam.get("/api/yours").status_code == 200 and other.get("/api/yours").status_code == 401
    assert owner.get("/api/yours").status_code == 200  # the owner stays signed in
    pid = env["person"]["id"]
    assert sam.post(f"/api/people/{pid}/password", json={"password": "take over 1"}).status_code == 403
    assert owner.post(f"/api/people/{pid}/password", json={"password": "reset by owner 1"}).status_code == 200
    assert sam.get("/api/yours").status_code == 401  # signed out by the reset
    assert TestClient(app).post("/api/auth/login", json={"username": "sam", "password": "reset by owner 1"}).status_code == 200


def test_removing_someone_deletes_everything_of_theirs(env):
    owner, sam = env["owner"], env["sam"]
    owner.put("/api/subsonic", json={"enabled": True})
    pw = sam.get("/api/me/music-apps").json()["password"]
    sam.post("/api/yours/star", json={"paths": [SONG]})
    folder = env["config"] / "people" / env["person"]["id"]
    assert folder.exists()
    assert owner.delete(f"/api/people/{env['person']['id']}").status_code == 200
    assert sam.get("/api/yours").status_code == 401  # at once
    assert not folder.exists()
    assert rest(owner, "ping", "sam", pw)["error"]["code"] == 40
    assert owner.get("/api/people").json()["people"] == []
    assert owner.get("/api/yours").status_code == 200


def test_a_damaged_people_file_never_locks_the_owner_out(env, tmp_path):
    (env["config"] / "people.json").write_text("{not json")
    app = create_app(Settings(music_dir=env["music"], config_dir=env["config"]))
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"username": "sam", "password": LISTENER_PW}).status_code == 401
        assert c.post("/api/auth/login", json={"username": "owner", "password": PASSWORD}).status_code == 200
        out = c.get("/api/people").json()
        assert out["damaged"] and out["people"] == []
        assert c.post("/api/people", json={"username": "kim", "password": "another 123"}).status_code == 422
    assert (env["config"] / "people.json").read_text() == "{not json"  # left for the owner to look at


def test_no_listeners_without_sign_in(album_dir, tmp_path):  # noqa: F811
    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config", auth=False))
    with TestClient(app) as c:
        assert c.post("/api/people", json={"username": "sam", "password": LISTENER_PW}).status_code == 409
        assert c.get("/api/people").json()["available"] is False


def test_mixes_are_built_from_each_persons_own_listening(env):
    owner, sam = env["owner"], env["sam"]
    sam.post("/api/played", json={"path": SONG})
    mine = {m["id"] for m in owner.get("/api/yours").json()["mixes"]}
    theirs = {m["id"] for m in sam.get("/api/yours").json()["mixes"]}
    assert "essentials" in theirs and "essentials" not in mine  # the owner hasn't played anything
    assert sam.put("/api/mixes/settings", json={"apps": False}).json()["apps"] is False
    assert owner.get("/api/mixes/settings").json()["apps"] is True  # settings are each person's own too


def test_an_album_kept_out_of_listenbrainz_still_counts_here(env):
    """"Don't send to ListenBrainz" on an album: its plays count in Codetta, and nothing is scrobbled
    for it, from Codetta's player or from a music app. Each person's own choice."""
    owner, sam, lb = env["owner"], env["sam"], env["lb"]
    sam.put("/api/listenbrainz", json={"token": "t" * 32 + "SAM1"})
    album = None
    for _ in range(100):
        album = sam.get("/api/yours/album-of", params={"path": "Coda Tester/Fixture Album"}).json().get("id")
        if album:
            break
        time.sleep(0.05)
    assert album
    assert sam.get("/api/yours/scrobble").json() == {"quiet": [], "lastfm_quiet": [], "uncounted": [], "untracked": [], "connected": True,
                                                     "services": {"listenbrainz": True, "lastfm": False}}
    out = sam.put("/api/yours/scrobble", json={"album": album, "send": False}).json()
    assert out["quiet"] == [album]
    assert owner.get("/api/yours/scrobble").json()["quiet"] == []  # the owner's albums are untouched
    assert sam.put("/api/yours/scrobble", json={"album": "../../etc", "send": False}).status_code == 422
    lb.calls.clear()
    assert sam.post("/api/played", json={"path": SONG}).status_code == 200
    time.sleep(0.5)
    assert not [u for u, _, _ in lb.calls if "submit-listens" in u]  # nothing sent
    plays = {t["path"]: n for t, n in [(t, sam.get("/api/yours", params={"view": "most"}).json()["plays"].get(t["path"])) for t in
                                     sam.get("/api/yours", params={"view": "most"}).json()["tracks"]]}
    assert plays.get(SONG) == 1  # but it counts here
    sam.put("/api/yours/scrobble", json={"album": album, "send": True})
    sam.post("/api/played", json={"path": SONG})
    for _ in range(100):
        if any("submit-listens" in u for u, _, _ in lb.calls):
            break
        time.sleep(0.05)
    assert any("submit-listens" in u for u, _, _ in lb.calls)  # sent again once it's back on


def test_an_album_you_dont_track_plays_but_leaves_no_trace(env):
    """"Don't track this album": it plays and turns up in search, from Codetta and from music apps,
    but nothing is counted, scrobbled, or shown as playing. Each person's own choice."""
    owner, sam, lb = env["owner"], env["sam"], env["lb"]
    owner.put("/api/subsonic", json={"enabled": True})
    pw = sam.get("/api/me/music-apps").json()["password"]
    sam.put("/api/listenbrainz", json={"token": "t" * 32 + "SAM1"})
    album = None
    for _ in range(100):
        album = sam.get("/api/yours/album-of", params={"path": "Coda Tester/Fixture Album"}).json().get("id")
        if album:
            break
        time.sleep(0.05)
    assert album
    out = sam.put("/api/yours/scrobble", json={"album": album, "track": False}).json()
    assert out["untracked"] == [album] and out["quiet"] == [] and out["uncounted"] == []  # the other switches keep their places
    assert owner.get("/api/yours/scrobble").json()["untracked"] == []
    lb.calls.clear()
    assert sam.post("/api/played", json={"path": SONG}).status_code == 200
    song_id = opening_song(owner, "sam", pw)  # still found
    assert rest(owner, "stream", "sam", pw, id=song_id).status_code == 200  # and still plays
    assert rest(owner, "scrobble", "sam", pw, id=song_id, submission="false")["status"] == "ok"
    assert not rest(owner, "getNowPlaying", "sam", pw)["nowPlaying"].get("entry")
    assert rest(owner, "scrobble", "sam", pw, id=song_id)["status"] == "ok"
    time.sleep(0.5)
    assert not lb.calls  # nothing sent, not even "playing now"
    assert not sam.get("/api/yours", params={"view": "most"}).json()["tracks"]  # nothing counted
    sam.put("/api/yours/scrobble", json={"album": album, "track": True})
    sam.post("/api/played", json={"path": SONG})
    assert sam.get("/api/yours", params={"view": "most"}).json()["tracks"]  # tracked again once it's back on


def test_nobody_sees_what_someone_else_is_playing(env):
    """What someone plays is theirs: "now playing" answers with the asker's own songs only, from music apps
    and from Codetta's own player."""
    owner, sam = env["owner"], env["sam"]
    owners = owner.put("/api/subsonic", json={"enabled": True}).json()
    pw = sam.get("/api/me/music-apps").json()["password"]
    song_id = opening_song(owner, "sam", pw)

    def now(user, password):
        return [(e["username"], e["playerName"]) for e in rest(owner, "getNowPlaying", user, password)["nowPlaying"].get("entry", [])]

    assert rest(owner, "scrobble", "sam", pw, id=song_id, submission="false")["status"] == "ok"
    assert sam.put("/api/queue", json={"paths": [SONG], "current": 0, "device": "Codetta on Mac", "playing": True}).status_code == 200
    assert sorted(now("sam", pw)) == [("sam", "Codetta on Mac"), ("sam", "test")]
    assert now(owners["username"], owners["password"]) == []
    assert rest(owner, "scrobble", owners["username"], owners["password"], id=song_id, submission="false")["status"] == "ok"
    assert now(owners["username"], owners["password"]) == [(owners["username"], "test")]
    assert len(now("sam", pw)) == 2


def test_wiping_an_albums_past_plays(env):
    """"Past plays → Wipe" on an album: its plays leave the history and the counts (the song's, the
    album's, its share of the artist's); a star stays, and only this person's are touched."""
    owner, sam = env["owner"], env["sam"]
    album = None
    for _ in range(100):
        album = sam.get("/api/yours/album-of", params={"path": "Coda Tester/Fixture Album"}).json().get("id")
        if album:
            break
        time.sleep(0.05)
    for c in (sam, sam, owner):
        c.post("/api/played", json={"path": SONG})
    sam.post("/api/yours/star", json={"paths": [SONG]})
    q = {"album": album}
    assert sam.get("/api/yours/scrobble/history", params=q).json()["plays"] == 2
    assert sam.delete("/api/yours/scrobble/history", params=q).json()["forgotten"] == 2
    assert sam.get("/api/yours/scrobble/history", params=q).json()["plays"] == 0
    assert not sam.get("/api/yours", params={"view": "most"}).json()["tracks"]
    assert sam.get("/api/yours/starred", params={"paths": [SONG]}).json()["starred"] == [SONG]  # the star stays
    assert owner.get("/api/yours/scrobble/history", params=q).json()["plays"] == 1  # the owner's are theirs
    assert sam.delete("/api/yours/scrobble/history", params={"album": "a-nope"}).status_code == 404
    assert sam.delete("/api/yours/scrobble/history", params={"album": "../x"}).status_code == 422


def test_a_library_manager_changes_the_music_with_their_own_account(env):
    """A listener the owner trusts with the music: fixes tags (and can undo it), sees the Inbox and
    Recently deleted, and keeps their own favourites. Codetta's settings and people stay the owner's."""
    owner, sam, pid = env["owner"], env["sam"], env["person"]["id"]
    assert sam.patch("/api/tracks", json={"paths": [SONG], "changes": {"title": "Mine"}}).status_code == 403
    assert owner.put(f"/api/people/{pid}", json={"manager": True}).status_code == 200
    assert [p["manager"] for p in owner.get("/api/people").json()["people"]] == [True]
    assert sam.get("/api/auth/status").json()["role"] == "manager"
    res = sam.patch("/api/tracks", json={"paths": [SONG], "changes": {"title": "Fixed by Sam"}})
    assert res.status_code == 200
    assert sam.get("/api/track", params={"path": SONG}).json()["tags"]["title"] == ["Fixed by Sam"]
    entry = sam.get("/api/activity").json()[0]
    assert sam.post(f"/api/activity/{entry['id']}/undo").status_code == 200
    assert sam.get("/api/track", params={"path": SONG}).json()["tags"]["title"] != ["Fixed by Sam"]
    assert sam.get("/api/inbox").status_code == 200
    assert sam.get("/api/deleted").status_code == 200
    # Their own listening, not the owner's
    sam.post("/api/yours/star", json={"path": SONG, "on": True})
    assert not owner.get("/api/yours/starred").json().get("songs")
    # Not the owner's settings, people or music-app password
    assert sam.get("/api/people").status_code == 403
    assert sam.put(f"/api/people/{pid}", json={"manager": True}).status_code == 403
    assert sam.get("/api/subsonic").status_code == 403
    assert sam.put("/api/connections", json={"enabled": {"musicbrainz": True}}).status_code == 403
    # The setting survives a restart (people.json)
    from codetta.core.people import People
    assert People(env["config"] / "people.json", env["config"] / "people").by_id(pid).manager is True


def test_subsonic_now_playing_and_avatars_stay_private_between_household_members(env):
    """A household listener's getNowPlaying and getAvatar never expose what another person is playing
    or another person's profile picture."""
    import io
    from PIL import Image

    owner, sam = env["owner"], env["sam"]
    owner_pw = owner.put("/api/subsonic", json={"enabled": True}).json()["password"]
    sam_pw = sam.get("/api/me/music-apps").json()["password"]
    songs = rest(owner, "search3", "owner", owner_pw, query="")["searchResult3"]["song"]
    assert len(songs) >= 2
    assert owner.get("/rest/scrobble", params={"u": "owner", "p": owner_pw, "f": "json", "id": songs[0]["id"],
                                               "submission": "false", "c": "Symfonium"}).json()["subsonic-response"]["status"] == "ok"
    assert owner.get("/rest/scrobble", params={"u": "sam", "p": sam_pw, "f": "json", "id": songs[1]["id"],
                                               "submission": "false", "c": "Narjo"}).json()["subsonic-response"]["status"] == "ok"

    owner_now = rest(owner, "getNowPlaying", "owner", owner_pw)["nowPlaying"].get("entry", [])
    sam_now = rest(owner, "getNowPlaying", "sam", sam_pw)["nowPlaying"].get("entry", [])
    assert [(e["username"], e["id"]) for e in owner_now] == [("owner", songs[0]["id"])]
    assert [(e["username"], e["id"]) for e in sam_now] == [("sam", songs[1]["id"])]

    def make_jpg(color):
        buf = io.BytesIO()
        Image.new("RGB", (24, 24), color).save(buf, "JPEG")
        return buf.getvalue()

    owner_img, sam_img = make_jpg((200, 10, 10)), make_jpg((10, 200, 10))
    assert owner.put("/api/account/avatar", content=owner_img).status_code == 200
    assert sam.put("/api/account/avatar", content=sam_img).status_code == 200

    # Sam can fetch their own avatar, never the owner's
    r_sam = owner.get("/rest/getAvatar", params={"u": "sam", "p": sam_pw, "f": "json", "username": "sam"})
    assert r_sam.status_code == 200 and r_sam.content == sam_img
    r_leak = owner.get("/rest/getAvatar", params={"u": "sam", "p": sam_pw, "f": "json", "username": "owner"})
    assert r_leak.status_code == 200 and r_leak.json()["subsonic-response"]["error"]["code"] == 70
    # Owner gets their own avatar (and can fetch a household member's by username)
    r_owner = owner.get("/rest/getAvatar", params={"u": "owner", "p": owner_pw, "f": "json", "username": "owner"})
    assert r_owner.status_code == 200 and r_owner.content == owner_img
    r_owner_sam = owner.get("/rest/getAvatar", params={"u": "owner", "p": owner_pw, "f": "json", "username": "sam"})
    assert r_owner_sam.status_code == 200 and r_owner_sam.content == sam_img

