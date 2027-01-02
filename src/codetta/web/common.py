"""Shared pieces of the web app: settings, request and response models, and helpers.

Plain module-level code; the routes live in codetta.web.routes."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from codetta.core.activity import ActivityLog
from codetta.core.connections import parse_switch
from codetta.core.engine import TrackMetadata
from codetta.core.oidc import OidcConfig
from codetta.core.presets import Preset, PresetError, PresetNotFoundError, PresetStore
from codetta.core.updates import DEFAULT_REPO

STATIC_DIR = Path(__file__).parent / "static"
SESSION_COOKIE = "codetta_session"
log = logging.getLogger("codetta")
if not log.handlers:  # show Codetta's own messages (sign-ins etc.) next to uvicorn's
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:     codetta: %(message)s"))
    log.addHandler(_handler)
    log.setLevel(logging.INFO)
    log.propagate = False

try:
    VERSION = version("codetta")
except PackageNotFoundError:  # running from a source checkout without install
    VERSION = "dev"


def env(name: str, default: str | None = None) -> str | None:
    """Read CODETTA_<name>, falling back to the old CODA_<name> (Codetta's earlier name)."""
    return os.environ.get(f"CODETTA_{name}") or os.environ.get(f"CODA_{name}") or default


@dataclass
class Settings:
    music_dir: Path
    config_dir: Path
    auth: bool = True
    username: str | None = None  # from CODETTA_USERNAME (with password: overrides setup)
    password: str | None = None
    # Connections: None = the user decides in the app (off until they opt in);
    # True/False = set by the environment, and the app's switch is locked.
    offline: bool = False  # CODETTA_OFFLINE: blocks every connection
    update_check: bool | None = None
    lyrics_lookup: bool | None = None  # "Find lyrics" (asks LRCLIB only when pressed)
    musicbrainz: bool | None = None  # "Match on MusicBrainz" + Cover Art Archive
    musicbrainz_url: str | None = None  # self-hosted mirror instead of musicbrainz.org
    acoustid: bool | None = None  # "Identify by sound" (fingerprints looked up on AcoustID)
    acoustid_key: str | None = None  # an own application key instead of Codetta's
    acoustid_user_key: str | None = None  # CODETTA_ACOUSTID_USER_KEY: the person's own key (locks it)
    fpcalc: str | None = None  # Chromaprint's fpcalc; None = look on PATH
    ffmpeg: str | None = None  # ffmpeg, for ReplayGain; None = look on PATH
    discogs: bool | None = None  # the Discogs connection (CODETTA_DISCOGS)
    discogs_token: str | None = None  # CODETTA_DISCOGS_TOKEN: set (and lock) the token
    slskd: bool | None = None  # Soulseek through the user's slskd
    slskd_url: str | None = None  # CODETTA_SLSKD_URL / _API_KEY: set (and lock) the connection details
    slskd_api_key: str | None = None
    lidarr: bool | None = None  # keeping the user's Lidarr in step
    audiomuse: bool | None = None  # the AudioMuse-AI connection (CODETTA_AUDIOMUSE)
    audiomuse_url: str | None = None  # CODETTA_AUDIOMUSE_URL / _TOKEN: set (and lock) the connection details
    audiomuse_token: str | None = None
    listenbrainz: bool | None = None  # the ListenBrainz connection (CODETTA_LISTENBRAINZ)
    listenbrainz_token: str | None = None  # CODETTA_LISTENBRAINZ_TOKEN: scrobble with this token (locks the field)
    listenbrainz_url: str | None = None  # CODETTA_LISTENBRAINZ_URL: scrobble to your own ListenBrainz-API server
    lastfm: bool | None = None  # the Last.fm connection (CODETTA_LASTFM)
    lastfm_key: str | None = None  # CODETTA_LASTFM_API_KEY / _SECRET: set (and lock) the API account
    lastfm_secret: str | None = None
    lidarr_url: str | None = None  # CODETTA_LIDARR_URL / _API_KEY: set (and lock) the connection details
    lidarr_api_key: str | None = None
    media_server: bool | None = None  # rescans on the user's Navidrome / Jellyfin / Emby / Plex
    push: bool | None = None  # phone notifications (ntfy, Gotify, webhook)
    apple_motion: bool | None = None  # Apple Music animated covers (CODETTA_APPLE_MOTION)
    wikipedia: bool | None = None  # Wikipedia bios (CODETTA_WIKIPEDIA)
    media_server_env: dict | None = None  # CODETTA_MEDIA_SERVER_KIND/_URL/_USER/_PASSWORD/_TOKEN: set (and lock) details
    inbox_dir: Path | None = None  # a downloads folder outside the library (e.g. slskd's), used as "@inbox"
    inbox_settle_seconds: float = 120  # wait this long after a file changes (downloads still arriving)
    slskd_poll_seconds: float = 4  # how often a Soulseek request under way is checked on
    care_pause_seconds: float = 2  # Library care: the pause between albums (online lookups are rate limited)
    index_workers: int = 0  # processes that help a big index scan (0: one fewer than the CPUs, up to 4)
    update_repo: str = DEFAULT_REPO
    allowed_hosts: tuple[str, ...] = ()  # empty = answer to any host name
    allow_public_setup: bool = False  # first-run setup only from private addresses
    oidc: OidcConfig | None = None  # CODETTA_OIDC_*: single sign-on (Authentik, Authelia, Keycloak, Pocket ID…)
    desktop_token: str | None = None  # the desktop app: its window signs in with this (fresh each launch)

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            music_dir=Path(env("MUSIC_DIR", "/music")).expanduser(),
            config_dir=Path(env("CONFIG_DIR", "config")).expanduser(),
            auth=env("AUTH", "on").strip().lower() not in ("off", "false", "0", "no"),
            username=env("USERNAME"),
            password=env("PASSWORD"),
            offline=parse_switch(env("OFFLINE")) is True,
            update_check=parse_switch(env("UPDATE_CHECK")),
            lyrics_lookup=parse_switch(env("LYRICS_LOOKUP")),
            musicbrainz=parse_switch(env("MUSICBRAINZ")),
            musicbrainz_url=(env("MUSICBRAINZ_URL") or "").strip() or None,
            acoustid=parse_switch(env("ACOUSTID")),
            acoustid_key=(env("ACOUSTID_KEY") or "").strip() or None,
            acoustid_user_key=(env("ACOUSTID_USER_KEY") or "").strip() or None,
            fpcalc=(env("FPCALC") or "").strip() or None,
            ffmpeg=(env("FFMPEG") or "").strip() or None,
            discogs=parse_switch(env("DISCOGS")),
            discogs_token=(env("DISCOGS_TOKEN") or "").strip() or None,
            index_workers=int(env("INDEX_WORKERS") or 0) if (env("INDEX_WORKERS") or "0").isdigit() else 0,
            slskd=parse_switch(env("SLSKD")),
            slskd_url=(env("SLSKD_URL") or "").strip() or None,
            slskd_api_key=(env("SLSKD_API_KEY") or "").strip() or None,
            lidarr=parse_switch(env("LIDARR")),
            audiomuse=parse_switch(env("AUDIOMUSE")),
            audiomuse_url=(env("AUDIOMUSE_URL") or "").strip() or None,
            audiomuse_token=(env("AUDIOMUSE_TOKEN") or "").strip() or None,
            listenbrainz=parse_switch(env("LISTENBRAINZ")),
            listenbrainz_token=(env("LISTENBRAINZ_TOKEN") or "").strip() or None,
            listenbrainz_url=(env("LISTENBRAINZ_URL") or "").strip() or None,
            lastfm=parse_switch(env("LASTFM")),
            lastfm_key=(env("LASTFM_API_KEY") or "").strip() or None,
            lastfm_secret=(env("LASTFM_SECRET") or "").strip() or None,
            lidarr_url=(env("LIDARR_URL") or "").strip() or None,
            lidarr_api_key=(env("LIDARR_API_KEY") or "").strip() or None,
            media_server=parse_switch(env("MEDIA_SERVER")),
            push=parse_switch(env("PUSH")),
            apple_motion=parse_switch(env("APPLE_MOTION")),
            wikipedia=parse_switch(env("WIKIPEDIA")),
            media_server_env={"kind": env("MEDIA_SERVER_KIND"), "url": env("MEDIA_SERVER_URL"),
                              "username": env("MEDIA_SERVER_USER"), "password": env("MEDIA_SERVER_PASSWORD"),
                              "token": env("MEDIA_SERVER_TOKEN")},
            inbox_dir=Path(env("INBOX_DIR")).expanduser() if env("INBOX_DIR") else None,
            update_repo=env("UPDATE_REPO", DEFAULT_REPO),
            allowed_hosts=tuple(h.strip() for h in (env("ALLOWED_HOSTS") or "").split(",") if h.strip()),
            allow_public_setup=(env("ALLOW_PUBLIC_SETUP") or "").strip().lower() in ("on", "true", "1", "yes"),
            oidc=OidcConfig.from_env(env),
            desktop_token=(env("DESKTOP_TOKEN") or "").strip() or None,
        )


