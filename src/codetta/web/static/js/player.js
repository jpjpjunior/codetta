// The player: a quick listen, the now-playing pill and the full player.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, closeDialog, h, icon, ownShape, openDialog, playOut, reducedMotion, replay, setKids } from "./dom.js";
import { api } from "./api.js";
import { THUMB, els, first, fmtDuration, state, toast, isListener } from "./state.js";
import { YOURS, discInfo, navigate, visibleTracks } from "./browse.js";
import { artUrlFor, openEditor } from "./editor.js";
import { artistButton } from "./artists.js";
import { heartButton } from "./hearts.js";
import { lineAt, parseLrc, shiftLrc, wordAt } from "./lyrics.js";
import { coverColour, coverTone } from "./theme.js";
import { openCoverView } from "./coverview.js";
import { animate } from "./motion.js";
import { openAddTo } from "./yours.js";
import { openToolsMenu } from "./tools.js";
import { t as tr } from "./i18n.js";

/** Is Autoplay on (in this browser)? */
export const autoplayOn = () => player.autoplay;

// ---- Player: a quick listen, straight from the file (or transcoded on the fly) ---------------
//
// One shared <audio>, streaming /api/stream (the server sends the file as-is
// and supports seeking, or transcodes on the fly when the browser can't decode
// the file or Data Saver is on).

const STREAM_TYPES = {
  flac: "audio/flac", mp3: "audio/mpeg", mp2: "audio/mpeg", m4a: "audio/mp4", wav: "audio/wav", aiff: "audio/aiff",
  ogg: 'audio/ogg; codecs="vorbis"', opus: 'audio/ogg; codecs="opus"', oggflac: 'audio/ogg; codecs="flac"',
};
const LOSSLESS_FORMATS = new Set(["flac", "wav", "aiff", "aif", "ape", "wv", "tta", "dsf", "dff", "alac", "oggflac"]);
const playable = new Map();
function nativePlayable(format) {
  if (!format) return false;
  if (!playable.has(format)) {
    const type = STREAM_TYPES[format];
    playable.set(format, !!type && typeof document !== "undefined" && document.createElement("audio").canPlayType(type) !== "");
  }
  return playable.get(format);
}
export const transcodeFormats = () => state.status?.transcode_formats || [];
export function canPlay(format) {
  return nativePlayable(format) || (!!format && transcodeFormats().length > 0);
}

const SQ_KEY = "codetta-stream-quality";
export const STREAM_QUALITIES = { original: "Original", opus128: "Opus 128k", mp3192: "MP3 192k" };
export function streamQuality() {
  try {
    const q = localStorage.getItem(SQ_KEY);
    return q === "opus128" || q === "mp3192" ? q : "original";
  } catch { return "original"; }
}
function pickTranscodeFormat(preferred) {
  const avail = transcodeFormats();
  if (!avail.length) return null;
  if (preferred && avail.includes(preferred) && nativePlayable(preferred)) return preferred;
  for (const f of ["opus", "mp3", "aac"]) {
    if (avail.includes(f) && nativePlayable(f)) return f;
  }
  return avail[0];
}
/** Returns null for original playback, or {format, maxBitrate} when /api/stream should transcode. */
export function streamPlan(t, quality = streamQuality()) {
  if (!t || !transcodeFormats().length) return null;
  const fmt = (t.format || "").toLowerCase();
  const kbps = t.bitrate ? Math.round(t.bitrate / 1000) : 0;
  if (quality === "opus128" || quality === "mp3192") {
    const want = quality === "opus128" ? "opus" : "mp3";
    const cap = quality === "opus128" ? 128 : 192;
    const outFmt = pickTranscodeFormat(want);
    if (!outFmt) return null;
    if (nativePlayable(fmt) && !LOSSLESS_FORMATS.has(fmt) && fmt === outFmt && kbps > 0 && kbps <= cap + 8) return null;
    return { format: outFmt, maxBitrate: cap };
  }
  if (nativePlayable(fmt)) return null;
  const fallback = pickTranscodeFormat("opus");
  return fallback ? { format: fallback, maxBitrate: 0 } : null;
}
export function setStreamQuality(q) {
  const next = q === "opus128" || q === "mp3192" ? q : "original";
  if (next === streamQuality()) return;
  try { localStorage.setItem(SQ_KEY, next); } catch { /* private mode */ }
  clearTimeout(gap.timer); gap.armed = null;
  if (player.spare) delete player.spare.dataset.path;
  if (player.track && player.audio && !player.audio.paused) {
    reloadAt(player.track, trackTime(player.audio));
  } else {
    renderPlayerSheet();
    npRender(!!(player.audio && !player.audio.paused));
  }
  toast(tr("Stream quality: {mode}.", { mode: tr(STREAM_QUALITIES[next]) }));
}

const player = {
  handoff: null, // the device a waiting song was picked up from (the resume pill shows), or null
  audio: null, spare: null, resumeAt: 0, streamOffset: 0, wantPlay: null, reloading: 0, path: null, folder: null, folderName: "", track: null, seeking: false, restored: false,
  queue: [], order: [], pos: -1, // what plays (folder order), the play order (shuffled or not), where we are in it
  shuffle: (() => { try { return localStorage.getItem("codetta-shuffle") === "1"; } catch { return false; } })(),
  // Smart shuffle: your list in random order with songs that fit woven in (picked the way Autoplay picks).
  // A preference: it applies whenever shuffle is on.
  smart: (() => { try { return localStorage.getItem("codetta-smart-shuffle") === "1"; } catch { return false; } })(),
  smartGen: 0, // bumped whenever the queue is rebuilt or smart shuffle goes off: late answers are dropped
  // Autoplay: when the queue runs out, similar songs from the library keep playing (on unless switched off).
  autoplay: (() => { try { return localStorage.getItem("codetta-autoplay") !== "0"; } catch { return true; } })(),
  // Repeat: off, all (loop the queue), or one (loop the current song).
  repeat: (() => { try { const r = localStorage.getItem("codetta-repeat"); return r === "all" || r === "one" ? r : "off"; } catch { return "off"; } })(),
  played: [], // paths played this visit, oldest first: Autoplay's seeds, and what it won't repeat
  extending: null, // the Autoplay request on its way
  autoplayGen: 0, // bumped when Autoplay is switched off: an answer for an older generation is dropped
  reported: null, // the path whose play was already counted (once per start)
  because: "", source: "", // what the latest Autoplay songs are like, and who picked them
  volume: (() => { try { return Math.min(100, Math.max(0, Number(localStorage.getItem("codetta-volume") ?? 100))) / 100; } catch { return 1; } })(),
  fade: 1, // sleep timer fade multiplier (0..1)
};
const shuffled = (list) => { const a = [...list]; for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };

/** The folder a song is in ("" for the top of the library; null when there's no song). */
const trackFolder = (t) => (t?.path ? t.path.split("/").slice(0, -1).join("/") : null);

/** Play ``t`` with the rest of what's on screen queued after it (shuffled, if shuffle is on). */
function buildQueue(t, from = null) {
  const list = (from || visibleTracks()).filter((x) => !x.error && canPlay(x.format));
  // By where the file is, not by being the very same object: a page redrawn since holds fresh copies
  // of its songs, and the one tapped must still find its place among them (or it would play alone).
  const at = list.findIndex((x) => x === t || x.path === t.path);
  player.queue = at >= 0 ? list : [t];
  const start = Math.max(0, at);
  const rest = player.queue.map((_, i) => i).filter((i) => i !== start);
  player.order = player.shuffle ? [start, ...shuffled(rest)] : player.queue.map((_, i) => i);
  player.pos = player.shuffle ? 0 : start;
  player.folder = state.path;
  player.folderName = state.folder?.name || "";
}

function playPos(pos) {
  if (pos < 0 || pos >= player.order.length) return;
  player.pos = pos;
  startTrack(player.queue[player.order[pos]]);
}

async function playNext() {
  if (player.pos + 1 < player.order.length) { playPos(player.pos + 1); return; }
  if (player.repeat === "all" && player.order.length) { playPos(0); return; }
  if (player.repeat === "off" && player.autoplay && await extendQueue()) { playPos(player.pos + 1); return; }
  stopPlayer(); // the end of the queue
}

const canGoOn = () => player.pos + 1 < player.order.length
  || (player.repeat === "all" && player.order.length > 0)
  || (player.repeat === "off" && player.autoplay && !!player.track);

/** Autoplay: add similar songs from the library to the end of the queue. True if any came. */
function extendQueue() {
  if (player.extending) return player.extending;
  const queued = new Set(player.queue.map((x) => x.path));
  const body = { seeds: player.played.slice(-3), avoid: [...new Set([...player.played, ...queued])].slice(-2000), n: 10, mode: autoplayMode() };
  const gen = player.autoplayGen;
  player.extending = api("POST", "/api/autoplay/next", body).then((d) => {
    if (gen !== player.autoplayGen || !player.autoplay) return false; // switched off while it was on its way
    const fresh = (d.tracks || []).filter((x) => !x.error && canPlay(x.format) && !queued.has(x.path));
    for (const x of fresh) {
      x.auto = true;
      player.queue.push(x);
      player.order.push(player.queue.length - 1);
    }
    if (fresh.length) { player.because = d.because || ""; player.source = d.source_name || ""; player.picked = d.mode || "mix"; }
    return fresh.length > 0;
  }).catch(() => false).finally(() => {
    player.extending = null;
    renderPlayerSheet();
    npRender(!!(player.audio && !player.audio.paused));
  });
  return player.extending;
}

// ---- How Autoplay (and smart shuffle) picks songs ---------------------------------------------------
// "mix" is Codetta's own blend; the others go by one thing only (server: core/autoplay.py MODES).
// AudioMuse is only offered while it's connected. Remembered in this browser.
export const AUTOPLAY_MODES = { mix: "Codetta Mix", audiomuse: "AudioMuse", artist: "Same artist", genre: "Same genre" };
export const AUTOPLAY_MODE_NOTES = {
  mix: "Artist, everyone featured, similar artists, era and genre together.",
  audiomuse: "Only what your AudioMuse-AI server says sounds alike.",
  artist: "More by the artist playing, and songs they feature on.",
  genre: "Songs in the same genre, the nearest in years first.",
};
export const autoplayModes = () => (state.status?.autoplay_modes || ["mix", "artist", "genre"]).filter((m) => AUTOPLAY_MODES[m]);
export function autoplayMode() {
  let m = "mix";
  try { m = localStorage.getItem("codetta-autoplay-mode") || "mix"; } catch { /* private mode */ }
  return autoplayModes().includes(m) ? m : "mix";
}
export function setAutoplayMode(m) {
  if (!AUTOPLAY_MODES[m] || m === autoplayMode()) return;
  try { localStorage.setItem("codetta-autoplay-mode", m); } catch { /* private mode: until the page closes */ }
  // What Autoplay had lined up was picked the old way: let it go, and pick again.
  player.autoplayGen += 1;
  player.extending = null;
  player.order = player.order.filter((qi, k) => k <= player.pos || !player.queue[qi].auto);
  if (player.autoplay && player.repeat === "off" && player.track && player.pos + 1 >= player.order.length) extendQueue();
  queueChanged();
}

/** Smart shuffle: ask for songs that fit what's queued and put one in after every three of yours.
 *  They're marked in Up next and can be removed like any other. */
async function weaveIn() {
  const gen = ++player.smartGen;
  if (!player.track) return;
  const mine = waiting().filter((qi) => !player.queue[qi].auto && !player.queue[qi].added);
  const want = Math.min(30, Math.floor(mine.length / 3));
  if (!want) return;
  const queued = new Set(player.queue.map((x) => x.path));
  const pool = [player.track, ...mine.map((qi) => player.queue[qi])];
  const got = [];
  for (let round = 0; round < 3 && got.length < want; round++) {
    // Each batch goes on two songs from the list, so what's added follows the whole list and not one song.
    const seeds = [pool[Math.floor(Math.random() * pool.length)].path, pool[Math.floor(Math.random() * pool.length)].path];
    let d;
    try {
      d = await api("POST", "/api/autoplay/next", { seeds, n: Math.min(10, want - got.length), mode: autoplayMode(),
        avoid: [...new Set([...player.played, ...queued, ...got.map((x) => x.path)])].slice(-2000) });
    } catch { break; } // no answer: plain shuffle it is
    const fresh = (d.tracks || []).filter((x) => !x.error && canPlay(x.format) && !queued.has(x.path) && !got.some((y) => y.path === x.path));
    if (!fresh.length) break;
    got.push(...fresh);
  }
  if (gen !== player.smartGen || !player.shuffle || !player.smart || !got.length) return; // changed your mind meanwhile
  const out = [];
  let count = 0;
  for (const qi of waiting()) {
    out.push(qi);
    if (player.queue[qi].auto || player.queue[qi].added) continue;
    count += 1;
    if (count % 3 === 0 && got.length) {
      const x = got.shift();
      x.added = true;
      player.queue.push(x);
      out.push(player.queue.length - 1);
    }
  }
  player.order = [...player.order.slice(0, player.pos + 1), ...out];
  queueChanged();
}

/** Take out what smart shuffle added and hasn't played yet. */
function unweave() {
  player.smartGen += 1;
  player.order = player.order.filter((qi, k) => k <= player.pos || !player.queue[qi].added);
}

export function setAutoplay(on) {
  player.autoplay = on;
  try { localStorage.setItem("codetta-autoplay", on ? "1" : "0"); } catch { /* private mode */ }
  if (!on) { // drop the Autoplay songs that haven't played yet (and any still on their way)
    player.autoplayGen += 1;
    const keep = player.order.filter((qi, k) => k <= player.pos || !player.queue[qi].auto);
    player.order = keep;
  } else if (player.repeat === "off" && player.track && player.pos + 1 >= player.order.length) {
    extendQueue();
  }
  renderPlayerSheet();
  npRender(!!(player.audio && !player.audio.paused));
  toast(on ? "Autoplay is on: similar songs keep playing when the queue ends." : "Autoplay is off: playback stops at the end of the queue.");
}

/** Current repeat mode: "off", "all" (the whole queue), or "one" (this song). */
export const repeatMode = () => player.repeat;

export function setRepeat(mode) {
  const next = mode === "all" || mode === "one" ? mode : "off";
  if (next === player.repeat) return;
  player.repeat = next;
  try { localStorage.setItem("codetta-repeat", next); } catch { /* private mode */ }
  clearTimeout(gap.timer); gap.armed = null; // re-arm gapless for the new next song (or stop it on Repeat one)
  if (next === "off" && player.autoplay && player.track && player.pos + 1 >= player.order.length) extendQueue();
  if (player.track) lockScreen(player.track);
  renderPlayerSheet();
  npRender(!!(player.audio && !player.audio.paused));
  toast(next === "all" ? "Repeat: the whole queue." : next === "one" ? "Repeat: this song." : "Repeat off.");
}

/** The repeat button goes round: off, repeat queue, repeat one song, off. */
function nextRepeat() {
  setRepeat(player.repeat === "off" ? "all" : player.repeat === "all" ? "one" : "off");
}

// ---- ReplayGain, 10-Band Equalizer & Smart Crossfade (opt-in, per-browser) ---------------------------
// Uses a single lazy Web Audio graph on the two <audio> elements, created only when ReplayGain, EQ,
// or Crossfade is enabled so default playback stays untouched (zero CPU when all are off).
// Reads ReplayGain 2.0 tags (and Opus RFC 7845 R128_* tags, shifted +5 dB from -23 LUFS to match
// ReplayGain's -18 LUFS reference) and prevents clipping using peak tags.

const RG_KEY = "codetta-replaygain";
const EQ_PRESET_KEY = "codetta-eq-preset";
const EQ_GAINS_KEY = "codetta-eq-gains";
const XF_KEY = "codetta-crossfade";

