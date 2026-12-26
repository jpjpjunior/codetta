// The search bar: exploring MusicBrainz (!mb), bangs and rolling search ideas.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, closeDialog, h, icon, openDialog, playOut, replay, restoreWorking, setKids, working } from "./dom.js";
import { api } from "./api.js";
import { els, first, fmtDuration, plural, state, toast } from "./state.js";
import { t as tr } from "./i18n.js";
import {
  folderCache, hashFor, isSearch, loadFolder, mbKey, MBX, navigate, renderFilterChips,
} from "./browse.js";
import {
  allVisibleSelected, folderCovers, openToolsMenu, renderFolderHead, renderFolders, renderTracks, setSelectMode,
  toggleSelectAllVisible,
} from "./tools.js";
import { refreshActivity } from "./activity.js";
import {
  applyConnections, connectionOn, finishStep, setupLogo, stepCount,
} from "./setup.js";
import { mbMeta, mbThumb, openMusicBrainzFor } from "./musicbrainz.js";
import {
  etaText, loadSlskd, progressBar, refreshInboxBadge, sk, SK_ACTIVE, SK_LABELS, skReady, skSize,
} from "./inbox.js";
import { openSettings } from "./settings.js";
import { cancelLiveSuggestions, showLiveSuggestions } from "./suggest.js";

// ---- Explore MusicBrainz (the !mb bang): search results, artists, releases ---------------------------

const mbLink = (key, ...kids) => h("a", { href: hashFor(MBX + key) }, ...kids);
const mbGroupCover = (id) => {
  const img = h("img", { class: "mbx-cover", src: `/api/musicbrainz/cover/${id}?size=250&kind=release-group`, alt: "",
    loading: "lazy", decoding: "async", width: "160", height: "160" });
  img.addEventListener("error", () => img.replaceWith(h("span", { class: "mbx-cover mbx-noart", "aria-hidden": "true" }, icon("note"))), { once: true });
  return img;
};
const mbGroupKind = (g) => [g.type, ...(g.secondary || [])].filter(Boolean).join("\u00a0· ");
const fmtLen = (s) => (s == null ? "" : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`);
const lifeText = (a) => (a.begin || a.end ? `${a.begin || "?"}${a.ended || a.end ? `–${a.end || "?"}` : "–"}` : "");

function mbOwnedBadge(folder) {
  return folder == null ? null : h("a", { class: "mbx-owned", href: hashFor(folder), title: `In your library: ${folder}` }, icon("check"), "In your library");
}

function mbGroupCard(g, showArtist = true) {
  return h("div", { class: "mbx-card" },
    mbLink(`rg:${g.id}`, mbGroupCover(g.id)),
    h("div", { class: "mbx-card-text" },
      mbLink(`rg:${g.id}`, h("strong", { dir: "auto" }, g.title)),
      showArtist && g.artist ? h("span", { dir: "auto" }, g.artist_id ? mbLink(`artist:${g.artist_id}`, g.artist) : g.artist) : null,
      h("span", { class: "mbx-meta" }, [g.year, mbGroupKind(g)].filter(Boolean).join("\u00a0· ")),
      mbOwnedBadge(g.in_library)));
}

function mbArtistRow(a) {
  return h("a", { class: "mbx-artist", href: hashFor(MBX + "artist:" + a.id) },
    h("span", { class: "mbx-avatar", "aria-hidden": "true" }, (a.name || "?").slice(0, 1).toUpperCase()),
    h("span", { class: "mbx-artist-text" },
      h("strong", { dir: "auto" }, a.name, a.disambiguation ? h("span", { class: "mbx-dis" }, ` (${a.disambiguation})`) : null),
      h("span", { class: "mbx-meta" }, [a.type, a.area || a.country, lifeText(a)].filter(Boolean).join("\u00a0· "))),
    icon("chevron"));
}

export function showMbLoading(path) {
  const { kind, value } = mbKey(path);
  const what = kind === "search" ? `Looking up “${value}” on MusicBrainz` : kind === "artist" ? "Loading the artist from MusicBrainz" : "Loading the release from MusicBrainz";
  els.browser.classList.remove("is-loading");
  $("#health-slot").hidden = true;
  setKids(els.folderHead, h("div", { class: "mbx-loading" },
    h("h1", { dir: "auto" }, kind === "search" ? value : "\u00a0"),
    h("p", { class: "mbx-wait" }, h("span", { class: "spinner", "aria-hidden": "true" }), `${what}…`),
    h("p", { class: "mbx-source" }, "MusicBrainz answers one request a second, so this can take a few seconds.")));
  els.folders.classList.add("mbx-host");
  setKids(els.folders, h("div", { class: "mbx-grid mbx-skeleton", "aria-hidden": "true" },
    Array.from({ length: 6 }, () => h("div", { class: "mbx-card" }, h("span", { class: "mbx-cover sk-shimmer" }),
      h("span", { class: "sk-line sk-shimmer" }), h("span", { class: "sk-line short sk-shimmer" })))));
  els.tracks.replaceChildren();
}

export function renderMbHead(f) {
  const d = f.mb;
  const source = h("p", { class: "mbx-source" }, icon("musicbrainz"), "From MusicBrainz, the open music encyclopedia");
  if (d.kind === "search") {
    setKids(els.folderHead, h("div", {}, h("h1", {}, d.query),
      h("p", {}, `${plural(d.artists.length, "artist")} and ${plural(d.releases.length, "release")} on MusicBrainz`), source));
  } else if (d.kind === "artist") {
    setKids(els.folderHead, h("div", {},
      h("h1", { dir: "auto" }, d.name),
      h("p", { class: "album-meta" }, [d.type, d.area || d.country, lifeText(d), d.disambiguation].filter(Boolean).join("\u00a0· ")),
      d.genres.length ? h("div", { class: "album-chips" }, h("span", { class: "spot-chip" }, d.genres.join(", "))) : null,
      d.links.length ? h("div", { class: "mbx-links" }, d.links.map((l) =>
        h("a", { href: l.url, target: "_blank", rel: "noopener noreferrer" }, l.label))) : null,
      source),
    h("div", { class: "folder-actions" },
      h("a", { class: "btn", href: `https://musicbrainz.org/artist/${d.id}`, target: "_blank", rel: "noopener noreferrer" }, "View on MusicBrainz")));
  } else {
    const r = d.release;
    setKids(els.folderHead,
      h("div", { class: "album-head" },
        (() => { const c = mbGroupCover(d.id); c.classList.add("album-cover"); return c; })(),
        h("div", {},
          h("h1", { dir: "auto" }, d.title),
          h("p", { class: "album-meta" },
            d.artist_id ? mbLink(`artist:${d.artist_id}`, h("b", { dir: "auto" }, d.artist)) : h("b", {}, d.artist),
            [d.year, mbGroupKind(d), r?.label, r?.catno, r?.format].filter(Boolean).map((x) => ` · ${x}`).join("")),
          h("div", { class: "album-chips" },
            d.genres.length ? h("span", { class: "spot-chip" }, d.genres.join(", ")) : null,
            mbOwnedBadge(d.in_library)),
          d.editions > 1 ? h("p", { class: "mbx-source" }, `Showing the first official edition of ${d.editions}.`) : null)),
      h("div", { class: "folder-actions" },
        d.in_library != null ? h("button", { class: "btn primary", type: "button", onclick: () => navigate(d.in_library) }, "Open in library") : null,
        skReady() ? h("button", { class: "mb-find sk-find in-actions", type: "button", onclick: () => {
          els.filter.value = [d.artist, d.title].filter(Boolean).join(" ");
          setBang("slskd", d.in_library || "");
          els.filter.focus();
        } }, h("span", { class: "mb-find-inner" }, icon("slskd"), h("span", { class: "mb-find-long" }, "Find in slskd"), h("span", { class: "mb-find-short" }, "Find"))) : null,
        h("a", { class: "btn", href: `https://musicbrainz.org/release-group/${d.id}`, target: "_blank", rel: "noopener noreferrer" }, "View on MusicBrainz")));
  }
  els.tracks.classList.remove("selecting");
}

