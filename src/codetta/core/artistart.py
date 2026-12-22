"""Artist pictures, shown next to artist names and in the artist menu.

Where a picture comes from, in order:

1. **The artist's own folder**: ``artist.jpg`` (or .png/.webp), the name Navidrome,
   Jellyfin, Emby and Kodi use, then ``folder.jpg``/``poster.jpg``. Always, offline too.
2. **Around their albums** (``picture_folders``), whatever the folders are called: ``artist.jpg``
   in the folder that holds their albums (``FLAC/Artist``, ``R/Radiohead``, ``Beatles, The``),
   then inside an album folder. Where Navidrome looks, too.
3. **Deezer**, only while the Deezer connection is on: the artist's picture from Deezer's
   catalogue, found by name (the same name with the most fans, so a tiny namesake
   doesn't win). Downloaded once and kept in ``artist-art/`` in the config folder; an
   artist Deezer has no picture for is remembered for a week, so it isn't asked again
   every time the page shows them.

With none of them, the page draws the artist's initials instead.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path

from codetta.core.atomicwrite import atomic_write
from codetta.core.catalogs import DeezerBusy, deezer_artist
from codetta.core.index import sfold
from codetta.core.library import is_library_folder, is_special

DISC_FOLDER = re.compile(r"^(?:cd|dis[ck]|side)(?:[\s._-]*\d{1,2}|[\s._-]+[A-Z])\b", re.IGNORECASE)
MAX_ALBUM_FOLDERS = 10  # album folders looked in for one artist (a music app asks for every artist at once)
LOCAL_NAMES = ("artist", "folder", "poster")
LOCAL_EXTS = (".jpg", ".jpeg", ".png", ".webp")
MISS_SECONDS = 7 * 24 * 3600  # how long "Deezer has no picture" is believed
BUSY_SECONDS = 300  # after Deezer says it's busy (over quota), leave it alone this long
MAX_CACHE_FILES = 5000


def _sniff(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def picture_folders(cat) -> dict[str, list[str]]:
    """Where each artist's own ``artist.jpg`` may be, by the name's search form: the folder above their
    albums, then the album folders. A folder above counts only when it's theirs (named after them, or
    more of the albums in it are theirs than anyone else's), and an album folder only when the album is
    theirs alone, so a guest never gets the host's face. ``cat``: the music catalogue (core/subsonic.py)."""
    above: dict[str, Counter] = defaultdict(Counter)  # folder -> how many albums each artist has in it
    inside: dict[str, list[str]] = defaultdict(list)
    for album in cat.albums.values():
        folders: dict[str, None] = {}
        for folder in dict.fromkeys(cat.songs[sid].path.rpartition("/")[0] for sid in album.songs):
            parts = folder.split("/") if folder else []
            if len(parts) > 1 and DISC_FOLDER.match(parts[-1]):
                parts.pop()  # Artist/Album/CD1
            if parts and not is_special(parts[0]):
                folders["/".join(parts)] = None
        for parent in {f.rsplit("/", 1)[0] for f in folders if "/" in f}:
            above[parent].update(set(album.artist_ids))
        if len(set(album.artist_ids)) == 1:
            inside[album.artist_ids[0]].extend(folders)
    names: dict[str, set[str]] = defaultdict(set)
    for a, artist in cat.artists.items():
        names[sfold(artist.name)].add(a)
    theirs: dict[str, list[str]] = defaultdict(list)
    for folder, counts in above.items():
        top = counts.most_common(2)
        leader = top[0][0] if top and (len(top) == 1 or top[0][1] > top[1][1]) else None
        named = names.get(sfold(folder.rsplit("/", 1)[-1]))  # named after an artist: theirs, whoever else is in it
        for a in named or ({leader} if leader else ()):
            theirs[a].append(folder)
    out: dict[str, list[str]] = {}
    for a, artist in cat.artists.items():
        found = theirs.get(a, []) + inside.get(a, [])[:MAX_ALBUM_FOLDERS]
        if found:
            out.setdefault(sfold(artist.name), []).extend(found)
    return out


