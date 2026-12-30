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


def test_undoing_a_catalog_match_makes_the_album_unmatched_again(album_dir, tmp_path):  # noqa: F811
    _app, c = make_client(album_dir, tmp_path)
    try:
        assert c.get("/api/library-health").json()["unmatched"] == 1
        res = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": "deezer:302127", "cover": "none"})
        assert res.status_code == 200 and res.json()["failed"] == 0
        assert c.get("/api/library-health").json()["unmatched"] == 0

        applied = c.get("/api/activity", params={"limit": 1}).json()[0]
        assert c.post(f"/api/activity/{applied['id']}/undo").status_code == 200
        assert c.get("/api/library-health").json()["unmatched"] == 1

        undone = c.get("/api/activity", params={"limit": 1}).json()[0]
        assert undone["kind"] == "undo" and c.post(f"/api/activity/{undone['id']}/undo").status_code == 200
        assert c.get("/api/library-health").json()["unmatched"] == 0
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


def test_incremental_health_matches_full_run_on_edit_duplicate_and_delete():
    from codetta.core import health

    def mk(folder, album_name, matched=False):
        return [
            (f"{folder}/{i:02d} T{i}.flac", {
                "tags": {
                    "title": [f"T{i}"], "artist": ["Artist"], "album": [album_name],
                    "albumartist": ["Artist"], "tracknumber": [f"{i}/3"], "date": ["2024"],
                    **({"musicbrainz_albumid": [REL]} if matched else {}),
                },
                "art": {"hash": "a", "width": 1000, "height": 1000},
                "format": "flac", "bitrate": 900_000, "duration": 200.0,
            })
            for i in range(1, 4)
        ]

    a1 = mk("Artist/Alb1", "Alb1", matched=False)
    a2 = mk("Artist/Alb2", "Alb2", matched=True)
    all_tracks = a1 + a2
    matched = {p for p, d in all_tracks if d["tags"].get("musicbrainz_albumid")}
    state = health.build_state(all_tracks, lambda f: False, matched)
    assert health.materialize(state) == health.run(all_tracks, lambda f: False, matched)

    # Edit Alb1 to match AND become a duplicate of Alb2 -> incremental update must match full run.
    a1_dup = mk("Artist/Alb1", "Alb2", matched=True)
    matched2 = matched | {p for p, _ in a1_dup}
    health.update_folders(state, {"Artist/Alb1"}, a1_dup, lambda f: False, matched2)
    assert health.materialize(state) == health.run(a1_dup + a2, lambda f: False, matched2)
    assert any(i["check"] == "duplicate_album" for i in health.materialize(state)["issues"])

    # Delete Alb1 -> duplicate issue must disappear cleanly.
    health.update_folders(state, {"Artist/Alb1"}, [], lambda f: False, matched)
    assert health.materialize(state) == health.run(a2, lambda f: False, matched)
    assert not any(i["check"] == "duplicate_album" for i in health.materialize(state)["issues"])


def test_mb_read_cache_avoids_rereads_across_search_preview_and_apply(album_dir, tmp_path, monkeypatch):  # noqa: F811
    from codetta.core.engine import MetadataEngine

    _app, c = make_client(album_dir, tmp_path)
    reads = []
    orig = MetadataEngine.load_metadata

    def spy(self, path):
        reads.append(str(path))
        return orig(self, path)

    monkeypatch.setattr(MetadataEngine, "load_metadata", spy)
    try:
        # 1. Search reads the 3 album files once.
        r1 = c.post("/api/musicbrainz/search", json={"folder": FOLDER})
        assert r1.status_code == 200
        assert len(reads) == 3

        # 2. Preview #1 and Preview #2 reuse the stat-validated mb_read cache (0 extra disk reads).
        r2 = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": REL, "cover": "none"})
        r3 = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": REL, "cover": "none", "mode": "fill"})
        assert r2.status_code == 200 and r3.status_code == 200
        assert len(reads) == 3

        # 3. Apply writes the 3 files (its own proposal hits the cache; update_tags + index re-read the written files).
        r4 = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL, "cover": "none"})
        assert r4.status_code == 200 and r4.json()["failed"] == 0
        # Wait briefly for any background index dirty-flush to settle, then clear counter.
        c.get("/api/library-health")
        reads.clear()

        # 4. Subsequent preview after writing re-reads the updated files once (cache was evicted + mtime changed),
        #    and a follow-up preview hits the newly populated cache (0 extra reads).
        r5 = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": REL, "cover": "none"})
        assert r5.status_code == 200
        assert len(reads) == 3
        r6 = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": REL, "cover": "none", "mode": "fill"})
        assert r6.status_code == 200
        assert len(reads) == 3
    finally:
        c.__exit__(None, None, None)


def test_automatch_skips_pause_on_already_matched_albums(tmp_path):
    import shutil
    from codetta.core.engine import MetadataEngine
    from tests.conftest import FIXTURES_DIR

    music = tmp_path / "music"
    engine = MetadataEngine()
    for i in range(5):
        d = music / f"Artist {i}" / f"Album {i}"
        d.mkdir(parents=True)
        f = d / "01.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", f)
        engine.update_tags(f, {
            "title": "T1", "artist": f"Artist {i}", "album": f"Album {i}",
            "albumartist": f"Artist {i}", "tracknumber": "1", "musicbrainz_albumid": REL,
        })

    # Large care_pause_seconds=5.0 would take >25s if already-matched albums paused!
    app = create_app(
        Settings(music_dir=music, config_dir=tmp_path / "config", care_pause_seconds=5.0),
        fetch_mb=FakeMB(), fetch_art=lambda url: None,
    )
    c = TestClient(app)
    c.__enter__()
    try:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        end = time.time() + 10
        while c.get("/api/library-health/summary").json()["indexing"]:
            assert time.time() < end
            time.sleep(0.05)

        t0 = time.monotonic()
        c.put("/api/library-care", json={"mode": "tags"})
        deadline = time.time() + 4.0
        while True:
            d = c.get("/api/library-care").json()
            if not d["running"] and d["done"] >= d["total"]:
                break
            assert time.time() < deadline, d
            time.sleep(0.05)
        elapsed = time.monotonic() - t0
        assert d["counts"]["skipped"] == 5
        assert elapsed < 3.5, f"Expected fast skip without 5s pauses, took {elapsed:.2f}s"
    finally:
        c.__exit__(None, None, None)
