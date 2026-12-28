"""Playlist covers: a mosaic of the first albums inside, or a picture of your own.

The mosaic is four different covers in a square (a playlist with fewer than four shows its first one,
whole). A picture of your own is kept with the playlist itself, in the person's listening database: it's
in their backups, goes when the playlist goes, and never touches a music file. The web layer draws and
keeps the sizes (core/mixcovers.py ``CoverStore``, as for mixes).
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Iterable

SIZE = 1000  # px: the full cover
VERSION = 1  # bump when the drawing changes: every mosaic is drawn again
LOOK_AT = 300  # songs looked through for four different covers
MAX_PIXELS = 40_000_000  # a picture bigger than this isn't opened (the page sends 1000 × 1000)


class CoverError(ValueError):
    """That isn't a picture Codetta can use."""


def pick(songs: Iterable) -> list[tuple[str, str]]:
    """(path, cover hash) of the first songs with four different covers, from different albums."""
    out, albums, hashes = [], set(), set()
    for i, s in enumerate(songs):
        art = s.track.get("art")
        h = str((art or {}).get("hash") or "")
        if art and s.album_id not in albums and (not h or h not in hashes):
            albums.add(s.album_id)
            hashes.add(h)
            out.append((s.path, h))
        if len(out) == 4 or i >= LOOK_AT:
            break
    return out if len(out) == 4 else out[:1]


def key_of(picked: list[tuple[str, str]]) -> str:
    """A name for this mosaic: another one when the covers in it change."""
    return "pl" + hashlib.sha256(repr((VERSION, [h or p for p, h in picked])).encode()).hexdigest()[:20] if picked else ""


def _square(data: bytes, side: int):
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP", "GIF")) as src:
        if src.width * src.height > MAX_PIXELS:
            raise CoverError("That picture is too large.")
        return ImageOps.fit(ImageOps.exif_transpose(src).convert("RGB"), (side, side), Image.Resampling.LANCZOS)


def _jpeg(im) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88, optimize=True, progressive=True)
    return buf.getvalue()


def mosaic(covers: list[bytes]) -> bytes:
    """Four covers in a square, or one whole, as a JPEG. A damaged one is left out."""
    from PIL import Image

    half, tiles = SIZE // 2, []
    for data in covers:
        try:
            tiles.append(_square(data, SIZE if len(covers) < 4 else half))
        except Exception:  # noqa: BLE001
            continue
    if not tiles:
        raise CoverError("No covers to show")
    if len(tiles) < 4:
        return _jpeg(tiles[0].resize((SIZE, SIZE)))
    out = Image.new("RGB", (SIZE, SIZE))
    for i, im in enumerate(tiles[:4]):
        out.paste(im, ((i % 2) * half, (i // 2) * half))
    return _jpeg(out)


def own(data: bytes) -> bytes:
    """A picture someone chose, as a square JPEG: only its pixels are kept (nothing a photo says about
    where it was taken)."""
    try:
        return _jpeg(_square(data, SIZE))
    except CoverError:
        raise
    except Exception as exc:  # noqa: BLE001 - whatever Pillow makes of a file that isn't one
        raise CoverError("That isn't a picture Codetta can open. Try JPEG, PNG or WebP.") from exc
