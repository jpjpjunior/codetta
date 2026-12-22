"""Single sign-on with OpenID Connect: Authentik, Authelia, Keycloak, Pocket ID, Zitadel, Kanidm and
anything else that speaks it. Set up with ``CODETTA_OIDC_*`` (see docs/configuration.md); the sign-in
screen then shows "Sign in with …" next to the password form, which keeps working as a way back in.

The flow is the usual authorization code one, with PKCE and a nonce:

1. ``begin`` makes a state, a nonce and a PKCE verifier, remembers them for ten minutes, and returns
   the provider's sign-in address. The state also goes into a cookie, so the answer has to come
   back to the same browser that asked (no one can sign you in as them).
2. The provider sends the browser back with a code; ``finish`` swaps it for tokens at the token
   endpoint, checks the ID token's issuer, audience, expiry and nonce, and adds what the userinfo
   endpoint says (groups often live only there).

The ID token's signature isn't checked: it comes straight from the token endpoint, over the
connection Codetta opened and with the client secret, which OpenID Connect Core 3.1.3.7 (6) allows in
place of the signature. That keeps this to the standard library (no RSA/JWK code to carry).

Who the person is in Codetta (owner, listener, or a new listener) is decided in web/app.py.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

PENDING_SECONDS = 600  # a sign-in started but not finished is forgotten after this
MAX_PENDING = 500  # bounded: an endless stream of "start" clicks can't fill memory
DISCOVERY_SECONDS = 3600  # re-read the provider's settings this often
LIMIT = 1_000_000  # the most of a provider's answer that's read

Http = Callable[[str, str, dict, bytes | None], tuple[int, bytes]]  # (method, url, headers, body) -> (status, body)


class OidcError(Exception):
    """Something the person can be shown: the sign-in didn't work, and why."""


@dataclass(frozen=True)
class OidcConfig:
    issuer: str
    client_id: str
    client_secret: str
    name: str = "SSO"  # the button says "Sign in with {name}"
    scopes: str = ""  # empty: openid profile email, plus groups when the provider lists it (Keycloak refuses it)
    username_claim: str = "preferred_username"
    group: str = ""  # if set, only people in this group get in
    admin_group: str = ""  # if set, people in this group manage the library (each as themselves), and only they can sign in as the owner
    new_people: bool = True  # someone with no Codetta account yet becomes a listener
    redirect_uri: str = ""  # empty: worked out from the address the page was opened at

    @classmethod
    def from_env(cls, env: Callable[[str], str | None]) -> OidcConfig | None:
        get = lambda k: (env(k) or "").strip()  # noqa: E731
        issuer, client_id = get("OIDC_ISSUER"), get("OIDC_CLIENT_ID")
        if not issuer or not client_id:
            return None
        return cls(
            issuer=issuer.rstrip("/"),
            client_id=client_id,
            client_secret=get("OIDC_CLIENT_SECRET"),
            name=get("OIDC_NAME") or "SSO",
            scopes=get("OIDC_SCOPES"),
            username_claim=get("OIDC_USERNAME_CLAIM") or cls.username_claim,
            group=get("OIDC_GROUP"),
            admin_group=get("OIDC_ADMIN_GROUP"),
            new_people=get("OIDC_NEW_PEOPLE").lower() not in ("off", "false", "0", "no"),
            redirect_uri=get("OIDC_REDIRECT_URI"),
        )


def http_request(method: str, url: str, headers: dict, body: bytes | None, timeout: float = 10) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": "Codetta", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - the owner's own provider
            return resp.status, resp.read(LIMIT)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(10_000) if exc.fp else b""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _claims_of(id_token: str) -> dict:
    try:
        payload = id_token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError, TypeError) as exc:
        raise OidcError("The sign-in provider sent an ID token Codetta can't read.") from exc
    if not isinstance(data, dict):
        raise OidcError("The sign-in provider sent an ID token Codetta can't read.")
    return data


def groups_of(claims: dict) -> set[str]:
    """The person's groups, compared without case and without Keycloak's leading "/"."""
    raw = claims.get("groups")
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return set()
    return {g.strip().lstrip("/").casefold() for g in raw if isinstance(g, str) and g.strip()}


def in_group(claims: dict, group: str) -> bool:
    return bool(group) and group.strip().lstrip("/").casefold() in groups_of(claims)


