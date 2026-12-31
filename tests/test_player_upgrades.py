"""Tests for Web Player Transcode Fallback, Data Saver, 10-Band EQ, Smart Crossfade, and Live LRC Nudge."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codetta.core.transcode import Plan, Transcoder
from codetta.web.app import Settings, create_app
from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: F401 (fixture)

ROOT = Path(__file__).resolve().parent.parent
STATIC_JS = ROOT / "src" / "codetta" / "web" / "static" / "js"


class _FakeTranscodeStream:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload
        self.closed = False

    def __iter__(self):
        yield self._payload

    def close(self) -> None:
        self.closed = True


def test_stream_transcode_and_status_formats(album_dir, tmp_path, monkeypatch):  # noqa: F811
    """/api/status exposes transcode_formats and /api/stream transcodes on request (with offset)."""
    calls: list[tuple[str, Plan, float]] = []
    streams: list[_FakeTranscodeStream] = []

    monkeypatch.setattr("codetta.web.app.find_ffmpeg", lambda _p=None: "/usr/bin/fake-ffmpeg")
    monkeypatch.setattr(Transcoder, "encoders", lambda self: {"libopus", "libmp3lame"})

    def fake_stream(self, path: Path, plan: Plan, offset: float = 0.0):
        calls.append((path.name, plan, offset))
        s = _FakeTranscodeStream(b"OggS-fake-opus-stream")
        streams.append(s)
        return s

    monkeypatch.setattr(Transcoder, "stream", fake_stream)

    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"))
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})

        status = c.get("/api/status").json()
        assert status["transcode_formats"] == ["mp3", "opus"]

        track_file = sorted(album_dir.rglob("*.flac"))[0]
        track_path = track_file.relative_to(album_dir).as_posix()

        # Original request serves the file directly without invoking the transcoder.
        raw = c.get("/api/stream", params={"path": track_path})
        assert raw.status_code == 200
        assert raw.headers["content-type"].startswith("audio/flac")
        assert calls == []

        # Data Saver / transcode fallback streams Opus at 128k with offset.
        tc = c.get("/api/stream", params={"path": track_path, "format": "opus", "max_bitrate": 128, "offset": 12.5})
        assert tc.status_code == 200
        assert tc.headers["content-type"].startswith("audio/ogg")
        assert tc.headers["cache-control"] == "no-store"
        assert tc.content == b"OggS-fake-opus-stream"
        assert len(calls) == 1
        assert calls[0][0] == track_file.name
        assert calls[0][1] == Plan("opus", 128)
        assert calls[0][2] == 12.5
        assert streams[0].closed is True

        # format=raw always bypasses transcoding.
        raw2 = c.get("/api/stream", params={"path": track_path, "format": "raw"})
        assert raw2.status_code == 200
        assert raw2.headers["content-type"].startswith("audio/flac")
        assert len(calls) == 1


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_shift_lrc_js():
    """shiftLrc shifts line and word timestamps accurately and clamps at 00:00.00."""
    script = f"""
import assert from "node:assert/strict";
import {{ parseLrc, shiftLrc }} from {str(STATIC_JS / "lyrics.js")!r};

const src = "[ti:Test]\\n[00:01.00]First line\\n[00:10.50]<00:10.50>Hel<00:11.00>lo\\n";
const later = shiftLrc(src, 1.5);
assert.ok(later.includes("[ti:Test]"));
assert.ok(later.includes("[00:02.50]First line"));
assert.ok(later.includes("[00:12.00]<00:12.00>Hel<00:12.50>lo"));

const earlier = shiftLrc(src, -2.0);
assert.ok(earlier.includes("[00:00.00]First line"));
assert.ok(earlier.includes("[00:08.50]<00:08.50>Hel<00:09.00>lo"));

