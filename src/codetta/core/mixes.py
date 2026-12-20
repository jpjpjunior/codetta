"""Mixes: playlists that build themselves from how you listen (Your music, and every music app).

Plain functions over plain data, so each mix can be tested on its own: the songs in the library
(``SongInfo``), what someone played (marks: all-time counts, favourites, last play; the play history
from ``Listening.play_history``) and the time. The web layer caches the result for the day.

Rules every mix follows:
- **Names never change.** A music app keeps a pinned playlist by its name and ID, so "Genre Mix 1"
  stays "Genre Mix 1"; the genre it's about this week goes in the description (and on its card).
- **Contents are stable until the mix says it's updated.** Randomness is seeded by the day, week or
  month, never the clock, so the same inputs give the same mix and playing a song doesn't reshuffle
  anything mid-afternoon. Every description ends by saying when it's updated (``UPDATED``).
- **Honest descriptions.** A mix that doesn't know enough yet says so ("Still learning…").
- **No album takes over:** at most ``PER_ALBUM`` songs from one album in a mixed playlist.
- **Your clock.** Times of day, days, weeks and months are the listener's own, daylight saving and
  all: a time zone name from their browser (``zone``), or a fixed offset from older pages.
- **One genre, however it's spelled** ("Hip-Hop", "Hip Hop"): see ``core/genres.py``.

Custom mixes (``Recipe``, up to ``CUSTOM_SLOTS`` each) are the same machinery with the listener's own
choices: which years, genres, artists and tempo, how much to favour what they love, and how long.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from codetta.core.genres import genre_key

DAY = 86400
SIZE = 50
SIZES = (25, 50, 100, 200)  # what a mix's length can be, in songs (Settings → Listening → Mixes)
HOURS = (1, 2, 3, 5)  # or in hours
MAX_SONGS = 500  # "as many as fit" still stops here: music apps and phones slow down past it
PER_ALBUM = 3
PER_ARTIST = 4  # in a custom mix that isn't about chosen artists
LEARNING_PLAYS = 150  # plays in the history before the time-of-day mixes use it
QUIET_PLAYS = 8  # plays at one time of day before its mix is about that time of day
HALF_LIFE = 14 * DAY  # a play counts half as much every two weeks: the time-of-day mixes follow what you play lately
SLOTS = {"genre": 3, "artist": 3}
ENOUGH = {"genre": 8, "artist": 5}  # songs a subject needs (after the per-album limit) to make a mix
ALBUM_LIMIT = {"genre": PER_ALBUM, "artist": 6}
POOL = {"genre": 9, "artist": 15}  # the deeper pool each kind rotates through, a slot-full a week
TIMES = (("morning", "Morning Mix", 5, 12), ("afternoon", "Afternoon Mix", 12, 17), ("evening", "Evening Mix", 17, 22), ("night", "Night Mix", 22, 5))
CUSTOM_SLOTS = 3
TOP_ENOUGH = 10  # songs played in a week, month or year before its mix is made

# Whole sentences, so the page can translate them (Settings → Language). A mix's description is its
# note, then when it's updated.
UPDATED = {"daily": "Updated daily.", "weekly": "Updated weekly, on Mondays.", "monthly": "Updated monthly, on the 1st.",
           "library": "Updated as new music arrives."}
LEARNING = "Still learning when you listen to what, so for now this is built from your most played music. It gets more personal over the next few weeks."
KNOWN = {"morning": "Built from what you actually play in the morning.",
         "afternoon": "Built from what you actually play in the afternoon.",
         "evening": "Built from what you actually play in the evening.",
         "night": "Built from what you actually play at night."}
QUIET = {"morning": "You don't play much in the morning yet, so for now this is mostly your most played music.",
         "afternoon": "You don't play much in the afternoon yet, so for now this is mostly your most played music.",
         "evening": "You don't play much in the evening yet, so for now this is mostly your most played music.",
         "night": "You don't play much at night yet, so for now this is mostly your most played music."}
FEW = "You don't play much at this time of day yet, so it adds more by the artists you do play then."
ABOUT = {"genre": "Your favourites in this genre, and some you haven't played.",
         "artist": "Their songs you play most, and the deeper cuts."}
NOTES = {
    "onrepeat": "What you've played again and again in the last 30 days.",
    "onrepeat-learning": "Still learning what you play on repeat, so for now this is your most played music of the last 30 days. It gets sharper over the next week.",
    "rediscover": "Songs you loved and haven't played in over three months, the longest forgotten first.",
    "essentials": "Your most played songs of all time.",
    "new": "The newest music in your library, newest first.",
    "gems": "Songs you played once or twice, then left alone for months.",
    "daily": "A bit of everything: your favourites and most played, with some you haven't played yet.",
    "weekly": "Your most played songs last week.",
    "monthly": "Your most played songs last month.",
    "yearly": "Your most played songs this year so far.",
    "yearly-last": "Your most played songs last year.",
}
# What someone can switch off (Settings → Listening → Mixes), in the order it's listed: each
# time-of-day mix on its own, then each kind of mix. ("time" switched all four off before 0.19.0.)
FAMILIES = ("morning", "afternoon", "evening", "night", "onrepeat", "rediscover", "essentials", "new", "gems", "genre", "artist",
            "daily", "weekly", "monthly", "yearly", "custom")
FIRST_FAMILIES = FAMILIES[:11]  # the ones there were before Daily and the rest: settings saved then knew only these
DEFAULT_OFF = ("daily", "weekly", "monthly", "yearly")  # made only for those who switch them on
TIME_KEYS = ("morning", "afternoon", "evening", "night")
FAVOUR = ("standard", "only", "none")  # a custom mix: lean towards favourites, only favourites, or none of them
FRESH = ("day", "week", "month")


@dataclass
class SongInfo:
    path: str
    artist: str  # the album artist, as it reads
    artist_key: str  # the same artist whatever the spelling (the music-app artist ID)
    album_key: str
    genres: list[str] = field(default_factory=list)
    year: int | None = None
    added: float = 0.0
    secs: float = 0.0  # how long it plays
    bpm: float = 0.0  # its tempo, when it's tagged
    artist_keys: tuple[str, ...] = ()  # everyone it's by (song and album artists' IDs); artist_key alone when empty


@dataclass
class Mark:
    plays: int = 0
    starred: float | None = None
    last_played: float | None = None


@dataclass
class Mix:
    id: str  # stable: "morning", "genre-1", "custom-2"…
    family: str
    name: str  # stable too (a custom mix's is the listener's)
    description: str  # note, subject and when it's updated, for music apps
    paths: list[str]
    subject: str = ""  # what it's about this week ("Hip hop", "Radiohead"), shown big on its card
    note: str = ""  # the description without the subject or update (the page shows them apart, and translates this)
    updated: str = ""  # a key of UPDATED


@dataclass
class Length:
    """How long a mix is: a number of songs, or about this many minutes (then up to ``MAX_SONGS``)."""
    songs: int = SIZE
    minutes: int = 0

    @classmethod
    def read(cls, d: dict | None) -> Length:
        d = d or {}
        minutes = int(d.get("minutes") or 0)
        if minutes:
            return cls(MAX_SONGS, max(10, min(minutes, 24 * 60)))
        songs = d.get("songs")
        return cls(MAX_SONGS if songs == "all" else max(5, min(int(songs or SIZE), MAX_SONGS)))

    def scaled(self, base: int) -> int:
        """A mix that's usually ``base`` songs long out of ``SIZE``: the same share of this length."""
        return self.songs if self.minutes else max(5, round(self.songs * base / SIZE))


