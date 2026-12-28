"""Exact album matching (#1 + #2): barcode/catno/ISRC/disc/year signals, release-group edition
drill-down, and duration-verified multi-candidate selection in Inbox and Auto-match."""

from __future__ import annotations

import shutil
import time
import urllib.parse

from fastapi.testclient import TestClient

from codetta.core.engine import MetadataEngine
from codetta.core.musicbrainz import (
    FileInfo,
    barcodes_match,
    normalize_barcode,
    normalize_catno,
    normalize_isrc,
    pair_files,
    pairing_fit,
    release_tracks,
    score_candidate,
    summarize,
)
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR
from tests.test_musicbrainz import ALBUM, OTHER, PASSWORD, REL, release, summary_source, track


def test_identifier_normalization_and_matching():
    assert normalize_barcode("0-7599-27270-2-0") == "075992727020"
    assert normalize_barcode("123") == ""
    assert barcodes_match("075992727020", "0075992727020")  # UPC-12 vs EAN-13 leading zero
    assert barcodes_match("0123456789012", "123456789012")
    assert not barcodes_match("0123456789012", "9999999999999")

    assert normalize_catno("CDP 7 46001 2") == "cdp7460012"
    assert normalize_catno("[none]") == ""
    assert normalize_catno("ab") == ""

    assert normalize_isrc("gb-aaa-24-00001") == "GBAAA2400001"
    assert normalize_isrc("not-an-isrc") == ""


def test_isrc_pairs_tracks_with_high_confidence_even_when_unnumbered_or_renamed():
    rel = release(tracks=[
        track(1, "Opening", ms=180_000, isrcs=["GBAAA2400001"]),
        track(2, "Middle", ms=210_000, isrcs=["GBAAA2400002"]),
        track(3, "Closing", ms=240_000, isrcs=["GBAAA2400003"]),
    ])
    tracks = release_tracks(rel)
    # Scrambled order, wrong track numbers, blank titles — ISRCs still lock every file in cleanly!
    files = [
        FileInfo(path="a.flac", title="", tracknumber=9, duration=240.2, isrcs=("GB-AAA-24-00003",)),
        FileInfo(path="b.flac", title="", tracknumber=None, duration=179.8, isrcs=("GBAAA2400001",)),
        FileInfo(path="c.flac", title="Wrong Title", tracknumber=1, duration=210.5, isrcs=("GBAAA2400002",)),
    ]
    pairs = pair_files(files, tracks)
    assert pairs["a.flac"].track.title == "Closing" and pairs["a.flac"].confidence == "high"
    assert pairs["b.flac"].track.title == "Opening" and pairs["b.flac"].confidence == "high"
    assert pairs["c.flac"].track.title == "Middle" and pairs["c.flac"].confidence == "high"
    fit, max_diff = pairing_fit(files, pairs)
    assert fit >= 0.85 and max_diff <= 1.0


def test_score_candidate_uses_barcode_catno_disc_count_and_year():
    one_disc = summarize(release(
        mbid=REL, date="2015-01-01", barcode="111111111111",
        discs=[{"position": 1, "format": "Digital Media", "track-count": 4, "tracks": [track(i, f"T{i}") for i in range(1, 5)]}],
    ))
    two_disc = summarize(release(
        mbid=OTHER, date="2024-03-01", barcode="075992727020",
        discs=[
            {"position": 1, "format": "CD", "track-count": 2, "tracks": [track(1, "T1"), track(2, "T2")]},
            {"position": 2, "format": "CD", "track-count": 2, "tracks": [track(1, "T3"), track(2, "T4")]},
        ],
    ))
    files = [
        FileInfo(path="1-01.flac", discnumber=1, tracknumber=1, barcode="0075992727020", year="2024"),
        FileInfo(path="1-02.flac", discnumber=1, tracknumber=2, barcode="0075992727020", year="2024"),
        FileInfo(path="2-01.flac", discnumber=2, tracknumber=1, barcode="0075992727020", year="2024"),
        FileInfo(path="2-02.flac", discnumber=2, tracknumber=2, barcode="0075992727020", year="2024"),
    ]
    assert score_candidate(two_disc, files, "Fixture Album", "Coda Tester") > score_candidate(one_disc, files, "Fixture Album", "Coda Tester")

    # Catalog number tie-break without barcode
    cat_hit = summarize(release(mbid=REL, barcode="", tracks=[track(1, "T1")],
                                **{"label-info": [{"catalog-number": "MFSL-042", "label": {"name": "MoFi"}}]}))
    cat_miss = summarize(release(mbid=OTHER, barcode="", tracks=[track(1, "T1")],
                                 **{"label-info": [{"catalog-number": "STD-001", "label": {"name": "Std"}}]}))
    cat_files = [FileInfo(path="01.flac", catalognumber="MFSL 042")]
    assert score_candidate(cat_hit, cat_files, "Fixture Album", "Coda Tester") > score_candidate(cat_miss, cat_files, "Fixture Album", "Coda Tester")