class Oidc:
    def __init__(self, config: OidcConfig, http: Http = http_request, now: Callable[[], float] = time.time) -> None:
        self.config = config
        self.http = http
        self.now = now
        self._lock = threading.Lock()
        self._pending: dict[str, dict] = {}
        self._discovery: dict | None = None
        self._discovered_at = 0.0

    def _json(self, method: str, url: str, headers: dict, body: bytes | None, what: str) -> dict:
        try:
            status, raw = self.http(method, url, headers, body)
        except (OSError, ValueError) as exc:
            raise OidcError(f"Codetta couldn't reach the sign-in provider ({what}): {exc}") from exc
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise OidcError(f"The sign-in provider's answer ({what}, status {status}) wasn't what Codetta expected.")
        if status != 200:
            detail = data.get("error_description") or data.get("error") or f"status {status}"
            raise OidcError(f"The sign-in provider said no ({what}): {detail}")
        return data

    def discovery(self) -> dict:
        with self._lock:
            if self._discovery is not None and self.now() - self._discovered_at < DISCOVERY_SECONDS:
                return self._discovery
        data = self._json("GET", f"{self.config.issuer}/.well-known/openid-configuration", {"Accept": "application/json"},
                          None, "its settings")
        if str(data.get("issuer", "")).rstrip("/") != self.config.issuer:
            raise OidcError(f"The sign-in provider calls itself “{data.get('issuer')}”, not “{self.config.issuer}”. "
                            "Set CODETTA_OIDC_ISSUER to exactly its issuer address.")
        for key in ("authorization_endpoint", "token_endpoint"):
            if not isinstance(data.get(key), str) or not data[key].startswith(("https://", "http://")):
                raise OidcError(f"The sign-in provider's settings are missing its {key}.")
        with self._lock:
            self._discovery, self._discovered_at = data, self.now()
        return data

    @staticmethod
    def default_scopes(disco: dict) -> str:
        """openid profile email, and groups where the provider offers it: Authelia and Pocket ID send
        groups only for that scope, while Keycloak turns down a sign-in that asks for a scope it lacks."""
        offered = disco.get("scopes_supported")
        groups = isinstance(offered, list) and "groups" in offered
        return "openid profile email groups" if groups else "openid profile email"

    def begin(self, redirect_uri: str) -> tuple[str, str]:
        """The provider's sign-in address to send the browser to, and the state to keep in a cookie."""
        disco = self.discovery()
        state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        now = self.now()
        with self._lock:
            self._pending = {k: v for k, v in self._pending.items() if now - v["at"] < PENDING_SECONDS}
            while len(self._pending) >= MAX_PENDING:
                self._pending.pop(next(iter(self._pending)))  # the oldest goes first
            self._pending[state] = {"nonce": nonce, "verifier": verifier, "redirect_uri": redirect_uri, "at": now}
        query = urllib.parse.urlencode({
            "response_type": "code",
            "client_id": self.config.client_id,
            "redirect_uri": redirect_uri,
            "scope": self.config.scopes or self.default_scopes(disco),
            "state": state,
            "nonce": nonce,
            "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
            "code_challenge_method": "S256",
        })
        url = disco["authorization_endpoint"]
        return f"{url}{'&' if '?' in url else '?'}{query}", state

    def finish(self, state: str, code: str) -> dict:
        """Swap the code for the person's claims (checked), or raise OidcError."""
        with self._lock:
            pending = self._pending.pop(state, None)
        if pending is None or self.now() - pending["at"] >= PENDING_SECONDS:
            raise OidcError("That sign-in took too long or was already used. Try again.")
        if not code:
            raise OidcError("The sign-in provider didn't send a code back. Try again.")
        disco = self.discovery()
        cfg = self.config
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": pending["redirect_uri"],
                "code_verifier": pending["verifier"], "client_id": cfg.client_id}
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
        methods = disco.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
        if cfg.client_secret:
            if "client_secret_basic" in methods or "client_secret_post" not in methods:
                pair = f"{urllib.parse.quote(cfg.client_id, safe='')}:{urllib.parse.quote(cfg.client_secret, safe='')}"
                headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
            else:
                form["client_secret"] = cfg.client_secret
        tokens = self._json("POST", disco["token_endpoint"], headers, urllib.parse.urlencode(form).encode(), "signing in")
        id_token = tokens.get("id_token")
        if not isinstance(id_token, str):
            raise OidcError("The sign-in provider didn't send an ID token. Check that the “openid” scope is allowed.")
        claims = _claims_of(id_token)
        if str(claims.get("iss", "")).rstrip("/") != str(disco["issuer"]).rstrip("/"):
            raise OidcError("The ID token came from a different issuer.")
        aud = claims.get("aud")
        auds = [aud] if isinstance(aud, str) else aud if isinstance(aud, list) else []
        if cfg.client_id not in auds or (len(auds) > 1 and claims.get("azp", cfg.client_id) != cfg.client_id):
            raise OidcError("The ID token was made for a different app. Check CODETTA_OIDC_CLIENT_ID.")
        exp = claims.get("exp")
        if not isinstance(exp, (int, float)) or exp < self.now() - 60:
            raise OidcError("The ID token has expired. Check the clocks on both servers, then try again.")
        if not isinstance(claims.get("nonce"), str) or not secrets.compare_digest(claims["nonce"], pending["nonce"]):
            raise OidcError("The ID token doesn't belong to this sign-in. Try again.")
        if not isinstance(claims.get("sub"), str) or not claims["sub"]:
            raise OidcError("The ID token doesn't say who signed in.")
        access = tokens.get("access_token")
        info_url = disco.get("userinfo_endpoint")
        if isinstance(access, str) and isinstance(info_url, str):
            try:
                info = self._json("GET", info_url, {"Authorization": f"Bearer {access}", "Accept": "application/json"},
                                  None, "who you are")
            except OidcError:
                info = {}
            if info.get("sub") == claims["sub"]:
                claims = {**info, **{k: v for k, v in claims.items() if v not in (None, "", [])}}
        return claims