@dataclass
class Recipe:
    """A custom mix: what goes in (every choice must match; within one, any of its values) and how it's ranked."""
    slot: int
    name: str = ""
    decades: list[int] = field(default_factory=list)
    years: tuple[int, int] | None = None  # from, to (either may be 0: open)
    genres: list[str] = field(default_factory=list)  # as chosen; matched by genre_key
    artists: list[str] = field(default_factory=list)  # artist IDs
    artist_names: list[str] = field(default_factory=list)
    libraries: list[str] = field(default_factory=list)  # mounted library names to include (empty = all)
    exclude_libraries: list[str] = field(default_factory=list)  # mounted library names to exclude
    bpm: tuple[int, int] | None = None
    favour: str = "standard"
    fresh: str = "week"
    length: Length = field(default_factory=Length)
    on: bool = True  # switched off in Settings: kept, but not made

    @property
    def title(self) -> str:
        return self.name.strip() or f"Custom Mix {self.slot}"

    @classmethod
    def read(cls, d: dict) -> Recipe:
        years = d.get("years")
        bpm = d.get("bpm")
        libs = list(dict.fromkeys(str(x).strip()[:200] for x in d.get("libraries") or [] if str(x).strip()))[:50]
        exc = list(dict.fromkeys(str(x).strip()[:200] for x in d.get("exclude_libraries") or [] if str(x).strip()))[:50]
        return cls(slot=int(d.get("slot") or 1), name=str(d.get("name") or "")[:60],
                   decades=sorted({int(x) for x in d.get("decades") or [] if 1000 <= int(x) <= 2900})[:30],
                   years=(int(years[0] or 0), int(years[1] or 0)) if years and any(years) else None,
                   genres=[str(g)[:200] for g in d.get("genres") or []][:50],
                   artists=[str(a)[:80] for a in d.get("artists") or []][:50],
                   artist_names=[str(a)[:300] for a in d.get("artist_names") or []][:50],
                   libraries=libs,
                   exclude_libraries=exc,
                   bpm=(int(bpm[0] or 0), int(bpm[1] or 999)) if bpm else None,
                   favour=d.get("favour") if d.get("favour") in FAVOUR else "standard",
                   fresh=d.get("fresh") if d.get("fresh") in FRESH else "week",
                   length=Length.read(d.get("length")), on=d.get("on", True) is not False)

    def dump(self) -> dict:
        ln = {"minutes": self.length.minutes} if self.length.minutes else {"songs": "all" if self.length.songs >= MAX_SONGS else self.length.songs}
        return {"slot": self.slot, "name": self.name, "decades": self.decades, "years": list(self.years) if self.years else None,
                "genres": self.genres, "artists": self.artists, "artist_names": self.artist_names,
                "libraries": self.libraries, "exclude_libraries": self.exclude_libraries,
                "bpm": list(self.bpm) if self.bpm else None, "favour": self.favour, "fresh": self.fresh, "length": ln, "on": self.on}


