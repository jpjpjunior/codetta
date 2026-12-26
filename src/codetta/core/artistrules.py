"""Standardize Album Artist names (issue #70): simple GUI rules without scripting.

Each rule matches an album artist name using one of four modes:
- ``contains``: case-insensitive substring (e.g. "Bob Seger" -> "Bob Seger")
- ``starts``: case-insensitive prefix (e.g. "The Oscar Peterson" -> "Oscar Peterson")
- ``exact``: case-insensitive whole name (e.g. ".38 Special" -> "38 Special")
- ``regex``: regular expression (case-insensitive search, for complex variants)

And applies in one of two scopes (``target``):
- ``tag``: rewrites the ``albumartist`` tag (on MusicBrainz match, Inbox, Auto-match,
  Organize, and on-demand via Run artist rules), which also files albums under that name.
- ``folder``: leaves audio tags untouched and only overrides the artist folder name when
  Organize builds paths (both ``{albumartist}`` and ``{folder_artist}`` / ``%_folder_artist%``).

First matching enabled rule wins, top to bottom. Also includes a Picard script importer
(turning ``$if($rsearch(%albumartist%,...),$set(...))`` lines into GUI rules) and a
library scanner that suggests rules for near-duplicate or band/solo artist variants.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from codetta.core.atomicwrite import atomic_write

MAX_RULES = 500
MAX_TEXT = 200
MODES = ("contains", "starts", "exact", "regex")
TARGETS = ("tag", "folder")

# Connectors that commonly join a base artist with a backing band or collaborator.
_COLLAB_SEP = re.compile(
    r"^(?:\s*(?:&|\+|,|/|;|\band\b|\bwith\b|\bfeat\.?|\bft\.?|\bfeaturing\b|\bvs\.?)\s+"
    r"|\s+(?:trio|quartet|quintet|sextet|septet|octet|band|orchestra|ensemble|experience|group|project|system|syndicate|collective|revue|review|all[- ]?stars|singers|symphony|chorus)\b)",
    re.IGNORECASE,
)
_LEADING_THE = re.compile(r"^the\s+", re.IGNORECASE)
_PICARD_LINE = re.compile(
    r"^\s*\$if\(\s*\$(rsearch|eq|startswith|in)\(\s*%albumartist%\s*,\s*(.+?)\s*\)\s*,\s*\$set\(\s*([A-Za-z0-9_]+)\s*,\s*(.+?)\s*\)\s*\)\s*$",
    re.IGNORECASE,
)
_REGEX_META = re.compile(r"[.^$*+?{}\[\]|()\\]")
_ESCAPED_LITERAL = re.compile(r"\\([.^$*+?{}\[\]|()\\/\-, :])")
_IGNORE_SUGGEST = frozenset({"various artists", "unknown artist", "[unknown]"})


class ArtistRuleError(ValueError):
    """A rule is invalid (missing match/replace, unknown mode/target, or broken regex)."""


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _skeleton(text: str) -> str:
    """Accent-free, punctuation-free lowercase key for spotting spelling variants like '.38 Special' vs '38 Special'."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", plain.casefold())


@dataclass
class ArtistRule:
    match: str
    replace: str
    mode: str = "contains"
    target: str = "tag"
    on: bool = True
    _rx: re.Pattern[str] | None = None

    def __post_init__(self) -> None:
        self.match = str(self.match or "").strip()
        self.replace = str(self.replace or "").strip()
        self.mode = str(self.mode or "contains").strip().lower()
        self.target = str(self.target or "tag").strip().lower()
        self.on = self.on is not False
        if not self.match:
            raise ArtistRuleError("Each rule needs something to match.")
        if not self.replace:
            raise ArtistRuleError(f"Rule for “{self.match}” needs a replacement name.")
        if len(self.match) > MAX_TEXT:
            raise ArtistRuleError(f"Match text is too long (at most {MAX_TEXT} characters).")
        if len(self.replace) > MAX_TEXT:
            raise ArtistRuleError(f"Replacement name is too long (at most {MAX_TEXT} characters).")
        if self.mode not in MODES:
            raise ArtistRuleError(f"Unknown match mode “{self.mode}”.")
        if self.target not in TARGETS:
            raise ArtistRuleError(f"Unknown rule target “{self.target}”.")
        if self.mode == "regex":
            try:
                self._rx = re.compile(self.match, re.IGNORECASE)
            except re.error as exc:
                raise ArtistRuleError(f"Regex “{self.match}” isn't valid: {exc}") from None

    def matches(self, name: str) -> bool:
        if not self.on or not name:
            return False
        if self.mode == "exact":
            return _fold(name) == _fold(self.match)
        if self.mode == "starts":
            return _fold(name).startswith(_fold(self.match))
        if self.mode == "contains":
            return _fold(self.match) in _fold(name)
        return bool(self._rx and self._rx.search(name))

    def to_dict(self) -> dict:
        return {
            "match": self.match,
            "replace": self.replace,
            "mode": self.mode,
            "target": self.target,
            "on": self.on,
        }


