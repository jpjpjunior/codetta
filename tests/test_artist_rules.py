"""Standardize Album Artist names (issue #70): GUI rules, tag/folder modes, Picard importer, and library suggestions."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codetta.core.artistrules import (
    ArtistRule,
    ArtistRuleError,
    apply_tag_rules,
    folder_artist_for,
    parse_picard_artist_script,
    suggest_artist_rules,
)
from codetta.core.engine import MetadataEngine
from codetta.core.organize import Source, plan_moves
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR


def test_rule_modes_priority_and_validation():
    rules = [
        ArtistRule(match=".38 Special", replace="38 Special", mode="exact", target="tag"),
        ArtistRule(match="The Oscar Peterson", replace="Oscar Peterson", mode="starts", target="tag"),
        ArtistRule(match="Bob Seger", replace="Bob Seger", mode="contains", target="tag"),
        ArtistRule(match=r"^B[\. ․]+B[\. ․]+ King.*", replace="B.B. King", mode="regex", target="tag"),
        ArtistRule(match="Disabled Band", replace="Other", mode="contains", target="tag", on=False),
        ArtistRule(match="S.O.D.", replace="SOD", mode="contains", target="folder"),
    ]
    assert apply_tag_rules({"albumartist": [".38 special"]}, rules) == {"albumartist": ["38 Special"]}
    assert apply_tag_rules({"albumartist": ["The Oscar Peterson Trio"]}, rules) == {"albumartist": ["Oscar Peterson"]}
    assert apply_tag_rules({"albumartist": ["Bob Seger & The Silver Bullet Band"]}, rules) == {"albumartist": ["Bob Seger"]}
    assert apply_tag_rules({"albumartist": ["B․B․ King & Friends"]}, rules) == {"albumartist": ["B.B. King"]}
    assert apply_tag_rules({"albumartist": ["Disabled Band"]}, rules) == {}
    # Folder-only rule never rewrites tags, but does provide a folder artist override.
    assert apply_tag_rules({"albumartist": ["S.O.D."]}, rules) == {}
    assert folder_artist_for({"albumartist": ["S.O.D."]}, rules) == "SOD"
    # Multi-value deduplication when two variants collapse to the same canonical name.
    assert apply_tag_rules({"albumartist": ["Bob Seger", "Bob Seger & The Silver Bullet Band"]}, rules) == {
        "albumartist": ["Bob Seger"]
    }
    # Validation catches bad inputs and broken regexes.
    with pytest.raises(ArtistRuleError):
        ArtistRule(match="", replace="X")
    with pytest.raises(ArtistRuleError):
        ArtistRule(match="X", replace="")
    with pytest.raises(ArtistRuleError):
        ArtistRule(match="[unclosed", replace="X", mode="regex")


def test_organize_supports_both_tag_and_folder_only_rules():
    """Tag rules change both tags and folder; folder-only rules change only folder naming
    (both default {albumartist|artist} and explicit {folder_artist} / %_folder_artist%)."""
    rules = [
        ArtistRule(match="Bob Seger", replace="Bob Seger", mode="contains", target="tag"),
        ArtistRule(match="S.O.D.", replace="SOD", mode="contains", target="folder"),
    ]
    sources = [
        Source("in/a.flac", {"albumartist": ["Bob Seger & The Silver Bullet Band"], "album": ["Night Moves"], "title": ["Night Moves"]}, "flac"),
        Source("in/b.flac", {"albumartist": ["S.O.D."], "album": ["Speak English or Die"], "title": ["March"]}, "flac"),
    ]
    default_moves = plan_moves(Path("/nowhere"), sources, "{albumartist|artist}/{album}/{title}", artist_rules=rules)
    assert [m.dst for m in default_moves] == [
        "Bob Seger/Night Moves/Night Moves.flac",
        "SOD/Speak English or Die/March.flac",
    ]
    picard_moves = plan_moves(Path("/nowhere"), sources, "$if2(%_folder_artist%,%albumartist%)/%album%/%title%", artist_rules=rules)
    assert [m.dst for m in picard_moves] == [
        "Bob Seger/Night Moves/Night Moves.flac",
        "SOD/Speak English or Die/March.flac",
    ]
    explicit_moves = plan_moves(Path("/nowhere"), sources, "{folder_artist}/{album}/{title}", artist_rules=rules)
    assert [m.dst for m in explicit_moves] == [
        "Bob Seger/Night Moves/Night Moves.flac",
        "SOD/Speak English or Die/March.flac",
    ]


def test_parse_picard_artist_script_simplifies_and_preserves_targets():
    script = r"""
