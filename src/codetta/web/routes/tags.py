"""Raw tags, library search, saving tags and album art."""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from codetta.core.artwork import is_damaged, sniff_image_type
from codetta.core.engine import MetadataError
from codetta.core.health import IMAGE_EXT
from codetta.core.inbox import DISC_FOLDER
from codetta.core.index import parse_query
from codetta.core.library import LibraryPathError
from codetta.core.rawtags import read_raw
from codetta.core.undo import sha256
from codetta.core.tagmap import is_tag_supported
from codetta.web.common import (
    MAX_PATH_CHARS,
    MAX_PATHS_PER_REQUEST,
    ArtInfo,
    ClauseOut,
    Crumb,
    SearchInfo,
    SearchOut,
    UpdateIn,
    UpdateResult,
    _log_art,
    _log_edit,
    _to_track_out,
    _unique,
)


FOLDER_IMAGE_MAX = 20 * 1024 * 1024  # the same limit as art the page sends
COVER_NAMES = ("cover", "folder", "front", "album", "albumart")


def _cover_rank(stem: str) -> int:
    """cover/folder/front come before scans and booklet pages."""
    s = stem.casefold()
    for i, name in enumerate(COVER_NAMES):
        if s == name:
            return i
    return len(COVER_NAMES) + (0 if any(n in s for n in COVER_NAMES) else 1)


RANK_LIMIT = 20_000  # songs: a broader search keeps library order