export function renderMbBody(f) {
  const d = f.mb;
  els.folders.classList.remove("as-list");
  if (d.kind === "search") {
    setKids(els.folders, h("div", { class: "mbx" },
      d.artists.length ? h("section", {}, h("h2", { class: "mbx-h" }, "Artists"), h("div", { class: "mbx-artists" }, d.artists.map(mbArtistRow))) : null,
      d.releases.length ? h("section", {}, h("h2", { class: "mbx-h" }, "Releases"), h("div", { class: "mbx-grid" }, d.releases.map((g) => mbGroupCard(g)))) : null,
      !d.artists.length && !d.releases.length ? h("div", { class: "empty" }, h("strong", {}, "Nothing on MusicBrainz"), h("span", {}, "Try fewer or different words.")) : null));
  } else if (d.kind === "artist") {
    const sections = [["Albums", (g) => g.type === "Album" && !g.secondary.length], ["EPs", (g) => g.type === "EP" && !g.secondary.length],
      ["Singles", (g) => g.type === "Single" && !g.secondary.length], ["Compilations, live and more", (g) => g.secondary.length > 0]];
    const owned = d.groups.filter((g) => g.in_library != null).length;
    setKids(els.folders, h("div", { class: "mbx" },
      owned ? h("p", { class: "mbx-source" }, `You have ${owned} of these in your library.`) : null,
      sections.map(([title, test]) => {
        const items = d.groups.filter(test);
        return items.length ? h("section", {}, h("h2", { class: "mbx-h" }, title, h("span", {}, ` ${items.length}`)),
          h("div", { class: "mbx-grid" }, items.map((g) => mbGroupCard(g, false)))) : null;
      }),
      !d.groups.length ? h("div", { class: "empty" }, h("strong", {}, "No albums, EPs or singles listed"), h("span", {}, "MusicBrainz may not have them yet.")) : null));
  } else {
    const tracks = d.release?.tracks || [];
    const multi = tracks.some((t) => t.discs > 1);
    let disc = 0;
    setKids(els.folders, h("div", { class: "mbx" },
      tracks.length ? h("ol", { class: "mbx-tracks" }, tracks.flatMap((t) => {
        const head = multi && t.disc !== disc ? h("li", { class: "mbx-disc" }, `Disc ${t.disc}`) : null;
        disc = t.disc;
        return [head, h("li", { class: "mbx-track" },
          h("span", { class: "mbx-n" }, t.number),
          h("span", { class: "mbx-t", dir: "auto" }, t.title, t.artist && t.artist !== d.artist ? h("span", { class: "mbx-dis" }, ` · ${t.artist}`) : null),
          h("span", { class: "mbx-len" }, fmtLen(t.length)))];
      })) : h("div", { class: "empty" }, h("strong", {}, "No tracklist on MusicBrainz yet"))));
  }
}

/** A button that's just an icon until you point at it (or tab to it): then its name slides out.
 *  Touch screens keep the icon; its name is still read out and shown as a tooltip. */
export function iconButton(name, label, onclick, { title = label, cls = "", pressed = null } = {}) {
  return h("button", { class: `btn icon-expand ${cls}`, type: "button", onclick, title, "aria-label": label,
    "aria-pressed": pressed == null ? null : String(pressed) },
  icon(name), h("span", { class: "icon-expand-label", "aria-hidden": "true" }, label));
}

export function selectButtons(f) {
  if (!f.tracks.length) return [];
  return [
    state.selectMode ? iconButton("selectall", allVisibleSelected() ? "Deselect all" : "Select all", toggleSelectAllVisible,
      { cls: "phone-only sel-btn" }) : null,
    iconButton("select", state.selectMode ? "Done" : "Select", () => setSelectMode(!state.selectMode),
      { cls: `phone-only sel-btn${state.selectMode ? " primary" : ""}`, pressed: state.selectMode }),
  ];
}

// ---- Bangs: "!mb", "!slskd" in the search bar ------------------------------------------------------
//
// Typing a bang turns it into a chip; what you type next goes to that service
// instead of your library. Each bang is offered only while its connection is on.

export const bang = { kind: null, upgrade: "", hinted: new Set() };
export const BANGS = {
  mb: {
    names: ["mb", "musicbrainz"], label: "MusicBrainz", icon: "musicbrainz", about: "Artists and releases on MusicBrainz",
    placeholder: "Search MusicBrainz: artists, albums", available: () => connectionOn("musicbrainz"),
    missing: "MusicBrainz isn't on. Turn it on in Settings → Connections.",
    run: (q) => {
      const query = q.trim();
      if (!query) return;
      if (!enoughText(query)) { toast("Type at least two letters or numbers to search MusicBrainz.", "error"); return; }
      els.filter.value = ""; setBang(false); els.filter.blur(); navigate(MBX + "search:" + query); },
  },
  slskd: {
    names: ["slskd", "soulseek"], label: "slskd", icon: "slskd", about: "Look for music on Soulseek",
    placeholder: "Search Soulseek (* is a wildcard)", available: () => skReady(),
    missing: "Soulseek isn't connected. Set it up in Settings → Connections.",
    run: (q) => skSearch(q),
  },
  dz: {
    names: ["dz", "deezer"], label: "Deezer", icon: "deezer", about: "Albums on Deezer",
    note: "Deezer's search doesn't include release years. Open an album on Deezer for the full details.",
    placeholder: "Search Deezer: artists, albums", available: () => connectionOn("deezer"),
    missing: "Deezer isn't on. Turn it on in Settings → Connections.",
    run: (q) => catalogSearch("deezer", q),
  },
  it: {
    names: ["it", "itunes", "apple"], label: "iTunes", icon: "itunes", about: "Albums on iTunes and Apple Music",
    placeholder: "Search iTunes: artists, albums", available: () => connectionOn("itunes"),
    missing: "iTunes isn't on. Turn it on in Settings → Connections.",
    run: (q) => catalogSearch("itunes", q),
  },
  dg: {
    names: ["dg", "discogs"], label: "Discogs", icon: "discogs", about: "Albums on Discogs",
    placeholder: "Search Discogs: artists, albums", available: () => connectionOn("discogs"),
    missing: "Discogs isn't on. Turn it on in Settings → Connections.",
    run: (q) => catalogSearch("discogs", q),
  },
};

// ---- !dz and !it: albums on Deezer or iTunes, in a sheet -------------------------------------------