export const REPLAYGAIN_MODES = { off: "Off", track: "Track", album: "Album" };
export const EQ_BANDS = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
export const EQ_PRESETS = {
  off: "Off", flat: "Flat", bass: "Bass boost", vocal: "Vocal", acoustic: "Acoustic", latenight: "Late night", custom: "Custom",
};
const EQ_CURVES = {
  off: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
  flat: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
  bass: [6, 5, 4, 2, 0, 0, 0, 1, 2, 2],
  vocal: [-2, -1, 0, 2, 4, 4, 3, 1, 0, -1],
  acoustic: [2, 2, 1, 0, 1, 1, 2, 3, 3, 2],
  latenight: [3, 2, 0, -1, 0, 1, 1, 0, -2, -3],
};
export const CROSSFADE_OPTIONS = { "0": "Off", "2": "2 s", "4": "4 s", "6": "6 s", "8": "8 s" };

const rg = { mode: null, eqPreset: null, eqGains: null, crossfade: null, ctx: null, eqIn: null, eqFilters: null, nodes: new WeakMap(), broken: false };

export function replayGainMode() {
  if (rg.mode === null) {
    try {
      const m = localStorage.getItem(RG_KEY);
      rg.mode = m === "track" || m === "album" ? m : "off";
    } catch { rg.mode = "off"; }
  }
  return rg.mode;
}

function clampDb(v) {
  const n = Number(v);
  return Number.isFinite(n) ? Math.max(-12, Math.min(12, Math.round(n * 2) / 2)) : 0;
}

export function eqPreset() {
  if (rg.eqPreset === null) {
    try {
      const p = localStorage.getItem(EQ_PRESET_KEY);
      rg.eqPreset = p && EQ_PRESETS[p] ? p : "off";
    } catch { rg.eqPreset = "off"; }
  }
  return rg.eqPreset;
}

export function eqGains() {
  const preset = eqPreset();
  if (preset !== "custom") return [...(EQ_CURVES[preset] || EQ_CURVES.off)];
  if (rg.eqGains === null) {
    try {
      const parsed = JSON.parse(localStorage.getItem(EQ_GAINS_KEY) || "null");
      rg.eqGains = Array.isArray(parsed) && parsed.length === EQ_BANDS.length ? parsed.map(clampDb) : [...EQ_CURVES.flat];
    } catch { rg.eqGains = [...EQ_CURVES.flat]; }
  }
  return [...rg.eqGains];
}

export function crossfadeSeconds() {
  if (rg.crossfade === null) {
    try {
      const n = Number(localStorage.getItem(XF_KEY) || "0");
      rg.crossfade = [0, 2, 4, 6, 8].includes(n) ? n : 0;
    } catch { rg.crossfade = 0; }
  }
  return rg.crossfade;
}

const audioGraphNeeded = () => replayGainMode() !== "off" || eqPreset() !== "off" || crossfadeSeconds() > 0;

if (typeof window !== "undefined") {
  window.addEventListener("storage", (ev) => {
    if (ev.key === RG_KEY || ev.key === EQ_PRESET_KEY || ev.key === EQ_GAINS_KEY || ev.key === XF_KEY || ev.key === null) {
      rg.mode = null;
      rg.eqPreset = null;
      rg.eqGains = null;
      rg.crossfade = null;
      syncVolumes();
      applyEqFilters();
      refreshSignalPills();
    }
  });
}

function rgTag(tags, key) {
  if (!tags) return undefined;
  let v = tags[key];
  if (v === undefined) {
    for (const k of Object.keys(tags)) {
      if (k.toLowerCase() === key) { v = tags[k]; break; }
    }
  }
  return Array.isArray(v) ? v[0] : v;
}

function parseGainDb(raw) {
  if (raw == null) return null;
  const m = String(raw).trim().match(/^([+-]?\d+(?:\.\d+)?)\s*(?:db)?$/i);
  if (!m) return null;
  const n = Number(m[1]);
  return Number.isFinite(n) ? n : null;
}

function parseR128Db(raw) {
  if (raw == null) return null;
  const s = String(raw).trim();
  if (!/^[+-]?\d+$/.test(s)) return null;
  const n = Number(s);
  return Number.isFinite(n) ? n / 256 + 5 : null; // Q7.8 dB relative to -23 LUFS -> -18 LUFS
}

function parsePeak(raw) {
  if (raw == null) return null;
  const n = Number(String(raw).trim());
  return Number.isFinite(n) && n > 0 ? n : null;
}

function replayGainInfo(tags, mode = replayGainMode()) {
  if (mode === "off" || !tags) return null;
  const order = mode === "album" ? ["album", "track"] : ["track", "album"];
  let db = null;
  let peak = null;
  for (const kind of order) {
    db = parseGainDb(rgTag(tags, `replaygain_${kind}_gain`));
    if (db !== null) {
      peak = parsePeak(rgTag(tags, `replaygain_${kind}_peak`))
        ?? parsePeak(rgTag(tags, `replaygain_${kind === "album" ? "track" : "album"}_peak`));
      break;
    }
    db = parseR128Db(rgTag(tags, `r128_${kind}_gain`));
    if (db !== null) break;
  }
  if (db === null) return null;
  const clamped = Math.max(-24, Math.min(12, db));
  let factor = Math.pow(10, clamped / 20);
  if (peak && factor * peak > 1) factor = 1 / peak; // anti-clipping
  if (!Number.isFinite(factor) || factor <= 0) return null;
  return { db: 20 * Math.log10(factor), factor };
}

/** Linear gain multiplier for a track's tags under ``mode`` ("off", "track", or "album"). */
export function replayGainFactor(tags, mode = replayGainMode()) {
  return replayGainInfo(tags, mode)?.factor ?? 1;
}

const outputVolume = () => Math.max(0, Math.min(1, player.volume * player.fade));

function setAudioParam(param, value) {
  if (!rg.ctx || !param) return;
  try { param.cancelScheduledValues(0); } catch { /* ignore */ }
  param.value = value;
  try { param.setValueAtTime(value, rg.ctx.currentTime); } catch { /* ignore */ }
}

function setNodeGain(gain, value) {
  setAudioParam(gain?.gain, value);
}

/** Lazily create the shared AudioContext + 10-band EQ bus when any Web Audio feature is enabled. */
function ensureAudioGraph() {
  if (rg.broken) return false;
  if (rg.ctx) return true;
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) { rg.broken = true; return false; }
    rg.ctx = new Ctx();
    rg.eqIn = rg.ctx.createGain();
    rg.eqFilters = EQ_BANDS.map((freq, i) => {
      const f = rg.ctx.createBiquadFilter();
      f.type = i === 0 ? "lowshelf" : i === EQ_BANDS.length - 1 ? "highshelf" : "peaking";
      f.frequency.value = freq;
      if (f.type === "peaking") f.Q.value = 1.4;
      f.gain.value = 0;
      return f;
    });
    let prev = rg.eqIn;
    for (const f of rg.eqFilters) { prev.connect(f); prev = f; }
    prev.connect(rg.ctx.destination);
    applyEqFilters();
    return true;
  } catch {
    rg.broken = true;
    return false;
  }
}

function ensureAudioNode(a) {
  if (!a || !ensureAudioGraph()) return null;
  let entry = rg.nodes.get(a);
  if (!entry) {
    try {
      const src = rg.ctx.createMediaElementSource(a);
      const gain = rg.ctx.createGain();
      src.connect(gain);
      gain.connect(rg.eqIn);
      entry = { src, gain };
      rg.nodes.set(a, entry);
    } catch {
      rg.broken = true;
      return null;
    }
  }
  return entry;
}

function applyEqFilters() {
  if (!rg.eqFilters || !rg.ctx) return;
  const gains = eqPreset() === "off" ? EQ_CURVES.off : eqGains();
  for (let i = 0; i < rg.eqFilters.length; i++) {
    setAudioParam(rg.eqFilters[i].gain, gains[i] || 0);
  }
}

/** Apply ReplayGain, EQ routing, and volume/sleep fade to an <audio> element.
 *  Does not create an AudioContext while ReplayGain, EQ, and Crossfade are all off. */
function applyReplayGain(a, track) {
  if (!a) return;
  const mode = replayGainMode();
  const vol = outputVolume();
  if (!audioGraphNeeded()) {
    const entry = rg.nodes.get(a);
    if (entry && rg.ctx) {
      a.volume = 1;
      setNodeGain(entry.gain, vol);
      if (rg.ctx.state === "suspended") rg.ctx.resume().catch(() => {});
    } else {
      a.volume = vol;
    }
    return;
  }
  const entry = ensureAudioNode(a);
  if (!entry) { a.volume = vol; return; }
  a.volume = 1; // keep HTMLMediaElement at unity once routed through GainNode (Firefox/Safari ignore a.volume; Chrome would double-apply it)
  setNodeGain(entry.gain, vol * replayGainFactor(track?.tags, mode));
  applyEqFilters();
  if (rg.ctx.state === "suspended") rg.ctx.resume().catch(() => {});
}

function syncVolumes() {
  if (player.audio) applyReplayGain(player.audio, player.track);
  if (player.spare && gap.fading !== player.spare) {
    const nextTrack = player.spare.dataset.path ? nextUp() : null;
    const t = nextTrack && nextTrack.path === player.spare.dataset.path ? nextTrack : null;
    if (t || rg.nodes.has(player.spare)) applyReplayGain(player.spare, t);
    else player.spare.volume = outputVolume();
  }
}

export function setReplayGainMode(mode) {
  const next = mode === "track" || mode === "album" ? mode : "off";
  if (next === replayGainMode()) return;
  rg.mode = next;
  try { localStorage.setItem(RG_KEY, next); } catch { /* private mode */ }
  syncVolumes();
  refreshSignalPills();
  if (next === "off") {
    toast("Volume leveling off.");
  } else if (player.track) {
    const info = replayGainInfo(player.track.tags, next);
    if (info) {
      const db = `${info.db >= 0 ? "+" : ""}${info.db.toFixed(1)}`;
      toast(tr("Volume leveling: {mode} ({db} dB).", { mode: tr(REPLAYGAIN_MODES[next]), db }));
    } else {
      toast(tr("Volume leveling: {mode} (no ReplayGain tag on this song).", { mode: tr(REPLAYGAIN_MODES[next]) }));
    }
  } else {
    toast(tr("Volume leveling: {mode}.", { mode: tr(REPLAYGAIN_MODES[next]) }));
  }
}

export function setEqPreset(preset) {
  const next = EQ_PRESETS[preset] ? preset : "off";
  const prev = eqPreset();
  rg.eqPreset = next;
  if (next === "custom" && rg.eqGains === null) {
    rg.eqGains = [...(EQ_CURVES[prev] || EQ_CURVES.flat)];
    try { localStorage.setItem(EQ_GAINS_KEY, JSON.stringify(rg.eqGains)); } catch { /* private mode */ }
  }
  try { localStorage.setItem(EQ_PRESET_KEY, next); } catch { /* private mode */ }
  syncVolumes();
  applyEqFilters();
  refreshSignalPills();
  if (next !== prev) toast(next === "off" ? "Equalizer off." : tr("Equalizer: {preset}.", { preset: tr(EQ_PRESETS[next]) }));
}

export function setEqBand(index, db) {
  if (index < 0 || index >= EQ_BANDS.length) return;
  const gains = eqGains();
  gains[index] = clampDb(db);
  rg.eqPreset = "custom";
  rg.eqGains = gains;
  try {
    localStorage.setItem(EQ_PRESET_KEY, "custom");
    localStorage.setItem(EQ_GAINS_KEY, JSON.stringify(gains));
  } catch { /* private mode */ }
  syncVolumes();
  applyEqFilters();
  refreshSignalPills();
}

export function resetEq() {
  rg.eqGains = [...EQ_CURVES.flat];
  rg.eqPreset = "flat";
  try {
    localStorage.setItem(EQ_PRESET_KEY, "flat");
    localStorage.setItem(EQ_GAINS_KEY, JSON.stringify(rg.eqGains));
  } catch { /* private mode */ }
  syncVolumes();
  applyEqFilters();
  refreshSignalPills();
  toast("Equalizer reset to Flat.");
}

export function setCrossfadeSeconds(secs) {
  const n = [0, 2, 4, 6, 8].includes(Number(secs)) ? Number(secs) : 0;
  if (n === crossfadeSeconds()) return;
  rg.crossfade = n;
  try { localStorage.setItem(XF_KEY, String(n)); } catch { /* private mode */ }
  clearTimeout(gap.timer); gap.armed = null;
  syncVolumes();
  refreshSignalPills();
  toast(n ? tr("Smart crossfade: {s} s.", { s: n }) : "Smart crossfade off.");
}

function parseTrackNum(t) {
  const raw = first(t, "tracknumber");
  if (!raw) return null;
  const m = String(raw).match(/^(\d+)/);
  return m ? Number(m[1]) : null;
}

function parseDiscNum(t) {
  const raw = first(t, "discnumber");
  if (!raw) return 1;
  const m = String(raw).match(/^(\d+)/);
  return m ? Number(m[1]) : 1;
}

/** Plexamp-style smart crossfade: crossfade across shuffle/playlists/mixes, but keep consecutive
 *  tracks of the same album untouched so live and gapless albums play seamlessly. */
export function shouldCrossfade(cur, next, {
  seconds = crossfadeSeconds(),
  shuffle = player.shuffle,
  repeat = player.repeat,
  handheld = HANDHELD,
  endOfSong = sleep.endOfSong,
} = {}) {
  if (!seconds || seconds <= 0 || handheld || endOfSong || repeat === "one" || !cur || !next) return false;
  if (cur.path === next.path) return false;
  if (cur.duration && cur.duration < seconds * 2.5) return false;
  const curFolder = trackFolder(cur), nextFolder = trackFolder(next);
  const curAlbum = first(cur, "album"), nextAlbum = first(next, "album");
  const sameAlbum = (curFolder !== null && curFolder === nextFolder && curFolder !== "")
    || (!!curAlbum && curAlbum.toLowerCase() === (nextAlbum || "").toLowerCase());
  if (sameAlbum) {
    if (!shuffle) return false;
    const n1 = parseTrackNum(cur), n2 = parseTrackNum(next);
    if (n1 !== null && n2 !== null && parseDiscNum(cur) === parseDiscNum(next) && n2 === n1 + 1) return false;
  }
  return true;
}

function crossfadePair(oldEl, newEl, oldTrack, newTrack, seconds) {
  const oldNode = ensureAudioNode(oldEl);
  const newNode = ensureAudioNode(newEl);
  if (!oldNode || !newNode || !rg.ctx) return false;
  oldEl.volume = 1;
  newEl.volume = 1;
  const now = rg.ctx.currentTime;
  const vol = outputVolume();
  const mode = replayGainMode();
  const fromGain = vol * replayGainFactor(oldTrack?.tags, mode);
  const toGain = vol * replayGainFactor(newTrack?.tags, mode);
  const steps = 32;
  const fadeOut = new Float32Array(steps);
  const fadeIn = new Float32Array(steps);
  for (let i = 0; i < steps; i++) {
    const p = i / (steps - 1);
    fadeOut[i] = Math.cos(p * Math.PI * 0.5) * fromGain;
    fadeIn[i] = Math.sin(p * Math.PI * 0.5) * toGain;
  }
  try {
    oldNode.gain.gain.cancelScheduledValues(now);
    oldNode.gain.gain.setValueCurveAtTime(fadeOut, now, seconds);
    newNode.gain.gain.cancelScheduledValues(now);
    newNode.gain.gain.setValueCurveAtTime(fadeIn, now, seconds);
  } catch {
    oldNode.gain.gain.cancelScheduledValues(now);
    oldNode.gain.gain.setValueAtTime(fromGain, now);
    oldNode.gain.gain.linearRampToValueAtTime(0, now + seconds);
    newNode.gain.gain.cancelScheduledValues(now);
    newNode.gain.gain.setValueAtTime(0, now);
    newNode.gain.gain.linearRampToValueAtTime(toGain, now + seconds);
  }
  if (rg.ctx.state === "suspended") rg.ctx.resume().catch(() => {});
  return true;
}

function playPrev() {
  const a = player.audio;
  if (a && trackTime(a) > 3) { seekTo(0); return; } // like every player: first back to the start
  if (player.pos > 0) playPos(player.pos - 1);
  else if (player.repeat === "all" && player.order.length > 1) playPos(player.order.length - 1);
  else if (a) seekTo(0);
}

/** The shuffle button goes round: off, shuffle, smart shuffle, off. */
function nextShuffle() {
  if (!player.shuffle) setShuffle(true, false);
  else if (!player.smart) setShuffle(true, true);
  else setShuffle(false, false);
}

