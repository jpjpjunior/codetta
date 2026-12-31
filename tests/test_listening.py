"""Stars, ratings, plays, playlists, the queue and bookmarks; ListenBrainz; transcoding; covers."""

import io
import json
import os
import subprocess
import time

import pytest
from PIL import Image

from codetta.core.covers import CoverCache, resize
from codetta.core.listenbrainz import Scrobbler
from codetta.core.listening import Listening, moves_in
from codetta.core.transcode import Transcoder

# --- Listening store ----------------------------------------------------------------------------


def test_marks_round_trip_and_snapshot_refreshes():
    store = Listening(None)
    store.star("s", ["A/1.flac"], fps={"A/1.flac": "fp1"})
    store.rate("s", "A/1.flac", 4)
    store.played("A/1.flac", when=100, also=[("a", "a-x"), ("r", "r-y")])
    store.played("A/1.flac", when=50)
    m = store.marks()
    assert m["s"]["A/1.flac"].starred and m["s"]["A/1.flac"].rating == 4
    assert m["s"]["A/1.flac"].plays == 2 and m["s"]["A/1.flac"].last_played == 100  # the latest play wins
    assert m["a"]["a-x"].plays == 1 and m["r"]["r-y"].plays == 1
    store.star("s", ["A/1.flac"], on=False)
    store.rate("s", "A/1.flac", 0)
    m = store.marks()
    assert m["s"]["A/1.flac"].starred is None and m["s"]["A/1.flac"].rating is None


def test_everything_follows_a_moved_file():
    store = Listening(None)
    store.star("s", ["Old/1.flac"])
    pid = store.create_playlist("Mix", ["Old/1.flac", "B/2.flac"])
    store.save_queue(["B/2.flac", "Old/1.flac"], 1, 5000, "Symfonium")
    store.set_bookmark("Old/1.flac", 1234)
    store.move([("Old/1.flac", "New/1.flac")])
    assert "New/1.flac" in store.marks()["s"] and "Old/1.flac" not in store.marks()["s"]
    assert store.playlist(pid).paths == ["New/1.flac", "B/2.flac"]
    assert store.queue()[0] == ["B/2.flac", "New/1.flac"]
    assert store.bookmarks()[0][0] == "New/1.flac"


def test_relink_by_fingerprint_only_when_unique():
    store = Listening(None)
    store.star("s", ["Gone/1.flac"], fps={"Gone/1.flac": "t\x1fa\x1fal\x1f200"})
    assert store.relink({"Else/x.flac"}, {}) == 0
    assert store.relink({"Here/1.flac"}, {"t\x1fa\x1fal\x1f200": "Here/1.flac"}) == 1
    assert "Here/1.flac" in store.marks()["s"]


def test_moves_in_undo_records_including_nested_ones():
    assert moves_in({"type": "moves", "moves": [["a", "b"]]}) == [("a", "b")]
    nested = {"type": "multi", "parts": [{"type": "tags", "files": {}}, {"type": "moves", "moves": [["c", "d"], ["bad"]]}]}
    assert moves_in(nested) == [("c", "d")]
    assert moves_in(None) == [] and moves_in({"type": "tags"}) == []


def test_playlist_update_add_remove_and_delete():
    store = Listening(None)
    pid = store.create_playlist("  ", ["a", "b", "c"])
    assert store.playlist(pid).name == "Playlist"
    assert store.update_playlist(pid, name="Road", comment="trip", public=True, add=["d"], remove=[0, 2])
    pl = store.playlist(pid)
    assert (pl.name, pl.comment, pl.public, pl.paths) == ("Road", "trip", True, ["b", "d"])
    assert store.replace_playlist(pid, ["z"]) and store.playlist(pid).paths == ["z"]
    assert store.delete_playlist(pid) and store.playlist(pid) is None
    assert not store.update_playlist(999)


