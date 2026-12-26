// Make a mix: up to three mixes of your own, from your library (server: core/mixes.py, Recipe). Pick
// years, genres, artists and a tempo, how much to lean on your favourites, how long it is and how
// often new songs come in; the mix itself redraws beside the choices as they change. Saved mixes sit
// first among the mixes in Home and in music apps. Part of Codetta's page; app.js is the entry point.

import { $, ask, closeDialog, h, icon, openDialog, setKids } from "./dom.js";
import { api } from "./api.js";
import { first, fmtDuration, plural, state, toast } from "./state.js";
import { YOURS, folderCache, loadFolder, navigate } from "./browse.js";
import { t as tr } from "./i18n.js";

const SONGS = [[25, "25"], [50, "50"], [100, "100"], [200, "200"], [500, "All"]];
const HOURS = [[60, "1 hour"], [120, "2 hours"], [180, "3 hours"], [300, "5 hours"]];
const FAVOUR = {
  standard: ["Standard", "Mostly what you love and play most, with songs you haven't played mixed in."],
  only: ["Only favourites", "Just the songs you've hearted. Easy to start with."],
  none: ["No favourites", "Leaves out the songs you've hearted and leans towards what you rarely play: for finding something new."],
};
const FRESH = [["day", "Every day"], ["week", "Every Monday"], ["month", "Every month"]];
const SHOW_GENRES = 14;

const mm = { slot: 1, rec: null, opts: null, token: 0, timer: 0, saved: false, el: {} };

const blank = (slot) => ({ slot, name: "", decades: [], years: null, genres: [], artists: [], artist_names: [],
  libraries: [], exclude_libraries: [], bpm: null, favour: "standard", fresh: "week", length: { songs: 50 } });

const hours = (secs) => {
  const m = Math.round(secs / 60);
  return m >= 60 ? tr("{h} h {m} min", { h: Math.floor(m / 60), m: m % 60 }) : tr("{m} min", { m });
};

/** Open the editor for a slot's mix (``recipe``: the saved one), or the first free slot. */
export async function openMixMaker(recipe = null) {
  let slot = recipe?.slot;
  if (!slot) {
    try {
      const { recipes, slots } = await api("GET", "/api/mixes/custom");
      const used = new Set(recipes.map((r) => r.slot));
      slot = Array.from({ length: slots }, (_, i) => i + 1).find((n) => !used.has(n));
    } catch (err) { toast(err.message, "error"); return; }
    if (!slot) { toast("You have three mixes of your own already. Edit or delete one to make another.", "error"); return; }
  }
  mm.slot = slot;
  mm.saved = !!recipe;
  mm.rec = { ...blank(slot), ...(recipe ? structuredClone(recipe) : {}) };
  $("#mm-title").textContent = recipe ? tr("Edit “{x}”", { x: recipe.name || tr("Custom Mix {n}", { n: slot }) }) : tr("Make a mix");
  setKids($("#mm-body"), h("p", { class: "hint" }, "Reading your library…"));
  setKids($("#mm-foot"));
  openDialog($("#mm-dialog"));
  try { mm.opts = await api("GET", "/api/mixes/options"); } catch (err) { setKids($("#mm-body"), h("p", { class: "error-box" }, err.message)); return; }
  draw();
}

// ---- Drawing ----------------------------------------------------------------------------------------

function chip(label, count, on, onClick, { remove = false, translate = null } = {}) {
  return h("button", { type: "button", class: `mm-chip${remove ? " mm-x" : ""}`, "aria-pressed": String(!!on), translate, onclick: onClick },
    h("span", { class: "mm-chip-label", dir: "auto" }, label),
    count != null ? h("span", { class: "mm-n" }, count.toLocaleString()) : null,
    remove ? icon("close") : null);
}

function seg(name, options, value, onPick) {
  const box = h("div", { class: "mm-seg", role: "radiogroup", "aria-label": name });
  const paint = (v) => setKids(box, options.map(([id, label]) => h("button", {
    type: "button", role: "radio", "aria-checked": String(id === v), onclick: () => { paint(id); onPick(id); } }, label)));
  paint(value);
  return box;
}

const group = (title, ...kids) => h("fieldset", { class: "mm-group" }, h("legend", {}, title), ...kids);
const toggleItem = (list, v) => { const i = list.indexOf(v); if (i >= 0) list.splice(i, 1); else list.push(v); };

