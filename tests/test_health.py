"""Library health: the checks (on made-up albums) and the API (fix, ignore, switch off, undo)."""

import shutil
import time

import pytest
from fastapi.testclient import TestClient

from codetta.core.engine import MetadataEngine
from codetta.core.health import HealthStore, run
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR


def tr(path, art=None, error=None, fmt="flac", bitrate=900_000, duration=200.0, **tags):
    return (path, {"tags": {k: [v] for k, v in tags.items()}, "art": art, "error": error, "format": fmt,
                   "bitrate": bitrate, "duration": duration})


COVER = {"hash": "x", "width": 1200, "height": 1200}


def album(folder, n=4, **common):
    return [tr(f"{folder}/{i:02} T{i}.flac", art=COVER, title=f"T{i}", artist="A", album="Alb",
               tracknumber=str(i), **common) for i in range(1, n + 1)]


def checks(tracks, images=()):
    return {(i["check"], i["folder"]): i for i in run(tracks, lambda f: f in images)["issues"]}


def test_a_tidy_album_has_no_issues():
    assert checks(album("A/Alb", albumartist="A", date="2020")) == {}


def test_split_album_name_offers_the_most_common_spelling():
    t = album("A/Alb", albumartist="A")
    t[3][1]["tags"]["album"] = ["alb (Deluxe)"]
    i = checks(t)[("split_album", "A/Alb")]
    assert i["fix"]["label"] == "Use “Alb”" and list(i["fix"]["per_file"]) == ["A/Alb/04 T4.flac"]
    # Case and punctuation alone aren't a split.
    t[3][1]["tags"]["album"] = ["ALB!"]
    assert ("split_album", "A/Alb") not in checks(t)


def test_features_without_album_artist_use_the_main_artist():
    t = album("K/Sweet")
    t[1][1]["tags"]["artist"] = ["A feat. Zayn"]
    t[2][1]["tags"]["artist"] = ["A & B"]
    i = checks(t)[("no_albumartist", "K/Sweet")]
    assert i["fix"]["per_file"]["K/Sweet/01 T1.flac"] == {"albumartist": "A"}


def test_real_compilation_gets_various_artists():
    t = album("Comp")
    for k, (_, tt) in enumerate(t):
        tt["tags"]["artist"] = [f"Artist {k}"]
    fix = checks(t)[("no_albumartist", "Comp")]["fix"]
    assert fix["per_file"]["Comp/01 T1.flac"] == {"albumartist": "Various Artists", "compilation": "1"}


def test_missing_tracks_but_not_continued_numbering_on_disc_two():
    t = album("A/Alb", n=5)
    del t[2]  # track 3
    assert checks(t)[("track_gaps", "A/Alb")]["detail"] == ["Track 3"]
    # Disc 2 carries on from 17: not "tracks 1-16 missing".
    two = [tr(f"D/{i:02}.flac", art=COVER, title=f"T{i}", artist="A", album="Alb", tracknumber=f"{i}/32",
              discnumber="1" if i <= 16 else "2") for i in range(1, 33)]
    assert ("track_gaps", "D") not in checks(two)
    # A total that can't be right (30 for 10 tracks) isn't trusted; a plausible one is.
    assert ("track_gaps", "E") not in checks([tr(f"E/{i}.flac", art=COVER, title=f"T{i}", artist="A", album="Alb",
                                                  tracknumber=f"{i}/30") for i in range(1, 11)])
    near = checks([tr(f"F/{i}.flac", art=COVER, title=f"T{i}", artist="A", album="Alb", tracknumber=f"{i}/12")
                   for i in range(1, 11)])
    assert near[("track_gaps", "F")]["detail"] == ["Track 11", "Track 12"]