const lines = parseLrc(later);
assert.equal(lines.length, 2);
assert.equal(lines[0].t, 2.5);
assert.equal(lines[1].t, 12.0);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_player_transcode_eq_and_smart_crossfade_js():
    """Verify streamPlan, 10-band EQ persistence/clamping, and Smart Crossfade same-album rules."""
    script = f"""
import assert from "node:assert/strict";

// Minimal browser globals so player.js can be imported cleanly in Node.
const store = new Map();
class Storage {{
  getItem(k) {{ return store.has(k) ? store.get(k) : null; }}
  setItem(k, v) {{ store.set(k, String(v)); }}
  removeItem(k) {{ store.delete(k); }}
}}
globalThis.Storage = Storage;
globalThis.localStorage = new Storage();
globalThis.Node = class Node {{}};
const nativeFormats = new Set(["audio/flac", "audio/mpeg", 'audio/ogg; codecs="opus"']);
const makeEl = () => ({{
  canPlayType: (t) => (nativeFormats.has(t) ? "probably" : ""),
  setAttribute: () => {{}},
  append: () => {{}},
  remove: () => {{}},
  addEventListener: () => {{}},
  classList: {{ add: () => {{}}, remove: () => {{}}, toggle: () => {{}}, contains: () => false }},
  dataset: {{}},
  style: {{ setProperty: () => {{}}, removeProperty: () => {{}} }},
}});
globalThis.document = {{
  createElement: makeEl,
  createTextNode: (t) => ({{ textContent: t }}),
  addEventListener: () => {{}},
  querySelector: () => makeEl(),
  getElementById: () => makeEl(),
  documentElement: {{ classList: {{ contains: () => false, toggle: () => {{}} }} }},
}};
const mm = () => ({{ matches: false, addEventListener: () => {{}} }});
globalThis.matchMedia = mm;
globalThis.window = {{
  addEventListener: () => {{}},
  matchMedia: mm,
}};

const {{ state }} = await import({str(STATIC_JS / "state.js")!r});
const P = await import({str(STATIC_JS / "player.js")!r});

// 1. Transcode fallback & Data Saver
state.status = {{ transcode_formats: ["mp3", "opus"] }};
assert.equal(P.canPlay("flac"), true);
assert.equal(P.canPlay("wma"), true);
assert.equal(P.canPlay("dsf"), true);

assert.equal(P.streamPlan({{ format: "flac", bitrate: 900000 }}, "original"), null);
assert.deepEqual(P.streamPlan({{ format: "wma", bitrate: 192000 }}, "original"), {{ format: "opus", maxBitrate: 0 }});
assert.deepEqual(P.streamPlan({{ format: "dsf", bitrate: 5644000 }}, "original"), {{ format: "opus", maxBitrate: 0 }});
assert.deepEqual(P.streamPlan({{ format: "flac", bitrate: 900000 }}, "opus128"), {{ format: "opus", maxBitrate: 128 }});
assert.deepEqual(P.streamPlan({{ format: "mp3", bitrate: 320000 }}, "mp3192"), {{ format: "mp3", maxBitrate: 192 }});
// Already-low-bitrate matching lossy file skips unnecessary re-encoding.
assert.equal(P.streamPlan({{ format: "opus", bitrate: 128000 }}, "opus128"), null);
assert.equal(P.streamPlan({{ format: "mp3", bitrate: 192000 }}, "mp3192"), null);

// 2. 10-band EQ presets, custom bands, clamping, reset
assert.equal(P.EQ_BANDS.length, 10);
assert.equal(P.eqPreset(), "off");
assert.deepEqual(P.eqGains(), [0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
P.setEqPreset("bass");
assert.equal(P.eqPreset(), "bass");
assert.equal(P.eqGains()[0], 6);
P.setEqBand(0, 20); // clamped to +12
P.setEqBand(9, -20); // clamped to -12
assert.equal(P.eqPreset(), "custom");
assert.equal(P.eqGains()[0], 12);
assert.equal(P.eqGains()[9], -12);
P.resetEq();
assert.equal(P.eqPreset(), "flat");
assert.deepEqual(P.eqGains(), [0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);

// 3. Smart Crossfade (Plexamp-style): skip consecutive same-album tracks, crossfade mixes/shuffle
const a1 = {{ path: "Artist/Live/01.flac", duration: 240, tags: {{ album: ["Live"], tracknumber: ["1/10"], discnumber: ["1"] }} }};
const a2 = {{ path: "Artist/Live/02.flac", duration: 240, tags: {{ album: ["Live"], tracknumber: ["2/10"], discnumber: ["1"] }} }};
const a5 = {{ path: "Artist/Live/05.flac", duration: 240, tags: {{ album: ["Live"], tracknumber: ["5/10"], discnumber: ["1"] }} }};
const b1 = {{ path: "Other/Record/01.flac", duration: 240, tags: {{ album: ["Record"], tracknumber: ["1/8"], discnumber: ["1"] }} }};
const shortInterlude = {{ path: "Other/Record/02.flac", duration: 8, tags: {{ album: ["Record"], tracknumber: ["2/8"], discnumber: ["1"] }} }};

assert.equal(P.shouldCrossfade(a1, b1, {{ seconds: 0, shuffle: true, repeat: "off", handheld: false, endOfSong: false }}), false);
assert.equal(P.shouldCrossfade(a1, a2, {{ seconds: 4, shuffle: false, repeat: "off", handheld: false, endOfSong: false }}), false);
assert.equal(P.shouldCrossfade(a1, a2, {{ seconds: 4, shuffle: true, repeat: "off", handheld: false, endOfSong: false }}), false);
assert.equal(P.shouldCrossfade(a1, a5, {{ seconds: 4, shuffle: true, repeat: "off", handheld: false, endOfSong: false }}), true);
assert.equal(P.shouldCrossfade(a1, b1, {{ seconds: 4, shuffle: false, repeat: "off", handheld: false, endOfSong: false }}), true);
assert.equal(P.shouldCrossfade(a1, b1, {{ seconds: 4, shuffle: true, repeat: "one", handheld: false, endOfSong: false }}), false);
assert.equal(P.shouldCrossfade(a1, b1, {{ seconds: 4, shuffle: true, repeat: "off", handheld: true, endOfSong: false }}), false);
assert.equal(P.shouldCrossfade(shortInterlude, b1, {{ seconds: 4, shuffle: true, repeat: "off", handheld: false, endOfSong: false }}), false);

// 4. Roon-style Signal Path
const hiRes = {{ format: "flac", bits: 24, sample_rate: 96000, bitrate: 2840000, tags: {{ replaygain_album_gain: ["-7.4 dB"] }} }};
const spClean = P.signalPath(hiRes, {{ quality: "original", rgMode: "off", eq: "off", gains: [0,0,0,0,0,0,0,0,0,0], crossfade: 0, sampleRate: 0 }});
assert.equal(spClean.tier, "lossless");
assert.equal(spClean.rating, "Hi-Res Lossless");
assert.deepEqual(spClean.stages.map((s) => s.id), ["source", "transport", "output"]);

const spRg = P.signalPath(hiRes, {{ quality: "original", rgMode: "album", eq: "off", gains: [0,0,0,0,0,0,0,0,0,0], crossfade: 0, sampleRate: 96000 }});
assert.equal(spRg.tier, "enhanced");
assert.equal(spRg.rating, "Enhanced");
assert.ok(spRg.stages.some((s) => s.id === "replaygain" && s.value.includes("-7.4 dB")));

const spResamp = P.signalPath(hiRes, {{ quality: "original", rgMode: "off", eq: "flat", gains: [0,0,0,0,0,0,0,0,0,0], crossfade: 0, sampleRate: 48000 }});
assert.equal(spResamp.tier, "enhanced");
assert.ok(spResamp.stages.find((s) => s.id === "output").detail.includes("96 kHz"));

const spTranscode = P.signalPath(hiRes, {{ quality: "opus128", rgMode: "off", eq: "off", gains: [0,0,0,0,0,0,0,0,0,0], crossfade: 0, sampleRate: 0 }});
assert.equal(spTranscode.tier, "low");
assert.equal(spTranscode.rating, "Transcoded");
assert.equal(spTranscode.stages[1].title, "Server transcode");

const spMp3 = P.signalPath({{ format: "mp3", bitrate: 320000, sample_rate: 44100, tags: {{}} }}, {{ quality: "original", rgMode: "off", eq: "off", gains: [0,0,0,0,0,0,0,0,0,0], crossfade: 0, sampleRate: 0 }});
assert.equal(spMp3.tier, "low");
assert.equal(spMp3.rating, "High quality");
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