function draw() {
  const r = mm.rec, o = mm.opts, el = mm.el;
  el.name = h("input", { type: "text", maxlength: 60, value: r.name, placeholder: tr("Custom Mix {n}", { n: mm.slot }), autocomplete: "off",
    "aria-label": "Name", oninput: () => { r.name = el.name.value; refresh(); } });

  // Libraries: include or exclude specific mounted libraries (shown when multiple libraries exist).
  let libGroup = null;
  if (o.libraries?.length) {
    let libMode = r.libraries.length ? "include" : r.exclude_libraries.length ? "exclude" : "all";
    el.libs = h("div", { class: "mm-chips" });
    const libNote = h("p", { class: "hint" });
    const paintLibs = () => {
      el.libs.hidden = libMode === "all";
      libNote.textContent = libMode === "include"
        ? tr("Include only songs from the selected libraries.")
        : libMode === "exclude"
          ? tr("Leave out songs from the selected libraries.")
          : tr("Uses songs from every mounted library.");
      if (libMode === "all") { setKids(el.libs); return; }
      const list = libMode === "include" ? r.libraries : r.exclude_libraries;
      setKids(el.libs, o.libraries.map((lib) => {
        const c = chip(lib.name, lib.count, list.includes(lib.name), () => {
          toggleItem(list, lib.name);
          paintLibs();
          refresh();
        }, { translate: "no" });
        if (!lib.writable) c.title = tr("Read-only library");
        return c;
      }));
    };
    const libSeg = seg("Libraries", [["all", "All"], ["include", "Only these"], ["exclude", "Exclude"]], libMode, (mode) => {
      libMode = mode;
      if (mode === "all") { r.libraries = []; r.exclude_libraries = []; }
      else if (mode === "include") { r.exclude_libraries = []; }
      else { r.libraries = []; }
      paintLibs();
      refresh();
    });
    paintLibs();
    libGroup = group("Libraries", libSeg, el.libs, libNote);
  }

  // Era: decades, or exact years.
  el.decades = h("div", { class: "mm-chips" });
  const paintDecades = () => setKids(el.decades, o.decades.map(([d, n]) => {
    const c = chip(`${d}s`, n, !r.years && r.decades.includes(d), () => { toggleItem(r.decades, d); paintDecades(); refresh(); }, { translate: "no" });
    c.disabled = !!r.years;
    return c;
  }));
  paintDecades();
  const yearInput = (i, label) => {
    const input = h("input", { type: "text", inputmode: "numeric", maxlength: 4, value: r.years?.[i] || "", placeholder: i ? "2005" : "1995", "aria-label": label });
    input.addEventListener("change", () => {
      const from = +el.from.value || 0, to = +el.to.value || 0;
      r.years = from || to ? [from, to] : null;
      paintDecades(); refresh();
    });
    return input;
  };
  el.from = yearInput(0, "From");
  el.to = yearInput(1, "To");
  const years = h("details", { class: "mm-more", open: !!r.years },
    h("summary", {}, "Exact years instead"),
    h("div", { class: "mm-pair" }, h("label", {}, h("span", {}, "From"), el.from), h("label", {}, h("span", {}, "To"), el.to)),
    h("p", { class: "hint" }, "Leave one empty for “from” or “until”. While years are set, the decades above wait."));

  // Genres: the library's biggest, or a search; the chosen ones always show.
  el.genreQ = h("input", { type: "text", enterkeyhint: "search", class: "mm-search", placeholder: tr("Find a genre"), autocomplete: "off", "aria-label": "Find a genre" });
  el.genres = h("div", { class: "mm-chips" });
  const paintGenres = () => {
    const q = el.genreQ.value.trim().toLowerCase();
    const list = q ? o.genres.filter((g) => g.name.toLowerCase().includes(q)).slice(0, 30) : o.genres.slice(0, SHOW_GENRES);
    const shown = new Set(list.map((g) => g.name));
    const picked = r.genres.filter((g) => !shown.has(g)).map((g) => o.genres.find((x) => x.name === g) || { name: g, count: null });
    setKids(el.genres, [...picked, ...list].map((g) => chip(g.name, g.count, r.genres.includes(g.name), () => { toggleItem(r.genres, g.name); paintGenres(); refresh(); }, { translate: "no" })));
    if (q && !list.length) el.genres.append(h("p", { class: "hint" }, "No genre by that name in your library."));
  };
  el.genreQ.addEventListener("input", paintGenres);
  paintGenres();

  // Artists: search, then they're chips you can take away.
  el.artistQ = h("input", { type: "text", enterkeyhint: "search", class: "mm-search", placeholder: tr("Find an artist"), autocomplete: "off", "aria-label": "Find an artist" });
  el.hits = h("div", { class: "mm-chips" });
  el.artists = h("div", { class: "mm-chips" });
  const paintArtists = () => setKids(el.artists, r.artists.map((id, i) => chip(r.artist_names[i] || id, null, true, () => {
    r.artists.splice(i, 1); r.artist_names.splice(i, 1); paintArtists(); refresh();
  }, { remove: true, translate: "no" })));
  let artistTimer = 0, artistToken = 0;
  el.artistQ.addEventListener("input", () => {
    clearTimeout(artistTimer);
    const q = el.artistQ.value.trim();
    if (!q) { setKids(el.hits); return; }
    artistTimer = setTimeout(async () => {
      const mine = ++artistToken;
      let found = [];
      try { found = (await api("GET", `/api/mixes/options?q=${encodeURIComponent(q)}`)).artists; } catch { /* nothing to show */ }
      if (mine !== artistToken) return;
      setKids(el.hits, found.filter((a) => !r.artists.includes(a.id)).map((a) => chip(a.name, a.count, false, () => {
        r.artists.push(a.id); r.artist_names.push(a.name); el.artistQ.value = ""; setKids(el.hits); paintArtists(); refresh();
      }, { translate: "no" })));
      if (!found.length) el.hits.append(h("p", { class: "hint" }, "No artist by that name in your library."));
    }, 200);
  });
  paintArtists();

  // Tempo, only as good as the BPM tags.
  el.bpmOn = h("input", { type: "checkbox", role: "switch", checked: !!r.bpm });
  el.bpmMin = h("input", { type: "text", inputmode: "numeric", maxlength: 3, value: r.bpm?.[0] ?? 80, "aria-label": "Slowest" });
  el.bpmMax = h("input", { type: "text", inputmode: "numeric", maxlength: 3, value: r.bpm?.[1] ?? 110, "aria-label": "Fastest" });
  const bpmBox = h("div", { class: "mm-pair", hidden: !r.bpm },
    h("label", {}, h("span", {}, "Slowest"), el.bpmMin), h("label", {}, h("span", {}, "Fastest"), el.bpmMax));
  const setBpm = () => { r.bpm = el.bpmOn.checked ? [+el.bpmMin.value || 0, +el.bpmMax.value || 999] : null; bpmBox.hidden = !r.bpm; refresh(); };
  el.bpmOn.addEventListener("change", setBpm);
  el.bpmMin.addEventListener("change", setBpm);
  el.bpmMax.addEventListener("change", setBpm);

  // How it's picked, how long, how often.
  const favourNote = h("p", { class: "hint" }, FAVOUR[r.favour][1]);
  const songs = seg("Songs", SONGS.map(([n, l]) => [n, l]), r.length.minutes ? 0 : (r.length.songs >= 500 ? 500 : r.length.songs), (n) => { r.length = { songs: n }; refresh(); });
  const time = seg("Running time", HOURS, r.length.minutes || 0, (m) => { r.length = { minutes: m }; refresh(); });
  const lengthNote = h("p", { class: "hint" });
  const paintKind = (kind) => {
    songs.hidden = kind !== "songs"; time.hidden = kind !== "time";
    lengthNote.textContent = tr(kind === "songs" ? "“All” stops at 500 songs, so music apps and phones stay quick." : "It stops at the song that comes closest, so it can run a few minutes over or under.");
  };
  const kind = seg("Length", [["songs", "Songs"], ["time", "Running time"]], r.length.minutes ? "time" : "songs", (k) => {
    r.length = k === "time" ? { minutes: 120 } : { songs: 50 };
    draw();
  });
  paintKind(r.length.minutes ? "time" : "songs");

  const choices = h("div", { class: "mm-choices" },
    h("label", { class: "field" }, h("span", { class: "field-label" }, "Name"), el.name,
      h("span", { class: "hint" }, "Music apps show it by this name.")),
    libGroup,
    group("Era", el.decades, years),
    group("Genres", el.genreQ, el.genres),
    group("Artists", el.artistQ, el.hits, el.artists),
    group("Tempo",
      h("label", { class: "switch-row" }, h("span", { class: "switch-text" }, h("span", { class: "switch-title" }, "Only songs with a BPM between"),
        h("span", { class: "switch-sub" }, tr("{n} of your {t} songs have a BPM tag. Songs without one are left out while this is on.", { n: o.bpm.toLocaleString(), t: o.total.toLocaleString() }))), el.bpmOn),
      bpmBox),
    group("Favourites", seg("Favourites", Object.entries(FAVOUR).map(([id, [label]]) => [id, label]), r.favour, (f) => {
      r.favour = f; favourNote.textContent = tr(FAVOUR[f][1]); refresh();
    }), favourNote),
    group("Length", kind, songs, time, lengthNote),
    group("New songs", seg("New songs", FRESH, r.fresh, (f) => { r.fresh = f; refresh(); }),
      h("p", { class: "hint" }, "Between updates the mix stays the same, so it's still there when you come back to it.")));

  el.count = h("p", { class: "mm-count", "aria-live": "polite" });
  el.list = h("ol", { class: "mm-tracks" });
  el.more = h("p", { class: "hint mm-more-songs" });
  const result = h("section", { class: "mm-result", "aria-label": "The mix" }, h("h3", {}, "The mix"), el.count, el.list, el.more);
  setKids($("#mm-body"), h("div", { class: "mm-layout" }, choices, result));

  el.summary = h("span", { class: "mm-summary" });
  el.save = h("button", { class: "btn primary", type: "button", onclick: save }, mm.saved ? "Save" : "Make this mix");
  setKids($("#mm-foot"),
    mm.saved ? h("button", { class: "btn danger", type: "button", onclick: remove }, "Delete") : null,
    el.summary, h("span", { class: "spacer" }),
    h("button", { class: "btn mm-cancel", type: "button", "data-close": true }, "Cancel"), el.save);
  refresh(true);
}

