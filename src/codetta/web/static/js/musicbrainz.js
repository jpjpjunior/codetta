// Matching on MusicBrainz and switching editions.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, closeDialog, fitCover, h, icon, openDialog, sentences, setKids } from "./dom.js";
import { api } from "./api.js";
import { fmtDuration, isListener, isSpecialPath, plural, relativeToFolder, state, toast, isPerson } from "./state.js";
import { t as tr } from "./i18n.js";
import { folderCache, isSearch, loadFolder, navigate } from "./browse.js";
import { folderCovers } from "./tools.js";
import { confirmDiscard, folderTrackPaths } from "./editor.js";
import { refreshActivity } from "./activity.js";
import { connectionOn } from "./setup.js";
import { openSettings } from "./settings.js";
import { invalidateHealth } from "./library.js";

// ---- Match on MusicBrainz ---------------------------------------------------------------------------
//
// Two steps in one sheet: pick the release (search results, or a pasted link),
// then review what changes per file before anything is written.

const mb = {
  target: null, // { body: {folder} | {paths}, label }
  source: "auto",
  query: { album: "", artist: "", link: "" },
  editedQuery: false,
  sourceCache: new Map(), // "source\0album\0artist" -> /api/musicbrainz/search response
  results: null, // /api/musicbrainz/search response
  error: null,
  busy: false,
  release: null, // chosen release id
  proposal: null, // /api/musicbrainz/preview response
  pairs: {}, // path -> track id ("" = leave this file alone), only the user's own picks
  recordings: {}, // path -> recording IDs heard by Identify by sound
  sound: null, // the last /api/musicbrainz/identify summary
  fields: null, // Set of tag names, or null for the server's default set
  mode: "overwrite",
  cover: "missing",
  openGroups: new Set(),
  openFiles: new Set(),
  token: 0,
  timer: null,
  asking: new Set(), // tickets of the requests under way, to stop them by
  stopped: false, // the person pressed Stop
};

const mbQueue = {
  active: false,
  items: [], // [{ folder, album, artist, tracks }, ...]
  index: 0,
  matched: 0,
  skipped: 0,
  cache: new Map(), // folder -> Promise<{ res?: object, error?: string }>
  tickets: new Map(), // folder -> ticket for /api/musicbrainz/stop
  onDone: null,
};

