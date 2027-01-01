"""Classical Work/Movement tag extraction and MusicBrainz + Wikidata era/composer enrichment."""

import urllib.parse

from fastapi.testclient import TestClient

from codetta.core.classical import (
    ClassicalEnricher,
    era_from_birth_year,
    era_from_mb_genres,
    era_from_wikidata_entity,
    is_classical,
)
from codetta.core.musicbrainz import FIELD_GROUPS, MusicBrainz, default_fields, release_tracks, track_tags
from codetta.core.providers import ProviderError
from codetta.web.app import Settings, create_app
from tests.test_musicbrainz import PASSWORD, FakeMB, album_dir, png  # noqa: F401 (fixture)

FOLDER = "Coda Tester/Fixture Album"
REL_ID = "33333333-3333-4333-8333-333333333333"
BEETHOVEN_MBID = "1f9df192-a621-4f54-8850-2c5373b0eac9"
BACH_MBID = "24f1766e-9635-4d58-a4d4-9413f9f98a4c"
CPE_BACH_MBID = "88888888-8888-4888-8888-888888888888"


def _classical_mb_release() -> dict:
    parent_work = {
        "id": "w-parent-9",
        "title": "Symphony No. 9 in D minor, op. 125",
        "relations": [
            {
                "type": "composer",
                "target-type": "artist",
                "target-credit": "Beethoven",
                "artist": {"id": BEETHOVEN_MBID, "name": "Ludwig van Beethoven"},
            },
        ],
    }

    def mov(pos: int, title: str, mov_title: str) -> dict:
        return {
            "id": f"t-{pos}",
            "position": pos,
            "number": str(pos),
            "title": title,
            "length": 1000,
            "artist-credit": [{"name": "Berliner Philharmoniker", "joinphrase": "", "artist": {"id": "a1", "name": "Berliner Philharmoniker", "sort-name": "Berliner Philharmoniker"}}],
            "recording": {
                "id": f"rec-{pos}",
                "title": title,
                "length": 1000,
                "relations": [
                    {"type": "conductor", "target-type": "artist", "artist": {"name": "Herbert von Karajan"}},
                    {
                        "type": "performance",
                        "target-type": "work",
                        "work": {
                            "id": f"w-mov-{pos}",
                            "title": f"Symphony No. 9 in D minor, op. 125: {mov_title}",
                            "relations": [
                                {"type": "parts", "target-type": "work", "direction": "backward",
                                 "ordering-key": pos, "work": parent_work},
                            ],
                        },
                    },
                ],
            },
        }

    return {
        "id": REL_ID,
        "title": "Symphony No. 9",
        "date": "1963",
        "country": "DE",
        "status": "Official",
        "artist-credit": [{"name": "Berliner Philharmoniker", "joinphrase": "", "artist": {"id": "a1", "name": "Berliner Philharmoniker", "sort-name": "Berliner Philharmoniker"}}],
        "release-group": {"id": "rg-1", "primary-type": "Album", "secondary-types": []},
        "genres": [{"name": "classical", "count": 5}],
        "media": [{
            "position": 1,
            "format": "CD",
            "track-count": 3,
            "tracks": [
                mov(1, "Opening", "I. Allegro ma non troppo"),
                mov(2, "Middle", "II. Molto vivace"),
                mov(3, "Closing", "III. Adagio molto e cantabile"),
            ],
        }],
    }


