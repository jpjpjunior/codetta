// Settings: every setting in one place. Sections down the left on a computer, a list you tap into
// on a phone, and a search box that finds any setting by name.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, closeDialog, h, icon, openDialog, setKids } from "./dom.js";
import { api } from "./api.js";
import { plural, state, toast, isPerson } from "./state.js";
import { t as tr } from "./i18n.js";
import { getTheme, setTheme } from "./theme.js";
import { ALBUM_BG, albumBgChoice, setAlbumBg } from "./albumbg.js";
import { layoutChoice, setLayout } from "./appmode.js";
import { setYoursMenu, yoursMenu } from "./files.js";
import { isPhone, folderView, setFolderView } from "./tools.js";
import { setAdvanced, stopLogPolling } from "./editor.js";
import { badgesOn, setBadgesOn } from "./yours.js";
import { folderCache } from "./browse.js";
import {
  AUTOPLAY_MODES, CROSSFADE_OPTIONS, EQ_BANDS, EQ_PRESETS, REPLAYGAIN_MODES, STREAM_QUALITIES,
  autoplayMode, autoplayModes, autoplayOn, crossfadeSeconds, eqGains, eqPreset, replayGainMode,
  resetEq, setAutoplay, setAutoplayMode, setCrossfadeSeconds, setEqBand, setEqPreset,
  setReplayGainMode, setStreamQuality, streamQuality, transcodeFormats,
} from "./player.js";
import { MOTION_MODES, motionMode, motionModes, setMotionMode } from "./motion.js";
import { syncAccountSettings, syncAccountTiles } from "./account.js";
import { confidenceChooser, connectionOn, loadConnections, renderConnections } from "./setup.js";
import { careSettings, healthSettings, patternSettings } from "./library.js";
import { editionSettings } from "./musicbrainz.js";
import { inboxSettings } from "./inbox.js";
import { playlistFileSettings } from "./playlistfiles.js";
import { smartSettings } from "./smartlists.js";
import { navidromeSettings } from "./navidrome.js";
import { backupSettings } from "./backup.js";
import { myMusicApps, peopleSettings } from "./people.js";
import { bellChanged, pushSettings } from "./push.js";
import { festiveOn, setFestive, setSnow, snowOn } from "./festive.js";
import { openMixMaker } from "./mixmaker.js";

const ALL_SECTIONS = [
  { id: "general", title: "General", icon: "gear", sub: "Theme, folder view, language, your account" },
  { id: "notifications", title: "Notifications", icon: "bell", sub: "When Codetta lets you know" },
  { id: "library", title: "Library", icon: "folder", sub: "File names, Auto-match, editions, health" },
  { id: "inbox", title: "Inbox", icon: "inbox", sub: "Where new music lands, automatic filing" },
  { id: "listening", title: "Listening", icon: "autoplay", sub: "Autoplay, playlists, ListenBrainz" },
  { id: "apps", title: "Music apps & server", icon: "note", sub: "Subsonic apps like Symfonium, and your Navidrome, Jellyfin or Plex" },
  { id: "people", title: "People", icon: "user", sub: "Others who can listen, with their own favourites" },
  { id: "connections", title: "Connections", icon: "spark", sub: "Tags, covers, lyrics and downloads from online" },
  { id: "backup", title: "Backup", icon: "download", sub: "Save everything that's yours, or restore a backup" },
  { id: "about", title: "About", icon: "info", sub: "Version, updates, help" },
];
// A listener has their own account, listening and music-app sign-in; the rest is the owner's.
const LISTENER_SECTIONS = new Set(["general", "listening", "apps", "about"]);
let SECTIONS = ALL_SECTIONS;
const sectionOf = (id) => ALL_SECTIONS.find((s) => s.id === id);

const set = { current: null, depth: 0, drawn: new Set() };
const dialog = () => $("#settings-dialog");

// ---- Small pieces ----------------------------------------------------------------------------------

function row(title, sub, control, { keys = "" } = {}) {
  // A switch's row is its label: the whole row toggles it (a big target on phones) and names it for screen readers.
  const tag = control?.tagName === "INPUT" ? "label" : "div";
  return h(tag, { class: "switch-row set-row", "data-keys": keys },
    h("span", { class: "switch-text" },
      h("span", { class: "switch-title" }, title),
      sub ? h("span", { class: "switch-sub" }, sub) : null),
    control);
}