def test_a_playlist_change_that_fails_half_way_changes_nothing(tmp_path):
    import sqlite3
    store = Listening(tmp_path / "listening.sqlite3")
    pid = store.create_playlist("Road", ["a", "b", "c"])
    real = store.db

    class FullDisk:  # the old songs are deleted, then writing the new list fails
        def __getattr__(self, name):
            return getattr(real, name)

        def executemany(self, *args):
            raise sqlite3.OperationalError("database or disk is full")

    store.db = FullDisk()
    for change in (lambda: store.replace_playlist(pid, ["z"], name="New"),
                   lambda: store.update_playlist(pid, add=["d"]),
                   lambda: store.create_playlist("Other", ["x"])):
        with pytest.raises(sqlite3.OperationalError):
            change()
    store.db = real
    pl = store.playlist(pid)
    assert (pl.name, pl.paths) == ("Road", ["a", "b", "c"])  # was renamed and left empty
    assert [p.name for p in store.playlists()] == ["Road"]  # no empty "Other" either


def test_survives_a_restart(tmp_path):
    db = tmp_path / "listening.sqlite3"
    Listening(db).star("s", ["A/1.flac"])
    assert "A/1.flac" in Listening(db).marks()["s"]


# --- ListenBrainz -------------------------------------------------------------------------------


class FakeLB:
    def __init__(self, status=200):
        self.status, self.calls = status, []

    def __call__(self, url, headers, body):
        self.calls.append((url, headers, json.loads(body) if body else None))
        if url.endswith("/validate-token"):
            return (200, b'{"valid": true, "user_name": "gav"}') if headers["Authorization"] == "Token " + "t" * 36 else (200, b'{"valid": false}')
        return self.status, b'{"status": "ok"}'


def wait_for(fn, timeout=5):
    import time
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    return False


def test_listens_are_sent_with_the_token_only_while_on(tmp_path):
    fake, on = FakeLB(), {"v": False}
    s = Scrobbler(tmp_path, lambda: on["v"], post=fake, version="9.9")
    s.set_token("t" * 36)
    s.listened({"artist": "Frank Ocean", "title": "Ivy", "album": "Blond", "duration": 249}, when=1000, player="Symfonium")
    assert fake.calls == []  # connection off: nothing leaves the server
    on["v"] = True
    s.listened({"artist": "Frank Ocean", "title": "Ivy", "album": "Blond", "duration": 249, "recording_mbid": "r"}, when=1000,
               player="Symfonium")
    assert wait_for(lambda: fake.calls)
    url, headers, body = fake.calls[0]
    assert url.endswith("/submit-listens") and headers["Authorization"] == "Token " + "t" * 36
    listen = body["payload"][0]
    assert body["listen_type"] == "single" and listen["listened_at"] == 1000
    assert listen["track_metadata"]["artist_name"] == "Frank Ocean" and listen["track_metadata"]["release_name"] == "Blond"
    info = listen["track_metadata"]["additional_info"]
    assert info["media_player"] == "Symfonium" and info["duration_ms"] == 249000 and info["recording_mbid"] == "r"
    assert s.validate() == "gav"
    assert (tmp_path / "listenbrainz.json").stat().st_mode & 0o077 == 0


def test_failed_listens_are_kept_and_sent_later(tmp_path):
    fake = FakeLB(status=503)
    s = Scrobbler(tmp_path, lambda: True, post=fake)
    s.set_token("t" * 36)
    s.listened({"artist": "A", "title": "One"}, when=1)
    assert wait_for(lambda: s.pending() == 1)
    fake.status = 200
    s.listened({"artist": "A", "title": "Two"}, when=2)
    # flush() empties the pending file before it sends, so wait for the send itself, not just the count
    assert wait_for(lambda: any(c[2] and c[2]["listen_type"] == "import"
                                and c[2]["payload"][0]["track_metadata"]["track_name"] == "One" for c in fake.calls))
    assert wait_for(lambda: s.pending() == 0)


