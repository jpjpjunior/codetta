"""The music library on disk: safe path handling and folder listing.

Everything the web UI asks for is a path *relative to the music folder*
(e.g. ``"Artist/Album/01 - Song.flac"``). ``Library.resolve`` turns that into
a real path and refuses anything that would escape the music folder, such as
``"../../etc/passwd"`` or an absolute path.
"""

from __future__ import annotations

import os
import re
import threading
import unicodedata
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from codetta.core.engine import SUPPORTED_EXTENSIONS


class LibraryPathError(ValueError):
    """A requested path is invalid or outside the music folder."""


@dataclass
class FolderListing:
    path: str  # relative to the library root, "" for the root itself
    folders: list[str] = field(default_factory=list)  # relative paths
    files: list[str] = field(default_factory=list)  # relative paths of audio files
    # Entries whose names aren't valid UTF-8 (e.g. from an old Windows zip).
    # They can't be shown or sent to the browser, so they're counted instead.
    skipped: int = 0


_WINDOWS = os.name == "nt"
INBOX = "@inbox"  # paths starting with this live in the inbox folder, outside the library
REPLACED = "@replaced"  # albums an upgrade replaced (kept in the config folder so it can be undone)
DELETED = "@deleted"  # "Recently deleted": files you deleted, kept in the config folder for 30 days
SPECIAL = (INBOX, REPLACED, DELETED)  # Codetta's own areas; any other "@name" is an ordinary folder (#5)
# System folders NAS boxes put inside shared folders (Synology's thumbnails and recycle bin):
# never music, so skipped like hidden folders.
SYSTEM_FOLDERS = frozenset({"@eaDir", "#recycle", "#snapshot", "@Recycle", "@Recently-Snapshot"})


# True while answering a listener (web/app.py's role check, and a music app signed in as one): the
# areas above aren't theirs to see, whichever way a path arrives (the address, a saved queue, a playlist).
music_only: ContextVar[bool] = ContextVar("codetta_music_only", default=False)


def is_special(relative: str) -> bool:
    """Is ``relative`` in one of Codetta's own areas (the inbox, Recently deleted…), not the library?"""
    # Empty and "." parts mean nothing, to resolve() too: "./@inbox" is the inbox.
    return next((part for part in relative.split("/") if part not in ("", ".")), "") in SPECIAL


def is_skipped(name: str) -> bool:
    """Hidden files and folders, and NAS system folders: never shown or indexed."""
    return name.startswith(".") or name in SYSTEM_FOLDERS


def is_library_folder(path: str | Path, root_dev: int | None = None) -> bool:
    """True when a top-level folder inside the music folder is a library of its own:
    a mounted drive/share (Docker volume mount) or a symlink to a folder elsewhere."""
    p = Path(path)
    try:
        if not p.is_dir():
            return False
        if p.is_symlink() or os.path.ismount(p):
            return True
        if root_dev is None:
            root_dev = p.parent.stat().st_dev
        return p.stat().st_dev != root_dev
    except OSError:
        return False