def test_search_uses_exact_barcode_lookup_and_skips_redundant_text_search(tmp_path):
    music = tmp_path / "music"
    album = music / "Coda Tester" / "Fixture Album"
    album.mkdir(parents=True)
    engine = MetadataEngine()
    for n, title in enumerate(("Opening", "Middle", "Closing"), 1):
        f = album / f"0{n}.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", f)
        engine.update_tags(f, {"title": title, "artist": "Coda Tester", "albumartist": "Coda Tester",
                               "album": "Fixture Album", "tracknumber": f"{n}/3", "barcode": "0123456789012"})

    urls: list[str] = []

    def fake_mb(url):
        urls.append(url)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        if urllib.parse.urlparse(url).path.endswith("/release") and "barcode:" in (q.get("query") or [""])[0]:
            return {"releases": [{**summary_source(ALBUM), "score": 100}]}
        return ALBUM if url.endswith(REL) or f"/{REL}?" in url else None

    app = create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False),
                     fetch_mb=fake_mb, fetch_art=lambda url: None)
    with TestClient(app) as c:
        c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        res = c.post("/api/musicbrainz/search", json={"folder": "Coda Tester/Fixture Album"}).json()
        assert [x["id"] for x in res["candidates"]] == [REL]
        assert res["candidates"][0]["score"] == 100
        # Only the barcode query ran (no redundant text search needed once exact pressing matched!)
        assert len(urls) == 1 and "barcode%3A0123456789012" in urls[0]


def test_search_drills_into_release_group_for_exact_track_count_and_edition_prefs(tmp_path):
    """When Lucene's top 10 returns a 3-track US CD, but the user has a 4-track JP Vinyl edition
    in the same release group, mb_search drills into releases_in_group() and ranks it first."""
    music = tmp_path / "music"
    album = music / "Coda Tester" / "Fixture Album"
    album.mkdir(parents=True)
    engine = MetadataEngine()
    for n, title in enumerate(("Opening", "Middle", "Closing", "Bonus Track"), 1):
        f = album / f"0{n}.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", f)
        engine.update_tags(f, {"title": title, "artist": "Coda Tester", "albumartist": "Coda Tester",
                               "album": "Fixture Album", "tracknumber": f"{n}/4"})

    jp_vinyl = release(
        mbid=OTHER, country="JP", date="2024-04-01",
        discs=[{"position": 1, "format": "12\" Vinyl", "track-count": 4,
                "tracks": [track(1, "Opening"), track(2, "Middle"), track(3, "Closing"), track(4, "Bonus Track")]}],
    )
    rg_id = ALBUM["release-group"]["id"]
    urls: list[str] = []

    def fake_mb(url):
        urls.append(url)
        parsed = urllib.parse.urlparse(url)
        q = urllib.parse.parse_qs(parsed.query)
        if parsed.path.endswith("/release"):
            if q.get("release-group") == [rg_id]:
                return {"releases": [summary_source(ALBUM), summary_source(jp_vinyl)]}
            # Initial Lucene search only returns the 3-track GB CD edition.
            return {"releases": [{**summary_source(ALBUM), "score": 100}]}
        return {REL: ALBUM, OTHER: jp_vinyl}.get(parsed.path.rsplit("/", 1)[-1])

    app = create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False),
                     fetch_mb=fake_mb, fetch_art=lambda url: None)
    with TestClient(app) as c:
        c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        c.put("/api/editions", json={"format": "vinyl", "country": "JP"})
        res = c.post("/api/musicbrainz/search", json={"folder": "Coda Tester/Fixture Album"}).json()
        assert res["candidates"][0]["id"] == OTHER
        assert any(f"release-group={rg_id}" in u for u in urls)


