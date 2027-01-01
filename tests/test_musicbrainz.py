"""MusicBrainz matching, with a fake MusicBrainz: tests never touch the internet."""

import io
import shutil
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from codetta.core.engine import MetadataEngine
from codetta.core.musicbrainz import (
    VARIOUS_ARTISTS,
    FileInfo,
    MusicBrainz,
    album_tags,
    pair_files,
    parse_release_id,
    release_tracks,
    similarity,
    summarize,
    track_tags,
)
from codetta.core.providers import ProviderError
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR

PASSWORD = "correct horse 1"
REL = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
ARTIST = {"id": "33333333-3333-4333-8333-333333333333", "name": "Coda Tester", "sort-name": "Tester, Coda"}
GUEST = {"id": "44444444-4444-4444-8444-444444444444", "name": "Guest", "sort-name": "Guest"}


def png() -> bytes:
    # A real (tiny) PNG, so the image sniffing accepts it.
    with open(FIXTURES_DIR / "cover.png", "rb") as f:
        return f.read()


def track(n, title, ms=1000, credit=None, rels=None, isrcs=None):
    rid = f"aaaaaaaa-0000-4000-8000-{n:012d}"
    return {
        "id": f"bbbbbbbb-0000-4000-8000-{n:012d}", "position": n, "number": str(n), "title": title, "length": ms,
        "artist-credit": credit or [{"name": "Coda Tester", "joinphrase": "", "artist": ARTIST}],
        "recording": {"id": rid, "title": title, "length": ms, "isrcs": isrcs or [], "relations": rels or []},
    }


def release(mbid=REL, title="Fixture Album", tracks=None, discs=None, **extra):
    media = discs or [{"position": 1, "format": "CD", "track-count": len(tracks or []), "tracks": tracks or []}]
    return {
        "id": mbid, "title": title, "status": "Official", "date": "2024-03-01", "country": "GB",
        "barcode": "0123456789012", "text-representation": {"script": "Latn", "language": "eng"},
        "artist-credit": [{"name": "Coda Tester", "joinphrase": "", "artist": ARTIST}],
        "release-group": {"id": "55555555-5555-4555-8555-555555555555", "primary-type": "Album",
                          "secondary-types": ["Live"], "first-release-date": "2024-03-01"},
        "label-info": [{"catalog-number": "CODA-001", "label": {"name": "Fixture Records"}}],
        "genres": [{"name": "indie rock", "count": 5}, {"name": "pop", "count": 9}],
        "cover-art-archive": {"front": True},
        "media": media,
        **extra,
    }


PRODUCER = {"target-type": "artist", "type": "producer", "artist": {"name": "Pat Producer"}}
WORK = {"target-type": "work", "type": "performance", "work": {
    "id": "66666666-6666-4666-8666-666666666666",
    "relations": [{"target-type": "artist", "type": "composer", "artist": {"name": "Cam Composer"}},
                  {"target-type": "artist", "type": "lyricist", "artist": {"name": "Lee Lyricist"}}]}}

ALBUM = release(tracks=[
    track(1, "Opening", rels=[PRODUCER, WORK], isrcs=["GBAAA2400001"]),
    track(2, "Middle", credit=[{"name": "Coda Tester", "joinphrase": " feat. ", "artist": ARTIST},
                               {"name": "Guest", "joinphrase": "", "artist": GUEST}]),
    track(3, "Closing"),
])


class FakeMB:
    def __init__(self, releases=(ALBUM,), search=None, error=None):
        self.releases = {r["id"]: r for r in releases}
        self.search = search if search is not None else [
            {**summary_source(r), "score": 100} for r in releases]
        self.error = error
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        if self.error:
            raise self.error
        path = urllib.parse.urlparse(url).path
        if path.endswith("/release"):
            return {"releases": self.search}
        return self.releases.get(path.rsplit("/", 1)[-1])


def summary_source(r):
    """What a search result has (no track lists)."""
    return {k: v for k, v in r.items() if k != "media"} | {
        "track-count": sum(len(m["tracks"]) for m in r["media"]),
        "media": [{"format": m["format"], "track-count": len(m["tracks"])} for m in r["media"]]}


# --- Unit ---------------------------------------------------------------------------------


def test_parse_release_id():
    assert parse_release_id(REL) == REL
    assert parse_release_id(f"https://musicbrainz.org/release/{REL.upper()}/edit") == REL
    assert parse_release_id(f"https://beta.musicbrainz.org/release/{REL}") == REL
    assert parse_release_id(f"https://musicbrainz.org/release-group/{REL}") is None
    assert parse_release_id("not an id") is None


def test_similarity_is_forgiving():
    assert similarity("Sigur Rós", "sigur ros") == 1
    assert similarity("Abbey Road", "Abbey Road (Remastered)") >= 0.85
    assert similarity("Rock & Roll", "rock and roll") == 1
    assert similarity("Something", "Completely different") < 0.5


def test_album_and_track_tags():
    tracks = release_tracks(ALBUM)
    album = album_tags(ALBUM)
    assert album["releasetype"] == ["album", "live"] and album["releasestatus"] == ["official"]
    assert album["label"] == ["Fixture Records"] and album["catalognumber"] == ["CODA-001"]
    assert album["genre"] == ["Pop", "Indie Rock"]  # most votes first
    assert "compilation" not in album
    t1 = track_tags(ALBUM, tracks[0], album)
    assert t1["title"] == ["Opening"] and t1["tracknumber"] == ["1/3"] and t1["discnumber"] == ["1/1"]
    assert t1["musicbrainz_albumid"] == [REL] and t1["musicbrainz_trackid"] == ["aaaaaaaa-0000-4000-8000-000000000001"]
    assert t1["musicbrainz_releasetrackid"] == ["bbbbbbbb-0000-4000-8000-000000000001"]
    assert t1["producer"] == ["Pat Producer"] and t1["composer"] == ["Cam Composer"] and t1["lyricist"] == ["Lee Lyricist"]
    assert t1["musicbrainz_workid"] == ["66666666-6666-4666-8666-666666666666"]
    assert t1["isrc"] == ["GBAAA2400001"] and t1["media"] == ["CD"] and t1["script"] == ["Latn"]
    assert t1["albumartistsort"] == ["Tester, Coda"]
    t2 = track_tags(ALBUM, tracks[1], album)
    assert t2["artist"] == ["Coda Tester feat. Guest"] and t2["artists"] == ["Coda Tester", "Guest"]
    assert t2["musicbrainz_artistid"] == [ARTIST["id"], GUEST["id"]]
    assert t2["artistsort"] == ["Tester, Coda feat. Guest"]
    assert "producer" not in t2 and "discsubtitle" not in t2  # empty values are left out