def test_one_listen_listenbrainz_refuses_never_costs_the_others(tmp_path):
    sent = []

    def picky(url, headers, body):  # refuses a whole batch that holds one listen with no title
        if url.endswith("/validate-token"):
            return 200, b'{"valid": true, "user_name": "gav"}'
        payload = json.loads(body)["payload"]
        if any(not p["track_metadata"]["track_name"] for p in payload):
            return 400, b'{"error": "track_name is required"}'
        sent.extend(p["track_metadata"]["track_name"] for p in payload)
        return 200, b'{"status": "ok"}'

    s = Scrobbler(tmp_path, lambda: True, post=picky)
    s.set_token("t" * 36)
    kept = [{"listened_at": n, "track_metadata": {"artist_name": "A", "track_name": t}} for n, t in
            enumerate(["One", "", "Three"], 1)]
    s.pending_file.write_text("".join(json.dumps(x) + "\n" for x in kept))
    s.flush()
    assert sent == ["One", "Three"]  # both were dropped with the bad one
    assert s.pending() == 0


def test_only_a_refused_token_is_a_problem(tmp_path):
    """ListenBrainz being down isn't news (plays are kept and sent later); a token it refuses is."""
    fake, seen = FakeLB(status=503), []
    s = Scrobbler(tmp_path, lambda: True, post=fake)
    s.on_problem = seen.append
    s.set_token("t" * 36)
    s.listened({"artist": "A", "title": "One"}, when=1)
    assert wait_for(lambda: s.pending() == 1) and seen == []
    fake.status = 401
    s.listened({"artist": "A", "title": "Two"}, when=2)
    assert wait_for(lambda: seen) and "401" in seen[0]
    fake.status = 200
    s.listened({"artist": "A", "title": "Three"}, when=3)
    assert wait_for(lambda: seen[-1] is None) and s.pending() == 0


def test_the_env_token_is_locked(tmp_path):
    s = Scrobbler(tmp_path, lambda: True, env_token="e" * 36, post=FakeLB())
    s.set_token("other")
    assert s.token == "e" * 36 and s.locked


def test_scrobbles_can_go_to_another_listenbrainz_server(tmp_path):
    from codetta.core.listenbrainz import ListenBrainzServer
    fake = FakeLB()
    server = ListenBrainzServer(tmp_path / "listenbrainz-server.json")
    assert server.url == "https://api.listenbrainz.org" and not server.locked
    server.set("http://koito:8080/1/")
    assert server.url == "http://koito:8080"  # the /1 API path is added when sending
    assert ListenBrainzServer(tmp_path / "listenbrainz-server.json").url == "http://koito:8080"  # saved
    s = Scrobbler(tmp_path, lambda: True, post=fake, server_url=lambda: server.url)
    s.set_token("t" * 36)
    s.listened({"artist": "A", "title": "One"}, when=1)
    assert wait_for(lambda: fake.calls)
    assert fake.calls[0][0] == "http://koito:8080/1/submit-listens"
    assert s.validate() == "gav"
    assert fake.calls[-1][0] == "http://koito:8080/1/validate-token"


def test_custom_listenbrainz_server_address_is_tidied_and_locked(tmp_path):
    from codetta.core.listenbrainz import API, ListenBrainzServer, api_root, clean_server
    assert clean_server("koito:8080") == "http://koito:8080"
    assert clean_server("https://music.example/koito/1/") == "https://music.example/koito"
    assert api_root("https://music.example/koito") == "https://music.example/koito/1"
    assert clean_server("") == "" and api_root("") == API
    for bad in ("ftp://host", "http://user:pw@host", "http://host/?a=1", "http://host:port"):
        with pytest.raises(ValueError):
            clean_server(bad)
    assert ListenBrainzServer(tmp_path / "bad.json", env_url="ftp://host").url == "https://api.listenbrainz.org"
    server = ListenBrainzServer(tmp_path / "server.json", env_url="http://env-server:9000/1")
    assert server.url == "http://env-server:9000" and server.locked
    server.set("http://other:1")
    assert server.url == "http://env-server:9000"  # CODETTA_LISTENBRAINZ_URL wins


