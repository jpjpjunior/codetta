"""The built-in tag tools: change case, fix garbled text, split / join / de-duplicate, keep only."""

import shutil

import pytest
from fastapi.testclient import TestClient
from mutagen.id3 import ID3, TPOS, TRCK, TXXX

from codetta.core.engine import MetadataEngine
from codetta.plugins import PluginAPI, PluginError
from codetta.plugins.builtin.tagtools import change_case, dedupe, fix_garbled, join_values, keep_only, split_values
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR


def garble(text, codec):
    """What a program shows when it reads ``codec`` bytes as Windows-1252."""
    raw = text.encode(codec)
    return "".join(chr(b) if b in (0x81, 0x8D, 0x8F, 0x90, 0x9D) else bytes([b]).decode("cp1252") for b in raw)


@pytest.mark.parametrize(("text", "source", "codec"), [
    ("Beyoncé", "utf8", "utf-8"), ("Sigur Rós – Ágætis byrjun", "utf8", "utf-8"),
    ("Mötley Crüe’s “Dr. Feelgood”", "utf8", "utf-8"), ("Кино", "cp1251", "cp1251"),
    ("Земфира — Хочешь?", "cp1251", "cp1251"), ("宇多田ヒカル", "shift_jis", "shift_jis"),
    ("周杰伦", "gbk", "gbk"), ("방탄소년단", "cp949", "cp949"),
])
def test_garbled_text_is_repaired(text, source, codec):
    assert fix_garbled(garble(text, codec), source) == text


@pytest.mark.parametrize("good", ["Beyoncé", "Björk", "Motörhead", "Café del Mar", "Ñu", "Sigur Rós", "Zoë", "naïve",
                                  "Æon", "Kino", "Кино", "周杰伦", "AC/DC", ""])
@pytest.mark.parametrize("source", ["utf8", "cp1251", "shift_jis", "gbk", "cp949"])
def test_correct_names_are_never_changed(good, source):
    assert fix_garbled(good, source) == good


def test_case_styles():
    assert change_case("night drive in the CITY", "upper") == "NIGHT DRIVE IN THE CITY"
    assert change_case("Night Drive", "lower") == "night drive"
    assert change_case("NIGHT DRIVE IN THE CITY", "title") == "Night Drive in the City"
    assert change_case("NIGHT DRIVE in the city", "sentence") == "Night drive in the city"
    assert change_case("(intro) new day", "sentence") == "(Intro) new day"


def test_split_join_dedupe_and_keep_only():
    assert split_values({"genre": ["Rock; Pop;  Indie"]}, {"field": "genre", "separator": ";"}) == {"genre": ["Rock", "Pop", "Indie"]}
    assert split_values({"artist": ["A & B"], "genre": ["X/Y"]}, {"field": "all", "separator": "&"}) == {"artist": ["A", "B"]}
    assert join_values({"genre": ["Rock", "Pop"]}, {"field": "genre", "separator": "/"}) == {"genre": ["Rock / Pop"]}
    assert join_values({"genre": ["Rock"]}, {"field": "genre", "separator": ";"}) is None
    assert dedupe({"genre": ["Rock", " rock", "Pop"], "title": ["X"]}) == {"genre": ["Rock", "Pop"]}
    tags = {"title": ["a"], "encoder": ["LAME"], "musicbrainz_albumid": ["x"], "replaygain_track_gain": ["-1 dB"],
            "lyrics": ["la"], "comment": ["c"], "label": ["L"]}
    assert keep_only(tags, {"set": "basics"}) == {"encoder": None, "musicbrainz_albumid": None, "comment": None, "label": None}
    assert keep_only(tags, {"set": "ids"}) == {"encoder": None, "comment": None}  # IDs and release details stay


def test_options_must_have_choices():
    api = PluginAPI("x", lambda a: None)
    with pytest.raises(PluginError):
        api.add_action(id="bad", label="Bad", run=lambda t, o: None, options=[{"id": "o", "choices": []}])