function makeTicket() {
  return [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** Ask the server, in a way mbStop() can end. */
async function mbAsk(url, body) {
  const ticket = makeTicket();
  mb.asking.add(ticket);
  try { return await api("POST", url, { ...body, ticket }); } finally { mb.asking.delete(ticket); }
}

/** Forget what's being asked. The server is told too: MusicBrainz is asked one thing at a time, so a
 *  request left waiting for a slow answer would hold up the next one. */
function mbStop() {
  clearTimeout(mb.timer);
  mb.token++;
  mb.busy = false;
  if (!mb.asking.size) return;
  api("POST", "/api/musicbrainz/stop", { tickets: [...mb.asking].slice(-20) }).catch(() => {}); // it ends by itself then
  mb.asking.clear();
}

/** End any active bulk match queue and cancel its background prefetch requests. */
function stopQueue(notify = false) {
  if (mbQueue.tickets.size) {
    api("POST", "/api/musicbrainz/stop", { tickets: [...mbQueue.tickets.values()].slice(-20) }).catch(() => {});
    mbQueue.tickets.clear();
  }
  mbQueue.cache.clear();
  const wasActive = mbQueue.active;
  const matched = mbQueue.matched;
  const skipped = mbQueue.skipped;
  const onDone = mbQueue.onDone;
  Object.assign(mbQueue, { active: false, items: [], index: 0, matched: 0, skipped: 0, onDone: null });
  if (notify && wasActive) {
    onDone?.({ matched, skipped });
    if (matched) loadFolder(state.path, { keepScroll: true }).catch(() => {});
  }
}

function onMbDialogClose() {
  mbStop();
  stopQueue(true);
}

/** Quietly prefetch search candidates for the next album in the queue while the user reviews this one. */
function prefetchQueueNext(idx) {
  if (!mbQueue.active || idx >= mbQueue.items.length) return;
  const folder = mbQueue.items[idx].folder;
  if (!folder || mbQueue.cache.has(folder)) return;
  const ticket = makeTicket();
  mbQueue.tickets.set(folder, ticket);
  const promise = api("POST", "/api/musicbrainz/search", { folder, source: "auto", ticket })
    .then((res) => ({ res }), (err) => ({ error: err.message }))
    .finally(() => mbQueue.tickets.delete(folder));
  mbQueue.cache.set(folder, promise);
}

function queueBar() {
  if (!mbQueue.active) return null;
  const item = mbQueue.items[mbQueue.index];
  const total = mbQueue.items.length;
  const pct = Math.round(((mbQueue.index + 1) / total) * 100);
  return h("div", { class: "mb-queue-bar" },
    h("div", { class: "mb-queue-row" },
      h("div", { class: "mb-queue-info" },
        h("span", { class: "mb-queue-step" }, tr("Album {n} of {total}", { n: mbQueue.index + 1, total })),
        h("span", { class: "mb-queue-folder", dir: "auto", title: item.folder }, item.folder)),
      h("button", { class: "btn small", type: "button", onclick: skipQueueItem }, "Skip")),
    h("div", { class: "mb-queue-track", role: "progressbar", "aria-valuenow": String(mbQueue.index + 1),
      "aria-valuemin": "1", "aria-valuemax": String(total) },
      h("span", { class: "mb-queue-fill", style: `width:${pct}%` })));
}

function skipQueueItem() {
  if (!mbQueue.active) return;
  mbStop();
  mbQueue.skipped++;
  loadQueueItem(mbQueue.index + 1);
}

/** Open the match sheet in bulk queue mode to step through unmatched albums with background prefetching. */
export function openMusicBrainzQueue(items, { onDone = null } = {}) {
  if (!items?.length) return;
  mbStop();
  stopQueue(false);
  Object.assign(mbQueue, { active: true, items: items.slice(), index: 0, matched: 0, skipped: 0, onDone });
  loadQueueItem(0);
}

async function loadQueueItem(idx) {
  if (!mbQueue.active) return;
  if (idx >= mbQueue.items.length) {
    const { matched, skipped } = mbQueue;
    const msg = matched && skipped
      ? tr("Finished queue: matched {matched}, skipped {skipped}.", { matched: plural(matched, "album"), skipped })
      : matched ? tr("Finished queue: matched {matched}.", { matched: plural(matched, "album") })
        : "Queue finished.";
    toast(msg, matched ? "success" : "info");
    closeDialog($("#mb-dialog"));
    return;
  }
  mbStop();
  mbQueue.index = idx;
  const item = mbQueue.items[idx];
  const dialog = $("#mb-dialog");
  dialog.addEventListener("close", onMbDialogClose);
  if (mb.offClose) { dialog.removeEventListener("close", mb.offClose); mb.offClose = null; }
  Object.assign(mb, {
    stopped: false, target: { body: { folder: item.folder }, label: `“${item.album}”` }, source: "auto",
    query: { album: "", artist: "", link: "" }, editedQuery: false, sourceCache: new Map(), results: null, error: null,
    release: null, proposal: null, pairs: {}, fields: null, mode: "overwrite", cover: "missing", openGroups: new Set(),
    openFiles: new Set(), recordings: {}, sound: null, onWritten: null, refresh: false, replaceHand: false,
    genres: false, showEditions: false,
  });
  $("#mb-title").textContent = "Match unmatched albums";
  if (!dialog.open) openDialog(dialog);
  const prefetched = mbQueue.cache.get(item.folder);
  if (prefetched) {
    mbQueue.cache.delete(item.folder);
    const token = ++mb.token;
    mb.busy = true;
    renderMbSearch();
    const out = await prefetched;
    if (token !== mb.token) return;
    if (out.error) mb.error = out.error;
    else {
      mb.results = out.res;
      mb.sourceCache.set("auto\0\0", out.res);
      Object.assign(mb.query, { album: out.res.query.album, artist: out.res.query.artist });
    }
    mb.busy = false;
    renderMbSearch();
    prefetchQueueNext(idx + 1);
  } else {
    mbSearch({});
  }
}

function mbStopPressed() {
  mbStop();
  mb.stopped = true;
  renderMbSearch();
  $("#mb-body .mb-sound .btn")?.focus();
}

function mbTarget() {
  const n = state.selected.size;
  if (n) return { body: { paths: [...state.selected] }, label: plural(n, "selected song") };
  if (isSearch()) return { body: { paths: folderTrackPaths().slice(0, 1000) }, label: plural(Math.min(folderTrackPaths().length, 1000), "result") };
  return { body: { folder: state.path }, label: "this folder" };
}

export async function openMusicBrainz({ source = "auto", refresh = false } = {}) {
  if (!(await confirmDiscard())) return;
  openMusicBrainzFor(mbTarget(), { source, refresh });
}

const SOURCE_NAMES = {
  auto: "Auto",
  all: "All sources",
  musicbrainz: "MusicBrainz",
  discogs: "Discogs",
  deezer: "Deezer",
  itunes: "iTunes",
};
const CATALOG_CREDITS = {
  musicbrainz: ["MusicBrainz", "https://musicbrainz.org"],
  discogs: ["Discogs", "https://www.discogs.com"],
  deezer: ["Deezer", "https://www.deezer.com"],
  itunes: ["iTunes", "https://music.apple.com"],
};

export const enabledCatalogs = () => ["musicbrainz", "discogs", "deezer", "itunes"].filter(connectionOn);

const isOnlyMusicBrainz = () => {
  const enabled = enabledCatalogs();
  return enabled.length === 1 && enabled[0] === "musicbrainz";
};

/** Button/menu label for auto matching: "Match on MusicBrainz" only when MusicBrainz is the sole catalog. */
export const matchActionLabel = () => (isOnlyMusicBrainz() ? "Match on MusicBrainz" : "Match album");
export const matchActionIcon = () => (isOnlyMusicBrainz() ? "musicbrainz" : "spark");
export const matchActionTitle = () => {
  const enabled = enabledCatalogs();
  if (enabled.length > 1) return "Find this album automatically (MusicBrainz first, then other enabled sources) and review its tags before writing";
  if (enabled.length === 1 && enabled[0] === "musicbrainz") return "Find this album on MusicBrainz and review its tags before writing them";
  return "Find this album's details and review them before writing";
};

const releaseSourceName = (id) => {
  const prefix = id && id.includes(":") ? id.split(":", 1)[0] : "";
  return SOURCE_NAMES[prefix] || "MusicBrainz";
};

function matchDialogTitle() {
  if (mbQueue.active) return "Match unmatched albums";
  if (mb.refresh) return "Updates from MusicBrainz";
  const src = mb.source || "auto";
  if (src === "all") return "Match across all sources";
  if (src !== "auto") return `Match on ${SOURCE_NAMES[src] || src}`;
  return matchActionLabel();
}

function waitingText() {
  const src = mb.source || "auto";
  if (src === "all") return "Searching all sources…";
  if (src === "auto") {
    const enabled = enabledCatalogs();
    return enabled.length === 1 ? `Asking ${SOURCE_NAMES[enabled[0]]}…` : "Searching catalogs…";
  }
  return `Asking ${SOURCE_NAMES[src] || src}…`;
}

/** Open the match dialog for any set of files; ``release`` jumps straight to its review.
 *  ``refresh``: the files' own release fetched again, showing only what changed on MusicBrainz since. */
export function openMusicBrainzFor(target, { release = null, recordings = {}, onWritten = null, onClose = null, source = "auto", refresh = false, genres = false } = {}) {
  mbStop();
  stopQueue(false);
  $("#mb-dialog").addEventListener("close", onMbDialogClose); // the same listener is only ever added once
  Object.assign(mb, {
    stopped: false, target, source, query: { album: "", artist: "", link: "" }, editedQuery: false,
    sourceCache: new Map(), results: null, error: null, release: null, proposal: null, pairs: {}, fields: null,
    mode: "overwrite", cover: refresh ? "none" : "missing", openGroups: new Set(), openFiles: new Set(),
    recordings: recordings || {}, sound: null, onWritten, refresh, replaceHand: false, genres,
  });
  $("#mb-title").textContent = matchDialogTitle();
  openDialog($("#mb-dialog"));
  // Opened from somewhere to come back to (the Inbox): however this window closes, go back there.
  if (mb.offClose) $("#mb-dialog").removeEventListener("close", mb.offClose);
  mb.offClose = onClose;
  if (onClose) $("#mb-dialog").addEventListener("close", onClose, { once: true });
  if (refresh) mbPick("");
  else if (release) mbPick(release);
  else mbSearch({});
}

/** Whether the open folder's tracks were matched on MusicBrainz (so there's something to update). */
export function folderMatched() {
  return (state.folder?.tracks || []).some((t) => (t.tags?.musicbrainz_albumid || []).some((v) => v.trim()));
}

async function mbSearch(extra, { fresh = false } = {}) {
  const src = mb.source || "auto";
  const cacheKey = extra.release ? null : `${src}\0${extra.album || ""}\0${extra.artist || ""}`;
  if (cacheKey && !fresh && mb.sourceCache?.has(cacheKey)) {
    mbStop();
    mb.stopped = false;
    mb.error = null;
    mb.needsAcoustID = false;
    mb.release = null;
    mb.results = mb.sourceCache.get(cacheKey);
    renderMbSearch();
    return;
  }
  mbStop();
  const token = mb.token;
  const typed = JSON.stringify(mb.query);
  mb.stopped = false;
  mb.busy = true;
  mb.error = null;
  mb.needsAcoustID = false;
  mb.release = null;
  renderMbSearch();
  try {
    const res = await mbAsk("/api/musicbrainz/search", { ...mb.target.body, ...extra, source: src });
    if (token !== mb.token) return;
    mb.results = res;
    if (cacheKey) mb.sourceCache.set(cacheKey, res);
    if (!extra.release && typed === JSON.stringify(mb.query)) Object.assign(mb.query, { album: res.query.album, artist: res.query.artist });
    if (mbQueue.active) prefetchQueueNext(mbQueue.index + 1);
    // A pasted link names exactly one release: go straight to the review.
    if (extra.release && res.candidates.length === 1) { mbPick(res.candidates[0].id); return; }
  } catch (err) {
    if (token !== mb.token) return;
    mb.error = err.message;
  }
  mb.busy = false;
  renderMbSearch();
}

function switchSource(next) {
  const cur = mb.source || "auto";
  if (next === cur && !mb.error && !mb.stopped && !mb.busy) return;
  mb.source = next;
  $("#mb-title").textContent = matchDialogTitle();
  const extra = mb.editedQuery ? { album: mb.query.album.trim(), artist: mb.query.artist.trim() } : {};
  mbSearch(extra);
}

/** Identify by sound: fingerprint the files on the server, ask AcoustID what they are. */
async function mbIdentify() {
  mbStop();
  const token = mb.token;
  mb.stopped = false;
  mb.busy = "sound";
  mb.error = null;
  mb.needsAcoustID = false;
  renderMbSearch();
  try {
    const res = await mbAsk("/api/musicbrainz/identify", mb.target.body);
    if (token !== mb.token) return;
    mb.results = res;
    mb.recordings = res.recordings;
    mb.sound = { identified: res.identified, total: res.total, files: res.files };
  } catch (err) {
    if (token !== mb.token) return;
    mb.error = err.message;
    mb.needsAcoustID = err.status === 428; // AcoustID wants the person's own key: offer to connect
  }
  mb.busy = false;
  renderMbSearch();
}

// ---- Which cover: a release on the Cover Art Archive can have several images (a Japanese CD's front
// with and without its obi, a cassette's J-card, the back). Shown when there's more than one front.

const coverLists = new Map(); // release -> [{id, types, comment, front}] | Promise

function coverChooser(release) {
  const box = h("div", { class: "mb-covers" });
  const draw = (images) => {
    // Fronts (with or without an obi), and any obi on its own; not backs, discs or booklet pages.
    const choices = images.filter((i) => i.front || i.types.includes("Front") || i.types.includes("Obi"));
    if (choices.length < 2) { setKids(box); return; }
    const chosen = mb.coverPick?.release === release ? mb.coverPick.image : "";
    setKids(box, h("span", { class: "field-label" }, "Which cover"),
      h("div", { class: "mb-cover-list", role: "radiogroup", "aria-label": "Which cover" }, choices.map((i) => {
        const on = chosen ? chosen === i.id : i.front;
        return h("button", { type: "button", role: "radio", "aria-checked": String(on), class: `mb-cover-pick${on ? " on" : ""}`,
          title: i.comment || i.types.join(" + "),
          onclick: () => { mb.coverPick = { release, image: i.front ? "" : i.id }; draw(images); mbPreview(0); } },
        h("span", { class: "mb-cover-img" }, fitCover(h("img", { src: `/api/musicbrainz/cover/${release}?size=250&image=${i.id}`, alt: "", loading: "lazy", decoding: "async" }))),
        h("span", {}, i.types.join(" + ") || "Image"));
      })));
  };
  const known = coverLists.get(release);
  if (Array.isArray(known)) draw(known);
  else {
    if (!known) coverLists.set(release, api("GET", `/api/musicbrainz/covers/${release}`).then((d) => d.images).catch(() => []));
    coverLists.get(release).then((images) => { coverLists.set(release, images); draw(images); });
  }
  return box;
}

/** A release's cover. ``fallback``: another picture to try when there's none (the files' own cover). */
export function mbThumb(id, size = 250, fallback = null) {
  const empty = () => h("span", { class: "mb-thumb mb-noart", "aria-hidden": "true" }, icon("note"));
  if (!id && !fallback) return empty();
  const img = h("img", { class: "mb-thumb", src: id ? `/api/musicbrainz/cover/${id}?size=${size}` : fallback, alt: "",
    loading: "lazy", decoding: "async", width: "56", height: "56" });
  img.addEventListener("error", function onError() {
    if (fallback && img.getAttribute("src") !== fallback) { img.src = fallback; return; }
    img.removeEventListener("error", onError);
    img.replaceWith(empty());
  });
  return img;
}

const mbYear = (date) => (date || "").slice(0, 4);

/** The cover already in the files being matched (most downloads have one), as a last resort. */
const ownCover = (p) => {
  const f = (p?.files || []).find((x) => x.has_art);
  return f ? `/api/art?path=${encodeURIComponent(f.path)}&size=250` : null; // a thumbnail, not the original
};

/** "From Deezer": a match that isn't MusicBrainz's says where it's from (and MusicBrainz too when mixed). */
export const sourceBadge = (c, showMusicBrainz = false) => (c?.source && (c.source !== "musicbrainz" || showMusicBrainz)
  ? h("span", { class: `src-badge ${c.source}` },
    { musicbrainz: "From MusicBrainz", deezer: "From Deezer", itunes: "From iTunes", discogs: "From Discogs" }[c.source] || c.source) : null);

export function mbMeta(c) {
  // Any of these can be missing (an older inbox entry may hold only a release's ID, #4).
  return [mbYear(c.date), c.country, c.formats, c.track_count ? plural(c.track_count, "song") : "", (c.labels || [])[0], c.type]
    .filter(Boolean).join("\u00a0· ");
}

function sourceTabs(enabled) {
  if (mb.refresh || enabled.length < 2) return null;
  const active = mb.source || "auto";
  const tabs = [
    { id: "auto", label: "Auto", icon: "spark", title: "MusicBrainz first, falling back to other enabled sources" },
    { id: "all", label: "All", icon: "layers", title: "Search every enabled source and compare results side by side" },
    ...enabled.map((id) => ({ id, label: SOURCE_NAMES[id], icon: id, title: `Search ${SOURCE_NAMES[id]} only` })),
  ];
  return h("div", { class: "mb-sources", role: "group", "aria-label": "Search source" },
    tabs.map((tab) => h("button", {
      type: "button",
      class: `health-chip mb-source-chip${active === tab.id ? " on" : ""}`,
      "aria-pressed": String(active === tab.id),
      title: tab.title,
      disabled: mb.busy === "sound",
      onclick: () => switchSource(tab.id),
    }, icon(tab.icon), tab.label)));
}

function renderMbSearch() {
  const body = $("#mb-body");
  const album = h("input", { type: "text", value: mb.query.album, dir: "auto", autocomplete: "off", spellcheck: "false", "aria-label": "Album" });
  const artist = h("input", { type: "text", value: mb.query.artist, dir: "auto", autocomplete: "off", spellcheck: "false", "aria-label": "Artist" });
  const link = h("input", { type: "text", value: mb.query.link, autocomplete: "off", spellcheck: "false", inputmode: "url",
    placeholder: "MusicBrainz, Discogs, Apple Music or Deezer link (or ID)", "aria-label": "Release link from MusicBrainz, Discogs, Apple Music or Deezer" });
  for (const [input, key] of [[album, "album"], [artist, "artist"], [link, "link"]]) {
    input.addEventListener("input", () => { mb.query[key] = input.value; });
  }
  const search = (e) => {
    e.preventDefault();
    mb.editedQuery = true;
    mbSearch({ album: album.value.trim(), artist: artist.value.trim() }, { fresh: true });
  };
  const useLink = (e) => {
    e.preventDefault();
    if (link.value.trim()) mbSearch({ release: link.value.trim() });
  };
  const res = mb.results;
  const enabled = enabledCatalogs();
  const src = mb.source || "auto";
  const singleSource = src !== "auto" && src !== "all";
  const waiting = (text) => h("div", { class: "loading mb-waiting" }, h("span", { role: "status" }, text),
    h("button", { class: "btn", type: "button", onclick: mbStopPressed }, "Stop"));
  let list;
  if (mb.busy === "sound") list = waiting("Listening to your songs, then asking AcoustID… (a few seconds per song)");
  else if (mb.busy) list = waiting(waitingText());
  else if (mb.error) list = h("div", { class: "error-box" }, mb.error,
    mb.needsAcoustID ? h("button", { class: "btn mb-connect", type: "button", onclick: () => openSettings("connections", "acoustid-box") }, "Connect AcoustID") : null);
  else if (res && !res.candidates.length) {
    list = h("p", { class: "mb-empty" }, res.query.album || res.query.artist
      ? (singleSource ? `${SOURCE_NAMES[src]} has nothing for this. Try fewer words.` : "No releases found. Try fewer words, or paste a release link.")
      : connectionOn("acoustid")
        ? "These songs have no album or artist yet. Type what to search for, or identify them by sound."
        : "These songs have no album or artist yet. Type what to search for above.");
  } else if (res) {
    const sourcesInResults = new Set(res.candidates.map((c) => c.source || "musicbrainz"));
    const showMbBadge = src === "all" || sourcesInResults.size > 1;
    list = h("div", { class: "mb-cands", role: "list" }, res.note ? h("p", { class: "hint mb-note" }, res.note) : null, res.candidates.map((c) => h("button", {
      type: "button", class: "mb-cand", role: "listitem", onclick: () => mbPick(c.id),
    },
      mbThumb(c.id),
      h("span", { class: "mb-cand-main" },
        h("span", { class: "mb-cand-title", dir: "auto" }, c.title, c.disambiguation ? h("span", { class: "mb-dis" }, ` (${c.disambiguation})`) : null),
        h("span", { class: "mb-cand-artist", dir: "auto" }, c.artist),
        h("span", { class: "mb-cand-meta" }, mbMeta(c)),
        c.heard != null ? h("span", { class: "mb-heard" }, c.heard === 1 ? `1 of your ${plural(res.total, "song")} is on it` : `${c.heard} of your ${plural(res.total, "song")} are on it`) : null,
        c.current ? h("span", { class: "mb-current" }, h("span", { class: "badge" }, "Your files use this release")) : null,
        sourceBadge(c, showMbBadge)),
      h("span", { class: "mb-cand-side" },
        h("span", { class: `mb-score ${c.score >= 85 ? "good" : c.score >= 60 ? "ok" : "low"}`, title: "How well this release fits these files" }, `${c.score}%`),
        h("span", { class: "mb-chev" }, icon("chevron"))))));
  }
  else if (mb.stopped) list = h("p", { class: "mb-empty" }, "Stopped. Search again whenever you like.");
  const sound = mb.sound;
  const unknown = sound ? sound.files.filter((f) => f.status !== "identified") : [];
  const canAcoustId = ["auto", "all", "musicbrainz"].includes(src);
  const soundBox = connectionOn("acoustid") && canAcoustId ? h("div", { class: "mb-sound" },
    h("div", { class: "mb-sound-text" },
      h("strong", {}, "Identify by sound"),
      h("span", {}, sound
        ? `Recognised ${sound.identified} of ${plural(sound.total, "song")}.${unknown.length ? ` Not recognised: ${unknown.slice(0, 3).map((f) => relativeToFolder(f.path)).join(", ")}${unknown.length > 3 ? ` +${unknown.length - 3} more` : ""}.` : ""}`
        : "Works even on untagged files. Codetta fingerprints each song here and sends only that code to AcoustID.")),
    h("button", { class: "btn", type: "button", disabled: mb.busy === "sound", "aria-busy": String(mb.busy === "sound"), onclick: mbIdentify },
      mb.busy === "sound" ? "Listening…" : sound ? "Listen again" : "Listen")) : null;
  setKids(body,
    queueBar(),
    h("p", { class: "mb-lead" }, `Find the release for ${mb.target.label}. Pick the exact edition (year, country, format), then review every change before it's written.`),
    isPerson() || mbQueue.active ? null : h("p", { class: "hint mb-tidy" }, "Lots to match? ",
      h("button", { class: "link-btn", type: "button", onclick: () => openSettings("library", "set-care") }, "Auto-match"),
      " can work through your whole library by itself."),
    sourceTabs(enabled),
    soundBox,
    h("form", { class: "mb-search", onsubmit: search },
      h("label", { class: "field" }, h("span", { class: "field-label" }, "Album"), album),
      h("label", { class: "field" }, h("span", { class: "field-label" }, "Artist"), artist),
      h("button", { class: "btn", type: "submit", disabled: mb.busy === "sound" }, icon("search"), "Search")),
    h("form", { class: "mb-link", onsubmit: useLink },
      h("label", { class: "field" }, h("span", { class: "field-label" }, "Or paste a release link"), link),
      h("button", { class: "btn", type: "submit", disabled: mb.busy === "sound" }, "Use link")),
    list);
  const creditKeys = singleSource ? [src] : (enabled.length ? enabled : ["musicbrainz"]);
  const creditLinks = creditKeys
    .map((k) => CATALOG_CREDITS[k])
    .filter(Boolean)
    .flatMap(([name, url], idx) => (idx ? [", ", h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, name)]
      : [h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, name)]));
  setKids($("#mb-foot"),
    h("span", { class: "mb-credit" }, "Data from ", ...creditLinks),
    h("span", { class: "spacer" }),
    mbQueue.active ? h("button", { class: "btn", type: "button", onclick: skipQueueItem }, "Skip") : null,
    h("button", { class: "btn", type: "button", "data-close": true }, mbQueue.active ? "Stop queue" : "Cancel"));
}