# --- API models -------------------------------------------------------------------


class Credentials(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=2000)


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=2000)
    new_password: str = Field(max_length=2000)


class PersonIn(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=2000)


class PersonPasswordIn(BaseModel):
    password: str = Field(max_length=2000)


class PersonRoleIn(BaseModel):
    manager: bool  # a library manager: may change the library too


# What a listener may use: browsing and playing the library, their own listening, their own
# account. Everything else (every new route too) is the owner's only. tests/test_security.py
# walks every route against this list, and pins it, so widening it is always on purpose.
LISTENER_ROUTES = frozenset({
    # The library, to look at and play
    ("GET", "/api/status"), ("GET", "/api/changelog"), ("GET", "/api/connections"), ("GET", "/api/browse"), ("GET", "/api/folders"),
    ("GET", "/api/track"), ("GET", "/api/fields"), ("GET", "/api/tagnames"), ("GET", "/api/art"),
    ("GET", "/api/stream"), ("GET", "/api/lyrics"), ("GET", "/api/lyrics/lookup"),
    ("GET", "/api/search"), ("GET", "/api/search/ideas"), ("GET", "/api/search/suggest"),
    ("GET", "/api/artists"), ("GET", "/api/artists/info"), ("GET", "/api/albums/info"), ("GET", "/api/artists/picture"),
    ("GET", "/api/albums/like"), ("GET", "/api/albums/elsewhere"), ("GET", "/api/genres/info"),
    ("GET", "/api/motion"), ("GET", "/api/motion/video"), ("GET", "/api/popular"),
    # Their own listening
    ("GET", "/api/yours"), ("GET", "/api/yours/album-of"), ("GET", "/api/yours/scrobble"), ("PUT", "/api/yours/scrobble"), ("GET", "/api/yours/scrobble/history"), ("DELETE", "/api/yours/scrobble/history"), ("GET", "/api/yours/starred"), ("POST", "/api/yours/star"),
    ("POST", "/api/yours/favourite"), ("POST", "/api/yours/hearts"), ("POST", "/api/played"),
    ("GET", "/api/queue"), ("PUT", "/api/queue"),
    ("POST", "/api/autoplay/next"), ("GET", "/api/mixes/settings"), ("PUT", "/api/mixes/settings"), ("GET", "/api/mixes/{mix_id}/cover"),
    ("GET", "/api/mixes/custom"), ("GET", "/api/mixes/options"), ("POST", "/api/mixes/preview"),
    ("PUT", "/api/mixes/custom/{slot}"), ("PUT", "/api/mixes/custom/{slot}/on"), ("DELETE", "/api/mixes/custom/{slot}"),
    ("GET", "/api/wrapped"), ("POST", "/api/wrapped/playlist"), ("PUT", "/api/wrapped/hidden"),
    ("POST", "/api/playlists"), ("PUT", "/api/playlists/{pid}"), ("DELETE", "/api/playlists/{pid}"), ("GET", "/api/playlists/{pid}/cover"), ("PUT", "/api/playlists/{pid}/cover"), ("DELETE", "/api/playlists/{pid}/cover"),
    ("POST", "/api/playlists/spotify"),
    ("GET", "/api/smart-playlists"), ("POST", "/api/smart-playlists"), ("DELETE", "/api/smart-playlists/{key}"), ("POST", "/api/smart-playlists/check"), ("GET", "/api/smart-playlists/{sid}/text"), ("PUT", "/api/smart-playlists/{key}"),
    ("GET", "/api/listenbrainz"), ("PUT", "/api/listenbrainz"), ("POST", "/api/listenbrainz/test"),
    ("GET", "/api/lastfm"), ("POST", "/api/lastfm/connect"), ("POST", "/api/lastfm/finish"), ("DELETE", "/api/lastfm"),
    ("GET", "/api/stats"), ("GET", "/api/stats/import"), ("POST", "/api/stats/import"), ("DELETE", "/api/stats/import"),
    ("GET", "/api/navidrome"), ("PUT", "/api/navidrome/db"), ("DELETE", "/api/navidrome/db"),
    ("POST", "/api/navidrome/import"), ("DELETE", "/api/navidrome"),
    ("GET", "/api/navidrome/sync"), ("PUT", "/api/navidrome/sync"), ("DELETE", "/api/navidrome/sync"),
    ("POST", "/api/navidrome/sync/now"), ("POST", "/api/navidrome/sync/answer"),
    # Their own account
    ("GET", "/api/account/avatar"), ("PUT", "/api/account/avatar"), ("DELETE", "/api/account/avatar"),
    ("GET", "/api/account/prefs"), ("PUT", "/api/account/prefs"),
    ("GET", "/api/me/music-apps"), ("POST", "/api/me/music-apps/password"),
})