def test_various_artists_is_a_compilation():
    va = release(tracks=[track(1, "x")], **{"artist-credit": [
        {"name": "Various Artists", "joinphrase": "", "artist": {"id": VARIOUS_ARTISTS, "name": "Various Artists"}}]})
    assert album_tags(va)["compilation"] == ["1"]


def test_summary():
    s = summarize(release(tracks=[track(1, "x")], discs=[
        {"position": 1, "format": "CD", "tracks": [track(1, "x")]},
        {"position": 2, "format": "CD", "tracks": [track(2, "y")]}]))
    assert s["formats"] == "2×CD" and s["labels"] == ["Fixture Records (CODA-001)"] and s["track_count"] == 2
    assert s["type"] == "Album · Live" and s["has_cover"] is True


def test_pairs_by_track_number():
    tracks = release_tracks(ALBUM)
    files = [FileInfo("c.flac", "Closing", tracknumber=3, duration=1.0),
             FileInfo("a.flac", "Opening", tracknumber=1, duration=1.0),
             FileInfo("b.flac", "", tracknumber=2)]
    p = pair_files(files, tracks)
    assert [p[f].track.title for f in ("a.flac", "b.flac", "c.flac")] == ["Opening", "Middle", "Closing"]
    assert p["a.flac"].confidence == "high"


def test_pairs_by_title_when_numbers_are_missing_or_wrong():
    tracks = release_tracks(ALBUM)
    files = [FileInfo("x.flac", "closing", tracknumber=1, duration=1.0),  # wrong number, title says Closing
             FileInfo("y.flac", "Opening", duration=1.0)]
    p = pair_files(files, tracks)
    assert p["x.flac"].track.title == "Closing" and p["y.flac"].track.title == "Opening"
    assert p["x.flac"].confidence == "check"


def test_multi_disc_numbered_straight_through():
    rel = release(discs=[{"position": 1, "format": "CD", "tracks": [track(1, "One"), track(2, "Two")]},
                         {"position": 2, "format": "CD", "tracks": [track(1, "Three") | {"id": "t3"}]}])
    p = pair_files([FileInfo("3.flac", tracknumber=3)], release_tracks(rel))
    assert p["3.flac"].track.title == "Three" and p["3.flac"].track.disc == 2


def test_multi_disc_with_disc_numbers():
    rel = release(discs=[{"position": 1, "format": "CD", "tracks": [track(1, "One")]},
                         {"position": 2, "format": "CD", "tracks": [track(1, "Uno") | {"id": "t2"}]}])
    p = pair_files([FileInfo("d2.flac", tracknumber=1, discnumber=2)], release_tracks(rel))
    assert p["d2.flac"].track.title == "Uno"


def test_users_pick_wins_and_none_skips():
    tracks = release_tracks(ALBUM)
    files = [FileInfo("a.flac", "Opening", tracknumber=1), FileInfo("b.flac", "Middle", tracknumber=2)]
    p = pair_files(files, tracks, {"a.flac": tracks[2].id, "b.flac": None})
    assert p["a.flac"].track.title == "Closing" and p["b.flac"].track is None


def test_unmatched_files_are_reported():
    p = pair_files([FileInfo("z.flac", "Nothing like it", duration=600)], release_tracks(ALBUM))
    assert p["z.flac"].track is None and p["z.flac"].confidence == "none"


def test_rate_limit_and_cache():
    now = [100.0]
    slept = []
    fake = FakeMB()
    mb = MusicBrainz(fake, clock=lambda: now[0], sleep=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))
    mb.release(REL)
    mb.search("Fixture Album", "Coda Tester")
    assert slept and abs(slept[0] - 1.0) < 1e-6  # waited a second between the two
    mb.release(REL)
    assert len(fake.urls) == 2  # the second lookup came from the cache


def test_busy_or_slow_musicbrainz_is_retried_with_backoff():
    now = [100.0]
    slept = []
    answers = [ProviderError("MusicBrainz is busy right now.", transient=True),
               ProviderError("Couldn't reach MusicBrainz.", transient=True, retry_after=60), ALBUM]

    def flaky(url):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    mb = MusicBrainz(flaky, clock=lambda: now[0], sleep=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))
    assert mb.release(REL)["id"] == REL
    assert 2.0 in slept  # the first back-off
    assert 15.0 in slept and 60 not in slept  # "Retry-After: 60" honoured, but capped


def test_musicbrainz_gives_up_after_three_tries_and_never_retries_real_errors():
    calls = []

    def always(exc):
        def fetch(url):
            calls.append(url)
            raise exc
        return fetch

    mb = MusicBrainz(always(ProviderError("busy", transient=True)), sleep=lambda s: None)
    with pytest.raises(ProviderError):
        mb.release(REL)
    assert len(calls) == 3
    calls.clear()
    mb = MusicBrainz(always(ProviderError("answered with an error (400)")), sleep=lambda s: None)
    with pytest.raises(ProviderError):
        mb.release(REL)
    assert len(calls) == 1


def test_search_query_is_escaped():
    fake = FakeMB()
    MusicBrainz(fake, min_interval=0).search('AC/DC: "Live"', "Guns N' Roses")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(fake.urls[0]).query)["query"][0]
    assert q == 'release:(AC\\/DC\\: \\"Live\\") AND artist:(Guns N\' Roses)'


def test_bad_release_id_never_reaches_the_network():
    fake = FakeMB()
    with pytest.raises(ProviderError):
        MusicBrainz(fake).release("../../etc")
    assert fake.urls == []


# --- API ----------------------------------------------------------------------------------


