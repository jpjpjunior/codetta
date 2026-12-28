"""The import inbox: grouping, matching and filing new music."""
from __future__ import annotations

import contextlib
import os
import threading
import time
from pathlib import Path

from fastapi import HTTPException

from codetta.core import replacing
from codetta.core.engine import SUPPORTED_EXTENSIONS
from codetta.core.library import is_special
from codetta.core.catalogs import is_catalog_id, release_id_from
from codetta.core.inbox import (
    DISC_FOLDER,
    DOWNLOADING,
    FILED,
    LOCAL,
    MATCHING,
    NO_MATCH,
    READY,
    REVIEW,
    SKIPPED,
    WAITING,
    InboxStore,
)
from codetta.core.inbox import (
    ERROR as INBOX_ERROR,
)
from codetta.core.library import INBOX as INBOX_ALIAS
from codetta.core.library import LibraryPathError
from codetta.core.matching import LEVELS, MatchingStore, confident, why_unsure
from codetta.core.organize import Move, apply_moves, prune_replaced
from codetta.core.slskd import IMPORTED as SK_IMPORTED
from codetta.core.slskd import SlskdError, folder_progress
from codetta.core.subsonic import album_id_of, fingerprint
from codetta.web.common import (
    _name,
    InboxActionIn,
    InboxSettingsIn,
    log,
    MatchingIn,
    MAX_IDENTIFY,
    MBProposalIn,
    MBSearchIn,
    MBTarget,
    OrganizeIn,
)

MAX_COPY = 2000  # songs compared between two copies of an album: more than any box set has


