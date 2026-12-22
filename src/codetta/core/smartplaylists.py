"""Smart playlists: Navidrome's ``.nsp`` rules, worked out against the library and how you listen.

An ``.nsp`` file is JSON: a name and comment, rules in ``all`` / ``any`` groups (nested as deep as
you like), then ``sort``, ``order``, ``limit`` or ``limitPercent`` (and ``offset``). Example::

    {"name": "80s favourites", "all": [{"any": [{"is": {"loved": true}}, {"gt": {"rating": 3}}]},
                                       {"inTheRange": {"year": [1980, 1989]}}],
     "sort": "-rating,title", "limit": 50}

Codetta reads the same files Navidrome does, so a library that already has them (or a Navidrome
database with smart playlists, see core/ndimport.py) keeps them. Fields are Navidrome's names
(``FIELDS``); any other name is a tag (``composer``, ``mood``…). Dates are ``YYYY-MM-DD``; the
``inTheLast`` operators count days.

Plain functions over the music apps' catalogue (core/subsonic.py) and one person's marks
(core/listening.py), so a smart playlist is worked out for whoever is listening.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

MAX_BYTES = 256 * 1024  # a rules file bigger than this isn't one
MAX_RULES = 500
MAX_DEPTH = 20
MAX_SONGS = 100_000  # a safety stop for a rule gone wrong, never a real playlist's size (Navidrome has no cap at all)
DAY = 86400

# Navidrome's field names (lowercase) -> where the value comes from. "tag:x" reads tag x (every
# value); the rest are worked out in ``Song.value``.
TAGS = {
    "title": "title", "album": "album", "genre": "genre", "comment": "comment", "lyrics": "lyrics",
    "sorttitle": "titlesort", "sortalbum": "albumsort", "sortartist": "artistsort", "sortalbumartist": "albumartistsort",
    "discsubtitle": "discsubtitle", "catalognumber": "catalognumber", "albumcomment": "musicbrainz_albumcomment",
    "albumtype": "releasetype", "releasetype": "releasetype", "explicitstatus": "itunesadvisory",
    "mbz_album_id": "musicbrainz_albumid", "mbz_album_artist_id": "musicbrainz_albumartistid",
    "mbz_artist_id": "musicbrainz_artistid", "mbz_recording_id": "musicbrainz_trackid",
    "mbz_release_track_id": "musicbrainz_releasetrackid", "mbz_release_group_id": "musicbrainz_releasegroupid",
}
NUMBERS = {"tracknumber", "discnumber", "year", "originalyear", "releaseyear", "size", "duration", "bitrate",
           "bitdepth", "samplerate", "bpm", "channels", "rgtrackgain", "rgtrackpeak", "rgalbumgain", "rgalbumpeak",
           "playcount", "rating", "averagerating", "albumrating", "albumplaycount", "albumduration", "albumsongcount",
           "albumsize", "artistrating", "artistplaycount", "library_id"}
DATES = {"date", "originaldate", "releasedate", "dateadded", "datemodified", "dateloved", "lastplayed", "daterated",
         "albumlastplayed", "albumdateloved", "albumdaterated", "albumdateadded", "albumdatemodified",
         "artistlastplayed", "artistdateloved", "artistdaterated"}
BOOLS = {"hascoverart", "compilation", "missing", "loved", "albumloved", "artistloved"}
TEXT = {"artist", "albumartist", "filepath", "filetype", "codec", *TAGS}
FIELDS = TEXT | NUMBERS | DATES | BOOLS

OPERATORS = {o.casefold(): o for o in ("is", "isNot", "gt", "lt", "contains", "notContains", "startsWith", "endsWith",
                                       "inTheRange", "before", "after", "inTheLast", "notInTheLast", "inPlaylist",
                                       "notInPlaylist", "isMissing", "isPresent")}
_NAME = re.compile(r"^[a-z0-9_]{1,64}$")


class SmartError(ValueError):
    """A rules file Codetta can't read; the message says why, in plain words."""


@dataclass
class Rules:
    """One smart playlist, read and checked."""

    name: str
    comment: str = ""
    match: dict = field(default_factory=dict)  # {"all": [...]} or {"any": [...]}
    sort: list[tuple[str, bool]] = field(default_factory=list)  # (field, descending); "random" too
    limit: int | None = None
    percent: float | None = None
    offset: int = 0

    def dump(self) -> dict:
        out: dict = {"name": self.name}
        if self.comment:
            out["comment"] = self.comment
        out.update(self.match)
        if self.sort:
            out["sort"] = ",".join(("-" if desc else "") + f for f, desc in self.sort)
        if self.limit is not None:
            out["limit"] = self.limit
        if self.percent is not None:
            out["limitPercent"] = self.percent
        if self.offset:
            out["offset"] = self.offset
        return out

    def uses_playlists(self) -> bool:
        return '"inplaylist"' in json.dumps(self.match).casefold() or '"notinplaylist"' in json.dumps(self.match).casefold()


