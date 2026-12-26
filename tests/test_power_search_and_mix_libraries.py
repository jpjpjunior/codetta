"""Tests for Collector Search Qualifiers and Multi-Library Filter on Custom Mixes."""

from __future__ import annotations

import os
import time
from pathlib import Path

from fastapi.testclient import TestClient

from codetta.core.index import LibraryIndex, parse_query
from codetta.core.mixes import Recipe, SongInfo, describe_recipe, matches
from codetta.web.app import Settings, create_app
from tests.test_musicbrainz import PASSWORD


def _make_track(
    rel: str,
    *,
    fmt: str = "flac",
    codec: str = "",
    bits: int = 16,
    tags: dict | None = None,
    art: dict | None = None,
) -> dict:
    return {
        "path": rel,
        "name": rel.rsplit("/", 1)[-1],
        "format": fmt,
        "codec": codec,
        "bits": bits,
        "tags": tags or {},
        "art": art,
        "duration": 180.0,
        "bitrate": 900000 if fmt == "flac" else 320000,
        "error": None,
        "partial": False,
    }


def test_collector_search_qualifiers(tmp_path: Path):
    music = tmp_path / "music"
    (music / "FLAC" / "Album1").mkdir(parents=True)
    (music / "FLAC" / "Album2").mkdir(parents=True)
    (music / "Soundtracks" / "OST").mkdir(parents=True)

    # Create a real sidecar .lrc for track 2 and a valid PNG cover.jpg for Album2.
    (music / "FLAC" / "Album1" / "02.lrc").write_text("[00:01.00]Hello\n", encoding="utf-8")
    (music / "FLAC" / "Album2" / "cover.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)

    tracks = {
        "FLAC/Album1/01.flac": _make_track(
            "FLAC/Album1/01.flac", fmt="flac", bits=24,
            tags={"title": ["Hi-Res Song"], "artist": ["Miles"], "genre": ["Jazz"],
                  "musicbrainz_albumid": ["mb-1"], "lyrics": ["Some lyrics"], "replaygain_track_gain": ["-6.2 dB"]},
            art={"hash": "abc123"},
        ),
        "FLAC/Album1/02.flac": _make_track(
            "FLAC/Album1/02.flac", fmt="flac", bits=24,
            tags={"title": ["Unmatched Hi-Res"], "artist": ["Miles"]},  # .lrc sidecar exists; missing RG, art, genre, MBID
            art=None,
        ),
        "FLAC/Album2/01.m4a": _make_track(
            "FLAC/Album2/01.m4a", fmt="m4a", codec="alac", bits=16,
            tags={"title": ["ALAC Track"], "artist": ["Coltrane"], "genre": ["Jazz"], "r128_track_gain": ["-512"]},
            art=None,  # has folder cover.png!
        ),
        "Soundtracks/OST/01.mp3": _make_track(
            "Soundtracks/OST/01.mp3", fmt="mp3", bits=0,
            tags={"title": ["Theme"], "artist": ["Zimmer"], "musicbrainz_trackid": ["mb-t1"]},
            art={"hash": "ost999"},
        ),
    }

    idx = LibraryIndex(music, tmp_path / "index.sqlite3", lambda _p, rel: tracks[rel])
    try:
        idx._store([(rel, 1, 100, tr) for rel, tr in tracks.items()])

        def hits(q: str) -> set[str]:
            res, total = idx.search(parse_query(q, idx.has_key))
            assert total == len(res)
            return {t["path"] for t in res}

        # library:
        assert hits("library: FLAC") == {"FLAC/Album1/01.flac", "FLAC/Album1/02.flac", "FLAC/Album2/01.m4a"}
        assert hits("library: soundtracks") == {"Soundtracks/OST/01.mp3"}
        assert hits("library: FLAC, Soundtracks") == set(tracks)

        # format:
        assert hits("format: flac") == {"FLAC/Album1/01.flac", "FLAC/Album1/02.flac"}
        assert hits("format: alac") == {"FLAC/Album2/01.m4a"}
        assert hits("format: flac, mp3") == {"FLAC/Album1/01.flac", "FLAC/Album1/02.flac", "Soundtracks/OST/01.mp3"}

        # bits comparisons
        assert hits("bits>=24") == {"FLAC/Album1/01.flac", "FLAC/Album1/02.flac"}
        assert hits("bits > 16") == {"FLAC/Album1/01.flac", "FLAC/Album1/02.flac"}
        assert hits("bits=16") == {"FLAC/Album2/01.m4a"}
        assert hits("bits<=16") == {"FLAC/Album2/01.m4a"}  # lossy MP3 (bits=0) excluded
        assert hits("bits: 24") == {"FLAC/Album1/01.flac", "FLAC/Album1/02.flac"}

        # missing:
        assert hits("missing:lyrics") == {"FLAC/Album2/01.m4a", "Soundtracks/OST/01.mp3"}  # 02.flac has .lrc sidecar
        assert hits("missing:replaygain") == {"FLAC/Album1/02.flac", "Soundtracks/OST/01.mp3"}  # ALAC has r128_track_gain
        assert hits("missing:art") == {"FLAC/Album1/02.flac"}  # Album2 has folder cover.png
        assert hits("missing:genre") == {"FLAC/Album1/02.flac", "Soundtracks/OST/01.mp3"}

        # unmatched:
        assert hits("unmatched:true") == {"FLAC/Album1/02.flac", "FLAC/Album2/01.m4a"}
        assert hits("unmatched:false") == {"FLAC/Album1/01.flac", "Soundtracks/OST/01.mp3"}

        # Combined collector query
        assert hits("miles library: FLAC format: flac bits>=24 missing:replaygain unmatched:true") == {"FLAC/Album1/02.flac"}
    finally:
        idx.db.close()


def test_custom_mix_library_filter_unit():
    songs = [
        SongInfo("Main/Artist/01.flac", "Artist", "a1", "al1", ["Rock"], 2001),
        SongInfo("Soundtracks/OST/01.flac", "Composer", "a2", "al2", ["Soundtrack"], 2005),
        SongInfo("Holiday/Xmas/01.flac", "Choir", "a3", "al3", ["Holiday"], 1998),
    ]

    inc = Recipe.read({"slot": 1, "name": "Main Only", "libraries": ["Main"]})
    assert inc.dump()["libraries"] == ["Main"]
    assert [s.path for s in matches(inc, songs)] == ["Main/Artist/01.flac"]
    assert "Main" in describe_recipe(inc)

    exc = Recipe.read({"slot": 2, "name": "No OST", "exclude_libraries": ["Soundtracks", "Holiday"]})
    assert exc.dump()["exclude_libraries"] == ["Soundtracks", "Holiday"]
    assert [s.path for s in matches(exc, songs)] == ["Main/Artist/01.flac"]
    assert "Without Soundtracks, Holiday" in describe_recipe(exc)


def test_custom_mix_library_options_and_preview_api(tmp_path: Path, fixture_copy):
    """Mounted/symlinked libraries appear in /api/mixes/options and filter /api/mixes/preview & custom save."""
    import shutil
    from codetta.core.engine import MetadataEngine

    src_flac = fixture_copy("sample.flac")
    engine = MetadataEngine()

    music = tmp_path / "music"
    music.mkdir()
    lib_main = tmp_path / "ext_main"
    lib_ost = tmp_path / "ext_ost"
    (lib_main / "Band" / "Album").mkdir(parents=True)
    (lib_ost / "Composer" / "Score").mkdir(parents=True)
    f1 = lib_main / "Band" / "Album" / "01.flac"
    f2 = lib_ost / "Composer" / "Score" / "01.flac"
    shutil.copy2(src_flac, f1)
    shutil.copy2(src_flac, f2)
    engine.update_tags(f1, {"title": ["Rock Song"], "artist": ["Band"], "album": ["Album"], "genre": ["Rock"]})
    engine.update_tags(f2, {"title": ["Film Cue"], "artist": ["Composer"], "album": ["Score"], "genre": ["Soundtrack"]})
    os.symlink(lib_main, music / "Main")
    os.symlink(lib_ost, music / "Soundtracks")

    app = create_app(Settings(music_dir=music, config_dir=tmp_path / "config"))
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):
            if c.get("/api/search", params={"q": "library: Main"}).json().get("tracks"):
                break
            time.sleep(0.05)

        opts = c.get("/api/mixes/options").json()
        by_name = {lib["name"]: lib for lib in opts["libraries"]}
        assert set(by_name) == {"Main", "Soundtracks"}
        assert by_name["Main"]["count"] == 1
        assert by_name["Soundtracks"]["count"] == 1

        prev = c.post("/api/mixes/preview", json={"slot": 1, "name": "Daily", "exclude_libraries": ["Soundtracks"]}).json()
        assert prev["matches"] == 1
        assert [t["path"] for t in prev["tracks"]] == ["Main/Band/Album/01.flac"]

        saved = c.put("/api/mixes/custom/1", json={"slot": 1, "name": "Daily", "exclude_libraries": ["Soundtracks"]}).json()
        assert saved["recipes"][0]["exclude_libraries"] == ["Soundtracks"]