def test_covers():
    no_art = [(p, {**t, "art": None}) for p, t in album("A/Alb")]
    assert ("no_cover", "A/Alb") in checks(no_art)
    assert ("no_cover", "A/Alb") not in checks(no_art, images={"A/Alb"})  # cover.jpg next to it
    small = [(p, {**t, "art": {"hash": "x", "width": 300, "height": 300}}) for p, t in album("A/Alb")]
    assert checks(small)[("small_cover", "A/Alb")]["message"] == "Cover is only 300 px"


def test_missing_track_numbers_fixed_from_file_names():
    t = [tr(f"S/{i}. 800pts - song{i}.m4a", art=COVER, title=f"song{i}", artist="A", album="S") for i in (1, 2, 3)]
    fix = checks(t)[("missing_tags", "S")]["fix"]
    assert fix["per_file"]["S/2. 800pts - song2.m4a"] == {"tracknumber": "2"}


def test_duplicate_songs_need_the_same_length():
    t = album("A/Alb", n=3)
    t.append(tr("A/Alb/01 T1.mp3", art=COVER, fmt="mp3", bitrate=320_000, duration=201.0, title="T1", artist="A",
                album="Alb", tracknumber="1"))
    found = checks(t)
    assert ("duplicate_track", "A/Alb") in found and ("mixed_quality", "A/Alb") in found
    remixes = [tr(f"R/{i}.flac", art=COVER, title="Deuces Remix", artist="A", album="R", tracknumber=str(i),
                  duration=200.0 + 20 * i) for i in (1, 2, 3)]
    assert ("duplicate_track", "R") not in checks(remixes)


def with_md5(track, md5):
    path, d = track
    return path, {**d, "audio_md5": md5}


def test_identical_audio_is_flagged_even_under_different_titles():
    # 400 Degreez: tracks 11 and 18 tagged as two different remixes, but the same audio twice.
    t = album("J/400", n=4)
    t[1] = with_md5(t[1], "a" * 32)
    t[3] = with_md5(t[3], "a" * 32)
    issue = checks(t)[("duplicate_track", "J/400")]
    assert issue["message"] == "2 files with identical audio"
    assert "identical audio" in issue["detail"][0] and "02 T2.flac" in issue["detail"][0]


def test_same_title_with_different_audio_is_two_versions():
    t = [with_md5(tr(f"V/{i}.flac", art=COVER, title="Ha (remix)", artist="Juvenile", album="V", tracknumber=str(i)),
                  str(i) * 32) for i in (1, 2)]
    assert ("duplicate_track", "V") not in checks(t)


def test_same_title_and_length_credited_to_different_artists_is_two_versions():
    t = [tr(f"G/{i}.mp3", art=COVER, fmt="mp3", bitrate=320_000, title="Ha (remix)", album="G", tracknumber=str(i),
            artist=a) for i, a in ((1, "Juvenile feat. Hot Boy$"), (2, "Juvenile feat. JAY-Z"))]
    assert ("duplicate_track", "G") not in checks(t)


def test_an_mp3_next_to_its_flac_is_still_flagged():
    t = album("M/Alb", n=3)
    t[0] = with_md5(t[0], "b" * 32)  # the FLAC has a checksum, the MP3 can't
    t.append(tr("M/Alb/01 T1.mp3", art=COVER, fmt="mp3", bitrate=320_000, title="T1", artist="Someone else",
                album="Alb", tracknumber="1"))
    assert checks(t)[("duplicate_track", "M/Alb")]["message"] == "1 song twice"


def test_the_flac_audio_checksum_is_read(tmp_path):
    f = tmp_path / "a.flac"
    shutil.copy(FIXTURES_DIR / "sample.flac", f)
    md5 = MetadataEngine().load_metadata(f).audio_md5
    assert md5 is None or len(md5) == 32
    g = tmp_path / "b.flac"
    shutil.copy(f, g)
    assert MetadataEngine().load_metadata(g).audio_md5 == md5


