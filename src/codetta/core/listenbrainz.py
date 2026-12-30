"""ListenBrainz scrobbling: what you play in music apps (and Codetta's own player) is added to
your ListenBrainz listening history.

Opt-in twice: the ListenBrainz connection must be on, and you add your own user token (from
https://listenbrainz.org/settings/). The token lives in ``listenbrainz.json`` in the config
folder (owner-only) or ``CODETTA_LISTENBRAINZ_TOKEN``, and is never sent back to the page.

Sends happen on a background thread so apps never wait. A listen that can't be sent (no
network, ListenBrainz down) is kept in ``listenbrainz-pending.jsonl`` and sent with the next
successful one.

The server scrobbles go to is ListenBrainz itself unless the owner sets another ListenBrainz-API
server (Koito, say) in Settings → Listening, or with ``CODETTA_LISTENBRAINZ_URL`` (e.g.
``http://koito:8080``). History import and Popular songs always ask ListenBrainz itself.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable
from pathlib import Path

from codetta.core.addresses import address_problem, with_scheme
from codetta.core.atomicwrite import atomic_write

log = logging.getLogger("codetta")

DEFAULT_SERVER = "https://api.listenbrainz.org"
API = DEFAULT_SERVER + "/1"  # ListenBrainz's own API (public data and history import)
MAX_PENDING = 2000
BATCH = 100

Post = Callable[[str, dict, bytes | None], tuple[int, bytes]]  # (url, headers, body or None for GET) -> (status, body)


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would re-send the Authorization header (the token) to wherever it points: refuse."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirects)


def clean_server(url: str | None) -> str:
    """A ListenBrainz server address, tidied: http(s), no trailing slash, no /1 at the end. Blank means
    ListenBrainz itself. Raises ValueError with a message for people if it can't be one."""
    raw = (url or "").strip()
    if not raw:
        return ""
    cleaned = with_scheme(raw).rstrip("/")
    if cleaned.endswith("/1"):
        cleaned = cleaned[:-2].rstrip("/")
    problem = address_problem(cleaned)
    if problem == "port":
        raise ValueError("The port in the ListenBrainz server address should be a number, like :8080")
    if problem:
        raise ValueError("The ListenBrainz server address should look like https://api.listenbrainz.org or http://koito:8080")
    return cleaned


def api_root(server: str | None) -> str:
    """The API address for scrobbling: ListenBrainz's, or another ListenBrainz-API server's (the /1 is added)."""
    return (clean_server(server) or DEFAULT_SERVER) + "/1"


class ListenBrainzServer:
    """Which server scrobbles go to: ListenBrainz itself, or a ListenBrainz-API proxy (Koito, say).
    The owner's choice, kept in ``listenbrainz-server.json`` in the config folder; ``CODETTA_LISTENBRAINZ_URL``
    sets it from the environment and locks it."""

    def __init__(self, file: Path, env_url: str | None = None) -> None:
        self.file = file
        self.env_url: str | None = None
        if env_url and env_url.strip():
            try:
                self.env_url = clean_server(env_url) or None
            except ValueError as exc:
                log.warning("Ignoring CODETTA_LISTENBRAINZ_URL: %s", exc)
        self._url = ""
        try:
            data = json.loads(file.read_text("utf-8"))
            if isinstance(data, dict):
                self._url = clean_server(str(data.get("url") or ""))
        except (OSError, ValueError):
            self._url = ""

    @property
    def url(self) -> str:
        """The server address (no /1): ListenBrainz itself unless set."""
        return self.env_url or self._url or DEFAULT_SERVER

    @property
    def locked(self) -> bool:
        return self.env_url is not None

    def set(self, url: str) -> None:
        """Save the address ("" or ListenBrainz's own is it). Does nothing while CODETTA_LISTENBRAINZ_URL sets it."""
        if self.locked:
            return
        cleaned = clean_server(url)
        stored = "" if cleaned in ("", DEFAULT_SERVER) else cleaned
        atomic_write(self.file, json.dumps({"url": stored}), private=True)
        self._url = stored