def test_inbox_checks_runner_up_pressing_when_top_candidate_durations_mismatch(tmp_path):
    """If cands[0] is a different pressing whose track length differs by >10 s (dropping confidence
    to 'check'), Inbox automatically checks cands[1] and picks the exact pressing that matches."""
    music = tmp_path / "music"
    inbox_dir = music / "Downloads" / "Fixture Album"
    inbox_dir.mkdir(parents=True)
    engine = MetadataEngine()
    for n, title in enumerate(("Opening", "Middle", "Closing"), 1):
        f = inbox_dir / f"0{n}.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", f)
        engine.update_tags(f, {"title": title, "artist": "Coda Tester", "albumartist": "Coda Tester",
                               "album": "Fixture Album", "tracknumber": f"{n}/3"})

    # sample.flac is ~1 second long; pressing_wrong has track 2 at 45 s (off by ~44 s -> 'check'),
    # while pressing_exact matches ~1 s on every track ('high').
    pressing_wrong = release(mbid=REL, date="2024-01-01", tracks=[
        track(1, "Opening", ms=1000),
        track(2, "Middle", ms=45_000),
        track(3, "Closing", ms=1000),
    ])
    pressing_exact = release(mbid=OTHER, date="2024-02-01", tracks=[
        track(1, "Opening", ms=1000),
        track(2, "Middle", ms=1000),
        track(3, "Closing", ms=1000),
    ])

    def fake_mb(url):
        parsed = urllib.parse.urlparse(url)
        if parsed.path.endswith("/release"):
            return {"releases": [
                {**summary_source(pressing_wrong), "score": 100},
                {**summary_source(pressing_exact), "score": 100},
            ]}
        return {REL: pressing_wrong, OTHER: pressing_exact}.get(parsed.path.rsplit("/", 1)[-1])

    app = create_app(Settings(music_dir=music, config_dir=tmp_path / "config", inbox_settle_seconds=0, auth=False),
                     fetch_mb=fake_mb, fetch_art=lambda url: None)
    with TestClient(app) as c:
        c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        c.put("/api/inbox/settings", json={"folder": "Downloads", "organize": False})
        for _ in range(200):
            groups = c.get("/api/inbox").json()["groups"]
            if groups and groups[0]["status"] not in ("waiting", "matching"):
                break
            time.sleep(0.05)
        assert groups and groups[0]["status"] == "ready"
        assert groups[0]["release"]["id"] == OTHER


def test_inbox_matches_album_tagged_with_barcode_only(tmp_path):
    """Files with a barcode tag (even if album/artist tags are blank) still match in Inbox."""
    music = tmp_path / "music"
    inbox_dir = music / "Downloads" / "Rip01"
    inbox_dir.mkdir(parents=True)
    engine = MetadataEngine()
    for n, title in enumerate(("Opening", "Middle", "Closing"), 1):
        f = inbox_dir / f"0{n}.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", f)
        engine.update_tags(f, {"title": title, "artist": None, "albumartist": None, "album": None,
                               "tracknumber": f"{n}/3", "barcode": "0123456789012"})

    def fake_mb(url):
        parsed = urllib.parse.urlparse(url)
        q = urllib.parse.parse_qs(parsed.query)
        if parsed.path.endswith("/release") and "barcode:" in (q.get("query") or [""])[0]:
            return {"releases": [{**summary_source(ALBUM), "score": 100}]}
        return ALBUM if parsed.path.endswith(f"/{REL}") else None

    app = create_app(Settings(music_dir=music, config_dir=tmp_path / "config", inbox_settle_seconds=0, auth=False),
                     fetch_mb=fake_mb, fetch_art=lambda url: None)
    with TestClient(app) as c:
        c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        c.put("/api/inbox/settings", json={"folder": "Downloads", "organize": False})
        for _ in range(200):
            groups = c.get("/api/inbox").json()["groups"]
            if groups and groups[0]["status"] not in ("waiting", "matching"):
                break
            time.sleep(0.05)
        assert groups and groups[0]["release"]["id"] == REL