class ArtistArt:
    def __init__(self, music_dir: Path, cache_dir: Path, deezer_on: Callable[[], bool],
                 fetch_json: Callable[[str], object], fetch_image: Callable[[str], bytes | None],
                 folders_of: Callable[[str], list[str]] | None = None) -> None:
        self.music_dir = music_dir
        self.cache_dir = cache_dir
        self.deezer_on = deezer_on
        self.fetch_json = fetch_json
        self.fetch_image = fetch_image
        self.folders_of = folders_of  # an artist's name -> the folders around their albums (picture_folders)
        self._locks: dict[str, threading.Lock] = {}
        self._busy_until = 0.0  # Deezer said it's busy: don't ask again before this
        self._guard = threading.Lock()

    def local(self, folder: str | None) -> tuple[bytes, str] | None:
        """``artist.jpg`` and friends in an artist folder (top-level, or directly inside a
        mounted/linked library folder)."""
        if not folder or "\\" in folder or "\x00" in folder:
            return None
        parts = folder.split("/")
        if len(parts) > 2 or any(not p or p in (".", "..") or p.startswith(".") or is_special(p) for p in parts):
            return None
        if len(parts) == 2 and not is_library_folder(self.music_dir / parts[0]):
            return None
        return self._read(folder, LOCAL_NAMES)

    def near_albums(self, name: str) -> tuple[bytes, str] | None:
        """``artist.jpg`` in the folder holding the artist's albums, or in one of the albums. Only that
        name: ``folder.jpg`` there is as likely an album's cover."""
        try:
            folders = self.folders_of(name) if self.folders_of else []
        except Exception:  # noqa: BLE001 - no catalogue yet: the other places still count
            return None
        return next((got for f in folders if (got := self._read(f, ("artist",)))), None)

    def _read(self, folder: str, stems: tuple[str, ...]) -> tuple[bytes, str] | None:
        base = self.music_dir / folder
        try:
            names = {e.name.lower(): e.name for e in os.scandir(base) if e.is_file(follow_symlinks=False)}
        except OSError:
            return None
        for stem in stems:
            for ext in LOCAL_EXTS:
                real = names.get(stem + ext)
                if real:
                    try:
                        data = (base / real).read_bytes()[:10_000_000]
                    except OSError:
                        continue
                    kind = _sniff(data)
                    if kind:
                        return data, kind
        return None

    def _key(self, name: str) -> str:
        return hashlib.sha1(sfold(name).encode()).hexdigest()[:20]

    def picture(self, name: str, folder: str | None = None) -> tuple[bytes, str] | None:
        """The artist's picture as (bytes, media type), or None (the page draws initials)."""
        found = self.local(folder) or self.near_albums(name)
        if found or not sfold(name):
            return found
        key = self._key(name)
        hit, miss = self.cache_dir / f"{key}.img", self.cache_dir / f"{key}.none"
        cached = self._cached(hit)
        if cached:
            return cached
        try:
            if time.time() - miss.stat().st_mtime < MISS_SECONDS:
                return None
        except OSError:
            pass
        if not self.deezer_on() or time.time() < self._busy_until:
            return None
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:  # two rows asking for the same artist download it once
            cached = self._cached(hit)  # another request may have fetched it meanwhile
            if cached:
                return cached
            try:
                data = self._deezer(name)
            except DeezerBusy:
                self._busy_until = time.time() + BUSY_SECONDS  # a music app syncing 800 artists won't keep the quota spent
                return None  # Deezer is busy or over quota: no answer is not "no picture"
            self._store(hit if data else miss, data or b"")
            kind = _sniff(data) if data else None
            return (data, kind) if data and kind else None

    def _cached(self, hit: Path) -> tuple[bytes, str] | None:
        try:
            data = hit.read_bytes()
        except OSError:
            return None
        kind = _sniff(data)
        if kind:
            return data, kind
        hit.unlink(missing_ok=True)  # broken (cut short, edited): fetch it again
        return None

    def _deezer(self, name: str) -> bytes | None:
        best = deezer_artist(self.fetch_json, name)
        if best is None:
            return None  # a different artist's face is worse than initials
        url = str(best.get("picture_medium") or best.get("picture_big") or "")
        # Deezer's stand-in for "no picture" has an empty image id: ".../images/artist//250x250..."
        if not url.startswith("https://") or "/artist//" in url:
            return None
        data = self.fetch_image(url)
        return data if data and _sniff(data) else None

    def _store(self, path: Path, data: bytes) -> None:
        try:
            atomic_write(path, data, sync=False)  # a cache: quick to fetch again, so no disk sync
            files = sorted(self.cache_dir.iterdir(), key=lambda p: p.stat().st_mtime)
            for old in files[:-MAX_CACHE_FILES]:
                old.unlink(missing_ok=True)
        except OSError:
            pass  # a picture not kept is fetched again next time; nothing breaks
