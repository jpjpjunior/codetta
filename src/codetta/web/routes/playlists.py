"""Playlists as files (saved for other players, imported from the library) and from Spotify."""
from __future__ import annotations

import contextlib
import hashlib
import logging
import posixpath
import threading

from fastapi import HTTPException

from codetta.core import playlistcovers
from codetta.core.artwork import MAX_ART_BYTES
from codetta.core.library import LibraryPathError, is_special
from codetta.core.playlistfiles import (
    MAX_FILE_BYTES,
    PLAYLIST_EXT,
    PlaylistFiles,
    SongMatcher,
    decode,
    find_files,
    parse,
    picture_beside,
    resolve_entries,
    written_by_codetta,
)
from codetta.web.common import PlaylistFilesIn, PlaylistFolderIn, SpotifyImportIn

log = logging.getLogger("codetta")
SYNC_SECONDS = 3.0  # how soon a changed playlist reaches its file


def register(app, shared) -> None:
    lib_index = shared.lib_index
    library = shared.library
    listening = shared.listening
    require_library = shared.require_library
    files = PlaylistFiles(shared.settings.config_dir / "playlist-files.json")

    # --- Saving playlists as .m3u8 files ------------------------------------------------------

    def extinf(paths: list[str]):
        known = lib_index.stored(list(dict.fromkeys(paths)))

        def info(path: str):
            hit = known.get(path)
            if not hit:
                return None
            t = hit[2]
            tags = t.get("tags") or {}
            artist, title = (tags.get("artist") or [""])[0], (tags.get("title") or [""])[0]
            label = f"{artist} - {title}" if artist and title else title or posixpath.basename(path)
            return int(round(t.get("duration") or 0)) or -1, label
        return info

    def sync() -> int:
        if files.folder is None or not library.exists():
            return 0
        playlists = listening.playlists()
        try:
            return files.sync(library.root, playlists, extinf([p for pl in playlists for p in pl.paths]))
        except OSError as exc:
            log.warning("Couldn't save playlists as files: %s", exc)
            return 0

    # --- A picture beside a playlist's file is its cover ("Rock.jpeg" next to "Rock.m3u8") ----------

    def picture_file(rel: str | None):
        """The file, if it's one Codetta reads: inside the library, and no bigger than a cover may be."""
        with contextlib.suppress(OSError, ValueError, LibraryPathError):
            target = library.resolve(rel) if rel else None
            if target is not None and target.is_file() and 0 < target.stat().st_size <= MAX_ART_BYTES:
                return target
        return None

    def playlist_file_cover(pl):
        """(key, file) of the picture beside the file this playlist is saved to. The files are the owner's:
        a listener's playlist with the same number isn't theirs."""
        if files.folder is None or listening.hub.get() is not listening.hub.owner:
            return "", None
        target = picture_file(files.picture(library.root, pl))
        if target is None:
            return "", None
        st = target.stat()
        return "pf" + hashlib.sha256(repr((target.name, st.st_mtime_ns, st.st_size)).encode()).hexdigest()[:20], target

    shared.share(playlist_file_cover=playlist_file_cover)

    syncer = {"version": None, "stop": threading.Event(), "thread": None}

    def keep_in_sync() -> None:
        while not syncer["stop"].wait(SYNC_SECONDS) and files.folder is not None:
            version = (listening.version, files.folder)
            if version != syncer["version"]:
                syncer["version"] = version
                sync()

    def start() -> None:
        """Only while saving is on (it starts again when it's switched on)."""
        if files.folder is None or (syncer["thread"] and syncer["thread"].is_alive()):
            return
        syncer["stop"].clear()
        syncer["thread"] = threading.Thread(target=keep_in_sync, name="codetta-playlist-files", daemon=True)
        syncer["thread"].start()

    app.state.playlist_files_start = start
    app.state.playlist_files_stop = syncer["stop"].set

    def settings_out() -> dict:
        return {"folder": files.folder, "on": files.folder is not None, "files": len(files.written)}

    @app.get("/api/playlist-files/settings")
    def get_playlist_file_settings() -> dict:
        return settings_out()

    @app.put("/api/playlist-files/settings")
    def put_playlist_file_settings(body: PlaylistFolderIn) -> dict:
        """Save every playlist as an .m3u8 file in this library folder ("" is the top), or stop (null)."""
        require_library()
        folder = None if body.folder is None else body.folder.strip().strip("/")
        if folder is not None:
            try:
                if is_special(folder):
                    raise LibraryPathError("That's one of Codetta's own folders")
                target = library.resolve(folder)
                if target.exists() and not target.is_dir():
                    raise LibraryPathError("That's a file, not a folder")
            except LibraryPathError as exc:
                raise HTTPException(422, f"Choose a folder inside your music folder: {exc}") from exc
        with files.lock:
            if folder != files.folder:
                files.remove_all(library.root)  # the old place (or saving switched off)
                files.folder = folder
            try:
                files.save()
                written = sync() if folder is not None else 0
            except OSError as exc:
                raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        syncer["version"] = (listening.version, files.folder)
        start()
        return settings_out() | {"written": written}

    # --- Importing playlist files found in the library ------------------------------------------

    def tail_finder():
        """A song by the end of its path ("Album/01 Song.flac"), for absolute paths from elsewhere."""
        by_tail: dict[str, str] = {}
        for path in lib_index.iter_paths():
            parts = path.casefold().split("/")
            for n in (2, 3, 4):
                if len(parts) >= n:
                    by_tail.setdefault("/".join(parts[-n:]), path)
        return lambda tail: by_tail.get(tail.casefold())

    def exists(rel: str) -> bool:
        try:
            return library.resolve(rel).is_file()
        except (LibraryPathError, ValueError):
            return False

    def read_playlist(rel: str, known) -> dict:
        if not rel.lower().endswith(PLAYLIST_EXT) or is_special(rel):
            raise ValueError("only .m3u and .m3u8 files in your library are playlists")
        target = library.resolve(rel)
        if target.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("too big to be a playlist")
        text = decode(target.read_bytes(), rel)
        name, entries = parse(text)
        found, missing = resolve_entries(entries, rel, exists, known)
        return {"path": rel, "name": name or posixpath.splitext(posixpath.basename(rel))[0],
                "entries": len(entries), "found": found, "missing": missing, "ours": written_by_codetta(text)}

    def found_files() -> list[dict]:
        require_library()
        skip = [files.folder] if files.folder else []
        rels = [r for r in find_files(library.root, skip) if not (files.folder == "" and "/" not in r)]
        known = tail_finder()
        out = []
        for rel in rels:
            try:
                p = read_playlist(rel, known)
            except (OSError, ValueError, LibraryPathError):
                continue
            if p["ours"]:
                continue  # a file Codetta wrote (an old saving folder): it's already a playlist here
            pid = files.imported.get(rel)
            p["imported"] = pid if pid is not None and listening.playlist(pid) else None
            out.append(p)
        return out

    @app.get("/api/playlist-files")
    def list_playlist_files() -> dict:
        """.m3u / .m3u8 files in the library, and how many of their songs are here."""
        return {"files": [{"path": p["path"], "name": p["name"], "entries": p["entries"], "found": len(p["found"]),
                           "missing": p["missing"][:50], "imported": p["imported"]} for p in found_files()]}

    @app.post("/api/playlist-files/import")
    def import_playlist_files(body: PlaylistFilesIn) -> dict:
        """Make each file a playlist (again: an earlier import of the same file is replaced)."""
        require_library()
        known = tail_finder()
        made = []
        for rel in dict.fromkeys(body.paths):
            try:
                p = read_playlist(rel, known)
            except (OSError, ValueError, LibraryPathError) as exc:
                raise HTTPException(422, f"Couldn't read {rel}: {exc}") from exc
            pid = files.imported.get(rel)
            if pid is not None and listening.replace_playlist(pid, p["found"]):
                pass
            else:
                pid = listening.create_playlist(p["name"], p["found"])
            files.imported[rel] = pid
            beside = picture_file(picture_beside(rel, library.root))
            if beside is not None and pid not in listening.playlist_cover_keys():  # one chosen in Codetta stays
                with contextlib.suppress(OSError, playlistcovers.CoverError):
                    listening.set_playlist_cover(pid, playlistcovers.own(beside.read_bytes()))
            made.append({"path": rel, "id": pid, "name": p["name"], "songs": len(p["found"]), "missing": len(p["missing"])})
        try:
            files.save()
        except OSError:
            pass  # a later import makes a second copy instead of replacing: not worth failing for
        return {"playlists": made}

    # --- Spotify --------------------------------------------------------------------------------

    @app.post("/api/playlists/spotify")
    def import_spotify(body: SpotifyImportIn) -> dict:
        """Playlists from a Spotify data export (the page reads the files and sends the songs):
        each song matched in the library by artist and title. ``preview`` makes nothing."""
        require_library()
        matcher = SongMatcher(lib_index.iter_tracks())
        names = {pl.name.casefold() for pl in listening.playlists()}
        out = []
        for pl in body.playlists:
            found, missing = [], []
            for t in pl.tracks:
                path = matcher.find(t.title, t.artist, t.album)
                (found.append(path) if path else missing.append({"title": t.title, "artist": t.artist, "album": t.album}))
            name = " ".join(pl.name.split()) or "Spotify playlist"
            item = {"name": name, "songs": len(pl.tracks), "found": len(found), "missing": missing}
            if not body.preview and found:
                if name.casefold() in names:
                    name = f"{name} (Spotify)"
                item["id"] = listening.create_playlist(name, found)
                item["name"] = name
                names.add(name.casefold())
            out.append(item)
        return {"playlists": out}