async function catalogSearch(source, q) {
  const query = q.trim();
  if (!query) return;
  const name = { deezer: "Deezer", itunes: "iTunes", discogs: "Discogs" }[source];
  if (!enoughText(query)) { toast(`Type at least two letters or numbers to search ${name}.`, "error"); return; }
  const chip = $("#bang-chip");
  chip?.classList.add("busy");
  let d;
  try { d = await api("GET", `/api/catalog/search?source=${source}&q=${encodeURIComponent(query)}`); }
  catch (err) { toast(err.message, "error"); return; }
  finally { chip?.classList.remove("busy"); }
  els.filter.value = ""; setBang(false); els.filter.blur();
  const cover = (id) => {
    const img = h("img", { class: "mbx-cover", src: `/api/musicbrainz/cover/${encodeURIComponent(id)}?size=250`, alt: "",
      loading: "lazy", decoding: "async", width: "160", height: "160" });
    img.addEventListener("error", () => img.replaceWith(h("span", { class: "mbx-cover mbx-noart", "aria-hidden": "true" }, icon("note"))), { once: true });
    return img;
  };
  const card = (a) => h("div", { class: "mbx-card" },
    a.url ? h("a", { href: a.url, target: "_blank", rel: "noopener noreferrer" }, cover(a.id)) : cover(a.id),
    h("div", { class: "mbx-card-text" },
      h("strong", { dir: "auto" }, a.title),
      a.artist ? h("span", { dir: "auto" }, a.artist) : null,
      h("span", { class: "mbx-meta" }, [a.year, a.type, a.tracks ? plural(a.tracks, "song") : ""].filter(Boolean).join("\u00a0· ")),
      a.in_library != null
        ? h("a", { class: "mbx-owned", href: hashFor(a.in_library), title: `In your library: ${a.in_library}`,
          onclick: () => closeDialog($("#confirm-dialog")) }, icon("check"), "In your library")
        : h("span", { class: "catalog-actions" },
          a.url ? h("a", { class: "link-btn", href: a.url, target: "_blank", rel: "noopener noreferrer" }, `Open on ${{ deezer: "Deezer", itunes: "Apple Music", discogs: "Discogs" }[source]}`) : null,
          skReady() ? h("button", { class: "link-btn", type: "button", onclick: () => {
            closeDialog($("#confirm-dialog")); setTimeout(() => skSearch(`${a.artist} ${a.title}`.trim(), ""), 250);
          } }, "Find in slskd") : null)));
  await ask({ title: `${name}: “${query}”`, confirmLabel: "Done", cancelLabel: null,
    message: d.albums.length ? `${plural(d.albums.length, "album")} on ${name}.` : `${name} has nothing for “${query}”.`,
    details: d.albums.length ? h("div", { class: "mbx-grid catalog-grid" }, d.albums.map(card)) : null });
}
const BANG_RE = /^!([a-z]+)(?=\s|$)/i; // the chip appears as soon as the bang's name is typed
const bangKind = (name) => Object.keys(BANGS).find((k) => BANGS[k].names.includes(name.toLowerCase())) || null;

export function filterPlaceholder() {
  if (bang.kind) return BANGS[bang.kind].placeholder;
  return isSearch() ? "Search library" : "Search anything";
}

/** Turn a bang's chip on (by kind) or off (null/false). ``true`` means slskd (Find in slskd). */
export function setBang(kind, upgrade = "") {
  if (kind === true) kind = "slskd";
  bang.kind = kind || null;
  bang.upgrade = bang.kind ? upgrade : "";
  const chip = $("#bang-chip");
  chip.hidden = !bang.kind;
  if (bang.kind) {
    const b = BANGS[bang.kind];
    chip.className = `bang-chip bang-${bang.kind}`;
    chip.replaceChildren(icon(b.icon), b.label);
    chip.setAttribute("aria-label", `${b.about} is on. Tap to turn it off`);
  }
  $(".topbar .search").classList.toggle("banged", !!bang.kind);
  const note = $("#bang-note"); // a small heads-up under the bar (Deezer's missing years)
  const say = bang.kind ? BANGS[bang.kind].note : "";
  note.hidden = !say;
  if (say) { note.textContent = say; replay(note, "opening"); }
  if (bang.kind) $("#search-wrap").classList.add("active");
  els.filter.placeholder = filterPlaceholder();
  els.filter.setAttribute("enterkeyhint", bang.kind ? "search" : "enter");
  syncRoll();
  renderBangSuggestions();
}

/** Typing "!mb" or "!slskd" in the search bar: true if a bang was taken. */
export function takeBang() {
  const m = BANG_RE.exec(els.filter.value);
  if (bang.kind || !m) return false;
  const kind = bangKind(m[1]);
  if (!kind) return false;
  if (!BANGS[kind].available()) {
    if (!bang.hinted.has(kind)) toast(BANGS[kind].missing);
    bang.hinted.add(kind);
    return false;
  }
  els.filter.value = els.filter.value.slice(m[0].length).trimStart();
  setBang(kind);
  if (state.filter) { state.filter = ""; renderFolders(); renderTracks(); renderFilterChips(); }
  return true;
}

let liveTimer = null;

/** Under the search bar: the bangs you can use (on focus, or while typing "!..."), and once you've
 *  typed a couple of letters, the best matches in your library (suggest.js). */
export function renderBangSuggestions() {
  const box = $("#bang-suggest");
  const value = els.filter.value;
  const focused = document.activeElement === els.filter;
  const typed = value.startsWith("!") ? value.slice(1).toLowerCase() : null;
  clearTimeout(liveTimer);
  if (focused && !bang.kind && typed === null && enoughText(value) && !isSearch()) {
    liveTimer = setTimeout(() => showLiveSuggestions(value), 110); // once typing pauses
    return;
  }
  cancelLiveSuggestions();
  box.classList.remove("live");
  const items = Object.entries(BANGS).filter(([, b]) => b.available())
    .filter(([, b]) => typed === null || b.names.some((n) => n.startsWith(typed)));
  const library = value === "" ? librarySuggestions() : [];
  const show = focused && !bang.kind && (items.length || library.length) && (value === "" || typed !== null);
  if (!show) {
    if (!box.hidden && !box.classList.contains("closing")) playOut(box, "closing", () => { box.hidden = true; });
    return;
  }
  setKids(box, items.length ? h("p", { class: "bang-suggest-head" }, "Search elsewhere") : null,
    items.map(([kind, b]) => h("button", { class: "bang-suggest-item", type: "button", role: "option",
      onpointerdown: (e) => e.preventDefault(), // keep the keyboard open
      onclick: () => { els.filter.value = els.filter.value.startsWith("!") ? "" : els.filter.value; setBang(kind); els.filter.focus(); } },
    h("span", { class: `bang-chip bang-${kind}` }, icon(b.icon), b.label),
    h("span", { class: "bang-suggest-about" }, b.about),
    h("kbd", {}, `!${b.names[0]}`))),
    library.length ? h("p", { class: "bang-suggest-head" }, "Search your library") : null,
    library.map((s) => h("button", { class: "bang-suggest-item lib-suggest-item", type: "button", role: "option",
      onpointerdown: (e) => e.preventDefault(), // keep the keyboard open
      onclick: () => { els.filter.value = s.insert; els.filter.focus(); renderBangSuggestions(); } },
    h("span", { class: "lib-suggest-icon" }, icon(s.icon)),
    h("span", { class: "lib-suggest-label" }, s.label),
    s.example ? h("span", { class: "lib-suggest-example", dir: "auto" }, s.example) : null)));
  if (box.hidden) { box.classList.remove("closing"); box.hidden = false; replay(box, "opening"); }
}

