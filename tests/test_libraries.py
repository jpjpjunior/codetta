"""More than one library: each one a folder inside the music folder (another drive or share mounted
there, or a link to a folder elsewhere). Search, Home and Organize see them all as one library."""

import errno
import os
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from codetta.core.engine import MetadataEngine
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR


@pytest.fixture
def two(tmp_path):
    """A music folder with one library of its own, and a second library elsewhere linked into it."""
    music, elsewhere, config = tmp_path / "music", tmp_path / "second-drive", tmp_path / "config"
    engine = MetadataEngine()
    for root, artist in ((music / "Main", "Ana Lund"), (elsewhere, "Bo Reyes")):
        album = root / artist / "Album"
        album.mkdir(parents=True)
        shutil.copy2(FIXTURES_DIR / "sample.flac", album / "01 Song.flac")
        engine.update_tags(album / "01 Song.flac", {"title": f"{artist} Song", "artist": artist, "albumartist": artist, "album": "Album"})
    os.symlink(elsewhere, music / "Second", target_is_directory=True)
    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        for _ in range(200):
            if len(c.get("/api/search", params={"q": "song"}).json().get("tracks", [])) == 2:
                break
            time.sleep(0.05)
        yield c, music, elsewhere


def test_a_second_library_is_part_of_everything(two):
    c, music, elsewhere = two
    assert {t["path"] for t in c.get("/api/search", params={"q": "song"}).json()["tracks"]} == {
        "Main/Ana Lund/Album/01 Song.flac", "Second/Bo Reyes/Album/01 Song.flac"}
    assert c.get("/api/browse", params={"path": "Second/Bo Reyes/Album"}).status_code == 200
    assert c.get("/api/stream", params={"path": "Second/Bo Reyes/Album/01 Song.flac"}).status_code == 200
    # Settings says which folders are libraries of their own, and whether Codetta can write to them.
    assert c.get("/api/status").json()["music_folders"] == [{"name": "Second", "kind": "link", "writable": True}]
    # Tags are written in the second library like anywhere else.
    edit = c.patch("/api/tracks", json={"paths": ["Second/Bo Reyes/Album/01 Song.flac"], "changes": {"comment": "here"}})
    assert edit.status_code == 200 and MetadataEngine().load_metadata(elsewhere / "Bo Reyes/Album/01 Song.flac").tags["comment"] == ["here"]


def test_moving_between_libraries_on_different_drives_and_back(two, monkeypatch):
    """Organize and Move across two drives copy, check and only then remove; Undo brings it back."""
    c, music, elsewhere = two
    real_rename = os.rename

    def across(a, b, *args, **kwargs):  # the two libraries are on different drives
        if ("second-drive" in str(os.path.realpath(a))) != ("second-drive" in str(os.path.realpath(os.path.dirname(b)))):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_rename(a, b, *args, **kwargs)

    monkeypatch.setattr(os, "rename", across)
    monkeypatch.setattr("codetta.core.organize.os.rename", across)
    moved = c.post("/api/files/move", json={"paths": ["Main/Ana Lund/Album/01 Song.flac"], "to": "Second"})
    assert moved.status_code == 200, moved.text
    assert (elsewhere / "01 Song.flac").exists() and not (music / "Main/Ana Lund/Album/01 Song.flac").exists()
    entry = c.get("/api/activity", params={"limit": 1}).json()[0]
    assert c.post(f"/api/activity/{entry['id']}/undo").status_code == 200
    assert (music / "Main/Ana Lund/Album/01 Song.flac").exists() and not (elsewhere / "01 Song.flac").exists()


def test_a_read_only_library_plays_and_says_so(two):
    c, music, elsewhere = two
    if os.geteuid() == 0:
        pytest.skip("root can write anywhere")
    album = elsewhere / "Bo Reyes/Album"
    os.chmod(album, 0o555)
    os.chmod(elsewhere, 0o555)
    try:
        assert c.get("/api/status").json()["music_folders"] == [{"name": "Second", "kind": "link", "writable": False}]
        assert c.get("/api/stream", params={"path": "Second/Bo Reyes/Album/01 Song.flac"}).status_code == 200
        edit = c.patch("/api/tracks", json={"paths": ["Second/Bo Reyes/Album/01 Song.flac"], "changes": {"comment": "no"}})
        result = edit.json()[0]
        assert result["ok"] is False and "read-only" in result["error"]
        assert "second-drive" not in result["error"] and "pytest" not in result["error"]  # never the server's own path
        assert "comment" not in MetadataEngine().load_metadata(album / "01 Song.flac").tags
    finally:
        os.chmod(elsewhere, 0o755)
        os.chmod(album, 0o755)