// ---- The mix, as it stands --------------------------------------------------------------------------

function refresh(now = false) {
  clearTimeout(mm.timer);
  mm.timer = setTimeout(preview, now ? 0 : 250);
}

async function preview() {
  const mine = ++mm.token, el = mm.el;
  el.count.classList.add("busy");
  let d;
  try { d = await api("POST", "/api/mixes/preview", { ...mm.rec, slot: mm.slot }); }
  catch (err) { if (mine === mm.token) { el.count.textContent = err.message; el.count.classList.remove("busy"); } return; }
  if (mine !== mm.token) return;
  el.count.classList.remove("busy");
  el.save.disabled = !d.count;
  const length = d.count ? `${plural(d.count, "song")} · ${hours(d.secs)}` : "";
  const [from, to] = mm.rec.years || [];
  el.count.textContent = !d.matches && from && to && from > to ? tr("“From” is later than “To”, so no year fits. Swap them round.")
    : !d.matches ? tr("Nothing in your library matches all of that. Take something away and it fills back up.")
    : d.matches > d.count ? tr("{n} songs match. {length} make the mix.", { n: d.matches.toLocaleString(), length })
    : length;
  el.summary.textContent = d.count ? length : tr("No songs yet");
  const plays = d.plays || {}, starred = new Set(d.starred || []);
  setKids(el.list, d.tracks.map((t) => h("li", {},
    h("span", { class: "mm-t" }, h("b", { dir: "auto", translate: "no" }, first(t, "title") || tr("Untitled")),
      h("span", { dir: "auto", translate: "no" }, [first(t, "artist"), first(t, "album")].filter(Boolean).join(" · "))),
    h("span", { class: "mm-meta" }, fmtDuration(t.duration),
      h("span", { class: "mm-why" }, starred.has(t.path) ? icon("heart") : null,
        starred.has(t.path) ? "" : plays[t.path] ? plural(plays[t.path], "play") : tr("Not played yet"))))));
  el.more.textContent = d.count > d.tracks.length ? tr("And {n} more.", { n: d.count - d.tracks.length }) : "";
}

async function save() {
  try {
    await api("PUT", `/api/mixes/custom/${mm.slot}`, { ...mm.rec, slot: mm.slot });
  } catch (err) { toast(err.message, "error"); return; }
  toast(tr("Saved “{x}”. It's in Home and your music apps.", { x: mm.rec.name.trim() || tr("Custom Mix {n}", { n: mm.slot }) }), "success");
  closeDialog($("#mm-dialog"));
  folderCache.clear();
  loadFolder(state.path, { keepScroll: true });
}

async function remove() {
  const name = mm.rec.name.trim() || tr("Custom Mix {n}", { n: mm.slot });
  if (!await ask({ title: tr("Delete “{x}”?", { x: name }), message: "It goes from Home and from your music apps. Your songs stay as they are.",
    confirmLabel: "Delete", danger: true })) return;
  try { await api("DELETE", `/api/mixes/custom/${mm.slot}`); } catch (err) { toast(err.message, "error"); return; }
  closeDialog($("#mm-dialog"));
  folderCache.clear();
  if (state.path === `${YOURS}mix:custom-${mm.slot}`) navigate(YOURS); // its own page is gone: back to Home
  else loadFolder(state.path, { keepScroll: true });
}
