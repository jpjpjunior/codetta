"""Picard's tagger scripts (issue #40): pasted in as they are, run before the naming pattern, and run
on the files with a preview and undo."""

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codetta.core.engine import MetadataEngine
from codetta.core.organize import Source, plan_moves
from codetta.core.patterns import run_tagger
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR

# jpfieber's SOURCE script (issue #40), with Picard's Persistent Variables plugin.
SOURCE = """$set_a(_source,SLSK)
$set_a(_letter,$firstalphachar($get_a(_source)))
$set(source,$if2(%source%,$get_a(_source)))"""


def test_set_changes_tags_and_underscore_names_stay_hidden():
    album = {}
    changes, hidden = run_tagger([SOURCE], {"title": ["Song"]}, album=album)
    assert changes == {"source": ["SLSK"]} and hidden == {} and album == {"_source": "SLSK", "_letter": "S"}
    assert run_tagger([SOURCE], {"source": ["CD"]}, album={})[0] == {}  # a source already there stays
    changes, hidden = run_tagger(
        ["$set(_category,$if($eq(%releasetype%,album),Albums,Other))", "$delete(comment)$setmulti(genre,Rock; Pop)",
         "$copy(albumartistsort,artistsort)$set(title,$upper(%title%))"],
        {"releasetype": ["album"], "comment": ["rip"], "artistsort": ["Beatles, The"], "genre": ["Rock"], "title": ["help"]})
    assert hidden == {"_category": "Albums"}
    assert changes == {"comment": None, "genre": ["Rock", "Pop"], "albumartistsort": ["Beatles, The"], "title": ["HELP"]}
    # A later script reads what an earlier one set.
    assert run_tagger(["$set(album,New)", "$set(title,%album%)"], {"album": ["Old"], "title": ["x"]})[0] == {"album": ["New"], "title": ["New"]}


def test_organize_runs_them_before_naming():
    """Picard's order: tagger scripts, then the naming script, which sees their values, their
    %_hidden% variables and what $set_a kept for the album."""
    src = [Source("in/a.flac", {"albumartist": ["Band"], "album": ["Rec"], "title": ["Song"], "releasetype": ["album"]}, "flac"),
           Source("in/b.flac", {"albumartist": ["Band"], "album": ["Rec"], "title": ["Other"], "releasetype": ["album"]}, "flac")]
    category = "$set(_category,$if($eq(%releasetype%,album),Albums,Other))"
    naming = "%_category%/$get_a(_source)/%albumartist%/%album%/%title% \\(%source%\\)"
    dests = [m.dst for m in plan_moves(Path("/nowhere"), src, naming, scripts=[SOURCE, category])]
    assert dests == ["Albums/SLSK/Band/Rec/Song (SLSK).flac", "Albums/SLSK/Band/Rec/Other (SLSK).flac"]
    assert [m.dst for m in plan_moves(Path("/nowhere"), src, "%albumartist%/%title%")] == ["Band/Song.flac", "Band/Other.flac"]


@pytest.fixture
def lib(tmp_path):
    music = tmp_path / "music"
    album = music / "Band" / "Rec"
    album.mkdir(parents=True)
    engine = MetadataEngine()
    for n in (1, 2):
        f = album / f"0{n}.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", f)
        engine.update_tags(f, {"title": f"Song {n}", "albumartist": "Band", "album": "Rec", "comment": "rip"})
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        yield c, album, engine


def test_saved_in_settings_and_used_by_organize(lib):
    c, album, _ = lib
    assert c.get("/api/tagger-scripts").json() == {"scripts": []}
    bad = c.put("/api/tagger-scripts", json={"scripts": [{"name": "Broken", "script": "$set(x,$upper("}]})
    assert bad.status_code == 422 and "Broken" in bad.json()["detail"]
    saved = c.put("/api/tagger-scripts", json={"scripts": [{"name": "SOURCE", "script": SOURCE}, {"name": "Off", "script": "$set(title,X)", "on": False}]})
    assert [(s["name"], s["on"]) for s in saved.json()["scripts"]] == [("SOURCE", True), ("Off", False)]
    moves = c.post("/api/organize/preview", json={"folder": "Band/Rec", "pattern": "$get_a(_source)/%album%/%title%"}).json()["moves"]
    assert [m["dst"] for m in moves] == ["SLSK/Rec/Song 1.flac", "SLSK/Rec/Song 2.flac"]  # the one that's off didn't run