function setShuffle(on, smart = player.smart) {
  const was = player.shuffle && player.smart;
  player.shuffle = on;
  if (on) player.smart = smart; // off keeps the preference for the next Shuffle button
  try {
    localStorage.setItem("codetta-shuffle", on ? "1" : "0");
    if (on) localStorage.setItem("codetta-smart-shuffle", smart ? "1" : "0");
  } catch { /* private mode */ }
  if (was) unweave();
  if (player.pos >= 0) {
    // Only what's still queued: songs removed from Up next (or Autoplay's, once it's off) stay gone.
    const current = player.order[player.pos];
    const rest = player.order.filter((i) => i !== current);
    player.order = on ? [current, ...shuffled(rest)] : [...player.order].sort((x, y) => x - y);
    player.pos = player.order.indexOf(current);
  }
  if (on && player.smart) {
    toast("Smart shuffle: your list in random order, with songs that fit mixed in.");
    weaveIn();
  } else if (on && was) toast("Shuffle: your list only.");
  renderPlayerSheet();
  npRender(!!(player.audio && !player.audio.paused));
}

// Up next, by hand. A waiting song is named by ``qi``, its place in player.queue: that stays the same
// while the list is reordered and as songs finish, so a menu opened a moment ago still means the same song.
const waiting = () => player.order.slice(player.pos + 1);
const queueChanged = () => { renderPlayerSheet(); npRender(!!(player.audio && !player.audio.paused)); saveQueue(); };

export const queueSong = (qi) => (waiting().includes(qi) ? player.queue[qi] : null);
export const queueSelecting = () => !!qs.picked;

/** Skip ahead to a waiting song. */
export function queueJump(qi) {
  const pos = player.order.indexOf(qi, player.pos + 1);
  if (pos > player.pos) playPos(pos);
}

/** Bring waiting songs up so they play straight after this one, in the order they were waiting in. */
export function queueToNext(qis) {
  const want = new Set(qis);
  const picked = waiting().filter((qi) => want.has(qi));
  if (!picked.length) return;
  for (const qi of picked) player.queue[qi].auto = false; // chosen by you now, not by Autoplay
  player.order = [...player.order.slice(0, player.pos + 1), ...picked, ...waiting().filter((qi) => !want.has(qi))];
  queueChanged();
}

/** Take waiting songs out of the queue. */
export function queueDrop(qis) {
  const gone = new Set(qis);
  player.order = player.order.filter((qi, k) => k <= player.pos || !gone.has(qi));
  queueChanged();
}

/** Move one waiting song to another place among them (both counted from the top of Up next). */
function queueMove(from, to) {
  const list = waiting();
  if (from === to || from < 0 || to < 0 || from >= list.length || to >= list.length) return;
  const [qi] = list.splice(from, 1);
  list.splice(to, 0, qi);
  // Dropped among your own songs (one of yours comes after it): it's yours now, and Autoplay leaves it be.
  if (player.queue[qi].auto && list.slice(to + 1).some((x) => !player.queue[x].auto)) player.queue[qi].auto = false;
  player.order = [...player.order.slice(0, player.pos + 1), ...list];
  queueChanged();
}

/** Two of them: the one you hear (``player.audio``) and a spare that loads the next song ahead and
 *  takes over as this one ends (see "No gap between songs" below). Each only speaks while it's the one playing. */
function makeAudio() {
  const a = new Audio();
  a.preload = "none";
  const on = (ev, fn) => a.addEventListener(ev, (e) => { if (a === player.audio) fn(e); });
  on("play", () => { player.handoff = null; }); // it's starting: the resume pill gives way to the player (before it's drawn)
  for (const ev of ["play", "pause", "ended", "emptied"]) on(ev, syncPlayer);
  on("timeupdate", npProgress);
  on("timeupdate", reportPlay);
  on("timeupdate", gaplessTick);
  // Pick up where you left off: what's playing is saved as it changes, and now and then while it plays.
  for (const ev of ["play", "pause", "seeked"]) on(ev, () => { if (ev === "play") player.restored = false; saveQueue(); });
  on("timeupdate", () => { if (!a.paused && Date.now() - saved.at > 20000) saveQueue(true); });
  on("loadedmetadata", npProgress);
  on("playing", resumeSeek);
  // Coming back from a pause on an iPhone (see resumePlaying).
  on("pause", () => { pause.at = Date.now(); pause.slept = false; });
  on("playing", () => {
    const nudge = pause.nudge;
    pause.at = 0; pause.slept = false; pause.nudge = false;
    if (nudge && !player.resumeAt) { try { a.currentTime = a.currentTime; } catch { /* plays on as it is */ } } // eslint-disable-line no-self-assign
  });
  // Only ever one of the two is heard: a spare that starts sounding outside a hand-over is stopped.
  a.addEventListener("playing", () => { if (a !== player.audio && gap.handing !== a && gap.fading !== a) a.pause(); });
  on("ended", () => {
    if (sleep.endOfSong) { stopAtSongEnd(); return; }
    if (player.repeat === "one" && player.track) {
      player.reported = null; // another full listen counts as another play
      if (streamPlan(player.track)) {
        player.streamOffset = 0;
        a.src = streamUrl(player.track, 0);
        applyReplayGain(a, player.track);
      } else {
        a.currentTime = 0;
      }
      a.play().catch(() => {});
      syncPlayer();
      return;
    }
    playNext();
  });
  on("timeupdate", sleepTick); // the sleep timer keeps time while the page is asleep too
  on("error", songFailed);
  on("play", () => { if (rg.ctx?.state === "suspended") rg.ctx.resume().catch(() => {}); });
  on("playing", () => { trouble.tries = 0; trouble.skipped = 0; trouble.at = 0; }); // it's sounding: whatever went wrong is over
  // Told to play but no sound coming (no error either: a dropped connection, a phone that let go of the
  // download): the watchdog notices and starts it again where it was.
  // (Data still arriving counts as alive: a slow connection is left to finish, not started over.)
  for (const ev of ["play", "playing", "timeupdate", "progress"]) on(ev, () => { stall.moved = Date.now(); stall.at = a.currentTime; });
  on("play", watchStall);
  // What you want: playing, or paused. A retry after a dropped connection or a stall plays again only if
  // you still want it playing (one that came due after you pressed pause started the song by itself).
  // A reload's own pause, as the song is swapped in again, isn't yours.
  on("play", () => { if (a === player.audio) player.wantPlay = true; });
  on("pause", () => { if (a === player.audio && Date.now() > player.reloading) player.wantPlay = false; });
  return a;
}

// ---- A song that says it's playing but makes no sound ---------------------------------------------------
// The browser sends no error when the download just stops (Wi-Fi to mobile data, a phone suspending the
// app, a busy connection): the player would sit at 0:00 with its pause button showing, for good. While
// it should be playing, the clock is watched; stuck for a while, the song is loaded again at its place
// (as after an error). Three tries, then it waits, paused, for a tap.
const stall = { timer: 0, moved: 0, at: 0, tries: 0, path: null };
const STALL_START_MS = 7000, STALL_MID_MS = 12000;

function watchStall() {
  clearInterval(stall.timer);
  stall.timer = setInterval(() => {
    const a = player.audio, t = player.track;
    if (!a || !t || a.paused || a.ended || player.seeking || document.hidden && a.currentTime > 0) {
      if (!a || a.paused || a.ended) clearInterval(stall.timer);
      return;
    }
    if (stall.path !== t.path) { stall.path = t.path; stall.tries = 0; }
    if (a.currentTime !== stall.at) { stall.at = a.currentTime; stall.moved = Date.now(); stall.tries = 0; return; }
    const limit = a.currentTime < 0.5 ? STALL_START_MS : STALL_MID_MS;
    if (Date.now() - stall.moved < limit) return;
    stall.moved = Date.now();
    if (stall.tries >= 3) {
      clearInterval(stall.timer);
      a.pause();
      toast("This song isn't coming through. Press play to try again.", "error");
      return;
    }
    stall.tries += 1;
    reloadAt(t, a.currentTime || player.resumeAt || 0);
  }, 1000);
}

function playerAudio() {
  if (player.audio) return player.audio;
  player.audio = makeAudio();
  player.spare = makeAudio();
  return player.audio;
}

function streamUrl(t, offset = 0) {
  let url = `/api/stream?path=${encodeURIComponent(t.path)}`;
  const plan = streamPlan(t);
  if (plan) {
    url += `&format=${encodeURIComponent(plan.format)}`;
    if (plan.maxBitrate > 0) url += `&max_bitrate=${plan.maxBitrate}`;
    if (offset > 0.5) url += `&offset=${offset.toFixed(2)}`;
  }
  return url;
}

const FORMAT_NAMES = {
  flac: "FLAC", oggflac: "FLAC", wav: "WAV", aiff: "AIFF", aif: "AIFF", tta: "TTA", wv: "WavPack", wavpack: "WavPack",
  ape: "APE", mp3: "MP3", mp2: "MP2", ogg: "OGG", opus: "Opus", mpc: "MPC", wma: "WMA", dsf: "DSD", dff: "DSD",
};
const fmtKhz = (rate) => (rate ? `${Number((rate / 1000).toFixed(1))} kHz` : "");

/** Display facts for the active stream (transcoded target when active, else the original file). */
function streamFacts(t) {
  if (!t) return [];
  const plan = streamPlan(t);
  if (plan) return [plan.format.toUpperCase(), plan.maxBitrate ? `${plan.maxBitrate} kbps` : ""].filter(Boolean);
  const fmt = (t.format || "").toLowerCase();
  const codec = (t.codec || "").toLowerCase();
  const name = fmt === "m4a" ? (codec.startsWith("alac") || (t.bitrate || 0) >= 500000 ? "ALAC" : "AAC") : (FORMAT_NAMES[fmt] || (t.format || "").toUpperCase());
  const lossless = LOSSLESS_FORMATS.has(fmt) || name === "ALAC" || (fmt === "wma" && codec.includes("lossless"));
  if (lossless && t.bits && t.sample_rate) return [name, `${t.bits}-bit / ${fmtKhz(t.sample_rate)}`];
  return [name, t.bitrate ? `${Math.round(t.bitrate / 1000)} kbps` : ""].filter(Boolean);
}

/** Roon-style audio signal path stages and overall fidelity rating for track ``t``. */
export function signalPath(t, opts = {}) {
  if (!t) return null;
  const quality = opts.quality ?? streamQuality();
  const rgMode = opts.rgMode ?? replayGainMode();
  const eq = opts.eq ?? eqPreset();
  const gains = opts.gains ?? eqGains();
  const crossfade = opts.crossfade ?? crossfadeSeconds();
  const ctxRate = opts.sampleRate ?? (rg.ctx ? rg.ctx.sampleRate : 0);

  const fmt = (t.format || "").toLowerCase();
  const codec = (t.codec || "").toLowerCase();
  const kbps = t.bitrate ? Math.round(t.bitrate / 1000) : 0;
  const bits = t.bits || 0;
  const rate = t.sample_rate || 0;
  const isAlac = fmt === "m4a" && (codec.startsWith("alac") || (t.bitrate || 0) >= 500000);
  const isDsd = fmt === "dsf" || fmt === "dff";
  const fmtName = fmt === "m4a" ? (isAlac ? "ALAC" : "AAC") : (FORMAT_NAMES[fmt] || (t.format || "").toUpperCase() || "Audio");
  const isLossless = LOSSLESS_FORMATS.has(fmt) || isAlac || (fmt === "wma" && codec.includes("lossless"));
  const isHiRes = isLossless && (isDsd || bits > 16 || rate > 48000);

  const srcParts = isDsd
    ? [fmtName, rate ? `${Number((rate / 1_000_000).toFixed(2))} MHz` : ""].filter(Boolean)
    : isLossless
      ? [fmtName, bits ? `${bits}-bit` : "", fmtKhz(rate)].filter(Boolean)
      : [fmtName, kbps ? `${kbps} kbps` : "", fmtKhz(rate)].filter(Boolean);
  const srcSub = [isHiRes ? "Hi-Res lossless file" : isLossless ? "Lossless file" : "Lossy file",
    isLossless && kbps ? `${kbps.toLocaleString()} kbps` : ""].filter(Boolean).join(" · ");

  const plan = opts.plan !== undefined ? opts.plan : streamPlan(t, quality);
  const stages = [{
    id: "source",
    title: "Source",
    value: srcParts.join(" · "),
    detail: srcSub,
    dot: isLossless ? "lossless" : "low",
  }];

  if (plan) {
    stages.push({
      id: "transport",
      title: "Server transcode",
      value: [plan.format.toUpperCase(), plan.maxBitrate ? `${plan.maxBitrate} kbps` : ""].filter(Boolean).join(" · "),
      detail: quality !== "original" ? tr("Stream quality: {mode}", { mode: tr(STREAM_QUALITIES[quality]) }) : "Transcoded for browser playback",
      dot: "low",
    });
  } else {
    stages.push({
      id: "transport",
      title: "Transport",
      value: "Original stream",
      detail: "Direct range stream from your server",
      dot: isLossless ? "lossless" : "low",
    });
  }

  let dspModified = false;
  if (rgMode !== "off") {
    const info = replayGainInfo(t.tags, rgMode);
    if (info) {
      dspModified = true;
      const db = `${info.db >= 0 ? "+" : ""}${info.db.toFixed(1)} dB`;
      stages.push({
        id: "replaygain",
        title: "Volume leveling",
        value: `${tr(REPLAYGAIN_MODES[rgMode])} · ${db}`,
        detail: "ReplayGain adjustment with anti-clipping headroom",
        dot: "enhanced",
      });
    } else {
      stages.push({
        id: "replaygain",
        title: "Volume leveling",
        value: `${tr(REPLAYGAIN_MODES[rgMode])} · 0.0 dB`,
        detail: "No ReplayGain tag on this song",
        dot: isLossless && !plan ? "lossless" : "low",
      });
    }
  }

  if (eq !== "off") {
    const active = gains.some((g) => Math.abs(g) > 0.05);
    if (active) dspModified = true;
    const hi = Math.max(...gains), lo = Math.min(...gains);
    const range = active ? `${hi > 0 ? `+${hi.toFixed(1)}` : hi.toFixed(1)} / ${lo.toFixed(1)} dB` : "Flat (0 dB)";
    stages.push({
      id: "eq",
      title: "10-band equalizer",
      value: tr(EQ_PRESETS[eq] || eq),
      detail: range,
      dot: active ? "enhanced" : (isLossless && !plan ? "lossless" : "low"),
    });
  }

  if (crossfade > 0) {
    stages.push({
      id: "crossfade",
      title: "Smart crossfade",
      value: `${crossfade} s`,
      detail: "Gapless on consecutive album tracks",
      dot: "enhanced",
    });
  }

  const graphActive = rgMode !== "off" || eq !== "off" || crossfade > 0;
  const resampled = graphActive && ctxRate > 0 && rate > 0 && Math.abs(ctxRate - rate) > 100;
  if (resampled) dspModified = true;
  stages.push({
    id: "output",
    title: "Output",
    value: graphActive && ctxRate ? `Web Audio · ${fmtKhz(ctxRate)}` : "Browser audio",
    detail: resampled ? tr("Resampled from {from} to {to}", { from: fmtKhz(rate), to: fmtKhz(ctxRate) })
      : graphActive ? "32-bit float Web Audio pipeline" : "Direct pass-through (DSP bypassed)",
    dot: plan || !isLossless ? "low" : (dspModified ? "enhanced" : "lossless"),
  });

  const tier = plan || !isLossless ? "low" : (dspModified ? "enhanced" : "lossless");
  const rating = plan ? "Transcoded" : !isLossless ? "High quality" : dspModified ? "Enhanced" : isHiRes ? "Hi-Res Lossless" : "Lossless";
  return { tier, rating, stages };
}

function renderFmtPill(el, t) {
  if (!el) return;
  const facts = streamFacts(t);
  const sp = signalPath(t);
  if (!facts.length || !sp) {
    el.hidden = true;
    setKids(el);
    return;
  }
  el.hidden = false;
  el.title = `${tr("Signal path")}: ${tr(sp.rating)}`;
  el.setAttribute("aria-label", `${tr("Signal path")}: ${tr(sp.rating)} (${facts.join(", ")})`);
  setKids(el,
    h("span", { class: `sp-dot ${sp.tier}`, "aria-hidden": "true" }),
    ...facts.flatMap((f, i) => (i ? [" \u00b7 ", f] : [" ", f])));
}