def http_post(url: str, headers: dict, body: bytes | None, timeout: float = 10, limit: int = 100_000) -> tuple[int, bytes]:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("Only http:// and https:// addresses")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body is not None else "GET")
    try:
        with _OPENER.open(req, timeout=timeout) as resp:  # the server chosen above; no redirects
            return resp.status, resp.read(limit)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(10_000) if exc.fp else b""


def http_get(url: str, headers: dict, timeout: float = 30, limit: int = 100_000) -> tuple[int, bytes, dict]:
    """A page of data, asked for compressed (a page of listens is about a tenth the size that way).
    Also hands back the answer's headers, lowercase, for ListenBrainz's rate limit. ``limit`` caps
    what is kept after unpacking."""
    if not url.startswith(API + "/"):
        raise ValueError("Only api.listenbrainz.org")
    req = urllib.request.Request(url, headers={**headers, "Accept-Encoding": "gzip"}, method="GET")
    try:
        with _OPENER.open(req, timeout=timeout) as resp:  # fixed https host above, no redirects
            info = {k.lower(): v for k, v in resp.headers.items()}
            body = resp.read(limit)
            if info.get("content-encoding", "").lower() == "gzip":
                body = zlib.decompressobj(47).decompress(body, limit)
            return resp.status, body, info
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(10_000) if exc.fp else b"", {k.lower(): v for k, v in (exc.headers or {}).items()}


class ListenBrainzError(Exception):
    pass


