"""Listening: stars, ratings, play counts and playlists (kept for music apps and Codetta's own
player), ListenBrainz scrobbling, and plays reported by Codetta's player."""

from __future__ import annotations

import dataclasses
import heapq
import json
import threading
import time
from collections import Counter
from typing import Literal

from fastapi import HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool

from codetta.core.library import LibraryPathError
from codetta.core.lastfm import HEX32, LastfmApp, LastfmError, LastfmScrobbler
from codetta.core.listenbrainz import ListenBrainzError, ListenBrainzServer, Scrobbler, clean_server
from codetta.core.listening import Listening, moves_in
from codetta.core.people import ForPerson, PerPerson, current_person
from codetta.core import mixcovers, playlistcovers
from codetta.core.albumfacts import album_facts
from codetta.core import mixes as mixes_mod
from codetta.core import smartplaylists as smart
from codetta.core.quality import album_quality, quality
from codetta.web.common import MAX_PATH_CHARS, VERSION, FavouriteIn, MixesIn, CustomMixIn, GenreRenameIn, QuietIn, HeartsIn, LastfmAppIn, ListenBrainzIn, PlayedIn, PlaylistChangeIn, QueueIn, MAX_PATHS_PER_REQUEST, PlaylistIn, SmartIn, StarIn

LIST_SIZE = 100  # most played / recently played
SONGS_MAX = 10_000  # Your music → Songs lists this many at most (search finds the rest)
PREVIEW = 12  # albums and songs on the Your music overview


def _first(tags: dict, key: str) -> str:
    v = tags.get(key)
    return str((v[0] if isinstance(v, list) and v else v) or "").strip()


def tagged_library(cat) -> dict:
    """Your music's Albums and Songs, from the music apps' catalogue: only what's properly tagged.
    An album needs an album title and an album artist (so leftover tracks and untagged folders
    stay out); a song needs a title and an artist."""
    from posixpath import commonpath, dirname

    from codetta.core.subsonic import sfold

    albums = []
    for a in cat.albums.values():
        if not (_first(a.tags, "album") and _first(a.tags, "albumartist")):
            continue
        paths = [cat.songs[s].path for s in a.songs]
        # Where it opens: the album's folder (its disc folders' parent), or, when copies sit in unrelated
        # folders, the one holding most of it.
        counts = Counter(dirname(p) for p in paths)
        try:
            folder = commonpath(list(counts)) if len(counts) > 1 else next(iter(counts))
        except ValueError:
            folder = ""
        if not folder or folder.count("/") < min(d.count("/") for d in counts) - 1:
            folder = counts.most_common(1)[0][0]
        cover = cat.songs[next((s for s in a.songs if cat.songs[s].path == a.cover), a.songs[0])].track if a.cover else None
        albums.append({"id": a.id, "name": a.name, "artist": a.artist, "year": a.year, "folder": folder, "songs": len(a.songs),
                       "added": int(a.created), "updated": int(a.updated), "cover": {"path": a.cover, "hash": (cover.get("art") or {}).get("hash")} if a.cover else None,
                       "sortname": _first(a.tags, "albumartistsort") or a.artist,  # the A–Z letters go by it, as the order does
                       "_sort": (sfold(_first(a.tags, "albumartistsort") or a.artist), a.year or 0, sfold(a.name))})
    albums.sort(key=lambda x: x.pop("_sort"))
    songs = []
    for a in sorted(cat.albums.values(), key=lambda a: (sfold(a.artist), a.year or 0, sfold(a.name))):
        for sid in a.songs:
            s = cat.songs[sid]
            t = s.track.get("tags") or {}
            if _first(t, "title") and _first(t, "artist"):
                songs.append(s)
    return {
        "albums": albums,
        "songs": songs,
        "recent_albums": heapq.nlargest(PREVIEW, albums, key=lambda a: a["added"]),
        "updated_albums": heapq.nlargest(PREVIEW, albums, key=lambda a: a["updated"]),
        "recent_songs": [song_out(s) for s in heapq.nlargest(PREVIEW, songs, key=lambda s: s.added)],
        "updated_songs": [song_out(s) for s in heapq.nlargest(PREVIEW, songs, key=lambda s: s.mtime)],
        **_genres(albums, songs),
        **_labels(albums, songs),
    }


def _in_order(items: list, key, reverse: bool) -> list:
    """``items`` by ``key``, and those without one (None) last, whichever way round. Equals keep their order."""
    keyed = [(key(x), x) for x in items]
    have = sorted((kx for kx in keyed if kx[0] is not None), key=lambda kx: kx[0], reverse=reverse)
    return [x for _k, x in have] + [x for _k, x in keyed if k is None]


def _released(date: str, year: int | None) -> str | None:
    """A release date to sort by: the whole date when it's the year shown, else just that year."""
    return None if not year else date if date.startswith(str(year)) else str(year)


def sort_albums(albums: list[dict], by: str, turned: bool, cat, plays: dict[str, int]) -> list[dict]:
    """Home's albums sorted: newest, latest released and most played come first, names from A, or
    ``turned`` the other way round."""
    from codetta.core.subsonic import sfold

    if by == "artist":
        return albums[::-1] if turned else albums
    if by == "title":
        return _in_order(albums, lambda a: sfold(a["name"]), turned)
    if by == "added":
        return _in_order(albums, lambda a: a["added"], not turned)
    if by == "released":
        return _in_order(albums, lambda a: _released(_first(cat.albums[a["id"]].tags, "date"), a["year"]), not turned)
    return _in_order(albums, lambda a: sum(plays.get(cat.songs[s].path, 0) for s in cat.albums[a["id"]].songs), not turned)