function refreshSignalPills() {
  if (!player.track) return;
  if (np.built && np.els.fmt) renderFmtPill(np.els.fmt, player.track);
  if (ps.els?.fmt) renderFmtPill(ps.els.fmt, player.track);
}

/** Open the Roon-style Signal Path popover for the currently playing song. */
export function openSignalPath() {
  const t = player.track;
  if (!t) return;
  const sp = signalPath(t);
  if (!sp) return;
  const title = first(t, "title") || t.name;
  const artist = (t.tags?.artist || []).join(", ");
  ask({
    title: "Signal path",
    confirmLabel: "Done",
    cancelLabel: null,
    cls: "signal-path-dialog",
    details: h("div", { class: "sp-sheet" },
      h("div", { class: "sp-head" },
        h("span", { class: `sp-badge ${sp.tier}` },
          h("span", { class: `sp-dot ${sp.tier}`, "aria-hidden": "true" }),
          h("span", {}, tr(sp.rating))),
        h("div", { class: "sp-track" },
          h("strong", { dir: "auto", translate: "no" }, title),
          artist ? h("span", { dir: "auto", translate: "no" }, artist) : null)),
      h("ol", { class: "sp-chain" }, sp.stages.map((s) => h("li", { class: "sp-node" },
        h("span", { class: `sp-dot ${s.dot}`, "aria-hidden": "true" }),
        h("div", { class: "sp-node-text" },
          h("span", { class: "sp-node-title" }, tr(s.title)),
          h("strong", { class: "sp-node-val" }, s.value),
          s.detail ? h("span", { class: "sp-node-sub" }, tr(s.detail)) : null)))),
      h("p", { class: "hint sp-foot" }, "Adjust stream quality, ReplayGain, and equalizer in Settings → Listening.")),
  });
}

/** Real duration in seconds: falls back to the file's indexed duration when streaming a live transcode. */
function trackDuration(a, t = player.track) {
  if (a && Number.isFinite(a.duration) && a.duration > 0) return a.duration;
  return Number(t?.duration) || 0;
}

/** Current playback position in seconds, accounting for any server-side transcode offset. */
function trackTime(a = player.audio) {
  return (player.streamOffset || 0) + (a?.currentTime || 0);
}

/** Seek within the active track (native Range seek, or server-side offset reload when transcoded). */
function seekTo(secs) {
  const a = player.audio, t = player.track;
  if (!a || !t) return;
  const d = trackDuration(a, t);
  const clamped = Math.max(0, d ? Math.min(d, secs) : secs);
  if (streamPlan(t)) {
    const playing = !a.paused;
    player.streamOffset = clamped;
    a.src = streamUrl(t, clamped);
    applyReplayGain(a, t);
    if (playing) a.play().catch(() => {});
    npProgress();
    return;
  }
  try { a.currentTime = clamped; } catch { /* ignore */ }
}

// ---- No gap between songs (and Plexamp-style Smart Crossfade) ------------------------------------------
// A few seconds into a song, the spare player starts loading the one after it, so it's ready before
// it's needed. As the song reaches its last moment the spare starts, and the two change places: no
// wait for the network, and no pause while the browser opens the next file. Albums that run on from
// song to song (live sets, mixes, classical) stay in one piece. It's as tight as a browser's own
// players allow (a few hundredths of a second), not exact to the sample.
// When Smart Crossfade is enabled, shuffle/playlists/mixes use an equal-power crossfade while
// consecutive tracks of the same album still stay untouched and gapless.
// A browser that won't let a second player start by itself (it says so once) keeps the usual way:
// the same player loads the next song when this one ends.
// Phones and tablets always keep the usual way. With the screen locked an iPhone won't start a second
// player, and trying leaves the lock screen paused on the next song with the music stopped; with the
// screen on, the second player takes a moment to be heard there, so there was a pause either way.
// Android in the background is untried, and stopping music is worse than a short gap.

const HANDHELD = typeof navigator !== "undefined" && (/iPhone|iPad|iPod|Android/.test(navigator.userAgent)
  || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1)); // an iPad calling itself a Mac

const LEAD = 0.04; // seconds before the end to start the next one: about what a loaded player takes to be heard
const gap = { timer: 0, armed: null, off: HANDHELD, handing: null, fading: null, fadeTimer: 0 }; // handing: spare while starting; fading: old while crossfading out
/** When this song ends, in seconds. A browser sometimes only estimates a file's length (MP3s without a
 *  length table) and can fall short; the length read from the file itself counts when the browser's
 *  is clearly under it, so the next song never starts over the end of this one. */
function songEnd(a) {
  const known = Number(player.track?.duration) || 0;
  if (!Number.isFinite(a.duration) || !a.duration) return known;
  return known - a.duration > 1 ? known : a.duration;
}

/** The full player's cover: as wide as a phone's screen at 3x, never the original (often 3,000 px and
 *  several MB). It shows once it's whole. */
const BIG = 1000;
function bigCover(t) {
  const img = ownShape(h("img", { src: artUrlFor(t, BIG), alt: "", decoding: "async" }));
  if (!(img.complete && img.naturalWidth)) {
    img.classList.add("waiting");
    const show = () => img.classList.remove("waiting");
    img.decode().then(show, show);
  }
  return img;
}

/** The next song's covers, fetched with its sound, so they're there the moment it starts. */
function coversAhead(t) {
  if (!t?.art) return;
  for (const size of [THUMB, BIG]) { const img = new Image(); img.decoding = "async"; img.src = artUrlFor(t, size); }
}

const nextUp = () => {
  if (player.repeat === "one") return null;
  if (player.pos + 1 < player.order.length) return player.queue[player.order[player.pos + 1]];
  if (player.repeat === "all" && player.order.length > 1) return player.queue[player.order[0]];
  return null;
};

function gaplessTick() {
  const a = player.audio, s = player.spare, next = nextUp();
  const end = a ? songEnd(a) : 0;
  if (!a || !s || gap.off || player.restored || sleep.endOfSong || !next || !end) return;
  const cf = shouldCrossfade(player.track, next) ? crossfadeSeconds() : 0;
  const lead = cf > 0 ? cf : LEAD;
  const left = (end - trackTime(a)) / (a.playbackRate || 1);
  if (s.dataset.path !== next.path) { // what's next changed (or nothing's loaded yet): load it, once this song is under way
    if (gap.fading === s) return; // let the previous track finish fading out before reusing the spare
    if (trackTime(a) < 5 && left > Math.max(15, cf + 10)) return;
    clearTimeout(gap.timer); gap.armed = null;
    s.dataset.path = next.path;
    s.preload = "auto";
    s.src = streamUrl(next);
    s.load();
    coversAhead(next);
    return;
  }
  if (left > lead + 1.5) { if (gap.armed) { clearTimeout(gap.timer); gap.armed = null; } return; } // not the end (or you went back)
  if (gap.armed === next.path || a.paused || s.readyState < 3) return;
  gap.armed = next.path;
  gap.timer = setTimeout(() => handOver(next, cf), Math.max(0, (left - lead) * 1000));
}

function handOver(next, cf = 0) {
  const a = player.audio, s = player.spare, from = player.path, curTrack = player.track;
  if (gap.armed !== next.path || !a || a.paused || sleep.endOfSong || nextUp() !== next || s.dataset.path !== next.path) { gap.armed = null; return; }
  const lead = cf > 0 ? cf : LEAD;
  const left = (songEnd(a) - trackTime(a)) / (a.playbackRate || 1);
  if (left > lead + 1.5) { gap.armed = null; return; }
  if (left > lead + 0.012) { gap.timer = setTimeout(() => handOver(next, cf), (left - lead) * 1000); return; } // woke early: wait out the rest
  const didCrossfade = cf > 0 && crossfadePair(a, s, curTrack, next, cf);
  if (!didCrossfade) applyReplayGain(s, next);
  gap.handing = s;
  s.play().then(() => {
    gap.handing = null;
    // Meanwhile the song may have ended and moved on the usual way, or you skipped: then this start wasn't needed.
    if (player.audio !== a || player.path !== from || nextUp() !== next) { if (player.audio !== s) s.pause(); return; }
    takeOver(next, from, didCrossfade ? cf : 0);
  }).catch((err) => {
    gap.handing = null; gap.armed = null;
    if (didCrossfade) applyReplayGain(a, curTrack);
    if (err?.name !== "AbortError") gap.off = true; // not allowed here: the usual way from now on (a start cut short by a skip isn't that)
  });
}

/** The spare is playing the next song: it becomes the player, and the old one plays out its last moment (or crossfades out). */
function takeOver(t, from, cf = 0) {
  const old = player.audio;
  player.audio = player.spare;
  player.spare = old;
  gap.armed = null;
  player.pos = player.pos + 1 < player.order.length ? player.pos + 1 : 0;
  nowPlaying(t);
  // The old one has a moment left to play out (or cf seconds when crossfading). Then it's silenced
  // whatever it thinks: if its clock and its sound had drifted apart, it could otherwise carry on.
  clearTimeout(gap.fadeTimer);
  gap.fading = cf > 0 ? old : null;
  const free = () => {
    if (gap.fading === old) gap.fading = null;
    if (player.spare === old && old.dataset.path === from) { old.pause(); delete old.dataset.path; old.removeAttribute("src"); old.load(); }
  };
  old.addEventListener("ended", free, { once: true });
  gap.fadeTimer = setTimeout(free, cf > 0 ? Math.round(cf * 1000) + 150 : 400);
  saveQueue();
  syncPlayer();
}

// ---- Sleep timer ---------------------------------------------------------------------------------------
// Music to fall asleep to: after 15 minutes to an hour, the music fades out and pauses; or it stops at the
// end of the song that's playing. The clock is the wall clock, checked every second and as the song plays,
// so a phone that slept the page in between still stops on time. The queue stays as it was, so play picks
// up again in the morning. (An iPhone doesn't let a page change the volume: there it just pauses.)

const SLEEP_FADE = 10; // seconds the music takes to fade out
const sleep = { until: 0, endOfSong: false, timer: 0 };
const sleepOn = () => sleep.endOfSong || sleep.until > 0;

function sleepLeft() {
  if (!sleep.until) return "";
  const s = Math.max(0, Math.round((sleep.until - Date.now()) / 1000));
  return s >= 60 ? `${Math.ceil(s / 60)} min` : `${s} s`;
}

/** Start the sleep timer: ``minutes``, "song" (the end of this song), or 0 to switch it off. */
export function setSleepTimer(minutes) {
  clearInterval(sleep.timer);
  restoreVolume();
  sleep.until = typeof minutes === "number" && minutes > 0 ? Date.now() + minutes * 60_000 : 0;
  sleep.endOfSong = minutes === "song";
  if (sleep.until) sleep.timer = setInterval(sleepTick, 1000);
  if (sleep.endOfSong) { clearTimeout(gap.timer); gap.armed = null; } // no hand-over to the next song
  showSleep();
  if (minutes === "song") toast("Sleep timer: the music stops at the end of this song.");
  else if (sleep.until) toast(`Sleep timer: the music stops in ${minutes >= 60 ? "1 hour" : `${minutes} minutes`}.`);
  else toast("Sleep timer off.");
}

function restoreVolume() {
  if (player.fade === 1) return;
  player.fade = 1;
  syncVolumes();
}

function sleepTick() {
  if (!sleep.until) return;
  const left = (sleep.until - Date.now()) / 1000;
  const a = player.audio;
  if (left <= 0) {
    sleep.until = 0;
    clearInterval(sleep.timer);
    if (a && !a.paused) a.pause();
    restoreVolume(); // for the morning: paused, at the volume it had
    showSleep();
    return;
  }
  if (left <= SLEEP_FADE && a && !a.paused) {
    player.fade = Math.max(0, left / SLEEP_FADE);
    syncVolumes();
  }
  showSleep();
}

/** The song ended with "End of this song" set: stop there, ready on the next song for a tap on play. */
function stopAtSongEnd() {
  sleep.endOfSong = false;
  showSleep();
  const nextPos = player.repeat === "one" ? -1
    : player.pos + 1 < player.order.length ? player.pos + 1
      : player.repeat === "all" && player.order.length > 1 ? 0 : -1;
  if (nextPos >= 0) {
    player.pos = nextPos;
    const t = player.queue[player.order[player.pos]];
    const a = player.audio;
    a.dataset.path = t.path;
    a.src = streamUrl(t);
    nowPlaying(t);
  }
  saveQueue();
  syncPlayer();
}

function sleepMenu(btn) {
  const choices = [[15, "15 minutes"], [30, "30 minutes"], [45, "45 minutes"], [60, "1 hour"], ["song", "End of this song"]];
  const group = sleep.until ? `Stops in ${sleepLeft()}` : sleep.endOfSong ? "Stops at the end of this song" : "Stop the music after";
  openToolsMenu(btn, [
    ...choices.map(([m, label]) => ({ group, icon: "moon", label, run: () => setSleepTimer(m) })),
    ...(sleepOn() ? [{ group, icon: "close", label: "Turn off the sleep timer", run: () => setSleepTimer(0) }] : []),
  ]);
}

/** The moon buttons (the player and the desktop bar): lit while the timer runs, with the time left. */
function showSleep() {
  const label = sleep.until ? `Sleep timer: stops in ${sleepLeft()}` : sleep.endOfSong ? "Sleep timer: stops at the end of this song" : "Sleep timer";
  for (const b of [ps.els?.sleep, np.els?.sleep]) {
    if (!b) continue;
    b.classList.toggle("on", sleepOn());
    b.setAttribute("aria-label", label);
    b.title = label;
    const text = b.querySelector(".sleep-left");
    if (text) { text.textContent = sleepLeft(); text.hidden = !sleep.until; }
  }
}

const sleepButton = (cls) => {
  const b = h("button", { class: cls, type: "button", "aria-haspopup": "menu", "aria-label": "Sleep timer", title: "Sleep timer" },
    icon("moon"), h("span", { class: "sleep-left", hidden: true }));
  b.addEventListener("click", () => sleepMenu(b));
  return b;
};

/** Count a play once it's really been listened to (half the song, or 4 minutes), as scrobblers do. */
function reportPlay() {
  const a = player.audio;
  const d = trackDuration(a);
  if (!a || !player.path || player.reported === player.path || !d) return;
  if (trackTime(a) >= Math.min(d / 2, 240)) {
    player.reported = player.path;
    api("POST", "/api/played", { path: player.path }).catch(() => { /* a missed count isn't worth a message */ });
  }
}

/** Pause whatever is playing (or trying to: a browser with no sound device never gets past starting). */
export function pausePlayback() {
  player.audio?.pause();
  syncPlayer();
}

/** Play / Shuffle on an album page: the whole list from the top, or shuffled from a random song
 * (Play turns shuffle off, Shuffle turns it on, like a music app). */
export async function playAll(list, shuffle = false) {
  const playable = list.filter((x) => !x.error && canPlay(x.format));
  if (!playable.length) return;
  player.shuffle = shuffle;
  try { localStorage.setItem("codetta-shuffle", shuffle ? "1" : "0"); } catch { /* private mode */ }
  const t = shuffle ? playable[Math.floor(Math.random() * playable.length)] : playable[0];
  buildQueue(t, playable);
  player.smartGen += 1;
  if (shuffle && player.smart) weaveIn();
  await startTrack(t);
}

/** Play this song now and let Autoplay build what follows from it (a "radio" from one song):
 *  the queue is just the song, Autoplay is switched on, and the songs like it arrive before it ends. */
export async function playNow(t) {
  if (t.error || !canPlay(t.format)) { toast("This browser can't play that file."); return; }
  if (!player.autoplay) setAutoplay(true);
  player.played = []; // what follows is like this song, not like what was playing before
  buildQueue(t, [t]);
  await startTrack(t);
}

/** Add songs to the queue: straight after the one playing (``next``), or after everything you queued
 *  yourself (and before the songs Autoplay added). With nothing playing, they just start. */
