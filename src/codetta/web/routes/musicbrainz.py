"""Matching on MusicBrainz (and Deezer/iTunes): search, editions, identify by sound, apply."""
from __future__ import annotations

import functools
import logging
import re
import threading
import time
import urllib.parse
from collections import OrderedDict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from typing import Literal

from fastapi import HTTPException, Query
from fastapi.responses import RedirectResponse, Response

from codetta.core.acoustid import FingerprintError, UserKeyNeeded, rank_releases
from codetta.core.artistrules import apply_tag_rules
from codetta.core.artwork import sniff_image_type
from codetta.core.catalogs import Catalogs, catalog_link_id, catalog_raw_ok, is_catalog_id
from codetta.core.editions import FORMATS as EDITION_FORMATS
from codetta.core.editions import edition_fit, padded_date
from codetta.core.engine import MetadataError, TrackMetadata
from codetta.core.library import LibraryPathError, audio_files
from codetta.core.health import MB_RELEASE_KEYS
from codetta.core.library import is_special
from codetta.core.mbrefresh import RefreshChecker, RefreshStore, changed_keys, fingerprint, hand_edits
from codetta.core.musicbrainz import (
    ALL_FIELDS as MB_FIELDS,
)
from codetta.core.musicbrainz import (
    DEFAULT_OFF as MB_DEFAULT_OFF,
)
from codetta.core.musicbrainz import (
    FIELD_GROUPS as MB_FIELD_GROUPS,
)
from codetta.core.musicbrainz import (
    ID_LABELS as MB_ID_LABELS,
)
from codetta.core.musicbrainz import (
    MBID_RE,
    FileInfo,
    Stopped,
    album_tags,
    candidate_signals,
    check_stopped,
    name_artists,
    clean_artist,
    clean_title,
    cover_images,
    cover_url,
    file_signals,
    normalize_barcode,
    normalize_catno,
    normalize_isrc,
    number,
    pair_files,
    pairing_fit,
    parse_release_id,
    release_tracks,
    score_candidate,
    similarity,
    song_from_name,
    song_releases,
    stoppable,
    summarize,
    track_tags,
)
from codetta.core.musicbrainz import (
    default_fields as mb_default_fields,
)
from codetta.core.providers import ProviderError
from codetta.core.tagmap import FIELDS, is_tag_supported
from codetta.core.organize import Source, script_changes, sound_of
from codetta.web.common import (
    MAX_IDENTIFY,
    MAX_PATH_CHARS,
    MAX_PATHS_PER_REQUEST,
    EditionPrefsIn,
    MBProposalIn,
    MBSearchIn,
    MBStopIn,
    MBTarget,
    _log_musicbrainz,
    _unique,
)


log = logging.getLogger("codetta")


