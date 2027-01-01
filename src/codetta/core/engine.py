"""Core metadata engine: reads and writes tags on audio files.

Every supported format is opened through mutagen's "easy" interface, so tags
come back with the same friendly names regardless of format (``title``,
``artist``, ``albumartist``, ``tracknumber``, ...) instead of raw ID3 frame
IDs like ``TIT2`` or MP4 atoms like ``\\xa9nam``.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import tempfile
import threading
import weakref
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

import mutagen
from mutagen.aiff import AIFF
from mutagen.asf import ASF
from mutagen.dsdiff import DSDIFF
from mutagen.dsf import DSF
from mutagen.easymp4 import EasyMP4
from mutagen.flac import FLAC
from mutagen.mp3 import MP3, EasyMP3
from mutagen.monkeysaudio import MonkeysAudio
from mutagen.mp4 import MP4
from mutagen.musepack import Musepack
from mutagen.oggflac import OggFLAC
from mutagen.oggopus import OggOpus
from mutagen.oggspeex import OggSpeex
from mutagen.oggvorbis import OggVorbis
from mutagen.trueaudio import EasyTrueAudio, TrueAudio
from mutagen.wave import WAVE
from mutagen.wavpack import WavPack

# Importing tagmap registers the extra tag names (mood, label, engineer, ...)
# so every format shares one vocabulary.
from codetta.core.artwork import (
    Artwork,
    ArtworkError,
    parse_image,
    read_picture,
    write_picture,
)
from codetta.core.atomicwrite import fsync_dir
from codetta.core.tagmap import HIDDEN_ALIASES, ID3_FORMATS, is_tag_supported, tag_view, tidy_values

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "Artwork",
    "MetadataEngine",
    "MetadataError",
    "TagValue",
    "TrackMetadata",
    "UnsupportedFormatError",
    "is_tag_supported",
]

# File extensions Codetta will open. Anything else is rejected up front.
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({
    ".flac", ".mp3", ".m4a", ".ogg", ".opus",  # the original five
    ".wav", ".aif", ".aiff", ".aifc", ".dsf", ".tta", ".mp2",  # ID3 tags
    ".wv", ".wma", ".m4b", ".oga", ".spx",  # APEv2, ASF, audiobooks, Ogg FLAC, Speex
    ".ape", ".mpc", ".mp+", ".dff",  # Monkey's Audio and Musepack (APEv2), DSDIFF (ID3)
})

# The mutagen class detected from the file's contents -> Codetta's format name.
# Detection is by content (see _sniff_format), so a mislabelled file is still
# identified correctly.
_FORMAT_NAMES: dict[type, str] = {
    FLAC: "flac",
    EasyMP3: "mp3",
    EasyMP4: "m4a",
    OggVorbis: "ogg",
    OggOpus: "opus",
    OggFLAC: "oggflac",
    OggSpeex: "speex",
    WAVE: "wav",
    AIFF: "aiff",
    DSF: "dsf",
    EasyTrueAudio: "tta",
    WavPack: "wavpack",
    ASF: "wma",
    MonkeysAudio: "ape",
    Musepack: "mpc",
    DSDIFF: "dff",
}


def _format_of(audio) -> str:
    name = _FORMAT_NAMES[type(audio)]
    if name == "mp3" and getattr(audio.info, "layer", 3) == 2:
        return "mp2"  # MPEG layer II: same container and tags as MP3
    return name

# OGG/Opus (and some old files) store cover art inside a text field as a big
# base64 blob. It isn't a text tag, so it's hidden from ``tags`` and can't be
# overwritten as text. (Other formats keep pictures outside the tag list.)
COVER_ART_KEYS = frozenset({"metadata_block_picture", "coverart", "coverartmime"})


# A tag value as callers may pass it: one string, several strings, or None.
# None, "" and [] all mean "remove this tag".
TagValue = str | Iterable[str] | None


# One lock per file (by real path): two saves to the same file at the same
# moment (two devices, a double-tap) take turns, and the second one starts from
# the first one's result instead of overwriting it.
# Weak values: a lock stays registered while anyone holds it or is about to take it, and is
# forgotten by itself once nobody does, so this can't grow forever and two threads can never
# end up with different locks for the same file.
_file_locks: weakref.WeakValueDictionary[str, threading.Lock] = weakref.WeakValueDictionary()
_file_locks_guard = threading.Lock()


def file_lock(path: Path) -> threading.Lock:
    """The lock that guards writes to ``path`` (also taken when Codetta moves it)."""
    return _lock_for(Path(path))


def _lock_for(path: Path) -> threading.Lock:
    key = os.path.realpath(path)
    with _file_locks_guard:
        lock = _file_locks.get(key)
        if lock is None:
            lock = _file_locks[key] = threading.Lock()
        return lock


class MetadataError(Exception):
    """A file could not be read or written (e.g. it is corrupt or truncated)."""


class UnsupportedFormatError(MetadataError):
    """The file is not one of the audio formats Codetta handles."""


@dataclass(frozen=True)
class TrackMetadata:
    """Everything Codetta knows about one audio file."""

    path: Path
    format: str
    # Tag name -> list of values. Lists because most formats allow a tag to
    # appear more than once (e.g. two ``artist`` entries).
    tags: dict[str, list[str]] = field(default_factory=dict)
    duration: float | None = None  # seconds
    bitrate: int | None = None  # bits per second
    sample_rate: int | None = None  # Hz
    channels: int | None = None
    bits_per_sample: int | None = None  # bit depth (lossless formats; None for MP3, AAC, Opus…)
    codec: str | None = None  # what's inside an .m4a ("alac" or "mp4a.40.2", AAC) or a .wma ("Windows Media Audio 9 Lossless")
    # FLAC stores a checksum of the decoded audio: two files with the same one hold the same
    # recording, whatever their tags say (Library health uses it). None for other formats.
    audio_md5: str | None = None


class MetadataEngine:
    """Reads and writes tags on audio files."""

    def load_metadata(self, path: str | Path) -> TrackMetadata:
        """Read the tags and audio properties of ``path``.

        This only reads; the file is never modified.

        Raises:
            FileNotFoundError: ``path`` does not exist or is not a file.
            UnsupportedFormatError: the file is not a supported audio format.
            MetadataError: the file looks supported but could not be parsed.
        """
        path = Path(path)
        _check_file(path)
        return self._metadata(_open_audio(path), path)

    def load_with_artwork(self, path: str | Path) -> tuple[TrackMetadata, Artwork | None]:
        """The tags and audio properties, and the front cover (or first picture; None if there's none
        or it can't be read), opening the file once where the format allows. What the library index
        wants for every file: reading the two separately parsed each file three times."""
        path = Path(path)
        _check_file(path)
        audio = _open_audio(path)
        meta = self._metadata(audio, path)
        format_name = _format_of(audio)
        try:
            raw = _raw_of(audio, format_name, path)
            art = read_picture(raw, format_name)
        except Exception:  # noqa: BLE001 - a broken picture must not hide the track
            art = None
        return meta, art

    def _metadata(self, audio, path: Path) -> TrackMetadata:
        format_name = _format_of(audio)

        tags = {
            key.lower(): [str(value) for value in values]
            for key, values in tag_view(audio, format_name).items()
            if key.lower() not in COVER_ART_KEYS
        }
        for old_name in HIDDEN_ALIASES.get(format_name, {}):
            tags.pop(old_name, None)
        info = audio.info
        sample_rate = getattr(info, "sample_rate", None)
        channels = getattr(info, "channels", None)
        if format_name == "tta" and not channels:
            channels = _tta_channels(path)  # mutagen doesn't report it for TrueAudio
        if format_name == "opus":
            # Opus always decodes at 48 kHz; mutagen doesn't expose a rate for it.
            sample_rate = 48000
        return TrackMetadata(
            path=path,
            format=format_name,
            tags=dict(sorted(tags.items())),
            duration=getattr(info, "length", None) or None,
            bitrate=getattr(info, "bitrate", None) or None,
            sample_rate=sample_rate or None,
            channels=channels or None,
            bits_per_sample=getattr(info, "bits_per_sample", None) or None,
            codec=str(getattr(info, "codec", None) or getattr(info, "codec_name", None) or "") or None,
            audio_md5=f"{info.md5_signature:032x}" if getattr(info, "md5_signature", 0) else None,
        )

    def update_tags(self, path: str | Path, changes: Mapping[str, TagValue],
                    before: dict | None = None, batch: WriteBatch | None = None, *,
                    expected_tags: dict[str, list[str]] | None = None) -> TrackMetadata:
        """Apply ``changes`` to the tags of ``path`` and return the new metadata.

        ``changes`` maps tag names to new values. Tags not mentioned are left
        as they are. A value of ``None``, ``""`` or ``[]`` removes that tag::

            engine.update_tags("song.flac", {"title": "New Title",
                                             "artist": ["A", "B"],
                                             "comment": None})

        Safety: the original file is never edited in place. The changes are
        written to a temporary copy in the same folder, the copy is re-read to
        confirm the tags stuck, and only then does it replace the original in a
        single atomic step. If anything fails, the original is left untouched
        and the copy is deleted.

        Raises:
            FileNotFoundError: ``path`` does not exist or is not a file.
            UnsupportedFormatError: the file is not a supported audio format.
            MetadataError: the file is read-only, a tag name isn't valid for
                this format, or the write could not be completed or verified.
        """
        path = Path(path)
        # Read under the file's lock: a save that finished a moment ago is in ``before`` (for undo).
        with _lock_for(path):
            original = self.load_metadata(path)  # validates path and format
            if expected_tags is not None and original.tags != expected_tags:
                raise MetadataError("Tags changed while this action was running. Review the file and try again.")
            if before is not None:
                before["tags"] = original.tags  # the tags as they were (for undo), without reading the file twice
            normalized = {key.lower(): _normalize_value(value) for key, value in changes.items()}
            _check_changes(normalized)
            normalized = _tidy(original.format, normalized)
            if not normalized:
                return original

            verified: list[TrackMetadata] = []

            def write_and_verify(temp: Path) -> None:
                self._write_tags(temp, original.format, normalized)
                verified.append(self._verify_tags(temp, normalized))

            self._safe_write_locked(path, write_and_verify, batch)
            return replace(verified[0], path=path)

    def update_tags_and_artwork(self, path: str | Path, changes: Mapping[str, TagValue], image: bytes | None,
                                before: dict | None = None, batch: WriteBatch | None = None) -> tuple[TrackMetadata, Artwork | None]:
        """Tags and the cover in one safe write (one copy of the file instead of two): what
        matching an album does. ``image`` None removes the pictures. Both are verified on the
        copy before it replaces the original."""
        path = Path(path)
        try:
            art = parse_image(image) if image is not None else None
        except ArtworkError as exc:
            raise MetadataError(str(exc)) from exc
        with _lock_for(path):
            original = self.load_metadata(path)
            if before is not None:
                before["tags"] = original.tags
            normalized = {key.lower(): _normalize_value(value) for key, value in changes.items()}
            _check_changes(normalized)
            normalized = _tidy(original.format, normalized)

            def write_and_verify(temp: Path) -> None:
                if normalized:
                    self._write_tags(temp, original.format, normalized)
                try:
                    audio, format_name = _open_raw(temp)
                    write_picture(audio, format_name, art)
                    audio.save()
                    check, _ = _open_raw(temp)
                    after = read_picture(check, format_name)
                except (mutagen.MutagenError, ValueError, KeyError) as exc:
                    raise MetadataError(f"Could not save album art to {path}: {exc}") from exc
                if not (after is None if art is None else (after is not None and after.data == art.data)):
                    raise MetadataError("Album art did not save correctly")
                verified.append(self._verify_tags(temp, normalized))  # the same check a tag save makes

            verified: list[TrackMetadata] = []
            self._safe_write_locked(path, write_and_verify, batch)
            return replace(verified[0], path=path), art

    # --- Album art --------------------------------------------------------------

    def read_artwork(self, path: str | Path) -> Artwork | None:
        """The file's front cover (or first picture), or None if it has none."""
        path = Path(path)
        _check_file(path)
        audio, format_name = _open_raw(path)  # also checks it really is one of Codetta's formats
        return read_picture(audio, format_name)

    def update_artwork(self, path: str | Path, image: bytes | None, batch: WriteBatch | None = None,
                       after: dict | None = None) -> Artwork | None:
        """Embed ``image`` (JPEG or PNG bytes) as the album art, or remove all
        embedded pictures when ``image`` is None. Tags are left untouched.

        Uses the same temp-copy -> verify -> atomic swap as ``update_tags``.
        """
        path = Path(path)
        try:
            art = parse_image(image) if image is not None else None
        except ArtworkError as exc:
            raise MetadataError(str(exc)) from exc
        # The tags are read under the file's lock, so a tag save that just finished isn't
        # mistaken for this save changing them.
        with _lock_for(path):
            original = self.load_metadata(path)
            verified: list[TrackMetadata] = []

            def write_and_verify(temp: Path) -> None:
                try:
                    audio, format_name = _open_raw(temp)
                    write_picture(audio, format_name, art)
                    audio.save()
                    check, _ = _open_raw(temp)
                    read_back = read_picture(check, format_name)
                except (mutagen.MutagenError, ValueError, KeyError) as exc:
                    raise MetadataError(f"Could not save album art to {path}: {exc}") from exc
                saved_ok = read_back is None if art is None else (read_back is not None and read_back.data == art.data)
                if not saved_ok:
                    raise MetadataError("Album art did not save correctly")
                checked_meta = self.load_metadata(temp)
                if checked_meta.tags != original.tags:
                    raise MetadataError("Saving album art unexpectedly changed the tags")
                verified.append(checked_meta)

            self._safe_write_locked(path, write_and_verify, batch)
            if after is not None and verified:
                after["meta"] = replace(verified[0], path=path)
            return art

    # --- Safe writing -------------------------------------------------------------

    def batch(self) -> WriteBatch:
        """``with engine.batch() as b: engine.update_tags(p, changes, batch=b)`` for many files."""
        return WriteBatch()

    def _safe_write_locked(self, path: Path, write_and_verify: Callable[[Path], None], batch: WriteBatch | None = None) -> None:
        """Run ``write_and_verify`` on a temp copy of ``path``, then swap it in. The caller holds
        ``path``'s lock, taken before it read the file, so nothing changes it in between.

        The original is never edited in place. If anything fails, it is left
        untouched and the copy is deleted. In a ``batch``, the folder's own flush
        (which makes the swap permanent) happens once per folder when the batch ends.
        """
        # If ``path`` is a symlink, edit the file it points to. Otherwise the
        # swap below would replace the link itself with a regular file.
        target = Path(os.path.realpath(path))
        if not os.access(target, os.W_OK):
            raise MetadataError(f"File is read-only: {path}")

        temp_path = None
        try:
            try:
                fd, temp_name = tempfile.mkstemp(
                    prefix=".codetta-", suffix=target.suffix, dir=target.parent
                )
            except PermissionError:
                # Named by the path it was asked for, not where a link leads: that's the one people know.
                raise MetadataError(f"Can't save here: the folder is read-only for Codetta ({Path(path).parent})") from None
            except OSError as exc:
                raise MetadataError(f"Cannot write to folder {Path(path).parent}: {exc.strerror or exc}") from exc
            os.close(fd)
            temp_path = Path(temp_name)
            _fast_copy(target, temp_path)  # CoW reflink where available, else an ordinary copy (with permissions)
            _copy_ownership(target, temp_path)

            write_and_verify(temp_path)

            with open(temp_path, "rb") as f:
                os.fsync(f.fileno())  # make sure it's on disk before the swap
            # Atomic: the original is never half-written. This also gives the
            # file a new identity, so any hard-linked copy (e.g. a torrent
            # client still seeding it) keeps the original bytes.
            os.replace(temp_path, target)
            temp_path = None
            if batch is not None:
                batch.add(target.parent)  # flushed once per folder when the batch ends
            else:
                fsync_dir(target.parent)  # and the new name too, so a power cut can't undo the swap
        except OSError as exc:
            raise MetadataError(f"Could not write to {path}: {exc}") from exc
        finally:
            if temp_path is not None:
                with contextlib.suppress(OSError):
                    temp_path.unlink()

    def _write_tags(self, path: Path, format_name: str, changes: dict[str, list[str]]) -> None:
        key = None
        try:
            audio = _open_audio(path)
            tags = tag_view(audio, format_name, create=True)
            for key, values in changes.items():
                if values:
                    tags[key] = values
                elif key in tags:
                    del tags[key]
            key = None
            audio.save()
        except (KeyError, ValueError) as exc:
            if key is not None and not str(exc).strip("'\" "):  # mutagen often says nothing about which tag
                raise MetadataError(f"A {format_name} file can't have a tag called '{key}'") from exc
            raise MetadataError(
                f"Invalid tag for a {format_name} file: {exc}"
            ) from exc
        except mutagen.MutagenError as exc:
            raise MetadataError(f"Could not save tags to {path}: {exc}") from exc

    def _verify_tags(self, path: Path, changes: dict[str, list[str]]) -> TrackMetadata:
        meta = self.load_metadata(path)
        written = meta.tags
        for key, values in changes.items():
            if written.get(key, []) != values:
                if key == "genre" and meta.format in ID3_FORMATS and any(_ID3_GENRE_CODE.fullmatch(v) for v in values):
                    raise MetadataError(
                        f"{meta.format.upper()} tags read a genre that's only a number as one of the old "
                        f"numbered genres, so {values[0]!r} would become {written.get(key, ['?'])[0]!r}. "
                        "Add a word to it (for example \"Genre 0\")."
                    )
                if key == "genre" and meta.format in ID3_FORMATS and any(re.match(r"\(\(|\(\d+\)", v) for v in values):
                    raise MetadataError(
                        f"{meta.format.upper()} tags read a genre starting with “((” or a number in brackets "
                        f"(“(17)”) as one of the old numbered genres, so {values[0]!r} would become "
                        f"{written.get(key, ['?'])[0]!r}. Start it differently (for example without the brackets)."
                    )
                raise MetadataError(
                    f"Tag '{key}' did not save correctly "
                    f"(wanted {values!r}, file has {written.get(key, [])!r})"
                )
        return meta


# ID3 reads a genre that is only a number (or "(17)", "RX", "CR") as a numbered genre.
_ID3_GENRE_CODE = re.compile(r"\(?(\d+|RX|CR)\)?")


def _tidy(format_name: str, changes: dict[str, list[str]]) -> dict[str, list[str]]:
    """``changes`` as this format keeps them ("01" as "1" in an M4A), or MetadataError with what it can't keep."""
    try:
        return {key: tidy_values(format_name, key, values) for key, values in changes.items()}
    except ValueError as exc:
        raise MetadataError(str(exc)) from None


def _open_audio(path: Path):
    """Open ``path`` with mutagen, choosing the format from the file's bytes.

    mutagen on its own trusts the extension over the contents, so an MP3
    renamed to ``.flac`` would fail to open. Sniffing the header first avoids
    that, and also guarantees only Codetta's own formats are ever tried.
    """
    try:
        kind = _sniff_format(path)
        options = [kind] if kind else list(_FORMAT_NAMES)
        audio = mutagen.File(path, options=options)
    except (mutagen.MutagenError, OSError) as exc:
        raise MetadataError(f"Could not read {path}: {exc}") from exc
    if audio is None or type(audio) not in _FORMAT_NAMES:
        try:
            empty = path.stat().st_size == 0
        except OSError:
            empty = False
        if empty:  # a copy or download that made the file and never filled it: say that, not "wrong format"
            raise MetadataError(f"This file is empty (0 bytes), so it didn't finish copying or downloading: {path}")
        raise UnsupportedFormatError(f"Not a recognised audio file: {path}")
    return audio


def _open_raw(path: Path):
    """Open ``path`` with mutagen's full (non-"easy") classes, for pictures.

    Returns (audio, format_name).
    """
    audio = _open_audio(path)
    format_name = _format_of(audio)
    return _raw_of(audio, format_name, path), format_name


def _raw_of(audio, format_name: str, path: Path):
    """``audio`` as the class pictures are read from: itself, or (formats opened through mutagen's
    "easy" classes) the file opened again with the full one."""
    raw_class = {"mp3": MP3, "mp2": MP3, "m4a": MP4, "tta": TrueAudio}.get(format_name)
    if raw_class is None:
        return audio
    try:
        return raw_class(path)
    except (mutagen.MutagenError, OSError) as exc:
        raise MetadataError(f"Could not read {path}: {exc}") from exc


def _check_file(path: Path) -> None:
    """``path`` is a file with one of Codetta's extensions, or the error that says which it isn't."""
    if not path.is_file():
        raise FileNotFoundError(f"No such audio file: {path}")
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise UnsupportedFormatError(f"Unsupported file type '{path.suffix}': {path}")


def _sniff_format(path: Path) -> type | None:
    """Identify the audio format from the first bytes of the file, or None."""
    with open(path, "rb") as f:
        head = f.read(64)
        if head.startswith(b"ID3") and len(head) >= 10:
            # Skip an ID3 tag (normally MP3; sometimes stuck on a FLAC or TTA).
            size = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
            f.seek(10 + size)
            after = f.read(4)
            return {b"fLaC": FLAC, b"TTA1": EasyTrueAudio}.get(after, EasyMP3)
    if head.startswith(b"fLaC"):
        return FLAC
    if head.startswith(b"OggS"):
        if b"OpusHead" in head:
            return OggOpus
        if b"\x01vorbis" in head:
            return OggVorbis
        if b"\x7fFLAC" in head:
            return OggFLAC
        if b"Speex   " in head:
            return OggSpeex
        return None
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return WAVE
    if head[:4] == b"FORM" and head[8:12] in (b"AIFF", b"AIFC"):
        return AIFF
    if head.startswith(b"DSD "):
        return DSF
    if head.startswith(b"TTA1"):
        return EasyTrueAudio
    if head.startswith(b"wvpk"):
        return WavPack
    if head.startswith(b"MAC "):
        return MonkeysAudio
    if head.startswith((b"MPCK", b"MP+")):  # Musepack SV8, SV7
        return Musepack
    if head[:4] == b"FRM8" and head[12:16] == b"DSD ":
        return DSDIFF
    if head.startswith(b"\x30\x26\xb2\x75\x8e\x66\xcf\x11"):  # ASF header GUID
        return ASF
    if head[4:8] == b"ftyp":
        return EasyMP4
    if len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0:
        return EasyMP3  # MPEG audio frame with no ID3 tag
    return None


def _tta_channels(path: Path) -> int | None:
    """Channel count from a TrueAudio header ("TTA1", format, channels, ...)."""
    try:
        with open(path, "rb") as f:
            head = f.read(10)
            if head.startswith(b"ID3") and len(head) == 10:
                f.seek(10 + ((head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]))
                head = f.read(10)
            if head.startswith(b"TTA1") and len(head) >= 8:
                return int.from_bytes(head[6:8], "little") or None
    except OSError:
        pass
    return None


MAX_TAG_VALUE_CHARS = 100_000  # plenty for long (synced) lyrics; keeps responses bounded
MAX_TAG_KEYS = 200


def _check_changes(changes: dict[str, list[str]]) -> None:
    """Reject changes that can't be stored safely, before touching the file."""
    if len(changes) > MAX_TAG_KEYS:
        raise MetadataError(f"Too many tags in one change (max {MAX_TAG_KEYS})")
    for key, values in changes.items():
        if len(key) > 200:
            raise MetadataError("Tag name is too long")
        if sum(len(v) for v in values) > MAX_TAG_VALUE_CHARS:
            raise MetadataError(f"Tag '{key}' is too long (max {MAX_TAG_VALUE_CHARS:,} characters)")
        if key in COVER_ART_KEYS:
            raise MetadataError(f"'{key}' holds cover art and can't be edited as text")
        if any("\x00" in v for v in values):
            raise MetadataError(f"Tag '{key}' contains a null character, which can't be stored")


def _normalize_value(value: TagValue) -> list[str]:
    """Turn a caller's tag value into a list of strings ([] means remove)."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    values = [str(v) for v in value]
    return [] if all(v == "" for v in values) else values


class WriteBatch:
    """Many safe writes in a row. Each file's data still reaches the disk before its swap, so a
    file is always either its old self or its new self; only the folder flush that makes the
    swaps permanent is done once per folder, when the batch ends (even if something failed).
    On a hard drive or SD card that flush costs as much as the file's own."""

    def __init__(self) -> None:
        self._folders: set[Path] = set()
        self._lock = threading.Lock()

    def add(self, folder: Path) -> None:
        with self._lock:
            self._folders.add(folder)

    def flush(self) -> None:
        with self._lock:
            folders, self._folders = self._folders, set()
        for folder in folders:
            fsync_dir(folder)

    def __enter__(self) -> WriteBatch:
        return self

    def __exit__(self, *exc) -> None:
        self.flush()


_no_reflink_devs: set[int] = set()


def copy_details(source: Path, dest: Path) -> None:
    """Give ``dest`` the permissions, times and extended attributes of ``source``. Some network and cloud
    mounts (rclone, FUSE) answer anything about extended attributes with an error: those are left out."""
    try:
        shutil.copystat(source, dest, follow_symlinks=False)
    except OSError:
        if dest.is_symlink():
            return  # a copied link has nothing more worth keeping
        st = source.stat()
        shutil.copymode(source, dest)
        os.utime(dest, ns=(st.st_atime_ns, st.st_mtime_ns))


def _fast_copy(source: Path, dest: Path) -> None:
    """Copy ``source`` to ``dest`` using a copy-on-write reflink when the filesystem supports it
    (Btrfs, XFS, bcachefs on Linux), and an ordinary copy elsewhere. Its details come along."""
    if os.name == "posix":
        dev = None
        try:
            dev = source.stat().st_dev
        except OSError:
            pass
        if dev is not None and dev not in _no_reflink_devs:
            try:
                import fcntl
                with open(source, "rb") as sf, open(dest, "wb") as df:
                    fcntl.ioctl(df.fileno(), 0x40049409, sf.fileno())  # Linux FICLONE
            except (ImportError, OSError):
                if len(_no_reflink_devs) < 64:
                    _no_reflink_devs.add(dev)
            else:
                copy_details(source, dest)
                return
    shutil.copyfile(source, dest)
    copy_details(source, dest)


def _copy_ownership(source: Path, dest: Path) -> None:
    """Give ``dest`` the same owner/group as ``source`` where permitted.

    Matters when Codetta runs as root in Docker: without this, edited files would
    end up owned by root instead of the user who owns the music library.
    """
    st = source.stat()
    with contextlib.suppress(PermissionError, AttributeError):
        os.chown(dest, st.st_uid, st.st_gid)
