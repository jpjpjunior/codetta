"""Mixes: each one from made-up listening (core/mixes.py), then through Your music and music apps."""

from datetime import UTC, datetime

from codetta.core.mixes import DAY, FAMILIES, UPDATED, Length, Mark, Recipe, SongInfo, build, custom_mix, week_key

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC).timestamp()  # a Wednesday afternoon


def library(n_albums=12, per=8):
    songs = []
    for a in range(n_albums):
        genre = ["Hip hop", "Jazz", "Rock", "Soul"][a % 4]
        for t in range(per):
            songs.append(SongInfo(f"Artist {a % 6}/Album {a}/{t:02}.flac", f"Artist {a % 6}", f"r{a % 6}", f"a{a}",
                                  [genre], 1970 + 10 * (a % 5), added=NOW - (n_albums - a) * DAY))
    return songs


def ids(mixes):
    return [m.id for m in mixes]


def test_a_new_library_gets_only_what_it_can_honestly_make():
    mixes = build(library(), {}, [], NOW)
    # Nothing played yet: no time-of-day, On Repeat, Rediscover, Essentials or Forgotten Gems mixes.
    assert ids(mixes)[0] == "new"
    assert {"genre-1", "artist-1"} <= set(ids(mixes))
    assert not any(m.family == "decade" for m in mixes)  # decade mixes were dropped before release
    new = mixes[0]
    assert new.paths[0].startswith("Artist 5/Album 11/")  # the newest album first


def test_time_of_day_mixes_say_they_are_still_learning():
    songs = library()
    marks = {s.path: Mark(plays=10 - i % 10, last_played=NOW - DAY) for i, s in enumerate(songs[:40])}
    history = [(songs[i].path, NOW - DAY * (i % 20)) for i in range(40)]  # 40 plays: not enough yet
    mixes = {m.id: m for m in build(songs, marks, history, NOW)}
    assert {"morning", "afternoon", "evening", "night"} <= set(mixes)
    assert "Still learning" in mixes["morning"].description
    assert set(mixes["morning"].paths).isdisjoint(mixes["evening"].paths)  # four different slices


def test_each_time_of_day_mix_can_be_switched_off_on_its_own():
    songs = library()
    marks = {s.path: Mark(plays=5, last_played=NOW - DAY) for s in songs[:40]}
    got = set(ids(build(songs, marks, [], NOW, off={"night", "morning"})))
    assert {"afternoon", "evening"} <= got and not {"morning", "night"} & got
    # "time" (from before 0.19.0) still means all four
    assert not {"morning", "afternoon", "evening", "night"} & set(ids(build(songs, marks, [], NOW, off={"time"})))


def test_time_of_day_mixes_use_the_hour_in_your_timezone():
    songs = library()
    morning_song, night_song = songs[0].path, songs[20].path
    history = []
    for d in range(1, 101):  # every day: one song at 08:00 local time, another at 23:00 (UTC-5 here)
        base = datetime(2026, 8, 1, tzinfo=UTC).timestamp() + d * DAY
        history += [(morning_song, base + 13 * 3600), (night_song, base + 4 * 3600 + DAY)]
    history.sort(key=lambda x: x[1])
    mixes = {m.id: m for m in build(songs, {}, history, NOW, offset_minutes=-300)}
    assert mixes["morning"].paths[0] == morning_song and "what you actually play in the morning" in mixes["morning"].description
    assert mixes["night"].paths[0] == night_song


