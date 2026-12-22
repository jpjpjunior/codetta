"""Smart playlists (.nsp rules, core/smartplaylists.py)."""

import time

import pytest

from codetta.core.listening import Mark
from codetta.core.smartplaylists import Library, SmartError, parse, songs
from codetta.core.subsonic import Catalog

NOW = 1_800_000_000.0
DAY = 86400


def track(path, title, artist, album, year, n, genre="Rock", **extra):
    tags = {"title": [title], "artist": [artist], "albumartist": [artist], "album": [album], "date": [str(year)],
            "tracknumber": [str(n)], "genre": [genre] if isinstance(genre, str) else genre}
    tags.update({k: [v] if isinstance(v, str) else v for k, v in extra.pop("tags", {}).items()})
    return {"path": path, "name": path.rsplit("/", 1)[-1], "format": "FLAC", "tags": tags, "duration": extra.get("duration", 200),
            "bitrate": extra.get("bitrate", 900_000), "sample_rate": 44100, "channels": 2, "bits": 16, "art": extra.get("art")}


ROWS = [
    ("A/Eighties/01.flac", track("A/Eighties/01.flac", "Alpha", "Ann", "Eighties", 1984, 1, art={"hash": "x"})),
    ("A/Eighties/02.flac", track("A/Eighties/02.flac", "Bravo", "Ann", "Eighties", 1984, 2, tags={"composer": "Zed"})),
    ("B/Nineties/01.mp3", track("B/Nineties/01.mp3", "Charlie", "Bob", "Nineties", 1995, 1, genre=["Pop", "Dance"], bitrate=320_000)),
    ("B/Nineties/02.mp3", track("B/Nineties/02.mp3", "Delta", "Bob", "Nineties", 1995, 2, genre="Pop", duration=400)),
    ("C/New/01.flac", track("C/New/01.flac", "Echo", "Cat", "New", 2024, 1, genre="Jazz", tags={"bpm": "128"})),
]


@pytest.fixture
def lib():
    cat = Catalog([(p, 1000 + i, NOW - i * DAY, t) for i, (p, t) in enumerate(ROWS)])
    marks = {"s": {"A/Eighties/01.flac": Mark(starred=NOW - 2 * DAY, rating=5, plays=12, last_played=NOW - DAY),
                   "B/Nineties/01.mp3": Mark(rating=3, plays=4, last_played=NOW - 40 * DAY),
                   "C/New/01.flac": Mark(plays=1, last_played=NOW - 3 * DAY)}}
    return Library(cat, marks, {"id:7": {"C/New/01.flac"}, "name:road trip": {"B/Nineties/02.mp3"}}, now=NOW)


def names(rules, lib, **kw):
    by = {p: t["tags"]["title"][0] for p, t in ROWS}
    return [by[p] for p in songs(parse(rules) if not hasattr(rules, "match") else rules, lib, **kw)]


def test_the_docs_examples_read_and_work(lib):
    recent = '{"name": "Recently Played", "comment": "Recently played tracks", "all": [{"inTheLast": {"lastPlayed": 30}}], "sort": "lastPlayed", "order": "desc", "limit": 100}'
    r = parse(recent)
    assert (r.name, r.comment, r.limit) == ("Recently Played", "Recently played tracks", 100)
    assert names(r, lib) == ["Alpha", "Echo"]  # most recent first; 40 days ago is out
    eighties = '{"all": [{"any": [{"is": {"loved": true}}, {"gt": {"rating": 3}}]}, {"inTheRange": {"year": [1981, 1990]}}], "sort": "year", "order": "desc", "limit": 25}'
    assert names(eighties, lib) == ["Alpha"]


def test_text_rules_ignore_case_and_read_every_value(lib):
    assert names('{"all": [{"is": {"genre": "dance"}}]}', lib) == ["Charlie"]  # its second genre
    assert names('{"all": [{"contains": {"title": "LT"}}]}', lib) == ["Delta"]
    assert names('{"all": [{"startsWith": {"artist": "b"}}], "sort": "title"}', lib) == ["Charlie", "Delta"]
    assert names('{"all": [{"notContains": {"genre": "rock"}}, {"endsWith": {"filepath": ".flac"}}]}', lib) == ["Echo"]
    assert names('{"all": [{"is": {"composer": "zed"}}]}', lib) == ["Bravo"]  # any other name is a tag