def test_disc_folders_join_and_number_themselves():
    t = album("A/Alb/CD1", n=2) + album("A/Alb/CD2", n=2)
    for p, tt in t:
        tt["tags"]["discnumber"] = ["1"] if "CD1" in p else []
    i = checks(t)[("disc_numbers", "A/Alb")]
    assert i["fix"]["per_file"] == {"A/Alb/CD2/01 T1.flac": {"discnumber": "2"}, "A/Alb/CD2/02 T2.flac": {"discnumber": "2"}}


def test_duplicate_albums_and_unreadable_files_and_skips():
    t = album("A/Alb", albumartist="A") + album("Old/Alb copy", albumartist="A")
    t.append(tr("A/Alb/broken.flac", error="Not a FLAC file"))
    found = checks(t)
    assert found[("duplicate_album", "A/Alb")]["folders"] == ["A/Alb", "Old/Alb copy"]
    assert found[("unreadable", "A/Alb")]["detail"] == ["broken.flac"]
    assert run(t, lambda f: False, skip=["Old"])["albums"] == 1  # the inbox folder isn't checked


def test_health_store_roundtrip(tmp_path):
    s = HealthStore(tmp_path / "health.json")
    s.disabled, s.ignored = {"small_cover", "nonsense"}, {"abc"}
    s.save()
    again = HealthStore(tmp_path / "health.json")
    assert again.disabled == {"small_cover"} and again.ignored == {"abc"}


# --- Through the API -------------------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path):
    music = tmp_path / "music"
    folder = music / "Kehlani" / "Sweet"
    folder.mkdir(parents=True)
    engine = MetadataEngine()
    for i in (1, 2, 3):
        shutil.copy2(FIXTURES_DIR / "sample.flac", folder / f"0{i} Song.flac")
        engine.update_tags(folder / f"0{i} Song.flac", {"title": f"Song {i}", "artist": "Kehlani" if i != 2 else "Kehlani feat. Zayn",
                                                       "album": "Sweet", "tracknumber": str(i), "albumartist": None})
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        end = time.time() + 10
        while c.get("/api/library-health/summary").json()["indexing"]:
            assert time.time() < end
            time.sleep(0.05)
        yield c, music


def issues(c):
    return {i["check"]: i for i in c.get("/api/library-health").json()["issues"]}


def test_api_fix_ignore_and_switch_off(client):
    c, music = client
    data = c.get("/api/library-health").json()
    i = {x["check"]: x for x in data["issues"]}["no_albumartist"]
    assert "paths" not in i and set(i["fix"]) == {"label", "summary", "kind"}  # file lists stay on the server
    assert c.get("/api/library-health/summary").json()["count"] == data["count"]
    res = c.post("/api/library-health/fix", json={"id": i["id"]}).json()
    assert res["fixed"] == 3 and "no_albumartist" not in {x["check"] for x in res["health"]["issues"]}
    tags = c.get("/api/track", params={"path": "Kehlani/Sweet/02 Song.flac"}).json()["tags"]
    assert tags["albumartist"] == ["Kehlani"]
    entry = c.get("/api/activity").json()[0]
    assert entry["message"].startswith("Library health:") and entry["can_undo"]
    # One undo puts all three back.
    assert c.post(f"/api/activity/{entry['id']}/undo").json()["undone"] == 3
    assert "albumartist" not in c.get("/api/track", params={"path": "Kehlani/Sweet/02 Song.flac"}).json()["tags"]
    # Ignore, and switch a check off.
    cover = issues(c)["no_cover"]
    after = c.post("/api/library-health/ignore", json={"id": cover["id"]}).json()
    assert "no_cover" not in {x["check"] for x in after["issues"]} and after["ignored"][0]["id"] == cover["id"]
    off = c.put("/api/library-health/settings", json={"disabled": ["no_albumartist"]}).json()
    assert not any(x["check"] == "no_albumartist" for x in off["issues"])
    assert not next(x for x in off["checks"] if x["id"] == "no_albumartist")["enabled"]
    assert c.post("/api/library-health/fix", json={"id": "nope"}).status_code == 422  # not an issue id at all
    assert c.post("/api/library-health/fix", json={"id": "0123456789ab"}).status_code == 404