def test_libraries_mounted_only_inside_an_unwritable_music_folder_are_not_read_only(tmp_path):
    """/music/audio and /music/library mounted, /music itself the image's own folder (issue #17): the
    libraries can be saved in, so it's no "read-only library". What can't be done is said instead."""
    if os.geteuid() == 0:
        pytest.skip("root can write anywhere")
    music, lib, config = tmp_path / "music", tmp_path / "audio", tmp_path / "config"
    (lib / "Album").mkdir(parents=True)
    shutil.copy2(FIXTURES_DIR / "sample.flac", lib / "Album" / "01.flac")
    music.mkdir()
    os.symlink(lib, music / "audio", target_is_directory=True)
    os.chmod(music, 0o555)
    try:
        with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
            s = c.get("/api/status").json()
            assert s["music_dir_writable"] is True and s["music_root_writable"] is False
            assert s["music_folders"] == [{"name": "audio", "kind": "link", "writable": True}]
    finally:
        os.chmod(music, 0o755)


def test_organize_preserves_mounted_library_roots(tmp_path, monkeypatch):
    """Organize keeps files inside their own mounted library by default, supports {library},
    allows explicit cross-library patterns, and never removes a library mount root."""
    music, config = tmp_path / "music", tmp_path / "config"
    lib1, lib2 = music / "Library One", music / "Library Two"
    engine = MetadataEngine()
    for lib, artist, album_dir, album_tag, year in (
        (lib1, "Ana Lund", "messy_album", "First Light", "2022"),
        (lib2, "Bo Reyes", "unsorted", "Night Bus", "2023"),
    ):
        d = lib / artist / album_dir
        d.mkdir(parents=True)
        shutil.copy2(FIXTURES_DIR / "sample.flac", d / "track.flac")
        engine.update_tags(d / "track.flac", {
            "title": f"{artist} Song", "artist": artist, "albumartist": artist,
            "album": album_tag, "tracknumber": "1/1", "discnumber": None, "date": year,
        })

    real_ismount = os.path.ismount
    mounts = {os.path.abspath(lib1), os.path.abspath(lib2)}
    monkeypatch.setattr(os.path, "ismount", lambda p: os.path.abspath(os.fspath(p)) in mounts or real_ismount(p))

    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        prev1 = c.post("/api/organize/preview", json={"folder": "Library One/Ana Lund/messy_album"}).json()
        assert prev1["moves"][0]["dst"] == "Library One/Ana Lund/First Light (2022)/01 Ana Lund Song.flac"
        prev2 = c.post("/api/organize/preview", json={"folder": "Library Two/Bo Reyes/unsorted"}).json()
        assert prev2["moves"][0]["dst"] == "Library Two/Bo Reyes/Night Bus (2023)/01 Bo Reyes Song.flac"

        prev_tok = c.post("/api/organize/preview", json={
            "folder": "Library One/Ana Lund/messy_album",
            "pattern": "{library}/{albumartist}/{album}/{track} {title}",
        }).json()
        assert prev_tok["moves"][0]["dst"] == "Library One/Ana Lund/First Light/01 Ana Lund Song.flac"

        prev_cross = c.post("/api/organize/preview", json={
            "folder": "Library One/Ana Lund/messy_album",
            "pattern": "Library Two/{albumartist}/{album}/{track} {title}",
        }).json()
        assert prev_cross["moves"][0]["dst"] == "Library Two/Ana Lund/First Light/01 Ana Lund Song.flac"

        applied = c.post("/api/organize/apply", json={"folder": "Library One/Ana Lund/messy_album"}).json()
        assert applied["moved"] == 1 and applied["failed"] == 0
        assert (lib1 / "Ana Lund/First Light (2022)/01 Ana Lund Song.flac").exists()
        assert not (music / "Ana Lund").exists()
        assert lib1.is_dir()

        entry = c.get("/api/activity", params={"limit": 1}).json()[0]
        assert c.post(f"/api/activity/{entry['id']}/undo").status_code == 200
        assert (lib1 / "Ana Lund/messy_album/track.flac").exists()
        assert lib1.is_dir()


