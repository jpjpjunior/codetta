"""Library-wide tag index, so the whole library can be searched in an instant.

Browsing reads one folder at a time; searching every file that way would take
minutes on a big library. Instead, a background thread keeps a small SQLite
database (``library-index.sqlite3`` in the config folder) with each file's tags
and display details:

* The first scan reads every audio file once. Later scans only look at file
  sizes and modification times, and re-read just the files that changed.
* There is no timer: after the startup scan, the library is only re-checked
  when someone searches (at most every ``RESCAN_SECONDS``), so an idle Codetta
  never wakes sleeping hard drives.
* Files Codetta edits itself are refreshed right away (``mark_dirty``).
* Searches never block on a scan; while a scan runs, results cover what has
  been indexed so far.
* It stays small: fingerprints, IDs, ReplayGain values and very long text
  (lyrics) aren't indexed, and the stored track details are compressed. The
  editor reads full tags from the file itself.

Query syntax (see ``parse_query``)::

    genre: rap, hip-hop        tag "genre" contains Rap OR Hip-Hop
    artist: drake genre: rap   both must match
    night drive                every word in title/artist/album/file name

Matching is case- and accent-insensitive and works on word starts, so
``genre: rap`` finds "Rap" and "Hip-Hop, Rap" but not "Trap".
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
import unicodedata
import zlib
from collections.abc import Callable, Iterable
from functools import lru_cache
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from codetta.core.added import AddedDates
from codetta.core.library import is_skipped
from codetta.core.engine import SUPPORTED_EXTENSIONS
from codetta.core.foldercovers import FolderCovers
from codetta.core.library import _is_valid_text, _sort_text
from codetta.core.tagmap import FIELDS

log = logging.getLogger("codetta.index")

SCHEMA_VERSION = 10  # 10: fmt/codec/bits/has_lyrics/has_rg for collector search qualifiers; 9: indexed art_hash column; 8: bit depth and codec (audio quality badges); 4: a stored natural sort key per file; 5: keeps musicbrainz_albumid (Library health); 6: FLAC audio checksum, artist/recording MBIDs (Autoplay); 7: ReplayGain values (music apps)
RESCAN_SECONDS = 15 * 60  # a search re-checks the library if the last scan is older than this
BATCH = 200  # files per database transaction while scanning
PAR_CHUNK = 128  # files per job when worker processes help with a big scan
PAR_START = 256  # use worker processes once this many files need reading (a first scan, a big import)
MAX_QUERY_CHARS = 500

# Tags searched by plain words (no "key:").
FREE_TEXT_KEYS = ("title", "artist", "album", "albumartist")

# Not worth searching, and often large: fingerprints, IDs, loudness data. Some MusicBrainz
# IDs stay: Library health tells matched albums from unmatched ones by the album ID, and
# Autoplay finds ListenBrainz's suggestions in the library by artist and recording IDs.
_SKIP_KEY = re.compile(r"^(lyrics$|unsyncedlyrics$|acoustid_|musicbrainz_(?!(albumid|artistid|albumartistid|trackid)$)|itunnorm|itunsmpb|isrc$|barcode$|tidal_|spotify_|discogs_|deezer_|qobuz_|.*_id$|.*fingerprint)")
# Searchable, but not worth an index entry: sort names and credits repeat the real names.
_DUPLICATE_KEY = re.compile(r"^(.*sort|.*_credit|.*sortorder)$")
# Kept with the track (music apps read them) but never searched: loudness numbers.
_STORE_ONLY_KEY = re.compile(r"^(replaygain_|r128_)")
MAX_INDEXED_VALUE = 300  # longer values (lyrics, essays in comments) aren't searchable
MAX_STORED_VALUE = 1000  # longer values are left out of the stored track details


def _searchable(key: str, value: str) -> bool:
    return (len(value) <= MAX_INDEXED_VALUE and not _SKIP_KEY.match(key) and not _DUPLICATE_KEY.match(key)
            and not _STORE_ONLY_KEY.match(key))


def _slim(track: dict) -> dict:
    """The track details kept in the index: everything the track list shows,
    without huge values. Marked ``partial`` so the editor reloads full tags."""
    tags = {}
    for key, values in (track.get("tags") or {}).items():
        if _SKIP_KEY.match(key.lower()):
            continue
        kept = [v for v in values if len(v) <= MAX_STORED_VALUE]
        if kept:
            tags[key] = kept
    return {**track, "tags": tags, "partial": True}


def _pack(track: dict) -> bytes:
    return zlib.compress(json.dumps(_slim(track), ensure_ascii=False, separators=(",", ":")).encode(), 1)


def _unpack(blob: bytes) -> dict:
    return json.loads(zlib.decompress(blob))


def _share_strings(track: dict, shared: dict[str, str]) -> dict:
    """``track`` with its tag names and values pointing at one shared copy of each string. Read from
    the index, every song has its own "artist", its own "Rock", its own "2016": in a big library
    that's most of what the catalogue holds. Titles and other one-off values gain nothing and lose nothing."""
    tags = track.get("tags")
    if isinstance(tags, dict):
        track["tags"] = {shared.setdefault(k, k): [shared.setdefault(v, v) if isinstance(v, str) else v for v in values]
                         if isinstance(values, list) else values for k, values in tags.items()}
    return {shared.setdefault(k, k): (shared.setdefault(v, v) if isinstance(v, str) and len(v) < 40 else v) for k, v in track.items()}

# Scripts written without spaces between words: match anywhere, not on word starts.
_NO_SPACES = re.compile(r"[฀-๿⺀-鿿가-힯豈-﫿぀-ヿ]")


_APOS = re.compile(r"['’`]")
_NON_ALNUM = re.compile(r"[\W_]+")


@lru_cache(maxsize=8192)
def sfold(text: str) -> str:
    """Search form of ``text``: no accents or case, punctuation as single spaces.

    "Beyoncé" -> "beyonce", "Hip-Hop" -> "hip hop", "Don't" -> "dont".
    """
    if not text:
        return ""
    if not text.isascii():
        text = unicodedata.normalize("NFKD", text)
        text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = _APOS.sub("", text.casefold())
    return " ".join(_NON_ALNUM.split(text)).strip()