# A library manager (a listener the owner trusts with the music, ``Person.manager``): all of the
# above, and the work that changes the library. Not Codetta's settings (PUTs of */settings, the
# connections), the list of people, the owner's own account, logs or updates: those stay the owner's.
# Like every other list here, a route is left out until it's added on purpose.
MANAGER_ROUTES = LISTENER_ROUTES | frozenset({
    # Tags, covers and lyrics
    ("PATCH", "/api/tracks"), ("POST", "/api/tracks/replace"), ("POST", "/api/tracks/format"), ("GET", "/api/track/raw"),
    ("POST", "/api/tags/from-names"), ("POST", "/api/tags/match"), ("POST", "/api/tags/tracklist"), ("POST", "/api/tags/wipe"),
    ("POST", "/api/actions/{action_id}/run"), ("POST", "/api/replaygain"),
    ("GET", "/api/presets"), ("POST", "/api/presets"), ("POST", "/api/presets/apply"), ("DELETE", "/api/presets/{name}"),
    ("PUT", "/api/art"), ("DELETE", "/api/art"), ("GET", "/api/art/file"), ("GET", "/api/art/folder"),
    ("DELETE", "/api/motion"), ("PUT", "/api/motion"), ("POST", "/api/motion/file"),
    ("POST", "/api/folder-covers"), ("POST", "/api/covers/export"),
    ("PUT", "/api/genres/info"), ("POST", "/api/genres/rename"),
    # Matching
    ("GET", "/api/matching"), ("GET", "/api/editions"), ("GET", "/api/catalog/search"),
    ("POST", "/api/musicbrainz/search"), ("POST", "/api/musicbrainz/preview"), ("POST", "/api/musicbrainz/apply"),
    ("POST", "/api/musicbrainz/identify"), ("GET", "/api/musicbrainz/editions"),
    ("GET", "/api/musicbrainz/cover/{mbid}"), ("GET", "/api/musicbrainz/covers/{mbid}"),
    ("GET", "/api/mb/search"), ("GET", "/api/mb/artist/{mbid}"), ("GET", "/api/mb/release-group/{mbid}"),
    ("POST", "/api/harmony"), ("GET", "/api/harmony/open"),
    # Files and folders
    ("GET", "/api/files/info"), ("GET", "/api/files/download"), ("POST", "/api/library/refresh"), ("POST", "/api/files/rename"), ("POST", "/api/files/move"),
    ("POST", "/api/files/delete"), ("POST", "/api/files/zip"), ("GET", "/api/files/zip/{token}"),
    ("POST", "/api/folders/new"), ("POST", "/api/folders/rename"), ("GET", "/api/folders/zip"),
    ("PUT", "/api/import"), ("POST", "/api/import/done"), ("GET", "/api/cue"), ("POST", "/api/cue/split"),
    ("GET", "/api/organize/settings"), ("POST", "/api/organize/preview"), ("POST", "/api/organize/example"),
    ("POST", "/api/organize/apply"), ("GET", "/api/tagger-scripts"), ("POST", "/api/tagger-scripts/run"),
    ("GET", "/api/artist-rules"), ("POST", "/api/artist-rules/run"),
    ("GET", "/api/deleted"), ("POST", "/api/deleted/restore"), ("POST", "/api/deleted/erase"),
    # Library health, Auto-match, the Inbox and Soulseek requests
    ("GET", "/api/library-health"), ("GET", "/api/library-health/summary"), ("GET", "/api/library-health/unmatched"),
    ("POST", "/api/library-health/fix"), ("POST", "/api/library-health/ignore"), ("POST", "/api/library-health/ignore-all"),
    ("GET", "/api/library-care"), ("GET", "/api/library-care/preview"), ("POST", "/api/library-care/again"),
    ("POST", "/api/library-care/ignore"), ("POST", "/api/library-care/rerun"),
    ("GET", "/api/inbox"), ("POST", "/api/inbox/accept"), ("POST", "/api/inbox/accept-ready"), ("POST", "/api/inbox/dismiss"),
    ("POST", "/api/inbox/dismiss-all"), ("POST", "/api/inbox/rematch"), ("POST", "/api/inbox/remove"), ("POST", "/api/inbox/skip"),
    ("GET", "/api/slskd"), ("POST", "/api/slskd/search"), ("DELETE", "/api/slskd/blocklist"),
    ("DELETE", "/api/slskd/jobs/{job_id}"), ("POST", "/api/slskd/jobs/{job_id}/cancel"),
    ("GET", "/api/slskd/jobs/{job_id}/candidates/{index}/folder"), ("POST", "/api/slskd/jobs/{job_id}/import"),
    ("POST", "/api/slskd/jobs/{job_id}/next"), ("POST", "/api/slskd/jobs/{job_id}/pick"),
    # Undo
    ("GET", "/api/activity"), ("GET", "/api/activity/page"), ("POST", "/api/activity/{entry_id}/undo"),
})

TagValueIn = str | list[str] | None
MAX_PATH_CHARS = 4096  # longer than any real path (Linux allows 4096 bytes)


class ArtInfo(BaseModel):
    hash: str  # SHA-256 of the image: identical covers share one URL, so they load once
    width: int | None = None
    height: int | None = None
    file: str | None = None  # not inside the song: this picture in its folder (cover.jpg…), core/foldercovers.py


class TrackOut(BaseModel):
    path: str
    name: str
    format: str | None = None
    tags: dict[str, list[str]] = {}
    duration: float | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    channels: int | None = None
    bits: int | None = None  # bit depth
    codec: str | None = None  # inside an .m4a or .wma (ALAC/AAC, WMA Lossless)
    mtime: int | None = None  # changes whenever the file does (used to refresh cover art)
    art: ArtInfo | None = None  # embedded cover, if any
    error: str | None = None  # set if the file couldn't be read
    partial: bool = False  # from the search index: long/technical tags left out (editor reloads)