def test_artists_resolve_inside_mounted_libraries(tmp_path, monkeypatch):
    """Artist detection, local artist.jpg, and /api/artists/info resolve inside mounted library
    subfolders rather than treating the library mount root itself as an artist."""
    music, config = tmp_path / "music", tmp_path / "config"
    lib1, lib2 = music / "Library One", music / "Library Two"
    engine = MetadataEngine()
    for lib, artist, album_tag in ((lib1, "Ana Lund", "First Light"), (lib2, "Bo Reyes", "Night Bus")):
        d = lib / artist / album_tag
        d.mkdir(parents=True)
        shutil.copy2(FIXTURES_DIR / "sample.flac", d / "01.flac")
        engine.update_tags(d / "01.flac", {
            "title": f"{artist} Song", "artist": artist, "albumartist": artist,
            "album": album_tag, "tracknumber": "1/1", "discnumber": None,
            "musicbrainz_albumid": "33333333-3333-3333-3333-333333333333",
        })
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 100
    (lib1 / "Ana Lund" / "artist.jpg").write_bytes(jpeg)

    real_ismount = os.path.ismount
    mounts = {os.path.abspath(lib1), os.path.abspath(lib2)}
    monkeypatch.setattr(os.path, "ismount", lambda p: os.path.abspath(os.fspath(p)) in mounts or real_ismount(p))

    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        for _ in range(200):
            if len(c.get("/api/search", params={"q": "song"}).json().get("tracks", [])) == 2:
                break
            time.sleep(0.05)

        resolved = c.get("/api/artists", params={"credit": ["Ana Lund & Bo Reyes"]}).json()["artists"]
        assert resolved == [
            {"name": "Ana Lund", "folder": "Library One/Ana Lund", "own": True},
            {"name": "Bo Reyes", "folder": "Library Two/Bo Reyes", "own": True},
        ]

        pic = c.get("/api/artists/picture", params={"name": "Ana Lund", "folder": "Library One/Ana Lund"})
        assert pic.status_code == 200 and pic.content == jpeg

        info = c.get("/api/artists/info", params={"folder": "Library One/Ana Lund"})
        assert info.status_code == 200 and info.json()["name"] == "Ana Lund" and info.json()["albums"] == 1
        assert c.get("/api/artists/info", params={"folder": "Library One"}).status_code == 404


def test_subsonic_get_indexes_lists_artists_inside_mounted_libraries(tmp_path, monkeypatch):
    """Subsonic folder browsing (getIndexes) lists artist folders inside mounted libraries
    rather than listing the library mount names under L."""
    music, config = tmp_path / "music", tmp_path / "config"
    lib1, lib2 = music / "Library One", music / "Library Two"
    engine = MetadataEngine()
    for lib, artist, album_tag in ((lib1, "Ana Lund", "First Light"), (lib2, "Bo Reyes", "Night Bus")):
        d = lib / artist / album_tag
        d.mkdir(parents=True)
        shutil.copy2(FIXTURES_DIR / "sample.flac", d / "01.flac")
        engine.update_tags(d / "01.flac", {
            "title": f"{artist} Song", "artist": artist, "albumartist": artist,
            "album": album_tag, "tracknumber": "1/1", "discnumber": None,
        })

    real_ismount = os.path.ismount
    mounts = {os.path.abspath(lib1), os.path.abspath(lib2)}
    monkeypatch.setattr(os.path, "ismount", lambda p: os.path.abspath(os.fspath(p)) in mounts or real_ismount(p))

    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        for _ in range(200):
            if len(c.get("/api/search", params={"q": "song"}).json().get("tracks", [])) == 2:
                break
            time.sleep(0.05)
        pw = c.put("/api/subsonic", json={"enabled": True}).json()["password"]
        body = c.get("/rest/getIndexes", params={"u": "owner", "p": pw, "f": "json"}).json()["subsonic-response"]
        indexes = {g["name"]: [a["name"] for a in g["artist"]] for g in body["indexes"]["index"]}
        assert indexes == {"A": ["Ana Lund"], "B": ["Bo Reyes"]}

        ana_id = body["indexes"]["index"][0]["artist"][0]["id"]
        dir_body = c.get("/rest/getMusicDirectory", params={"u": "owner", "p": pw, "f": "json", "id": ana_id}).json()["subsonic-response"]
        assert [child["title"] for child in dir_body["directory"]["child"]] == ["First Light"]


