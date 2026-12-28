"""Your listening, in numbers: top artists, albums, songs and genres for a week, a month, a year or
all time, when you listen (hour of the day, day of the week), plays over time, streaks and the
artists new to you. Worked out from the play history in ``listening.sqlite3`` (every play, with
when), on your own server, for the person who's signed in only.

``summarize`` works on plain data so every rule can be tested on its own: the plays, and what each
song is (``SongInfo``, from the music apps' catalogue).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from codetta.core.genres import genre_key
from codetta.core.lbimport import CLIENT as IMPORTED

DAY = 86400
PERIODS = {"week": 7, "month": 30, "year": 365, "all": None}
TOP = 10
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class SongInfo:
    title: str
    artists: tuple[str, ...]  # every name in its credits ("Drake & Lil Baby": both)
    album: str = ""
    album_id: str = ""
    album_artist: str = ""
    genres: tuple[str, ...] = ()
    duration: float = 0.0
    cover: str = ""  # a path whose embedded cover is the album's
    cover_hash: str = ""


def local(ts: float, tz_minutes: int) -> datetime:
    """The moment as the listener's own clock shows it (``tz_minutes`` east of UTC)."""
    return datetime.fromtimestamp(ts, UTC) + timedelta(minutes=tz_minutes)


_EPOCH = date(1970, 1, 1).toordinal()