class ClassicalFakeMB(FakeMB):
    def __init__(self, releases=(), *, artist_error: bool = False):
        super().__init__(releases=releases)
        self.artist_error = artist_error

    def __call__(self, url: str):
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path == f"/ws/2/artist/{BEETHOVEN_MBID}":
            self.urls.append(url)
            if self.artist_error:
                raise ProviderError("MusicBrainz busy")
            return {
                "id": BEETHOVEN_MBID,
                "name": "Ludwig van Beethoven",
                "type": "Person",
                "life-span": {"begin": "1770-12-16", "end": "1827-03-26"},
                "genres": [{"name": "classical", "count": 12}],
                "relations": [{"type": "wikidata", "url": {"resource": "https://www.wikidata.org/wiki/Q255"}}],
            }
        if u.path == f"/ws/2/artist/{BACH_MBID}":
            self.urls.append(url)
            return {
                "id": BACH_MBID,
                "name": "Johann Sebastian Bach",
                "type": "Person",
                "life-span": {"begin": "1685-03-21", "end": "1750-07-28"},
                "genres": [{"name": "baroque", "count": 15}],
                "relations": [{"type": "wikidata", "url": {"resource": "https://www.wikidata.org/wiki/Q1339"}}],
            }
        if u.path == f"/ws/2/artist/{CPE_BACH_MBID}":
            self.urls.append(url)
            return {
                "id": CPE_BACH_MBID,
                "name": "Carl Philipp Emanuel Bach",
                "type": "Person",
                "life-span": {"begin": "1714-03-08", "end": "1788-12-14"},
                "genres": [{"name": "classical period", "count": 5}],
                "relations": [],
            }
        if u.path == "/ws/2/artist" and "query" in q:
            self.urls.append(url)
            if "bach" in q["query"].lower():
                return {"artists": [
                    {"id": BACH_MBID, "name": "Johann Sebastian Bach", "type": "Person",
                     "disambiguation": "German Baroque composer", "score": 100},
                    {"id": CPE_BACH_MBID, "name": "Carl Philipp Emanuel Bach", "type": "Person",
                     "disambiguation": "German Classical composer", "score": 95},
                ]}
            return {"artists": []}
        return super().__call__(url)


class FakeWikidata:
    def __init__(self, *, fail: bool = False):
        self.calls: list[str] = []
        self.fail = fail

    def __call__(self, url: str):
        self.calls.append(url)
        if self.fail:
            raise ProviderError("Wikidata unavailable")
        if "Q255.json" in url:
            return {"entities": {"Q255": {"claims": {
                "P135": [{"mainsnak": {"datavalue": {"value": {"id": "Q17723"}}}}],  # Classical period
            }}}}
        if "Q1339.json" in url:
            return {"entities": {"Q1339": {"claims": {
                "P135": [{"mainsnak": {"datavalue": {"value": {"id": "Q8361"}}}}],  # Baroque music
            }}}}
        return {}


def test_field_groups_include_classical_by_default():
    ids = [gid for gid, _, _ in FIELD_GROUPS]
    assert "classical" in ids
    defaults = set(default_fields())
    assert {"work", "movementname", "movement", "movementtotal", "showmovement", "grouping"} <= defaults


def test_musicbrainz_parent_work_and_movement_extraction():
    rel = _classical_mb_release()
    tracks = release_tracks(rel)
    tags1 = track_tags(rel, tracks[0])
    tags2 = track_tags(rel, tracks[1])
    assert tags1["work"] == ["Symphony No. 9 in D minor, op. 125"]
    assert tags1["movementname"] == ["Allegro ma non troppo"]
    assert tags1["movement"] == ["1"]
    assert tags1["movementtotal"] == ["3"]
    assert tags1["showmovement"] == ["1"]
    assert tags1["composer"] == ["Beethoven"]  # inherited from parent work
    assert tags2["movement"] == ["2"] and tags2["movementname"] == ["Molto vivace"]


def test_colon_separated_work_splits_cleanly():
    rel = {
        "id": "r-colon", "title": "Piano Concertos", "genres": [{"name": "classical", "count": 2}],
        "media": [{"position": 1, "format": "CD", "track-count": 2, "tracks": [
            {"id": "t1", "position": 1, "title": "Mov 1", "recording": {
                "id": "rec1", "relations": [{"type": "performance", "target-type": "work",
                                             "work": {"id": "w1", "title": "Piano Concerto No. 1, op. 23: I. Allegro non troppo"}}],
            }},
            {"id": "t2", "position": 2, "title": "Mov 2", "recording": {
                "id": "rec2", "relations": [{"type": "performance", "target-type": "work",
                                             "work": {"id": "w2", "title": "Piano Concerto No. 1, op. 23: II. Andantino semplice"}}],
            }},
        ]}],
    }
    tracks = release_tracks(rel)
    t1 = track_tags(rel, tracks[0])
    assert t1["work"] == ["Piano Concerto No. 1, op. 23"]
    assert t1["movementname"] == ["Allegro non troppo"]
    assert t1["movement"] == ["1"] and t1["movementtotal"] == ["2"] and t1["showmovement"] == ["1"]


