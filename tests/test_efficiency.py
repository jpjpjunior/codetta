"""Speed and storage savings: each one must leave what the user sees unchanged."""

import shutil
import time

from fastapi.testclient import TestClient

from codetta.core.organize import prune_replaced
from codetta.core.slskd import IMPORTED, SoulseekStore
from codetta.web.app import Settings, create_app
from codetta.web.security import gzip_worthy
from tests.conftest import FIXTURES_DIR


def client_for(tmp_path):
    music = tmp_path / "music"
    (music / "Album").mkdir(parents=True)
    shutil.copy2(FIXTURES_DIR / "sample.flac", music / "Album" / "01.flac")
    return TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))), music


def test_text_is_gzipped_media_is_not(tmp_path):
    c, _ = client_for(tmp_path)
    with c:
        js = c.get("/static/js/dom.js", headers={"Accept-Encoding": "gzip"})
        assert js.headers.get("content-encoding") == "gzip" and "accept-encoding" in js.headers.get("vary", "").lower()
        assert "function h(" in js.text  # still the same file once unpacked
        assert c.get("/", headers={"Accept-Encoding": "gzip"}).headers.get("content-encoding") == "gzip"
        # Audio stays byte-exact so seeking (range requests) keeps working.
        part = c.get("/api/stream", params={"path": "Album/01.flac"},
                     headers={"Accept-Encoding": "gzip", "Range": "bytes=0-99"})
        assert part.status_code == 206 and len(part.content) == 100 and "content-encoding" not in part.headers
        # Security headers still on compressed answers.
        assert js.headers.get("x-content-type-options") == "nosniff"
    assert not gzip_worthy("/static/fonts/schibsted-grotesk.woff2") and not gzip_worthy("/api/art")
    assert gzip_worthy("/api/browse") and gzip_worthy("/static/app.css")
    assert gzip_worthy("/rest/getArtists") and gzip_worthy("/rest/search3.view") and gzip_worthy("/rest/getGenres")
    for skipped in ("/rest/stream", "/rest/stream.view", "/rest/download", "/rest/getCoverArt",
                    "/rest/getCoverArt.view", "/rest/getAvatar", "/api/motion/video",
                    "/api/files/zip", "/api/folders/zip", "/api/artists/picture", "/api/mixes/daily/cover"):
        assert not gzip_worthy(skipped), skipped


def test_folder_reopens_from_memory_but_sees_every_change(tmp_path):
    c, music = client_for(tmp_path)
    with c:
        first = c.get("/api/browse", params={"path": "Album"}).json()["tracks"][0]
        assert c.get("/api/browse", params={"path": "Album"}).json()["tracks"][0] == first
        # A save through Codetta shows up straight away...
        c.patch("/api/tracks", json={"paths": ["Album/01.flac"], "changes": {"title": "Renamed"}})
        assert c.get("/api/browse", params={"path": "Album"}).json()["tracks"][0]["tags"]["title"] == ["Renamed"]
        # ...and so does a change made by another program, even within the same second.
        from codetta.core.engine import MetadataEngine
        MetadataEngine().update_tags(music / "Album" / "01.flac", {"title": "Outside"})
        assert c.get("/api/browse", params={"path": "Album"}).json()["tracks"][0]["tags"]["title"] == ["Outside"]


def test_download_progress_is_written_now_and_then(tmp_path):
    store = SoulseekStore(tmp_path / "slskd.json")
    job = store.add_job("x")
    before = store.file.stat().st_mtime_ns
    time.sleep(0.01)
    store.update(job, quiet=True, progress=0.5)
    assert store.file.stat().st_mtime_ns == before  # progress alone: not yet
    assert job.progress == 0.5  # but the page sees it at once
    store.update(job, status="arrived")
    assert SoulseekStore(store.file).jobs[job.id].status == "arrived"  # status changes: always


def test_finished_requests_drop_their_file_lists(tmp_path):
    store = SoulseekStore(tmp_path / "slskd.json")
    job = store.add_job("x")
    files = [{"filename": f"a\\\\{i:02}.flac", "size": 1, "bitRate": None} for i in range(200)]
    store.update(job, candidates=[{"username": "u", "folder": "a", "name": "a", "files": files, "tracks": 200,
                                   "size": 200, "quality": "FLAC", "lossless": True, "free_slot": True, "speed": 1,
                                   "queue": 0, "score": 1}], pick=0)
    big = store.file.stat().st_size
    store.update(job, status=IMPORTED)
    assert store.file.stat().st_size < big / 4
    assert store.jobs[job.id].candidates[0]["tracks"] == 200  # the summary stays


def test_replaced_albums_are_kept_30_days(tmp_path):
    rep = tmp_path / "replaced"
    old = rep / "20200101-120000" / "Artist" / "Album"
    new = rep / time.strftime("%Y%m%d-%H%M%S") / "Artist" / "Album"
    for d in (old, new):
        d.mkdir(parents=True)
        (d / "01.flac").write_bytes(b"x")
    (rep / "notes").mkdir()  # not one of ours: never touched
    assert prune_replaced(rep) == 1
    assert not old.exists() and new.exists() and (rep / "notes").exists()
    assert prune_replaced(tmp_path / "missing") == 0