// ---- Search ideas: real names from the library, rolling through the idle search bar ------------------

export const roll = { ideas: null, list: [], i: 0, timer: null, on: false, done: false };
const shuffle = (a) => { a = [...a]; for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };

export async function loadSearchIdeas() {
  try { roll.ideas = await api("GET", "/api/search/ideas"); } catch { return; }
  const d = roll.ideas;
  const pools = [
    shuffle(d.genre || []).map((v) => `Search genre: ${v.toLowerCase()}`),
    shuffle(d.artist || []).map((v) => `Search ${v}`),
    shuffle(d.mood || []).map((v) => `Search mood: ${v.toLowerCase()}`),
    shuffle(d.album || []).map((v) => `Search album: ${v}`),
  ].filter((p) => p.length);
  const list = [];
  for (let n = 0; pools.some((p) => p.length); n++) {
    const pool = pools[n % pools.length];
    if (pool.length) list.push(pool.shift());
    if (list.length % 5 === 4) list.push("Search anything"); // back home now and then
  }
  roll.list = list;
  roll.i = 0;
  syncRoll();
}

/** "Search your library" suggestions: what you can type, with a real example from your music. */
function librarySuggestions() {
  const d = roll.ideas || {};
  const pick = (a) => (a && a.length ? a[0] : "");
  const tag = pick(d.genre) ? ["genre", pick(d.genre).toLowerCase()] : pick(d.mood) ? ["mood", pick(d.mood).toLowerCase()] : ["year", ""];
  const libs = state.status?.libraries || [];
  return [
    { label: "Search artist", icon: "user", insert: "artist: ", example: pick(d.artist) && `artist: ${pick(d.artist)}` },
    { label: "Search album", icon: "disc", insert: "album: ", example: pick(d.album) && `album: ${pick(d.album)}` },
    { label: "Search tag", icon: "tag", insert: `${tag[0]}: `, example: tag[1] && `${tag[0]}: ${tag[1]}` },
    libs.length ? { label: "Filter by library", icon: "folder", insert: "library: ", example: `library: ${libs[0].name}` } : null,
    { label: "Filter by format or bit depth", icon: "spark", insert: "format: ", example: "format: flac bits>=24" },
    { label: "Find missing metadata", icon: "search", insert: "missing: ", example: "missing:lyrics, replaygain, art" },
  ].filter(Boolean);
}

// Not behind an open window either: the page behind one is blurred, and redrawing that blur for every
// roll kept the GPU busy in Firefox-based browsers (issue #15). It picks up again when the window closes.
const rollIdle = () => roll.list.length && !roll.done && !els.filter.value && document.activeElement !== els.filter && !bang.kind
  && !document.hidden && filterPlaceholder() === "Search anything" && !document.querySelector("dialog[open]");
document.addEventListener("close", () => setTimeout(syncRoll, 0), true); // a window closed (close doesn't bubble: caught on the way down)

function rollShow(text, animate) {
  const box = $("#search-roll");
  const line = h("span", { class: `roll-line${animate ? " in" : ""}` }, h("span", {}, text));
  const old = [...box.children];
  for (const o of old) o.remove();
  box.append(line);
}

/** Start or stop the rolling examples: only while the search bar is empty and not in use. */
export function syncRoll() {
  const box = $("#search-roll");
  if (!box) return;
  if (!rollIdle()) {
    clearTimeout(roll.timer);
    if (roll.on) { roll.on = false; box.hidden = true; box.replaceChildren(); }
    if (!bang.kind) els.filter.placeholder = filterPlaceholder();
    return;
  }
  if (roll.on) return;
  roll.on = true;
  box.style.font = getComputedStyle(els.filter).font; // the same type as the real placeholder
  els.filter.placeholder = "";
  box.hidden = false;
  rollShow("Search anything", false);
  const next = () => {
    if (!rollIdle()) { syncRoll(); return; }
    // Once through the examples, then the bar rests: nothing on the page should move for ever.
    if (roll.i >= Math.min(roll.list.length, 8)) { roll.done = true; syncRoll(); return; }
    rollShow(roll.list[roll.i++], true);
    roll.timer = setTimeout(next, 4000);
  };
  clearTimeout(roll.timer);
  roll.timer = setTimeout(next, 2600);
}

const enoughText = (q) => [...q].filter((c) => /[\p{L}\p{N}]/u.test(c)).length >= 2;

async function skSearch(query, upgrade = bang.upgrade) {
  query = query.trim();
  if (!query) return;
  if (!enoughText(query)) { toast("Type at least two letters or numbers to search Soulseek.", "error"); return; }
  const chip = $("#bang-chip");
  chip.classList.add("busy");
  for (const b of document.querySelectorAll(".sk-search button[type=submit]")) { b.disabled = true; b.textContent = "Asking…"; }
  try {
    const res = await api("POST", "/api/slskd/search", { query, upgrade });
    sk.data = res;
    els.filter.value = "";
    setBang(false);
    els.filter.blur();
    toast(`Asking Soulseek for “${query}”…`, "success");
    openSoulseek(res.job.id);
  } catch (err) {
    toast(err.message, "error");
  } finally {
    chip.classList.remove("busy");
    for (const b of document.querySelectorAll(".sk-search button[type=submit]")) { b.disabled = false; b.textContent = "Search"; }
  }
}

/** The album's search words: its album artist + album tags, else the parent and folder names. */
function albumQuery() {
  const ok = (state.folder?.tracks || []).filter((t) => !t.error);
  const common = (key) => {
    const v = new Set(ok.map((t) => first(t, key).trim()).filter(Boolean));
    return v.size === 1 ? [...v][0] : "";
  };
  const artist = common("albumartist") || common("artist");
  const album = common("album");
  if (album) return [artist, album].filter(Boolean).join(" ");
  return (state.path || "").split("/").filter(Boolean).slice(-2).join(" ");
}

/** Find in slskd: fills the search bar (chip + words) so the search can be edited before it's sent. */
function findInSlskd() {
  els.filter.value = albumQuery();
  setBang(true, state.path);
  els.filter.focus();
  els.filter.select();
}

export function skFindButton(where) {
  return h("button", {
    class: `mb-find sk-find ${where}`, type: "button", onclick: findInSlskd,
    "aria-label": "Find in slskd", title: "Look for a better copy of this album on Soulseek. You can edit the search before it's sent.",
  }, h("span", { class: "mb-find-inner" }, icon("slskd"),
    h("span", { class: "mb-find-long" }, "Find in slskd"), h("span", { class: "mb-find-short" }, "Find")));
}

export async function openSoulseek(focus = null) {
  sk.focus = focus;
  if (focus) sk.open.add(focus); // from its notification: straight to what it's about
  sk.picking = null;
  openDialog($("#soulseek-dialog"));
  if (!sk.data) setKids($("#soulseek-body"), h("p", { class: "loading" }, "Loading…"));
  await refreshSoulseek();
}