class Library:
    def __init__(self, root: str | Path, inbox: str | Path | None = None, replaced: str | Path | None = None,
                 deleted: str | Path | None = None) -> None:
        # Normalise without resolving symlinks: a library that links to music
        # on other disks is normal, and the engine follows links when writing.
        self.root = Path(os.path.abspath(root))
        # Optional second folder (e.g. slskd's downloads), addressed as "@inbox/...".
        self.inbox = Path(os.path.abspath(inbox)) if inbox else None
        self.replaced = Path(os.path.abspath(replaced)) if replaced else None
        self.deleted = Path(os.path.abspath(deleted)) if deleted else None
        self._own_lock = threading.Lock()
        self._own_cache: tuple[int, int, tuple[tuple[str, str, str], ...]] | None = None

    def inbox_available(self) -> bool:
        return self.inbox is not None and self.inbox.is_dir()

    def exists(self) -> bool:
        return self.root.is_dir()

    def resolve(self, relative: str) -> Path:
        """Turn a library-relative path into a real path, safely."""
        if "\x00" in relative or "\\" in relative:
            raise LibraryPathError("Invalid characters in path")
        # Split by hand: PurePosixPath says the same, but this runs for every song in every list.
        parts = [part for part in relative.split("/") if part and part != "."]
        if ".." in parts:
            raise LibraryPathError(f"Path must stay inside the music folder: {relative!r}")
        if _WINDOWS and any(":" in part for part in parts):
            # "D:/x/song.flac" would leave the music folder for another drive, and "song.flac:x"
            # names a hidden stream inside a file. Neither is ever a real name there.
            raise LibraryPathError(f"Path must stay inside the music folder: {relative!r}")
        if any(len(part.encode("utf-8", "surrogateescape")) > 255 for part in parts):
            raise LibraryPathError("That name is too long: a file or folder name can be at most 255 bytes")
        if parts and parts[0] in SPECIAL and music_only.get():
            raise LibraryPathError("Only the music folder is open to you")
        if parts and parts[0] == INBOX:
            if self.inbox is None:
                raise LibraryPathError("There's no inbox folder set up (CODETTA_INBOX_DIR)")
            return self.inbox.joinpath(*parts[1:])
        if parts and parts[0] == REPLACED and self.replaced is not None:
            return self.replaced.joinpath(*parts[1:])
        if parts and parts[0] == DELETED and self.deleted is not None:
            return self.deleted.joinpath(*parts[1:])
        if parts and parts[0] in SPECIAL:  # an area that isn't set up here
            raise LibraryPathError(f"Unknown folder: {parts[0]}")
        return self.root.joinpath(*parts)

    def own_folders(self, limit: int = 50) -> list[dict]:
        """The music folder's top-level folders that are a library of their own: another drive or share
        mounted inside it (Docker: ``- /path/to/library-two:/music/Library Two``), or a link to a folder
        elsewhere. Each with whether Codetta can write to it. More than one library is just this: they
        sit side by side in one music folder, and search, Home and Organize see them all."""
        try:
            root_st = self.root.stat()
        except OSError:
            return []
        with self._own_lock:
            hit = self._own_cache
        if hit is not None and hit[0] == root_st.st_mtime_ns and hit[1] >= limit:
            discovered = hit[2][:limit]
        else:
            found: list[tuple[str, str, str]] = []
            try:
                with os.scandir(self.root) as entries:
                    items = sorted((e for e in entries if not is_skipped(e.name)), key=lambda e: natural_key(e.name))
            except OSError:
                return []
            for entry in items:
                try:
                    if not entry.is_dir():
                        continue
                    path = Path(entry.path)
                    linked = entry.is_symlink()
                    mounted = os.path.ismount(path) or path.stat().st_dev != root_st.st_dev
                except OSError:
                    continue
                if linked or mounted:
                    found.append((entry.name, "link" if linked else "drive", entry.path))
                if len(found) >= limit:
                    break
            discovered = tuple(found)
            with self._own_lock:
                self._own_cache = (root_st.st_mtime_ns, limit, discovered)
        return [{"name": name, "kind": kind, "writable": os.access(path, os.W_OK)} for name, kind, path in discovered]

    def library_roots(self) -> set[str]:
        """Names of mounted or linked sub-libraries directly inside the music folder."""
        return {f["name"] for f in self.own_folders()}

    def readonly_roots(self) -> set[str]:
        """Names of mounted or linked sub-libraries Codetta cannot write to (e.g. Docker :ro mounts)."""
        return {f["name"] for f in self.own_folders() if not f["writable"]}

    def is_library_root(self, relative: str) -> bool:
        """True when ``relative`` names a mounted or linked sub-library root itself."""
        rel = relative.strip("/")
        return bool(rel) and "/" not in rel and not is_special(rel) and is_library_folder(self.root / rel)

    def in_readonly_library(self, relative: str, roots: set[str] | None = None) -> bool:
        """True when ``relative`` is a read-only mounted/linked library or sits inside one."""
        rel = relative.strip("/")
        if not rel or is_special(rel):
            return False
        ro = self.readonly_roots() if roots is None else roots
        return bool(ro) and rel.split("/", 1)[0] in ro

    def relative(self, path: Path) -> str:
        """The library-relative form of ``path`` (always with forward slashes)."""
        path = Path(os.path.abspath(path))
        if self.inbox is not None and path.is_relative_to(self.inbox) and not path.is_relative_to(self.root):
            rel = path.relative_to(self.inbox).as_posix()
            return INBOX if rel == "." else f"{INBOX}/{rel}"
        if self.replaced is not None and path.is_relative_to(self.replaced) and not path.is_relative_to(self.root):
            rel = path.relative_to(self.replaced).as_posix()
            return REPLACED if rel == "." else f"{REPLACED}/{rel}"
        if self.deleted is not None and path.is_relative_to(self.deleted) and not path.is_relative_to(self.root):
            rel = path.relative_to(self.deleted).as_posix()
            return DELETED if rel == "." else f"{DELETED}/{rel}"
        rel = path.relative_to(self.root).as_posix()
        return "" if rel == "." else rel

    def message(self, exc: BaseException | str) -> str:
        """An error for the page: paths on the server's disk in the form people see them
        ("Could not write to /music/A/b.flac" -> "Could not write to A/b.flac")."""
        text = str(exc)
        for base, shown in ((self.inbox, INBOX), (self.replaced, REPLACED), (self.deleted, DELETED), (self.root, None)):
            if base is not None and str(base) in text:
                text = text.replace(str(base) + os.sep, f"{shown}/" if shown else "").replace(str(base), shown or "the music folder")
        return text

    def list_folder(self, relative: str = "") -> FolderListing:
        """Subfolders and audio files directly inside one folder.

        Hidden entries (names starting with ".") are skipped, which includes
        Codetta's own ``.codetta-*`` temp files. Both lists are in natural order
        ("Disc 2" before "Disc 10").
        """
        folder = self.resolve(relative)
        if not folder.is_dir():
            raise FileNotFoundError(f"No such folder: {relative or '/'}")
        folders, files, skipped = [], [], 0
        with os.scandir(folder) as entries:
            for entry in entries:
                if is_skipped(entry.name):
                    continue
                if not _is_valid_text(entry.name):
                    skipped += 1
                    continue
                try:
                    if entry.is_dir():
                        folders.append(entry.name)
                    elif entry.is_file() and Path(entry.name).suffix.lower() in SUPPORTED_EXTENSIONS:
                        files.append(entry.name)
                except OSError:
                    continue  # e.g. a broken symlink
        prefix = self.relative(folder)
        join = (lambda name: f"{prefix}/{name}") if prefix else (lambda name: name)
        return FolderListing(
            path=prefix,
            folders=[join(n) for n in sorted(folders, key=natural_key)],
            files=[join(n) for n in sorted(files, key=natural_key)],
            skipped=skipped,
        )