// ---- Editions: every edition of the album, to switch between ------------------------------------

async function loadEditions(id) {
  if (mb.editions?.for === id) return;
  mb.editions = { for: id, loading: true };
  try {
    const d = await api("GET", `/api/musicbrainz/editions?release=${encodeURIComponent(id)}`);
    mb.editions = { for: id, ...d };
  } catch (err) { mb.editions = { for: id, error: err.message }; }
  if (mb.showEditions) renderMbReview();
}

function editionsList(id) {
  const e = mb.editions;
  if (!e || e.for !== id || e.loading) return h("p", { class: "loading mb-editions" }, "Finding every edition on MusicBrainz…");
  if (e.error) return h("div", { class: "error-box" }, e.error);
  return h("div", { class: "mb-editions" },
    h("p", { class: "hint" }, `${plural(e.editions.length, "edition")} of “${e.title}”${e.first ? `, first released ${mbYear(e.first)}` : ""}. Pick the one that matches your copy.`),
    h("ul", { class: "mb-edition-list" }, e.editions.map((c) => h("li", {},
      h("button", { class: `mb-edition${c.current ? " current" : ""}`, type: "button", disabled: c.current,
        onclick: () => { mb.showEditions = false; mbPick(c.id); } },
      h("span", { class: "mb-edition-main" },
        h("strong", {}, [mbYear(c.date) || "No date", c.country].filter(Boolean).join("\u00a0· ")),
        h("span", {}, [c.formats, c.track_count ? plural(c.track_count, "song") : "", c.labels[0], c.disambiguation].filter(Boolean).join("\u00a0· "))),
      c.current ? h("span", { class: "mb-edition-tag" }, "This one") : c.recommended ? h("span", { class: "mb-edition-tag rec" }, "Recommended") : null)))));
}