function segmented(name, options, value, onPick) {
  const box = h("div", { class: "segmented set-seg", role: "radiogroup", "aria-label": name });
  const draw = (v) => setKids(box, options.map(([id, label]) => h("button", {
    type: "button", role: "radio", "aria-checked": String(id === v), class: id === v ? "active" : "",
    onclick: () => { draw(id); onPick(id); } }, label)));
  draw(value);
  return box;
}

function toggle(on, onChange) {
  const input = h("input", { type: "checkbox", role: "switch", checked: on });
  input.addEventListener("change", () => onChange(input.checked));
  return input;
}

// ---- What each section draws (the rest is markup in index.html, filled by its own module) -------------

function drawGeneral() {
  setKids($("#set-general"),
    row("Theme", "Automatic follows your device's light or dark mode.",
      segmented("Theme", [["system", "Automatic"], ["light", "Light"], ["dark", "Dark"]], getTheme(),
        (v) => { setTheme(v); syncAccountTiles(); }), { keys: "theme dark light mode appearance" }),
    row("Album colours", "Home's album pages in the colours of their cover. Solid is one colour, Gradient blends a few. Fluid moves them slowly, which keeps the screen redrawing and uses more battery on a phone.",
      segmented("Album colours", ALBUM_BG, albumBgChoice(), (v) => {
        setAlbumBg(v);
        if (v === "fluid") toast("Fluid moves while an album is open: it uses a little more battery. Reduce Motion turns the movement off.");
      }), { keys: "album colours colors background gradient fluid cover adaptive" }),
    row("Folders", "How folders are shown when you browse your library.",
      segmented("Folders", [["list", "List"], ["grid", "Grid"]], folderView(), setFolderView),
      { keys: "view list grid folders layout" }),
    row("On a phone", "Listening puts your music first: a home with your mixes and what you played last, and Home, Library and Search along the bottom. Automatic uses it when Codetta is opened from your Home Screen.",
      segmented("Layout on a phone", [["auto", "Automatic"], ["app", "Listening"], ["library", "Library"]], layoutChoice(), setLayout),
      { keys: "layout phone app home screen listening mode installed pwa" }),
    row("Menus in Home", "Right-click or long-press a song or album in Home. Player keeps it to playing and queueing, with More… for the rest; Everything shows the Library's full menu.",
      segmented("Menus in Home", [["player", "Player"], ["full", "Everything"]], yoursMenu(), setYoursMenu),
      { keys: "menu context right click long press your music player simple full" }),
    row("Advanced", "Shows how each tag is stored in the file, and the server log (under About).",
      toggle(state.advanced, (on) => { setAdvanced(on); syncAccountTiles(); toast(on ? "Advanced mode on" : "Advanced mode off"); }),
      { keys: "advanced raw tags native names log debug" }));
  syncAccountSettings();
}

/** Draw one part of a section. If the server can't be reached (offline, a tab left on an old address),
 *  it says so with a Try again button, never an endless "Loading…". */
async function fill(sel, build) {
  const box = $(sel);
  setKids(box, h("p", { class: "loading set-pad" }, "Loading…"));
  try {
    setKids(box, await build());
  } catch (err) {
    setKids(box, h("div", { class: "set-pad set-failed" },
      h("p", {}, err?.message || "Couldn't load this."),
      h("button", { class: "btn small", type: "button", onclick: () => fill(sel, build) }, "Try again")));
  }
}

/** Settings → Library → Music folders: where Codetta reads, and every library of its own inside it
 *  (another drive or share, or a link). More than one library = more than one folder in here. */
async function foldersSettings() {
  const s = await api("GET", "/api/status");
  const own = s.music_folders || [];
  return h("div", { class: "set-pad set-folders" },
    h("p", {}, "Codetta reads your music from ", h("code", { translate: "no" }, s.music_dir), s.music_dir_writable ? "." : ", and can't save changes there."),
    s.music_dir_writable && s.music_root_writable === false
      ? h("p", { class: "hint" }, "Codetta can save in your libraries, but can't make new folders at the top of the music folder, so Organize can't file music into new artist folders there. Make the music folder writable for Codetta's user, or set your Organize pattern to start with one of your libraries.") : null,
    own.length ? h("ul", { class: "set-folder-list" }, own.map((f) => h("li", {},
      h("strong", { dir: "auto", translate: "no" }, f.name),
      h("span", { class: "hint" }, f.kind === "link" ? tr("a link to a folder elsewhere") : tr("its own drive or share"),
        f.writable ? null : tr(" · read-only: Codetta plays it but can't change it"))))) : null,
    h("p", { class: "hint" }, own.length
      ? "Each is its own library inside the music folder: search, Home and Organize see them all, and Organize can move albums between them."
      : "More than one library? Put each one inside the music folder (with Docker, one line per library in the compose file) and Codetta sees them all as one.",
    " ", h("a", { href: "https://github.com/gavndev/codetta/blob/main/docs/install.md#more-than-one-music-folder", target: "_blank", rel: "noopener noreferrer" }, "How")));
}

