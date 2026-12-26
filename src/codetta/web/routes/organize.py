"""Organize: rename and move files from their tags."""
from __future__ import annotations

from fastapi import HTTPException

from codetta.core.library import is_special
from codetta.core.engine import MetadataError
from codetta.core.library import LibraryPathError, TooManyFilesError, audio_files
from codetta.core.patterns import function_list
from codetta.core.tagmap import is_tag_supported
from codetta.core.organize import (
    DEFAULT_PATTERN,
    Move,
    PatternError,
    Source,
    album_key,
    apply_moves,
    check_pattern,
    enabled_scripts,
    load_pattern,
    load_tagger_scripts,
    save_tagger_scripts,
    with_tagger_scripts,
    plan_moves,
    render,
    save_pattern,
    script_changes,
    sound_of,
)
from codetta.core.organize import (
    PRESETS as ORGANIZE_PRESETS,
)
from codetta.web.common import MAX_ORGANIZE, OrganizeIn, PatternIn, TaggerRunIn, TaggerScriptsIn, _name, _unique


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
    scripts_file = settings.config_dir / "tagger-scripts.json"

    def organize_plan(body: OrganizeIn) -> tuple[str, list[Move], list[Source]]:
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
        moves = plan_moves(library.resolve, sources, pattern, library_roots=lib_roots, scripts=enabled_scripts(scripts_file))
        for m in moves:
            if m.status == "move" and (library.in_readonly_library(m.src, ro_roots) or library.in_readonly_library(m.dst, ro_roots)):
                m.status, m.reason = "error", "That library is read-only, so it stays where it is"
            elif m.status == "move" and lidarr.names_files(m.src):
                m.status, m.reason = "lidarr", "Lidarr names the files in its folders, so it stays where it is"
        return pattern, moves + errors, sources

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

    @app.get("/api/tagger-scripts")
    def tagger_scripts() -> dict:
        """Picard's tagger scripts, pasted in as they are: run on each song before the naming pattern (so
        their %_hidden% values and $set_a/$get_a work in it), and by Run tagger scripts on the files."""
        return {"scripts": load_tagger_scripts(scripts_file)}

    @app.put("/api/tagger-scripts")
    def save_tagger(body: TaggerScriptsIn) -> dict:
        try:
            return {"scripts": save_tagger_scripts(scripts_file, [x.model_dump() for x in body.scripts])}
        except PatternError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc

    @app.post("/api/tagger-scripts/run")
    def run_tagger_scripts(body: TaggerRunIn) -> dict:
        """What the tagger scripts that are on change in each song's tags; with ``dry_run`` false, write it
        (the safe write, one Activity entry, one undo)."""
        require_library()
        scripts = enabled_scripts(scripts_file)
        if not scripts:
            raise HTTPException(422, "Turn on a tagger script first (Settings → Library → Tagger scripts).")
        if body.folder is not None:
            try:
                rels = audio_files(library, body.folder, body.recursive, MAX_ORGANIZE)
            except TooManyFilesError as exc:
                raise HTTPException(422, str(exc)) from exc
        else:
            rels = _unique(body.paths)
        ro = {f["name"] for f in library.own_folders() if not f["writable"]}
        sources, errors = [], []
        for rel in rels:
            try:
                meta = engine.load_metadata(library.resolve(rel))
                sources.append(Source(rel, meta.tags, meta.format or "", "", sound_of(meta)))
            except (MetadataError, LibraryPathError, OSError) as exc:
                errors.append({"path": rel, "error": library.message(exc)})
        planned = []
        for before, after in zip(sources, with_tagger_scripts(sources, scripts), strict=True):
            changes = {k: after.tags.get(k) for k in set(before.tags) | set(after.tags) if before.tags.get(k) != after.tags.get(k)}
            if changes:
                planned.append((before.rel, changes, before.tags))
        if body.dry_run:
            return {"changes": [{"path": rel, "changes": c} for rel, c, _ in planned], "errors": errors, "files": len(rels)}
        undo, done = {}, []
        with engine.batch() as wb:
            for rel, changes, old in planned:
                if library.in_readonly_library(rel, ro):
                    errors.append({"path": rel, "error": "That library is read-only."})
                    continue
                try:
                    meta = engine.update_tags(library.resolve(rel), changes, batch=wb)  # safe write: copy, check, swap
                except (MetadataError, LibraryPathError, OSError) as exc:
                    errors.append({"path": rel, "error": library.message(exc)})
                    continue
                undo[rel] = {"before": {k: old.get(k, []) for k in changes}, "after": {k: meta.tags.get(k, []) for k in changes}}
                done.append(rel)
        if done or errors:
            activity.add("edit", f"Ran tagger scripts on {len(done)} song{'s' if len(done) != 1 else ''}", ok=not errors,
                         files=done, errors=errors, undo={"type": "tags", "files": undo} if undo else None,
                         changes=[{"key": "tagger scripts", "old": "", "new": ", ".join(it["name"] for it in load_tagger_scripts(scripts_file) if it["on"])}])
        lib_index.mark_dirty(done)
        return {"changed": len(done), "errors": errors, "files": len(rels)}

    @app.post("/api/organize/preview")
    def organize_preview(body: OrganizeIn) -> dict:
        """Where each file would go. Nothing is moved."""
        pattern, moves, sources = organize_plan(body)
        counts = {k: sum(m.status == k for m in moves) for k in ("move", "same", "keep", "lidarr", "conflict", "error")}
        # With tagger scripts on, Organize writes what they change in the tags too (#48): say how many it touches.
        scripts = enabled_scripts(scripts_file)
        retag = 0
        if scripts:
            moving = {m.src for m in moves if m.status in ("move", "same")}
            albums: dict = {}
            run: dict = {}
            retag = sum(1 for s in sources if s.rel in moving and script_changes(scripts, s, albums.setdefault(album_key(s), {}), run))
        return {"pattern": pattern, "counts": counts, "extras": sum(len(m.companions) for m in moves),
                "retag": retag, "moves": [m.to_dict() for m in moves]}

    def write_script_tags(rels: list[str], errors: list) -> dict:
        """Write what the tagger scripts that are on change in these songs (where they are now): the safe
        write, each. Returns the undo record's files (before/after per song); problems go in ``errors``."""
        scripts = enabled_scripts(scripts_file)
        if not scripts or not rels:
            return {}
        undo: dict = {}
        albums: dict = {}
        run: dict = {}
        with engine.batch() as wb:
            for rel in rels:
                try:
                    meta = engine.load_metadata(library.resolve(rel))
                    src = Source(rel, meta.tags, meta.format or "", "", sound_of(meta))
                    changes = script_changes(scripts, src, albums.setdefault(album_key(src), {}), run)
                    changes = {k: v for k, v in changes.items() if is_tag_supported(meta.format or "", k)}
                    if not changes:
                        continue
                    after = engine.update_tags(library.resolve(rel), {k: (v or None) for k, v in changes.items()}, batch=wb).tags
                except (MetadataError, LibraryPathError, OSError) as exc:
                    errors.append({"path": rel, "error": library.message(exc)})
                    continue
                undo[rel] = {"before": {k: meta.tags.get(k, []) for k in changes}, "after": {k: after.get(k, []) for k in changes}}
        return undo

    @app.post("/api/organize/apply")
    def organize_apply(body: OrganizeIn) -> dict:
        """Rename and move the files (and their extras). One undoable activity entry."""
        pattern, moves, _ = organize_plan(body)
        lib_roots = [f["name"] for f in library.own_folders()]
        results = apply_moves(library.resolve, moves, library_roots=lib_roots)
        moved = [pair for r in results if r.ok for pair in r.moved]
        ok = [r for r in results if r.ok]
        failed = [r for r in results if not r.ok]
        # Tagger scripts named the files from the tags as they leave them; now those tags go in the files
        # too, as Picard writes them when it saves (#48), so the folder and the tags always agree.
        failed_writes: list[dict] = []
        # (songs already where the pattern puts them too: their tags still follow the scripts)
        tag_undo = write_script_tags([r.dst for r in ok] + [m.src for m in moves if m.status == "same"], failed_writes)
        parts = ([{"type": "tags", "files": tag_undo}] if tag_undo else []) + ([{"type": "moves", "moves": [list(p) for p in moved]}] if moved else [])
        undo = None if not parts else parts[0] if len(parts) == 1 else {"type": "multi", "parts": parts}  # undone: the tags, then the moves
        if results or tag_undo:
            if results:
                target = _name(ok[0].dst) if len(ok) == 1 else f"{len(ok)} songs"
                message = (f"Organized {target}" if not failed else
                           f"Organized {len(ok)} of {len(results)} songs" if ok else "Couldn't organize the songs")
            else:  # every song already in its place: only the tagger scripts changed something
                message = f"Ran tagger scripts on {len(tag_undo)} song{'s' if len(tag_undo) != 1 else ''} while organizing"
            changes = ([{"key": "location", "old": ok[0].src, "new": ok[0].dst}] if len(ok) == 1 else
                       [{"key": "pattern", "old": "", "new": pattern}])
            if tag_undo:
                changes.append({"key": "tagger scripts", "old": "", "new": f"{len(tag_undo)} song{'s' if len(tag_undo) != 1 else ''} retagged"})
            activity.add(
                "organize", message, ok=not failed and not failed_writes,
                files=[r.dst for r in ok] + [r.src for r in failed] + [p for p in tag_undo if p not in {r.dst for r in ok}],
                changes=changes,
                errors=[{"path": r.src, "error": r.error or ""} for r in failed] + failed_writes,
                undo=undo,
            )
        lib_index.mark_dirty(list(tag_undo))
        lib_index.mark_dirty([p for pair in moved for p in pair if not is_special(p)])  # the index covers the library only
        art_cache.clear()
        return {
            "moved": len(ok), "failed": len(failed), "extras": len(moved) - len(ok), "retagged": len(tag_undo),
            "results": [{"src": r.src, "dst": r.dst, "ok": r.ok, "error": r.error} for r in results],
            # Not attempted: the name is taken (maybe a duplicate) or the file couldn't be read.
            "held": [{"src": m.src, "dst": m.dst, "status": m.status, "reason": m.reason} for m in moves
                     if m.status in ("conflict", "error", "keep", "lidarr")],
        }

    shared.share(organize_apply=organize_apply, organize_preview=organize_preview, pattern_file=pattern_file,
                 tagger_scripts=lambda: enabled_scripts(scripts_file))
