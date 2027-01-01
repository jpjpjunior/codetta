"""Plugins, actions, find & replace and renaming folders."""
from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
from pathlib import Path

from fastapi import HTTPException

from codetta.core.atomicwrite import atomic_write
from codetta.core.library import is_special
from codetta.core.engine import COVER_ART_KEYS, MetadataError
from codetta.core.foldercovers import COVER_NAMES
from codetta.core.fromnames import PatternError, compile_pattern, suggest
from codetta.core.tracklist import pair, parse
from codetta.core.library import LibraryPathError, audio_files
from codetta.core.matchtags import TRACK_KEYS, album_tags, changes_for, shared_album_tags
from codetta.core import patterns as patlang
from codetta.core.organize import ALIASES, Move, Source, apply_moves, multi_disc_albums, safe_name, sound_of
from codetta.core.organize import album_key as organize_album_key
from codetta.core.plugins import ActionError, PluginManager
from codetta.web.common import (
    MAX_PATHS_PER_REQUEST,
    REPLACE_FIELDS,
    ActionRunIn,
    AutoActionsIn,
    FolderNewIn,
    CoverExportIn,
    FromNamesIn,
    TracklistIn,
    MatchTagsIn,
    WipeIn,
    FolderRenameIn,
    PluginToggleIn,
    FormatIn,
    ReplaceIn,
    _unique,
)