def test_health_lists_readonly_issues_without_fix_button(tmp_path, monkeypatch):
    """Issues touching a read-only (:ro) library — including duplicate_album shared with a writable
    library — stay listed, but never offer one-tap Fix buttons or accept /api/library-health/fix."""
    music, config = tmp_path / "music", tmp_path / "config"
    live, archive = music / "Library One", music / "Archive"
    engine = MetadataEngine()
    for base in (live, archive):
        d = base / "Ana Lund" / "First Light"
        d.mkdir(parents=True)
        for i, artist in ((1, "Ana Lund"), (2, "Ana Lund feat. Bo")):
            p = d / f"0{i}.flac"
            shutil.copy2(FIXTURES_DIR / "sample.flac", p)
            engine.update_tags(p, {
                "title": f"Song {i}", "artist": artist, "albumartist": None,
                "album": "First Light", "tracknumber": str(i), "discnumber": None,
            })

    real_ismount = os.path.ismount
    mounts = {os.path.abspath(live), os.path.abspath(archive)}
    monkeypatch.setattr(os.path, "ismount", lambda p: os.path.abspath(os.fspath(p)) in mounts or real_ismount(p))

    real_access = os.access
    archive_prefix = os.path.abspath(archive)

    def fake_access(path, mode, *args, **kwargs):
        ap = os.path.abspath(os.fspath(path))
        if (mode & os.W_OK) and (ap == archive_prefix or ap.startswith(archive_prefix + os.sep)):
            return False
        return real_access(path, mode, *args, **kwargs)

    monkeypatch.setattr(os, "access", fake_access)

    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        for _ in range(200):
            if not c.get("/api/library-health/summary").json()["indexing"]:
                break
            time.sleep(0.05)
        issues = c.get("/api/library-health").json()["issues"]
        dup = next(i for i in issues if i["check"] == "duplicate_album")
        assert dup["fix"] is None
        assert c.post("/api/library-health/fix", json={"id": dup["id"]}).status_code == 409

        ro_issue = next(i for i in issues if i["check"] == "no_albumartist" and i["folder"].startswith("Archive/"))
        live_issue = next(i for i in issues if i["check"] == "no_albumartist" and i["folder"].startswith("Library One/"))
        assert ro_issue["fix"] is None
        assert live_issue["fix"] is not None
        assert c.post("/api/library-health/fix", json={"id": ro_issue["id"]}).status_code == 409


def _setup_multilib(tmp_path, monkeypatch):
    """Create mounted Library One (rw), Library Two (rw), Archive (ro), and a symlinked Linked (rw)."""
    music, config = tmp_path / "music", tmp_path / "config"
    lib1, lib2, archive = music / "Library One", music / "Library Two", music / "Archive"
    linked_target = tmp_path / "linked-target"
    engine = MetadataEngine()
    for base, artist, album_tag in (
        (lib1, "Ana Lund", "First Light"),
        (archive, "Bo Reyes", "Night Bus"),
    ):
        d = base / artist / "messy"
        d.mkdir(parents=True)
        p = d / "track.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", p)
        engine.update_tags(p, {
            "title": f"{artist} Song", "artist": artist, "albumartist": artist,
            "album": album_tag, "tracknumber": "1/1", "discnumber": None,
        })
    lib2.mkdir(parents=True)
    linked_target.mkdir(parents=True)
    os.symlink(linked_target, music / "Linked", target_is_directory=True)

    real_ismount = os.path.ismount
    mounts = {os.path.abspath(lib1), os.path.abspath(lib2), os.path.abspath(archive)}
    monkeypatch.setattr(os.path, "ismount", lambda p: os.path.abspath(os.fspath(p)) in mounts or real_ismount(p))

    real_access = os.access
    archive_prefix = os.path.abspath(archive)

    def fake_access(path, mode, *args, **kwargs):
        ap = os.path.abspath(os.fspath(path))
        if (mode & os.W_OK) and (ap == archive_prefix or ap.startswith(archive_prefix + os.sep)):
            return False
        return real_access(path, mode, *args, **kwargs)

    monkeypatch.setattr(os, "access", fake_access)
    return music, config, lib1, lib2, archive, linked_target