export async function editionSettings() {
  let p;
  try { p = await api("GET", "/api/editions"); } catch (err) { return h("p", { class: "error-box" }, err.message); }
  const sw = (name, title, sub, on) => h("label", { class: "switch-row" },
    h("span", { class: "switch-text" }, h("span", { class: "switch-title" }, title), h("span", { class: "switch-sub" }, sub)),
    h("input", { type: "checkbox", role: "switch", name, checked: on }));
  const format = h("select", { name: "format" }, [["any", "Any"], ["digital", "Digital"], ["cd", "CD"], ["vinyl", "Vinyl"]]
    .map(([v, l]) => h("option", { value: v, selected: p.format === v }, l)));
  const countries = [["", "Any"], ["XW", "Worldwide"], ["US", "United States"], ["GB", "United Kingdom"], ["CA", "Canada"], ["AU", "Australia"],
    ["DE", "Germany"], ["FR", "France"], ["JP", "Japan"], ["NL", "Netherlands"], ["SE", "Sweden"], ["IT", "Italy"], ["ES", "Spain"], ["BR", "Brazil"]];
  if (p.country && !countries.some(([v]) => v === p.country)) countries.push([p.country, p.country]);
  const country = h("select", { name: "country" }, countries.map(([v, l]) => h("option", { value: v, selected: p.country === v }, l)));
  // Apple's store differs by country (some albums are only in some): which one iTunes is searched in.
  const stores = [["", "Same as preferred country"], ...countries.filter(([v]) => v && v !== "XW")];
  if (p.store && !stores.some(([v]) => v === p.store)) stores.push([p.store, p.store]);
  const store = h("select", { name: "store" }, stores.map(([v, l]) => h("option", { value: v, selected: (p.store || "") === v }, l)));
  // How artists are named in the tags a match writes (core/musicbrainz.py name_artists).
  const names = h("select", { name: "artist_names" }, [["credited", "As the release credits them"], ["standard", "Their own name"],
    ["language", "In a language"]].map(([v, l]) => h("option", { value: v, selected: (p.artist_names || "credited") === v }, l)));
  const langs = [["en", "English"], ["es", "Spanish"], ["fr", "French"], ["de", "German"], ["it", "Italian"], ["pt", "Portuguese"],
    ["pt_BR", "Portuguese (Brazil)"], ["nl", "Dutch"], ["sv", "Swedish"], ["pl", "Polish"], ["tr", "Turkish"], ["ja", "Japanese"],
    ["ko", "Korean"], ["zh", "Chinese"], ["ru", "Russian"], ["uk", "Ukrainian"], ["ar", "Arabic"], ["hi", "Hindi"]];
  if (p.artist_language && !langs.some(([v]) => v === p.artist_language)) langs.push([p.artist_language, p.artist_language]);
  const lang = h("select", { name: "artist_language", "aria-label": "Language" },
    langs.map(([v, l]) => h("option", { value: v, selected: (p.artist_language || "en") === v }, l)));
  const langField = h("label", { class: "field" }, h("span", { class: "field-label" }, "Language"), lang);
  const showLang = () => { langField.hidden = names.value !== "language"; };
  names.addEventListener("change", showLang);
  showLang();
  const form = h("div", { class: "edition-prefs" },
    sw("original_year", "Use the album's original year", "A 2011 reissue of a 1977 album is tagged and filed as 1977.", p.original_year),
    h("label", { class: "field" }, h("span", { class: "field-label" }, "Preferred format"), format),
    h("label", { class: "field" }, h("span", { class: "field-label" }, "Preferred country"), country),
    sw("avoid_deluxe", "Prefer the standard edition", "Skip deluxe and expanded editions, unless your files match one.", p.avoid_deluxe),
    h("label", { class: "field" }, h("span", { class: "field-label" }, "iTunes store"), store),
    h("p", { class: "hint" }, "Apple's catalogue differs by country, and some albums are only in some stores. Codetta tries the US store when this one has nothing."),
    h("label", { class: "field" }, h("span", { class: "field-label" }, "Artist names"), names),
    langField,
    h("p", { class: "hint" }, "“Their own name” writes Kanye West where a release credits “Kanye”. “In a language” uses MusicBrainz's name for them in it "
      + "(米津玄師 is Kenshi Yonezu in English); names it doesn't know stay as credited. For albums matched from now on: match an album again to rename its artists."));
  const save = h("button", { class: "btn primary", type: "button" }, "Save");
  save.addEventListener("click", async () => {
    save.disabled = true;
    try {
      await api("PUT", "/api/editions", { original_year: $('[name="original_year"]', form).checked, format: format.value,
        country: country.value, avoid_deluxe: $('[name="avoid_deluxe"]', form).checked, store: store.value,
        artist_names: names.value, artist_language: lang.value });
      toast("Saved", "success");
    } catch (err) { toast(err.message, "error"); }
    finally { save.disabled = false; }
  });
  return h("div", { class: "set-pad" },
    h("p", { class: "hint set-lead" }, "An album can have dozens of editions. When Codetta matches on its own (the inbox, Auto-match), it picks the one you'd pick."),
    form, h("div", { class: "set-actions" }, save));
}

