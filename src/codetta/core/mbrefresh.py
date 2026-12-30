"""Refresh from MusicBrainz: what changed on a release since Codetta last saw it.

Each time Codetta writes a release's tags (a match, or a refresh), it keeps a short fingerprint of
what MusicBrainz said, one per tag (``fingerprint``, kept in ``RefreshStore``). Fetched again later,
the release is compared with it, and only tags whose value changed on MusicBrainz are offered: a
fixed typo, a corrected date, credits someone added. A release Codetta never wrote (tagged with
Picard, or before this existed) has no fingerprint: refreshing it from its album shows every
difference, and the background check quietly keeps one so later changes stand out.

Tags someone changed by hand in Codetta since the last MusicBrainz write (``hand_edits``, read
from the activity log) are left as they are unless they ask.

``RefreshChecker`` goes through matched albums in the background, slowly (MusicBrainz asks for at
most one request a second; this makes one every few seconds), each about once a month. What it
finds shows in Library health as "Updates on MusicBrainz".
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

log = logging.getLogger("codetta.mbrefresh")

RECHECK_SECONDS = 30 * 24 * 3600  # each album about once a month
PACE_SECONDS = 4.0  # between two albums: well under MusicBrainz's one request a second
IDLE_SECONDS = 3600.0  # nothing due (or switched off): look again in an hour
START_SECONDS = 300.0  # first look a while after starting, once the library is read

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen (release TEXT PRIMARY KEY, fp TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS checks (
    folder TEXT PRIMARY KEY, release TEXT NOT NULL, checked REAL NOT NULL,
    changes INTEGER NOT NULL, keys TEXT NOT NULL, album TEXT NOT NULL, artist TEXT NOT NULL,
    tracks INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_matches (
    path TEXT PRIMARY KEY, release TEXT NOT NULL, source TEXT NOT NULL, at REAL NOT NULL
);
"""


def fingerprint(tags_per_track: Iterable[tuple[str, dict[str, list[str]]]]) -> dict[str, str]:
    """tag -> a short hash of its values on every track (track id -> values)."""
    by_key: dict[str, list] = {}
    for track_id, tags in tags_per_track:
        for key, values in tags.items():
            by_key.setdefault(key, []).append([track_id, list(values)])
    return {key: hashlib.sha1(json.dumps(sorted(rows), ensure_ascii=False).encode()).hexdigest()[:12]
            for key, rows in by_key.items()}


def changed_keys(before: dict[str, str], now: dict[str, str]) -> set[str]:
    return {k for k in before.keys() | now.keys() if before.get(k) != now.get(k)}


def _tag_keys(undo: dict | None) -> dict[str, set[str]]:
    """path -> the tags an undo record says were written."""
    out: dict[str, set[str]] = {}
    if not isinstance(undo, dict):
        return out
    if undo.get("type") == "multi":
        for part in undo.get("parts") or []:
            for path, keys in _tag_keys(part).items():
                out.setdefault(path, set()).update(keys)
    elif undo.get("type") == "tags":
        for path, rec in (undo.get("files") or {}).items():
            if isinstance(rec, dict):
                out.setdefault(path, set()).update((rec.get("after") or {}).keys())
                out[path].update((rec.get("before") or {}).keys())
    return out


def hand_edits(entries: list[dict], undone: set[int], paths: Iterable[str]) -> dict[str, set[str]]:
    """path -> tags changed in Codetta since MusicBrainz last wrote that file (a match or a
    refresh), from the activity log (oldest entry first). Undone edits don't count."""
    wanted = set(paths)
    out: dict[str, set[str]] = {}
    for e in entries:
        if e.get("id") in undone or e.get("kind") == "undo":
            continue
        written = {p: k for p, k in _tag_keys(e.get("undo")).items() if p in wanted}
        if e.get("kind") == "musicbrainz":
            for p in written:
                out.pop(p, None)  # MusicBrainz wrote it again: earlier edits are history
            continue
        for p, keys in written.items():
            out.setdefault(p, set()).update(keys)
    return {p: k for p, k in out.items() if k}