def test_run_on_the_files_shows_first_then_writes_and_undo_puts_back(lib):
    c, album, engine = lib
    assert c.post("/api/tagger-scripts/run", json={"folder": "Band/Rec"}).status_code == 422  # none on yet
    c.put("/api/tagger-scripts", json={"scripts": [{"name": "SOURCE", "script": SOURCE}, {"name": "Tidy", "script": "$delete(comment)"}]})
    preview = c.post("/api/tagger-scripts/run", json={"folder": "Band/Rec"}).json()
    assert preview["changes"][0] == {"path": "Band/Rec/01.flac", "changes": {"source": ["SLSK"], "comment": None}}
    assert engine.load_metadata(album / "01.flac").tags.get("comment") == ["rip"]  # a preview writes nothing
    done = c.post("/api/tagger-scripts/run", json={"folder": "Band/Rec", "dry_run": False}).json()
    assert done["changed"] == 2 and not done["errors"]
    tags = engine.load_metadata(album / "02.flac").tags
    assert tags["source"] == ["SLSK"] and "comment" not in tags
    entry = next(e for e in c.get("/api/activity").json() if "tagger scripts" in e["message"])
    assert entry["can_undo"]
    assert c.post(f"/api/activity/{entry['id']}/undo").status_code == 200
    tags = engine.load_metadata(album / "02.flac").tags
    assert tags.get("comment") == ["rip"] and "source" not in tags


def test_a_library_too_big_for_one_request_goes_in_parts_with_albums_whole(lib, monkeypatch):
    """The whole library at once, however big: a part at a time, disc folders with their album."""
    from codetta.web.routes import organize
    monkeypatch.setattr(organize, "MAX_PATHS_PER_REQUEST", 3)
    monkeypatch.setattr(organize, "MAX_ORGANIZE", 5)
    c, album, engine = lib
    for name in ("Big/CD1/1", "Big/CD1/2", "Big/CD2/1", "Big/CD2/2", "Last/1"):
        f = album.parent / f"{name}.flac"
        f.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(album / "01.flac", f)
    c.put("/api/tagger-scripts", json={"scripts": [{"name": "Tidy", "script": "$delete(comment)"}]})
    ask = {"folder": "", "recursive": True}
    assert c.post("/api/tagger-scripts/run", json=ask).status_code == 422  # as before for who doesn't ask for parts
    parts, start = [], 0
    while start is not None:
        r = c.post("/api/tagger-scripts/run", json={**ask, "start": start, "dry_run": False}).json()
        assert r["total"] == 7 and not r["errors"]
        parts.append(r["changed"])
        start = r["next"]
    assert sum(parts) == 7 and len(parts) > 1
    assert max(parts) >= 4  # past the three asked for: the four songs of Big stayed together
    assert all("comment" not in engine.load_metadata(f).tags for f in album.parent.rglob("*.flac"))
    assert c.post("/api/tagger-scripts/run", json={**ask, "start": 99}).json()["files"] == 0


# Eric-sson's script (issue #48): only the first album artist, without "feat." and the like.
ERIC = r"""$set(albumartist,$getmulti(%albumartists%,0))
$set(albumartist,$rreplace(%albumartist%, feat\..*,))
$set(albumartist,$rreplace(%albumartist%, ft\..*,))
$set(albumartist,$rreplace(%albumartist%, featuring .*,))
$set(albumartist,$rreplace(%albumartist%, with .*,))
$set(albumartistsort,%albumartist%)
$set(artistsort,%artist%)"""


