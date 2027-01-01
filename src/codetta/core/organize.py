"""Organize: rename and move files into folders from their tags.

A *pattern* describes where a file belongs, relative to the music folder:

    {albumartist|artist}/{album}[ ({year})]/{disctrack} {title}

- ``{name}`` is a tag (or one of the extras below); ``{a|b}`` uses the first
  one that has a value.
- ``[...]`` is optional: it disappears when a tag inside it is empty, so
  ``{album}[ ({year})]`` gives "Abbey Road (1969)" or just "Abbey Road".
- ``/`` starts a new folder. The file extension is added automatically.
- ``$name(…)`` is a function (``$left({date},4)``, ``$swapprefix({albumartist})``…), the language
  ``core/patterns.py`` reads; patterns without one render exactly as they always have.

Extras: ``{track}`` ("01"), ``{disc}`` ("2"), ``{disctrack}`` ("01", or
"2-01" on multi-disc albums), ``{year}``, ``{ext}``/``{format}``, ``{filename}``
(the current name, without extension). Any other tag works by its name in
``core/tagmap.py`` (``{releasetype}``, ``{label}``, ``{catalognumber}``, …), and
a few other names people know from other taggers point to those (``ALIASES``).

Nothing here touches a file until ``apply_moves``; ``plan_moves`` only works
out where everything would go, and why something can't move. Moves never
overwrite: a name that's already taken is reported as a conflict. Undo records
every move (see ``undo_moves``).
"""

from __future__ import annotations

import errno
import json
import os
import re
import secrets
import shutil
import threading
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from codetta.core import patterns
from codetta.core.artistrules import ArtistRule, apply_tag_rules, folder_artist_for
from codetta.core.atomicwrite import atomic_write, rename_no_replace as _rename_no_replace
from codetta.core.library import LibraryPathError, is_special
from codetta.core.engine import SUPPORTED_EXTENSIONS, copy_details, file_lock
from codetta.core.patterns import PatternError
from codetta.core.tagmap import ID3_LEGACY_NUMBERS

PRESETS: tuple[tuple[str, str], ...] = (
    ("Artist / Album (Year) / 01 Title", "{albumartist|artist}/{album}[ ({year})]/{disctrack} {title}"),
    ("Artist / Album / 01 - Title", "{albumartist|artist}/{album}/{disctrack} - {title}"),
    ("Artist / Year - Album / 01. Title", "{albumartist|artist}/[{year} - ]{album}/{disctrack}. {title}"),
    ("Artist / Album / Artist - Title", "{albumartist|artist}/{album}/{disctrack} {artist} - {title}"),
)
DEFAULT_PATTERN = PRESETS[0][1]
MAX_PATTERN = 10_000  # room for a whole Picard naming script
MAX_COMPONENT_BYTES = 200  # most filesystems allow 255 bytes per name; leave room for " (2)"
# Values used when a pattern's tag is empty, so a file never lands in "/".
FALLBACKS = {"albumartist": "Unknown Artist", "artist": "Unknown Artist", "album": "Unknown Album"}
SIDECAR_SUFFIXES = (".lrc",)  # follow their audio file when renamed
# Stand-ins that aren't real names (MusicBrainz's "[unknown]", tags some rippers write): a pattern
# treats them as empty, so a file is never named "[unknown]" or filed under "Unknown".
PLACEHOLDERS = frozenset({"[unknown]", "[untitled]", "[no artist]", "unknown", "unknown artist", "unknown album",
                          "untitled", "no title", "<unknown>", "?"})
# Other names for a tag, as people write them coming from other taggers.
ALIASES = {"albumtype": "releasetype", "recordlabel": "label", "cataloguenumber": "catalognumber", "catno": "catalognumber",
           # MusicBrainz's disambiguation, under the names people know it by (beets: albumdisambig).
           "albumversion": "musicbrainz_albumcomment", "albumcomment": "musicbrainz_albumcomment",
           "albumdisambig": "musicbrainz_albumcomment",
           "albumartistcomment": "musicbrainz_albumartistcomment", "albumartistdisambig": "musicbrainz_albumartistcomment"}

_TOKEN = re.compile(r"\{([^{}]*)\}")
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')


def check_pattern(pattern: str) -> str:
    pattern = (pattern or "").strip().strip("/")
    if not pattern:
        raise PatternError("Choose a pattern first.")
    if len(pattern) > MAX_PATTERN:
        raise PatternError(f"The pattern is too long (max {MAX_PATTERN} characters).")
    parts = patterns.parse(pattern)
    if not patterns.tags_in(patterns.split_folders(parts)[-1]):
        raise PatternError("The file name part (after the last /) needs at least one tag, like {title}.")
    return pattern