def register(app, shared) -> None:
    acoustid = shared.acoustid
    activity = shared.activity
    art_info = shared.art_info
    art_store = shared.art_store
    catalog_fetch = shared.catalog_fetch
    connections = shared.connections
    download_art = shared.download_art
    editions = shared.editions
    engine = shared.engine
    fetch_catalog = shared.fetch_catalog
    fingerprinter = shared.fingerprinter
    lib_index = shared.lib_index
    library = shared.library
    mb = shared.mb
    classical = getattr(shared, "classical", None)
    require_connection = shared.require_connection
    require_library = shared.require_library
    refresh_store = RefreshStore(shared.settings.config_dir / "musicbrainz-refresh.sqlite3")

    def mb_targets(body: MBTarget) -> list[str]:
        if body.folder is not None:
            rels = library.list_folder(body.folder).files
        else:
            rels = _unique(body.paths)
        if not rels:
            raise HTTPException(400, "Choose an album folder or some songs first.")
        if len(rels) > MAX_PATHS_PER_REQUEST:
            raise HTTPException(422, f"Too many files for one album (max {MAX_PATHS_PER_REQUEST}).")
        return rels

    MB_READ_CACHE_MAX = 512
    mb_read_cache: OrderedDict[str, tuple[int, int, FileInfo, TrackMetadata]] = OrderedDict()
    mb_read_lock = threading.Lock()

    def _build_file_info(rel: str, meta: TrackMetadata) -> FileInfo:
        one = lambda key: (meta.tags.get(key) or [""])[0].strip()
        yr_raw = one("date") or one("originaldate")
        yr = yr_raw[:4] if len(yr_raw) >= 4 and yr_raw[:4].isdigit() else ""
        isrcs = tuple(dict.fromkeys(code for raw in (meta.tags.get("isrc") or ()) if (code := normalize_isrc(raw))))
        return FileInfo(
            path=rel, title=one("title"), artist=one("artist"), album=one("album"),
            albumartist=one("albumartist"), tracknumber=number(one("tracknumber")),
            discnumber=number(one("discnumber")), duration=meta.duration, albumid=one("musicbrainz_albumid").lower(),
            barcode=normalize_barcode(one("barcode")), catalognumber=one("catalognumber"),
            year=yr, isrcs=isrcs,
        )

    def _evict_mb_read(paths: Iterable[str]) -> None:
        with mb_read_lock:
            for p in paths:
                mb_read_cache.pop(p, None)

    def mb_read(rels: list[str]) -> tuple[list[FileInfo], dict[str, TrackMetadata], dict[str, str]]:
        """Read tags/duration for ``rels`` once, reusing a stat-validated cache across Search → Preview → Apply
        and parallelizing cold disk reads on albums with >4 tracks."""
        hits: dict[str, tuple[FileInfo, TrackMetadata]] = {}
        misses: list[tuple[str, object, int | None, int | None]] = []
        errors: dict[str, str] = {}
        for rel in rels:
            try:
                target = library.resolve(rel)
                st = target.stat()
                mtime_ns, size = st.st_mtime_ns, st.st_size
            except (LibraryPathError, OSError) as exc:
                errors[rel] = str(exc)
                continue
            with mb_read_lock:
                cached = mb_read_cache.get(rel)
                if cached is not None and cached[0] == mtime_ns and cached[1] == size:
                    mb_read_cache.move_to_end(rel)
                    hits[rel] = (cached[2], cached[3])
                    continue
            misses.append((rel, target, mtime_ns, size))

        def load_one(item: tuple[str, object, int | None, int | None]):
            rel, target, mtime_ns, size = item
            try:
                meta = engine.load_metadata(target)
            except (MetadataError, LibraryPathError, OSError) as exc:
                return rel, None, None, mtime_ns, size, str(exc)
            return rel, _build_file_info(rel, meta), meta, mtime_ns, size, None

        if len(misses) > 4:
            with ThreadPoolExecutor(max_workers=4, thread_name_prefix="codetta-read") as pool:
                loaded = list(pool.map(load_one, misses))
        else:
            loaded = [load_one(item) for item in misses]

        with mb_read_lock:
            for rel, info, meta, mtime_ns, size, err in loaded:
                if err is not None:
                    errors[rel] = err
                    mb_read_cache.pop(rel, None)
                else:
                    hits[rel] = (info, meta)
                    if mtime_ns is not None and size is not None:
                        mb_read_cache[rel] = (mtime_ns, size, info, meta)
                        mb_read_cache.move_to_end(rel)
            while len(mb_read_cache) > MB_READ_CACHE_MAX:
                mb_read_cache.popitem(last=False)

        infos, metas = [], {}
        for rel in rels:
            got = hits.get(rel)
            if got is not None:
                infos.append(got[0])
                metas[rel] = got[1]
        return infos, metas, errors

    def most_common(values) -> str:
        counts: dict[str, int] = {}
        for v in values:
            if v:
                counts[v] = counts.get(v, 0) + 1
        return max(counts, key=counts.get) if counts else ""

    catalogs = Catalogs(fetch_catalog or catalog_fetch, connections.enabled,
                        country=lambda: editions.prefs.store or editions.prefs.country,
                        discogs=shared.discogs_fetch, discogs_token=lambda: shared.discogs_token.token)

    def require_matching() -> None:
        """Matching needs MusicBrainz, Deezer or iTunes (any one of them)."""
        if not catalogs.available():
            require_connection("musicbrainz")

    def get_release(release_id: str) -> dict:
        """A full release (with tracks) from whichever source the id belongs to."""
        if is_catalog_id(release_id):
            try:
                return catalogs.release(release_id)
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
        require_connection("musicbrainz")
        return mb.release(release_id)

    def better_edition(release: dict, recording: str, title: str, duration: float | None) -> tuple[dict, str]:
        """A song search lists only a few editions of each album (Hyperballad came back on Post's DualDisc
        DVD side, a video edit, not the CD). Look through every edition for one the preferences like
        better that has this song: the same recording, or the same title at your file's length.
        Keep what was found when nothing beats it or MusicBrainz won't say."""
        group = (release.get("release-group") or {}).get("id") or ""
        fit = lambda r: edition_fit(summarize(r), editions.prefs, 1)
        here = fit(release)
        try:
            others = mb.releases_in_group(group) if MBID_RE.match(group) else []
        except ProviderError:
            return release, recording
        ranked = sorted((r for r in others if r["id"] != release.get("id") and fit(r) > here),
                        key=lambda r: (-fit(r), padded_date(r.get("date") or "")))
        for r in ranked[:2]:
            try:
                full = mb.release(r["id"])
            except ProviderError:
                continue
            tracks = [t for m in full.get("media") or [] for t in m.get("tracks") or []]
            same = next((t for t in tracks if (t.get("recording") or {}).get("id") == recording), None)
            if same is None and duration:
                same = next((t for t in tracks if similarity(title, clean_title(t.get("title") or "")) >= 0.9
                             and isinstance(t.get("length"), int) and abs(t["length"] / 1000 - duration) <= 10), None)
            rec = (same or {}).get("recording") or {}
            if MBID_RE.match(str(rec.get("id", ""))):
                return ({**r, "release-group": release.get("release-group"),
                         "artist-credit": r.get("artist-credit") or release.get("artist-credit")}, rec["id"])
        return release, recording

    def mb_release_id(text: str) -> str:
        if is_catalog_id(text.strip()):
            return text.strip()
        linked = catalog_link_id(text, itunes=connections.enabled("itunes"))  # an album link, or an iTunes id
        if linked:
            return linked
        mbid = parse_release_id(text)
        if not mbid:
            raise HTTPException(422, "Paste a release link from MusicBrainz, Apple Music or Deezer (or a MusicBrainz ID).")
        return mbid

    asking: dict[str, threading.Event] = {}  # ticket -> set when the person pressed Stop

    def can_stop(ask):
        """An endpoint the page can stop waiting for (POST /api/musicbrainz/stop with its ticket)."""
        @functools.wraps(ask)
        def wrapped(body):
            if not body.ticket:
                return ask(body)
            event = asking[body.ticket] = threading.Event()
            try:
                with stoppable(event):
                    return ask(body)
            except Stopped as exc:
                raise HTTPException(409, "Stopped.") from exc
            finally:
                asking.pop(body.ticket, None)
        return wrapped

    @app.post("/api/musicbrainz/stop", status_code=204)
    def mb_stop(body: MBStopIn) -> None:
        """Nobody is waiting for these any more: let whatever is asked next have its turn."""
        for ticket in body.tickets:
            event = asking.get(ticket)
            if event:
                event.set()

    @app.post("/api/musicbrainz/search")
    @can_stop
    def mb_search(body: MBSearchIn) -> dict:
        """Find releases that could be this album. Sends only the album/artist
        names (or the release ID you pasted) to MusicBrainz, and to Deezer / iTunes when they're on
        and MusicBrainz is off, down, or not confident."""
        return mb_search_plan(body)

    def mb_search_plan(body: MBSearchIn, *, pre_read=None) -> dict:
        require_matching()
        require_library()
        rels = mb_targets(body)
        infos, _, _ = pre_read if pre_read is not None else mb_read(rels)
        album = body.album.strip() or most_common(f.album for f in infos)
        artist = body.artist.strip() or most_common(f.albumartist or f.artist for f in infos)
        current = most_common(f.albumid for f in infos if MBID_RE.match(f.albumid))
        manual = bool(body.album.strip() or body.artist.strip())
        if body.source in ("deezer", "itunes", "discogs") and not body.release.strip():
            return catalog_only_search(body.source, infos, album, artist, len(rels), manual=manual)
        mb_only = body.source == "musicbrainz"
        search_all = body.source == "all"
        if mb_only and not body.release.strip():
            require_connection("musicbrainz")
        mb_error = None
        found = []
        # One loose song with no album tag (a single download, a YouTube rip): look for the song,
        # not an album, and offer the album it's from. Junk like "(Official Audio)" is cleaned off.
        song = None
        if len(infos) == 1 and not album and not body.release.strip() and not current:
            f = infos[0]
            t, a = clean_title(f.title), clean_artist(f.artist or f.albumartist)
            if not t:
                t, a2 = song_from_name(f.path)
                a = a or a2
            if t:
                song = (t, a)
                artist = a
        if song and connections.enabled("musicbrainz") and not search_all:
            try:
                hits = song_releases(mb.search_recordings(*song), song[0], song[1], infos[0].duration,
                                     prefer=lambda c: edition_fit(c, editions.prefs, 1))
            except ProviderError as exc:
                if mb_only:
                    raise HTTPException(502, str(exc)) from exc
                hits, mb_error = [], str(exc)
            if hits:
                rel0, rec0 = better_edition(hits[0]["release"], hits[0]["recording"], song[0], infos[0].duration)
                hits[0] = {**hits[0], "release": rel0, "recording": rec0}
                candidates = []
                for hit in hits:
                    c = summarize(hit["release"])
                    c.update(score=hit["score"], current=False, single=True)
                    candidates.append(c)
                q = {"album": "", "artist": song[1], "title": song[0], "files": 1}
                if body.source != "auto":
                    q["source"] = body.source
                return {"query": q, "current": None,
                        "candidates": candidates, "recordings": {infos[0].path: _unique([h["recording"] for h in hits])},
                        "note": None}
        if song:
            album = song[0]  # nothing found as a song: it may be a single of the same name
        fs = file_signals(infos)
        exact_hit = False
        search_started = time.monotonic()
        catno_fallback = "" if manual else most_common(f.catalognumber for f in infos if normalize_catno(f.catalognumber))
        barcode_fallback = "" if manual else fs.barcode
        can_catalog_search = (
            not mb_only and not body.release.strip() and catalogs.available()
            and bool(album or artist or barcode_fallback or catno_fallback)
        )
        cat_pool = None
        cat_future = None
        if search_all and can_catalog_search:
            cat_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="codetta-all")
            cat_future = cat_pool.submit(catalogs.search, album, artist, barcode=barcode_fallback, catno=catno_fallback)
        try:
            try:
                if body.release.strip():
                    found = [get_release(mb_release_id(body.release))]
                elif connections.enabled("musicbrainz"):
                    seen_ids: set[str] = set()

                    def add_found(items: list[dict], *, exact_score: int | None = None) -> None:
                        for item in items:
                            rid = item.get("id")
                            if rid and rid not in seen_ids:
                                seen_ids.add(rid)
                                if exact_score is not None and not isinstance(item.get("score"), int):
                                    item = {**item, "score": exact_score}
                                found.append(item)

                    # 1. Exact pressing lookup by barcode or catalog number when the user didn't type a manual search.
                    if not body.album.strip() and not body.artist.strip():
                        if fs.barcode:
                            add_found(mb.search_by_barcode(fs.barcode), exact_score=100)
                        elif fs.catno:
                            catno_raw = most_common(f.catalognumber for f in infos if normalize_catno(f.catalognumber))
                            add_found(mb.search_by_catno(catno_raw, artist), exact_score=100)
                        if found:
                            for r in found:
                                sr = summarize(r)
                                sig = candidate_signals(sr, infos, fs)
                                sc = score_candidate(sr, infos, album, artist, fs)
                                if sr["track_count"] == len(infos) and (sc >= 90 or ((sig["barcode"] or sig["catno"]) and sc >= 75)):
                                    exact_hit = True
                                    break
                    if not exact_hit and (album or artist):
                        add_found(mb.search(album, artist))
                    if current and not body.album.strip() and not body.artist.strip() and current not in seen_ids:
                        try:  # already tagged with a release: offer it first
                            rel_cur = mb.release(current)
                            seen_ids.add(current)
                            found.insert(0, rel_cur)
                        except ProviderError:
                            pass
            except ProviderError as exc:
                if mb_only or not catalogs.available() or body.release.strip():
                    raise HTTPException(502, str(exc)) from exc
                mb_error = str(exc)  # MusicBrainz is down: Deezer / iTunes / Discogs can still answer
            candidates = []
            for r in found:
                c = summarize(r)
                c["score"] = score_candidate(c, infos, album, artist, fs)
                c["current"] = c["id"] == current
                candidates.append(c)

            # 2. Full-album release-group edition drill-down: Lucene's top 10 hits often miss the specific
            # pressing matching your track/disc count or edition preferences (format/country). Skipped when
            # an exact barcode/catno pressing already hit, or when MusicBrainz is already slow/busy.
            if (not body.release.strip() and not exact_hit and connections.enabled("musicbrainz")
                    and len(infos) > 1 and candidates
                    and not getattr(mb, "recently_busy", False)
                    and (time.monotonic() - search_started) <= 8.0):
                mb_cands = [c for c in candidates if c["source"] == "musicbrainz" and c.get("release_group")]
                top = max(mb_cands, key=lambda c: c["score"]) if mb_cands else None
                if top and (not album or similarity(album, top["title"]) >= 0.7) and (not artist or similarity(artist, top["artist"]) >= 0.7):
                    exact_editions = [
                        c for c in mb_cands
                        if c["track_count"] == len(infos) and (fs.disc_count <= 1 or c.get("disc_count") == fs.disc_count)
                    ]
                    want_pref = editions.prefs.format != "any" or bool(editions.prefs.country)
                    pref_min = (3 if editions.prefs.format != "any" else 0) + (1 if editions.prefs.country else 0) + 1
                    pref_ok = any(edition_fit(c, editions.prefs, len(infos)) >= pref_min for c in exact_editions)
                    if not exact_editions or (want_pref and not pref_ok):
                        try:
                            group_rels = mb.releases_in_group(top["release_group"])
                        except ProviderError:
                            group_rels = []
                        have_ids = {c["id"] for c in candidates}
                        top_rg = next((r.get("release-group") for r in found if r.get("id") == top["id"]), None)
                        top_mb_score = top.get("mb_score") or 90
                        for r in group_rels:
                            rid = r.get("id")
                            if not rid or rid in have_ids:
                                continue
                            enriched = {
                                **r,
                                "release-group": r.get("release-group") or top_rg or {"id": top["release_group"]},
                                "score": r.get("score") if isinstance(r.get("score"), int) else top_mb_score,
                            }
                            c = summarize(enriched)
                            if exact_editions and c["track_count"] != len(infos):
                                continue
                            c["score"] = score_candidate(c, infos, album, artist, fs)
                            c["current"] = c["id"] == current
                            candidates.append(c)
                            have_ids.add(rid)

            if can_catalog_search and (search_all or not candidates or max(c["score"] for c in candidates) < 70):
                # Fallback (in "auto"): MusicBrainz is off, down, has nothing, or nothing it has fits well.
                # In "all": already running concurrently with MusicBrainz above.
                try:
                    cat_results = cat_future.result() if cat_future is not None else catalogs.search(
                        album, artist, barcode=barcode_fallback, catno=catno_fallback)
                    for r in cat_results:
                        c = summarize(r)
                        c["score"] = score_candidate(c, infos, album, artist, fs)
                        c["current"] = False
                        candidates.append(c)
                except ProviderError as exc:
                    if not candidates:
                        raise HTTPException(502, mb_error or str(exc)) from exc
        finally:
            if cat_pool is not None:
                cat_pool.shutdown(wait=False, cancel_futures=True)
        if not body.release.strip():  # preferences only reorder; the score stays what it is
            def _rank(c: dict) -> tuple:
                sig = candidate_signals(c, infos, fs)
                return (
                    not c["current"],
                    -(c["score"] + edition_fit(c, editions.prefs, len(rels))),
                    -int(sig["barcode"]),
                    -int(sig["catno"]),
                    padded_date(c["date"]),
                )
            candidates.sort(key=_rank)
            candidates = candidates[:20 if search_all else 15]
        q = {"album": album, "artist": artist, "files": len(rels)}
        if body.source != "auto":
            q["source"] = body.source
        return {"query": q, "current": current or None,
                "candidates": candidates, "recordings": {}, "note": f"MusicBrainz didn't answer ({mb_error}), so these come from other sources." if mb_error else None}

    HARMONY = "https://harmony.pulsewidth.org.uk/release"
    HARMONY_GET_PATHS = 60  # search results in a link: an album's worth

    @app.get("/api/harmony/open")
    def harmony_open(folder: str | None = Query(None, max_length=MAX_PATH_CHARS),
                     path: list[str] = Query(default=[])) -> RedirectResponse:
        """Open in Harmony, for the new tab itself: it goes straight to Harmony with the album looked
        up. Done here rather than by the page because on iPhones the page behind a new tab is paused
        and its request cut off. Anything that stops the lookup opens Harmony's own page, empty."""
        try:
            if len(path) > HARMONY_GET_PATHS:
                raise ValueError("too many files for a link")
            url = harmony_link(MBTarget(folder=folder, paths=path))["url"]
        except Exception as exc:  # noqa: BLE001 - Harmony itself is the fallback
            log.info("Open in Harmony: %s", getattr(exc, "detail", exc))
            url = HARMONY
        return RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store"})

    @app.post("/api/harmony")
    def harmony_link(body: MBTarget) -> dict:
        """A link that opens Harmony (a MusicBrainz importer) with this album already looked up, for
        albums MusicBrainz doesn't have yet. Harmony looks albums up by barcode or by a store link,
        not by name: so the album's barcode if the files have one, else its Deezer or iTunes page
        (found by album and artist, only when that connection is on)."""
        require_library()
        rels = mb_targets(body)
        infos, metas, _ = mb_read(rels)
        album = most_common(f.album for f in infos)
        artist = most_common(f.albumartist or f.artist for f in infos)
        codes = [re.sub(r"\D", "", (m.tags.get("barcode") or [""])[0]) for m in metas.values()]
        barcode = most_common(c for c in codes if 8 <= len(c) <= 14)
        if barcode:
            return {"url": f"{HARMONY}?{urllib.parse.urlencode({'gtin': barcode, 'category': 'default'})}",
                    "how": "barcode", "found": barcode}
        if not (album or artist):
            raise HTTPException(422, "These files have no album, artist or barcode for Harmony to look up.")
        sources = [s for s in ("deezer", "itunes") if connections.enabled(s)]
        if not sources:
            raise HTTPException(409, "Harmony looks albums up by barcode or by a store link. These files have no barcode: "
                                     "turn on Deezer or iTunes in Settings → Connections so Codetta can find the album's link.")
        best = None
        for source in sources:
            try:
                for r in catalogs.search(album, artist, limit=5, only=source):
                    c = summarize(r)
                    score = score_candidate(c, infos, album, artist)
                    if r.get("_url") and score >= 60 and (best is None or score > best[0]):
                        best = (score, r["_url"], source, f"{r.get('_artist') or ''} – {r.get('title') or ''}".strip(" –"))
            except ProviderError:
                continue
            if best and best[0] >= 85:
                break  # good enough: no need to ask the next store
        if not best:
            raise HTTPException(404, f"Couldn't find “{album or artist}” on {' or '.join(s.title() if s == 'deezer' else 'iTunes' for s in sources)} "
                                     "to give Harmony a link. If you have a store link for it, paste it into Harmony yourself.")
        return {"url": f"{HARMONY}?{urllib.parse.urlencode({'url': best[1], 'category': 'default'})}",
                "how": best[2], "found": best[3]}

    def catalog_only_search(source: str, infos: list, album: str, artist: str, files: int, *, manual: bool = False) -> dict:
        """Match on Deezer / iTunes / Discogs: that source only, the same review afterwards."""
        require_connection(source)
        if not album and len(infos) == 1:  # a loose song: its title is the best guess at the album (a single)
            t, a = clean_title(infos[0].title), clean_artist(infos[0].artist or infos[0].albumartist)
            if not t:
                t, a2 = song_from_name(infos[0].path)
                a = a or a2
            album, artist = t, artist or a
        fs = file_signals(infos)
        barcode = "" if manual else fs.barcode
        catno = "" if manual else most_common(f.catalognumber for f in infos if normalize_catno(f.catalognumber))
        can_press_search = source == "discogs" and bool(barcode or catno)
        if not (album or artist or can_press_search):
            raise HTTPException(422, "These files have no album or artist to search for. Type one in.")
        try:
            found = catalogs.search(album, artist, limit=10, only=source, barcode=barcode, catno=catno)
        except LookupError as exc:  # Discogs without a token (or one it turned down): before ProviderError, which it is too
            raise HTTPException(409, str(exc)) from exc
        except ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        candidates = []
        for r in found:
            c = summarize(r)
            c["score"] = score_candidate(c, infos, album, artist, fs)
            c["current"] = False
            candidates.append(c)
        candidates.sort(key=lambda c: (
            -(c["score"] + edition_fit(c, editions.prefs, files)),
            -int(candidate_signals(c, infos, fs)["barcode"]),
            -int(candidate_signals(c, infos, fs)["catno"]),
        ))
        return {"query": {"album": album, "artist": artist, "files": files, "source": source}, "current": None,
                "candidates": candidates, "recordings": {}, "note": None}

    @app.get("/api/musicbrainz/editions")
    def mb_editions(release: str = Query(..., max_length=500)) -> dict:
        """Every edition of the album this release belongs to, with the one your preferences like best."""
        require_connection("musicbrainz")
        mbid = mb_release_id(release)
        if is_catalog_id(mbid):
            raise HTTPException(422, "Editions come from MusicBrainz; this album came from another source.")
        try:
            rel = get_release(mbid)
            group = (rel.get("release-group") or {})
            found = mb.releases_in_group(group.get("id") or "")
        except ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        out = []
        for r in found:
            c = summarize(r)
            c["fit"] = edition_fit(c, editions.prefs)
            c["current"] = c["id"] == mbid
            out.append(c)
        out.sort(key=lambda c: (c["date"] or "9999", c["country"]))
        # Your preferences first, then the earliest edition (a bare "1977" counts as late in 1977, so a
        # dated original wins over an undated pressing from the same year).
        best = min(out, key=lambda c: (-c["fit"], padded_date(c["date"])), default=None)
        for c in out:
            c["recommended"] = best is not None and c["id"] == best["id"]
        return {"title": group.get("title") or rel.get("title") or "", "first": group.get("first-release-date") or "",
                "editions": out}

    @app.get("/api/editions")
    def get_edition_prefs() -> dict:
        """Which edition of an album Codetta prefers when it matches on its own."""
        return {**asdict(editions.prefs), "formats": list(EDITION_FORMATS)}

    @app.put("/api/editions")
    def put_edition_prefs(body: EditionPrefsIn) -> dict:
        try:
            editions.set(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return get_edition_prefs()

    @app.post("/api/musicbrainz/identify")
    @can_stop
    def mb_identify(body: MBTarget) -> dict:
        """Recognise the files by their sound: fingerprint them here, ask AcoustID
        which recordings they are, and offer the releases holding most of them."""
        require_connection("musicbrainz")
        require_connection("acoustid")
        require_library()
        if not fingerprinter.available:
            raise HTTPException(503, "The fingerprint tool (fpcalc) isn't installed on this server. "
                                     "It's included in the Docker image; elsewhere install Chromaprint.")
        rels = mb_targets(body)
        if len(rels) > MAX_IDENTIFY:
            raise HTTPException(422, f"Identify by sound works on up to {MAX_IDENTIFY} songs at a time "
                                     "(one album). Select fewer songs.")
        infos, _, read_errors = mb_read(rels)
        readable = [f.path for f in infos]
        prints = fingerprinter.many([library.resolve(r) for r in readable])
        check_stopped()
        ok = [(rel, fp) for rel, fp in zip(readable, prints) if not isinstance(fp, FingerprintError)]
        try:
            found = acoustid.lookup([fp for _, fp in ok]) if ok else []
        except UserKeyNeeded as exc:  # 428: the page offers "Connect AcoustID"
            raise HTTPException(428, str(exc)) from exc
        except ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        heard = {rel: recs for (rel, _), recs in zip(ok, found)}
        files = []
        for rel in rels:
            if rel in read_errors:
                files.append({"path": rel, "status": "error", "error": read_errors[rel]})
                continue
            fp = prints[readable.index(rel)]
            if isinstance(fp, FingerprintError):
                files.append({"path": rel, "status": "error", "error": str(fp)})
            elif heard.get(rel):
                top = heard[rel][0]
                files.append({"path": rel, "status": "identified", "recording": {
                    "id": top.id, "title": top.title, "artist": top.artist, "score": round(top.score * 100)}})
            else:
                files.append({"path": rel, "status": "unknown"})
        ranked = rank_releases(heard, limit=25)
        try:
            found_releases = mb.releases_by_id([rid for rid, _ in ranked]) if ranked else []
        except ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        covered = dict(ranked)
        n = len(rels)
        candidates = []
        for r in found_releases:
            c = summarize(r)
            tracks = c.get("track_count") or 0
            fit = 1.0 if tracks == n else max(0.0, 1 - abs(tracks - n) / max(n, tracks or 1) * 2)
            c["heard"] = covered.get(c["id"], 0)
            c["score"] = round(100 * (0.75 * c["heard"] / max(1, n) + 0.25 * fit))
            c["current"] = False
            candidates.append(c)
        candidates.sort(key=lambda c: -c["score"])
        identified = sum(f["status"] == "identified" for f in files)
        return {
            "query": {"album": "", "artist": "", "files": n},
            "identified": identified, "total": n,
            "files": files,
            "recordings": {rel: [r.id for r in recs[:20]] for rel, recs in heard.items() if recs},
            "candidates": candidates[:15],
        }

    def release_album(release: dict) -> dict[str, list[str]]:
        """The album-wide tags Codetta writes for a release (with the edition settings)."""
        album = album_tags(release)
        if editions.prefs.original_year and (album.get("originaldate") or [""])[0]:
            album["date"] = list(album["originaldate"])  # the album's own year, not a reissue's
        return album

    def release_fingerprint(release: dict) -> dict[str, str]:
        from codetta.core.musicbrainz import _work_movement_counts
        album = release_album(release)
        wc = _work_movement_counts(release)
        return fingerprint((t.id, track_tags(release, t, album, work_counts=wc)) for t in release_tracks(release))

    def refresh_release(infos: list[FileInfo], given: str, fresh: bool) -> dict:
        """The release these files are tagged with; ``fresh`` asks MusicBrainz again (the dialog
        does when it opens; its later previews and the write reuse that answer)."""
        mbid = parse_release_id(given) if given else most_common(f.albumid for f in infos)
        if not mbid or not MBID_RE.match(mbid):
            raise HTTPException(422, "These songs haven't been matched on MusicBrainz yet, so there's nothing "
                                     "to update. Use Match on MusicBrainz instead.")
        require_connection("musicbrainz")
        return mb.release(mbid, fresh=fresh)

    def mb_proposal(body: MBProposalIn, *, pre_read=None, check_art: bool = True) -> tuple[dict, dict]:
        """What applying this release would change, per file. Returns (proposal, release)."""
        require_matching()
        require_library()
        rels = mb_targets(body)
        if pre_read is None and not body.refresh:
            rel_id = mb_release_id(body.release)
            read_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="codetta-preread")
            read_future = read_pool.submit(mb_read, rels)
            try:
                release = get_release(rel_id)
                infos, metas, errors = read_future.result()
            except ProviderError as exc:
                raise HTTPException(502, str(exc)) from exc
            finally:
                read_pool.shutdown(wait=False, cancel_futures=True)
        else:
            infos, metas, errors = pre_read if pre_read is not None else mb_read(rels)
            try:
                release = refresh_release(infos, body.release, body.fresh) if body.refresh else get_release(mb_release_id(body.release))
            except ProviderError as exc:
                raise HTTPException(502, str(exc)) from exc
        # The tags are written from a copy with the artists named your way (Settings: Artist names); what's
        # remembered and compared ("updated on MusicBrainz since") stays MusicBrainz's own, so changing
        # that setting never looks like a change on MusicBrainz.
        named = name_artists(release, editions.prefs.artist_names, editions.prefs.artist_language)
        tracks = release_tracks(named)
        if not tracks:
            raise HTTPException(422, "This release has no track list on MusicBrainz yet.")
        heard = {p: [r for r in ids[:20] if MBID_RE.match(r)] for p, ids in body.recordings.items() if p in metas}
        pairs = pair_files(infos, tracks, {p: t for p, t in body.pairs.items() if p in metas}, heard)
        album = release_album(named)
        wanted = set(mb_default_fields(body.genres) if body.fields is None else body.fields) & set(MB_FIELDS)
        summary = summarize(named)
        since, hand, held_total = None, {}, 0
        if body.refresh:
            from codetta.core.musicbrainz import _work_movement_counts
            seen = refresh_store.seen(release["id"])
            raw_album = release_album(release)
            raw_wc = _work_movement_counts(release)
            now = fingerprint((t.id, track_tags(release, t, raw_album, work_counts=raw_wc)) for t in release_tracks(release))
            since = changed_keys(seen, now) if seen is not None else None
            hand = hand_edits(*activity.history(), rels)
        # Load per-match automations once per album instead of re-reading config files on every track.
        auto = getattr(shared, "auto_changes", None)
        rules = shared.artist_rules() if hasattr(shared, "artist_rules") else []
        scripts = shared.tagger_scripts() if hasattr(shared, "tagger_scripts") else []
        script_album: dict = {}  # what tagger scripts' $set_a keep, shared by this album's songs
        script_run: dict = {}
        from codetta.core.musicbrainz import _work_movement_counts
        named_wc = _work_movement_counts(named)
        paired_tags: dict[str, dict[str, list[str]]] = {}
        for rel in rels:
            if rel in errors:
                continue
            tr = pairs[rel].track
            if tr and tr.id not in paired_tags:
                paired_tags[tr.id] = track_tags(named, tr, album, work_counts=named_wc)
        if not body.refresh and classical is not None and paired_tags and (wanted & {"composer", "grouping"}):
            try:
                enriched = classical.enrich_tracks(named, paired_tags)
            except ProviderError:
                enriched = {}
            for tid, patch in enriched.items():
                if tid in paired_tags:
                    paired_tags[tid] = {**paired_tags[tid], **patch}
        art_meta_map: dict[str, tuple[int, int, str | None]] = {}
        cached_stats: dict[str, tuple[int, int]] = {}
        if check_art:
            ok_rels = [r for r in rels if r not in errors]
            art_meta_map = lib_index.art_meta_many(ok_rels)
            with mb_read_lock:
                for r in ok_rels:
                    entry = mb_read_cache.get(r)
                    if entry is not None:
                        cached_stats[r] = (entry[0], entry[1])
        files = []
        for rel in rels:
            if rel in errors:
                files.append({"path": rel, "error": errors[rel], "track": None, "changes": {}})
                continue
            meta, pairing = metas[rel], pairs[rel]
            changes, unsupported, held = {}, [], {}
            if pairing.track:
                for key, new in paired_tags[pairing.track.id].items():
                    if key not in wanted:
                        continue
                    if not is_tag_supported(meta.format or "", key):
                        unsupported.append(key)
                        continue
                    old = meta.tags.get(key, [])
                    if body.mode == "fill" and any(v.strip() for v in old):
                        continue
                    if old == new or (since is not None and key not in since):
                        continue  # a refresh offers only what MusicBrainz changed since
                    if key in hand.get(rel, ()) and not body.replace_hand:
                        held[key] = {"old": old, "new": new}  # changed by hand since: kept unless asked
                        continue
                    changes[key] = {"old": old, "new": new}
                # Settings → Library → After every match: Actions that run by themselves (Move "feat." to
                # the title…), on the song as the match leaves it, in the same write and the same undo.
                if auto:
                    after = {**meta.tags, **{k: c["new"] for k, c in changes.items()}}
                    for key, (new, label) in auto(after).items():
                        if not is_tag_supported(meta.format or "", key):
                            continue
                        old = meta.tags.get(key, [])
                        if (new or []) == old:
                            changes.pop(key, None)  # the action put it back as it was
                            continue
                        changes[key] = {"old": old, "new": new or [], "by": label}
                # Settings → Library → Artist name rules (#70): standardize albumartist on every match.
                if rules:
                    after = {**meta.tags, **{k: c["new"] for k, c in changes.items()}}
                    for key, new in apply_tag_rules(after, rules).items():
                        if not is_tag_supported(meta.format or "", key):
                            continue
                        old = meta.tags.get(key, [])
                        if new == old:
                            changes.pop(key, None)
                            continue
                        changes[key] = {"old": old, "new": new, "by": "Artist name rules"}
                # Settings → Library → Tagger scripts (Picard's), on the song as the match and the actions leave
                # it, in the same write and undo: Picard runs them before it saves (#48).
                if scripts:
                    after = {**meta.tags, **{k: c["new"] for k, c in changes.items()}}
                    src = Source(rel, after, meta.format or "", "", sound_of(meta))
                    for key, new in script_changes(scripts, src, script_album, script_run).items():
                        if not is_tag_supported(meta.format or "", key):
                            continue
                        old = meta.tags.get(key, [])
                        if new == old:
                            changes.pop(key, None)  # the script put it back as the file had it
                            continue
                        changes[key] = {"old": old, "new": new, "by": "Tagger scripts"}
            held_total += len(held)
            if check_art:
                stat_pair = cached_stats.get(rel)
                target = None
                if stat_pair is not None:
                    mtime, size = stat_pair
                else:
                    target = library.resolve(rel)
                    try:
                        st = target.stat()
                        mtime, size = st.st_mtime_ns, st.st_size
                    except OSError:
                        mtime, size = None, None
                idx_art = art_meta_map.get(rel) if mtime is not None else None
                if idx_art is not None and idx_art[0] == mtime and idx_art[1] == size:
                    has_art = idx_art[2] is not None
                else:
                    if target is None:
                        target = library.resolve(rel)
                    has_art = art_info(rel, target, mtime) is not None
            else:
                has_art = False
            files.append({
                "path": rel, "error": None,
                "track": pairing.track.to_dict() if pairing.track else None,
                "confidence": pairing.confidence, "notes": pairing.notes,
                "duration": meta.duration, "title": (meta.tags.get("title") or [""])[0],
                "changes": changes, "held": held, "unsupported": unsupported, "has_art": has_art,
                "cover": bool(pairing.track) and summary["has_cover"] is not False
                         and (body.cover == "all" or (body.cover == "missing" and not has_art)),
            })
        labels = {f.key: f.label for f in FIELDS}
        groups = [
            {"id": gid, "label": label, "default": not set(keys) <= MB_DEFAULT_OFF,
             "fields": [{"key": k, "label": labels.get(k) or MB_ID_LABELS.get(k, k)} for k in keys]}
            for gid, label, keys in MB_FIELD_GROUPS
        ]
        fit_score, max_length_diff = pairing_fit(infos, pairs)
        return {
            "release": summary,
            "tracks": [t.to_dict() for t in tracks],
            "files": files,
            "fit": round(fit_score, 3),
            "max_length_diff": round(max_length_diff, 1),
            "groups": groups,
            "fields": sorted(wanted),
            "mode": body.mode, "cover": body.cover,
            # Refresh: seen (Codetta wrote this release before), what changed on MusicBrainz since
            # (None: never seen, so every difference shows) and how many hand-made changes are kept.
            "refresh": {"seen": since is not None, "changed": sorted(since & wanted) if since is not None else None,
                        "held": held_total} if body.refresh else None,
        }, release

    @app.post("/api/musicbrainz/preview")
    @can_stop
    def mb_preview(body: MBProposalIn) -> dict:
        """Pair the files with a release's tracks and show what would change. Writes nothing
        (except, for a refresh with nothing left to write, that the album is up to date)."""
        proposal, release = mb_proposal(body)
        if body.refresh and proposal["refresh"]["seen"] and not body.fields and not body.pairs \
                and not any(f["changes"] or f["held"] for f in proposal["files"]):
            refresh_store.remember(release["id"], release_fingerprint(release))
        return proposal

    def pick_best_match(paths: list[str], candidates: list[dict], recordings: dict,
                        confident_fn, max_tries: int = 3, *, pre_read=None) -> tuple[dict, dict, list[dict], bool]:
        """Preview ``candidates[0]`` and, if it isn't confident or its track lengths are loose (> 3 s),
        check up to ``max_tries - 1`` close runner-ups so Inbox and Auto-match pick the exact pressing.
        Reads the audio files from disk only once across all candidate checks."""
        rels = _unique(paths)
        pre_read = pre_read if pre_read is not None else mb_read(rels)
        infos = pre_read[0]
        fs = file_signals(infos)

        def preview_one(release_id: str) -> dict:
            proposal, _ = mb_proposal(
                MBProposalIn(paths=rels, release=release_id, recordings=recordings),
                pre_read=pre_read, check_art=False,
            )
            return proposal

        best = candidates[0]
        proposal = preview_one(best["id"])
        files = [f for f in proposal["files"] if not f["error"]]
        exact = confident_fn(best, files)
        best_fit = float(proposal.get("fit") or 0.0)
        best_diff = float(proposal.get("max_length_diff") or 0.0)
        best_sig = candidate_signals(best, infos, fs)
        # Fast path: top candidate is already confident with tight track lengths OR an exact barcode/catno match.
        if exact and (best_diff <= 3.0 or (best_fit >= 0.96 and best_diff <= 4.0) or best_sig["barcode"] or best_sig["catno"]):
            return best, proposal, files, True
        if best.get("single") or len(candidates) <= 1 or max_tries <= 1 or getattr(mb, "recently_busy", False):
            return best, proposal, files, exact

        best_ed = edition_fit(best, editions.prefs, len(rels))
        best_high = sum(1 for f in files if f.get("confidence") == "high")
        tried = {best["id"]}
        for cand in candidates[1:]:
            if len(tried) >= max_tries:
                break
            if cand["id"] in tried:
                continue
            if exact:
                # Top candidate is already confident; only inspect runner-ups that could be a tighter-duration pressing.
                if cand.get("track_count") != len(rels) or cand.get("score", 0) < best.get("score", 0) - 5:
                    continue
                if edition_fit(cand, editions.prefs, len(rels)) < best_ed - 1:
                    continue
            else:
                if cand.get("score", 0) < best.get("score", 0) - 10:
                    continue
                # For a full album, a runner-up with a different track count can never satisfy confident().
                if not cand.get("single") and len(rels) > 1 and cand.get("track_count") != len(rels):
                    continue
            tried.add(cand["id"])
            try:
                p2 = preview_one(cand["id"])
            except HTTPException:
                continue
            f2 = [f for f in p2["files"] if not f["error"]]
            ex2 = confident_fn(cand, f2)
            fit2 = float(p2.get("fit") or 0.0)
            diff2 = float(p2.get("max_length_diff") or 0.0)
            high2 = sum(1 for f in f2 if f.get("confidence") == "high")
            better = False
            if ex2 and not exact:
                better = True
            elif ex2 and exact:
                # Prefer a clearly tighter duration fit (e.g. exact pressing vs remaster), not a tiny 1s nudge.
                better = (fit2 >= best_fit + 0.05) or (best_diff - diff2 >= 3.0 and fit2 >= best_fit)
            elif not exact and not ex2:
                better = (high2, fit2, cand.get("score", 0)) > (best_high, best_fit, best.get("score", 0))
            if better:
                best, proposal, files, exact = cand, p2, f2, ex2
                best_fit, best_diff, best_high = fit2, diff2, high2
                best_ed = edition_fit(best, editions.prefs, len(rels))
                if exact and best_diff <= 2.0:
                    break
        return best, proposal, files, exact

    cover_cache: OrderedDict[tuple[str, int | None, str], bytes | None] = OrderedDict()
    cover_lock = threading.Lock()

    def fetch_cover(mbid: str, size: int | None, image: str = "") -> bytes | None:
        key = (mbid, size, image)
        with cover_lock:
            if key in cover_cache:
                cover_cache.move_to_end(key)
                return cover_cache[key]
        kind = "release"
        if mbid.startswith("rg:"):
            kind, mbid = "release-group", mbid[3:]
        if is_catalog_id(mbid):  # Deezer / iTunes: their own cover (one size, fetched by the server)
            url = catalogs.cover(mbid)
            data = download_art(url) if url else None
        else:
            data = download_art(cover_url(mbid, size, kind=kind, image=image))
        if data is not None and sniff_image_type(data) not in ("image/jpeg", "image/png"):
            data = None  # only real JPEG/PNG covers are used (and served to the page)
        if size and size <= 500:  # only small thumbnails are kept (the candidate list)
            with cover_lock:
                cover_cache[key] = data
                while len(cover_cache) > 48:
                    cover_cache.popitem(last=False)
        return data

    cover_fallbacks: OrderedDict[tuple[str, int], bytes | None] = OrderedDict()

    def release_cover_fallback(mbid: str, size: int) -> bytes | None:
        """No cover for this exact release (new releases often have none yet): the album's other
        editions usually share it, and Deezer / iTunes (when they're on) often have it."""
        key = (mbid, size)
        with cover_lock:
            if key in cover_fallbacks:
                return cover_fallbacks[key]
        data = None
        try:
            release = mb.release(mbid)
        except (ProviderError, LookupError, HTTPException):
            release = None
        if release:
            group = (release.get("release-group") or {}).get("id")
            if group and MBID_RE.match(group):
                data = fetch_cover("rg:" + group, size)
            if data is None and catalogs.available():
                s = summarize(release)
                url = catalogs.find_cover(s.get("title") or "", s.get("artist") or "")
                found = download_art(url) if url else None
                if found is not None and sniff_image_type(found) in ("image/jpeg", "image/png"):
                    data = found
        with cover_lock:
            cover_fallbacks[key] = data
            while len(cover_fallbacks) > 48:
                cover_fallbacks.popitem(last=False)
        return data

    @app.get("/api/musicbrainz/cover/{mbid}", responses={200: {"content": {"image/jpeg": {}, "image/png": {}}}})
    def mb_cover(mbid: str, size: int = Query(250, description="250 or 500 pixels"),
                 kind: Literal["release", "release-group"] = "release",
                 image: str = Query("", pattern=r"^\d{0,20}$", description="One of the release's images instead of its front")):
        """A release's (or release group's) front cover from the Cover Art Archive, fetched
        by the server (so the page never loads anything from another site)."""
        catalog = is_catalog_id(mbid) and catalog_raw_ok(mbid)
        if catalog:
            require_connection(mbid.split(":", 1)[0])
        else:
            require_connection("musicbrainz")
        if not (MBID_RE.match(mbid) or catalog) or size not in (250, 500):
            raise HTTPException(422, "Not a release ID or thumbnail size")
        try:
            if image and (catalog or kind != "release"):
                raise HTTPException(422, "Only a MusicBrainz release has other images")
            data = fetch_cover(("rg:" if kind == "release-group" else "") + mbid, size, image)
            if data is None and kind == "release" and not catalog and not image:
                data = release_cover_fallback(mbid, size)
        except ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        if data is None:
            raise HTTPException(404, "No cover art for this release")
        return Response(data, media_type=sniff_image_type(data), headers={"Cache-Control": "private, max-age=86400"})

    cover_lists: OrderedDict[str, list] = OrderedDict()

    @app.get("/api/musicbrainz/covers/{mbid}")
    def mb_cover_images(mbid: str) -> dict:
        """Every image the Cover Art Archive has for a release (a front with its obi, a cassette's
        J-card, the back...), to choose which becomes the cover."""
        require_connection("musicbrainz")
        if not MBID_RE.match(mbid):
            raise HTTPException(422, "Not a release ID")
        with cover_lock:
            if mbid in cover_lists:
                return {"images": cover_lists[mbid]}
        try:
            images = cover_images(mb.fetch, mbid)
        except ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        with cover_lock:
            cover_lists[mbid] = images
            while len(cover_lists) > 64:
                cover_lists.popitem(last=False)
        return {"images": images}

    def mb_apply_plan(body: MBProposalIn, *, pre_read=None) -> dict:
        """Write the release's tags (and cover) to the paired files: one activity
        entry, undoable as a whole."""
        proposal, release = mb_proposal(body, pre_read=pre_read)
        summary = proposal["release"]
        art, art_error = None, None
        if any(f.get("cover") for f in proposal["files"]):
            try:
                image = body.cover_image if not is_catalog_id(summary["id"]) else ""
                art = fetch_cover(summary["id"], 1200, image) or (None if is_catalog_id(summary["id"])
                                                                   else fetch_cover(summary["id"], 500 if image else None, image))
            except ProviderError as exc:
                art_error = str(exc)
            if art is None and not is_catalog_id(summary["id"]) and catalogs.available():
                try:  # the Cover Art Archive has none: Deezer / iTunes often do
                    url = catalogs.find_cover(summary["title"], summary["artist"])
                    found = download_art(url) if url else None
                    if found is not None and sniff_image_type(found) in ("image/jpeg", "image/png"):
                        art, art_error = found, None
                except ProviderError:
                    pass
            if art is None and art_error is None:
                art_error = "No cover was found for this release"
        tag_undo, art_undo = {}, {}

        def write(f: dict) -> dict | None:
            """One file: its tags and (when asked) the cover, in a single safe write."""
            rel = f["path"]
            if f["error"]:
                return {"path": rel, "ok": False, "error": f["error"]}
            set_art = bool(f["cover"] and art)
            if not f["changes"] and not set_art:
                return None
            changes = {k: c["new"] for k, c in f["changes"].items()}
            try:
                target = library.resolve(rel)
                old = engine.read_artwork(target) if set_art else None
                if set_art:
                    meta, new = engine.update_tags_and_artwork(target, changes, art, batch=wb)
                else:
                    meta, new = engine.update_tags(target, changes, batch=wb), None
            except (MetadataError, LibraryPathError, OSError) as exc:
                return {"path": rel, "ok": False, "error": library.message(exc), "tags": 0, "cover": False}
            if f["changes"]:
                tag_undo[rel] = {"before": {k: c["old"] for k, c in f["changes"].items()},
                                 "after": {k: meta.tags.get(k, []) for k in f["changes"]}}
            if set_art:
                try:
                    before, after = art_store.save(old.data if old else None), art_store.save(new.data if new else None)
                    if before != after:
                        art_undo[rel] = {"before": before, "after": after}
                except OSError:
                    pass  # couldn't keep a copy: the cover part just won't be undoable
            return {"path": rel, "ok": True, "error": None, "tags": len(f["changes"]), "cover": set_art}

        with engine.batch() as wb:  # each folder is flushed once, at the end
            files = proposal["files"]
            if len(files) > 4:  # most of a safe write is waiting for the disk: a few at once
                with ThreadPoolExecutor(max_workers=4, thread_name_prefix="codetta-write") as pool:
                    results = [r for r in pool.map(write, files) if r is not None]
            else:
                results = [r for r in map(write, files) if r is not None]
        parts = [p for p in ({"type": "tags", "files": tag_undo}, {"type": "art", "files": art_undo}) if p["files"]]
        undo = parts[0] if len(parts) == 1 else {"type": "multi", "parts": parts} if parts else None
        failed_paths = {r["path"] for r in results if not r["ok"]}
        paired_ok = [f["path"] for f in proposal["files"]
                     if f.get("track") and not f.get("error") and f["path"] not in failed_paths]
        catalog = ({"release": summary["id"], "source": summary["source"]}
                   if summary.get("source") and summary.get("source") != "musicbrainz" and paired_ok else None)
        if results:
            _log_musicbrainz(activity, summary, proposal["files"], results, bool(art_undo), undo, body.refresh, catalog=catalog)
        if summary.get("source") == "musicbrainz" and (not results or any(r["ok"] for r in results)):
            refresh_store.remember(summary["id"], release_fingerprint(release))  # what "since" means next time
        elif catalog:
            refresh_store.record_catalog_match(paired_ok, summary["id"], summary["source"])
        # Every file that changed, including one whose tags saved but cover didn't.
        changed_paths = {r["path"] for r in results if r["ok"]} | set(tag_undo) | set(art_undo)
        _evict_mb_read(changed_paths)
        lib_index.mark_dirty(changed_paths)
        # Clear any folder sitting in Auto-match's "Need you" list once all its tracks have been matched.
        care_store = getattr(shared, "care", None)
        if care_store is not None and paired_ok and not failed_paths:
            from codetta.core import librarycare as care_mod
            paired_set = set(paired_ok)
            folders = {p.rsplit("/", 1)[0] for p in paired_ok if "/" in p}
            title = f"{summary.get('title') or ''} · {summary.get('artist') or ''}".strip(" ·")
            for folder in folders:
                cur = care_store.albums.get(folder)
                if not cur or cur.get("status") not in (care_mod.REVIEW, care_mod.ERROR):
                    continue
                try:
                    folder_paths = set(audio_files(library, folder, False, 500))
                except (LibraryPathError, OSError):
                    continue
                if folder_paths and folder_paths <= paired_set:
                    care_store.record(folder, care_mod.TAGGED, "", title)
        return {
            "release": summary,
            "results": results,
            "updated": sum(r["ok"] for r in results),
            "failed": sum(not r["ok"] for r in results),
            "cover_error": art_error,
        }

    @app.post("/api/musicbrainz/apply")
    def mb_apply(body: MBProposalIn) -> dict:
        """Write the release's tags (and cover) to the paired files: one activity
        entry, undoable as a whole."""
        return mb_apply_plan(body)

    # --- Updates on MusicBrainz: matched albums checked in the background (see core/mbrefresh.py) ---

    album_list: dict = {"version": None, "folders": []}

    def matched_albums() -> list[str]:
        """Folders holding files with a MusicBrainz release ID (worked out again only when the library changes)."""
        if album_list["version"] != lib_index.version:
            paths = lib_index.paths_with_any(MB_RELEASE_KEYS)
            album_list.update(version=lib_index.version, folders=sorted(
                {p.rsplit("/", 1)[0] for p in paths if "/" in p and not is_special(p)}))
        return album_list["folders"]

    def check_album(folder: str) -> dict | None:
        """What a refresh of this album would write now (None: nothing to check there)."""
        try:
            proposal, release = mb_proposal(MBProposalIn(folder=folder, refresh=True, fresh=True, cover="none"))
        except HTTPException as exc:
            if exc.status_code >= 500:
                raise  # MusicBrainz busy or unreachable: the checker tries again later
            return None
        except (LibraryPathError, OSError):
            return None
        changing = [f for f in proposal["files"] if f["changes"]] if proposal["refresh"]["seen"] else []
        if not changing:  # never seen (now it is), or nothing new: up to date as of today
            refresh_store.remember(release["id"], release_fingerprint(release))
        summary = proposal["release"]
        return {"release": release["id"], "changes": len(changing),
                "keys": sorted({k for f in changing for k in f["changes"]}),
                "album": summary.get("title") or "", "artist": summary.get("artist") or "",
                "tracks": len(proposal["files"])}

    def checking_on() -> bool:
        health = getattr(shared, "health_store", None)  # shared by routes/health.py
        return (connections.enabled("musicbrainz") and library.exists() and lib_index.status().ready
                and health is not None and health.enabled and "mb_updates" not in health.disabled)

    refresh_checker = RefreshChecker(refresh_store, matched_albums, check_album, checking_on)
    app.state.mbrefresh = refresh_checker
    app.state.mbrefresh_start = refresh_checker.start
    app.state.mbrefresh_stop = refresh_checker.stop

    shared.share(
        refresh_store=refresh_store, refresh_checker=refresh_checker,
        catalogs=catalogs, mb_apply=mb_apply_plan, mb_identify=mb_identify, mb_preview=mb_preview,
        mb_read=mb_read, mb_search=mb_search, mb_search_plan=mb_search_plan, most_common=most_common,
        pick_best_match=pick_best_match,
    )