class Crumb(BaseModel):
    name: str
    path: str


class FolderOut(BaseModel):
    name: str
    path: str
    folders: int | None = None  # subfolders inside it (None if unreadable)
    tracks: int | None = None  # audio files directly inside it


class BrowseOut(BaseModel):
    path: str
    name: str
    breadcrumbs: list[Crumb]
    folders: list[FolderOut]
    skipped: int = 0  # items whose names aren't valid UTF-8
    tracks: list[TrackOut]


class ClauseOut(BaseModel):
    key: str
    label: str
    values: list[str]


class SearchInfo(BaseModel):
    query: str
    words: list[str]
    clauses: list[ClauseOut]
    total: int  # all matches; ``tracks`` holds the first ``limit``
    indexing: bool  # the first scan of the library is still running
    indexed: int  # files in the index so far


class SearchOut(BrowseOut):
    search: SearchInfo


MAX_PATHS_PER_REQUEST = 1000  # the UI sends bigger jobs in batches
# Audio types for the in-browser player, by extension (only Codetta's audio files are served).
STREAM_TYPES = {
    ".flac": "audio/flac", ".mp3": "audio/mpeg", ".mp2": "audio/mpeg", ".m4a": "audio/mp4", ".m4b": "audio/mp4",
    ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg", ".spx": "audio/ogg", ".wav": "audio/wav",
    ".aif": "audio/aiff", ".aiff": "audio/aiff", ".aifc": "audio/aiff", ".wma": "audio/x-ms-wma",
    ".wv": "audio/x-wavpack", ".dsf": "audio/x-dsf", ".tta": "audio/x-tta",
    ".ape": "audio/x-ape", ".mpc": "audio/x-musepack", ".mp+": "audio/x-musepack", ".dff": "audio/x-dff",
}
MAX_IDENTIFY = 200  # files fingerprinted in one request (each takes a moment to decode)
MAX_ORGANIZE = 5000  # files planned/moved in one request
MAX_IN_PARTS = 1_000_000  # files listed for a job that's then done a part at a time


def _unique(paths: list[str]) -> list[str]:
    """Drop repeated paths (keeping order), so a file is never processed twice."""
    return list(dict.fromkeys(paths))


class FolderCoversIn(BaseModel):
    paths: list[Annotated[str, Field(max_length=MAX_PATH_CHARS)]] = Field(max_length=200)


class UpdateIn(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=MAX_PATHS_PER_REQUEST)
    # Tag name -> new value(s). null, "" or [] removes the tag.
    changes: dict[str, TagValueIn] = Field(max_length=200)
    # Pasting copied tags: tags this song's format can't store (an MP3 or WAV has no "encoder" tag) are
    # left out and listed in ``skipped``, instead of failing the whole song.
    skip_unsupported: bool = False


class UpdateResult(BaseModel):
    path: str
    ok: bool
    error: str | None = None
    track: TrackOut | None = None
    skipped: list[str] = []  # with skip_unsupported: tags this file's format can't store


class PresetOut(BaseModel):
    name: str
    slug: str
    description: str
    tags: dict[str, list[str]]


class PresetIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=1000)
    tags: dict[str, str | list[str]] = Field(default={}, max_length=200)
    # When editing, the preset's name before the edit (handles renames).
    previous_name: str | None = Field(default=None, max_length=100)


class ApplyIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # apply to these files...
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or to every audio file in this folder
    recursive: bool = False
    mode: Literal["fill", "overwrite"] = "fill"
    dry_run: bool = True  # preview by default; send false to actually write


class ApplyResultOut(BaseModel):
    path: str
    applied: dict[str, list[str]]
    kept_existing: list[str]
    unsupported: list[str]
    error: str | None = None


class OrganizeIn(BaseModel):
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # these files...
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or the audio files in this folder
    recursive: bool = False  # ...and its subfolders
    pattern: str | None = Field(default=None, max_length=10_000)  # None: the saved pattern (a whole Picard script fits)
    library: str | None = Field(default=None, max_length=255)  # target library root for files outside a library
    pattern_revision: str | None = Field(default=None, max_length=64)  # saved patterns shown in a preview


class AutoActionsIn(BaseModel):
    actions: list[str] = Field(default=[], max_length=50)


class TaggerScriptIn(BaseModel):
    name: str = Field(default="", max_length=80)
    script: str = Field(max_length=10_000)
    on: bool = True


class TaggerScriptsIn(BaseModel):
    scripts: list[TaggerScriptIn] = Field(default=[], max_length=20)


class TaggerRunIn(BaseModel):
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # these files...
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or the audio files in this folder
    recursive: bool = False
    # A folder too big for one request: where in it to start. The answer's ``next`` is where to go on.
    start: int | None = Field(default=None, ge=0)
    dry_run: bool = True


class ArtistRuleIn(BaseModel):
    match: str = Field(default="", max_length=200)
    replace: str = Field(default="", max_length=200)
    mode: Literal["contains", "starts", "exact", "regex"] = "contains"
    target: Literal["tag", "folder"] = "tag"
    on: bool = True


class ArtistRulesIn(BaseModel):
    rules: list[ArtistRuleIn] = Field(default=[], max_length=500)


class ArtistRulesImportIn(BaseModel):
    script: str = Field(max_length=100_000)


class ArtistRulesRunIn(BaseModel):
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)
    recursive: bool = False
    dry_run: bool = True


class MatchingIn(BaseModel):
    confidence: Literal["strict", "balanced", "relaxed"]


class InboxSettingsIn(BaseModel):
    folder: str = Field(max_length=1000)
    library: str = Field("", max_length=255)
    auto: bool = False
    organize: bool = True
    watch: bool = False
    genres: bool = False  # write the community genres with every match


class NotificationsReadIn(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=500)  # None: all


class NotificationChoicesIn(BaseModel):
    on: dict[Literal["inbox", "soulseek", "problem"], bool] = Field(default={}, max_length=10)


class InboxActionIn(BaseModel):
    key: str = Field(max_length=2000)
    release: str | None = Field(default=None, max_length=500)  # file with this release instead of the found one
    recordings: dict[str, list[str]] = Field(default={}, max_length=MAX_PATHS_PER_REQUEST)
    tagged: bool = False  # the review dialog just wrote the tags, as chosen there: don't write them again
    replace: bool = False  # it takes the place of the copy already in the library, which is set aside