def test_health_needs_sign_in(tmp_path):
    with TestClient(create_app(Settings(music_dir=tmp_path, config_dir=tmp_path / "cfg"))) as c:
        assert c.get("/api/library-health").status_code == 401
        assert c.get("/api/health").json() == {"ok": True}  # the public "am I up" check is untouched
        assert c.post("/api/library-health/fix", json={"id": "x"}).status_code == 401


def test_library_health_can_be_switched_off(client, monkeypatch):
    c, _ = client
    assert c.get("/api/library-health").json()["enabled"] is True
    issue = issues(c)["no_albumartist"]
    off = c.put("/api/library-health/settings", json={"enabled": False}).json()
    assert off["enabled"] is False and off["issues"] == [] and off["count"] == 0
    assert c.get("/api/library-health/summary").json() == {"enabled": False, "count": 0, "indexing": False}
    assert c.post("/api/library-health/fix", json={"id": issue["id"]}).status_code == 409
    # Off means nothing is checked at all.
    monkeypatch.setattr(c.app.state.index, "all_tracks", lambda: (_ for _ in ()).throw(AssertionError("checked while off")))
    c.get("/api/library-health"); c.get("/api/library-health/summary")
    monkeypatch.undo()
    # Switching checks off and on keeps the master switch, and vice versa.
    c.put("/api/library-health/settings", json={"disabled": ["small_cover"]})
    on = c.put("/api/library-health/settings", json={"enabled": True}).json()
    assert on["enabled"] and not next(x for x in on["checks"] if x["id"] == "small_cover")["enabled"]


def test_ignore_all_takes_a_whole_list_off(client):
    c, _ = client
    data = c.get("/api/library-health").json()
    assert data["count"] > 1
    kind = data["issues"][0]["category"]
    n_kind = next(x["count"] for x in data["categories"] if x["id"] == kind)
    after = c.post("/api/library-health/ignore-all", json={"category": kind}).json()
    assert after["count"] == data["count"] - n_kind and after["ignored_total"] == n_kind  # just that kind
    after = c.post("/api/library-health/ignore-all", json={"category": "all"}).json()
    assert after["count"] == 0 and after["ignored_total"] == data["count"]
    one = after["ignored"][0]["id"]
    assert c.post("/api/library-health/ignore", json={"id": one, "ignore": False}).json()["count"] == 1  # show one again


# --- Keep the best copy -----------------------------------------------------------------------------------


def test_the_best_copy_is_picked_and_the_choice_is_offered():
    t = album("A/Alb", n=3)
    t.append(tr("A/Alb/01 T1.mp3", art=COVER, fmt="mp3", bitrate=320_000, duration=201.0, title="T1", artist="A",
                album="Alb", tracknumber="1"))
    i = checks(t)[("duplicate_track", "A/Alb")]
    (group,) = i["choices"]
    assert [c["name"] for c in group] == ["01 T1.flac", "01 T1.mp3"] and group[0]["best"] and not group[1]["best"]
    assert group[1]["quality"].startswith("MP3")
    assert i["fix"]["kind"] == "keep" and i["fix"]["keep"] == ["A/Alb/01 T1.flac"]
    assert i["fix"]["summary"] == "Keep 1 song and move 1 other copy to Recently deleted"
    # A Hi-Res copy beats a CD-quality one.
    hi = album("H/Alb", n=2)
    hi.append((("H/Alb/01 T1 (24-96).flac"), {**hi[0][1], "bits": 24, "sample_rate": 96000}))
    hi[0] = with_md5(hi[0], "c" * 32)
    hi[2] = with_md5(hi[2], "c" * 32)
    assert checks(hi)[("duplicate_track", "H/Alb")]["fix"]["keep"] == ["H/Alb/01 T1 (24-96).flac"]