def test_numbers_dates_and_missing(lib):
    assert names('{"all": [{"gt": {"duration": 300}}]}', lib) == ["Delta"]
    assert names('{"all": [{"lt": {"bitrate": 500}}], "sort": "title"}', lib) == ["Charlie"]  # in kbps
    assert names('{"all": [{"is": {"filetype": "mp3"}}, {"is": {"tracknumber": 2}}]}', lib) == ["Delta"]
    assert names('{"all": [{"after": {"date": "2000-01-01"}}]}', lib) == ["Echo"]
    assert names('{"all": [{"isMissing": {"bpm": true}}], "sort": "title"}', lib) == ["Alpha", "Bravo", "Charlie", "Delta"]
    assert names('{"all": [{"isPresent": {"bpm": true}}]}', lib) == ["Echo"]
    assert names('{"all": [{"is": {"hascoverart": true}}]}', lib) == ["Alpha"]
    # Never played counts as "not in the last 30 days".
    assert names('{"all": [{"notInTheLast": {"lastplayed": 30}}], "sort": "title"}', lib) == ["Bravo", "Charlie", "Delta"]


def test_listening_fields_and_album_totals(lib):
    assert names('{"all": [{"gt": {"playcount": 0}}], "sort": "-playcount"}', lib) == ["Alpha", "Charlie", "Echo"]
    assert names('{"all": [{"gt": {"albumplaycount": 10}}], "sort": "tracknumber"}', lib) == ["Alpha", "Bravo"]
    assert names('{"all": [{"is": {"loved": false}}, {"is": {"albumsongcount": 1}}]}', lib) == ["Echo"]


def test_playlists_by_id_and_name(lib):
    assert names('{"any": [{"inPlaylist": {"id": 7}}, {"inPlaylist": {"name": "Road Trip"}}], "sort": "title"}', lib) == ["Delta", "Echo"]
    assert "Echo" not in names('{"all": [{"notInPlaylist": {"id": 7}}]}', lib)


def test_sort_order_limits_and_offset(lib):
    assert names('{"all": [{"gt": {"year": 1}}], "sort": "-year,title"}', lib) == ["Echo", "Charlie", "Delta", "Alpha", "Bravo"]
    assert names('{"all": [{"gt": {"year": 1}}], "sort": "year,-title", "order": "desc"}', lib) == ["Echo", "Charlie", "Delta", "Alpha", "Bravo"]
    assert names('{"all": [{"gt": {"year": 1}}], "sort": "title", "limitPercent": 40}', lib) == ["Alpha", "Bravo"]
    assert names('{"all": [{"gt": {"year": 1}}], "sort": "title", "offset": 3, "limit": 1}', lib) == ["Delta"]
    shuffled = names('{"all": [{"gt": {"year": 1}}], "sort": "random"}', lib, seed="2026-12-20")
    assert sorted(shuffled) == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"]
    assert shuffled == names('{"all": [{"gt": {"year": 1}}], "sort": "random"}', lib, seed="2026-12-20")  # same day, same order


@pytest.mark.parametrize("bad", [
    "not json", "[]", '{"name": "x"}', '{"all": [], "any": []}', '{"all": [{"frobnicate": {"title": "x"}}]}',
    '{"all": [{"is": {"title": "x"}, "gt": {"year": 1}}]}', '{"all": [{"inTheRange": {"year": 1990}}]}',
    '{"all": [{"inTheLast": {"lastplayed": "soon"}}]}', '{"all": [{"before": {"date": "whenever"}}]}',
    '{"all": [{"is": {"bad name!": 1}}]}', '{"all": [], "limit": "ten"}', '{"all": [], "limitPercent": 400}',
    '{"all": [{"inPlaylist": {"colour": "red"}}]}', '{"all": [], "sort": "-"}',
])
def test_broken_rules_say_why(bad):
    with pytest.raises(SmartError):
        parse(bad)