function mbPick(id) {
  mb.release = id;
  mb.proposal = null;
  mb.pairs = {};
  mb.fields = null;
  mb.openFiles = new Set();
  mb.error = null;
  mb.needsAcoustID = false;
  mbPreview(0);
}

function mbBody(extra = {}) {
  return {
    ...mb.target.body, release: mb.release, mode: mb.mode, cover: mb.cover,
    cover_image: mb.coverPick?.release === mb.release ? mb.coverPick.image : "",
    pairs: Object.fromEntries(Object.entries(mb.pairs).map(([p, t]) => [p, t || null])),
    recordings: mb.recordings,
    fields: mb.fields ? [...mb.fields] : null,
    genres: mb.genres, // ticked from the start (the Inbox's setting)
    refresh: mb.refresh, replace_hand: mb.replaceHand,
    ...extra,
  };
}

function mbPreview(delay = 200) {
  clearTimeout(mb.timer);
  mb.busy = true;
  if (!mb.proposal) renderMbReview();
  else $("#mb-go")?.setAttribute("disabled", "");
  mb.timer = setTimeout(async () => {
    const token = ++mb.token;
    try {
      const p = await mbAsk("/api/musicbrainz/preview", mbBody({ fresh: mb.refresh && !mb.proposal }));
      if (token !== mb.token) return;
      mb.proposal = p;
      if (mb.refresh) mb.release = p.release.id;
      mb.error = null;
      mb.needsAcoustID = false;
      if (!mb.fields) mb.fields = new Set(p.fields);
    } catch (err) {
      if (token !== mb.token) return;
      mb.error = err.message;
    }
    mb.busy = false;
    renderMbReview();
  }, delay);
}

