"""Covers kept as image files next to the music (cover.jpg, folder.png, front.jpg…), for songs with no
cover inside them. Plenty of libraries work this way, and "Save covers as files" with "take them out of
the songs" leaves an album like this too. Every place Codetta shows a cover (folders, search, Home,
the player, music apps) falls back to the file: the track's ``art`` gets ``{"hash", "file"}``, where
``file`` is the picture's path in the library and ``hash`` changes when the picture does.

Only names a player would take for the cover count (cover, folder, front, album, albumart), so a
booklet scan never becomes the cover. A disc folder ("CD2") uses its album folder's picture. Lookups
are kept per folder and checked again when the folder changes (or after a minute), so a search over
thousands of songs reads each folder once, and a cover.jpg added in a file manager shows up at once.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

COVER_NAMES = ("cover", "folder", "front", "album", "albumart")
_COVER_RANK = {name: i for i, name in enumerate(COVER_NAMES)}
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
MAX_BYTES = 20 * 1024 * 1024  # the same limit as art the page sends
DISC_FOLDER = re.compile(r"^(cd|disc|disk)[\s_.-]*\d+\b", re.IGNORECASE)
RECHECK = 60.0  # seconds a folder's answer is trusted while the folder itself hasn't changed
KEEP = 25000  # folders remembered


def _is_picture(path: str) -> bool:
    """A real JPEG, PNG or WebP by its first bytes (an empty or broken cover.jpg shows nothing, not a
    broken image)."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
    except OSError:
        return False
    return head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")


class FolderCovers:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()
        self._seen: OrderedDict[str, tuple[float, int, dict | None]] = OrderedDict()  # folder -> (checked, mtime, cover)

    def _look(self, folder: str) -> dict | None:
        """The best cover picture directly in this folder, or None."""
        path = self.root / folder if folder else self.root
        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            return None
        now = time.monotonic()
        with self._lock:
            hit = self._seen.get(folder)
            # A picture added, removed or renamed changes the folder; one rewritten in place doesn't,
            # so the folder is read again every so often anyway.
            if hit is not None and hit[1] == mtime and now - hit[0] < RECHECK:
                self._seen.move_to_end(folder)
                return hit[2]
        best = None
        try:
            with os.scandir(path) as entries:
                for e in entries:
                    stem, ext = os.path.splitext(e.name)
                    if ext.lower() not in IMAGE_EXT or e.name.startswith("."):
                        continue
                    rank = _COVER_RANK.get(stem.casefold())
                    if rank is None or (best is not None and (rank, e.name.casefold()) >= best[0]):
                        continue
                    try:
                        st = e.stat()
                    except OSError:
                        continue
                    if e.is_file() and 0 < st.st_size <= MAX_BYTES and _is_picture(e.path):
                        best = ((rank, e.name.casefold()), e.name, st)
        except OSError:
            best = None
        found = None
        if best is not None:
            _, name, st = best
            rel = f"{folder}/{name}" if folder else name
            stamp = f"{rel}\x1f{st.st_mtime_ns}\x1f{st.st_size}".encode()
            found = {"hash": "f" + hashlib.sha256(stamp).hexdigest()[:24], "file": rel}
        with self._lock:
            self._seen[folder] = (now, mtime, found)
            while len(self._seen) > KEEP:
                self._seen.popitem(last=False)
        return found

    def for_track(self, rel: str, seen: dict[str, dict | None] | None = None) -> dict | None:
        """The cover picture for this song: in its folder, or for a disc folder, the album's.
        Pass a ``seen`` dict to reuse each folder's lookup within a single scan without re-statting."""
        folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
        if seen is not None and folder in seen:
            return seen[folder]
        found = self._look(folder)
        if found is None and folder and DISC_FOLDER.match(folder.rsplit("/", 1)[-1]):
            parent = folder.rsplit("/", 1)[0] if "/" in folder else ""
            if seen is not None and parent in seen:
                found = seen[parent]
            else:
                found = self._look(parent)
                if seen is not None:
                    seen[parent] = found
        if seen is not None:
            seen[folder] = found
        return found

    def fill(self, rel: str, track: dict, seen: dict[str, dict | None] | None = None) -> dict:
        """``track`` with its folder's cover as ``art`` when it has none inside (a new dict; the
        index's own copy is never changed)."""
        if track.get("art") or track.get("error"):
            return track
        found = self.for_track(rel, seen)
        return {**track, "art": found} if found else track

    def batch(self):
        """A short-lived per-request lookup that resolves each album folder at most once,
        avoiding repeated stat() syscalls and lock acquisitions across tracks in the same folder."""
        seen: dict[str, dict | None] = {}
        look = self._look

        def for_track(rel: str) -> dict | None:
            folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
            if folder in seen:
                return seen[folder]
            found = look(folder)
            if found is None and folder and DISC_FOLDER.match(folder.rsplit("/", 1)[-1]):
                parent = folder.rsplit("/", 1)[0] if "/" in folder else ""
                found = seen[parent] if parent in seen else look(parent)
                seen[parent] = found
            seen[folder] = found
            return found

        def fill(rel: str, track: dict) -> dict:
            if track.get("art") or track.get("error"):
                return track
            found = for_track(rel)
            return {**track, "art": found} if found else track

        return for_track, fill

    def forget(self) -> None:
        with self._lock:
            self._seen.clear()