async function refreshSoulseek() {
  clearTimeout(sk.timer);
  let d;
  try {
    d = await api("GET", "/api/slskd");
  } catch (err) {
    setKids($("#soulseek-body"), h("div", { class: "error-box" }, err.message));
    return;
  }
  // Only redraw when something changed: a redraw rebuilds the list, which is jumpy while
  // you're reading a source's files or ticking them.
  const same = sk.data && JSON.stringify(d) === JSON.stringify(sk.data);
  sk.data = d;
  if (!$("#soulseek-dialog").open) return;
  if (!same || !$("#soulseek-body .sk-search")) renderSoulseek();
  // A job waiting for you to pick a source doesn't change by itself, so it needs no checking.
  const busy = sk.data.jobs.some((j) => (SK_ACTIVE.includes(j.status) && j.status !== "choosing")
    || (j.status === "arrived" && (!j.inbox || ["waiting", "matching", "downloading"].includes(j.inbox.status))));
  if (busy) sk.timer = setTimeout(refreshSoulseek, 2000);
}

async function skAction(method, url, body, done, el = null) {
  try {
    const res = await working(el, () => api(method, url, body));
    if (!res) return;
    sk.data = res;
    if (done) done(res);
    if ($("#soulseek-dialog").open) renderSoulseek();
    folderCache.clear(); folderCovers.clear();
    refreshActivity();
    refreshInboxBadge();
    clearTimeout(sk.timer);
    sk.timer = setTimeout(refreshSoulseek, 1500);
  } catch (err) {
    toast(err.message, "error");
  }
}

const skFiled = (res) => toast(res.status === "filed" ? `Filed in ${res.moved_to || "your library"}` : res.note,
  res.status === "filed" ? "success" : "error");

async function skImport(j, el) {
  const worse = j.upgrade && skLooks.get(skLookKey(j))?.have?.quality?.verdict === "worse";
  if (j.upgrade && !await ask({
    title: worse ? "Replace it with a lower quality?" : "Replace the album?", danger: worse,
    message: `The copy in ${j.upgrade} is moved out of your library and kept for 30 days in Codetta's config folder (Activity can undo it until then), and this download takes its place.`,
    confirmLabel: "Replace",
  })) return;
  skAction("POST", `/api/slskd/jobs/${j.id}/import`, {}, (res) => { skFiled(res); if (res.moved_to) loadFolder(state.path); }, el);
}

function skReviewTags(j) {
  const g = j.inbox;
  closeDialog($("#soulseek-dialog"));
  openMusicBrainzFor({ body: { paths: g.paths }, label: `“${g.title || j.query}”` }, {
    release: g.release?.id, recordings: g.recordings,
    onWritten: (release) => skAction("POST", `/api/slskd/jobs/${j.id}/import`, { release, tagged: true }, skFiled),
  });
}

function shareWarning() {
  return h("div", { class: "sk-warn", role: "note" },
    h("strong", {}, "Share a folder in slskd"),
    h("span", {}, "Soulseek is give-and-take. Many users won't send files to someone who shares nothing, and some ban them. "
      + "In slskd, add a folder under shares → directories (your music folder, read-only, is the usual choice) and rescan. "
      + "Codetta works without it, but downloads will often stall or be refused."));
}

function skCheckView(c, d) {
  if (!c) return null;
  if (!c.ok) return h("div", { class: "error-box" }, c.error);
  return h("div", { class: "sk-check" },
    h("p", { class: "sk-ok" }, icon("check"), `Connected to slskd ${c.version}`,
      c.logged_in === false ? " · not signed in to Soulseek yet (check slskd's soulseek username and password)" : ""),
    c.shared_folders ? h("p", { class: "hint" }, `Sharing ${plural(c.shared_folders, "folder")} (${c.shared_files.toLocaleString()} files). Thanks for giving back.`)
      : shareWarning(),
    h("p", { class: "hint" }, c.downloads_dir ? `slskd saves downloads to ${c.downloads_dir}. ` : "",
      d?.inbox?.folder === "@inbox"
        ? "Codetta's inbox is your downloads folder, so they arrive there. Make sure it's the same folder (mounted at /inbox)."
        : "Mount slskd's downloads folder into Codetta at /inbox and choose it as the inbox (Inbox button), so downloads arrive there."));
}

/** The slskd connection fields (Settings → Connections and the setup step). */
function slskdFields(d) {
  const st = d?.settings || { review: true, lossless_only: false, min_bitrate: 320 };
  const locked = d?.locked || {};
  const sw = (name, title, sub, checked) => h("label", { class: "switch-row" },
    h("span", { class: "switch-text" }, h("span", { class: "switch-title" }, title), h("span", { class: "switch-sub" }, sub)),
    h("input", { type: "checkbox", role: "switch", name, checked }));
  return h("div", { class: "sk-fields" },
    h("label", { class: "field" }, h("span", { class: "field-label" }, "slskd address"),
      h("input", { name: "sk-url", type: "text", inputmode: "url", placeholder: "http://slskd:5030", value: d?.url || "", maxlength: "500",
        disabled: locked.url, autocomplete: "off", spellcheck: "false", autocapitalize: "off" })),
    h("label", { class: "field" }, h("span", { class: "field-label" }, "API key"),
      h("input", { name: "sk-key", type: "password", disabled: locked.api_key, autocomplete: "off",
        placeholder: d?.has_key ? "Saved (type a new one to change it)" : "One of the api_keys in slskd's settings", maxlength: "500" })),
    locked.url || locked.api_key ? h("p", { class: "conn-lock" }, "Set on the server by CODETTA_SLSKD_URL / CODETTA_SLSKD_API_KEY.") : null,
    h("p", { class: "hint" }, "Add a key in slskd's settings under ", h("code", {}, "web → authentication → api_keys"),
      " (16+ characters), then paste it here. Codetta keeps it on this server and never shows it again."),
    h("p", { class: "field-error sk-field-error", role: "alert", hidden: true }),
    sw("sk-choose", "Pick the source first", "See who's sharing it (free slot, queue, speed) and every file before anything downloads. Off: the best source downloads by itself, which is quicker, but a source can be mislabeled.", st.choose !== false),
    sw("sk-review", "Review each download", "Codetta asks before a download joins your library. Off: downloads that match MusicBrainz exactly are filed by themselves.", st.review),
    sw("sk-lossless", "Lossless only", "Never download lossy files. Off: lossless first, otherwise the best MP3/AAC (at least the bitrate below).", st.lossless_only),
    h("label", { class: "field sk-bitrate" }, h("span", { class: "field-label" }, "Lowest bitrate for lossy files"),
      h("select", { name: "sk-bitrate" }, [128, 192, 256, 320].map((b) => h("option", { value: b, selected: b === st.min_bitrate }, `${b} kbps`)))),
    h("div", { class: "sk-check-slot" }, skCheckView(d?.check, d)));
}

function slskdFieldError(root) {
  const url = $('[name="sk-url"]', root).value.trim();
  const key = $('[name="sk-key"]', root).value.trim();
  if (url) {
    let u = null;
    try { u = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(url) ? url : `http://${url}`); } catch { /* below */ }
    if (!u || !/^https?:$/.test(u.protocol) || !u.hostname || u.username || /\s/.test(url)) {
      return "slskd's address should look like http://slskd:5030 or http://192.168.1.50:5030";
    }
  } else if (!$('[name="sk-url"]', root).disabled) return "Add slskd's address, like http://slskd:5030";
  if (key && (key.length < 8 || /\s/.test(key))) return "That doesn't look like an slskd API key (at least 8 characters, no spaces).";
  return "";
}