def test_the_listenbrainz_url_env_locks_the_address(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from codetta.web.app import Settings, create_app
    (tmp_path / "music").mkdir()
    app = create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config", auth=False,
                              listenbrainz_url="http://koito:8080/1"))
    with TestClient(app) as c:
        out = c.get("/api/listenbrainz").json()
        assert out["url"] == "http://koito:8080" and out["url_locked"]
        assert c.put("/api/listenbrainz", json={"url": "http://elsewhere:9"}).json()["url"] == "http://koito:8080"


# --- Transcoding --------------------------------------------------------------------------------


def transcoder(encoders=("aac", "libmp3lame", "libopus")):
    t = Transcoder("/usr/bin/ffmpeg")
    t._encoders = set(encoders)
    return t


def test_when_to_convert():
    t = transcoder()
    assert t.plan("raw", 128, "flac", 1000) is None
    assert t.plan(None, 0, "flac", 1000) is None  # nothing asked: the original
    assert t.plan("mp3", 0, "mp3", 320) is None  # already that format, no cap
    p = t.plan(None, 128, "flac", 1000)
    assert (p.fmt, p.kbps, p.content_type) == ("mp3", 128, "audio/mpeg")
    assert t.plan(None, 320, "mp3", 256) is None  # under the cap
    p = t.plan("opus", 0, "flac", 1000)
    assert (p.fmt, p.kbps) == ("opus", 128)
    assert t.plan("opus", 999, "flac", 1000).kbps == 256  # Opus tops out
    assert t.plan("flv", 96, "flac", 1000).fmt == "mp3"  # a format we can't make: decided by bitrate
    assert t.plan(None, 128, "flac", 1000, default="aac").fmt == "aac"


def test_a_missing_encoder_falls_back_or_sends_the_original():
    assert transcoder(("aac",)).plan("mp3", 128, "flac", 1000).fmt == "aac"
    assert transcoder(()).plan("mp3", 128, "flac", 1000) is None


def test_stream_runs_ffmpeg_and_always_cleans_up(tmp_path):
    calls = []

    class Proc:
        def __init__(self, args, **kw):
            calls.append(args)
            self.stdout = io.BytesIO(b"x" * 200_000)
            self.killed = False

        def poll(self):
            return None

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            return 0

    t = Transcoder("/usr/bin/ffmpeg", popen=Proc, max_jobs=1)
    t._encoders = {"libmp3lame"}
    plan = t.plan("mp3", 128, "flac", 1000)
    chunks = t.stream(tmp_path / "a.flac", plan, offset=30)
    first = next(chunks)
    assert len(first) == 64 * 1024
    args = calls[0]
    assert args[args.index("-ss") + 1] == "30.000" and args[args.index("-c:a") + 1] == "libmp3lame"
    assert args[args.index("-b:a") + 1] == "128k" and args[-1] == "pipe:1"
    assert t.stream(tmp_path / "b.flac", plan) is None  # the only slot is busy: send the original
    chunks.close()  # the app hung up
    assert t.stream(tmp_path / "b.flac", plan) is not None  # the slot came back


@pytest.mark.skipif(subprocess.run(["sh", "-c", "command -v ffmpeg"], capture_output=True).returncode != 0, reason="no ffmpeg")
def test_real_ffmpeg_converts_a_fixture():
    from tests.conftest import FIXTURES_DIR
    t = Transcoder("ffmpeg")
    fmt = next((f for f in ("mp3", "aac", "opus") if f in t.formats()), None)
    if fmt is None:
        pytest.skip("this ffmpeg has no audio encoders")
    data = b"".join(t.stream(FIXTURES_DIR / "sample.flac", t.plan(fmt, 128, "flac", 1000)))
    assert len(data) > 100


# --- Covers -------------------------------------------------------------------------------------