# ---- Time ----------------------------------------------------------------------------------------------

def zone(tz: int | str | tzinfo | None) -> tzinfo:
    """The listener's clock: a time zone ("Europe/London", daylight saving and all), or a fixed offset
    in minutes (what pages sent before), or UTC."""
    if isinstance(tz, tzinfo):
        return tz
    if isinstance(tz, str):
        try:
            return ZoneInfo(tz) if tz else UTC
        except (ZoneInfoNotFoundError, ValueError):
            return UTC
    return timezone(timedelta(minutes=int(tz or 0))) if tz else UTC


def _local(ts: float, tz) -> datetime:
    return datetime.fromtimestamp(ts, zone(tz))


def week_key(now: float, offset_minutes=0) -> int:
    """A number that goes up by one every Monday (local time)."""
    iso = _local(now, offset_minutes).isocalendar()
    return iso.year * 53 + iso.week


def day_key(now: float, offset_minutes=0) -> str:
    return _local(now, offset_minutes).date().isoformat()


def month_key(now: float, tz=0) -> str:
    return _local(now, tz).strftime("%Y-%m")


def _start(d: date, tz) -> float:
    return datetime(d.year, d.month, d.day, tzinfo=zone(tz)).timestamp()


def history_since(now: float, tz=0) -> float:
    """How far back the mixes look: six months, or to the start of last year for the Yearly Mix in January."""
    today = _local(now, tz).date()
    return min(now - 180 * DAY, _start(date(today.year - (1 if today.month == 1 else 0), 1, 1), tz))