def register(app, shared) -> None:
    activity = shared.activity
    art_cache = shared.art_cache
    catalogs = shared.catalogs
    connections = shared.connections
    fingerprinter = shared.fingerprinter
    lib_index = shared.lib_index
    library = shared.library
    mb_apply = shared.mb_apply
    mb_identify = shared.mb_identify
    mb_preview = shared.mb_preview
    mb_read = shared.mb_read
    mb_search = shared.mb_search
    mb_search_plan = shared.mb_search_plan
    most_common = shared.most_common
    notices = shared.notices
    organize_apply = shared.organize_apply
    pick_best_match = shared.pick_best_match
    require_library = shared.require_library
    settings = shared.settings
    soulseek = shared.soulseek
    soulseek_store = shared.soulseek_store
    sk_set_aside = shared.later("sk_set_aside")  # defined in routes/soulseek.py
    soulseek_matched = shared.later("soulseek_matched")  # defined in routes/soulseek.py

    inbox = InboxStore(settings.config_dir / "inbox.json", settings.inbox_settle_seconds)

    def downloads_complete(paths: list[str]) -> bool:
        """slskd says the download these files belong to is over (so they've all arrived)."""
        t = folder_progress(inbox_transfers(), {p.rsplit("/", 1)[-1] for p in paths})
        return bool(t and t.get("complete"))

    inbox.arrived = downloads_complete
    inbox_worker: dict = {"thread": None}
    inbox_wake = threading.Event()

    def inbox_tags_from(infos) -> tuple[str, str, bool]:
        has_id = any(f.barcode or f.catalognumber for f in infos)
        return (most_common(f.album for f in infos),
                most_common(f.albumartist or f.artist for f in infos),
                has_id)

    matching = MatchingStore(settings.config_dir / "matching.json")

    def confident_match(best: dict, files: list[dict]) -> bool:
        """Sure enough to write without asking, at the level chosen (Strict / Balanced / Relaxed):
        the Inbox's automatic filing and Auto-match both use this."""
        return confident(best, files, matching.level)

    def matching_out() -> dict:
        return {"confidence": matching.level,
                "levels": [{"id": k, "album": a, "single": s} for k, (a, s) in LEVELS.items()]}

    @app.get("/api/matching")
    def get_matching() -> dict:
        """How sure Codetta must be before it files (Inbox) or tags (Auto-match) an album on its own."""
        return matching_out()

    @app.put("/api/matching")
    def put_matching(body: MatchingIn) -> dict:
        try:
            matching.set(body.confidence)
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        return matching_out()

    def inbox_match(key: str) -> None:
        g = inbox.update(key, status=MATCHING, note="")
        if g is None:
            return

        def settle(**changes) -> bool:
            # Only if nothing took the album over while it was being looked up: a Soulseek request
            # claiming it (back to waiting) or a re-read of the folder (new files, a new group). The
            # answer was for files that may have been half there, and the next round looks again.
            with inbox.lock:
                if inbox.groups.get(key) is not g or g.status != MATCHING:
                    return False
                inbox.update(key, **changes)
                return True

        pre_read = mb_read(g.paths)
        title, artist, has_id = inbox_tags_from(pre_read[0])
        if not connections.enabled("musicbrainz") and not catalogs.available():
            settle(status=LOCAL, title=title, artist=artist,
                   note="Online lookups are off, so this files by its own tags.")
            return
        try:
            found = mb_search_plan(MBSearchIn(paths=g.paths), pre_read=pre_read) if (title or artist or has_id) else {"candidates": []}
            cands, recordings = found["candidates"], found.get("recordings") or {}
            sound = (connections.enabled("acoustid") and connections.enabled("musicbrainz")
                     and fingerprinter.available and len(g.paths) <= MAX_IDENTIFY)
            if sound and (not cands or cands[0]["score"] < 85):
                try:
                    heard = mb_identify(MBTarget(paths=g.paths))
                except HTTPException as exc:
                    if exc.status_code != 428:
                        raise
                    heard = {"candidates": []}  # AcoustID wants the person's key: match by tags alone
                if heard["candidates"] and (not cands or heard["candidates"][0]["score"] >= cands[0]["score"]):
                    cands, recordings = heard["candidates"], heard["recordings"]
            if not cands:
                settle(status=NO_MATCH, title=title, artist=artist,
                       note="Couldn't find this online. Tap Search to look for it yourself, or keep its own tags.")
                return
            best, _proposal, files, exact = pick_best_match(g.paths, cands, recordings, confident_match, pre_read=pre_read)
            settled = settle(status=READY if exact else REVIEW, title=best["title"], artist=best["artist"],
                             release=best, score=best["score"], recordings=recordings,
                             note="" if exact else why_unsure(best, files, title))
            if settled and exact and ask_about_copy(g):
                return
            if settled and exact and inbox_auto(key):
                inbox_file(key, automatic=True)
        except HTTPException as exc:
            if exc.status_code == 409 and key in inbox_filing:
                return  # someone tapped "File" a moment earlier: that filing carries on
            settle(status=INBOX_ERROR, title=title, artist=artist, note=str(exc.detail))

    def inbox_auto(key: str) -> bool:
        """File a confident match without asking? Soulseek downloads follow the
        Soulseek setting (review by default), everything else the inbox's."""
        g = inbox.groups.get(key)
        if g is not None and g.source:
            return not soulseek_store.settings.review
        return inbox.settings.auto

    inbox_filing: set[str] = set()
    inbox_filing_lock = threading.Lock()

    def inbox_file(key: str, release: str | None = None, recordings: dict | None = None, automatic: bool = False,
                   tagged: bool = False, replace: bool = False) -> dict:
        """File one album. A second request for the same album while it's being filed (a double
        tap, or "File all" while it's filing itself) is turned away instead of running twice."""
        with inbox_filing_lock:
            if key in inbox_filing:
                raise HTTPException(409, "This album is already being filed.")
            inbox_filing.add(key)
        try:
            return inbox_file_locked(key, release, recordings, automatic, tagged, replace)
        finally:
            with inbox_filing_lock:
                inbox_filing.discard(key)

    def inbox_file_locked(key: str, release: str | None, recordings: dict | None, automatic: bool, tagged: bool = False,
                          replace: bool = False) -> dict:
        g = inbox.groups.get(key)
        if g is None:
            raise HTTPException(404, "That album is no longer in the inbox")
        release = release or (g.release or {}).get("id")
        notes, moved_to, applied, aside = [], None, None, None
        old = None
        if replace:
            old = inbox_owned(g, fresh=True)
            if not old or not old["same"]:
                raise HTTPException(409, "The copy you had isn't in your library any more, so there's nothing to replace.")
        elif g.upgrade:
            old = {"folder": g.upgrade}
        if release and not tagged:  # after a review, the tags are already written as chosen there
            res = mb_apply(MBProposalIn(paths=g.paths, release=release, recordings=recordings or g.recordings,
                                        genres=inbox.settings.genres))
            applied = res.get("release")  # the full summary of what was written
            if res["failed"]:
                notes.append("1 song couldn't be tagged" if res["failed"] == 1 else f"{res['failed']} songs couldn't be tagged")
                why = next((r["error"] for r in res["results"] if not r["ok"] and r.get("error")), "")
                if why:
                    notes.append(why)
        if old and not notes:
            aside = set_aside(old["folder"], old.get("paths"))
            notes.extend(aside["problems"])
            if aside["problems"]:  # all of it, or none: never half an album moved out of the way
                put_back(aside)
        # Not tagged: it stays in the inbox, to try again. Filed now, it would go by its old tags.
        # Nor beside the album it was to replace, when that one couldn't be moved.
        if (inbox.settings.organize or old) and not (applied and res["failed"]) and not (aside and aside["problems"]):
            org = organize_apply(OrganizeIn(paths=g.paths, library=inbox.settings.library or None))
            ok = [r for r in org["results"] if r["ok"]]
            if ok:
                moved_to = ok[0]["dst"].rsplit("/", 1)[0]
            untagged = sum("Not enough tags" in h["reason"] for h in org["held"])
            stuck = org["failed"] + len(org["held"]) - untagged
            if stuck:
                notes.append(f"{stuck} file(s) couldn't move: a file with that name is already in your library (a duplicate?)")
            if untagged:
                notes.append(f"{untagged} file(s) have no artist or album tags yet, so they stayed in the inbox")
            if aside and ok:
                take_over(aside, ok)
            elif aside:
                put_back(aside)
                notes.append("The album you had is still in place")
        inbox_owned_cache.clear()
        status = FILED if not notes else INBOX_ERROR
        # Filed by itself: no notification (that's what you asked for). One that couldn't be filed
        # is in the summary at the end of the round (inbox_summary).
        inbox.update(key, status=status, dest=moved_to or "",
                     note="; ".join(notes) or (f"Filed in {moved_to}" if moved_to else "Tagged"),
                     # Another edition than the suggestion: keep its full summary (title, labels…), not
                     # just its ID, so the Inbox can describe it (#4).
                     release=g.release if not release or (g.release or {}).get("id") == release else (applied or {"id": release}))
        job = soulseek_store.jobs.get(g.source) if g.source else None
        if job is not None and status == FILED:
            soulseek_store.update(job, status=SK_IMPORTED, note=f"Filed in {moved_to}" if moved_to else "Filed")
        return {"status": status, "moved_to": moved_to, "note": "; ".join(notes), "replaced": bool(aside and moved_to)}

    def set_aside(folder: str, songs: list[str] | None = None) -> dict:
        """Move the album being replaced out of the library, into the config folder ("@replaced"),
        as one undoable activity entry. With ``songs``, only those (and what goes with them) when the
        folder holds other music too. Returns its moves, the entry's ID and any problems."""
        out: dict = {"folder": folder, "problems": [], "moved": [], "entry": None, "tracks": {}}
        try:
            top = library.resolve(folder)
        except LibraryPathError as exc:
            return {**out, "problems": [str(exc)]}
        if is_special(folder) or not top.is_dir() or (not folder and not songs):
            return out  # nothing there (any more): the download is simply new
        if library.in_readonly_library(folder):
            return {**out, "problems": ["That library is read-only, so the old album was left alone"]}
        root = not folder or library.is_library_root(folder)
        if root and not songs:
            return {**out, "problems": ["A mounted or linked library folder can't be moved aside"]}
        rels: list[str] = []
        if not root:
            rels = [library.relative(Path(d) / n) for d, _, names in os.walk(top) for n in names]
        music = {r for r in rels if Path(r).suffix.lower() in SUPPORTED_EXTENSIONS}
        if songs and (root or music - set(songs)):  # other albums live here too: they, and their cover, stay
            rels, music = list(songs), set(songs)
        out["tracks"] = {p: t for p, (_, _, t) in lib_index.stored(sorted(music)).items() if not t.get("error")}
        stamp = time.strftime("%Y%m%d-%H%M%S")
        moves = [Move(rel, f"@replaced/{stamp}/{rel}", "move") for rel in rels]
        results = apply_moves(library.resolve, moves, library_roots=library.library_roots())
        moved = [pair for r in results if r.ok for pair in r.moved]
        failed = [r for r in results if not r.ok]
        if moved:
            entry = activity.add("organize", f"Set aside {_name(folder) or 'an album'} for its upgrade", ok=not failed,
                                 files=[a for a, _ in moved], changes=[{"key": "location", "old": folder, "new": "(replaced)"}],
                                 errors=[{"path": r.src, "error": r.error or ""} for r in failed],
                                 undo={"type": "moves", "moves": [list(p) for p in moved]})
            out.update(moved=moved, entry=entry["id"])
            lib_index.mark_dirty([a for a, _ in moved])
            art_cache.clear()
        if failed:
            out["problems"] = [f"{len(failed)} file(s) of the old album couldn't be moved aside"]
        return out

    def put_back(aside: dict) -> None:
        """The new copy couldn't be filed after all: the old album goes back where it was."""
        if not aside["moved"]:
            return
        results = apply_moves(library.resolve, [Move(b, a, "move") for a, b in aside["moved"]],
                              library_roots=library.library_roots())
        back = [pair for r in results if r.ok for pair in r.moved]
        failed = [r for r in results if not r.ok]
        activity.add("undo", f"Put {_name(aside['folder']) or 'an album'} back: its new copy couldn't be filed", ok=not failed,
                     files=[b for _, b in back], errors=[{"path": r.src, "error": r.error or ""} for r in failed],
                     undo={"type": "moves", "moves": [list(p) for p in back]} if back else None, undoes=aside["entry"])
        lib_index.mark_dirty([b for _, b in back])
        art_cache.clear()

    def take_over(aside: dict, filed: list[dict]) -> None:
        """Everyone's favourites, ratings, plays and playlist places go from the old songs to the new
        ones. Kept with the entry in Activity, so undoing the replacement hands them back."""
        old = aside["tracks"]
        came_from = {r["dst"]: r["src"] for r in filed}
        _, metas, _ = mb_read(list(came_from))
        new = {p: replacing.as_track(m) for p, m in metas.items()}
        kept_at = dict(aside["moved"])
        pairs = {a: b for a, b in replacing.pair_songs(old, new).items() if a in kept_at}
        fps = {b: fingerprint(new[b]["tags"], new[b]["duration"] or 0) for b in pairs.values()}
        albums = {album_id_of(a, old[a].get("tags") or {}): album_id_of(b, new[b]["tags"]) for a, b in pairs.items()}
        for store in shared.listening_hub.all():
            store.move([(kept_at[a], b) for a, b in pairs.items()], fps)
            for was, now in albums.items():
                store.move_album(was, now)
        if aside["entry"] is not None and pairs:
            activity.amend_undo(aside["entry"], heirs=[[b, came_from[b], a] for a, b in pairs.items()],
                                albums=[[now, was] for was, now in albums.items()])

    def inbox_run() -> None:
        done: list[str] = []
        while True:
            with inbox.lock:
                nxt = next((g.key for g in inbox.groups.values() if g.status == WAITING), None)
            if nxt is None:
                inbox_summary(done)
                return
            done.append(nxt)
            try:
                inbox_match(nxt)
                soulseek_matched(nxt)
            except Exception as exc:  # never let one album stop the queue
                log.warning("Inbox: couldn't look up %s: %s", nxt, exc)
                with inbox.lock:
                    g = inbox.groups.get(nxt)
                    if g is not None and g.status == MATCHING:  # not if it was taken over meanwhile
                        inbox.update(nxt, status=INBOX_ERROR, note="Something went wrong looking this up")

    def inbox_summary(keys: list[str]) -> None:
        """One notification when a round of lookups ends, only if albums are waiting for you. Albums
        that filed themselves don't count, nor Soulseek downloads (those have their own)."""
        groups = [g for k in keys if (g := inbox.groups.get(k)) and not g.source]
        ready = [g for g in groups if g.status in (READY, LOCAL)]
        look = [g for g in groups if g.status in (REVIEW, NO_MATCH, INBOX_ERROR)]
        waiting = ready + look
        if not waiting:
            return
        names = [g.title or g.key.rsplit("/", 1)[-1] for g in waiting]
        if len(waiting) == 1:
            g, name = waiting[0], names[0]
            if ready:
                title, body = f"“{name}” is ready to file", "Check it and file it from the inbox."
            else:
                title, body = f"“{name}” needs a look", g.note or "Codetta couldn't match it with confidence."
        else:
            shown = ", ".join(f"“{n}”" for n in names[:3])
            body = f"Among them {shown}." if len(names) > 3 else shown
            if not look:
                title = f"Your inbox has {len(ready)} albums ready to file"
            elif not ready:
                title = f"Your inbox has {len(look)} albums that need a look"
            else:
                title = f"Your inbox has {len(waiting)} albums waiting for you"
        notices.add("inbox", title, body, {"open": "inbox"})

    def inbox_start() -> None:
        t = inbox_worker["thread"]
        if t is None or not t.is_alive():
            inbox_worker["thread"] = threading.Thread(target=inbox_run, name="codetta-inbox", daemon=True)
            inbox_worker["thread"].start()

    def inbox_watch() -> None:
        last_prune = time.time()
        while not inbox_wake.wait(15 * 60):
            if time.time() - last_prune > 86400:
                last_prune = time.time()
                prune_replaced(settings.config_dir / "replaced")
                prune_replaced(settings.config_dir / "deleted")
            if inbox.settings.watch and inbox.settings.folder and library.exists():
                try:
                    inbox.sync(library)
                    inbox_start()
                except (OSError, LibraryPathError) as exc:
                    log.warning("Inbox check failed: %s", exc)

    app.state.inbox_watch = inbox_watch  # started in lifespan
    app.state.inbox_stop = inbox_wake.set

    sk_transfers: dict = {"at": 0.0, "list": []}

    def inbox_transfers() -> list[dict]:
        """slskd's downloads, while something in the inbox is still arriving (for its progress bar)."""
        if not any(g.status == DOWNLOADING for g in list(inbox.groups.values())):
            return []
        if not (connections.enabled("slskd") and soulseek_store.configured):
            return []
        if time.time() - sk_transfers["at"] > 3:
            try:
                sk_transfers["list"] = soulseek.client().all_downloads()
            except SlskdError:
                sk_transfers["list"] = []
            sk_transfers["at"] = time.time()
        return sk_transfers["list"]

    inbox_owned_cache: dict[tuple, tuple[float, dict | None]] = {}

    inbox_tracks_cache: dict[str, tuple[str, dict[str, dict]]] = {}

    def inbox_tracks(g) -> dict[str, dict]:
        """The songs of an album in the inbox, read once for as long as its files stay the same."""
        hit = inbox_tracks_cache.get(g.key)
        if hit is None or hit[0] != g.signature:
            _, metas, _ = mb_read(g.paths[:MAX_COPY])
            hit = inbox_tracks_cache[g.key] = (g.signature, {p: replacing.as_track(m) for p, m in metas.items()})
            for key in [k for k in inbox_tracks_cache if k not in inbox.groups]:
                inbox_tracks_cache.pop(key, None)
        return hit[1]

    def ask_about_copy(g) -> bool:
        """Songs you already have never file themselves a second time: the album waits for you to say
        whether it replaces the copy you have. (The rest of an album you have part of files as usual.)"""
        if g.upgrade:
            return False  # asked for as a replacement from the start
        old = inbox_owned(g, fresh=True)
        if not old or not old["same"]:
            return False
        inbox.update(g.key, status=REVIEW, note="You already have this one. Replace it, or keep both.")
        return True

    def inbox_owned(g, fresh: bool = False, until: float | None = None) -> dict | None:
        """Is this album already in the library (same release, or same album and artist)? Where, how many
        of its songs are the same ones, how many it would take away, and which copy sounds better.
        Remembered for a minute so the Inbox can refresh often; past ``until`` no more files are read."""
        rid = (g.release or {}).get("id") or ""
        ck = (g.key, g.signature, rid, g.title, g.artist)
        hit = inbox_owned_cache.get(ck)
        if hit and not fresh and time.monotonic() - hit[0] < 60:
            return hit[1]
        if fresh:
            lib_index._flush_dirty()  # an album filed a moment ago counts too
        found: set[str] = set()
        if rid and not is_catalog_id(rid):
            found = lib_index.paths_where("musicbrainz_albumid", rid)
        if not found and g.title and g.artist:
            found = lib_index.paths_where("album", g.title) & (
                lib_index.paths_where("albumartist", g.artist) | lib_index.paths_where("artist", g.artist))
        base = inbox.settings.folder
        mine = set(g.paths)
        found = {p for p in found if not is_special(p) and p not in mine and not (base and p.startswith(base + "/"))}
        # The index can be behind files moved or deleted outside Codetta: only files still there count.
        still = set()
        for p in list(found)[:MAX_COPY]:
            try:
                if library.resolve(p).is_file():
                    still.add(p)
            except (LibraryPathError, OSError, ValueError):
                pass
        if len(still) < min(len(found), MAX_COPY):
            lib_index.request_rescan()
        found = still
        out = None
        if found:
            folders: dict[str, list[str]] = {}
            for p in sorted(found):
                folder = p.rsplit("/", 1)[0] if "/" in p else ""
                if "/" in folder and DISC_FOLDER.match(folder.rsplit("/", 1)[1]):
                    folder = folder.rsplit("/", 1)[0]  # "Album/CD1" and "Album/CD2" are one album
                folders.setdefault(folder, []).append(p)
            folder, paths = max(folders.items(), key=lambda kv: len(kv[1]))
            out = {"folder": folder, "tracks": len(paths), "paths": paths, "same": 0, "only_old": 0, "quality": None}
            if until is not None and time.monotonic() > until and inbox_tracks_cache.get(g.key, ("",))[0] != g.signature:
                return out  # a very full inbox: the comparison comes with the next look
            old = {p: t for p, (_, _, t) in lib_index.stored(paths).items()}
            new = inbox_tracks(g)
            pairs = replacing.pair_songs(old, new)
            out.update(same=len(pairs), only_old=len(paths) - len(pairs),
                       quality=replacing.compare([old[a] for a in pairs], [new[b] for b in pairs.values()]))
        inbox_owned_cache[ck] = (time.monotonic(), out)
        if len(inbox_owned_cache) > 500:
            inbox_owned_cache.clear()
        return out

    def inbox_out() -> dict:
        transfers = inbox_transfers()
        until = time.monotonic() + 1.5

        def owned_out(g) -> dict | None:
            old = inbox_owned(g, until=until) if g.status not in (FILED, DOWNLOADING) else None
            return {k: v for k, v in old.items() if k != "paths"} if old else None

        with inbox.lock:
            groups = sorted(inbox.groups.values(), key=lambda g: (g.status == FILED, -g.updated if g.status == FILED else 0, g.key))
            counts = {}
            for g in groups:
                counts[g.status] = counts.get(g.status, 0) + 1
            folder = inbox.settings.folder
            running = bool(inbox_worker["thread"] and inbox_worker["thread"].is_alive())
            try:
                exists = bool(folder) and library.resolve(folder).is_dir()
            except LibraryPathError:
                exists = False
            return {
                # A downloads folder mounted outside the music folder (e.g. slskd's), offered first.
                "external": {"available": library.inbox_available(),
                             "path": str(settings.inbox_dir) if settings.inbox_dir else None},
                "libraries": [{"name": f["name"], "writable": f["writable"]} for f in library.own_folders()],
                "downloading": sum(g.status == DOWNLOADING for g in groups),
                "settings": {"folder": folder, "library": inbox.settings.library, "auto": inbox.settings.auto,
                             "organize": inbox.settings.organize, "watch": inbox.settings.watch, "genres": inbox.settings.genres},
                "folder_exists": exists,
                "online": connections.enabled("musicbrainz"),
                "running": running, "counts": counts,
                "groups": [{"key": g.key, "files": len(g.paths), "paths": g.paths[:1000], "status": g.status,
                            "title": g.title, "artist": g.artist, "release": g.release, "score": g.score,
                            "recordings": g.recordings, "note": g.note, "dest": g.dest,
                            "owned": owned_out(g),
                            "transfer": folder_progress(transfers, {p.rsplit("/", 1)[-1] for p in g.paths})
                                        if transfers and g.status == DOWNLOADING else None} for g in groups],
            }

    @app.get("/api/inbox")
    def get_inbox() -> dict:
        """The inbox: re-read its folder and look up anything new (in the background)."""
        require_library()
        if inbox.settings.folder:
            try:
                inbox.sync(library)
            except (OSError, LibraryPathError) as exc:
                raise HTTPException(500, f"Couldn't read the inbox folder: {exc}") from exc
            inbox_start()
        return inbox_out()

    @app.put("/api/inbox/settings")
    def put_inbox_settings(body: InboxSettingsIn) -> dict:
        require_library()
        folder = body.folder.strip().strip("/")
        if is_special(folder) and folder != INBOX_ALIAS and not folder.startswith(INBOX_ALIAS + "/"):
            raise HTTPException(422, "The inbox can be your downloads folder or a folder in your music folder.")
        if not folder:
            raise HTTPException(422, "Choose your downloads folder, or a folder inside your music folder (not the whole library).")
        if not library.resolve(folder).is_dir():
            raise HTTPException(422, "The downloads folder isn't mounted (see CODETTA_INBOX_DIR)." if folder.startswith("@")
                                else f"There's no folder called “{folder}” in your music folder.")
        target_lib = body.library.strip().strip("/")
        if target_lib:
            own = {f["name"]: f for f in library.own_folders()}
            if target_lib not in own:
                raise HTTPException(422, f"There's no library called “{target_lib}”.")
            if not own[target_lib]["writable"]:
                raise HTTPException(409, "That library is read-only.")
        with inbox.lock:
            if folder != inbox.settings.folder:
                inbox.groups.clear()
            inbox.settings.folder, inbox.settings.library = folder, target_lib
            inbox.settings.auto = body.auto
            inbox.settings.organize, inbox.settings.watch = body.organize, body.watch
            inbox.settings.genres = body.genres
            try:
                inbox.save()
            except OSError as exc:
                raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        return get_inbox()

    @app.post("/api/inbox/accept")
    def inbox_file_route(body: InboxActionIn) -> dict:
        """File one album: write its MusicBrainz tags (if matched) and organize it into the library."""
        require_library()
        release = None
        if body.release:
            release = release_id_from(body.release)
            if not release:
                raise HTTPException(422, "That isn't a MusicBrainz release.")
        result = inbox_file(body.key, release, body.recordings or None, tagged=body.tagged, replace=body.replace)
        return {**result, "inbox": inbox_out()}

    @app.post("/api/inbox/accept-ready")
    def inbox_file_ready() -> dict:
        """File every confident match in one go. One that can't be filed right now (MusicBrainz had a
        hiccup) never stops the others: it stays ready to file, and ``why`` says what happened."""
        require_library()
        keys = [g.key for g in list(inbox.groups.values()) if g.status == READY]
        filed, waiting, why, in_a_row = 0, 0, "", 0
        for n, k in enumerate(keys):
            try:
                g = inbox.groups.get(k)
                if g is not None and ask_about_copy(g):
                    continue  # one you have (maybe filed a moment ago, from the same batch)
                filed += inbox_file(k)["status"] == FILED
                in_a_row = 0
            except HTTPException as exc:
                if exc.status_code in (404, 409):  # gone, or already being filed (by itself or another tap)
                    continue
                waiting, why = waiting + 1, why or str(exc.detail)
                in_a_row = in_a_row + 1 if exc.status_code == 502 else 0  # 502: the lookup itself failed
                if in_a_row >= 3:  # it's down, not a hiccup: don't wait for it once per album
                    waiting += len(keys) - n - 1
                    break
            except Exception as exc:  # never let one album stop the others
                log.warning("Inbox: couldn't file %s: %s", k, exc)
                waiting, why = waiting + 1, why or "Something went wrong filing it"
        return {"filed": filed, "total": len(keys), "waiting": waiting, "why": why, "inbox": inbox_out()}

    @app.post("/api/inbox/remove")
    def inbox_remove(body: InboxActionIn) -> dict:
        """Take an album out of the inbox: its files go to Recently deleted (30 days, undoable)."""
        require_library()
        g = inbox.groups.get(body.key)
        if g is None:
            raise HTTPException(404, "That album is no longer in the inbox")
        if g.status in (FILED, MATCHING) or body.key in inbox_filing:
            raise HTTPException(409, "It's being matched or filed right now. Try again in a moment.")
        base = inbox.settings.folder
        if g.key != base and g.key.startswith(base + "/"):
            # Its folder with everything in it (disc folders, the cover, the .cue), except folders
            # that are inbox items of their own ("Artist/" with a stray track, "Artist/Album/").
            others = {k for k in inbox.groups if k.startswith(g.key + "/")}
            rels = []
            for dirpath, dirs, names in os.walk(library.resolve(g.key)):
                dirs[:] = [d for d in dirs if library.relative(Path(dirpath) / d) not in others]
                rels += [library.relative(Path(dirpath) / n) for n in names]
        else:
            rels = [p for p in g.paths if p.startswith(base + "/")]
        sk_set_aside(rels, f"Removed “{g.title or g.key.rsplit('/', 1)[-1]}” from the inbox")
        with contextlib.suppress(OSError, LibraryPathError):
            if g.key != base and g.key.startswith(base + "/"):
                for dirpath, _, _ in sorted(os.walk(library.resolve(g.key)), key=lambda x: -len(x[0])):
                    with contextlib.suppress(OSError):
                        os.rmdir(dirpath)
        with inbox.lock:
            inbox.groups.pop(g.key, None)
            inbox.save()
        return inbox_out()

    @app.post("/api/inbox/dismiss")
    def inbox_dismiss(body: InboxActionIn) -> dict:
        """Take one filed album off the list."""
        if not inbox.dismiss(body.key):
            raise HTTPException(404, "Only albums that were filed can be dismissed")
        return inbox_out()

    @app.post("/api/inbox/dismiss-all")
    def inbox_dismiss_all() -> dict:
        """Take every filed album off the list."""
        inbox.dismiss()
        return inbox_out()

    @app.post("/api/inbox/skip")
    def inbox_skip(body: InboxActionIn) -> dict:
        if inbox.update(body.key, status=SKIPPED, note="Skipped: left where it is") is None:
            raise HTTPException(404, "That album is no longer in the inbox")
        return inbox_out()

    @app.post("/api/inbox/rematch")
    def inbox_rematch(body: InboxActionIn) -> dict:
        if inbox.update(body.key, status=WAITING, note="", release=None, score=None) is None:
            raise HTTPException(404, "That album is no longer in the inbox")
        inbox_start()
        return inbox_out()

    @app.post("/api/inbox/retry-problems")
    def inbox_retry_problems() -> dict:
        """Look up everything that ran into a problem again, in one go."""
        require_library()
        with inbox.lock:
            for key in [k for k, g in inbox.groups.items() if g.status == INBOX_ERROR and k not in inbox_filing]:
                g = inbox.groups[key]
                g.status, g.note, g.release, g.score, g.updated = WAITING, "", None, None, time.time()
            inbox.save()
        inbox_start()
        return inbox_out()

    shared.share(confident_match=confident_match, inbox=inbox, inbox_file=inbox_file, inbox_start=inbox_start)
