"""Classical composer & historical era enrichment via MusicBrainz and Wikidata.

Uses Codetta's existing MusicBrainz and Wikipedia/Wikidata connections — no extra third-party
service or API key required. Triggered only during Match preview/apply for classical releases
(pop, rock, jazz, electronic, and other genres return immediately with zero network calls).

What it enriches:
* Canonical composer full names (e.g. "Beethoven" or "J. S. Bach" -> "Ludwig van Beethoven" /
  "Johann Sebastian Bach") from MusicBrainz work-level artist credits or artist search.
* Historical musical era in ``grouping`` ("Medieval", "Renaissance", "Baroque", "Classical",
  "Romantic", "Impressionist", "20th Century", "Contemporary"), derived from:
  1. Wikidata movement/genre claims (P135 / P136) when the Wikipedia connection is on,
  2. MusicBrainz artist genre tags,
  3. MusicBrainz artist birth year (``life-span.begin``) as a universal musicological fallback.

Resolved composers are cached on disk (``classical-composers.json``) for 30 days so repeat
classical albums by the same composer enrich locally in under a millisecond.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from codetta.core.atomicwrite import atomic_write
from codetta.core.musicbrainz import MBID_RE, MusicBrainz
from codetta.core.providers import ProviderError

WIKIDATA_URL_RE = re.compile(r"^https?://(?:www\.)?wikidata\.org/wiki/(Q\d+)$")
HIT_TTL = 30 * 86400  # 30 days for known composers
MISS_TTL = 7 * 86400  # 7 days for misses
MAX_CACHED = 512

WikiFetch = Callable[[str], object]

CLASSICAL_TERMS = frozenset({
    "classical", "baroque", "romantic", "early romantic", "late romantic", "romantic classical",
    "renaissance", "medieval", "opera", "chamber", "chamber music", "orchestral", "symphony",
    "concerto", "sonata", "choral", "early music", "modern classical", "contemporary classical",
    "neoclassical", "impressionism", "impressionist", "art song", "lieder", "sacred", "oratorio",
    "cantata", "serialism", "minimalism",
})

# Verified Wikidata QIDs for classical musical eras / movements (P135 movement, P136 genre).
WIKIDATA_ERAS: dict[str, str] = {
    "Q163775": "Medieval",        # medieval music
    "Q201405": "Renaissance",     # Renaissance music
    "Q4692": "Renaissance",       # Renaissance
    "Q8361": "Baroque",           # Baroque music
    "Q37853": "Baroque",          # Baroque
    "Q17723": "Classical",        # Classical period (music)
    "Q170412": "Classical",       # Classicism
    "Q207591": "Romantic",        # Romantic music
    "Q37068": "Romantic",         # Romanticism
    "Q837182": "Impressionist",   # impressionism in music
    "Q40415": "Impressionist",    # Impressionism
    "Q65937946": "20th Century",  # modern classical music
    "Q878985": "20th Century",    # 20th-century classical music
    "Q191842": "20th Century",    # neoclassicism in music
    "Q612024": "Contemporary",    # contemporary classical music
}

# Explicit MusicBrainz genre/tag names -> historical period (generic "classical" intentionally excluded).
MB_GENRE_ERAS: dict[str, str] = {
    "medieval": "Medieval",
    "medieval classical": "Medieval",
    "ars nova": "Medieval",
    "gregorian chant": "Medieval",
    "renaissance": "Renaissance",
    "renaissance classical": "Renaissance",
    "baroque": "Baroque",
    "baroque classical": "Baroque",
    "classical period": "Classical",
    "galant": "Classical",
    "early romantic": "Romantic",
    "late romantic": "Romantic",
    "post-romantic": "Romantic",
    "romantic": "Romantic",
    "romantic classical": "Romantic",
    "romanticism": "Romantic",
    "impressionism": "Impressionist",
    "impressionist": "Impressionist",
    "modern classical": "20th Century",
    "20th century classical": "20th Century",
    "neoclassicism": "20th Century",
    "neoclassical": "20th Century",
    "serialism": "20th Century",
    "expressionism": "20th Century",
    "contemporary classical": "Contemporary",
    "minimalism": "Contemporary",
    "post-minimalism": "Contemporary",
}

_YEARS_RE = re.compile(r"\s*\(\s*\d{3,4}\s*[-–—]\s*\d{0,4}\s*\)")
_NOBILITY_PARTICLES = frozenset({"van", "von", "de", "del", "della", "di", "da", "du", "la", "le", "saint", "st"})


def is_classical(release: dict, track_tags_list: Iterable[dict[str, list[str]]]) -> bool:
    """True when a release looks classical (by genre/style, work tag, or conductor credit).
    Non-classical releases return False immediately so no composer/Wikidata calls are made."""
    rg = release.get("release-group") or {}
    rel_genres = [g.get("name", "") for g in (release.get("genres") or rg.get("genres") or []) if isinstance(g, dict)]
    if any(g.strip().lower() in CLASSICAL_TERMS for g in rel_genres if g):
        return True
    for tags in track_tags_list:
        if tags.get("work") or tags.get("conductor"):
            return True
        if any(g.strip().lower() in CLASSICAL_TERMS for g in (tags.get("genre") or []) if g):
            return True
    return False


def era_from_birth_year(year: int | None) -> str:
    """Standard Western classical period from a composer's birth year."""
    if year is None or year < 500 or year > 2100:
        return ""
    if year < 1400:
        return "Medieval"
    if year < 1570:
        return "Renaissance"
    if year < 1720:
        return "Baroque"
    if year < 1770:
        return "Classical"
    if year < 1880:
        return "Romantic"
    if year < 1950:
        return "20th Century"
    return "Contemporary"


