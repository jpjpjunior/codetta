"""Organize: rename and move files from their tags."""
from __future__ import annotations

import hashlib
import json

from fastapi import HTTPException

from codetta.core.artistrules import (
    ArtistRuleError,
    apply_tag_rules,
    enabled_artist_rules,
    load_artist_rules,
    parse_picard_artist_script,
    save_artist_rules,
    suggest_artist_rules,
)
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
    load_patterns,
    load_tagger_scripts,
    save_tagger_scripts,
    with_artist_rules,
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
from codetta.web.common import (
    MAX_IN_PARTS,
    MAX_ORGANIZE,
    MAX_PATHS_PER_REQUEST,
    ArtistRulesImportIn,
    ArtistRulesIn,
    ArtistRulesRunIn,
    OrganizeIn,
    PatternExampleIn,
    PatternIn,
    TaggerRunIn,
    TaggerScriptsIn,
    _name,
    _unique,
)
from codetta.web.routes.replaygain import album_of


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
    artist_rules_file = settings.config_dir / "artist-rules.json"

    def organize_plan(body: OrganizeIn) -> tuple[str, str | None, list[Move], list[Source]]:
        require_library()
        library_patterns: dict[str, str] = {}
        revision = None
        try:
            if body.pattern is not None:
                pattern = check_pattern(body.pattern)
            else:
                pattern, library_patterns = load_patterns(pattern_file)
                revision = hashlib.sha256(json.dumps((pattern, library_patterns), sort_keys=True).encode()).hexdigest()
                if body.pattern_revision is not None and body.pattern_revision != revision:
                    raise HTTPException(409, "The saved naming patterns changed. Review the new preview before moving files.")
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
        moves = plan_moves(library.resolve, sources, pattern, library_roots=lib_roots,
                           scripts=enabled_scripts(scripts_file), artist_rules=enabled_artist_rules(artist_rules_file),
                           library_patterns=library_patterns)
        for m in moves:
            if m.status == "move" and (library.in_readonly_library(m.src, ro_roots) or library.in_readonly_library(m.dst, ro_roots)):
                m.status, m.reason = "error", "That library is read-only, so it stays where it is"
            elif m.status == "move" and lidarr.names_files(m.src):
                m.status, m.reason = "lidarr", "Lidarr names the files in its folders, so it stays where it is"
        return pattern, revision, moves + errors, sources

    @app.get("/api/organize/settings")
    def organize_settings() -> dict:
        pattern, library_patterns = load_patterns(pattern_file)
        return {"pattern": pattern, "default": DEFAULT_PATTERN,
                "presets": [{"name": n, "pattern": p} for n, p in ORGANIZE_PRESETS],
                "libraries": [{"name": f["name"], "pattern": library_patterns.get(f["name"], "")} for f in library.own_folders()],
                "functions": function_list()}

    @app.put("/api/organize/settings")
    def save_organize_settings(body: PatternIn) -> dict:
        merged: dict[str, str] | None = None
        if body.libraries is not None:
            if len(body.libraries) > 100:
                raise HTTPException(422, "Too many libraries.")
            current = {f["name"] for f in library.own_folders()}
            merged = load_patterns(pattern_file)[1]
            for name, value in body.libraries.items():
                if len(name) > 300:
                    raise HTTPException(422, "That library name is too long.")
                name = name.strip()
                if name not in current:
                    raise HTTPException(422, f"“{name[:100]}” isn't one of your libraries.")
                text = value.strip()
                if text:
                    merged[name] = text
                else:
                    merged.pop(name, None)
        try:
            save_pattern(pattern_file, body.pattern, merged)
        except PatternError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        return organize_settings()

    @app.post("/api/organize/example")
    def organize_example(body: PatternExampleIn) -> dict:
        """What the pattern makes of a sample track (for the live example while typing)."""
        try:
            check_pattern(body.pattern)
        except PatternError as exc:
            return {"ok": False, "error": library.message(exc)}
        own = library.own_folders()
        wanted = body.library.strip()
        sample_lib = wanted or (next((f["name"] for f in own if f["writable"]), own[0]["name"]) if own else "")
        sample = Source("Some Folder/track.flac", {
            "albumartist": ["Kōsei Mori"], "artist": ["Kōsei Mori"], "album": ["Northern Signal"],
            "title": ["Harbour Lights"], "tracknumber": ["3/10"], "discnumber": ["2/2"], "date": ["2021-04-09"],
            "genre": ["Ambient"], "label": ["Low Orbit Records"], "releasetype": ["album"],
            "catalognumber": ["LOR-014"],
        }, "flac", sample_lib)
        sample = with_artist_rules([sample], enabled_artist_rules(artist_rules_file))[0]
        return {"ok": True, "single": render(body.pattern, sample, False), "multi": render(body.pattern, sample, True)}

    @app.get("/api/artist-rules")
    def get_artist_rules() -> dict:
        """Standardize Album Artist names (issue #70): simple GUI rules that rewrite ``albumartist``
        tags or override Organize folder names."""
        return {"rules": [r.to_dict() for r in load_artist_rules(artist_rules_file)]}

    @app.put("/api/artist-rules")
    def put_artist_rules(body: ArtistRulesIn) -> dict:
        try:
            saved = save_artist_rules(artist_rules_file, [x.model_dump() for x in body.rules])
            return {"rules": [r.to_dict() for r in saved]}
        except ArtistRuleError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc

    @app.post("/api/artist-rules/import")
    def import_artist_rules(body: ArtistRulesImportIn) -> dict:
        """Parse a Picard ``$if($rsearch(%albumartist%,...),$set(...))`` script into GUI rules (preview only)."""
        rules, skipped = parse_picard_artist_script(body.script)
        return {"rules": [r.to_dict() for r in rules], "skipped": skipped}

    @app.get("/api/artist-rules/suggest")
    def artist_rule_suggestions() -> dict:
        """Scan the indexed library for near-duplicate or band/solo Album Artist variants."""
        require_library()
        cat = shared.music_catalog.get()
        # Use raw albumartist tag spellings (not sfold-merged cat.artists) so punctuation/dot variants like
        # ".38 Special" vs "38 Special" or "B.B. King" vs "B. B. King" stay distinct for suggestions.
        albums_by_raw: dict[str, set[str]] = {}
        for s in cat.songs.values():
            tags = s.track.get("tags") or {}
            vals = [v.strip() for v in (tags.get("albumartist") or []) if v and v.strip()]
            if not vals:
                vals = [v.strip() for v in (tags.get("artist") or [])[:1] if v and v.strip()]
            for val in vals:
                albums_by_raw.setdefault(val, set()).add(s.album_id)
        artists = [(name, len(aids)) for name, aids in albums_by_raw.items()]
        existing = load_artist_rules(artist_rules_file)
        return {"suggestions": suggest_artist_rules(artists, existing)}

    @app.post("/api/artist-rules/run")
    def run_artist_rules(body: ArtistRulesRunIn) -> dict:
        """Preview or apply enabled ``tag`` artist name rules to songs (one undoable Activity entry)."""
        require_library()
        rules = [r for r in enabled_artist_rules(artist_rules_file) if r.target == "tag"]
        if not rules:
            raise HTTPException(422, "Turn on an artist rule set to “Tag & folder” first (Settings → Library → Artist name rules).")
        scanned = 0
        if body.folder is not None:
            if body.folder == "" and body.recursive:
                cat = shared.music_catalog.get()
                if cat.songs:
                    scanned = len(cat.songs)
                    rels = [s.path for s in cat.songs.values() if apply_tag_rules(s.track.get("tags") or {}, rules)][:MAX_ORGANIZE]
                else:
                    try:
                        rels = audio_files(library, body.folder, body.recursive, MAX_ORGANIZE)
                    except TooManyFilesError as exc:
                        raise HTTPException(422, str(exc)) from exc
                    scanned = len(rels)
            else:
                try:
                    rels = audio_files(library, body.folder, body.recursive, MAX_ORGANIZE)
                except TooManyFilesError as exc:
                    raise HTTPException(422, str(exc)) from exc
                scanned = len(rels)
        else:
            rels = _unique(body.paths)
            scanned = len(rels)
        ro = {f["name"] for f in library.own_folders() if not f["writable"]}
        planned, errors = [], []
        for rel in rels:
            try:
                meta = engine.load_metadata(library.resolve(rel))
            except (MetadataError, LibraryPathError, OSError) as exc:
                errors.append({"path": rel, "error": library.message(exc)})
                continue
            changes = apply_tag_rules(meta.tags, rules)
            if changes:
                planned.append((rel, changes, meta.tags))
        if body.dry_run:
            return {
                "changes": [{"path": rel, "old": old.get("albumartist", []), "new": c["albumartist"]} for rel, c, old in planned],
                "errors": errors, "files": scanned,
            }
        undo, done = {}, []
        with engine.batch() as wb:
            for rel, changes, old in planned:
                if library.in_readonly_library(rel, ro):
                    errors.append({"path": rel, "error": "That library is read-only."})
                    continue
                try:
                    meta = engine.update_tags(library.resolve(rel), changes, batch=wb)
                except (MetadataError, LibraryPathError, OSError) as exc:
                    errors.append({"path": rel, "error": library.message(exc)})
                    continue
                undo[rel] = {"before": {k: old.get(k, []) for k in changes}, "after": {k: meta.tags.get(k, []) for k in changes}}
                done.append(rel)
        if done or errors:
            activity.add("edit", f"Standardized album artist on {len(done)} song{'s' if len(done) != 1 else ''}", ok=not errors,
                         files=done, errors=errors, undo={"type": "tags", "files": undo} if undo else None,
                         changes=[{"key": "artist name rules", "old": "", "new": f"{len(done)} song{'s' if len(done) != 1 else ''}"}])
        lib_index.mark_dirty(done)
        return {"changed": len(done), "errors": errors, "files": scanned}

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
        part = {}
        if body.folder is not None:
            try:
                rels = audio_files(library, body.folder, body.recursive, MAX_ORGANIZE if body.start is None else MAX_IN_PARTS)
            except TooManyFilesError as exc:
                raise HTTPException(422, str(exc)) from exc
            if body.start is not None:
                end = min(body.start + MAX_PATHS_PER_REQUEST, len(rels))
                while 0 < end < len(rels) and album_of(rels[end]) == album_of(rels[end - 1]):
                    end += 1  # an album is never split: scripts can work across its songs
                part = {"total": len(rels), "next": end if end < len(rels) else None}
                rels = rels[body.start:end]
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
            return {"changes": [{"path": rel, "changes": c} for rel, c, _ in planned], "errors": errors, "files": len(rels), **part}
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
        return {"changed": len(done), "errors": errors, "files": len(rels), **part}

    def _rule_and_script_changes(src: Source, rules, scripts, album: dict, session: dict) -> dict[str, list[str]]:
        """Combined tag changes from enabled ``tag`` artist rules and tagger scripts on ``src``."""
        rule_ch = apply_tag_rules(src.tags, rules)
        after_src = Source(src.rel, {**src.tags, **rule_ch}, src.format, src.library, src.info) if rule_ch else src
        script_ch = script_changes(scripts, after_src, album, session)
        merged = {**rule_ch, **script_ch}
        return {k: v for k, v in merged.items() if v != list(src.tags.get(k) or [])}

    @app.post("/api/organize/preview")
    def organize_preview(body: OrganizeIn) -> dict:
        """Where each file would go. Nothing is moved."""
        pattern, revision, moves, sources = organize_plan(body)
        counts = {k: sum(m.status == k for m in moves) for k in ("move", "same", "keep", "lidarr", "conflict", "error")}
        # With tagger scripts or tag-mode artist rules on, Organize writes what they change in the tags too (#48, #70).
        scripts = enabled_scripts(scripts_file)
        rules = [r for r in enabled_artist_rules(artist_rules_file) if r.target == "tag"]
        retag = 0
        if scripts or rules:
            moving = {m.src for m in moves if m.status in ("move", "same")}
            albums: dict = {}
            run: dict = {}
            retag = sum(1 for s in sources if s.rel in moving and _rule_and_script_changes(s, rules, scripts, albums.setdefault(album_key(s), {}), run))
        return {"pattern": pattern, "pattern_revision": revision, "counts": counts, "extras": sum(len(m.companions) for m in moves),
                "retag": retag, "moves": [m.to_dict() for m in moves]}

    def write_script_tags(rels: list[str], errors: list) -> dict:
        """Write what enabled ``tag`` artist rules and tagger scripts change in these songs (where they are now):
        the safe write, each. Returns the undo record's files (before/after per song); problems go in ``errors``."""
        scripts = enabled_scripts(scripts_file)
        rules = [r for r in enabled_artist_rules(artist_rules_file) if r.target == "tag"]
        if (not scripts and not rules) or not rels:
            return {}
        undo: dict = {}
        albums: dict = {}
        run: dict = {}
        with engine.batch() as wb:
            for rel in rels:
                try:
                    meta = engine.load_metadata(library.resolve(rel))
                    src = Source(rel, meta.tags, meta.format or "", "", sound_of(meta))
                    changes = _rule_and_script_changes(src, rules, scripts, albums.setdefault(album_key(src), {}), run)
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
        pattern, _, moves, _ = organize_plan(body)
        lib_roots = [f["name"] for f in library.own_folders()]
        results = apply_moves(library.resolve, moves, library_roots=lib_roots)
        moved = [pair for r in results if r.ok for pair in r.moved]
        if moved:
            refresh_store = getattr(shared, "refresh_store", None)
            if refresh_store is not None:
                refresh_store.rename_catalog_paths(moved)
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
            else:  # every song already in its place: only the tagger scripts/rules changed something
                what = "Ran tagger scripts" if enabled_scripts(scripts_file) else "Standardized album artist"
                message = f"{what} on {len(tag_undo)} song{'s' if len(tag_undo) != 1 else ''} while organizing"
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
                 tagger_scripts=lambda: enabled_scripts(scripts_file),
                 artist_rules=lambda: enabled_artist_rules(artist_rules_file))