class RefreshStore:
    """Fingerprints of releases Codetta has written, and what the background check found per album."""

    def __init__(self, file: Path | None) -> None:
        if file:
            file.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(file) if file else ":memory:", check_same_thread=False, isolation_level=None)
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()
        self.version = 0  # bumps when what the check found changes
        self.matches_version = 0  # bumps when non-MusicBrainz catalog matches change
        self._catalog_paths: frozenset[str] | None = None
        self._match_history: list[tuple[int, frozenset[str]]] = []

    def seen(self, release: str) -> dict[str, str] | None:
        with self.lock:
            row = self.db.execute("SELECT fp FROM seen WHERE release = ?", (release,)).fetchone()
        try:
            return json.loads(row[0]) if row else None
        except ValueError:
            return None

    def remember(self, release: str, fp: dict[str, str]) -> None:
        """What MusicBrainz says now becomes "last seen"; albums of this release are up to date."""
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO seen VALUES (?, ?, ?)", (release, json.dumps(fp), time.time()))
            cur = self.db.execute("UPDATE checks SET changes = 0, keys = '[]' WHERE release = ? AND changes > 0", (release,))
            if cur.rowcount:
                self.version += 1

    def record_catalog_match(self, paths: Iterable[str], release: str, source: str) -> None:
        """Remember files matched from a non-MusicBrainz catalog (Deezer, iTunes, Discogs) so
        Library health, Stats, search and Auto-match recognise them without writing non-standard tags."""
        items = [p for p in paths if p]
        if not items or not release or not source:
            return
        now = time.time()
        with self.lock:
            self.db.executemany(
                "INSERT OR REPLACE INTO catalog_matches(path, release, source, at) VALUES (?, ?, ?, ?)",
                [(p, release, source, now) for p in items],
            )
            self._catalog_paths = None
            self.matches_version += 1
            self._match_history.append((self.matches_version, frozenset(items)))
            if len(self._match_history) > 64:
                self._match_history = self._match_history[-64:]

    def forget_catalog_paths(self, paths: Iterable[str]) -> None:
        """Undo a non-MusicBrainz match: these files are no longer known as matched."""
        items = [p for p in paths if p]
        if not items:
            return
        with self.lock:
            gone = [p for p in items if self.db.execute("SELECT 1 FROM catalog_matches WHERE path = ?", (p,)).fetchone()]
            if not gone:
                return
            self.db.executemany("DELETE FROM catalog_matches WHERE path = ?", [(p,) for p in gone])
            self._catalog_paths = None
            self.matches_version += 1
            self._match_history.append((self.matches_version, frozenset(gone)))
            if len(self._match_history) > 64:
                self._match_history = self._match_history[-64:]

    def matched_catalog_paths(self) -> frozenset[str]:
        """Paths matched via Deezer, iTunes, or Discogs (cached in memory)."""
        with self.lock:
            if self._catalog_paths is None:
                rows = self.db.execute("SELECT path FROM catalog_matches").fetchall()
                self._catalog_paths = frozenset(p for (p,) in rows)
            return self._catalog_paths

    def rename_catalog_paths(self, moves: Iterable[tuple[str, str]]) -> None:
        """Follow files when Organize / Move / Undo relocates them."""
        pairs = [(src, dst) for src, dst in moves if src and dst and src != dst]
        if not pairs:
            return
        with self.lock:
            touched: list[str] = []
            for src, dst in pairs:
                row = self.db.execute(
                    "SELECT release, source, at FROM catalog_matches WHERE path = ?", (src,)
                ).fetchone()
                if row is not None:
                    self.db.execute("DELETE FROM catalog_matches WHERE path = ?", (src,))
                    self.db.execute(
                        "INSERT OR REPLACE INTO catalog_matches(path, release, source, at) VALUES (?, ?, ?, ?)",
                        (dst, row[0], row[1], row[2]),
                    )
                    touched.extend((src, dst))
            if touched:
                self._catalog_paths = None
                self.matches_version += 1
                self._match_history.append((self.matches_version, frozenset(touched)))
                if len(self._match_history) > 64:
                    self._match_history = self._match_history[-64:]

    def changed_catalog_paths_since(self, since_version: int) -> set[str] | None:
        """Paths whose catalog-match state changed since ``since_version`` (None if history rolled over)."""
        with self.lock:
            if since_version == self.matches_version:
                return set()
            if not self._match_history or since_version < self._match_history[0][0] - 1:
                return None
            out: set[str] = set()
            for v, paths in self._match_history:
                if v > since_version:
                    out.update(paths)
            return out

    def record(self, folder: str, release: str, changes: int, keys: list[str], album: str, artist: str,
               tracks: int) -> None:
        with self.lock:
            old = self.db.execute("SELECT changes, keys FROM checks WHERE folder = ?", (folder,)).fetchone()
            self.db.execute("INSERT OR REPLACE INTO checks VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (folder, release, time.time(), changes, json.dumps(keys), album, artist, tracks))
            if old != (changes, json.dumps(keys)):
                self.version += 1

    def checked_at(self) -> dict[str, float]:
        with self.lock:
            return dict(self.db.execute("SELECT folder, checked FROM checks").fetchall())

    def forget(self, folders: Iterable[str]) -> None:
        """Albums that are gone (moved, deleted, no longer matched)."""
        with self.lock:
            n = sum(self.db.execute("DELETE FROM checks WHERE folder = ?", (f,)).rowcount for f in folders)
            if n:
                self.version += 1

    def updates(self) -> list[dict]:
        """Albums with something new on MusicBrainz, by folder."""
        with self.lock:
            rows = self.db.execute("SELECT folder, release, changes, keys, album, artist, tracks FROM checks "
                                   "WHERE changes > 0 ORDER BY folder").fetchall()
        return [{"folder": f, "release": r, "changes": n, "keys": json.loads(k), "album": a, "artist": ar, "tracks": t}
                for f, r, n, k, a, ar, t in rows]


class RefreshChecker:
    """Checks matched albums against MusicBrainz in the background, one every few seconds.

    ``albums()`` lists the album folders that have a MusicBrainz release ID; ``check(folder)``
    returns what a refresh would change there (or raises); ``enabled()`` says whether to run at all."""

    def __init__(self, store: RefreshStore, albums: Callable[[], list[str]], check: Callable[[str], dict | None],
                 enabled: Callable[[], bool], pace: float = PACE_SECONDS, idle: float = IDLE_SECONDS,
                 delay: float = START_SECONDS) -> None:
        self.store, self.albums, self.check, self.enabled = store, albums, check, enabled
        self.pace, self.idle, self.delay = pace, idle, delay
        self.active = False
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.active = True
        self._thread = threading.Thread(target=self._run, name="codetta-mbrefresh", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.active = False
        self._wake.set()

    def nudge(self) -> None:
        """Something changed (switched on, a new connection): look now instead of in an hour."""
        self._wake.set()

    def due(self) -> list[str]:
        """Album folders to check, never-checked ones first, then the longest ago."""
        folders = self.albums()
        checked = self.store.checked_at()
        gone = [f for f in checked if f not in set(folders)]
        if gone:
            self.store.forget(gone)
        cutoff = time.time() - RECHECK_SECONDS
        return sorted((f for f in folders if checked.get(f, 0) < cutoff), key=lambda f: checked.get(f, 0))

    def step(self) -> bool:
        """Check the next album that's due. False when there's nothing to do."""
        if not self.enabled():
            return False
        due = self.due()
        if not due:
            return False
        folder = due[0]
        try:
            found = self.check(folder)
        except Exception as exc:  # noqa: BLE001 - MusicBrainz busy or offline: try again in an hour
            log.info("Couldn't check %s on MusicBrainz: %s", folder, exc)
            return False
        if found is None:  # nothing to check there (no release ID after all): look again next month
            self.store.record(folder, "", 0, [], "", "", 0)
        else:
            self.store.record(folder, found["release"], found["changes"], found["keys"],
                              found["album"], found["artist"], found["tracks"])
        return True

    def _run(self) -> None:
        self._wake.wait(self.delay)
        self._wake.clear()
        while self.active:
            try:
                busy = self.step()
            except Exception:  # noqa: BLE001
                log.exception("MusicBrainz update check failed")
                busy = False
            self._wake.wait(self.pace if busy else self.idle)
            self._wake.clear()