def natural_sort_text(path: str) -> str:
    """``natural_key`` as one string SQLite can sort by ("Disc 2" < "Disc 10", case and accents
    ignored), stored per file so a search of 100,000 hits is ordered in C, not in Python."""
    out = []
    for part in re.split(r"(\d+)", path):
        if not part:
            continue
        if part.isdecimal():
            digits = str(int(part))
            out.append("\x00" + digits.rjust(max(20, len(digits)), "0"))
        else:
            out.append("\x01" + _sort_text(part))
    return "".join(out)


def word_match(haystack: str | None, needle: str) -> bool:
    """True if ``needle`` (already folded) starts a word somewhere in ``haystack``.

    ``haystack`` holds one or more folded values separated by "\\x1f".
    """
    if not haystack or not needle:
        return False
    if _NO_SPACES.search(needle):
        return needle in haystack
    return any((" " + part).find(" " + needle) >= 0 for part in haystack.split("\x1f"))


# --- Query parsing ---------------------------------------------------------------------------


@dataclass
class Clause:
    key: str
    label: str
    values: list[str]  # as typed (for display); any of them may match


@dataclass
class Query:
    words: list[str] = field(default_factory=list)  # as typed
    clauses: list[Clause] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.words and not any(c.values for c in self.clauses)


def _norm_key(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


_FIELD_NAMES: dict[str, tuple[str, str]] = {}
for _f in FIELDS:
    _FIELD_NAMES[_norm_key(_f.key)] = (_f.key, _f.label)
    _FIELD_NAMES[_norm_key(_f.label)] = (_f.key, _f.label)
# A few names people naturally type.
for _alias, _key in {"year": "date", "track": "tracknumber", "disc": "discnumber",
                     "band": "albumartist", "albumartist": "albumartist", "label": "label"}.items():
    _label = next((f.label for f in FIELDS if f.key == _key), _key)
    _FIELD_NAMES.setdefault(_norm_key(_alias), (_key, _label))
# "movement: allegro" means the movement's name (the number is "movement number").
_FIELD_NAMES[_norm_key("movement")] = ("movementname", "Movement")
# Collector / power-search qualifiers (handled directly against indexed file metadata).
_COLLECTOR_KEYS = {"library", "format", "bits", "missing", "unmatched"}
for _alias, (_key, _label) in {
    "library": ("library", "Library"),
    "lib": ("library", "Library"),
    "format": ("format", "Format"),
    "fmt": ("format", "Format"),
    "bits": ("bits", "Bit depth"),
    "bitdepth": ("bits", "Bit depth"),
    "missing": ("missing", "Missing"),
    "unmatched": ("unmatched", "Unmatched"),
}.items():
    _FIELD_NAMES[_norm_key(_alias)] = (_key, _label)

_BITS_CMP_RE = re.compile(r"\b(?:bits|bitdepth)\s*(>=|<=|>|<|=)\s*(\d+)\b", re.IGNORECASE)
_BITS_VAL_RE = re.compile(r"^(>=|<=|>|<|=)?\s*(\d+)$")
_RG_KEYS = frozenset({"replaygain_track_gain", "replaygain_album_gain", "r128_track_gain", "r128_album_gain"})
_LYRICS_KEYS = frozenset({"lyrics", "unsyncedlyrics"})
_MB_MATCHED_KEYS = ("musicbrainz_albumid", "musicbrainz album id", "musicbrainz_trackid")


def _libfold(path: str) -> str:
    return sfold(path.split("/", 1)[0]) if "/" in path else ""


def parse_query(text: str, is_custom_key: Callable[[str], bool] = lambda k: False) -> Query:
    """Split a search into ``key: value, value`` clauses and plain words.

    A key is a known field name or label ("genre", "Album artist", "year"), a
    collector qualifier ("library", "format", "bits", "missing", "unmatched",
    or ``bits>=24``), or a single word that is the name of a tag found in the
    library (custom tags). Anything else, colons included, is plain text.
    """
    text = text[:MAX_QUERY_CHARS]
    # Normalize "bits>=24" / "bits >= 24" into "bits: >=24" so the unified clause parser handles it.
    text = _BITS_CMP_RE.sub(lambda m: f"bits: {m.group(1)}{m.group(2)}", text)
    markers: list[tuple[int, int, str, str]] = []  # (start, end, key, label)
    for colon in (m.start() for m in re.finditer(":", text)):
        before = text[: colon]
        floor = markers[-1][1] if markers else 0
        words = list(re.finditer(r"\S+", before))
        for n in (3, 2, 1):  # longest field name first ("album artist" before "artist")
            if len(words) < n or words[-n].start() < floor:
                continue
            start = words[-n].start()
            name = _norm_key(before[start:])
            if name in _FIELD_NAMES:
                key, label = _FIELD_NAMES[name]
            elif n == 1 and re.fullmatch(r"[\w.-]{1,64}", before[start:].strip()) and is_custom_key(before[start:].strip().lower()):
                key = label = before[start:].strip().lower()
            else:
                continue
            markers.append((start, colon + 1, key, label))
            break

    query = Query()
    head = text[: markers[0][0]] if markers else text
    query.words = [w for w in head.split() if sfold(w)]
    for i, (_, end, key, label) in enumerate(markers):
        stop = markers[i + 1][0] if i + 1 < len(markers) else len(text)
        values = [v.strip() for v in re.split(r"[,;]", text[end:stop]) if sfold(v)]
        query.clauses.append(Clause(key, label, values))
    return query


# --- The index ---------------------------------------------------------------------------------


@dataclass
class IndexStatus:
    ready: bool  # the first full scan has finished
    scanning: bool
    files: int  # files currently in the index
    seen: int  # files looked at in the scan that's running


Describe = Callable[[Path, str], dict]  # (absolute path, library-relative path) -> track JSON


class _Workers:
    """Helper processes (``python -m codetta.core.describe``) that read files during a big scan.

    Jobs go out as JSON lines, results come back the same way; each worker has at most one job.
    A worker that dies hands its job back to be read here, so a scan never gets stuck."""

    def __init__(self, n: int, fallback: Callable[[list], list]) -> None:
        import subprocess
        import sys
        self.fallback = fallback
        self.procs = []
        for _ in range(n):
            try:
                # A packaged app (one .exe) has no "python -m": it starts itself in helper mode instead.
                cmd = [sys.executable, "--codetta-describe-worker"] if getattr(sys, "frozen", False) else \
                    [sys.executable, "-m", "codetta.core.describe"]
                self.procs.append(subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                                   stdout=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1))
            except OSError as exc:
                log.warning("Couldn't start an index helper: %s", exc)
        self.started = list(self.procs)  # every helper ever started: all are reaped in close()
        self.busy: list[tuple[object, str, list]] = []  # (process, root, items), oldest first

    def __bool__(self) -> bool:
        return bool(self.procs)

    def _collect(self) -> list:
        proc, root, items = self.busy.pop(0)
        line = proc.stdout.readline()
        if not line:  # the helper died: read its files here instead
            log.warning("An index helper stopped; carrying on without it")
            self.procs.remove(proc)
            return self.fallback(items)
        try:
            return [tuple(r) for r in json.loads(line)]
        except ValueError:
            return self.fallback(items)

    def submit(self, root: str, items: list) -> list:
        """Hand ``items`` to a free helper; returns whatever finished meanwhile."""
        done = []
        busy_procs = {id(b[0]) for b in self.busy}
        free = next((p for p in self.procs if id(p) not in busy_procs), None)
        while free is None and self.busy:
            proc = self.busy[0][0]
            done.extend(self._collect())
            free = proc if proc in self.procs else next((p for p in self.procs if id(p) not in {id(b[0]) for b in self.busy}), None)
        if free is None:  # every helper is gone
            return done + self.fallback(items)
        try:
            free.stdin.write(json.dumps({"root": root, "items": items}, ensure_ascii=False) + "\n")
            free.stdin.flush()
            self.busy.append((free, root, items))
        except OSError:
            self.procs.remove(free)
            done.extend(self.fallback(items))
        return done

    def finish(self) -> list:
        done = []
        while self.busy:
            done.extend(self._collect())
        return done

    def close(self) -> None:
        """Stop every helper and close its pipes (including any that died along the way)."""
        for p in self.started:
            try:
                p.stdin.close()
            except Exception:  # noqa: BLE001 - already closed or broken
                pass
            try:
                p.wait(timeout=5)
            except Exception:  # noqa: BLE001
                p.kill()
                p.wait()
            try:
                p.stdout.close()
            except Exception:  # noqa: BLE001
                pass
        self.procs, self.started = [], []


