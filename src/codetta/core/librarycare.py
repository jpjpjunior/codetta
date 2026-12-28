"""Library care: Codetta looking after the music already in your library, gradually.

Chosen once in setup (and changeable any time):

* ``off``: leave files as they are (the default for existing libraries).
* ``tags``: match each album online and write its tags. File names and folders stay.
* ``full``: tags, then file names and folders with your Organize pattern.

A background worker goes through the album folders one at a time, gently (online lookups are rate
limited). Only confident matches are applied; the rest are listed as "needs a look". Files are only
renamed after a confident match (or when the album was matched before), never from guesswork. Every
album is its own undoable change in Activity. This module keeps the choice and the progress.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from codetta.core.atomicwrite import atomic_write

MODES = ("off", "tags", "full")
# Album outcomes.
TAGGED = "tagged"  # matched and tagged
ORGANIZED = "organized"  # tagged (or already matched) and moved into place
REVIEW = "review"  # no confident match: needs a look
SKIPPED = "skipped"  # nothing to do (already matched, nothing to rename)
ERROR = "error"
IGNORED = "ignored"  # you said to leave it alone: never looked at, never listed as needing you
MAX_REVIEW_SHOWN = 500
KEEP = (REVIEW, IGNORED)  # outcomes that survive a change of mode


class LibraryCareStore:
    def __init__(self, file: Path) -> None:
        self.file = file
        self.lock = threading.RLock()
        self.mode = "off"
        self.paused = False
        self.albums: dict[str, dict] = {}  # folder -> {"status", "note", "at", "title"}
        self.started: int | None = None  # when the current run began (a new choice, or new albums)
        self.finished: int | None = None  # when it last got through everything
        try:
            data = json.loads(file.read_text("utf-8"))
        except (OSError, ValueError):
            data = {}
        if isinstance(data, dict):
            self.mode = data.get("mode") if data.get("mode") in MODES else "off"
            self.paused = bool(data.get("paused"))
            self.started = data.get("started") if isinstance(data.get("started"), int) else None
            self.finished = data.get("finished") if isinstance(data.get("finished"), int) else None
            albums = data.get("albums")
            self.albums = {k: v for k, v in albums.items() if isinstance(v, dict)} if isinstance(albums, dict) else {}

    def save(self) -> None:
        with self.lock:
            atomic_write(self.file, json.dumps({"mode": self.mode, "paused": self.paused, "albums": self.albums,
                                                "started": self.started, "finished": self.finished}, ensure_ascii=False))

    def set(self, mode: str | None = None, paused: bool | None = None) -> None:
        with self.lock:
            if mode is not None:
                if mode not in MODES:
                    raise ValueError(f"Unknown mode: {mode}")
                if mode != self.mode:
                    # A new choice starts over (a "tags" pass doesn't count as "full"), but albums that
                    # needed a look keep their note until they're looked at again.
                    self.albums = {k: v for k, v in self.albums.items() if v.get("status") in KEEP}
                    self.started = self.finished = None
                self.mode = mode
            if paused is not None:
                self.paused = paused
            self.save()

    def record(self, folder: str, status: str, note: str = "", title: str = "", *, save: bool = True) -> None:
        with self.lock:
            self.albums[folder] = {"status": status, "note": note, "title": title, "at": int(time.time())}
            if save:
                self.save()

    def ignore(self, folder: str, on: bool = True) -> None:
        """Leave an album alone for good (``on``), or look at it again."""
        with self.lock:
            if on:
                old = self.albums.get(folder) or {}
                self.albums[folder] = {"status": IGNORED, "note": old.get("note", ""), "title": old.get("title", ""),
                                       "at": int(time.time())}
                self.save()
            elif (self.albums.get(folder) or {}).get("status") == IGNORED:
                self.forget(folder)

    def restart(self) -> None:
        """Go through the whole library again from the start. Dismissed albums stay dismissed."""
        with self.lock:
            self.albums = {k: v for k, v in self.albums.items() if v.get("status") == IGNORED}
            self.started = self.finished = None
            self.paused = False
            self.save()

    def ignore_all_review(self) -> int:
        """Leave every album that needs you alone. Returns how many."""
        with self.lock:
            folders = [k for k, v in self.albums.items() if v.get("status") in (REVIEW, ERROR)]
            now = int(time.time())
            for k in folders:
                self.albums[k] = {**self.albums[k], "status": IGNORED, "at": now}
            self.save()
            return len(folders)

    def forget(self, folder: str) -> None:
        with self.lock:
            self.albums.pop(folder, None)
            self.finished = None
            self.save()

    def begin(self) -> None:
        """A run starts (or carries on after new albums appeared)."""
        with self.lock:
            if self.started is None or self.finished is not None:
                self.started, self.finished = int(time.time()), None
                self.save()

    def end(self) -> None:
        with self.lock:
            if self.finished is None and self.started is not None:
                self.finished = int(time.time())
                self.save()

    def summary(self, folders: list[str]) -> dict:
        """Progress over the album folders there are now (moved or deleted ones don't count)."""
        with self.lock:
            here = {f: self.albums[f] for f in folders if f in self.albums}
            counts = {s: 0 for s in (TAGGED, ORGANIZED, REVIEW, SKIPPED, ERROR, IGNORED)}
            for v in here.values():
                if v.get("status") in counts:
                    counts[v["status"]] += 1
            review = sorted(((k, v) for k, v in here.items() if v.get("status") in (REVIEW, ERROR)),
                            key=lambda kv: kv[0])[:MAX_REVIEW_SHOWN]
            return {"mode": self.mode, "paused": self.paused, "total": len(folders), "done": len(here), "counts": counts,
                    "started": self.started, "finished": self.finished,
                    "review": [{"folder": k, "status": v["status"], "note": v.get("note", ""), "title": v.get("title", "")}
                               for k, v in review],
                    "ignored": sorted(k for k, v in here.items() if v.get("status") == IGNORED)[:MAX_REVIEW_SHOWN]}
