"""Music apps: the Subsonic / OpenSubsonic API at /rest/, and its settings.

/rest/ is outside Codetta's own sign-in (apps can't hold a session cookie); every request
signs in with the app password instead (see core/subsonic.py), failed attempts are
rate-limited like the sign-in page, and it all answers "off" until switched on.
"""

from __future__ import annotations

import hashlib
import hmac
import random
import logging
import re
import time
from collections import Counter
from urllib.parse import urlencode

from fastapi import HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from codetta.core.artists import top_folders
from codetta.core.artwork import sniff_image_type
from codetta.core.auth import AuthError, LoginRateLimiter
from codetta.core.genres import genre_key
from codetta.core.people import current_person
from codetta.core.index import sfold
from codetta.core.library import LibraryPathError, is_special, music_only, read_lrc
from codetta.core.subsonic import (
    CONTENT_TYPES,
    EXTENSIONS,
    GENERIC,
    MISSING,
    NOT_AUTHORIZED,
    NOT_FOUND,
    WRONG_LOGIN,
    CatalogCache,
    SubsonicError,
    SubsonicStore,
    _all,
    _first,
    _mbid,
    _split,
    _year,
    check_login,
    envelope,
    make_id,
    read_id,
    to_json,
    to_xml,
)
from codetta.web.common import VERSION, SubsonicSettingsIn
from codetta.web.routes.artists import identified

IGNORED_ARTICLES = "The El La Los Las Le Les"
MAX_LIST = 500
LRC = re.compile(r"^\s*((?:\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\])+)(.*)$")
STAMP = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
CORS = {"Access-Control-Allow-Origin": "*"}  # web players on other sites (sign-in is in the URL, never a cookie)
PREFLIGHT = {**CORS, "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
             "Access-Control-Allow-Headers": "Content-Type, Range", "Access-Control-Max-Age": "86400"}


log = logging.getLogger("codetta")