$noop(comment line)
$if($rsearch(%albumartist%,^\.38 Special),$set(_folder_artist,38 Special))
$if($rsearch(%albumartist%,.*Allman Brothers Band.*),$set(_folder_artist,Allman Brothers Band\, The))
$if($rsearch(%albumartist%,^B[\. ․]+B[\. ․]+ King.*),$set(_folder_artist,B.B. King))
$if($rsearch(%albumartist%,.*Bob Seger.*),$set(albumartist,Bob Seger))
$if($eq(%albumartist%,R.E.M.),$set(albumartist,REM))
$set(unrelated,ignored)
"""
    rules, skipped = parse_picard_artist_script(script)
    assert skipped == 1
    assert [(r.mode, r.match, r.replace, r.target) for r in rules] == [
        ("starts", ".38 Special", "38 Special", "folder"),
        ("contains", "Allman Brothers Band", "Allman Brothers Band, The", "folder"),
        ("regex", r"^B[\. ․]+B[\. ․]+ King.*", "B.B. King", "folder"),
        ("contains", "Bob Seger", "Bob Seger", "tag"),
        ("exact", "R.E.M.", "REM", "tag"),
    ]
    assert rules[2].matches("B.B. King & Friends")


def test_suggest_artist_rules_finds_spelling_variants_and_groups():
    artists = [
        ("38 Special", 5),
        (".38 Special", 1),
        ("Bob Seger", 6),
        ("Bob Seger & The Silver Bullet Band", 4),
        ("Bob Seger System", 1),
        ("B.B. King", 8),
        ("B. B. King", 1),
        ("Miles Davis", 10),
    ]
    suggestions = suggest_artist_rules(artists)
    by_replace = {(s["reason"], s["match"], s["replace"]): s for s in suggestions}
    assert ("spelling", ".38 Special", "38 Special") in by_replace
    assert ("spelling", "B. B. King", "B.B. King") in by_replace
    assert ("group", "Bob Seger", "Bob Seger") in by_replace
    assert by_replace[("group", "Bob Seger", "Bob Seger")]["mode"] == "starts"
    assert sorted(by_replace[("group", "Bob Seger", "Bob Seger")]["matches"]) == [
        "Bob Seger & The Silver Bullet Band",
        "Bob Seger System",
    ]
    # Already-handled variants are omitted once a rule exists.
    existing = [ArtistRule(match=".38 Special", replace="38 Special", mode="exact")]
    again = suggest_artist_rules(artists, existing)
    assert all(s["match"] != ".38 Special" for s in again)


def test_api_crud_import_suggest_organize_and_run_with_undo(tmp_path):
    music = tmp_path / "music"
    engine = MetadataEngine()
    albums = [
        ("38 Special/Wild-Eyed", "38 Special", "Wild-Eyed", "Hold On"),
        ("Dot38/Flashback", ".38 Special", "Flashback", "Caught Up"),
        ("Bob/Solo", "Bob Seger", "Ramblin", "Ramblin"),
        ("BobBand/Moves", "Bob Seger & The Silver Bullet Band", "Night Moves", "Night Moves"),
        ("SOD/Speak", "S.O.D.", "Speak English", "March"),
    ]
    for folder, aa, album, title in albums:
        d = music / folder
        d.mkdir(parents=True)
        f = d / "01.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", f)
        engine.update_tags(f, {"title": title, "artist": aa, "albumartist": aa, "album": album, "tracknumber": "1/1"})

    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        for _ in range(200):
            if c.get("/api/yours").json().get("songs") == len(albums):
                break
            time.sleep(0.05)

        assert c.get("/api/artist-rules").json() == {"rules": []}
        assert c.put("/api/artist-rules", json={"rules": [{"match": "[bad", "replace": "X", "mode": "regex"}]}).status_code == 422

        # Suggestions find both spelling variant and band grouping from the indexed library.
        sug = c.get("/api/artist-rules/suggest").json()["suggestions"]
        assert any(s["match"] == ".38 Special" and s["replace"] == "38 Special" for s in sug)
        assert any(s["replace"] == "Bob Seger" and "Bob Seger & The Silver Bullet Band" in s["matches"] for s in sug)

        # Import endpoint parses Picard script cleanly.
        imp = c.post("/api/artist-rules/import", json={
            "script": r"$if($rsearch(%albumartist%,.*S\.O\.D\..*),$set(_folder_artist,SOD))"
        }).json()
        assert imp["skipped"] == 0 and imp["rules"] == [
            {"match": "S.O.D.", "replace": "SOD", "mode": "contains", "target": "folder", "on": True}
        ]

        # Save mixed tag + folder rules.
        saved = c.put("/api/artist-rules", json={"rules": [
            {"match": ".38 Special", "replace": "38 Special", "mode": "exact", "target": "tag", "on": True},
            {"match": "Bob Seger", "replace": "Bob Seger", "mode": "contains", "target": "tag", "on": True},
            {"match": "S.O.D.", "replace": "SOD", "mode": "contains", "target": "folder", "on": True},
        ]}).json()["rules"]
        assert len(saved) == 3

        # Run artist rules (dry_run) previews only tag-mode rules, never folder-only S.O.D.
        prev = c.post("/api/artist-rules/run", json={"folder": "", "recursive": True, "dry_run": True}).json()
        changed_paths = {x["path"]: x["new"] for x in prev["changes"]}
        assert changed_paths == {
            "Dot38/Flashback/01.flac": ["38 Special"],
            "BobBand/Moves/01.flac": ["Bob Seger"],
        }

        # Apply artist rules across library and verify Activity Undo restores tags.
        done = c.post("/api/artist-rules/run", json={"folder": "", "recursive": True, "dry_run": False}).json()
        assert done["changed"] == 2 and not done["errors"]
        assert engine.load_metadata(music / "Dot38/Flashback/01.flac").tags["albumartist"] == ["38 Special"]
        assert engine.load_metadata(music / "BobBand/Moves/01.flac").tags["albumartist"] == ["Bob Seger"]
        assert engine.load_metadata(music / "SOD/Speak/01.flac").tags["albumartist"] == ["S.O.D."]

        entry = next(e for e in c.get("/api/activity").json() if "Standardized album artist" in e["message"])
        assert entry["can_undo"]
        assert c.post(f"/api/activity/{entry['id']}/undo").status_code == 200
        assert engine.load_metadata(music / "Dot38/Flashback/01.flac").tags["albumartist"] == [".38 Special"]

        # Organize with folder-only S.O.D. rule moves into SOD/ WITHOUT changing the S.O.D. tag on disk,
        # while tag-mode Bob Seger rule both moves into Bob Seger/ AND writes the tag (undone together!).
        org = c.post("/api/organize/apply", json={
            "paths": ["SOD/Speak/01.flac", "BobBand/Moves/01.flac"],
            "pattern": "{albumartist}/{album}/{title}",
        }).json()
        assert org["moved"] == 2 and org["retagged"] == 1
        assert (music / "SOD/Speak English/March.flac").exists()
        assert engine.load_metadata(music / "SOD/Speak English/March.flac").tags["albumartist"] == ["S.O.D."]
        assert (music / "Bob Seger/Night Moves/Night Moves.flac").exists()
        assert engine.load_metadata(music / "Bob Seger/Night Moves/Night Moves.flac").tags["albumartist"] == ["Bob Seger"]


def test_musicbrainz_match_applies_tag_artist_rules(tmp_path):
    """Issue #70: enabled tag-mode artist rules run automatically during MusicBrainz match preview/apply."""
    from tests.test_musicbrainz import REL, FakeMB

    music = tmp_path / "music"
    album = music / "Coda Tester" / "Fixture Album"
    album.mkdir(parents=True)
    engine = MetadataEngine()
    for n, title in enumerate(("Opening", "Middle", "Closing"), 1):
        f = album / f"0{n}.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", f)
        engine.update_tags(f, {"title": title, "tracknumber": str(n)})

    app = create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False),
                     fetch_mb=FakeMB(), fetch_art=lambda url: None)
    with TestClient(app) as c:
        c.put("/api/connections", json={"enabled": {"musicbrainz": True}})
        c.put("/api/artist-rules", json={"rules": [
            {"match": "Coda Tester", "replace": "Coda", "mode": "exact", "target": "tag", "on": True},
        ]})
        prev = c.post("/api/musicbrainz/preview", json={"folder": "Coda Tester/Fixture Album", "release": REL}).json()
        aa_change = prev["files"][0]["changes"]["albumartist"]
        assert aa_change["new"] == ["Coda"] and aa_change["by"] == "Artist name rules"
        assert c.post("/api/musicbrainz/apply", json={"folder": "Coda Tester/Fixture Album", "release": REL}).json()["updated"] == 3
        assert engine.load_metadata(album / "01.flac").tags["albumartist"] == ["Coda"]