function mbValue(values) {
  return values.length ? values.join("; ") : "";
}

function renderMbReview() {
  const body = $("#mb-body");
  const p = mb.proposal;
  const back = mb.refresh ? null : h("button", { class: "btn", type: "button", onclick: () => { mbStop(); mb.release = null; renderMbSearch(); } }, "Back");
  if (!p) {
    setKids(body, queueBar(), mb.error ? h("div", { class: "error-box" }, mb.error)
      : h("p", { class: "loading" }, mb.refresh ? "Asking MusicBrainz what's new…"
        : tr("Reading the release from {source}…", { source: releaseSourceName(mb.release) })));
    setKids($("#mb-foot"), h("button", { class: "btn quiet", type: "button", "data-close": true }, mbQueue.active ? "Stop queue" : "Cancel"), h("span", { class: "spacer" }), back);
    return;
  }
  const scroll = body.scrollTop;
  const r = p.release;
  const labels = new Map(p.groups.flatMap((g) => g.fields.map((f) => [f.key, f.label])));

  // Fields to include, by group.
  const groups = h("div", { class: "mb-groups" }, p.groups.map((g) => {
    const keys = g.fields.map((f) => f.key);
    const on = keys.filter((k) => mb.fields.has(k)).length;
    const all = h("input", { type: "checkbox", checked: on === keys.length, indeterminate: on > 0 && on < keys.length });
    all.addEventListener("change", () => {
      for (const k of keys) all.checked ? mb.fields.add(k) : mb.fields.delete(k);
      mbPreview();
      renderMbReview();
    });
    const open = mb.openGroups.has(g.id);
    return h("div", { class: `mb-group${open ? " open" : ""}` },
      h("div", { class: "mb-group-row" },
        h("label", { class: "check" }, all, h("span", { class: "mb-group-name" }, g.label)),
        keys.length > 1 ? h("button", {
          class: "link-btn mb-group-more", type: "button", "aria-expanded": String(open),
          onclick: () => { open ? mb.openGroups.delete(g.id) : mb.openGroups.add(g.id); renderMbReview(); },
        }, on === keys.length ? "All" : `${on} of ${keys.length}`, icon("chevron")) : null),
      open ? h("div", { class: "mb-group-fields" }, g.fields.map((f) => {
        const box = h("input", { type: "checkbox", checked: mb.fields.has(f.key) });
        box.addEventListener("change", () => {
          box.checked ? mb.fields.add(f.key) : mb.fields.delete(f.key);
          mbPreview();
          renderMbReview();
        });
        return h("label", { class: "check" }, box, f.label);
      })) : null);
  }));

  const segmented = (name, value, options, onpick, disabled = false) => h("div", { class: "segmented" },
    options.map(([v, label]) => {
      const input = h("input", { type: "radio", name, value: v, checked: value === v, disabled });
      input.addEventListener("change", () => { onpick(v); mbPreview(); });
      return h("label", {}, input, h("span", {}, label));
    }));

  // Files and what changes in each.
  const used = new Set(p.files.map((f) => f.track?.id).filter(Boolean));
  const multiDisc = new Set(p.tracks.map((t) => t.disc)).size > 1;
  const trackLabel = (t) => `${multiDisc ? `${t.disc}-` : ""}${t.number || t.position}. ${t.title}${t.length ? ` (${fmtDuration(t.length)})` : ""}`;
  const changing = p.files.filter((f) => !f.error && f.track && (Object.keys(f.changes).length || f.cover));
  const tagTotal = changing.reduce((n, f) => n + Object.keys(f.changes).length, 0);
  const covers = changing.filter((f) => f.cover).length;
  const check = p.files.filter((f) => f.confidence === "check" || (!f.track && !f.error)).length;
  const files = p.files.map((f) => {
    const name = relativeToFolder(f.path);
    if (f.error) return h("div", { class: "mb-file error" }, h("div", { class: "mb-file-name" }, name), h("div", { class: "note" }, f.error));
    const select = h("select", { "aria-label": `Track for ${name}` },
      h("option", { value: "" }, "Leave this file alone"),
      p.tracks.map((t) => h("option", { value: t.id, selected: f.track?.id === t.id },
        `${trackLabel(t)}${used.has(t.id) && f.track?.id !== t.id ? "  · used" : ""}`)));
    select.addEventListener("change", () => { mb.pairs[f.path] = select.value; mbPreview(0); });
    const keys = Object.keys(f.changes);
    const state_ = !f.track ? "skip" : f.confidence === "check" ? "check" : "ok";
    const diff = keys.length || f.cover ? h("details", { class: "mb-diff", open: mb.openFiles.has(f.path) },
      h("summary", {}, [keys.length ? plural(keys.length, "tag") : "", f.cover ? "cover" : ""].filter(Boolean).join(" + ")),
      h("div", { class: "mb-diff-list" },
        keys.map((k) => h("div", { class: "mb-diff-row" },
          h("span", { class: "mb-diff-key" }, labels.get(k) || k),
          h("span", { class: "mb-diff-val", dir: "auto" },
            f.changes[k].old.length ? [h("span", { class: "mb-old" }, mbValue(f.changes[k].old)), " → "] : null,
            h("span", { class: "mb-new" }, mbValue(f.changes[k].new)),
            // An Action that runs on every match (Settings → Library → After every match) made this one.
            f.changes[k].by ? h("span", { class: "mb-by" }, ` · ${f.changes[k].by}`) : null))),
        f.cover ? h("div", { class: "mb-diff-row" }, h("span", { class: "mb-diff-key" }, "Cover"),
          h("span", { class: "mb-diff-val" }, mb.coverPick?.release === mb.release && mb.coverPick.image
            ? (f.has_art ? "Replace with the cover you chose" : "Add the cover you chose")
            : f.has_art ? "Replace with the release's front cover" : "Add the release's front cover")) : null)) : null;
    if (diff) diff.addEventListener("toggle", () => { diff.open ? mb.openFiles.add(f.path) : mb.openFiles.delete(f.path); });
    return h("div", { class: `mb-file ${state_}` },
      h("div", { class: "mb-file-head" },
        h("span", { class: "mb-file-icon", role: "img", "aria-label": state_ === "ok" ? "Matched" : state_ === "check" ? "Check this match" : "Not matched" },
          icon(state_ === "ok" ? "check" : "alert")),
        h("span", { class: "mb-file-name", title: f.path }, name),
        select),
      f.notes?.length && state_ !== "ok" ? h("div", { class: "note" }, f.notes.join("\u00a0· ")) : null,
      f.unsupported?.length ? h("div", { class: "note" }, `This format can't store: ${f.unsupported.map((k) => labels.get(k) || k).join(", ")}`) : null,
      diff || (f.track ? h("div", { class: "note" }, mb.refresh ? "Up to date" : "Already matches") : null));
  });
  const spare = p.tracks.filter((t) => !used.has(t.id)).length;

  const summary = [];
  const fresh = p.refresh;
  if (fresh && !fresh.seen) summary.push("Codetta hasn't tagged this album from MusicBrainz before, so this shows every difference.");
  else if (fresh && !fresh.changed.length) summary.push("Nothing has changed on MusicBrainz since Codetta last tagged this album.");
  else if (fresh) summary.push(`Changed on MusicBrainz since Codetta last tagged this album: ${fresh.changed.map((k) => labels.get(k) || k).join(", ")}.`);
  const what = covers ? `${plural(tagTotal, "tag")}, cover on ${covers}` : plural(tagTotal, "tag");
  if (changing.length) summary.push(changing.length === 1 ? `1 song will change (${what}).` : `${plural(changing.length, "song")} will change (${what}).`);
  else if (!fresh) summary.push("Nothing to change with these settings.");
  else if (fresh.held) summary.push("Only tags you changed by hand differ, and they're kept.");
  else if (!fresh.seen || fresh.changed.length) summary.push("Nothing to update.");
  if (check) summary.push(`${plural(check, "file")} to check.`);
  if (spare) summary.push(spare === 1 ? "1 song on this release has no file here." : `${plural(spare, "song")} on this release have no file here.`);

  setKids(body,
    queueBar(),
    h("div", { class: "mb-release" },
      mbThumb(r.id, 250, ownCover(p)),
      h("div", { class: "mb-release-main" },
        h("div", { class: "mb-cand-title", dir: "auto" }, r.title, r.disambiguation ? h("span", { class: "mb-dis" }, ` (${r.disambiguation})`) : null),
        h("div", { class: "mb-cand-artist", dir: "auto" }, r.artist),
        h("div", { class: "mb-cand-meta" }, mbMeta(r)),
        h("div", { class: "mb-release-links" },
          mb.refresh ? null : h("button", { class: "link-btn", type: "button", onclick: () => { mbStop(); mb.release = null; renderMbSearch(); } }, "Choose another release"),
          r.source === "musicbrainz" && connectionOn("musicbrainz") && !mb.refresh ? h("button", { class: "link-btn", type: "button", "aria-expanded": String(!!mb.showEditions),
            onclick: () => { mb.showEditions = !mb.showEditions; renderMbReview(); if (mb.showEditions) loadEditions(r.id); } }, "Other editions") : null,
          h("a", { href: r.url, target: "_blank", rel: "noopener noreferrer" },
            // A match can come from another catalog: say whose page this opens (#60).
            { deezer: "View on Deezer", itunes: "View on Apple Music", discogs: "View on Discogs" }[r.source] || "View on MusicBrainz")))),
    mb.showEditions ? editionsList(r.id) : null,
    mb.error ? h("div", { class: "error-box" }, mb.error) : null,
    h("div", { class: "field" }, h("span", { class: "field-label" }, "Include"), groups),
    fresh?.held || mb.replaceHand ? handChoice(fresh?.held || 0) : null,
    h("div", { class: "mb-options" },
      mb.refresh ? null : h("fieldset", { class: "field" }, h("legend", { class: "field-label" }, "Tags the files already have"),
        segmented("mb-mode", mb.mode, [["overwrite", "Replace them"], ["fill", "Only fill empty"]], (v) => { mb.mode = v; })),
      h("fieldset", { class: "field" }, h("legend", { class: "field-label" }, "Cover"),
        segmented("mb-cover", r.has_cover === false ? "none" : mb.cover,
          [["missing", "Where missing"], ["all", "Replace all"], ["none", "Leave"]], (v) => { mb.cover = v; }, r.has_cover === false),
        r.has_cover === false ? h("p", { class: "hint" }, "This release has no cover art on the Cover Art Archive.") : null,
        r.source === "musicbrainz" && r.has_cover !== false && mb.cover !== "none" ? coverChooser(r.id) : null)),
    canFile() ? fileChoice() : null,
    h("p", { class: "preview-summary", "aria-live": "polite" }, sentences(summary)),
    h("div", { class: "mb-files" }, files));
  body.scrollTop = scroll;

  // Back sits beside the main button (the two you choose between here); Cancel keeps away from both.
  const filing = canFile() && fileAfter();
  setKids($("#mb-foot"),
    h("button", { class: "btn quiet", type: "button", "data-close": true }, mbQueue.active ? "Stop queue" : "Cancel"),
    h("span", { class: "spacer" }),
    back,
    h("button", { class: "btn primary", type: "button", id: "mb-go", disabled: mb.busy || !changing.length, onclick: mbApply },
      changing.length ? (mb.refresh ? `Update ${plural(changing.length, "song")}`
        : filing ? `Write and organize ${plural(changing.length, "song")}` : `Write to ${plural(changing.length, "song")}`)
        : mb.refresh ? "Update" : "Write"));
}