def jpeg(w, h):
    out = io.BytesIO()
    Image.new("RGB", (w, h), (200, 30, 30)).save(out, "JPEG")
    return out.getvalue()


def test_covers_are_resized_cached_and_never_enlarged(tmp_path):
    big = jpeg(1200, 900)
    cache = CoverCache(tmp_path / "cache")
    small, resized = cache.get(big, "A/1.flac\x1f1", 150)
    assert resized and Image.open(io.BytesIO(small)).size == (150, 113)
    assert len(list((tmp_path / "cache").glob("*.jpg"))) == 1
    again, resized = cache.get(big, "A/1.flac\x1f1", 150)
    assert resized and again == small
    assert cache.get(big, "k", None) == (big, False)
    assert cache.get(big, "k", 5000) == (big, False)  # bigger than any thumbnail: the original
    tiny = jpeg(100, 100)
    assert cache.get(tiny, "t", 150) == (tiny, False)  # never enlarged


def test_garbage_and_bombs_are_left_alone():
    assert resize(b"not an image", 100) is None
    out = io.BytesIO()
    Image.new("1", (9000, 9000)).save(out, "PNG")  # 81 MP: over the decode limit
    assert resize(out.getvalue(), 100) is None


def test_the_cache_stays_within_its_budget(tmp_path):
    cache = CoverCache(tmp_path / "cache", max_bytes=1)
    for i in range(3):
        cache.get(jpeg(800, 800), f"k{i}", 200)
    cache.prune()
    assert len(list((tmp_path / "cache").glob("*.jpg"))) <= 1


# --- Second review (0.13) -----------------------------------------------------------------------

def test_a_stream_that_never_started_still_frees_its_slot(tmp_path):
    class Proc:
        def __init__(self, *a, **k):
            self.stdout = io.BytesIO(b"x" * 10)
            self.killed = False

        def poll(self):
            return None

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            return 0

    t = Transcoder("/usr/bin/ffmpeg", popen=Proc, max_jobs=1)
    t._encoders = {"libmp3lame"}
    plan = t.plan("mp3", 128, "flac", 1000)
    s = t.stream(tmp_path / "a.flac", plan)
    s.close()  # the app hung up before a single byte was sent
    s.close()  # closing twice frees the slot only once
    assert s.proc.killed
    s2 = t.stream(tmp_path / "b.flac", plan)
    assert s2 is not None  # the slot came back
    del s2  # dropped without closing: garbage collection frees it
    import gc
    gc.collect()
    assert t.stream(tmp_path / "c.flac", plan) is not None


def test_history_merges_instead_of_being_wiped():
    store = Listening(None)
    store.star("s", ["Lib/X.flac"], fps={"Lib/X.flac": "fp"})
    store.rate("s", "Lib/X.flac", 5)
    for _ in range(50):
        store.played("Lib/X.flac", fp="fp")
    store.played("@inbox/X.flac", fp="fp")  # a re-download played in the inbox
    # The inbox file isn't in the library view, but it isn't gone: nothing moves.
    assert store.relink({"Lib/X.flac"}, {"fp": "Lib/X.flac"}, gone=lambda p: not p.startswith("@")) == 0
    m = store.marks()["s"]["Lib/X.flac"]
    assert (m.plays, m.rating, bool(m.starred)) == (50, 5, True)
    store.move([("@inbox/X.flac", "Lib/X.flac")])  # filed on top of the same song: added together
    m = store.marks()["s"]["Lib/X.flac"]
    assert (m.plays, m.rating, bool(m.starred)) == (51, 5, True) and "@inbox/X.flac" not in store.marks()["s"]


def test_lenient_deezer_match_is_only_for_autoplay():
    from codetta.core.catalogs import deezer_artist
    found = {"data": [{"id": 9, "name": "Beyoncé", "nb_fan": 1}]}
    assert deezer_artist(lambda u: found, "Beyonce") is None  # pictures: never a near-miss
    assert deezer_artist(lambda u: found, "Beyonce", lenient=True)["id"] == 9