def era_from_mb_genres(artist: dict) -> str:
    """Pick the strongest explicit historical period from a MusicBrainz artist's genres/tags."""
    items = [g for g in (artist.get("genres") or artist.get("tags") or []) if isinstance(g, dict) and g.get("name")]
    items.sort(key=lambda g: -(g.get("count") or 0))
    for g in items:
        era = MB_GENRE_ERAS.get(str(g["name"]).strip().lower())
        if era:
            return era
    return ""


def era_from_wikidata_entity(entity: dict, qid: str) -> str:
    """Extract a classical era from Wikidata claims P135 (movement) or P136 (genre)."""
    claims = ((entity or {}).get("entities") or {}).get(qid, {}).get("claims") or {}
    for prop in ("P135", "P136"):
        for stmt in claims.get(prop) or []:
            val = (((stmt.get("mainsnak") or {}).get("datavalue") or {}).get("value")) or {}
            target = val.get("id") if isinstance(val, dict) else None
            if target in WIKIDATA_ERAS:
                return WIKIDATA_ERAS[target]
    return ""


def _parse_year(date_str: str | None) -> int | None:
    s = (date_str or "").strip()
    if len(s) >= 4 and s[:4].isdigit():
        return int(s[:4])
    return None


def _clean_person(name: str) -> str:
    s = _YEARS_RE.sub("", (name or "").strip()).strip()
    if "," in s and s.count(",") == 1:
        last, first = (p.strip() for p in s.split(",", 1))
        if last and first:
            s = f"{first} {last}"
    return " ".join(s.split())


def _surname(name: str) -> str:
    tokens = [t.strip(".,") for t in name.split() if t.strip(".,")]
    return tokens[-1] if tokens else ""


def _given_tokens(name: str) -> list[str]:
    tokens = [t.strip(".,") for t in name.split() if t.strip(".,")]
    if len(tokens) <= 1:
        return []
    return [t.casefold() for t in tokens[:-1] if t.casefold() not in _NOBILITY_PARTICLES]