def test_file_and_folder_ops_protect_library_roots_and_readonly_mounts(tmp_path, monkeypatch):
    """Mounted/linked library roots cannot be moved, renamed, or deleted; read-only libraries
    return 409; emptying a writable library via move leaves its mount root intact."""
    music, config, lib1, lib2, archive, _ = _setup_multilib(tmp_path, monkeypatch)
    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        for root_name in ("Library One", "Linked"):
            assert c.post("/api/files/move", json={"paths": [root_name], "to": ""}).status_code == 422
            assert c.post("/api/files/delete", json={"paths": [root_name]}).status_code == 422
            assert c.post("/api/folders/rename", json={"path": root_name, "name": "Other"}).status_code == 422
            assert c.post("/api/files/rename", json={"path": root_name, "name": "Other"}).status_code == 422

        assert c.post("/api/files/move", json={"paths": ["Archive/Bo Reyes/messy/track.flac"], "to": "Library Two"}).status_code == 409
        assert c.post("/api/files/move", json={"paths": ["Library One/Ana Lund/messy/track.flac"], "to": "Archive"}).status_code == 409
        assert c.post("/api/files/rename", json={"path": "Archive/Bo Reyes/messy/track.flac", "name": "new.flac"}).status_code == 409
        assert c.post("/api/folders/rename", json={"path": "Archive/Bo Reyes/messy", "name": "Renamed"}).status_code == 409
        assert c.post("/api/files/delete", json={"paths": ["Archive/Bo Reyes/messy/track.flac"]}).status_code == 409
        assert c.post("/api/folders/new", json={"parent": "Archive", "name": "New"}).status_code == 409
        assert (archive / "Bo Reyes/messy/track.flac").exists()

        # Moving the last file out of a mounted library keeps the mount root itself.
        moved = c.post("/api/files/move", json={"paths": ["Library One/Ana Lund/messy/track.flac"], "to": "Library Two"})
        assert moved.status_code == 200 and moved.json()["moved"] == 1
        assert (lib2 / "track.flac").exists()
        assert lib1.is_dir()


def test_each_library_can_have_its_own_naming_pattern(tmp_path, monkeypatch):
    """Issue #77: a pattern of its own per mounted/linked library, while files stay inside it."""
    music, config = tmp_path / "music", tmp_path / "config"
    lib1, lib2 = music / "Library One", music / "Library Two"
    engine = MetadataEngine()
    for lib, artist, album_dir, album_tag, year in (
        (lib1, "Ana Lund", "messy_album", "First Light", "2022"),
        (lib2, "Bo Reyes", "unsorted", "Night Bus", "2023"),
    ):
        d = lib / artist / album_dir
        d.mkdir(parents=True)
        shutil.copy2(FIXTURES_DIR / "sample.flac", d / "track.flac")
        engine.update_tags(d / "track.flac", {
            "title": f"{artist} Song", "artist": artist, "albumartist": artist,
            "album": album_tag, "tracknumber": "1/1", "discnumber": None, "date": year,
        })

    real_ismount = os.path.ismount
    mounts = {os.path.abspath(lib1), os.path.abspath(lib2)}
    monkeypatch.setattr(os.path, "ismount", lambda p: os.path.abspath(os.fspath(p)) in mounts or real_ismount(p))

    default = "{albumartist|artist}/{album}[ ({year})]/{disctrack} {title}"
    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        settings = c.get("/api/organize/settings").json()
        assert settings["pattern"] == default
        assert settings["libraries"] == [{"name": "Library One", "pattern": ""}, {"name": "Library Two", "pattern": ""}]

        saved = c.put("/api/organize/settings", json={"pattern": default, "libraries": {
            "Library One": "{album}/{track} - {title}",
            "Library Two": "{albumartist}/{album}/{artist} - {title}",
        }}).json()
        assert {x["name"]: x["pattern"] for x in saved["libraries"]} == {
            "Library One": "{album}/{track} - {title}",
            "Library Two": "{albumartist}/{album}/{artist} - {title}",
        }

        one = c.post("/api/organize/preview", json={"folder": "Library One/Ana Lund/messy_album"}).json()
        assert one["moves"][0]["dst"] == "Library One/First Light/01 - Ana Lund Song.flac"
        two = c.post("/api/organize/preview", json={"folder": "Library Two/Bo Reyes/unsorted"}).json()
        assert two["moves"][0]["dst"] == "Library Two/Bo Reyes/Night Bus/Bo Reyes - Bo Reyes Song.flac"
        scope = {"folder": "", "recursive": True}
        both = c.post("/api/organize/preview", json=scope).json()
        destinations = {m["dst"] for m in both["moves"]}
        assert destinations == {one["moves"][0]["dst"], two["moves"][0]["dst"]}
        moved = c.post("/api/organize/apply", json={**scope, "pattern_revision": both["pattern_revision"]}).json()
        assert {m["dst"] for m in moved["results"] if m["ok"]} == destinations
        entry = c.get("/api/activity", params={"limit": 1}).json()[0]
        assert c.post(f"/api/activity/{entry['id']}/undo").json()["undone"] == 2

        # A pattern typed in Organize for this one run overrides them all.
        once = c.post("/api/organize/preview", json={
            "folder": "Library One/Ana Lund/messy_album", "pattern": "{album}/{title}",
        }).json()
        assert once["moves"][0]["dst"] == "Library One/First Light/Ana Lund Song.flac"

        # Saving the main pattern alone keeps the library patterns.
        kept = c.put("/api/organize/settings", json={"pattern": default}).json()
        assert {x["name"]: x["pattern"] for x in kept["libraries"]}["Library One"] == "{album}/{track} - {title}"

        # Clearing a library's pattern brings back the main one.
        cleared = c.put("/api/organize/settings", json={"pattern": default, "libraries": {
            "Library One": "", "Library Two": "",
        }}).json()
        assert all(x["pattern"] == "" for x in cleared["libraries"])
        stale = c.post("/api/organize/apply", json={**scope, "pattern_revision": both["pattern_revision"]})
        assert stale.status_code == 409
        assert (lib1 / "Ana Lund/messy_album/track.flac").exists()
        one = c.post("/api/organize/preview", json={"folder": "Library One/Ana Lund/messy_album"}).json()
        assert one["moves"][0]["dst"] == "Library One/Ana Lund/First Light (2022)/01 Ana Lund Song.flac"

        # Bad patterns and names that aren't libraries are refused.
        assert c.put("/api/organize/settings", json={"pattern": default, "libraries": {"Library One": "{album"}}).status_code == 422
        bad = c.put("/api/organize/settings", json={"pattern": default, "libraries": {"Elsewhere": "{title}"}})
        assert bad.status_code == 422 and "isn't one of your libraries" in bad.json()["detail"]

        ex = c.post("/api/organize/example", json={"pattern": "{library}/{albumartist}/{title}", "library": "Library Two"}).json()
        assert ex["ok"] and ex["single"].startswith("Library Two/")


