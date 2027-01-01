"""Writing per-file changes, undo and the activity log."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from fastapi import HTTPException, Query

from codetta.core.library import is_special
from codetta.core.engine import MetadataError
from codetta.core.library import DELETED, LibraryPathError
from codetta.core.undo import undo_change


def register(app, shared) -> None:
    activity = shared.activity
    art_cache = shared.art_cache
    art_store = shared.art_store
    engine = shared.engine
    lib_index = shared.lib_index
    library = shared.library
    require_library = shared.require_library

    def apply_per_file(per_file: dict[str, dict], message: str, *,
                       expected_tags: dict[str, dict[str, list[str]]] | None = None) -> tuple[list[str], list[dict]]:
        """Write different tag changes to each file (safe writes, a few at once) and log them as
        one undoable activity entry. Returns (files done, failures)."""
        undo_files: dict = {}

        def one(item):
            rel, changes = item
            try:
                target = library.resolve(rel)
                was: dict = {}
                after = engine.update_tags(target, changes, before=was, batch=wb,
                                           expected_tags=expected_tags.get(rel) if expected_tags is not None else None).tags
                before = was["tags"]
                keys = {k.lower() for k in changes}
                diff = [k for k in keys if before.get(k, []) != after.get(k, [])]
                if diff:
                    undo_files[rel] = {"before": {k: before.get(k, []) for k in diff},
                                       "after": {k: after.get(k, []) for k in diff}}
                return rel, None
            except (MetadataError, LibraryPathError, OSError) as exc:
                return rel, library.message(exc)

        items = list(per_file.items())
        with engine.batch() as wb:  # each folder is flushed once, at the end
            if len(items) >= 2:
                with ThreadPoolExecutor(max_workers=4, thread_name_prefix="codetta-write") as pool:
                    results = list(pool.map(one, items))
            else:
                results = [one(i) for i in items]
        done = [r for r, e in results if e is None]
        failed = [{"path": r, "error": e} for r, e in results if e is not None]
        # What really changed, read back from the files: "Rock; Pop", "" for removed, "various" when it differs.
        keys = sorted({k for f in undo_files.values() for k in f["after"]})

        def shown(side: str, key: str) -> str:
            values = {"; ".join(f[side].get(key, [])) for f in undo_files.values() if key in f[side]}
            return values.pop() if len(values) == 1 else "various"

        activity.add(
            "edit", message if not failed else f"{message.split(':')[0]}: changed {len(done)} of {len(items)} songs",
            ok=not failed, files=done + [f["path"] for f in failed],
            changes=[{"key": k, "old": shown("before", k), "new": shown("after", k)} for k in keys],
            errors=failed, undo={"type": "tags", "files": undo_files} if undo_files else None,
        )
        lib_index.mark_dirty(done)
        return done, failed

    undo_lock = threading.Lock()  # one undo at a time: a double tap can't run the same undo twice

    @app.post("/api/activity/{entry_id}/undo")
    def undo(entry_id: int) -> dict:
        """Reverse a logged change. Files edited again since are left alone."""
        require_library()
        with undo_lock:
            return undo_locked(entry_id)

    def hand_back(record: dict, moves: list) -> None:
        """A replaced album is back: so are its favourites, plays and playlist places, from wherever the
        copy that took over is now (in the library, or back in the inbox)."""
        back = {b for _, b in moves}
        heirs = [h for h in record.get("heirs") or [] if h[2] in back]
        if heirs:
            for store in shared.listening_hub.all():
                store.move([(at, old) for new, src, old in heirs for at in (new, src)])
                for now, was in record.get("albums") or []:
                    store.move_album(now, was)

    def undo_locked(entry_id: int) -> dict:
        entry = activity.get(entry_id)
        if entry is None:
            raise HTTPException(404, "That change is no longer in Activity")
        if not entry.get("undo"):
            raise HTTPException(422, "This change can't be undone")
        if activity.is_undone(entry_id):
            raise HTTPException(409, "This change has already been undone")
        try:
            outcome = undo_change(engine, library.resolve, art_store, entry["undo"])
        except LibraryPathError as exc:  # e.g. it moved files in the inbox, and there's no inbox folder now
            raise HTTPException(409, f"This change can't be undone any more: {exc}") from exc
        lib_index.mark_dirty(r.path for r in outcome.results if r.ok)
        # Files moved back (an Organize, alone or with the tags its tagger scripts wrote): the index follows both ends.
        rev = outcome.reverse or {}
        moves = [m for part in (rev.get("parts") or [rev]) if isinstance(part, dict) and part.get("type") == "moves"
                 for m in part.get("moves") or []]
        if moves:
            lib_index.mark_dirty(p for pair in moves for p in pair if not is_special(p))
            art_cache.clear()
        hand_back(entry["undo"], moves)
        done = [r for r in outcome.results if r.ok]
        skipped = [r for r in outcome.results if r.skipped]
        failed = [r for r in outcome.results if not r.ok and not r.skipped]
        # A match from Deezer / iTunes / Discogs (no MusicBrainz IDs in the files): its catalog match
        # follows the tags, so undoing it makes the album unmatched again, and redoing it matched.
        rstore = getattr(shared, "refresh_store", None)
        if done and rstore is not None:
            paths = [r.path for r in done]
            if entry.get("kind") == "musicbrainz" and isinstance(entry.get("catalog"), dict):
                rstore.forget_catalog_paths(paths)
            elif entry.get("kind") == "undo" and entry.get("undoes") is not None:
                orig = activity.get(entry["undoes"]) or {}
                cat = orig.get("catalog")
                if isinstance(cat, dict) and cat.get("release") and cat.get("source"):
                    rstore.record_catalog_match(paths, str(cat["release"]), str(cat["source"]))
        n = len(outcome.results)
        # Name the original change, however many times it's been undone/redone.
        what = entry.get("root_message") or entry["message"]
        redo = entry.get("kind") == "undo" and not entry.get("redo")
        verb = "Redid" if redo else "Undid"
        if not done:
            message = f"Couldn't {'redo' if redo else 'undo'} “{what}”"
        elif len(done) == n:
            message = f"{verb} “{what}”"
        else:
            message = f"{verb} “{what}” on {len(done)} of {n} files"
        if done:
            activity.add(
                "undo", message, ok=not failed,
                files=[r.path for r in done],
                changes=[{"key": c["key"], "old": c["new"], "new": c["old"]} for c in entry.get("changes", [])
                         if c.get("old") != "various"],
                errors=[{"path": r.path, "error": r.error or ""} for r in skipped + failed],
                undo=outcome.reverse, undoes=entry_id,
                extra={"root_message": what, "redo": redo},
            )
        return {
            "message": message,
            "undone": len(done), "skipped": len(skipped), "failed": len(failed),
            "results": [{"path": r.path, "ok": r.ok, "skipped": r.skipped, "error": r.error} for r in outcome.results],
        }

    # --- Activity -------------------------------------------------------------------------

    @app.get("/api/activity")
    def get_activity(limit: int = Query(50, ge=1, le=500), after_id: int = Query(0, ge=0)) -> list[dict]:
        """Recent changes, newest first. Pass ``after_id`` to get only newer ones."""
        return activity.recent(limit=limit, after_id=after_id)

    def whereabouts(files: list[str]) -> tuple[str, bool]:
        """The folder an entry is about (the one its files share), and whether it can be opened now."""
        plain = []
        for f in files:
            parts = f.split("/")
            if parts[0] == DELETED:
                parts = parts[2:]  # "@deleted/<when>/…": where it was
            elif is_special(f):
                return "", False
            plain.append(parts[:-1])
        if not plain:
            return "", False
        shared_parts = plain[0]
        for p in plain[1:]:
            n = next((i for i, (a, b) in enumerate(zip(shared_parts, p, strict=False)) if a != b), min(len(shared_parts), len(p)))
            shared_parts = shared_parts[:n]
        folder = "/".join(shared_parts)
        try:
            return folder, bool(folder) and library.resolve(folder).is_dir()
        except (LibraryPathError, OSError, ValueError):
            return folder, False

    @app.get("/api/activity/page")
    def activity_page(group: Literal["", "tags", "covers", "files", "imports", "problems"] = "",
                      q: str = Query("", max_length=200), limit: int = Query(50, ge=1, le=1000)) -> dict:
        """The Activity page: filtered and searched, each entry with the folder it's about."""
        out = activity.page(group, q, limit)
        for e in out["entries"]:
            e["folder"], e["here"] = whereabouts(e["files"])
        return out

    shared.share(apply_per_file=apply_per_file, undo=undo)