def load_artist_rules(file: Path) -> list[ArtistRule]:
    """Saved rules, skipping any broken entries so a hand edit never stops Codetta."""
    try:
        items = json.loads(file.read_text("utf-8")).get("rules") or []
    except (OSError, ValueError, AttributeError):
        return []
    out: list[ArtistRule] = []
    for it in items[:MAX_RULES]:
        if not isinstance(it, dict):
            continue
        try:
            out.append(ArtistRule(
                match=it.get("match", ""),
                replace=it.get("replace", ""),
                mode=it.get("mode", "contains"),
                target=it.get("target", "tag"),
                on=it.get("on", True),
            ))
        except ArtistRuleError:
            continue
    return out


def save_artist_rules(file: Path, items: list[dict]) -> list[ArtistRule]:
    """Validate every non-blank rule (nothing saved on error) and persist them in order."""
    if len(items) > MAX_RULES:
        raise ArtistRuleError(f"At most {MAX_RULES} artist name rules.")
    out: list[ArtistRule] = []
    for it in items:
        match = str(it.get("match") or "").strip()
        replace = str(it.get("replace") or "").strip()
        if not match and not replace:
            continue  # blank row left in the editor
        out.append(ArtistRule(
            match=match,
            replace=replace,
            mode=it.get("mode", "contains"),
            target=it.get("target", "tag"),
            on=it.get("on", True),
        ))
    atomic_write(file, json.dumps({"rules": [r.to_dict() for r in out]}, indent=2, ensure_ascii=False))
    return out


def enabled_artist_rules(file: Path) -> list[ArtistRule]:
    return [r for r in load_artist_rules(file) if r.on]


def match_artist_rule(name: str, rules: list[ArtistRule], *, target: str | None = None) -> ArtistRule | None:
    """First enabled rule matching ``name`` (optionally limited to ``target``)."""
    name = (name or "").strip()
    if not name or not rules:
        return None
    for rule in rules:
        if not rule.on:
            continue
        if target is not None and rule.target != target:
            continue
        if rule.matches(name):
            return rule
    return None


def apply_tag_rules(tags: dict[str, list[str]], rules: list[ArtistRule]) -> dict[str, list[str]]:
    """What enabled ``tag`` rules change in a track's ``albumartist`` tag (empty dict when unchanged)."""
    tag_rules = [r for r in rules if r.on and r.target == "tag"]
    if not tag_rules:
        return {}
    old = list(tags.get("albumartist") or [])
    if not old:
        return {}
    new: list[str] = []
    seen: set[str] = set()
    for val in old:
        rule = match_artist_rule(val, tag_rules)
        mapped = rule.replace if rule is not None else val
        key = _fold(mapped)
        if key not in seen:
            seen.add(key)
            new.append(mapped)
    return {"albumartist": new} if new != old else {}


def folder_artist_for(tags: dict[str, list[str]], rules: list[ArtistRule]) -> str:
    """Folder artist override from enabled ``folder`` rules, or ``""`` when none match."""
    folder_rules = [r for r in rules if r.on and r.target == "folder"]
    if not folder_rules:
        return ""
    for key in ("albumartist", "artist"):
        for val in tags.get(key) or []:
            if val.strip():
                rule = match_artist_rule(val, folder_rules)
                return rule.replace if rule is not None else ""
    return ""


# ---- Picard script importer ----------------------------------------------------------------


