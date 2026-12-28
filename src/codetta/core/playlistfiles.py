"""Playlists as files, and playlists from elsewhere.

Saving: each playlist is written as an ``.m3u8`` file into a folder of the library you choose
(off until you pick one), with paths relative to that folder, so Navidrome, Jellyfin, Plex and
any other player that scans the music folder picks them up. Codetta only ever replaces or
removes files it wrote itself: they start with ``MARK`` and are listed in the settings file.

Reading: ``.m3u``/``.m3u8`` files already in the library (from another player, an old Winamp
folder...) can be imported as playlists. Paths can be relative, absolute (from another machine
or container: matched by their ending) or ``file://`` links.

Spotify: songs from a Spotify data export (artist, title, album) are matched against the
library by name (``SongMatcher``); what isn't there is listed, to copy or look for.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import tempfile
import threading
import unicodedata
import urllib.parse
from collections.abc import Callable, Iterable
from pathlib import Path

from codetta.core.atomicwrite import atomic_write

MARK = "#CODETTA"  # first line after #EXTM3U in every file Codetta writes
PLAYLIST_EXT = (".m3u", ".m3u8")
MAX_FILE_BYTES = 4 * 1024 * 1024  # a playlist file bigger than this isn't a playlist
PICTURE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")  # a picture beside a playlist file is its cover, as in Navidrome
MAX_FOUND = 500  # playlist files listed at most (a library with thousands has bigger problems)
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def file_name(name: str, taken: set[str]) -> str:
    """A file name for a playlist: no characters any system refuses, not hidden, not taken."""
    base = " ".join(_UNSAFE.sub(" ", name).split()).strip(". ")[:120] or "Playlist"
    out, n = f"{base}.m3u8", 2
    while out.casefold() in taken:
        out, n = f"{base} ({n}).m3u8", n + 1
    taken.add(out.casefold())
    return out


def m3u8_text(name: str, paths: Iterable[str], folder: str, info: Callable[[str], tuple[int, str] | None] = lambda p: None) -> str:
    """An extended M3U playlist with paths relative to ``folder`` (library-relative, "" = the top)."""
    lines = ["#EXTM3U", f"{MARK} wrote this from your playlist in Codetta: change it there, not here.",
             f"#PLAYLIST:{' '.join(name.split())}"]
    for path in paths:
        extinf = info(path)
        if extinf:
            seconds, label = extinf
            lines.append(f"#EXTINF:{seconds},{' '.join(label.split())}")
        lines.append(posixpath.relpath(path, folder or "."))
    return "\n".join(lines) + "\n"


def pictures_in(folder: Path) -> dict[str, str]:
    """The pictures in a folder, by the name they'd be the cover of ("rock" -> "Rock.jpeg")."""
    out: dict[str, str] = {}
    try:
        names = sorted(e.name for e in os.scandir(folder)
                       if e.name.lower().endswith(PICTURE_EXT) and not e.name.startswith(".") and e.is_file(follow_symlinks=False))
    except OSError:
        return out
    for name in names:
        out.setdefault(_stem(name), name)
    return out


def _stem(name: str) -> str:
    return unicodedata.normalize("NFC", posixpath.splitext(name)[0]).casefold()


def picture_beside(rel: str, root: Path) -> str | None:
    """The picture with a playlist file's name, next to it (library-relative)."""
    folder, name = posixpath.split(rel)
    found = pictures_in(root / folder).get(_stem(name))
    return posixpath.join(folder, found) if found else None


def written_by_codetta(text: str) -> bool:
    return MARK in text[:400]