@pytest.fixture
def album_dir(tmp_path):
    """Three files of one album in three formats, with rough tags."""
    music = tmp_path / "music"
    album = music / "Coda Tester" / "Fixture Album"
    album.mkdir(parents=True)
    engine = MetadataEngine()
    for n, (src, title) in enumerate([("sample.flac", "opening"), ("sample.mp3", "Middle"), ("sample.m4a", "Closing")], 1):
        dest = album / f"0{n}.{src.split('.')[1]}"
        shutil.copy2(FIXTURES_DIR / src, dest)
        engine.update_tags(dest, {"title": title, "tracknumber": str(n), "discnumber": None})
    return music


@pytest.fixture
def make_client(album_dir, tmp_path):
    opened = []

    def make(fake=None, art=None, enable=True, **settings):
        fake = fake or FakeMB()
        art_calls = []

        def fetch_art(url):
            art_calls.append(url)
            if isinstance(art, Exception):
                raise art
            return art(url) if callable(art) else art

        app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config", **settings),
                         fetch_mb=fake, fetch_art=fetch_art)
        c = TestClient(app)
        c.__enter__()
        opened.append(c)
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        if enable:
            c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        c.fake, c.art_calls = fake, art_calls
        return c
    yield make
    for c in opened:
        c.__exit__(None, None, None)


FOLDER = "Coda Tester/Fixture Album"


def tags(c, name):
    return c.get("/api/track", params={"path": f"{FOLDER}/{name}"}).json()["tags"]


def test_routes_are_private_and_off_by_default(make_client):
    c = make_client(enable=False)
    for method, url in [("post", "/api/musicbrainz/search"), ("post", "/api/musicbrainz/preview"),
                        ("post", "/api/musicbrainz/apply")]:
        res = getattr(c, method)(url, json={"folder": FOLDER, "release": REL})
        assert res.status_code == 403
    assert c.get(f"/api/musicbrainz/cover/{REL}").status_code == 403
    assert c.fake.urls == [] and c.art_calls == []  # nothing left the server
    c.post("/api/auth/logout")
    assert c.post("/api/musicbrainz/search", json={"folder": FOLDER}).status_code == 401


def test_search_scores_the_right_edition_first(make_client):
    other = release(OTHER, title="Fixture Album (Deluxe)", tracks=[track(i, f"t{i}") for i in range(1, 13)])
    c = make_client(FakeMB([ALBUM, other], search=[{**summary_source(other), "score": 100},
                                                   {**summary_source(ALBUM), "score": 95}]))
    data = c.post("/api/musicbrainz/search", json={"folder": FOLDER}).json()
    assert data["query"] == {"album": "Fixture Album", "artist": "Coda Collective", "files": 3}
    assert [x["id"] for x in data["candidates"]] == [REL, OTHER]  # 3 tracks beats 12
    assert data["candidates"][0]["score"] > data["candidates"][1]["score"]
    q = urllib.parse.parse_qs(urllib.parse.urlparse(c.fake.urls[0]).query)["query"][0]
    assert "Fixture Album" in q and "Coda Collective" in q


def test_search_by_pasted_link(make_client):
    c = make_client()
    data = c.post("/api/musicbrainz/search", json={"folder": FOLDER, "release": f"https://musicbrainz.org/release/{REL}"}).json()
    assert [x["id"] for x in data["candidates"]] == [REL]
    assert c.post("/api/musicbrainz/search", json={"folder": FOLDER, "release": "nope"}).status_code == 422


def test_already_tagged_release_is_offered_first(make_client, album_dir):
    MetadataEngine().update_tags(album_dir / FOLDER / "01.flac", {"musicbrainz_albumid": REL})
    c = make_client(FakeMB(search=[]))
    data = c.post("/api/musicbrainz/search", json={"folder": FOLDER}).json()
    assert data["current"] == REL and data["candidates"][0]["current"]


def test_preview_writes_nothing(make_client):
    c = make_client()
    before = tags(c, "01.flac")
    p = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": REL}).json()
    assert tags(c, "01.flac") == before
    files = {f["path"].rsplit("/", 1)[1]: f for f in p["files"]}
    assert files["01.flac"]["track"]["title"] == "Opening"
    assert files["01.flac"]["changes"]["title"] == {"old": ["opening"], "new": ["Opening"]}
    assert files["02.mp3"]["changes"]["artist"]["new"] == ["Coda Tester feat. Guest"]
    assert "genre" not in files["01.flac"]["changes"]  # off unless asked for
    assert files["01.flac"]["cover"] is True  # sample has no art, release has a cover
    assert {g["id"] for g in p["groups"]} >= {"basics", "credits", "ids", "genre"}
    assert next(g for g in p["groups"] if g["id"] == "genre")["default"] is False


def test_apply_writes_tags_and_cover_and_undoes(make_client):
    c = make_client(art=png())
    res = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL}).json()
    assert res["updated"] == 3 and res["failed"] == 0 and res["cover_error"] is None
    for name, title in [("01.flac", "Opening"), ("02.mp3", "Middle"), ("03.m4a", "Closing")]:
        t = tags(c, name)
        assert t["title"] == [title] and t["musicbrainz_albumid"] == [REL]
        assert t["musicbrainz_releasegroupid"] == ["55555555-5555-4555-8555-555555555555"]
        assert t["label"] == ["Fixture Records"] and t["releasetype"] == ["album", "live"]
        assert c.get("/api/art", params={"path": f"{FOLDER}/{name}"}).status_code == 200
    assert tags(c, "01.flac")["composer"] == ["Cam Composer"]
    assert c.art_calls == [f"https://coverartarchive.org/release/{REL}/front-1200"]  # fetched once for the album

    entry = c.get("/api/activity").json()[0]
    assert entry["kind"] == "musicbrainz" and "Fixture Album" in entry["message"] and entry["can_undo"]
    undo = c.post(f"/api/activity/{entry['id']}/undo").json()
    assert undo["undone"] == 3
    assert tags(c, "01.flac")["title"] == ["opening"] and "musicbrainz_albumid" not in tags(c, "01.flac")
    assert c.get("/api/art", params={"path": f"{FOLDER}/01.flac"}).status_code == 404


