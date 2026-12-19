"""Organize: rename and move files from their tags."""
from __future__ import annotations

from fastapi import HTTPException

from codetta.core.library import is_special
from codetta.core.engine import MetadataError
from codetta.core.library import LibraryPathError, TooManyFilesError, audio_files
from codetta.core.patterns import function_list
from codetta.core.organize import (
    DEFAULT_PATTERN,
    Move,
    PatternError,
    Source,
    apply_moves,
    check_pattern,
    load_pattern,
    plan_moves,
    render,
    save_pattern,
    sound_of,
)
from codetta.core.organize import (
    PRESETS as ORGANIZE_PRESETS,
)
from codetta.web.common import MAX_ORGANIZE, OrganizeIn, PatternIn, _name, _unique


def register(app, shared) -> None:
    activity = shared.activity
    art_cache = shared.art_cache
    engine = shared.engine
    lib_index = shared.lib_index
    library = shared.library
    lidarr = shared.lidarr
    require_library = shared.require_library
    settings = shared.settings

    pattern_file = settings.config_dir / "organize.json"

    def organize_plan(body: OrganizeIn) -> tuple[str, list[Move]]:
        require_library()
        try:
            pattern = check_pattern(body.pattern) if body.pattern is not None else load_pattern(pattern_file)
        except PatternError as exc:
            raise HTTPException(422, str(exc)) from exc
        if body.folder is not None:
            try:
                rels = audio_files(library, body.folder, body.recursive, MAX_ORGANIZE)
            except TooManyFilesError as exc:
                raise HTTPException(422, str(exc)) from exc
        else:
            rels = _unique(body.paths)
        own = library.own_folders()
        lib_roots = {f["name"] for f in own}
        ro_roots = {f["name"] for f in own if not f["writable"]}
        writable_roots = {f["name"] for f in own if f["writable"]}
        target_lib = (body.library or "").strip().strip("/")
        if target_lib:
            if target_lib not in lib_roots:
                raise HTTPException(422, f"There's no library called “{target_lib}”.")
            if target_lib not in writable_roots:
                raise HTTPException(409, "That library is read-only.")
        sources, errors = [], []
        for rel in rels:
            try:
                meta = engine.load_metadata(library.resolve(rel))
                top = rel.split("/", 1)[0] if "/" in rel else ""
                src_lib = target_lib or (top if top in lib_roots else "")
                sources.append(Source(rel, meta.tags, meta.format or "", src_lib, sound_of(meta)))
            except (MetadataError, LibraryPathError, OSError) as exc:
                errors.append(Move(rel, rel, "error", str(exc)))
        moves = plan_moves(library.resolve, sources, pattern, library_roots=lib_roots)
        for m in moves:
            if m.status == "move" and (library.in_readonly_library(m.src, ro_roots) or library.in_readonly_library(m.dst, ro_roots)):
                m.status, m.reason = "error", "That library is read-only, so it stays where it is"
            elif m.status == "move" and lidarr.names_files(m.src):
                m.status, m.reason = "lidarr", "Lidarr names the files in its folders, so it stays where it is"
        return pattern, moves + errors

    @app.get("/api/organize/settings")
    def organize_settings() -> dict:
        return {"pattern": load_pattern(pattern_file), "default": DEFAULT_PATTERN,
                "presets": [{"name": n, "pattern": p} for n, p in ORGANIZE_PRESETS],
                "functions": function_list()}

    @app.put("/api/organize/settings")
    def save_organize_settings(body: PatternIn) -> dict:
        try:
            save_pattern(pattern_file, body.pattern)
        except PatternError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        return organize_settings()

    @app.post("/api/organize/example")
    def organize_example(body: PatternIn) -> dict:
        """What the pattern makes of a sample track (for the live example while typing)."""
        try:
            check_pattern(body.pattern)
        except PatternError as exc:
            return {"ok": False, "error": library.message(exc)}
        own = library.own_folders()
        sample_lib = next((f["name"] for f in own if f["writable"]), own[0]["name"]) if own else ""
        sample = Source("Some Folder/track.flac", {
            "albumartist": ["Kōsei Mori"], "artist": ["Kōsei Mori"], "album": ["Northern Signal"],
            "title": ["Harbour Lights"], "tracknumber": ["3/10"], "discnumber": ["2/2"], "date": ["2021-04-09"],
            "genre": ["Ambient"], "label": ["Low Orbit Records"], "releasetype": ["album"],
            "catalognumber": ["LOR-014"],
        }, "flac", sample_lib)
        return {"ok": True, "single": render(body.pattern, sample, False), "multi": render(body.pattern, sample, True)}

    @app.post("/api/organize/preview")
    def organize_preview(body: OrganizeIn) -> dict:
        """Where each file would go. Nothing is moved."""
        pattern, moves = organize_plan(body)
        counts = {k: sum(m.status == k for m in moves) for k in ("move", "same", "keep", "lidarr", "conflict", "error")}
        return {"pattern": pattern, "counts": counts, "extras": sum(len(m.companions) for m in moves),
                "moves": [m.to_dict() for m in moves]}

    @app.post("/api/organize/apply")
    def organize_apply(body: OrganizeIn) -> dict:
        """Rename and move the files (and their extras). One undoable activity entry."""
        pattern, moves = organize_plan(body)
        lib_roots = [f["name"] for f in library.own_folders()]
        results = apply_moves(library.resolve, moves, library_roots=lib_roots)
        moved = [pair for r in results if r.ok for pair in r.moved]
        ok = [r for r in results if r.ok]
        failed = [r for r in results if not r.ok]
        if results:
            target = _name(ok[0].dst) if len(ok) == 1 else f"{len(ok)} songs"
            message = (f"Organized {target}" if not failed else
                       f"Organized {len(ok)} of {len(results)} songs" if ok else "Couldn't organize the songs")
            activity.add(
                "organize", message, ok=not failed,
                files=[r.dst for r in ok] + [r.src for r in failed],
                changes=[{"key": "location", "old": ok[0].src, "new": ok[0].dst}] if len(ok) == 1 else
                        [{"key": "pattern", "old": "", "new": pattern}],
                errors=[{"path": r.src, "error": r.error or ""} for r in failed],
                undo={"type": "moves", "moves": [list(p) for p in moved]} if moved else None,
            )
        lib_index.mark_dirty([p for pair in moved for p in pair if not is_special(p)])  # the index covers the library only
        art_cache.clear()
        return {
            "moved": len(ok), "failed": len(failed), "extras": len(moved) - len(ok),
            "results": [{"src": r.src, "dst": r.dst, "ok": r.ok, "error": r.error} for r in results],
            # Not attempted: the name is taken (maybe a duplicate) or the file couldn't be read.
            "held": [{"src": m.src, "dst": m.dst, "status": m.status, "reason": m.reason} for m in moves
                     if m.status in ("conflict", "error", "keep", "lidarr")],
        }

    shared.share(organize_apply=organize_apply, organize_preview=organize_preview, pattern_file=pattern_file)