class SlskdSettingsIn(BaseModel):
    url: str = Field("", max_length=500)
    api_key: str | None = Field(default=None, max_length=500)  # None: keep the saved key
    review: bool = True
    choose: bool = True  # pick the source before anything downloads
    lossless_only: bool = False
    min_bitrate: int = Field(320, ge=0, le=3000)
    search_seconds: int = Field(20, ge=5, le=120)


class LidarrSettingsIn(BaseModel):
    url: str = Field("", max_length=500)
    api_key: str | None = Field(default=None, max_length=500)  # None: keep the saved key
    names: Literal["auto", "codetta"] = "auto"


class SubsonicSettingsIn(BaseModel):
    enabled: bool
    transcode: bool | None = None  # convert songs when an app asks (None: keep as it is)
    format: Literal["mp3", "opus", "aac"] | None = None


class ListenBrainzIn(BaseModel):
    token: str | None = Field(default=None, max_length=200)  # None: keep it; "" removes it
    url: str | None = Field(default=None, max_length=500)  # server address; None: keep it; the owner's to set


class PlayedIn(BaseModel):
    path: str = Field(..., min_length=1, max_length=MAX_PATH_CHARS)


class QueueIn(BaseModel):
    """What Codetta's own player is playing, saved so another device (or this one, later) can pick it up."""
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # the queue, in playing order
    current: int = Field(0, ge=0, le=MAX_PATHS_PER_REQUEST)  # which of them is playing
    position: float = Field(0, ge=0, le=86_400)  # seconds into it
    device: str = Field("", max_length=60)  # "Codetta on iPhone"
    playing: bool | None = None  # sounding right now, for "now playing" in dashboards; None: it didn't say


class AudioMuseSettingsIn(BaseModel):
    url: str = Field("", max_length=500)
    token: str | None = Field(default=None, max_length=500)  # None: keep the saved token


class QuietIn(BaseModel):
    """Where an album's plays go (its ID, as Home and music apps know it). Each left out stays as it is:
    ``send`` to ListenBrainz, ``lastfm`` to Last.fm, ``count`` in Codetta's own plays and Stats, and
    ``track``: false leaves no trace of it at all (none of those, and no "now playing")."""
    album: str = Field(min_length=3, max_length=400, pattern=r"^a-[A-Za-z0-9_-]+$")
    send: bool | None = None
    lastfm: bool | None = None
    count: bool | None = None
    track: bool | None = None


class LastfmAppIn(BaseModel):
    """The Last.fm API account (last.fm/api/account/create): both empty removes it."""
    key: str = Field("", max_length=64)
    secret: str = Field("", max_length=64)


class AutoplayIn(BaseModel):
    seeds: list[str] = Field(default_factory=list, max_length=20)  # recently played, oldest first
    avoid: list[str] = Field(default_factory=list, max_length=2000)  # already played or queued
    n: int = Field(10, ge=1, le=30)
    mode: Literal["mix", "audiomuse", "artist", "genre"] = "mix"  # how to pick (core/autoplay.py MODES)


class MediaServerSettingsIn(BaseModel):
    kind: Literal["subsonic", "jellyfin", "emby", "plex", "lyrion"] = "subsonic"
    url: str = Field("", max_length=500)
    username: str = Field("", max_length=200)
    password: str | None = Field(default=None, max_length=500)  # None: keep the saved one
    token: str | None = Field(default=None, max_length=500)  # None: keep the saved one


class DashboardIn(BaseModel):
    """The dashboard address (routes/dashboard.py): on or off, or a new key."""
    on: bool
    new_key: bool = False


class SlskdSearchIn(BaseModel):
    query: str = Field(min_length=2, max_length=300)
    upgrade: str = Field("", max_length=2000)  # a library folder this download should replace


class SlskdNextIn(BaseModel):
    block: bool = True  # blocklist the folder that came (else just try the next one)


class SlskdImportIn(BaseModel):
    release: str | None = Field(default=None, max_length=500)  # file with this release instead of the found one
    recordings: dict[str, list[str]] = Field(default={}, max_length=MAX_PATHS_PER_REQUEST)
    tagged: bool = False  # the review dialog just wrote the tags, as chosen there: don't write them again


REPLACE_FIELDS = ("title", "artist", "album", "albumartist", "genre", "composer", "comment", "label", "grouping")


class ReplayGainIn(BaseModel):
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # these files...
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or this folder (and its subfolders)
    mode: Literal["album", "track"] = "album"  # album: each album folder together; track: each on its own
    dry_run: bool = True


class FromNamesIn(BaseModel):
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # these files...
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or the audio files in this folder
    pattern: str = Field("", max_length=300)  # "": Codetta suggests one
    keep_existing: bool = True  # tags that already have a value stay as they are
    underscores: bool | None = None  # "_" in names means a space (None: Codetta decides, from the names)
    dry_run: bool = True


class TracklistIn(BaseModel):
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # these files...
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or the audio files in this folder
    text: str = Field(min_length=1, max_length=50_000)  # the pasted tracklist
    artist_first: bool | None = None  # lines start with the artist; None: Codetta works it out
    numbers: bool = True  # also set track (and disc) numbers
    dry_run: bool = True


class CoverExportIn(BaseModel):
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # these files...
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or this folder (and its subfolders)
    name: Literal["cover", "folder", "front"] = "cover"  # cover.jpg, folder.jpg or front.jpg
    replace: bool = False  # replace an image file of that name that's already there
    strip: bool = False  # then take the cover out of each song that shows the saved file (smaller files)
    dry_run: bool = True


class PrefsIn(BaseModel):
    prefs: dict[str, str | None] = Field(max_length=40)  # name -> value (None: back to the default)


class GenreNoteIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=300)
    text: str | None = Field(None, max_length=6000)  # None = unchanged, "" = remove it; the store keeps 5,000 at most
    wiki: bool | None = None  # show Wikipedia's text instead of yours (yours is kept)


class AcoustIDKeyIn(BaseModel):
    key: str = Field("", max_length=200)  # empty = forget it


class AcoustIDLinkIn(BaseModel):
    return_url: str = Field("", max_length=2000)  # where acoustid.org sends the person back to


class DiscogsTokenIn(BaseModel):
    token: str = Field("", max_length=200)  # "": forget the saved token


class ReplaceIn(BaseModel):
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # these files...
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or the audio files in this folder
    find: str = Field(min_length=1, max_length=200)
    replace: str = Field("", max_length=500)
    fields: list[str] | None = Field(default=None, max_length=40)  # None: the usual text fields
    regex: bool = False
    match_case: bool = False
    dry_run: bool = True