@pytest.fixture
def client(tmp_path):
    album = tmp_path / "music" / "Album"
    album.mkdir(parents=True)
    e = MetadataEngine()
    for n, f in enumerate(["sample.flac", "sample.mp3"], 1):
        shutil.copy2(FIXTURES_DIR / f, album / f"0{n}{f[-5:] if f.endswith('flac') else '.mp3'}")
        e.update_tags(album / f"0{n}{'.flac' if f.endswith('flac') else '.mp3'}",
                      {"title": f"night drive {n}", "artist": garble("Beyoncé", "utf-8"), "genre": ["Rock; Pop"]})
    with TestClient(create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config", auth=False))) as c:
        c.root = tmp_path / "music"
        yield c


def test_actions_list_their_choices(client):
    acts = {a["id"]: a for a in client.get("/api/plugins").json()["actions"]}
    assert {"tagtools.case", "tagtools.fix-garbled", "tagtools.split", "tagtools.join", "tagtools.dedupe",
            "tagtools.keep-only"} <= set(acts)
    assert [o["id"] for o in acts["tagtools.case"]["options"]] == ["field", "style"]
    assert acts["tidy.title-case"]["options"] == []  # the old actions still have none


def test_choices_go_through_the_api_and_can_be_undone(client):
    run = lambda opts, dry=True: client.post("/api/actions/tagtools.case/run",  # noqa: E731
                                             json={"folder": "Album", "options": opts, "dry_run": dry}).json()
    d = run({"field": "title", "style": "upper"})
    assert d["changing"] == 2 and d["preview"][0]["changes"][0]["new"] == "NIGHT DRIVE 1"
    assert run({"field": "title", "style": "nonsense"})["preview"][0]["changes"][0]["new"] == "NIGHT DRIVE 1"  # default
    assert run({"field": "title", "style": "upper"}, dry=False)["changed"] == 2
    assert client.get("/api/track", params={"path": "Album/02.mp3"}).json()["tags"]["title"] == ["NIGHT DRIVE 2"]
    entry = client.get("/api/activity").json()[0]
    assert client.post(f"/api/activity/{entry['id']}/undo").status_code == 200
    assert client.get("/api/track", params={"path": "Album/02.mp3"}).json()["tags"]["title"] == ["night drive 2"]


def test_garbled_names_are_fixed_in_real_files(client):
    client.post("/api/actions/tagtools.fix-garbled/run", json={"folder": "Album", "options": {"source": "utf8"}, "dry_run": False})
    for f in ("01.flac", "02.mp3"):
        assert client.get("/api/track", params={"path": f"Album/{f}"}).json()["tags"]["artist"] == ["Beyoncé"]


def test_split_writes_separate_values(client):
    client.post("/api/actions/tagtools.split/run",
                json={"folder": "Album", "options": {"field": "genre", "separator": ";"}, "dry_run": False})
    assert client.get("/api/track", params={"path": "Album/01.flac"}).json()["tags"]["genre"] == ["Rock", "Pop"]


def test_standard_id3_numbers_preview_and_write(client):
    flac = client.root / "Album/01.flac"
    MetadataEngine().update_tags(flac, {"discnumber": "1", "disctotal": "2", "id3_legacy_tracktotal": "12"})
    flac_before = flac.read_bytes()
    song = client.root / "Album/02.mp3"
    raw = ID3(song)
    raw.add(TRCK(encoding=0, text=["03"]))
    raw.delall("TPOS")
    legacy = {"TRACKNUMBER": "3", "TRACKTOTAL": "12", "DISCNUMBER": "2", "DISCTOTAL": "3"}
    for name, value in legacy.items():
        raw.add(TXXX(encoding=0, desc=name, text=[value]))
    raw.save(song)
    api = "/api/actions/tagtools.standard-id3-numbers/run"
    before = song.read_bytes()
    preview = client.post(api, json={"folder": "Album"}).json()
    assert preview["changing"] == 1 and preview["preview"][0]["path"] == "Album/02.mp3"
    assert song.read_bytes() == before
    assert client.post(api, json={"folder": "Album", "dry_run": False}).json()["changed"] == 1
    raw = ID3(song)
    assert raw["TRCK"].text == ["03/12"] and raw["TPOS"].text == ["2/3"]
    assert all(f"TXXX:{name}" not in raw for name in legacy)
    assert flac.read_bytes() == flac_before
    entry = client.get("/api/activity", params={"limit": 1}).json()[0]
    assert client.post(f"/api/activity/{entry['id']}/undo").status_code == 200
    raw = ID3(song)
    assert raw["TRCK"].text == ["03"] and "TPOS" not in raw
    assert {name: raw[f"TXXX:{name}"].text[0] for name in legacy} == legacy


def test_a_tag_action_does_not_overwrite_a_concurrent_edit(client, monkeypatch):
    """Every action checks the tags it saw when planning; a file edited meanwhile is skipped, not overwritten."""
    from codetta.core.plugins import PluginManager
    real = PluginManager.run_action
    raced = []

    def run_action(self, action_id, tags, options=None):
        out = real(self, action_id, tags, options)
        if action_id == "tagtools.case" and not raced:
            MetadataEngine().update_tags(client.root / "Album" / "01.flac", {"title": ["Edited meanwhile"]})
            raced.append(1)
        return out

    monkeypatch.setattr(PluginManager, "run_action", run_action)
    res = client.post("/api/actions/tagtools.case/run", json={
        "folder": "Album", "options": {"field": "title", "style": "upper"}, "dry_run": False}).json()
    assert res["changed"] == 1 and res["failed"] == 1
    assert client.get("/api/track", params={"path": "Album/01.flac"}).json()["tags"]["title"] == ["Edited meanwhile"]
    assert client.get("/api/track", params={"path": "Album/02.mp3"}).json()["tags"]["title"] == ["NIGHT DRIVE 2"]


def test_standard_id3_numbers_leaves_conflicts_and_can_keep_old_tags(client):
    song = client.root / "Album/02.mp3"
    raw = ID3(song)
    raw.add(TRCK(encoding=0, text=["3/12"]))
    raw.add(TXXX(encoding=0, desc="TRACKTOTAL", text=["20"]))
    raw.add(TPOS(encoding=0, text=["1"]))
    raw.add(TXXX(encoding=0, desc="TOTALDISCS", text=["2"]))
    raw.save(song)
    api = "/api/actions/tagtools.standard-id3-numbers/run"
    result = client.post(api, json={"paths": ["Album/02.mp3"], "dry_run": False, "options": {"legacy": "keep"}}).json()
    assert result["changed"] == 1
    raw = ID3(song)
    assert raw["TRCK"].text == ["3/12"] and raw["TXXX:TRACKTOTAL"].text == ["20"]
    assert raw["TPOS"].text == ["1/2"] and raw["TXXX:TOTALDISCS"].text == ["2"]
    assert client.post(api, json={"paths": ["Album/02.mp3"]}).json()["preview"][0]["changes"] == [
        {"key": "id3_legacy_totaldiscs", "old": "2", "new": ""},
    ]


def test_activity_says_what_changed_in_plain_words(client):
    """Not Python's "['Rock', 'Pop']" or "None": the values, before and after, as people read them."""
    client.post("/api/actions/tagtools.split/run",
                json={"folder": "Album", "options": {"field": "genre", "separator": ";"}, "dry_run": False})
    entry = client.get("/api/activity").json()[0]
    assert entry["changes"] == [{"key": "genre", "old": "Rock; Pop", "new": "Rock; Pop"}]  # one value -> two
    client.post("/api/actions/tagtools.case/run",
                json={"folder": "Album", "options": {"field": "title", "style": "upper"}, "dry_run": False})
    entry = client.get("/api/activity").json()[0]
    assert entry["changes"] == [{"key": "title", "old": "various", "new": "various"}]
    client.post("/api/actions/tagtools.keep-only/run", json={"folder": "Album", "dry_run": False})
    for ch in client.get("/api/activity").json()[0]["changes"]:
        assert "None" not in ch["new"] and "[" not in ch["new"] and "[" not in ch["old"]