def _check(node, depth: int, count: list[int]) -> dict:
    """A rule or group, with operator and field names in one spelling (lowercase fields)."""
    if depth > MAX_DEPTH:
        raise SmartError("The rules are nested too deeply.")
    count[0] += 1
    if count[0] > MAX_RULES:
        raise SmartError(f"More than {MAX_RULES} rules: too many for one smart playlist.")
    if not isinstance(node, dict) or len(node) != 1:
        raise SmartError("Each rule needs exactly one operator, like {\"is\": {\"loved\": true}}.")
    (op, arg), = node.items()
    low = op.casefold() if isinstance(op, str) else ""
    if low in ("all", "any"):
        if not isinstance(arg, list):
            raise SmartError(f"\"{op}\" needs a list of rules.")
        return {low: [_check(r, depth + 1, count) for r in arg]}
    if low not in OPERATORS:
        raise SmartError(f"\"{op}\" isn't a rule Codetta knows.")
    canon = OPERATORS[low]
    if not isinstance(arg, dict) or not arg:
        raise SmartError(f"\"{op}\" needs a field and a value, like {{\"{op}\": {{\"title\": \"…\"}}}}.")
    if canon in ("inPlaylist", "notInPlaylist"):
        ref = {k.casefold(): v for k, v in arg.items()}
        if not any(isinstance(ref.get(k), (str, int)) and not isinstance(ref.get(k), bool) for k in ("id", "path", "name")):
            raise SmartError(f"\"{op}\" needs a playlist: {{\"id\": …}}, {{\"name\": \"…\"}} or {{\"path\": \"other.nsp\"}}.")
        return {canon: {k: ref[k] for k in ("id", "path", "name") if k in ref}}
    fields = {}
    for name, value in arg.items():
        f = str(name).casefold()
        if not _NAME.match(f):
            raise SmartError(f"\"{name}\" isn't a field name.")
        if canon == "inTheRange" and not (isinstance(value, list) and len(value) == 2):
            raise SmartError(f"\"inTheRange\" needs two values, like {{\"inTheRange\": {{\"{name}\": [1980, 1989]}}}}.")
        if canon in ("inTheLast", "notInTheLast") and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise SmartError(f"\"{op}\" counts days: a number, like {{\"{op}\": {{\"{name}\": 30}}}}.")
        if canon in ("before", "after") and _ts(value) is None:
            raise SmartError(f"\"{op}\" needs a date like \"2024-01-31\".")
        fields[f] = value
    return {canon: fields}


def parse(text: str | bytes | dict, fallback_name: str = "Smart playlist") -> Rules:
    """Read an .nsp file (or Navidrome's stored rules). Raises SmartError with the reason."""
    if isinstance(text, (str, bytes)):
        if len(text) > MAX_BYTES:
            raise SmartError("Too big to be a smart playlist.")
        try:
            data = json.loads(text)
        except (ValueError, UnicodeDecodeError) as exc:
            raise SmartError(f"Not valid JSON ({exc}).") from None
    else:
        data = text
    if not isinstance(data, dict):
        raise SmartError("A smart playlist is a JSON object with rules in \"all\" or \"any\".")
    keys = {k.casefold(): k for k in data if isinstance(k, str)}
    groups = [k for k in ("all", "any") if k in keys]
    if len(groups) != 1:
        raise SmartError("Put the rules in one \"all\" or \"any\" list (nest the other inside it).")
    match = _check({groups[0]: data[keys[groups[0]]]}, 0, [0])
    name = data.get(keys.get("name", ""), "")
    name = " ".join(str(name).split())[:200] if isinstance(name, (str, int, float)) and str(name).strip() else fallback_name
    comment = data.get(keys.get("comment", ""), "")
    comment = str(comment).strip()[:1000] if isinstance(comment, (str, int, float)) else ""
    sort: list[tuple[str, bool]] = []
    raw = data.get(keys.get("sort", ""), "")
    if raw and not isinstance(raw, str):
        raise SmartError("\"sort\" is a field name, or several separated by commas (\"-year,title\").")
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        desc = part.startswith("-")
        f = part.lstrip("+-").strip().casefold()
        if not _NAME.match(f):
            raise SmartError(f"\"{part}\" isn't a field to sort by.")
        sort.append((f, desc))
    order = data.get(keys.get("order", ""), "asc")
    if str(order).casefold() == "desc":
        sort = [(f, not d) for f, d in sort] or [("title", True)]
    limit = data.get(keys.get("limit", ""))
    percent = data.get(keys.get("limitpercent", ""))
    offset = data.get(keys.get("offset", ""), 0)
    for label, v in (("limit", limit), ("limitPercent", percent), ("offset", offset)):
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
            raise SmartError(f"\"{label}\" needs a number.")
    if percent is not None and not 0 < percent <= 100:
        raise SmartError("\"limitPercent\" is between 1 and 100.")
    return Rules(name, comment, match, sort, int(limit) if limit is not None else None,
                 float(percent) if percent is not None else None, int(offset or 0))