def test_deep_or_huge_rules_are_refused():
    deep = '{"all": [' * 30 + "]}" * 30
    with pytest.raises(SmartError, match="deeply"):
        parse(deep)
    many = '{"all": [' + ",".join(['{"is": {"title": "x"}}'] * 600) + "]}"
    with pytest.raises(SmartError, match="too many"):
        parse(many)


def test_a_big_library_is_quick():
    rows = [(f"X/{i // 12}/{i}.flac", 1000, NOW, track(f"X/{i // 12}/{i}.flac", f"T{i}", f"Art{i % 300}", f"Al{i // 12}", 1960 + i % 60, i % 12 + 1))
            for i in range(20000)]
    lib = Library(Catalog(rows), {"s": {}}, now=NOW)
    rules = parse('{"all": [{"any": [{"contains": {"artist": "art1"}}, {"inTheRange": {"year": [1980, 1989]}}]}, {"notInTheLast": {"lastplayed": 30}}], "sort": "-year,title", "limit": 100}')
    start = time.perf_counter()
    assert len(songs(rules, lib)) == 100
    assert time.perf_counter() - start < 3


def test_a_big_smart_playlist_keeps_every_song():
    """Issue #46: one with no limit of its own held 5,000 at most; Navidrome has no cap. Music apps get all of it."""
    rows = [(f"X/{i // 12}/{i}.flac", 1000, NOW, track(f"X/{i // 12}/{i}.flac", f"T{i}", f"Art{i % 300}", f"Al{i // 12}", 1960 + i % 60, i % 12 + 1))
            for i in range(12_000)]
    lib = Library(Catalog(rows), {"s": {}}, now=NOW)
    assert len(songs(parse('{"all": [{"gt": {"year": 1900}}]}'), lib)) == 12_000
    assert len(songs(parse('{"all": [{"gt": {"year": 1900}}], "limit": 50}'), lib)) == 50  # its own limit still counts


# ---- Through the API: library files, your own, Home and music apps -----------------------------------------

import hashlib  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from codetta.web.app import Settings, create_app  # noqa: E402
from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: E402, F401 (fixture)

ONE = "Coda Tester/Fixture Album/01.flac"


@pytest.fixture
def client(album_dir, tmp_path):  # noqa: F811
    (album_dir / "Playlists").mkdir()
    (album_dir / "Playlists" / "Favourites.nsp").write_text('{"name": "Loved songs", "all": [{"is": {"loved": true}}]}')
    (album_dir / "Playlists" / "Broken.nsp").write_text('{"all": [{"frobnicate": {}}]}')
    (album_dir / "Playlists" / "Not loved.nsp").write_text('{"all": [{"notInPlaylist": {"path": "Favourites.nsp"}}], "sort": "title"}')
    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"))
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):
            if len(c.get("/api/search", params={"q": "Coda Tester"}).json().get("tracks") or []) == 3:
                break
            time.sleep(0.05)
        for _ in range(100):  # the library's .nsp files are looked for in the background
            got = c.get("/api/smart-playlists").json()
            if not got["looking"] and len(got["playlists"]) == 3:
                break
            time.sleep(0.05)
        yield c


def smart_list(c):
    return {p["name"]: p for p in c.get("/api/smart-playlists").json()["playlists"]}


def test_library_files_are_read_and_follow_what_you_love(client):
    c = client
    got = smart_list(c)
    assert got["Loved songs"]["count"] == 0 and got["Loved songs"]["source"] == "library"
    assert got["Not loved"]["count"] == 3  # by its file's name, as Navidrome names it
    assert "isn't a rule" in got["Broken"]["error"] and got["Broken"]["count"] == 0
    c.post("/api/yours/star", json={"paths": [ONE]})
    got = smart_list(c)  # a new favourite: it's in straight away (and out of the one that points at it)
    assert (got["Loved songs"]["count"], got["Not loved"]["count"]) == (1, 2)
    mixes = {m["name"]: m for m in c.get("/api/yours").json()["mixes"]}
    assert mixes["Loved songs"]["family"] == "smart" and mixes["Loved songs"]["count"] == 1
    assert c.get(f"/api/mixes/{mixes['Loved songs']['id']}/cover").status_code == 200