def test_apply_respects_fields_mode_pairs_and_cover(make_client):
    c = make_client(art=png())
    res = c.post("/api/musicbrainz/apply", json={
        "folder": FOLDER, "release": REL, "fields": ["title", "genre", "musicbrainz_trackid"], "mode": "fill",
        "cover": "none",
        "pairs": {f"{FOLDER}/03.m4a": None},
    }).json()
    assert res["updated"] == 2
    t1 = tags(c, "01.flac")
    assert t1["title"] == ["opening"]  # fill mode keeps the existing title
    assert t1["genre"] == ["Test"]  # ...and the existing genre
    assert t1["musicbrainz_trackid"] == ["aaaaaaaa-0000-4000-8000-000000000001"]  # was empty: filled
    assert "musicbrainz_albumid" not in t1  # not one of the chosen fields
    assert tags(c, "03.m4a")["title"] == ["Closing"]  # skipped file untouched
    assert c.art_calls == []


def test_cover_failure_still_writes_tags(make_client):
    c = make_client(art=ProviderError("Couldn't reach the Cover Art Archive."))
    res = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL}).json()
    assert res["updated"] == 3 and "Cover Art Archive" in res["cover_error"]
    assert tags(c, "01.flac")["title"] == ["Opening"]


def test_non_image_cover_is_never_used(make_client):
    c = make_client(art=b"<html><script>alert(1)</script></html>")
    assert c.get(f"/api/musicbrainz/cover/{REL}").status_code == 404
    res = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL}).json()
    assert res["cover_error"] and c.get("/api/art", params={"path": f"{FOLDER}/01.flac"}).status_code == 404


def test_cover_proxy(make_client):
    c = make_client(art=png())
    res = c.get(f"/api/musicbrainz/cover/{REL}", params={"size": "250"})  # as the page asks for it
    assert res.status_code == 200 and res.headers["content-type"] == "image/png"
    assert c.get(f"/api/musicbrainz/cover/{REL}", params={"size": "9999"}).status_code == 422
    assert c.get("/api/musicbrainz/cover/not-an-id").status_code == 422
    c.get(f"/api/musicbrainz/cover/{REL}")
    assert len(c.art_calls) == 1  # thumbnails are cached


def test_a_release_without_a_cover_borrows_its_release_groups(make_client):
    """A brand-new release often has no cover yet at the Cover Art Archive (seen with a 2026 album
    in the inbox's review): the album's other editions usually share one."""
    c = make_client(art=lambda url: png() if "/release-group/" in url else None)
    res = c.get(f"/api/musicbrainz/cover/{REL}", params={"size": "250"})
    assert res.status_code == 200 and res.headers["content-type"] == "image/png"
    assert any("/release-group/" in u for u in c.art_calls)


def test_service_errors_are_reported(make_client):
    c = make_client(FakeMB(error=ProviderError("MusicBrainz is busy right now. Try again in a moment.")))
    res = c.post("/api/musicbrainz/search", json={"folder": FOLDER})
    assert res.status_code == 502 and "busy" in res.json()["detail"]


def test_unknown_release_is_reported(make_client):
    c = make_client()
    res = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": OTHER})
    assert res.status_code == 502 and "doesn't have that release" in res.json()["detail"]


def test_paths_must_stay_in_the_library(make_client):
    c = make_client()
    res = c.post("/api/musicbrainz/preview", json={"paths": ["../../etc/passwd"], "release": REL})
    assert res.status_code in (400, 200)
    if res.status_code == 200:  # reported per file, never read
        assert res.json()["files"][0]["error"]


def test_musicbrainz_placeholders_never_replace_real_names():
    """Unreleased songs on a release are listed as "[unknown]" by "[unknown]": a matched file must keep
    its own title and artist instead of being renamed "[unknown]"."""
    unknown = {"id": "125ec42a-7229-4250-afc5-e057484327fe", "name": "[unknown]", "sort-name": "[unknown]"}
    rel = release(tracks=[track(1, "[unknown]", credit=[{"name": "[unknown]", "joinphrase": "", "artist": unknown}]),
                          track(2, "Real Song")])
    t1, t2 = release_tracks(rel)[:2]
    tags = track_tags(rel, t1)
    assert "title" not in tags and "artist" not in tags and "artists" not in tags
    assert "musicbrainz_artistid" not in tags
    assert tags["album"] == ["Fixture Album"] and tags["tracknumber"] == ["1/2"]  # the rest still applies
    assert track_tags(rel, t2)["title"] == ["Real Song"]


# --- One loose song (a single download, a YouTube rip) ----------------------------------------


def test_song_titles_and_names_are_cleaned():
    from codetta.core.musicbrainz import clean_artist, clean_title, song_from_name
    assert clean_title("Frontin ft. Jay-Z (Official Audio)") == "Frontin"
    assert clean_title("Dreams (Remastered) (Official Video)") == "Dreams"
    assert clean_title("nights [Explicit]") == "nights"
    assert clean_title("Hyperballad (Lyrics)") == "Hyperballad"
    assert clean_title("Song (Live at Wembley)") == "Song (Live at Wembley)"  # real version names stay
    assert clean_artist("Pharrell ft. Jay-Z") == "Pharrell"
    assert clean_artist("Simon & Garfunkel") == "Simon & Garfunkel"
    assert song_from_name("Downloads/Bjork - Hyperballad (Lyrics).mp3") == ("Hyperballad", "Bjork")
    assert song_from_name("track_04_final.mp3") == ("", "")


def _rel(rid, title, date, kind="Album", secondary=(), group=None, status="Official", credit=None):
    r = {"id": rid, "title": title, "date": date, "status": status,
         "release-group": {"id": group or rid, "primary-type": kind, "secondary-types": list(secondary)}}
    return r | ({"artist-credit": credit} if credit else {})