def test_pop_song_work_relation_does_not_pollute_classical_tags():
    pop = {
        "id": "r-pop", "title": "Help!", "genres": [{"name": "rock", "count": 10}],
        "media": [{"position": 1, "format": "CD", "track-count": 1, "tracks": [
            {"id": "t1", "position": 1, "title": "Yesterday", "recording": {
                "id": "rec1", "relations": [
                    {"type": "performance", "target-type": "work",
                     "work": {"id": "w1", "title": "Yesterday",
                              "relations": [{"type": "composer", "target-type": "artist", "artist": {"name": "Paul McCartney"}}]}},
                ],
            }},
        ]}],
    }
    t = track_tags(pop, release_tracks(pop)[0])
    assert t["composer"] == ["Paul McCartney"]
    assert "work" not in t and "movementname" not in t and "showmovement" not in t


def test_discogs_classical_dict_flows_into_track_tags():
    rel = {
        "id": "discogs:9001", "_source": "discogs", "title": "Symphony No. 9",
        "media": [{"position": 1, "format": "CD", "track-count": 1, "tracks": [
            {"id": "discogs-1-1", "position": 1, "title": "I. Allegro", "recording": {
                "id": "discogs-rec-1-1",
                "_classical": {"work": "Symphony No. 9, Op. 125", "movementname": "Allegro", "movement": "1", "movementtotal": "4"},
            }},
        ]}],
    }
    t = track_tags(rel, release_tracks(rel)[0])
    assert t["work"] == ["Symphony No. 9, Op. 125"]
    assert t["movementname"] == ["Allegro"]
    assert t["movement"] == ["1"] and t["movementtotal"] == ["4"] and t["showmovement"] == ["1"]


def test_era_helpers():
    assert era_from_birth_year(1685) == "Baroque"
    assert era_from_birth_year(1756) == "Classical"
    assert era_from_birth_year(1833) == "Romantic"
    assert era_from_birth_year(1906) == "20th Century"
    assert era_from_birth_year(1982) == "Contemporary"
    assert era_from_mb_genres({"genres": [{"name": "classical", "count": 20}, {"name": "baroque", "count": 5}]}) == "Baroque"
    ent = {"entities": {"Q1": {"claims": {"P135": [{"mainsnak": {"datavalue": {"value": {"id": "Q837182"}}}}]}}}}
    assert era_from_wikidata_entity(ent, "Q1") == "Impressionist"


def test_classical_enricher_disambiguation_cache_and_wiki_upgrade(tmp_path):
    fake_mb_fn = ClassicalFakeMB()
    mb = MusicBrainz(fake_mb_fn, min_interval=0)
    wiki = FakeWikidata()
    flags = {"musicbrainz": True, "wikipedia": False}
    cache = tmp_path / "classical-composers.json"

    enricher = ClassicalEnricher(mb, wiki, lambda cid: flags.get(cid, False), cache)

    # Disambiguates initials on Discogs/name lookup: J. S. Bach vs C. P. E. Bach.
    jsb = enricher.composer_by_name("J. S. Bach")
    cpe = enricher.composer_by_name("C. P. E. Bach")
    assert jsb and jsb["name"] == "Johann Sebastian Bach" and jsb["era"] == "Baroque"
    assert cpe and cpe["name"] == "Carl Philipp Emanuel Bach" and cpe["era"] == "Classical"
    assert wiki.calls == []  # Wikipedia connection was off

    # Beethoven without Wikipedia falls back to birth year (1770 -> Romantic).
    beeth = enricher.composer_by_mbid(BEETHOVEN_MBID)
    assert beeth and beeth["name"] == "Ludwig van Beethoven" and beeth["era"] == "Romantic"

    # Reload from disk cache with Wikipedia still OFF: zero additional MB or Wikidata calls.
    mb_calls_before = len(fake_mb_fn.urls)
    enricher2 = ClassicalEnricher(mb, wiki, lambda cid: flags.get(cid, False), cache)
    assert enricher2.composer_by_mbid(BEETHOVEN_MBID)["era"] == "Romantic"
    assert len(fake_mb_fn.urls) == mb_calls_before and wiki.calls == []

    # Turn Wikipedia ON: upgrades Beethoven's era from Wikidata P135 without re-calling MusicBrainz.
    flags["wikipedia"] = True
    beeth_wiki = enricher2.composer_by_mbid(BEETHOVEN_MBID)
    assert beeth_wiki["era"] == "Classical"
    assert len(fake_mb_fn.urls) == mb_calls_before and len(wiki.calls) == 1