def safe_name(text: str, limit: int = MAX_COMPONENT_BYTES) -> str:
    """One folder or file name that works on Linux, SMB shares, Windows and macOS."""
    text = unicodedata.normalize("NFC", text)
    text = " ".join(text.split())  # tabs, newlines, runs of spaces
    text = _UNSAFE.sub("_", text)
    text = text.strip().rstrip(".").strip()  # Windows drops trailing dots and spaces
    if text.startswith("."):
        text = "_" + text[1:]  # never a hidden file
    if text.startswith("@"):
        # "@inbox" / "@replaced" are Codetta's own folder shortcuts: a tag (say, from a
        # downloaded file) must never steer files there. A full-width ＠ looks the same.
        text = "\uff20" + text[1:]
    raw = text.encode("utf-8")
    if len(raw) > limit:
        text = raw[:limit].decode("utf-8", "ignore").rstrip(" .")
    return text or "_"


def _first(tags: dict[str, list[str]], key: str) -> str:
    for v in tags.get(key, []):
        if v.strip():
            return v.strip()
    return ""


def _number(value: str) -> int | None:
    m = re.match(r"^\s*(\d+)", value or "")
    return int(m.group(1)) if m else None


def _total(value: str) -> int | None:
    m = re.match(r"^\s*\d+\s*/\s*(\d+)", value or "")
    return int(m.group(1)) if m else None


def sound_of(meta) -> dict:
    """A file's sound, for Picard's %_bits_per_sample%, %_sample_rate%, %_bitrate%… (``TrackMetadata``)."""
    return {"bits": meta.bits_per_sample, "sample_rate": meta.sample_rate, "bitrate": meta.bitrate,
            "channels": meta.channels, "duration": meta.duration}


@dataclass
class Source:
    """One audio file and what the pattern needs to know about it."""

    rel: str
    tags: dict[str, list[str]]
    format: str = ""
    library: str = ""
    info: dict = field(default_factory=dict)  # the sound: bits, sample_rate, bitrate (bits a second), channels, duration
    hidden: dict = field(default_factory=dict)  # %_name% values left by tagger scripts
    kept: tuple | None = None  # what tagger scripts' $set_a and $set_s keep: (this album's, the run's)
    folder_artist: str = ""  # folder-only artist rule override (issue #70); tags on disk stay untouched

    def value(self, key: str, multi_disc: bool) -> str:
        key = key.strip().lower()
        key = ALIASES.get(key, key)
        stem, ext = os.path.splitext(self.rel.rsplit("/", 1)[-1])
        if key == "library":
            return self.library
        if key == "folder_artist":
            return self._hidden("_folder_artist", stem, ext) or self.value("albumartist", multi_disc)
        if key == "albumartist" and self.folder_artist:
            return self.folder_artist
        if key in ("totaldiscs", "disctotal"):
            n = self.disc_total()
            return str(n) if n else ("2" if multi_disc else "1")  # unknown: at least 2 on a multi-disc album
        if key in ("totaltracks", "tracktotal"):
            n = _total(self.number_tag("tracknumber")) or _number(self.number_tag("totaltracks") or self.number_tag("tracktotal"))
            return str(n) if n else ""
        if key.startswith("_"):
            return self._hidden(key, stem, ext)
        if key == "track":
            n = _number(self.number_tag("tracknumber"))
            return f"{n:02d}" if n is not None else ""
        if key == "disc":
            n = _number(self.number_tag("discnumber"))
            return str(n) if n is not None else ""
        if key == "disctrack":
            track = self.value("track", multi_disc)
            disc = self.value("disc", multi_disc)
            if not track:
                return ""
            return f"{disc}-{track}" if multi_disc and disc else track
        if key == "year":
            m = re.match(r"^\s*(\d{4})", _first(self.tags, "date") or _first(self.tags, "originaldate"))
            return m.group(1) if m else ""
        if key == "originalyear":
            m = re.match(r"^\s*(\d{4})", _first(self.tags, "originaldate"))
            return m.group(1) if m else ""
        if key in ("ext", "format"):
            return ext.lstrip(".").lower()
        if key == "filename":
            return stem
        value = self.number_tag(key) if key in ID3_LEGACY_NUMBERS else _first(self.tags, key)
        return "" if value.strip().casefold() in PLACEHOLDERS else value

    def number_tag(self, key: str) -> str:
        """A number tag, also reading the old ID3 TXXX copy when the standard field is empty."""
        return _first(self.tags, key) or _first(self.tags, f"id3_legacy_{key}")

    def disc_total(self) -> int | None:
        return (_total(self.number_tag("discnumber"))
                or _number(self.number_tag("totaldiscs")) or _number(self.number_tag("disctotal")))

    def _hidden(self, key: str, stem: str, ext: str) -> str:
        """Picard's file details: %_extension%, %_bits_per_sample%, %_sample_rate%, %_bitrate%… and the
        hidden variables tagger scripts set (%_category%)."""
        if key in self.hidden:
            return self.hidden[key]
        if key == "_folder_artist" and self.folder_artist:
            return self.folder_artist
        i = self.info
        if key == "_extension":
            return ext.lstrip(".").lower()
        if key == "_filename":
            return stem
        if key == "_dirname":
            return self.rel.rsplit("/", 2)[-2] if self.rel.count("/") else ""
        if key == "_bits_per_sample":
            return str(i["bits"]) if i.get("bits") else ""
        if key == "_sample_rate":
            return str(i["sample_rate"]) if i.get("sample_rate") else ""
        if key == "_bitrate":  # in kbps with one decimal, as Picard writes it ("320.0")
            return f"{i['bitrate'] / 1000:.1f}" if i.get("bitrate") else ""
        if key == "_channels":
            return str(i["channels"]) if i.get("channels") else ""
        if key == "_length":
            d = int(i.get("duration") or 0)
            return f"{d // 60}:{d % 60:02d}" if d else ""
        return ""  # one Codetta doesn't know (%_bitrate_mode%): empty, as for a missing tag

    def every(self, key: str, multi_disc: bool) -> str:
        """A %tag% (Picard): every value joined by "; ", and track and disc numbers without their
        totals ("3", not "3/12")."""
        key = key.strip().lower()
        key = ALIASES.get(key, key)
        if key == "folder_artist":
            return self.value("folder_artist", multi_disc)
        if key == "albumartist" and self.folder_artist:
            return self.folder_artist
        if key in ("tracknumber", "discnumber"):
            n = _number(self.number_tag(key))
            return str(n) if n is not None else ""
        if key.startswith("_") or key in ("totaldiscs", "disctotal", "totaltracks", "tracktotal", "library",
                                          "track", "disc", "disctrack", "year", "originalyear", "ext", "format", "filename"):
            return self.value(key, multi_disc)
        values = [v.strip() for v in self.tags.get(key, []) if v.strip() and v.strip().casefold() not in PLACEHOLDERS]
        return "; ".join(values)

    def placeable(self) -> bool:
        """Does it have an artist or an album to be filed under? (Not just placeholders.)"""
        return any(self.value(k, False) for k in ("albumartist", "artist", "album"))