def test_busy_deezer_backs_off(tmp_path):
    from codetta.core.artistart import ArtistArt
    asked = []
    art = ArtistArt(tmp_path / "m", tmp_path / "c", lambda: True,
                    lambda u: asked.append(u) or {"error": {"code": 4}}, lambda u: None)
    for name in ("A", "B", "C"):
        assert art.picture(name) is None
    assert len(asked) == 1  # asked once, then left alone for a while


def test_listenbrainz_refuses_redirects():
    import urllib.request

    from codetta.core.listenbrainz import _NoRedirects
    req = urllib.request.Request("https://api.listenbrainz.org/1/validate-token", headers={"Authorization": "Token x"})
    assert _NoRedirects().redirect_request(req, None, 302, "Found", {}, "http://elsewhere/") is None


def test_a_truncated_cover_is_left_alone():
    good = jpeg(800, 800)
    assert resize(good[: len(good) // 3], 100) is None  # cut short: the original is sent instead


def test_a_thumbnail_in_use_is_marked_used_at_most_hourly(tmp_path):
    cache = CoverCache(tmp_path / "cache")
    small, _ = cache.get(jpeg(800, 800), "k", 200)
    f = next((tmp_path / "cache").glob("*.jpg"))
    os.utime(f, (time.time() - 60, time.time() - 60))  # used a minute ago: left as it is
    assert cache.cached("k", 200) == small
    assert time.time() - f.stat().st_mtime > 30
    os.utime(f, (time.time() - 7200, time.time() - 7200))  # two hours ago: marked as used now
    assert cache.cached("k", 200) == small
    assert time.time() - f.stat().st_mtime < 30


def test_the_cache_tidies_itself_in_the_background(tmp_path):
    cache = CoverCache(tmp_path / "cache", max_bytes=1)
    for i in range(50):  # every 50th new thumbnail sets off a tidy
        cache.get(jpeg(300, 300), f"k{i}", 100)
    for _ in range(100):
        if len(list((tmp_path / "cache").glob("*.jpg"))) <= 1 and not cache._pruning:
            break
        time.sleep(0.02)
    assert len(list((tmp_path / "cache").glob("*.jpg"))) <= 1 and not cache._pruning


def test_playlists_find_a_moved_song_by_an_index(tmp_path):
    store = Listening(tmp_path / "listening.sqlite3")
    plan = " ".join(r[-1] for r in store.db.execute("EXPLAIN QUERY PLAN UPDATE playlist_entries SET path = 'b' WHERE path = 'a'"))
    assert "playlist_entries_path" in plan


def test_peoples_listening_and_added_dates_are_saved_to_disk_every_time(tmp_path):
    """Plays, favourites, playlists and added dates are people's own data: each change is synced to the disk
    (SQLite's FULL), so a power cut can't lose the last few. Only the search index, which is rebuilt, may skip it."""
    from codetta.core.added import AddedDates
    assert Listening(tmp_path / "listening.sqlite3").db.execute("PRAGMA synchronous").fetchone()[0] == 2
    assert AddedDates(tmp_path / "added.sqlite3").db.execute("PRAGMA synchronous").fetchone()[0] == 2


def test_marks_cache_survives_queue_saves_and_plays_client_index(tmp_path):
    store = Listening(tmp_path / "listening.sqlite3")
    store.star("s", ["a/01.flac"], True)
    snap = store.marks()
    store.save_queue(["a/01.flac"], 0, 12.5, "Codetta")
    store.set_bookmark("a/01.flac", 12.5, "")
    assert store.marks() is snap  # queue/bookmark writes don't invalidate the marks snapshot

    store.rate("s", "a/01.flac", 5)
    snap2 = store.marks()
    assert snap2 is not snap and snap2["s"]["a/01.flac"].rating == 5

    store.set_pref("mixes", {"on": True})
    p = store.pref("mixes", {})
    p["on"] = False
    assert store.pref("mixes", {}) == {"on": True}  # cached as raw JSON, never aliased

    plan = " ".join(str(r[-1]) for r in store.db.execute("EXPLAIN QUERY PLAN SELECT COUNT(*) FROM plays WHERE client = 'Codetta'"))
    assert "plays_client" in plan


def test_labels_and_credits_explorer(tmp_path):
    import shutil
    from fastapi.testclient import TestClient
    from codetta.core.engine import MetadataEngine
    from codetta.web.app import Settings, create_app
    from tests.conftest import FIXTURES_DIR

    music = tmp_path / "music"
    eng = MetadataEngine()
    a1 = music / "Radiohead" / "OK Computer"
    a2 = music / "Beck" / "Sea Change"
    a3 = music / "Indie" / "Demo"
    for d in (a1, a2, a3):
        d.mkdir(parents=True)
    shutil.copy2(FIXTURES_DIR / "sample.flac", a1 / "01.flac")
    eng.update_tags(a1 / "01.flac", {
        "title": "Airbag", "artist": "Radiohead", "albumartist": "Radiohead", "album": "OK Computer",
        "label": "Parlophone", "producer": "Nigel Godrich", "engineer": "Nigel Godrich", "composer": "Thom Yorke",
    })
    shutil.copy2(FIXTURES_DIR / "sample.flac", a2 / "01.flac")
    eng.update_tags(a2 / "01.flac", {
        "title": "The Golden Age", "artist": "Beck", "albumartist": "Beck", "album": "Sea Change",
        "label": "Geffen Records", "producer": "Nigel Godrich", "mixer": "Nigel Godrich",
    })
    shutil.copy2(FIXTURES_DIR / "sample.flac", a3 / "01.flac")
    eng.update_tags(a3 / "01.flac", {
        "title": "Sketch", "artist": "Indie", "albumartist": "Indie", "album": "Demo",
        "label": "[no label]",  # MusicBrainz placeholder should be ignored
    })

    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "cfg", auth=False))) as c:
        end = time.time() + 10
        while not c.get("/api/yours").json()["albums"] and time.time() < end:
            time.sleep(0.05)

        home = c.get("/api/yours").json()
        assert home["labels"] == 2
        assert {x["name"] for x in home["top_labels"]} == {"Parlophone", "Geffen Records"}

        labels = c.get("/api/yours", params={"view": "labels"}).json()
        assert {x["name"] for x in labels["labels"]} == {"Parlophone", "Geffen Records"}

        parlo = c.get("/api/yours", params={"view": "label", "label": "parlophone"}).json()
        assert parlo["name"] == "Parlophone"
        assert [a["name"] for a in parlo["albums"]] == ["OK Computer"]
        assert len(parlo["tracks"]) == 1
        assert c.get("/api/yours", params={"view": "label", "label": "Nope"}).status_code == 404

        nigel = c.get("/api/yours", params={"view": "credit", "credit": "nigel godrich"}).json()
        assert nigel["name"] == "Nigel Godrich"
        assert {a["name"] for a in nigel["albums"]} == {"OK Computer", "Sea Change"}
        assert len(nigel["tracks"]) == 2
        assert {r["role"]: r["songs"] for r in nigel["roles"]} == {"producer": 2, "engineer": 1, "mixer": 1}

        nigel_mix = c.get("/api/yours", params={"view": "credit", "credit": "Nigel Godrich", "role": "mixer"}).json()
        assert nigel_mix["role"] == "mixer"
        assert [a["name"] for a in nigel_mix["albums"]] == ["Sea Change"]
        assert len(nigel_mix["tracks"]) == 1
        # All roles remain visible so the user can switch role chips freely.
        assert {r["role"] for r in nigel_mix["roles"]} == {"producer", "engineer", "mixer"}

        assert c.get("/api/yours", params={"view": "credit", "credit": "Nobody"}).status_code == 404
        assert c.get("/api/yours", params={"view": "credit", "credit": "Nigel Godrich", "role": "bogus"}).status_code == 422

