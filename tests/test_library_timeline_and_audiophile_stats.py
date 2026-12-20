"""Tests for the Roon-style Library Timeline & Audiophile Health Dashboard."""
from __future__ import annotations

import shutil
import time
from types import SimpleNamespace

from starlette.testclient import TestClient

from codetta.core.engine import MetadataEngine
from codetta.web.app import Settings, create_app
from codetta.web.routes.stats import library_profile
from tests.conftest import FIXTURES_DIR


def _fake_song(path, *, fmt="flac", bits=16, rate=44100, bitrate=900_000, size=20_000_000,
               duration=200.0, art=True, tags=None, year=None, album_id="a1", codec=""):
    return SimpleNamespace(
        path=path,
        album_id=album_id,
        year=year,
        track={
            "format": fmt,
            "codec": codec,
            "bits": bits,
            "sample_rate": rate,
            "bitrate": bitrate,
            "size": size,
            "duration": duration,
            "art": {"hash": "abc"} if art else None,
            "tags": tags or {},
        },
    )


def test_library_profile_audiophile_tiers_curation_and_timeline():
    s1 = _fake_song(
        "A/HiRes/01.flac", fmt="flac", bits=24, rate=96000, year=1994, album_id="a1",
        tags={"lyrics": ["La la"], "replaygain_track_gain": ["-6.2 dB"], "musicbrainz_albumid": ["mb-1"]},
    )
    s2 = _fake_song(
        "A/CD/01.flac", fmt="flac", bits=16, rate=44100, year=1999, album_id="a2",
        art=False, tags={},
    )
    s3 = _fake_song(
        "B/MP3/01.mp3", fmt="mp3", bits=None, rate=44100, bitrate=320_000, year=2023, album_id="a3",
        tags={"replaygain_album_gain": ["-5.0 dB"]},
    )
    cat = SimpleNamespace(
        songs={"s1": s1, "s2": s2, "s3": s3},
        albums={
            "a1": SimpleNamespace(id="a1", year=1994),
            "a2": SimpleNamespace(id="a2", year=1999),
            "a3": SimpleNamespace(id="a3", year=2023),
            "a4": SimpleNamespace(id="a4", year=None),
        },
        artists={"ar1": object(), "ar2": object()},
    )

    prof = library_profile(cat)
    assert prof["totals"]["songs"] == 3
    assert prof["totals"]["albums"] == 4
    assert prof["totals"]["artists"] == 2
    assert prof["tiers"] == {"hires": 1, "lossless": 1, "lossy": 1, "unknown": 0}
    assert prof["curation"] == {
        "hires": 1,
        "missing_lyrics": 2,
        "missing_replaygain": 1,
        "missing_art": 1,
        "unmatched": 2,
    }
    fmts = {f["name"]: f for f in prof["formats"]}
    assert fmts["FLAC"]["count"] == 2 and fmts["FLAC"]["tier"] == "hires" and fmts["FLAC"]["query"] == "format:flac"
    assert fmts["MP3"]["count"] == 1 and fmts["MP3"]["tier"] == "lossy" and fmts["MP3"]["query"] == "format:mp3"

    tl = prof["timeline"]
    assert [y["year"] for y in tl["years"]] == [1994, 1999, 2023]
    assert tl["decades"] == [
        {"decade": 1990, "label": "1990s", "albums": 2, "songs": 2},
        {"decade": 2020, "label": "2020s", "albums": 1, "songs": 1},
    ]
    assert tl["undated_albums"] == 1


def test_stats_library_profile_and_yours_era_endpoints(tmp_path):
    music, config = tmp_path / "music", tmp_path / "config"
    engine = MetadataEngine()
    albums = [
        ("Artist A", "Album 94", "1994", "sample.flac"),
        ("Artist B", "Album 98", "1998", "sample.flac"),
        ("Artist C", "Album 23", "2023", "sample.mp3"),
    ]
    for artist, album, year, fixture in albums:
        d = music / artist / album
        d.mkdir(parents=True)
        dst = d / f"01{FIXTURES_DIR.joinpath(fixture).suffix}"
        shutil.copy2(FIXTURES_DIR / fixture, dst)
        engine.update_tags(dst, {
            "title": f"{album} Song",
            "artist": artist,
            "albumartist": artist,
            "album": album,
            "date": year,
            "tracknumber": "1/1",
        })

    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        for _ in range(200):
            if c.get("/api/yours").json().get("songs") == 3:
                break
            time.sleep(0.05)

        st = c.get("/api/stats", params={"period": "all"}).json()
        lib = st["library"]
        assert lib["totals"]["songs"] == 3
        assert lib["totals"]["albums"] == 3
        assert lib["tiers"]["lossless"] + lib["tiers"]["hires"] == 2
        assert lib["tiers"]["lossy"] == 1
        assert [d["label"] for d in lib["timeline"]["decades"]] == ["1990s", "2020s"]

        dec = c.get("/api/yours", params={"view": "era", "era": "1990s"})
        assert dec.status_code == 200
        dec_body = dec.json()
        assert dec_body["name"] == "1990s"
        assert len(dec_body["albums"]) == 2
        assert len(dec_body["tracks"]) == 2

        yr = c.get("/api/yours", params={"view": "era", "era": "2023"})
        assert yr.status_code == 200
        yr_body = yr.json()
        assert yr_body["name"] == "2023"
        assert [a["name"] for a in yr_body["albums"]] == ["Album 23"]
        assert len(yr_body["tracks"]) == 1

        assert c.get("/api/yours", params={"view": "era", "era": "1970s"}).status_code == 404
        assert c.get("/api/yours", params={"view": "era", "era": "bogus"}).status_code == 404