def test_the_original_album_comes_first():
    from codetta.core.musicbrainz import song_releases
    me = [{"name": "Coda Tester", "joinphrase": "", "artist": ARTIST}]
    ids = [f"9999999{i}-0000-4000-8000-000000000000" for i in range(6)]
    recordings = [
        {"id": ids[0], "title": "Song", "length": 300000, "artist-credit": me,
         "releases": [_rel(ids[1], "Live in Paris", "2010", secondary=["Live"])]},
        {"id": ids[2], "title": "Song", "length": 300000, "artist-credit": me,
         "releases": [_rel(ids[3], "Now 99", "2001", secondary=["Compilation"],
                           credit=[{"name": "Various Artists", "joinphrase": "", "artist": {"name": "Various Artists"}}])]},
        {"id": ids[4], "title": "Song", "length": 240000, "artist-credit": me,  # an edit's length: only a nudge
         "releases": [_rel(ids[5], "The Album", "2015", group="g-album"),
                      _rel("88888888-0000-4000-8000-000000000000", "The Album", "1995", group="g-album")]},
    ]
    hits = song_releases(recordings, "Song", "Coda Tester", 300)
    assert hits[0]["release"]["title"] == "The Album" and hits[0]["release"]["date"] == "1995"  # first edition
    assert hits[0]["recording"] == ids[4]
    assert [h["release"]["title"] for h in hits].count("The Album") == 1  # one edition per album


def test_a_loose_song_is_matched_as_a_song(tmp_path):
    music = tmp_path / "music"
    (music / "Downloads").mkdir(parents=True)
    f = music / "Downloads" / "Coda Tester - Middle (Official Audio).flac"
    shutil.copy2(FIXTURES_DIR / "sample.flac", f)
    MetadataEngine().update_tags(f, {"title": "Middle (Official Audio)", "artist": "Coda Tester ft. Guest",
                                     "album": None, "albumartist": None, "tracknumber": None})
    fake = FakeMB()
    real = fake.__call__

    def fetch(url):
        if urllib.parse.urlparse(url).path.endswith("/recording"):
            fake.urls.append(url)
            t = ALBUM["media"][0]["tracks"][1]
            return {"recordings": [{"id": t["recording"]["id"], "title": "Middle", "length": None,
                                    "artist-credit": [{"name": "Coda Tester", "joinphrase": "", "artist": ARTIST}],
                                    "releases": [summary_source(ALBUM)]}]}
        return real(url)
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "c"), fetch_mb=fetch)) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        rel = "Downloads/" + f.name
        res = c.post("/api/musicbrainz/search", json={"paths": [rel]}).json()
        assert res["query"]["title"] == "Middle" and res["query"]["artist"] == "Coda Tester"
        assert res["candidates"][0]["id"] == REL and res["candidates"][0]["single"]
        assert res["recordings"][rel] == [ALBUM["media"][0]["tracks"][1]["recording"]["id"]]
        prop = c.post("/api/musicbrainz/preview", json={"paths": [rel], "release": REL, "recordings": res["recordings"]}).json()
        assert prop["files"][0]["track"]["title"] == "Middle" and prop["files"][0]["confidence"] == "high"
        searched = [urllib.parse.unquote_plus(u) for u in fake.urls if "/recording" in u]
        assert searched and all("Middle" in u and "Official Audio" not in u for u in searched)  # cleaned title


def test_a_loose_song_gets_the_edition_you_prefer_when_the_search_only_shows_another(tmp_path):
    """The song search lists only a few editions per album; Codetta looks through the album's other
    editions for a better one that has the same recording."""
    music = tmp_path / "music"
    (music / "Downloads").mkdir(parents=True)
    f = music / "Downloads" / "Coda Tester - Middle (Lyrics).flac"
    shutil.copy2(FIXTURES_DIR / "sample.flac", f)
    MetadataEngine().update_tags(f, {"title": "Middle", "artist": "Coda Tester", "album": None, "albumartist": None})
    dvd_id = "12121212-0000-4000-8000-000000000000"
    dvd = release(mbid=dvd_id, discs=[{**ALBUM["media"][0], "format": "DualDisc (DVD-Video side)"}], date="2006-07-10")
    fake = FakeMB(releases=(ALBUM, dvd))

    def fetch(url):
        u = urllib.parse.urlparse(url)
        if u.path.endswith("/recording"):
            t = ALBUM["media"][0]["tracks"][1]
            return {"recordings": [{"id": t["recording"]["id"], "title": "Middle", "length": None,
                                    "artist-credit": [{"name": "Coda Tester", "joinphrase": "", "artist": ARTIST}],
                                    "releases": [summary_source(dvd)]}]}
        if u.path.endswith("/release") and "release-group" in u.query:
            return {"releases": [summary_source(dvd), summary_source(ALBUM)]}
        return fake(url)
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "c"), fetch_mb=fetch)) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        res = c.post("/api/musicbrainz/search", json={"paths": ["Downloads/" + f.name]}).json()
        assert res["candidates"][0]["id"] == REL  # the CD, not the DVD side
        assert "CD" in res["candidates"][0]["formats"]


def test_a_better_edition_can_hold_the_song_as_another_recording(tmp_path):
    """On MusicBrainz the DVD side's song can be a video edit (another recording). The CD's track with
    the same title at your file's length is the one, and its recording is what gets used."""
    music = tmp_path / "music"
    (music / "Downloads").mkdir(parents=True)
    f = music / "Downloads" / "Coda Tester - Middle (Lyrics).flac"
    shutil.copy2(FIXTURES_DIR / "sample.flac", f)  # 1 s long, like the CD's track
    MetadataEngine().update_tags(f, {"title": "Middle", "artist": "Coda Tester", "album": None, "albumartist": None})
    edit = {**track(2, "Middle", ms=60000), "recording": {"id": "cccccccc-0000-4000-8000-000000000002", "title": "Middle", "length": 60000}}
    dvd_id = "12121212-0000-4000-8000-000000000000"
    dvd = release(mbid=dvd_id, discs=[{"position": 1, "format": "DVD-Video", "track-count": 1, "tracks": [edit]}], date="2006-07-10")
    fake = FakeMB(releases=(ALBUM, dvd))

    def fetch(url):
        u = urllib.parse.urlparse(url)
        if u.path.endswith("/recording"):
            return {"recordings": [{"id": edit["recording"]["id"], "title": "Middle", "length": 60000,
                                    "artist-credit": [{"name": "Coda Tester", "joinphrase": "", "artist": ARTIST}],
                                    "releases": [summary_source(dvd)]}]}
        if u.path.endswith("/release") and "release-group" in u.query:
            return {"releases": [summary_source(dvd), summary_source(ALBUM)]}
        return fake(url)
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "c"), fetch_mb=fetch)) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        rel = "Downloads/" + f.name
        res = c.post("/api/musicbrainz/search", json={"paths": [rel]}).json()
        assert res["candidates"][0]["id"] == REL
        assert res["recordings"][rel][0] == ALBUM["media"][0]["tracks"][1]["recording"]["id"]
        prop = c.post("/api/musicbrainz/preview", json={"paths": [rel], "release": REL, "recordings": res["recordings"]}).json()
        assert prop["files"][0]["track"]["title"] == "Middle" and prop["files"][0]["confidence"] == "high"