function readSlskdFields(root) {
  const problem = slskdFieldError(root);
  const out = $(".sk-field-error", root);
  if (out) { out.textContent = problem; out.hidden = !problem; }
  if (problem) throw new Error(problem);
  const key = $('[name="sk-key"]', root).value.trim();
  return {
    url: $('[name="sk-url"]', root).value.trim(), api_key: key || null,
    review: $('[name="sk-review"]', root).checked, lossless_only: $('[name="sk-lossless"]', root).checked,
    choose: $('[name="sk-choose"]', root).checked,
    min_bitrate: Number($('[name="sk-bitrate"]', root).value), search_seconds: sk.data?.settings?.search_seconds || 20,
  };
}

/** Save (and test) the connection; shows the result in place. */
async function saveSlskd(root) {
  sk.data = await api("PUT", "/api/slskd/settings", readSlskdFields(root));
  $('[name="sk-key"]', root).value = "";
  if (sk.data.has_key) $('[name="sk-key"]', root).placeholder = "Saved (type a new one to change it)";
  setKids($(".sk-check-slot", root), skCheckView(sk.data.check, sk.data));
  renderFolderHead();
  return sk.data;
}

export function renderSlskdSettings() {
  const box = $("#slskd-box");
  if (!connectionOn("slskd")) { box.replaceChildren(); return; }
  const form = h("form", { class: "sk-settings" },
    h("h3", { class: "field-label sk-head" }, icon("slskd"), "Soulseek (slskd)"),
    slskdFields(sk.data),
    h("div", { class: "inbox-settings-actions" },
      h("button", { class: "btn primary", type: "submit" }, "Save and test")));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const go = $("[type=submit]", form);
    go.disabled = true;
    try {
      const d = await saveSlskd(form);
      toast(d.check?.ok ? "slskd connected" : "Saved, but slskd didn't answer", d.check?.ok ? "success" : "error");
    } catch (err) { toast(err.message, "error"); } finally { go.disabled = false; }
  });
  box.replaceChildren(form);
}

export async function renderSlskdStep(form, step) {
  const d = await loadSlskd();
  let warned = false;
  setKids(form, setupLogo(), stepCount(),
    h("h1", {}, "Do you use Soulseek?"),
    h("p", { class: "auth-sub" }, "If you run slskd, Codetta can find music on Soulseek for you: type !slskd in the search bar, or tap Find in slskd on an album. "
      + "The best copy is downloaded into your inbox, and you decide whether it joins your library."),
    h("div", { class: "sk-warn soft" }, h("strong", {}, "You'll need a shared folder"),
      h("span", {}, "Soulseek users often refuse people who share nothing. In slskd, share a folder (your music, read-only) before you start.")),
    slskdFields(d),
    h("button", { class: "btn primary auth-submit", type: "submit" }, "Connect slskd"),
    h("button", { class: "link-btn setup-skip", type: "button", onclick: () => finishStep(step) }, "I don't use slskd"),
    h("p", { class: "auth-foot" }, "You can connect it later in Settings → Connections."));
  form.onsubmit = async (e) => {
    e.preventDefault();
    const go = $("[type=submit]", form);
    if (warned) { finishStep(step); return; }
    go.disabled = true;
    try {
      state.connections = await api("PUT", "/api/connections", { enabled: { slskd: true } });
      applyConnections();
      const res = await saveSlskd(form);
      if (!res.check?.ok) { go.disabled = false; return; }
      if (!res.check.shared_folders) {
        warned = true;
        go.textContent = "Continue anyway";
        go.disabled = false;
        return;
      }
      toast("slskd connected", "success");
      finishStep(step);
    } catch (err) {
      toast(err.message, "error");
      go.disabled = false;
    }
  };
}

const skSpeed = (bps) => (bps >= 1e6 ? `${(bps / 1e6).toFixed(1)} MB/s` : bps >= 1e3 ? `${Math.round(bps / 1e3)} KB/s` : null);

function skCandidates(j) {
  const choosing = j.status === "choosing";
  const limit = sk.shown[j.id] || (choosing ? 8 : 25);
  const more = j.candidates.length - limit;
  const list = h("ol", { class: `sk-cands${choosing ? " choosing" : ""}` }, j.candidates.slice(0, limit).map((c) => {
    const here = c.index === j.current?.index;
    return h("li", { class: here ? "current" : "" },
      h("span", { class: "sk-cand-text" },
        h("strong", { dir: "auto" }, c.name),
        h("span", {}, [c.quality, plural(c.tracks, "song"), skSize(c.size), c.username,
          c.free_slot ? "free slot" : `${c.queue} queued`, choosing ? skSpeed(c.speed) : null].filter(Boolean).join("\u00a0· ")),
        choosing && c.files?.length ? skFiles(j, c) : null),
      here ? h("span", { class: "inbox-note" }, "This one")
        : h("button", { class: "btn small", type: "button", "data-act": `sk-pick:${j.id}`, onclick: (e) => {
          const files = choosing ? skPicked(j, c) : null;
          skAction("POST", `/api/slskd/jobs/${j.id}/pick`, { index: c.index, ...(files ? { files } : {}) },
            () => { sk.picking = null; delete sk.sel[`${j.id}:${c.index}`]; toast(`Downloading ${c.name}…`); }, e.currentTarget);
        } }, c.tried ? "Try again" : skDownloadLabel(j, c)));
  }));
  if (more <= 0) return list;
  return h("div", {}, list, h("button", { class: "btn small sk-more", type: "button",
    onclick: () => { sk.shown[j.id] = limit + 10; renderSoulseek(); } }, more > 10 ? `Load more sources (${more} more)` : `Show the last ${plural(more, "source")}`));
}

// ---- Choosing files: a source's whole folder, and which of its tracks come ------------------------------
// A search only lists the files that matched its words; "View all files" asks the sharer for the rest.
// The ticks live in sk.sel so they survive the window redrawing itself.

function skSel(j, c) {
  const key = `${j.id}:${c.index}`;
  if (!sk.sel[key]) sk.sel[key] = { all: null, picked: new Set(c.files), loading: false, error: "" };
  return sk.sel[key];
}

/** The file names to download, or null for "just what the search found" (the usual case). */
function skPicked(j, c) {
  const sel = sk.sel[`${j.id}:${c.index}`];
  if (!sel) return null;
  const found = new Set(c.files);
  const same = sel.picked.size === found.size && [...found].every((n) => sel.picked.has(n));
  return same ? null : [...sel.picked];
}

function skDownloadLabel(j, c) {
  const sel = sk.sel[`${j.id}:${c.index}`];
  const total = sel?.all ? sel.all.length : c.files?.length || 0;
  if (!sel || (!sel.all && sel.picked.size === total)) return "Download";
  return sel.picked.size === total ? `Download all ${total}` : `Download ${sel.picked.size} of ${total}`;
}

async function skLoadFolder(j, c) {
  const sel = skSel(j, c);
  sel.loading = true; sel.error = "";
  renderSoulseek();
  try {
    const d = await api("GET", `/api/slskd/jobs/${j.id}/candidates/${c.index}/folder`);
    sel.all = d.files;
  } catch (err) { sel.error = err.message; }
  sel.loading = false;
  if ($("#soulseek-dialog").open) renderSoulseek();
}