def test_organize_writes_what_the_scripts_change_and_undo_and_redo_follow(tmp_path):
    """Issue #48: the scripts named the folder "1nonly", but the files kept "1nonly & SXMPRA", which is
    what Plex reads. Organize now writes what they change, so folder and tags agree; one undo puts the
    files and their tags back, and undoing that does it all again."""
    music = tmp_path / "music"
    single = music / "In" / "Step Back"
    single.mkdir(parents=True)
    engine = MetadataEngine()
    f = single / "01.flac"
    shutil.copy2(FIXTURES_DIR / "sample.flac", f)
    engine.update_tags(f, {"title": "Step Back!", "artist": "1nonly & SXMPRA", "albumartist": "1nonly & SXMPRA",
                           "albumartists": ["1nonly", "SXMPRA"], "album": "Step Back!", "tracknumber": "1"})
    before = engine.load_metadata(f).tags  # (tags, as test_undo_everything compares: a write may change FLAC padding)
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        c.put("/api/tagger-scripts", json={"scripts": [{"name": "Main artist", "script": ERIC}]})
        res = c.post("/api/organize/apply", json={"folder": "In/Step Back", "pattern": "{albumartist}/{album}/{tracknumber} {title}"}).json()
        assert res["moved"] == 1
        dst = music / res["results"][0]["dst"]
        assert res["results"][0]["dst"].startswith("1nonly/")
        tags = engine.load_metadata(dst).tags
        assert tags["albumartist"] == ["1nonly"] and tags["albumartistsort"] == ["1nonly"]
        entry = c.get("/api/activity", params={"limit": 1}).json()[0]
        assert c.post(f"/api/activity/{entry['id']}/undo").status_code == 200
        assert engine.load_metadata(f).tags == before and not dst.exists()  # back where it was, every tag as it was
        again = c.get("/api/activity", params={"limit": 1}).json()[0]
        assert c.post(f"/api/activity/{again['id']}/undo").status_code == 200  # undo the undo: done again
        assert engine.load_metadata(dst).tags["albumartist"] == ["1nonly"] and not f.exists()


def test_a_match_runs_the_scripts_too(tmp_path):
    """Issue #48: matched (Match, the Inbox, Auto-match), a song gets the scripts' changes in the same
    write, shown in the review as the tagger scripts', as Picard runs them before it saves."""
    from tests.test_musicbrainz import ALBUM, REL, FakeMB, PASSWORD

    music = tmp_path / "music"
    album = music / "Coda Tester" / "Fixture Album"
    album.mkdir(parents=True)
    engine = MetadataEngine()
    for n, title in ((1, "Opening"), (2, "Middle"), (3, "Closing")):
        shutil.copy2(FIXTURES_DIR / "sample.flac", album / f"0{n}.flac")
        engine.update_tags(album / f"0{n}.flac", {"title": title, "tracknumber": str(n)})
    app = create_app(Settings(music_dir=music, config_dir=tmp_path / "config"), fetch_mb=FakeMB(), fetch_art=lambda url: None)
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        c.put("/api/tagger-scripts", json={"scripts": [{"name": "Shout", "script": "$set(albumartist,$upper(%albumartist%))"}]})
        p = c.post("/api/musicbrainz/preview", json={"folder": "Coda Tester/Fixture Album", "release": REL}).json()
        change = p["files"][0]["changes"]["albumartist"]
        assert change["new"] == ["CODA TESTER"] and change["by"] == "Tagger scripts"
        assert c.post("/api/musicbrainz/apply", json={"folder": "Coda Tester/Fixture Album", "release": REL}).json()["updated"] == 3
        assert engine.load_metadata(album / "01.flac").tags["albumartist"] == ["CODA TESTER"]
    assert ALBUM  # (the fake MusicBrainz's release)


def test_organize_with_every_song_in_place_still_logs_and_undoes_the_scripts(tmp_path):
    """Nothing to move, but the scripts change a tag: that's an Activity entry with its own undo."""
    music = tmp_path / "music"
    (music / "Band" / "Rec").mkdir(parents=True)
    engine = MetadataEngine()
    f = music / "Band" / "Rec" / "1 Song.flac"
    shutil.copy2(FIXTURES_DIR / "sample.flac", f)
    engine.update_tags(f, {"title": "Song", "albumartist": "Band", "album": "Rec", "tracknumber": "1", "comment": "rip"})
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        c.put("/api/tagger-scripts", json={"scripts": [{"name": "Tidy", "script": "$delete(comment)"}]})
        body = {"folder": "Band/Rec", "pattern": "{albumartist}/{album}/{tracknumber} {title}"}
        assert c.post("/api/organize/preview", json=body).json()["retag"] == 1
        res = c.post("/api/organize/apply", json=body).json()
        assert res["moved"] == 0 and res["retagged"] == 1 and "comment" not in engine.load_metadata(f).tags
        entry = c.get("/api/activity", params={"limit": 1}).json()[0]
        assert entry["can_undo"] and "tagger scripts" in entry["message"]
        assert c.post(f"/api/activity/{entry['id']}/undo").status_code == 200
        assert engine.load_metadata(f).tags["comment"] == ["rip"]