def test_your_own_come_and_go_and_reach_music_apps(client):
    c = client
    bad = c.post("/api/smart-playlists", json={"text": "{nope", "file": "x.nsp"})
    assert bad.status_code == 422 and "JSON" in bad.json()["detail"]
    c.put("/api/mixes/settings", json={"on": False})  # mixes off: smart playlists are still there
    r = c.post("/api/smart-playlists", json={"text": '{"all": [{"contains": {"title": "o"}}], "sort": "-title"}', "file": "O songs.nsp"})
    mine = next(p for p in r.json()["playlists"] if p["source"] == "yours")
    assert (mine["name"], mine["file"], mine["count"]) == ("O songs", "O songs.nsp", 2)
    assert any(m["name"] == "O songs" for m in c.get("/api/yours").json()["mixes"])

    pw = c.put("/api/subsonic", json={"enabled": True}).json()["password"]
    params = {"u": "owner", "t": hashlib.md5((pw + "abc").encode()).hexdigest(), "s": "abc", "v": "1.16.1", "c": "t", "f": "json"}
    lists = c.get("/rest/getPlaylists", params=params).json()["subsonic-response"]["playlists"]["playlist"]
    app_list = next(p for p in lists if p["name"] == "O songs")
    assert app_list["songCount"] == 2
    songs = c.get("/rest/getPlaylist", params={**params, "id": app_list["id"]}).json()["subsonic-response"]["playlist"]["entry"]
    assert [s["title"].lower() for s in songs] == sorted((s["title"].lower() for s in songs), reverse=True)

    assert c.delete(f"/api/smart-playlists/{mine['key']}").status_code == 200
    assert "O songs" not in smart_list(c)
    assert c.delete("/api/smart-playlists/nope").status_code == 404
    assert c.delete("/api/smart-playlists/" + mine["key"]).status_code == 404


def test_the_editor_makes_checks_edits_and_copies(client):
    """Issue #47: make a smart playlist from rules typed in, see how many songs it picks as you go, edit
    and rename your own; a library .nsp file (which another server may read) is only ever copied."""
    c = client
    bad = c.post("/api/smart-playlists/check", json={"text": '{"all": [{"frobnicate": {}}]}'}).json()
    assert not bad["ok"] and "frobnicate" in bad["error"]
    good = c.post("/api/smart-playlists/check", json={"text": '{"all": [{"contains": {"title": ""}}]}', "name": "Everything"}).json()
    assert good["ok"] and good["count"] == 3 and good["name"] == "Everything"
    assert c.post("/api/smart-playlists", json={"text": '{"all": [{"frobnicate": {}}]}', "name": "x"}).status_code == 422
    made = c.post("/api/smart-playlists", json={"text": '{"name": "In the text", "all": [{"contains": {"title": ""}}]}', "name": "Everything"}).json()
    mine = next(p for p in made["playlists"] if p["name"] == "Everything")  # the name field wins over one in the text
    assert mine["source"] == "yours" and mine["count"] == 3
    text = c.get(f"/api/smart-playlists/{mine['id']}/text").json()
    assert text["editable"] and '"name"' not in text["text"] and '"contains"' in text["text"]
    edited = c.put(f"/api/smart-playlists/{mine['key']}", json={"text": '{"all": [{"is": {"loved": true}}]}', "name": "Loved, renamed"}).json()
    again = next(p for p in edited["playlists"] if p["id"] == mine["id"])
    assert again["name"] == "Loved, renamed" and again["count"] == 0
    assert c.put(f"/api/smart-playlists/{mine['key']}", json={"text": "not json", "name": "x"}).status_code == 422
    lib = smart_list(c)["Loved songs"]
    copy = c.get(f"/api/smart-playlists/{lib['id']}/text").json()
    assert not copy["editable"] and '"loved"' in copy["text"]
    assert c.put("/api/smart-playlists/nope", json={"text": "{}", "name": "x"}).status_code == 404