class Scrobbler:
    def __init__(self, folder: Path, enabled: Callable[[], bool], env_token: str | None = None,
                 post: Post = http_post, version: str = "", server_url: Callable[[], str] | None = None) -> None:
        self.file = folder / "listenbrainz.json"
        self.server_url = server_url or (lambda: DEFAULT_SERVER)
        self.pending_file = folder / "listenbrainz-pending.jsonl"
        self.enabled = enabled
        self.env_token = (env_token or "").strip() or None
        self.post = post
        self.version = version
        self._token = ""
        self.user_name = ""
        self.last_error: str | None = None
        self.on_problem: Callable[[str | None], None] = lambda error: None  # the token stopped working, or None again
        self.sent = 0
        try:
            data = json.loads(self.file.read_text("utf-8"))
            self._token = str(data.get("token") or "")
            self.user_name = str(data.get("user_name") or "")
        except (OSError, ValueError, AttributeError):
            pass
        self._queue: queue.Queue = queue.Queue(maxsize=500)
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None

    # --- Settings --------------------------------------------------------------------------------

    @property
    def token(self) -> str:
        return self.env_token or self._token

    @property
    def locked(self) -> bool:
        return self.env_token is not None

    @property
    def ready(self) -> bool:
        return bool(self.token) and self.enabled()

    def set_token(self, token: str) -> None:
        if self.locked:
            return
        self._token = token.strip()
        self.user_name = ""
        self._save()

    def _save(self) -> None:
        atomic_write(self.file, json.dumps({"token": self._token, "user_name": self.user_name}), private=True)

    def _api(self) -> str:
        return api_root(self.server_url())

    def validate(self) -> str:
        """The ListenBrainz user name the token belongs to; ListenBrainzError if it's not valid."""
        if not self.token:
            raise ListenBrainzError("Add your ListenBrainz user token first.")
        try:
            status, body = self.post(f"{self._api()}/validate-token", {"Authorization": f"Token {self.token}"}, None)
        except (OSError, ValueError) as exc:
            raise ListenBrainzError(f"Couldn't reach ListenBrainz: {exc}") from exc
        data = _json(body)
        if status != 200 or not data.get("valid"):
            raise ListenBrainzError("ListenBrainz didn't accept that token. Copy it from listenbrainz.org → Settings.")
        self.user_name = str(data.get("user_name") or "")
        if not self.locked:
            self._save()
        return self.user_name

    # --- Listens ---------------------------------------------------------------------------------

    def now_playing(self, meta: dict, player: str = "") -> None:
        self._enqueue({"listen_type": "playing_now", "payload": [{"track_metadata": self._meta(meta, player)}]}, keep=False)

    def listened(self, meta: dict, when: float | None = None, player: str = "") -> None:
        listen = {"listened_at": int(when or time.time()), "track_metadata": self._meta(meta, player)}
        self._enqueue({"listen_type": "single", "payload": [listen]}, keep=True)

    def _meta(self, meta: dict, player: str) -> dict:
        info = {k: v for k, v in (
            ("recording_mbid", meta.get("recording_mbid")), ("release_mbid", meta.get("release_mbid")),
            ("artist_mbids", meta.get("artist_mbids") or None), ("tracknumber", meta.get("tracknumber")),
            ("duration_ms", int(meta["duration"] * 1000) if meta.get("duration") else None),
        ) if v}
        info.update({"submission_client": "Codetta", "submission_client_version": self.version,
                     "media_player": (player or "Codetta")[:100]})
        out = {"artist_name": meta.get("artist") or "Unknown artist", "track_name": meta.get("title") or "Unknown title",
               "additional_info": info}
        if meta.get("album"):
            out["release_name"] = meta["album"]
        return out

    def _enqueue(self, body: dict, keep: bool) -> None:
        if not self.ready:
            return  # connection off or no token: nothing leaves the server
        try:
            self._queue.put_nowait((body, keep))
        except queue.Full:
            if keep:
                self._keep([body])
            return
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, name="listenbrainz", daemon=True)
                self._worker.start()

    def _run(self) -> None:
        while True:
            try:
                body, keep = self._queue.get(timeout=30)
            except queue.Empty:
                return
            if self._send(body):
                if keep:
                    self.flush()
            elif keep:
                self._keep([body])

    def _send(self, body: dict) -> bool:
        """Sent, or refused as malformed (dropped, not retried forever)."""
        return self._submit(body) in (200, 400)

    def _submit(self, body: dict) -> int | None:
        """ListenBrainz's answer (200: taken), or None when it couldn't be asked."""
        if not self.ready:
            return None
        try:
            status, raw = self.post(f"{self._api()}/submit-listens", {"Authorization": f"Token {self.token}",
                                                                     "Content-Type": "application/json"},
                                    json.dumps(body).encode())
        except (OSError, ValueError) as exc:
            self.last_error = f"Couldn't reach ListenBrainz: {exc}"
            return None
        if status == 200:
            self.last_error = None
            self.sent += len(body.get("payload") or [])
            self.on_problem(None)
        else:
            self.last_error = f"ListenBrainz said {status}: {_json(raw).get('error', '')}".rstrip(": ")
            if status in (401, 403):  # the token was revoked or changed: only you can fix that (plays are kept)
                self.on_problem(self.last_error)
        return status

    # --- Listens that couldn't be sent yet ---------------------------------------------------------

    def _keep(self, bodies: list[dict]) -> None:
        listens = [x for b in bodies for x in b.get("payload") or []]
        with self._lock:
            try:
                lines = self.pending_file.read_text("utf-8").splitlines() if self.pending_file.exists() else []
                lines = (lines + [json.dumps(x) for x in listens])[-MAX_PENDING:]
                atomic_write(self.pending_file, "\n".join(lines) + "\n")
            except OSError:
                pass

    def pending(self) -> int:
        try:
            return sum(1 for line in self.pending_file.read_text("utf-8").splitlines() if line.strip())
        except OSError:
            return 0

    def flush(self) -> None:
        """Send listens kept from earlier failures (in batches; whatever fails stays kept)."""
        with self._lock:
            try:
                lines = [line for line in self.pending_file.read_text("utf-8").splitlines() if line.strip()]
            except OSError:
                return
            self.pending_file.unlink(missing_ok=True)
        listens = []
        for line in lines:
            try:
                listens.append(json.loads(line))
            except ValueError:
                continue
        for i in range(0, len(listens), BATCH):
            chunk = listens[i:i + BATCH]
            status = self._submit({"listen_type": "import", "payload": chunk})
            if status == 400 and len(chunk) > 1:
                # One malformed listen makes ListenBrainz refuse the whole batch: send them one at a
                # time, so only that one is dropped instead of up to a hundred good ones with it.
                for j, one in enumerate(chunk):
                    if not self._send({"listen_type": "import", "payload": [one]}):
                        self._keep([{"payload": chunk[j:] + listens[i + BATCH:]}])
                        return
            elif status not in (200, 400):
                self._keep([{"payload": listens[i:]}])
                return


def _json(raw: bytes) -> dict:
    try:
        data = json.loads(raw or b"{}")
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}