# ---- Values ---------------------------------------------------------------------------------------------

def _ts(value) -> float | None:
    """A date ("2024", "2024-05", "2024-05-17", or a time stamp in seconds) as seconds since 1970 (UTC)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = re.match(r"^\s*(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?", str(value or ""))
    if not m:
        return None
    try:
        return datetime(int(m.group(1)), int(m.group(2) or 1), int(m.group(3) or 1), tzinfo=UTC).timestamp()
    except ValueError:
        return None


def _num(value) -> float | None:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    m = re.match(r"^\s*([+-]?\d+(?:\.\d+)?)", str(value or ""))
    return float(m.group(1)) if m else None


def _first(tags: dict, key: str) -> str:
    v = tags.get(key) or []
    return v[0] if v else ""


class Library:
    """What smart playlists are worked out from: the catalogue, one person's marks and playlists."""

    def __init__(self, catalog, marks: dict, playlists: dict | None = None, now: float | None = None,
                 smart: Callable[[str, str], list[str] | None] | None = None) -> None:
        import time
        self.cat = catalog
        self.songs_marks = marks.get("s", {})
        self.album_marks = marks.get("a", {})
        self.artist_marks = marks.get("r", {})
        self.playlists = playlists or {}  # {"id:3": set(paths), "name:road trip": set(paths)}
        self.smart = smart  # (path of another .nsp, from) -> its songs
        self.now = now if now is not None else time.time()
        self._albums: dict[str, tuple[int, float, float, int]] | None = None
        self._artists: dict[str, tuple[int, float]] | None = None

    def album_stats(self, album_id: str) -> tuple[int, float, float, int]:
        """(plays, last played, first added, size) over an album's songs."""
        if self._albums is None:
            out: dict[str, list] = {}
            for s in self.cat.songs.values():
                m = self.songs_marks.get(s.path)
                a = out.setdefault(s.album_id, [0, 0.0, math.inf, 0])
                if m:
                    a[0] += m.plays or 0
                    a[1] = max(a[1], m.last_played or 0)
                a[2] = min(a[2], s.added or s.mtime or math.inf)
                a[3] += s.size or 0
            self._albums = {k: tuple(v) for k, v in out.items()}
        return self._albums.get(album_id, (0, 0.0, math.inf, 0))

    def artist_stats(self, artist_id: str) -> tuple[int, float]:
        if self._artists is None:
            out: dict[str, list] = {}
            for s in self.cat.songs.values():
                m = self.songs_marks.get(s.path)
                if m:
                    a = out.setdefault(s.artist_id, [0, 0.0])
                    a[0] += m.plays or 0
                    a[1] = max(a[1], m.last_played or 0)
            self._artists = {k: tuple(v) for k, v in out.items()}
        return self._artists.get(artist_id, (0, 0.0))