def _artist_match_score(query: str, artist: dict) -> float:
    """Score how well a MusicBrainz artist search hit matches a classical composer query."""
    q_clean = _clean_person(query)
    cand_name = str(artist.get("name") or "").strip()
    if not q_clean or not cand_name:
        return 0.0
    if q_clean.casefold() == cand_name.casefold():
        base = 1.0
    else:
        q_sur = _surname(q_clean).casefold()
        c_sur = _surname(cand_name).casefold()
        if not q_sur or q_sur != c_sur:
            return 0.0
        q_given = _given_tokens(q_clean)
        c_given = _given_tokens(cand_name)
        if not q_given:
            base = 0.85
        elif not c_given:
            return 0.0
        else:
            matched = sum(
                1 for qt in q_given
                if any(ct == qt or (len(qt) == 1 and ct.startswith(qt)) or (len(ct) == 1 and qt.startswith(ct)) for ct in c_given)
            )
            if matched == 0:
                return 0.0
            base = 0.8 + 0.19 * (matched / max(len(q_given), len(c_given)))
    # Prefer Person entities and classical/composer disambiguations or tags.
    bonus = 0.0
    if artist.get("type") == "Person":
        bonus += 0.04
    disambig = str(artist.get("disambiguation") or "").lower()
    if "composer" in disambig or "classical" in disambig:
        bonus += 0.05
    if era_from_mb_genres(artist):
        bonus += 0.03
    mb_score = artist.get("score")
    if isinstance(mb_score, int):
        bonus += (mb_score / 100.0) * 0.02
    return base + bonus


def _composer_refs_from_release(release: dict) -> dict[str, list[dict]]:
    """Map track id -> list of {'id': mbid, 'name': canonical_name} for work/parent-work composers."""
    out: dict[str, list[dict]] = {}
    for m in release.get("media") or []:
        if not isinstance(m, dict):
            continue
        for tr in m.get("tracks") or []:
            if not isinstance(tr, dict) or not tr.get("id"):
                continue
            rec = tr.get("recording") or {}
            found: list[dict] = []
            seen: set[str] = set()

            def _scan_artist_rels(rels: list | None) -> None:
                for r in rels or []:
                    if not isinstance(r, dict) or r.get("target-type") != "artist" or r.get("type") != "composer":
                        continue
                    artist = r.get("artist") or {}
                    name = str(artist.get("name") or "").strip()
                    mbid = str(artist.get("id") or "").strip().lower()
                    key = mbid or name.casefold()
                    if name and key not in seen:
                        seen.add(key)
                        found.append({"id": mbid if MBID_RE.match(mbid) else "", "name": name})

            for r in rec.get("relations") or []:
                if not isinstance(r, dict) or r.get("target-type") != "work" or r.get("type") != "performance":
                    continue
                work = r.get("work") or {}
                _scan_artist_rels(work.get("relations"))
                for pr in work.get("relations") or []:
                    if (isinstance(pr, dict) and pr.get("target-type") == "work"
                            and pr.get("type") == "parts" and pr.get("direction") == "backward"):
                        _scan_artist_rels((pr.get("work") or {}).get("relations"))
            if found:
                out[str(tr["id"])] = found
    return out