class LibraryIndex:
    """Keeps the searchable copy of the library's tags up to date.

    ``describe(path, rel)`` returns the JSON-able track dict (the same shape the
    browse API sends: tags, format, duration, art…), or raises ``OSError`` /
    any exception for unreadable files, which are indexed with an ``error``.
    """

    def __init__(self, root: Path, db_path: Path | None, describe: Describe, rescan_seconds: float = RESCAN_SECONDS,
                 parallel: Callable[[str, list[tuple[str, int, int]]], list] | None = None, workers: int = 0,
                 added: AddedDates | None = None):
        """``parallel`` (a picklable function: (root, [(rel, mtime, size)]) -> [(rel, mtime, size, track)])
        lets big scans use ``workers`` processes; 0/1 workers reads everything here. ``added`` keeps
        when each file was first seen ("Recently added"), apart from the index so a rebuild keeps it."""
        self.root = Path(os.path.abspath(root))
        self.folder_covers = FolderCovers(self.root)
        self.added = added
        self.describe = describe
        self.parallel = parallel
        self.workers = workers
        self.rescan_seconds = rescan_seconds
        self._lock = threading.Lock()  # guards the connection
        self.version = 0  # goes up whenever a file is added, changed or removed (for caches)
        self._change_history: list[tuple[int, frozenset[str] | None]] = []
        self._dirty: set[str] = set()
        self._dirty_lock = threading.Lock()
        # Held while edited files are re-read and stored: a search waits for a re-read already under
        # way (the background thread may have taken the files), so it never shows the old tags.
        self._flush_lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._scanning = False
        self._seen = 0
        self._unsure: list[str] = []  # what the current scan couldn't read
        self._ready = False
        self._last_scan = 0.0  # monotonic time the last full scan finished
        self._scan_requested = True  # scan once at startup
        self.db = self._open(db_path)

    # -- database ------------------------------------------------------------------------------

    def _open(self, db_path: Path | None) -> sqlite3.Connection:
        db = None
        if db_path is not None:
            try:
                db_path.parent.mkdir(parents=True, exist_ok=True)
                db = sqlite3.connect(db_path, check_same_thread=False)
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=NORMAL")
                db.execute("PRAGMA busy_timeout=5000")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version not in (0, SCHEMA_VERSION):  # older layout: rebuild from scratch
                    db.executescript(
                        "DROP TRIGGER IF EXISTS files_ai; DROP TRIGGER IF EXISTS files_ad; "
                        "DROP TRIGGER IF EXISTS files_au; DROP TABLE IF EXISTS files_fts; "
                        "DROP TABLE IF EXISTS files; DROP TABLE IF EXISTS tags; DROP TABLE IF EXISTS keys; VACUUM;"
                    )
            except (OSError, sqlite3.Error) as exc:
                log.warning("Library index can't be saved in the config folder (%s); keeping it in memory.", exc)
                db = None
        if db is None:
            db = sqlite3.connect(":memory:", check_same_thread=False)
        else:
            try:
                db.execute("PRAGMA mmap_size=67108864")  # 64 MB memory-mapped reads on disk indexes
            except sqlite3.Error:
                pass
        db.execute("PRAGMA cache_size=-32000")
        db.execute("PRAGMA temp_store=MEMORY")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS files (
                id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, mtime INTEGER, size INTEGER,
                text TEXT, track BLOB NOT NULL, nkey TEXT NOT NULL DEFAULT '', art_hash TEXT,
                fmt TEXT NOT NULL DEFAULT '', codec TEXT NOT NULL DEFAULT '',
                bits INTEGER NOT NULL DEFAULT 0, has_lyrics INTEGER NOT NULL DEFAULT 0,
                has_rg INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS keys (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
            -- One row per file and tag; tag names are stored once, in "keys".
            CREATE TABLE IF NOT EXISTS tags (
                key INTEGER NOT NULL, file INTEGER NOT NULL, value TEXT NOT NULL,
                PRIMARY KEY (key, file)) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS tags_file ON tags(file);
            CREATE INDEX IF NOT EXISTS files_path_art ON files(path, art_hash) WHERE art_hash IS NOT NULL;
            CREATE INDEX IF NOT EXISTS files_fmt_bits ON files(fmt, bits, nkey, path);
            CREATE INDEX IF NOT EXISTS files_missing_lyrics ON files(nkey, path) WHERE has_lyrics = 0;
            CREATE INDEX IF NOT EXISTS files_missing_rg ON files(nkey, path) WHERE has_rg = 0;
            CREATE INDEX IF NOT EXISTS files_missing_art ON files(nkey, path) WHERE art_hash IS NULL;
            """
        )
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        db.create_function("wm", 2, word_match, deterministic=True)
        db.create_function("libfold", 1, _libfold, deterministic=True)
        db.commit()
        self._key_ids = dict(db.execute("SELECT name, id FROM keys").fetchall())
        return db

    def _key_id(self, cur: sqlite3.Cursor, name: str) -> int:
        if name not in self._key_ids:
            cur.execute("INSERT OR IGNORE INTO keys(name) VALUES (?)", (name,))
            self._key_ids[name] = cur.execute("SELECT id FROM keys WHERE name=?", (name,)).fetchone()[0]
        return self._key_ids[name]

    def _record_change_locked(self, paths: frozenset[str] | None) -> None:
        self._change_history.append((self.version, paths))
        if len(self._change_history) > 64:
            self._change_history = self._change_history[-64:]

    def _store(self, rows: list[tuple[str, int, int, dict]], *, record_paths: bool = False) -> None:
        if not rows:
            return
        # Run Unicode folding, sort keys, JSON and zlib outside the SQLite lock so searches never stall.
        prepared = []
        for rel, mtime, size, track in rows:
            tags = track.get("tags") or {}
            text = "\x1f".join(
                [sfold(v) for k in FREE_TEXT_KEYS for v in tags.get(k, [])] + [sfold(Path(rel).stem)]
            )
            merged: dict[str, list[str]] = {}  # "Genre" and "genre" are the same tag
            has_lyrics = 0
            has_rg = 0
            for k, vals in tags.items():
                kl = k.lower()
                if kl in _LYRICS_KEYS and any(str(v).strip() for v in vals):
                    has_lyrics = 1
                if kl in _RG_KEYS and any(str(v).strip() for v in vals):
                    has_rg = 1
                kept = [sfold(v) for v in vals if _searchable(kl, v)]
                if kept:
                    merged.setdefault(kl, []).extend(kept)
            if not has_lyrics:
                try:
                    if (self.root / rel).with_suffix(".lrc").is_file():
                        has_lyrics = 1
                except OSError:
                    pass
            art = track.get("art") or {}
            art_hash = art.get("hash") if not art.get("file") else None
            fmt = (track.get("format") or "").lower()
            codec = (track.get("codec") or "").lower()
            bits = int(track.get("bits") or 0)
            prepared.append((rel, mtime, size, text, _pack(track), natural_sort_text(rel), art_hash,
                             fmt, codec, bits, has_lyrics, has_rg, merged))
        with self._lock:
            cur = self.db.cursor()
            for rel, mtime, size, text, blob, nkey, art_hash, fmt, codec, bits, has_lyrics, has_rg, merged in prepared:
                row = cur.execute("SELECT id FROM files WHERE path=?", (rel,)).fetchone()
                if row:
                    file_id = row[0]
                    cur.execute("DELETE FROM tags WHERE file=?", (file_id,))
                    cur.execute(
                        "UPDATE files SET mtime=?, size=?, text=?, track=?, nkey=?, art_hash=?, "
                        "fmt=?, codec=?, bits=?, has_lyrics=?, has_rg=? WHERE id=?",
                        (mtime, size, text, blob, nkey, art_hash, fmt, codec, bits, has_lyrics, has_rg, file_id),
                    )
                else:
                    cur.execute(
                        "INSERT INTO files(path, mtime, size, text, track, nkey, art_hash, "
                        "fmt, codec, bits, has_lyrics, has_rg) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (rel, mtime, size, text, blob, nkey, art_hash, fmt, codec, bits, has_lyrics, has_rg),
                    )
                    file_id = cur.lastrowid
                if merged:
                    cur.executemany("INSERT INTO tags(key, file, value) VALUES (?,?,?)",
                                    [(self._key_id(cur, k), file_id, "\x1f".join(v)) for k, v in merged.items()])
            self.db.commit()
            self.version += 1
            self._record_change_locked(frozenset(rel for rel, *_ in rows) if record_paths else None)
        if self.added is not None:  # new files get a date; known ones keep theirs (a tag save)
            self.added.note((rel, mtime / 1e9) for rel, mtime, _size, _track in rows)

    def _remove(self, rels: Iterable[str], *, record_paths: bool = False) -> None:
        rels = list(rels)
        if not rels:
            return
        with self._lock:
            for r in rels:
                row = self.db.execute("SELECT id FROM files WHERE path=?", (r,)).fetchone()
                if row:
                    self.db.execute("DELETE FROM tags WHERE file=?", (row[0],))
                    self.db.execute("DELETE FROM files WHERE id=?", (row[0],))
            self.db.commit()
            self.version += 1
            self._record_change_locked(frozenset(rels) if record_paths else None)

    def _read_item(self, item: tuple[str, int, int]) -> tuple[str, int, int, dict]:
        rel, mtime, size = item
        try:
            track = self.describe(self.root / rel, rel)
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the scan
            track = {"path": rel, "name": rel.rsplit("/", 1)[-1], "error": str(exc) or type(exc).__name__}
        return rel, mtime, size, track

    def _read(self, rel: str, st: os.stat_result) -> tuple[str, int, int, dict]:
        try:
            track = self.describe(self.root / rel, rel)
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the scan
            track = {"path": rel, "name": rel.rsplit("/", 1)[-1], "error": str(exc) or type(exc).__name__}
        return rel, st.st_mtime_ns, st.st_size, track

    # -- scanning ----------------------------------------------------------------------------------

    def _walk(self) -> Iterable[tuple[str, os.stat_result]]:
        """Every audio file under the root (following folder links, once each). Folders and
        entries that can't be read right now go in self._unsure: not seen isn't gone."""
        seen_dirs: set[tuple[int, int]] = set()
        stack = [""]
        while stack and not self._stop.is_set():
            rel_dir = stack.pop()
            folder = self.root / rel_dir if rel_dir else self.root
            try:
                st = folder.stat()
                if (st.st_dev, st.st_ino) in seen_dirs:
                    continue  # a link loop, or the same folder linked twice
                seen_dirs.add((st.st_dev, st.st_ino))
                with os.scandir(folder) as entries:
                    items = list(entries)
            except FileNotFoundError:
                continue  # deleted while scanning: its files are gone
            except OSError:
                self._unsure.append(rel_dir)  # no permission, a share that dropped out for a moment
                continue
            for entry in items:
                if is_skipped(entry.name) or not _is_valid_text(entry.name):
                    continue
                rel = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
                try:
                    if entry.is_dir():
                        stack.append(rel)
                    elif entry.is_file() and Path(entry.name).suffix.lower() in SUPPORTED_EXTENSIONS:
                        yield rel, entry.stat()
                except FileNotFoundError:
                    continue
                except OSError:
                    self._unsure.append(rel)
                    continue

    def scan(self) -> None:
        """Bring the index up to date with the files on disk."""
        if not self.root.is_dir():
            return
        self._scanning, self._seen, self._unsure = True, 0, []
        started = time.monotonic()
        pool = None
        try:
            with self._lock:
                known = {p: (m, s) for p, m, s in self.db.execute("SELECT path, mtime, size FROM files")}
            if self.added is not None and not self.added.seeded:  # upgrading: date what's indexed already
                self.added.note((p, m / 1e9) for p, (m, _s) in known.items())
            present: set[str] = set()
            batch: list[tuple[str, int, int, dict]] = []
            changed = 0
            pending: list[tuple[str, int, int]] = []  # waiting to be read (in a helper, once it's worth it)

            def store(rows: list) -> None:
                nonlocal changed, batch
                batch.extend(rows)
                if len(batch) >= BATCH:
                    self._store(batch)
                    changed += len(batch)
                    batch = []

            def read_here(items: list) -> list:
                return [self._read_item(i) for i in items]

            for rel, st in self._walk():
                present.add(rel)
                self._seen += 1
                if known.get(rel) == (st.st_mtime_ns, st.st_size):
                    continue
                pending.append((rel, st.st_mtime_ns, st.st_size))
                if pool is None and len(pending) >= PAR_START and self.parallel and self.workers > 1:
                    pool = _Workers(self.workers, read_here) or None
                if pool is not None and len(pending) >= PAR_CHUNK:
                    store(pool.submit(str(self.root), pending))  # bounded: one job per helper at a time
                    pending = []
                elif pool is None and len(pending) >= PAR_START:
                    store([self._read_item(i) for i in pending])  # no workers: read here, in order
                    pending = []
                self._flush_dirty()  # edits made during a long first scan show up quickly
            if pool is not None:
                if pending:
                    store(pool.submit(str(self.root), pending))
                    pending = []
                store(pool.finish())
                pool.close()
            store([self._read_item(i) for i in pending])
            if batch:
                self._store(batch)
                changed += len(batch)
            if not self._stop.is_set():
                gone = {p for p in set(known) - present
                        if not any(u == "" or p == u or p.startswith(u + "/") for u in self._unsure)}
                self._remove(gone)
                if self.added is not None:
                    self.added.forget(gone)
                    self.added.mark_seeded()
                self._ready = True
                self._last_scan = time.monotonic()
                if changed or gone:
                    with self._lock:  # fold the write-ahead log back in, so it doesn't linger on disk
                        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                if changed or gone:
                    log.info("Library index: %d files, %d updated, %d removed (%.1fs)",
                             len(present), changed, len(gone), time.monotonic() - started)
        finally:
            if pool is not None:
                pool.close()  # never leave helpers behind, even if the scan stopped half-way
            self._scanning = False

    def mark_dirty(self, rels: Iterable[str]) -> None:
        """Files Codetta just changed: re-read them before the next search. Only music counts,
        like in a full scan: a moved folder's cover.jpg or .lrc isn't a song that can't be read."""
        songs = [r for r in rels if PurePosixPath(r).suffix.lower() in SUPPORTED_EXTENSIONS
                 and not any(is_skipped(part) for part in r.split("/"))]
        with self._dirty_lock:
            self._dirty.update(songs)
        self._wake.set()

    def flush_dirty(self) -> None:
        """Re-read any files marked dirty right now (fast: only the files Codetta just changed)."""
        self._flush_dirty()

    def _flush_dirty(self) -> None:
        with self._flush_lock:
            self._flush_dirty_locked()

    def _flush_dirty_locked(self) -> None:
        with self._dirty_lock:
            dirty, self._dirty = self._dirty, set()
        if not dirty:
            return
        rows, gone = [], []
        for rel in dirty:
            try:
                st = (self.root / rel).stat()
            except OSError:
                gone.append(rel)
                continue
            rows.append(self._read(rel, st))
        if rows:
            self._store(rows, record_paths=True)
        self._remove(gone, record_paths=True)

    def changed_paths_since(self, since_version: int) -> set[str] | None:
        """Paths added/updated/removed since ``since_version``, or None if a full scan or history rollover happened."""
        with self._lock:
            if since_version == self.version:
                return set()
            if not self._change_history or since_version < self._change_history[0][0] - 1:
                return None
            out: set[str] = set()
            for v, paths in self._change_history:
                if v > since_version:
                    if paths is None:
                        return None
                    out.update(paths)
            return out

    def tracks_in_folders(self, folders: Iterable[str], include_folder_art: bool = False) -> list[tuple[str, dict]]:
        """Indexed tracks living inside ``folders`` (including nested disc subfolders), via prefix range scans."""
        uniq = sorted({f.strip("/") for f in folders})
        if not uniq:
            return []
        raw: dict[str, bytes] = {}
        with self._lock:
            for folder in uniq:
                if not folder:
                    rows = self.db.execute(
                        "SELECT path, track FROM files WHERE instr(path, '/') = 0 ORDER BY path"
                    ).fetchall()
                else:
                    lo, hi = folder + "/", folder + "0"  # "0" sorts right after "/"
                    rows = self.db.execute(
                        "SELECT path, track FROM files WHERE path >= ? AND path < ? ORDER BY path",
                        (lo, hi),
                    ).fetchall()
                for path, blob in rows:
                    raw[path] = blob
        if not raw:
            return []
        fill = self.folder_covers.batch()[1] if include_folder_art else None
        return [
            (p, fill(p, _unpack(raw[p])) if fill is not None else _unpack(raw[p]))
            for p in sorted(raw)
        ]

    # -- background thread -------------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="codetta-index", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def request_rescan(self, force: bool = False) -> None:
        """Called on each search: re-check the library if the last scan is old. ``force``: now
        (a music app's "scan library" button)."""
        if not self._scanning and (force or time.monotonic() - self._last_scan > self.rescan_seconds):
            self._scan_requested = True
            self._wake.set()

    def _run(self) -> None:
        # No timer: sleeps until something asks (startup, a search, an edit).
        while not self._stop.is_set():
            try:
                if self._scan_requested:
                    self._scan_requested = False
                    self.scan()
                self._flush_dirty()
            except Exception:  # noqa: BLE001 - keep the index alive; try again on the next request
                log.exception("Library index scan failed")
                self._last_scan = time.monotonic()
            self._wake.wait()
            self._wake.clear()

    # -- searching ---------------------------------------------------------------------------------

    def status(self) -> IndexStatus:
        with self._lock:
            files = self.db.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        return IndexStatus(ready=self._ready, scanning=self._scanning, files=files, seen=self._seen)

    def all_tracks(self) -> list[tuple[str, dict]]:
        """Every indexed track (path, details), in path order. ~5,000 tracks take
        about a tenth of a second: no file is opened."""
        with self._lock:
            rows = self.db.execute("SELECT path, track FROM files ORDER BY path").fetchall()
        _, fill = self.folder_covers.batch()
        return [(p, fill(p, _unpack(t))) for p, t in rows]

    def catalog_rows(self) -> list[tuple[str, int, int, dict]]:
        """Every indexed track as (path, size, mtime in ns, details): what music apps browse."""
        with self._lock:
            rows = self.db.execute("SELECT path, size, mtime, track FROM files ORDER BY path").fetchall()
        shared: dict[str, str] = {}  # one copy of each tag name and each repeated value, for the whole catalogue
        _, fill = self.folder_covers.batch()
        return [(p, s or 0, m or 0, fill(p, _share_strings(_unpack(t), shared))) for p, s, m, t in rows]

    def fingerprint(self) -> tuple:
        """Changes whenever a file is added, removed or re-read (cheap: no track details)."""
        with self._lock:
            # Modification times are in nanoseconds: summed whole they'd overflow SQLite's integers
            # after a handful of files, so only their low digits are added up.
            return tuple(self.db.execute("SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(SUM(mtime % 1000000007), 0), "
                                         "COALESCE(SUM(size % 1000000007), 0) FROM files").fetchone())

    def stored(self, rels: list[str]) -> dict[str, tuple[int, int, dict]]:
        """What the index has for these files: path -> (mtime_ns, size, details)."""
        out: dict[str, tuple[int, int, dict]] = {}
        _, fill = self.folder_covers.batch()
        for i in range(0, len(rels), 900):  # SQLite's limit on query parameters
            chunk = rels[i:i + 900]
            q = "SELECT path, mtime, size, track FROM files WHERE path IN (" + ",".join("?" * len(chunk)) + ")"
            with self._lock:
                rows = self.db.execute(q, chunk).fetchall()
            for path, mtime, size, blob in rows:
                out[path] = (mtime, size, fill(path, _unpack(blob)))
        return out

    def art_meta(self, rel: str) -> tuple[int, int, str | None] | None:
        """(mtime_ns, size, embedded art_hash or None) for one indexed file, without unpacking its blob."""
        with self._lock:
            row = self.db.execute("SELECT mtime, size, art_hash FROM files WHERE path = ?", (rel,)).fetchone()
        return (row[0], row[1], row[2]) if row is not None else None

    def art_meta_many(self, rels: Iterable[str]) -> dict[str, tuple[int, int, str | None]]:
        """Batch ``art_meta`` lookup for many paths in chunked SQLite IN queries."""
        paths = list(dict.fromkeys(rels))
        if not paths:
            return {}
        out: dict[str, tuple[int, int, str | None]] = {}
        with self._lock:
            for i in range(0, len(paths), 500):
                chunk = paths[i:i + 500]
                placeholders = ",".join("?" * len(chunk))
                rows = self.db.execute(
                    f"SELECT path, mtime, size, art_hash FROM files WHERE path IN ({placeholders})",
                    chunk,
                ).fetchall()
                for path, mtime, size, art_hash in rows:
                    out[path] = (mtime, size, art_hash)
        return out

    def iter_paths(self, chunk: int = 5000):
        """Every indexed track path in path order, without decompressing track blobs or checking folder covers."""
        last = ""
        while True:
            with self._lock:
                rows = self.db.execute("SELECT path FROM files WHERE path > ? ORDER BY path LIMIT ?",
                                       (last, chunk)).fetchall()
            if not rows:
                return
            for (path,) in rows:
                yield path
            last = rows[-1][0]

    def iter_tracks(self, chunk: int = 2000, include_folder_art: bool = True):
        """Every indexed track (path, details) in path order, read a chunk at a time, so even a
        huge library is never all in memory at once (and indexing isn't blocked meanwhile)."""
        last = ""
        fill = self.folder_covers.fill if include_folder_art else None
        seen: dict[str, dict | None] = {}
        while True:
            with self._lock:
                rows = self.db.execute("SELECT path, track FROM files WHERE path > ? ORDER BY path LIMIT ?",
                                       (last, chunk)).fetchall()
            if not rows:
                return
            for path, blob in rows:
                track = _unpack(blob)
                yield path, fill(path, track, seen) if fill is not None else track
            last = rows[-1][0]

    def cover_tracks(self, folders: Iterable[str], look: int = 30) -> dict[str, tuple[str, str]]:
        """For each folder, a track inside it (at any depth) that has embedded art:
        folder -> (track path, art hash). Reads the index only (no file is opened or decompressed)."""
        folders = list(folders)
        out: dict[str, tuple[str, str]] = {}
        missing_first: dict[str, str] = {}
        with self._lock:
            for folder in folders:
                lo, hi = (folder + "/", folder + "0") if folder else ("", "\U0010ffff")  # "0" sorts right after "/"
                row = self.db.execute(
                    "SELECT path, art_hash FROM files WHERE path >= ? AND path < ? AND art_hash IS NOT NULL ORDER BY path LIMIT 1",
                    (lo, hi),
                ).fetchone()
                if row:
                    out[folder] = (row[0], row[1])
                else:
                    first = self.db.execute(
                        "SELECT path FROM files WHERE path >= ? AND path < ? ORDER BY path LIMIT 1",
                        (lo, hi),
                    ).fetchone()
                    if first:
                        missing_first[folder] = first[0]
        for folder, path in missing_first.items():  # no cover inside the songs: a cover.jpg in the folder
            found = self.folder_covers.for_track(path)
            if found:
                out[folder] = (path, found["hash"])
        return out

    def paths_with_any(self, keys: Iterable[str]) -> set[str]:
        """Files that have at least one of these tags (by name, any case)."""
        with self._lock:
            ids = [self._key_ids[k] for k in {k.lower() for k in keys} if k in self._key_ids]
            if not ids:
                return set()
            q = ("SELECT DISTINCT f.path FROM files f JOIN tags t ON t.file = f.id WHERE t.key IN ("
                 + ",".join("?" * len(ids)) + ")")
            return {p for (p,) in self.db.execute(q, ids)}

    def sample_values(self, keys: Iterable[str], tracks: int = 400, per_key: int = 12) -> dict[str, list[str]]:
        """A few real values of each tag from a random handful of tracks (search ideas, examples).
        Values keep their own spelling; "Various Artists" and very long values are left out."""
        keys = [k.lower() for k in keys]
        with self._lock:
            rows = self.db.execute("SELECT track FROM files ORDER BY random() LIMIT ?", (tracks,)).fetchall()
        out: dict[str, list[str]] = {k: [] for k in keys}
        seen: dict[str, set[str]] = {k: set() for k in keys}
        for (blob,) in rows:
            tags = {k.lower(): v for k, v in (_unpack(blob).get("tags") or {}).items()}
            for k in keys:
                for v in (tags.get(k) or [])[:1]:
                    v = v.strip()
                    folded = sfold(v)
                    if not folded or len(v) > 40 or folded in seen[k] or folded in ("various artists", "unknown"):
                        continue
                    if len(out[k]) < per_key:
                        seen[k].add(folded)
                        out[k].append(v)
        return out

    def paths_where(self, key: str, value: str, limit: int = 5000) -> set[str]:
        """Files whose ``key`` tag is ``value`` (any case or accents; one of several values counts)."""
        want = sfold(value)
        with self._lock:
            kid = self._key_ids.get(key.lower())
            if kid is None or not want:
                return set()
            rows = self.db.execute(
                "SELECT f.path FROM tags t JOIN files f ON f.id = t.file WHERE t.key = ? "
                "AND instr(char(31) || t.value || char(31), char(31) || ? || char(31)) > 0 LIMIT ?",
                (kid, want, limit)).fetchall()
        return {p for (p,) in rows}

    def distinct_values(self, key: str, limit: int = 20000) -> list[str]:
        """Every value of one tag in the library, as it's searched (folded): Autoplay's genre spellings."""
        with self._lock:
            kid = self._key_ids.get(key.lower())
            if kid is None:
                return []
            rows = self.db.execute("SELECT DISTINCT value FROM tags WHERE key = ? LIMIT ?", (kid, limit)).fetchall()
        return sorted({v for (joined,) in rows for v in joined.split("\x1f") if v})

    def random_paths(self, n: int) -> list[str]:
        """Up to ``n`` files picked at random (Autoplay's last resort)."""
        with self._lock:
            rows = self.db.execute("SELECT path FROM files ORDER BY random() LIMIT ?", (max(0, n),)).fetchall()
        return [p for (p,) in rows]

    def has_key(self, key: str) -> bool:
        with self._lock:
            return key in self._key_ids

    def search(self, query: Query, limit: int = 500, order=None,
               matched_paths: Iterable[str] | None = None) -> tuple[list[dict], int]:
        """Tracks matching ``query``, in library order (first ``limit``), and the total count.
        ``order(paths)``: a different order for the matches (best match first), applied before the limit."""
        if query.empty:
            return [], 0
        self._flush_dirty()
        extra_matched = frozenset(matched_paths) if matched_paths else frozenset()
        unmatched_filter: str | None = None
        sql = ["SELECT path FROM files WHERE 1"]
        args: list[object] = []
        check_missing_art = False
        # instr() (in C) rules most rows out before the Python word check runs on what's left.
        for word in query.words:
            folded = sfold(word)
            sql.append("AND instr(text, ?) AND wm(text, ?)")
            args += [folded, folded]
        for clause in query.clauses:
            if not clause.values:
                continue
            if clause.key == "library":
                libs = [sfold(v) for v in clause.values if sfold(v)]
                if libs:
                    sql.append("AND libfold(path) IN (" + ",".join("?" * len(libs)) + ")")
                    args.extend(libs)
                continue
            if clause.key == "format":
                parts: list[str] = []
                for raw in clause.values:
                    v = raw.strip().lower()
                    if not v:
                        continue
                    if v == "alac":
                        parts.append("(fmt = 'alac' OR codec LIKE 'alac%')")
                    elif v == "aac":
                        parts.append("(fmt = 'aac' OR codec LIKE 'aac%' OR codec LIKE 'mp4a%')")
                    elif v in ("flac", "mp3", "mp2", "m4a", "m4b", "ogg", "oga", "opus", "wav",
                               "aiff", "aif", "wma", "wv", "dsf", "dff", "tta", "ape", "mpc", "oggflac"):
                        parts.append("fmt = ?")
                        args.append(v)
                    else:
                        parts.append("(fmt = ? OR codec = ?)")
                        args += [v, v]
                if parts:
                    sql.append("AND (" + " OR ".join(parts) + ")")
                continue
            if clause.key == "bits":
                parts = []
                for raw in clause.values:
                    m = _BITS_VAL_RE.match(raw.strip())
                    if not m:
                        continue
                    op = m.group(1) or "="
                    n = int(m.group(2))
                    if op in ("<", "<="):
                        parts.append(f"(bits > 0 AND bits {op} ?)")
                    else:
                        parts.append(f"bits {op} ?")
                    args.append(n)
                if parts:
                    sql.append("AND (" + " OR ".join(parts) + ")")
                else:
                    return [], 0
                continue
            if clause.key == "unmatched":
                want_unmatched = False
                want_matched = False
                for raw in clause.values:
                    v = raw.strip().lower()
                    if v in ("true", "yes", "1"):
                        want_unmatched = True
                    elif v in ("false", "no", "0"):
                        want_matched = True
                if not want_unmatched and not want_matched:
                    return [], 0
                if want_unmatched and not want_matched:
                    placeholders = ",".join("?" * len(_MB_MATCHED_KEYS))
                    sql.append(f"AND id NOT IN (SELECT file FROM tags WHERE key IN "
                               f"(SELECT id FROM keys WHERE name IN ({placeholders})))")
                    args.extend(_MB_MATCHED_KEYS)
                    if extra_matched:
                        unmatched_filter = "exclude"
                elif want_matched and not want_unmatched:
                    if extra_matched:
                        unmatched_filter = "include_only"
                    else:
                        placeholders = ",".join("?" * len(_MB_MATCHED_KEYS))
                        sql.append(f"AND id IN (SELECT file FROM tags WHERE key IN "
                                   f"(SELECT id FROM keys WHERE name IN ({placeholders})))")
                        args.extend(_MB_MATCHED_KEYS)
                continue
            if clause.key == "missing":
                parts = []
                art_only = True
                has_art = False
                for raw in clause.values:
                    v = _norm_key(raw)
                    if v in ("lyrics", "lyric", "unsyncedlyrics"):
                        parts.append("has_lyrics = 0")
                        art_only = False
                    elif v in ("replaygain", "rg", "loudness", "gain"):
                        parts.append("has_rg = 0")
                        art_only = False
                    elif v in ("art", "artwork", "cover", "covers"):
                        parts.append("art_hash IS NULL")
                        has_art = True
                    elif v:
                        tag_key = _FIELD_NAMES[v][0] if v in _FIELD_NAMES and _FIELD_NAMES[v][0] not in _COLLECTOR_KEYS else raw.strip().lower()
                        parts.append("id NOT IN (SELECT file FROM tags WHERE key=(SELECT id FROM keys WHERE name=?))")
                        args.append(tag_key)
                        art_only = False
                if parts:
                    sql.append("AND (" + " OR ".join(parts) + ")")
                    if has_art and art_only:
                        check_missing_art = True
                continue
            needles = [sfold(v) for v in clause.values]
            if not needles:
                continue
            sql.append("AND id IN (SELECT file FROM tags WHERE key=(SELECT id FROM keys WHERE name=?) AND ("
                       + " OR ".join(["(instr(value, ?) AND wm(value, ?))"] * len(needles)) + "))")
            args += [clause.key, *[x for n in needles for x in (n, n)]]
        sql.append("ORDER BY nkey")  # library order ("Disc 2" before "Disc 10"), sorted by SQLite
        with self._lock:
            paths = [p for (p,) in self.db.execute(" ".join(sql), args)]
        if unmatched_filter == "exclude":
            paths = [p for p in paths if p not in extra_matched]
        elif unmatched_filter == "include_only":
            all_matched = self.paths_with_any(_MB_MATCHED_KEYS) | extra_matched
            paths = [p for p in paths if p in all_matched]
        for_track, fill = self.folder_covers.batch()
        if check_missing_art:
            paths = [p for p in paths if for_track(p) is None]
        if order is not None:
            paths = order(paths)
        shown = paths[:limit]
        raw_rows: list[tuple[str, bytes]] = []
        with self._lock:
            for i in range(0, len(shown), 500):
                chunk = shown[i:i + 500]
                q = "SELECT path, track FROM files WHERE path IN (" + ",".join("?" * len(chunk)) + ")"
                raw_rows.extend(self.db.execute(q, chunk).fetchall())
        tracks = {p: fill(p, _unpack(t)) for p, t in raw_rows}
        return [tracks[p] for p in shown if p in tracks], len(paths)