function drawLibrary() {
  return Promise.all([
    fill("#set-folders", foldersSettings),
    fill("#set-pattern", patternSettings),
    fill("#set-care", careSettings),
    fill("#set-confidence", () => h("div", { class: "set-pad" }, confidenceChooser("settings"))),
    fill("#set-editions", editionSettings),
    fill("#set-health", healthSettings),
  ]);
}

function eqPanel() {
  const host = h("div", { class: "eq-panel" });
  const fmtFreq = (f) => (f >= 1000 ? `${f / 1000}k` : String(f));
  const fmtDb = (v) => (v > 0 ? `+${v}` : String(v));
  const draw = () => {
    const preset = eqPreset();
    const gains = eqGains();
    const select = h("select", { class: "eq-select", "aria-label": "Equalizer preset" },
      Object.entries(EQ_PRESETS).map(([k, label]) => h("option", { value: k, selected: k === preset }, label)));
    select.addEventListener("change", () => { setEqPreset(select.value); draw(); });
    const resetBtn = preset !== "off" && preset !== "flat"
      ? h("button", { class: "btn eq-reset", type: "button", onclick: () => { resetEq(); draw(); } }, "Reset")
      : null;
    const head = h("div", { class: "eq-head" }, select, resetBtn);
    if (preset === "off") { setKids(host, head); return; }
    const sliders = h("div", { class: "eq-bands" }, EQ_BANDS.map((freq, i) => {
      const dbOut = h("span", { class: "eq-db" }, fmtDb(gains[i]));
      const input = h("input", {
        class: "eq-slider", type: "range", min: "-12", max: "12", step: "0.5", value: String(gains[i]),
        "aria-label": `${fmtFreq(freq)} Hz`,
      });
      input.addEventListener("input", () => {
        const v = Number(input.value);
        dbOut.textContent = fmtDb(v);
        setEqBand(i, v);
        if (select.value !== "custom") { select.value = "custom"; }
      });
      return h("label", { class: "eq-band" }, dbOut, input, h("span", { class: "eq-freq" }, fmtFreq(freq)));
    }));
    setKids(host, head, sliders);
  };
  draw();
  return host;
}