def test_exact_barcode_skips_drilldown_and_pick_best_match_reads_files_once(tmp_path, monkeypatch):
    """Efficiency guarantees:
    1. An exact barcode pressing skips both redundant text search AND releases_in_group() even when
       EditionPrefs prefers a different format/country (1 MusicBrainz request total).
    2. Evaluating runner-up pressings in Inbox reads audio files from disk only once across candidates."""
    music = tmp_path / "music"
    album = music / "Downloads" / "Fixture Album"
    album.mkdir(parents=True)
    engine = MetadataEngine()
    for n, title in enumerate(("Opening", "Middle", "Closing"), 1):
        f = album / f"0{n}.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", f)
        engine.update_tags(f, {"title": title, "artist": "Coda Tester", "albumartist": "Coda Tester",
                               "album": "Fixture Album", "tracknumber": f"{n}/3", "barcode": "0123456789012"})

    urls: list[str] = []

    def fake_mb(url):
        urls.append(url)
        parsed = urllib.parse.urlparse(url)
        q = urllib.parse.parse_qs(parsed.query)
        if parsed.path.endswith("/release") and "barcode:" in (q.get("query") or [""])[0]:
            return {"releases": [{**summary_source(ALBUM), "score": 100}]}
        return ALBUM if parsed.path.endswith(f"/{REL}") else None

    app = create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False),
                     fetch_mb=fake_mb, fetch_art=lambda url: None)
    with TestClient(app) as c:
        c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        # Even with vinyl/JP preferences, an exact GB CD barcode hit must not waste a drill-down call.
        c.put("/api/editions", json={"format": "vinyl", "country": "JP"})
        res = c.post("/api/musicbrainz/search", json={"folder": "Downloads/Fixture Album"}).json()
        assert [x["id"] for x in res["candidates"]] == [REL]
        assert len(urls) == 1

    # Verify pick_best_match reads each audio file only once across 2 candidate previews.
    pressing_wrong = release(mbid=REL, barcode="", tracks=[
        track(1, "Opening", ms=1000), track(2, "Middle", ms=45_000), track(3, "Closing", ms=1000),
    ])
    pressing_exact = release(mbid=OTHER, barcode="", tracks=[
        track(1, "Opening", ms=1000), track(2, "Middle", ms=1000), track(3, "Closing", ms=1000),
    ])
    for n in (1, 2, 3):
        engine.update_tags(album / f"0{n}.flac", {"barcode": None})

    def fake_mb_two(url):
        parsed = urllib.parse.urlparse(url)
        if parsed.path.endswith("/release"):
            return {"releases": [
                {**summary_source(pressing_wrong), "score": 100},
                {**summary_source(pressing_exact), "score": 100},
            ]}
        return {REL: pressing_wrong, OTHER: pressing_exact}.get(parsed.path.rsplit("/", 1)[-1])

    app2 = create_app(Settings(music_dir=music, config_dir=tmp_path / "config2", inbox_settle_seconds=0, auth=False),
                      fetch_mb=fake_mb_two, fetch_art=lambda url: None)
    load_calls = 0
    real_load = MetadataEngine.load_metadata

    def counted_load(self, path, *args, **kwargs):
        nonlocal load_calls
        load_calls += 1
        return real_load(self, path, *args, **kwargs)

    with TestClient(app2) as c:
        c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        # Let background library indexer settle before counting Inbox matching reads.
        for _ in range(100):
            if c.get("/api/yours").json().get("songs") == 3:
                break
            time.sleep(0.05)
        monkeypatch.setattr(MetadataEngine, "load_metadata", counted_load)
        c.put("/api/inbox/settings", json={"folder": "Downloads", "organize": False})
        for _ in range(200):
            groups = c.get("/api/inbox").json()["groups"]
            if groups and groups[0]["status"] not in ("waiting", "matching"):
                break
            time.sleep(0.05)
        assert groups and groups[0]["status"] == "ready" and groups[0]["release"]["id"] == OTHER
        # Inbox tags + mb_search + 2 candidate previews = 3 files read ONCE (not 12 times!).
        assert load_calls == 3