# ---- Helpers ----------------------------------------------------------------------------------------

def _spread(paths: Iterable[str], album_of: dict[str, str], limit: int = SIZE, per_album: int = PER_ALBUM) -> list[str]:
    out, per = [], Counter()
    for p in paths:
        a = album_of.get(p, p)
        if per[a] >= per_album:
            continue
        per[a] += 1
        out.append(p)
        if len(out) >= limit:
            break
    return out


def _fit(paths: list[str], length: Length, secs_of: dict[str, float]) -> list[str]:
    """``paths`` cut to the mix's length: a number of songs, or the songs that come closest to the time."""
    if not length.minutes:
        return paths[:length.songs]
    want, out, total = length.minutes * 60, [], 0.0
    for p in paths:
        s = secs_of.get(p) or 210  # a song of unknown length: about three and a half minutes
        if total + s > want + 90 and total >= want - 240:
            break
        out.append(p)
        total += s
        if total >= want or len(out) >= MAX_SONGS:
            break
    return out


def _no_neighbours(paths: list[str], artist_of: dict[str, str]) -> list[str]:
    """The same order, but two songs by one artist aren't back to back where it can be helped."""
    out = list(paths)
    for i in range(1, len(out)):
        if artist_of.get(out[i]) == artist_of.get(out[i - 1]):
            j = next((k for k in range(i + 1, len(out)) if artist_of.get(out[k]) != artist_of.get(out[i - 1])), 0)
            if j:
                out[i], out[j] = out[j], out[i]
    return out


def _describe(note: str, updated: str, subject: str = "") -> str:
    return " ".join(x for x in (f"{subject}: {note}" if subject else note, UPDATED.get(updated, "")) if x)


def _mix(mix_id: str, family: str, name: str, note: str, updated: str, paths: list[str], subject: str = "") -> Mix:
    return Mix(mix_id, family, name, _describe(note, updated, subject), paths, subject=subject, note=note, updated=updated)


# ---- The mixes ---------------------------------------------------------------------------------------