export function queueTracks(list, next = false) {
  const fresh = list.filter((x) => !x.error && canPlay(x.format));
  if (!fresh.length) { toast("This browser can't play that."); return; }
  if (!player.track) { playAll(fresh); return; }
  let at = player.pos + 1;
  if (!next) {
    at = player.order.length;
    for (let k = player.pos + 1; k < player.order.length; k++) if (player.queue[player.order[k]].auto) { at = k; break; }
  }
  for (const x of fresh) {
    player.queue.push({ ...x, auto: false });
    player.order.splice(at++, 0, player.queue.length - 1);
  }
  renderPlayerSheet();
  npRender(!!(player.audio && !player.audio.paused));
  toast(next ? (fresh.length === 1 ? "Playing next" : `${fresh.length} songs play next`) : (fresh.length === 1 ? "Added to the queue" : `Added ${fresh.length} songs to the queue`), "success");
}

/** Play ``t`` (or pause it, if it's playing), with the songs on screen (or ``from``) as the queue. */
export async function togglePlay(t, from = null) {
  const a = playerAudio();
  if (player.path === t.path) {
    if (a.paused) resumePlaying(); else a.pause();
    return;
  }
  // Tapping a song plays the list from there, in its order, like the Play button: only the Shuffle
  // button (or the player's shuffle, once it's playing) mixes it up.
  if (player.shuffle) {
    player.shuffle = false;
    try { localStorage.setItem("codetta-shuffle", "0"); } catch { /* private mode */ }
  }
  buildQueue(t, from);
  await startTrack(t);
}

/** ``t`` is the song playing now: the rows, the lock screen, lyrics and Autoplay follow from here. */
function nowPlaying(t) {
  player.resumeAt = 0;
  player.streamOffset = 0;
  player.path = t.path;
  player.track = t;
  player.reported = null;
  if (player.played.at(-1) !== t.path) player.played.push(t.path);
  if (player.played.length > 2000) player.played.splice(0, player.played.length - 2000);
  lyr.path = null; // fetched again for the new track when shown
  lyr.offset = 0;
  player.restored = false;
  lockScreen(t);
  if (player.autoplay && player.repeat === "off" && player.pos + 1 >= player.order.length) extendQueue(); // ready before this one ends
}

async function startTrack(t) {
  const a = playerAudio();
  clearTimeout(gap.timer); gap.armed = null;
  clearTimeout(gap.fadeTimer); gap.fading = null;
  if (player.spare && !player.spare.paused) player.spare.pause(); // a hand-over or crossfade that was running
  a.dataset.path = t.path;
  a.src = streamUrl(t);
  applyReplayGain(a, t);
  nowPlaying(t);
  clearTimeout(trouble.timer);
  try {
    await a.play();
  } catch { /* a file that won't load is the "error" event's (songFailed); a start the browser didn't allow
               (a phone in the background) leaves the song there, paused, for a tap */ }
  syncPlayer();
}

// ---- When a song won't load --------------------------------------------------------------------------
// A phone moves between Wi-Fi and mobile data, a server restarts, a file turns out to be one this browser
// can't read. None of them should end the listening: the queue and the place in the song are kept.
// - The server can't be reached: try again for about a minute, from where the song had got to, then
//   wait, paused, for a tap on play.
// - The server answers and the file is there, but it won't play (or the file is gone): say so once and
//   move on to the next song. Three in a row and it stops trying, paused.

const trouble = { tries: 0, skipped: 0, timer: 0, at: 0, path: null };
const WAITS = [1, 2, 4, 8, 15, 30]; // seconds between tries while the server can't be reached

/** Load the song again from ``at`` seconds in, and play. */
function reloadAt(t, at) {
  const a = player.audio;
  if (!a || player.track !== t) return;
  player.reloading = Date.now() + 1500; // the pause the new src brings isn't yours
  a.dataset.path = t.path;
  if (streamPlan(t)) {
    player.streamOffset = at > 1 ? at : 0;
    a.src = streamUrl(t, player.streamOffset);
    player.resumeAt = 0;
  } else {
    player.streamOffset = 0;
    a.src = streamUrl(t) + (at > 1 ? `#t=${Math.floor(at)}` : "");
    player.resumeAt = at > 1 ? at : 0;
    if (at > 1) a.addEventListener("loadedmetadata", () => { try { a.currentTime = at; } catch { /* from the top */ } }, { once: true });
  }
  applyReplayGain(a, t);
  if (player.wantPlay === false) { syncPlayer(); return; } // paused since it went wrong: ready where it was, not playing
  a.play().catch(() => { /* still not loading: the "error" event comes back here; not allowed: paused for a tap */ }).finally(syncPlayer);
}

async function songFailed() {
  const a = player.audio, t = player.track;
  if (!a?.error || !t || !player.path) return; // an old song's failure arriving late
  const code = a.error.code; // 2: the connection, 3: the file's contents, 4: can't open it (or couldn't fetch it)
  trouble.at = Math.max(trouble.at && player.path === trouble.path ? trouble.at : 0, trackTime(a) || player.resumeAt || 0);
  trouble.path = t.path;
  clearTimeout(trouble.timer);
  let reach = "down";
  try {
    const res = await fetch(streamUrl(t), { headers: { Range: "bytes=0-1" }, cache: "no-store" });
    reach = res.ok ? "ok" : res.status === 401 ? "signed-out" : res.status === 404 ? "gone" : "down";
  } catch { /* no answer at all */ }
  if (player.track !== t || !a.error) return; // you moved on meanwhile
  if (reach === "signed-out") { stopPlayer(); return; }
  // The server and the file are fine, and it failed part-way or on the connection: a blip. Straight back in.
  if (reach === "ok" && (code === 2 || trouble.at > 1) && trouble.tries < 3) { trouble.tries += 1; reloadAt(t, trouble.at); return; }
  if (reach === "ok" || reach === "gone") { // this file itself
    toast(reach === "gone" ? "That song's file isn't there any more." : "This browser can't play that file.", "error");
    trouble.tries = 0; trouble.at = 0; trouble.skipped += 1;
    if (trouble.skipped < 3 && canGoOn()) playNext(); else { trouble.skipped = 0; syncPlayer(); }
    return;
  }
  if (trouble.tries < WAITS.length) { // can't reach the server: wait a little longer each time
    const wait = WAITS[trouble.tries];
    trouble.tries += 1;
    trouble.timer = setTimeout(() => { if (player.track === t) reloadAt(t, trouble.at); }, wait * 1000);
    return;
  }
  trouble.tries = 0;
  toast("Can't reach your Codetta server. Press play to try again.", "error");
  syncPlayer();
}

// On an iPhone (and Safari), a player that has sat paused can come back with its clock running and
// no sound: the phone let go of the sound while nothing was playing, and "play" alone doesn't always
// get it back. Two things do, and both were already how a restored song starts:
// - after a short pause, set the place again as the sound starts (a seek to where it already is);
// - after a long one (two minutes), or when the app was put away while paused, load the song again
//   at its place: a fresh start for the phone's player, which costs a moment and can't come back silent.
// Other browsers just play.
const WEBKIT = typeof navigator !== "undefined" && /AppleWebKit/.test(navigator.userAgent) && !/Chrome|Chromium|Edg\//.test(navigator.userAgent);
const pause = { at: 0, slept: false, nudge: false }; // when it was paused; whether the app was put away meanwhile
const LONG_PAUSE = 2 * 60 * 1000, SHORT_PAUSE = 3000;

/** Play, from a pause or from a song that had stopped loading. */
function resumePlaying() {
  const a = player.audio;
  if (!a || !player.track) return;
  if (a.error || !a.getAttribute("src")) { trouble.tries = 0; reloadAt(player.track, trouble.path === player.path ? trouble.at : 0); return; }
  const idle = pause.at ? Date.now() - pause.at : 0;
  if (WEBKIT && !player.restored && trackTime(a) > 1 && (pause.slept || idle > LONG_PAUSE)) { reloadAt(player.track, trackTime(a)); return; }
  pause.nudge = WEBKIT && idle > SHORT_PAUSE;
  applyReplayGain(a, player.track);
  a.play().catch(() => {});
}

/** The lock screen and headphone controls for the song that's loaded. */
function lockScreen(t) {
  const a = player.audio;
  if (typeof navigator !== "undefined" && "mediaSession" in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: first(t, "title") || t.name, artist: (t.tags.artist || []).join(", "), album: first(t, "album"),
      artwork: t.art ? [{ src: artUrlFor(t, 512), sizes: "512x512" }] : [],
    });
    navigator.mediaSession.setActionHandler("play", resumePlaying);
    navigator.mediaSession.setActionHandler("pause", () => a.pause());
    navigator.mediaSession.setActionHandler("seekto", (d) => { if (d.seekTime != null) seekTo(d.seekTime); });
    try {
      navigator.mediaSession.setActionHandler("nexttrack", canGoOn() ? playNext : null);
      navigator.mediaSession.setActionHandler("previoustrack", playPrev);
    } catch { /* older browsers */ }
  }
}

// ---- Pick up where you left off -----------------------------------------------------------------------
// What's playing (the queue, the song, how far in) is saved on the server, in the same place music apps
// save theirs. Open Codetta on another device, or come back to this one, and it's there, paused where
// it was: press play to carry on. Nothing is kept in step live: it's saved, and read when you arrive.

const SAVED_KEY = "codetta-queue-saved"; // the server's stamp of this browser's last save: "that one was mine"
const CLOSED_KEY = "codetta-queue-closed"; // the stamp of a queue closed here with ×: it stays closed on this device
const saved = { at: 0, timer: 0, closing: null };

/** × means "I'm done with this": note which saved queue that was, so coming back to the app doesn't
 *  put it on screen again. It returns once something newer has played, here or anywhere else. */
function closeSaved() {
  clearTimeout(saved.timer);
  const note = (d) => { try { localStorage.setItem(CLOSED_KEY, String(d.changed)); } catch { /* private mode */ } };
  saved.closing = api("GET", "/api/queue").then(note).catch(() => { /* it may come back once; × closes it again */ });
}

function deviceName() {
  const ua = navigator.userAgent;
  const what = /iPhone/.test(ua) ? "iPhone" : /iPad/.test(ua) ? "iPad" : /Android/.test(ua) ? "Android"
    : /Windows/.test(ua) ? "Windows" : /Macintosh|Mac OS/.test(ua) ? "Mac" : /Linux/.test(ua) ? "Linux" : "";
  return what ? `Codetta on ${what}` : "Codetta";
}

function saveQueue(now = false) {
  if (!player.track || player.restored) return; // nothing playing, or only shown: the saved one stands
  const run = () => {
    if (!player.track) return;
    saved.at = Date.now();
    const start = Math.max(0, player.pos - 100); // up to a thousand songs, from a little before the one playing
    const order = player.order.slice(start, start + 1000);
    api("PUT", "/api/queue", { paths: order.map((qi) => player.queue[qi].path), current: player.pos - start,
      position: Math.floor(trackTime(player.audio)), device: deviceName(),
      playing: !!player.audio && !player.audio.paused })
      .then((d) => {
        try {
          localStorage.setItem(SAVED_KEY, String(d.changed));
          if (!player.track) localStorage.setItem(CLOSED_KEY, String(d.changed)); // closed while this was on its way
        } catch { /* private mode */ }
      })
      .catch(() => { /* saved again in a moment */ });
  };
  clearTimeout(saved.timer);
  if (now) run(); else saved.timer = setTimeout(run, 1200);
}

/** Bring back what was last playing (here or on another device), paused where it was. Only when
 *  nothing is playing here; a queue brought back but not yet played is refreshed the same way. */
export async function resumeQueue() {
  const busy = () => !!player.audio && !player.audio.paused; // playing here: nothing to pick up
  if (busy()) return;
  await saved.closing; // a × pressed a moment ago is noted first
  let d;
  try { d = await api("GET", "/api/queue"); } catch { return; }
  if (busy() || !d.tracks?.length) return;
  let mine = false;
  try {
    mine = localStorage.getItem(SAVED_KEY) === String(d.changed);
    if (localStorage.getItem(CLOSED_KEY) === String(d.changed)) return; // closed here, and nothing has played since
  } catch { /* private mode */ }
  if (player.track && !player.restored && mine) return; // paused here, and nothing has played elsewhere since
  if (Date.now() / 1000 - d.changed > 14 * 86400) return; // a fortnight old: not "where you left off" any more
  const tracks = d.tracks.filter((x) => canPlay(x.format));
  const wanted = d.tracks[d.current];
  const at = Math.max(0, tracks.indexOf(wanted));
  const t = tracks[at];
  if (!t) return;
  const position = t === wanted ? d.position : 0;
  if (player.restored && player.path === t.path && Math.abs(trackTime(player.audio) - position) < 2) return; // already showing it
  const a = playerAudio();
  player.queue = tracks; player.order = tracks.map((_, i) => i); player.pos = at;
  player.track = t; player.path = t.path; player.reported = null; player.played = [t.path]; player.restored = true;
  lyr.path = null; lyr.offset = 0;
  a.preload = "metadata";
  a.dataset.path = t.path;
  // The place is part of the address ("#t=" starts the file there), set again once the file's length is
  // known, and once more as the sound starts (resumeSeek): each alone has failed on some browser.
  if (streamPlan(t)) {
    player.streamOffset = position > 0 ? position : 0;
    a.src = streamUrl(t, player.streamOffset);
    player.resumeAt = 0;
  } else {
    player.streamOffset = 0;
    a.src = streamUrl(t) + (position > 0 ? `#t=${position}` : "");
    player.resumeAt = position > 0 ? position : 0;
    if (position > 0) a.addEventListener("loadedmetadata", () => { try { a.currentTime = position; } catch { /* starts from the top */ } }, { once: true });
  }
  lockScreen(t);
  syncPlayer();
  renderPlayerSheet();
  // From another device: one small pill ("Resume playing from Narjo") stands in for the player until
  // it plays. Brought back on this same device: the paused player, as it was.
  player.handoff = mine ? null : (d.device || "another device");
  npRender(false);
}
/** A song brought back part-way starts to sound. On iPhone and Safari, a place set before the first
 *  play moves the clock (the time, the lyrics) but not always the sound, which starts from the top:
 *  seeking again now, while it's playing, moves both. Other browsers don't need the extra seek. */
function resumeSeek() {
  const at = player.resumeAt, a = player.audio;
  if (!at || !a) return;
  player.resumeAt = 0;
  const now = a.currentTime;
  if (Math.abs(now - at) > 5) { try { a.currentTime = at; } catch { /* plays from where it is */ } }
  else if (WEBKIT) { try { a.currentTime = now; } catch { /* plays from where it is */ } }
}

if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if ($("#app")?.hidden !== false) return; // not signed in yet
    // Going to the background: only a device that's playing saves (a paused one saved when it paused, and
    // saving again later would put its old place over what another device has played since).
    if (document.hidden) {
      if (player.audio?.paused && pause.at) pause.slept = true; // put away while paused: the phone may let the sound go
      if (player.track && !player.restored && player.audio && !player.audio.paused) saveQueue(true);
      return;
    }
    // Coming back with nothing playing here: see whether there's something newer to pick up.
    if (player.audio?.paused !== false) resumeQueue();
  });
}

function stopPlayer() {
  if (!player.audio) return;
  clearTimeout(gap.timer); gap.armed = null; player.resumeAt = 0; player.streamOffset = 0;
  clearTimeout(gap.fadeTimer); gap.fading = null;
  clearTimeout(trouble.timer); trouble.tries = 0; trouble.at = 0;
  if (sleepOn()) { clearInterval(sleep.timer); restoreVolume(); sleep.until = 0; sleep.endOfSong = false; showSleep(); } // nothing left to stop
  for (const a of [player.audio, player.spare]) { a.pause(); delete a.dataset.path; a.removeAttribute("src"); a.load(); }
  player.path = null;
  player.track = null;
  player.queue = []; player.order = []; player.pos = -1;
  if ($("#player-dialog").open) closeDialog($("#player-dialog"));
  syncPlayer();
  closeSaved();
}