def sort_songs(songs: list, by: str, turned: bool, cat, plays: dict[str, int]) -> list:
    """Home's songs the same way. By date added, an album's songs that came the same day stay together and
    in its own order, instead of its last track first."""
    from codetta.core.subsonic import sfold

    if by == "artist":
        return songs[::-1] if turned else songs
    if by == "title":
        return _in_order(songs, lambda s: sfold(_first(s.track.get("tags") or {}, "title")), turned)
    if by == "added":
        came: dict[tuple, float] = {}
        for s in songs:
            k = (s.album_id, int(s.added // 86400))
            came[k] = max(came.get(k, 0.0), s.added)
        return _in_order(songs, lambda s: (came[(s.album_id, int(s.added // 86400))], s.album_id), not turned)
    if by == "released":
        return _in_order(songs, lambda s: _released(_first(s.track.get("tags") or {}, "date"), a.year if (a := cat.albums.get(s.album_id)) else None), not turned)
    return _in_order(songs, lambda s: plays.get(s.path, 0), not turned)


def _genres(albums: list[dict], songs: list) -> dict:
    """Your music's Genres, from the properly tagged songs: each genre with its songs and the albums
    they're on. "Hip-Hop", "Hip Hop" and "hiphop" are one genre (core/genres.py ``genre_key``), named
    the way most songs spell it."""
    from codetta.core.genres import genre_key
    from codetta.core.subsonic import _split, sfold

    by_id = {a["id"]: a for a in albums}
    groups: dict[str, dict] = {}
    for s in songs:
        tags = s.track.get("tags") or {}
        values = tags.get("genre") or []
        for g in _split(values if isinstance(values, list) else [values]):
            key = genre_key(g)
            grp = groups.setdefault(key, {"spellings": Counter(), "songs": [], "albums": Counter(), "seen": set()})
            grp["spellings"][g] += 1
            if s.path in grp["seen"]:  # tagged with two spellings of it: still one song
                continue
            grp["seen"].add(s.path)
            grp["songs"].append(s)
            if s.album_id in by_id:
                grp["albums"][s.album_id] += 1
    genres, songs_of, albums_of = [], {}, {}
    for key, grp in groups.items():
        name = grp["spellings"].most_common(1)[0][0]
        on = [by_id[aid] for aid, _ in grp["albums"].most_common()]
        covers = [a["cover"] for a in on if a["cover"]][:4]
        genres.append({"name": name, "key": key, "songs": len(grp["songs"]), "albums": len(on), "covers": covers,
                       "spellings": [{"name": n, "songs": c} for n, c in grp["spellings"].most_common(8)]})
        songs_of[key] = grp["songs"]
        albums_of[key] = sorted(on, key=lambda a: (sfold(a["artist"]), a["year"] or 0, sfold(a["name"])))
    genres.sort(key=lambda g: (-g["songs"], sfold(g["name"])))
    for i, g in enumerate(genres):
        g["tone"] = i % 10  # the page's colour for it: neighbours always differ
    return {"genres": genres, "genre_songs": songs_of, "genre_albums": albums_of}


CREDIT_ROLES: tuple[tuple[str, str], ...] = (
    ("producer", "Produced by"),
    ("composer", "Written by"),
    ("lyricist", "Lyrics by"),
    ("engineer", "Engineered by"),
    ("mixer", "Mixed by"),
    ("arranger", "Arranged by"),
    ("remixer", "Remixed by"),
    ("conductor", "Conducted by"),
    ("djmixer", "DJ mix by"),
)
CREDIT_ROLE_LABELS = dict(CREDIT_ROLES)


def _split_semis(values) -> list[str]:
    raw = values if isinstance(values, list) else [values]
    out: list[str] = []
    for v in raw:
        if not v:
            continue
        for part in str(v).split(";"):
            s = part.strip()
            if s:
                out.append(s)
    return out


def _labels(albums: list[dict], songs: list) -> dict:
    """Record labels across tagged songs/albums, ignoring MusicBrainz's '[no label]' placeholder."""
    from codetta.core.subsonic import sfold

    by_id = {a["id"]: a for a in albums}
    groups: dict[str, dict] = {}
    for s in songs:
        tags = s.track.get("tags") or {}
        vals = _split_semis(tags.get("label") or [])
        for raw in vals:
            if raw.startswith("[") and raw.endswith("]"):
                continue
            key = sfold(raw)
            if not key:
                continue
            grp = groups.setdefault(key, {"spellings": Counter(), "songs": [], "albums": Counter(), "seen": set()})
            grp["spellings"][raw] += 1
            if s.path in grp["seen"]:
                continue
            grp["seen"].add(s.path)
            grp["songs"].append(s)
            if s.album_id in by_id:
                grp["albums"][s.album_id] += 1
    labels, songs_of, albums_of = [], {}, {}
    for key, grp in groups.items():
        name = grp["spellings"].most_common(1)[0][0]
        on = [by_id[aid] for aid, _ in grp["albums"].most_common()]
        covers = [a["cover"] for a in on if a["cover"]][:4]
        labels.append({"name": name, "key": key, "songs": len(grp["songs"]), "albums": len(on), "covers": covers})
        songs_of[key] = grp["songs"]
        albums_of[key] = sorted(on, key=lambda a: (sfold(a["artist"]), a["year"] or 0, sfold(a["name"])))
    labels.sort(key=lambda x: (-x["albums"], -x["songs"], sfold(x["name"])))
    for i, item in enumerate(labels):
        item["tone"] = (i + 3) % 10
    return {"labels": labels, "label_songs": songs_of, "label_albums": albums_of}


def _credit_lookup(lib: dict, name: str, role: str = "") -> dict | None:
    """Find every album and song crediting ``name`` (across all credit roles, optionally filtered to ``role``)."""
    from codetta.core.subsonic import sfold

    want = sfold(name.strip())
    if not want:
        return None
    by_id = {a["id"]: a for a in lib["albums"]}
    spellings: Counter[str] = Counter()
    role_counts: Counter[str] = Counter()
    matched_songs: list = []
    matched_albums: dict[str, dict] = {}
    for s in lib["songs"]:
        tags = s.track.get("tags") or {}
        hit_roles: list[str] = []
        for rk, _ in CREDIT_ROLES:
            for val in _split_semis(tags.get(rk) or []):
                if sfold(val) == want:
                    spellings[val] += 1
                    if rk not in hit_roles:
                        hit_roles.append(rk)
        if not hit_roles:
            continue
        for rk in hit_roles:
            role_counts[rk] += 1
        if role and role not in hit_roles:
            continue
        matched_songs.append(s)
        if s.album_id in by_id and s.album_id not in matched_albums:
            matched_albums[s.album_id] = by_id[s.album_id]
    if not spellings:
        return None
    canonical = spellings.most_common(1)[0][0]
    roles = [{"role": rk, "label": CREDIT_ROLE_LABELS[rk], "songs": c}
             for rk, c in sorted(role_counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    albums = sorted(matched_albums.values(), key=lambda a: (sfold(a["artist"]), a["year"] or 0, sfold(a["name"])))
    return {"name": canonical, "role": role, "roles": roles, "albums": albums, "songs": matched_songs}


def song_out(s) -> dict:
    return {**s.track, "path": s.path}


def song_meta(tags: dict, duration: float | None) -> dict:
    """What ListenBrainz wants to know about a song, from its tags."""
    def first(key: str) -> str:
        v = tags.get(key)
        return str((v[0] if isinstance(v, list) and v else v) or "").strip()

    return {"artist": first("artist") or first("albumartist"), "title": first("title"), "album": first("album"),
            "albumartist": first("albumartist"),
            "recording_mbid": first("musicbrainz_trackid"), "release_mbid": first("musicbrainz_albumid"),
            "artist_mbids": [x for x in (tags.get("musicbrainz_artistid") or []) if x][:10],
            "tracknumber": first("tracknumber").split("/")[0], "duration": duration or 0}


def register(app, shared) -> None:
    settings = shared.settings
    connections = shared.connections
    library = shared.library
    people = shared.people
    post = {"post": shared.listenbrainz_post} if shared.listenbrainz_post else {}
    lb_server = ListenBrainzServer(settings.config_dir / "listenbrainz-server.json", settings.listenbrainz_url)
    server_url = lambda: lb_server.url  # noqa: E731
    owner_scrobbler = Scrobbler(settings.config_dir, lambda: connections.enabled("listenbrainz"),
                                env_token=settings.listenbrainz_token, server_url=server_url, version=VERSION, **post)
    # Each listener's own: their favourites, plays, playlists, queue and ListenBrainz, in people/<id>/.
    # A listener's ListenBrainz is theirs to set up, so it isn't behind the owner's switch (only
    # offline mode stops it).
    listening_hub = PerPerson(Listening(settings.config_dir / "listening.sqlite3"),
                              lambda pid: Listening(people.data_dir(pid) / "listening.sqlite3"),
                              lambda: [p.id for p in people.list()])
    scrobbler_hub = PerPerson(owner_scrobbler,
                              lambda pid: Scrobbler(people.data_dir(pid), lambda: not settings.offline, server_url=server_url,
                                                    version=VERSION, **post),
                              lambda: [p.id for p in people.list()])
    listening = ForPerson(listening_hub)
    scrobbler = ForPerson(scrobbler_hub)
    # Last.fm: the owner's API key for everyone, and each person's own account. A listener's isn't
    # behind the owner's switch either (only offline mode, or no key, stops it).
    lfm_post = {"post": shared.lastfm_post} if shared.lastfm_post else {}
    lastfm_app = LastfmApp(settings.config_dir, settings.lastfm_key, settings.lastfm_secret)
    owner_lastfm = LastfmScrobbler(settings.config_dir, lambda: connections.enabled("lastfm"), lastfm_app, **lfm_post)
    lastfm_hub = PerPerson(owner_lastfm,
                           lambda pid: LastfmScrobbler(people.data_dir(pid), lambda: not settings.offline, lastfm_app, **lfm_post),
                           lambda: [p.id for p in people.list()])
    lastfm = ForPerson(lastfm_hub)

    def is_owner() -> bool:
        return current_person.get() is None

    def lb_enabled() -> bool:
        return connections.enabled("listenbrainz") if is_owner() else not settings.offline

    def lfm_enabled() -> bool:
        return connections.enabled("lastfm") if is_owner() else not settings.offline

    def forget_person(pid: str) -> None:
        listening_hub.forget(pid)
        scrobbler_hub.forget(pid)
        lastfm_hub.forget(pid)
        app.state.favourite_sync.forget(pid)

    def scrobble_problem(error: str | None) -> None:
        if error is None:
            shared.notices.fixed("listenbrainz")
        else:
            shared.notices.problem("listenbrainz", "ListenBrainz no longer accepts your token",
                                   "Your plays are kept and sent once you add a new token in Settings → Listening.",
                                   {"open": "settings", "section": "listening"})

    owner_scrobbler.on_problem = scrobble_problem  # a listener sees theirs in their own Settings

    def lastfm_problem(error: str | None) -> None:
        if error is None:
            shared.notices.fixed("lastfm")
        else:
            shared.notices.problem("lastfm", "Last.fm stopped taking your plays",
                                   "Your plays are kept and sent once you connect Last.fm again in Settings → Listening.",
                                   {"open": "settings", "section": "listening"})

    owner_lastfm.on_problem = lastfm_problem

    mix_cache: dict = {}  # person -> (day, settings, catalogue, [Mix], "new", whole library?); "new" follows the library separately

    def follow_moves(entry: dict) -> None:
        pairs = moves_in(entry.get("undo"))
        if pairs:
            for hit in list(mix_cache.values()):  # today's mixes too, or a song would be gone from them until tomorrow
                for old, new in pairs:
                    for m in hit[3]:
                        if old in m.paths:
                            m.paths = [new if p == old else p for p in m.paths]
            for store in listening_hub.all():  # everyone's stars and playlists follow the file
                store.move(pairs)

    shared.activity.listeners.append(follow_moves)
    shared.share(listening=listening, scrobbler=scrobbler, lastfm=lastfm, song_meta=song_meta, forget_person=forget_person,
                 listening_hub=listening_hub, lb_enabled=lb_enabled, lastfm_hub=lastfm_hub, lfm_enabled=lfm_enabled)

    def lb_out() -> dict:
        return {"enabled": lb_enabled(), "has_token": bool(scrobbler.token),
                "locked": scrobbler.locked, "url": lb_server.url, "url_locked": lb_server.locked,
                "user_name": scrobbler.user_name, "error": scrobbler.last_error,
                "pending": scrobbler.pending(), "sent": scrobbler.sent}

    @app.get("/api/listenbrainz")
    def get_listenbrainz() -> dict:
        """ListenBrainz scrobbling: is it set up (never the token itself)."""
        return lb_out()

    @app.put("/api/listenbrainz")
    def put_listenbrainz(body: ListenBrainzIn) -> dict:
        if body.url is not None and not is_owner():
            raise HTTPException(403, "Only the server's owner can change the ListenBrainz server address.")
        token = body.token.strip() if body.token is not None else None
        if token and (len(token) < 20 or any(c.isspace() for c in token) or not token.isprintable()):
            raise HTTPException(422, "That doesn't look like a ListenBrainz user token (listenbrainz.org → Settings).")
        if body.url is not None and not lb_server.locked:
            try:
                clean_server(body.url)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
        try:
            if body.url is not None:
                lb_server.set(body.url)
            if token is not None:
                scrobbler.set_token(token)
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        if lb_enabled() and scrobbler.token and (token or body.url is not None):  # off, or offline: nothing leaves the server
            try:
                scrobbler.validate()
                scrobbler.last_error = None
            except ListenBrainzError as exc:
                scrobbler.last_error = str(exc)
        return lb_out()

    @app.post("/api/listenbrainz/test")
    def test_listenbrainz() -> dict:
        if not lb_enabled():
            shared.require_connection("listenbrainz")
        try:
            scrobbler.validate()
            scrobbler.last_error = None
        except ListenBrainzError as exc:
            scrobbler.last_error = str(exc)
        return lb_out()

    # --- Last.fm: the owner adds the API key once; each person connects their own account -----------

    def lastfm_out() -> dict:
        return {"enabled": lfm_enabled(), "has_app": lastfm_app.ready, "app_locked": lastfm_app.locked,
                "connected": lastfm.connected, "waiting": lastfm.waiting, "user_name": lastfm.user_name,
                "error": lastfm.last_error, "pending": lastfm.pending(), "sent": lastfm.sent}

    def lastfm_on() -> None:
        if not lfm_enabled():
            shared.require_connection("lastfm")
        if not lastfm_app.ready:
            raise HTTPException(409, "Last.fm needs its API key first (the server's owner adds it in Settings → Listening).")

    @app.get("/api/lastfm")
    def get_lastfm() -> dict:
        """Last.fm scrobbling: is the key there, is this person's account connected (never the secrets)."""
        return lastfm_out()

    @app.put("/api/lastfm/app")
    def put_lastfm_app(body: LastfmAppIn) -> dict:
        """The owner's Last.fm API key and shared secret, for everyone on this server."""
        key, secret = body.key.strip(), body.secret.strip()
        if (key or secret) and not (HEX32.match(key) and HEX32.match(secret)):
            raise HTTPException(422, "A Last.fm API key and shared secret are each 32 letters and numbers (last.fm/api/accounts).")
        try:
            lastfm_app.set(key, secret)
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        return lastfm_out()

    @app.post("/api/lastfm/connect")
    def connect_lastfm() -> dict:
        """Start connecting this person's Last.fm: the page to approve Codetta on."""
        lastfm_on()
        try:
            url = lastfm.start()
        except LastfmError as exc:
            raise HTTPException(502, str(exc)) from None
        return {**lastfm_out(), "url": url}

    @app.post("/api/lastfm/finish")
    def finish_lastfm() -> dict:
        """After approving on last.fm: the account is connected (or why not yet)."""
        lastfm_on()
        try:
            lastfm.finish()
        except LastfmError as exc:
            raise HTTPException(409, str(exc)) from None
        return lastfm_out()

    @app.delete("/api/lastfm")
    def disconnect_lastfm() -> dict:
        """Stop scrobbling to Last.fm for this person (their plays still count here)."""
        lastfm.disconnect()
        return lastfm_out()

    @app.post("/api/played")
    def played(body: PlayedIn) -> dict:
        """Codetta's own player finished (most of) a song: count it, and scrobble it when set up."""
        try:
            target = library.resolve(body.path)
        except (LibraryPathError, ValueError):
            raise HTTPException(400, "That file isn't in your music folder") from None
        if not target.is_file():
            raise HTTPException(404, "No such file")
        known = shared.lib_index.stored([body.path]).get(body.path)
        track = known[2] if known else {}
        tags = track.get("tags") or {}
        if not tags:
            try:
                tags = shared.engine.load_metadata(target).tags
            except Exception:  # noqa: BLE001 - count it anyway
                tags = {}
        from codetta.core.subsonic import album_id_of, artist_id, fingerprint
        # Its album and that album's artists, the same ones a play in a music app counts for.
        album, artists = album_and_artists(body.path)
        if album is None:  # not in the catalogue yet: what its own tags say
            album = album_id_of(body.path, tags)
            artists = [artist_id((tags.get("albumartist") or tags.get("artist") or ["Unknown artist"])[0])]
        also = [("a", album), *(("r", a) for a in artists)]
        meta = song_meta(tags, track.get("duration"))
        if album in album_rules("untracked_albums"):
            return {"ok": True}  # an album this person doesn't track: no play, no scrobble, nothing kept
        if album not in album_rules("uncounted_albums"):
            listening.played(body.path, fp=fingerprint(tags, track.get("duration") or 0), also=also, client="Codetta")
        if album not in quiet_albums():
            scrobbler.listened(meta, player="Codetta")
        if album not in album_rules("lastfm_quiet_albums"):
            lastfm.listened(meta, player="Codetta")
        return {"ok": True}

    # --- Where each album's plays go (each person's own) -------------------------------------------
    # Lists of album IDs: kept out of ListenBrainz, kept out of Last.fm, not counted here (no play
    # count, Stats, Mixes or Most played), and not tracked at all (all three, plus no "now playing" in
    # music apps: the album still plays and turns up in search, but leaves no trace). By album ID, the
    # same one Home and music apps use, so tag edits and moves don't undo it.

    def album_rules(pref: str) -> set[str]:
        return set(listening.pref(pref, []) or [])

    def quiet_albums() -> set[str]:
        return album_rules("quiet_albums")

    def album_and_artists(path: str) -> tuple[str | None, list[str]]:
        try:
            from codetta.core.subsonic import make_id
            cat = shared.music_catalog.get()
            song = cat.songs.get(make_id("s", path))
        except Exception:  # noqa: BLE001 - no catalogue yet: everything goes everywhere as usual
            return None, []
        return (song.album_id, list(cat.albums[song.album_id].artist_ids)) if song else (None, [])

    def album_of(path: str) -> str | None:
        return album_and_artists(path)[0]

    shared.share(quiet_albums=quiet_albums, album_rules=album_rules)

    def quiet_out() -> dict:
        lb = bool(scrobbler.token) and lb_enabled()
        return {"quiet": sorted(quiet_albums()), "lastfm_quiet": sorted(album_rules("lastfm_quiet_albums")),
                "uncounted": sorted(album_rules("uncounted_albums")), "untracked": sorted(album_rules("untracked_albums")),
                "connected": lb, "services": {"listenbrainz": lb, "lastfm": lastfm.connected and lastfm_app.ready and lfm_enabled()}}

    @app.get("/api/yours/scrobble")
    def get_quiet() -> dict:
        """Where this person's plays go, album by album, and which services are set up for them."""
        return quiet_out()

    @app.put("/api/yours/scrobble")
    def put_quiet(body: QuietIn) -> dict:
        """Send an album's plays to ListenBrainz (``send``) or Last.fm (``lastfm``), or count them here
        (``count``), or track it at all (``track``); false stops it. What isn't given stays as it is."""
        for value, pref in ((body.send, "quiet_albums"), (body.lastfm, "lastfm_quiet_albums"), (body.count, "uncounted_albums"),
                            (body.track, "untracked_albums")):
            if value is None:
                continue
            ids = album_rules(pref)
            if value:
                ids.discard(body.album)
            else:
                ids.add(body.album)
            listening.set_pref(pref, sorted(ids)[:2000])
        return quiet_out()

    def album_songs(album: str) -> tuple[list[str], list[str]]:
        """An album's song paths and its artists' IDs (404 when there's no such album)."""
        cat = shared.music_catalog.get()
        found = cat.albums.get(album)
        if not found:
            raise HTTPException(404, "No such album")
        return [cat.songs[s].path for s in found.songs if s in cat.songs], list(found.artist_ids)

    @app.get("/api/yours/scrobble/history")
    def album_history(album: str = Query(min_length=3, max_length=400, pattern=r"^a-[A-Za-z0-9_-]+$")) -> dict:
        """How many of this person's plays are of this album."""
        return {"plays": listening.plays_of(album_songs(album)[0])}

    @app.delete("/api/yours/scrobble/history")
    def forget_album(album: str = Query(min_length=3, max_length=400, pattern=r"^a-[A-Za-z0-9_-]+$")) -> dict:
        """Wipe this person's past listening to this album, here in Codetta (its plays, play counts,
        and its part in Stats, Mixes and Most played). What was already sent to ListenBrainz or
        Last.fm stays there: that's removed on their sites. Stars and ratings stay."""
        paths, artists = album_songs(album)
        return {"forgotten": listening.forget_plays(paths, album, artists), "plays": 0}

    # --- Pick up where you left off: the queue Codetta's player (or a music app) last saved ----------

    @app.get("/api/queue")
    def saved_queue() -> dict:
        """The queue this person last saved, from Codetta's own player on any device or from a music app
        (they share it): its songs, which one was playing and how far in. ``changed``: when, and it's
        what a player compares to know whether the save was its own."""
        shared.require_library()
        q = listening.queue()
        if not q:
            return {"tracks": [], "current": 0, "position": 0, "changed": 0, "device": ""}
        paths, current, position, changed, client = q
        at = current if current is not None and 0 <= current < len(paths) else None
        # A music app's queue can be longer than the page takes: from a little before the song that's playing.
        start = max(0, min((at or 0) - 100, len(paths) - MAX_PATHS_PER_REQUEST))
        window = paths[start:start + MAX_PATHS_PER_REQUEST]
        playing = None if at is None else paths[at]
        there = set(existing(list(dict.fromkeys(window))))  # songs deleted or moved since just drop out
        found = {t.path: t for t in shared.tracks_out(list(there)) if not t.error}
        tracks = [found[p].model_dump() for p in window if p in found]
        # By its place, not its name: the same song can be in the queue twice.
        here = sum(1 for p in window[:at - start] if p in found) if playing in found else 0
        return {"tracks": tracks, "current": here, "position": position / 1000 if playing in found else 0,
                "changed": changed, "device": client}

    @app.put("/api/queue")
    def save_queue(body: QueueIn) -> dict:
        """Save what's playing. Only songs inside the music folder are kept."""
        # A player saves the same queue again and again as the song moves on: songs already in the saved
        # queue were checked when they went in (and are checked again when it's read), so only new ones
        # are looked up on disk. A thousand-song queue costs one small write, not a thousand lookups.
        before = listening.queue()
        known = set(before[0]) if before else set()
        fresh = set(existing([p for p in dict.fromkeys(body.paths) if p not in known]))
        good = known | fresh
        paths = [p for p in body.paths if p in good]
        playing = body.paths[body.current] if body.current < len(body.paths) else None
        # By its place, not its name: the same song can be in the queue twice.
        current = sum(1 for p in body.paths[:body.current] if p in good) if playing in good else 0
        listening.save_queue(paths, current if paths else None, int(body.position * 1000) if playing in good else 0,
                             body.device.strip() or "Codetta")
        if body.playing is not None:
            shown = body.playing and playing in good and album_of(playing) not in album_rules("untracked_albums")
            listening.playing_here(body.device.strip() or "Codetta", playing if shown else None)
        q = listening.queue()
        return {"changed": q[3] if q else 0}

    # --- Your music: favourites, most and recently played, playlists (the same ones music apps see) ----

    def existing(paths: list[str]) -> list[str]:
        out = []
        for p in paths:
            try:
                if library.resolve(p).is_file():
                    out.append(p)
            except (LibraryPathError, ValueError):
                continue
        return out

    def checked(paths: list[str]) -> list[str]:
        good = existing(list(dict.fromkeys(paths)))
        if len(good) != len(set(paths)):
            raise HTTPException(400, "Some of those files aren't in your music folder")
        return paths

    memo: dict = {}

    def library_now() -> dict:
        """Albums and songs as the catalogue has them now (worked out once per catalogue)."""
        try:
            cat = shared.music_catalog.get()
        except Exception:  # noqa: BLE001 - Your music still shows lists and playlists
            return {"albums": [], "songs": [], "genres": [], "genre_songs": {}, "genre_albums": {},
                    "labels": [], "label_songs": {}, "label_albums": {},
                    "recent_albums": [], "updated_albums": [], "recent_songs": [], "updated_songs": []}
        if memo.get("cat") is not cat.key:
            memo["cat"], memo["lib"] = cat.key, tagged_library(cat)
        return memo["lib"]

    def albums_by_folder() -> dict[str, list[str]]:
        """Each tagged album's folder -> its album IDs (a folder can hold more than one album)."""
        lib = library_now()
        if memo.get("folders_of") is not lib:
            by: dict[str, list[str]] = {}
            for a in lib["albums"]:
                by.setdefault(a["folder"], []).append(a["id"])
            memo["folders_of"], memo["by_folder"] = lib, by
        return memo["by_folder"]

    def recently_played(songs: dict, n: int = PREVIEW) -> tuple[list[dict], list[dict]]:
        """The last songs played, and the albums they're on (an album once, by its latest play), newest first."""
        lib = library_now()
        if memo.get("paths_of") is not lib:
            memo["paths_of"], memo["by_path"] = lib, {s.path: s for s in lib["songs"]}
            memo["album_by_id"] = {a["id"]: a for a in lib["albums"]}
        by_path, by_id = memo["by_path"], memo["album_by_id"]
        latest = sorted(((m.last_played, p) for p, m in songs.items() if m.last_played and p in by_path), reverse=True)
        albums, seen = [], set()
        for _, path in latest:
            aid = by_path[path].album_id
            if aid in by_id and aid not in seen:
                seen.add(aid)
                albums.append(by_id[aid])
                if len(albums) >= n:
                    break
        return [song_out(by_path[p]) for _, p in latest[:n]], albums

    def starred_ids(kind: str) -> list[str]:
        """Favourite albums ("a") or artists ("r"), the newest first."""
        marks = listening.marks().get(kind, {})
        return [k for k, m in sorted(marks.items(), key=lambda kv: -(kv[1].starred or 0)) if m.starred]

    def favourite_albums() -> list[dict]:
        by_id = {a["id"]: a for a in library_now()["albums"]}
        return [by_id[i] for i in starred_ids("a") if i in by_id]

    def favourite_artists() -> list[dict]:
        """Favourite artists with their name as the library spells it, and their folder when they have one."""
        from codetta.core.artists import top_folders
        from codetta.core.subsonic import read_id

        try:
            known = shared.music_catalog.get().artists
        except Exception:  # noqa: BLE001 - names from folders (or the ID itself) still work
            known = {}
        folders = top_folders(settings.music_dir)
        out = []
        for aid in starred_ids("r"):
            try:
                folded = read_id(aid)[1]  # an artist's ID holds their name's search form ("frank ocean")
            except Exception:  # noqa: BLE001 - not an ID this server made
                continue
            folder = folders.get(folded)
            name = known[aid].name if aid in known else (folder.rsplit("/", 1)[-1] if folder else folded)
            out.append({"id": aid, "name": name, "folder": folder})
        return out

    # ---- Playlist covers (core/playlistcovers.py): a picture of your own, or the one beside its saved
    # file (routes/playlists.py). Without either, the page and music apps show its first song's.

    def playlist_cover_key(pl, own: dict[int, str] | None = None) -> str:
        """What the cover's address carries: it changes when the cover does. "" when it has none of its own."""
        own = listening.playlist_cover_keys() if own is None else own
        return own.get(pl.id) or shared.playlist_file_cover(pl)[0]

    def art_bytes(path: str) -> bytes | None:
        """A song's cover: the one inside it, else its folder's."""
        try:
            found = shared.engine.read_artwork(library.resolve(path))
        except Exception:  # noqa: BLE001 - a file that went away
            return None
        return found.data if found is not None else shared.folder_cover(path)[0]

    def playlist_cover(pl, size: int | None) -> bytes | None:
        """A playlist's own cover as a JPEG (None: it has none, or its file isn't a picture)."""
        mine = listening.playlist_cover_keys().get(pl.id)
        key, file = (mine, None) if mine else shared.playlist_file_cover(pl)
        if not key:
            return None
        try:
            return cover_store.get(key, size, lambda: playlistcovers.own(file.read_bytes()) if file else listening.playlist_cover(pl.id))
        except (OSError, playlistcovers.CoverError):
            return None

    shared.share(playlist_cover=playlist_cover, playlist_cover_key=playlist_cover_key)

    def summary() -> dict:
        songs = listening.marks().get("s", {})
        own_covers = listening.playlist_cover_keys()
        lists = [{"id": pl.id, "name": pl.name, "tracks": len(pl.paths), "changed": pl.changed, "first": pl.paths[0] if pl.paths else None,
                  "cover": playlist_cover_key(pl, own_covers)}
                 for pl in listening.playlists()]
        return {"starred": sum(1 for m in songs.values() if m.starred), "played": sum(1 for m in songs.values() if m.plays),
                "starred_albums": len(favourite_albums()), "starred_artists": len(starred_ids("r")), "playlists": lists}

    def album_page(album_id: str, songs: dict) -> dict:
        """One album, the way a music app shows it: its details and badge, then its songs (disc and track order)."""
        try:
            cat = shared.music_catalog.get()
        except Exception:  # noqa: BLE001
            cat = None
        a = cat.albums.get(album_id) if cat else None
        listed = next((x for x in library_now()["albums"] if x["id"] == album_id), None)
        if a is None or listed is None:
            raise HTTPException(404, "That album isn't in your library any more")
        tracks = [{**song_out(cat.songs[sid]), "quality": quality(cat.songs[sid].track)} for sid in a.songs]
        return {"name": a.name, "tracks": tracks, "total": len(tracks),
                "album": {**listed, "duration": a.duration, "genres": a.genres[:6],
                          "quality": album_quality([t["quality"] for t in tracks]),
                          "facts": album_facts(a.name, [t.get("tags") or {} for t in tracks])},
                "plays": {t["path"]: songs[t["path"]].plays for t in tracks if t["path"] in songs},
                "starred": [t["path"] for t in tracks if t["path"] in songs and songs[t["path"]].starred]}

    # ---- Mixes: playlists that build themselves (core/mixes.py) ----------------------------------------

    def mix_settings() -> dict:
        d = listening.pref("mixes", {}) or {}
        off = list(d.get("off", []))
        if "time" in off:  # before 0.19.0 the four time-of-day mixes went together
            off = [*mixes_mod.TIME_KEYS, *off]
        # Mixes that start switched off, unless this person switched them on (those they've seen in
        # Settings are in "seen"; settings saved before these mixes existed knew only the first ones).
        seen = set(d.get("seen") or mixes_mod.FIRST_FAMILIES)
        off += [f for f in mixes_mod.DEFAULT_OFF if f not in seen]
        length = mixes_mod.Length.read(d.get("length"))
        return {"on": d.get("on", True), "apps": d.get("apps", True),
                "off": [f for f in dict.fromkeys(off) if f in mixes_mod.FAMILIES], "tz": int(d.get("tz", 0) or 0),
                "zone": str(d.get("zone") or ""), "length": {"minutes": length.minutes} if length.minutes else {"songs": length.songs}}

    def recipes() -> list:
        """This person's custom mixes (Make a mix), by slot."""
        out = []
        for d in (listening.pref("custom_mixes", []) or [])[:mixes_mod.CUSTOM_SLOTS]:
            try:
                out.append(mixes_mod.Recipe.read(d))
            except (TypeError, ValueError):  # a broken one is skipped, not the whole list
                continue
        return sorted(out, key=lambda r: r.slot)

    def clock(cfg: dict):
        """The listener's clock: their time zone's name (daylight saving and all), else their page's offset."""
        return cfg["zone"] or cfg["tz"]

    def mix_songs(cat) -> list:
        if memo.get("mix_songs_cat") is not cat.key:
            out = []
            for s in cat.songs.values():
                a = cat.albums.get(s.album_id)
                tags = s.track.get("tags") or {}
                try:
                    bpm = float(((tags.get("bpm") or tags.get("tempo") or ["0"])[0] or "0").strip() or 0)
                except (ValueError, AttributeError):
                    bpm = 0.0
                out.append(mixes_mod.SongInfo(s.path, a.artist if a else "", s.artist_id, s.album_id,
                                              list(a.genres) if a else [], a.year if a else None, s.added,
                                              float(s.track.get("duration") or 0), bpm if 20 <= bpm <= 400 else 0.0,
                                              tuple(dict.fromkeys([s.artist_id, *(a.artist_ids if a else [])]))))
            memo["mix_songs_cat"], memo["mix_songs"] = cat.key, out
        return list(memo["mix_songs"])

    # ---- Smart playlists (.nsp rules, core/smartplaylists.py) -------------------------------------------
    # From two places: .nsp files in the library (everyone's, read as they are, like Navidrome does) and
    # each person's own (an .nsp added in Settings, or brought in from Navidrome's database). Worked out
    # for whoever is listening (their favourites, plays and ratings), at most once a minute, and shown
    # with the mixes: on Home and in every music app.
    nsp = {"at": 0.0, "files": [], "busy": False, "read": {}}

    def look_for_nsp(force: bool = False) -> None:
        """Look for .nsp files in the library, in the background (a big library takes a moment): now and
        then, and straight away when the library is refreshed."""
        if nsp["busy"] or (not force and time.time() - nsp["at"] < 600) or library.root is None:
            return
        nsp["busy"] = True

        def run() -> None:
            from codetta.core.playlistfiles import find_files
            try:
                nsp["files"] = find_files(library.root, ext=(".nsp",))
            except OSError:
                pass
            finally:
                nsp["at"], nsp["busy"] = time.time(), False
                smart_cache.clear()
        threading.Thread(target=run, name="smart-playlist-files", daemon=True).start()

    def read_nsp(rel: str):
        """A library .nsp file's rules (or why it can't be read), read again only when the file changes."""
        try:
            target = library.resolve(rel)
            st = target.stat()
        except (OSError, LibraryPathError):
            return None
        stamp = (st.st_mtime_ns, st.st_size)
        hit = nsp["read"].get(rel)
        if hit and hit[0] == stamp:
            return hit[1]
        try:
            if st.st_size > smart.MAX_BYTES:
                raise smart.SmartError("Too big to be a smart playlist.")
            got = smart.parse(target.read_bytes(), rel.rsplit("/", 1)[-1][:-4])
        except smart.SmartError as exc:
            got = exc
        except OSError:
            return None
        nsp["read"][rel] = (stamp, got)
        return got

    def own_smart() -> list[dict]:
        return [d for d in (listening.pref("smart_playlists", []) or []) if isinstance(d, dict) and d.get("key")]

    def smart_sources() -> list[dict]:
        """Every smart playlist this person has: {id, key, here, rules (or None), error, source, ...}."""
        look_for_nsp()
        out = []
        for rel in nsp["files"]:
            got = read_nsp(rel)
            if got is None:
                continue
            ok = isinstance(got, smart.Rules)
            out.append({"id": smart.smart_id("file:" + rel), "key": "", "here": rel, "source": "library", "path": rel,
                        "rules": got if ok else None, "error": "" if ok else str(got),
                        "name": got.name if ok else rel.rsplit("/", 1)[-1][:-4]})
        for d in own_smart():
            try:
                got, error = smart.parse(d.get("rules") or {}), ""
            except smart.SmartError as exc:
                got, error = None, str(exc)
            out.append({"id": smart.smart_id("own:" + str(d["key"])), "key": str(d["key"]), "here": str(d.get("file") or ""),
                        "source": "yours", "from": str(d.get("from") or "file"), "rules": got, "error": error,
                        "name": got.name if got else str(d.get("file") or "Smart playlist")})
        return out

    smart_cache: dict = {}  # who -> (signature, when, mixes, counts, catalogue, marks)

    def smart_mixes() -> tuple[list, dict]:
        """This person's smart playlists as mixes (the empty ones left out), and each one's song count."""
        try:
            cat = shared.music_catalog.get()
        except Exception:  # noqa: BLE001 - no catalogue yet
            return [], {}
        sources = [s for s in smart_sources() if s["rules"]]
        if not sources:
            return [], {}
        marks = listening.marks()
        now = time.time()
        day = mixes_mod.day_key(now, clock(mix_settings()))
        sig = (day, tuple((s["id"], repr(s["rules"].dump())) for s in sources))
        who = current_person.get() or ""
        hit = smart_cache.get(who)
        if hit and hit[0] == sig and hit[4] is cat.key and hit[5] is marks and now - hit[1] < 60:
            return list(hit[2]), hit[3]
        lists: dict = {}
        if any(s["rules"].uses_playlists() for s in sources):
            for pl in listening.playlists():
                lists[f"id:{pl.id}"] = set(pl.paths)
                lists.setdefault(f"name:{pl.name.casefold()}", set(pl.paths))
        done: dict[str, list[str]] = {}
        busy: set[str] = set()
        by_here = {s["here"].casefold(): s for s in sources if s["here"]}

        def work_out(s: dict) -> list[str]:
            if s["id"] in done:
                return done[s["id"]]
            if s["id"] in busy:  # two playlists that point at each other
                return []
            busy.add(s["id"])
            try:
                done[s["id"]] = smart.songs(s["rules"], lib, s["here"], seed=day)
            finally:
                busy.discard(s["id"])
            return done[s["id"]]

        def other(path: str, here: str) -> list[str] | None:
            """inPlaylist {"path": …}: another smart playlist, by its file's path (from this one's folder)."""
            import posixpath
            want = posixpath.normpath(posixpath.join(posixpath.dirname(here), path.replace("\\", "/"))).casefold()
            s = by_here.get(want) or next((x for x in sources if x["here"].casefold().rsplit("/", 1)[-1] == want.rsplit("/", 1)[-1]), None)
            return work_out(s) if s else None

        lib = smart.Library(cat, marks, lists, now, other)
        out, counts = [], {}
        for s in sources:
            paths = work_out(s)
            counts[s["id"]] = len(paths)
            r = s["rules"]
            note = r.comment or "A smart playlist: its rules pick the songs, and it keeps up as you listen."
            out.append(mixes_mod.Mix(s["id"], "smart", r.name, note, paths, note=note))
        smart_cache[who] = (sig, now, out, counts, cat.key, marks)
        return [m for m in out if m.paths], counts

    shared.share(rescan_smart=lambda: look_for_nsp(True))

    def smart_out() -> dict:
        _mixes, counts = smart_mixes()
        return {"playlists": [{"id": s["id"], "key": s["key"], "name": s["name"], "comment": s["rules"].comment if s["rules"] else "",
                               "source": s["source"], "path": s.get("path", ""), "from": s.get("from", ""), "file": s["here"] if s["source"] == "yours" else "",
                               "error": s["error"], "count": counts.get(s["id"], 0)} for s in smart_sources()],
                "looking": nsp["busy"]}

    @app.get("/api/smart-playlists")
    def list_smart_playlists() -> dict:
        """Your smart playlists: the library's .nsp files and your own, with how many songs each has now."""
        shared.require_library()
        return smart_out()

    @app.post("/api/smart-playlists")
    def add_smart_playlist(body: SmartIn) -> dict:
        """Add a smart playlist from an .nsp file's text (the page reads the file you pick)."""
        shared.require_library()
        stem = body.file.rsplit("/", 1)[-1].rsplit(".", 1)[0] if body.file else "Smart playlist"
        rules = smart_rules(body, stem or "Smart playlist")
        own = own_smart()
        if len(own) >= 200:
            raise HTTPException(409, "That's 200 smart playlists already: remove one first.")
        import secrets
        own.append({"key": secrets.token_hex(6), "rules": rules.dump(), "from": "file" if body.file else "editor", "file": body.file[:200]})
        listening.set_pref("smart_playlists", own)
        smart_cache.clear()
        return smart_out()

    def smart_rules(body: SmartIn, fallback: str = "Smart playlist"):
        """The rules from the editor (or a file): its name field wins over a name in the text."""
        try:
            rules = smart.parse(body.text, fallback)
        except smart.SmartError as exc:
            raise HTTPException(422, f"Those rules can't be read: {exc}") from None
        name = " ".join(body.name.split())
        return dataclasses.replace(rules, name=name) if name else rules

    def smart_count(rules) -> int:
        """How many songs these rules pick right now (the editor shows it as you type)."""
        cat = shared.music_catalog.get()
        marks = listening.marks()
        now = time.time()
        lists: dict = {}
        if rules.uses_playlists():
            for pl in listening.playlists():
                lists[f"id:{pl.id}"] = set(pl.paths)
                lists.setdefault(f"name:{pl.name.casefold()}", set(pl.paths))
        made = {m.id: m.paths for m in smart_mixes()[0]}
        here = {s["here"].casefold(): s["id"] for s in smart_sources() if s["here"]}

        def other(path: str, _here: str) -> list[str] | None:  # another smart playlist, by its file's name
            sid = here.get(path.replace("\\", "/").casefold()) or next((i for h, i in here.items() if h.rsplit("/", 1)[-1] == path.rsplit("/", 1)[-1].casefold()), None)
            return made.get(sid, []) if sid else None
        return len(smart.songs(rules, smart.Library(cat, marks, lists, now, other), "", seed=mixes_mod.day_key(now, clock(mix_settings()))))

    @app.post("/api/smart-playlists/check")
    def check_smart_playlist(body: SmartIn) -> dict:
        """Can these rules be read, and how many songs would they pick now? Nothing is saved."""
        shared.require_library()
        try:
            rules = smart_rules(body)
        except HTTPException as exc:
            return {"ok": False, "error": exc.detail, "count": 0}
        try:
            count = smart_count(rules)
        except Exception:  # noqa: BLE001 - no catalogue yet: the rules are fine, the count waits
            count = None
        return {"ok": True, "error": "", "count": count, "name": rules.name}

    @app.get("/api/smart-playlists/{sid}/text")
    def smart_playlist_text(sid: str) -> dict:
        """A smart playlist's rules as the editor shows them (its name apart), and whether it can be edited
        (your own) or only copied (an .nsp file in the library, which another server may read)."""
        shared.require_library()
        s = next((x for x in smart_sources() if x["id"] == sid), None)
        if s is None:
            raise HTTPException(404, "No such smart playlist")
        if s["rules"] is not None:
            rules = {k: v for k, v in s["rules"].dump().items() if k != "name"}
            text = json.dumps(rules, indent=2, ensure_ascii=False)
        elif s["source"] == "library":
            try:
                text = library.resolve(s["path"]).read_text("utf-8", errors="replace")[:smart.MAX_BYTES]
            except (OSError, LibraryPathError):
                text = ""
        else:
            text = json.dumps(next((d.get("rules") for d in own_smart() if str(d["key"]) == s["key"]), {}) or {}, indent=2, ensure_ascii=False)
        return {"id": s["id"], "key": s["key"], "name": s["name"], "text": text, "editable": s["source"] == "yours", "error": s["error"]}

    @app.put("/api/smart-playlists/{key}")
    def edit_smart_playlist(key: str, body: SmartIn) -> dict:
        """Change one of your own smart playlists: its rules and its name."""
        shared.require_library()
        own = own_smart()
        d = next((x for x in own if str(x["key"]) == key), None)
        if d is None:
            raise HTTPException(404, "No such smart playlist (a library .nsp file can only be copied)")
        d["rules"] = smart_rules(body, str(d.get("file") or "Smart playlist")).dump()
        listening.set_pref("smart_playlists", own)
        smart_cache.clear()
        return smart_out()

    @app.delete("/api/smart-playlists/{key}")
    def remove_smart_playlist(key: str) -> dict:
        """Remove one of your own smart playlists (the library's .nsp files are the library's: they stay)."""
        own = own_smart()
        kept = [d for d in own if str(d["key"]) != key]
        if len(kept) == len(own):
            raise HTTPException(404, "No such smart playlist")
        listening.set_pref("smart_playlists", kept)
        smart_cache.clear()
        return smart_out()

    def current_mixes(build: bool = True) -> list:
        """This person's mixes today ([] when Mixes are off). Built once a day (and again if the
        settings change); New in Your Library follows the library as music arrives."""
        cfg = mix_settings()
        smart_now = smart_mixes()[0] if build else []  # smart playlists show whether mixes are on or not
        if not cfg["on"]:
            return smart_now
        try:
            cat = shared.music_catalog.get()
        except Exception:  # noqa: BLE001 - no catalogue yet: no mixes yet
            return []
        now = time.time()
        who = current_person.get() or ""
        tz = clock(cfg)
        day = mixes_mod.day_key(now, tz)
        mine = recipes()
        length = mixes_mod.Length.read(cfg["length"])
        sig = (tz, tuple(sorted(cfg["off"])), repr(cfg["length"]), repr([r.dump() for r in mine]))
        hit = mix_cache.get(who)
        # Made while the library was still being read (after an update, or on the first day): made again once
        # it's all there, or they'd stay as short as they were until tomorrow.
        early = hit is not None and not hit[5] and cat.whole
        if hit is None or hit[0] != day or hit[1] != sig or early:
            if not build:
                return []
            songs = mix_songs(cat)
            marks = {p: mixes_mod.Mark(m.plays, m.starred, m.last_played) for p, m in listening.marks().get("s", {}).items()}
            history = [(p, at) for p, at, _c in listening.play_history(since=mixes_mod.history_since(now, tz))]
            built = mixes_mod.build(songs, marks, history, now, tz, off=set(cfg["off"]) | {"new"}, length=length, recipes=mine)
            hit = mix_cache[who] = (day, sig, None, built, None, cat.whole)
        out = list(hit[3])
        if "new" not in cfg["off"]:
            if hit[2] is not cat.key and build:  # the library changed: the newest music again
                hit = mix_cache[who] = (hit[0], hit[1], cat.key, hit[3], mixes_mod.new_mix(mix_songs(cat), length), hit[5])
            at = 0 if not out else next((i for i, m in enumerate(out) if m.family not in ("custom", "time", "onrepeat", "rediscover", "essentials")), len(out))
            out[at:at] = hit[4] or []
        from codetta.core.subsonic import make_id
        cat_songs = cat.songs
        # Without a song deleted since this morning. Copies: one that's only on its way to another folder comes back.
        out = [dataclasses.replace(m, paths=[p for p in m.paths if make_id("s", p) in cat_songs]) for m in out]
        return [m for m in out if m.paths] + smart_now

    cover_store = mixcovers.CoverStore(settings.config_dir / "mix-covers")

    def mix_art(m, cat) -> list[tuple[str, str]]:
        """(path, cover hash) of the first few albums in a mix with a cover: its cover's mosaic."""
        from codetta.core.subsonic import make_id

        out, seen = [], set()
        for p in m.paths:
            song = cat.songs.get(make_id("s", p))
            if song and song.album_id not in seen and song.track.get("art"):
                seen.add(song.album_id)
                out.append((p, str(song.track["art"].get("hash") or "")))
                if len(out) == mixcovers.TILES:
                    break
        return out

    def mix_cover_key(m, cat, lang: str = "en") -> str:
        text = mixcovers.lines(m.id, m.name, m.subject, lang)
        return mixcovers.cover_key(m.id, m.family, m.subject, text, [h for _p, h in mix_art(m, cat)])

    def mix_cover(m, cat, size: int | None, lang: str = "en") -> bytes:
        """A mix's cover (core/mixcovers.py), drawn once and kept until the mix looks different."""
        text = mixcovers.lines(m.id, m.name, m.subject, lang)
        art = mix_art(m, cat)
        key = mixcovers.cover_key(m.id, m.family, m.subject, text, [h for _p, h in art])

        def draw() -> bytes:
            images = []
            for p, _h in art:
                try:
                    found = shared.engine.read_artwork(library.resolve(p))
                except Exception:  # noqa: BLE001 - a file that went away: one cover fewer
                    continue
                if found is not None:
                    images.append(found.data)
                else:  # a cover.jpg in the folder instead
                    data, _ = shared.folder_cover(p)
                    if data is not None:
                        images.append(data)
            return mixcovers.render(m.id, m.family, m.subject, text, images)

        return cover_store.get(key, size, draw)

    def mix_summary(m, cat) -> dict:
        out = {"id": m.id, "family": m.family, "name": m.name, "subject": m.subject, "description": m.description,
               "note": m.note or m.description, "updated": mixes_mod.UPDATED.get(m.updated, ""), "count": len(m.paths),
               "cover": mix_cover_key(m, cat)}
        if m.family == "custom":  # what it's made of, so the page can say it in the listener's language
            out["recipe"] = next((r.dump() for r in recipes() if f"custom-{r.slot}" == m.id), None)
        return out

    def mixes_for_page() -> list[dict]:
        try:
            cat = shared.music_catalog.get()
        except Exception:  # noqa: BLE001
            return []
        return [mix_summary(m, cat) for m in current_mixes()]

    def make_mix_room() -> bool:
        """Whether Home offers Make a mix: mixes are on, theirs aren't switched off, and a slot is free."""
        cfg = mix_settings()
        return cfg["on"] and "custom" not in cfg["off"] and len(recipes()) < mixes_mod.CUSTOM_SLOTS

    wrapped_teaser = shared.later("wrapped_teaser")  # routes/stats.py: Codetta Wrapped, while it's open

    def mix_by_id(mix_id: str):
        return next((m for m in current_mixes() if m.id == mix_id), None)

    shared.share(mixes=current_mixes, mix_by_id=mix_by_id, mix_settings=mix_settings, mix_cover=mix_cover, mix_cover_key=mix_cover_key)

    @app.get("/api/mixes/{mix_id}/cover")
    def get_mix_cover(mix_id: str, size: int = Query(600, ge=16, le=2000), lang: str = Query("en", max_length=10),
                      v: str = Query("", max_length=40)) -> Response:
        """A mix's cover. ``v`` is the cover's key from the overview: it changes when the cover does, so
        the browser can keep each one."""
        m = mix_by_id(mix_id) if len(mix_id) <= 40 else None
        if m is None:
            raise HTTPException(404, "No such mix today")
        data = mix_cover(m, shared.music_catalog.get(), size, lang if lang.isalpha() else "en")
        return Response(data, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=604800, immutable" if v else "private, no-cache"})

    # ---- Search as you type (core/suggest.py): the library only, never a service online -----------------

    suggest_cache: dict = {"cat": None, "s": None, "building": None}
    suggest_lock = threading.Lock()

    def suggester():
        """Built once per catalogue. After the library changes, the new one is built in the background
        (a few seconds on a very big library) while the previous one keeps answering."""
        from codetta.core.artists import top_folders
        from codetta.core.suggest import Suggester
        cat = shared.music_catalog.get()
        with suggest_lock:
            if suggest_cache["cat"] is cat.key or suggest_cache["building"] is cat.key:
                return suggest_cache["s"] or Suggester(cat, top_folders(settings.music_dir))
            if suggest_cache["s"] is not None:
                suggest_cache["building"] = cat.key

                def build() -> None:
                    built = Suggester(cat, top_folders(settings.music_dir))
                    with suggest_lock:
                        suggest_cache.update(s=built, cat=cat.key, building=None)
                threading.Thread(target=build, name="search-suggest", daemon=True).start()
                return suggest_cache["s"]
        built = Suggester(cat, top_folders(settings.music_dir))  # the first time: nothing to answer with yet
        with suggest_lock:
            suggest_cache.update(s=built, cat=cat.key)
        return built

    @app.get("/api/search/suggest")
    def search_suggest(q: str = Query(..., max_length=200)) -> dict:
        """What the search box shows while you type: the best artist, album, song or genre match (``top``),
        a few of each, and your playlists and today's mixes whose names match. Ranked by how well the name
        fits, with a nudge for what this person plays most."""
        from codetta.core.suggest import match, norm
        shared.require_library()
        try:
            s = suggester()
        except Exception:  # noqa: BLE001 - no catalogue yet (still reading the library)
            return {"top": None, "artists": [], "albums": [], "songs": [], "genres": [], "playlists": [], "mixes": []}
        plays = {p: m.plays for p, m in listening.marks().get("s", {}).items()}
        out = s.suggest(q, plays)
        cat = shared.music_catalog.get()
        from codetta.core.subsonic import make_id
        for song in [*out["songs"], *([out["top"]] if out["top"] and out["top"]["kind"] == "song" else [])]:
            found = cat.songs.get(make_id("s", song["path"]))  # what the page needs to play it
            song["track"] = found.track if found else None
        nq = norm(q)
        lists = [(match(nq, norm(pl.name)), pl) for pl in listening.playlists()]
        out["playlists"] = [{"id": pl.id, "name": pl.name, "count": len(pl.paths)}
                            for m, pl in sorted(lists, key=lambda x: -x[0]) if m >= 0.45][:3]
        mixes = [(max(match(nq, norm(m.name)), match(nq, norm(m.subject))), m) for m in current_mixes(build=False)]
        out["mixes"] = [{"id": m.id, "name": m.name, "subject": m.subject, "cover": mix_cover_key(m, cat)}
                        for sc, m in sorted(mixes, key=lambda x: -x[0]) if sc >= 0.45][:3]
        return out

    @app.get("/api/mixes/settings")
    def get_mix_settings() -> dict:
        return {**mix_settings(), "families": list(mixes_mod.FAMILIES)}

    @app.put("/api/mixes/settings")
    def put_mix_settings(body: MixesIn) -> dict:
        d = {**(listening.pref("mixes", {}) or {})}
        if body.on is not None:
            d["on"] = body.on
        if body.apps is not None:
            d["apps"] = body.apps
        if body.off is not None:
            d["off"] = [f for f in dict.fromkeys(body.off) if f in mixes_mod.FAMILIES]
            d["seen"] = list(mixes_mod.FAMILIES)  # every mix there is now was on the list they chose from
        if body.tz is not None:
            d["tz"] = body.tz
        if body.zone is not None:
            d["zone"] = body.zone if body.zone and str(mixes_mod.zone(body.zone)) == body.zone else ""
        if body.length is not None:
            ln = body.length
            d["length"] = {"minutes": ln.minutes} if ln.minutes else {"songs": ln.songs or mixes_mod.SIZE}
        listening.set_pref("mixes", d)
        return {**mix_settings(), "families": list(mixes_mod.FAMILIES)}

    # ---- Make a mix: up to three of each person's own -------------------------------------------------

    def recipe_of(body: CustomMixIn, slot: int):
        r = mixes_mod.Recipe.read({**body.model_dump(), "slot": slot})
        r.artist_names = r.artist_names[:len(r.artists)]
        return r

    @app.get("/api/mixes/custom")
    def get_custom_mixes() -> dict:
        return {"recipes": [r.dump() for r in recipes()], "slots": mixes_mod.CUSTOM_SLOTS}

    @app.get("/api/mixes/options")
    def mix_options(q: str = Query("", max_length=200)) -> dict:
        """What Make a mix can choose from in this library: decades, genres (one per spelling), how many
        songs have a tempo, and artists matching ``q``."""
        from codetta.core.genres import genre_key
        from codetta.core.subsonic import sfold
        shared.require_library()
        cat = shared.music_catalog.get()
        songs = mix_songs(cat)
        if q.strip():
            want = sfold(q)
            counts: Counter = Counter()
            for s in songs:
                counts.update(s.artist_keys or (s.artist_key,))
            hits = [(a.name, a.id) for a in cat.artists.values() if want in sfold(a.name) and counts.get(a.id)]
            hits.sort(key=lambda x: (not sfold(x[0]).startswith(want), -counts[x[1]], sfold(x[0])))
            return {"artists": [{"id": i, "name": n, "count": counts[i]} for n, i in hits[:12]]}
        decades = Counter(s.year // 10 * 10 for s in songs if s.year)
        spelled: dict[str, Counter] = {}
        for s in songs:
            for g in dict.fromkeys(s.genres):
                if (k := genre_key(g)):
                    spelled.setdefault(k, Counter())[g] += 1
        genres = sorted(({"name": c.most_common(1)[0][0], "count": sum(c.values())} for c in spelled.values()),
                        key=lambda g: (-g["count"], sfold(g["name"])))
        own = shared.library.own_folders()
        lib_counts = Counter(s.path.split("/", 1)[0] for s in songs if "/" in s.path) if own else Counter()
        libraries = [{"name": f["name"], "writable": bool(f["writable"]), "count": lib_counts[f["name"]]} for f in own]
        return {"total": len(songs), "decades": [[d, n] for d, n in sorted(decades.items())], "genres": genres[:500],
                "libraries": libraries, "bpm": sum(1 for s in songs if s.bpm), "slots": mixes_mod.CUSTOM_SLOTS}

    @app.post("/api/mixes/preview")
    def preview_custom_mix(body: CustomMixIn) -> dict:
        """The mix these choices make today, before it's saved: how many songs match, and the first 100."""
        shared.require_library()
        from codetta.core.subsonic import make_id
        cat = shared.music_catalog.get()
        songs = mix_songs(cat)
        marks = {p: mixes_mod.Mark(m.plays, m.starred, m.last_played) for p, m in listening.marks().get("s", {}).items()}
        recipe = recipe_of(body, body.slot or 1)
        m = mixes_mod.custom_mix(recipe, songs, marks, time.time(), clock(mix_settings()))
        secs = {s.path: s.secs for s in songs}
        tracks = [song_out(cat.songs[make_id("s", p)]) for p in m.paths[:100] if make_id("s", p) in cat.songs]
        return {"matches": len(mixes_mod.matches(recipe, songs)), "count": len(m.paths), "secs": round(sum(secs.get(p, 0) for p in m.paths)),
                "name": m.name, "tracks": tracks, "plays": {p: marks[p].plays for p in m.paths[:100] if p in marks},
                "starred": [p for p in m.paths[:100] if p in marks and marks[p].starred]}

    @app.put("/api/mixes/custom/{slot}")
    def put_custom_mix(slot: int, body: CustomMixIn) -> dict:
        if not 1 <= slot <= mixes_mod.CUSTOM_SLOTS:
            raise HTTPException(404, f"There are {mixes_mod.CUSTOM_SLOTS} places for mixes of your own")
        kept = [r for r in recipes() if r.slot != slot] + [recipe_of(body, slot)]
        listening.set_pref("custom_mixes", [r.dump() for r in sorted(kept, key=lambda r: r.slot)])
        return get_custom_mixes()

    @app.put("/api/mixes/custom/{slot}/on")
    def switch_custom_mix(slot: int, on: bool = Query(...)) -> dict:
        """Settings → Mixes: one of your own on or off, kept either way."""
        kept = recipes()
        for r in kept:
            if r.slot == slot:
                r.on = on
        listening.set_pref("custom_mixes", [r.dump() for r in kept])
        return get_custom_mixes()

    @app.delete("/api/mixes/custom/{slot}")
    def delete_custom_mix(slot: int) -> dict:
        listening.set_pref("custom_mixes", [r.dump() for r in recipes() if r.slot != slot])
        return get_custom_mixes()

    @app.get("/api/yours")
    def yours(request: Request, response: Response,
              view: str = Query("", max_length=20), id: int = Query(0, ge=0),
              genre: str = Query("", max_length=300), album: str = Query("", max_length=2000),
              era: str = Query("", max_length=20),
              label: str = Query("", max_length=300), credit: str = Query("", max_length=300),
              role: str = Query("", max_length=30),
              sort: Literal["artist", "title", "added", "released", "played"] = "artist", turned: bool = False):
        """Your music: the overview (counts and playlists), or one list as tracks: "starred",
        "most" (played), "recent" (played), "playlist" (``id``), "genres", one "genre" (``genre``),
        "labels", one "label" (``label``), one "credit" (``credit``, optional ``role``),
        one "era" (``era``, a decade like "1990s" or a year like "2023"), or one "album" (``album``, its ID):
        its songs in order, with audio quality badges.
        "albums" and "songs" come sorted by ``sort`` (``turned``: the other way round)."""
        shared.require_library()
        if view == "albums":
            if sort != "played":
                etag = f'W/"albums-{shared.lib_index.version}-{sort}-{int(turned)}"'
                if request.headers.get("if-none-match") == etag:
                    return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-cache"})
                response.headers["ETag"] = etag
                response.headers["Cache-Control"] = "no-cache"
            lib = library_now()
            play_counts = {p: m.plays for p, m in listening.marks().get("s", {}).items() if m.plays} if sort == "played" else {}
            return {"name": "Albums", "albums": sort_albums(lib["albums"], sort, turned, shared.music_catalog.get(), play_counts) if lib["albums"] else [], "tracks": []}
        songs = listening.marks().get("s", {})

        def counts() -> dict[str, int]:
            return {p: m.plays for p, m in songs.items() if m.plays}

        def genres_with_plays(lib: dict, covers: int = 4) -> list[dict]:
            """Every genre with how often its songs were played (for sorting by Most played)."""
            return [{**g, "covers": g["covers"][:covers],
                     "plays": sum(songs[s.path].plays for s in lib["genre_songs"][g["key"]] if s.path in songs)}
                    for g in lib["genres"]]

        if view == "album":
            return album_page(album, songs)
        if view == "mix":
            m = mix_by_id(album)
            if m is None:
                raise HTTPException(404, "That mix isn't there today")
            cat = shared.music_catalog.get()
            from codetta.core.subsonic import make_id
            have = [i for p in m.paths if (i := make_id("s", p)) in cat.songs]
            # A smart playlist can hold tens of thousands: the page gets the first SONGS_MAX (music apps get them all).
            tracks = [song_out(cat.songs[i]) for i in have[:SONGS_MAX]]
            return {**mix_summary(m, cat), "tracks": tracks,
                    "total": len(have), "plays": {t["path"]: songs[t["path"]].plays for t in tracks if t["path"] in songs},
                    "starred": [t["path"] for t in tracks if t["path"] in songs and songs[t["path"]].starred]}
        if view in ("", "songs", "genres", "genre", "era", "labels", "label", "credit"):
            lib = library_now()
            if view == "":
                # Recently added: when files arrived (a tag edit doesn't count). Recently updated: last changed.
                played_songs, played_albums = recently_played(songs)
                return {**summary(), "albums": len(lib["albums"]), "songs": len(lib["songs"]),
                        "played_songs": played_songs, "played_albums": played_albums,
                        "recent_albums": lib["recent_albums"],
                        "recent_songs": lib["recent_songs"],
                        "updated_albums": lib["updated_albums"],
                        "updated_songs": lib["updated_songs"],
                        # every genre (one cover each), so the page can sort them any way and show the first few
                        "genres": len(lib["genres"]), "top_genres": genres_with_plays(lib, covers=1),
                        "labels": len(lib["labels"]),
                        "top_labels": [{**x, "covers": x["covers"][:1]} for x in lib["labels"][:24]],
                        "mixes": mixes_for_page(), "make_mix": make_mix_room(),
                        "wrapped": wrapped_teaser()}
            if view == "genres":
                return {"name": "Genres", "genres": genres_with_plays(lib), "tracks": []}
            if view == "era":
                raw = era.strip().lower()
                if len(raw) == 5 and raw.endswith("s") and raw[:4].isdigit() and int(raw[:4]) % 10 == 0:
                    lo, hi, label = int(raw[:4]), int(raw[:4]) + 9, f"{int(raw[:4])}s"
                elif len(raw) == 4 and raw.isdigit() and 1900 <= int(raw) <= 2099:
                    lo = hi = int(raw)
                    label = str(lo)
                else:
                    raise HTTPException(404, "No music from that era")
                cat = shared.music_catalog.get()
                from codetta.web.routes.stats import _song_year
                era_albums = [a for a in lib["albums"] if a.get("year") and lo <= a["year"] <= hi]
                found = [s for s in lib["songs"]
                         if (yr := _song_year(s, cat.albums.get(s.album_id))) and lo <= yr <= hi]
                if not era_albums and not found:
                    raise HTTPException(404, "No music from that era")
                shown = found[:SONGS_MAX]
                return {"name": label, "era": label, "albums": era_albums,
                        "tracks": [song_out(s) for s in shown], "total": len(found),
                        "plays": {s.path: songs[s.path].plays for s in shown if s.path in songs},
                        "starred": [s.path for s in shown if s.path in songs and songs[s.path].starred]}
            if view == "genre":
                from codetta.core.genres import genre_key
                key = genre_key(genre)
                match = next((g for g in lib["genres"] if g["key"] == key), None)
                if match is None:
                    raise HTTPException(404, "No songs have that genre any more")
                found = lib["genre_songs"][key]
                shown = found[:SONGS_MAX]
                return {"name": match["name"], "spellings": match["spellings"],
                        "albums": lib["genre_albums"][key], "tracks": [song_out(s) for s in shown],
                        "total": len(found), "plays": {s.path: songs[s.path].plays for s in shown if s.path in songs},
                        "starred": [s.path for s in shown if s.path in songs and songs[s.path].starred]}
            if view == "labels":
                return {"name": "Labels", "labels": lib["labels"], "tracks": []}
            if view == "label":
                from codetta.core.subsonic import sfold
                key = sfold(label)
                match = next((x for x in lib["labels"] if x["key"] == key), None)
                if match is None:
                    raise HTTPException(404, "No music from that label any more")
                found = lib["label_songs"][key]
                shown = found[:SONGS_MAX]
                return {"name": match["name"], "label": match["name"],
                        "albums": lib["label_albums"][key], "tracks": [song_out(s) for s in shown],
                        "total": len(found), "plays": {s.path: songs[s.path].plays for s in shown if s.path in songs},
                        "starred": [s.path for s in shown if s.path in songs and songs[s.path].starred]}
            if view == "credit":
                clean_role = role.strip().lower()
                if clean_role and clean_role not in CREDIT_ROLE_LABELS:
                    raise HTTPException(422, "Unknown credit role")
                found = _credit_lookup(lib, credit, clean_role)
                if found is None:
                    raise HTTPException(404, "No songs with that credit")
                shown = found["songs"][:SONGS_MAX]
                return {"name": found["name"], "credit": found["name"], "role": found["role"], "roles": found["roles"],
                        "albums": found["albums"], "tracks": [song_out(s) for s in shown],
                        "total": len(found["songs"]), "plays": {s.path: songs[s.path].plays for s in shown if s.path in songs},
                        "starred": [s.path for s in shown if s.path in songs and songs[s.path].starred]}
            shown = sort_songs(lib["songs"], sort, turned, shared.music_catalog.get(), counts())[:SONGS_MAX] if lib["songs"] else []
            return {"name": "Songs", "tracks": [song_out(s) for s in shown], "total": len(lib["songs"]),
                    "plays": {s.path: songs[s.path].plays for s in shown if s.path in songs},
                    "starred": [s.path for s in shown if s.path in songs and songs[s.path].starred]}
        extra = {}
        if view == "starred":
            paths = [p for p, m in sorted(songs.items(), key=lambda kv: -(kv[1].starred or 0)) if m.starred]
            name = "Favourites"
            extra = {"albums": favourite_albums(), "artists": favourite_artists()}
        elif view == "most":
            paths = [p for p, m in sorted(songs.items(), key=lambda kv: (-kv[1].plays, -(kv[1].last_played or 0))) if m.plays][:LIST_SIZE]
            name = "Most played"
        elif view == "recent":
            paths = [p for p, m in sorted(songs.items(), key=lambda kv: -(kv[1].last_played or 0)) if m.last_played][:LIST_SIZE]
            name = "Recently played"
        elif view == "playlist":
            pl = listening.playlist(id)
            if pl is None:
                raise HTTPException(404, "That playlist is gone")
            paths, name = pl.paths, pl.name
            extra = {"cover": playlist_cover_key(pl), "own_cover": pl.id in listening.playlist_cover_keys()}
        else:
            raise HTTPException(404, "Nothing here")
        paths = existing(paths)
        plays = {p: songs[p].plays for p in paths if p in songs}
        starred = [p for p in paths if p in songs and songs[p].starred]
        return {"name": name, "tracks": [t.model_dump() for t in shared.tracks_out(paths)], "plays": plays, "starred": starred, **extra}

    @app.get("/api/yours/album-of")
    def album_of_folder(path: str = Query("", max_length=MAX_PATH_CHARS, description="A folder, relative to the music folder")) -> dict:
        """The album page in Your music for a folder in the Library: the album most of the folder's
        songs are on (``id`` is null for a folder that isn't a tagged album)."""
        shared.require_library()
        here = path.strip("/")
        direct = albums_by_folder().get(here)
        if direct and len(direct) == 1:
            return {"id": direct[0]}
        lib = library_now()
        known = {a["id"] for a in lib["albums"]}
        counts = Counter(s.album_id for s in lib["songs"] if s.path.rsplit("/", 1)[0] == here and s.album_id in known)
        if not counts:  # an album in disc folders: its songs are one level down
            counts = Counter(s.album_id for s in lib["songs"] if s.path.startswith(here + "/") and s.album_id in known) if here else Counter()
        if counts:
            return {"id": counts.most_common(1)[0][0]}
        # Not in Home: say which tags keep it out, so the Library page can tell you what to add.
        missing: list[str] = []
        if here:
            try:
                cat = shared.music_catalog.get()
            except Exception:  # noqa: BLE001 - no catalogue yet
                cat = None
            mine = [s for s in (cat.songs.values() if cat else ()) if s.path.rsplit("/", 1)[0] == here]
            for key in ("title", "artist"):
                if any(not "".join((s.track.get("tags") or {}).get(key) or []).strip() for s in mine):
                    missing.append(key)
        return {"id": None, **({"missing": missing} if missing else {})}

    @app.get("/api/yours/starred")
    def starred_paths(paths: list[str] = Query(default=[], max_length=2000)) -> dict:
        """Which of these songs are favourites (for the heart on a folder's rows)."""
        songs = listening.marks().get("s", {})
        return {"starred": [p for p in paths if p in songs and songs[p].starred]}

    @app.post("/api/yours/star")
    def star(body: StarIn) -> dict:
        """Add songs to (or take them out of) your favourites: the same stars music apps show."""
        listening.star("s", checked(body.paths), body.on)
        return summary()

    @app.post("/api/yours/favourite")
    def favourite(body: FavouriteIn) -> dict:
        """Favourite an artist (by name) or an album (by its folder), or stop: the same stars music apps
        show for artists and albums."""
        from codetta.core.subsonic import artist_id

        if body.kind == "artist":
            name = body.name.strip()
            if not name:
                raise HTTPException(422, "Which artist?")
            listening.star("r", [artist_id(name)], body.on)
        else:
            ids = albums_by_folder().get(body.folder)
            if not ids:
                raise HTTPException(404, "This folder isn't an album Codetta knows yet: its songs need an album title and an album artist")
            listening.star("a", ids, body.on)
        return {"on": body.on, **summary()}

    @app.post("/api/yours/hearts")
    def hearts(body: HeartsIn) -> dict:
        """Which of these artists and songs are favourites, and for each folder that's an album, whether it is."""
        from codetta.core.subsonic import artist_id

        marks = listening.marks()
        artists, albums, songs = marks.get("r", {}), marks.get("a", {}), marks.get("s", {})
        on = lambda m: bool(m and m.starred)  # noqa: E731
        by_folder = albums_by_folder() if body.folders else {}
        return {"artists": [n for n in body.artists if n.strip() and on(artists.get(artist_id(n.strip())))],
                "albums": {f: any(on(albums.get(i)) for i in by_folder[f]) for f in body.folders if f in by_folder},
                "songs": [p for p in body.songs if on(songs.get(p))]}

    apply_per_file = shared.later("apply_per_file")  # routes/activity.py

    @app.post("/api/genres/rename")
    def rename_genre(body: GenreRenameIn) -> dict:
        """Rename a genre on every song in the library that has it, or merge it into a genre that
        already exists. Only that genre changes in each song's tag. ``dry_run`` (the default) counts
        the songs; otherwise it writes, as one undoable Activity entry."""
        from codetta.core.genres import check_name, genre_key, rename_in
        from codetta.core.subsonic import _split

        shared.require_library()
        try:
            new = check_name(body.new_name)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        old = body.name.strip()
        if not shared.lib_index.status().ready:
            raise HTTPException(409, "Codetta is still reading your library. Try again in a moment.")
        same = genre_key(old) == genre_key(new)  # the same genre, one spelling for all of it
        new_key = genre_key(new)
        plan, examples, others = {}, [], 0
        for path, track in shared.lib_index.iter_tracks(include_folder_art=False):
            values = (track.get("tags") or {}).get("genre") or []
            values = values if isinstance(values, list) else [values]
            renamed = rename_in(values, old, new)
            if renamed is not None and renamed != values:
                plan[path] = {"genre": renamed or None}
                if len(examples) < 5:
                    examples.append({"path": path, "old": "; ".join(values), "new": "; ".join(renamed)})
            if not same and new_key in {genre_key(g) for g in _split(values)}:
                others += 1
        if not plan and not same:
            raise HTTPException(404, "No songs have that genre any more.")
        out = {"name": new, "songs": len(plan), "merging": others, "examples": examples}
        if body.dry_run or not plan:
            return out
        # The index counted; the files themselves decide (one may have changed outside Codetta since).
        from codetta.core.engine import MetadataError
        from codetta.core.library import LibraryPathError as _PathError
        for path in list(plan):
            try:
                values = shared.engine.load_metadata(library.resolve(path)).tags.get("genre") or []
            except (MetadataError, _PathError, OSError):
                continue  # apply_per_file reports it
            renamed = rename_in(values, old, new)
            if renamed is None or renamed == values:
                del plan[path]
            else:
                plan[path] = {"genre": renamed or None}
        if not plan:
            return {**out, "songs": 0, "changed": 0, "failed": 0, "errors": []}
        what = (f"Genre “{new}” spelled one way" if same and old == new
                else f"Merged genre “{old}” into “{new}”" if others else f"Renamed genre “{old}” to “{new}”")
        done, failed = apply_per_file(plan, f"{what}: {len(plan)} song{'s' if len(plan) != 1 else ''}")
        return {**out, "changed": len(done), "failed": len(failed), "errors": failed[:20]}

    @app.post("/api/playlists")
    def new_playlist(body: PlaylistIn) -> dict:
        pid = listening.create_playlist(body.name.strip() or "New playlist", checked(body.paths))
        return {"id": pid, **summary()}

    @app.put("/api/playlists/{pid}")
    def change_playlist(pid: int, body: PlaylistChangeIn) -> dict:
        """Rename, add songs to the end, or take songs out (every copy of them)."""
        pl = listening.playlist(pid)
        if pl is None:
            raise HTTPException(404, "That playlist is gone")
        if body.order is not None:
            shown = existing(pl.paths)  # the page never sees songs whose file is gone: they keep their place at the end
            if Counter(body.order) != Counter(shown):
                raise HTTPException(409, "This playlist changed somewhere else (a music app?). Here it is as it is now: try again.")
            missing = Counter(pl.paths) - Counter(shown)
            listening.replace_playlist(pid, body.order + list(missing.elements()), name=body.name)
            return summary()
        listening.update_playlist(pid, name=body.name, add=checked(body.add), remove_paths=body.remove)
        return summary()

    @app.get("/api/playlists/{pid}/cover")
    def get_playlist_cover(pid: int, size: int = Query(600, ge=16, le=2000), v: str = Query("", max_length=40)) -> Response:
        """A playlist's cover. ``v`` is its key from the overview: another when it changes, so the browser
        can keep each one."""
        pl = listening.playlist(pid)
        data = playlist_cover(pl, size) if pl else None
        if data is None:
            raise HTTPException(404, "That playlist has no cover")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=604800, immutable" if v else "private, no-cache"})

    @app.put("/api/playlists/{pid}/cover")
    async def put_playlist_cover(pid: int, request: Request, path: str = Query("", max_length=MAX_PATH_CHARS)) -> dict:
        """A cover of your own: the body is a picture (the page crops and shrinks it first), or ``path``
        names a song whose cover to use."""
        data = await request.body()  # its size is capped by GuardMiddleware

        def save() -> dict:
            if listening.playlist(pid) is None:
                raise HTTPException(404, "That playlist is gone")
            picture = art_bytes(checked([path])[0]) if path else data
            if not picture:
                raise HTTPException(422, "That song has no cover." if path else "Send a picture.")
            try:
                listening.set_playlist_cover(pid, playlistcovers.own(picture))
            except playlistcovers.CoverError as exc:
                raise HTTPException(422, str(exc)) from exc
            return summary()
        return await run_in_threadpool(save)

    @app.delete("/api/playlists/{pid}/cover")
    def delete_playlist_cover(pid: int) -> dict:
        """Without the picture you chose: the one beside its file, or its first song's."""
        if not listening.set_playlist_cover(pid, None):
            raise HTTPException(404, "That playlist is gone")
        return summary()

    @app.delete("/api/playlists/{pid}")
    def delete_playlist(pid: int) -> dict:
        if not listening.delete_playlist(pid):
            raise HTTPException(404, "That playlist is gone")
        return summary()
