"""Library health: what's worth fixing across the library."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from fastapi import HTTPException, Query

from codetta.core.engine import SUPPORTED_EXTENSIONS as AUDIO_EXTENSIONS
from codetta.core.library import is_special
from codetta.core.health import (
    CATEGORIES as HEALTH_CATEGORIES,
)
from codetta.core.health import (
    CHECKS as HEALTH_CHECKS,
)
from codetta.core.health import (
    MAX_DETAIL,
    MB_RELEASE_KEYS,
    HealthStore,
    folder_has_cue,
    folder_has_image,
    issue_id,
)
from codetta.core.musicbrainz import ID_LABELS as MB_ID_LABELS
from codetta.core.tagmap import FIELDS
from codetta.core.health import (
    build_state as health_build_state,
    materialize as health_materialize,
    unmatched_albums as health_unmatched_albums,
    update_folders as health_update_folders,
)
from codetta.core.health import BY_ID as HEALTH_BY_ID
from codetta.core.health import _album_folder
from codetta.web.common import HealthFixIn, HealthIgnoreAllIn, HealthIssueIn, HealthSettingsIn


def register(app, shared) -> None:
    connections = shared.connections
    inbox = shared.inbox
    lib_index = shared.lib_index
    library = shared.library
    require_library = shared.require_library
    settings = shared.settings
    apply_per_file = shared.later("apply_per_file")  # defined in routes/activity.py
    delete_paths = shared.later("delete_paths")  # routes/files.py
    media_server = shared.media_server

    def checks_here() -> list:
        """The checks for this setup: a music server's own only when that's the server set up."""
        kind = media_server.store.kind if media_server.active else None
        return [c for c in HEALTH_CHECKS if not c.servers or kind in c.servers]

    health_store = HealthStore(settings.config_dir / "health.json")
    shared.share(health_store=health_store)
    refresh_store = shared.refresh_store  # Updates on MusicBrainz (routes/musicbrainz.py)
    field_labels = {f.key: f.label for f in FIELDS} | MB_ID_LABELS

    def update_issues() -> list[dict]:
        """Albums the background check found updates for on MusicBrainz."""
        if not connections.enabled("musicbrainz"):
            return []
        out = []
        for u in refresh_store.updates():
            n = u["changes"]
            labels = list(dict.fromkeys(field_labels.get(k, k) for k in u["keys"]))
            out.append({
                # A new kind of change shows again even after the last one was ignored.
                "id": issue_id("mb_updates", u["folder"] + "|" + ",".join(u["keys"])), "check": "mb_updates",
                "category": "tags", "folder": u["folder"],
                "album": u["album"] or u["folder"].rsplit("/", 1)[-1], "artist": u["artist"], "tracks": u["tracks"],
                "message": "Updates for 1 song" if n == 1 else f"Updates for {n} songs",
                "detail": labels[:MAX_DETAIL], "more": max(0, len(labels) - MAX_DETAIL),
                "fix": None, "actions": ["open", "refresh"],
            })
        return out
    health_cache: dict = {
        "key": None, "index_version": 0, "matches_version": 0, "skip": None,
        "state": None, "data": None, "at": 0.0, "full_at": 0.0, "fixed": {}, "complete": False,
    }
    health_lock = threading.Lock()

    health_compute_lock = threading.Lock()
    health_worker: dict = {"thread": None}

    def health_key() -> tuple[int, int]:
        return (lib_index.version, refresh_store.matches_version)

    def health_compute() -> None:
        with health_compute_lock:
            lib_index.flush_dirty()
            idx_ver = lib_index.version
            m_ver = refresh_store.matches_version
            key = (idx_ver, m_ver)
            complete = lib_index.status().ready  # made from the whole library, not mid-way through the first scan
            inbox_folder = inbox.settings.folder
            skip = tuple([inbox_folder] if inbox_folder and not is_special(inbox_folder) else [])
            now = time.time()
            with health_lock:
                prev_state = health_cache["state"]
                prev_idx = health_cache["index_version"]
                prev_m = health_cache["matches_version"]
                prev_skip = health_cache["skip"]
                prev_complete = health_cache["complete"]
                full_age = now - health_cache["full_at"]
            can_incremental = (
                prev_state is not None and prev_complete and complete and prev_skip == skip and full_age <= 600
            )
            dirty_folders: set[str] | None = None
            if can_incremental:
                idx_changed = lib_index.changed_paths_since(prev_idx)
                m_changed = refresh_store.changed_catalog_paths_since(prev_m)
                if idx_changed is not None and m_changed is not None:
                    dirty_folders = {_album_folder(p) for p in (idx_changed | m_changed) if not is_special(p)}
                    if len(dirty_folders) > 50:
                        dirty_folders = None
            has_img = folder_has_image(library.resolve)
            has_cue = folder_has_cue(library.resolve)
            if dirty_folders is not None and prev_state is not None:
                if dirty_folders:
                    dirty_tracks = lib_index.tracks_in_folders(dirty_folders, include_folder_art=False)
                    dirty_matched = {
                        p for p, t in dirty_tracks
                        if any(
                            isinstance(v, str) and v.strip()
                            for k in MB_RELEASE_KEYS
                            for v in ((t.get("tags") or {}).get(k) or ())
                        )
                    } | refresh_store.matched_catalog_paths()
                    health_update_folders(prev_state, dirty_folders, dirty_tracks, has_img, dirty_matched, skip, has_cue)
                data = health_materialize(prev_state)
                with health_lock:
                    health_cache.update(
                        data=data, key=key, index_version=idx_ver, matches_version=m_ver,
                        at=now, complete=complete,
                    )
                return
            matched = lib_index.paths_with_any(MB_RELEASE_KEYS) | refresh_store.matched_catalog_paths()
            state = health_build_state(
                lib_index.iter_tracks(include_folder_art=False), has_img, matched, skip, has_cue,
            )
            data = health_materialize(state)
            with health_lock:
                health_cache.update(
                    state=state, data=data, key=key, index_version=idx_ver, matches_version=m_ver,
                    skip=skip, at=now, full_at=now, complete=complete,
                )

    def health_refreshing() -> bool:
        t = health_worker["thread"]
        return bool(t and t.is_alive())

    def health_data(wait: float = 0.0) -> dict:
        """Every issue. The first check waits for the answer; after that, a change to the library
        (or 10 minutes, for cover files) re-checks incrementally in milliseconds (or in the background
        for a full rescan, waiting briefly when Library health opens)."""
        lib_index.flush_dirty()
        want = health_key()
        with health_lock:
            data = health_cache["data"]
            stale = health_cache["key"] != want or time.time() - health_cache["full_at"] > 600
            partial = not health_cache["complete"] and lib_index.status().ready
        if data is None or partial:  # never show an answer from half a library once the whole one is read
            health_compute()
        elif stale and not health_refreshing():
            t = threading.Thread(target=health_compute, name="codetta-health", daemon=True)
            health_worker["thread"] = t
            t.start()
        if wait > 0:
            t = health_worker["thread"]
            if t and t.is_alive():
                t.join(timeout=wait)
                # If another change landed while that pass ran, kick off one follow-up pass.
                with health_lock:
                    still_stale = health_cache["key"] != health_key()
                if still_stale and not health_refreshing():
                    t2 = threading.Thread(target=health_compute, name="codetta-health", daemon=True)
                    health_worker["thread"] = t2
                    t2.start()
                    t2.join(timeout=max(0.1, wait / 2))
        return health_cache["data"]

    def health_public(issue: dict) -> dict:
        """What the page needs: never the file lists or the planned changes themselves."""
        fix = issue.get("fix")
        return {k: v for k, v in issue.items() if k not in ("paths", "fix")} | {
            "fix": {"label": fix["label"], "summary": fix["summary"], "kind": fix.get("kind", "tags")} if fix else None}

    def readonly_libraries() -> set[str]:
        """Mounted/linked libraries Codetta can't write to (e.g. Docker :ro mounts)."""
        return {f["name"] for f in library.own_folders() if not f["writable"]}

    def in_readonly(rel: str, ro: set[str]) -> bool:
        return bool(ro) and bool(rel) and rel.split("/", 1)[0] in ro

    def touches_readonly(issue: dict, ro: set[str]) -> bool:
        if not ro:
            return False
        if in_readonly(issue["folder"], ro) or any(in_readonly(f, ro) for f in (issue.get("folders") or ())):
            return True
        fix = issue.get("fix") or {}
        targets = ([p for g in fix.get("groups", []) for p in g] if fix.get("kind") == "keep"
                   else list((fix.get("per_file") or {}).keys()))
        return any(in_readonly(p, ro) for p in targets)

    def health_visible(wait: float = 0.0) -> tuple[dict, list[dict], list[dict]]:
        data = health_data(wait=wait)
        ro = readonly_libraries()
        # A fixed issue stays hidden until a check made after the fix confirms it's gone.
        fixed = {i for i, v in health_cache["fixed"].items() if (health_cache["index_version"] or 0) <= v}
        shown, ignored = [], []
        order = list(HEALTH_CATEGORIES)
        issues = sorted(data["issues"] + update_issues(),
                        key=lambda i: (order.index(i["category"]), i["folder"].casefold(), i["check"]))
        here = {c.id for c in checks_here()}
        for issue in issues:
            if issue["check"] in health_store.disabled or issue["check"] not in here or issue["id"] in fixed:
                continue
            if issue.get("fix") and touches_readonly(issue, ro):
                issue = {**issue, "fix": None}
            (ignored if issue["id"] in health_store.ignored else shown).append(issue)
        return data, shown, ignored

    HEALTH_PAGE = 200  # issues per answer; "Show more" asks for the next ones

    @app.get("/api/library-health")
    def get_health_route(category: str = Query("all", max_length=20), offset: int = Query(0, ge=0, le=1_000_000),
                         limit: int = Query(HEALTH_PAGE, ge=1, le=1000)) -> dict:
        """Library health: things worth fixing, found from the search index. Issues come a page
        at a time (a big library can have thousands); ``count`` and the category counts are totals."""
        return get_health(category, offset, limit)

    def get_health(category: str = "all", offset: int = 0, limit: int = HEALTH_PAGE) -> dict:
        require_library()
        if not health_store.enabled:  # switched off: nothing is checked at all
            return {"enabled": False, "indexing": False, "refreshing": False, "albums": 0, "tracks": 0,
                    "unmatched": None, "count": 0, "categories": [], "checks": [], "issues": [], "ignored": []}
        data, shown, ignored = health_visible(wait=1.5)
        return {
            "enabled": True,
            "indexing": not lib_index.status().ready,
            "refreshing": health_refreshing(),
            "albums": data["albums"], "tracks": data["tracks"],
            "unmatched": data["unmatched"] if (connections.enabled("musicbrainz") or shared.catalogs.available()) else None,
            "count": len(shown),
            "categories": [{"id": c, "label": label, "count": sum(i["category"] == c for i in shown)}
                           for c, label in HEALTH_CATEGORIES.items()],
            "checks": [{"id": c.id, "category": c.category, "label": c.label, "about": c.about,
                        "enabled": c.id not in health_store.disabled} for c in checks_here()],
            "category": category, "offset": offset,
            "issues": [health_public(i) for i in (shown if category == "all" else [x for x in shown if x["category"] == category])[offset:offset + limit]],
            "shown_total": len(shown) if category == "all" else sum(x["category"] == category for x in shown),
            "ignored": [health_public(i) for i in ignored[:limit]],
            "ignored_total": len(ignored),
        }

    shared.share(health_count=lambda: len(health_visible()[1]) if health_store.enabled else 0)  # for a dashboard

    @app.get("/api/library-health/summary")
    def get_health_summary() -> dict:
        """Just the count (for the card on the Library page)."""
        require_library()
        if not health_store.enabled:
            return {"enabled": False, "count": 0, "indexing": False}
        _, shown, _ = health_visible(wait=0.5)
        return {"enabled": True, "count": len(shown), "indexing": not lib_index.status().ready}

    @app.get("/api/library-health/unmatched")
    def get_health_unmatched(offset: int = Query(0, ge=0, le=1_000_000),
                             limit: int = Query(500, ge=1, le=2000)) -> dict:
        """Writable album folders not yet matched on MusicBrainz (or another catalog), for the bulk match queue."""
        require_library()
        if not health_store.enabled:
            return {"total": 0, "offset": offset, "albums": []}
        health_data(wait=1.5)
        with health_lock:
            state = health_cache["state"]
        if state is None:
            return {"total": 0, "offset": offset, "albums": []}
        ro = readonly_libraries()
        albums = [a for a in health_unmatched_albums(state) if a["folder"] and not in_readonly(a["folder"], ro)]
        return {"total": len(albums), "offset": offset, "albums": albums[offset:offset + limit]}

    @app.put("/api/library-health/settings")
    def put_health_settings(body: HealthSettingsIn) -> dict:
        known = {c.id for c in HEALTH_CHECKS}
        with health_store.lock:
            if body.enabled is not None:
                health_store.enabled = body.enabled
            if body.disabled is not None:
                health_store.disabled = {c for c in body.disabled if c in known}
        try:
            health_store.save()
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        shared.refresh_checker.nudge()  # Updates on MusicBrainz may have just been switched on
        return get_health()

    @app.post("/api/library-health/ignore")
    def health_ignore(body: HealthIssueIn) -> dict:
        with health_store.lock:
            (health_store.ignored.add if body.ignore else health_store.ignored.discard)(body.id)
        try:
            health_store.save()
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        return get_health()

    @app.post("/api/library-health/ignore-all")
    def health_ignore_all(body: HealthIgnoreAllIn) -> dict:
        """Ignore every issue on the list you're looking at (all of them, or one kind)."""
        require_library()
        _, shown, _ = health_visible()
        ids = [i["id"] for i in shown if body.category == "all" or i["category"] == body.category]
        with health_store.lock:
            health_store.ignored.update(ids)
        try:
            health_store.save()
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        return get_health(body.category)

    @app.post("/api/library-health/fix")
    def health_fix(body: HealthFixIn) -> dict:
        """Apply an issue's one-tap fix: ordinary safe tag writes, or (duplicates) the other copies moved
        to Recently deleted. Either way one undoable activity entry."""
        require_library()
        if not health_store.enabled:
            raise HTTPException(409, "Library health is switched off.")
        lib_index.flush_dirty()
        with health_lock:
            stale = health_cache["key"] != health_key()
        if stale:  # the library changed since this list was made: check again before writing anything
            health_compute()
        issue = next((i for i in health_data()["issues"] if i["id"] == body.id), None)
        if issue is None:
            raise HTTPException(404, "That issue is gone (fixed already?)")
        fix = issue.get("fix")
        if not fix:
            raise HTTPException(409, "This one needs a look by hand.")
        if touches_readonly(issue, readonly_libraries()):
            raise HTTPException(409, "That folder is read-only.")
        version = lib_index.version
        if fix.get("kind") == "keep":
            return keep_copies(issue, fix, body.keep, version)
        done, failed = apply_per_file(fix["per_file"], f"Library health: {fix['summary']}")
        if not failed:
            health_cache["fixed"][issue["id"]] = version  # hidden until the index has the new tags
        return {"fixed": len(done), "failed": len(failed), "errors": failed[:20], "health": get_health()}

    def keep_copies(issue: dict, fix: dict, chosen: list[str] | None, version: int) -> dict:
        """Keep one copy of each group (Codetta's pick, or the one chosen) and move the rest to Recently
        deleted, as one entry in Activity that Undo puts back."""
        chosen = set(chosen or [])
        if chosen - {p for g in fix["groups"] for p in g}:
            raise HTTPException(422, "Choose a copy from this issue's list.")
        remove, kept_paths = [], []
        for group, best in zip(fix["groups"], fix["keep"]):
            picked = [p for p in group if p in chosen]
            if len(picked) > 1:
                raise HTTPException(422, "Keep one copy of each.")
            keep = picked[0] if picked else best
            kept_paths.append(keep)
            remove += [p for p in group if p != keep]
        if issue["check"] == "duplicate_album":
            for folder in remove:  # a whole folder goes only if all the music in it is this album
                root = library.resolve(folder)
                for dirpath, _, names in os.walk(root):
                    for n in names:
                        rel = library.relative(Path(dirpath) / n)
                        if Path(n).suffix.lower() in AUDIO_EXTENSIONS and _album_folder(rel) != folder:
                            raise HTTPException(409, f"“{folder.rsplit('/', 1)[-1]}” has other music in it too. "
                                                     "Open it and delete what you don't want by hand.")
        remove = [p for p in remove if library.resolve(p).exists()]
        if not remove:
            raise HTTPException(409, "Those copies aren't there any more.")
        out = delete_paths(remove, f"Library health: {fix['summary']} (“{issue['album']}”)", keep=kept_paths)
        if not out["failed"]:
            health_cache["fixed"][issue["id"]] = version
        return {"fixed": out["moved"], "failed": out["failed"], "errors": out["errors"], "health": get_health()}
