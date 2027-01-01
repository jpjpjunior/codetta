"""Codetta's web app: a JSON API plus the single-page UI.

Run locally:
    CODETTA_MUSIC_DIR=~/Music uvicorn codetta.web.app:app --reload --port 8111

Settings (environment variables):
    CODETTA_MUSIC_DIR   the music library to edit (default: /music)
    CODETTA_CONFIG_DIR  where presets, the activity log and the account are
                     stored (default: ./config)
    CODETTA_USERNAME    optional: set the account here instead of the setup screen
    CODETTA_PASSWORD      (both must be set; the password can't then be changed in the UI)
    CODETTA_AUTH        "off" disables sign-in entirely, e.g. behind a reverse proxy
                     that already handles it (default: on)

  Codetta is fully offline unless you opt in. Online features ("connections")
  are off until turned on in the app (first-run card or Settings → Connections)
  or here. Setting one of these locks its switch in the app:
    CODETTA_OFFLINE       "on" blocks every connection, whatever else is set
    CODETTA_MUSICBRAINZ   "on"/"off": Match on MusicBrainz + Cover Art Archive
    CODETTA_MUSICBRAINZ_URL  a self-hosted MusicBrainz mirror, e.g. http://mb:5000
                          (no rate limit; http is allowed for this one)
    CODETTA_ACOUSTID      "on"/"off": Identify by sound (AcoustID; needs MusicBrainz too)
    CODETTA_ACOUSTID_KEY  your own AcoustID application key instead of Codetta's
    CODETTA_ACOUSTID_USER_KEY  your AcoustID account's key (instead of connecting in Settings)
    CODETTA_FPCALC        path to Chromaprint's fpcalc (default: found on PATH)
    CODETTA_INBOX_DIR     a downloads folder outside the music folder (e.g. slskd's) for
                          the import inbox; /inbox in the Docker image (mount it there)
    CODETTA_LYRICS_LOOKUP "on"/"off": Find lyrics (asks lrclib.net, only when pressed)
    CODETTA_UPDATE_CHECK  "on"/"off": twice-daily check for new releases on GitHub
    CODETTA_UPDATE_REPO   where to look for releases (default: gavndev/codetta)

    CODETTA_ALLOW_PUBLIC_SETUP  "on" lets the first-run setup screen be used from a
                          public (internet) address; by default only home networks,
                          Tailscale and this machine can create the account
    CODETTA_ALLOWED_HOSTS optional comma-separated host names Codetta answers to
                          (e.g. "music-server,192.168.1.50"); blocks DNS rebinding
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import os
import re
import secrets
import threading
import time
import urllib.parse
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from codetta.core import backup as backup_mod, changelog, configversion
from codetta.core.acoustid import (
    DEFAULT_KEY as ACOUSTID_KEY,
)
from codetta.core.acoustid import (
    LOOKUP_URL as ACOUSTID_URL,
)
from codetta.core.acoustid import (
    AcoustID,
    AcoustIDAccount,
    Fingerprinter,
    find_fpcalc,
)
from codetta.core.activity import ActivityLog
from codetta.core.added import AddedDates
from codetta.core.artwork import MAX_ART_BYTES
from codetta.core.auth import (
    DAMAGED,
    SESSION_DAYS,
    AccountStore,
    AuthError,
    BusyError,
    LoginRateLimiter,
    SessionStore,
    needs_rehash,
)
from codetta.core.avatar import AvatarError, AvatarStore
from codetta.core.oidc import Oidc, OidcError, in_group
from codetta.core.people import People, current_person
from codetta.core.connections import ConnectionStore
from codetta.core.covers import CoverCache
from codetta.core.describe import describe_file, describe_many
from codetta.core.prefs import PrefStore
from codetta.core.editions import EditionStore
from codetta.core.engine import MetadataEngine, MetadataError, TrackMetadata
from codetta.core.index import LibraryIndex
from codetta.core.library import Library, LibraryPathError, count_contents, is_special, music_only
from codetta.core.musicbrainz import MAX_MB_BYTES, MB_BASE, MB_TIMEOUT, MusicBrainz
from codetta.core.notifications import Notifications
from codetta.core.organize import prune_replaced
from codetta.core.presets import (
    FileResult,
    PresetError,
    PresetNotFoundError,
    PresetStore,
)
from codetta.core.providers import LRCLib, http_get, http_get_json, http_post_json, http_send_json
from codetta.core.transcode import Transcoder
from codetta.core.lidarr import Lidarr, LidarrStore
from codetta.core.lidarr import http_request as lidarr_http_request
from codetta.core.discogs import DiscogsToken
from codetta.core.classical import ClassicalEnricher
from codetta.core.listening import moves_in
from codetta.core.loudness import Meter, find_ffmpeg
from codetta.core.mediaserver import MediaServer, ServerStore
from codetta.core.mediaserver import http_request as server_http_request
from codetta.core.push import Push, PushStore
from codetta.core.slskd import Soulseek, SoulseekStore
from codetta.core.slskd import http_request as slskd_http_request
from codetta.core.undo import ArtStore, art_hashes, sha256
from codetta.core.updates import Fetcher, UpdateChecker, fetch_latest_release
from codetta.web.common import (
    PrefsIn,
    ACTIVITY_VALUE_CHARS,
    SESSION_COOKIE,
    STATIC_DIR,
    VERSION,
    ApplyResultOut,
    ArtInfo,
    LISTENER_ROUTES,
    MANAGER_ROUTES,
    Credentials,
    FolderOut,
    PasswordChange,
    Settings,
    TrackOut,
    _is_public_address,
    _to_track_out,
    log,
)
from codetta.web.routes import (
    Shared,
    activity,
    care,
    explore,
    files,
    health,
    inbox,
    library,
    lidarr as lidarr_routes,
    motion as motion_routes,
    popular as popular_routes,
    navidrome as navidrome_routes,
    favsync as favsync_routes,
    backup as backup_routes,
    mediaserver as mediaserver_routes,
    push as push_routes,
    replaygain as replaygain_routes,
    acoustid as acoustid_routes,
    discogs as discogs_routes,
    autoplay as autoplay_routes,
    artists as artists_routes,
    listening as listening_routes,
    people as people_routes,
    playlists as playlists_routes,
    cue as cue_routes,
    subsonic as subsonic_routes,
    musicbrainz,
    onboarding,
    organize,
    presets,
    soulseek,
    stats as stats_routes,
    dashboard as dashboard_routes,
    status,
    support,
    tags,
    tools,
)
from codetta.web.security import GuardMiddleware, SelectiveGZip

# The order matters a little: an area can use what earlier areas share right away,
# and reaches later ones through shared.later(...).
ROUTES = (status, popular_routes, push_routes, library, musicbrainz, tags, organize, onboarding, inbox, care, soulseek, lidarr_routes, mediaserver_routes, replaygain_routes, discogs_routes, acoustid_routes, autoplay_routes, artists_routes, listening_routes, people_routes, playlists_routes, subsonic_routes, stats_routes, explore, health, dashboard_routes, tools,
          files, cue_routes, support, activity, presets, motion_routes, navidrome_routes, favsync_routes, backup_routes)
# Also importable from here, as before the split.
__all__ = ["ACTIVITY_VALUE_CHARS", "VERSION", "Settings", "_is_public_address", "_to_track_out", "app", "create_app"]


def create_app(settings: Settings | None = None, fetch_release: Fetcher = fetch_latest_release,
               fetch_json=None, fetch_mb=None, fetch_art=None, post_acoustid=None, acoustid_api=None, run_fpcalc=None,
               slskd_request=None, fetch_catalog=None, lidarr_request=None, fetch_discogs=None,
               server_request=None, run_ffmpeg=None, audiomuse_request=None, listenbrainz_post=None, lastfm_post=None, fetch_wiki=None,
               push_request=None, post_json=None) -> FastAPI:
    """``fetch_*`` replace the network in tests: LRCLIB and MusicBrainz take
    (url) -> parsed JSON or None, the Cover Art Archive (url) -> bytes or None,
    AcoustID (form) -> parsed JSON, and ``acoustid_api`` (url, form) for linking a
    person's AcoustID account; ``run_fpcalc`` replaces running fpcalc;
    ``slskd_request`` (method, url, headers, body) -> (status, body) stands in for slskd, and
    ``lidarr_request`` the same for Lidarr, ``server_request`` for the music server and
    ``audiomuse_request`` for AudioMuse-AI."""
    settings = settings or Settings.from_env()
    try:  # a restore waiting for this start goes in before anything opens the settings (core/backup.py)
        backup_mod.apply_pending(settings.config_dir)
    except OSError as exc:
        log.error("Couldn't finish restoring your backup: %s. Your settings before it are in the backups folder.", exc)
    config_state = configversion.upgrade(settings.config_dir, VERSION)
    backup_mod.keep_private(settings.config_dir)
    if settings.index_workers <= 0:
        settings.index_workers = max(1, min(4, (os.cpu_count() or 2) - 1))
    connections = ConnectionStore(
        settings.config_dir / "connections.json", offline=settings.offline,
        forced={"updates": settings.update_check, "lyrics": settings.lyrics_lookup, "musicbrainz": settings.musicbrainz,
                "acoustid": settings.acoustid, "slskd": settings.slskd, "lidarr": settings.lidarr,
                "discogs": settings.discogs, "audiomuse": settings.audiomuse, "listenbrainz": settings.listenbrainz,
                "lastfm": settings.lastfm, "mediaserver": settings.media_server, "push": settings.push,
                "applemotion": settings.apple_motion, "wikipedia": settings.wikipedia},
    )
    updates = UpdateChecker(VERSION, settings.update_repo, lambda: connections.enabled("updates"), fetch_release)
    library = Library(settings.music_dir, settings.inbox_dir, settings.config_dir / "replaced", settings.config_dir / "deleted")
    store = PresetStore(settings.config_dir / "presets")
    engine = MetadataEngine()
    activity = ActivityLog(settings.config_dir / "activity.jsonl")
    art_store = ArtStore(settings.config_dir / "undo-art")
    cover_cache = CoverCache(settings.config_dir / "cover-cache")
    avatars = AvatarStore(settings.config_dir / "avatars")
    prefs = PrefStore(settings.config_dir / "prefs.json")
    accounts = AccountStore(settings.config_dir / "auth.json", settings.username, settings.password)
    sessions = SessionStore(settings.config_dir / "sessions.json")
    people = People(settings.config_dir / "people.json", settings.config_dir / "people")

    def whois(username: str | None):
        """("owner", None), ("listener", person), ("manager", person) for a library manager, or None for
        nobody (a removed listener too)."""
        if username is None:
            return None
        account = accounts.get()
        if account is not None and username.casefold() == account.username.casefold():
            return ("owner", None)
        person = people.get(username)
        if person is None:
            return None
        return ("manager" if person.manager else "listener", person)
    limiter = LoginRateLimiter()
    oidc = Oidc(settings.oidc) if settings.oidc is not None and settings.auth else None
    if oidc is not None and settings.oidc.issuer.startswith("http://"):
        log.warning("Single sign-on uses %s without https: anyone on the network in between could sign in as anyone",
                    settings.oidc.issuer)
    user_agent = f"Codetta/{VERSION} (https://github.com/gavndev/codetta)"
    notices = Notifications(settings.config_dir / "notifications.json")
    if config_state.status == "newer":
        notices.add("warning", "Settings from a newer Codetta",
                    "These settings were saved by a newer version of Codetta. They're used as they are, "
                    "but some may be ignored. Update Codetta again to get everything back.",
                    key=f"config-newer:{config_state.version}:{VERSION}")
    editions = EditionStore(settings.config_dir / "editions.json")
    soulseek_store = SoulseekStore(settings.config_dir / "slskd.json", settings.slskd_url, settings.slskd_api_key)
    soulseek = Soulseek(soulseek_store, request=slskd_request or slskd_http_request,
                        notify=lambda title, body, action: notices.add("soulseek", title, body, action))
    lrclib = LRCLib(fetch_json or (lambda url: http_get_json(url, user_agent)))
    mb_mirror = settings.musicbrainz_url.rstrip("/") if settings.musicbrainz_url else None
    if mb_mirror and not mb_mirror.endswith("/ws/2"):
        mb_mirror += "/ws/2"
    mb = MusicBrainz(
        fetch_mb or (lambda url: http_get_json(url, user_agent, max_bytes=MAX_MB_BYTES, service="MusicBrainz",
                                               allow_http=mb_mirror is not None, timeout=MB_TIMEOUT)),
        base=mb_mirror or MB_BASE,
        min_interval=0 if mb_mirror else 1.0,  # musicbrainz.org allows one request a second
    )
    def catalog_fetch(url: str):
        service = "Deezer" if "deezer" in url else "ListenBrainz" if "listenbrainz" in url else "iTunes"
        return http_get_json(url, user_agent, max_bytes=MAX_MB_BYTES, service=service)

    discogs_token = DiscogsToken(settings.config_dir / "discogs.json", settings.discogs_token)

    def discogs_fetch(url: str, headers: dict):
        return http_get_json(url, user_agent, max_bytes=MAX_MB_BYTES, service="Discogs", headers=headers)

    fpcalc_path = find_fpcalc(settings.fpcalc) or ("fpcalc" if run_fpcalc else None)
    fingerprinter = Fingerprinter(fpcalc_path, **({"run": run_fpcalc} if run_fpcalc else {}))
    ffmpeg_path = find_ffmpeg(settings.ffmpeg)
    meter = Meter(ffmpeg_path, run=run_ffmpeg)
    transcoder = Transcoder(ffmpeg_path)
    acoustid_account = AcoustIDAccount(
        settings.config_dir / "acoustid.json",
        acoustid_api or (lambda url, form: http_post_json(url, user_agent, form, service="AcoustID")),
        client=settings.acoustid_key or ACOUSTID_KEY, env_key=settings.acoustid_user_key)
    acoustid = AcoustID(post_acoustid or (lambda form: http_post_json(ACOUSTID_URL, user_agent, form, service="AcoustID")),
                        key=settings.acoustid_key or ACOUSTID_KEY, account=acoustid_account)
    download_art = fetch_art or (lambda url: http_get(url, user_agent, accept="image/*", max_bytes=MAX_ART_BYTES,
                                                 service="the Cover Art Archive"))

    added_dates = AddedDates(settings.config_dir / "library-added.sqlite3")  # "Recently added", kept apart from the index
    lib_index = LibraryIndex(settings.music_dir, settings.config_dir / "library-index.sqlite3", describe_file,
                             parallel=describe_many, workers=settings.index_workers, added=added_dates)
    # Codetta's own moves and renames (Organize, Move to, the inbox, undo) keep a song's "added" date.
    activity.listeners.append(lambda entry: added_dates.move(moves_in(entry.get("undo"))))
    lidarr = Lidarr(LidarrStore(settings.config_dir / "lidarr.json", settings.lidarr_url, settings.lidarr_api_key),
                    settings.music_dir, lambda: connections.enabled("lidarr"), request=lidarr_request or lidarr_http_request)
    media_server = MediaServer(ServerStore(settings.config_dir / "mediaserver.json", settings.media_server_env),
                               lambda: connections.enabled("mediaserver"), request=server_request or server_http_request)
    # Something that stopped working in the background: one notification, until it works again.
    def full_stop(text: str) -> str:
        return text if text.endswith((".", "!", "?")) else f"{text}."

    def server_problem(error: str | None) -> None:
        if error is None:
            notices.fixed("mediaserver")
        else:
            notices.problem("mediaserver", "Your music server isn't picking up your edits",
                            f"Codetta couldn't ask it to rescan: {full_stop(error)} Check it in Settings → Music apps & server.",
                            {"open": "settings", "section": "apps"})

    def lidarr_problem(error: str | None) -> None:
        if error is None:
            notices.fixed("lidarr")
        else:
            notices.problem("lidarr", "Lidarr isn't picking up your edits",
                            f"Codetta couldn't ask it to rescan: {full_stop(error)} Check it in Settings → Connections.",
                            {"open": "settings", "section": "connections"})

    media_server.on_problem = server_problem
    push = Push(PushStore(settings.config_dir / "push.json"), lambda: connections.enabled("push"),
                request=push_request or server_http_request)

    def push_problem(error: str | None) -> None:
        if error is None:
            notices.fixed("push")
        else:
            notices.problem("push", "Notifications aren't reaching your phone",
                            f"{full_stop(error)} Check it in Settings → Notifications.",
                            {"open": "settings", "section": "notifications"})

    push.on_problem = push_problem
    notices.listeners.append(push.notify)
    lidarr.on_problem = lidarr_problem
    index_mark_dirty = lib_index.mark_dirty

    def mark_dirty(rels) -> None:
        """Every route that changes files calls this: the search index re-reads them, and Lidarr
        and the music server (when connected) are asked to rescan."""
        rels = list(rels)
        index_mark_dirty(rels)
        lidarr.changed(rels)
        media_server.changed(rels)

    lib_index.mark_dirty = mark_dirty
    if settings.auth and accounts.damaged:
        log.error(DAMAGED)
    if not settings.auth:
        log.warning("Sign-in is turned OFF (CODETTA_AUTH=off). Anyone who can reach Codetta can edit your music.")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # On startup (not on import), add the starter presets if missing.
        try:
            store.install_defaults()
        except OSError:
            pass  # read-only config folder: presets just won't be saved
        # Drop saved album art that no remembered change refers to any more.
        try:
            art_store.prune(h for rec in activity.undo_records() for h in art_hashes(rec))
        except OSError:
            pass
        lib_index.start()  # builds/refreshes the search index in the background
        prune_replaced(settings.config_dir / "replaced")  # upgrades' old albums, after 30 days
        prune_replaced(settings.config_dir / "deleted")  # "Recently deleted", after 30 days
        watcher = threading.Thread(target=app.state.inbox_watch, name="codetta-inbox-watch", daemon=True)
        watcher.start()  # sleeps; only looks at the inbox if "check every 15 minutes" is on
        app.state.soulseek_start()  # carries on with downloads that were under way
        app.state.care_start()  # Library care carries on where it left off (if it's switched on)
        app.state.mbrefresh_start()
        app.state.motion_finder_start()  # Apple's animated covers for the whole library (with the connection on)
        app.state.playlist_files_start()  # playlists saved as .m3u8 files (if that's switched on)  # matched albums checked for updates on MusicBrainz, slowly
        if lidarr.active:  # what Lidarr is set up like (folders, renaming, tag writing)
            threading.Thread(target=lidarr.check, name="codetta-lidarr-check", daemon=True).start()
        if media_server.active:
            threading.Thread(target=media_server.check, name="codetta-mediaserver-check", daemon=True).start()
        app.state.favourite_sync.start()  # favourites kept the same in Navidrome, for whoever linked it
        yield
        app.state.favourite_sync.stop()
        lidarr.stop()
        media_server.stop()
        app.state.care_stop()
        app.state.mbrefresh_stop()
        app.state.playlist_files_stop()
        app.state.motion_finder_stop()
        app.state.inbox_stop()
        app.state.soulseek_stop()
        try:
            soulseek_store.save()  # the latest download progress (written to disk only now and then)
        except OSError:
            pass
        lib_index.stop()

    async def role_guard(request: Request) -> None:
        """Listeners may only use LISTENER_ROUTES (and never the inbox or Recently deleted), library
        managers MANAGER_ROUTES.
        Async on purpose: it runs in the request's own context, so ``current_person`` set here
        reaches the endpoint (sync endpoints run in a thread pool that copies it)."""
        person = getattr(request.state, "person", None)
        current_person.set(person.id if person is not None else None)
        role = getattr(request.state, "role", "owner")
        music_only.set(role == "listener")  # library.resolve() then refuses Codetta's own areas, however the path came
        if role not in ("listener", "manager"):
            return
        route = request.scope.get("route")
        method = "GET" if request.method == "HEAD" else request.method
        allowed = MANAGER_ROUTES if role == "manager" else LISTENER_ROUTES
        if route is None or (method, getattr(route, "path", "")) not in allowed:
            raise HTTPException(403, "Only the owner of this Codetta can do that.")
        if role == "listener" and any(is_special(v) for _, v in request.query_params.multi_items()):
            raise HTTPException(403, "Only the owner of this Codetta can see that.")
        people.touch(person.id)

    app = FastAPI(
        title="Codetta", version=VERSION, docs_url="/docs", redoc_url=None, lifespan=lifespan,
        dependencies=[Depends(role_guard)],
    )
    app.state.index = lib_index
    app.state.notices = notices  # tests add notifications directly
    app.state.oidc = oidc  # tests answer for the sign-in provider

    # Map Codetta's errors to HTTP status codes, with a readable message.
    def _error(status: int):
        async def handler(request: Request, exc: Exception) -> JSONResponse:
            # Paths as people see them ("A/b.flac"), never where they sit on the server's disk.
            return JSONResponse(status_code=status, content={"detail": library.message(exc)})

        return handler

    app.add_exception_handler(LibraryPathError, _error(400))
    app.add_exception_handler(FileNotFoundError, _error(404))
    app.add_exception_handler(MetadataError, _error(422))
    app.add_exception_handler(PresetNotFoundError, _error(404))
    app.add_exception_handler(PresetError, _error(422))

    BROKEN_TEXT = "That text has a broken character in it. Type it again."

    async def unreadable_text(request: Request, exc: Exception) -> JSONResponse:
        """Half an emoji (cut off by another program) can't be saved or sent anywhere."""
        return JSONResponse(status_code=422, content={"detail": BROKEN_TEXT})

    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        """What's wrong and where, without repeating what was sent: it may be a password."""
        clean = lambda v: v.encode("utf-8", "replace").decode() if isinstance(v, str) else v  # noqa: E731
        return JSONResponse(status_code=422, content={"detail": [
            {"type": e["type"], "loc": [clean(x) for x in e["loc"]], "msg": BROKEN_TEXT if e["type"] == "string_unicode" else clean(e["msg"])} for e in exc.errors()]})

    app.add_exception_handler(UnicodeEncodeError, unreadable_text)
    app.add_exception_handler(RequestValidationError, invalid_request)

    # --- Sign-in --------------------------------------------------------------------------

    # Everything needs a signed-in session except the page shell, its static
    # files, the sign-in endpoints themselves, and the health check.
    # The changelog is the public CHANGELOG.md. /hooks/dashboard has a key of its own that only reads
    # its numbers (routes/dashboard.py), and never uses the browser's session.
    PUBLIC_PATHS = {"/", "/api/health", "/api/changelog", "/hooks/dashboard"}
    # /rest/ is the music-app API: it signs in with its own app password on every request.
    PUBLIC_PREFIXES = ("/static/", "/api/auth/", "/rest/")

    @app.middleware("http")
    async def require_sign_in(request: Request, call_next):
        path = request.scope["path"]  # the path itself: request.url is put together with the Host header, which the sender picks
        request.state.role, request.state.person = "owner", None
        if settings.auth and not (path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)):
            who = whois(sessions.lookup(request.cookies.get(SESSION_COOKIE)))
            if who is None:  # not signed in, or a listener who was removed since
                return JSONResponse(status_code=401, content={"detail": "Sign in required"})
            request.state.role, request.state.person = who
        return await call_next(request)

    def client_key(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def from_the_internet(request: Request) -> bool:
        """Did this come from an internet address, straight here or through a reverse proxy? A proxy in Docker
        looks like a home address, so what it says about the visitor counts too. Only used to refuse: a made-up
        header can't open anything."""
        said = [h for name in ("x-forwarded-for", "x-real-ip", "cf-connecting-ip") for h in request.headers.getlist(name)]
        seen = [client_key(request), *(a.strip().strip("[]") for h in said for a in h.split(","))]
        return any(_is_public_address(a) for a in seen)

    def start_session(request: Request, response: Response, username: str) -> None:
        token = sessions.create(username)
        response.set_cookie(
            SESSION_COOKIE, token,
            max_age=SESSION_DAYS * 86400,
            httponly=True,  # not readable by JavaScript
            samesite="lax",  # not sent with other sites' form posts
            secure=request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https",
            path="/",
        )

    def check_rate_limit(request: Request) -> None:
        wait = limiter.retry_after(client_key(request))
        if wait:
            raise HTTPException(
                429, f"Too many attempts. Try again in {wait} seconds.", headers={"Retry-After": str(wait)}
            )

    @app.get("/api/changelog")
    def get_changelog() -> dict:
        """What's new in each version (also shown on the sign-in screen)."""
        return {"current": VERSION, "versions": changelog.load()}

    @app.get("/api/health", include_in_schema=False)
    def health() -> dict:
        return {"ok": True}

    @app.get("/api/auth/status")
    def auth_status(request: Request) -> dict:
        user = sessions.lookup(request.cookies.get(SESSION_COOKIE)) if settings.auth else None
        who = whois(user) if settings.auth else ("owner", None)
        if who is None:
            user = None
        return {
            "version": VERSION,
            "auth_enabled": settings.auth,
            "setup_required": settings.auth and accounts.setup_required,
            "account_damaged": settings.auth and accounts.damaged,
            "signed_in": (not settings.auth) or user is not None,
            "role": who[0] if who else None,
            "username": user,
            "managed_by_env": accounts.managed_by_env,
            "desktop": settings.desktop_token is not None,
            "sso": settings.oidc.name if oidc is not None else None,  # "Sign in with {name}"
            # Changes when the profile picture does; None if there isn't one.
            "avatar": avatars.version(user) if user else None,
        }

    @app.get("/api/auth/desktop", include_in_schema=False)
    def auth_desktop(request: Request, token: str = ""):
        """The desktop app's window: signs in with the secret made for this launch (no sign-in screen).
        The first time, it makes the account itself, with a random password nobody needs to know
        (``codetta set-password`` sets a real one, to reach Codetta from other devices)."""
        expected = settings.desktop_token
        if not settings.auth or not expected or not hmac.compare_digest(token.encode(), expected.encode()):
            raise HTTPException(404, "Not Found")
        if accounts.setup_required:
            try:
                name = re.sub(r"[^A-Za-z0-9._-]", "", getpass.getuser())[:64]
            except (OSError, KeyError, ImportError):
                name = ""
            try:
                accounts.create(name if len(name) >= 3 else "codetta", secrets.token_urlsafe(24))
            except (AuthError, OSError) as exc:
                raise HTTPException(500, f"Could not save the account to the config folder: {exc}") from exc
        account = accounts.get()
        response = RedirectResponse("/", status_code=303)
        start_session(request, response, account.username)
        return response

    @app.post("/api/desktop/quit", include_in_schema=False)
    def desktop_quit() -> dict:
        """Quit the desktop app (when it opened in a browser tab, there's no window to close)."""
        quit_app = getattr(app.state, "desktop_quit", None)
        if settings.desktop_token is None or quit_app is None:
            raise HTTPException(404, "Not Found")
        threading.Timer(0.3, quit_app).start()  # answer first, then stop
        return {"ok": True}

    @app.post("/api/auth/setup")
    def auth_setup(body: Credentials, request: Request, response: Response) -> dict:
        """First run only: create the account and sign in."""
        if not settings.auth:
            raise HTTPException(400, "Sign-in is turned off")
        if not accounts.setup_required:
            raise HTTPException(409, "Codetta is already set up. Sign in instead.")
        if not settings.allow_public_setup and from_the_internet(request):
            # Someone on the internet must never be able to claim a fresh install.
            log.warning("Refused first-run setup from public address %s", client_key(request))
            raise HTTPException(403, "For safety, set up Codetta from your home network or Tailscale "
                                     "(or set CODETTA_ALLOW_PUBLIC_SETUP=on).")
        try:
            account = accounts.create(body.username, body.password)
        except BusyError as exc:
            raise HTTPException(503, str(exc), headers={"Retry-After": "5"}) from exc
        except AuthError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"Could not save the account to the config folder: {exc}") from exc
        log.info("Account %r created", account.username)
        start_session(request, response, account.username)
        return {"username": account.username}

    @app.post("/api/auth/login")
    def auth_login(body: Credentials, request: Request, response: Response) -> dict:
        if not settings.auth:
            return {"username": None}
        check_rate_limit(request)
        if accounts.damaged:
            raise HTTPException(503, DAMAGED)
        try:
            account = accounts.check(body.username, body.password)
            person = people.check(body.username, body.password) if account is None else None
        except BusyError as exc:
            raise HTTPException(503, str(exc), headers={"Retry-After": "5"}) from exc
        if person is not None:
            limiter.succeeded(client_key(request), person.username)
            start_session(request, response, person.username)
            return {"username": person.username}
        if account is None:
            limiter.failed(client_key(request), body.username)
            # Never the typed username: people sometimes type their password into that box.
            log.warning("Failed sign-in from %s", client_key(request))
            raise HTTPException(401, "Wrong username or password")
        limiter.succeeded(client_key(request), account.username)
        if needs_rehash(account.password_hash) and not accounts.managed_by_env:
            try:  # upgrade older, weaker password hashes now that we have the password
                accounts.set_password(account.username, body.password)
            except (AuthError, OSError):
                pass
        start_session(request, response, account.username)
        return {"username": account.username}

    @app.post("/api/auth/logout")
    def auth_logout(request: Request, response: Response) -> dict:
        sessions.revoke(request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    # --- Single sign-on (OpenID Connect, see core/oidc.py) -------------------------------------

    SSO_COOKIE = "codetta_sso"

    def sso_redirect_uri(request: Request) -> str:
        if settings.oidc.redirect_uri:
            return settings.oidc.redirect_uri
        proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip() or request.url.scheme
        host = request.headers.get("x-forwarded-host", "").split(",")[0].strip() or request.headers.get("host") or request.url.netloc
        return f"{proto}://{host}/api/auth/sso/callback"

    def sso_failed(message: str) -> RedirectResponse:
        response = RedirectResponse("/?" + urllib.parse.urlencode({"sso_error": message[:300]}), status_code=303)
        response.delete_cookie(SSO_COOKIE, path="/api/auth/sso")
        return response

    def sso_username(claims: dict) -> str:
        """Who this is in Codetta: the owner (by name), a listener or library manager, or someone new.
        Raises OidcError."""
        cfg = settings.oidc
        raw = claims.get(cfg.username_claim)
        if not isinstance(raw, str) or not raw.strip():
            raw = claims.get("preferred_username") or claims.get("email")
        if not isinstance(raw, str) or not raw.strip():
            raise OidcError(f"Your sign-in provider didn't send a username ({cfg.username_claim}).")
        name = re.sub(r"\s+", "-", raw.strip())[:64]
        if cfg.group and not in_group(claims, cfg.group) and not in_group(claims, cfg.admin_group):
            raise OidcError(f"Your account isn't allowed into this Codetta. Ask its owner to add you to the "
                            f"“{cfg.group}” group.")
        owner = accounts.get()
        if owner is None:
            raise OidcError("Codetta isn't set up yet. Its owner creates their account first.")
        admin = bool(cfg.admin_group) and in_group(claims, cfg.admin_group)
        if name.casefold() == owner.username.casefold():
            if cfg.admin_group and not admin:
                raise OidcError(f"“{name}” is the owner's name in Codetta, and only the “{cfg.admin_group}” group "
                                "signs in as the owner.")
            return owner.username
        person = people.get(name)
        if person is None:
            if not cfg.new_people:
                raise OidcError(f"There's no one called “{name}” in this Codetta. Ask its owner to add you.")
            try:
                person = people.add(name, secrets.token_urlsafe(24), owner=owner.username)
            except AuthError as exc:
                raise OidcError(str(exc)) from exc
            log.info("%r added on their first single sign-on", person.username)
        # The admin group decides who manages the library (each person keeps their own account and
        # listening): joining it makes someone a library manager, leaving it a listener again.
        if cfg.admin_group and person.manager != admin:
            try:
                person = people.set_manager(person.id, admin)
            except (AuthError, OSError) as exc:
                raise OidcError(f"Codetta couldn't save who manages the library: {exc}") from exc
            log.info("%r is %s, from the “%s” group", person.username,
                     "a library manager" if admin else "a listener again", cfg.admin_group)
        return person.username

    @app.get("/api/auth/sso/start", include_in_schema=False)
    def sso_start(request: Request):
        if oidc is None:
            raise HTTPException(404, "Not Found")
        try:
            url, state = oidc.begin(sso_redirect_uri(request))
        except OidcError as exc:
            log.warning("Single sign-on couldn't start: %s", exc)
            return sso_failed(str(exc))
        response = RedirectResponse(url, status_code=303)
        response.set_cookie(SSO_COOKIE, state, max_age=600, httponly=True, samesite="lax", path="/api/auth/sso",
                            secure=request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https")
        return response

    @app.get("/api/auth/sso/callback", include_in_schema=False)
    def sso_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = ""):
        if oidc is None:
            raise HTTPException(404, "Not Found")
        if error:
            return sso_failed(f"The sign-in provider said no: {error_description or error}")
        cookie = request.cookies.get(SSO_COOKIE) or ""
        if not state or not hmac.compare_digest(cookie.encode(), state.encode()):
            # The answer has to come back to the browser that asked: no one can sign you in as them.
            return sso_failed("That sign-in started in another browser or took too long. Try again.")
        try:
            username = sso_username(oidc.finish(state, code))
        except OidcError as exc:
            log.warning("Single sign-on refused from %s: %s", client_key(request), exc)
            return sso_failed(str(exc))
        except (BusyError, OSError) as exc:
            return sso_failed(f"Codetta couldn't save the sign-in: {exc}")
        log.info("Signed in with single sign-on as %r", username)
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie(SSO_COOKIE, path="/api/auth/sso")
        start_session(request, response, username)
        return response

    @app.post("/api/auth/password")
    def auth_change_password(body: PasswordChange, request: Request) -> dict:
        """Change the password; every other signed-in device is signed out."""
        token = request.cookies.get(SESSION_COOKIE)
        user = sessions.lookup(token)
        if not settings.auth or user is None:
            raise HTTPException(401, "Sign in required")
        who = whois(user)
        if who is None:
            raise HTTPException(401, "Sign in required")
        check_rate_limit(request)
        _role, person = who
        try:
            if person is not None:  # a listener or a library manager: their own account
                current_ok = people.check(person.username, body.current_password) is not None
            else:
                current_ok = accounts.check(user, body.current_password) is not None
        except BusyError as exc:
            raise HTTPException(503, str(exc), headers={"Retry-After": "5"}) from exc
        if not current_ok:
            limiter.failed(client_key(request), user)
            raise HTTPException(401, "Your current password is wrong")
        try:
            if person is not None:
                people.set_password(person.id, body.new_password)
            else:
                accounts.set_password(user, body.new_password)
        except BusyError as exc:
            raise HTTPException(503, str(exc), headers={"Retry-After": "5"}) from exc
        except AuthError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"Could not save the new password: {exc}") from exc
        sessions.revoke_user(user, keep=token)
        log.info("Password changed for %r", user)
        return {"ok": True}

    # --- Profile picture ------------------------------------------------------------------

    def current_user(request: Request) -> str:
        user = sessions.lookup(request.cookies.get(SESSION_COOKIE)) if settings.auth else "codetta"
        if user is None:
            raise HTTPException(401, "Sign in required")
        return user

    # --- Preferences: the same everywhere you sign in (core/prefs.py) ---------------------------

    @app.get("/api/account/prefs")
    def get_prefs(request: Request) -> dict:
        return {"prefs": prefs.get(current_user(request))}

    @app.put("/api/account/prefs")
    def put_prefs(request: Request, body: PrefsIn) -> dict:
        try:
            return {"prefs": prefs.set(current_user(request), body.prefs)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc

    @app.get("/api/account/avatar", responses={200: {"content": {"image/webp": {}, "image/jpeg": {}, "image/png": {}}}})
    def get_avatar(request: Request):
        found = avatars.get(current_user(request))
        if found is None:
            raise HTTPException(404, "No profile picture")
        data, mime = found
        # The UI adds ?v=<version> to the URL, so a new picture gets a new URL.
        return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.put("/api/account/avatar")
    async def set_avatar(request: Request) -> dict:
        """Body: a square JPEG, PNG or WebP image (the browser crops and resizes it)."""
        user = current_user(request)
        data = await request.body()  # size already capped by GuardMiddleware
        try:
            await run_in_threadpool(avatars.save, user, data)
        except AvatarError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"Could not save the picture: {exc}") from exc
        return {"avatar": avatars.version(user)}

    @app.delete("/api/account/avatar")
    def delete_avatar(request: Request) -> dict:
        avatars.delete(current_user(request))
        return {"avatar": None}

    def require_library() -> None:
        if not library.exists():
            raise HTTPException(
                503,
                f"Music folder not found: {library.root}. "
                "Set CODETTA_MUSIC_DIR (or mount your music at /music in Docker).",
            )

    # Embedded-art fingerprints, remembered per (file, version) so re-opening a
    # folder doesn't re-read every cover.
    # Small tuples (hash, width, height), not models: this can hold thousands of entries.
    art_cache: dict[tuple[str, int], tuple[str, int | None, int | None] | None] = {}

    def art_info(rel: str, target: Path, mtime: int | None) -> ArtInfo | None:
        key = (rel, mtime or 0)
        if mtime is not None and key in art_cache:
            hit = art_cache[key]
            return ArtInfo(hash=hit[0], width=hit[1], height=hit[2]) if hit else None
        try:
            art = engine.read_artwork(target)
        except (MetadataError, OSError):
            art = None
        info = (sha256(art.data)[:16], art.width, art.height) if art else None
        if mtime is not None:
            if len(art_cache) > 10000:
                art_cache.clear()
            art_cache[key] = info
        return ArtInfo(hash=info[0], width=info[1], height=info[2]) if info else None

    def to_out(rel: str, meta: TrackMetadata) -> TrackOut:
        target = library.resolve(rel)
        try:
            mtime = target.stat().st_mtime_ns
        except OSError:
            mtime = None
        out = _to_track_out(rel, meta, mtime)
        out.art = art_info(rel, target, mtime)
        return with_folder_art(out)

    def with_folder_art(out: TrackOut) -> TrackOut:
        """No cover inside the song: its folder's cover.jpg (or folder.jpg…), if there is one."""
        if out.art is None and not out.error:
            found = lib_index.folder_covers.for_track(out.path)
            if found:
                return out.model_copy(update={"art": ArtInfo(**found)})
        return out

    folder_counts_cache: OrderedDict[str, tuple[float, int, tuple[int, int] | None]] = OrderedDict()
    FOLDER_COUNTS_MAX = 5000
    FOLDER_COUNTS_TTL = 60.0
    folder_counts_lock = threading.Lock()

    def folder_out(rel: str) -> FolderOut:
        target = library.resolve(rel)
        counts = None
        try:
            mtime = target.stat().st_mtime_ns
            now = time.monotonic()
            with folder_counts_lock:
                hit = folder_counts_cache.get(rel)
                if hit is not None and hit[1] == mtime and now - hit[0] < FOLDER_COUNTS_TTL:
                    folder_counts_cache.move_to_end(rel)
                    counts = hit[2]
                    cached = True
                else:
                    cached = False
            if not cached:
                counts = count_contents(target)
                with folder_counts_lock:
                    folder_counts_cache[rel] = (now, mtime, counts)
                    while len(folder_counts_cache) > FOLDER_COUNTS_MAX:
                        folder_counts_cache.popitem(last=False)
        except OSError:
            counts = None
        return FolderOut(
            name=rel.rsplit("/", 1)[-1], path=rel,
            folders=counts[0] if counts else None, tracks=counts[1] if counts else None,
        )

    # Tags of files that haven't changed since they were last read (same modification
    # time, size and inode; every save through the engine replaces the file, so all
    # three change). Opening a folder again then skips reading every file.
    track_memory: OrderedDict[str, tuple[tuple[int, int, int], TrackOut]] = OrderedDict()
    TRACK_MEMORY = 3000
    track_memory_lock = threading.Lock()  # requests run in a thread pool

    def track_out(rel: str) -> TrackOut:
        name = rel.rsplit("/", 1)[-1]
        try:
            target = library.resolve(rel)
            st = target.stat()
            stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
            with track_memory_lock:
                hit = track_memory.get(rel)
                if hit is not None and hit[0] == stamp:
                    track_memory.move_to_end(rel)
                    return with_folder_art(hit[1])  # the folder's picture may have come or gone since
            meta, art = engine.load_with_artwork(target)  # single file open for tags + art
            out = _to_track_out(rel, meta, st.st_mtime_ns)
            info = (sha256(art.data)[:16], art.width, art.height) if art is not None else None
            if len(art_cache) > 10000:
                art_cache.clear()
            art_cache[(rel, st.st_mtime_ns)] = info
            out.art = ArtInfo(hash=info[0], width=info[1], height=info[2]) if info else None
            with track_memory_lock:
                track_memory[rel] = (stamp, out)
                while len(track_memory) > TRACK_MEMORY:
                    track_memory.popitem(last=False)
            return with_folder_art(out)
        except (MetadataError, OSError, LibraryPathError) as exc:
            with track_memory_lock:
                track_memory.pop(rel, None)
            return TrackOut(path=rel, name=name, error=library.message(exc))

    def tracks_out(rels: list[str]) -> list[TrackOut]:
        """A folder's tracks: checks warm memory first, then the search index for larger folders."""
        if not rels:
            return []
        resolved: list[TrackOut | None] = [None] * len(rels)
        stats: dict[int, tuple[int, int]] = {}
        missing_idx: list[int] = []
        for i, rel in enumerate(rels):
            try:
                st = library.resolve(rel).stat()
                stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
                with track_memory_lock:
                    hit = track_memory.get(rel)
                    if hit is not None and hit[0] == stamp:
                        track_memory.move_to_end(rel)
                        resolved[i] = with_folder_art(hit[1])
                        continue
                stats[i] = (st.st_mtime_ns, st.st_size)
            except (OSError, LibraryPathError, ValueError):
                pass
            missing_idx.append(i)
        known = lib_index.stored([rels[i] for i in missing_idx]) if len(missing_idx) > 8 else {}
        for i in missing_idx:
            rel = rels[i]
            hit = known.get(rel)
            st_pair = stats.get(i)
            if hit is not None and st_pair is not None and st_pair == (hit[0], hit[1]) and not hit[2].get("error"):
                try:
                    resolved[i] = TrackOut(**hit[2])
                    continue
                except ValueError:
                    pass
            resolved[i] = track_out(rel)
        return [r for r in resolved if r is not None]

    def result_out(r: FileResult) -> ApplyResultOut:
        return ApplyResultOut(
            path=library.relative(r.path),
            applied=r.applied,
            kept_existing=r.kept_existing,
            unsupported=r.unsupported,
            error=library.message(r.error) if r.error else r.error,
        )

    wiki_fetch = fetch_wiki or (lambda url: http_get_json(url, user_agent, max_bytes=MAX_MB_BYTES, service="Wikipedia"))
    classical = ClassicalEnricher(mb, wiki_fetch, connections.enabled, settings.config_dir / "classical-composers.json")

    # --- The API, one area per module in codetta/web/routes ----------------------------------
    shared = Shared(
        accounts=accounts, people=people, sessions=sessions, whois=whois, avatars=avatars, prefs=prefs, acoustid=acoustid, acoustid_account=acoustid_account, activity=activity, audiomuse_request=audiomuse_request,
        post_json=post_json or (lambda url, body: http_send_json(url, user_agent, body, service="ListenBrainz")),
        listenbrainz_post=listenbrainz_post, lastfm_post=lastfm_post, art_cache=art_cache, art_info=art_info, art_store=art_store, cover_cache=cover_cache,
        catalog_fetch=catalog_fetch, classical=classical, connections=connections, discogs_fetch=fetch_discogs or discogs_fetch,
        discogs_token=discogs_token, download_art=download_art, editions=editions,
        engine=engine, fetch_catalog=fetch_catalog, fingerprinter=fingerprinter, folder_out=folder_out, meter=meter,
        added_dates=added_dates, lib_index=lib_index, library=library, lidarr=lidarr, lrclib=lrclib, media_server=media_server, push=push, mb=mb, mb_mirror=mb_mirror, notices=notices,
        require_library=require_library, result_out=result_out, settings=settings, soulseek=soulseek,
        soulseek_store=soulseek_store, store=store, to_out=to_out, tracks_out=tracks_out, transcoder=transcoder, updates=updates,
        wiki_fetch=wiki_fetch,
    )
    for area in ROUTES:
        area.register(app, shared)

    # The page's own files (scripts, styles, fonts) are asked for under an address that carries a stamp
    # of their contents: /static/v-<stamp>/js/player.js. The browser may then keep each one for good
    # (nothing to re-check when the app opens: that was fifty requests every time), and an update
    # changes the stamp, so the next open fetches the new files and never mixes old with new. There's
    # no build step: the page is handed out with the stamp written into it, and scripts find each
    # other by relative addresses, so they stay under the same stamp. /static/… without a stamp still
    # works (the icons and the manifest, which a phone's home screen remembers by address).
    static_files = StaticFiles(directory=STATIC_DIR)
    assets: dict = {"sig": None, "stamp": "", "page": b"", "checked": 0.0}
    ASSETS_TTL = 2.0
    assets_lock = threading.Lock()
    stamped = re.compile(r'((?:href|src)=")/static/(?!manifest\.|icon|apple-touch-icon)')

    def asset_stamp() -> str:
        """The stamp, worked out again only when a file under static/ has changed (checked at most
        every ASSETS_TTL seconds so loading the page's ~50 files doesn't stat static/ 50 times)."""
        now = time.monotonic()
        with assets_lock:
            if assets["stamp"] and now - assets["checked"] < ASSETS_TTL:
                return assets["stamp"]
        files = sorted(f for f in STATIC_DIR.rglob("*") if f.is_file())
        sig = tuple((str(f), st.st_size, st.st_mtime_ns) for f in files for st in (f.stat(),))
        with assets_lock:
            assets["checked"] = now
            if assets["sig"] != sig:
                digest = hashlib.sha256(VERSION.encode())
                for f in files:
                    digest.update(f.relative_to(STATIC_DIR).as_posix().encode() + b"\0" + f.read_bytes())
                stamp = digest.hexdigest()[:16]
                html = (STATIC_DIR / "index.html").read_text("utf-8")
                assets.update(sig=sig, stamp=stamp, page=stamped.sub(rf"\g<1>/static/v-{stamp}/", html).encode())
            return assets["stamp"]

    @app.get("/", include_in_schema=False)
    def index():
        asset_stamp()
        return Response(assets["page"], media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/static/v-{stamp}/{rest:path}", include_in_schema=False)
    async def stamped_file(stamp: str, rest: str, request: Request):
        resp = await static_files.get_response(rest, request.scope)
        # Kept for good only under today's stamp: an old page still open after an update gets the new
        # file for its old address, and that one mustn't stick.
        if resp.status_code == 200 and hmac.compare_digest(stamp, await run_in_threadpool(asset_stamp)):
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    app.mount("/static", static_files, name="static")
    # Size limits, cross-site protection and security headers (see web/security.py).
    # Added last so it wraps everything, including the sign-in check's 401s.
    app.add_middleware(SelectiveGZip)  # inside the guard: rejected requests never reach it
    app.add_middleware(GuardMiddleware, allowed_hosts=set(settings.allowed_hosts))
    return app


app = create_app()