class FormatIn(BaseModel):
    """Fill a tag from a pattern ("Format value" in foobar2000 and Mp3tag): tag = pattern, per song."""
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # these files...
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or the audio files in this folder
    tag: str = Field(min_length=1, max_length=64)
    pattern: str = Field(min_length=1, max_length=2000)
    dry_run: bool = True


class MatchTagsIn(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=MAX_PATHS_PER_REQUEST)  # the tracks to change
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # match what this folder's other tracks share...
    track: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or this one track (None + None: the first track's folder)
    remove_extra: bool = True  # also remove album-wide tags the reference doesn't have
    dry_run: bool = True


class StarIn(BaseModel):
    paths: list[Annotated[str, Field(max_length=MAX_PATH_CHARS)]] = Field(min_length=1, max_length=MAX_PATHS_PER_REQUEST)
    on: bool = True


class FavouriteIn(BaseModel):
    """Favourite (or stop favouriting) an artist, by name, or an album, by its folder."""
    kind: Literal["artist", "album"]
    name: str = Field("", max_length=300)  # an artist
    folder: str = Field("", max_length=MAX_PATH_CHARS)  # an album
    on: bool = True


class GenreRenameIn(BaseModel):
    """Rename a genre on every song that has it (or merge it into another). ``dry_run``: only count."""
    name: str = Field(min_length=1, max_length=300)
    new_name: str = Field(max_length=300)
    dry_run: bool = True


class HeartsIn(BaseModel):
    """Which of these artists (by name), album folders and songs (paths) are favourites, for the hearts on screen."""
    artists: list[Annotated[str, Field(max_length=300)]] = Field(default=[], max_length=2000)
    folders: list[Annotated[str, Field(max_length=MAX_PATH_CHARS)]] = Field(default=[], max_length=200)
    songs: list[Annotated[str, Field(max_length=MAX_PATH_CHARS)]] = Field(default=[], max_length=2000)


class PlaylistIn(BaseModel):
    name: str = Field("", max_length=200)
    paths: list[Annotated[str, Field(max_length=MAX_PATH_CHARS)]] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)


class SmartIn(BaseModel):
    text: str = Field(..., max_length=256 * 1024)  # an .nsp file's text (core/smartplaylists.MAX_BYTES)
    file: str = Field("", max_length=255)  # the file's name, for the playlist's name when it has none
    name: str = Field("", max_length=200)  # its name from the editor (wins over one in the text)


class CueSplitIn(BaseModel):
    folder: str = Field(max_length=MAX_PATH_CHARS)
    cue: str = Field(max_length=500)  # the .cue file's name in that folder


class PlaylistFolderIn(BaseModel):
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # None: don't save playlists as files


class PlaylistFilesIn(BaseModel):
    paths: list[Annotated[str, Field(max_length=MAX_PATH_CHARS)]] = Field(min_length=1, max_length=500)


class SpotifySong(BaseModel):
    title: str = Field(max_length=500)
    artist: str = Field("", max_length=500)
    album: str = Field("", max_length=500)


class SpotifyPlaylist(BaseModel):
    name: str = Field("", max_length=200)
    tracks: list[SpotifySong] = Field(default=[], max_length=10_000)


class SpotifyImportIn(BaseModel):
    playlists: list[SpotifyPlaylist] = Field(min_length=1, max_length=500)
    preview: bool = True


class PlaylistChangeIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    add: list[Annotated[str, Field(max_length=MAX_PATH_CHARS)]] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)
    remove: list[Annotated[str, Field(max_length=MAX_PATH_CHARS)]] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # every copy of these songs
    # The same songs in a new order (dragged on the page). Refused when the playlist changed meanwhile.
    order: list[Annotated[str, Field(max_length=MAX_PATH_CHARS)]] | None = Field(default=None, max_length=10_000)


class WipeIn(BaseModel):
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # these files...
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or the audio files in this folder
    dry_run: bool = True


class ActionRunIn(BaseModel):
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # these files...
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or the audio files in this folder
    options: dict[str, Annotated[str, Field(max_length=100)]] = Field(default={}, max_length=10)  # the action's choices
    dry_run: bool = True


class PluginToggleIn(BaseModel):
    enabled: bool


class LibraryCareIn(BaseModel):
    mode: Literal["off", "tags", "full"] | None = None
    paused: bool | None = None


class LibraryCareIgnoreIn(BaseModel):
    folder: str = Field("", max_length=MAX_PATH_CHARS)
    ignore: bool = True
    all: bool = False  # every album that needs you


class LibraryCareFolderIn(BaseModel):
    folder: str = Field(max_length=MAX_PATH_CHARS)


class ImportDoneIn(BaseModel):
    batch: str = Field(max_length=40)
    paths: list[Annotated[str, Field(max_length=MAX_PATH_CHARS)]] = Field(max_length=10_000)
    to: str | None = Field(None, max_length=MAX_PATH_CHARS)  # a quick import: the folder it went into


class EditionPrefsIn(BaseModel):
    original_year: bool | None = None
    format: Literal["any", "digital", "cd", "vinyl"] | None = None
    country: str | None = Field(None, max_length=2)
    avoid_deluxe: bool | None = None
    store: str | None = Field(None, max_length=2)  # the iTunes store; "" = the preferred country's
    artist_names: Literal["credited", "standard", "language"] | None = None
    artist_language: str | None = Field(None, max_length=6)  # "en", "ja", "pt_BR"


class TrashIn(BaseModel):
    ids: list[Annotated[str, Field(max_length=20)]] = Field(min_length=1, max_length=500)
    confirm: int | None = None  # deleting for good: how many files you typed (must match)


class FilesIn(BaseModel):
    paths: list[Annotated[str, Field(max_length=MAX_PATH_CHARS)]] = Field(min_length=1, max_length=MAX_PATHS_PER_REQUEST)


class FilesMoveIn(FilesIn):
    to: str = Field(max_length=MAX_PATH_CHARS)  # a folder in the library ("" = the top)


class FileRenameIn(BaseModel):
    path: str = Field(min_length=1, max_length=MAX_PATH_CHARS)
    name: str = Field(min_length=1, max_length=255)


class FolderNewIn(BaseModel):
    parent: str = Field("", max_length=MAX_PATH_CHARS)  # "" = the top of the library
    name: str = Field(min_length=1, max_length=255)