function drawListening() {
  const canTranscode = transcodeFormats().length > 0;
  setKids($("#set-listening"),
    row("Autoplay", "When your queue ends, similar songs keep playing. Codetta finds them with AudioMuse-AI or ListenBrainz (below) or Deezer (in Connections), whichever is on.",
      toggle(autoplayOn(), setAutoplay), { keys: "autoplay similar radio keep playing queue" }),
    row("How Autoplay picks", "Codetta Mix weighs the artist, everyone featured, similar artists, era and genre together. The others go by one thing only. Smart shuffle picks the same way.",
      segmented("How Autoplay picks", autoplayModes().map((m) => [m, AUTOPLAY_MODES[m]]), autoplayMode(), setAutoplayMode),
      { keys: "autoplay mode codetta mix audiomuse same artist same genre smart shuffle radio" }),
    canTranscode ? row("Stream quality", "Original sends the file as-is, and automatically transcodes formats your browser can't play (like WMA, DSF or WavPack). Opus 128k and MP3 192k save mobile data.",
      segmented("Stream quality", Object.entries(STREAM_QUALITIES), streamQuality(), setStreamQuality),
      { keys: "stream quality transcode data saver cellular mobile opus mp3 bitrate original fallback wma dsf", local: true }) : null,
    row("Volume leveling (ReplayGain)", "Levels playback volume using ReplayGain tags in your files. Track makes every song equally loud; Album keeps quiet and loud tracks on an album in proportion.",
      segmented("Volume leveling (ReplayGain)", Object.entries(REPLAYGAIN_MODES), replayGainMode(), setReplayGainMode),
      { keys: "volume leveling replaygain loudness gain normalize track album off", local: true }),
    row("Smart crossfade", "Smoothly blends between songs in shuffle, mixes and playlists, while keeping consecutive tracks on the same album untouched and gapless.",
      segmented("Smart crossfade", Object.entries(CROSSFADE_OPTIONS), String(crossfadeSeconds()), (v) => setCrossfadeSeconds(Number(v))),
      { keys: "smart crossfade blend fade gapless plexamp transitions seconds", local: true }),
    row("Equalizer", "10-band Web Audio equalizer for this device. Uses zero CPU when off.",
      eqPanel(),
      { keys: "equalizer eq 10-band bass boost vocal acoustic late night custom presets", local: true }),
    row("Animated covers", motionModes().includes("hover")
      ? "Big covers: the player and an album's page. Everywhere: grids and lists too. On hover: a small cover moves while your pointer rests on it. (Apple Music's covers are in Connections; a cover.mp4 in an album folder always counts.)"
      : "Big covers: the player and an album's page. Everywhere: grids and lists too. When scrolling stops: the small covers on screen move once you stop scrolling. (Apple Music's covers are in Connections; a cover.mp4 in an album folder always counts.)",
      segmented("Animated covers", motionModes().map((m) => [m, MOTION_MODES[m]]), motionMode(), setMotionMode),
      { keys: "animated covers motion video moving artwork apple music cover.mp4 everywhere hover scrolling off" }),
    row("Audio quality badges", "On an album's page in Home: Hi-Res, Lossless, or the format and bitrate (like MP3 320), for the album and each song.",
      toggle(badgesOn(), setBadgesOn), { keys: "audio quality badges hi-res hires lossless bitrate flac mp3 format" }),
    h("div", { id: "set-mixes", "data-keys": "mixes mix playlists automatic morning afternoon evening night rediscover on repeat essentials new gems genre artist covers discovery daily weekly monthly yearly make a mix custom own length songs hours" }));
  return Promise.all([fill("#set-mixes", mixSettings),
    isPerson() ? null : fill("#set-playlist-files", playlistFileSettings), // the owner's playlists, as files
    fill("#set-smart", smartSettings), // everyone's own, and the library's .nsp files
    fill("#set-navidrome", navidromeSettings)]); // everyone's own, from Navidrome
}

const MIX_FAMILIES = {
  morning: ["Morning Mix", "What you play in the morning."],
  afternoon: ["Afternoon Mix", "What you play in the afternoon."],
  evening: ["Evening Mix", "What you play in the evening."],
  night: ["Night Mix", "What you play at night."],
  onrepeat: ["On Repeat", "What you've played again and again lately."],
  rediscover: ["Discovery", "Songs you loved and haven't played in months."],
  essentials: ["Essentials", "Your most played of all time."],
  new: ["New in Your Library", "The newest music in your library."],
  gems: ["Forgotten Gems", "Songs you played once or twice, then left alone."],
  genre: ["Genre mixes", "Your strongest genres, a new three every Monday."],
  artist: ["Artist mixes", "Your top artists, a new three every Monday."],
  daily: ["Daily Mix", "A bit of everything you love, with some you haven't played. New every day."],
  weekly: ["Weekly Mix", "What you played most last week."],
  monthly: ["Monthly Mix", "What you played most last month."],
  yearly: ["Yearly Mix", "What you've played most this year."],
  custom: ["Your own mixes", "The ones you make with Make a mix in Home."],
};
const MIX_LENGTHS = [["s25", "25 songs"], ["s50", "50 songs"], ["s100", "100 songs"], ["s200", "200 songs"],
  ["m60", "About 1 hour"], ["m120", "About 2 hours"], ["m180", "About 3 hours"]];

/** Settings → Listening → Mixes: on or off, in music apps or not, how long, which ones get made, and
 *  the listener's own mixes. Each person's own. */