class ClassicalEnricher:
    """Enrich classical releases with canonical composer names and historical eras (grouping)
    using MusicBrainz + Wikidata, with a disk-backed composer cache."""

    def __init__(self, mb: MusicBrainz, wiki: WikiFetch, enabled: Callable[[str], bool],
                 cache_file: Path | None = None) -> None:
        self.mb = mb
        self.wiki = wiki
        self.enabled = enabled
        self.cache_file = cache_file
        self._lock = threading.Lock()
        self._by_mbid: dict[str, dict] = {}
        self._by_name: dict[str, dict] = {}
        self._load_cache()

    def _load_cache(self) -> None:
        if not self.cache_file:
            return
        try:
            data = json.loads(self.cache_file.read_text("utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            if isinstance(data.get("by_mbid"), dict):
                self._by_mbid = data["by_mbid"]
            if isinstance(data.get("by_name"), dict):
                self._by_name = data["by_name"]

    def _save_cache(self) -> None:
        if not self.cache_file:
            return
        try:
            atomic_write(self.cache_file, json.dumps({"by_mbid": self._by_mbid, "by_name": self._by_name}))
        except OSError:
            pass

    def _trim(self, bucket: dict[str, dict]) -> None:
        if len(bucket) <= MAX_CACHED:
            return
        oldest = sorted(bucket.items(), key=lambda kv: kv[1].get("ts", 0))[: len(bucket) - MAX_CACHED]
        for k, _ in oldest:
            bucket.pop(k, None)

    def _wikidata_era(self, qid: str) -> str:
        if not qid or not self.enabled("wikipedia"):
            return ""
        try:
            entity = self.wiki(f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json")
        except ProviderError:
            return ""
        return era_from_wikidata_entity(entity, qid) if isinstance(entity, dict) else ""

    def _composer_from_artist(self, artist: dict) -> dict:
        name = str(artist.get("name") or "").strip()
        mbid = str(artist.get("id") or "").strip().lower()
        qid = next(
            (m.group(1) for r in (artist.get("relations") or [])
             if isinstance(r, dict) and r.get("type") == "wikidata"
             for m in [WIKIDATA_URL_RE.match(str((r.get("url") or {}).get("resource") or "").strip())] if m),
            "",
        )
        wiki_on = self.enabled("wikipedia")
        era = self._wikidata_era(qid) if (qid and wiki_on) else ""
        if not era:
            era = era_from_mb_genres(artist)
        if not era:
            birth = _parse_year(((artist.get("life-span") or {}).get("begin")))
            era = era_from_birth_year(birth)
        return {"id": mbid, "name": name, "era": era, "qid": qid, "with_wiki": wiki_on}

    def composer_by_mbid(self, mbid: str) -> dict | None:
        """Resolve canonical name & era for a MusicBrainz composer ID (cached on disk)."""
        mbid = (mbid or "").strip().lower()
        if not MBID_RE.match(mbid):
            return None
        now = time.time()
        wiki_on = self.enabled("wikipedia")
        upgrade_data: dict | None = None
        with self._lock:
            cached = self._by_mbid.get(mbid)
            if cached is not None:
                data = cached.get("data")
                ttl = HIT_TTL if data is not None else MISS_TTL
                if now - cached.get("ts", 0) < ttl:
                    if data is None or not (wiki_on and data.get("qid") and not data.get("with_wiki")):
                        return data
                    upgrade_data = dict(data)

        if upgrade_data is not None:
            # Upgrade era directly via Wikidata without re-fetching MusicBrainz.
            upgraded_era = self._wikidata_era(upgrade_data["qid"])
            updated = {**upgrade_data, "era": upgraded_era or upgrade_data.get("era") or "", "with_wiki": True}
            with self._lock:
                self._by_mbid[mbid] = {"ts": now, "data": updated}
                self._save_cache()
            return updated

        if not self.enabled("musicbrainz"):
            return None
        try:
            artist = self.mb.artist(mbid)
        except ProviderError:
            return None
        info = self._composer_from_artist(artist)
        with self._lock:
            self._by_mbid[mbid] = {"ts": now, "data": info}
            self._trim(self._by_mbid)
            self._save_cache()
        return info

    def composer_by_name(self, name: str) -> dict | None:
        """Resolve a composer name (e.g. from Discogs) via MusicBrainz artist search + Wikidata."""
        cleaned = _clean_person(name)
        sur = _surname(cleaned)
        if not sur or len(sur) < 2:
            return None
        key = cleaned.casefold()
        now = time.time()
        cached_hit: tuple[bool, dict | None] = (False, None)
        with self._lock:
            cached = self._by_name.get(key)
            if cached is not None:
                ttl = HIT_TTL if cached.get("data") is not None else MISS_TTL
                if now - cached.get("ts", 0) < ttl:
                    cached_hit = (True, cached.get("data"))
        if cached_hit[0]:
            data = cached_hit[1]
            mbid = (data or {}).get("id")
            if mbid and self.enabled("wikipedia"):
                upgraded = self.composer_by_mbid(mbid)
                if upgraded:
                    return upgraded
            return data

        if not self.enabled("musicbrainz"):
            return None
        try:
            hits = self.mb.search_artists(cleaned, limit=6)
        except ProviderError:
            return None
        best: tuple[float, dict] | None = None
        for a in hits:
            if not isinstance(a, dict) or not a.get("id"):
                continue
            sc = _artist_match_score(cleaned, a)
            if sc > 0 and (best is None or sc > best[0]):
                best = (sc, a)
        chosen: dict | None = None
        if best is not None:
            cand = best[1]
            mbid = str(cand.get("id") or "").strip().lower()
            chosen = self.composer_by_mbid(mbid) if MBID_RE.match(mbid) else self._composer_from_artist(cand)

        with self._lock:
            self._by_name[key] = {"ts": now, "data": chosen}
            self._trim(self._by_name)
            self._save_cache()
        return chosen

    def enrich_tracks(self, release: dict, track_tags_map: dict[str, dict[str, list[str]]]) -> dict[str, dict[str, list[str]]]:
        """Return per-track classical enrichments (canonical ``composer`` and era ``grouping``)
        for a classical release. Returns {} immediately for non-classical releases."""
        if not track_tags_map or not is_classical(release, track_tags_map.values()):
            return {}

        mb_refs = _composer_refs_from_release(release)
        memo_id: dict[str, dict | None] = {}
        memo_name: dict[str, dict | None] = {}

        def _by_id(mbid: str) -> dict | None:
            if mbid not in memo_id:
                memo_id[mbid] = self.composer_by_mbid(mbid)
            return memo_id[mbid]

        def _by_name(name: str) -> dict | None:
            k = name.strip().casefold()
            if k not in memo_name:
                memo_name[k] = self.composer_by_name(name)
            return memo_name[k]

        out: dict[str, dict[str, list[str]]] = {}
        for tid, tags in track_tags_map.items():
            patch: dict[str, list[str]] = {}
            composers_in = [c for c in (tags.get("composer") or []) if c.strip()]
            refs = mb_refs.get(tid) or []
            resolved: dict | None = None

            # 1. MusicBrainz release: canonical composer names & MBIDs are right on the work relations.
            if refs:
                canonical_names = list(dict.fromkeys(r["name"] for r in refs if r.get("name")))
                if canonical_names and canonical_names != composers_in:
                    patch["composer"] = canonical_names
                if not tags.get("grouping"):
                    for r in refs:
                        if r.get("id"):
                            resolved = _by_id(r["id"])
                            if resolved and resolved.get("era"):
                                break

            # 2. Discogs / catalog release (or MusicBrainz work without composer MBID): resolve by name.
            if resolved is None:
                inferred = not composers_in
                candidates = list(composers_in)
                if inferred:
                    for field in ("albumartists", "albumartist", "artists", "artist"):
                        for val in tags.get(field) or []:
                            for part in re.split(r"\s*[;/]\s*|\s*,\s*", val):
                                if part.strip():
                                    candidates.append(part.strip())
                for idx, cname in enumerate(candidates):
                    hit = _by_name(cname)
                    if hit is None:
                        continue
                    if inferred:
                        # Only infer composer from artist when artist is clearly a known historical composer.
                        if not hit.get("era"):
                            continue
                        src = _clean_person(cname).casefold()
                        full = (hit.get("name") or "").casefold()
                        if src != full and _surname(src) != _surname(full):
                            continue
                    resolved = hit
                    full_name = hit.get("name") or ""
                    if full_name:
                        if composers_in:
                            updated = list(composers_in)
                            updated[idx] = full_name
                            if updated != composers_in:
                                patch["composer"] = list(dict.fromkeys(updated))
                        else:
                            patch["composer"] = [full_name]
                    break

            if resolved and resolved.get("era") and not tags.get("grouping"):
                patch["grouping"] = [resolved["era"]]
            if patch:
                out[tid] = patch
        return out