def _token_value(src: Source, expr: str, multi_disc: bool) -> str:
    for alt in expr.split("|"):
        v = src.value(alt, multi_disc)
        if v:
            return v
    return ""


def render(pattern: str, src: Source, multi_disc: bool = False) -> str:
    """The library-relative path ``src`` would get (extension included)."""
    parts = patterns.parse(check_pattern(pattern))
    ext = os.path.splitext(src.rel)[1].lower()

    def lookup(expr: str) -> str:
        # A tag's own / or \ never makes a folder ("AC/DC"); a / written in the pattern does.
        return _token_value(src, expr, multi_disc).replace("/", "_").replace("\\", "_")

    def lookup_all(expr: str) -> str:
        for alt in expr.split("|"):
            v = src.every(alt, multi_disc)
            if v:
                return v.replace("/", "_").replace("\\", "_")
        return ""

    # No title: the file keeps its own name (in its new folder) instead of "03 03 - old name".
    keep_name = not _token_value(src, "title", multi_disc) and "title" in [
        t.split("|")[0].strip().lower() for t in patterns.tags_in(patterns.split_folders(patterns.settle(parts, lookup, lookup_all))[-1])]

    def fallback(expr: str) -> str:
        first_key = expr.split("|")[0].strip().lower()
        v = FALLBACKS.get(first_key, "")
        if not v and first_key == "title":
            v = src.value("filename", multi_disc)
        return v.replace("/", "_").replace("\\", "_")

    album, run = src.kept or (None, None)
    expanded_parts = patterns.evaluate(parts, lookup, fallback, lookup_all, album=album, session=run).split("/")
    if keep_name:
        expanded_parts[-1] = src.value("filename", multi_disc)
    folders = [safe_name(p) for p in expanded_parts[:-1] if p.strip()]
    name = safe_name(expanded_parts[-1], MAX_COMPONENT_BYTES - len(ext.encode()))
    return "/".join([*folders, name + ext])


def album_key(src: Source) -> tuple[str, str]:
    return (_first(src.tags, "albumartist") or _first(src.tags, "artist")).casefold(), _first(src.tags, "album").casefold()


def multi_disc_albums(sources: Iterable[Source]) -> set[tuple[str, str]]:
    """Albums (by album artist + album) that span more than one disc."""
    out = set()
    for s in sources:
        disc = s.number_tag("discnumber")
        if (_number(disc) or 1) > 1 or (s.disc_total() or 1) > 1:
            out.add(album_key(s))
    return out