class FolderRenameIn(BaseModel):
    path: str = Field(min_length=1, max_length=MAX_PATH_CHARS)
    name: str = Field(min_length=1, max_length=255)


class HealthSettingsIn(BaseModel):
    enabled: bool | None = None  # the whole feature; None: leave as is
    disabled: list[str] | None = Field(default=None, max_length=100)  # check ids switched off; None: leave as is


class HealthIgnoreAllIn(BaseModel):
    category: str = Field("all", max_length=20)


class HealthIssueIn(BaseModel):
    id: str = Field(pattern=r"^[0-9a-f]{12}$")
    ignore: bool = True


class HealthFixIn(BaseModel):
    id: str = Field(pattern=r"^[0-9a-f]{12}$")
    # Duplicates: the copy to keep of each group, when not the one Codetta picked.
    keep: list[Annotated[str, Field(max_length=MAX_PATH_CHARS)]] | None = Field(None, max_length=100)


class SlskdPickIn(BaseModel):
    index: int = Field(ge=0, le=100)
    files: list[Annotated[str, Field(max_length=500)]] | None = Field(default=None, max_length=2000)  # only these (file names)


class PatternIn(BaseModel):
    pattern: str = Field(max_length=10_000)
    libraries: dict[str, str] | None = None  # library name -> pattern, when saving Organize's settings


class PatternExampleIn(PatternIn):
    library: str = Field(default="", max_length=300)  # show the example inside this library


class ConnectionsIn(BaseModel):
    enabled: dict[str, bool] = Field(default={}, max_length=50)  # connection id -> on/off


class PushSettingsIn(BaseModel):
    service: Literal["ntfy", "gotify", "webhook"] = "ntfy"
    url: str = Field("", max_length=2000)
    topic: str = Field("", max_length=300)  # ntfy: a topic name, or its whole address (https://ntfy.sh/mytopic)
    token: str | None = Field(None, max_length=500)  # None keeps the saved one, "" removes it
    link: str = Field("", max_length=500)
    kinds: list[str] | None = Field(None, max_length=10)


class MBTarget(BaseModel):
    paths: list[str] = Field(default=[], max_length=MAX_PATHS_PER_REQUEST)  # these files...
    folder: str | None = Field(default=None, max_length=MAX_PATH_CHARS)  # ...or the audio files directly in this folder (one album)
    ticket: str = Field("", max_length=64)  # the page's own random name for this request, to stop it by


class MBStopIn(BaseModel):
    tickets: list[str] = Field(max_length=20)


class MBSearchIn(MBTarget):
    album: str = Field("", max_length=500)
    artist: str = Field("", max_length=500)
    release: str = Field("", max_length=500)  # a release link or ID instead of a search
    # "auto": MusicBrainz first, falling back to other enabled catalogs when it has nothing good;
    # "all": query MusicBrainz and every other enabled catalog together; or one specific source only.
    source: Literal["auto", "all", "musicbrainz", "deezer", "itunes", "discogs"] = "auto"


class MBProposalIn(MBTarget):
    release: str = Field("", max_length=500)  # empty with refresh: the release the files are tagged with
    pairs: dict[str, str | None] = Field(default={}, max_length=MAX_PATHS_PER_REQUEST)  # path -> track id (None: skip)
    fields: list[str] | None = Field(default=None, max_length=200)  # None: the default set
    genres: bool = False  # the default set, with the community genres (the Inbox's setting)
    # From Identify by sound: recording IDs heard in each file (pairs files exactly).
    recordings: dict[str, list[str]] = Field(default={}, max_length=MAX_PATHS_PER_REQUEST)
    mode: Literal["overwrite", "fill"] = "overwrite"  # fill: only tags that are empty now
    cover: Literal["missing", "all", "none"] = "missing"
    cover_image: str = Field("", pattern=r"^\d{0,20}$")  # a Cover Art Archive image instead of the release's front
    # Refresh: the files' own release, fetched again; only what changed on MusicBrainz since
    # Codetta last wrote it, and never tags changed by hand since then unless replace_hand.
    refresh: bool = False
    replace_hand: bool = False
    fresh: bool = False  # refresh: ask MusicBrainz again rather than reuse its answer from a moment ago


# --- App ----------------------------------------------------------------------------


def _is_public_address(host: str) -> bool:
    """True for internet addresses. Home networks, Tailscale (100.64.0.0/10 and
    fd7a:115c:a1e0::/48), loopback and link-local are not public."""
    import ipaddress

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False  # e.g. "testclient" or a Unix socket: not an internet peer
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global


def _to_track_out(rel: str, meta: TrackMetadata, mtime: int | None = None) -> TrackOut:
    return TrackOut(
        path=rel,
        name=rel.rsplit("/", 1)[-1],
        format=meta.format,
        tags=meta.tags,
        duration=meta.duration,
        bitrate=meta.bitrate,
        sample_rate=meta.sample_rate,
        channels=meta.channels,
        mtime=mtime,
    )


def _to_preset_out(lo: Preset) -> PresetOut:
    return PresetOut(name=lo.name, slug=lo.slug, description=lo.description, tags=lo.tags)


def _exists(store: PresetStore, name: str) -> bool:
    try:
        store.get(name)
        return True
    except PresetNotFoundError:
        return False
    except PresetError:
        return True  # a file exists under that name, even if it's broken


# --- Activity log messages ------------------------------------------------------------


def _name(rel: str) -> str:
    return rel.rsplit("/", 1)[-1]


ACTIVITY_VALUE_CHARS = 160  # long values (lyrics) are shortened in the log; undo keeps the full text


def _join(values: list[str]) -> str:
    text = " ".join("; ".join(values).split())  # one line
    return text if len(text) <= ACTIVITY_VALUE_CHARS else text[: ACTIVITY_VALUE_CHARS - 1].rstrip() + "…"


def _log_edit(activity: ActivityLog, changes: dict, results: list[UpdateResult], before: dict, undo: dict | None = None) -> None:
    ok = [r for r in results if r.ok]
    failed = [r for r in results if not r.ok]
    keys = list(changes)
    diff = []
    for key in keys:
        olds = {_join(before[r.path].get(key, [])) for r in ok if r.path in before}
        new = _join(ok[0].track.tags.get(key, [])) if ok else ""
        old = olds.pop() if len(olds) == 1 else ("various" if olds else "")
        diff.append({"key": key, "old": old, "new": new})
    field_list = ", ".join(keys[:4]) + (f" +{len(keys) - 4} more" if len(keys) > 4 else "")
    target = _name(results[0].path) if len(results) == 1 else f"{len(results)} tracks"
    if not failed:
        message = f"Edited {field_list} on {target}"
    elif not ok:
        message = f"Couldn't edit {target}"
    else:
        message = f"Edited {field_list} on {len(ok)} of {len(results)} tracks"
    activity.add(
        "edit", message, ok=not failed,
        files=[r.path for r in results], changes=diff if ok else [],
        errors=[{"path": r.path, "error": r.error or ""} for r in failed],
        undo=undo,
    )