def test_the_fuller_album_folder_is_kept():
    t = album("A/Alb", albumartist="A") + album("Old/Alb copy", n=3, albumartist="A")
    i = checks(t)[("duplicate_album", "A/Alb")]
    assert i["fix"]["keep"] == ["A/Alb"] and i["choices"][0][0]["songs"] == 4
    lossless = album("B/Alb", albumartist="A")
    lossy = [tr(f"B/Alb mp3/{i:02}.mp3", art=COVER, fmt="mp3", bitrate=320_000, title=f"T{i}", artist="A", album="Alb",
                albumartist="A", tracknumber=str(i)) for i in range(1, 6)]
    assert checks(lossless + lossy)[("duplicate_album", "B/Alb")]["fix"]["keep"] == ["B/Alb"]  # sound before songs
    nested = album("C/Alb", albumartist="A") + album("C/Alb/Alb", albumartist="A")
    assert checks(nested)[("duplicate_album", "C/Alb")]["fix"] is None  # one inside the other: by hand


# --- For your music server and apps ------------------------------------------------------------------------


def test_various_artists_not_marked_as_a_compilation():
    t = album("VA/Hits", albumartist="Various Artists")
    t[0][1]["tags"]["compilation"] = ["1"]
    i = checks(t)[("compilation_flag", "VA/Hits")]
    assert i["message"] == "3 of 4 songs not marked as a compilation"
    assert i["fix"]["summary"] == "Mark 3 songs as part of a compilation"
    assert all(v == {"compilation": "1"} for v in i["fix"]["per_file"].values()) and len(i["fix"]["per_file"]) == 3
    assert ("compilation_flag", "A/Alb") not in checks(album("A/Alb", albumartist="A"))


def test_album_gain_that_differs():
    t = album("A/Alb", albumartist="A", replaygain_album_gain="-7.20 dB")
    t[1][1]["tags"]["replaygain_album_gain"] = ["-7.2"]  # the same, written another way
    assert ("album_gain", "A/Alb") not in checks(t)
    t[2][1]["tags"]["replaygain_album_gain"] = []
    assert checks(t)[("album_gain", "A/Alb")]["message"] == "1 of 4 songs without an album ReplayGain"
    assert ("album_gain", "B/Alb") not in checks(album("B/Alb", albumartist="A"))  # none at all is fine


def test_release_ids_that_split_an_album_in_navidrome():
    t = album("A/Alb", albumartist="A", musicbrainz_albumid="r1")
    assert ("split_release_id", "A/Alb") not in checks(t)
    t[3][1]["tags"]["musicbrainz_albumid"] = ["r2"]
    assert checks(t)[("split_release_id", "A/Alb")]["message"] == "Shows as 2 albums in Navidrome"
    t[3][1]["tags"]["musicbrainz_albumid"] = []
    assert checks(t)[("split_release_id", "A/Alb")]["detail"][-1] == "1 songs: no release ID"


@pytest.fixture
def dupes(tmp_path):
    music = tmp_path / "music"
    folder = music / "Kehlani" / "Sweet"
    folder.mkdir(parents=True)
    engine = MetadataEngine()
    for name, src in (("01 Song.flac", "sample.flac"), ("01 Song.mp3", "sample.mp3"), ("02 Other.ogg", "sample.ogg")):
        shutil.copy2(FIXTURES_DIR / src, folder / name)
        engine.update_tags(folder / name, {"title": "Other" if name.startswith("02") else "Song", "artist": "Kehlani",
                                           "albumartist": "Kehlani", "album": "Sweet", "tracknumber": name[1]})
    (folder / "01 Song.lrc").write_text("[00:01.00] la")
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        end = time.time() + 10
        while c.get("/api/library-health/summary").json()["indexing"]:
            assert time.time() < end
            time.sleep(0.05)
        yield c, folder