def _unescape_picard(text: str) -> str:
    """Unescape Picard script escapes (\\, \\( \\) \\$ \\\\) inside a literal argument."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        if text[i] == "\\" and i + 1 < n and text[i + 1] in ",()$\\":
            out.append(text[i + 1])
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _simplify_regex(pattern: str) -> tuple[str, str]:
    """Turn simple Picard regexes into readable GUI modes whenever exact meaning is preserved.

    Examples:
        ``.*Bob Seger.*`` -> ("contains", "Bob Seger")
        ``^Al Kooper.*``  -> ("starts", "Al Kooper")
        ``^\\.38 Special`` -> ("starts", ".38 Special")
        ``^B[\\. ․]+B.*`` -> ("regex", "^B[\\. ․]+B.*")
    """
    p = pattern
    mode = "regex"
    if p.startswith(".*") and p.endswith(".*") and len(p) > 4:
        core, candidate = p[2:-2], "contains"
    elif p.startswith("^") and p.endswith("$") and len(p) > 2:
        core, candidate = p[1:-1], "exact"
    elif p.startswith("^") and p.endswith(".*") and len(p) > 3:
        core, candidate = p[1:-2], "starts"
    elif p.startswith("^") and len(p) > 1:
        core, candidate = p[1:], "starts"
    else:
        core, candidate = p, "contains"

    # Strip single-backslash escapes of regex punctuation (e.g. \. -> .), then check if any unescaped regex metachar remains.
    probe = _ESCAPED_LITERAL.sub("", core)
    if not _REGEX_META.search(probe):
        literal = _ESCAPED_LITERAL.sub(r"\1", core)
        if literal.strip():
            return candidate, literal
    return mode, pattern


def parse_picard_artist_script(script: str) -> tuple[list[ArtistRule], int]:
    """Parse Picard ``$if($rsearch(%albumartist%,...),$set(...))`` lines into GUI ``ArtistRule``s.

    Returns ``(rules, skipped_non_empty_lines)``. ``$set(albumartist,...)`` becomes ``target="tag"``;
    ``$set(_folder_artist,...)`` (or any hidden ``_`` variable) becomes ``target="folder"``.
    """
    rules: list[ArtistRule] = []
    skipped = 0
    for raw_line in (script or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("$noop("):
            continue
        m = _PICARD_LINE.match(line)
        if not m:
            skipped += 1
            continue
        fn, raw_match, dest_var, raw_replace = m.group(1).lower(), m.group(2), m.group(3), m.group(4)
        dest_low = dest_var.lower()
        if dest_low == "albumartist":
            target = "tag"
        elif dest_low.startswith("_") or dest_low == "folder_artist":
            target = "folder"
        else:
            skipped += 1
            continue
        replace = _unescape_picard(raw_replace).strip()
        if fn == "rsearch":
            # Inside Picard $rsearch(), \, is a Picard escape for comma, while \\. is a regex escaped dot.
            unesc = raw_match.replace(r"\,", ",").replace(r"\(", "(").replace(r"\)", ")").replace(r"\$", "$")
            unesc = unesc.replace(r"\\", "\\")
            mode, match_text = _simplify_regex(unesc)
        elif fn == "eq":
            mode, match_text = "exact", _unescape_picard(raw_match)
        elif fn == "startswith":
            mode, match_text = "starts", _unescape_picard(raw_match)
        else:  # "in"
            mode, match_text = "contains", _unescape_picard(raw_match)
        try:
            rules.append(ArtistRule(match=match_text, replace=replace, mode=mode, target=target, on=True))
        except ArtistRuleError:
            skipped += 1
    return rules, skipped


# ---- Library suggestion scanner ------------------------------------------------------------


def suggest_artist_rules(artists: list[tuple[str, int]], existing: list[ArtistRule] | None = None, limit: int = 40) -> list[dict]:
    """Scan ``(album_artist_name, album_count)`` pairs and suggest standardization rules.

    Finds:
    1. Spelling / punctuation / accent variants (e.g. ".38 Special" vs "38 Special", "B.B. King" vs "B. B. King").
    2. Band & collaboration extensions (e.g. "Bob Seger" + "Bob Seger & The Silver Bullet Band").
    """
    existing = existing or []
    # Deduplicate input by exact string, summing album counts.
    counts: dict[str, int] = {}
    for name, n in artists:
        clean = (name or "").strip()
        if not clean or _fold(clean) in _IGNORE_SUGGEST:
            continue
        counts[clean] = counts.get(clean, 0) + max(0, int(n))

    def already_handled(name: str) -> bool:
        return match_artist_rule(name, existing) is not None

    suggestions: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()

    # 1. Punctuation / whitespace / accent variants sharing the same alphanumeric skeleton.
    by_skel: dict[str, list[str]] = {}
    for name in counts:
        sk = _skeleton(name)
        if len(sk) >= 2:
            by_skel.setdefault(sk, []).append(name)
    for group in by_skel.values():
        if len(group) < 2:
            continue
        # Prefer the variant with more albums, avoiding leading punctuation like ".38 Special".
        group.sort(key=lambda s: (-counts[s], s.startswith("."), len(s), s.casefold()))
        canon = group[0]
        for variant in group[1:]:
            if already_handled(variant):
                continue
            key = (_fold(variant), _fold(canon))
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            suggestions.append({
                "match": variant,
                "replace": canon,
                "mode": "exact",
                "target": "tag",
                "reason": "spelling",
                "matches": [variant],
                "albums": counts[variant],
                "canonical_albums": counts[canon],
            })

    # 2. Band / collaboration extensions: base artist A appears as a prefix of artist B.
    # Index artists by normalized first word (ignoring leading "The ") for O(N) lookup.
    by_first: dict[str, list[str]] = {}
    for name in counts:
        stripped = _LEADING_THE.sub("", name).strip()
        first = _skeleton(stripped.split()[0]) if stripped.split() else ""
        if first:
            by_first.setdefault(first, []).append(name)

    base_variants: dict[str, list[str]] = {}
    for base in counts:
        base_clean = _LEADING_THE.sub("", base).strip()
        if len(base_clean) < 4:
            continue
        first = _skeleton(base_clean.split()[0])
        base_fold = _fold(base_clean)
        for cand in by_first.get(first, ()):
            if cand == base or _fold(cand) == _fold(base):
                continue
            if already_handled(cand):
                continue
            cand_clean = _LEADING_THE.sub("", cand).strip()
            cand_fold = _fold(cand_clean)
            if len(cand_fold) <= len(base_fold) or not cand_fold.startswith(base_fold):
                continue
            rest = cand_clean[len(base_clean):]
            if _COLLAB_SEP.match(rest):
                base_variants.setdefault(base, []).append(cand)

    # Prefer the longest matching base when A is a prefix of B which is a prefix of C,
    # or prefer the base with the most albums.
    for base, variants in sorted(base_variants.items(), key=lambda kv: (-sum(counts[v] for v in kv[1]), -counts[kv[0]], kv[0].casefold())):
        # Filter out variants already suggested under spelling.
        fresh = [v for v in sorted(set(variants), key=lambda s: (-counts[s], s.casefold()))
                 if (_fold(v), _fold(base)) not in seen_pairs]
        if not fresh:
            continue
        if len(fresh) >= 2 and not _LEADING_THE.match(base):
            # Multiple extensions share this base (e.g. "Bob Seger & ..." and "Bob Seger System"): a single "starts" or "contains" rule covers them cleanly.
            mode = "contains" if any(_LEADING_THE.match(v) for v in fresh) else "starts"
            match_text = base
        elif len(fresh) == 1:
            mode = "exact"
            match_text = fresh[0]
        else:
            mode = "contains"
            match_text = _LEADING_THE.sub("", base).strip()
        key = (_fold(match_text), _fold(base))
        if key in seen_pairs:
            continue
        seen_pairs.add(key)
        suggestions.append({
            "match": match_text,
            "replace": base,
            "mode": mode,
            "target": "tag",
            "reason": "group",
            "matches": fresh,
            "albums": sum(counts[v] for v in fresh),
            "canonical_albums": counts[base],
        })

    suggestions.sort(key=lambda s: (0 if s["reason"] == "spelling" else 1, -s["albums"], s["replace"].casefold()))
    return suggestions[:limit]