def decode(data: bytes, name: str) -> str:
    """A playlist file's text: .m3u8 is UTF-8; plain .m3u is often the system's old code page."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252" if not name.lower().endswith(".m3u8") else "utf-8", errors="replace")


def parse(text: str) -> tuple[str | None, list[str]]:
    """(the #PLAYLIST name, if any; each entry as written)."""
    name, entries = None, []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            if line.upper().startswith("#PLAYLIST:"):
                name = line.split(":", 1)[1].strip() or None
            continue
        entries.append(line)
    return name, entries


def resolve_entries(entries: list[str], file_rel: str, exists: Callable[[str], bool],
                    known: Callable[[str], str | None] = lambda tail: None) -> tuple[list[str], list[str]]:
    """Library paths for a playlist's entries, and the entries that aren't in the library.

    ``file_rel`` is the playlist file's library path; ``known(tail)`` finds a song whose path ends
    with ``tail`` (for absolute paths written on another machine)."""
    here = posixpath.dirname(file_rel)
    found, missing = [], []
    for raw in entries:
        entry = raw
        if entry.lower().startswith("file://"):
            entry = urllib.parse.unquote(urllib.parse.urlparse(entry).path)
            if re.match(r"^/[A-Za-z]:/", entry):
                entry = entry[1:]  # file:///C:/Music/...
        elif "://" in entry:
            missing.append(raw)  # a web stream, not a file
            continue
        entry = unicodedata.normalize("NFC", entry.replace("\\", "/"))
        absolute = entry.startswith("/") or re.match(r"^[A-Za-z]:/", entry)
        path = None
        if not absolute:
            candidate = posixpath.normpath(posixpath.join(here, entry))
            if not candidate.startswith("../") and candidate != ".." and exists(candidate):
                path = candidate
        if path is None:
            parts = [p for p in entry.split("/") if p and p not in (".", "..") and not p.endswith(":")]
            for i in range(max(0, len(parts) - 4), len(parts) - 1):  # the last 4, 3, then 2 parts: Artist/Album/Song
                path = known("/".join(parts[i:]))
                if path:
                    break
        (found.append(path) if path else missing.append(raw))
    return found, missing


def find_files(root: Path, skip: Iterable[str] = (), ext: tuple[str, ...] = PLAYLIST_EXT) -> list[str]:
    """Playlist files in the library (library-relative), skipping hidden folders and ``skip``.
    ``ext``: which kind (smart playlists are ``.nsp``)."""
    skip = tuple(s.strip("/") + "/" for s in skip if s)
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith((".", "@", "#")))
        rel = os.path.relpath(dirpath, root).replace(os.sep, "/")
        rel = "" if rel == "." else rel
        if skip and (rel + "/").startswith(skip):
            dirnames[:] = []
            continue
        for f in sorted(filenames):
            if f.lower().endswith(ext) and not f.startswith("."):
                out.append(f"{rel}/{f}" if rel else f)
                if len(out) >= MAX_FOUND:
                    return out
    return out


# --- Matching songs by name (Spotify) ---------------------------------------------------------

_NON_WORD = re.compile(r"[^\w]+")
_VERSION = re.compile(r"\s+-\s+(?:\d{4}\s+)?(?:remaster(?:ed)?|digital(?:ly)? remaster(?:ed)?|mono|stereo|"
                      r"single version|album version|radio edit)\b.*$", re.IGNORECASE)
_BRACKETS = re.compile(r"\s*[(\[](?:feat\.?|ft\.?|featuring|with)\s[^)\]]*[)\]]|\s*[(\[][^)\]]*remaster[^)\]]*[)\]]",
                       re.IGNORECASE)
_ARTIST_SPLIT = re.compile(r"\s*(?:,|;|&|\bfeat\.?|\bft\.?|\bfeaturing|\bwith|\bx\b|\band\b)\s*", re.IGNORECASE)


def fold(text: str) -> str:
    if not text.isascii():
        text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(_NON_WORD.sub(" ", text.casefold()).split())


def title_key(title: str) -> str:
    """"Dreams - 2004 Remaster" and "Dreams (feat. X)" compare as "dreams"."""
    return fold(_BRACKETS.sub("", _VERSION.sub("", title)))


def artist_keys(artist: str) -> set[str]:
    return {fold(a) for a in _ARTIST_SPLIT.split(artist) if fold(a)}


class SongMatcher:
    """Finds a library song by artist and title (and album, to choose between versions)."""

    def __init__(self, tracks: Iterable[tuple[str, dict]]) -> None:
        self.by_title: dict[str, list[tuple[set[str], str, str]]] = {}
        for path, track in tracks:
            tags = track.get("tags") or {}
            titles = tags.get("title") or []
            if not titles:
                continue
            artists = set()
            for key in ("artist", "artists", "albumartist"):
                for v in tags.get(key) or []:
                    artists |= artist_keys(v)
            album = fold((tags.get("album") or [""])[0])
            self.by_title.setdefault(title_key(titles[0]), []).append((artists, album, path))

    def find(self, title: str, artist: str, album: str = "") -> str | None:
        candidates = self.by_title.get(title_key(title)) or []
        wanted = artist_keys(artist)
        fits = [(a, al, p) for a, al, p in candidates if wanted & a]
        if not fits:
            return None
        album = fold(album)
        fits.sort(key=lambda c: (c[1] != album, c[2]))  # the same album first, then a stable choice
        return fits[0][2]