def test_keep_the_best_copy_through_the_api_and_undo_it(dupes):
    c, folder = dupes
    i = issues(c)["duplicate_track"]
    assert i["fix"]["kind"] == "keep" and [x["name"] for x in i["choices"][0]][0] == "01 Song.flac"
    assert c.post("/api/library-health/fix", json={"id": i["id"], "keep": ["../../etc/passwd"]}).status_code == 422
    both = [x["path"] for x in i["choices"][0]]
    assert c.post("/api/library-health/fix", json={"id": i["id"], "keep": both}).status_code == 422
    # Keep the MP3 instead of Codetta's pick.
    res = c.post("/api/library-health/fix", json={"id": i["id"], "keep": ["Kehlani/Sweet/01 Song.mp3"]}).json()
    assert res["fixed"] == 1 and not (folder / "01 Song.flac").exists() and (folder / "01 Song.mp3").exists()
    assert (folder / "01 Song.lrc").exists()  # the lyrics belong to the song, and the kept copy has its name
    entry = c.get("/api/activity").json()[0]
    assert entry["message"].startswith("Library health: Keep 1 song and move 1 other copy") and entry["can_undo"]
    c.post(f"/api/activity/{entry['id']}/undo")
    assert (folder / "01 Song.flac").exists()


def test_an_album_folder_with_other_music_inside_is_left_alone(dupes):
    c, folder = dupes
    copy = folder.parent / "Sweet copy"
    shutil.copytree(folder, copy)
    (copy / "01 Song.mp3").unlink()
    (copy / "Bonus").mkdir()
    shutil.copy2(FIXTURES_DIR / "sample.flac", copy / "Bonus" / "01 Extra.flac")
    MetadataEngine().update_tags(copy / "Bonus" / "01 Extra.flac", {"title": "Extra", "album": "Bonus", "artist": "X"})
    c.app.state.index.mark_dirty([f"Kehlani/Sweet copy/{n}" for n in ("01 Song.flac", "02 Other.ogg", "Bonus/01 Extra.flac")])
    end = time.time() + 10
    while "duplicate_album" not in issues(c):
        assert time.time() < end
        time.sleep(0.1)
    i = issues(c)["duplicate_album"]
    r = c.post("/api/library-health/fix", json={"id": i["id"], "keep": ["Kehlani/Sweet"]})
    assert r.status_code == 409 and "other music" in r.json()["detail"] and (copy / "Bonus" / "01 Extra.flac").exists()


def test_navidrome_checks_only_with_navidrome(dupes, monkeypatch):
    import codetta.core.mediaserver as ms
    c, _ = dupes
    assert "split_release_id" not in {x["id"] for x in c.get("/api/library-health").json()["checks"]}
    monkeypatch.setattr(ms.MediaServer, "active", property(lambda self: True))
    assert "split_release_id" in {x["id"] for x in c.get("/api/library-health").json()["checks"]}


def test_health_skips_folder_image_scan_when_embedded_art_is_sufficient():
    scanned = []

    def has_img(folder):
        scanned.append(folder)
        return False

    tracks = [
        tr("A/Good/01.flac", art=COVER, title="T1", artist="A", albumartist="A", album="Good", tracknumber="1"),
        tr("A/Small/01.flac", art={"hash": "s", "width": 300, "height": 300}, title="T1", artist="A", albumartist="A", album="Small", tracknumber="1"),
        tr("A/None/01.flac", art=None, title="T1", artist="A", albumartist="A", album="None", tracknumber="1"),
    ]
    run(tracks, has_folder_image=has_img)
    assert scanned == ["A/None", "A/Small"]