class TooManyFilesError(LibraryPathError):
    """More audio files than one request may handle."""


def audio_files(library: Library, relative: str, recursive: bool, limit: int) -> list[str]:
    """Audio files in a folder (and its subfolders if ``recursive``), in natural
    order, hidden entries skipped. Raises TooManyFilesError past ``limit``."""
    out: list[str] = []
    pending = [library.list_folder(relative)]
    while pending:
        listing = pending.pop(0)
        out.extend(listing.files)
        if len(out) > limit:
            raise TooManyFilesError(f"That's more than {limit} files at once. Choose a smaller folder.")
        if recursive:
            pending.extend(library.list_folder(f) for f in listing.folders)
    return out


def read_lrc(song: Path, limit: int = 512 * 1024) -> str:
    """The ``.lrc`` lyrics file next to a song ("" when there's none, or it's too big), as Navidrome reads
    them. Written by all sorts of tools: UTF-8 with or without a byte-order mark, UTF-16, or (old Windows
    rips) Windows-1252, so "é" isn't shown as "�"."""
    lrc = song.with_suffix(".lrc")
    if not lrc.is_file() or lrc.stat().st_size > limit:
        return ""
    data = lrc.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace").strip()
    try:
        return data.decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace").strip()


def count_contents(folder: Path) -> tuple[int, int] | None:
    """(subfolders, audio files) directly inside ``folder``, without reading
    any tags. None if the folder can't be read."""
    folders = files = 0
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if is_skipped(entry.name):
                    continue
                try:
                    if entry.is_dir():
                        folders += 1
                    elif entry.is_file() and Path(entry.name).suffix.lower() in SUPPORTED_EXTENSIONS:
                        files += 1
                except OSError:
                    continue
    except OSError:
        return None
    return folders, files


def _is_valid_text(name: str) -> bool:
    """False for file names that aren't valid UTF-8 (Python keeps those as
    "surrogate" characters, which can't be sent as JSON)."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _sort_text(text: str) -> str:
    """Case- and accent-insensitive form for sorting: "Éclair" sorts with "eclair"."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def natural_key(text: str) -> list:
    """Sort key that orders numbers numerically ("2 song" < "10 song") and
    ignores case and accents. Works for any script."""
    # isdecimal (not isdigit): "²" counts as a digit but int() can't read it.
    return [(0, int(p), "") if p.isdecimal() else (1, 0, _sort_text(p)) for p in re.split(r"(\d+)", text)]
