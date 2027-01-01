"""Online metadata providers: the first step toward Codetta plugins.

A provider looks something up for one track and returns suggestions; it never
writes files. The user always sees a preview and decides. LRCLIB (lyrics) lives
here; MusicBrainz is in ``musicbrainz.py``. Each belongs to a *connection*
(see ``connections.py``) that is off until the user opts in.

Privacy: providers are only called when the user asks (a button press), and
only send what the lookup needs (artist, title, album, duration).
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import asdict, dataclass

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_LYRICS_CHARS = 100_000  # same cap as any tag value
TIMEOUT = 8


class ProviderError(Exception):
    """The provider couldn't be reached or answered with something unusable.

    ``transient``: worth trying again shortly (busy, timed out, connection dropped);
    ``retry_after``: seconds the service asked us to wait, if it said;
    ``code``: the service's own error number, if it gave one (AcoustID's 21 = "needs the user's key");
    ``status``: HTTP status code when the server answered with an HTTP error;
    ``timed_out``: True on HTTP 504 or a socket/read timeout (useful for stepping down heavy queries)."""

    def __init__(self, message: str, *, transient: bool = False, retry_after: float | None = None,
                 code: int | None = None, status: int | None = None, timed_out: bool = False) -> None:
        super().__init__(message)
        self.transient = transient
        self.retry_after = retry_after
        self.code = code
        self.status = status
        self.timed_out = timed_out


def _retry_after(exc: urllib.error.HTTPError) -> float | None:
    try:
        return max(0.0, float(exc.headers.get("Retry-After", "")))
    except (TypeError, ValueError, AttributeError):
        return None  # missing, or an HTTP date (not worth parsing: we cap the wait anyway)


@dataclass
class TrackQuery:
    artist: str
    title: str
    album: str = ""
    duration: float | None = None  # seconds


@dataclass
class LyricsResult:
    provider: str
    artist: str
    title: str
    album: str
    duration: float | None
    synced: str  # LRC text, or "" if the provider only has plain lyrics
    plain: str
    instrumental: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


# (url) -> parsed JSON or None for "not found". Replaceable in tests.
Fetcher = Callable[[str], object]


class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow redirects (the Cover Art Archive sends you to archive.org), but
    never from https down to plain http."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.full_url.startswith("https://") and not newurl.startswith("https://"):
            raise ProviderError("The service tried to redirect to an insecure address")
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not _same_host(req.full_url, newurl):
            # urllib copies every header to the new address; a token (Discogs) is for the service only.
            new.headers.pop("Authorization", None)
            new.unredirected_hdrs.pop("Authorization", None)
        return new


_opener = urllib.request.build_opener(_HttpsOnlyRedirects)


def _origin(url: str) -> tuple[str, str, int | None]:
    p = urllib.parse.urlsplit(url)
    return p.scheme.lower(), (p.hostname or "").lower(), p.port or {"http": 80, "https": 443}.get(p.scheme.lower())


def _same_host(a: str, b: str) -> bool:
    return _origin(a)[1] == _origin(b)[1]


class _SameServerRedirects(urllib.request.HTTPRedirectHandler):
    """For the admin's own servers (slskd, Lidarr, Jellyfin/Emby/Plex/Navidrome, AudioMuse):
    follow a redirect only within the same server, or from http up to https on the same host.

    urllib sends every header again to wherever a redirect points, API keys and tokens included,
    so a redirect to anywhere else (a misconfigured proxy, a server that was taken over) would hand
    them the key."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        (scheme, host, port), (new_scheme, new_host, new_port) = _origin(req.full_url), _origin(newurl)
        same = new_host == host and ((new_scheme, new_port) == (scheme, port) or (scheme, new_scheme) == ("http", "https"))
        if not same:
            raise urllib.error.URLError(f"it redirected to another address ({new_host or newurl}), "
                                        "and Codetta won't send its key there. Check the address in Settings")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


own_server_opener = urllib.request.build_opener(_SameServerRedirects)


def _named(service: str) -> str:
    """The service's name to start a sentence with: "The lyrics service", and MusicBrainz stays MusicBrainz."""
    return service[:1].upper() + service[1:]