def build(songs: list[SongInfo], marks: dict[str, Mark], history: list[tuple[str, float]], now: float,
          offset_minutes=0, off: Iterable[str] = (), length: Length | None = None,
          recipes: Iterable[Recipe] = ()) -> list[Mix]:
    """Every mix with something in it, in the order they're shown. ``history``: (path, when) plays,
    oldest first (``history_since`` is far enough back). ``offset_minutes``: the listener's clock (see
    ``zone``). ``off``: families switched off. ``length``: how long Codetta's own mixes are.
    ``recipes``: their custom mixes."""
    off = set(off)
    if "time" in off:
        off |= set(TIME_KEYS)
    tz = zone(offset_minutes)
    length = length or Length()
    by_path = {s.path: s for s in songs}
    album_of = {s.path: s.album_key for s in songs}
    secs_of = {s.path: s.secs for s in songs}
    marks = {p: m for p, m in marks.items() if p in by_path}
    history = [(p, at) for p, at in history if p in by_path]
    day, week = day_key(now, tz), week_key(now, tz)
    rng = lambda key: random.Random(f"{key}:{day}")  # noqa: E731 - daily, the same all day
    weekly = lambda key: random.Random(f"{key}:{week}")  # noqa: E731
    most_played = sorted((p for p, m in marks.items() if m.plays > 0), key=lambda p: (-marks[p].plays, p))
    size = length.songs
    out: list[Mix] = []

    if not off.issuperset(TIME_KEYS):
        out += [m for m in _time_of_day(history, most_played, album_of, by_path, tz, rng, now, length.scaled(40)) if m.id not in off]

    if "onrepeat" not in off:
        recent = Counter(p for p, at in history if at >= now - 30 * DAY)
        repeat = [p for p, n in sorted(recent.items(), key=lambda kv: (-kv[1], kv[0])) if n >= 2]
        if history and history[0][1] <= now - 7 * DAY and repeat:
            out.append(_mix("onrepeat", "onrepeat", "On Repeat", NOTES["onrepeat"], "daily", repeat[:size]))
        else:  # not a week of history yet: what you've been playing lately, by all-time plays
            lately = [p for p in most_played if (marks[p].last_played or 0) >= now - 30 * DAY]
            if lately:
                out.append(_mix("onrepeat", "onrepeat", "On Repeat", NOTES["onrepeat-learning"], "daily", lately[:size]))

    if "rediscover" not in off:
        # Discovery (it was called Rediscover, and keeps that id so app playlists and settings carry on).
        # Loved (a favourite, or played 3+ times) and left alone for three months. A favourite that was
        # never played counts from when it was starred: one starred this morning isn't forgotten.
        since = lambda m: m.last_played or m.starred or 0  # noqa: E731
        loved = [p for p, m in marks.items() if (m.starred or m.plays >= 3) and 0 < since(m) < now - 90 * DAY]
        loved.sort(key=lambda p: (since(marks[p]), p))  # left alone longest first
        if loved:
            out.append(_mix("rediscover", "rediscover", "Discovery", NOTES["rediscover"], "daily", _spread(loved, album_of, size)))

    if "essentials" not in off and most_played:
        out.append(_mix("essentials", "essentials", "Essentials", NOTES["essentials"], "daily", most_played[:size]))

    if "new" not in off:
        out += new_mix(songs, length)

    if "gems" not in off:
        gems = [p for p, m in marks.items() if 1 <= m.plays <= 2 and (m.last_played or 0) < now - 60 * DAY]
        if gems:
            gems.sort()
            weekly("gems").shuffle(gems)
            out.append(_mix("gems", "gems", "Forgotten Gems", NOTES["gems"], "weekly", _spread(gems, album_of, length.scaled(40))))

    plays_of = {p: m.plays for p, m in marks.items()}
    starred = {p for p, m in marks.items() if m.starred}

    if "daily" not in off:
        r = rng("daily")
        ranked = sorted(by_path, key=lambda p: -(math.log1p(plays_of.get(p, 0)) * 2 + (2.5 if p in starred else 0) + r.random() * 6))
        picked = _spread(ranked, album_of, size, 2)
        if len(picked) >= 10:
            out.append(_mix("daily", "daily", "Daily Mix", NOTES["daily"], "daily", _no_neighbours(picked, {s.path: s.artist_key for s in songs})))
    out += _tops(history, by_path, album_of, now, tz, off, size)

    def strength(key_of) -> list[str]:
        """Subjects (genres, artists) strongest first: by plays, then by how much music you have."""
        played, have = Counter(), Counter()
        for s in songs:
            for k in key_of(s):
                played[k] += plays_of.get(s.path, 0)
                have[k] += 1
        return sorted(have, key=lambda k: (-played[k], -have[k], str(k)))

    def rotating(kind: str, ranked: list, members_of) -> list:
        """This week's subjects: the window moves through the pool every Monday. Only subjects with enough
        music for a real mix are in the pool (a genre with one album would make a 3-song "mix")."""
        pool, slots = [], SLOTS[kind]
        for k in ranked:  # strongest first, until the pool is full: never every subject in a big library
            if len(_spread(members_of(k), album_of, ENOUGH[kind], ALBUM_LIMIT[kind])) >= ENOUGH[kind]:
                pool.append(k)
                if len(pool) == POOL[kind]:
                    break
        if len(pool) <= slots:
            return pool
        windows = -(-len(pool) // slots)
        start = (week % windows) * slots
        picked = pool[start:start + slots]
        return picked + [k for k in pool if k not in picked][:slots - len(picked)]

    def subject_mix(kind: str, i: int, label: str, members: list[str]) -> Mix | None:
        if len(members) < ENOUGH[kind]:
            return None
        r = weekly(f"{kind}-{i}")
        ranked = sorted(members, key=lambda p: -(plays_of.get(p, 0) + (5 if p in starred else 0) + r.random() * 4))
        picked = _spread(ranked, album_of, size, ALBUM_LIMIT[kind])
        r.shuffle(picked)
        name = {"genre": "Genre Mix", "artist": "Artist Mix"}[kind]
        return _mix(f"{kind}-{i}", kind, f"{name} {i}", ABOUT[kind], "weekly", picked, subject=label)

    if "genre" not in off:
        # One genre however it's spelled ("Hip-Hop", "Hip Hop"), named the way most of its songs spell it.
        spelled: dict[str, Counter] = {}
        by_genre: dict[str, list[str]] = {}
        for s in songs:
            for g in dict.fromkeys(s.genres):
                if (k := genre_key(g)):
                    spelled.setdefault(k, Counter())[g] += 1
                    if not by_genre.setdefault(k, []) or by_genre[k][-1] != s.path:
                        by_genre[k].append(s.path)
        ranked = strength(lambda s: {k for g in s.genres if (k := genre_key(g))})
        genre_members = lambda g: by_genre.get(g, [])  # noqa: E731
        for i, g in enumerate(rotating("genre", ranked, genre_members), 1):
            if (m := subject_mix("genre", i, spelled[g].most_common(1)[0][0], genre_members(g))):
                out.append(m)

    if "artist" not in off:
        ranked = strength(lambda s: {s.artist_key} if s.artist_key else set())
        names = {s.artist_key: s.artist for s in songs}
        by_artist: dict[str, list[str]] = {}
        for s in songs:
            by_artist.setdefault(s.artist_key, []).append(s.path)
        artist_members = lambda a: by_artist.get(a, [])  # noqa: E731
        for i, a in enumerate(rotating("artist", ranked, artist_members), 1):
            if (m := subject_mix("artist", i, names[a], artist_members(a))):
                out.append(m)

    if "custom" not in off:
        for recipe in recipes:
            if not recipe.on:
                continue
            made = custom_mix(recipe, songs, marks, now, tz)
            if made.paths:
                out.append(made)
        out.sort(key=lambda m: (m.family != "custom", m.id if m.family == "custom" else ""))  # their own first

    if length.minutes:  # by time: each mix as close to it as its songs come
        for m in out:
            if m.family != "custom":
                m.paths = _fit(m.paths, length, secs_of)
    return out


def new_mix(songs: list[SongInfo], length: Length | None = None) -> list[Mix]:
    """New in Your Library: the newest arrivals, whole albums in their own order (no play data needed,
    so it's worked out again whenever the library changes, not once a day)."""
    length = length or Length()
    newest = sorted(songs, key=lambda s: (-s.added, s.path))[:length.songs]
    if not newest:
        return []
    paths = _fit([s.path for s in newest], length, {s.path: s.secs for s in newest})
    return [_mix("new", "new", "New in Your Library", NOTES["new"], "library", paths)]


def _tops(history, by_path, album_of, now, tz, off, size) -> list[Mix]:
    """The Weekly, Monthly and Yearly Mixes: what you played most last week, last month and this year
    (last year's, until this one has enough)."""
    today = _local(now, tz).date()
    monday = today - timedelta(days=today.weekday())
    first = today.replace(day=1)
    last_month = (first - timedelta(days=1)).replace(day=1)
    spans = {"weekly": (_start(monday - timedelta(days=7), tz), _start(monday, tz), "weekly", NOTES["weekly"], ""),
             "monthly": (_start(last_month, tz), _start(first, tz), "monthly", NOTES["monthly"], "")}
    year_start = _start(date(today.year, 1, 1), tz)
    this_year = [p for p, at in history if year_start <= at < _start(monday, tz)]
    if len(set(this_year)) >= TOP_ENOUGH:
        spans["yearly"] = (year_start, _start(monday, tz), "weekly", NOTES["yearly"], str(today.year))
    else:
        spans["yearly"] = (_start(date(today.year - 1, 1, 1), tz), year_start, "weekly", NOTES["yearly-last"], str(today.year - 1))
    out = []
    for key in ("weekly", "monthly", "yearly"):
        if key in off:
            continue
        lo, hi, updated, note, subject = spans[key]
        counts = Counter(p for p, at in history if lo <= at < hi)
        if len(counts) < TOP_ENOUGH:
            continue
        ranked = sorted(counts, key=lambda p: (-counts[p], p))
        name = {"weekly": "Weekly Mix", "monthly": "Monthly Mix", "yearly": "Yearly Mix"}[key]
        out.append(_mix(key, key, name, note, updated, _spread(ranked, album_of, size), subject=subject))
    return out


def _time_of_day(history, most_played, album_of, by_path, tz, rng, now, size=40) -> list[Mix]:
    """What you play at each time of day, lately: every play counts, a recent one much more than an
    old one (``HALF_LIFE``). So a long history, such as one brought in from ListenBrainz, fills the
    quiet hours without drowning out the last few weeks. A time of day you rarely listen at says so,
    and leans on your most played music instead of disappearing (a music app may have it pinned)."""
    def bucket(ts: float) -> str:
        h = _local(ts, tz).hour
        for key, _name, start, end in TIMES:
            if (start <= h < end) if start < end else (h >= start or h < end):
                return key
        return "night"

    out = []
    learning = len(history) < LEARNING_PLAYS
    counts: dict[str, Counter] = {k: Counter() for k, *_ in TIMES}
    plays: Counter = Counter()
    if not learning:
        for p, at in history:
            b = bucket(at)
            counts[b][p] += 0.5 ** (max(0.0, now - at) / HALF_LIFE)
            plays[b] += 1
    pool = list(most_played[:200])
    rng("time").shuffle(pool)  # each part of the day takes its own slice of your most played (while learning)
    for i, (key, name, _start_h, _end_h) in enumerate(TIMES):
        if learning or plays[key] < QUIET_PLAYS:
            paths = _spread(pool[i::4], album_of, size)
            desc = LEARNING if learning else QUIET[key]
        else:
            r = rng(key)
            ranked = sorted(counts[key], key=lambda p: -(counts[key][p] + r.random() * 0.25))  # a little daily variety
            paths = _spread(ranked, album_of, size)
            desc = KNOWN[key]
            if len(paths) < min(20, size):  # a quiet part of the day: more by the artists you play then
                artists = {by_path[p].artist_key for p in paths}
                more = [p for p in most_played if p not in paths and by_path[p].artist_key in artists]
                paths = _spread(paths + more, album_of, max(size * 3 // 4, len(paths)))
                desc = f"{KNOWN[key]} {FEW}"
        if paths:
            out.append(Mix(key, "time", name, _describe(desc, "daily"), paths, note=desc, updated="daily"))
    return out


# ---- Custom mixes ----------------------------------------------------------------------------------

def _song_library(path: str) -> str:
    return path.split("/", 1)[0] if "/" in path else ""


def matches(recipe: Recipe, songs: list[SongInfo]) -> list[SongInfo]:
    """The songs a custom mix can pick from: every choice made must match (any of its values)."""
    genres = {k for g in recipe.genres if (k := genre_key(g))}
    artists = set(recipe.artists)
    decades = set(recipe.decades)
    inc_libs = {x.casefold() for x in recipe.libraries if x.strip()}
    exc_libs = {x.casefold() for x in recipe.exclude_libraries if x.strip()}
    out = []
    for s in songs:
        if inc_libs or exc_libs:
            lib = _song_library(s.path).casefold()
            if inc_libs and lib not in inc_libs:
                continue
            if exc_libs and lib in exc_libs:
                continue
        if recipe.years:
            lo, hi = recipe.years
            if not s.year or (lo and s.year < lo) or (hi and s.year > hi):
                continue
        elif decades and not (s.year and s.year // 10 * 10 in decades):
            continue
        if genres and not any(genre_key(g) in genres for g in s.genres):
            continue
        if artists and not artists.intersection(s.artist_keys or (s.artist_key,)):
            continue
        if recipe.bpm and not (s.bpm and recipe.bpm[0] <= s.bpm <= recipe.bpm[1]):
            continue
        out.append(s)
    return out


def seed_period(fresh: str, now: float, tz) -> str:
    return {"day": day_key, "week": lambda n, z: str(week_key(n, z)), "month": month_key}[fresh](now, tz)


def custom_mix(recipe: Recipe, songs: list[SongInfo], marks: dict[str, Mark], now: float, tz=0) -> Mix:
    """A listener's own mix: the songs that match, ranked as they chose (``favour``), spread over albums
    and artists, cut to its length. New songs come in when it's updated (daily, weekly or monthly)."""
    pool = matches(recipe, songs)
    starred = {p for p, m in marks.items() if m.starred}
    plays = {p: m.plays for p, m in marks.items()}
    if recipe.favour == "only":
        pool = [s for s in pool if s.path in starred]
    elif recipe.favour == "none":
        pool = [s for s in pool if s.path not in starred]
    r = random.Random(f"custom-{recipe.slot}:{recipe.title}:{seed_period(recipe.fresh, now, tz)}")

    def score(s: SongInfo) -> float:
        n = math.log1p(plays.get(s.path, 0))
        if recipe.favour == "only":
            return n + r.random() * 3
        if recipe.favour == "none":  # discovery: the least played first, with plenty of chance
            return -n * 1.5 + r.random() * 5
        return n * 1.5 + (3 if s.path in starred else 0) + r.random() * 6  # standard: leans towards what you love

    ranked = sorted(pool, key=lambda s: (-score(s), s.path))
    album_of = {s.path: s.album_key for s in pool}
    by_artist = {s.path: s.artist_key for s in pool}
    per_album, per_artist = (6, MAX_SONGS) if recipe.artists else (PER_ALBUM, PER_ARTIST)
    if recipe.favour == "only":  # favourites are few: let more of an album in
        per_album = max(per_album, 6)
    picked, artists = [], Counter()
    for p in _spread((s.path for s in ranked), album_of, MAX_SONGS, per_album):
        if artists[by_artist[p]] >= per_artist:
            continue
        artists[by_artist[p]] += 1
        picked.append(p)
    picked = _fit(picked, recipe.length, {s.path: s.secs for s in pool})
    updated = {"day": "daily", "week": "weekly", "month": "monthly"}[recipe.fresh]
    note = describe_recipe(recipe)
    return Mix(f"custom-{recipe.slot}", "custom", recipe.title, _describe(note, updated), _no_neighbours(picked, by_artist),
               note=note, updated=updated)


def describe_recipe(recipe: Recipe) -> str:
    """What a custom mix is made of, in a line ("1990s, 2000s · Hip-Hop, R&B · Your favourites only")."""
    parts = []
    if recipe.libraries:
        parts.append(", ".join(recipe.libraries[:3]) + (f" +{len(recipe.libraries) - 3}" if len(recipe.libraries) > 3 else ""))
    if recipe.exclude_libraries:
        parts.append("Without " + ", ".join(recipe.exclude_libraries[:2])
                     + (f" +{len(recipe.exclude_libraries) - 2}" if len(recipe.exclude_libraries) > 2 else ""))
    if recipe.years:
        lo, hi = recipe.years
        parts.append(f"{lo or '…'}–{hi or '…'}")
    elif recipe.decades:
        parts.append(", ".join(f"{d}s" for d in recipe.decades))
    if recipe.genres:
        parts.append(", ".join(recipe.genres[:3]) + (f" +{len(recipe.genres) - 3}" if len(recipe.genres) > 3 else ""))
    if recipe.artist_names:
        parts.append(", ".join(recipe.artist_names[:2]) + (f" +{len(recipe.artist_names) - 2}" if len(recipe.artist_names) > 2 else ""))
    if recipe.bpm:
        parts.append(f"{recipe.bpm[0]}–{recipe.bpm[1]} BPM")
    if recipe.favour == "only":
        parts.append("Favourites only")
    elif recipe.favour == "none":
        parts.append("No favourites")
    return " · ".join(parts) or "Your whole library"