// "Organize after writing": one step instead of Write, then Organize. Remembered in this browser.
const fileAfter = () => { try { return localStorage.getItem("codetta-mb-organize") === "1"; } catch { return false; } };
/** Only for music in the library itself, matched by hand (the inbox files its albums its own way). */
const canFile = () => !mb.refresh && !mb.onWritten && !isSpecialPath(mb.target?.body?.folder || state.path) && !isListener();

function fileChoice() {
  const box = h("input", { type: "checkbox", role: "switch", checked: fileAfter() });
  box.addEventListener("change", () => {
    try { localStorage.setItem("codetta-mb-organize", box.checked ? "1" : "0"); } catch { /* private mode: just this time */ }
    renderMbReview();
  });
  return h("label", { class: "switch-row mb-hand mb-after" },
    h("span", { class: "switch-text" }, h("span", { class: "switch-title" }, "Organize after writing"),
      h("span", { class: "switch-sub" }, "Then rename the files and put them in their folder, using your pattern from Settings → Library. Codetta remembers this choice.")),
    box);
}

/** After a write: rename and file the same songs (Organize, with the saved pattern). The first
 *  song moved, or null. Its own entry in the activity log, undone by itself. */
async function fileWritten() {
  const { paths, folder } = mb.target.body;
  try {
    const res = await api("POST", "/api/organize/apply", paths ? { paths } : { folder });
    const held = res.failed + res.held.length;
    if (held === 1) toast(`Organized ${plural(res.moved, "file")}; 1 stayed where it was. Open Organize to see why.`, "error");
    else if (held) toast(`Organized ${plural(res.moved, "file")}; ${held} stayed where they were. Open Organize to see why.`, "error");
    else if (res.moved) toast(`Organized ${plural(res.moved, "file")}. Undo is in Activity.`, "success");
    return res.results.find((r) => r.ok) || null;
  } catch (err) {
    toast(`The tags were written, but the files weren't organized: ${err.message}`, "error");
    return null;
  }
}