def _decompress_gzip(raw: bytes, max_bytes: int, service: str) -> bytes:
    """Decompress a gzip response while enforcing ``max_bytes`` against oversized payloads."""
    try:
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        out = dec.decompress(raw, max_bytes + 1)
        if dec.unconsumed_tail:
            raise ProviderError(f"{_named(service)} sent an unexpectedly large answer")
        out += dec.flush()
    except zlib.error as exc:
        raise ProviderError(f"{_named(service)} sent a corrupt compressed answer", transient=True) from exc
    if len(out) > max_bytes:
        raise ProviderError(f"{_named(service)} sent an unexpectedly large answer")
    return out


def http_get(url: str, user_agent: str, *, accept: str = "application/json", max_bytes: int = MAX_RESPONSE_BYTES,
             service: str = "the lyrics service", allow_http: bool = False, timeout: float = TIMEOUT,
             headers: dict | None = None) -> bytes | None:
    """GET a provider URL, size- and time-limited. None means 404 (not found).

    Only https, unless ``allow_http`` (a self-hosted mirror the admin set up)."""
    if not (url.startswith("https://") or (allow_http and url.startswith("http://"))):
        raise ProviderError("Providers must use https")
    req_headers = {**(headers or {}), "User-Agent": user_agent, "Accept": accept}
    if not accept.startswith("image/") and "Accept-Encoding" not in req_headers:
        req_headers["Accept-Encoding"] = "gzip"
    req = urllib.request.Request(url, headers=req_headers)
    try:
        with _opener.open(req, timeout=timeout) as res:  # nosec B310: http(s) only, fixed provider hosts
            data = res.read(max_bytes + 1)
            encoding = (res.headers.get("Content-Encoding") or "").lower() if getattr(res, "headers", None) else ""
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        if exc.code in (429, 502, 503, 504):
            raise ProviderError(f"{_named(service)} is busy right now. Try again in a moment.",
                                transient=True, retry_after=_retry_after(exc),
                                status=exc.code, timed_out=exc.code == 504) from exc
        # A 500 is usually a hiccup that's gone a few seconds later: worth another try too.
        raise ProviderError(f"{_named(service)} answered with an error ({exc.code})",
                            transient=exc.code == 500, status=exc.code) from exc
    except TimeoutError as exc:
        raise ProviderError(f"Couldn't reach {service}. Is the server online?",
                            transient=True, timed_out=True) from exc
    except (urllib.error.URLError, OSError) as exc:
        is_timeout = isinstance(getattr(exc, "reason", None), TimeoutError) or "timed out" in str(exc).lower()
        raise ProviderError(f"Couldn't reach {service}. Is the server online?",
                            transient=True, timed_out=is_timeout) from exc
    if len(data) > max_bytes:
        raise ProviderError(f"{_named(service)} sent an unexpectedly large answer")
    if "gzip" in encoding:
        return _decompress_gzip(data, max_bytes, service)
    return data


def http_post_json(url: str, user_agent: str, form: dict[str, str], *, service: str,
                   max_bytes: int = MAX_RESPONSE_BYTES) -> object:
    """POST a form (gzip-compressed, which fingerprint services accept) and parse the JSON answer."""
    import gzip

    if not url.startswith("https://"):
        raise ProviderError("Providers must use https")
    body = gzip.compress(urllib.parse.urlencode(form).encode())
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "User-Agent": user_agent, "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded", "Content-Encoding": "gzip",
    })
    try:
        with _opener.open(req, timeout=TIMEOUT * 2) as res:  # nosec B310: fixed https provider URL
            data = res.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        try:  # AcoustID explains errors in its JSON body ("invalid API key", with its own number)
            err = json.loads(exc.read(10_000)).get("error", {})
            detail, code = err.get("message"), err.get("code")
        except (ValueError, AttributeError, OSError):
            detail, code = None, None
        if exc.code in (429, 503):
            raise ProviderError(f"{_named(service)} is busy right now. Try again in a moment.") from exc
        raise ProviderError(f"{_named(service)} answered with an error ({detail or exc.code})",
                            code=code if isinstance(code, int) else None) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"Couldn't reach {service}. Is the server online?") from exc
    if len(data) > max_bytes:
        raise ProviderError(f"{_named(service)} sent an unexpectedly large answer")
    try:
        return json.loads(data)
    except ValueError as exc:
        raise ProviderError(f"{_named(service)} sent something that isn't JSON") from exc


