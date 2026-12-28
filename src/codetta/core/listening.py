"""What you do with your music in apps: stars, ratings, play counts, playlists, the play queue
and bookmarks. Kept in ``listening.sqlite3`` in the config folder (never in the music folder).

Songs are remembered by their path in the library. When Codetta moves a file (Organize, the
inbox, Move to, Rename, or undoing any of those), :meth:`Listening.move` carries everything
over; a song moved some other way is found again by its title, artist, album and length
(:meth:`Listening.relink`) when that matches exactly one song. Albums and artists are
remembered by the IDs the music-app API gives them, which come from their tags.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS marks (
    kind TEXT NOT NULL, key TEXT NOT NULL,          -- "s" song (path), "a" album / "r" artist (API id)
    starred REAL, rating INTEGER, plays INTEGER NOT NULL DEFAULT 0, last_played REAL,
    fp TEXT NOT NULL DEFAULT '',                    -- a song's fingerprint, to find it again after a move
    PRIMARY KEY (kind, key)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, comment TEXT NOT NULL DEFAULT '',
    public INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, changed REAL NOT NULL);
CREATE TABLE IF NOT EXISTS playlist_entries (
    playlist INTEGER NOT NULL, pos INTEGER NOT NULL, path TEXT NOT NULL,
    PRIMARY KEY (playlist, pos)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS playlist_entries_path ON playlist_entries(path);
-- A picture of the person's own for a playlist (core/playlistcovers.py). None: its first song's cover.
CREATE TABLE IF NOT EXISTS playlist_covers (playlist INTEGER PRIMARY KEY, key TEXT NOT NULL, data BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS queue (
    id INTEGER PRIMARY KEY CHECK (id = 1), entries TEXT NOT NULL, current INTEGER, position INTEGER NOT NULL DEFAULT 0,
    changed REAL NOT NULL, client TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS bookmarks (
    path TEXT PRIMARY KEY, position INTEGER NOT NULL, comment TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL, changed REAL NOT NULL);
CREATE TABLE IF NOT EXISTS clients (name TEXT PRIMARY KEY, last_seen REAL NOT NULL);
-- Every play, with when and where (the page, or a music app's name): the history behind mixes like
-- "what you play in the morning" or "on repeat this month". marks.plays stays the all-time count.
-- A play sent twice (a music app resending its offline plays) is kept once: same song, same moment.
CREATE TABLE IF NOT EXISTS plays (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL, at REAL NOT NULL, client TEXT NOT NULL DEFAULT '');
CREATE UNIQUE INDEX IF NOT EXISTS plays_once ON plays (path, at);
CREATE INDEX IF NOT EXISTS plays_at ON plays (at);
CREATE INDEX IF NOT EXISTS plays_client ON plays (client);
-- This person's own listening preferences (Mixes: which ones, in music apps or not, their timezone).
CREATE TABLE IF NOT EXISTS prefs (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- What an import from another server (Navidrome) added to marks, exactly, so it can be taken out
-- again without touching what was there before or what changed since: plays added, the star and
-- rating it set (only where there were none), and the last-played time it moved (with the one before).
CREATE TABLE IF NOT EXISTS imported_marks (
    source TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
    plays INTEGER NOT NULL DEFAULT 0, starred REAL, rating INTEGER, last_played REAL, before_last REAL,
    PRIMARY KEY (source, kind, key)) WITHOUT ROWID;
"""
MAX_PLAYLIST = 10_000
# Preferences that list albums by ID: kept from ListenBrainz or Last.fm, not counted, not tracked.
ALBUM_RULES = ("quiet_albums", "lastfm_quiet_albums", "uncounted_albums", "untracked_albums")
MAX_QUEUE = 5_000
APP_FOR = 20 * 60  # seconds a song a music app started counts as playing (apps say when it starts, never when it stops)
HERE_FOR = 90  # and one in Codetta's own player, after it last said so


@dataclass
class Mark:
    starred: float | None = None
    rating: int | None = None
    plays: int = 0
    last_played: float | None = None


@dataclass
class Playlist:
    id: int
    name: str
    comment: str
    public: bool
    created: float
    changed: float
    paths: list[str]