def test_classical_enricher_skips_non_classical_releases(tmp_path):
    fake_mb_fn = ClassicalFakeMB()
    mb = MusicBrainz(fake_mb_fn, min_interval=0)
    wiki = FakeWikidata()
    enricher = ClassicalEnricher(mb, wiki, lambda cid: True, tmp_path / "cache.json")
    jazz = {"genres": [{"name": "jazz", "count": 4}]}
    tags = {"t1": {"artist": ["Miles Davis"], "title": ["So What"], "genre": ["Jazz"]}}
    assert not is_classical(jazz, tags.values())
    assert enricher.enrich_tracks(jazz, tags) == {}
    assert fake_mb_fn.urls == [] and wiki.calls == []


def test_classical_preview_and_apply_integration(album_dir, tmp_path):  # noqa: F811
    mb = ClassicalFakeMB(releases=[_classical_mb_release()])
    wiki = FakeWikidata()
    app = create_app(
        Settings(music_dir=album_dir, config_dir=tmp_path / "config"),
        fetch_mb=mb, fetch_art=lambda url: png(), fetch_wiki=wiki,
    )
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        # 1. MusicBrainz ON, Wikipedia OFF: canonical composer + life-span era ("Romantic"), zero Wikidata calls.
        c.put("/api/connections", json={"enabled": {"musicbrainz": True, "wikipedia": False}})
        p1 = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": REL_ID}).json()
        assert wiki.calls == []
        f0 = p1["files"][0]["changes"]
        assert f0["composer"]["new"] == ["Ludwig van Beethoven"]
        assert f0["work"]["new"] == ["Symphony No. 9 in D minor, op. 125"]
        assert f0["movementname"]["new"] == ["Allegro ma non troppo"]
        assert f0["movement"]["new"] == ["1"] and f0["movementtotal"]["new"] == ["3"]
        assert f0["showmovement"]["new"] == ["1"]
        assert f0["grouping"]["new"] == ["Romantic"]

        # 2. Turn Wikipedia ON: Wikidata P135 refines era to "Classical", then apply writes all tags.
        c.put("/api/connections", json={"enabled": {"musicbrainz": True, "wikipedia": True}})
        p2 = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": REL_ID}).json()
        assert len(wiki.calls) == 1
        assert p2["files"][0]["changes"]["grouping"]["new"] == ["Classical"]

        res = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL_ID}).json()
        assert res["updated"] == 3 and res["failed"] == 0
        tags = c.get("/api/track", params={"path": f"{FOLDER}/01.flac"}).json()["tags"]
        assert tags["composer"] == ["Ludwig van Beethoven"]
        assert tags["work"] == ["Symphony No. 9 in D minor, op. 125"]
        assert tags["movementname"] == ["Allegro ma non troppo"]
        assert tags["movement"] == ["1"] and tags["movementtotal"] == ["3"]
        assert tags["showmovement"] == ["1"]
        assert tags["grouping"] == ["Classical"]


def test_wikidata_and_mb_artist_failures_never_break_preview(album_dir, tmp_path):  # noqa: F811
    mb = ClassicalFakeMB(releases=[_classical_mb_release()], artist_error=True)
    wiki = FakeWikidata(fail=True)
    app = create_app(
        Settings(music_dir=album_dir, config_dir=tmp_path / "config"),
        fetch_mb=mb, fetch_art=lambda url: png(), fetch_wiki=wiki,
    )
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        c.put("/api/connections", json={"enabled": {"musicbrainz": True, "wikipedia": True}})
        r = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "release": REL_ID})
        assert r.status_code == 200
        f0 = r.json()["files"][0]["changes"]
        assert f0["work"]["new"] == ["Symphony No. 9 in D minor, op. 125"]
        assert f0["composer"]["new"] == ["Ludwig van Beethoven"]