def http_send_json(url: str, user_agent: str, payload: object, *, service: str,
                   max_bytes: int = MAX_RESPONSE_BYTES) -> object:
    """POST a JSON body (ListenBrainz's lookups) and parse the JSON answer."""
    if not url.startswith("https://"):
        raise ProviderError("Providers must use https")
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers={
        "User-Agent": user_agent, "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with _opener.open(req, timeout=TIMEOUT) as res:  # nosec B310: fixed https provider URL
            data = res.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        if exc.code in (429, 503):
            raise ProviderError(f"{_named(service)} is busy right now. Try again in a moment.") from exc
        raise ProviderError(f"{_named(service)} answered with an error ({exc.code})") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"Couldn't reach {service}. Is the server online?") from exc
    if len(data) > max_bytes:
        raise ProviderError(f"{_named(service)} sent an unexpectedly large answer")
    try:
        return json.loads(data)
    except ValueError as exc:
        raise ProviderError(f"{_named(service)} sent something that isn't JSON") from exc


def http_get_json(url: str, user_agent: str, *, max_bytes: int = MAX_RESPONSE_BYTES,
                  service: str = "the lyrics service", allow_http: bool = False, timeout: float = TIMEOUT,
                  headers: dict | None = None) -> object:
    """GET a JSON document (None for 404). ``headers``: extra ones (a token that mustn't go in the address)."""
    data = http_get(url, user_agent, max_bytes=max_bytes, service=service, allow_http=allow_http, timeout=timeout,
                    headers=headers)
    if data is None:
        return None
    try:
        return json.loads(data)
    except ValueError as exc:
        raise ProviderError(f"{_named(service)} sent something that isn't JSON") from exc


class LRCLib:
    """https://lrclib.net: free, open, no account, plain and synced lyrics."""

    name = "LRCLIB"
    base = "https://lrclib.net/api"

    def __init__(self, fetch: Fetcher):
        self.fetch = fetch
        self._cache: OrderedDict[tuple, LyricsResult | None] = OrderedDict()
        self._lock = threading.Lock()

    def lyrics(self, q: TrackQuery) -> LyricsResult | None:
        key = (q.artist.casefold(), q.title.casefold(), q.album.casefold(), round(q.duration or 0))
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        result = self._lookup(q)
        with self._lock:
            self._cache[key] = result
            while len(self._cache) > 500:
                self._cache.popitem(last=False)
        return result

    def _lookup(self, q: TrackQuery) -> LyricsResult | None:
        params = {"artist_name": q.artist, "track_name": q.title}
        if q.album:
            params["album_name"] = q.album
        if q.duration:
            params["duration"] = str(round(q.duration))
        exact = self.fetch(f"{self.base}/get?{urllib.parse.urlencode(params)}")
        if isinstance(exact, dict) and (exact.get("syncedLyrics") or exact.get("plainLyrics") or exact.get("instrumental")):
            return self._result(exact)
        # No exact match (e.g. album or duration differ slightly): search, and
        # take the closest by duration among same-title results.
        found = self.fetch(f"{self.base}/search?{urllib.parse.urlencode({'artist_name': q.artist, 'track_name': q.title})}")
        candidates = [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []
        candidates = [r for r in candidates if r.get("syncedLyrics") or r.get("plainLyrics")]
        if not candidates:
            return None
        if q.duration:
            # Only versions within a few seconds of this file: synced lyrics from a
            # different edit (radio, extended) would be out of time.
            candidates = [r for r in candidates if abs((r.get("duration") or 0) - q.duration) <= 5]
            candidates.sort(key=lambda r: abs((r.get("duration") or 0) - q.duration))
            if not candidates:
                return None
        candidates.sort(key=lambda r: not r.get("syncedLyrics"))  # stable: closest synced, else closest
        return self._result(candidates[0])

    def _result(self, r: dict) -> LyricsResult:
        def text(key: str) -> str:
            value = r.get(key) or ""
            return value[:MAX_LYRICS_CHARS] if isinstance(value, str) else ""

        duration = r.get("duration")
        return LyricsResult(
            provider=self.name,
            artist=text("artistName"), title=text("trackName"), album=text("albumName"),
            duration=float(duration) if isinstance(duration, (int, float)) else None,
            synced=text("syncedLyrics").strip(), plain=text("plainLyrics").strip(),
            instrumental=bool(r.get("instrumental")),
        )