class Listening:
    def __init__(self, file: Path | None) -> None:
        self.file = file
        if file is not None:
            file.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(file) if file else ":memory:", check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        # synchronous stays FULL (the default): this is people's own data, which a power cut mustn't lose
        # (NORMAL is only for the search index, which can be rebuilt)
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.executescript(SCHEMA)
        self._lock = threading.RLock()
        self.version = 0  # bumps on every change (callers cache snapshots by it)
        self._marks_version = 0  # bumps only when the marks table changes (not on queue/bookmark/playlist writes)
        self._snapshot: tuple[int, dict] | None = None
        self._prefs: dict[str, str | None] = {}
        self.now_playing: dict[str, tuple[str, float]] = {}  # client -> (path, since)
        self.here_playing: dict[str, tuple[str, float, float]] = {}  # Codetta's own player: device -> (path, since, last heard)

    def close(self) -> None:
        with self._lock:
            self.db.close()

    @contextlib.contextmanager
    def _transaction(self):
        """All of a change or none of it, written to disk once. The connection commits each statement on its own
        (isolation_level=None), so a failure half-way (a full disk, say) used to leave a playlist
        emptied of its songs, or songs left over from a deleted one."""
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")

    def _write(self, sql: str, args: Iterable = (), *, marks: bool = False) -> None:
        with self._lock:
            self.db.execute(sql, tuple(args))
            self.version += 1
            if marks:
                self._marks_version += 1

    # --- Now playing in Codetta's own player ----------------------------------------------------

    def playing_here(self, device: str, path: str | None) -> None:
        """Codetta's player on ``device`` is playing ``path`` (None: it stopped). It says so again every 20
        seconds or so while it plays; a closed tab just goes quiet, and is forgotten after ``HERE_FOR``."""
        now = time.time()
        with self._lock:
            was = self.here_playing.pop(device, None)
            self.here_playing = {d: v for d, v in self.here_playing.items() if now - v[2] <= HERE_FOR}
            if path is not None:
                self.here_playing[device] = (path, was[1] if was and was[0] == path else now, now)

    def playing_now(self) -> list[tuple[str, str, float]]:
        """What's playing, in music apps and in Codetta itself: (client, path, since)."""
        now = time.time()
        with self._lock:
            return [*((c, p, since) for c, (p, since) in self.now_playing.items() if now - since <= APP_FOR),
                    *((d, p, since) for d, (p, since, heard) in self.here_playing.items() if now - heard <= HERE_FOR)]

    # --- Stars, ratings, plays ----------------------------------------------------------------

    def star(self, kind: str, keys: Iterable[str], on: bool = True, fps: dict[str, str] | None = None,
             at: float | None = None) -> None:
        """``at``: when it became a favourite, if that was elsewhere and earlier (core/favsync.py)."""
        now = (at or time.time()) if on else None
        with self._transaction():  # one write to disk for the lot (a whole album hearted at once), and all or none
            for key in keys:
                self.db.execute("INSERT INTO marks (kind, key, starred, fp) VALUES (?, ?, ?, ?) "
                                "ON CONFLICT(kind, key) DO UPDATE SET starred = excluded.starred",
                                (kind, key, now, (fps or {}).get(key, "")))
            self.version += 1
            self._marks_version += 1

    def rate(self, kind: str, key: str, rating: int, fp: str = "") -> None:
        value = rating if 1 <= rating <= 5 else None
        self._write("INSERT INTO marks (kind, key, rating, fp) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(kind, key) DO UPDATE SET rating = excluded.rating", (kind, key, value, fp), marks=True)

    def played(self, path: str, when: float | None = None, fp: str = "", also: Iterable[tuple[str, str]] = (),
               client: str = "") -> None:
        """One play of the song at ``path`` (and of its album and artist, given as (kind, id) in ``also``),
        also kept in the play history with when it was and where (``client``: "Codetta" or a music app)."""
        when = when or time.time()
        with self._transaction():  # the play and its counts together: one write to disk, and never one without the others
            self.db.execute("INSERT OR IGNORE INTO plays (path, at, client) VALUES (?, ?, ?)", (path, when, (client or "")[:100]))
            for kind, key, f in [("s", path, fp), *[(k, i, "") for k, i in also]]:
                self.db.execute("INSERT INTO marks (kind, key, plays, last_played, fp) VALUES (?, ?, 1, ?, ?) "
                                "ON CONFLICT(kind, key) DO UPDATE SET plays = plays + 1, "
                                "last_played = MAX(COALESCE(last_played, 0), excluded.last_played)", (kind, key, when, f))
            self.version += 1
            self._marks_version += 1

    def pref(self, key: str, default=None):
        """A preference (JSON), or ``default``."""
        with self._lock:
            if key in self._prefs:
                raw = self._prefs[key]
            else:
                row = self.db.execute("SELECT value FROM prefs WHERE key = ?", (key,)).fetchone()
                raw = row[0] if row is not None else None
                self._prefs[key] = raw
        if raw is None:
            return default
        try:
            return json.loads(raw)
        except ValueError:
            return default

    def set_pref(self, key: str, value) -> None:
        raw = json.dumps(value)
        with self._lock:
            self.db.execute("INSERT INTO prefs (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (key, raw))
            self._prefs[key] = raw

    def play_history(self, since: float = 0, until: float | None = None) -> list[tuple[str, float, str]]:
        """Plays from ``since`` up to ``until`` (now), oldest first: (path, when, client)."""
        with self._lock:
            return self.db.execute("SELECT path, at, client FROM plays WHERE at >= ? AND at <= ? ORDER BY at",
                                   (since, until if until is not None else time.time() + 86400)).fetchall()

    def play_count(self, since: float = 0, until: float | None = None) -> int:
        """How many plays happened from ``since`` up to ``until`` (now), without loading rows."""
        with self._lock:
            return self.db.execute("SELECT COUNT(*) FROM plays WHERE at >= ? AND at <= ?",
                                   (since, until if until is not None else time.time() + 86400)).fetchone()[0]

    def count_history(self, since: float, until: float) -> int:
        """How many plays there are from ``since`` up to ``until``, without reading them."""
        with self._lock:
            return self.db.execute("SELECT COUNT(*) FROM plays WHERE at >= ? AND at <= ?", (since, until)).fetchone()[0]

    def add_history(self, plays: Iterable[tuple[str, float]], client: str, same: float = 900) -> int:
        """Past plays from elsewhere (an import), into the history only: the all-time counts stay as
        they are. A play within ``same`` seconds of one already there for that song is that play, and
        isn't added. How many were added."""
        added = 0
        with self._transaction():
            for path, at in plays:
                if self.db.execute("SELECT 1 FROM plays WHERE path = ? AND at BETWEEN ? AND ? LIMIT 1",
                                   (path, at - same, at + same)).fetchone():
                    continue
                added += self.db.execute("INSERT OR IGNORE INTO plays (path, at, client) VALUES (?, ?, ?)",
                                         (path, at, client[:100])).rowcount
            if added:
                self.version += 1
        return added

    def remove_history(self, client: str) -> int:
        """Take out every play that came from ``client`` (an import), and say how many."""
        with self._transaction():
            n = self.db.execute("DELETE FROM plays WHERE client = ?", (client,)).rowcount
            if n:
                self.version += 1
        return n

    def plays_of(self, paths: Iterable[str]) -> int:
        """How many plays of these songs are in the history."""
        paths = list(paths)
        with self._lock:
            return sum(self.db.execute(f"SELECT COUNT(*) FROM plays WHERE path IN ({','.join('?' * len(chunk))})", chunk).fetchone()[0]
                       for chunk in (paths[i:i + 500] for i in range(0, len(paths), 500)))

    def forget_plays(self, paths: Iterable[str], album: str, artists: Iterable[str] = ()) -> int:
        """Wipe what's known of listening to these songs (an album's): their plays in the history, their
        play counts and when they were last played, the album's, and their share of each artist's count.
        Stars and ratings stay. How many plays went."""
        paths = list(paths)
        with self._transaction():
            gone = 0
            counted = 0
            for i in range(0, len(paths), 500):
                chunk = paths[i:i + 500]
                marks = ",".join("?" * len(chunk))
                counted += self.db.execute(f"SELECT COALESCE(SUM(plays), 0) FROM marks WHERE kind = 's' AND key IN ({marks})",
                                           chunk).fetchone()[0]
                gone += self.db.execute(f"DELETE FROM plays WHERE path IN ({marks})", chunk).rowcount
                self.db.execute(f"UPDATE marks SET plays = 0, last_played = NULL WHERE kind = 's' AND key IN ({marks})", chunk)
            self.db.execute("UPDATE marks SET plays = 0, last_played = NULL WHERE kind = 'a' AND key = ?", (album,))
            for artist in artists:
                self.db.execute("UPDATE marks SET plays = MAX(plays - ?, 0) WHERE kind = 'r' AND key = ?", (counted, artist))
            self.db.execute("DELETE FROM marks WHERE plays = 0 AND starred IS NULL AND rating IS NULL")
            self.version += 1
            self._marks_version += 1
        return gone

    # --- Brought in from another server --------------------------------------------------------------

    def import_marks(self, source: str, rows: Iterable[tuple[str, str, int, float | None, float | None, int | None, str]]) -> dict:
        """Marks from another server: (kind, key, plays, last played, starred, rating, fingerprint).
        Plays are added; a star or rating only goes where there's none, and last played only moves
        later. What was changed is written down (imported_marks) for ``remove_import``. Counts of what
        went in."""
        out = {"favourites": 0, "ratings": 0, "plays": 0}
        with self._transaction():
            for kind, key, plays, last, starred, rating, fp in rows:
                row = self.db.execute("SELECT starred, rating, last_played FROM marks WHERE kind = ? AND key = ?", (kind, key)).fetchone()
                had_star, had_rating, had_last = row if row else (None, None, None)
                star = starred if starred and had_star is None else None
                rate = rating if rating and had_rating is None else None
                moved = last if last and (had_last is None or last > had_last) else None
                plays = max(int(plays or 0), 0)
                if not (star or rate or plays or moved):
                    continue
                self.db.execute("INSERT INTO marks (kind, key, starred, rating, plays, last_played, fp) VALUES (?, ?, ?, ?, ?, ?, ?) "
                                "ON CONFLICT(kind, key) DO UPDATE SET plays = plays + excluded.plays, "
                                "starred = COALESCE(starred, excluded.starred), rating = COALESCE(rating, excluded.rating), "
                                "last_played = COALESCE(excluded.last_played, last_played), "
                                "fp = CASE WHEN fp = '' THEN excluded.fp ELSE fp END",
                                (kind, key, star, rate, plays, moved, fp or ""))
                self.db.execute("INSERT OR REPLACE INTO imported_marks VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                (source, kind, key, plays, star, rate, moved, had_last))
                out["favourites"] += bool(star)
                out["ratings"] += bool(rate)
                out["plays"] += plays
            self.version += 1
            self._marks_version += 1
        return out

    def remove_import(self, source: str) -> dict:
        """Undo ``import_marks`` for ``source``: its plays come off, and its star, rating and last-played
        time go wherever they're still the ones it set. Counts of what came out."""
        out = {"favourites": 0, "ratings": 0, "plays": 0}
        with self._transaction():
            rows = self.db.execute("SELECT kind, key, plays, starred, rating, last_played, before_last FROM imported_marks "
                                   "WHERE source = ?", (source,)).fetchall()
            for kind, key, plays, star, rate, moved, before in rows:
                if plays:
                    self.db.execute("UPDATE marks SET plays = MAX(plays - ?, 0) WHERE kind = ? AND key = ?", (plays, kind, key))
                if star is not None:
                    out["favourites"] += self.db.execute("UPDATE marks SET starred = NULL WHERE kind = ? AND key = ? AND starred = ?",
                                                         (kind, key, star)).rowcount
                if rate is not None:
                    out["ratings"] += self.db.execute("UPDATE marks SET rating = NULL WHERE kind = ? AND key = ? AND rating = ?",
                                                      (kind, key, rate)).rowcount
                if moved is not None:
                    self.db.execute("UPDATE marks SET last_played = ? WHERE kind = ? AND key = ? AND last_played = ?",
                                    (before, kind, key, moved))
                out["plays"] += plays or 0
            self.db.execute("DELETE FROM imported_marks WHERE source = ?", (source,))
            self.db.execute("DELETE FROM marks WHERE plays = 0 AND starred IS NULL AND rating IS NULL")
            if rows:
                self.version += 1
                self._marks_version += 1
        return out

    def imported(self, source: str) -> dict:
        """What's in from ``source`` now: favourites, ratings and plays it added."""
        with self._lock:
            fav, rated, plays = self.db.execute(
                "SELECT COUNT(starred), COUNT(rating), COALESCE(SUM(plays), 0) FROM imported_marks WHERE source = ?", (source,)).fetchone()
        return {"favourites": fav, "ratings": rated, "plays": plays}

    def history_from(self, client: str) -> int:
        with self._lock:
            return self.db.execute("SELECT COUNT(*) FROM plays WHERE client = ?", (client,)).fetchone()[0]

    def marks(self) -> dict[str, dict[str, Mark]]:
        """Every mark by kind: {"s": {path: Mark}, "a": {...}, "r": {...}} (cached until marks change)."""
        with self._lock:
            if self._snapshot and self._snapshot[0] == self._marks_version:
                return self._snapshot[1]
            out: dict[str, dict[str, Mark]] = {"s": {}, "a": {}, "r": {}}
            for kind, key, starred, rating, plays, last in self.db.execute(
                    "SELECT kind, key, starred, rating, plays, last_played FROM marks"):
                out.setdefault(kind, {})[key] = Mark(starred, rating, plays or 0, last)
            self._snapshot = (self._marks_version, out)
            return out

    # --- Following songs that move --------------------------------------------------------------

    def _move_mark(self, kind: str, old: str, new: str) -> None:
        # Both have history (a song played under both names): add them together, never lose either.
        self.db.execute(
            "UPDATE marks SET plays = plays + (SELECT plays FROM marks WHERE kind = ?1 AND key = ?2), "
            "starred = COALESCE(starred, (SELECT starred FROM marks WHERE kind = ?1 AND key = ?2)), "
            "rating = COALESCE(rating, (SELECT rating FROM marks WHERE kind = ?1 AND key = ?2)), "
            "last_played = MAX(COALESCE(last_played, 0), COALESCE((SELECT last_played FROM marks WHERE kind = ?1 AND key = ?2), 0)) "
            "WHERE kind = ?1 AND key = ?3 AND EXISTS (SELECT 1 FROM marks WHERE kind = ?1 AND key = ?2)", (kind, old, new))
        self.db.execute("DELETE FROM marks WHERE kind = ?1 AND key = ?2 AND EXISTS "
                        "(SELECT 1 FROM marks WHERE kind = ?1 AND key = ?3)", (kind, old, new))
        self.db.execute("UPDATE marks SET key = ?3 WHERE kind = ?1 AND key = ?2", (kind, old, new))
        self.db.execute("UPDATE OR IGNORE imported_marks SET key = ?3 WHERE kind = ?1 AND key = ?2", (kind, old, new))
        self.db.execute("DELETE FROM imported_marks WHERE kind = ?1 AND key = ?2", (kind, old))

    def move_album(self, old: str, new: str) -> None:
        """An album known by another ID from now on: its heart, rating and plays follow, and where its plays go."""
        if not old or not new or old == new:
            return
        with self._transaction():
            self._move_mark("a", old, new)
            self.version += 1
            self._marks_version += 1
        for pref in ALBUM_RULES:
            ids = self.pref(pref)
            if isinstance(ids, list) and old in ids:
                self.set_pref(pref, sorted({*ids, new} - {old}))

    def move(self, pairs: Iterable[tuple[str, str]], fps: dict[str, str] | None = None) -> None:
        """Files moved from old to new path: their stars, plays, playlist places, queue and bookmarks follow.
        ``fps``: new fingerprints (by new path), when it's another copy of the song that takes over."""
        pairs = [(a, b) for a, b in pairs if a and b and a != b]
        if not pairs:
            return
        # One transaction for the whole move: a reorganized library moves thousands of songs at once, and
        # each statement used to be written to disk on its own (eight per song). And all of them follow, or none.
        with self._transaction():
            for old, new in pairs:
                self._move_mark("s", old, new)
                if fps and fps.get(new):
                    self.db.execute("UPDATE marks SET fp = ? WHERE kind = 's' AND key = ?", (fps[new], new))
                self.db.execute("UPDATE playlist_entries SET path = ? WHERE path = ?", (new, old))
                self.db.execute("UPDATE OR IGNORE plays SET path = ? WHERE path = ?", (new, old))  # the history follows too
                self.db.execute("DELETE FROM plays WHERE path = ?", (old,))  # (a play both names already had)
                self.db.execute("DELETE FROM bookmarks WHERE path = ? AND EXISTS (SELECT 1 FROM bookmarks WHERE path = ?)", (new, old))
                self.db.execute("UPDATE bookmarks SET path = ? WHERE path = ?", (new, old))
            row = self.db.execute("SELECT entries FROM queue WHERE id = 1").fetchone()
            if row:
                moved = dict(pairs)
                entries = [moved.get(p, p) for p in json.loads(row[0])]
                self.db.execute("UPDATE queue SET entries = ? WHERE id = 1", (json.dumps(entries),))
            self.version += 1
            self._marks_version += 1

    def relink(self, known: set[str], by_fp: dict[str, str], gone=lambda path: True) -> int:
        """Song marks whose file is really gone (``gone(path)``) are moved to the one song with the same
        fingerprint, merging with any history it already has. Returns how many."""
        with self._lock:
            candidates = [(k, by_fp[fp]) for k, fp in self.db.execute("SELECT key, fp FROM marks WHERE kind = 's' AND fp != ''")
                          if k not in known and fp in by_fp]
        pairs = [(k, target) for k, target in candidates if gone(k)]
        self.move(pairs)
        return len(pairs)

    # --- Playlists -------------------------------------------------------------------------------

    def playlists(self) -> list[Playlist]:
        with self._lock:
            rows = self.db.execute("SELECT id, name, comment, public, created, changed FROM playlists ORDER BY name COLLATE NOCASE").fetchall()
            return [self._playlist(r) for r in rows]

    def playlist(self, pid: int) -> Playlist | None:
        if not 0 < pid < 2**63:  # past what SQLite can store: no such playlist (a music app sent a huge number)
            return None
        with self._lock:
            row = self.db.execute("SELECT id, name, comment, public, created, changed FROM playlists WHERE id = ?", (pid,)).fetchone()
            return self._playlist(row) if row else None

    def _playlist(self, row) -> Playlist:
        paths = [p for (p,) in self.db.execute("SELECT path FROM playlist_entries WHERE playlist = ? ORDER BY pos", (row[0],))]
        return Playlist(row[0], row[1], row[2], bool(row[3]), row[4], row[5], paths)

    def create_playlist(self, name: str, paths: list[str]) -> int:
        now = time.time()
        with self._transaction():
            cur = self.db.execute("INSERT INTO playlists (name, created, changed) VALUES (?, ?, ?)", (name.strip()[:200] or "Playlist", now, now))
            pid = cur.lastrowid
            self._set_entries(pid, paths)
            self.version += 1
            return pid

    def replace_playlist(self, pid: int, paths: list[str], name: str | None = None) -> bool:
        with self._transaction():
            if self.playlist(pid) is None:
                return False
            if name is not None:
                self.db.execute("UPDATE playlists SET name = ? WHERE id = ?", (name.strip()[:200] or "Playlist", pid))
            self._set_entries(pid, paths)
            self.db.execute("UPDATE playlists SET changed = ? WHERE id = ?", (time.time(), pid))
            self.version += 1
            return True

    def update_playlist(self, pid: int, *, name: str | None = None, comment: str | None = None, public: bool | None = None,
                        add: list[str] = (), remove: list[int] = (), remove_paths: Iterable[str] = ()) -> bool:
        """``remove``: positions; ``remove_paths``: every copy of these songs, found as the playlist
        is now (inside the transaction), so a change made meanwhile never shifts what goes."""
        with self._transaction():
            pl = self.playlist(pid)
            if pl is None:
                return False
            drop, gone = set(remove), set(remove_paths)
            paths = [p for i, p in enumerate(pl.paths) if i not in drop and p not in gone] + list(add)
            for col, value in (("name", name.strip()[:200] if name is not None else None),
                               ("comment", comment[:1000] if comment is not None else None),
                               ("public", int(public) if public is not None else None)):
                if value is not None:
                    self.db.execute(f"UPDATE playlists SET {col} = ? WHERE id = ?", (value, pid))  # noqa: S608 (fixed names)
            self._set_entries(pid, paths)
            self.db.execute("UPDATE playlists SET changed = ? WHERE id = ?", (time.time(), pid))
            self.version += 1
            return True

    def delete_playlist(self, pid: int) -> bool:
        if self.playlist(pid) is None:
            return False
        with self._transaction():
            gone = self.db.execute("DELETE FROM playlists WHERE id = ?", (pid,)).rowcount
            self.db.execute("DELETE FROM playlist_entries WHERE playlist = ?", (pid,))
            self.db.execute("DELETE FROM playlist_covers WHERE playlist = ?", (pid,))  # a new playlist can get this number again
            self.version += 1
            return bool(gone)

    def set_playlist_cover(self, pid: int, data: bytes | None) -> bool:
        """A picture of their own for a playlist, or None to go without."""
        with self._transaction():
            if self.playlist(pid) is None:
                return False
            if data is None:
                self.db.execute("DELETE FROM playlist_covers WHERE playlist = ?", (pid,))
            else:
                self.db.execute("INSERT INTO playlist_covers (playlist, key, data) VALUES (?, ?, ?) "
                                "ON CONFLICT(playlist) DO UPDATE SET key = excluded.key, data = excluded.data",
                                (pid, "pw" + hashlib.sha256(data).hexdigest()[:20], data))
            self.db.execute("UPDATE playlists SET changed = ? WHERE id = ?", (time.time(), pid))
            self.version += 1
            return True

    def playlist_cover_keys(self) -> dict[int, str]:
        """The playlists with a picture of their own, and each one's name (another when it changes)."""
        with self._lock:
            return dict(self.db.execute("SELECT playlist, key FROM playlist_covers"))

    def playlist_cover(self, pid: int) -> bytes | None:
        with self._lock:
            row = self.db.execute("SELECT data FROM playlist_covers WHERE playlist = ?", (pid,)).fetchone()
            return row[0] if row else None

    def _set_entries(self, pid: int, paths: list[str]) -> None:
        self.db.execute("DELETE FROM playlist_entries WHERE playlist = ?", (pid,))
        self.db.executemany("INSERT INTO playlist_entries (playlist, pos, path) VALUES (?, ?, ?)",
                            [(pid, i, p) for i, p in enumerate(paths[:MAX_PLAYLIST])])

    # --- Play queue and bookmarks ---------------------------------------------------------------

    def save_queue(self, paths: list[str], current: int | None, position: int, client: str) -> None:
        self._write("INSERT INTO queue (id, entries, current, position, changed, client) VALUES (1, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET entries = excluded.entries, current = excluded.current, "
                    "position = excluded.position, changed = excluded.changed, client = excluded.client",
                    (json.dumps(paths[:MAX_QUEUE]), current, max(0, position), time.time(), client[:100]))

    def queue(self) -> tuple[list[str], int | None, int, float, str] | None:
        with self._lock:
            row = self.db.execute("SELECT entries, current, position, changed, client FROM queue WHERE id = 1").fetchone()
        return (json.loads(row[0]), row[1], row[2], row[3], row[4]) if row else None

    def bookmarks(self) -> list[tuple[str, int, str, float, float]]:
        with self._lock:
            return self.db.execute("SELECT path, position, comment, created, changed FROM bookmarks ORDER BY changed DESC").fetchall()

    def set_bookmark(self, path: str, position: int, comment: str = "") -> None:
        now = time.time()
        self._write("INSERT INTO bookmarks (path, position, comment, created, changed) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(path) DO UPDATE SET position = excluded.position, comment = excluded.comment, "
                    "changed = excluded.changed", (path, max(0, position), comment[:1000], now, now))

    def delete_bookmark(self, path: str) -> None:
        self._write("DELETE FROM bookmarks WHERE path = ?", (path,))

    # --- Which apps are connected ----------------------------------------------------------------

    def seen(self, client: str) -> None:
        client = (client or "").strip()[:100]
        if client:
            with self._lock:
                self.db.execute("INSERT INTO clients (name, last_seen) VALUES (?, ?) ON CONFLICT(name) DO UPDATE "
                                "SET last_seen = excluded.last_seen", (client, time.time()))

    def clients(self, within: float = 30 * 86400) -> list[tuple[str, float]]:
        with self._lock:
            return self.db.execute("SELECT name, last_seen FROM clients WHERE last_seen > ? ORDER BY last_seen DESC",
                                   (time.time() - within,)).fetchall()


def moves_in(undo: dict | None) -> list[tuple[str, str]]:
    """Every (old, new) file move an activity entry's undo record describes, however deeply nested.

    A "moves" record lists the moves as they happened, [old, new] (undo moves them back), and
    the entry logged for an undo carries the reverse record, also as they happened."""
    out: list[tuple[str, str]] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            if node.get("type") == "moves":
                for pair in node.get("moves") or []:
                    if isinstance(pair, (list, tuple)) and len(pair) == 2 and all(isinstance(x, str) for x in pair):
                        out.append((pair[0], pair[1]))
            for v in node.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(undo)
    return out