# --- Saving playlists as files ------------------------------------------------------------------


class PlaylistFiles:
    """Where playlists are saved as files (``folder``, library-relative; None = off), which files
    Codetta wrote (playlist id -> file name), and which library files were imported (path -> id)."""

    def __init__(self, file: Path) -> None:
        self.file = file
        self.lock = threading.RLock()
        self.folder: str | None = None
        self.written: dict[str, str] = {}
        self.imported: dict[str, int] = {}
        self._pictures: tuple = (None, {})  # (folder, its time), and the pictures in it
        try:
            data = json.loads(file.read_text("utf-8"))
            if isinstance(data, dict):
                self.folder = data.get("folder") if isinstance(data.get("folder"), str) else None
                self.written = {str(k): v for k, v in (data.get("written") or {}).items() if isinstance(v, str)}
                self.imported = {k: v for k, v in (data.get("imported") or {}).items() if isinstance(v, int)}
        except (OSError, ValueError):
            pass

    def picture(self, root: Path, playlist) -> str | None:
        """The picture beside a playlist's saved file (library-relative): "Rock.jpeg" for "Rock.m3u8".
        By the playlist's name too: its file is "Rock (2).m3u8" when another player already has a "Rock"."""
        if self.folder is None:
            return None
        folder = root / self.folder if self.folder else root
        try:
            at = (str(folder), folder.stat().st_mtime_ns)
        except OSError:
            return None
        if self._pictures[0] != at:  # the folder is read again when something in it came or went
            self._pictures = (at, pictures_in(folder))
        for name in (self.written.get(str(playlist.id)), file_name(playlist.name, set())):
            found = self._pictures[1].get(_stem(name)) if name else None
            if found:
                return posixpath.join(self.folder, found)
        return None

    def save(self) -> None:
        with self.lock:
            atomic_write(self.file, json.dumps({"folder": self.folder, "written": self.written, "imported": self.imported}))

    def sync(self, root: Path, playlists: list, info: Callable[[str], tuple[int, str] | None] = lambda p: None) -> int:
        """Write every playlist into the folder (only files whose text changed), and remove files
        Codetta wrote for playlists that are gone or renamed. Returns how many files changed."""
        with self.lock:
            if self.folder is None:
                return 0
            folder = root / self.folder if self.folder else root
            folder.mkdir(parents=True, exist_ok=True)
            changed = 0
            taken: set[str] = set()
            try:  # names already used by files Codetta didn't write
                others = {e.name.casefold() for e in os.scandir(folder) if e.is_file()} - {n.casefold() for n in self.written.values()}
            except OSError:
                others = set()
            taken |= others
            wanted: dict[str, str] = {}
            for pl in playlists:
                name = file_name(pl.name, taken)
                wanted[str(pl.id)] = name
                text = m3u8_text(pl.name, pl.paths, self.folder, info)
                target = folder / name
                try:
                    if target.read_text("utf-8") == text:
                        continue
                except (OSError, UnicodeDecodeError):
                    pass
                _write(target, text)
                changed += 1
            for pid, name in self.written.items():
                if wanted.get(pid) != name and name.casefold() not in {n.casefold() for n in wanted.values()}:
                    target = folder / name
                    try:
                        if written_by_codetta(target.read_text("utf-8", errors="replace")):
                            target.unlink()
                            changed += 1
                    except OSError:
                        pass
            if wanted != self.written:
                self.written = wanted
                self.save()
            return changed

    def remove_all(self, root: Path) -> int:
        """Saving switched off: the files Codetta wrote go (anything else in the folder stays)."""
        with self.lock:
            gone = 0
            if self.folder is not None:
                folder = root / self.folder if self.folder else root
                for name in self.written.values():
                    try:
                        if written_by_codetta((folder / name).read_text("utf-8", errors="replace")):
                            (folder / name).unlink()
                            gone += 1
                    except OSError:
                        pass
            self.written = {}
            return gone


def _write(target: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".codetta-", suffix=".m3u8", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