async function mixSettings() {
  let cfg = await api("GET", "/api/mixes/settings");
  let own = { recipes: [], slots: 3 };
  try { own = await api("GET", "/api/mixes/custom"); } catch { /* listed without them */ }
  const save = async (change) => {
    try { cfg = await api("PUT", "/api/mixes/settings", change); toast("Saved", "success"); folderCache.clear(); }
    catch (err) { toast(err.message, "error"); }
  };
  const fam = (id) => row(MIX_FAMILIES[id][0], MIX_FAMILIES[id][1],
    toggle(!cfg.off.includes(id), (on) => save({ off: on ? cfg.off.filter((x) => x !== id) : [...cfg.off, id] })));
  const lengthNow = cfg.length.minutes ? `m${cfg.length.minutes}` : `s${cfg.length.songs}`;
  const lengthPick = h("select", { "aria-label": "Length of mixes" }, MIX_LENGTHS.map(([v, l]) => h("option", { value: v, selected: v === lengthNow }, l)));
  if (!MIX_LENGTHS.some(([v]) => v === lengthNow)) lengthPick.prepend(h("option", { value: lengthNow, selected: true }, plural(cfg.length.songs, "song")));
  lengthPick.addEventListener("change", () => {
    const v = lengthPick.value;
    save({ length: v[0] === "m" ? { minutes: +v.slice(1) } : { songs: +v.slice(1) } });
  });
  const name = (r) => r.name || tr("Custom Mix {n}", { n: r.slot });
  const ownRow = (r) => h("div", { class: "switch-row set-row set-own-mix" },
    h("span", { class: "switch-text" }, h("span", { class: "switch-title", dir: "auto", translate: "no" }, name(r))),
    h("button", { class: "btn small", type: "button", onclick: () => { closeDialog(dialog()); openMixMaker(r); } }, "Edit"),
    toggle(r.on !== false, async (on) => {
      try { own = await api("PUT", `/api/mixes/custom/${r.slot}/on?on=${on}`); toast("Saved", "success"); folderCache.clear(); }
      catch (err) { toast(err.message, "error"); }
    }));
  const mine = h("div", { class: "set-rows" },
    h("h4", { class: "set-subgroup" }, "Your own mixes"),
    own.recipes.map(ownRow),
    own.recipes.length < own.slots ? row(own.recipes.length ? "Make another" : "Make a mix",
      tr("Pick years, genres, artists and a tempo. Up to {n} of your own.", { n: own.slots }),
      h("button", { class: "btn small", type: "button", onclick: () => { closeDialog(dialog()); openMixMaker(); } }, icon("plus"), "Make a mix")) : null);
  const which = h("div", { class: "set-mix-list set-rows", hidden: !cfg.on },
    row("Length of mixes", "Codetta's own mixes. Each of yours has its own length.", lengthPick),
    mine,
    h("h4", { class: "set-subgroup" }, "Which mixes to make"),
    cfg.families.filter((id) => MIX_FAMILIES[id]).map(fam));
  return h("div", { class: "set-rows" },
    h("h3", { class: "set-group" }, "Mixes"),
    row("Mixes", "Playlists that build themselves from how you listen, each with its own cover, in Home. Everything stays on your server.",
      toggle(cfg.on, (on) => { which.hidden = !on; save({ on }); })),
    row("Show mixes in music apps", "They appear as playlists you can play but not change. Their names never change, so a mix you pin stays pinned.",
      toggle(cfg.apps, (apps) => save({ apps }))),
    which);
}

async function notificationSettings() {
  const { on } = await api("GET", "/api/notifications/settings");
  const pick = (kind) => toggle(on[kind], async (v) => {
    try {
      Object.assign(on, (await api("PUT", "/api/notifications/settings", { on: { [kind]: v } })).on);
      bellChanged(on);
    } catch (err) { toast(err.message, "error"); }
  });
  return [
    row("Inbox", "When new albums are ready to file, or need a look. Albums that file themselves don't notify you.",
      pick("inbox"), { keys: "notifications inbox albums ready review alert" }),
    connectionOn("slskd") ? row("Soulseek downloads", "When a download is ready to check, needs you to pick a source, or didn't work.",
      pick("soulseek"), { keys: "notifications soulseek slskd downloads alert" }) : null,
    row("When something stops working", "Your music server or Lidarr can't be reached, or ListenBrainz no longer accepts your token. Once, until it works again.",
      pick("problem"), { keys: "notifications problems errors broken connection music server lidarr listenbrainz alert" }),
  ];
}

/** The bottom of About: a little wreath that says "Click me!" and switches on the holiday look (lights
 *  around the search, a wreath by the logo, candy-cane bars, a greeting), with snow a tap further. Kept
 *  out of the way on purpose; What's new says where it is. */