def value(song, f: str, lib: Library):  # noqa: C901, PLR0911, PLR0912 - one plain lookup per field
    """A song's value for field ``f``: a list of strings (text), a number, a time stamp (dates),
    True/False, or None (it has none)."""
    track = song.track
    tags = track.get("tags") or {}
    if f in TAGS:
        return tags.get(TAGS[f]) or None
    if f == "artist":
        return list(dict.fromkeys([*(tags.get("artist") or []), *(tags.get("artists") or [])])) or None
    if f == "albumartist":
        return list(dict.fromkeys([*(tags.get("albumartist") or []), *(tags.get("albumartists") or [])])) or None
    if f == "filepath":
        return [song.path]
    if f == "filetype":
        return [song.path.rsplit(".", 1)[-1].lower()] if "." in song.path else None
    if f == "codec":
        return [str(track.get("codec") or track.get("format") or "")] if (track.get("codec") or track.get("format")) else None
    if f in ("tracknumber", "discnumber"):
        return _num(_first(tags, f))
    if f in ("year", "releaseyear"):
        return _num(_first(tags, "date")[:4])
    if f == "originalyear":
        return _num((_first(tags, "originaldate") or _first(tags, "date"))[:4])
    if f in ("date", "releasedate"):
        return _ts(_first(tags, "date"))
    if f == "originaldate":
        return _ts(_first(tags, "originaldate") or _first(tags, "date"))
    if f == "size":
        return float(song.size or 0)
    if f == "duration":
        return float(track.get("duration") or 0) or None
    if f == "bitrate":
        return round(track["bitrate"] / 1000) if track.get("bitrate") else None
    if f == "bitdepth":
        return float(track["bits"]) if track.get("bits") else None
    if f == "samplerate":
        return float(track["sample_rate"]) if track.get("sample_rate") else None
    if f == "channels":
        return float(track["channels"]) if track.get("channels") else None
    if f == "bpm":
        return _num(_first(tags, "bpm"))
    if f.startswith("rg") and f in NUMBERS:
        return _num(_first(tags, f"replaygain_{'track' if 'track' in f else 'album'}_{'gain' if f.endswith('gain') else 'peak'}"))
    if f == "hascoverart":
        return bool(track.get("art"))
    if f == "compilation":
        return _first(tags, "compilation").strip().casefold() in ("1", "true", "yes")
    if f == "missing":
        return False
    if f == "library_id":
        return 1.0
    if f == "dateadded":
        return song.added or song.mtime or None
    if f == "datemodified":
        return song.mtime or None
    m = lib.songs_marks.get(song.path)
    if f == "loved":
        return bool(m and m.starred)
    if f == "dateloved":
        return (m.starred or None) if m else None
    if f == "lastplayed":
        return (m.last_played or None) if m else None
    if f == "playcount":
        return float(m.plays or 0) if m else 0.0
    if f in ("rating", "averagerating"):
        return float(m.rating or 0) if m else 0.0
    if f in ("daterated", "albumdaterated", "artistdaterated"):
        return None  # Codetta doesn't keep when a rating was given
    if f.startswith("album"):
        album = lib.cat.albums.get(song.album_id)
        am = lib.album_marks.get(song.album_id)
        if f == "albumloved":
            return bool(am and am.starred)
        if f == "albumdateloved":
            return (am.starred or None) if am else None
        if f == "albumrating":
            return float(am.rating or 0) if am else 0.0
        plays, last, added, size = lib.album_stats(song.album_id)
        if f == "albumplaycount":
            return float(plays)
        if f == "albumlastplayed":
            return last or None
        if f == "albumdateadded":
            return added if added != math.inf else None
        if f == "albumsize":
            return float(size)
        if album is None:
            return None
        if f == "albumdatemodified":
            return album.updated or None
        if f == "albumduration":
            return float(album.duration or 0)
        if f == "albumsongcount":
            return float(len(album.songs))
    if f.startswith("artist"):
        rm = lib.artist_marks.get(song.artist_id)
        if f == "artistloved":
            return bool(rm and rm.starred)
        if f == "artistdateloved":
            return (rm.starred or None) if rm else None
        if f == "artistrating":
            return float(rm.rating or 0) if rm else 0.0
        plays, last = lib.artist_stats(song.artist_id)
        if f == "artistplaycount":
            return float(plays)
        if f == "artistlastplayed":
            return last or None
    return tags.get(f) or None  # any other name: a tag (composer, mood, label…)


# ---- Matching -------------------------------------------------------------------------------------------

def _texts(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).casefold() for x in v]
    if isinstance(v, bool):
        return ["true" if v else "false"]
    if isinstance(v, float) and v.is_integer():
        return [str(int(v))]
    return [str(v).casefold()]


def _compare(f: str, have, want):
    """(have, want) as two comparable numbers, or None."""
    if f in DATES:
        w = _ts(want)
        return (have, w) if have is not None and w is not None else None
    h = _num(have[0]) if isinstance(have, list) and have else (None if isinstance(have, list) else _num(have))
    w = _num(want)
    return (h, w) if h is not None and w is not None else None