function skFiles(j, c) {
  const sel = skSel(j, c);
  const list = sel.all || c.files.map((name) => ({ name, found: true }));
  const tick = (name, on) => { if (on) sel.picked.add(name); else sel.picked.delete(name); renderSoulseek(); };
  const setAll = (names) => { sel.picked = new Set(names); renderSoulseek(); };
  return h("details", { class: "sk-files", "data-key": `${j.id}:${c.index}` },
    h("summary", {}, sel.all ? `Files (${sel.picked.size} of ${sel.all.length} ticked)`
      : sel.picked.size === c.files.length ? `Files (${c.files.length})` : `Files (${sel.picked.size} of ${c.files.length} ticked)`),
    h("ul", { class: "sk-file-picks" }, list.map((f) => h("li", {}, h("label", { class: f.found ? "" : "extra" },
      h("input", { type: "checkbox", checked: sel.picked.has(f.name), onchange: (e) => tick(f.name, e.target.checked) }),
      h("span", { dir: "auto" }, f.name),
      f.size ? h("span", { class: "sk-file-size" }, skSize(f.size)) : null)))),
    h("div", { class: "sk-file-tools" },
      sel.all ? null : h("button", { class: "link-btn", type: "button", disabled: sel.loading, onclick: () => skLoadFolder(j, c) },
        sel.loading ? "Asking for the folder…" : "View all files in the folder"),
      sel.all && sel.picked.size < sel.all.length ? h("button", { class: "link-btn", type: "button", onclick: () => setAll(sel.all.map((f) => f.name)) }, "Tick all") : null,
      sel.picked.size ? h("button", { class: "link-btn", type: "button", onclick: () => setAll([]) }, "Untick all") : null,
      sel.error ? h("span", { class: "field-error" }, sel.error) : null));
}

const skLooks = new Map(); // request + source -> what came, read once (or the error)
const skLookKey = (j) => `${j.id}:${j.current?.index}:${j.inbox.paths.length}`;

async function skLoadLook(j) {
  const key = skLookKey(j);
  if (skLooks.has(key)) return;
  skLooks.set(key, null);
  try { skLooks.set(key, await api("GET", `/api/slskd/jobs/${j.id}/look`)); } catch (err) { skLooks.set(key, { error: err.message }); }
  if (skLooks.size > 30) skLooks.delete(skLooks.keys().next().value);
  if ($("#soulseek-dialog").open) renderSoulseek(); // the window may have been redrawn meanwhile
}

/** What came: every song that came with its length, quality and size, and how it compares with the album
 *  it would replace (#64). Read from the files when its row is opened. */
function skLook(j) {
  const box = h("div", { class: "sk-look" });
  const draw = () => {
    const d = skLooks.get(skLookKey(j));
    if (!d) { setKids(box, h("p", { class: "loading" }, "Reading the files…")); return; }
    if (d.error) { setKids(box, h("p", { class: "field-error" }, d.error)); return; }
    const all = sk.allSongs.has(j.id) || d.songs.length <= LOOK_SHOWN + 1;
    const { have } = d, bad = d.songs.filter((s) => s.broken).length;
    setKids(box,
      bad ? h("p", { class: "sk-look-bad" }, bad === 1 ? "1 file can't be read. It may be damaged." : `${bad} files can't be read. They may be damaged.`) : null,
      have?.quality ? h("p", {}, { better: "Better quality", worse: "Lower quality", same: "Same quality", other: "Another format" }[have.quality.verdict],
        h("span", { translate: "no" }, ` · ${have.quality.old} → ${have.quality.new}`)) : null,
      have?.missing.length ? h("p", { class: "sk-look-bad" }, "Not in this download:", " ",
        h("span", { dir: "auto", translate: "no" }, have.missing.slice(0, 8).join(", ") + (have.missing.length > 8 ? "…" : ""))) : null,
      h("ol", { class: "sk-look-songs" }, (all ? d.songs : d.songs.slice(0, LOOK_SHOWN)).map((s) => h("li", { class: s.broken ? "broken" : "" },
        h("span", { class: "sk-look-name", dir: "auto", translate: "no" }, s.title || s.name),
        h("span", { class: "sk-look-facts" }, s.broken ? "Can't be read" : [s.length ? fmtDuration(s.length) : "", s.quality, s.size ? skSize(s.size) : ""].filter(Boolean).join("\u00a0· "))))),
      d.songs.length > LOOK_SHOWN + 1 ? h("button", { class: "link-btn", type: "button", onclick: () => { sk.allSongs[all ? "delete" : "add"](j.id); draw(); } },
        all ? tr("Show less") : tr("Show all {n}", { n: d.songs.length.toLocaleString() })) : null);
  };
  draw();
  skLoadLook(j);
  return box;
}

const LOOK_SHOWN = 5;

/** The one thing to know about a request: [tone, words]. The rest is a tap away. */
function skSays(j, reviewable) {
  if (reviewable) {
    const d = skLooks.get(skLookKey(j)), bad = (d?.songs || []).filter((x) => x.broken).length, q = d?.have?.quality;
    if (bad) return ["bad", bad === 1 ? "1 file can't be read" : tr("{n} files can't be read", { n: bad })];
    if (q?.verdict === "worse") return ["warn", "Your copy is better"];
    if (q?.verdict === "better") return ["good", tr("Better than yours: {old} → {new}", q)];
    if (j.inbox.status === "nomatch") return ["warn", "Not found online"];
    return ["good", j.upgrade ? "Ready to replace yours" : "Ready to import"];
  }
  return {
    searching: ["", "Searching…"], choosing: ["warn", j.candidates.length === 1 ? "1 copy found: pick it" : tr("{n} copies found: pick one", { n: j.candidates.length })],
    downloading: ["", j.note || "Waiting for the sender"], fetched: ["", "Downloaded, on its way to the Inbox"], arrived: ["", "Looking it up…"], imported: ["good", "In your library"],
    nothing: ["bad", "Nothing found"], failed: ["bad", j.note || "Couldn't get it"], cancelled: ["", "Cancelled"],
  }[j.status] || ["", j.note || SK_LABELS[j.status] || j.status];
}