function drawFestiveEgg() {
  const box = $("#festive-egg");
  if (!box) return;
  const wreath = () => h("img", { class: "festive-egg-wreath", src: new URL("../icons/wreath.svg", import.meta.url).href, alt: "", width: "28", height: "28" });
  const redraw = () => drawFestiveEgg();
  if (!festiveOn()) {
    setKids(box, h("button", { class: "festive-egg-btn", type: "button", title: "Something for the holidays",
      onclick: () => { setFestive(true); redraw(); toast("Applied. Happy holidays!", "success"); } }, wreath(), "Click me!"));
    return;
  }
  setKids(box, h("span", { class: "festive-egg-on" }, wreath(), "Happy holidays!"),
    h("span", { class: "festive-egg-links" },
      h("button", { class: "link-btn", type: "button", onclick: () => { setSnow(!snowOn()); redraw(); } }, snowOn() ? "Stop the snow" : "Let it snow"),
      h("button", { class: "link-btn", type: "button", onclick: () => { setFestive(false); redraw(); toast("Packed away until next year"); } }, "Put it away")));
}

const DRAW = {
  general: drawGeneral,
  notifications: () => Promise.all([fill("#set-notifications", notificationSettings), fill("#set-push", pushSettings)]),
  library: drawLibrary,
  inbox: () => fill("#set-inbox", inboxSettings),
  listening: drawListening,
  people: () => fill("#set-people", peopleSettings),
  apps: () => (isPerson() ? myMusicApps() : null),
  backup: () => fill("#set-backup", backupSettings),
  about: drawFestiveEgg,
};

async function draw(id) {
  if (set.drawn.has(id) || !DRAW[id]) return;
  set.drawn.add(id);
  await DRAW[id]();
}

// ---- Showing a section --------------------------------------------------------------------------------

function renderNav() {
  setKids($("#set-nav-list"), SECTIONS.map((s) => h("button", {
    type: "button", class: "set-nav-item", role: "listitem", "data-section": s.id,
    "aria-current": set.current === s.id ? "page" : null, onclick: () => go(s.id) },
  h("span", { class: "set-nav-ico", "aria-hidden": "true" }, icon(s.icon)),
  h("span", { class: "set-nav-text" }, h("span", { class: "set-nav-title" }, s.title), h("span", { class: "set-nav-sub" }, s.sub)),
  icon("chevron"))));
}

function flash(el) {
  if (!el) return;
  el.scrollIntoView({ block: "center", behavior: "smooth" });
  el.classList.remove("set-flash");
  void el.offsetWidth;
  el.classList.add("set-flash");
  setTimeout(() => el.classList.remove("set-flash"), 1800);
}

async function showSection(id, target = null) {
  set.current = id;
  const d = dialog();
  d.classList.toggle("in-section", !!id);
  $("#set-results").hidden = true;
  for (const sec of d.querySelectorAll(".set-section")) sec.hidden = sec.dataset.section !== id;
  $("#set-title").textContent = id ? tr((SECTIONS.find((s) => s.id === id) || sectionOf(id)).title) : "";
  for (const b of $("#set-nav-list").children) b.setAttribute("aria-current", b.dataset.section === id ? "page" : "false");
  if (!id) return;
  $("#set-body").scrollTop = 0;
  await draw(id);
  if (target) flash(typeof target === "string" ? $(`#${target}`) : target);
}

/** Open a section: on a phone it's a step you can go Back from. */
function go(id, target = null) {
  if (isPhone() && set.current !== id) {
    history.pushState({ settings: id }, "");
    set.depth += 1;
  }
  $("#set-search").value = "";
  // A search result inside a folded group (like Library health's checks): unfold it first.
  for (let el = target?.closest?.("details"); el; el = el.parentElement?.closest("details")) el.open = true;
  showSection(id, target);
}

/** Open Settings, at a section (and a setting in it) if given. Closes whatever dialog is open first. */
export async function openSettings(section = null, target = null) {
  const d = dialog();
  const others = [...document.querySelectorAll("dialog[open]")].filter((x) => x !== d);
  if (others.length) {
    others.forEach(closeDialog);
    await new Promise((r) => setTimeout(r, 250));
  }
  if (!d.open) {
    SECTIONS = isPerson() ? ALL_SECTIONS.filter((s) => LISTENER_SECTIONS.has(s.id)).map((s) => (s.id === "apps"
      ? { ...s, title: "Music apps", sub: "Listen in Subsonic apps like Symfonium" }
      : s.id === "listening" ? { ...s, sub: "Autoplay, folder view, ListenBrainz" } : s)) : ALL_SECTIONS;
    set.drawn.clear();
    set.current = null;
    set.depth = 0;
    $("#set-search").value = "";
    renderNav();
    renderConnections();
    loadConnections().then(renderConnections); // pick up changes from other devices
    openDialog(d);
    history.pushState({ settings: "root" }, "");
    set.depth = 1;
  }
  const wanted = section && SECTIONS.some((s) => s.id === section) ? section : null;
  const id = wanted || (isPhone() ? null : set.current || "general");
  if (id && isPhone() && set.current !== id) {
    history.pushState({ settings: id }, "");
    set.depth += 1;
  }
  await showSection(id, target);
}