def test_app_code_is_always_revalidated(tmp_path):
    c, _ = client_for(tmp_path)
    with c:
        r = c.get("/static/app.js")
        assert r.headers.get("cache-control") == "no-cache" and r.headers.get("etag")
        assert c.get("/static/app.js", headers={"If-None-Match": r.headers["etag"]}).status_code == 304


def test_cover_cache_deduplicates_concurrent_resizes(tmp_path, monkeypatch):
    import io
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from PIL import Image
    import codetta.core.covers as covers_mod

    buf = io.BytesIO()
    Image.new("RGB", (400, 400), (120, 40, 200)).save(buf, "JPEG")
    big = buf.getvalue()

    real_resize = covers_mod.resize
    calls = 0
    calls_lock = threading.Lock()
    entered = threading.Event()

    def slow_resize(data: bytes, size: int):
        nonlocal calls
        with calls_lock:
            calls += 1
        entered.set()
        time.sleep(0.05)
        return real_resize(data, size)

    monkeypatch.setattr(covers_mod, "resize", slow_resize)
    cache = covers_mod.CoverCache(tmp_path / "cover-cache")

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: cache.get(big, "art\x1fsamehash", 120), range(6)))

    assert calls == 1
    assert all(resized and len(data) < len(big) for data, resized in results)


def test_web_and_subsonic_share_cover_cache_and_skip_folder_cover_reads(tmp_path, monkeypatch):
    import io
    from PIL import Image
    from codetta.core.engine import MetadataEngine

    music = tmp_path / "music"
    cfg = tmp_path / "config"
    (music / "Artist" / "Embedded").mkdir(parents=True)
    (music / "Artist" / "FolderOnly").mkdir(parents=True)
    for name in ("01.flac", "02.flac"):
        shutil.copy2(FIXTURES_DIR / "sample.flac", music / "Artist" / "Embedded" / name)
    shutil.copy2(FIXTURES_DIR / "sample.flac", music / "Artist" / "FolderOnly" / "01.flac")

    buf = io.BytesIO()
    Image.new("RGB", (400, 400), (200, 80, 40)).save(buf, "JPEG")
    cover_bytes = buf.getvalue()

    eng = MetadataEngine()
    for name in ("01.flac", "02.flac"):
        eng.update_artwork(music / "Artist" / "Embedded" / name, cover_bytes)
    eng.update_artwork(music / "Artist" / "FolderOnly" / "01.flac", None)
    (music / "Artist" / "FolderOnly" / "cover.jpg").write_bytes(cover_bytes)

    app = create_app(Settings(music_dir=music, config_dir=cfg, auth=False))
    with TestClient(app) as c:
        c.put("/api/subsonic", json={"enabled": True})
        sub = c.get("/api/subsonic").json()
        # Trigger full index scan synchronously via search
        c.get("/api/search", params={"q": "01"})
        deadline = time.time() + 10
        while c.get("/api/index/status").json().get("scanning") and time.time() < deadline:
            time.sleep(0.05)

        # Warm cache via track 1 on web /api/art
        r1 = c.get("/api/art", params={"path": "Artist/Embedded/01.flac", "size": 120})
        assert r1.status_code == 200 and r1.headers["content-type"] == "image/jpeg"
        cached_files = list((cfg / "cover-cache").glob("*.jpg"))
        assert len(cached_files) == 1

        # Now forbid opening audio files for artwork: track 2 (same art_hash), Subsonic getCoverArt,
        # and the folder-cover-only track must all succeed without calling read_artwork().
        def forbid_read(*args, **kwargs):
            raise AssertionError("read_artwork should not be called on cache hit or folder-cover-only track")

        monkeypatch.setattr(MetadataEngine, "read_artwork", forbid_read)

        r2 = c.get("/api/art", params={"path": "Artist/Embedded/02.flac", "size": 120})
        assert r2.status_code == 200 and r2.content == r1.content

        album_list = c.get("/rest/getAlbumList2", params={"u": "admin", "p": sub["password"], "v": "1.16.1", "c": "test", "f": "json", "type": "alphabeticalByName"}).json()
        albums = album_list["subsonic-response"]["albumList2"]["album"]
        emb_album = next(a for a in albums if any("Embedded" in str(v) for v in a.values()) or a.get("coverArt"))
        rs = c.get("/rest/getCoverArt", params={"u": "admin", "p": sub["password"], "v": "1.16.1", "c": "test", "id": emb_album["coverArt"], "size": 120})
        assert rs.status_code == 200 and rs.content == r1.content
        assert len(list((cfg / "cover-cache").glob("*.jpg"))) == 1

        rf = c.get("/api/art", params={"path": "Artist/FolderOnly/01.flac", "size": 120})
        assert rf.status_code == 200 and rf.headers["content-type"] == "image/jpeg"


def test_listening_play_count_matches_play_history(tmp_path):
    from codetta.core.listening import Listening

    store = Listening(tmp_path / "listening.sqlite3")
    store.add_history([("a.flac", 1000.0), ("b.flac", 2000.0), ("c.flac", 3000.0)], "test")
    assert store.play_count() == 3
    assert store.play_count(since=1500.0, until=2500.0) == len(store.play_history(since=1500.0, until=2500.0)) == 1