def test_every_mix_is_as_long_as_settings_says():
    """The time-of-day mixes and Forgotten Gems were a fifth shorter: 40 songs with 50 in Settings."""
    songs = library(100)
    known, old = songs[:480], songs[480:]
    marks = {s.path: Mark(plays=5, last_played=NOW - DAY) for s in known} | {s.path: Mark(plays=1, last_played=NOW - 90 * DAY) for s in old}
    timed = {"morning", "afternoon", "evening", "night"}
    history = [(s.path, NOW - i * 3600) for i, s in enumerate(known)]  # round the clock
    few = [(s.path, (NOW // DAY - 1 - i // 30) * DAY + 8 * 3600) for i, s in enumerate(known[::16] * 6)]  # 30 songs, in the morning only
    for plays in (sorted(history, key=lambda x: x[1]), sorted(few, key=lambda x: x[1]), []):  # a full history, few songs, still learning
        for n in (25, 50):
            got = {m.id: len(m.paths) for m in build(songs, marks, plays, NOW, length=Length(n)) if m.id in timed | {"gems"}}
            assert got == dict.fromkeys(timed | {"gems"}, n), (len(plays), n)


def test_time_of_day_mixes_follow_what_you_play_lately():
    """A long history (say, one brought in from ListenBrainz) mustn't drown out the last few weeks."""
    songs, marks = library(30), {}
    old_favourite, new_favourite = songs[0].path, songs[20].path
    hour = (NOW // DAY) * DAY + 8 * 3600  # 8 in the morning
    history = [(old_favourite, hour - d * DAY) for d in range(60, 170)]  # every morning for months, until two months ago
    history += [(songs[5 + i % 10].path, hour - d * DAY + 60) for i, d in enumerate(range(60, 170))]
    history += [(new_favourite, hour - d * DAY) for d in range(1, 9)]  # every morning this past week
    history.sort(key=lambda x: x[1])
    morning = {m.id: m for m in build(songs, marks, history, NOW)}["morning"]
    assert morning.paths[0] == new_favourite
    assert old_favourite in morning.paths  # still there, further down


def test_on_repeat_rediscover_essentials_and_gems():
    songs = library()
    p = [s.path for s in songs]
    marks = {p[0]: Mark(plays=40, last_played=NOW - 200 * DAY, starred=1.0),  # loved, long forgotten
             p[1]: Mark(plays=30, last_played=NOW - DAY),
             p[9]: Mark(plays=2, last_played=NOW - 100 * DAY),  # played twice, then forgotten
             p[17]: Mark(plays=5, last_played=NOW - 2 * DAY)}
    history = [(p[1], NOW - 20 * DAY), (p[1], NOW - 3 * DAY), (p[17], NOW - 2 * DAY)]
    mixes = {m.id: m for m in build(songs, marks, history, NOW)}
    assert mixes["onrepeat"].paths == [p[1]]  # twice in 30 days; p[17] only once
    assert mixes["rediscover"].paths == [p[0]]
    assert mixes["essentials"].paths[:2] == [p[0], p[1]]
    assert mixes["gems"].paths == [p[9]]


def test_names_never_change_and_subjects_rotate_weekly():
    songs = library(n_albums=40)
    marks = {s.path: Mark(plays=i % 7) for i, s in enumerate(songs)}
    week1 = {m.id: m for m in build(songs, marks, [], NOW)}
    week2 = {m.id: m for m in build(songs, marks, [], NOW + 7 * DAY)}
    assert [week1[f"artist-{i}"].name for i in (1, 2, 3)] == ["Artist Mix 1", "Artist Mix 2", "Artist Mix 3"]
    assert week_key(NOW + 7 * DAY) == week_key(NOW) + 1
    assert {week1[f"artist-{i}"].subject for i in (1, 2, 3)} != {week2[f"artist-{i}"].subject for i in (1, 2, 3)}
    # The same day gives the same mix, however often it's asked for.
    again = {m.id: m for m in build(songs, marks, [], NOW + 3600)}
    assert again["genre-1"].paths == week1["genre-1"].paths


def test_no_album_takes_over_and_families_can_be_switched_off():
    songs = library(n_albums=3, per=30)  # three big albums of the same genre
    for s in songs:
        s.genres = ["Jazz"]
    songs[0].genres = ["Polka"]  # one song of its own: too little for a mix of its own
    mixes = {m.id: m for m in build(songs, {}, [], NOW)}
    assert len(mixes["genre-1"].paths) == 9  # three from each album
    assert [m.subject for m in mixes.values() if m.family == "genre"] == ["Jazz"]
    assert not any(m.family in ("genre", "new") for m in build(songs, {}, [], NOW, off={"genre", "new"}))


def test_time_of_day_follows_your_clock_through_daylight_saving():
    """Plays are placed in the time of day they happened in, in the listener's own zone: a 12:30 lunch
    in British summer time is the afternoon, though the clock now (winter) is an hour behind."""
    songs = library()
    lunch, breakfast = songs[0].path, songs[20].path
    history = []
    for d in range(1, 30):  # June: 12:30 and 08:30 BST (11:30 and 07:30 UTC)
        base = datetime(2026, 6, 1, tzinfo=UTC).timestamp() + d * DAY
        history += [(lunch, base + 11.5 * 3600), (breakfast, base + 7.5 * 3600)]
    history += [(songs[40 + i % 30].path, NOW - DAY * (i % 9) - 3600 * (i % 24)) for i in range(150)]  # enough history
    history.sort(key=lambda x: x[1])
    now = datetime(2026, 7, 2, 15, tzinfo=UTC).timestamp()
    mixes = {m.id: m for m in build(songs, {}, history, now, offset_minutes="Europe/London")}
    assert lunch in mixes["afternoon"].paths and lunch not in mixes["morning"].paths
    assert breakfast in mixes["morning"].paths
    # A fixed offset (what older pages sent) still works, and a made-up zone is UTC rather than an error.
    assert build(songs, {}, history, now, offset_minutes=60) and build(songs, {}, history, now, offset_minutes="Mars/Olympus")


def test_a_quiet_time_of_day_says_so_and_still_has_a_mix():
    songs = library()
    marks = {s.path: Mark(plays=5, last_played=NOW - DAY) for s in songs[:60]}
    history = [(songs[i % 60].path, (NOW // DAY - 1 - i % 30) * DAY + 15 * 3600) for i in range(200)]  # afternoons only
    history.sort(key=lambda x: x[1])
    mixes = {m.id: m for m in build(songs, marks, history, NOW)}
    assert mixes["afternoon"].note.startswith("Built from what you actually play")
    assert mixes["night"].paths and mixes["night"].note.startswith("You don't play much at night")


def test_every_mix_says_when_it_is_updated():
    songs = library(n_albums=40)
    p = [s.path for s in songs]
    marks = {x: Mark(plays=1 + i % 5, last_played=NOW - (i % 200) * DAY, starred=NOW - 400 * DAY if i % 11 == 0 else None)
             for i, x in enumerate(p[:200])}
    history = [(p[i % 200], NOW - (i % 120) * DAY - (i % 24) * 3600) for i in range(600)]
    history.sort(key=lambda x: x[1])
    mixes = build(songs, marks, history, NOW, off=())
    assert {"daily", "weekly", "monthly", "yearly", "rediscover"} <= {m.id for m in mixes}
    for m in mixes:
        assert m.updated in UPDATED and m.description.endswith(UPDATED[m.updated]), m.id
    genre = next(m for m in mixes if m.family == "genre")
    assert genre.description.startswith(f"{genre.subject}: ") and genre.updated == "weekly"


def test_a_favourite_starred_today_isnt_forgotten():
    songs = library()
    p = [s.path for s in songs]
    marks = {p[0]: Mark(starred=NOW - 3600), p[1]: Mark(starred=NOW - 200 * DAY), p[2]: Mark(plays=4, last_played=NOW - 100 * DAY)}
    mixes = {m.id: m for m in build(songs, marks, [], NOW)}
    assert set(mixes["rediscover"].paths) == {p[1], p[2]}


def test_one_genre_however_it_is_spelled():
    songs = library(n_albums=8)
    for i, s in enumerate(songs):
        s.genres = [["Hip-Hop", "Hip Hop", "hiphop", "Jazz"][i % 4]]
    mixes = [m for m in build(songs, {}, [], NOW) if m.family == "genre"]
    assert sorted(m.subject for m in mixes) == ["Hip-Hop", "Jazz"]  # named the way most songs spell it (ties: first seen)


def test_discovery_is_what_rediscover_was_and_keeps_its_id():
    """Rediscover became Discovery: the same songs (loved, then left alone for three months), the same
    id, so a playlist in a music app and a switch in Settings carry on."""
    songs = library()
    p = [s.path for s in songs]
    marks = {p[0]: Mark(plays=5, last_played=NOW - 200 * DAY), p[1]: Mark(plays=5, last_played=NOW - DAY)}
    mix = {m.id: m for m in build(songs, marks, [], NOW)}["rediscover"]
    assert mix.name == "Discovery" and mix.paths == [p[0]]
    assert "discover" not in FAMILIES  # the never-played mix is gone
    assert "rediscover" not in {m.id for m in build(songs, marks, [], NOW, off={"rediscover"})}


def test_weekly_monthly_and_yearly_mixes_are_last_week_last_month_and_this_year():
    songs = library(n_albums=20)
    p = [s.path for s in songs]
    now = datetime(2026, 12, 9, 15, tzinfo=UTC).timestamp()  # Wednesday 9 December
    p = p[::8]  # one song from each album (no album takes over a mix)
    songs = library(n_albums=60)
    p = [s.path for s in songs][::8]
    last_week = [(p[i], datetime(2026, 12, 1 + i % 6, 12, tzinfo=UTC).timestamp()) for i in range(12)]
    this_week = [(p[20 + i], datetime(2026, 12, 8, 12, tzinfo=UTC).timestamp()) for i in range(12)]
    november = [(p[40 + i], datetime(2026, 11, 2 + i, 12, tzinfo=UTC).timestamp()) for i in range(12)]
    history = sorted(last_week + this_week + november, key=lambda x: x[1])
    mixes = {m.id: m for m in build(songs, {}, history, now)}
    assert set(mixes["weekly"].paths) == {x for x, _ in last_week}
    assert set(mixes["monthly"].paths) == {x for x, _ in november}
    assert mixes["yearly"].subject == "2026" and set(mixes["yearly"].paths) == {x for x, _ in last_week + november}
    # Early January: last year's, until this one has enough.
    jan = datetime(2027, 1, 6, 12, tzinfo=UTC).timestamp()
    assert {m.id: m for m in build(songs, {}, history, jan)}["yearly"].subject == "2026"


def test_mix_length_in_songs_or_time():
    songs = library(n_albums=40)
    for s in songs:
        s.secs = 240
    marks = {s.path: Mark(plays=1 + i % 9, last_played=NOW - DAY) for i, s in enumerate(songs)}
    short = {m.id: m for m in build(songs, marks, [], NOW, length=Length(25))}
    assert len(short["essentials"].paths) == 25 and len(short["new"].paths) == 25
    hour = {m.id: m for m in build(songs, marks, [], NOW, length=Length.read({"minutes": 60}))}
    assert len(hour["essentials"].paths) == 15  # 15 four-minute songs
    assert Length.read({"songs": "all"}).songs == 500 and Length.read({"songs": 9999}).songs == 500


def test_custom_mixes_pick_what_you_chose():
    songs = library(n_albums=40)
    for i, s in enumerate(songs):
        s.bpm = 80 + i % 60
        s.artist_keys = (s.artist_key,)
    p = [s.path for s in songs]
    marks = {x: Mark(plays=3, starred=NOW - DAY if i % 3 == 0 else None) for i, x in enumerate(p[:120])}
    jazz_70s = Recipe(slot=1, name="Old jazz", decades=[1970], genres=["jazz"])
    m = custom_mix(jazz_70s, songs, marks, NOW)
    assert m.id == "custom-1" and m.family == "custom" and m.name == "Old jazz"
    by = {s.path: s for s in songs}
    assert m.paths and all(by[x].year // 10 * 10 == 1970 and "Jazz" in by[x].genres for x in m.paths)
    only = custom_mix(Recipe(slot=2, favour="only"), songs, marks, NOW)
    assert only.paths and all(marks[x].starred for x in only.paths)
    none = custom_mix(Recipe(slot=2, favour="none"), songs, marks, NOW)
    assert none.paths and not any(x in marks and marks[x].starred for x in none.paths)
    fast = custom_mix(Recipe(slot=3, bpm=(120, 130), length=Length(10)), songs, marks, NOW)
    assert len(fast.paths) == 10 and all(120 <= by[x].bpm <= 130 for x in fast.paths)
    one = custom_mix(Recipe(slot=3, artists=["r2"], artist_names=["Artist 2"]), songs, marks, NOW)
    assert {by[x].artist_key for x in one.paths} == {"r2"} and len(one.paths) > 4
    # Their own come first, with the rest after.
    mixes = build(songs, marks, [], NOW, recipes=[jazz_70s])
    assert mixes[0].id == "custom-1"
    assert "custom-1" not in {x.id for x in build(songs, marks, [], NOW, recipes=[jazz_70s], off={"custom"})}


# ---- Through Codetta and music apps -------------------------------------------------------------------

from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: E402, F401 (fixture)
from tests.test_subsonic import call, client, j, turn_on  # noqa: E402, F401 (fixture)


def test_mixes_in_your_music_and_their_settings(client):  # noqa: F811
    over = client.get("/api/yours").json()
    new = next(m for m in over["mixes"] if m["id"] == "new")
    assert new["name"] == "New in Your Library" and new["count"] == 3
    d = client.get("/api/yours", params={"view": "mix", "album": "new"}).json()
    assert len(d["tracks"]) == 3 and d["description"]
    assert client.get("/api/yours", params={"view": "mix", "album": "nope"}).status_code == 404
    s = client.put("/api/mixes/settings", json={"off": ["new", "made-up", "decade"], "tz": -300}).json()
    assert s["off"] == ["new"] and s["tz"] == -300 and "morning" in s["families"] and "decade" not in s["families"]
    assert not any(m["id"] == "new" for m in client.get("/api/yours").json()["mixes"])
    client.put("/api/mixes/settings", json={"off": [], "on": False})
    assert client.get("/api/yours").json()["mixes"] == []


def settle(client, count):  # noqa: F811
    """Wait until the catalogue (looked at every few seconds) has followed the index."""
    import time
    cache = client.app.state.music_catalog
    cache.every = 0
    end = time.time() + 10
    while len(cache.get().songs) != count or cache._building:
        assert time.time() < end, "the catalogue never followed"
        time.sleep(0.02)


def mix_paths(client, mix):  # noqa: F811
    r = client.get("/api/yours", params={"view": "mix", "album": mix})
    return [t["path"] for t in r.json()["tracks"]] if r.status_code == 200 else []


def test_mixes_made_while_the_library_was_still_being_read_are_made_again(client):  # noqa: F811
    """After an update that reads the library again, Home opened too soon kept the short mixes all day."""
    index = client.app.state.index
    client.put("/api/mixes/custom/1", json={})
    rows = {p: v for p, v in index.stored([p for p, _ in index.all_tracks()]).items()}
    late = sorted(rows)[1:]
    index._ready = False
    index._remove(late)
    settle(client, 1)
    assert len(mix_paths(client, "custom-1")) == 1
    index._store([(p, m, s, t) for p, (m, s, t) in rows.items() if p in late])
    index._ready = True
    settle(client, 3)
    assert len(mix_paths(client, "custom-1")) == 3


def test_a_song_that_moves_stays_in_todays_mixes(client, tmp_path):  # noqa: F811
    client.put("/api/mixes/custom/1", json={})
    before = mix_paths(client, "custom-1")
    folder = before[0].rsplit("/", 1)[0]
    (tmp_path / "music" / "Elsewhere").mkdir()
    moved = client.post("/api/files/move", json={"paths": [before[0]], "to": "Elsewhere"})
    assert moved.status_code == 200 and moved.json()["moved"] == 1, moved.text
    client.get("/api/search", params={"q": "x"})
    settle(client, 3)
    now = f"Elsewhere{before[0][len(folder):]}"
    import time
    end = time.time() + 10
    while now not in client.app.state.index.stored([now]) and time.time() < end:
        time.sleep(0.02)
    time.sleep(0.2)
    client.app.state.music_catalog.get()
    time.sleep(0.3)
    assert sorted(mix_paths(client, "custom-1")) == sorted([now, *before[1:]])


def test_mixes_are_read_only_playlists_in_music_apps(client):  # noqa: F811
    pw = turn_on(client)
    lists = j(client, "getPlaylists", pw)["playlists"]["playlist"]
    mix = next(p for p in lists if p["id"] == "mix-new")
    assert mix["readonly"] is True and mix["name"] == "New in Your Library" and mix["songCount"] == 3
    assert len(j(client, "getPlaylist", pw, id="mix-new")["playlist"]["entry"]) == 3
    for method, extra in (("deletePlaylist", {"id": "mix-new"}), ("updatePlaylist", {"playlistId": "mix-new", "name": "Mine"}),
                          ("createPlaylist", {"playlistId": "mix-new", "name": "Mine"})):
        assert j(client, method, pw, **extra)["error"]["code"] == 50, method
    client.put("/api/mixes/settings", json={"apps": False})  # Codetta only
    assert not any(p["id"].startswith("mix-") for p in j(client, "getPlaylists", pw)["playlists"].get("playlist", []))
    assert j(client, "getPlaylist", pw, id="mix-new")["error"]["code"] == 70
    assert any(m["id"] == "new" for m in client.get("/api/yours").json()["mixes"])  # still in Your music


def test_an_old_time_switch_turns_off_all_four(client, tmp_path):  # noqa: F811
    from codetta.core.listening import Listening
    Listening(tmp_path / "config" / "listening.sqlite3").set_pref("mixes", {"off": ["time", "decade"]})  # saved by a test build
    assert client.get("/api/mixes/settings").json()["off"] == ["morning", "afternoon", "evening", "night", "daily", "weekly", "monthly", "yearly"]


# ---- Covers --------------------------------------------------------------------------------------------

def _jpeg_size(data):
    import io

    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        return im.format, im.size


def test_every_mix_has_its_own_cover_in_the_page_and_music_apps(client, tmp_path):  # noqa: F811
    new = next(m for m in client.get("/api/yours").json()["mixes"] if m["id"] == "new")
    assert new["cover"] and len(new["cover"]) == 16
    r = client.get(f"/api/mixes/new/cover?size=300&v={new['cover']}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and "immutable" in r.headers["cache-control"]
    assert _jpeg_size(r.content) == ("JPEG", (300, 300))
    assert _jpeg_size(client.get("/api/mixes/new/cover?size=2000").content)[1] == (1000, 1000)
    assert client.get("/api/mixes/new/cover?lang=es").status_code == 200
    assert client.get("/api/mixes/nope/cover").status_code == 404
    assert sorted(p.name for p in (tmp_path / "config" / "mix-covers").glob("*.jpg"))  # kept, not drawn every time
    d = client.get("/api/yours", params={"view": "mix", "album": "new"}).json()
    assert d["cover"] == new["cover"]

    pw = turn_on(client)
    mix = next(p for p in j(client, "getPlaylists", pw)["playlists"]["playlist"] if p["id"] == "mix-new")
    assert mix["coverArt"] == f"mix-new~{new['cover']}"
    r, _ = call(client, "getCoverArt", pw, id=mix["coverArt"], size=600)
    assert r.status_code == 200 and _jpeg_size(r.content) == ("JPEG", (600, 600))
    client.put("/api/mixes/settings", json={"apps": False})  # Codetta only: not to music apps
    assert call(client, "getCoverArt", pw, id=mix["coverArt"])[1]["error"]["code"] == 70


def test_a_cover_is_drawn_again_only_when_it_would_look_different():
    from codetta.core.mixcovers import cover_key, lines
    base = cover_key("genre-1", "genre", "Jazz", lines("genre-1", "Genre Mix 1", "Jazz"), ["a", "b"])
    assert base == cover_key("genre-1", "genre", "Jazz", lines("genre-1", "Genre Mix 1", "Jazz"), ["a", "b"])
    assert base != cover_key("genre-1", "genre", "Soul", lines("genre-1", "Genre Mix 1", "Soul"), ["a", "b"])  # next week's genre
    assert base != cover_key("genre-1", "genre", "Jazz", lines("genre-1", "Genre Mix 1", "Jazz"), ["a", "c"])  # other albums
    assert lines("morning", "Morning Mix") == ("Morning", "Mix")
    assert lines("morning", "Morning Mix", lang="es") == ("Mezcla de la mañana", "")
    assert lines("genre-1", "Genre Mix 1", "Jazz", lang="es")[0] == "Jazz"


def test_covers_draw_with_any_name_and_without_album_covers():
    from codetta.core.mixcovers import covers_text, render
    assert covers_text("Hip-Hop Ñandú") and not covers_text("坂本龍一")
    for subject in ("A Very Long Artist Name That Goes On And On Featuring Everyone", "坂本龍一", ""):
        data = render("artist-1", "artist", subject, (subject or "Artist", "Mix"), [b"not an image"], 300)
        assert _jpeg_size(data) == ("JPEG", (300, 300))


def test_making_a_mix_of_your_own(client):  # noqa: F811
    opts = client.get("/api/mixes/options").json()
    assert opts["total"] == 3 and opts["slots"] == 3 and "genres" in opts and "decades" in opts
    pre = client.post("/api/mixes/preview", json={"name": "Mine", "favour": "standard"}).json()
    assert pre["matches"] == 3 and pre["count"] == 3 and len(pre["tracks"]) == 3
    assert client.post("/api/mixes/preview", json={"decades": [1900]}).json()["matches"] == 0
    assert client.put("/api/mixes/custom/4", json={}).status_code in (404, 422)
    saved = client.put("/api/mixes/custom/2", json={"name": "Mine", "fresh": "day", "length": {"songs": 25}}).json()
    assert [r["slot"] for r in saved["recipes"]] == [2] and saved["recipes"][0]["length"] == {"songs": 25}
    over = client.get("/api/yours").json()["mixes"]
    mine = next(m for m in over if m["id"] == "custom-2")
    assert over[0]["id"] == "custom-2" and mine["name"] == "Mine" and mine["updated"] == "Updated daily." and mine["recipe"]["slot"] == 2
    page = client.get("/api/yours", params={"view": "mix", "album": "custom-2"}).json()
    assert len(page["tracks"]) == 3 and page["recipe"]["name"] == "Mine"
    assert client.delete("/api/mixes/custom/2").json()["recipes"] == []
    assert not any(m["id"] == "custom-2" for m in client.get("/api/yours").json()["mixes"])


def test_mix_settings_keep_zone_length_and_new_mixes_start_off(client):  # noqa: F811
    s = client.get("/api/mixes/settings").json()
    assert {"daily", "weekly", "monthly", "yearly"} <= set(s["off"]) and "rediscover" not in s["off"]
    s = client.put("/api/mixes/settings", json={"zone": "America/New_York", "length": {"minutes": 120}}).json()
    assert s["zone"] == "America/New_York" and s["length"] == {"minutes": 120}
    assert client.put("/api/mixes/settings", json={"zone": "Not/AZone"}).json()["zone"] == ""
    s = client.put("/api/mixes/settings", json={"off": [x for x in s["off"] if x != "weekly"]}).json()
    assert "weekly" not in s["off"] and "daily" in s["off"]  # switched on stays on, the others stay off
