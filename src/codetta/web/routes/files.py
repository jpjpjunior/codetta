"""One file or folder at a time (move, rename, delete), importing and Recently deleted."""
from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Iterable
from pathlib import Path

from urllib.parse import quote

from fastapi import HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse

from codetta.core.library import is_special
from codetta.core import importer, trash
from codetta.core.archive import Prepared, folder_files, selection_files, zip_size, zip_stream
from codetta.core.fileinfo import file_info, folder_info
from codetta.core.library import DELETED, LibraryPathError
from codetta.core.organize import SIDECAR_SUFFIXES, Move, apply_moves, safe_name
from codetta.web.common import (
    MAX_PATH_CHARS,
    FileRenameIn,
    FilesIn,
    FilesMoveIn,
    FolderRenameIn,
    ImportDoneIn,
    OrganizeIn,
    TrashIn,
    _unique,
)


def register(app, shared) -> None:
    activity = shared.activity
    art_cache = shared.art_cache
    engine = shared.engine
    inbox = shared.inbox
    inbox_start = shared.inbox_start
    lib_index = shared.lib_index
    library = shared.library
    organize_apply = shared.organize_apply
    rename_folder = shared.rename_folder
    require_library = shared.require_library
    settings = shared.settings

    def _join(folder: str, name: str) -> str:
        return f"{folder}/{name}" if folder else name

    def _parent(rel: str) -> str:
        return rel.rsplit("/", 1)[0] if "/" in rel else ""

    def entry_moves(rel: str, new_rel: str) -> list[Move]:
        """Moves that put a file (with its .lrc) or a whole folder at ``new_rel``."""
        src = library.resolve(rel)
        if src.is_dir():
            moves = []
            for dirpath, _, names in os.walk(src):
                for n in sorted(names):
                    r = library.relative(Path(dirpath) / n)
                    moves.append(Move(r, new_rel + r[len(rel):], "move"))
            return moves
        if not src.is_file():
            raise HTTPException(404, f"“{rel.rsplit('/', 1)[-1]}” isn't there any more.")
        m = Move(rel, new_rel, "move")
        src_stem, dst_stem = os.path.splitext(rel)[0], os.path.splitext(new_rel)[0]
        for suffix in SIDECAR_SUFFIXES:  # lyrics files follow their song
            if library.resolve(src_stem + suffix).is_file() and not os.path.lexists(library.resolve(dst_stem + suffix)):
                m.companions.append((src_stem + suffix, dst_stem + suffix))
        return [m]

    def run_moves(moves: list[Move], kind: str, message: str, changes: list[dict], keep: Iterable[str] = ()) -> dict:
        """Do the moves (nothing is ever overwritten), log them as one undoable entry, refresh.
        ``keep``: folders that stay even when this empties them."""
        results = apply_moves(library.resolve, moves, library_roots=library.library_roots(), keep=keep)
        pairs = [p for r in results if r.ok for p in r.moved]
        failed = [r for r in results if not r.ok]
        if pairs:
            activity.add(kind, message, ok=not failed, files=[b for _, b in pairs], changes=changes,
                         errors=[{"path": r.src, "error": r.error or ""} for r in failed],
                         undo={"type": "moves", "moves": [list(p) for p in pairs]})
            refresh_store = getattr(shared, "refresh_store", None)
            if refresh_store is not None:
                refresh_store.rename_catalog_paths(pairs)
        lib_index.mark_dirty([p for pair in pairs for p in pair if not is_special(p)])
        art_cache.clear()
        return {"moved": len([r for r in results if r.ok]), "failed": len(failed),
                "errors": [{"path": r.src, "error": r.error or ""} for r in failed][:20]}

    def library_entries(paths: list[str]) -> list[str]:
        rels = [p.strip().strip("/") for p in _unique(paths)]
        for rel in rels:
            if not rel or is_special(rel):
                raise HTTPException(422, "Choose files or folders inside your music folder.")
            library.resolve(rel)  # rejects anything outside the library
        return rels

    @app.post("/api/files/move")
    def move_entries(body: FilesMoveIn) -> dict:
        """Move files and folders into another folder (like Organize: nothing is overwritten, one undo)."""
        require_library()
        to = body.to.strip().strip("/")
        if is_special(to) or not library.resolve(to).is_dir():
            raise HTTPException(404, "That folder isn't there any more.")
        ro = library.readonly_roots()
        if library.in_readonly_library(to, ro):
            raise HTTPException(409, "That library is read-only.")
        moves = []
        rels = library_entries(body.paths)
        for rel in rels:
            if library.is_library_root(rel):
                raise HTTPException(422, "A mounted or linked library folder can't be moved.")
            if library.in_readonly_library(rel, ro):
                raise HTTPException(409, "That library is read-only.")
            if to == rel or to.startswith(rel + "/"):
                raise HTTPException(422, "A folder can't go inside itself.")
            if _parent(rel) != to:
                moves += entry_moves(rel, _join(to, rel.rsplit("/", 1)[-1]))
        where = f"“{to.rsplit('/', 1)[-1]}”" if to else "the top of your library"
        what = f"“{rels[0].rsplit('/', 1)[-1]}”" if len(rels) == 1 else f"{len(rels)} items"
        if not moves:
            return {"moved": 0, "failed": 0, "errors": []}
        return run_moves(moves, "organize", f"Moved {what} to {where}", [{"key": "folder", "old": _parent(rels[0]), "new": to}],
                         keep=map(_parent, rels))  # the folder it was in stays, even empty: you're probably looking at it

    @app.post("/api/files/rename")
    def rename_entry(body: FileRenameIn) -> dict:
        """Rename one file (its extension stays; its .lrc follows). Folders use /api/folders/rename."""
        require_library()
        (rel,) = library_entries([body.path])
        if library.is_library_root(rel):
            raise HTTPException(422, "A mounted or linked library folder can't be renamed.")
        if library.in_readonly_library(rel):
            raise HTTPException(409, "That library is read-only.")
        src = library.resolve(rel)
        if src.is_dir():
            return rename_folder(FolderRenameIn(path=rel, name=body.name))
        ext = src.suffix
        stem = body.name.strip()
        if ext and stem.lower().endswith(ext.lower()):
            stem = stem[: -len(ext)]
        if not stem.strip().strip("."):
            raise HTTPException(422, "Give the file a name.")
        new_name = safe_name(stem) + ext
        new_rel = _join(_parent(rel), new_name)
        if new_rel == rel:
            return {"path": rel, "moved": 0, "failed": 0, "errors": []}
        target = library.resolve(new_rel)
        if os.path.lexists(target) and not (new_rel.casefold() == rel.casefold() and target.samefile(src)):
            raise HTTPException(409, f"There's already a file called “{new_name}” here.")
        out = run_moves(entry_moves(rel, new_rel), "organize", f"Renamed “{src.name}” to “{new_name}”",
                        [{"key": "name", "old": src.name, "new": new_name}])
        return {"path": new_rel if out["moved"] else rel, **out}

    @app.post("/api/files/delete")
    def delete_entries(body: FilesIn) -> dict:
        """Move files and folders to "Recently deleted" (kept 30 days in the config folder).
        Nothing is erased: Activity can put them back."""
        require_library()
        # The folder they were in stays, even empty: an artist whose last album went is still there.
        rels = library_entries(body.paths)
        return delete_paths(rels, keep_folders=[_parent(r) for r in rels])

    def delete_paths(rels: list[str], message: str | None = None, keep: Iterable[str] = (), keep_folders: Iterable[str] = ()) -> dict:
        """Move these (checked) library paths to Recently deleted, as one undoable Activity entry.
        A lyrics file stays when a song in ``keep`` shares its name (an MP3 next to its FLAC).
        ``keep_folders`` stay even when this empties them."""
        ro = library.readonly_roots()
        for rel in rels:
            if library.is_library_root(rel):
                raise HTTPException(422, "A mounted or linked library folder can't be deleted.")
            if library.in_readonly_library(rel, ro):
                raise HTTPException(409, "That library is read-only.")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        moves = [m for rel in rels for m in entry_moves(rel, f"{DELETED}/{stamp}/{rel}")]
        kept_stems = {os.path.splitext(k)[0] for k in keep}
        for m in moves:
            m.companions = [(a, b) for a, b in m.companions if os.path.splitext(a)[0] not in kept_stems]
        what = f"“{rels[0].rsplit('/', 1)[-1]}”" if len(rels) == 1 else f"{len(rels)} items"
        out = run_moves(moves, "delete", message or f"Deleted {what} (in Recently deleted for 30 days)",
                        [{"key": "location", "old": _parent(rels[0]), "new": "(recently deleted)"}], keep=keep_folders)
        hollow = [rel for rel in rels if library.resolve(rel).is_dir() and not any(m.src.startswith(rel + "/") for m in moves)]
        for rel in rels:  # a deleted folder's empty subfolders go too
            src = library.resolve(rel)
            if src.is_dir():
                for dirpath, _, _ in sorted(os.walk(src), key=lambda x: -len(x[0])):
                    with contextlib.suppress(OSError):
                        os.rmdir(dirpath)
        for rel in hollow:  # nothing in it to set aside: undo makes the folder again
            if not library.resolve(rel).exists():
                activity.add("delete", f"Deleted the empty folder “{rel.rsplit('/', 1)[-1]}”", undo={"type": "folder", "path": rel, "made": False})
                lib_index.mark_dirty([rel])
        return out

    @app.get("/api/files/info")
    def entry_info(path: str = Query(..., max_length=MAX_PATH_CHARS, description="File or folder, relative to the music folder")) -> dict:
        """Get info: format, quality, size and dates of a file, or what a folder holds."""
        require_library()
        target = library.resolve(path)
        info = folder_info(target) if target.is_dir() else file_info(engine, target)
        return {"path": path.strip("/"), **info}

    prepared = Prepared()

    def attachment(name: str) -> str:
        ascii_name = "".join(c if c.isascii() and c.isprintable() and c not in '"\\' else "_" for c in name)
        return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"

    @app.get("/api/files/download")
    def download_file(path: str = Query(..., max_length=MAX_PATH_CHARS, description="File, relative to the music folder")):
        """Download one file as it is (its tags and cover included)."""
        require_library()
        (rel,) = library_entries([path])
        target = library.resolve(rel)
        if not target.is_file() or target.is_symlink():
            raise HTTPException(404, "That file isn't there any more.")
        return FileResponse(target, headers={"Content-Disposition": attachment(target.name), "Cache-Control": "no-store"})

    @app.post("/api/files/zip")
    def prepare_zip(body: FilesIn) -> dict:
        """Get a selection (tracks and folders) ready to download as one .zip; the answer has its link."""
        require_library()
        rels = library_entries(body.paths)
        files, name = selection_files([(rel, library.resolve(rel)) for rel in rels], SIDECAR_SUFFIXES)
        if not files:
            raise HTTPException(422, "There's nothing in that selection to zip up.")
        token = prepared.add(files, name)
        return {"url": f"/api/files/zip/{token}", "name": name, "files": len(files), "size": zip_size(files)}

    @app.get("/api/files/zip/{token}")
    def download_zip(token: str):
        """The .zip prepared by POST /api/files/zip (the link works for 10 minutes)."""
        found = prepared.get(token)
        if not found:
            raise HTTPException(404, "That download link has expired. Start the download again.")
        files, name = found
        return StreamingResponse(zip_stream(files), media_type="application/zip",
                                 headers={"Content-Disposition": attachment(name), "Cache-Control": "no-store"})

    @app.get("/api/folders/zip")
    def zip_folder(path: str = Query(..., max_length=MAX_PATH_CHARS, description="Folder, relative to the music folder")):
        """Download a folder as a .zip (streamed: nothing is written to disk, files stored as they are)."""
        require_library()
        rel = path.strip().strip("/")
        if not rel:
            raise HTTPException(422, "Pick a folder to zip up (not the whole library).")
        try:
            target = library.resolve(rel)
        except LibraryPathError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not target.is_dir():
            raise HTTPException(404, "That folder isn't there any more.")
        files = folder_files(target)
        if not files:
            raise HTTPException(422, "That folder is empty, so there's nothing to zip up.")
        name = (target.name or "Music") + ".zip"
        headers = {"Content-Disposition": attachment(name),
                   "X-Codetta-Zip-Files": str(len(files)), "X-Codetta-Zip-Bytes": str(zip_size(files)),
                   "Cache-Control": "no-store"}
        return StreamingResponse(zip_stream(files), media_type="application/zip", headers=headers)

    # --- Import: music added from your computer or phone ----------------------------------------

    def import_root(batch: str, to: str | None = None) -> str:
        """Where an import lands: the inbox (matched and filed like new music) or "Imported"; or, for a
        quick import, the folder ``to`` itself (as they are: no matching, nothing moved after)."""
        if not importer.BATCH_RE.match(batch):
            raise HTTPException(422, "That import isn't valid.")
        if to is not None:
            folder = to.strip().strip("/")
            if not folder:
                raise HTTPException(422, "Open the folder to put the music in first (an artist's or an album's).")
            try:
                ok = not is_special(folder) and library.resolve(folder).is_dir()
            except LibraryPathError:
                ok = False
            if not ok:
                raise HTTPException(404, "That folder isn't there any more.")
            if library.in_readonly_library(folder):
                raise HTTPException(409, "That library is read-only.")
            return folder
        base = inbox.settings.folder
        try:
            usable = bool(base) and library.resolve(base).is_dir()
        except LibraryPathError:
            usable = False
        return f"{base if usable else 'Imported'}/Import {batch}"

    @app.put("/api/import")
    async def import_file(request: Request, batch: str = Query(..., max_length=40),
                          path: str = Query(..., max_length=MAX_PATH_CHARS, description="The file's name, or its path inside the folder you picked"),
                          to: str | None = Query(None, max_length=MAX_PATH_CHARS, description="Quick import: straight into this library folder")) -> dict:
        """Add one file (the request body), streamed to disk. Names are cleaned and nothing is overwritten."""
        require_library()
        root = import_root(batch, to)
        try:
            parts = importer.clean_parts(path)
            target = await importer.receive_stream(library.resolve(root), parts, request.stream())
        except importer.ImportError_ as exc:
            raise HTTPException(413 if "bigger" in str(exc) else 422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(507 if getattr(exc, "errno", None) == 28 else 500, f"Couldn't save it: {exc.strerror or exc}") from exc
        return {"path": library.relative(target), "audio": importer.is_audio(target.name)}

    @app.post("/api/import/done")
    def import_done(body: ImportDoneIn) -> dict:
        """The import is complete: log it (undo sends it to Recently deleted), then hand the music to
        the inbox, or organize it in the library."""
        require_library()
        root = import_root(body.batch, body.to)
        rels = []
        for p in _unique(body.paths):
            try:
                if p.startswith(root + "/") and library.resolve(p).is_file():
                    rels.append(p)
            except LibraryPathError:
                continue
        if not rels:
            raise HTTPException(422, "Nothing from this import arrived.")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        audio = [r for r in rels if importer.is_audio(r)]
        what = f"Imported {len(rels)} file{'s' if len(rels) != 1 else ''}" + (f" into {root.rsplit('/', 1)[-1]}" if body.to is not None else "")
        activity.add("import", what, files=rels,
                     changes=[{"key": "location", "old": "", "new": root}],
                     undo={"type": "moves", "moves": [[f"{DELETED}/{stamp}/{r}", r] for r in rels]})
        if body.to is not None:  # a quick import: where it was dropped, as it is
            lib_index.mark_dirty(rels)
            return {"files": len(rels), "audio": len(audio), "where": "here", "folder": root}
        if root.startswith(inbox.settings.folder + "/") and inbox.settings.folder:
            inbox.sync(library)
            inbox_start()
            return {"files": len(rels), "audio": len(audio), "where": "inbox", "folder": root}
        lib_index.mark_dirty(rels)
        org = organize_apply(OrganizeIn(paths=audio)) if audio else {"moved": 0, "held": []}
        taken = sum(1 for h in org["held"] if h["status"] == "conflict")
        return {"files": len(rels), "audio": len(audio), "where": "library", "folder": root,
                "organized": org["moved"], "stayed": len(org["held"]),
                "stayed_taken": taken, "stayed_untagged": len(org["held"]) - taken}  # untagged or unreadable

    # --- Recently deleted -------------------------------------------------------------------------

    deleted_root = settings.config_dir / "deleted"

    @app.get("/api/deleted")
    def recently_deleted() -> dict:
        """What's in Recently deleted, newest first, with how long each is kept."""
        require_library()
        items = trash.batches(deleted_root)
        return {"items": items, "files": sum(i["files"] for i in items), "size": sum(i["size"] for i in items),
                "keep_days": trash.KEEP_DAYS}

    @app.post("/api/deleted/restore")
    def restore_deleted(body: TrashIn) -> dict:
        """Put items back where they were (never over a file that has taken their place)."""
        require_library()
        moves = []
        for bid in _unique(body.ids):
            try:
                d = trash.batch_dir(deleted_root, bid)
            except ValueError as exc:
                raise HTTPException(404, str(exc)) from exc
            for dirpath, _, names in os.walk(d):
                for n in names:
                    inside = (Path(dirpath) / n).relative_to(d).as_posix()
                    moves.append(Move(f"{DELETED}/{bid}/{inside}", inside, "move"))
        if not moves:
            return {"moved": 0, "failed": 0, "errors": [], **recently_deleted()}
        out = run_moves(moves, "organize", f"Put back {len(moves)} file{'s' if len(moves) != 1 else ''} from Recently deleted",
                        [{"key": "location", "old": "(recently deleted)", "new": moves[0].dst.rsplit("/", 1)[0]}])
        for bid in body.ids:  # tidy the emptied folders
            with contextlib.suppress(OSError, ValueError):
                d = trash.batch_dir(deleted_root, bid)
                for dirpath, _, _ in sorted(os.walk(d), key=lambda x: -len(x[0])):
                    with contextlib.suppress(OSError):
                        os.rmdir(dirpath)
        return {**out, **recently_deleted()}

    @app.post("/api/deleted/erase")
    def erase_deleted(body: TrashIn) -> dict:
        """Delete items for good: the one change that can't be undone. ``confirm`` must be the
        number of files, typed by you."""
        require_library()
        dirs = []
        for bid in _unique(body.ids):
            try:
                dirs.append((bid, trash.batch_dir(deleted_root, bid)))
            except ValueError as exc:
                raise HTTPException(404, str(exc)) from exc
        total = sum(trash.count_files(d) for _, d in dirs)
        if body.confirm != total:
            raise HTTPException(409, f"To delete for good, confirm the number of files ({total}).")
        gone = 0
        for bid, _ in dirs:
            try:
                gone += trash.erase(deleted_root, bid)
            except (ValueError, OSError) as exc:
                raise HTTPException(500, f"Couldn't delete it: {exc}") from exc
        activity.add("erase", f"Permanently deleted {gone} file{'s' if gone != 1 else ''} from Recently deleted",
                     changes=[{"key": "location", "old": "(recently deleted)", "new": "(gone)"}])
        return {"erased": gone, **recently_deleted()}

    shared.share(run_moves=run_moves, delete_paths=delete_paths, library_entries=library_entries)