def register(app, shared) -> None:
    activity = shared.activity
    art_cache = shared.art_cache
    engine = shared.engine
    lib_index = shared.lib_index
    library = shared.library
    require_library = shared.require_library
    settings = shared.settings
    apply_per_file = shared.later("apply_per_file")  # defined in routes/activity.py
    art_store = shared.art_store

    plugins = PluginManager(settings.config_dir)
    auto_file = settings.config_dir / "auto-actions.json"

    def auto_actions() -> list[str]:
        """The Actions that run by themselves on every match (Settings → Library → After every match),
        in the order they're listed; ones whose plugin is gone are skipped."""
        try:
            ids = json.loads(auto_file.read_text("utf-8")).get("actions") or []
        except (OSError, ValueError, AttributeError):
            return []
        return [a for a in ids if isinstance(a, str) and a in plugins.actions and not plugins.actions[a].options]

    def auto_changes(tags: dict[str, list[str]]) -> dict[str, tuple[list[str] | None, str]]:
        """What the automatic Actions change in a song's tags (as a match leaves them): {tag: (values or
        None, the Action's name)}. Each sees what the one before it changed."""
        out: dict = {}
        now = {k: list(v) for k, v in tags.items()}
        for aid in auto_actions():
            try:
                changes = plugins.run_action(aid, now)
            except ActionError:
                continue  # a broken action never stops a match
            for k, v in changes.items():
                now[k] = v or []
                out[k] = (v, plugins.actions[aid].label)
        return out

    shared.share(plugins=plugins, auto_changes=auto_changes)

    @app.get("/api/auto-actions")
    def get_auto_actions() -> dict:
        """Which Actions run by themselves every time an album is matched (Match on MusicBrainz, the
        Inbox, Auto-match), and which there are to choose from."""
        with plugins.lock:
            return {"chosen": auto_actions(),
                    "actions": [{"id": a.id, "label": a.label, "description": a.description}
                                for a in plugins.actions.values() if not a.options]}

    @app.put("/api/auto-actions")
    def set_auto_actions(body: AutoActionsIn) -> dict:
        ids = [a for a in dict.fromkeys(body.actions) if a in plugins.actions and not plugins.actions[a].options]
        try:
            atomic_write(auto_file, json.dumps({"actions": ids}, indent=2))
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        return get_auto_actions()

    @app.get("/api/plugins")
    def list_plugins() -> dict:
        """The built-in plugins and their actions (people's own plugins are paused for now)."""
        with plugins.lock:
            return {"folder": str(plugins.dir), "plugins": [p.public() for p in plugins.plugins.values()],
                    "actions": [{"id": a.id, "label": a.label, "description": a.description, "fields": list(a.fields),
                                 "plugin": a.plugin, "options": [o.public() for o in a.options]}
                                for a in plugins.actions.values()]}

    @app.put("/api/plugins/{plugin_id}")
    def toggle_plugin(plugin_id: str, body: PluginToggleIn) -> dict:
        """Turn a plugin on (its code is imported) or off."""
        try:
            info = plugins.set_enabled(plugin_id, body.enabled)
        except KeyError:
            raise HTTPException(404, "There's no plugin with that id (built-in ones are always on).") from None
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        if info.error and body.enabled:
            raise HTTPException(422, f"{info.name} couldn't load: {info.error}")
        return list_plugins()

    @app.post("/api/actions/{action_id}/run")
    def run_action(action_id: str, body: ActionRunIn) -> dict:
        """Run an action (built-in or from a plugin) on tracks. ``dry_run`` (the default) shows
        what would change; otherwise it writes, as one undoable activity entry."""
        require_library()
        action = plugins.actions.get(action_id)
        if action is None:
            raise HTTPException(404, "That action isn't available (is its plugin turned on?).")
        targets = _unique(body.paths) if body.paths else (
            audio_files(library, body.folder.strip("/"), False, MAX_PATHS_PER_REQUEST) if body.folder is not None else [])
        if not targets:
            raise HTTPException(422, "Choose some songs or a folder.")
        plan, preview, unreadable = {}, [], 0
        expected_tags = {}
        for rel in targets:
            try:
                meta = engine.load_metadata(library.resolve(rel))
            except (MetadataError, LibraryPathError, OSError):
                unreadable += 1
                continue
            if action.formats and meta.format not in action.formats:
                continue
            tags = meta.tags
            try:
                changes = plugins.run_action(action_id, tags, body.options)
            except ActionError as exc:
                raise HTTPException(422, str(exc)) from exc
            if changes:
                plan[rel] = changes
                if not body.dry_run:
                    expected_tags[rel] = tags
                if len(preview) < 200:
                    preview.append({"path": rel, "changes": [{"key": k, "old": "; ".join(tags.get(k, [])),
                                                              "new": "; ".join(v or [])} for k, v in changes.items()]})
        out = {"tracks": len(targets), "changing": len(plan), "unreadable": unreadable, "preview": preview}
        if body.dry_run or not plan:
            return out
        label = action.label
        done, failed = apply_per_file(plan, f"{label}: 1 song" if len(plan) == 1 else f"{label}: {len(plan)} songs",
                                      expected_tags=expected_tags)
        return {**out, "changed": len(done), "failed": len(failed), "errors": failed[:20]}

    @app.post("/api/tags/from-names")
    def tags_from_names(body: FromNamesIn) -> dict:
        """Fill tags from file and folder names with a pattern ("{track} - {artist} - {title}"). With no
        pattern, Codetta suggests the one that fits these files best. ``dry_run`` (the default) only
        shows what would change; otherwise it writes, as one undoable activity entry."""
        require_library()
        targets = _unique(body.paths) if body.paths else (
            audio_files(library, body.folder.strip("/"), False, MAX_PATHS_PER_REQUEST) if body.folder is not None else [])
        if not targets:
            raise HTTPException(422, "Choose some songs or a folder.")
        for rel in targets:
            if is_special(rel):
                raise HTTPException(422, "Choose files or folders inside your music folder.")
            try:
                library.resolve(rel)
            except LibraryPathError as exc:
                raise HTTPException(400, str(exc)) from exc
        underscores = body.underscores
        if underscores is None:  # names like "microphone_verse_2018_4_17" use "_" for spaces; "01 - Song" don't
            stems = [rel.rsplit("/", 1)[-1].rsplit(".", 1)[0] for rel in targets]
            underscores = sum(s.count("_") > s.count(" ") for s in stems) * 2 > len(stems)
        names = [rel.replace("_", " ") if underscores else rel for rel in targets]
        text = body.pattern.strip() or suggest(names) or "{title}"
        try:
            pattern = compile_pattern(text)
        except PatternError as exc:
            raise HTTPException(422, str(exc)) from exc
        plan: dict[str, dict] = {}
        preview, unmatched, misses, unreadable = [], [], 0, 0
        for rel, name in zip(targets, names, strict=True):
            found = pattern.match(name)
            if found is None:
                misses += 1
                if len(unmatched) < 50:
                    unmatched.append(rel)
                continue
            try:
                tags = engine.load_metadata(library.resolve(rel)).tags
            except (MetadataError, LibraryPathError, OSError):
                unreadable += 1
                continue
            changes, shown = {}, []
            for key, value in found.items():
                old = tags.get(key) or []
                if old == [value] or (body.keep_existing and any(v.strip() for v in old)):
                    continue
                changes[key] = [value]
                shown.append({"key": key, "old": "; ".join(old), "new": value})
            if changes:
                plan[rel] = changes
                if len(preview) < 200:
                    preview.append({"path": rel, "changes": shown})
        out = {"pattern": text, "suggested": not body.pattern.strip(), "underscores": underscores, "tracks": len(targets),
               "matched": len(targets) - misses, "unmatched": unmatched, "unmatched_count": misses, "changing": len(plan), "unreadable": unreadable, "preview": preview}
        if body.dry_run or not plan:
            return out
        done, failed = apply_per_file(plan, "Tags from file names: 1 song" if len(plan) == 1 else f"Tags from file names: {len(plan)} songs")
        return {**out, "changed": len(done), "failed": len(failed), "errors": failed[:20]}

    def _number(values) -> int | None:
        m = re.match(r"\s*(\d+)", (values or [""])[0])
        return int(m.group(1)) if m else None

    @app.post("/api/tags/tracklist")
    def tags_from_tracklist(body: TracklistIn) -> dict:
        """Titles (and numbers, discs, artists) from a pasted tracklist, paired with these files by
        number or in order. ``dry_run`` (the default) only shows the pairing; otherwise it writes, as one
        undoable activity entry."""
        require_library()
        targets = _unique(body.paths) if body.paths else (
            audio_files(library, body.folder.strip("/"), True, MAX_PATHS_PER_REQUEST) if body.folder is not None else [])
        if not targets:
            raise HTTPException(422, "Choose some songs or a folder.")
        parsed = parse(body.text, body.artist_first)
        if not parsed.tracks:
            raise HTTPException(422, "Codetta couldn't find any titles in that text. Paste one title per line.")
        files, loaded = [], {}
        for rel in targets:
            if is_special(rel):
                raise HTTPException(422, "Choose files or folders inside your music folder.")
            try:
                meta = engine.load_metadata(library.resolve(rel))
            except LibraryPathError as exc:
                raise HTTPException(400, str(exc)) from exc
            except (MetadataError, OSError):
                continue
            loaded[rel] = meta.tags
            files.append((rel, _number(meta.tags.get("discnumber")), _number(meta.tags.get("tracknumber")), meta.duration))
        # Unnumbered files go in the order they're listed (by disc, number, then name), like a player would.
        files.sort(key=lambda f: (f[1] or 1, f[2] or 10_000, f[0]))
        pairs = pair(files, parsed.tracks)
        plan: dict[str, dict] = {}
        preview = []
        used = set()
        for i, p in enumerate(pairs):
            if p.track is None:
                preview.append({"path": p.path, "line": None, "changes": [], "warning": "No line for this file"})
                continue
            used.add(id(p.track))
            tags = loaded[p.path]
            want = {"title": p.track.title}
            if body.numbers:
                want["tracknumber"] = str(p.track.number or i + 1)
                if p.track.disc:
                    want["discnumber"] = str(p.track.disc)
            if p.track.artist:
                want["artist"] = p.track.artist
            changes, shown = {}, []
            for key, value in want.items():
                old = tags.get(key) or []
                if key in ("tracknumber", "discnumber") and _number(old) == int(value):
                    continue
                if old != [value]:
                    changes[key] = [value]
                    shown.append({"key": key, "old": "; ".join(old), "new": value})
            if changes:
                plan[p.path] = changes
            preview.append({"path": p.path, "line": p.track.line, "changes": shown, "warning": p.warning})
        leftover = [t.line for t in parsed.tracks if id(t) not in used]
        out = {"tracks": len(files), "lines": len(parsed.tracks), "artist_first": parsed.artist_first,
               "changing": len(plan), "preview": preview[:300], "leftover": leftover[:50],
               "warnings": sum(1 for p in pairs if p.warning)}
        if body.dry_run or not plan:
            return out
        done, failed = apply_per_file(plan, "Tracklist: 1 song" if len(plan) == 1 else f"Tracklist: {len(plan)} songs")
        return {**out, "changed": len(done), "failed": len(failed), "errors": failed[:20]}

    @app.post("/api/covers/export")
    def export_covers(body: CoverExportIn) -> dict:
        """Save each album's embedded cover as cover.jpg (or folder.jpg / front.jpg) in its folder, for
        players that look for a file. Disc folders count as part of their album. An image file of that
        name already there is kept unless ``replace``. ``dry_run`` (the default) only shows the plan;
        otherwise it writes, as one undoable activity entry."""
        from codetta.web.routes.replaygain import album_of
        require_library()
        targets = _unique(body.paths) if body.paths else (
            audio_files(library, body.folder.strip("/"), True, MAX_PATHS_PER_REQUEST) if body.folder is not None else [])
        if not targets:
            raise HTTPException(422, "Choose some songs or a folder.")
        albums: dict[str, list[str]] = {}
        for rel in targets:
            if is_special(rel):
                raise HTTPException(422, "Choose files or folders inside your music folder.")
            try:
                library.resolve(rel)
            except LibraryPathError as exc:
                raise HTTPException(400, str(exc)) from exc
            albums.setdefault(album_of(rel), []).append(rel)
        plan, preview = [], []
        strip: dict[str, tuple[bytes, list[str], int]] = {}  # album -> (cover, songs that can lose theirs, bytes saved)
        for folder, rels in albums.items():
            art, arts = None, {}
            for rel in rels if body.strip else rels[:50]:  # taking covers out looks at every song
                try:
                    found = engine.read_artwork(library.resolve(rel))
                except (MetadataError, OSError):
                    found = None
                if found:
                    arts[rel] = found
                    art = art or found
                    if not body.strip:
                        break
            row = {"folder": folder, "tracks": len(rels)}
            if not art:
                preview.append({**row, "status": "no_cover"})
                continue
            name = body.name + (".png" if art.mime == "image/png" else ".jpg")
            target_rel = f"{folder}/{name}" if folder else name
            target = library.resolve(target_rel)
            try:
                listing = [e.name for e in target.parent.iterdir() if e.is_file()]
            except OSError:
                listing = []
            same = sorted(n for n in listing if Path(n).stem.lower() == body.name and Path(n).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))
            info = {**row, "file": name, "width": art.width, "height": art.height, "size": len(art.data)}
            if body.strip:
                # Only songs whose cover is this very picture, in the album's own folder (a disc folder
                # may have its own), and only if no other picture there would be shown before it.
                rank = lambda n: (COVER_NAMES.index(Path(n).stem.casefold()), n.casefold())  # noqa: E731
                rivals = [n for n in listing if Path(n).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
                          and Path(n).stem.casefold() in COVER_NAMES and Path(n).stem.casefold() != body.name
                          and not n.startswith(".") and rank(n) < rank(name)]
                losing = [r for r, a in arts.items() if a.data == art.data and r.rsplit("/", 1)[0] == folder] if not rivals else []
                info["strip"] = len(losing)
                info["strip_bytes"] = sum(len(arts[r].data) for r in losing)
                if rivals:
                    info["strip_blocked"] = rivals[0]
                if losing:
                    strip[folder] = (art.data, losing, info["strip_bytes"])
            if target.is_file() and target.read_bytes() == art.data:
                preview.append({**info, "status": "same"})
                continue
            if same and not body.replace:
                preview.append({**info, "status": "exists", "existing": same[0], "strip": 0, "strip_bytes": 0})
                strip.pop(folder, None)  # its own, different picture stays: the songs keep theirs
                continue
            # Replacing cover.jpg with a PNG cover writes cover.png: the old cover.jpg goes (undoably),
            # or players that find it first would keep showing the old picture.
            others = [n for n in same if n != name]
            status = "replace" if target.exists() or others else "write"
            preview.append({**info, "status": status})
            plan.append((target_rel, target, art.data, rels, [f"{folder}/{n}" if folder else n for n in others]))
        counts = {s: sum(1 for p in preview if p["status"] == s) for s in ("write", "replace", "exists", "same", "no_cover")}
        out = {"albums": len(albums), "counts": counts, "writing": len(plan), "preview": preview[:300],
               "stripping": sum(len(v[1]) for v in strip.values()), "strip_bytes": sum(v[2] for v in strip.values())}
        if body.dry_run or not (plan or strip):
            return out
        undo_files, errors, touched, written = {}, [], [], []
        for target_rel, target, data, rels, others in plan:
            try:
                before = art_store.save(target.read_bytes()) if target.is_file() else None
                fd, tmp = tempfile.mkstemp(prefix=".codetta-", dir=target.parent)
                try:
                    with os.fdopen(fd, "wb") as f:
                        f.write(data)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(tmp, target)
                except BaseException:
                    Path(tmp).unlink(missing_ok=True)
                    raise
                os.chmod(target, 0o644)
                undo_files[target_rel] = {"before": before, "after": art_store.save(data)}
                touched += rels[:1]
                written.append(target_rel)
                for other_rel in others:
                    other = library.resolve(other_rel)
                    if not other.is_file() or other.samefile(target):  # "Cover.JPG" is cover.jpg on some disks
                        continue
                    kept = art_store.save(other.read_bytes())
                    other.unlink()
                    undo_files[other_rel] = {"before": kept, "after": None}  # undo puts it back
            except OSError as exc:
                errors.append({"path": target_rel, "error": exc.strerror or str(exc)})
                strip.pop(target_rel.rsplit("/", 1)[0] if "/" in target_rel else "", None)  # no file: the songs keep theirs
        art_undo, stripped = {}, []
        if strip:
            # Last check, now the files are there: each song must show exactly its own cover from the folder.
            lib_index.folder_covers.forget()
            sure = [r for data, rels, _ in strip.values() if shared.folder_cover(rels[0])[0] == data for r in rels]
            wb = engine.batch()
            for rel in sure:
                try:
                    target = library.resolve(rel)
                    old = engine.read_artwork(target)
                    if old is None:
                        continue
                    engine.update_artwork(target, None, batch=wb)  # a safe write, like Remove art
                    art_undo[rel] = {"before": art_store.save(old.data), "after": art_store.save(None)}
                    stripped.append(rel)
                except (MetadataError, LibraryPathError, OSError) as exc:
                    errors.append({"path": rel, "error": library.message(exc)})
            wb.flush()
        if undo_files or art_undo:
            n, m = len(written), len(stripped)
            message = ("Exported covers: 1 album" if n == 1 else f"Exported covers: {n} albums") if n else "Covers kept as files"
            if m:
                message += f", taken out of {m} song{'s' if m != 1 else ''}"
            parts = [p for p in ({"type": "files", "files": undo_files}, {"type": "art", "files": art_undo}) if p["files"]]
            activity.add("art", message, ok=not errors, files=written + stripped, errors=errors[:20],
                         undo=parts[0] if len(parts) == 1 else {"type": "multi", "parts": parts},
                         changes=[{"key": "cover", "old": "", "new": rel} for rel in written[:50]])
            lib_index.mark_dirty(touched + stripped)  # Lidarr and the music server hear about it
        return {**out, "written": len(written), "stripped": len(stripped), "failed": len(errors), "errors": errors[:20]}

    @app.post("/api/tracks/replace")
    def replace_in_tags(body: ReplaceIn) -> dict:
        """Find & replace in the tags of many tracks (these files, or a folder's). ``dry_run`` (the
        default) only shows what would change; otherwise it writes, as one undoable activity entry."""
        require_library()
        targets = _unique(body.paths) if body.paths else (
            audio_files(library, body.folder.strip("/"), False, MAX_PATHS_PER_REQUEST) if body.folder is not None else [])
        if not targets:
            raise HTTPException(422, "Choose some songs or a folder.")
        try:
            pattern = re.compile(body.find if body.regex else re.escape(body.find), 0 if body.match_case else re.IGNORECASE)
            if body.regex:
                pattern.sub(body.replace, "")  # a bad \1 reference fails here, not half-way through
        except re.error as exc:
            raise HTTPException(422, f"That pattern doesn't work: {exc}") from exc
        fields = [f.lower() for f in body.fields] if body.fields else list(REPLACE_FIELDS)
        swap = (lambda m: m.expand(body.replace)) if body.regex else (lambda m: body.replace)
        plan: dict[str, dict] = {}
        preview, unreadable = [], 0
        for rel in targets:
            try:
                tags = engine.load_metadata(library.resolve(rel)).tags
            except (MetadataError, LibraryPathError, OSError):
                unreadable += 1
                continue
            changes, shown = {}, []
            for key in fields:
                old = tags.get(key) or []
                new = [pattern.sub(swap, v) for v in old]
                if new != old:
                    changes[key] = [v for v in new if v.strip()] or None
                    shown.append({"key": key, "old": "; ".join(old), "new": "; ".join(v for v in new if v.strip())})
            if changes:
                plan[rel] = changes
                if len(preview) < 200:
                    preview.append({"path": rel, "changes": shown})
        out = {"tracks": len(targets), "changing": len(plan), "unreadable": unreadable, "preview": preview}
        if body.dry_run or not plan:
            return out
        what = f"“{body.find}” → “{body.replace}”" if body.replace else f"removed “{body.find}”"
        done, failed = apply_per_file(plan, f"Find & replace: {what} in 1 song" if len(plan) == 1 else f"Find & replace: {what} in {len(plan)} songs")
        return {**out, "changed": len(done), "failed": len(failed), "errors": failed[:20]}

    @app.post("/api/tracks/format")
    def format_tags(body: FormatIn) -> dict:
        """Fill one tag of many songs from a pattern made of their other tags, with functions
        (``$swapprefix({albumartist})`` into albumartistsort, ``$left({date},4)`` into date…).
        ``dry_run`` (the default) only shows what would change; otherwise it writes, as one undoable
        activity entry. A song where the pattern comes out empty is left as it is. When the pattern
        uses the tag it fills and a song has several values for it (two artists), each value is
        worked out on its own, so none of them is lost."""
        require_library()
        key = ALIASES.get(body.tag.strip().lower(), body.tag.strip().lower())
        if not re.fullmatch(r"[a-z0-9][a-z0-9_ .:-]{0,63}", key) or key in COVER_ART_KEYS:
            raise HTTPException(422, "Choose a tag to fill, like albumartistsort or comment.")
        try:
            parts = patlang.parse(body.pattern)
        except patlang.PatternError as exc:
            raise HTTPException(422, str(exc)) from exc
        targets = _unique(body.paths) if body.paths else (
            audio_files(library, body.folder.strip("/"), False, MAX_PATHS_PER_REQUEST) if body.folder is not None else [])
        if not targets:
            raise HTTPException(422, "Choose some songs or a folder.")
        per_value = key in {alt.strip().lower() for expr in patlang.tags_in(parts) for alt in expr.split("|")}
        sources, unreadable = [], 0
        for rel in targets:
            try:
                meta = engine.load_metadata(library.resolve(rel))
                sources.append(Source(rel, meta.tags, meta.format or "", info=sound_of(meta)))
            except (MetadataError, LibraryPathError, OSError):
                unreadable += 1
        multi = multi_disc_albums(sources)

        def fill(src: Source) -> str:
            disc = organize_album_key(src) in multi
            v = patlang.evaluate(parts, lambda expr: next((x for x in (src.value(a, disc) for a in expr.split("|")) if x), ""))
            return v if v.strip() else ""

        plan: dict[str, dict] = {}
        preview, empty = [], 0
        for src in sources:
            old = src.tags.get(key) or []
            if per_value and len(old) > 1:
                new = [v for v in (fill(Source(src.rel, {**src.tags, key: [one]}, src.format, src.library, src.info)) for one in old) if v]
            else:
                new = [v] if (v := fill(src)) else []
            if not new:
                empty += 1
                continue
            if new != old:
                plan[src.rel] = {key: new}
                if len(preview) < 200:
                    preview.append({"path": src.rel, "changes": [{"key": key, "old": "; ".join(old), "new": "; ".join(new)}]})
        out = {"tracks": len(targets), "changing": len(plan), "unreadable": unreadable, "empty": empty, "preview": preview}
        if body.dry_run or not plan:
            return out
        what = f"{key} = {body.pattern}"
        done, failed = apply_per_file(plan, f"Fill a tag: {what} in 1 song" if len(plan) == 1 else f"Fill a tag: {what} in {len(plan)} songs")
        return {**out, "changed": len(done), "failed": len(failed), "errors": failed[:20]}

    @app.post("/api/tags/match")
    def match_album_tags(body: MatchTagsIn) -> dict:
        """Match album tags: copy every album-wide tag (not title, track artist, numbers, lyrics,
        song IDs...) from one track, or from what a folder's other tracks share, onto these
        tracks, so music players group them as one album. ``dry_run`` (the default) only shows
        what would change; otherwise it writes, as one undoable activity entry."""
        require_library()
        targets = _unique(body.paths)
        chosen = set(targets)

        def read(rel: str) -> dict[str, list[str]]:
            return engine.load_metadata(library.resolve(rel)).tags

        try:
            if body.track:
                if body.track in chosen:
                    raise HTTPException(422, "Pick a song that isn't one of the ones being changed.")
                reference = album_tags(read(body.track))
                source = body.track.rsplit("/", 1)[-1]
            else:
                folder = (body.folder if body.folder is not None else targets[0].rpartition("/")[0]).strip("/")
                others = [rel for rel in audio_files(library, folder, False, MAX_PATHS_PER_REQUEST) if rel not in chosen]
                if not others:
                    raise HTTPException(422, "There are no other songs in that folder to match.")
                tags = []
                for rel in others:
                    try:
                        tags.append(read(rel))
                    except (MetadataError, LibraryPathError, OSError):
                        continue
                reference = shared_album_tags(tags)
                source = folder.rsplit("/", 1)[-1] or "Library"
        except (MetadataError, LibraryPathError, OSError) as exc:
            raise HTTPException(422, library.message(exc)) from exc
        if not reference:
            raise HTTPException(422, "The songs to match have no album tags to copy.")
        plan: dict[str, dict] = {}
        preview, unreadable = [], 0
        for rel in targets:
            try:
                tags = read(rel)
            except (MetadataError, LibraryPathError, OSError):
                unreadable += 1
                continue
            changes = changes_for(tags, reference, body.remove_extra)
            if changes:
                plan[rel] = changes
                if len(preview) < 200:
                    preview.append({"path": rel, "changes": [
                        {"key": k, "old": "; ".join(tags.get(k) or []), "new": "; ".join(v or [])} for k, v in sorted(changes.items())]})
        out = {"tracks": len(targets), "changing": len(plan), "unreadable": unreadable, "preview": preview,
               "reference": reference, "source": source, "kept": sorted(TRACK_KEYS)}
        if body.dry_run or not plan:
            return out
        n = len(plan)
        done, failed = apply_per_file(plan, f"Matched album tags to “{source}”: 1 song" if n == 1 else f"Matched album tags to “{source}”: {n} songs")
        return {**out, "changed": len(done), "failed": len(failed), "errors": failed[:20]}

    @app.post("/api/tags/wipe")
    def wipe_tags(body: WipeIn) -> dict:
        """Remove every tag from these tracks (or a folder's), leaving the audio and the cover.
        ``dry_run`` (the default) only counts; otherwise it writes, as one undoable activity entry."""
        require_library()
        targets = _unique(body.paths) if body.paths else (
            audio_files(library, body.folder.strip("/"), False, MAX_PATHS_PER_REQUEST) if body.folder is not None else [])
        if not targets:
            raise HTTPException(422, "Choose some songs or a folder.")
        plan: dict[str, dict] = {}
        unreadable = 0
        for rel in targets:
            try:
                tags = engine.load_metadata(library.resolve(rel)).tags
            except (MetadataError, LibraryPathError, OSError):
                unreadable += 1
                continue
            if tags:
                plan[rel] = dict.fromkeys(tags)
        out = {"tracks": len(targets), "changing": len(plan), "unreadable": unreadable,
               "tags": sum(len(c) for c in plan.values())}
        if body.dry_run or not plan:
            return out
        done, failed = apply_per_file(plan, "Wiped all tags from 1 song" if len(plan) == 1 else f"Wiped all tags from {len(plan)} songs")
        return {**out, "changed": len(done), "failed": len(failed), "errors": failed[:20]}

    @app.post("/api/folders/new")
    def new_folder(body: FolderNewIn) -> dict:
        """Make an empty folder (undo removes it again while it's still empty)."""
        require_library()
        parent = body.parent.strip().strip("/")
        if is_special(parent):
            raise HTTPException(422, "Choose a folder inside your music folder.")
        if not library.resolve(parent).is_dir():
            raise HTTPException(404, "That folder isn't there any more.")
        if library.in_readonly_library(parent):
            raise HTTPException(409, "That library is read-only.")
        if not body.name.strip().strip("."):
            raise HTTPException(422, "Give the folder a name.")
        name = safe_name(body.name)
        rel = f"{parent}/{name}" if parent else name
        target = library.resolve(rel)
        if os.path.lexists(target):
            raise HTTPException(409, f"There's already something called “{name}” here.")
        try:
            target.mkdir()
        except OSError as exc:
            raise HTTPException(500, f"Couldn't make the folder: {exc.strerror or exc}") from exc
        activity.add("organize", f"Made a new folder “{name}”", files=[rel],
                     changes=[{"key": "folder", "old": "", "new": rel}],
                     undo={"type": "folder", "path": rel, "made": True})
        return {"path": rel}

    @app.post("/api/folders/rename")
    def rename_folder(body: FolderRenameIn) -> dict:
        """Rename a folder (each file is moved like Organize does: nothing overwritten, one undo)."""
        require_library()
        folder = body.path.strip().strip("/")
        if not folder or is_special(folder):
            raise HTTPException(422, "Choose a folder inside your music folder.")
        if library.is_library_root(folder):
            raise HTTPException(422, "A mounted or linked library folder can't be renamed.")
        if library.in_readonly_library(folder):
            raise HTTPException(409, "That library is read-only.")
        src = library.resolve(folder)
        if not src.is_dir():
            raise HTTPException(404, "That folder isn't there any more.")
        if not body.name.strip().strip("."):
            raise HTTPException(422, "Give the folder a name.")
        name = safe_name(body.name)
        parent = folder.rsplit("/", 1)[0] if "/" in folder else ""
        dest = f"{parent}/{name}" if parent else name
        if dest == folder:
            return {"path": folder, "moved": 0, "failed": 0}
        target = library.resolve(dest)
        if target.exists() and not (dest.casefold() == folder.casefold() and target.samefile(src)):
            raise HTTPException(409, f"There's already a folder called “{name}” there.")
        moves = []
        for dirpath, _, names in os.walk(src):
            for n in sorted(names):
                rel = library.relative(Path(dirpath) / n)
                moves.append(Move(rel, dest + rel[len(folder):], "move"))
        lib_roots = library.library_roots()
        if dest.casefold() == folder.casefold():  # only the case changes: go via a temporary name
            tmp = f"{dest}.codetta-rename"
            first = apply_moves(library.resolve, [Move(m.src, tmp + m.src[len(folder):], "move") for m in moves],
                                library_roots=lib_roots)
            moves = [Move(tmp + m.src[len(folder):], m.dst, "move") for m in moves]
            results = apply_moves(library.resolve, moves, library_roots=lib_roots)
            pairs = []
            for r1, r2 in zip(first, results):
                if r1.ok and r2.ok:
                    pairs += [(a, d) for (a, _), (_, d) in zip(r1.moved, r2.moved)]
                elif r1.ok:  # stuck at the temporary name: logged, so Activity shows it and Undo puts it back
                    pairs += r1.moved
            with contextlib.suppress(LibraryPathError):
                for dirpath, _, _ in sorted(os.walk(library.resolve(tmp)), key=lambda x: -len(x[0])):
                    with contextlib.suppress(OSError):
                        os.rmdir(dirpath)
        else:
            results = apply_moves(library.resolve, moves, library_roots=lib_roots)
            pairs = [pair for r in results if r.ok for pair in r.moved]
        failed = [r for r in results if not r.ok]
        for dirpath, _, _ in sorted(os.walk(src), key=lambda x: -len(x[0])):  # tidy what's left (empty folders)
            try:
                os.rmdir(dirpath)
            except OSError:
                pass
        if pairs:
            activity.add("organize", f"Renamed folder “{folder.rsplit('/', 1)[-1]}” to “{name}”", ok=not failed,
                         files=[b for _, b in pairs], changes=[{"key": "folder", "old": folder, "new": dest}],
                         errors=[{"path": r.src, "error": r.error or ""} for r in failed],
                         undo={"type": "moves", "moves": [list(p) for p in pairs]})
            refresh_store = getattr(shared, "refresh_store", None)
            if refresh_store is not None:
                refresh_store.rename_catalog_paths(pairs)
        lib_index.mark_dirty([p for pair in pairs for p in pair])
        art_cache.clear()
        return {"path": dest, "moved": len(pairs), "failed": len(failed)}

    shared.share(rename_folder=rename_folder)