def test_organize_preview_flags_readonly_and_example_includes_library(tmp_path, monkeypatch):
    """Organize preview flags read-only sources/destinations, leading-slash cross-library patterns
    target the named library, and /api/organize/example renders a real writable library for {library}."""
    music, config, _, _, archive, _ = _setup_multilib(tmp_path, monkeypatch)
    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        ro_prev = c.post("/api/organize/preview", json={"folder": "Archive/Bo Reyes/messy"}).json()
        assert ro_prev["counts"]["move"] == 0 and ro_prev["counts"]["error"] == 1
        assert "read-only" in ro_prev["moves"][0]["reason"].lower()
        assert c.post("/api/organize/apply", json={"folder": "Archive/Bo Reyes/messy"}).json()["moved"] == 0
        assert (archive / "Bo Reyes/messy/track.flac").exists()

        to_ro = c.post("/api/organize/preview", json={
            "folder": "Library One/Ana Lund/messy",
            "pattern": "Archive/{albumartist}/{album}/{track} {title}",
        }).json()
        assert to_ro["counts"]["move"] == 0 and to_ro["counts"]["error"] == 1
        assert "read-only" in to_ro["moves"][0]["reason"].lower()

        leading = c.post("/api/organize/preview", json={
            "folder": "Library One/Ana Lund/messy",
            "pattern": "/Library Two/{albumartist}/{album}/{track} {title}",
        }).json()
        assert leading["moves"][0]["dst"] == "Library Two/Ana Lund/First Light/01 Ana Lund Song.flac"

        ex = c.post("/api/organize/example", json={"pattern": "{library}/{albumartist}/{title}"}).json()
        assert ex["ok"] and ex["single"].startswith("Library One/")


def test_automatch_skips_readonly_libraries(tmp_path, monkeypatch):
    """Auto-match omits albums inside read-only mounted libraries from its queue and preview."""
    music, config, _, _, _, _ = _setup_multilib(tmp_path, monkeypatch)
    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        for _ in range(200):
            if len(c.get("/api/search", params={"q": "song"}).json().get("tracks", [])) == 2:
                break
            time.sleep(0.05)
        care = c.get("/api/library-care").json()
        assert care["total"] == 1
        prev = c.get("/api/library-care/preview", params={"albums": 10}).json()
        folders = [a["folder"] for a in prev["albums"]]
        assert folders == ["Library One/Ana Lund/messy"]