def register(app, shared) -> None:
    settings = shared.settings
    library = shared.library
    lib_index = shared.lib_index
    engine = shared.engine
    listening = shared.listening
    scrobbler = shared.scrobbler
    store = SubsonicStore(settings.config_dir / "subsonic.json")
    limiter = LoginRateLimiter()
    covers = shared.cover_cache
    transcoder = shared.transcoder
    last_seen: dict[str, float] = {}
    asked: set[tuple[str, str]] = set()  # (app, method) already noted in the log

    def relink(cat) -> None:
        if lib_index.status().scanning:
            return  # songs not read yet would look "gone": wait for the next build

        def gone(path: str) -> bool:
            if path.startswith("@replaced/"):
                return True  # another copy took this one's place: that's the one to follow
            if is_special(path):
                return False  # the inbox and Recently deleted aren't the library: leave them be
            try:
                return not library.resolve(path).exists()
            except (LibraryPathError, ValueError):
                return False

        known, by_fp = {s.path for s in cat.songs.values()}, cat.by_fp()
        for store in listening.hub.all():  # everyone's stars and playlists find a moved song again
            store.relink(known, by_fp, gone)

    # "created" (Recently added in music apps) is when a song was added, not when its tags last changed.
    cache = CatalogCache(
        lib_index.catalog_rows,
        lambda: (lib_index.version, lib_index._ready),
        on_build=relink,
        added=shared.added_dates.all,
        scanning=lambda: lib_index._scanning,
        whole=lambda: lib_index._ready,
    )
    app.state.music_catalog = cache  # tests wait for it
    shared.share(music_catalog=cache)  # Your music's Albums and Songs come from it too

    people = shared.people

    def owner_name() -> str:
        account = shared.accounts.get() if settings.auth else None
        return account.username if account else ""

    def username() -> str:
        """Whoever this request is for: the owner, or the listener a music app signed in as."""
        pid = current_person.get()
        person = people.by_id(pid) if pid else None
        return person.username if person else owner_name()

    def sign_in(params: dict) -> str | None:
        """Check a music app's sign-in; returns the listener's id, or None for the owner.
        The owner signs in with the app password in Settings → Music apps, each listener with
        their own (Settings → Music apps, when they're signed in)."""
        key = params.get("apiKey")
        if key is not None and settings.auth and not (params.get("u") or params.get("p") or params.get("t")):
            person = people.by_app_password(key)
            if person is not None and not hmac.compare_digest(key.encode(), store.settings.password.encode()):
                return person.id
        user = params.get("u")
        if user and settings.auth and user.casefold() != owner_name().casefold():
            person = people.get(user)
            check_login(params, person.username if person else user, person.app_password if person else "")
            return person.id
        check_login(params, owner_name(), store.settings.password)
        return None

    # --- Settings (Codetta's own page, signed in as usual) --------------------------------------

    def settings_out() -> dict:
        s = store.settings
        return {"enabled": s.enabled, "password": s.password if s.enabled else "", "username": owner_name(), "path": "/rest",
                "transcode": s.transcode, "format": s.format, "formats": transcoder.formats(),
                "clients": [{"name": n, "last_seen": t} for n, t in listening.clients()]}

    @app.get("/api/subsonic")
    def get_subsonic() -> dict:
        """Music app access: on or off, how to connect (the app password, while it's on), conversion."""
        return settings_out()

    @app.put("/api/subsonic")
    def put_subsonic(body: SubsonicSettingsIn) -> dict:
        s = store.settings
        s.enabled = body.enabled
        if body.transcode is not None:
            s.transcode = body.transcode
        if body.format is not None:
            s.format = body.format
        if body.enabled and not s.password:
            store.new_password()
        store.save()
        return settings_out()

    def mine_out() -> dict:
        person = people.by_id(current_person.get() or "")
        if person is None:  # the owner's are in /api/subsonic
            raise HTTPException(404, "Your music-app password is in Settings → Music apps & server.")
        return {"enabled": store.settings.enabled, "username": person.username, "path": "/rest",
                "password": person.app_password if store.settings.enabled else ""}

    @app.get("/api/me/music-apps")
    def my_music_apps() -> dict:
        """A listener's own music-app sign-in (music app access itself is the owner's switch)."""
        return mine_out()

    @app.post("/api/me/music-apps/password")
    def my_new_music_app_password() -> dict:
        """A new music-app password for this listener: their apps sign in again."""
        pid = current_person.get()
        if not pid:
            raise HTTPException(404, "Your music-app password is in Settings → Music apps & server.")
        try:
            people.new_app_password(pid)
        except (AuthError, OSError) as exc:
            raise HTTPException(500, f"Could not save the new password: {exc}") from exc
        return mine_out()

    @app.post("/api/subsonic/password")
    def new_subsonic_password() -> dict:
        """A new app password: every app signed in with the old one has to sign in again."""
        store.new_password()
        store.save()
        return settings_out()

    # --- Answers --------------------------------------------------------------------------------

    def ok(params: dict, payload: dict | None = None, error: SubsonicError | None = None) -> Response:
        body = envelope(VERSION, payload, error)
        fmt = params.get("f", "xml")
        if fmt == "json":
            return Response(to_json(body), media_type="application/json", headers=CORS)
        if fmt == "jsonp" and re.fullmatch(r"[A-Za-z_$][\w$.]{0,60}", params.get("callback", "")):
            return Response(f"{params['callback']}({to_json(body)});", media_type="application/javascript", headers=CORS)
        return Response(to_xml(body), media_type="application/xml", headers=CORS)

    def need(params: dict, key: str) -> str:
        value = params.get(key)
        if value is None or value == "":
            raise SubsonicError(MISSING, f"Required parameter is missing: {key}")
        return value

    def number(params: dict, key: str, default: int, top: int = MAX_LIST) -> int:
        try:
            return max(0, min(top, int(float(params.get(key, default)))))
        except (ValueError, TypeError):
            return default

    def flag(params: dict, key: str, default: bool) -> bool:
        value = str(params.get(key, "")).lower()
        return default if value == "" else value in ("true", "1", "yes")

    def song_of(cat, raw: str):
        kind, _ = read_id(raw)
        if kind != "s" or raw not in cat.songs:
            raise SubsonicError(NOT_FOUND, "Song not found")
        return cat.songs[raw]

    def songs_of(cat, raw: str) -> list:
        """The songs behind any ID: a song, an album, an artist or a folder."""
        kind, value = read_id(raw)
        if kind == "s" and raw in cat.songs:
            return [cat.songs[raw]]
        if kind == "a" and raw in cat.albums:
            return [cat.songs[s] for s in cat.albums[raw].songs]
        if kind == "r" and raw in cat.artists:
            r = cat.artists[raw]
            return [cat.songs[s] for a in (r.albums or r.appears) for s in cat.albums[a].songs]
        if kind == "d" and not is_special(value):
            prefix = value.rstrip("/") + "/" if value else ""
            return [s for s in cat.songs.values() if s.path.startswith(prefix)]
        raise SubsonicError(NOT_FOUND, "Not found")

    def image_urls(request: Request, params: dict, raw: str) -> dict:
        """Picture links an app can open as they are. They carry a signature that only opens that one
        picture at that size (never the app's password or token), and follow the address the app used,
        HTTPS behind a reverse proxy included."""
        proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        base = str(request.base_url).rstrip("/")
        if proto in ("http", "https"):
            base = proto + base[base.index(":"):]
        out = {}
        for name, size in (("smallImageUrl", 150), ("mediumImageUrl", 300), ("largeImageUrl", 600)):
            out[name] = f"{base}/rest/getCoverArt?" + urlencode({"id": raw, "size": size, "sig": image_sig(raw, str(size))})
        return out

    def image_sig(raw: str, size: str) -> str:
        key = store.settings.password.encode()
        return hmac.new(key, f"cover\x1f{raw}\x1f{size}".encode(), hashlib.sha256).hexdigest()[:32]

    def artist_out(cat, r, request, params, marks, with_albums=False) -> dict:
        out = cat.artist_out(r, with_albums=with_albums, marks=marks)
        if "artistImageUrl" in out:
            out["artistImageUrl"] = image_urls(request, params, r.id)["largeImageUrl"]
        return out

    def directory(cat, raw: str, marks) -> dict:
        kind, value = read_id(raw)
        if kind == "a" and raw in cat.albums:
            a = cat.albums[raw]
            return {"id": a.id, "name": a.name, "parent": a.artist_ids[0] if a.artist_ids else "",
                    "child": [cat.song_out(cat.songs[s], marks) for s in a.songs]}
        if kind == "r" and raw in cat.artists:
            r = cat.artists[raw]
            return {"id": r.id, "name": r.name, "child": [cat.album_out(cat.albums[a], marks=marks) for a in (r.albums or r.appears)]}
        if kind == "d":
            if is_special(value):
                raise SubsonicError(NOT_FOUND, "Folder not found")
            try:
                listing = library.list_folder(value)
            except (LibraryPathError, OSError, ValueError):
                raise SubsonicError(NOT_FOUND, "Folder not found") from None
            kids = [{"id": make_id("d", f), "parent": raw, "isDir": True, "title": f.rsplit("/", 1)[-1]}
                    for f in listing.folders if not is_special(f)]
            for path in listing.files:
                song = cat.songs.get(make_id("s", path))
                if song is not None:
                    kids.append({**cat.song_out(song, marks), "parent": raw})
            out = {"id": raw, "name": value.rsplit("/", 1)[-1] or "Music", "child": kids}
            if value:  # the music folder itself has no parent
                out["parent"] = make_id("d", value.rsplit("/", 1)[0] if "/" in value else "")
            return out
        raise SubsonicError(NOT_FOUND, "Folder not found")

    def albums_list(cat, params: dict, marks, keep=None) -> list:
        kind = params.get("type", "alphabeticalByName")
        albums = [a for a in cat.albums.values() if keep is None or keep(a)]
        amarks = marks.get("a", {})
        if kind == "random":
            random.shuffle(albums)
        elif kind == "newest":
            albums.sort(key=lambda a: -a.created)
        elif kind == "frequent":
            albums = sorted((a for a in albums if amarks.get(a.id) and amarks[a.id].plays), key=lambda a: -amarks[a.id].plays)
        elif kind == "recent":
            albums = sorted((a for a in albums if amarks.get(a.id) and amarks[a.id].last_played),
                            key=lambda a: -amarks[a.id].last_played)
        elif kind == "starred":
            albums = sorted((a for a in albums if amarks.get(a.id) and amarks[a.id].starred), key=lambda a: -amarks[a.id].starred)
        elif kind == "highest":
            albums = sorted((a for a in albums if amarks.get(a.id) and amarks[a.id].rating), key=lambda a: -amarks[a.id].rating)
        elif kind == "alphabeticalByArtist":
            albums.sort(key=lambda a: (sfold(a.artist), a.year or 0, sfold(a.name)))
        elif kind == "byYear":
            lo, hi = number(params, "fromYear", 0, 9999), number(params, "toYear", 9999, 9999)
            albums = [a for a in albums if a.year and min(lo, hi) <= a.year <= max(lo, hi)]
            albums.sort(key=lambda a: a.year or 0, reverse=lo > hi)
        elif kind == "byGenre":
            want = genre_key(need(params, "genre"))  # every spelling of it ("Hip-Hop", "Hip Hop")
            albums = sorted((a for a in albums if any(genre_key(g) == want for g in a.genres)), key=lambda a: sfold(a.name))
        else:
            albums.sort(key=lambda a: sfold(a.name))
        off, size = number(params, "offset", 0, 10**9), number(params, "size", 10)
        return [cat.album_out(a, marks=marks) for a in albums[off:off + size]]

    def song_genres(s) -> list[str]:
        return _split(_all(s.track.get("tags") or {}, "genre"))

    def random_songs(cat, params: dict, marks, keep=None) -> list:
        genre = genre_key(params.get("genre", "")) if params.get("genre", "").strip() else ""
        years = "fromYear" in params or "toYear" in params
        lo, hi = number(params, "fromYear", 0, 9999), number(params, "toYear", 9999, 9999)
        pool = [s for s in cat.songs.values()
                if (keep is None or keep(s))
                and (not genre or any(genre_key(g) == genre for g in song_genres(s)))
                and (not years or ((yr := _year(s.track.get("tags") or {})) and lo <= yr <= hi))]
        size = number(params, "size", 10)
        return [cat.song_out(s, marks) for s in random.sample(pool, min(size, len(pool)))]

    genres_cache: dict = {"cat": None, "out": []}

    def genres(cat) -> list:
        """One genre however its songs spell it ("Hip-Hop", "Hip Hop"), named the way most of them do."""
        if genres_cache["cat"] is cat.key:
            return genres_cache["out"]
        counts: dict[str, list] = {}
        for s in cat.songs.values():
            for g in dict.fromkeys(song_genres(s)):
                if not (k := genre_key(g)):
                    continue
                c = counts.setdefault(k, [Counter(), set(), set()])
                c[0][g] += 1
                c[1].add(s.path)
                c[2].add(s.album_id)
        named = [(c[0].most_common(1)[0][0], c) for c in counts.values()]
        out = [{"value": name, "songCount": len(c[1]), "albumCount": len(c[2])} for name, c in sorted(named, key=lambda x: sfold(x[0]))]
        genres_cache["cat"], genres_cache["out"] = cat.key, out
        return out

    def req_lang(request: Request) -> str:
        first = (request.headers.get("accept-language") or "").split(",", 1)[0].split(";", 1)[0].strip()
        return first.split("-", 1)[0].lower() or "en"

    def timed_lyrics(text: str) -> bool:
        return sum(1 for line in text.splitlines() if LRC.match(line)) >= 2

    def lyrics_of(path: str) -> str:
        try:
            target = library.resolve(path)
        except (LibraryPathError, ValueError):
            return ""
        text = ""
        try:
            tags = engine.load_metadata(target).tags
            for key in ("lyrics", "unsyncedlyrics"):
                if tags.get(key):
                    text = "\n".join(str(v) for v in tags[key]).strip()
                    if text:
                        break
        except Exception:  # noqa: BLE001 - no lyrics is an answer too
            pass
        if not text or not timed_lyrics(text):  # a timed .lrc beats plain words in the tag, matching the web player
            try:
                beside = read_lrc(target)
                if beside and (not text or timed_lyrics(beside)):
                    text = beside
            except (OSError, LibraryPathError, ValueError):
                pass
        return text

    def structured(text: str, song) -> dict | None:
        lines, synced = [], False
        for raw in text.splitlines():
            m = LRC.match(raw)
            if m:
                synced = True
                for mm, ss, frac in STAMP.findall(m.group(1)):
                    ms = (int(mm) * 60 + int(ss)) * 1000 + (int((frac + "00")[:3]) if frac else 0)
                    lines.append({"start": ms, "value": m.group(2).strip()})
            elif raw.strip() and not re.match(r"^\s*\[[a-z]+:", raw, re.I):
                lines.append({"value": raw.strip()})
        if not lines:
            return None
        if synced:
            lines = sorted((x for x in lines if "start" in x), key=lambda x: x["start"])
        return {"lang": "xxx", "synced": synced, "displayArtist": song.base.get("displayArtist", ""),
                "displayTitle": song.base.get("title", ""), "line": lines}

    def image(data: bytes, key: str, size: int | None) -> Response:
        out, resized = covers.get(data, key, size)
        mime = "image/jpeg" if resized else sniff_image_type(out)
        return Response(out, media_type=mime, headers={**CORS, "Cache-Control": "private, max-age=86400"})

    def cover(cat, raw: str, size: int | None) -> Response:
        if raw.startswith(MIX_PREFIX):  # a mix's own cover ("mix-morning~<key>")
            m = shared.mix_by_id(raw[len(MIX_PREFIX):].split("~")[0]) if app_mixes() else None
            if m is None:
                raise SubsonicError(NOT_FOUND, "No cover art")
            return Response(shared.mix_cover(m, cat, size), media_type="image/jpeg",
                            headers={**CORS, "Cache-Control": "private, max-age=86400"})
        if raw.startswith("pl-"):  # a playlist's own ("pl-3~<key>"), or else its first song's
            raw = raw.split("~")[0]
            pl = listening.playlist(int(raw[3:])) if raw[3:].isdigit() else None
            data = shared.playlist_cover(pl, size) if pl else None
            if data is not None:
                return Response(data, media_type="image/jpeg", headers={**CORS, "Cache-Control": "private, max-age=86400"})
            raw = make_id("s", pl.paths[0]) if pl and pl.paths else raw
        kind, value = read_id(raw) if raw else ("", "")
        if kind == "r" and raw in cat.artists:
            name = cat.artists[raw].name
            folder = top_folders(settings.music_dir).get(sfold(name))
            art = getattr(shared, "artist_art", None)
            try:
                found = art.picture(name, folder) if art else None
            except Exception:  # noqa: BLE001 - fall back to an album cover
                found = None
            if found:
                return image(found[0], f"artist\x1f{sfold(name)}\x1f{len(found[0])}", size)
        try:
            songs = songs_of(cat, raw)
        except SubsonicError:
            songs = []
        paths = [s.path for s in songs if s.track.get("art")]
        if kind == "a" and raw in cat.albums and cat.albums[raw].cover:
            paths.insert(0, cat.albums[raw].cover)
        # Songs the index knows have no cover inside, only their folder's cover.jpg: not opened to find that out.
        from_folder = {s.path for s in songs if (s.track.get("art") or {}).get("file")}
        art_hashes = {s.path: (s.track.get("art") or {}).get("hash") for s in songs if not (s.track.get("art") or {}).get("file")}
        for path in paths[:3]:
            try:
                target = library.resolve(path)
                st = target.stat()
            except Exception:  # noqa: BLE001 - try the next file
                continue
            meta = lib_index.art_meta(path)
            fresh = meta is not None and meta[:2] == (st.st_mtime_ns, st.st_size)
            if (fresh and meta[2] is None) or (path in from_folder and meta is None):
                found = lib_index.folder_covers.for_track(path)
                if found and size:
                    fhit = covers.cached(f"folderart\x1f{found['hash']}", size)
                    if fhit is not None:
                        return Response(fhit, media_type="image/jpeg", headers={**CORS, "Cache-Control": "private, max-age=86400"})
                data, fkey = shared.folder_cover(path)
                if data is not None and sniff_image_type(data):
                    return image(data, f"folderart\x1f{fkey}", size)
                continue
            art_hash = meta[2] if (fresh and meta[2]) else (art_hashes.get(path) if fresh else None)
            key = f"art\x1f{art_hash}" if art_hash else f"art\x1f{path}\x1f{st.st_mtime_ns}"
            if size:
                hit = covers.cached(key, size)
                if hit is not None:
                    return Response(hit, media_type="image/jpeg", headers={**CORS, "Cache-Control": "private, max-age=86400"})
            try:
                art = engine.read_artwork(target)
            except Exception:  # noqa: BLE001 - try the next file
                continue
            if art is not None and sniff_image_type(art.data):
                return image(art.data, key, size)
            if art is None:  # nothing inside the song: its folder's cover.jpg
                found = lib_index.folder_covers.for_track(path)
                if found and size:
                    fhit = covers.cached(f"folderart\x1f{found['hash']}", size)
                    if fhit is not None:
                        return Response(fhit, media_type="image/jpeg", headers={**CORS, "Cache-Control": "private, max-age=86400"})
                data, fkey = shared.folder_cover(path)
                if data is not None and sniff_image_type(data):
                    return image(data, f"folderart\x1f{fkey}", size)
        raise SubsonicError(NOT_FOUND, "No cover art")

    def similar(cat, raw: str, count: int, marks) -> list:
        seeds = [s.path for s in songs_of(cat, raw)][:3]
        autoplay = getattr(shared, "autoplay", None)
        if not seeds or autoplay is None:
            return []
        # An app building a radio asks for a big pool (Narjo: 500) and picks from it itself. It gets as
        # many as fit, best first, and no padding: past a few dozen, "anything" isn't similar.
        found = autoplay.next_tracks(seeds, set(seeds), min(count, 500), history=listening.play_history, fill=count <= 50)
        return [cat.song_out(cat.songs[make_id("s", p)], marks) for p in found["paths"] if make_id("s", p) in cat.songs]

    def similar_artists(cat, r, count: int, marks, request, params) -> list:
        autoplay = getattr(shared, "autoplay", None)
        seeds = [cat.songs[s].path for a in (r.albums or r.appears)[:2] for s in cat.albums[a].songs[:2]]
        if not seeds or autoplay is None:
            return []
        found = autoplay.next_tracks(seeds, set(seeds), 30)
        ids: list[str] = []
        for p in found["paths"]:
            song = cat.songs.get(make_id("s", p))
            if song and song.artist_id != r.id and song.artist_id not in ids and song.artist_id in cat.artists:
                ids.append(song.artist_id)
        return [artist_out(cat, cat.artists[i], request, params, marks) for i in ids[:count]]

    def playlist_out(cat, pl, marks, with_songs=False) -> dict:
        songs = [cat.songs[make_id("s", p)] for p in pl.paths if make_id("s", p) in cat.songs]
        out = {"id": str(pl.id), "name": pl.name, "comment": pl.comment, "owner": username() or "codetta",
               "public": pl.public, "songCount": len(songs), "duration": sum(int(s.track.get("duration") or 0) for s in songs),
               "created": _iso(pl.created), "changed": _iso(pl.changed)}
        if (key := shared.playlist_cover_key(pl)):  # the key changes with the cover, so apps that keep covers by ID fetch the new one
            out["coverArt"] = f"pl-{pl.id}~{key}"
        elif songs and cat.albums[songs[0].album_id].cover:
            out["coverArt"] = songs[0].album_id
        if with_songs:
            out["entry"] = [cat.song_out(s, marks) for s in songs]
        return out

    MIX_PREFIX = "mix-"  # a mix's playlist ID ("mix-morning"); the person's own playlists are numbers

    def app_mixes() -> list:
        """This person's mixes, if they want them in music apps."""
        cfg = shared.mix_settings()
        if cfg["on"] and cfg["apps"]:
            return shared.mixes()
        return [m for m in shared.mixes() if m.family == "smart"]  # smart playlists are playlists: always there

    def mix_out(cat, m, marks, with_songs=False) -> dict:
        songs = [cat.songs[make_id("s", p)] for p in m.paths if make_id("s", p) in cat.songs]
        now = time.time()
        out = {"id": MIX_PREFIX + m.id, "name": m.name, "comment": m.description, "owner": username() or "codetta",
               "public": False, "readonly": True, "songCount": len(songs),
               "duration": sum(int(s.track.get("duration") or 0) for s in songs), "created": _iso(now), "changed": _iso(now)}
        # Its own cover (core/mixcovers.py). The key in the ID changes with the cover, so apps that keep
        # covers by ID fetch the new one when this week's genre or artist changes.
        out["coverArt"] = f"{MIX_PREFIX}{m.id}~{shared.mix_cover_key(m, cat)}"
        if with_songs:
            out["entry"] = [cat.song_out(s, marks) for s in songs]
        return out

    def refuse_mix(raw: str) -> None:
        if raw.startswith(MIX_PREFIX):
            raise SubsonicError(NOT_AUTHORIZED, "Mixes update themselves: add its songs to a playlist of your own to change them")

    def queue_out(cat, marks, by_index: bool) -> dict:
        q = listening.queue()
        if q is None:
            return {}
        paths, current, position, changed, client = q
        songs = [cat.songs[make_id("s", p)] for p in paths if make_id("s", p) in cat.songs]
        out = {"entry": [cat.song_out(s, marks) for s in songs], "position": position, "username": username() or "codetta",
               "changed": _iso(changed), "changedBy": client or "codetta"}
        if current is not None and 0 <= current < len(paths) and make_id("s", paths[current]) in cat.songs:
            if by_index:
                out["currentIndex"] = [s.path for s in songs].index(paths[current])
            else:
                out["current"] = make_id("s", paths[current])
        return out

    def scrobble(cat, params: dict, multi: dict) -> None:
        submission = flag(params, "submission", True)
        times = multi.get("time", [])
        client = params.get("c", "")
        for i, raw in enumerate(multi.get("id", [])):
            try:
                song = song_of(cat, raw)
            except SubsonicError:
                continue
            tags = song.track.get("tags") or {}
            meta = shared.song_meta(tags, song.track.get("duration"))
            if song.album_id in shared.album_rules("untracked_albums"):
                continue  # an album this person doesn't track: not counted, not scrobbled, not shown as playing
            if submission:
                try:
                    when = int(times[i]) / 1000 if i < len(times) else time.time()
                except ValueError:
                    when = time.time()
                album = cat.albums[song.album_id]
                if song.album_id not in shared.album_rules("uncounted_albums"):  # an album this person doesn't count
                    listening.played(song.path, when, song.fp, also=[("a", song.album_id), *[("r", a) for a in album.artist_ids]],
                                     client=client or "Music app")
                if song.album_id not in shared.quiet_albums():  # an album this person keeps out of ListenBrainz
                    scrobbler.listened(meta, when, player=client)
                if song.album_id not in shared.album_rules("lastfm_quiet_albums"):
                    shared.lastfm.listened(meta, when, player=client)
            else:
                listening.now_playing[client or "app"] = (song.path, time.time())
                if song.album_id not in shared.quiet_albums():
                    scrobbler.now_playing(meta, player=client)
                if song.album_id not in shared.album_rules("lastfm_quiet_albums"):
                    shared.lastfm.now_playing(meta, player=client)

    def star(cat, multi: dict, on: bool) -> None:
        songs, albums, artists = [], [], []
        for raw in multi.get("id", []):
            kind = raw.partition("-")[0]
            (songs if kind == "s" else albums if kind == "a" else artists if kind == "r" else []).append(raw)
        albums += multi.get("albumId", [])
        artists += multi.get("artistId", [])
        found = [cat.songs[s] for s in songs if s in cat.songs]
        if found:
            listening.star("s", [s.path for s in found], on, {s.path: s.fp for s in found})
        if albums:
            listening.star("a", [a for a in albums if a in cat.albums], on)
        if artists:
            listening.star("r", [a for a in artists if a in cat.artists], on)

    def handle(method: str, params: dict, multi: dict, request: Request) -> Response | dict:
        m = method
        if m == "ping":
            return {}
        if m == "getLicense":
            return {"license": {"valid": True}}
        if m == "getOpenSubsonicExtensions":
            return {"openSubsonicExtensions": EXTENSIONS}
        def music_folders() -> list[tuple[int, str, str]]:
            """Music folders as ``(id, name, root_rel)``: ``Music`` is always 1 (single-library
            installs and any loose top-level folders), and each mounted/linked library gets a
            stable positive 32-bit ID derived from its name so clients don't jump libraries when
            other mounts or loose folders appear."""
            own = sorted(f["name"] for f in library.own_folders() if not is_special(f["name"]))
            if not own:
                return [(1, "Music", "")]
            own_set = set(own)
            try:
                has_loose = any(f not in own_set and not is_special(f) for f in library.list_folder("").folders)
            except (LibraryPathError, OSError):
                has_loose = False
            out: list[tuple[int, str, str]] = [(1, "Music", "")] if has_loose else []
            used = {1}
            for name in own:
                fid = 2 + (int.from_bytes(hashlib.blake2b(name.encode("utf-8"), digest_size=4).digest(), "big") % 0x7FFF_FFFD)
                while fid in used:
                    fid = 2 + ((fid - 1) % 0x7FFF_FFFD)
                used.add(fid)
                out.append((fid, name, name))
            return out

        def folder_scope() -> tuple[str | None, set[str]]:
            """Return ``(chosen_root_rel, mounted_names)`` for ``musicFolderId``, or ``(None, set())`` when unfiltered."""
            raw_fid = str(params.get("musicFolderId", "")).strip()
            if raw_fid == "":
                return None, set()
            folders = music_folders()
            try:
                want_id = int(raw_fid)
            except ValueError:
                raise SubsonicError(NOT_FOUND, "Music folder not found") from None
            chosen = next((rel for fid, _, rel in folders if fid == want_id), None)
            if chosen is None:
                if want_id == 1:  # existing clients may still have the old single-folder ID 1 saved
                    return None, set()
                raise SubsonicError(NOT_FOUND, "Music folder not found")
            return chosen, {rel for _, _, rel in folders if rel}

        if m == "getMusicFolders":
            return {"musicFolders": {"musicFolder": [{"id": fid, "name": name} for fid, name, _ in music_folders()]}}
        if m in ("getInternetRadioStations", "getPodcasts", "getNewestPodcasts", "getShares"):
            key = {"getInternetRadioStations": "internetRadioStations", "getPodcasts": "podcasts",
                   "getNewestPodcasts": "newestPodcasts", "getShares": "shares"}[m]
            return {key: {}}
        if m == "getUser":
            owner = current_person.get() is None
            return {"user": {"username": username() or params.get("u") or "codetta",
                             "scrobblingEnabled": scrobbler.ready or shared.lastfm.ready,
                             "adminRole": owner, "settingsRole": owner, "downloadRole": True, "uploadRole": False,
                             "playlistRole": True, "coverArtRole": True, "commentRole": False, "podcastRole": False,
                             "streamRole": True, "jukeboxRole": False, "shareRole": False, "videoConversionRole": False,
                             "folder": [fid for fid, _, _ in music_folders()]}}
        if m in ("getScanStatus", "startScan"):
            if m == "startScan":
                if current_person.get() is not None:
                    raise SubsonicError(NOT_AUTHORIZED, "Only the owner of this Codetta can start a scan.")
                lib_index.request_rescan(force=True)
            status = lib_index.status()
            return {"scanStatus": {"scanning": bool(status.scanning), "count": status.files}}
        if m == "deletePlaylist":
            raw = need(params, "id")
            refuse_mix(raw)
            if not raw.isdigit() or not listening.delete_playlist(int(raw)):
                raise SubsonicError(NOT_FOUND, "Playlist not found")
            return {}
        if m == "getAvatar":
            want = (params.get("username") or "").strip()
            target = None
            if not settings.auth:
                if not want or want.casefold() in ("codetta", (params.get("u") or "").casefold()):
                    target = "codetta"
            else:
                me = username()
                if not want or want.casefold() == me.casefold():
                    target = me
                elif current_person.get() is None:
                    person = people.get(want)
                    if person is not None:
                        target = person.username
            found = shared.avatars.get(target) if target else None
            if found is None:
                raise SubsonicError(NOT_FOUND, "No avatar")
            data, mime = found
            return Response(data, media_type=mime, headers={**CORS, "Cache-Control": "private, max-age=3600"})

        cat = cache.get()
        if m == "getIndexes":
            scope, own_set = folder_scope()
            if scope is not None:
                roots = [scope]
            else:
                folders = music_folders()
                own_set = {rel for _, _, rel in folders if rel}
                roots = [rel for _, _, rel in folders]
            modified = int(cat.built * 1000)
            out = {"lastModified": modified, "ignoredArticles": IGNORED_ARTICLES}
            if number(params, "ifModifiedSince", 0, 2**63) < modified:
                entries: list[tuple[str, str]] = []
                for base in roots:
                    try:
                        listing = library.list_folder(base).folders
                    except (LibraryPathError, OSError):
                        if base == "" or scope is not None:
                            # An unplugged drive isn't an empty library: an app would clear its list.
                            raise SubsonicError(GENERIC, "The music folder can't be read right now.") from None
                        continue
                    for f in listing:
                        if is_special(f) or (base == "" and f in own_set):
                            continue
                        entries.append((f, f.rsplit("/", 1)[-1]))
                groups: dict[str, list] = {}
                for rel, name in sorted(entries, key=lambda x: sfold(x[1])):
                    letter = (sfold(name)[:1] or "#").upper()
                    groups.setdefault(letter if letter.isalpha() else "#", []).append({"id": make_id("d", rel), "name": name})
                out["index"] = [{"name": k, "artist": v} for k, v in sorted(groups.items())]
            return {"indexes": out}
        if m == "getGenres":
            return {"genres": {"genre": genres(cat)}}
        if m in ("star", "unstar"):
            star(cat, multi, m == "star")
            return {}
        if m == "setRating":
            raw = need(params, "id")
            rating = number(params, "rating", 0, 5)
            kind = raw.partition("-")[0]
            if kind == "s":
                song = song_of(cat, raw)
                listening.rate("s", song.path, rating, song.fp)
            elif kind in ("a", "r") and (raw in cat.albums or raw in cat.artists):
                listening.rate(kind, raw, rating)
            else:
                raise SubsonicError(NOT_FOUND, "Not found")
            return {}
        if m == "scrobble":
            need(params, "id")
            scrobble(cat, params, multi)
            return {}
        if m == "updatePlaylist":
            raw = need(params, "playlistId")
            refuse_mix(raw)
            add = [song_of(cat, s).path for s in multi.get("songIdToAdd", []) if s in cat.songs]
            pl_now = listening.playlist(int(raw)) if raw.isdigit() else None
            # The app's indexes count the songs it was shown, which leave out entries not in the
            # library right now: map them back to the stored positions.
            shown = [i for i, p in enumerate(pl_now.paths if pl_now else []) if make_id("s", p) in cat.songs]
            remove = [shown[int(i)] for i in multi.get("songIndexToRemove", []) if i.isdigit() and int(i) < len(shown)]
            public = params.get("public")
            if not raw.isdigit() or not listening.update_playlist(
                    int(raw), name=params.get("name"), comment=params.get("comment"),
                    public=None if public is None else public.lower() == "true", add=add, remove=remove):
                raise SubsonicError(NOT_FOUND, "Playlist not found")
            return {}
        if m in ("savePlayQueue", "savePlayQueueByIndex"):
            songs = [song_of(cat, s) for s in multi.get("id", []) if s in cat.songs]
            paths = [s.path for s in songs]
            if m == "savePlayQueue":
                cur = params.get("current", "")
                current = paths.index(cat.songs[cur].path) if cur in cat.songs and cat.songs[cur].path in paths else None
            else:
                idx = number(params, "currentIndex", -1, 10**6) if params.get("currentIndex") else None
                current = idx if idx is not None and 0 <= idx < len(paths) else None
            listening.save_queue(paths, current, number(params, "position", 0, 2**62), params.get("c", ""))
            return {}
        if m == "createBookmark":
            song = song_of(cat, need(params, "id"))
            listening.set_bookmark(song.path, number(params, "position", 0, 2**62), params.get("comment", ""))
            return {}
        if m == "deleteBookmark":
            listening.delete_bookmark(song_of(cat, need(params, "id")).path)
            return {}
        if m in ("getAlbumInfo2", "getAlbumInfo"):
            raw = need(params, "id")
            if raw in cat.songs:
                raw = cat.songs[raw].album_id
            if raw not in cat.albums:
                raise SubsonicError(NOT_FOUND, "Album not found")
            a = cat.albums[raw]
            notes = ""
            artist_info = getattr(shared, "artist_info", None)
            if artist_info is not None:
                group = _mbid(a.tags, "musicbrainz_releasegroupid")
                release = _mbid(a.tags, "musicbrainz_albumid")
                if group or release:
                    try:
                        found = artist_info.album_bio(group, release, req_lang(request))
                    except Exception:  # noqa: BLE001 - notes are optional
                        found = None
                    if found and found.get("text"):
                        notes = found["text"]
            info = {"notes": notes, **image_urls(request, params, a.id)}
            mbid = a.base.get("musicBrainzId")
            if mbid:
                info["musicBrainzId"] = mbid
            return {"albumInfo": info}
        if m == "getLyrics":
            title, artist = sfold(params.get("title", "")), sfold(params.get("artist", ""))
            if title:
                for s in cat.songs.values():
                    t = s.track.get("tags") or {}
                    stitle = _first(t, "title") or s.path.rsplit("/", 1)[-1]
                    if sfold(stitle) != title:
                        continue
                    artists = _all(t, "artist") or [cat.albums[s.album_id].artist]
                    sartist = ", ".join(artists) if len(artists) > 1 else artists[0]
                    if not artist or sfold(sartist) == artist:
                        return {"lyrics": {"artist": sartist, "title": stitle, "value": lyrics_of(s.path)}}
            return {"lyrics": {}}
        if m == "getLyricsBySongId":
            song = song_of(cat, need(params, "id"))
            found = structured(lyrics_of(song.path), song)
            return {"lyricsList": {"structuredLyrics": [found] if found else []}}
        if m in ("stream", "download"):
            song = song_of(cat, need(params, "id"))
            target = library.resolve(song.path)
            if not target.is_file():
                raise SubsonicError(NOT_FOUND, "Song not found")
            suffix = target.suffix.lower().lstrip(".")
            if m == "stream" and store.settings.transcode:
                plan = transcoder.plan(params.get("format"), number(params, "maxBitRate", 0, 10_000), suffix,
                                       int((song.track.get("bitrate") or 0) / 1000), store.settings.format)
                if plan is not None:
                    offset = number(params, "timeOffset", 0, 10**6)
                    chunks = transcoder.stream(target, plan, offset)
                    if chunks is not None:
                        # No Content-Length, even when asked to estimate one: the real size isn't known
                        # until ffmpeg is done, and a guess too small cuts the end of the song off.
                        return StreamingResponse(chunks, media_type=plan.content_type, headers=dict(CORS),
                                                 background=BackgroundTask(chunks.close))
            return FileResponse(target, media_type=CONTENT_TYPES.get(suffix, "application/octet-stream"),
                                content_disposition_type="attachment" if m == "download" else "inline",
                                filename=target.name if m == "download" else None, headers=CORS)
        if m == "getCoverArt":
            size = number(params, "size", 0, 10_000) or None
            return cover(cat, need(params, "id"), size)

        def path_in_scope(path: str, scope: str, own_set: set[str]) -> bool:
            if scope == "":
                return path.split("/", 1)[0] not in own_set
            return path == scope or path.startswith(scope + "/")

        def album_in_scope(a, scope: str, own_set: set[str]) -> bool:
            return any(sid in cat.songs and path_in_scope(cat.songs[sid].path, scope, own_set) for sid in a.songs)

        def artist_in_scope(r, scope: str, own_set: set[str], *, include_appears: bool = False) -> bool:
            aids = (*r.albums, *r.appears) if include_appears else r.albums
            return any(aid in cat.albums and album_in_scope(cat.albums[aid], scope, own_set) for aid in aids)

        marks = listening.marks()
        if m == "getMusicDirectory":
            return {"directory": directory(cat, need(params, "id"), marks)}
        if m == "getArtists":
            scope, own_set = folder_scope()
            if scope is None:
                index = cat.indexes(marks)
            else:
                groups: dict[str, list] = {}
                for r in cat.artists.values():
                    if not r.albums:
                        continue
                    scoped_albums = [aid for aid in r.albums if aid in cat.albums and album_in_scope(cat.albums[aid], scope, own_set)]
                    if not scoped_albums:
                        continue
                    letter = (sfold(r.sort or r.name)[:1] or "#").upper()
                    groups.setdefault(letter if letter.isalpha() else "#", []).append((r, len(scoped_albums)))
                index = []
                for k, items in sorted(groups.items()):
                    row = []
                    for r, cnt in sorted(items, key=lambda x: sfold(x[0].sort or x[0].name)):
                        out_a = cat.artist_out(r, marks=marks)
                        out_a["albumCount"] = cnt
                        row.append(out_a)
                    index.append({"name": k, "artist": row})
            for group in index:
                for a in group["artist"]:
                    if "artistImageUrl" in a:
                        a["artistImageUrl"] = image_urls(request, params, a["id"])["largeImageUrl"]
            return {"artists": {"ignoredArticles": IGNORED_ARTICLES, "lastModified": int(cat.built * 1000), "index": index}}
        if m == "getArtist":
            raw = need(params, "id")
            if raw not in cat.artists:
                raise SubsonicError(NOT_FOUND, "Artist not found")
            return {"artist": artist_out(cat, cat.artists[raw], request, params, marks, with_albums=True)}
        if m == "getAlbum":
            raw = need(params, "id")
            if raw not in cat.albums:
                raise SubsonicError(NOT_FOUND, "Album not found")
            return {"album": cat.album_out(cat.albums[raw], with_songs=True, marks=marks)}
        if m == "getSong":
            return {"song": cat.song_out(song_of(cat, need(params, "id")), marks)}
        if m in ("getAlbumList2", "getAlbumList"):
            scope, own_set = folder_scope()
            keep = None if scope is None else (lambda a: album_in_scope(a, scope, own_set))
            return {"albumList2" if m.endswith("2") else "albumList": {"album": albums_list(cat, params, marks, keep=keep)}}
        if m == "getRandomSongs":
            scope, own_set = folder_scope()
            keep = None if scope is None else (lambda s: path_in_scope(s.path, scope, own_set))
            return {"randomSongs": {"song": random_songs(cat, params, marks, keep=keep)}}
        if m == "getSongsByGenre":
            scope, own_set = folder_scope()
            want = genre_key(need(params, "genre"))
            songs = [s for s in cat.songs.values()
                     if (scope is None or path_in_scope(s.path, scope, own_set))
                     and any(genre_key(g) == want for g in song_genres(s))]
            off = number(params, "offset", 0, 10**9)
            return {"songsByGenre": {"song": [cat.song_out(s, marks) for s in songs[off:off + number(params, "count", 10)]]}}
        if m in ("search3", "search2"):
            scope, own_set = folder_scope()
            artists, albums, songs = cat.search(params.get("query", ""))
            if scope is not None:
                artists = [r for r in artists if artist_in_scope(r, scope, own_set, include_appears=True)]
                albums = [a for a in albums if album_in_scope(a, scope, own_set)]
                songs = [s for s in songs if path_in_scope(s.path, scope, own_set)]

            def page(items, key, default):
                off = number(params, key + "Offset", 0, 10**9)
                return items[off:off + number(params, key + "Count", default, 100_000)]
            return {"searchResult3" if m == "search3" else "searchResult2": {
                "artist": [artist_out(cat, r, request, params, marks) for r in page(artists, "artist", 20)],
                "album": [cat.album_out(a, marks=marks) for a in page(albums, "album", 20)],
                "song": [cat.song_out(s, marks) for s in page(songs, "song", 20)]}}
        if m in ("getStarred2", "getStarred"):
            scope, own_set = folder_scope()

            def starred(kind, lookup, out, keep=None):
                got = [(mk, v) for k, mk in marks.get(kind, {}).items()
                       if mk.starred and (v := lookup(k)) is not None and (keep is None or keep(v))]
                return [out(v) for _, v in sorted(got, key=lambda x: -x[0].starred)]
            return {"starred2" if m.endswith("2") else "starred": {
                "artist": starred("r", cat.artists.get, lambda r: artist_out(cat, r, request, params, marks),
                                  None if scope is None else (lambda r: artist_in_scope(r, scope, own_set, include_appears=True))),
                "album": starred("a", cat.albums.get, lambda a: cat.album_out(a, marks=marks),
                                 None if scope is None else (lambda a: album_in_scope(a, scope, own_set))),
                "song": starred("s", lambda p: cat.songs.get(make_id("s", p)), lambda s: cat.song_out(s, marks),
                                None if scope is None else (lambda s: path_in_scope(s.path, scope, own_set)))}}
        if m == "getNowPlaying":
            now = time.time()
            name = username() or "codetta"
            entries = []
            # Only this person's own: what someone plays is theirs to know (Settings → People says so).
            name = username() or "codetta"
            for client, path, since in listening.playing_now():
                song = cat.songs.get(make_id("s", path))
                if song is None:
                    continue
                entries.append({**cat.song_out(song, marks), "username": name,
                                "minutesAgo": int((now - since) / 60), "playerId": 1, "playerName": client})
            return {"nowPlaying": {"entry": entries} if entries else {}}  # no empty list: Homepage's widget reads one as playing
        if m == "getPlaylists":
            return {"playlists": {"playlist": [playlist_out(cat, pl, marks) for pl in listening.playlists()]
                                  + [mix_out(cat, mx, marks) for mx in app_mixes()]}}
        if m == "getPlaylist":
            raw = need(params, "id")
            if raw.startswith(MIX_PREFIX):
                mx = next((x for x in app_mixes() if MIX_PREFIX + x.id == raw), None)
                if mx is None:
                    raise SubsonicError(NOT_FOUND, "Playlist not found")
                return {"playlist": mix_out(cat, mx, marks, with_songs=True)}
            pl = listening.playlist(int(raw)) if raw.isdigit() else None
            if pl is None:
                raise SubsonicError(NOT_FOUND, "Playlist not found")
            return {"playlist": playlist_out(cat, pl, marks, with_songs=True)}
        if m == "createPlaylist":
            paths = [song_of(cat, s).path for s in multi.get("songId", []) if s in cat.songs]
            pid_raw = params.get("playlistId", "")
            refuse_mix(pid_raw)
            if pid_raw:
                if not pid_raw.isdigit() or not listening.replace_playlist(int(pid_raw), paths, params.get("name")):
                    raise SubsonicError(NOT_FOUND, "Playlist not found")
                pid = int(pid_raw)
            else:
                pid = listening.create_playlist(need(params, "name"), paths)
            return {"playlist": playlist_out(cat, listening.playlist(pid), marks, with_songs=True)}
        if m in ("getPlayQueue", "getPlayQueueByIndex"):
            key = "playQueue" if m == "getPlayQueue" else "playQueueByIndex"
            return {key: queue_out(cat, marks, by_index=m.endswith("ByIndex"))}
        if m == "getBookmarks":
            out = []
            for path, position, comment, created, changed in listening.bookmarks():
                song = cat.songs.get(make_id("s", path))
                if song is not None:
                    out.append({"position": position, "username": username() or "codetta", "comment": comment,
                                "created": _iso(created), "changed": _iso(changed), "entry": cat.song_out(song, marks)})
            return {"bookmarks": {"bookmark": out}}
        if m in ("getArtistInfo2", "getArtistInfo"):
            raw = need(params, "id")
            kind = raw.partition("-")[0]
            if kind in ("s", "a") and (raw in cat.songs or raw in cat.albums):
                raw = cat.songs[raw].artist_id if kind == "s" else (cat.albums[raw].artist_ids or [""])[0]
            if raw not in cat.artists:
                raise SubsonicError(NOT_FOUND, "Artist not found")
            r = cat.artists[raw]
            biography = ""
            artist_info = getattr(shared, "artist_info", None)
            if artist_info is not None:
                own_albums = [cat.albums[aid] for aid in (r.albums or r.appears) if aid in cat.albums]
                if r.mbid or any(identified(a.tags) for a in own_albums):
                    try:
                        found = artist_info.bio(r.name, r.mbid, [a.name for a in own_albums], req_lang(request))
                    except Exception:  # noqa: BLE001 - bio is optional
                        found = None
                    if found and found.get("text"):
                        biography = found["text"]
            info = {"biography": biography, **image_urls(request, params, r.id)}
            if r.mbid:
                info["musicBrainzId"] = r.mbid
            info["similarArtist"] = similar_artists(cat, r, number(params, "count", 20, 50), marks, request, params)
            return {"artistInfo2" if m.endswith("2") else "artistInfo": info}
        if m in ("getSimilarSongs2", "getSimilarSongs"):
            raw = need(params, "id")
            songs = similar(cat, raw, number(params, "count", 50), marks)
            # What an app's "radio" or "autoplay" got, without saying which song: the kind of thing it
            # started from, how many it wanted and how many came back.
            kind = {"s": "a song", "a": "an album", "r": "an artist", "d": "a folder"}.get(read_id(raw)[0], "something")
            log.info("Music app %s asked for songs like %s (%s wanted, %s): %d found", _app_name(params.get("c", "")), kind,
                     params.get("count", "no number")[:6], "other settings: " + ", ".join(sorted(k[:20] for k in params if k not in
                     ("u", "p", "t", "s", "v", "c", "f", "id", "count", "apiKey", "callback"))) or "none", len(songs))
            return {"similarSongs2" if m.endswith("2") else "similarSongs": {"song": songs}}
        if m == "getTopSongs":
            want = sfold(need(params, "artist"))
            smarks = marks.get("s", {})
            songs = []
            for s in cat.songs.values():
                t = s.track.get("tags") or {}
                artists = _all(t, "artist") or [cat.albums[s.album_id].artist]
                if any(sfold(name) == want for name in artists):
                    songs.append(s)
            songs.sort(key=lambda s: (-(smarks[s.path].plays if s.path in smarks else 0), _year(s.track.get("tags") or {}) or 0, s.path))
            return {"topSongs": {"song": [cat.song_out(s, marks) for s in songs[:number(params, "count", 50)]]}}
        raise SubsonicError(NOT_FOUND, f"Unknown method: {m}")

    async def gather(request: Request) -> tuple[dict, dict]:
        multi: dict[str, list[str]] = {}
        for k, v in request.query_params.multi_items():
            multi.setdefault(k, []).append(v)
        if request.method == "POST" and "form" in request.headers.get("content-type", ""):
            form = await request.form()
            for k, v in form.multi_items():
                if isinstance(v, str):
                    multi.setdefault(k, []).append(v)
        return {k: vals[0] for k, vals in multi.items()}, multi

    @app.options("/rest/{method}", include_in_schema=False)
    async def rest_preflight(method: str) -> Response:
        return Response(status_code=204, headers=PREFLIGHT)

    @app.api_route("/rest/{method}", methods=["GET", "POST"], include_in_schema=False)
    async def rest(method: str, request: Request):
        params, multi = await gather(request)
        method = method.removesuffix(".view")
        key = request.client.host if request.client else "unknown"
        try:
            if limiter.retry_after(key):
                raise SubsonicError(WRONG_LOGIN, "Too many failed sign-ins. Try again in a few minutes.")
            if not store.settings.enabled:
                raise SubsonicError(NOT_AUTHORIZED, "Music app access is off. Turn it on in Codetta: Settings → Connections.")
            signed = (method == "getCoverArt" and params.get("sig") and store.settings.password
                      and hmac.compare_digest(params["sig"].encode(), image_sig(params.get("id", ""), params.get("size", "")).encode()))
            try:
                if not signed:  # a signed picture link opens that picture only, without signing in
                    pid = sign_in(params)
                    current_person.set(pid)
                    person = people.by_id(pid) if pid else None
                    music_only.set(person is not None and not person.manager)
            except SubsonicError as exc:
                if exc.code != MISSING:
                    limiter.failed(key)
                raise
            if not signed:  # a picture link proves nothing: it mustn't wipe the count of wrong passwords
                limiter.succeeded(key)
            client = params.get("c", "")
            if client and time.time() - last_seen.get(client, 0) > 60:
                last_seen[client] = time.time()
                listening.seen(client)
            if (client, method) not in asked and len(asked) < 2000 and re.fullmatch(r"[A-Za-z0-9]{1,40}", method):
                # What each app uses, once: enough to see why one doesn't do what's expected, without
                # keeping a record of anyone's requests (no times after the first, no songs, no addresses).
                asked.add((client, method))
                log.info("Music app %s uses %s", _app_name(client), method)
            result = await run_in_threadpool(handle, method, params, multi, request)
        except SubsonicError as exc:
            if exc.code == NOT_FOUND and exc.message.startswith("Unknown method"):
                log.info("Music app %s asked for %s, which Codetta doesn't answer", _app_name(params.get("c", "")), _app_name(method))
            elif method in ("getSimilarSongs", "getSimilarSongs2"):
                log.info("Music app %s asked for similar songs and got: %s", _app_name(params.get("c", "")), exc.message[:80])
            return ok(params, error=exc)
        return result if isinstance(result, Response) else ok(params, result)


def _app_name(client: str) -> str:
    """An app's own name for itself, made safe for a log line."""
    return re.sub(r"[^A-Za-z0-9 ._-]", "", client or "")[:40] or "(unnamed)"


def _iso(ts: float) -> str:
    from codetta.core.subsonic import _iso as iso
    return iso(ts)