# --- Editions ----------------------------------------------------------------------------------


def test_the_original_year_is_written_unless_you_turn_it_off(make_client):
    reissue = release(tracks=ALBUM["media"][0]["tracks"], date="2011-05-02")
    reissue["release-group"] = {**reissue["release-group"], "first-release-date": "1977-02-04"}
    c = make_client(FakeMB(releases=(reissue,)))
    body = {"folder": "Coda Tester/Fixture Album", "release": REL}
    first = c.post("/api/musicbrainz/preview", json=body).json()["files"][0]["changes"]
    assert first["date"]["new"] == ["1977-02-04"]  # the album's own year, not the reissue's
    assert c.put("/api/editions", json={"original_year": False}).json()["original_year"] is False
    again = c.post("/api/musicbrainz/preview", json=body).json()["files"][0]["changes"]
    assert again["date"]["new"] == ["2011-05-02"]


def test_edition_preferences_are_checked(make_client):
    c = make_client()
    assert c.get("/api/editions").json()["format"] == "any"
    assert c.put("/api/editions", json={"format": "vinyl", "country": "gb"}).json()["country"] == "GB"
    assert c.put("/api/editions", json={"format": "8-track"}).status_code == 422
    assert c.put("/api/editions", json={"country": "1x"}).status_code == 422


def test_other_editions_lists_the_whole_album(make_client):
    cd = summary_source(ALBUM)
    digital = {**summary_source(release(mbid=OTHER, tracks=ALBUM["media"][0]["tracks"], date="2020-01-01")),
               "media": [{"format": "Digital Media", "track-count": 3}]}
    fake = FakeMB()
    real = fake.__call__

    def fetch(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        if urllib.parse.urlparse(url).path.endswith("/release") and "release-group" in q:
            return {"releases": [cd, digital]}
        return real(url)
    c = make_client(fetch)
    c.put("/api/editions", json={"format": "digital"})
    d = c.get("/api/musicbrainz/editions", params={"release": REL}).json()
    assert [e["id"] for e in d["editions"]] == [OTHER, REL]  # oldest first
    assert d["editions"][1]["current"] and d["editions"][0]["recommended"]  # digital is what you prefer


def test_edition_fit_orders_but_never_adds_certainty():
    from codetta.core.editions import EditionPrefs, edition_fit
    prefs = EditionPrefs(format="cd", country="GB")
    assert edition_fit({"formats": "CD", "country": "GB", "status": "Official"}, prefs) > \
        edition_fit({"formats": "Digital Media", "country": "US", "status": "Official"}, prefs)
    assert edition_fit({"title": "Album (Deluxe Edition)", "track_count": 20, "formats": "CD"}, prefs, files=12) < \
        edition_fit({"title": "Album", "track_count": 12, "formats": "CD"}, prefs, files=12)


def test_a_cd_r_is_never_the_edition_codetta_prefers():
    """Frank Ocean's "nights" was filed on a CD-R of Blonde with the default settings: CD-Rs are promos,
    bootlegs or made-to-order copies. Any real release fits better, whatever format is preferred."""
    from codetta.core.editions import EditionPrefs, edition_fit
    cdr = {"formats": "CD-R", "country": "XW", "status": "Official"}
    for fmt in ("any", "cd", "digital", "vinyl"):
        prefs = EditionPrefs(format=fmt)
        for real in ("Digital Media", "CD", "12\" Vinyl"):
            assert edition_fit(cdr, prefs) < edition_fit({"formats": real, "country": "XW", "status": "Official"}, prefs), (fmt, real)
    # A set with a real CD in it isn't marked down.
    assert edition_fit({"formats": "CD + CD-R"}, EditionPrefs()) == edition_fit({"formats": "CD"}, EditionPrefs())


def test_a_loose_songs_edition_follows_preferences_not_a_length_nudge():
    """Hyperballad came in on Post's DualDisc DVD side, because that recording's length was a few seconds
    closer to a lyric video's. Inside one album, the preferred (audio) edition wins."""
    from codetta.core.editions import EditionPrefs, edition_fit
    from codetta.core.musicbrainz import song_releases
    me = [{"name": "Coda Tester", "joinphrase": "", "artist": ARTIST}]
    cd = _rel("77777771-0000-4000-8000-000000000000", "The Album", "1995", group="g-album") | {"media": [{"format": "CD", "track-count": 11}]}
    dvd = _rel("77777772-0000-4000-8000-000000000000", "The Album", "1995", group="g-album") | {"media": [{"format": "DualDisc (DVD-Video side)", "track-count": 28}]}
    recordings = [
        {"id": "77777773-0000-4000-8000-000000000000", "title": "Song", "length": 310000, "artist-credit": me, "releases": [cd]},
        {"id": "77777774-0000-4000-8000-000000000000", "title": "Song", "length": 300000, "artist-credit": me, "releases": [dvd]},
    ]
    prefs = EditionPrefs(format="any")
    hits = song_releases(recordings, "Song", "Coda Tester", 300, prefer=lambda c: edition_fit(c, prefs, 1))
    assert hits[0]["release"]["id"] == cd["id"]
    assert edition_fit({"formats": "DualDisc (DVD-Video side)"}, prefs) < edition_fit({"formats": "CD"}, prefs)


class FakeMBWithImages(FakeMB):
    """A Japanese CD on the Cover Art Archive: the plain front, the front with its obi, and the back."""

    def __call__(self, url):
        if url == f"https://coverartarchive.org/release/{REL}":
            self.urls.append(url)
            return {"images": [
                {"id": 3003, "types": ["Back"], "front": False, "comment": ""},
                {"id": 1001, "types": ["Front"], "front": True, "comment": ""},
                {"id": 2002, "types": ["Front", "Obi"], "front": False, "comment": "with obi"},
                {"id": "x/../y", "types": ["Front"]},  # never trusted
            ]}
        return super().__call__(url)


def test_choose_which_image_becomes_the_cover(make_client):
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1140, 1000), (200, 20, 30)).save(buf, "PNG")
    wide = buf.getvalue()  # a CD scanned with its obi: not square, kept as it is
    c = make_client(FakeMBWithImages(), art=lambda url: wide if url.endswith("/2002-1200") else png())
    images = c.get(f"/api/musicbrainz/covers/{REL}").json()["images"]
    assert [i["id"] for i in images] == ["1001", "2002", "3003"]  # the front first, then other fronts, then the rest
    assert images[1]["types"] == ["Front", "Obi"] and images[1]["comment"] == "with obi"
    thumb = c.get(f"/api/musicbrainz/cover/{REL}", params={"size": "250", "image": "2002"})
    assert thumb.status_code == 200 and c.art_calls[-1] == f"https://coverartarchive.org/release/{REL}/2002-250"
    assert c.get(f"/api/musicbrainz/cover/{REL}", params={"image": "../x"}).status_code == 422
    res = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL, "cover_image": "2002"}).json()
    assert res["cover_error"] is None and c.art_calls[-1] == f"https://coverartarchive.org/release/{REL}/2002-1200"
    track = c.get("/api/track", params={"path": f"{FOLDER}/01.flac"}).json()
    assert (track["art"]["width"], track["art"]["height"]) == (1140, 1000)
    assert c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL, "cover_image": "1; rm"}).status_code == 422