def _organize_data(file: Path) -> dict:
    try:
        data = json.loads(file.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_pattern(file: Path) -> str:
    """The pattern saved in the config folder, or the default."""
    try:
        pattern = _organize_data(file).get("pattern")
        return check_pattern(pattern) if isinstance(pattern, str) else DEFAULT_PATTERN
    except (OSError, ValueError, AttributeError):
        return DEFAULT_PATTERN


def load_patterns(file: Path) -> tuple[str, dict[str, str]]:
    """The main pattern and any per-library patterns saved with it (library name -> pattern)."""
    data = _organize_data(file)
    try:
        raw = data.get("pattern")
        pattern = check_pattern(raw) if isinstance(raw, str) else DEFAULT_PATTERN
    except (ValueError, PatternError):
        pattern = DEFAULT_PATTERN
    libraries: dict[str, str] = {}
    raw_libraries = data.get("libraries")
    if isinstance(raw_libraries, dict):
        for name, value in raw_libraries.items():
            if isinstance(name, str) and name.strip() and isinstance(value, str) and value.strip():
                try:
                    libraries[name.strip()] = check_pattern(value)
                except PatternError:
                    continue
    return pattern, libraries


def save_pattern(file: Path, pattern: str, libraries: dict[str, str] | None = None) -> None:
    """Save the main pattern and (when ``libraries`` is given) the per-library patterns, keeping
    those already saved when it isn't."""
    pattern = check_pattern(pattern)
    if libraries is None:
        libraries = load_patterns(file)[1]
    clean: dict[str, str] = {}
    for name, value in libraries.items():
        name = (name or "").strip()
        if not name or not (value or "").strip():
            continue
        if len(name) > 300 or "/" in name or "\\" in name or name in (".", ".."):
            raise PatternError("A library name can't be empty or contain / or \\.")
        clean[name] = check_pattern(value)
    data: dict = {"pattern": pattern}
    if clean:
        data["libraries"] = clean
    atomic_write(file, json.dumps(data, indent=2))



# ---- Tagger scripts (Picard's): Settings → Library, run before naming and by "Run tagger scripts" ----

MAX_SCRIPTS = 20
MAX_SCRIPT = 10_000


def load_tagger_scripts(file: Path) -> list[dict]:
    """[{"name", "script", "on"}] as saved, skipping any that no longer parse."""
    import json

    try:
        items = json.loads(file.read_text("utf-8")).get("scripts") or []
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for it in items[:MAX_SCRIPTS]:
        if isinstance(it, dict) and isinstance(it.get("script"), str) and it["script"].strip():
            try:
                patterns.parse(it["script"])
            except PatternError:
                continue
            out.append({"name": str(it.get("name") or "Script")[:80], "script": it["script"][:MAX_SCRIPT], "on": it.get("on", True) is not False})
    return out


def save_tagger_scripts(file: Path, scripts: list[dict]) -> list[dict]:
    """Check each script (a mistake is named, nothing saved) and keep them, in order."""
    import json

    from codetta.core.atomicwrite import atomic_write

    if len(scripts) > MAX_SCRIPTS:
        raise PatternError(f"At most {MAX_SCRIPTS} tagger scripts.")
    out = []
    for i, it in enumerate(scripts, 1):
        name = (str(it.get("name") or "").strip() or f"Script {i}")[:80]
        script = str(it.get("script") or "")
        if not script.strip():
            continue
        if len(script) > MAX_SCRIPT:
            raise PatternError(f"“{name}” is too long (at most {MAX_SCRIPT:,} characters).")
        try:
            patterns.parse(script)
        except PatternError as exc:
            raise PatternError(f"“{name}”: {exc}") from None
        out.append({"name": name, "script": script, "on": it.get("on", True) is not False})
    atomic_write(file, json.dumps({"scripts": out}, indent=2, ensure_ascii=False))
    return out


def enabled_scripts(file: Path) -> list[str]:
    return [it["script"] for it in load_tagger_scripts(file) if it["on"]]


Root = Path | Callable[[str], Path]  # the music folder, or a resolver that also knows "@inbox/..."


def _at(root: Root, rel: str) -> Path:
    if callable(root):
        return root(rel)
    return root / rel if rel else root


def _is_top(folder: str, library_roots: set[str] | frozenset[str] = frozenset()) -> bool:
    """The music folder itself, a root alias like "@inbox", or a mounted/linked library root: never removed."""
    return folder == "" or ("/" not in folder and (is_special(folder) or folder in library_roots))

_NUMBERING = re.compile(r"^\s*\d{1,3}(?:[-.]\d{1,3})?(?:\s*[-.]\s*|\s+|_)")  # "02 ", "1-02 ", "02. ", "02 - "


def _song_key(stem: str) -> str:
    return " ".join(_NUMBERING.sub("", stem).casefold().split())


def _same_song_there(dst_path: Path, seen: dict[Path, dict[str, str]]) -> str | None:
    """A file already in ``dst_path``'s folder that is the same song in another format ("02 Dreams.flac"
    for "02 Dreams.mp3", or "1-02 Dreams.flac" with other numbering). Same-format files are never
    counted: two tracks can share a title ("Interlude")."""
    folder = dst_path.parent
    if folder not in seen:
        found: dict[str, str] = {}
        try:
            for e in os.scandir(folder):
                ext = os.path.splitext(e.name)[1].lower()
                if ext in SUPPORTED_EXTENSIONS and e.is_file():
                    found.setdefault(f"{_song_key(os.path.splitext(e.name)[0])}\0{ext}", e.name)
        except OSError:
            pass
        seen[folder] = found
    key, ext = _song_key(dst_path.stem), dst_path.suffix.lower()
    if not key:
        return None
    return next((name for k, name in seen[folder].items() if k.split("\0")[0] == key and k.split("\0")[1] != ext), None)


# --- Planning -------------------------------------------------------------------------------


@dataclass
class Move:
    src: str
    dst: str
    status: str  # "move", "same" (already there), "conflict", "error"
    reason: str = ""
    companions: list[tuple[str, str]] = field(default_factory=list)  # (src, dst) carried along

    def to_dict(self) -> dict:
        return {"src": self.src, "dst": self.dst, "status": self.status, "reason": self.reason,
                "companions": [{"src": a, "dst": b} for a, b in self.companions]}


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _has_audio(folder: Path, limit: int = 2000) -> bool:
    seen = 0
    for _dirpath, _dirs, files in os.walk(folder):
        for f in files:
            seen += 1
            if Path(f).suffix.lower() in SUPPORTED_EXTENSIONS or seen > limit:
                return True
    return False


def with_artist_rules(sources: list[Source], rules: list[ArtistRule]) -> list[Source]:
    """Apply enabled artist name rules in memory before naming (issue #70):
    ``tag`` rules rewrite ``albumartist``; ``folder`` rules set ``folder_artist`` / ``%_folder_artist%``
    without touching the tags written to disk."""
    if not rules:
        return sources
    out = []
    for s in sources:
        changes = apply_tag_rules(s.tags, rules)
        tags = {**s.tags, **changes} if changes else s.tags
        fa = folder_artist_for(tags, rules)
        out.append(replace(s, tags=tags, folder_artist=fa or s.folder_artist) if (changes or fa) else s)
    return out


def with_tagger_scripts(sources: list[Source], scripts: list[str]) -> list[Source]:
    """Each song as tagger scripts leave it, in memory (Picard runs them before its naming script): their
    tag changes, their %_hidden% values, and what $set_a keeps (shared by an album's songs) and $set_s
    (by the whole run). Nothing is written to the files here."""
    if not scripts:
        return sources
    run: dict = {}
    albums: dict[tuple[str, str], dict] = {}
    out = []
    for s in sources:
        album = albums.setdefault(album_key(s), {})
        stem, ext = os.path.splitext(s.rel.rsplit("/", 1)[-1])
        changes, hidden = patterns.run_tagger(scripts, s.tags, lambda k, s=s, stem=stem, ext=ext: s._hidden(k, stem, ext),
                                              album=album, session=run)
        tags = {k: v for k, v in s.tags.items() if changes.get(k, v) is not None}
        tags.update({k: v for k, v in changes.items() if v is not None})
        out.append(replace(s, tags=tags, hidden=hidden, kept=(album, run)))
    return out


def script_changes(scripts: list[str], src: Source, album: dict | None = None, session: dict | None = None) -> dict[str, list[str]]:
    """What tagger scripts change in one song's tags, to be written to it (Picard runs them before it
    saves): each changed tag's new values, [] for a tag they remove. ``album`` and ``session`` hold what
    $set_a and $set_s keep, shared by the caller between an album's songs and a run's."""
    if not scripts:
        return {}
    stem, ext = os.path.splitext(src.rel.rsplit("/", 1)[-1])
    changes, _ = patterns.run_tagger(scripts, src.tags, lambda k: src._hidden(k, stem, ext), album=album, session=session)
    out = {}
    for key, new in changes.items():
        new = list(new) if new is not None else []
        if new != list(src.tags.get(key) or []):
            out[key] = new
    return out


def _fold(name: str) -> str:
    """How a Mac or an SMB share sees a name: "Can" and "CAN" are one folder, however an accent is stored."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def _folders_as_they_are(root: Root, wanted: dict[str, str]) -> dict[str, str]:
    """``wanted`` (song -> new path) with each folder spelled as it already is on disk, so an album by
    "CAN" joins the "Can" folder instead of starting a second one (#66). A spelling that's there keeps
    itself. A folder still gets a new spelling when every song in it moves and none asks for the old one."""
    out: dict[str, str] = {}

    def empties(folder: str) -> bool:
        base, any_audio = _at(root, folder), False
        for dirpath, _, files in os.walk(base):
            for f in files:
                if os.path.splitext(f)[1].lower() in SUPPORTED_EXTENSIONS:
                    any_audio = True
                    if f"{folder}/{(Path(dirpath) / f).relative_to(base).as_posix()}" not in wanted:
                        return False
        return any_audio

    def settle(parent: str, items: list[tuple[str, list[str]]]) -> None:
        groups: dict[str, list[tuple[str, list[str]]]] = {}
        for rel, parts in items:
            if len(parts) == 1:
                out[rel] = f"{parent}{parts[0]}"
            else:
                groups.setdefault(_fold(parts[0]), []).append((rel, parts))
        if not groups:
            return
        there: dict[str, list[str]] = {}
        try:
            with os.scandir(_at(root, parent.rstrip("/"))) as entries:
                for e in entries:
                    if (key := _fold(e.name)) in groups and e.is_dir():
                        there.setdefault(key, []).append(e.name)
        except (OSError, LibraryPathError):
            pass  # a folder that isn't there yet
        for key, group in groups.items():
            names, asked = sorted(there.get(key, [])), Counter(parts[0] for _, parts in group)
            usual = asked.most_common(1)[0][0]
            if names and (len(names) > 1 or names[0] in asked or not empties(parent + names[0])):
                usual = names[0]
            into: dict[str, list[tuple[str, list[str]]]] = {}
            for rel, parts in group:
                into.setdefault(parts[0] if parts[0] in names else usual, []).append((rel, parts[1:]))
            for name, rest in into.items():
                settle(f"{parent}{name}/", rest)

    settle("", [(rel, dst.split("/")) for rel, dst in wanted.items()])
    return out


def plan_moves(root: Root, sources: list[Source], pattern: str,
               library_roots: Iterable[str] = (), scripts: list[str] = (),
               artist_rules: Iterable[ArtistRule] = (),
               library_patterns: dict[str, str] | None = None) -> list[Move]:
    """Where each file would go. Reads nothing but names; writes nothing.

    When ``library_roots`` lists mounted/linked sub-libraries inside the music folder (e.g.
    ``Library One``), files already inside one of them stay inside that library unless the pattern
    uses ``{library}`` or explicitly starts with a library name. ``library_patterns`` gives a library
    a pattern of its own (library name -> pattern), used for files inside it instead of ``pattern``.
    ``artist_rules`` and ``scripts`` run on each song first, as Picard does."""
    pattern = check_pattern(pattern)
    lib_patterns = {name: check_pattern(p) for name, p in (library_patterns or {}).items() if p}
    sources = with_artist_rules(sources, list(artist_rules))
    sources = with_tagger_scripts(sources, list(scripts))
    roots = set(library_roots)
    roots_cf = {r.casefold() for r in roots}
    multi = multi_disc_albums(sources)
    moves: list[Move] = []
    claimed: dict[str, str] = {}  # destination (case-folded) -> source that takes it
    folder_songs: dict[Path, dict[str, str]] = {}  # songs already in each destination folder
    pattern_info: dict[str, tuple[bool, bool, bool]] = {}  # pattern -> (needs names, has {library}, targets a root)

    def info(pat: str) -> tuple[bool, bool, bool]:
        if pat not in pattern_info:
            has_library = any(alt.strip().lower() == "library" for t in _TOKEN.findall(pat) for alt in t.split("|"))
            first = pat.split("/", 1)[0].strip()
            targets = first.casefold() in roots_cf if roots_cf else False
            needs = any(t.split("|")[0].strip().lower() in ("albumartist", "artist", "album", "folder_artist")
                        for t in _TOKEN.findall(pat))
            pattern_info[pat] = (needs, has_library, targets)
        return pattern_info[pat]
    wanted: dict[str, str] = {}
    unplaced: dict[str, Move] = {}
    for s in sources:
        src_lib = s.library
        if not src_lib and roots and "/" in s.rel:
            top = s.rel.split("/", 1)[0]
            if top in roots:
                src_lib = top
        chosen = lib_patterns.get(src_lib, pattern) if src_lib else pattern
        needs_names, has_library, targets_root = info(chosen)
        if needs_names and not s.placeable():
            unplaced[s.rel] = Move(s.rel, s.rel, "keep", "Not enough tags to place it (no artist or album), so it stays where it is")
            continue
        s_eff = s if s.library == src_lib else replace(s, library=src_lib)
        try:
            dst = render(chosen, s_eff, album_key(s_eff) in multi)
        except PatternError as exc:
            unplaced[s.rel] = Move(s.rel, s.rel, "error", str(exc))
            continue
        if src_lib and not has_library and not targets_root:
            dst = f"{src_lib}/{dst}"
        wanted[s.rel] = dst
    wanted = _folders_as_they_are(root, wanted)
    for s in sources:
        if s.rel in unplaced:
            moves.append(unplaced[s.rel])
            continue
        dst = wanted[s.rel]
        src_path, dst_path = _at(root, s.rel), _at(root, dst)
        if dst == s.rel:
            moves.append(Move(s.rel, dst, "same"))
            continue
        key = _fold(dst)  # SMB and macOS shares don't tell "a" from "A"
        if key in claimed:
            moves.append(Move(s.rel, dst, "conflict", f"Same new name as {claimed[key].rsplit('/', 1)[-1]}"))
            continue
        if os.path.lexists(dst_path) and not _same_file(src_path, dst_path):
            moves.append(Move(s.rel, dst, "conflict", "A different file already has that name"))
            continue
        twin = _same_song_there(dst_path, folder_songs)
        if twin:
            # "02 Dreams.mp3" next to "02 Dreams.flac" would be the same song twice in one album.
            moves.append(Move(s.rel, dst, "conflict", f"The same song is already there as {twin}"))
            continue
        claimed[key] = s.rel
        moves.append(Move(s.rel, dst, "move"))

    taken = {_fold(m.dst) for m in moves if m.status in ("move", "same")}
    # Sidecars (song.lrc) follow their audio file.
    for m in moves:
        if m.status != "move":
            continue
        src_stem = os.path.splitext(m.src)[0]
        dst_stem = os.path.splitext(m.dst)[0]
        for suffix in SIDECAR_SUFFIXES:
            side = _at(root, src_stem + suffix)
            new = dst_stem + suffix
            if side.is_file() and not os.path.lexists(_at(root, new)) and _fold(new) not in taken:
                m.companions.append((src_stem + suffix, new))
                taken.add(_fold(new))

    # The album's other files (cover.jpg, booklet.pdf, logs, scans/) move along
    # when every audio file in their folder goes to one new folder.
    by_folder: dict[str, list[Move]] = {}
    for m in moves:
        by_folder.setdefault(m.src.rsplit("/", 1)[0] if "/" in m.src else "", []).append(m)
    sidecars = {a for m in moves for a, _ in m.companions}
    for folder, group in by_folder.items():
        dests = {m.dst.rsplit("/", 1)[0] if "/" in m.dst else "" for m in group}
        if len(dests) != 1 or any(m.status != "move" for m in group) or _is_top(folder, roots):
            continue
        new_folder = dests.pop()
        if new_folder == folder:
            continue
        audio_here = {m.src for m in group}
        try:
            entries = list(os.scandir(_at(root, folder)))
        except OSError:
            continue
        audio_in_folder = {f"{folder}/{e.name}" for e in entries
                           if e.is_file() and Path(e.name).suffix.lower() in SUPPORTED_EXTENSIONS}
        if audio_in_folder - audio_here:
            continue  # some audio here isn't part of this move: leave the extras alone
        carrier = group[0]
        for e in sorted(entries, key=lambda e: e.name):
            rel = f"{folder}/{e.name}"
            if e.name.startswith(".") or rel in audio_here or rel in sidecars:
                continue
            if e.is_dir(follow_symlinks=False) and _has_audio(Path(e.path)):
                continue  # e.g. "CD2/": its own files move by themselves
            new = f"{new_folder}/{e.name}" if new_folder else e.name
            if os.path.lexists(_at(root, new)) or new.casefold() in taken:
                continue  # never overwrite; it just stays where it is
            carrier.companions.append((rel, new))
            taken.add(_fold(new))
    return moves


# --- Moving -----------------------------------------------------------------------------------

_move_lock = threading.Lock()  # one organize at a time: name checks and moves stay consistent


@dataclass
class MoveResult:
    src: str
    dst: str
    ok: bool
    error: str | None = None
    moved: list[tuple[str, str]] = field(default_factory=list)  # every (src, dst) actually moved


def _move_one(root: Root, src: str, dst: str) -> None:
    a, b = _at(root, src), _at(root, dst)
    if not os.path.lexists(a):
        raise FileNotFoundError("It's no longer there")
    if os.path.lexists(b) and not _same_file(a, b):
        raise FileExistsError("A different file already has that name")
    b.parent.mkdir(parents=True, exist_ok=True)
    try:
        if _same_file(a, b):
            os.rename(a, b)  # the same file under another case ("album" -> "Album")
        else:
            # Same filesystem: instant, and the file itself is never rewritten. Never a plain
            # rename, which would replace a file that took the name since the check above.
            _rename_no_replace(a, b)
    except FileExistsError:
        raise FileExistsError("A different file already has that name") from None
    except OSError as exc:
        if exc.errno != errno.EXDEV:  # another disk or mount (e.g. the inbox folder)
            raise
        _copy_then_remove(a, b)


def _copy_file(a: Path, b: Path) -> None:
    shutil.copyfile(a, b, follow_symlinks=False)
    copy_details(a, b)


def _copy_folder(a: Path, b: Path) -> None:
    b.mkdir()
    for entry in a.iterdir():
        (_copy_folder if entry.is_dir() and not entry.is_symlink() else _copy_file)(entry, b / entry.name)
    copy_details(a, b)  # last: filling it changes its time, and it may be read-only


def _copy_then_remove(a: Path, b: Path) -> None:
    """Move across disks: copy to a temporary name next to the target, check
    it, give it its real name, and only then delete the original."""
    # A short temporary name: the real one may already be at the 255-byte limit.
    tmp = b.with_name(f".codetta-move-{os.getpid()}-{secrets.token_hex(4)}{b.suffix[:16]}")
    try:
        if a.is_dir() and not a.is_symlink():
            _copy_folder(a, tmp)
            if sum(1 for _ in tmp.rglob("*")) != sum(1 for _ in a.rglob("*")):
                raise OSError("The copy came out incomplete")
        else:
            _copy_file(a, tmp)
            if tmp.stat().st_size != a.stat().st_size:
                raise OSError("The copy came out the wrong size")
        try:
            _rename_no_replace(tmp, b)  # fails if a file took the name while copying
        except FileExistsError:
            raise FileExistsError("A different file already has that name") from None
    except BaseException:
        if tmp.is_dir() and not tmp.is_symlink():
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            tmp.unlink(missing_ok=True)
        raise
    if a.is_dir() and not a.is_symlink():
        shutil.rmtree(a)
    else:
        a.unlink()


def remove_empty_dirs(root: Root, folders: Iterable[str], library_roots: Iterable[str] = (), keep: Iterable[str] = ()) -> None:
    """Remove folders a move left empty (and their empty parents), never the music folder, the inbox
    folder, or a mounted/linked library root themselves, nor the folders in ``keep``."""
    protected, kept = set(library_roots), set(keep)
    for folder in sorted(set(folders), key=lambda f: -f.count("/")):
        while folder not in kept and not _is_top(folder, protected):
            target = _at(root, folder)
            if "/" not in folder:
                try:
                    if target.is_symlink() or os.path.ismount(target):
                        break
                except OSError:
                    break
            try:
                target.rmdir()  # only succeeds when empty
            except OSError:
                break
            folder = folder.rsplit("/", 1)[0] if "/" in folder else ""


def apply_moves(root: Root, moves: list[Move], library_roots: Iterable[str] = (), keep: Iterable[str] = ()) -> list[MoveResult]:
    """Do the planned moves. Each file is moved on its own; one failure doesn't stop the rest. Folders
    left empty go, except those in ``keep``."""
    results = []
    left: list[str] = []
    with _move_lock:
        for m in moves:
            if m.status != "move":
                continue
            r = MoveResult(m.src, m.dst, ok=False)
            try:
                with file_lock(_at(root, m.src)):  # never while that file is being saved
                    _move_one(root, m.src, m.dst)
                r.ok = True
                r.moved.append((m.src, m.dst))
                left.append(m.src.rsplit("/", 1)[0] if "/" in m.src else "")
            except (OSError, LibraryPathError) as exc:  # e.g. "@inbox/…" once no inbox folder is set up
                r.error = exc.strerror if getattr(exc, "strerror", None) else str(exc)
            if r.ok:
                for a, b in m.companions:
                    try:
                        _move_one(root, a, b)
                        r.moved.append((a, b))
                        left.append(a.rsplit("/", 1)[0] if "/" in a else "")
                    except (OSError, LibraryPathError):
                        pass  # an extra that can't move stays where it is
            results.append(r)
        remove_empty_dirs(root, left, library_roots, keep)
    return results


def undo_moves(root: Root, moves: list[list[str]]) -> tuple[list[tuple[str, str, bool, str | None]], list[list[str]]]:
    """Move files back. Returns ([(original src, dst, ok, error)], moves done in reverse)."""
    report, reverse, left = [], [], []
    with _move_lock:
        for src, dst in reversed(moves):  # companions first, then their audio file, in reverse order
            try:
                if not os.path.lexists(_at(root, dst)):
                    raise FileNotFoundError("Moved or deleted since, so it was left alone")
                if os.path.lexists(_at(root, src)):
                    raise FileExistsError("Something else now has the old name, so it was left alone")
                with file_lock(_at(root, dst)):
                    _move_one(root, dst, src)
                reverse.append([dst, src])
                left.append(dst.rsplit("/", 1)[0] if "/" in dst else "")
                report.append((src, dst, True, None))
            except (OSError, LibraryPathError) as exc:
                report.append((src, dst, False, str(exc) if not getattr(exc, "strerror", None) else exc.strerror))
        remove_empty_dirs(root, left)
    reverse.reverse()
    return report, reverse



REPLACED_DAYS = 30  # like "Recently Deleted": an album an upgrade replaced is kept this long


def prune_replaced(folder: Path, days: int = REPLACED_DAYS, now: float | None = None) -> int:
    """Delete albums set aside by upgrades ("replaced/<YYYYmmdd-HHMMSS>/...") once
    they're older than ``days``. Only ever touches folders named like that. Returns
    how many were removed."""
    import shutil
    import time as _time
    from datetime import datetime as _dt

    now = _time.time() if now is None else now
    removed = 0
    try:
        entries = list(folder.iterdir())
    except OSError:
        return 0
    for entry in entries:
        try:
            when = _dt.strptime(entry.name, "%Y%m%d-%H%M%S").timestamp()
        except ValueError:
            continue  # not one of ours
        if entry.is_dir() and not entry.is_symlink() and now - when > days * 86400:
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
    return removed
