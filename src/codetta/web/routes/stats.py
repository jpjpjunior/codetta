"""Stats: your listening in numbers (core/stats.py), Codetta Wrapped, your year in music
(core/wrapped.py), and bringing in your ListenBrainz or Last.fm history (core/lbimport.py,
core/lfimport.py). Each person sees only their own."""

from __future__ import annotations

import threading
import time
from datetime import datetime
from functools import partial

from fastapi import HTTPException, Query

from codetta.core import lbimport, lfimport
from codetta.core import wrapped as wrapped_mod
from codetta.core.listenbrainz import ListenBrainzError, http_get
from codetta.core.people import current_person
from codetta.core.stats import PERIODS, SongInfo, summarize

IMPORT_BYTES = 20_000_000  # one page of 1,000 listens is a few MB at most
now = time.time  # tests set the date (Wrapped opens in December and January)


def song_infos(cat) -> dict[str, SongInfo]:
    """What Stats needs to know about every song, from the music apps' catalogue."""
    from codetta.core.subsonic import _all, _first, _split
    from codetta.core.suggest import credit_names

    cover_hashes: dict[str, str] = {}
    for aid, album in cat.albums.items():
        if album.cover:
            first = next((cat.songs[x] for x in album.songs if cat.songs[x].path == album.cover), None)
            cover_hashes[aid] = ((first.track.get("art") or {}).get("hash") or "") if first else ""
    out: dict[str, SongInfo] = {}
    hashes: dict[str, str] = {}  # each album's cover, looked up once and not for every song on it
    for s in cat.songs.values():
        tags = s.track.get("tags") or {}
        album = cat.albums.get(s.album_id)
        names: list[str] = []
        for credit in _all(tags, "artist") or ([album.artist] if album and album.artist else []):
            parts = credit_names(credit)
            for n in (parts[:-1] if len(parts) > 1 else parts):  # each name, not the whole "A & B" again
                if n and n not in names:
                    names.append(n)
        cover_hash = ""
        if album and album.cover:
            if album.id not in hashes:
                first = next((cat.songs[x] for x in album.songs if cat.songs[x].path == album.cover), None)
                hashes[album.id] = ((first.track.get("art") or {}).get("hash") or "") if first else ""
            cover_hash = hashes[album.id]
        out[s.path] = SongInfo(
            title=_first(tags, "title") or s.path.rsplit("/", 1)[-1].rsplit(".", 1)[0],
            artists=tuple(names) or ("Unknown artist",),
            album=album.name if album else "", album_id=album.id if album else "",
            album_artist=album.artist if album else "",
            genres=tuple(_split(_all(tags, "genre"))),  # "Rap, Hip-Hop" in one tag is two genres, as everywhere else
            duration=float(s.track.get("duration") or 0), cover=album.cover if album and album.cover else "",
            cover_hash=cover_hashes.get(s.album_id, ""))
    return out


def _has_tag(tags: dict, *keys: str) -> bool:
    for k in keys:
        vals = tags.get(k)
        if vals and any(str(v).strip() for v in (vals if isinstance(vals, list) else [vals])):
            return True
    return False


def _fmt_rate(rate: int | None) -> str:
    if not rate:
        return ""
    if rate >= 1_000_000:
        return f"{rate / 1_000_000:g} MHz"
    return f"{rate / 1000:g} kHz"


def _song_year(song, album) -> int | None:
    if album and getattr(album, "year", None):
        return album.year
    tags = (song.track or {}).get("tags") or {}
    for k in ("date", "originaldate", "year"):
        vals = tags.get(k)
        if vals:
            raw = str(vals[0] if isinstance(vals, list) else vals).strip()[:4]
            if raw.isdigit():
                y = int(raw)
                if 1900 <= y <= 2099:
                    return y
    return None


