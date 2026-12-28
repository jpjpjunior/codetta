"""Tests for match-status synchronization across Library Health, Stats, Search, Auto-match, and pair_files."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from codetta.core import librarycare as care_mod
from codetta.core.matching import confident
from codetta.core.musicbrainz import FileInfo, pair_files, release_tracks
from codetta.web.app import Settings, create_app
from tests.test_musicbrainz import ALBUM, PASSWORD, REL, FakeMB, album_dir, release, track  # noqa: F401 (fixture)

FOLDER = "Coda Tester/Fixture Album"

DEEZER_ALBUM = {
    "id": 302127,
    "title": "Fixture Album",
    "artist": {"id": 10, "name": "Coda Tester"},
    "release_date": "2024-05-01",
    "nb_tracks": 3,
    "tracks": {
        "data": [
            {"id": 1, "title": "Opening", "duration": 1, "track_position": 1, "disk_number": 1, "artist": {"name": "Coda Tester"}},
            {"id": 2, "title": "Middle", "duration": 1, "track_position": 2, "disk_number": 1, "artist": {"name": "Coda Tester"}},
            {"id": 3, "title": "Closing", "duration": 1, "track_position": 3, "disk_number": 1, "artist": {"name": "Coda Tester"}},
        ]
    },
}


def fake_catalog(url: str):
    if "api.deezer.com/album/302127" in url:
        return DEEZER_ALBUM
    if "api.deezer.com/search/album" in url:
        return {"data": [DEEZER_ALBUM]}
    return None


def make_client(album_dir, tmp_path):  # noqa: F811
    app = create_app(
        Settings(music_dir=album_dir, config_dir=tmp_path / "config", care_pause_seconds=0.01),
        fetch_mb=FakeMB(),
        fetch_catalog=fake_catalog,
        fetch_art=lambda url: None,
    )
    c = TestClient(app)
    c.__enter__()
    c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
    c.put("/api/connections", json={"enabled": {"musicbrainz": True, "deezer": True}})
    end = time.time() + 10
    while c.get("/api/library-health/summary").json()["indexing"]:
        assert time.time() < end
        time.sleep(0.05)
    return app, c


def test_library_health_and_stats_update_immediately_after_mb_apply(album_dir, tmp_path):  # noqa: F811
    _app, c = make_client(album_dir, tmp_path)
    try:
        # Warm both Library Health and Stats caches while album is unmatched.
        h_before = c.get("/api/library-health").json()
        assert h_before["unmatched"] == 1
        s_before = c.get("/api/stats").json()
        assert s_before["library"]["curation"]["unmatched"] == 3

        # Apply MusicBrainz tags.
        res = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL, "cover": "none"})
        assert res.status_code == 200 and res.json()["failed"] == 0

        # Immediately querying Library Health and Stats (without sleeping or retrying) must reflect the match.
        h_after = c.get("/api/library-health").json()
        assert h_after["unmatched"] == 0

        s_after = c.get("/api/stats").json()
        assert s_after["library"]["curation"]["unmatched"] == 0

        q_unmatched = c.get("/api/search", params={"q": "unmatched:true"}).json()
        assert q_unmatched["search"]["total"] == 0
    finally:
        c.__exit__(None, None, None)


def test_deezer_catalog_match_clears_unmatched_everywhere_and_survives_move(album_dir, tmp_path):  # noqa: F811
    _app, c = make_client(album_dir, tmp_path)
    try:
        assert c.get("/api/library-health").json()["unmatched"] == 1
        assert c.get("/api/stats").json()["library"]["curation"]["unmatched"] == 3
        assert c.get("/api/search", params={"q": "unmatched:true"}).json()["search"]["total"] == 3

        # Apply a Deezer release (no MusicBrainz IDs written to files).
        res = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": "deezer:302127", "cover": "none"})
        assert res.status_code == 200 and res.json()["failed"] == 0

        # Audio file stays clean (no fake musicbrainz_albumid written).
        tags = c.get("/api/track", params={"path": f"{FOLDER}/01.flac"}).json()["tags"]
        assert "musicbrainz_albumid" not in tags

        # Library Health, Stats, and unmatched:true / unmatched:false all recognize the album as matched.
        assert c.get("/api/library-health").json()["unmatched"] == 0
        assert c.get("/api/stats").json()["library"]["curation"]["unmatched"] == 0
        assert c.get("/api/search", params={"q": "unmatched:true"}).json()["search"]["total"] == 0
        assert c.get("/api/search", params={"q": "unmatched:false"}).json()["search"]["total"] == 3

        # Rename/move the folder and confirm the catalog match follows the files.
        mv = c.post("/api/files/rename", json={"path": FOLDER, "name": "Fixture Album (Deezer)"})
        assert mv.status_code == 200
        assert c.get("/api/library-health").json()["unmatched"] == 0
        assert c.get("/api/search", params={"q": "unmatched:true"}).json()["search"]["total"] == 0
        assert c.get("/api/stats").json()["library"]["curation"]["unmatched"] == 0

        # Auto-match treats the catalog-matched album as already matched (skipped, not re-matched).
        c.put("/api/library-care", json={"mode": "tags"})
        end = time.time() + 10
        while True:
            d = c.get("/api/library-care").json()
            if not d["running"] and d["done"] >= d["total"]:
                break
            assert time.time() < end, d
            time.sleep(0.05)
        assert d["counts"]["skipped"] >= 1
        assert d["counts"]["review"] == 0
    finally:
        c.__exit__(None, None, None)


def test_manual_mb_apply_clears_automatch_need_you_item(album_dir, tmp_path):  # noqa: F811
    # Pre-seed Auto-match's store as if it had left this folder in "Need you" (REVIEW).
    cfg = tmp_path / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    seed = care_mod.LibraryCareStore(cfg / "library-care.json")
    seed.set(mode="tags", paused=True)
    seed.record(FOLDER, care_mod.REVIEW, "Not sure it's the right album (92% match)", "Fixture Album · Coda Tester")

    _app, c = make_client(album_dir, tmp_path)
    try:
        before = c.get("/api/library-care").json()
        assert any(r["folder"] == FOLDER for r in before["review"])

        # User opens the folder manually and applies the match.
        res = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL, "cover": "none"})
        assert res.status_code == 200 and res.json()["failed"] == 0

        after = c.get("/api/library-care").json()
        assert not any(r["folder"] == FOLDER for r in after["review"])
        assert after["counts"]["tagged"] == 1
    finally:
        c.__exit__(None, None, None)


def test_pair_files_clean_title_and_unnumbered_exact_confidence():
    rel = release(tracks=[
        track(1, "Us", 180_000),
        track(2, "Them", 240_000),
        track(3, "Closing", 200_000),
    ])
    tracks = release_tracks(rel)

    # Remaster/edition suffixes should not trigger a false "Title differs" warning.
    numbered = [
        FileInfo("1.flac", "Us (2011 Remastered Version)", tracknumber=1, duration=180.0),
        FileInfo("2.flac", "Them (Remaster)", tracknumber=2, duration=240.0),
        FileInfo("3.flac", "Closing [Deluxe Edition]", tracknumber=3, duration=200.0),
    ]
    p_num = pair_files(numbered, tracks)
    assert all(p_num[f.path].confidence == "high" for f in numbered)

    # Unnumbered files with unambiguous exact titles & tight durations (<= 3 s) reach high confidence.
    unnumbered = [
        FileInfo("a.flac", "Us", duration=181.0),
        FileInfo("b.flac", "Them", duration=239.5),
        FileInfo("c.flac", "Closing", duration=200.5),
    ]
    p_unnum = pair_files(unnumbered, tracks)
    assert all(p_unnum[f.path].confidence == "high" for f in unnumbered)
    files_payload = [{"track": p_unnum[f.path].track.to_dict(), "confidence": p_unnum[f.path].confidence} for f in unnumbered]
    assert confident({"score": 92, "track_count": 3}, files_payload)

    # Contradictory track number still stays "check" (safety guard preserved).
    wrong_num = [FileInfo("x.flac", "Closing", tracknumber=1, duration=200.0)]
    assert pair_files(wrong_num, tracks)["x.flac"].confidence == "check"

    # Ambiguous duplicate track titles without track numbers also stay "check".
    dup_rel = release(tracks=[
        track(1, "Interlude", 60_000),
        track(2, "Interlude", 61_000),
    ])
    p_dup = pair_files([FileInfo("i.flac", "Interlude", duration=60.5)], release_tracks(dup_rel))
    assert p_dup["i.flac"].confidence == "check"