/** Reflect what's playing on the rows (button, progress line, spinning disc). */
export function syncPlayer() {
  const playing = player.audio && !player.audio.paused && !player.audio.ended;
  if ("mediaSession" in navigator) { // the lock screen's play/pause button shows the right one
    try { navigator.mediaSession.playbackState = !player.track ? "none" : playing ? "playing" : "paused"; } catch { /* older browsers */ }
  }
  let disc = null;
  for (const [path, { row, track }] of state.rows) {
    const current = path === player.path;
    row.classList.toggle("is-current", current);
    row.classList.toggle("playing", current && !!playing);
    if (current) disc = discInfo()?.discOf(track) ?? null;
    const btn = $(".play-btn", row);
    if (!btn) continue;
    const on = current && playing;
    // Only the row whose button changes is redrawn: a folder of a thousand songs has a thousand of these,
    // and this runs on every play and pause.
    const shown = on ? "pause" : "play";
    if (btn.dataset.shows === shown) continue;
    btn.dataset.shows = shown;
    btn.replaceChildren(icon(on ? "pause" : "play"), h("span", { class: "play-label" }, on ? "Pause" : "Play"));
    btn.setAttribute("aria-label", `${on ? "Pause" : "Play"} ${first(track, "title") || track.name}`);
  }
  for (const head of els.tracks.querySelectorAll(".disc-head")) {
    head.classList.toggle("spinning", !!playing && head.dataset.disc === String(disc) && player.folder === state.path);
  }
  npRender(!!playing);
  renderPlayerSheet();
}

// ---- Swipes (touch screens) ------------------------------------------------------------------------

/** One finger dragged across ``el``. ``take(s)`` says whether this drag is ours once its direction is
 *  known (``s.axis`` is "x" or "y", ``s.dx``/``s.dy`` how far); if not, the page scrolls as usual.
 *  ``move`` follows the finger, ``end`` gets how fast it left (px/ms) and whether it was cut short.
 *  Sliders and text fields keep their own touches. */
function onSwipe(el, { take, move, end }) {
  let s = null;
  el.addEventListener("touchstart", (ev) => {
    s = null;
    if (ev.touches.length !== 1 || ev.target.closest?.("input, textarea, select, .ps-grip")) return; // a grip drags its song, not the player
    const p = ev.touches[0];
    s = { x: p.clientX, y: p.clientY, at: ev.timeStamp, axis: "", dx: 0, dy: 0, target: ev.target };
  }, { passive: true });
  el.addEventListener("touchmove", (ev) => {
    if (!s) return;
    const p = ev.touches[0];
    s.dx = p.clientX - s.x; s.dy = p.clientY - s.y;
    if (!s.axis) {
      if (ev.touches.length !== 1) { s = null; return; }
      if (Math.abs(s.dx) < 10 && Math.abs(s.dy) < 10) return;
      s.axis = Math.abs(s.dx) > Math.abs(s.dy) ? "x" : "y";
      if (!take(s)) { s = null; return; }
    }
    if (ev.cancelable) ev.preventDefault(); // ours: the page stays put
    move?.(s);
  }, { passive: false });
  const done = (cancelled) => (ev) => {
    const was = s;
    s = null;
    if (!was?.axis) return;
    const ms = Math.max(1, ev.timeStamp - was.at);
    end(was, { speed: Math.hypot(was.dx, was.dy) / ms, cancelled });
  };
  el.addEventListener("touchend", done(false));
  el.addEventListener("touchcancel", done(true));
}

const SWIPE = 60; // how far sideways counts as "next" or "previous"

function swipeSkip(dx) {
  if (dx < 0) { if (canGoOn()) playNext(); } else playPrev();
}

/** The pill: up opens the player, sideways skips. Not on the desktop's docked bar. */
function npSwipes(box) {
  onSwipe(box, {
    take: (s) => !document.documentElement.classList.contains("desk") && (s.axis === "x" || s.dy < 0),
    end: (s, { cancelled }) => {
      if (cancelled) return;
      if (s.axis === "y") { if (s.dy < -30) openPlayerSheet(); } else if (Math.abs(s.dx) > SWIPE) swipeSkip(s.dx);
    },
  });
}

/** The player: pull it down to close it (it follows your finger); sideways on the cover skips.
 *  A list that's scrolled keeps the pull for itself until it's back at its top. */
function psSwipes(d) {
  const rest = () => { d.style.removeProperty("translate"); d.style.removeProperty("transition"); };
  onSwipe(d, {
    take: (s) => {
      if (s.axis === "x") return ps.tab === "now";
      const list = s.target.closest?.(".ps-panel");
      return s.dy > 0 && !(list && list.scrollTop > 0);
    },
    move: (s) => {
      if (s.axis !== "y") return;
      d.style.transition = "none";
      d.style.translate = `0 ${Math.max(0, s.dy)}px`;
    },
    end: (s, { speed, cancelled }) => {
      if (s.axis === "x") { if (!cancelled && Math.abs(s.dx) > SWIPE) swipeSkip(s.dx); return; }
      const away = !cancelled && (s.dy > 120 || (s.dy > 30 && speed > 0.5));
      if (reducedMotion()) { rest(); if (away) d.close(); return; }
      d.style.transition = "translate 190ms ease-out";
      d.style.translate = away ? `0 ${d.offsetHeight}px` : "0 0";
      setTimeout(() => { if (away && d.open) d.close(); rest(); }, 200);
    },
  });
}

// ---- Now playing: a pill that grows out of a circle at the bottom centre ----------------------------

const np = { built: false, els: {} };

function npBuild() {
  if (np.built) return;
  const box = $("#now-playing");
  const e = np.els;
  e.art = h("span", { class: "np-art", "aria-hidden": "true" });
  e.title = h("span", { class: "np-title", dir: "auto" });
  e.artist = h("span", { class: "np-artist", dir: "auto" });
  e.info = h("button", { class: "np-info", type: "button", title: "Open the player (queue, lyrics)", onclick: openPlayerSheet }, e.title, e.artist);
  e.time = h("span", { class: "np-time" });
  e.play = h("button", { class: "np-play", type: "button", onclick: () => player.track && togglePlay(player.track) });
  e.close = h("button", { class: "np-close", type: "button", "aria-label": "Stop", title: "Stop", onclick: stopPlayer }, icon("close"));
  e.next = h("button", { class: "np-next", type: "button", "aria-label": "Next song", title: "Next", onclick: playNext }, icon("next"));
  e.art.addEventListener("click", openPlayerSheet);
  // On a desktop: show the cover big at the foot of the sidebar instead (desk.js), and back.
  e.expand = h("button", { class: "np-expand", type: "button", "aria-label": "Show the cover in the sidebar", title: "Expand",
    onclick: () => document.dispatchEvent(new CustomEvent("codetta:side-art", { detail: true })) }, icon("chevron"));
  e.seek = h("input", { class: "np-seek", type: "range", min: "0", max: "1000", value: "0", step: "1", "aria-label": "Position in the song" });
  e.seek.addEventListener("input", () => {
    player.seeking = true;
    const d = trackDuration(player.audio);
    if (d) e.time.textContent = `${fmtDuration((e.seek.value / 1000) * d)} / ${fmtDuration(d)}`;
  });
  e.seek.addEventListener("change", () => {
    const d = trackDuration(player.audio);
    if (d) seekTo((e.seek.value / 1000) * d);
    player.seeking = false;
  });
  e.heart = h("span", { class: "np-heart" }); // a quick favourite, without opening the player
  // For the bar docked along the bottom of a desktop (CSS shows these there): the rest of the controls,
  // what's streaming, the panel's switch and the volume. The line of progress runs along the bar's top edge.
  e.prev = h("button", { class: "np-more np-prev", type: "button", "aria-label": "Previous song", title: "Previous", onclick: playPrev }, icon("prev"));
  e.shuffle = h("button", { class: "np-more np-toggle", type: "button", "aria-label": "Shuffle", title: "Shuffle", onclick: nextShuffle }, icon("shuffle"));
  e.repeat = h("button", { class: "np-more np-toggle np-repeat", type: "button", "aria-label": "Repeat", title: "Repeat", onclick: nextRepeat }, icon("repeat"));
  e.auto = h("button", { class: "np-more np-toggle", type: "button", "aria-label": "Autoplay", title: "Autoplay: keep playing similar songs when the queue ends",
    onclick: () => setAutoplay(!player.autoplay) }, icon("autoplay"));
  e.fmt = h("button", { class: "np-more np-fmt sp-pill", type: "button", onclick: openSignalPath });
  e.panel = h("button", { class: "np-more np-toggle np-panel-btn", type: "button", "aria-label": "Up next and lyrics", title: "Up next and lyrics",
    onclick: () => document.dispatchEvent(new CustomEvent("codetta:toggle-panel")) }, icon("queue"));
  e.sleep = sleepButton("np-more np-toggle np-sleep");
  e.vol = h("input", { class: "np-more np-vol", type: "range", min: "0", max: "100", step: "1", "aria-label": "Volume" });
  const volume = Math.round(player.volume * 100);
  e.vol.value = String(volume);
  e.vol.style.setProperty("--pos", `${volume}%`);
  playerAudio();
  syncVolumes();
  e.vol.addEventListener("input", () => {
    player.volume = Math.min(100, Math.max(0, Number(e.vol.value))) / 100;
    syncVolumes();
    e.vol.style.setProperty("--pos", `${e.vol.value}%`);
    try { localStorage.setItem("codetta-volume", e.vol.value); } catch { /* private mode */ }
  });
  // Clipped to the bar's round ends here, not on the bar itself: snow can sit on top of that (festive.js).
  box.replaceChildren(h("div", { class: "np-clip" }, h("div", { class: "np-inner" },
    h("div", { class: "np-left" }, e.expand, e.art, e.info, e.heart),
    h("div", { class: "np-mid" }, e.shuffle, e.prev, e.play, e.next, e.repeat, e.auto, e.time),
    h("div", { class: "np-right" }, e.fmt, e.sleep, e.panel, h("span", { class: "np-more np-volico", "aria-hidden": "true" }, icon("volume")), e.vol, e.close)), e.seek));
  box.setAttribute("role", "region");
  box.setAttribute("aria-label", "Now playing");
  npSwipes(box);
  np.built = true;
  showSleep();
}

// ---- Picked up from another device: one pill until it plays ---------------------------------------
// "Resume playing from Narjo", centred above the tab bar, in the tab bar's own look. A tap plays, and
// the player takes its place. Anything else that starts the music (the lock screen, another song) does
// the same.

function showHandoff(from) {
  const pill = $("#resume-pill");
  if (pill.dataset.from !== from) {
    pill.dataset.from = from;
    setKids(pill, h("span", { class: "resume-dot", "aria-hidden": "true" }),
      h("span", { class: "resume-text" }, tr("Resume playing from "), h("b", { class: "resume-from", dir: "auto", translate: "no" }, from)),
      h("span", { class: "resume-play", "aria-hidden": "true" }, icon("play")));
    pill.setAttribute("aria-label", tr("Resume playing from {from}", { from }));
    pill.onclick = () => { if (player.track) togglePlay(player.track); };
  }
  pill.classList.remove("resume-leave");
  if (pill.hidden) { pill.hidden = false; replay(pill, "resume-enter"); }
}

/** The pill goes; true when it was showing (the player then crossfades in where it was). */
function hideHandoff() {
  const pill = $("#resume-pill");
  if (pill.hidden) return false;
  delete pill.dataset.from;
  playOut(pill, "resume-leave", () => { pill.hidden = true; });
  return true;
}

function npRender(playing) {
  const box = $("#now-playing");
  const t = player.track;
  if (!t) player.handoff = null;
  if (t && player.handoff) { // waiting to carry on from another device: the pill, not the player
    showHandoff(player.handoff);
    if (!box.hidden) { box.hidden = true; document.dispatchEvent(new CustomEvent("codetta:player")); }
    return;
  }
  player.handoff = null;
  const swapping = hideHandoff();
  if (!t) {
    if (!box.hidden && !box.classList.contains("np-leave")) playOut(box, "np-leave", () => { box.hidden = true; document.dispatchEvent(new CustomEvent("codetta:player")); });
    if (np.path) { np.path = null; document.dispatchEvent(new CustomEvent("codetta:track", { detail: null })); }
    return;
  }
  npBuild();
  const e = np.els;
  e.title.textContent = first(t, "title") || t.name;
  e.artist.textContent = (t.tags.artist || []).join(", ") || first(t, "album");
  setKids(e.art, t.art ? h("img", { src: artUrlFor(t, THUMB), alt: "" }) : icon("note"));
  animate(e.art, t.path); // with Animated covers set to Everywhere
  if (np.path !== t.path) { np.path = t.path; document.dispatchEvent(new CustomEvent("codetta:track", { detail: t })); } // the sidebar's big cover follows
  if (e.heart.dataset.path !== t.path) { // the same button while the song plays, so its pop isn't cut short
    e.heart.dataset.path = t.path;
    setKids(e.heart, heartButton("song", t.path, first(t, "title") || t.name, { cls: "in-bar" }));
  }
  setKids(e.play, icon(playing ? "pause" : "play"));
  e.play.setAttribute("aria-label", playing ? "Pause" : "Play");
  e.next.disabled = !canGoOn();
  e.shuffle.classList.toggle("on", player.shuffle); e.shuffle.setAttribute("aria-pressed", String(player.shuffle));
  shuffleLook(e.shuffle);
  repeatLook(e.repeat);
  e.auto.classList.toggle("on", player.autoplay); e.auto.setAttribute("aria-pressed", String(player.autoplay));
  e.panel.classList.toggle("on", document.documentElement.classList.contains("panel-open"));
  renderFmtPill(e.fmt, t);
  box.classList.toggle("is-playing", playing);
  if (box.hidden) {
    box.classList.remove("np-leave");
    box.hidden = false;
    replay(box, swapping ? "np-swap" : "np-enter"); // from the pill: a quick crossfade, not the grow
    document.dispatchEvent(new CustomEvent("codetta:player")); // the desktop layout makes room (and opens its panel)
  }
  if (ps.host) renderPlayerSheet(); // the panel's Up next and lyrics follow the song
  npProgress();
}

function npProgress() {
  const a = player.audio;
  psProgress();
  if (!np.built || !a || player.seeking) return;
  const d = trackDuration(a);
  const pos = trackTime(a);
  np.els.seek.value = d ? String(Math.round((Math.min(pos, d) / d) * 1000)) : "0";
  np.els.seek.style.setProperty("--pos", d ? `${(Math.min(pos, d) / d) * 100}%` : "0%");
  np.els.time.textContent = d ? `${fmtDuration(pos)} / ${fmtDuration(d)}` : "";
  if (ps.host) psLyricsTick(); // the desktop panel's lyrics follow along with the player closed
}

// ---- The full player: big cover, controls, Up next and (synced) lyrics -------------------------------

// The player shows "now" (the cover, big); Lyrics and Up next open beside it on a desktop, and take the
// screen over on a phone. A second tap on their button closes them again.
const ps = { tab: "now", els: null, washFor: null, host: null }; // host: the desktop panel's two boxes
const lyr = { path: null, data: null, lines: [], current: -1, word: -1, offset: 0, frame: 0, userScroll: 0,
  found: new Map(), declined: new Set() }; // what LRCLIB had for a song this visit, and the songs you said "not now" for

/** The lyrics are on screen: the player's Lyrics view, or the desktop panel. */
const lyricsShowing = () => ($("#player-dialog")?.open ? ps.tab === "lyrics" : !!ps.host);

async function loadLyrics() {
  const t = player.track;
  if (!t || lyr.path === t.path) return;
  lyr.path = t.path; lyr.data = null; lyr.lines = []; lyr.current = -1; lyr.offset = 0;
  renderLyrics();
  try {
    const d = await api("GET", `/api/lyrics?path=${encodeURIComponent(t.path)}`);
    if (lyr.path !== t.path) return; // the track changed meanwhile
    lyr.data = d;
    lyr.lines = d.synced ? parseLrc(d.lyrics) : [];
  } catch { lyr.data = { lyrics: "", synced: false, error: true }; }
  renderLyrics();
  findLyrics();
}

/** A song with no lyrics of its own, with the lyrics on screen: ask LRCLIB (when that's switched on)
 *  and show what it has. Nothing is written until you say so. */