def _log_art(activity: ActivityLog, adding: bool, art, had_art: int, results: list[UpdateResult], undo: dict | None = None) -> None:
    ok = [r for r in results if r.ok]
    failed = [r for r in results if not r.ok]
    target = _name(results[0].path) if len(results) == 1 else f"{len(ok)} tracks"
    if adding:
        verb = "Replaced" if had_art else "Added"
        detail = ""
        if art is not None:
            size = f"{art.width}×{art.height} " if art.width and art.height else ""
            detail = f" ({size}{art.mime.split('/')[-1].upper()}, {max(1, len(art.data) // 1024)} KB)"
        message = f"{verb} album art on {target}{detail}" if ok else f"Couldn't set album art on {_name(results[0].path) if len(results) == 1 else f'{len(results)} tracks'}"
    else:
        message = f"Removed album art from {target}" if ok else "Couldn't remove album art"
    activity.add(
        "art", message, ok=not failed,
        files=[r.path for r in results],
        errors=[{"path": r.path, "error": r.error or ""} for r in failed],
        undo=undo,
    )


def _log_preset(activity: ActivityLog, name: str, mode: str, results: list[ApplyResultOut], undo: dict | None = None) -> None:
    changed = [r for r in results if not r.error and r.applied]
    failed = [r for r in results if r.error]
    keys = sorted({k for r in changed for k in r.applied})
    diff = [{"key": k, "old": "", "new": _join(changed[0].applied[k]) if len(changed) == 1 and k in changed[0].applied else "set"} for k in keys]
    how = "filled empty tags" if mode == "fill" else "overwrote tags"
    message = f"Applied preset “{name}” to {len(changed)} of {len(results)} files ({how})"
    activity.add(
        "preset", message, ok=not failed,
        files=[r.path for r in changed], changes=diff,
        errors=[{"path": r.path, "error": r.error or ""} for r in failed],
        undo=undo,
    )


def _log_musicbrainz(activity: ActivityLog, release: dict, files: list[dict], results: list[dict],
                     covers: bool, undo: dict | None, refresh: bool = False, catalog: dict | None = None) -> None:
    ok = [r for r in results if r["ok"]]
    failed = [r for r in results if not r["ok"]]
    changed = {f["path"]: f["changes"] for f in files if f["path"] in {r["path"] for r in ok}}
    keys = list(dict.fromkeys(k for ch in changed.values() for k in ch))
    diff = []
    for key in keys:
        news = {_join(ch[key]["new"]) for ch in changed.values() if key in ch}
        olds = {_join(ch[key]["old"]) for ch in changed.values() if key in ch}
        diff.append({"key": key, "old": olds.pop() if len(olds) == 1 else "various",
                     "new": news.pop() if len(news) == 1 else "set per track"})
    if covers:
        diff.append({"key": "cover art", "old": "", "new": "from the Cover Art Archive"})
    detail = " · ".join(p for p in (release.get("date", "")[:4], release.get("formats"), release.get("country")) if p)
    what = f"“{release.get('title')}” by {release.get('artist')}" + (f" ({detail})" if detail else "")
    target = _name(ok[0]["path"]) if len(ok) == 1 else f"{len(ok)} tracks"
    if not ok:
        message = f"Couldn't update from MusicBrainz: {what}" if refresh else f"Couldn't tag from MusicBrainz: {what}"
    elif failed:
        message = (f"Updated {len(ok)} of {len(results)} tracks from MusicBrainz: {what}" if refresh
                   else f"Tagged {len(ok)} of {len(results)} tracks from MusicBrainz: {what}")
    else:
        message = f"Updated {target} from MusicBrainz: {what}" if refresh else f"Tagged {target} from MusicBrainz: {what}"
    extra = {"release": release.get("id")}
    if catalog:
        extra["catalog"] = catalog
    activity.add(
        "musicbrainz", message, ok=not failed,
        files=[r["path"] for r in results], changes=diff if ok else [],
        errors=[{"path": r["path"], "error": r["error"] or ""} for r in failed],
        undo=undo, extra=extra,
    )


class MixLengthIn(BaseModel):
    """How long a mix is: ``songs`` (500: as many as fit), or about ``minutes``."""
    songs: int | None = Field(None, ge=5, le=500)
    minutes: int | None = Field(None, ge=0, le=1440)


class MixesIn(BaseModel):
    """Settings → Listening → Mixes (each person's own). ``zone``: the browser's time zone ("Europe/London"),
    so "morning" is the listener's morning, daylight saving and all; ``tz``: its offset from UTC in minutes
    (what pages sent before, used when there's no zone)."""
    on: bool | None = None
    apps: bool | None = None
    off: list[Annotated[str, Field(max_length=20)]] | None = Field(None, max_length=30)
    tz: int | None = Field(None, ge=-840, le=840)
    zone: str | None = Field(None, max_length=64)
    length: MixLengthIn | None = None


class CustomMixIn(BaseModel):
    """A mix of one's own (Make a mix): what goes in and how it's picked. See core/mixes.Recipe."""
    slot: int | None = Field(None, ge=1, le=3)
    name: str = Field("", max_length=60)
    decades: list[int] = Field([], max_length=30)
    years: list[int] | None = Field(None, min_length=2, max_length=2)
    genres: list[Annotated[str, Field(max_length=200)]] = Field([], max_length=50)
    artists: list[Annotated[str, Field(max_length=80)]] = Field([], max_length=50)
    artist_names: list[Annotated[str, Field(max_length=300)]] = Field([], max_length=50)
    libraries: list[Annotated[str, Field(max_length=200)]] = Field([], max_length=50)
    exclude_libraries: list[Annotated[str, Field(max_length=200)]] = Field([], max_length=50)
    bpm: list[Annotated[int, Field(ge=0, le=999)]] | None = Field(None, min_length=2, max_length=2)
    favour: Literal["standard", "only", "none"] = "standard"
    fresh: Literal["day", "week", "month"] = "week"
    length: MixLengthIn = MixLengthIn(songs=50)
    on: bool = True