/** A refresh keeps tags changed by hand since the album was tagged; this lets them be replaced too. */
function handChoice(held) {
  const box = h("input", { type: "checkbox", role: "switch", checked: mb.replaceHand });
  box.addEventListener("change", () => { mb.replaceHand = box.checked; mbPreview(0); });
  return h("label", { class: "switch-row mb-hand" },
    h("span", { class: "switch-text" }, h("span", { class: "switch-title" }, "Also replace tags you changed by hand"),
      h("span", { class: "switch-sub" }, mb.replaceHand ? "Your own changes will be replaced too."
        : held === 1 ? "1 tag you changed since is kept as it is." : `${held} tags you changed since are kept as they are.`)),
    box);
}

async function mbApply() {
  const go = $("#mb-go");
  go.disabled = true;
  go.textContent = "Writing…";
  try {
    const res = await api("POST", "/api/musicbrainz/apply", mbBody());
    const inQueue = mbQueue.active;
    if (!inQueue) closeDialog($("#mb-dialog"));
    const failed = res.results.filter((r) => !r.ok);
    const from = SOURCE_NAMES[mb.proposal?.release?.source] || releaseSourceName(mb.release);
    if (failed.length) toast(`Tagged ${plural(res.updated, "song")}; ${failed.length} failed: ${failed[0].error}`, "error");
    else toast(mb.refresh ? `Updated ${plural(res.updated, "song")} from MusicBrainz. Undo is in Activity.`
      : tr("Tagged {songs} from {source}. Undo is in Activity.", { songs: plural(res.updated, "song"), source: from }), "success");
    if (res.cover_error) toast(`Cover art wasn't added: ${res.cover_error}`, "error");
    const filed = !failed.length && canFile() && fileAfter() ? await fileWritten() : null;
    refreshActivity();
    folderCache.clear(); folderCovers.clear();
    if (inQueue) {
      if (!failed.length) mbQueue.matched++;
      invalidateHealth();
      loadQueueItem(mbQueue.index + 1);
      return;
    }
    if (mb.onWritten) { const done = mb.onWritten; mb.onWritten = null; done(mb.release); }
    else invalidateHealth();
    try {
      if (filed) await api("GET", `/api/browse?path=${encodeURIComponent(state.path)}`); // is this folder still here?
      await loadFolder(state.path, { keepScroll: true });
    } catch {
      navigate(filed.dst.split("/").slice(0, -1).join("/")); // emptied by the move: go where the music went
    }
  } catch (err) {
    toast(err.message, "error");
    mbPreview(0);
  }
}