async function findLyrics() {
  const t = player.track, d = lyr.data;
  if (!t || !d || lyr.path !== t.path || d.lyrics || d.error || d.looking || d.looked || !state.status?.lyrics_lookup || !lyricsShowing()) return;
  let r = lyr.found.get(t.path);
  if (r === undefined) {
    d.looking = true;
    renderLyrics();
    try {
      const res = await api("GET", `/api/lyrics/lookup?path=${encodeURIComponent(t.path)}`);
      r = res.found ? res.result : null;
      lyr.found.set(t.path, r);
    } catch { r = null; } // offline, or a song without an artist and title: the usual message
    d.looking = false;
  }
  d.looked = true;
  const text = r?.synced || r?.plain || "";
  if (text) {
    d.lyrics = text; d.synced = !!r.synced; d.unsaved = true;
    if (lyr.data === d) lyr.lines = d.synced ? parseLrc(text) : [];
  } else d.instrumental = !!r?.instrumental;
  if (lyr.data === d) renderLyrics();
}

/** Above lyrics that came from LRCLIB and aren't in the file: keep them, or not. */
function foundNote(d) {
  const t = player.track;
  if (!d.unsaved || !t) return null;
  if (isListener() || lyr.declined.has(t.path)) return h("p", { class: "ps-found-from" }, "Lyrics from LRCLIB");
  const save = h("button", { class: "ps-found-btn primary", type: "button", onclick: async () => {
    save.disabled = true;
    try {
      const text = lyr.offset ? shiftLrc(d.lyrics, lyr.offset) : d.lyrics;
      const res = await api("PATCH", "/api/tracks", { paths: [t.path], changes: { lyrics: [text] } });
      const bad = res.find((x) => !x.ok);
      if (bad) throw new Error(bad.error || "Couldn't save the lyrics.");
      d.lyrics = text;
      delete d.unsaved; d.source = "tag";
      if (lyr.offset) { lyr.offset = 0; lyr.lines = d.synced ? parseLrc(text) : []; }
      lyr.found.delete(t.path);
      toast("Lyrics saved in the file. Activity can undo it.", "success");
      if (lyr.data === d) renderLyrics();
    } catch (err) { toast(err.message, "error"); save.disabled = false; }
  } }, "Save lyrics");
  const no = h("button", { class: "ps-found-btn", type: "button", onclick: () => { lyr.declined.add(t.path); if (lyr.data === d) renderLyrics(); } }, "Not now");
  return h("div", { class: "ps-found", role: "status" },
    h("span", { class: "ps-found-text" }, d.synced ? "Synced lyrics found on LRCLIB. Save them in this file?" : "Lyrics found on LRCLIB. Save them in this file?"),
    h("span", { class: "ps-found-actions" }, save, no));
}

/** Compact live timing nudge bar for synced lyrics (-0.5s / +0.5s + one-click Save offset). */
function lyricsNudgeBar(d) {
  const t = player.track;
  if (!d?.synced || !t) return null;
  const nudge = (delta) => {
    lyr.offset = Math.round((lyr.offset + delta) * 10) / 10;
    if (lyr.data === d) renderLyrics();
  };
  const val = lyr.offset === 0 ? "0.0s" : `${lyr.offset > 0 ? "+" : ""}${lyr.offset.toFixed(1)}s`;
  const save = (!isListener() && lyr.offset !== 0) ? h("button", {
    class: "ps-lrc-btn primary", type: "button",
    onclick: async () => {
      save.disabled = true;
      try {
        const shifted = shiftLrc(d.lyrics, lyr.offset);
        const res = await api("PATCH", "/api/tracks", { paths: [t.path], changes: { lyrics: [shifted] } });
        const bad = res.find((x) => !x.ok);
        if (bad) throw new Error(bad.error || "Couldn't save the lyrics.");
        d.lyrics = shifted; delete d.unsaved; d.source = "tag";
        lyr.offset = 0;
        lyr.lines = parseLrc(shifted);
        lyr.found.delete(t.path);
        toast("Lyrics timing saved in the file. Activity can undo it.", "success");
        if (lyr.data === d) renderLyrics();
      } catch (err) { toast(err.message, "error"); save.disabled = false; }
    },
  }, "Save offset") : null;
  const reset = lyr.offset !== 0 ? h("button", {
    class: "ps-lrc-btn", type: "button", title: "Reset timing offset",
    onclick: () => { lyr.offset = 0; if (lyr.data === d) renderLyrics(); },
  }, "Reset") : null;
  return h("div", { class: "ps-lrc-nudge", role: "group", "aria-label": "Lyrics timing" },
    h("span", { class: "ps-lrc-label" }, "Timing"),
    h("button", { class: "ps-lrc-btn", type: "button", title: "Show lyrics 0.5 seconds earlier", onclick: () => nudge(-0.5) }, "\u22120.5s"),
    h("span", { class: `ps-lrc-val${lyr.offset ? " shifted" : ""}`, "aria-live": "polite" }, val),
    h("button", { class: "ps-lrc-btn", type: "button", title: "Show lyrics 0.5 seconds later", onclick: () => nudge(0.5) }, "+0.5s"),
    reset, save);
}

function renderLyrics() {
  if (!ps.els) return;
  showLyricLine();
  const box = ps.els.lyrics;
  const d = lyr.data;
  if (!d) { setKids(box, h("p", { class: "ps-empty" }, h("span", { class: "spinner", "aria-hidden": "true" }), " Loading lyrics…")); return; }
  if (d.looking) { setKids(box, h("p", { class: "ps-empty" }, h("span", { class: "spinner", "aria-hidden": "true" }), " Looking for lyrics…")); return; }
  if (!d.lyrics) {
    const none = d.error ? "Couldn't load the lyrics."
      : d.instrumental ? "LRCLIB lists this song as instrumental."
      : d.looked && lyr.found.has(lyr.path) ? "No lyrics in this file, and none found on LRCLIB."
      : isListener() ? "No lyrics for this song yet."
      : "No lyrics for this song yet. Add them in the editor (Find lyrics can look them up).";
    setKids(box, h("p", { class: "ps-empty" }, none));
    return;
  }
  const note = foundNote(d);
  const kids = (el, extra = null) => [note, extra, el].filter(Boolean);
  if (!lyr.lines.length) { setKids(box, kids(h("div", { class: "ps-plain", dir: "auto" }, d.lyrics.replace(/\[[a-z]+:[^\]]*\]\s*/gi, "").replace(/<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>/g, "")))); return; }
  setKids(box, kids(h("ol", { class: "ps-lines" }, lyr.lines.map((l, i) => h("li", {
    class: `ps-line${l.words.length ? " by-word" : ""}`, dataset: { i: String(i) }, dir: "auto",
    onclick: () => { if (player.audio) seekTo(Math.max(0, l.t + lyr.offset + 0.01)); },
  }, l.words.length ? l.words.map((w) => h("span", { class: "ps-word" }, w.text)) : "♪"))), lyricsNudgeBar(d)));
  lyr.current = -1; lyr.word = -1;
  psLyricsTick();
}

/** The one line under the title: there only for lyrics that follow the song. */
function showLyricLine() {
  const line = ps.els?.lyricLine;
  if (line) line.hidden = !lyr.lines.length;
}

/** Highlight the line being sung, and the word within it, and keep the line in view (unless
 *  you've just scrolled yourself). Called as the song moves on; while it plays with the lyrics
 *  open, it keeps itself going every frame so the words fill smoothly. */
function psLyricsTick() {
  if (!ps.els || !lyr.lines.length || !player.audio) return;
  const t = trackTime(player.audio) - lyr.offset;
  const idx = lineAt(lyr.lines, t + 0.15);
  const items = ps.els.lyrics.querySelectorAll(".ps-line");
  if (idx !== lyr.current && ps.els.lyricLine) {
    ps.els.lyricLine.querySelector("span").textContent = lyr.lines[idx]?.text || "\u266a";
  }
  if (idx !== lyr.current) {
    const was = items[lyr.current];
    if (was) { was.classList.remove("current"); for (const w of was.children) { w.classList.remove("sung", "singing"); w.style.removeProperty("--p"); } }
    lyr.current = idx; lyr.word = -1;
    const el = items[idx];
    if (el) {
      el.classList.add("current");
      if ((ps.tab === "lyrics" || ps.host) && Date.now() - lyr.userScroll > 2500) {
        // Scroll the lyrics panel only (scrollIntoView would move the whole sheet too).
        const panel = ps.els.lyrics;
        const top = el.offsetTop - (panel.clientHeight - el.offsetHeight) / 2; // the panel is the lines' offsetParent
        panel.scrollTo({ top: Math.max(0, top), behavior: reducedMotion() ? "auto" : "smooth" });
      }
    }
  }
  const line = lyr.lines[idx], el = items[idx];
  if (line?.words.length && el) {
    const { word, part } = wordAt(line, t);
    const spans = el.children;
    if (word !== lyr.word) { // only touch the page when the word changes
      for (let i = 0; i < spans.length; i++) {
        spans[i].classList.toggle("sung", i < word);
        spans[i].classList.toggle("singing", i === word);
        if (i !== word) spans[i].style.removeProperty("--p");
      }
      lyr.word = word;
    }
    // The word fills as it's sung, in steps of a tenth: smooth to the eye, and the page is only
    // touched when the step changes. With reduced motion it just lights up whole.
    const fill = reducedMotion() ? "100%" : `${Math.round(part * 10) * 10}%`;
    if (spans[word] && spans[word].style.getPropertyValue("--p") !== fill) spans[word].style.setProperty("--p", fill);
  }
  clearTimeout(lyr.frame);
  lyr.frame = 0;
  const following = lyricsShowing() && !player.audio.paused && !document.hidden;
  // About 20 looks a second while a song plays with its lyrics open; nothing at all otherwise.
  if (following && lyr.lines.some((l) => l.words.length)) lyr.frame = setTimeout(psLyricsTick, 50);
}

function psBuild() {
  if (ps.els) return;
  const e = {};
  e.cover = h("div", { class: "ps-cover" }); // a tap shows the cover by itself, full size
  e.cover.addEventListener("click", () => { const t = player.track; if (t?.art) openCoverView(artUrlFor(t), { title: first(t, "album") }); });
  e.title = h("strong", { class: "ps-title", dir: "auto" });
  e.artist = h("span", { class: "ps-artist", dir: "auto" });
  e.from = h("button", { class: "link-btn ps-from", type: "button", onclick: async () => {
    const t = player.track;
    if (!t) return;
    const folder = trackFolder(t);
    let id = null;
    if (folder != null) {
      try { id = (await api("GET", `/api/yours/album-of?path=${encodeURIComponent(folder)}`)).id; } catch { /* use its folder */ }
    }
    closeDialog($("#player-dialog"));
    if (id) navigate(`${YOURS}album:${id}`);
    else if (folder != null) navigate(folder);
  } });
  e.seek = h("input", { class: "np-seek ps-seek", type: "range", min: "0", max: "1000", value: "0", step: "1", "aria-label": "Position in the song" });
  e.seek.addEventListener("input", () => { player.seeking = true; });
  e.seek.addEventListener("change", () => {
    const d = trackDuration(player.audio);
    if (d) seekTo((e.seek.value / 1000) * d);
    player.seeking = false;
  });
  e.now = h("span", { class: "ps-time" });
  e.left = h("span", { class: "ps-time" });
  e.shuffle = h("button", { class: "ps-btn ps-shuffle", type: "button", "aria-label": "Shuffle", onclick: nextShuffle }, icon("shuffle"));
  e.autoplay = h("button", { class: "ps-btn ps-autoplay", type: "button", "aria-label": "Autoplay", title: "Autoplay: keep playing similar songs when the queue ends",
    onclick: () => setAutoplay(!player.autoplay) }, icon("autoplay"));
  e.prev = h("button", { class: "ps-btn", type: "button", "aria-label": "Previous song", onclick: playPrev }, icon("prev"));
  e.play = h("button", { class: "ps-btn ps-play", type: "button", onclick: () => player.track && togglePlay(player.track) });
  e.next = h("button", { class: "ps-btn", type: "button", "aria-label": "Next song", onclick: playNext }, icon("next"));
  const rest = "now"; // where a second tap on Lyrics (or Up next) goes back to
  e.lyricsBtn = h("button", { class: "ps-btn ps-tabbtn", type: "button", "aria-label": "Lyrics", onclick: () => psTab(ps.tab === "lyrics" ? rest : "lyrics") }, icon("lyrics"));
  e.queueBtn = h("button", { class: "ps-btn ps-tabbtn", type: "button", "aria-label": "Up next", onclick: () => psTab(ps.tab === "queue" ? rest : "queue") }, icon("queue"));
  e.repeat = h("button", { class: "ps-btn ps-tabbtn ps-repeat", type: "button", "aria-label": "Repeat", onclick: nextRepeat }, icon("repeat"));
  e.sleep = sleepButton("ps-btn ps-tabbtn ps-sleep");
  // The line being sung, under the title: tap it for the full lyrics.
  e.lyricLine = h("button", { class: "ps-lyricline", type: "button", hidden: true, "aria-label": "Open the lyrics", onclick: () => psTab("lyrics") },
    h("b", { "aria-hidden": "true" }, "\u266a"), h("span", { dir: "auto" }));
  e.fmt = h("button", { class: "ps-fmt sp-pill", type: "button", onclick: openSignalPath });
  e.queue = h("div", { class: "ps-panel ps-queue" });
  e.lyrics = h("div", { class: "ps-panel ps-lyrics" });
  for (const ev of ["wheel", "touchmove"]) e.lyrics.addEventListener(ev, () => { lyr.userScroll = Date.now(); }, { passive: true });
  // The cover's own box takes the height the rest leaves (see app.css), so the spare room goes to the cover.
  const top = h("div", { class: "ps-top" }, h("div", { class: "ps-coverbox" }, e.cover),
    h("div", { class: "ps-meta" }, h("div", { class: "ps-title-row" }, e.title, e.heart = h("span", { class: "ps-heart" })), e.artist, e.from));
  setKids($("#player-body"), top, e.lyricLine, e.queue, e.lyrics,
    h("div", { class: "ps-seekrow" }, e.now, e.seek, e.left, e.fmt),
    // Everything about what plays next on one row; the two panels below.
    h("div", { class: "ps-controls" }, e.shuffle, e.prev, e.play, e.next, e.autoplay),
    h("div", { class: "ps-foot" }, e.lyricsBtn, e.queueBtn, e.repeat, e.sleep));
  // Closing the player hands the two lists back to the desktop panel.
  $("#player-dialog").addEventListener("close", () => { dockPanel(); renderPlayerSheet(); });
  psSwipes($("#player-dialog"));
  ps.els = e;
  showSleep();
}

/** The desktop's right panel: ``{queue, lyrics}`` to show Up next and the lyrics in while the player
 *  is closed (the same two lists the player shows: they move between the two), or null. */
export function hostPanel(host) {
  ps.host = host;
  if (host && player.track) psBuild();
  dockPanel();
  renderPlayerSheet();
}

/** Put the two lists where they belong: in the player while it's open, else in the panel. */
function dockPanel() {
  const e = ps.els;
  if (!e) return;
  const open = $("#player-dialog")?.open;
  if (ps.host && !open) {
    if (e.queue.parentElement !== ps.host.queue) ps.host.queue.append(e.queue);
    if (e.lyrics.parentElement !== ps.host.lyrics) ps.host.lyrics.append(e.lyrics);
    e.queue.hidden = false; e.lyrics.hidden = false;
    lyr.current = -1; // drawn in a new place: find the line again
  } else if (e.queue.parentElement !== e.lyricLine.parentElement) {
    e.lyricLine.after(e.queue, e.lyrics);
  }
}

function psTab(tab) {
  ps.tab = tab;
  renderPlayerSheet();
  if (tab === "lyrics") {
    loadLyrics();
    findLyrics(); // already loaded with nothing in the file: now that they're on screen, look them up
    lyr.current = -1; lyr.userScroll = 0; // now that the panel shows, bring the line being sung into view
    psLyricsTick();
  }
}

function openPlayerSheet() {
  if (!player.track) return;
  psBuild();
  openDialog($("#player-dialog"));
  dockPanel();
  renderPlayerSheet();
}

