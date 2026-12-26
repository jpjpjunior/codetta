"""Browsing the library, streaming a track and its lyrics."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import time

from fastapi import HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from codetta.core.artwork import sniff_image_type
from codetta.core.health import IMAGE_EXT
from codetta.core.inbox import DISC_FOLDER
from codetta.core.leanstream import lean
from codetta.core.library import is_special, read_lrc
from codetta.core.engine import MetadataError
from codetta.core.library import LibraryPathError
from codetta.core.providers import ProviderError, TrackQuery
from codetta.web.common import (
    MAX_PATH_CHARS,
    STREAM_TYPES,
    BrowseOut,
    Crumb,
    FolderCoversIn,
    TrackOut,
)


def register(app, shared) -> None:
    engine = shared.engine
    folder_out = shared.folder_out
    lib_index = shared.lib_index
    library = shared.library

    @app.post("/api/library/refresh")
    def refresh_library() -> dict:
        """Look at the music folder again now: music added, moved or changed outside Codetta (a file
        manager, a sync) shows up everywhere. Waits for the look (up to half a minute) and says
        what changed; a bigger library carries on in the background."""
        require_library()
        before = lib_index.status().files
        version = lib_index.version
        lib_index.folder_covers.forget()  # cover.jpg files dropped in meanwhile
        lib_index.request_rescan(force=True)
        shared.later("rescan_smart")()  # .nsp files added or changed too
        start = time.monotonic()
        while time.monotonic() - start < 2 and not lib_index.status().scanning and lib_index.version == version:
            time.sleep(0.05)  # until the scan has begun (or finished already, on a small library)
        while time.monotonic() - start < 30 and lib_index.status().scanning:
            time.sleep(0.1)
        status = lib_index.status()
        return {"files": status.files, "added": max(0, status.files - before), "removed": max(0, before - status.files),
                "changed": lib_index.version != version, "done": not status.scanning}

    lrclib = shared.lrclib
    require_connection = shared.require_connection
    require_library = shared.require_library
    to_out = shared.to_out
    tracks_out = shared.tracks_out
    transcoder = shared.transcoder

    @app.get("/api/browse", response_model=BrowseOut)
    def browse(path: str = Query("", max_length=MAX_PATH_CHARS, description="Folder, relative to the music folder")):
        """One folder: its subfolders and the tags of its audio files."""
        require_library()
        listing = library.list_folder(path)
        crumbs = [Crumb(name="Library", path="")]
        parts = listing.path.split("/") if listing.path else []
        for i, part in enumerate(parts):
            crumbs.append(Crumb(name=part, path="/".join(parts[: i + 1])))
        if len(listing.folders) > 16:
            with ThreadPoolExecutor(max_workers=8, thread_name_prefix="codetta-ls") as pool:
                folders_out = list(pool.map(folder_out, listing.folders))
        else:
            folders_out = [folder_out(f) for f in listing.folders]
        return BrowseOut(
            path=listing.path,
            name=crumbs[-1].name,
            breadcrumbs=crumbs,
            folders=folders_out,
            skipped=listing.skipped,
            tracks=tracks_out(listing.files),
        )

    @app.post("/api/folder-covers")
    def folder_covers(body: FolderCoversIn) -> dict:
        """A cover for each folder in the grid: a track inside it with embedded art (from the
        search index, so nothing is read from disk). The page shows it with /api/art."""
        require_library()
        folders = []
        for rel in body.paths:
            try:
                folders.append(library.relative(library.resolve(rel)))  # rejects anything outside the library
            except (LibraryPathError, ValueError):
                continue
        found = lib_index.cover_tracks(f for f in folders if not is_special(f))
        return {"covers": {f: {"path": p, "hash": h} for f, (p, h) in found.items()}}

    @app.get("/api/track", response_model=TrackOut)
    def get_track(path: str = Query(..., max_length=MAX_PATH_CHARS, description="File, relative to the music folder")):
        require_library()
        return to_out(path, engine.load_metadata(library.resolve(path)))

    @app.get("/api/stream", responses={200: {"content": {"audio/*": {}}}, 206: {"description": "Part of the file"}})
    def stream(
        request: Request,
        path: str = Query(..., max_length=MAX_PATH_CHARS, description="File, relative to the music folder"),
        format: str | None = Query(None, max_length=16, description="Optional target format (opus, mp3, aac)"),
        max_bitrate: int = Query(0, ge=0, le=10000, description="Optional max bitrate in kbps (data saver)"),
        offset: float = Query(0.0, ge=0.0, le=86400.0, description="Optional start offset in seconds for transcoded streams"),
    ):
        """The audio for the in-browser player. Supports seeking (HTTP range requests), on-the-fly
        transcoding when requested for unsupported formats or data saver, and lean streaming
        (core/leanstream.py) so FLAC/MP3 files with big embedded covers start sooner."""
        require_library()
        target = library.resolve(path)
        mime = STREAM_TYPES.get(target.suffix.lower())
        if mime is None or not target.is_file():
            raise HTTPException(404, "No such audio file")
        if (format or max_bitrate > 0) and transcoder.ffmpeg:
            suffix = target.suffix.lower().lstrip(".")
            stored = lib_index.stored([path]).get(path)
            file_kbps = int((stored[2].get("bitrate") or 0) / 1000) if stored else 0
            plan = transcoder.plan(format, max_bitrate, suffix, file_kbps, default="mp3")
            if plan is not None:
                chunks = transcoder.stream(target, plan, offset)
                if chunks is not None:
                    return StreamingResponse(chunks, media_type=plan.content_type,
                                             headers={"Cache-Control": "no-store"},
                                             background=BackgroundTask(chunks.close))
        headers = {"Cache-Control": "private, max-age=3600", "Accept-Ranges": "bytes"}
        slim = lean(target)
        if slim is None:
            # The type comes from Codetta's own list (always audio/*), never from the file.
            return FileResponse(target, media_type=mime, content_disposition_type="inline",
                                headers={"Cache-Control": "private, max-age=3600"})
        start, end, partial = 0, slim.size - 1, False
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", (request.headers.get("range") or "").strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), slim.size - 1) if m.group(2) else slim.size - 1
            else:  # the last n bytes
                start = max(0, slim.size - int(m.group(2)))
            if start > end or start >= slim.size:
                return Response(status_code=416, headers={"Content-Range": f"bytes */{slim.size}"})
            partial = True

        def body():
            with target.open("rb") as f:
                for source, pos, length in slim.ranges(start, end):
                    if source == "head":
                        yield slim.head[pos:pos + length]
                        continue
                    f.seek(pos)
                    while length > 0:
                        chunk = f.read(min(length, 256 * 1024))
                        if not chunk:
                            return
                        length -= len(chunk)
                        yield chunk

        headers["Content-Length"] = str(end - start + 1)
        if partial:
            headers["Content-Range"] = f"bytes {start}-{end}/{slim.size}"
        return StreamingResponse(body(), status_code=206 if partial else 200, media_type=mime, headers=headers)

    LRC_LINE = re.compile(r"^\s*\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]")

    WORD_TIMES = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>")
    timed = lambda text: sum(1 for line in text.splitlines() if LRC_LINE.match(line)) >= 2  # noqa: E731

    @app.get("/api/lyrics")
    def get_lyrics(path: str = Query(..., max_length=MAX_PATH_CHARS, description="File, relative to the music folder")) -> dict:
        """The track's lyrics for the player: the lyrics tag, or the ``.lrc`` file next to it (as
        Navidrome reads them) when the tag is empty or only the file is timed. ``synced`` when
        it's timed LRC; ``words`` when it times each word too (enhanced LRC: ``<00:12.34>word``)."""
        require_library()
        target = library.resolve(path)
        text, source = "", None
        try:
            text = "\n".join(engine.load_metadata(target).tags.get("lyrics", [])).strip()
            source = "tag" if text else None
        except (MetadataError, OSError):
            pass
        if not text or not timed(text):  # a timed file beats plain words in the tag: it can follow the song
            try:
                beside = read_lrc(target)
                if beside and (not text or timed(beside)):
                    text, source = beside, "file"
            except OSError:
                pass
        synced = timed(text)
        return {"lyrics": text, "source": source, "synced": synced, "words": synced and bool(WORD_TIMES.search(text))}

    @app.get("/api/lyrics/lookup")
    def lyrics_lookup(path: str = Query(..., max_length=MAX_PATH_CHARS, description="File, relative to the music folder")) -> dict:
        """Look up lyrics for a track on LRCLIB (sends artist, title, album and length only).
        Returns a suggestion; nothing is written."""
        require_connection("lyrics")
        require_library()
        meta = engine.load_metadata(library.resolve(path))
        first = lambda key: (meta.tags.get(key) or [""])[0].strip()
        artist = first("artist") or first("albumartist")
        title = first("title")
        if not artist or not title:
            raise HTTPException(422, "Add the artist and title first, so the right song can be found.")
        try:
            result = lrclib.lyrics(TrackQuery(artist=artist, title=title, album=first("album"), duration=meta.duration))
        except ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        return {"found": result is not None, "result": result.to_dict() if result else None}

    # --- Album booklets, scans & liner notes (Roon-style) -----------------------------------

    EXTRA_TEXT_EXT = {".txt", ".log", ".nfo", ".md"}
    EXTRA_SUBDIRS = {"scans", "artwork", "art", "booklet", "booklets", "covers", "images", "liner notes", "scans & art"}
    EXTRA_IMAGE_MAX = 20 * 1024 * 1024
    EXTRA_PDF_MAX = 50 * 1024 * 1024
    EXTRA_TEXT_MAX = 1 * 1024 * 1024

    def _extra_rank(kind: str, stem: str) -> tuple[int, int, str]:
        s = stem.casefold()
        if kind == "pdf":
            return (0, 0 if ("booklet" in s or "liner" in s) else 1, s)
        if kind == "image":
            for i, word in enumerate(("cover", "folder", "front", "back", "inlay", "disc", "cd", "booklet", "page")):
                if word in s:
                    return (1, i, s)
            return (1, 99, s)
        return (2, 0 if any(w in s for w in ("liner", "info", "readme", "notes")) else 1, s)

    @app.get("/api/album/extras")
    def album_extras(folder: str = Query(..., max_length=MAX_PATH_CHARS, description="Album folder, relative to the music folder")) -> dict:
        """Booklets (PDF), artwork scans (front, back, disc, pages) and liner notes/logs inside an album folder."""
        require_library()
        try:
            root = library.resolve(folder)
        except (LibraryPathError, ValueError) as exc:
            raise HTTPException(404, "Not an album folder") from exc
        if not root.is_dir():
            raise HTTPException(404, "Not an album folder")

        dirs: list[tuple[Path, str]] = [(root, "")]
        try:
            with os.scandir(root) as entries:
                for e in entries:
                    if e.name.startswith(".") or not e.is_dir():
                        continue
                    low = e.name.casefold()
                    if low in EXTRA_SUBDIRS or DISC_FOLDER.match(e.name):
                        dirs.append((Path(e.path), e.name))
        except OSError:
            pass

        items: list[tuple[tuple[int, int, str], dict]] = []
        seen_paths: set[str] = set()
        for d, prefix in dirs:
            try:
                with os.scandir(d) as entries:
                    for e in entries:
                        if e.name.startswith(".") or not e.is_file():
                            continue
                        ext = Path(e.name).suffix.lower()
                        if ext == ".pdf":
                            kind, limit = "pdf", EXTRA_PDF_MAX
                        elif ext in IMAGE_EXT:
                            kind, limit = "image", EXTRA_IMAGE_MAX
                        elif ext in EXTRA_TEXT_EXT:
                            kind, limit = "text", EXTRA_TEXT_MAX
                        else:
                            continue
                        try:
                            size = e.stat().st_size
                        except OSError:
                            continue
                        if size <= 0 or size > limit:
                            continue
                        rel = library.relative(Path(e.path))
                        if rel in seen_paths:
                            continue
                        seen_paths.add(rel)
                        label = f"{prefix}/{e.name}" if prefix else e.name
                        items.append((_extra_rank(kind, Path(e.name).stem),
                                      {"name": e.name, "label": label, "path": rel, "kind": kind, "size": size}))
            except OSError:
                continue

        items.sort(key=lambda pair: (pair[0], pair[1]["label"].casefold()))
        out = [item for _, item in items[:60]]
        return {"items": out}

    @app.get("/api/album/extra")
    def album_extra(path: str = Query(..., max_length=MAX_PATH_CHARS, description="Extra file inside an album folder")):
        """Serve a validated album extra (image scan, PDF booklet, or plain-text liner notes/log)."""
        require_library()
        try:
            file = library.resolve(path)
        except (LibraryPathError, ValueError) as exc:
            raise HTTPException(404, "File not found") from exc
        name = Path(path).name
        ext = Path(path).suffix.lower()
        if name.startswith(".") or not file.is_file():
            raise HTTPException(404, "File not found")
        try:
            size = file.stat().st_size
        except OSError as exc:
            raise HTTPException(404, "File not found") from exc

        if ext in IMAGE_EXT:
            if size > EXTRA_IMAGE_MAX:
                raise HTTPException(413, "That picture is too large (max 20 MB)")
            data = file.read_bytes()
            mime = sniff_image_type(data)
            if not mime:
                raise HTTPException(415, "That file isn't a picture Codetta can open")
            return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})

        if ext == ".pdf":
            if size > EXTRA_PDF_MAX:
                raise HTTPException(413, "That PDF is too large (max 50 MB)")
            with file.open("rb") as fh:
                head = fh.read(5)
            if head != b"%PDF-":
                raise HTTPException(415, "That file isn't a PDF Codetta can open")
            return FileResponse(file, media_type="application/pdf", filename=name, content_disposition_type="inline",
                                headers={"Cache-Control": "private, max-age=3600"})

        if ext in EXTRA_TEXT_EXT:
            if size > EXTRA_TEXT_MAX:
                raise HTTPException(413, "That text file is too large (max 1 MB)")
            raw = file.read_bytes()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("cp1252", errors="replace")
            return Response(text, media_type="text/plain; charset=utf-8", headers={"Cache-Control": "private, max-age=3600"})

        raise HTTPException(404, "File not found")