def test_edition_preferences_change_all_together_or_not_at_all(tmp_path):
    from codetta.core.editions import EditionStore
    store = EditionStore(tmp_path / "editions.json")
    store.set(country="GB", format="cd")
    with pytest.raises(ValueError):
        store.set(original_year=False, format="vinyl", country="Britain")
    assert (store.prefs.original_year, store.prefs.format, store.prefs.country) == (True, "cd", "GB")
    assert EditionStore(tmp_path / "editions.json").prefs.format == "cd"


def test_a_preference_this_version_doesnt_take_never_stops_codetta_starting(tmp_path):
    import json

    from codetta.core.editions import EditionStore
    (tmp_path / "editions.json").write_text(json.dumps({"format": "8-track", "country": 44, "avoid_deluxe": False}))
    prefs = EditionStore(tmp_path / "editions.json").prefs  # raised, so the app couldn't be created
    assert prefs.avoid_deluxe is False and prefs.format == EditionStore(tmp_path / "x.json").prefs.format


def test_actions_chosen_to_run_after_every_match_do_so_in_the_same_undo(make_client):
    """Settings → Library → After every match (#31: "always require a manual trigger?"): an Action like
    Move "feat." to the title runs by itself on every match, shows in the review, and one Undo takes back both."""
    c = make_client()
    assert c.get("/api/auto-actions").json()["chosen"] == []
    assert "tidy.feat-to-title" in [a["id"] for a in c.get("/api/auto-actions").json()["actions"]]
    c.put("/api/auto-actions", json={"actions": ["tidy.feat-to-title", "nope"]})
    assert c.get("/api/auto-actions").json()["chosen"] == ["tidy.feat-to-title"]  # unknown ones are dropped
    preview = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": REL}).json()
    middle = next(f for f in preview["files"] if f["path"].endswith("02.mp3"))
    assert middle["changes"]["title"]["new"] == ["Middle (feat. Guest)"] and middle["changes"]["title"]["by"]
    assert middle["changes"].get("artist", {"new": ["Coda Tester"]})["new"] == ["Coda Tester"]  # (back to how it was: no change)
    c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL})
    t = tags(c, "02.mp3")
    assert t["title"] == ["Middle (feat. Guest)"] and t["artist"] == ["Coda Tester"]
    assert tags(c, "01.flac")["title"] == ["Opening"]  # no guest: left as the match wrote it
    entry = c.get("/api/activity").json()[0]
    c.post(f"/api/activity/{entry['id']}/undo")
    assert tags(c, "02.mp3")["title"] != ["Middle (feat. Guest)"] and "musicbrainz_albumid" not in tags(c, "02.mp3")


# ---- Artist names your way (Settings → Library → editions: Artist names) -------------------------

def test_artist_names_your_way():
    from codetta.core.musicbrainz import artist_name
    yonezu = {"name": "米津玄師", "artist": {"name": "米津玄師", "sort-name": "Yonezu, Kenshi", "aliases": [
        {"name": "Kenshi Yonezu", "locale": "en", "primary": True, "type": "Artist name"},
        {"name": "Yonezu Kenshi", "locale": "en", "primary": False, "type": "Search hint"}]}}
    kino = {"name": "Кино", "artist": {"name": "Кино", "sort-name": "Kino"}}
    kanye = {"name": "Kanye", "artist": {"name": "Kanye West", "sort-name": "West, Kanye",
                                         "aliases": [{"name": "Ye", "locale": "en", "primary": False, "type": "Artist name"}]}}
    assert artist_name(yonezu, "credited") == "米津玄師"
    assert artist_name(yonezu, "language", "en") == "Kenshi Yonezu" == artist_name(yonezu, "language", "en_GB")
    assert artist_name(yonezu, "language", "ja") == "米津玄師"  # already in Japanese: never turned into Latin letters
    assert artist_name(kino, "language", "es") == "Kino"  # no alias: Latin letters from the sort name
    assert artist_name(kino, "language", "ru") == "Кино"
    assert artist_name(kanye, "standard") == "Kanye West"
    assert artist_name(kanye, "language", "en") == "Kanye"  # only a primary alias counts, as in Picard