def _rule(op: str, f: str, want, song, lib: Library) -> bool:  # noqa: C901, PLR0911, PLR0912
    have = value(song, f, lib)
    if op in ("isMissing", "isPresent"):
        missing = have is None or have == [] or (isinstance(have, list) and not any(str(x).strip() for x in have))
        if isinstance(have, bool):
            missing = False
        hit = missing if op == "isMissing" else not missing
        return hit if want is not False else not hit
    if op in ("is", "isNot"):
        if isinstance(want, bool) or isinstance(have, bool):
            eq = bool(have) == (want if isinstance(want, bool) else str(want).casefold() in ("true", "1"))
        elif f in DATES:
            pair = _compare(f, have, want)
            eq = pair is not None and abs(pair[0] - pair[1]) < DAY and \
                datetime.fromtimestamp(pair[0], UTC).date() == datetime.fromtimestamp(pair[1], UTC).date()
        elif isinstance(have, float) or f in NUMBERS:
            pair = _compare(f, have, want)
            eq = pair is not None and pair[0] == pair[1]
        else:
            eq = str(want).casefold() in _texts(have)
        return eq if op == "is" else not eq
    if op in ("contains", "notContains", "startsWith", "endsWith"):
        w = str(want).casefold()
        texts = _texts(have)
        if op == "startsWith":
            return any(t.startswith(w) for t in texts)
        if op == "endsWith":
            return any(t.endswith(w) for t in texts)
        hit = any(w in t for t in texts)
        return hit if op == "contains" else not hit
    if op in ("gt", "lt", "before", "after"):
        pair = _compare(f, have, want)
        if pair is None:
            return False
        return pair[0] > pair[1] if op in ("gt", "after") else pair[0] < pair[1]
    if op == "inTheRange":
        lo, hi = _compare(f, have, want[0]), _compare(f, have, want[1])
        if lo is None or hi is None:
            return False
        if f in DATES:  # the whole last day counts
            return lo[1] <= lo[0] < hi[1] + DAY
        return min(lo[1], hi[1]) <= lo[0] <= max(lo[1], hi[1])
    if op in ("inTheLast", "notInTheLast"):
        at = have if isinstance(have, (int, float)) and not isinstance(have, bool) else None
        recent = at is not None and at >= lib.now - float(want) * DAY
        return recent if op == "inTheLast" else not recent
    return False


def _playlist(ref: dict, lib: Library, here: str) -> set[str]:
    if "id" in ref:
        return lib.playlists.get(f"id:{ref['id']}", set())
    if "name" in ref:
        return lib.playlists.get(f"name:{str(ref['name']).casefold()}", set())
    if lib.smart:
        return set(lib.smart(str(ref["path"]), here) or [])
    return set()


def matches(node: dict, song, lib: Library, here: str = "") -> bool:
    (op, arg), = node.items()
    if op == "all":
        return all(matches(r, song, lib, here) for r in arg)
    if op == "any":
        return any(matches(r, song, lib, here) for r in arg)
    if op in ("inPlaylist", "notInPlaylist"):
        cache = lib.__dict__.setdefault("_refs", {})
        key = (json.dumps(arg, sort_keys=True), here)
        if key not in cache:
            cache[key] = _playlist(arg, lib, here)
        inside = song.path in cache[key]
        return inside if op == "inPlaylist" else not inside
    return all(_rule(op, f, want, song, lib) for f, want in arg.items())


def _sort_key(f: str, song, lib: Library):
    v = value(song, f, lib)
    if isinstance(v, list):
        v = v[0].casefold() if v else None
    elif isinstance(v, str):
        v = v.casefold()
    return v


def songs(rules: Rules, lib: Library, here: str = "", seed: str = "") -> list[str]:
    """The paths in this smart playlist, in its order. ``here``: the .nsp file's own path (for
    ``inPlaylist`` paths relative to it). ``seed``: random order stays put while it's the same."""
    found = [s for s in lib.cat.songs.values() if matches(rules.match, s, lib, here)]
    order = rules.sort or [("album", False), ("discnumber", False), ("tracknumber", False)]
    if any(f == "random" for f, _d in order):
        random.Random(f"{seed}:{rules.name}").shuffle(found)
    else:
        found.sort(key=lambda s: s.path)
    for f, desc in reversed(order):  # stable sorts, last key first: each key breaks the next one's ties
        if f == "random":
            continue
        keyed = [(_sort_key(f, s, lib), s) for s in found]
        present = sorted((p for p in keyed if p[0] is not None), key=lambda p: p[0], reverse=desc)
        found = [s for _k, s in present] + [s for k, s in keyed if k is None]  # songs without one go last
    found = found[rules.offset:]
    n = len(found)
    if rules.percent is not None and n:
        n = max(1, math.floor(n * rules.percent / 100))
    if rules.limit is not None:
        n = min(n, rules.limit)
    return [s.path for s in found[:min(n, MAX_SONGS)]]


def smart_id(source: str) -> str:
    """A smart playlist's ID (as a mix): stable while its file (or import) stays where it is."""
    return "smart-" + hashlib.sha1(source.encode()).hexdigest()[:10]