function renderPlayerSheet() {
  const d = $("#player-dialog");
  if (ps.host && player.track && !ps.els) { psBuild(); dockPanel(); }
  if (!ps.els || !player.track) return;
  if (!d?.open) { // the player is closed: only the desktop panel (if there is one) shows the lists
    if (ps.host) { dockPanel(); drawQueue(ps.els); loadLyrics(); findLyrics(); psLyricsTick(); }
    return;
  }
  const e = ps.els;
  const t = player.track;
  const playing = player.audio && !player.audio.paused;
  // The cover at its own shape. The shape stays while the same cover is redrawn, so it doesn't jump.
  if (!t.art) { e.cover.classList.remove("cover-shape"); e.cover.style.removeProperty("--ar"); }
  // The same cover stays put (a pause redraws the sheet): only a new one is swapped in.
  const shown = e.cover.querySelector("img")?.getAttribute("src");
  if (!t.art || shown !== artUrlFor(t, BIG)) setKids(e.cover, t.art ? bigCover(t) : icon("note"));
  // While the big one comes, the small one the mini player already has, filling the box: never an
  // empty square, or a picture drawn top to bottom.
  if (t.art) e.cover.style.setProperty("--ps-thumb", `url("${artUrlFor(t, THUMB)}")`); else e.cover.style.removeProperty("--ps-thumb");
  animate(e.cover, t.path, { main: true }); // the album's animated cover, if it has one
  e.cover.classList.toggle("has-art", !!t.art);
  e.cover.classList.toggle("playing", !!playing);
  e.title.textContent = first(t, "title") || t.name;
  if (e.heart.dataset.path !== t.path) { // the same button while the song plays, so its pop isn't cut short
    e.heart.dataset.path = t.path;
    setKids(e.heart, heartButton("song", t.path, first(t, "title") || t.name));
  }
  const credit = (t.tags.artist || []).join(", ");
  setKids(e.artist, credit ? artistButton(credit, t.tags.artist || [], { before: () => closeDialog($("#player-dialog")), plain: true, pictures: 20, faces: t.tags.artists }) : "");
  // The album of the song that's playing, not of the one the queue started from: Autoplay and
  // playlists move from album to album.
  const from = player.track ? first(player.track, "album") || (trackFolder(player.track) || "").split("/").pop() : "";
  e.from.textContent = from ? `From ${from}` : "";
  e.from.hidden = !from;
  setKids(e.play, icon(playing ? "pause" : "play"));
  e.play.setAttribute("aria-label", playing ? "Pause" : "Play");
  e.shuffle.classList.toggle("on", player.shuffle);
  e.shuffle.setAttribute("aria-pressed", String(player.shuffle));
  shuffleLook(e.shuffle);
  repeatLook(e.repeat);
  e.autoplay.classList.toggle("on", player.autoplay);
  e.autoplay.setAttribute("aria-pressed", String(player.autoplay));
  e.next.disabled = !canGoOn();
  e.lyricsBtn.classList.toggle("on", ps.tab === "lyrics");
  e.lyricsBtn.setAttribute("aria-pressed", String(ps.tab === "lyrics"));
  e.queueBtn.classList.toggle("on", ps.tab === "queue");
  e.queueBtn.setAttribute("aria-pressed", String(ps.tab === "queue"));
  d.classList.add("ps-app");
  d.classList.toggle("now-mode", ps.tab === "now");
  d.classList.toggle("queue-mode", ps.tab === "queue");
  d.classList.toggle("lyrics-mode", ps.tab === "lyrics");
  // What's coming down the line: the transcoded target (if active), or the file's own format and bitrate.
  renderFmtPill(e.fmt, t);
  loadLyrics(); // the line being sung shows under the title
  if (ps.washFor !== t.path) {
    // The screen takes the cover's colour (the song's own, not the page behind's).
    ps.washFor = t.path;
    d.style.removeProperty("--ps-wash");
    if (t.art) {
      const url = artUrlFor(t, THUMB); // 32 pixels are read from it: the small copy does
      coverColour(url).then((rgb) => rgb || coverTone(url)).then((rgb) => {
        if (ps.washFor !== t.path || !rgb) return;
        // A dark cover would give a black screen: lift its colour so the wash still shows it.
        const lift = Math.max(1, 150 / Math.max(1, ...rgb));
        d.style.setProperty("--ps-wash", `rgb(${rgb.map((v) => Math.min(255, Math.round(v * lift))).join(" ")})`);
      });
    }
  }
  e.queue.hidden = ps.tab !== "queue";
  e.lyrics.hidden = ps.tab !== "lyrics";
  drawQueue(e);
  psProgress();
}

// ---- Up next -------------------------------------------------------------------------------------------

const qs = { picked: null }; // while selecting: the chosen songs (their ``qi``); null otherwise

function queueSelect(on) {
  qs.picked = on ? new Set() : null;
  renderPlayerSheet();
}

/** The line above the list: Select, or (while selecting) how many are chosen and what to do with them. */
function queueHead(upcoming) {
  if (!qs.picked) {
    return h("div", { class: "ps-qhead" }, h("span", { class: "ps-qtitle" }, "Up next"),
      h("button", { class: "ps-qbtn", type: "button", onclick: () => queueSelect(true) }, "Select"));
  }
  const n = qs.picked.size, all = n === upcoming.length;
  const chosen = () => [...qs.picked];
  const act = (label, ico, run) => h("button", { class: "ps-qbtn ps-qact", type: "button", disabled: !n, onclick: run }, icon(ico), label);
  return h("div", { class: "ps-qhead selecting" },
    h("span", { class: "ps-qtitle", "aria-live": "polite" }, `${n} selected`),
    h("button", { class: "ps-qbtn", type: "button", onclick: () => { qs.picked = new Set(all ? [] : upcoming); renderPlayerSheet(); } }, all ? "Select none" : "Select all"),
    h("button", { class: "ps-qbtn strong", type: "button", onclick: () => queueSelect(false) }, "Done"),
    h("div", { class: "ps-qacts" },
      act("Play next", "next", () => { queueToNext(chosen()); queueSelect(false); }),
      act("Add to…", "plus", (ev) => openAddTo(ev.currentTarget, waiting().filter((qi) => qs.picked.has(qi)).map((qi) => player.queue[qi].path))),
      act("Remove", "close", () => { queueDrop(chosen()); queueSelect(false); })));
}

/** Up next: what plays after this song. Tap one to jump there, drag it by its grip to move it, × to
 *  take it out; a long press (or right-click) has the rest, and Select works on several at once.
 *  Autoplay's songs are marked. */
function drawQueue(e) {
  const upcoming = waiting();
  if (qs.picked) { // songs that have played or gone since are no longer chosen
    for (const qi of [...qs.picked]) if (!upcoming.includes(qi)) qs.picked.delete(qi);
    if (!upcoming.length) qs.picked = null;
  }
  const firstAuto = upcoming.findIndex((qi) => player.queue[qi].auto);
  const picked = player.picked || "mix";
  const autoHead = () => h("li", { class: "ps-auto-head" },
    h("span", { class: "ps-auto-title" }, icon("autoplay"), "Autoplay"),
    modeButton(),
    h("span", { class: "ps-auto-sub" },
      !player.because ? null
        : picked === "artist" ? h("span", {}, tr("More by {x}", { x: player.because }))
          : picked === "genre" ? h("span", {}, tr("The same genre as {x}", { x: player.because }))
            : h("span", {}, `Similar to ${player.because}`),
      player.because && player.source && picked !== "artist" && picked !== "genre" ? " · " : null,
      player.source && picked !== "artist" && picked !== "genre" ? h("span", {}, `from ${player.source}`) : null));
  const empty = player.repeat === "one"
    ? "Repeating this song."
    : player.repeat === "all" && player.order.length > 1
      ? "The queue starts over after this song."
      : player.autoplay
        ? (player.extending ? "Finding similar songs…" : "Autoplay picks similar songs from your library when this one ends.")
        : "Nothing after this one. Play a song in another album to queue it up, or turn on Autoplay.";
  const row = (qi, k) => {
    const x = player.queue[qi];
    const name = first(x, "title") || x.name;
    const text = [h("span", { class: "ps-item-title", dir: "auto" }, name), h("span", { class: "ps-item-artist", dir: "auto" }, (x.tags.artist || []).join(", "))];
    if (qs.picked) {
      const on = qs.picked.has(qi);
      return h("li", { class: `ps-item picking${on ? " picked" : ""}`, dataset: { qi: String(qi) } },
        h("button", { class: "ps-item-main", type: "button", "aria-pressed": String(on),
          onclick: () => { if (on) qs.picked.delete(qi); else qs.picked.add(qi); renderPlayerSheet(); } },
          h("span", { class: "ps-tick", "aria-hidden": "true" }, on ? icon("check") : null), h("span", { class: "ps-item-text" }, text)));
    }
    const grip = h("button", { class: "ps-grip", type: "button", "aria-label": `Move ${name}`, title: "Drag to move it (or use the arrow keys)" }, icon("grip"));
    grip.addEventListener("pointerdown", (ev) => queueDrag(ev, grip));
    grip.addEventListener("keydown", (ev) => {
      if (ev.key !== "ArrowUp" && ev.key !== "ArrowDown") return;
      ev.preventDefault();
      const to = k + (ev.key === "ArrowUp" ? -1 : 1);
      queueMove(k, to);
      e.queue.querySelector(`.ps-item[data-qi="${qi}"] .ps-grip`)?.focus(); // the list was redrawn: stay on this song
    });
    return h("li", { class: x.added ? "ps-item ps-added" : "ps-item", dataset: { qi: String(qi) } },
      h("button", { class: "ps-item-main", type: "button", onclick: () => queueJump(qi) }, text,
        x.added ? h("span", { class: "ps-added-mark", title: "Added by smart shuffle" }, icon("spark"), h("span", { class: "visually-hidden" }, "Added by smart shuffle")) : null),
      h("button", { class: "icon-btn ps-remove", type: "button", "aria-label": `Remove ${name} from the queue`, onclick: () => queueDrop([qi]) }, icon("close")),
      grip);
  };
  setKids(e.queue, upcoming.length
    ? [queueHead(upcoming), h("ol", { class: "ps-list" }, upcoming.flatMap((qi, k) => (k === firstAuto ? [autoHead(), row(qi, k)] : [row(qi, k)])))]
    : h("p", { class: "ps-empty" }, empty));
}

/** The shuffle button's look and name: plain, or smart (a small spark on it). */
function shuffleLook(btn) {
  const smart = player.shuffle && player.smart;
  btn.classList.toggle("smart", smart);
  const name = smart ? "Smart shuffle" : "Shuffle";
  btn.setAttribute("aria-label", name);
  btn.title = smart ? "Smart shuffle: your list in random order, with songs that fit mixed in" : name;
}

/** The repeat button's look and name: off, repeat queue, or repeat one song. */
function repeatLook(btn) {
  const mode = player.repeat;
  btn.classList.toggle("on", mode !== "off");
  btn.setAttribute("aria-pressed", String(mode !== "off"));
  const iconName = mode === "one" ? "repeat1" : "repeat";
  if (btn.dataset.shows !== iconName) {
    btn.dataset.shows = iconName;
    setKids(btn, icon(iconName));
  }
  const label = mode === "all" ? "Repeat queue" : mode === "one" ? "Repeat one song" : "Repeat";
  btn.setAttribute("aria-label", label);
  btn.title = mode === "all" ? "Repeat: the whole queue" : mode === "one" ? "Repeat: this song" : "Repeat: off";
}

/** In Up next's Autoplay heading: how it's picking, and a menu to pick another way. */
function modeButton() {
  const btn = h("button", { class: "ps-auto-mode", type: "button", "aria-haspopup": "menu", title: "How Autoplay picks songs" },
    h("span", {}, AUTOPLAY_MODES[autoplayMode()]), icon("chevron"));
  btn.addEventListener("click", () => openToolsMenu(btn, autoplayModes().map((m) => ({
    icon: m === autoplayMode() ? "check" : "autoplay", label: AUTOPLAY_MODES[m], title: AUTOPLAY_MODE_NOTES[m], run: () => setAutoplayMode(m) }))));
  return btn;
}

/** Drag a waiting song by its grip (mouse or finger): it follows the pointer, the others make room,
 *  and the list scrolls when the pointer nears its top or bottom. */
function queueDrag(ev, grip) {
  if (ev.button !== 0) return;
  ev.preventDefault();
  const row = grip.closest(".ps-item"), list = grip.closest(".ps-list");
  // Whichever box around the list is the one that scrolls (the player's panel, or the desktop's).
  const boxes = [grip.closest(".ps-panel"), grip.closest(".rpanel-queue")].filter(Boolean);
  const scroller = boxes.find((b) => b.scrollHeight > b.clientHeight + 1) || boxes[0] || list;
  const rows = [...list.querySelectorAll(".ps-item")];
  const from = rows.indexOf(row);
  if (from < 0) return;
  const rects = rows.map((r) => r.getBoundingClientRect()); // where everything was when the drag began
  const mids = rects.map((r) => r.top + r.height / 2);
  const step = rects[from].height;
  const scroll0 = scroller.scrollTop, y0 = ev.clientY;
  let y = y0, to = from, frame = 0;
  row.classList.add("dragging");
  list.classList.add("drag-active");
  try { grip.setPointerCapture(ev.pointerId); } catch { /* the pointer has gone already */ }
  const update = () => {
    const dy = y - y0 + (scroller.scrollTop - scroll0);
    row.style.transform = `translateY(${dy}px)`;
    const mid = mids[from] + dy;
    to = from;
    for (let i = 0; i < rows.length; i++) {
      if (i < from && mid < mids[i]) to = Math.min(to, i);
      if (i > from && mid > mids[i]) to = Math.max(to, i);
    }
    rows.forEach((r, i) => {
      if (i === from) return;
      const shift = from < to && i > from && i <= to ? -step : from > to && i >= to && i < from ? step : 0;
      r.style.transform = shift ? `translateY(${shift}px)` : "";
    });
  };
  const edge = () => {
    const box = scroller.getBoundingClientRect();
    const zone = 56;
    const v = y < box.top + zone ? -(box.top + zone - y) / 5 : y > box.bottom - zone ? (y - (box.bottom - zone)) / 5 : 0;
    if (v) { scroller.scrollTop += v; update(); }
    frame = requestAnimationFrame(edge);
  };
  frame = requestAnimationFrame(edge);
  const move = (e2) => { y = e2.clientY; update(); };
  const end = (e2) => {
    cancelAnimationFrame(frame);
    for (const [type, fn] of [["pointermove", move], ["pointerup", end], ["pointercancel", end]]) grip.removeEventListener(type, fn);
    list.classList.remove("drag-active");
    for (const r of rows) { r.style.transform = ""; r.classList.remove("dragging"); }
    if (e2.type === "pointerup" && to !== from) queueMove(from, to);
  };
  grip.addEventListener("pointermove", move);
  grip.addEventListener("pointerup", end);
  grip.addEventListener("pointercancel", end);
}

function psProgress() {
  const a = player.audio;
  if (!ps.els || !$("#player-dialog")?.open || !a) return;
  const d = trackDuration(a);
  const pos = trackTime(a);
  if (!player.seeking) {
    ps.els.seek.value = d ? String(Math.round((Math.min(pos, d) / d) * 1000)) : "0";
    ps.els.seek.style.setProperty("--pos", d ? `${(Math.min(pos, d) / d) * 100}%` : "0%");
  }
  ps.els.now.textContent = fmtDuration(pos);
  ps.els.left.textContent = d ? `-${fmtDuration(Math.max(0, d - pos))}` : "";
  psLyricsTick();
}

export function openTrack(track) {
  if (track.error) { toast(`Can't read this file: ${track.error}`, "error"); return; }
  if (isListener()) { if (canPlay(track.format)) togglePlay(track); return; } // nothing to edit: play it
  // On a phone, Your music is for listening: a tap on a song plays it (Edit tags is in its long-press menu).
  // With "Menus in Your music" set to the full ones, a tap opens the editor as it does in the Library.
  let listening = true;
  try { listening = localStorage.getItem("codetta-yours-menu") !== "full"; } catch { /* private mode */ }
  if (listening && state.folder?.yours && window.matchMedia("(max-width: 760px)").matches && canPlay(track.format)) { togglePlay(track); return; }
  openEditor([track.path]);
}