def test_a_match_writes_artist_names_your_way_but_a_refresh_isnt_fooled(make_client):
    yonezu = {"id": "77777777-7777-4777-8777-777777777777", "name": "米津玄師", "sort-name": "Yonezu, Kenshi",
              "aliases": [{"name": "Kenshi Yonezu", "locale": "en", "primary": True, "type": "Artist name"}]}
    credit = [{"name": "米津玄師", "joinphrase": "", "artist": yonezu}]
    rel = release(tracks=[track(1, "Opening", credit=credit), track(2, "Middle", credit=credit), track(3, "Closing", credit=credit)],
                  **{"artist-credit": credit})
    c = make_client(FakeMB(releases=(rel,)))
    p = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": REL}).json()
    assert p["files"][0]["changes"]["artist"]["new"] == ["米津玄師"]  # as credited, until you say otherwise
    assert c.put("/api/editions", json={"artist_names": "language", "artist_language": "en"}).status_code == 200
    p = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": REL}).json()
    first = p["files"][0]["changes"]
    assert first["artist"]["new"] == ["Kenshi Yonezu"] and first["albumartist"]["new"] == ["Kenshi Yonezu"]
    assert p["release"]["artist"] == "Kenshi Yonezu"
    assert c.put("/api/editions", json={"artist_language": "nonsense!"}).status_code == 422
    # Written that way, then a refresh: nothing changed on MusicBrainz, so no "update" to the artist,
    # even after switching the setting back (the setting isn't a change on MusicBrainz).
    assert c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL}).json()["updated"] == 3
    assert tags(c, "01.flac")["artist"] == ["Kenshi Yonezu"]
    c.put("/api/editions", json={"artist_names": "credited"})
    r = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": REL, "refresh": True}).json()
    assert not any("artist" in f["changes"] or "albumartist" in f["changes"] for f in r["files"])


def test_an_artist_credited_under_another_name_keeps_their_own(make_client):
    """#52: AC Slater released as "Slater" too; by their own name, both stay under one artist."""
    slater = {"id": "88888888-8888-4888-8888-888888888888", "name": "AC Slater", "sort-name": "AC Slater"}
    credit = [{"name": "Slater", "joinphrase": "", "artist": slater}]
    rel = release(tracks=[track(1, "Opening", credit=credit), track(2, "Middle", credit=credit), track(3, "Closing", credit=credit)],
                  **{"artist-credit": credit})
    c = make_client(FakeMB(releases=(rel,)))
    assert c.put("/api/editions", json={"artist_names": "standard"}).status_code == 200
    assert c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL}).json()["updated"] == 3
    got = tags(c, "01.flac")
    assert [got[k] for k in ("artist", "artists", "albumartist", "albumartists")] == [["AC Slater"]] * 4


def test_a_big_inbox_is_still_remembered_when_its_filed():
    """#58: only the last 64 answers were kept, so albums matched earlier had to be asked for again."""
    fake = FakeMB()
    mb = MusicBrainz(fake, min_interval=0)
    first = mb.release(REL)
    for n in range(300):
        mb.search(f"Album {n}", "Someone")
    asked = len(fake.urls)
    assert mb.release(REL) == first and len(fake.urls) == asked


def test_release_steps_down_inc_on_504_timeout_and_caches_fallback():
    """Heavy full-inc releases that 504/time out on MusicBrainz step down to SLIM then CORE
    instead of retrying the same giant query 3 times, and cache the result for Preview -> Apply."""
    from codetta.core.musicbrainz import RELEASE_INC_CORE, RELEASE_INC_SLIM

    seen_incs = []

    def flaky_heavy(url):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
        inc = q.get("inc", "")
        seen_incs.append(inc)
        if "work-level-rels" in inc:
            raise ProviderError("MusicBrainz is busy right now.", transient=True, status=504, timed_out=True)
        if "work-rels" in inc:
            raise ProviderError("MusicBrainz is busy right now.", transient=True, status=504, timed_out=True)
        return ALBUM

    mb = MusicBrainz(flaky_heavy, min_interval=0, sleep=lambda s: None)
    got = mb.release(REL)
    assert got["id"] == REL
    assert len(seen_incs) == 3
    assert "work-level-rels" in seen_incs[0]
    assert seen_incs[1] == RELEASE_INC_SLIM
    assert seen_incs[2] == RELEASE_INC_CORE
    assert mb.recently_busy is True
    # Subsequent call (e.g. Apply right after Preview) hits cache with zero network requests.
    assert mb.release(REL)["id"] == REL
    assert len(seen_incs) == 3


def test_concurrent_same_url_calls_only_fetch_once():
    """Re-checking cache inside _rate_lock deduplicates concurrent callers asking for the same URL."""
    import threading

    calls = []
    entered = threading.Event()
    proceed = threading.Event()

    def slow_fetch(url):
        calls.append(url)
        entered.set()
        proceed.wait(timeout=5)
        return ALBUM

    mb = MusicBrainz(slow_fetch, min_interval=0)
    results = []
    t1 = threading.Thread(target=lambda: results.append(mb.release(REL)))
    t2 = threading.Thread(target=lambda: results.append(mb.release(REL)))
    t1.start()
    assert entered.wait(timeout=2)
    t2.start()
    proceed.set()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert len(results) == 2 and len(calls) == 1


def test_retry_budget_stops_before_proxy_timeout():
    """A request that already burned most of the wall-clock budget won't start another slow retry."""
    now = [0.0]
    calls = []

    def slow_fail(url):
        calls.append(url)
        now[0] += 18.0
        raise ProviderError("MusicBrainz is busy right now.", transient=True, status=503)

    mb = MusicBrainz(slow_fail, min_interval=0, clock=lambda: now[0],
                     sleep=lambda s: now.__setitem__(0, now[0] + s))
    with pytest.raises(ProviderError):
        mb.search("Slow Album", "Artist")
    # 1st try took 18s + 2s backoff -> 2nd try took 18s (total 38s >= MAX_CALL_SECONDS) -> stops instead of 3rd try.
    assert len(calls) == 2