def _day(ts: float, tz_minutes: int) -> int:
    """The day it was on the listener's clock, as a number (days since 1970). Counting years of plays by
    number is many times faster than making a date for each."""
    return int((ts + tz_minutes * 60) // DAY)


def _date(day: int) -> date:
    return date.fromordinal(_EPOCH + day)


def _month_start(d: date) -> date:
    return d.replace(day=1)


def _next_month(d: date) -> date:
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def day_start(d: date, tz_minutes: int) -> float:
    """Midnight at the start of ``d`` on the listener's clock, as a timestamp."""
    return datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp() - tz_minutes * 60


def timeline(plays: list[tuple[str, float]], since: float, now: float, tz: int, period: str) -> dict:
    """Plays per day (week, month), per month (year, all time): every step shown, empty ones too."""
    unit = "day" if period in ("week", "month") else "month"
    counts: Counter = Counter()
    for day, n in Counter(_day(at, tz) for _, at in plays).items():
        d = _date(day)
        counts[d if unit == "day" else _month_start(d)] += n
    end = local(now, tz).date()
    start = local(since, tz).date() if since else (min(counts) if counts else end)
    points = []
    d = start if unit == "day" else _month_start(start)
    while d <= end:
        points.append({"date": d.isoformat(), "plays": counts.get(d, 0)})
        d = d + timedelta(days=1) if unit == "day" else _next_month(d)
    return {"unit": unit, "points": points[-120:]}  # all time: the last ten years at most


def streaks(days: set[date], today: date) -> dict:
    """Days in a row with at least one play: the current run (still alive if the last play was
    yesterday) and the longest ever."""
    longest = run = 0
    prev = None
    for d in sorted(days):
        run = run + 1 if prev and d - prev == timedelta(days=1) else 1
        longest = max(longest, run)
        prev = d
    current = 0
    d = today if today in days else today - timedelta(days=1)
    while d in days:
        current += 1
        d -= timedelta(days=1)
    return {"current": current, "longest": longest}


def summarize(history: list[tuple[str, float, str]], songs: dict[str, SongInfo], now: float,
              period: str = "month", tz: int = 0, folders: dict[str, str] | None = None) -> dict:
    """Everything the Stats page shows for ``period`` ("week", "month", "year", "all"). ``history``
    is every play (path, when, where), oldest first; ``folders`` maps an artist's search form to their
    folder (for their picture)."""
    from codetta.core.subsonic import sfold

    period = period if period in PERIODS else "month"
    folders = folders or {}
    days = PERIODS[period]
    # Whole days on the listener's clock: "week" is today and the six days before it, from midnight.
    today = local(now, tz).date()
    since = day_start(today - timedelta(days=days - 1), tz) if days else 0.0
    before = since - days * DAY if days else 0.0
    now_plays = [(p, at) for p, at, _ in history if since <= at <= now]
    prev_plays = [(p, at) for p, at, _ in history if before <= at < since] if days else []
    # Plays brought in from ListenBrainz aren't "played with" anything we know: it only kept the record.
    clients = Counter((c or "Codetta") for _, at, c in history if since <= at <= now and c != IMPORTED)

    def minutes(plays) -> int:
        return round(sum(songs[p].duration for p, _ in plays if p in songs) / 60)

    artist_plays: Counter = Counter()
    artist_secs: Counter = Counter()
    spelled: dict[str, str] = {}
    album_plays: Counter = Counter()
    album_of: dict[str, SongInfo] = {}
    album_path: dict[str, str] = {}
    song_plays: Counter = Counter()
    genre_plays: Counter = Counter()
    genre_spelled: dict[str, str] = {}
    hours = [0] * 24
    weekdays = [0] * 7
    for hour, n in Counter(int((at + tz * 60) // 3600) for _, at in now_plays).items():  # hours since 1970, on their clock
        hours[hour % 24] += n
        weekdays[(hour // 24 + 3) % 7] += n  # 1 January 1970 was a Thursday
    # Song by song, not play by play: a song played fifty times is looked at once.
    for path, n in Counter(p for p, _ in now_plays).items():
        info = songs.get(path)
        if info is None:
            continue  # a song that's gone from the library: still counted in the totals and the clock
        song_plays[path] = n
        for name in info.artists:
            k = sfold(name)
            artist_plays[k] += n
            artist_secs[k] += info.duration * n
            spelled.setdefault(k, name)
        if info.album:
            key = info.album_id or f"{sfold(info.album_artist)}\x1f{sfold(info.album)}"
            album_plays[key] += n
            album_of.setdefault(key, info)
            album_path.setdefault(key, path)
        counted = set()
        for g in info.genres:
            k = genre_key(g)  # "Hip-Hop" and "Hip Hop" are one genre here too
            if k in counted:
                continue
            counted.add(k)
            genre_plays[k] += n
            genre_spelled.setdefault(k, g)

    # Artists new to you: heard in this period, never before it.
    heard_before = set()
    if days:
        for p in {p for p, at, _ in history if at < since}:
            if p in songs:
                heard_before.update(sfold(n) for n in songs[p].artists)
    new_artists = {k for k in artist_plays if k not in heard_before} if days else set()

    local_days = {_date(d) for d in {_day(at, tz) for _, at, _ in history if at <= now}}
    peak_hour = max(range(24), key=lambda h: (hours[h], -h)) if any(hours) else None
    peak_day = max(range(7), key=lambda d: (weekdays[d], -d)) if any(weekdays) else None

    def artist_out(k: str, n: int) -> dict:
        name = spelled[k]
        return {"name": name, "folder": folders.get(k), "plays": n, "minutes": round(artist_secs[k] / 60), "new": k in new_artists}

    def album_out(k: str, n: int) -> dict:
        info = album_of[k]
        return {"id": info.album_id, "name": info.album, "artist": info.album_artist or (info.artists[0] if info.artists else ""),
                "plays": n, "cover": {"path": info.cover, "hash": info.cover_hash} if info.cover else None,
                "folder": album_path[k].rsplit("/", 1)[0] if "/" in album_path[k] else ""}

    def song_out(p: str, n: int) -> dict:
        info = songs[p]
        return {"path": p, "title": info.title, "artist": ", ".join(info.artists[:2]), "album": info.album, "plays": n,
                "cover": {"path": info.cover or p, "hash": info.cover_hash} if info.cover_hash else None}

    first = min((at for _, at, _ in history), default=None)
    return {
        "period": period, "since": since, "until": now, "first_play": first,
        "totals": {"plays": len(now_plays), "minutes": minutes(now_plays), "songs": len(song_plays),
                   "artists": len(artist_plays), "albums": len(album_plays), "days": len({_day(at, tz) for _, at in now_plays}),
                   "new_artists": len(new_artists)},
        "previous": {"plays": len(prev_plays), "minutes": minutes(prev_plays)} if days else None,
        "top_artists": [artist_out(k, n) for k, n in artist_plays.most_common(TOP)],
        "top_albums": [album_out(k, n) for k, n in album_plays.most_common(TOP)],
        "top_songs": [song_out(p, n) for p, n in song_plays.most_common(TOP)],
        "top_genres": [{"name": genre_spelled[k], "plays": n} for k, n in genre_plays.most_common(6)],
        "hours": hours, "weekdays": weekdays, "peak_hour": peak_hour, "peak_day": peak_day,
        "timeline": timeline(now_plays, since, now, tz, period),
        "streak": streaks(local_days, local(now, tz).date()),
        "clients": [{"name": n, "plays": c} for n, c in clients.most_common(5)],
    }