def test_duplicate_album_comparator_metadata():
    hi = []
    for i in range(1, 5):
        p, d = tr(f"HiRes/Alb/0{i}.flac", art={"hash": "h", "width": 1400, "height": 1400}, fmt="flac",
                  duration=210.4, title=f"T{i}", artist="A", albumartist="A",
                  album="Alb", tracknumber=str(i), date="1997", replaygain_album_gain="-7.4 dB",
                  musicbrainz_albumid="rel-1", genre="Rock")
        hi.append((p, {**d, "bits": 24, "sample_rate": 96000}))
    mp3 = [
        tr(f"Lossy/Alb/0{i}.mp3", art=None, fmt="mp3", bitrate=320_000, duration=200.0,
           title=f"T{i}", artist="A", albumartist="A", album="Alb", tracknumber=str(i), date="2005")
        for i in range(1, 4)
    ]
    data = run(hi + mp3, has_folder_image=lambda f: f == "Lossy/Alb")
    issue = next(i for i in data["issues"] if i["check"] == "duplicate_album")
    (choices,) = issue["choices"]
    best, other = choices
    assert best["path"] == "HiRes/Alb" and best["best"] is True
    assert best["tier"] == "hires" and "24-bit" in best["quality"] and "96 kHz" in best["quality"]
    assert best["mixed"] is False and best["songs"] == 4 and best["duration"] == 842
    assert best["year"] == "1997" and best["album_gain"] == "-7.4 dB" and best["gain_mixed"] is False
    assert best["matched"] is True and best["cover"] is True and best["cover_px"] == "1400×1400" and best["cover_dim"] == 1400
    assert best["ntags"] > other["ntags"]

    assert other["path"] == "Lossy/Alb" and other["best"] is False
    assert other["tier"] == "lossy" and other["songs"] == 3 and other["duration"] == 600
    assert other["year"] == "2005" and other["album_gain"] == "" and other["matched"] is False
    assert other["cover"] is True and other["cover_px"] == "" and other["cover_dim"] == 0


def test_unmatched_albums_endpoint_and_immediate_sync(tmp_path):
    music = tmp_path / "music"
    engine = MetadataEngine()
    for artist, alb, mbid in (("Alpha", "First", None), ("Beta", "Second", None), ("Gamma", "Matched", "rel-99")):
        folder = music / artist / alb
        folder.mkdir(parents=True)
        for i in (1, 2):
            p = folder / f"0{i} Song.flac"
            shutil.copy2(FIXTURES_DIR / "sample.flac", p)
            tags = {"title": f"Song {i}", "artist": artist, "albumartist": artist, "album": alb, "tracknumber": str(i)}
            if mbid:
                tags["musicbrainz_albumid"] = mbid
            engine.update_tags(p, tags)

    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        end = time.time() + 10
        while c.get("/api/library-health/summary").json()["indexing"]:
            assert time.time() < end
            time.sleep(0.05)

        res = c.get("/api/library-health/unmatched").json()
        assert res["total"] == 2
        assert [a["folder"] for a in res["albums"]] == ["Alpha/First", "Beta/Second"]
        assert res["albums"][0] == {"folder": "Alpha/First", "album": "First", "artist": "Alpha", "tracks": 2}

        # Pagination works cleanly.
        page = c.get("/api/library-health/unmatched", params={"offset": 1, "limit": 1}).json()
        assert page["total"] == 2 and [a["folder"] for a in page["albums"]] == ["Beta/Second"]

        # Once an album gets a MusicBrainz release ID, it drops out of the queue immediately.
        c.patch("/api/tracks", json={
            "paths": ["Alpha/First/01 Song.flac", "Alpha/First/02 Song.flac"],
            "changes": {"musicbrainz_albumid": "rel-1"},
        })
        after = c.get("/api/library-health/unmatched").json()
        assert after["total"] == 1 and [a["folder"] for a in after["albums"]] == ["Beta/Second"]

        # Disabled Library Health returns an empty queue without scanning.
        c.put("/api/library-health/settings", json={"enabled": False})
        assert c.get("/api/library-health/unmatched").json() == {"total": 0, "offset": 0, "albums": []}

