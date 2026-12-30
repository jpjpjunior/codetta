"""Library health: one list of things worth fixing across the whole library.

Everything comes from the search index (no music file is opened), so a check of
thousands of albums takes a fraction of a second. An *album* is a folder of
audio files; disc folders ("CD1", "Disc 2") join their parent.

Each check has an id and a category, and the user can switch any of them off.
Where the fix is obvious (e.g. "use 'Kehlani' as the album artist on all 17
tracks") an issue carries it: a set of tag changes for some files, applied
through the normal save path (safe writes, activity log, undo). Everything else
points at the right tool (the album itself, Match on MusicBrainz, Find in slskd).

Settings (switched-off checks, ignored issues) live in ``health.json``.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import threading
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from codetta.core import quality as audio_quality
from codetta.core.atomicwrite import atomic_write
from codetta.core.library import is_special
from codetta.core.inbox import DISC_FOLDER

CATEGORIES = {
    "splits": "Shows up split in your player",
    "tracks": "Tracks",
    "covers": "Covers",
    "tags": "Tags & files",
    "server": "For your music server and apps",
}


@dataclass(frozen=True)
class Check:
    id: str
    category: str
    label: str
    about: str
    servers: tuple[str, ...] = ()  # only with one of these music servers set up (core/mediaserver.py); () = always


CHECKS: tuple[Check, ...] = (
    Check("split_album", "splits", "Album name differs",
          "Tracks in one folder spell the album differently, so players show two albums."),
    Check("split_albumartist", "splits", "Album artist differs",
          "Tracks in one folder have different album artists, so players split the album."),
    Check("no_albumartist", "splits", "No album artist",
          "Tracks have different artists (often features) and no album artist to hold them together."),
    Check("split_year", "splits", "Year differs",
          "Tracks in one album have different years, which some players treat as different releases."),
    Check("track_gaps", "tracks", "Missing tracks",
          "Gaps in the track numbers (1, 2, 4), or fewer tracks than the album says it has."),
    Check("track_dupes", "tracks", "Same track number twice",
          "Two tracks on the same disc share a track number."),
    Check("disc_numbers", "tracks", "Disc numbers missing",
          "A multi-disc album where some tracks have no disc number."),
    Check("cue_album", "tracks", "One file with a cue sheet",
          "A whole album kept as one long file, with a .cue sheet listing where each track starts. Most "
          "players show it as one track; open it and choose Split into tracks."),
    Check("no_cover", "covers", "No cover",
          "No embedded cover and no cover image in the folder."),
    Check("small_cover", "covers", "Small cover",
          "The only cover is smaller than 500 pixels, which looks blurry on big screens."),
    Check("missing_tags", "tags", "Missing basic tags",
          "Tracks without a title, artist, album or track number."),
    Check("duplicate_album", "tags", "Album in two folders",
          "The same album (same album artist and name) lives in more than one folder."),
    Check("duplicate_track", "tags", "Same song twice",
          "Two files on one album hold the same recording: identical audio (even under different titles), "
          "or the same title and length in another format (often an MP3 next to a FLAC). Versions that share "
          "a name, like a remix with a different guest, don't count."),
    Check("unreadable", "tags", "Unreadable files",
          "Audio files Codetta couldn't read (damaged, or not what their name says)."),
    Check("mixed_quality", "tags", "Mixed quality",
          "An album that mixes lossless files (FLAC, ALAC...) with lossy ones (MP3, AAC...)."),
    # Not from the index: found by core/mbrefresh.py's background check (needs MusicBrainz on).
    Check("mb_updates", "tags", "Updates on MusicBrainz",
          "Matched albums whose details changed on MusicBrainz since they were tagged: a fixed title, "
          "a corrected date, new credits. Codetta checks each album about once a month, slowly, "
          "and never touches tags you changed by hand unless you ask."),
    Check("compilation_flag", "server", "Various Artists not marked as a compilation",
          "An album by Various Artists whose songs aren't marked as part of a compilation. Navidrome, Lyrion, "
          "Plex and music apps use that mark to keep it together as one album, instead of filing it under "
          "every artist on it."),
    Check("album_gain", "server", "Album loudness differs",
          "Songs on one album with a different album ReplayGain, or none on some. Players that level the "
          "loudness by album (Lyrion keeps just one value per album) jump in volume between songs. Open the "
          "album and work out its ReplayGain again, as one album."),
    Check("split_release_id", "server", "Navidrome splits this album",
          "Songs in one album folder with different MusicBrainz release IDs, or with one on some songs and "
          "none on others. Navidrome groups albums by that ID, so it shows one album as several. Matching "
          "the album on MusicBrainz again gives every song the same one.", ("subsonic",)),
)
BY_ID = {c.id: c for c in CHECKS}

LOSSLESS = {"flac", "wav", "aiff", "aif", "ape", "wv", "wavpack", "dsf", "dff", "tta", "alac", "oggflac"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
SMALL_COVER = 500
CUE_LONG = 15 * 60  # seconds: one "track" this long next to a .cue is a whole album
MB_RELEASE_KEYS = ("musicbrainz_albumid", "musicbrainz album id")
VARIOUS = {"various artists", "various", "va", "v a"}
MAX_PATHS = 1000
MAX_DETAIL = 12

_FEAT = re.compile(r"\s+(?:feat\.?|ft\.?|featuring|with|x|&|,|/|;|\+|vs\.?)\s+|\s*[,;/]\s*", re.IGNORECASE)
EDITION_RE = re.compile(r"\s*[\(\[][^)\]]*(?:deluxe|edition|remaster|version|expanded|bonus|explicit|clean)[^)\]]*[\)\]]", re.IGNORECASE)
_LEADING_NUMBER = re.compile(r"^\s*(?:(\d{1,2})[-.])?(\d{1,3})(?=[\s._-])")


_NON_WORD = re.compile(r"[^\w]+")


@functools.lru_cache(maxsize=65536)  # the same album and artist names come up track after track
def fold(text: str) -> str:
    """Compare form: no accents, case, or punctuation differences."""
    if not text.isascii():
        text = unicodedata.normalize("NFKD", text)
        text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(_NON_WORD.sub(" ", text.casefold()).split())


def _first(tags: dict, key: str) -> str:
    v = tags.get(key)
    if v.__class__ is str:  # already reduced to its first value (see _slim)
        return v
    for x in v or []:
        if isinstance(x, str) and x.strip():
            return x.strip()
    return ""


_NUM = re.compile(r"^\s*(\d+)")
_TOTAL = re.compile(r"^\s*\d*\s*/\s*(\d+)")


def _num(value: str) -> int | None:
    m = _NUM.match(value or "")
    return int(m.group(1)) if m else None


def _total(value: str) -> int | None:
    m = _TOTAL.match(value or "")
    return int(m.group(1)) if m else None


def _base_artist(artist: str) -> str:
    """ "Kehlani feat. Zayn" -> "Kehlani"."""
    return _FEAT.split(artist, 1)[0].strip() if artist else ""


def _lossless(track: dict) -> bool:
    fmt = (track.get("format") or "").lower()
    if fmt in ("m4a", "mp4", "m4b"):  # ALAC or AAC: tell them apart by bitrate
        return (track.get("bitrate") or 0) >= 500_000
    return fmt in LOSSLESS


def issue_id(check: str, folder: str) -> str:
    return hashlib.sha1(f"{check}\0{folder}".encode(), usedforsecurity=False).hexdigest()[:12]  # an id, not a secret


@dataclass
class Album:
    folder: str
    tracks: list[tuple[str, dict]] = field(default_factory=list)  # (path, track details)

    def values(self, key: str) -> list[str]:
        cache = self.__dict__.setdefault("_values", {})
        if key not in cache:
            cache[key] = [_first(t.get("tags") or {}, key) for _, t in self.tracks]
        return cache[key]

    def common(self, key: str) -> str:
        """The most common non-empty value (ties: the first one seen)."""
        vals = [v for v in self.values(key) if v]
        return Counter(vals).most_common(1)[0][0] if vals else ""

    @functools.cached_property
    def is_album(self) -> bool:
        """Most tracks agree on the album name (a "Singles" folder doesn't)."""
        names = [fold(v) for v in self.values("album") if v]
        if not names:
            return False
        return Counter(names).most_common(1)[0][1] >= 0.6 * len(self.tracks)

    def disc_of(self, path: str, track: dict) -> int:
        d = _num(_first(track.get("tags") or {}, "discnumber"))
        if d:
            return d
        sub = path[len(self.folder) + 1:].split("/")[0] if path.startswith(self.folder + "/") else ""
        m = re.search(r"(\d+)", sub) if DISC_FOLDER.match(sub or "") else None
        return int(m.group(1)) if m else 1


def group_albums(tracks: Iterable[tuple[str, dict]], skip: Iterable[str] = ()) -> dict[str, Album]:
    skip = tuple(s.rstrip("/") + "/" for s in skip if s)
    albums: dict[str, Album] = {}
    for path, track in tracks:
        if is_special(path) or (skip and path.startswith(skip)):
            continue
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        name = folder.rsplit("/", 1)[-1]
        if folder and "/" in folder and DISC_FOLDER.match(name):
            folder = folder.rsplit("/", 1)[0]
        albums.setdefault(folder, Album(folder)).tracks.append((path, track))
    return albums


def _issue(check: str, album: Album, message: str, paths: list[str], detail: list[str] | None = None,
           fix: dict | None = None, actions: tuple[str, ...] = ()) -> dict:
    # ``paths`` isn't kept: nothing needs the file list once the issue is found, and on a
    # library of thousands of albums those lists were most of the memory health used.
    return {
        "id": issue_id(check, album.folder), "check": check, "category": BY_ID[check].category,
        "folder": album.folder, "album": album.common("album") or album.folder.rsplit("/", 1)[-1] or "Library",
        "artist": album.common("albumartist") or album.common("artist"),
        "tracks": len(album.tracks), "message": message, "detail": (detail or [])[:MAX_DETAIL],
        "more": max(0, len(detail or []) - MAX_DETAIL), "fix": fix, "actions": list(actions),
    }


def _set_fix(album: Album, key: str, value: str, label: str, extra: dict | None = None) -> dict | None:
    """Set ``key`` to ``value`` on every track that has something else."""
    paths = [p for p, t in album.tracks if _first(t.get("tags") or {}, key) != value][:MAX_PATHS]
    if not paths or not value:
        return None
    return {"label": label, "per_file": {p: {key: value, **(extra or {})} for p in paths},
            "summary": (f"Set {key.replace('albumartist', 'album artist').replace('date', 'year')} to “{value}” on 1 song"
                        if len(paths) == 1 else
                        f"Set {key.replace('albumartist', 'album artist').replace('date', 'year')} to “{value}” on {len(paths)} songs")}


def _differs(album: Album, key: str) -> list[str]:
    """``key``'s distinct values (as spelled), if the tracks disagree once case and punctuation are ignored."""
    seen: dict[str, str] = {}
    for v in album.values(key):
        if v:
            seen.setdefault(fold(v) if key != "date" else v[:4], v)
    return list(seen.values()) if len(seen) > 1 else []


def check_album(album: Album, has_folder_image: Callable[[str], bool],
                has_cue: Callable[[str], bool] = lambda folder: False) -> list[dict]:
    out: list[dict] = []
    tracks = album.tracks
    paths = [p for p, _ in tracks]
    is_album = album.is_album

    # --- One long file with a cue sheet (only folders of one to three very long tracks are looked at) ---
    if len(tracks) <= 3 and any((t.get("duration") or 0) >= CUE_LONG for _, t in tracks) and has_cue(album.folder):
        out.append(_issue("cue_album", album, "One long file with a cue sheet: split it into tracks", paths,
                          None, None, ("open",)))

    # --- Shows up split in your player ---
    if is_album:
        names = _differs(album, "album")
        if names:
            best = album.common("album")
            out.append(_issue("split_album", album, f"{len(names)} spellings of the album name",
                              paths, [f"“{n}”" for n in names],
                              _set_fix(album, "album", best, f"Use “{best}”")))
        aas = _differs(album, "albumartist")
        if aas:
            best = album.common("albumartist")
            out.append(_issue("split_albumartist", album, f"{len(aas)} different album artists",
                              paths, [f"“{a}”" for a in aas],
                              _set_fix(album, "albumartist", best, f"Use “{best}”")))
        elif not any(album.values("albumartist")):
            artists = [a for a in album.values("artist") if a]
            if len({fold(a) for a in artists}) > 1:
                bases = Counter(_base_artist(a) for a in artists)
                base, n = bases.most_common(1)[0]
                if n >= 0.6 * len(tracks) and base:
                    fix = _set_fix(album, "albumartist", base, f"Use “{base}”")
                else:
                    fix = _set_fix(album, "albumartist", "Various Artists", "Use “Various Artists”", {"compilation": "1"})
                out.append(_issue("no_albumartist", album, f"{len(set(artists))} artists and no album artist",
                                  paths, [f"“{a}”" for a in dict.fromkeys(artists)], fix))
        years = _differs(album, "date")
        if years:
            best = album.common("date")
            out.append(_issue("split_year", album, f"{len(years)} different years", paths,
                              sorted(years), _set_fix(album, "date", best, f"Use {best}")))

    # --- Tracks ---
    if is_album and len(tracks) >= 2:
        discs: dict[int, list[tuple[str, dict]]] = {}
        for p, t in tracks:
            discs.setdefault(album.disc_of(p, t), []).append((p, t))
        missing, dupes = [], []
        first_disc = min(discs)
        for disc, items in sorted(discs.items()):
            label = f"Disc {disc}, track " if len(discs) > 1 else "Track "
            nums = Counter()
            total = 0
            for _, t in items:
                tn = _first(t.get("tags") or {}, "tracknumber")
                n = _num(tn)
                if n:
                    nums[n] += 1
                total = max(total, _total(tn) or 0,
                            _num(_first(t.get("tags") or {}, "tracktotal")) or 0,
                            _num(_first(t.get("tags") or {}, "totaltracks")) or 0)
            if not nums:
                continue
            # Later discs may carry on the numbering (disc 2 starting at 17): count from where they start.
            start = 1 if disc == first_disc else min(nums)
            # A track total on a multi-disc album often counts every disc, so there only gaps count.
            # A single disc trusts its total when it's plausible (not, say, 30 for 15 tracks).
            plausible = len(discs) == 1 and total - len(items) <= max(3, len(items) // 2)
            last = max(total, max(nums)) if plausible else max(nums)
            if any(c > 1 for c in nums.values()) and len(nums) <= len(items) // 2:
                last = max(nums)  # numbering is broken (every track "1"): that's the duplicate check's job
            missing += [f"{label}{n}" for n in range(start, last + 1) if n not in nums]
            dupes += [f"{label}{n} ({c}×)" for n, c in sorted(nums.items()) if c > 1]
        if missing:
            out.append(_issue("track_gaps", album, f"{len(missing)} track{'s' if len(missing) != 1 else ''} missing",
                              paths, missing, None, ("open", "slskd")))
        if dupes:
            out.append(_issue("track_dupes", album, "The same track number twice", paths, dupes))
        disc_vals = [_num(v) for v in album.values("discnumber")]
        has_disc_folders = any(album.disc_of(p, {"tags": {}}) > 1 for p in paths)
        lacking = [p for p, t in tracks if not _num(_first(t.get("tags") or {}, "discnumber"))]
        if lacking and (any(d and d > 1 for d in disc_vals) or has_disc_folders):
            fix = None
            if all(p.rsplit("/", 1)[0] != album.folder for p in lacking):
                # Every track without one sits in a "CD2"-style folder: number them from it.
                fix = {"label": "Number from disc folders",
                       "per_file": {p: {"discnumber": str(album.disc_of(p, {"tags": {}}))} for p in lacking},
                       "summary": "Set the disc number from its folder (“CD2” → 2) on 1 song" if len(lacking) == 1
                       else f"Set the disc number from its folder (“CD2” → 2) on {len(lacking)} songs"}
            out.append(_issue("disc_numbers", album, "1 song without a disc number" if len(lacking) == 1
                              else f"{len(lacking)} songs without a disc number",
                              lacking, [p.rsplit("/", 1)[-1] for p in lacking], fix))

    # --- Covers ---
    arts = [t.get("art") for _, t in tracks if t.get("art")]
    if not arts:
        if not has_folder_image(album.folder):
            out.append(_issue("no_cover", album, "No cover", paths, None, None, ("open", "musicbrainz")))
    else:
        biggest = max(max(a.get("width") or 0, a.get("height") or 0) for a in arts)
        if 0 < biggest < SMALL_COVER and not has_folder_image(album.folder):
            out.append(_issue("small_cover", album, f"Cover is only {biggest} px", paths, None, None,
                              ("open", "musicbrainz")))

    # --- Tags & files ---
    needs = {"title": "title", "artist": "artist", "album": "album", "tracknumber": "track number"}
    gaps: dict[str, list[str]] = {}
    for p, t in tracks:
        if t.get("error"):
            continue
        tags = t.get("tags") or {}
        for key, name in needs.items():
            if not _first(tags, key):
                gaps.setdefault(name, []).append(p)
    if gaps:
        affected = sorted({p for ps in gaps.values() for p in ps})
        fix = None
        no_number = gaps.get("track number", [])
        if no_number and len(gaps) == 1:
            numbered = {p: _LEADING_NUMBER.match(p.rsplit("/", 1)[-1]) for p in no_number}
            if all(numbered.values()):
                fix = {"label": "Number from file names", "per_file": {p: {"tracknumber": str(int(m.group(2)))}
                                                                       for p, m in numbered.items()},
                       "summary": "Take the track number from the file name on 1 song (“01 Title.flac” → 1)" if len(no_number) == 1
                       else f"Take the track number from the file name on {len(no_number)} songs (“01 Title.flac” → 1)"}
        out.append(_issue("missing_tags", album,
                          "; ".join(f"{len(ps)} without {name}" for name, ps in gaps.items()),
                          affected, [p.rsplit("/", 1)[-1] for p in affected], fix))

    if is_album:
        doubles, copies = _same_song_twice(album, tracks)
        if doubles or copies:
            n = len(doubles) + len(copies)
            summary = (f"{sum(map(len, copies))} files with identical audio" if copies and not doubles
                       else "1 song twice" if n == 1 else f"{n} songs twice")
            detail = ([" = ".join(p.rsplit("/", 1)[-1] for p in ps) + " (identical audio: one is probably the wrong file)"
                       for ps in copies]
                      + [" = ".join(p.rsplit("/", 1)[-1] for p in ps) for ps in doubles])
            issue = _issue("duplicate_track", album, summary, [p for ps in copies + doubles for p in ps], detail)
            dict_tracks = dict(tracks)
            groups = [[_copy_choice(p, dict_tracks[p]) for p in ps] for ps in copies + doubles]
            _offer_keep(issue, groups, "song")
            out.append(issue)

    broken = [p for p, t in tracks if t.get("error")]
    if broken:
        out.append(_issue("unreadable", album, f"{len(broken)} file{'s' if len(broken) != 1 else ''} can't be read",
                          broken, [p.rsplit("/", 1)[-1] for p in broken]))

    readable = [(p, t) for p, t in tracks if not t.get("error")]
    kinds = {_lossless(t) for _, t in readable}
    if len(kinds) == 2:
        lossy = [p for p, t in readable if not _lossless(t)]
        out.append(_issue("mixed_quality", album, f"{len(lossy)} lossy track{'s' if len(lossy) != 1 else ''} in a lossless album"
                          if len(lossy) < len(readable) / 2 else "Lossless and lossy tracks mixed",
                          lossy, [p.rsplit("/", 1)[-1] for p in lossy], None, ("open", "slskd")))

    # --- For your music server and apps ---
    if is_album and fold(album.common("albumartist")) in VARIOUS:
        unmarked = [p for p, t in readable if _first(t.get("tags") or {}, "compilation") != "1"]
        if unmarked:
            fix = _set_fix(album, "compilation", "1", "Mark as a compilation")
            if fix:
                n = len(fix["per_file"])
                fix["summary"] = "Mark 1 song as part of a compilation" if n == 1 else f"Mark {n} songs as part of a compilation"
            out.append(_issue("compilation_flag", album, "Not marked as a compilation" if len(unmarked) == len(readable)
                              else f"{len(unmarked)} of {len(readable)} songs not marked as a compilation",
                              unmarked, [p.rsplit("/", 1)[-1] for p in unmarked], fix))
    if is_album and len(readable) >= 2:
        gains = [_first(t.get("tags") or {}, "replaygain_album_gain") for _, t in readable]
        if any(gains):
            kinds_of = {_gain(g) for g in gains}
            if len(kinds_of) > 1:
                missing = sum(1 for g in gains if not g)
                out.append(_issue("album_gain", album, f"{missing} of {len(gains)} songs without an album ReplayGain" if missing
                                  else f"{len(kinds_of)} different album ReplayGains", paths,
                                  sorted({g or "(none)" for g in gains})[:MAX_DETAIL], None, ("open",)))
    if is_album:
        ids = [next((_first(t.get("tags") or {}, k) for k in MB_RELEASE_KEYS if _first(t.get("tags") or {}, k)), "")
               for _, t in readable]
        distinct = {i for i in ids if i}
        if distinct and (len(distinct) > 1 or not all(ids)):
            n = len(distinct) + (0 if all(ids) else 1)
            detail = [f"{sum(1 for i in ids if i == x)} songs: {x}" for x in sorted(distinct)]
            if not all(ids):
                detail.append(f"{ids.count('')} songs: no release ID")
            out.append(_issue("split_release_id", album, f"Shows as {n} albums in Navidrome", paths, detail,
                              None, ("open", "musicbrainz")))
    return out


def _gain(value: str) -> str:
    """An album gain to compare: "-7.20 dB" and "-7.2" are the same; none is "" (a difference too)."""
    m = re.match(r"\s*([-+]?\d+(?:[.,]\d+)?)", value or "")
    return f"{float(m.group(1).replace(',', '.')):.2f}" if m else ""


# --- Keep the best copy (Same song twice, Album in two folders) ---------------------------------------

def _copy_rank(q: dict | None, art: bool, matched: bool, ntags: int, songs: int = 0) -> tuple:
    """Which copy to keep: the better sound first (Hi-Res, then lossless, then the higher bitrate),
    then the more complete one (more songs, matched on MusicBrainz, a cover, more tags)."""
    tier = audio_quality.RANK.get(q["tier"], 0) if q else 0
    return (tier, (q or {}).get("kbps") or 0 if tier == 1 else 0, songs, matched, art, ntags)


def _copy_choice(path: str, track: dict) -> dict:
    q = audio_quality.quality(track)
    tags = track.get("tags") or {}
    return {"path": path, "name": path.rsplit("/", 1)[-1], "quality": (q or {}).get("detail") or (q or {}).get("label") or "",
            "rank": _copy_rank(q, bool(track.get("art")), any(_first(tags, k) for k in MB_RELEASE_KEYS), track.get("ntags") or 0)}


def _offer_keep(issue: dict, groups: list[list[dict]], noun: str) -> None:
    """Give a duplicates issue its choices (the best copy of each group first, marked) and a fix that
    keeps those and moves the rest to Recently deleted. The page can pick another copy to keep."""
    choices, keep = [], []
    for group in groups:
        ranked = sorted(group, key=lambda c: c["rank"], reverse=True)
        best = ranked[0]["path"]
        keep.append(best)
        choices.append([{k: v for k, v in c.items() if k != "rank"} | {"best": c["path"] == best} for c in ranked])
    issue["choices"] = choices
    gone = sum(len(g) - 1 for g in groups)
    if noun == "album":
        summary = ("Keep 1 album and move 1 other copy to Recently deleted" if gone == 1
                   else f"Keep 1 album and move {gone} other copies to Recently deleted")
    elif len(groups) == 1:
        summary = ("Keep 1 song and move 1 other copy to Recently deleted" if gone == 1
                   else f"Keep 1 song and move {gone} other copies to Recently deleted")
    else:
        summary = f"Keep {len(groups)} songs and move {gone} other copies to Recently deleted"
    issue["fix"] = {"label": "Keep the best copy" if len(groups) == 1 else "Keep the best copies", "kind": "keep",
                    "groups": [[c["path"] for c in g] for g in choices], "keep": keep, "summary": summary}



def _same_song_twice(album: "Album", tracks: list[tuple[str, dict]]) -> tuple[list[list[str]], list[list[str]]]:
    """Groups of files holding the same recording: ``(doubles, copies)``.

    ``copies`` are FLACs whose audio checksums match: the same recording, whatever the titles
    say (a download that has one remix twice under two names). ``doubles`` share a disc, a
    title and a length (within 2 s) without proof either way: an MP3 next to the FLAC counts;
    two FLACs with different audio, or the same name credited to different artists (a remix
    with another guest), are versions and don't.
    """
    by_md5: dict[str, list[str]] = {}
    for p, t in tracks:
        if t.get("audio_md5"):
            by_md5.setdefault(t["audio_md5"], []).append(p)
    copies = [ps for ps in by_md5.values() if len(ps) > 1]
    copied = {p for ps in copies for p in ps}

    by_title: dict[tuple[int, str], list[tuple[str, dict]]] = {}
    for p, t in tracks:
        title = _first(t.get("tags") or {}, "title")
        if title and p not in copied:
            by_title.setdefault((album.disc_of(p, t), fold(title)), []).append((p, t))

    def same(a: dict, b: dict) -> bool:
        if abs((a.get("duration") or 0) - (b.get("duration") or 0)) > 2:
            return False
        if a.get("audio_md5") and b.get("audio_md5"):
            return False  # both checksummed and different (equal ones are copies above)
        if (a.get("format") or "").lower() != (b.get("format") or "").lower():
            return True  # the same song in another format: the case this check is for
        artist = lambda t: fold(_first(t.get("tags") or {}, "artist"))
        return artist(a) == artist(b)

    doubles = []
    for items in by_title.values():
        group = [p for i, (p, t) in enumerate(items) if any(j != i and same(t, u) for j, (_, u) in enumerate(items))]
        if len(group) > 1:
            doubles.append(group)
    return doubles, copies


def duplicate_albums(albums: dict[str, Album]) -> list[dict]:
    keyed: dict[tuple[str, str], list[Album]] = {}
    for a in albums.values():
        if a.is_album:
            key = _album_key(a)
            if key:
                keyed.setdefault(key, []).append(a)
    return [_duplicate_issue(group) for group in keyed.values() if len(group) > 1]


def _album_key(a: Album) -> tuple[str, str] | None:
    name = fold(a.common("album"))
    return (fold(a.common("albumartist") or _base_artist(a.common("artist"))), name) if name else None


def _duplicate_issue(group: list[Album]) -> dict:
    group = sorted(group, key=lambda a: a.folder)
    first, *rest = group
    issue = _issue("duplicate_album", first, f"Also in {len(rest)} other folder{'s' if len(rest) != 1 else ''}",
                   [], [a.folder for a in group], None, ("open",))
    issue["folders"] = [a.folder for a in group]
    if all(a.folder for a in group) and not any(b.folder.startswith(a.folder + "/") for a in group for b in group):
        _offer_keep(issue, [[_album_choice(a) for a in group]], "album")  # (never a folder inside another one)
    return issue


def album_summary(album: Album, has_folder_image: Callable[[str], bool] | None = None,
                  matched_paths: set[str] | frozenset[str] = frozenset()) -> dict:
    """What the duplicate-album choice shows and weighs, worked out while the album is still whole."""
    tracks = [t for _, t in album.tracks if not t.get("error")]
    q = audio_quality.album_quality([audio_quality.quality(t) for t in tracks])
    arts = [t.get("art") for t in tracks if t.get("art")]
    has_art = bool(arts) or (bool(has_folder_image(album.folder)) if has_folder_image else False)
    best_art = max(
        arts,
        key=lambda a: (max(a.get("width") or 0, a.get("height") or 0), (a.get("width") or 0) * (a.get("height") or 0)),
        default=None,
    )
    w, h_ = (best_art.get("width") or 0, best_art.get("height") or 0) if best_art else (0, 0)
    cover_px = f"{w}×{h_}" if w and h_ else ""
    cover_dim = max(w, h_)
    matched = (any(p in matched_paths for p, _ in album.tracks)
               or any(_first(t.get("tags") or {}, k) for t in tracks for k in MB_RELEASE_KEYS))
    gains = [_first(t.get("tags") or {}, "replaygain_album_gain") for t in tracks]
    non_empty_gains = [g for g in gains if g]
    album_gain = Counter(non_empty_gains).most_common(1)[0][0] if non_empty_gains else ""
    gain_mixed = bool(non_empty_gains) and len({_gain(g) for g in gains}) > 1
    duration = round(sum(float(t.get("duration") or 0) for t in tracks))
    year = (album.common("date") or "")[:4]
    return {
        "songs": len(album.tracks), "q": q, "art": has_art, "cover_px": cover_px, "cover_dim": cover_dim,
        "matched": matched, "ntags": max((t.get("ntags") or 0 for t in tracks), default=0),
        "duration": duration, "album_gain": album_gain, "gain_mixed": gain_mixed, "year": year,
    }


def _album_choice(album: Album) -> dict:
    s = album.__dict__.get("summary") or album_summary(album)
    q = s["q"]
    return {
        "path": album.folder,
        "name": album.folder.rsplit("/", 1)[-1],
        "quality": (q or {}).get("detail") or (q or {}).get("label") or "",
        "tier": (q or {}).get("tier") or "",
        "mixed": bool((q or {}).get("mixed")),
        "songs": s["songs"],
        "duration": s.get("duration") or 0,
        "year": s.get("year") or "",
        "album_gain": s.get("album_gain") or "",
        "gain_mixed": bool(s.get("gain_mixed")),
        "matched": s["matched"],
        "cover": s["art"],
        "cover_px": s.get("cover_px") or "",
        "cover_dim": s.get("cover_dim") or 0,
        "ntags": s["ntags"],
        "rank": _copy_rank(q, s["art"], s["matched"], s["ntags"], s["songs"]),
    }


# Only what the checks read is kept per track while an album is being checked.
_KEEP_TAGS = ("album", "albumartist", "artist", "title", "tracknumber", "discnumber", "date", "tracktotal", "totaltracks",
              "compilation", "replaygain_album_gain") + MB_RELEASE_KEYS


def _slim(track: dict) -> dict:
    tags = track.get("tags") or {}
    kept = {}
    for k in _KEEP_TAGS:
        first = _first(tags, k) if tags.get(k) else ""
        if first:
            kept[k] = first  # the first value is all the checks read: keep just that
    return {"tags": kept, "art": track.get("art"), "error": track.get("error"),
            "format": track.get("format"), "bitrate": track.get("bitrate"), "duration": track.get("duration"),
            "audio_md5": track.get("audio_md5"), "codec": track.get("codec"), "bits": track.get("bits"),
            "sample_rate": track.get("sample_rate"), "ntags": sum(1 for v in tags.values() if v)}


def _album_folder(path: str) -> str:
    folder = path.rsplit("/", 1)[0] if "/" in path else ""
    name = folder.rsplit("/", 1)[-1]
    if folder and "/" in folder and DISC_FOLDER.match(name):
        folder = folder.rsplit("/", 1)[0]
    return folder


@dataclass
class HealthState:
    """Per-album-folder cached health results, enabling O(dirty_folders) incremental updates."""
    by_folder: dict[str, dict] = field(default_factory=dict)


def _folder_entry(album: Album, has_folder_image: Callable[[str], bool],
                  matched_paths: set[str] | frozenset[str],
                  has_cue: Callable[[str], bool]) -> dict:
    img_cached: list[bool] = []

    def album_has_image(folder: str) -> bool:
        if folder != album.folder:
            return bool(has_folder_image(folder))
        if not img_cached:
            img_cached.append(bool(has_folder_image(folder)))
        return img_cached[0]

    issues = check_album(album, album_has_image, has_cue)
    is_album = album.is_album
    unmatched = 1 if (is_album and not any(p in matched_paths for p, _ in album.tracks)) else 0
    dup_key = _album_key(album) if is_album else None
    light = None
    if dup_key:  # keep a light copy (names only) for the duplicate check
        light = Album(album.folder, [(p, {"tags": {k: t["tags"].get(k, "") for k in ("album", "albumartist", "artist")}})
                                     for p, t in album.tracks[:3]])
        light.summary = album_summary(album, album_has_image, matched_paths)
    unmatched_meta = None
    if unmatched:
        unmatched_meta = {
            "folder": album.folder,
            "album": album.common("album") or album.folder.rsplit("/", 1)[-1] or "Library",
            "artist": album.common("albumartist") or album.common("artist"),
            "tracks": len(album.tracks),
        }
    return {"issues": issues, "tracks": len(album.tracks), "is_album": is_album,
            "unmatched": unmatched, "unmatched_meta": unmatched_meta, "dup_key": dup_key, "light": light}


def unmatched_albums(state: HealthState) -> list[dict]:
    """Unmatched album folders in alphabetical order, for the Library health bulk match queue."""
    items = [e["unmatched_meta"] for e in state.by_folder.values() if e.get("unmatched_meta")]
    items.sort(key=lambda x: x["folder"].casefold())
    return items


def build_state(tracks: Iterable[tuple[str, dict]], has_folder_image: Callable[[str], bool],
                matched_paths: set[str] | frozenset[str] = frozenset(), skip: Iterable[str] = (),
                has_cue: Callable[[str], bool] = lambda folder: False) -> HealthState:
    """Stream all tracks in path order and build a reusable per-folder ``HealthState``."""
    if isinstance(tracks, list):
        tracks = sorted(tracks, key=lambda x: x[0])
    skip_p = tuple(s.rstrip("/") + "/" for s in skip if s)
    state = HealthState()
    open_albums: dict[str, Album] = {}  # albums whose files may still come (nested folders interleave)

    for path, track in tracks:
        if is_special(path) or (skip_p and path.startswith(skip_p)):
            continue
        folder = _album_folder(path)
        for key in [k for k in open_albums if k and k != folder and not path.startswith(k + "/")]:
            alb = open_albums.pop(key)  # sorted input: this album's files are all behind us
            state.by_folder[alb.folder] = _folder_entry(alb, has_folder_image, matched_paths, has_cue)
        open_albums.setdefault(folder, Album(folder)).tracks.append((path, _slim(track)))
    for alb in open_albums.values():
        state.by_folder[alb.folder] = _folder_entry(alb, has_folder_image, matched_paths, has_cue)
    return state


def update_folders(state: HealthState, dirty_folders: Iterable[str],
                   tracks: Iterable[tuple[str, dict]], has_folder_image: Callable[[str], bool],
                   matched_paths: set[str] | frozenset[str] = frozenset(), skip: Iterable[str] = (),
                   has_cue: Callable[[str], bool] = lambda folder: False) -> None:
    """Recompute only ``dirty_folders`` inside ``state`` from their current indexed ``tracks``."""
    dirty = set(dirty_folders)
    if not dirty:
        return
    skip_p = tuple(s.rstrip("/") + "/" for s in skip if s)
    for folder in dirty:
        state.by_folder.pop(folder, None)
    grouped: dict[str, Album] = {}
    for path, track in tracks:
        if is_special(path) or (skip_p and path.startswith(skip_p)):
            continue
        folder = _album_folder(path)
        if folder not in dirty:
            continue
        grouped.setdefault(folder, Album(folder)).tracks.append((path, _slim(track)))
    for folder, alb in grouped.items():
        state.by_folder[folder] = _folder_entry(alb, has_folder_image, matched_paths, has_cue)


_CATEGORY_ORDER = {c: i for i, c in enumerate(CATEGORIES)}


def materialize(state: HealthState) -> dict:
    """Assemble the public health summary and sorted issue list from ``state``."""
    issues: list[dict] = []
    dupes: dict[tuple[str, str], list[Album]] = {}
    albums = folders = tracks = unmatched = 0
    for entry in state.by_folder.values():
        folders += 1
        tracks += entry["tracks"]
        if entry["is_album"]:
            albums += 1
            unmatched += entry["unmatched"]
        if entry["issues"]:
            issues.extend(entry["issues"])
        if entry["dup_key"] and entry["light"] is not None:
            dupes.setdefault(entry["dup_key"], []).append(entry["light"])
    issues.extend(_duplicate_issue(g) for g in dupes.values() if len(g) > 1)
    issues.sort(key=lambda i: (_CATEGORY_ORDER[i["category"]], i["folder"].casefold(), i["check"]))
    return {"albums": albums, "folders": folders, "tracks": tracks, "unmatched": unmatched, "issues": issues}


def run(tracks: Iterable[tuple[str, dict]], has_folder_image: Callable[[str], bool],
        matched_paths: set[str] | frozenset[str] = frozenset(), skip: Iterable[str] = (),
        has_cue: Callable[[str], bool] = lambda folder: False) -> dict:
    """Every issue (whatever the settings), plus a few numbers.

    Streams: ``tracks`` in path order (as the index gives them) is checked one album at a
    time, so a library of 100,000 tracks never sits in memory at once. A list is sorted first."""
    return materialize(build_state(tracks, has_folder_image, matched_paths, skip, has_cue))


def folder_has_image(root: Callable[[str], Path]) -> Callable[[str], bool]:
    """A cover file (cover.jpg, folder.png, front.webp...) in the album folder or a disc folder."""
    def check(folder: str) -> bool:
        try:
            top = root(folder)
            with os.scandir(top) as entries:
                subs = []
                for e in entries:
                    if not e.name.startswith(".") and os.path.splitext(e.name)[1].lower() in IMAGE_EXT and e.is_file():
                        return True
                    if e.is_dir() and DISC_FOLDER.match(e.name):
                        subs.append(e.path)
            for s in subs:
                with os.scandir(s) as entries:
                    if any(os.path.splitext(e.name)[1].lower() in IMAGE_EXT and e.is_file() for e in entries):
                        return True
        except OSError:
            pass
        return False
    return check


def folder_has_cue(root: Callable[[str], Path]) -> Callable[[str], bool]:
    """A .cue sheet in the album folder."""
    def check(folder: str) -> bool:
        try:
            with os.scandir(root(folder)) as entries:
                return any(e.is_file() and e.name.lower().endswith(".cue") for e in entries)
        except (OSError, ValueError):
            return False
    return check


class HealthStore:
    """Switched-off checks and ignored issues, saved to health.json."""

    def __init__(self, file: Path) -> None:
        self.file = file
        self.lock = threading.Lock()
        self.enabled = True  # the whole feature (off: no card, nothing is checked)
        self.disabled: set[str] = set()
        self.ignored: set[str] = set()
        try:
            data = json.loads(file.read_text("utf-8"))
            if isinstance(data, dict):
                self.enabled = data.get("enabled") is not False
                self.disabled = {c for c in data.get("disabled") or [] if c in BY_ID}
                self.ignored = {i for i in data.get("ignored") or [] if isinstance(i, str)}
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        with self.lock:
            atomic_write(self.file, json.dumps({"enabled": self.enabled, "disabled": sorted(self.disabled),
                                                "ignored": sorted(self.ignored)}))
