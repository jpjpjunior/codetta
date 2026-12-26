"""Covers at the size an app asks for, cached on disk.

Music apps ask for small thumbnails for their lists (``getCoverArt?size=150``) and bigger ones
for the player. Embedded covers are often 1000-3000 px and several MB, so they're scaled down
once and kept in ``cover-cache/`` in the config folder (a size-capped cache: the oldest
thumbnails go first). Asking for the original size, or more, returns the original bytes.

Covers come from files people download, so decoding is guarded: Pillow's decompression-bomb
limit is lowered, and anything Pillow can't read safely is sent as it is (the caller has
already checked it's a real image).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import threading
import time
from pathlib import Path

from codetta.core.atomicwrite import atomic_write

MAX_SIZE = 1500  # px: bigger requests get the original
MAX_PIXELS = 40_000_000  # refuse to decode bigger images (a 6000x6000 cover is already absurd)
CACHE_BYTES = 200 * 1024 * 1024
QUALITY = 85


def resize(data: bytes, size: int) -> bytes | None:
    """``data`` scaled to fit ``size`` x ``size`` as a JPEG, or None (keep the original)."""
    # Pillow is loaded the first time a cover is resized, not at startup: an install that
    # never connects a music app never spends the memory on it.
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP", "GIF")) as im:
            if im.width * im.height > MAX_PIXELS or max(im.width, im.height) <= size:
                return None
            im.draft("RGB", (size, size))  # JPEG: decode at a smaller scale straight away
            img = im.convert("RGB")
            img.thumbnail((size, size), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            img.save(out, "JPEG", quality=QUALITY, optimize=True, progressive=True)
            return out.getvalue()
    except Exception:  # noqa: BLE001 - a damaged cover is sent as it is, never an error
        return None


class CoverCache:
    def __init__(self, folder: Path, max_bytes: int = CACHE_BYTES) -> None:
        self.folder = folder
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._inflight: dict[tuple[str, int], threading.Event] = {}
        self._writes = 0
        self._pruning = False

    def _path(self, key: str, size: int) -> Path:
        return self.folder / (hashlib.sha1(f"{key}\x1f{size}".encode()).hexdigest() + ".jpg")

    def cached(self, key: str, size: int | None) -> bytes | None:
        """The thumbnail made earlier for ``key`` at ``size``, without needing the original."""
        if not size or size <= 0 or size >= MAX_SIZE:
            return None
        path = self._path(key, size)
        try:
            st = path.stat()
            out = path.read_bytes()
            if time.time() - st.st_mtime > 3600:  # avoid metadata write on every single read
                with contextlib.suppress(OSError):
                    os.utime(path)
            return out
        except OSError:
            return None

    def get(self, data: bytes, key: str, size: int | None) -> tuple[bytes, bool]:
        """(bytes, resized). ``key`` identifies the source (art hash or path + modification time)."""
        if not size or size <= 0 or size >= MAX_SIZE:
            return data, False
        cached = self.cached(key, size)
        if cached is not None:
            return cached, True
        slot = (key, size)
        while True:
            with self._lock:
                waiter = self._inflight.get(slot)
                if waiter is None:
                    done = threading.Event()
                    self._inflight[slot] = done
                    break
            waiter.wait()
            cached = self.cached(key, size)
            if cached is not None:
                return cached, True
        try:
            cached = self.cached(key, size)
            if cached is not None:
                return cached, True
            path = self._path(key, size)
            small = resize(data, size)
            if small is None:
                return data, False
            self._store(path, small)
            return small, True
        finally:
            with self._lock:
                self._inflight.pop(slot, None)
            done.set()

    def _store(self, path: Path, data: bytes) -> None:
        try:
            atomic_write(path, data, sync=False)  # a cache, written while browsing: no disk sync, so it stays fast
        except OSError:
            return  # not cached this time; nothing breaks
        with self._lock:
            self._writes += 1
            if self._writes % 50 or self._pruning:
                return
            self._pruning = True
        threading.Thread(target=self._prune_bg, name="codetta-cover-prune", daemon=True).start()

    def _prune_bg(self) -> None:
        try:
            self.prune()
        finally:
            with self._lock:
                self._pruning = False

    def prune(self) -> None:
        """Remove the least recently used thumbnails until the cache fits its budget."""
        files = []
        try:
            with os.scandir(self.folder) as entries:
                for e in entries:
                    if not e.name.endswith(".jpg"):
                        continue
                    try:
                        st = e.stat()
                        files.append((st.st_mtime, st.st_size, e.path))
                    except OSError:
                        continue
        except OSError:
            return
        total = sum(s for _, s, _ in files)
        for _, s, p in sorted(files):
            if total <= self.max_bytes:
                break
            with contextlib.suppress(OSError):
                os.unlink(p)
            total -= s