def library_profile(cat, extra_matched: frozenset[str] = frozenset()) -> dict:
    """Audiophile breakdown and release-year timeline of the whole library, computed in one pass."""
    from collections import Counter
    from codetta.core.quality import DSD, LOSSLESS, NAMES, quality

    if cat is None:
        return {
            "totals": {"songs": 0, "albums": 0, "artists": 0, "duration": 0, "bytes": 0},
            "tiers": {"hires": 0, "lossless": 0, "lossy": 0, "unknown": 0},
            "formats": [], "bit_depths": [], "sample_rates": [],
            "curation": {"hires": 0, "missing_lyrics": 0, "missing_replaygain": 0, "missing_art": 0, "unmatched": 0},
            "timeline": {"years": [], "decades": [], "undated_albums": 0},
        }

    tiers = Counter({"hires": 0, "lossless": 0, "lossy": 0, "unknown": 0})
    fmt_counts: Counter[tuple[str, str, str]] = Counter()  # (display_name, query_fmt, tier)
    bit_counts: Counter[tuple[str, str]] = Counter()       # (label, query)
    rate_counts: Counter[int] = Counter()
    curation = {"hires": 0, "missing_lyrics": 0, "missing_replaygain": 0, "missing_art": 0, "unmatched": 0}
    total_dur = 0.0
    total_bytes = 0
    year_songs: Counter[int] = Counter()

    for s in cat.songs.values():
        t = s.track
        if not t or t.get("error"):
            continue
        total_dur += float(t.get("duration") or 0)
        total_bytes += int(getattr(s, "size", 0) or t.get("size") or 0)
        q = quality(t)
        tier = q["tier"] if q else "unknown"
        tiers[tier] += 1
        if tier == "hires":
            curation["hires"] += 1

        fmt = (t.get("format") or "").lower()
        codec = (t.get("codec") or "").lower()
        if fmt == "m4a":
            fname = "ALAC" if codec.startswith("alac") else "AAC"
            qfmt = "alac" if fname == "ALAC" else "aac"
        elif fmt == "wma" and "lossless" in codec:
            fname, qfmt = "WMA Lossless", "wma"
        elif fmt:
            fname = NAMES.get(fmt, fmt.upper())
            qfmt = fmt
        else:
            fname, qfmt = "Unknown", ""
        fmt_counts[(fname, qfmt, tier)] += 1

        bits = t.get("bits")
        if fmt in DSD:
            bit_counts[("DSD", "format:dsf")] += 1
        elif bits and bits >= 24:
            bit_counts[(f"{bits}-bit", f"bits>={bits}")] += 1
        elif bits:
            bit_counts[(f"{bits}-bit", f"bits={bits}")] += 1
        elif fmt in LOSSLESS or fname in ("ALAC", "WMA Lossless"):
            bit_counts[("Lossless", "")] += 1
        else:
            bit_counts[("Lossy", "")] += 1

        rate = t.get("sample_rate")
        if rate:
            rate_counts[int(rate)] += 1

        tags = t.get("tags") or {}
        if not _has_tag(tags, "lyrics", "unsyncedlyrics"):
            curation["missing_lyrics"] += 1
        if not _has_tag(tags, "replaygain_track_gain", "replaygain_album_gain", "r128_track_gain", "r128_album_gain"):
            curation["missing_replaygain"] += 1
        if not t.get("art"):
            curation["missing_art"] += 1
        if s.path not in extra_matched and not _has_tag(tags, "musicbrainz_albumid", "musicbrainz album id", "musicbrainz_trackid"):
            curation["unmatched"] += 1

        album = cat.albums.get(s.album_id)
        yr = _song_year(s, album)
        if yr and 1900 <= yr <= 2099:
            year_songs[yr] += 1

    year_albums: Counter[int] = Counter()
    undated_albums = 0
    for a in cat.albums.values():
        if a.year and 1900 <= a.year <= 2099:
            year_albums[a.year] += 1
        else:
            undated_albums += 1

    all_years = sorted(set(year_albums) | set(year_songs))
    years_out = [{"year": y, "albums": year_albums[y], "songs": year_songs[y]} for y in all_years]
    dec_albums: Counter[int] = Counter()
    dec_songs: Counter[int] = Counter()
    for y in all_years:
        d = (y // 10) * 10
        dec_albums[d] += year_albums[y]
        dec_songs[d] += year_songs[y]
    decades_out = [{"decade": d, "label": f"{d}s", "albums": dec_albums[d], "songs": dec_songs[d]}
                   for d in sorted(dec_albums)]

    # Merge format rows by display name (e.g. FLAC Hi-Res + FLAC Lossless -> FLAC, highest tier kept).
    tier_rank = {"hires": 3, "lossless": 2, "lossy": 1, "unknown": 0}
    merged_fmt: dict[str, dict] = {}
    for (fname, qfmt, tier), cnt in fmt_counts.items():
        cur = merged_fmt.get(fname)
        if cur is None:
            merged_fmt[fname] = {"name": fname, "query": f"format:{qfmt}" if qfmt else "", "tier": tier, "count": cnt}
        else:
            cur["count"] += cnt
            if tier_rank[tier] > tier_rank[cur["tier"]]:
                cur["tier"] = tier
    formats_out = sorted(merged_fmt.values(), key=lambda x: (-x["count"], x["name"]))
    bits_out = [{"label": lbl, "query": q, "count": cnt}
                for (lbl, q), cnt in sorted(bit_counts.items(), key=lambda kv: (-kv[1], kv[0][0]))]
    rates_out = [{"rate": r, "label": _fmt_rate(r), "count": cnt}
                 for r, cnt in sorted(rate_counts.items(), key=lambda kv: (-kv[1], -kv[0]))[:8]]

    return {
        "totals": {
            "songs": sum(tiers.values()),
            "albums": len(cat.albums),
            "artists": len(cat.artists),
            "duration": round(total_dur),
            "bytes": total_bytes,
        },
        "tiers": dict(tiers),
        "formats": formats_out,
        "bit_depths": bits_out,
        "sample_rates": rates_out,
        "curation": curation,
        "timeline": {"years": years_out, "decades": decades_out, "undated_albums": undated_albums},
    }


def register(app, shared) -> None:
    settings = shared.settings
    cache: dict = {"cat": None, "infos": {}, "library": None}
    cache_lock = threading.Lock()
    jobs: dict[str, lbimport.ImportJob] = {}
    jobs_lock = threading.Lock()
    fake = shared.listenbrainz_post  # tests
    get = (lambda url, headers: fake(url, headers, None)) if fake else partial(http_get, timeout=30, limit=IMPORT_BYTES)

    def infos(cat) -> dict[str, SongInfo]:
        refresh_store = getattr(shared, "refresh_store", None)
        matches_ver = refresh_store.matches_version if refresh_store is not None else 0
        lib_key = (cat.key, matches_ver)
        with cache_lock:
            if cache.get("infos_cat") != cat.key:
                cache["infos_cat"] = cat.key
                cache["infos"] = song_infos(cat)
            if cache["cat"] != lib_key:
                extra = refresh_store.matched_catalog_paths() if refresh_store is not None else frozenset()
                cache["cat"] = lib_key
                cache["library"] = library_profile(cat, extra_matched=extra)
            return cache["infos"]

    def track_of(cat, path: str) -> dict:
        """The whole song at ``path``, so the page can play it like any other row (just the path when it's gone)."""
        from codetta.core.subsonic import make_id
        song = cat.songs.get(make_id("s", path)) if cat else None
        return {**(song.track if song else {}), "path": path}

    def who() -> str:
        return current_person.get() or ""

    def import_out() -> dict:
        """Both imports: ListenBrainz's at the top level (as it always was), Last.fm's under "lastfm"."""
        job = jobs.get(job_key("listenbrainz"))
        lb = shared.scrobbler
        lfm = shared.lastfm
        lfm_job = jobs.get(job_key("lastfm"))
        return {"available": bool(lb.token) and shared.lb_enabled(), "has_token": bool(lb.token),
                "user_name": lb.user_name, "imported": shared.listening.history_from(lbimport.CLIENT),
                "job": job.out() if job else None,
                "lastfm": {"available": lfm.connected and lfm.app.ready and shared.lfm_enabled(), "connected": lfm.connected,
                           "user_name": lfm.user_name if lfm.connected else "",
                           "imported": shared.listening.history_from(lfimport.CLIENT),
                           "job": lfm_job.out() if lfm_job else None}}

    @app.get("/api/stats")
    def get_stats(period: str = Query("month", max_length=10), tz: int = Query(0, ge=-900, le=900)) -> dict:
        """This person's listening for a week, month, year or all time. ``tz``: their clock's minutes
        east of UTC, so "at 11 pm" and "on Monday" are theirs."""
        if period not in PERIODS:
            raise HTTPException(422, "period is week, month, year or all")
        shared.require_library()
        from codetta.core.artists import top_folders
        try:
            shared.lib_index.flush_dirty()
            cat = shared.music_catalog.get(fresh=True, wait=1.5)
            songs = infos(cat)
            lib = cache["library"]
        except Exception:  # noqa: BLE001 - no catalogue yet (still reading the library)
            cat, songs = None, {}
            lib = library_profile(None)
        folders = top_folders(settings.music_dir)
        out = summarize(shared.listening.play_history(), songs, time.time(), period, tz, folders)
        for song in out["top_songs"]:
            song["track"] = track_of(cat, song["path"])
        return {**out, "library": lib, "import": import_out(), "wrapped": wrapped_teaser(always=True)}

    # ---- Codetta Wrapped: your year in music (core/wrapped.py) -------------------------------------

    def wrapped_clock():
        """The listener's clock, the one their mixes use (their time zone's name, else an offset)."""
        cfg = shared.mix_settings()
        return cfg["zone"] or cfg["tz"]

    def wrapped_now(zone: str = "") -> tuple[int | None, float, object]:
        """The year open now, the time, and the clock: the page's own time zone when it sends a real one."""
        t = now()
        tz = zone if zone and wrapped_mod.known_zone(zone) else wrapped_clock()
        return wrapped_mod.season(t, tz), t, tz

    def wrapped_teaser(always: bool = False) -> dict | None:
        """For Home: this person's Wrapped while it's open and there's a story to tell, unless they
        put it away (``always``: even then, for the Stats page). Cheap: counts the year's plays."""
        year, t, tz = wrapped_now()
        if year is None or (not always and shared.listening.pref("wrapped_hidden", None) == year):
            return None
        start = datetime(year, 1, 1, tzinfo=wrapped_mod.zone(tz)).timestamp()
        if shared.listening.count_history(start, t) < wrapped_mod.MIN_PLAYS:
            return None
        return {"year": year, "preview": year in wrapped_mod.PREVIEW_YEARS, "open_until": wrapped_mod.open_until(year).isoformat()}

    shared.share(wrapped_teaser=wrapped_teaser)

    def wrapped_data(zone: str = "") -> tuple[dict, object]:
        year, t, tz = wrapped_now(zone)
        if year is None:
            raise HTTPException(404, "Codetta Wrapped opens in December. See you then.")
        shared.require_library()
        from codetta.core.artists import top_folders
        try:
            cat = shared.music_catalog.get()
            songs = infos(cat)
        except Exception:  # noqa: BLE001 - no catalogue yet (still reading the library)
            cat, songs = None, {}
        stars = {p: m.starred for p, m in shared.listening.marks().get("s", {}).items() if m.starred}
        out = wrapped_mod.build(shared.listening.play_history(), songs, year, t, tz, stars, top_folders(settings.music_dir))
        if out is None:
            raise HTTPException(404, f"There isn't enough listening in {year} for a Wrapped yet. Play some music and come back.")
        return out, cat

    @app.get("/api/wrapped")
    def get_wrapped(zone: str = Query("", max_length=64, description="The page's time zone (\"America/Chicago\")")) -> dict:
        """This person's year in music, while it's open (December, and January for the year before)."""
        out, cat = wrapped_data(zone)
        paths = out.pop("playlist")
        # The whole songs, so the page can play them like any other row: the top songs, then the rest
        # of the year's most played for "Play your top songs".
        for song in [*out["top_songs"], *(x for x in (out["loyal"], out["repeat"]) if x)]:
            song["track"] = track_of(cat, song["path"])
        out["top_tracks"] = [t for t in (track_of(cat, p) for p in paths) if len(t) > 1]
        out["hidden"] = shared.listening.pref("wrapped_hidden", None) == out["year"]
        return out

    @app.post("/api/wrapped/playlist")
    def save_wrapped_playlist(zone: str = Query("", max_length=64)) -> dict:
        """Your top songs of the year as a playlist (in your music apps too). Saved again, it's updated."""
        out, _cat = wrapped_data(zone)
        name = f"Your Top Songs {out['year']}"
        kept = shared.listening.pref("wrapped_playlists", {}) or {}
        pid = kept.get(str(out["year"]))
        if pid and shared.listening.playlist(int(pid)) is not None:
            shared.listening.replace_playlist(int(pid), out["playlist"])
        else:
            pid = shared.listening.create_playlist(name, out["playlist"])
            shared.listening.update_playlist(pid, comment=f"Your most played songs of {out['year']}, from Codetta Wrapped.")
            shared.listening.set_pref("wrapped_playlists", {**kept, str(out["year"]): pid})
        pl = shared.listening.playlist(int(pid))
        return {"id": int(pid), "name": pl.name if pl else name, "songs": len(out["playlist"])}

    @app.put("/api/wrapped/hidden")
    def hide_wrapped(hidden: bool = Query(True), zone: str = Query("", max_length=64)) -> dict:
        """Put Wrapped away from Home (it stays a tap away on the Stats page), or bring it back."""
        year, _t, _tz = wrapped_now(zone)
        if year is None:
            raise HTTPException(404, "Codetta Wrapped opens in December. See you then.")
        shared.listening.set_pref("wrapped_hidden", year if hidden else None)
        return {"year": year, "hidden": hidden}

    def job_key(source: str) -> str:
        return f"{who()}|{source}"

    def stop_job(source: str) -> None:
        job = jobs.get(job_key(source))
        if job and job.state == "running":
            job.stop.set()
            for _ in range(50):
                if job.state != "running":
                    break
                time.sleep(0.1)

    @app.post("/api/stats/import")
    def start_import(source: str = Query("listenbrainz", pattern="^(listenbrainz|lastfm)$")) -> dict:
        """Bring in this person's ListenBrainz (or Last.fm) history, in the background (GET
        /api/stats/import: how far)."""
        if source == "lastfm":
            return start_lastfm_import()
        if not shared.lb_enabled():
            shared.require_connection("listenbrainz")
        lb = shared.scrobbler
        if not lb.token:
            raise HTTPException(409, "Add your ListenBrainz token in Settings → Listening first.")
        if not lb.user_name:
            try:
                lb.validate()
            except ListenBrainzError as exc:
                raise HTTPException(409, str(exc)) from None
        with jobs_lock:
            if job_key(source) in jobs and jobs[job_key(source)].state == "running":
                return import_out()
            job = jobs[job_key(source)] = lbimport.ImportJob(state="running", started=time.time())
        store = shared.listening_hub.get(current_person.get())  # this person's, fixed now: the thread has no sign-in
        cat = shared.music_catalog.get()
        matcher = lbimport.Matcher([(s.path, s.track) for s in cat.songs.values()])
        user, token = lb.user_name, lb.token
        threading.Thread(target=lbimport.run, name="listenbrainz-import", daemon=True,
                         args=(job, user, token, get, matcher, store)).start()
        return import_out()

    def start_lastfm_import() -> dict:
        if not shared.lfm_enabled():
            shared.require_connection("lastfm")
        person = current_person.get()
        lfm = shared.lastfm_hub.get(person)  # this person's, fixed now: the thread has no sign-in
        if not lfm.app.ready:
            raise HTTPException(409, "Last.fm needs its API key first: the owner adds it in Settings → Listening.")
        if not lfm.connected or not lfm.user_name:
            raise HTTPException(409, "Connect your Last.fm account in Settings → Listening first.")
        with jobs_lock:
            if job_key("lastfm") in jobs and jobs[job_key("lastfm")].state == "running":
                return import_out()
            job = jobs[job_key("lastfm")] = lbimport.ImportJob(state="running", started=time.time())
        store = shared.listening_hub.get(person)
        cat = shared.music_catalog.get()
        matcher = lbimport.Matcher([(s.path, s.track) for s in cat.songs.values()])
        threading.Thread(target=lfimport.run, name="lastfm-import", daemon=True, args=(job, lfm, matcher, store)).start()
        return import_out()

    @app.get("/api/stats/import")
    def import_status() -> dict:
        return import_out()

    @app.delete("/api/stats/import")
    def remove_import(source: str = Query("listenbrainz", pattern="^(listenbrainz|lastfm)$")) -> dict:
        """Take every play brought in from ListenBrainz (or Last.fm) back out (plays Codetta counted itself stay)."""
        stop_job(source)
        removed = shared.listening.remove_history(lfimport.CLIENT if source == "lastfm" else lbimport.CLIENT)
        with jobs_lock:
            jobs.pop(job_key(source), None)
        return {**import_out(), "removed": removed}