export function closeSettings() {
  if (set.depth > 0) { history.go(-set.depth); return; } // the popstate below closes it
  closeDialog(dialog());
}

function onPop() {
  const d = dialog();
  if (!d.open) return;
  const where = history.state?.settings;
  if (!where) { set.depth = 0; stopLogPolling(); closeDialog(d); return; }
  set.depth = Math.max(0, set.depth - 1);
  showSection(where === "root" ? (isPhone() ? null : set.current || "general") : where);
}

// ---- Search ----------------------------------------------------------------------------------------------

async function search(q) {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const results = $("#set-results");
  const d = dialog();
  if (!words.length) { showSection(set.current || (isPhone() ? null : "general")); return; }
  await Promise.all(SECTIONS.map((s) => draw(s.id)));
  const found = [];
  const mine = new Set(SECTIONS.map((x) => x.id));
  for (const sec of [...d.querySelectorAll(".set-section")].filter((x) => mine.has(x.dataset.section))) {
    const cands = [...sec.querySelectorAll("[data-keys], .switch-row, .conn-row, label.field")]
      .filter((el) => !el.closest("[hidden]:not(.set-section)") && el.textContent.trim());
    const hit = cands.filter((el) => {
      const text = `${el.textContent} ${el.dataset.keys || ""}`.toLowerCase();
      return words.every((w) => text.includes(w));
    });
    for (const el of hit) {
      if (hit.some((o) => o !== el && el.contains(o))) continue; // the most specific match only
      found.push({ section: sec.dataset.section, el });
    }
  }
  const titleOf = (el) => {
    const head = el.dataset.keys && el.previousElementSibling?.matches("h3.set-group") ? el.previousElementSibling : null;
    if (head) return head.textContent;
    const own = el.querySelector(".switch-title, .field-label, .conn-name");
    if (own) return own.textContent.replace(tr("This browser"), "").trim();
    let prev = el.previousElementSibling;
    while (prev && !prev.matches("h3.set-group")) prev = prev.previousElementSibling;
    return prev?.textContent || tr(sectionOf(el.closest(".set-section").dataset.section).title);
  };
  for (const sec of d.querySelectorAll(".set-section")) sec.hidden = true;
  d.classList.add("in-section");
  $("#set-title").textContent = tr("Search");
  results.hidden = false;
  setKids(results, found.length ? h("div", { class: "set-card" }, found.slice(0, 30).map((f) => h("button", {
    type: "button", class: "set-result", onclick: () => { $("#set-search").value = ""; go(f.section, f.el); } },
  h("span", { class: "switch-text" }, h("span", { class: "switch-title" }, titleOf(f.el)),
    h("span", { class: "switch-sub" }, tr((SECTIONS.find((x) => x.id === f.section) || sectionOf(f.section)).title))), icon("chevron"))))
    : h("p", { class: "hint set-lead" }, `Nothing in Settings matches “${q}”.`));
}

// ---- Wiring ---------------------------------------------------------------------------------------------

export function setupSettings() {
  const d = dialog();
  d.addEventListener("click", (e) => {
    if (e.target.closest("[data-close]") || e.target === d) closeSettings();
  });
  d.addEventListener("cancel", (e) => { e.preventDefault(); closeSettings(); });
  d.addEventListener("close", stopLogPolling);
  window.addEventListener("popstate", onPop);
  $("#set-back").addEventListener("click", () => {
    if (set.depth > 1) history.back();
    else showSection(null);
  });
  let timer = null;
  $("#set-search").addEventListener("input", (e) => { clearTimeout(timer); timer = setTimeout(() => search(e.target.value.trim()), 120); });
  $("#open-settings").addEventListener("click", () => openSettings());
  $("#cc-update").addEventListener("click", () => openSettings("about"));
}