/** One request, one short row, like the Inbox: what it is, what to know, what to do. */
function skItem(j) {
  const c = j.current;
  const g = j.inbox;
  const url = (p) => `/api/slskd/jobs/${j.id}/${p}`;
  const btn = (label, onclick, primary = false, act = null) => h("button", { class: `btn small${primary ? " primary" : ""}`, type: "button", onclick,
    "data-act": act ? `sk-${act}:${j.id}` : null }, label);
  const reviewable = j.status === "arrived" && g && ["ready", "review", "nomatch", "local", "error"].includes(g.status);
  if (reviewable && j.upgrade) skLoadLook(j); // is yours better? That decides everything, so the row says it
  if (j.status === "choosing" && !sk.asked.has(j.id)) { sk.asked.add(j.id); sk.open.add(j.id); } // it's waiting for you: opened once
  const others = j.candidates.length > 1 && ["downloading", "arrived", "failed"].includes(j.status);
  const [tone, says] = skSays(j, reviewable);
  const isOpen = sk.open.has(j.id);
  const show = (on = !sk.open.has(j.id)) => { sk.open[on ? "add" : "delete"](j.id); if (!on && sk.picking === j.id) sk.picking = null; renderSoulseek(); };
  const next = (el) => skAction("POST", url("next"), { block: true }, () => toast("Blocklisted. Trying the next one…"), el);
  const pickOther = () => { sk.picking = sk.picking === j.id ? null : j.id; sk.open.add(j.id); renderSoulseek(); };
  const main = reviewable ? btn(j.upgrade ? "Replace…" : "Import", (e) => skImport(j, e.currentTarget), true, "import")
    : j.status === "choosing" ? (isOpen ? null : btn("Pick", () => show(true), true))
      : SK_ACTIVE.includes(j.status) ? null
        : ["nothing", "failed", "cancelled"].includes(j.status) ? btn("Search again", () => skSearch(j.query, j.upgrade), true)
          : j.status === "imported" && g?.dest ? btn("Open", () => { closeDialog($("#soulseek-dialog")); navigate(g.dest); }) : null;
  const more = (el) => [
    reviewable ? { icon: "next", label: "Try the next copy", title: "Turn this one down for good, and get the next best", run: () => next(el) } : null,
    others ? { icon: "rows", label: tr("Pick another copy ({n})", { n: j.candidates.length - 1 }), run: pickOther } : null,
    reviewable ? { icon: "tag", label: "Check tags", title: "Review the match and its tags first", run: () => skReviewTags(j) } : null,
    SK_ACTIVE.includes(j.status) ? { icon: "close", label: "Cancel", run: () => skAction("POST", url("cancel"), null, null, el) } : null,
    ["imported", "nothing", "failed", "cancelled", "arrived"].includes(j.status)
      ? { icon: "trash", label: "Remove", title: "Take it off this list", run: () => skAction("DELETE", `/api/slskd/jobs/${j.id}`, null, null, el) } : null,
  ].filter(Boolean);
  const row = (label, ...what) => h("div", { class: "ibx-fact" }, h("dt", {}, label), h("dd", {}, ...what));
  const name = reviewable && g.title ? g.title : c?.name || j.query, id = `skx-${j.id}`;
  const thumb = reviewable && g.release?.id && sk.data.enabled && connectionOn("musicbrainz") ? mbThumb(g.release.id)
    : h("span", { class: "mb-thumb mb-noart sk-thumb", "aria-hidden": "true" }, icon("slskd"));
  const artist = (reviewable || j.status === "imported") && g?.artist;
  const loading = j.status === "downloading" && j.progress > 0;
  return h("div", { class: `inbox-item ibx sk-item ${j.status}`, "data-job": j.id },
    h("div", { class: "ibx-cover", onclick: () => show() }, thumb),
    h("div", { class: "inbox-main" },
      h("button", { class: "ibx-open inbox-toggle", type: "button", "aria-expanded": String(isOpen), "aria-controls": id, "data-act": `sk-open:${j.id}`, onclick: () => show() },
        h("span", { class: "inbox-title", dir: "auto" }, name),
        c || artist ? h("span", { class: "ibx-sub" }, artist ? h("span", { dir: "auto", translate: "no" }, g.artist) : null,
          c ? h("span", { class: "ibx-n" }, artist ? "·\u00a0" : null, plural(reviewable ? g.paths.length : c.tracks, "song")) : null) : null,
        loading ? null : h("span", { class: `ibx-says ${tone}` }, h("span", {}, says), icon("chevron"))),
      loading ? progressBar(j.progress, etaText(j.eta)) : null),
    h("div", { class: "inbox-actions" }, main, more(null).length ? h("button", { class: "icon-btn inbox-more", type: "button", "aria-label": tr("More for {name}", { name }), "data-act": `sk-more:${j.id}`,
      onclick: (e) => openToolsMenu(e.currentTarget, more(e.currentTarget)) }, icon("more")) : null),
    isOpen ? h("div", { class: "ibx-more", id },
      h("dl", {},
        c ? row("Copy", [c.quality, skSize(c.size)].filter(Boolean).join("\u00a0· ")) : null,
        c ? row("From", h("span", { dir: "auto", translate: "no" }, c.username)) : null,
        reviewable && g.release ? row("Match", g.score != null ? h("strong", {}, `${g.score}%`) : null, g.score != null ? "\u00a0· " : null, mbMeta(g.release)) : null,
        j.upgrade ? row("Replaces", h("span", { dir: "auto", translate: "no" }, j.upgrade)) : null,
        j.note && j.note !== says && j.note !== "Downloaded: have a look" ? row("Note", j.note) : null,
        c && j.query !== name ? row("Search", h("span", { dir: "auto", translate: "no" }, j.query)) : null),
      sk.picking === j.id || j.status === "choosing" ? skCandidates(j) : null,
      reviewable ? skLook(j) : null) : null);
}

function renderSoulseek() {
  const d = sk.data;
  const body = $("#soulseek-body");
  if (!d.enabled || !d.configured) {
    setKids(body,
      h("p", { class: "mb-lead" }, "Connect your slskd to find music on Soulseek. It's in Settings → Connections → Soulseek (slskd)."),
      h("button", { class: "btn primary", type: "button", onclick: () => {
        closeDialog($("#soulseek-dialog")); openSettings("connections", "slskd-box");
      } }, "Open Connections"));
    $("#soulseek-foot").hidden = true;
    return;
  }
  // The window redraws every couple of seconds while something is busy. The search box is made
  // once and kept, so what you're typing (and the cursor) survives; open file lists stay open.
  if (!sk.form) {
    sk.form = h("form", { class: "sk-search" },
      h("span", { class: "bang-chip" }, icon("slskd"), "slskd"),
      h("input", { type: "search", name: "q", placeholder: "Artist and album", title: "* stands for anything", "aria-label": "Search Soulseek", maxlength: "300",
        autocomplete: "off", spellcheck: "false", enterkeyhint: "search" }),
      h("button", { class: "btn primary", type: "submit" }, "Search"));
    sk.form.addEventListener("submit", (e) => { e.preventDefault(); skSearch(sk.form.q.value, ""); });
  }
  const form = sk.form;
  const focused = document.activeElement === form.q;
  const open = new Set([...body.querySelectorAll("details[data-key][open]")].map((el) => el.dataset.key));
  const scroll = body.scrollTop;
  setKids(body,
    !d.inbox.folder ? h("p", { class: "org-warn" }, "Set up the inbox first: Soulseek downloads arrive there (Inbox button in the top bar).") : null,
    d.check?.ok && !d.check.shared_folders ? shareWarning() : null,
    form,
    d.jobs.length ? h("div", { class: "inbox-list sk-list" }, d.jobs.map(skItem))
      : h("p", { class: "hint" }, "Type !slskd in the search bar (or use Find in slskd on an album). Codetta picks the best copy, downloads it into your inbox, and asks you before it joins your library."));
  $("#soulseek-foot").hidden = !d.blocked;
  setKids($("#soulseek-foot"),
    d.blocked ? h("button", { class: "link-btn", type: "button", onclick: async () => {
      if (await ask({ title: "Clear the blocklist?", message: `${plural(d.blocked, "folder")} you turned down can be offered again.`, confirmLabel: "Clear" })) {
        skAction("DELETE", "/api/slskd/blocklist");
      }
    } }, `Clear blocklist (${d.blocked})`) : null);
  for (const el of body.querySelectorAll("details[data-key]")) if (open.has(el.dataset.key)) el.open = true;
  restoreWorking(body);
  body.scrollTop = scroll;
  if (focused) form.q.focus({ preventScroll: true });
  if (sk.focus) {
    const el = body.querySelector(`[data-job="${CSS.escape(sk.focus)}"]`);
    if (el) { el.classList.add("focus"); el.scrollIntoView({ block: "nearest" }); }
    sk.focus = null;
  }
}