def register(app, shared) -> None:
    activity = shared.activity
    art_store = shared.art_store
    engine = shared.engine
    lib_index = shared.lib_index
    library = shared.library
    require_library = shared.require_library
    to_out = shared.to_out
    settings = shared.settings

    @app.get("/api/track/raw")
    def get_track_raw(path: str = Query(..., max_length=MAX_PATH_CHARS, description="File, relative to the music folder")) -> dict:
        """Advanced mode: every stored field exactly as the file has it (read-only)."""
        require_library()
        return read_raw(engine, library.resolve(path))

    def best_first(words: str):
        """A search's songs by how well they match the words typed (core/suggest.py: the title first,
        then the artist, album and file name), then by plays, then in library order. A very broad
        search (over RANK_LIMIT songs) keeps library order: ranking it would only slow it down."""
        def order(paths: list[str]) -> list[str]:
            if len(paths) > RANK_LIMIT:
                return paths
            try:
                cat = shared.music_catalog.get()
            except Exception:  # noqa: BLE001 - no catalogue yet: library order
                return paths
            from codetta.core.subsonic import make_id
            from codetta.core.suggest import song_rank
            listening = getattr(shared, "listening", None)
            plays = {p: m.plays for p, m in listening.marks().get("s", {}).items()} if listening is not None else {}
            score = {}
            for p in paths:
                song = cat.songs.get(make_id("s", p))
                tags = (song.track.get("tags") or {}) if song else {}
                score[p] = (round(song_rank(words, tags, p), 2), plays.get(p, 0))
            return sorted(paths, key=lambda p: (-score[p][0], -score[p][1]))  # stable: library order breaks ties
        return order

    @app.get("/api/search", response_model=SearchOut)
    def search(
        q: str = Query(..., max_length=500, description='e.g. "genre: rap, hip-hop artist: drake" or plain words'),
        limit: int = Query(500, ge=1, le=MAX_PATHS_PER_REQUEST),
    ):
        """Search the whole library by tag. Commas mean "or"; clauses and words must all match."""
        require_library()
        query = parse_query(q, lib_index.has_key)
        refresh_store = getattr(shared, "refresh_store", None)
        catalog_matched = refresh_store.matched_catalog_paths() if refresh_store is not None else None
        tracks, total = lib_index.search(
            query, limit,
            order=best_first(" ".join(query.words)) if query.words else None,
            matched_paths=catalog_matched,
        )
        lib_index.request_rescan()  # pick up music added outside Codetta (in the background)
        status = lib_index.status()
        return SearchOut(
            path="", name="Search", breadcrumbs=[Crumb(name="Library", path="")], folders=[], tracks=tracks,
            search=SearchInfo(
                query=q, words=query.words, total=total, indexing=not status.ready, indexed=status.files,
                clauses=[ClauseOut(key=c.key, label=c.label, values=c.values) for c in query.clauses if c.values],
            ),
        )

    @app.patch("/api/tracks", response_model=list[UpdateResult])
    def update_tracks(body: UpdateIn):
        """Apply the same tag changes to one or more files.

        Each file succeeds or fails on its own; check ``ok`` per result.
        """
        require_library()
        before: dict[str, dict[str, list[str]]] = {}  # for the activity log

        paths = _unique(body.paths)
        # A tag edit never touches the embedded cover: reuse what the index knows about it
        # instead of opening every file once more just to hash its picture again.
        known_art = {p: (t.get("art"),) for p, (_, _, t) in lib_index.stored(paths).items()} if paths else {}

        def write(rel: str) -> UpdateResult:
            skipped: list[str] = []
            try:
                target = library.resolve(rel)
                was: dict = {}
                changes = body.changes
                if body.skip_unsupported:
                    fmt = engine.load_metadata(target).format or ""
                    skipped = sorted(k for k in changes if not is_tag_supported(fmt, k))
                    changes = {k: v for k, v in changes.items() if k not in skipped}
                    if not changes:
                        return UpdateResult(path=rel, ok=False, skipped=skipped,
                                            error=f"A {fmt.upper()} file can't store any of these tags")
                meta = engine.update_tags(target, changes, before=was, batch=wb)  # safe write: copy, check, swap
                before[rel] = was["tags"]
                if rel in known_art:
                    try:
                        mtime = target.stat().st_mtime_ns
                    except OSError:
                        mtime = None
                    out = _to_track_out(rel, meta, mtime)
                    art = known_art[rel][0]
                    out.art = ArtInfo(**art) if art else None
                    return UpdateResult(path=rel, ok=True, track=out, skipped=skipped)
                return UpdateResult(path=rel, ok=True, track=to_out(rel, meta), skipped=skipped)
            except (MetadataError, LibraryPathError, OSError) as exc:
                return UpdateResult(path=rel, ok=False, error=library.message(exc))

        with engine.batch() as wb:  # each album folder is flushed once, at the end
            if len(paths) >= 2:
                # Most of a safe write is waiting for the disk, so a few at once is ~1.6x faster
                # (more on hard drives). Each file still has its own lock and its own safe write.
                with ThreadPoolExecutor(max_workers=4, thread_name_prefix="codetta-write") as pool:
                    results = list(pool.map(write, paths))
            else:
                results = [write(rel) for rel in paths]
        keys = {k.lower() for k in body.changes}
        undo_files = {}
        for r in results:
            if r.ok and r.path in before:
                b = {k: before[r.path].get(k, []) for k in keys}
                a = {k: r.track.tags.get(k, []) for k in keys}
                changed = [k for k in keys if b[k] != a[k]]
                if changed:
                    undo_files[r.path] = {"before": {k: b[k] for k in changed}, "after": {k: a[k] for k in changed}}
        _log_edit(activity, body.changes, results, before,
                  undo={"type": "tags", "files": undo_files} if undo_files else None)
        lib_index.mark_dirty(r.path for r in results if r.ok)
        return results

    # --- Album art ---------------------------------------------------------------------

    covers = shared.cover_cache  # shared in memory and on disk with the music apps' covers

    def folder_cover(rel: str) -> tuple[bytes | None, str]:
        """The picture a song without a cover inside uses (cover.jpg…), and a stamp that changes with it."""
        found = lib_index.folder_covers.for_track(rel)
        if not found:
            return None, ""
        try:
            data = library.resolve(found["file"]).read_bytes()
        except (OSError, LibraryPathError):
            return None, ""
        return data, found["hash"]

    shared.share(folder_cover=folder_cover)

    def _folder_art_response(path: str, size: int | None) -> Response:
        if size:
            found = lib_index.folder_covers.for_track(path)
            if found:
                small = covers.cached(f"folderart\x1f{found['hash']}", size)
                if small is not None:
                    return Response(small, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})
        data, stamp = folder_cover(path)
        if data is None:
            raise HTTPException(404, "This song has no cover")
        mime = sniff_image_type(data)
        if not mime:
            raise HTTPException(404, "This song has no cover")
        if size:
            small, resized = covers.get(data, f"folderart\x1f{stamp}", size)
            if resized:
                return Response(small, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})
        return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.get("/api/art", responses={200: {"content": {"image/jpeg": {}, "image/png": {}}}})
    def get_art(path: str = Query(..., max_length=MAX_PATH_CHARS, description="File, relative to the music folder"),
                size: int | None = Query(None, ge=16, le=2000, description="Scaled to fit this many pixels (thumbnails)")):
        """The track's embedded cover image (404 if it has none). With ``size``, a smaller copy, made once
        and kept in the cover cache: a list of 34 px thumbnails shouldn't download 2,000 px covers."""
        require_library()
        song = library.resolve(path)
        key = None
        try:
            st = song.stat()
        except OSError:
            raise HTTPException(404, "This song has no cover") from None
        meta = lib_index.art_meta(path)
        fresh = meta is not None and meta[:2] == (st.st_mtime_ns, st.st_size)
        if fresh and meta[2] is None:  # index verified no embedded art at this (mtime, size): skip reading the audio file
            return _folder_art_response(path, size)
        if size:
            key = f"art\x1f{meta[2]}" if (fresh and meta[2]) else f"art\x1f{path}\x1f{st.st_mtime_ns}"
            small = covers.cached(key, size)
            if small is not None:  # made before: the audio file isn't even opened
                return Response(small, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})
        art = engine.read_artwork(song)
        if art is None:  # nothing inside the song: its folder's cover.jpg (core/foldercovers.py)
            return _folder_art_response(path, size)
        if key and sniff_image_type(art.data):
            small, resized = covers.get(art.data, key, size)
            if resized:
                return Response(small, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})
        # The type is decided from the image's actual bytes, never from what the
        # file claims ("image/jpeg" holding HTML, "text/html", SVG...). Anything
        # that isn't a real JPEG/PNG/WebP/GIF is sent as a download, so a
        # booby-trapped file can never run a script inside Codetta.
        mime = sniff_image_type(art.data)
        if mime:
            return Response(art.data, media_type=mime, headers={"Cache-Control": "private, max-age=31536000, immutable"})
        return Response(art.data, media_type="application/octet-stream", headers={
            "Content-Disposition": 'attachment; filename="cover.bin"', "Cache-Control": "no-store"})

    @app.get("/api/art/folder")
    def folder_images(path: str = Query(..., max_length=MAX_PATH_CHARS, description="A track, relative to the music folder")) -> dict:
        """Pictures saved next to a track (cover.jpg, folder.png...), and in the album folder above a
        disc folder, so the editor can offer one as the track's art. Usual cover names first."""
        require_library()
        song = library.resolve(path)
        folders = [song.parent]
        if DISC_FOLDER.match(song.parent.name) and song.parent != library.resolve(""):
            folders.append(song.parent.parent)
        found = []
        for folder in folders:
            try:
                with os.scandir(folder) as entries:
                    for e in entries:
                        if (not e.name.startswith(".") and Path(e.name).suffix.lower() in IMAGE_EXT
                                and e.is_file() and 0 < e.stat().st_size <= FOLDER_IMAGE_MAX):
                            found.append((Path(e.path), e.stat().st_size))
            except OSError:
                continue
        found.sort(key=lambda f: (_cover_rank(f[0].stem), f[0].name.casefold()))
        return {"images": [{"name": f.name if f.parent == song.parent else f"../{f.name}",
                            "path": library.relative(f), "size": size} for f, size in found[:12]]}

    @app.get("/api/art/file", responses={200: {"content": {"image/jpeg": {}, "image/png": {}}}})
    def folder_image(path: str = Query(..., max_length=MAX_PATH_CHARS, description="A picture, relative to the music folder")):
        """A picture file from the library (one /api/art/folder listed), to preview or use as art."""
        require_library()
        file = library.resolve(path)
        if Path(path).suffix.lower() not in IMAGE_EXT or Path(path).name.startswith("."):
            raise HTTPException(404, "That isn't a picture")
        try:
            if file.stat().st_size > FOLDER_IMAGE_MAX:
                raise HTTPException(413, "That picture is too large (max 20 MB)")
            data = file.read_bytes()
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError) as exc:
            raise HTTPException(404, "That picture isn't there any more") from exc
        except OSError as exc:
            raise HTTPException(500, library.message(exc)) from exc
        mime = sniff_image_type(data)
        if not mime:  # never sent as anything the browser might run
            raise HTTPException(415, "That file isn't a picture Codetta can open")
        return Response(data, media_type=mime, headers={"Cache-Control": "private, no-cache"})

    @app.put("/api/art", response_model=list[UpdateResult])
    async def set_art(request: Request, path: list[str] = Query(..., description="One or more files")):
        """Embed the request body (a JPEG or PNG image) as album art in each file."""
        require_library()
        if len(path) > MAX_PATHS_PER_REQUEST:
            raise HTTPException(422, f"Too many files in one request (max {MAX_PATHS_PER_REQUEST})")
        image = await request.body()  # size already capped by GuardMiddleware
        if sniff_image_type(image) in ("image/jpeg", "image/png") and await run_in_threadpool(is_damaged, image):
            raise HTTPException(422, "That picture is damaged or incomplete. Try another copy of it.")
        return await run_in_threadpool(_change_art, _unique(path), image)

    @app.delete("/api/art", response_model=list[UpdateResult])
    def delete_art(path: list[str] = Query(..., description="One or more files")):
        """Remove all embedded pictures from each file."""
        require_library()
        if len(path) > MAX_PATHS_PER_REQUEST:
            raise HTTPException(422, f"Too many files in one request (max {MAX_PATHS_PER_REQUEST})")
        return _change_art(_unique(path), None)

    def _change_art(paths: list[str], image: bytes | None) -> list[UpdateResult]:
        def apply_one(rel: str):
            try:
                target = library.resolve(rel)
                old = engine.read_artwork(target)
                meta_box: dict = {}
                written = engine.update_artwork(target, image, batch=wb, after=meta_box)
                try:
                    kept = (rel, art_store.save(old.data if old else None))
                except OSError:
                    kept = None  # couldn't keep a copy of the old cover: this change just won't be undoable
                    # (never "before: null", which would mean the song had no cover, so Undo would strip it)
                meta = meta_box.get("meta") or engine.load_metadata(target)
                try:
                    mtime = target.stat().st_mtime_ns
                except OSError:
                    mtime = None
                out = _to_track_out(rel, meta, mtime)
                if written is not None:
                    out.art = ArtInfo(hash=sha256(written.data)[:16], width=written.width, height=written.height)
                else:
                    found = lib_index.folder_covers.for_track(rel)
                    if found:
                        out.art = ArtInfo(**found)
                return UpdateResult(path=rel, ok=True, track=out), written, old is not None, kept
            except (MetadataError, LibraryPathError, OSError) as exc:
                return UpdateResult(path=rel, ok=False, error=library.message(exc)), None, False, None

        with engine.batch() as wb:  # each album folder is flushed once, before the change is logged
            if len(paths) >= 2:
                with ThreadPoolExecutor(max_workers=4, thread_name_prefix="codetta-art") as pool:
                    outcomes = list(pool.map(apply_one, paths))
            else:
                outcomes = [apply_one(rel) for rel in paths]

        results = [o[0] for o in outcomes]
        art = next((o[1] for o in outcomes if o[1] is not None), None)
        had_art = sum(1 for o in outcomes if o[2])
        undo_files = {}
        try:
            after_hash = art_store.save(art.data if art else None)
            for o in outcomes:
                if o[3] is not None:
                    rel, before_hash = o[3]
                    if before_hash != after_hash:
                        undo_files[rel] = {"before": before_hash, "after": after_hash}
        except OSError:
            pass
        _log_art(activity, image is not None, art, had_art, results,
                 undo={"type": "art", "files": undo_files} if undo_files else None)
        lib_index.mark_dirty(r.path for r in results if r.ok)
        return results

    shared.share(set_art=set_art)
