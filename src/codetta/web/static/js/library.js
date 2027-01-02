// Library health, Auto-match and Organize.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, closeDialog, h, icon, openDialog, sentences, setKids } from "./dom.js";
import { api } from "./api.js";
import { apiInParts, jobNote } from "./inparts.js";
import { els, isListener, plural, state, toast } from "./state.js";
import { t as tr } from "./i18n.js";
import { folderCache, loadFolder, navigate, renderSelectionBar } from "./browse.js";
import { setBang } from "./search.js";
import { folderCovers } from "./tools.js";
import { confirmDiscard } from "./editor.js";
import { refreshActivity } from "./activity.js";
import { connectionOn } from "./setup.js";
import { matchActionLabel, openMusicBrainzFor, openMusicBrainzQueue } from "./musicbrainz.js";
import { skReady } from "./inbox.js";
import { openSettings } from "./settings.js";

// ---- Library health -----------------------------------------------------------------------------------
//
// A card on the Library page ("23 things to look at"), opening a sheet with
// every issue the checks found, one-tap fixes where they're obvious, and a
// switch for each check.

const health = { summary: null, at: 0, data: null, filter: "all", view: "issues", busy: false };
const HEALTH_ICON = { splits: "rows", tracks: "disc", covers: "note", tags: "alert", server: "wifi" };

export async function updateHealthSlot(force = false) {
  if (isListener()) return; // Library health and Auto-match are the owner's
  updateCareSlot();
  const slot = $("#health-slot");
  const atRoot = state.folder && !state.folder.search && state.path === "";
  // An empty library has nothing to be healthy or not: no "All good" next to "No music here yet".
  const empty = atRoot && !state.folder.tracks.length && !state.folder.folders.length;
  if (!atRoot || empty) { slot.hidden = true; return; }
  if (force || !health.summary || Date.now() - health.at > 30000) {
    try { health.summary = await api("GET", "/api/library-health/summary"); health.at = Date.now(); } catch { slot.hidden = true; return; }
  }
  const s = health.summary;
  if (s.enabled === false) { slot.hidden = true; return; }
  const sub = s.indexing && !s.count ? "Reading your library…"
    : s.count ? `${plural(s.count, "thing")} to look at` : "All good";
  setKids(slot, h("button", { class: `health-card${s.count ? " has-issues" : ""}`, type: "button", onclick: () => openHealth() },
    h("span", { class: "health-card-icon" }, icon("pulse")),
    h("span", { class: "health-card-text" }, h("strong", {}, "Library health"), h("span", {}, sub)),
    s.count ? h("span", { class: "health-card-count" }, String(s.count > 999 ? "999+" : s.count)) : null,
    icon("chevron")));
  slot.hidden = false;
}

// ---- Auto-match (internally "library care"): tagging and organizing the existing library, gradually ---------------------------

const CARE_MODES = [
  { mode: "off", title: "Leave my files alone", short: "Off", sub: "Codetta won't change anything on its own." },
  { mode: "tags", title: "Fix tags only", short: "Fixing tags", sub: "Codetta looks up each album and fixes its tags (names, artists, years, covers). File names and folders stay the same." },
  { mode: "full", title: "Fix tags, names and folders", short: "Fixing tags, names and folders", sub: "Codetta fixes the tags, then renames the files and puts each album in a tidy folder." },
];
let care = null;
const careMode = (m) => CARE_MODES.find((x) => x.mode === m) || CARE_MODES[0];
const clock = (t) => new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

async function loadCare() {
  try { care = await api("GET", "/api/library-care"); } catch { care = null; }
  const sub = $("#care-sub");
  if (sub && care) sub.textContent = careMode(care.mode).short;
  return care;
}

/** Where Auto-match is, in a few plain words. */
function careStatus(c) {
  const of = `${c.done} of ${plural(c.total, "album")}`;
  if (c.paused) return { text: `Paused · ${of} checked`, busy: false };
  if (c.finished && c.done >= c.total) return { text: `Finished · all ${plural(c.total, "album")} checked`, busy: false };
  if (c.running) return { text: `Working · ${of} checked`, busy: true };
  return { text: `Getting ready · ${of} checked`, busy: true };
}

function careBar(c) {
  const pct = c.total ? Math.round((c.done / c.total) * 100) : 0;
  const bar = h("div", { class: "care-bar", role: "progressbar", "aria-label": "Auto-match progress",
    "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(pct) }, h("span", {}));
  bar.firstChild.style.width = `${Math.max(c.done ? 2 : 0, pct)}%`;
  return bar;
}

async function updateCareSlot() {
  const slot = $("#care-slot");
  await loadCare();
  if (!care || care.mode === "off" || state.path !== "" || state.folder?.search) { slot.hidden = true; return; }
  const st = careStatus(care);
  const need = care.counts.review + care.counts.error;
  setKids(slot, h("button", { class: `health-card care-card${need ? " has-issues" : ""}`, type: "button", onclick: openCare },
    h("span", { class: "health-card-icon" }, icon("layers")),
    h("span", { class: "health-card-text" }, h("strong", {}, "Auto-match"), h("span", {}, st.text),
      st.busy || care.paused ? careBar(care) : null),
    need ? h("span", { class: "health-card-count", title: "Need you" }, String(need)) : null,
    icon("chevron")));
  slot.hidden = false;
  clearTimeout(updateCareSlot.t);
  // Every few seconds while it works; once a minute otherwise (new albums can start it again).
  updateCareSlot.t = setTimeout(() => { if (!$("#care-slot").hidden && !document.hidden) updateCareSlot(); }, st.busy ? 5000 : 60000);
}

export function careChoices(current) {
  let chosen = current;
  const box = h("fieldset", { class: "choices" }, CARE_MODES.map((m) => h("label", { class: "choice" },
    h("input", { type: "radio", name: "care-mode", value: m.mode, checked: m.mode === current, onchange: () => { chosen = m.mode; } }),
    h("span", { class: "choice-body" }, h("span", { class: "choice-title" }, m.title), h("span", { class: "choice-sub" }, m.sub)))));
  return { box, value: () => chosen };
}

/** Before names and folders change for the first time: show a few albums' before → after, and ask. */
export async function previewFullCare() {
  let d;
  try { d = await api("GET", "/api/library-care/preview?albums=3"); } catch (err) { toast(err.message, "error"); return false; }
  const name = (p) => p.split("/").slice(-3).join(" / ");
  const list = d.albums.length ? h("div", { class: "care-preview" }, d.albums.map((a) => h("div", { class: "care-preview-album" },
    h("strong", { dir: "auto" }, a.folder.split("/").pop() || a.folder),
    a.examples.map((x) => h("div", { class: "care-preview-move" },
      h("span", { class: "from", dir: "auto" }, name(x.from)), h("span", { class: "arrow", "aria-hidden": "true" }, "↓"),
      h("span", { class: "to", dir: "auto" }, name(x.to)))),
    a.moving > a.examples.length ? h("span", { class: "hint" }, `and ${plural(a.moving - a.examples.length, "more song")}`) : null)))
    : h("p", { class: "hint" }, "Your files already follow your folder pattern, so only tags will change for now.");
  return ask({ title: "Here's how it will look", confirmLabel: "Start", cancelLabel: "Not yet", details: list,
    message: "A few of your albums, renamed with your folder pattern (Settings → Library). Codetta checks each album online first and only moves the ones it's sure about. Every change can be undone in Activity." });
}

/** Settings → Library → Auto-match: the mode, saved with a button (names and folders shows a preview first). */
export async function careSettings() {
  await loadCare();
  const pick = careChoices(care?.mode || "off");
  const save = h("button", { class: "btn primary", type: "button" }, "Save");
  save.addEventListener("click", async () => {
    if (pick.value() === "full" && care?.mode !== "full" && !(await previewFullCare())) return;
    save.disabled = true;
    try { care = await api("PUT", "/api/library-care", { mode: pick.value(), paused: false }); toast("Saved", "success"); }
    catch (err) { toast(err.message, "error"); }
    finally { save.disabled = false; }
    updateCareSlot();
  });
  return h("div", { class: "set-pad" },
    h("p", { class: "hint set-lead" }, "Codetta goes through your music one album at a time. It only changes an album when it's sure it found the right one, and you can undo anything in Activity."),
    pick.box, h("div", { class: "set-actions" }, save));
}

async function openCare() {
  await loadCare();
  if (!care) return;
  const st = careStatus(care);
  const n = care.counts;
  const fixed = n.tagged + n.organized;
  const need = n.review + n.error;
  const stat = (num, label, cls = "") => h("div", { class: `care-stat ${cls}` }, h("strong", {}, String(num)), h("span", {}, label));
  const live = { text: h("span", {}, st.text), bar: careBar(care) }; // kept up to date while the window is open
  const when = [care.started ? `Started ${clock(care.started)}` : null,
    care.finished && care.done >= care.total ? `Finished ${clock(care.finished)}` : care.current && st.busy ? `Now: ${care.current.split("/").pop()}` : null].filter(Boolean).join("\u00a0· ");
  const list = care.review.length ? h("ul", { class: "care-review" }, care.review.map((r) => h("li", {},
    h("span", { class: "care-folder", dir: "auto", translate: "yes" }, h("strong", { translate: "no" }, r.folder.split("/").pop() || r.folder), h("span", {}, r.note)),
    h("button", { class: "btn small", type: "button", onclick: () => { closeDialog($("#confirm-dialog")); navigate(r.folder); } }, "Open"),
    h("button", { class: "link-btn", type: "button", onclick: async (e) => {
      care = await api("POST", "/api/library-care/again", { folder: r.folder });
      e.target.closest("li").remove(); toast("Codetta will try it again");
    } }, "Try again"),
    h("button", { class: "link-btn", type: "button", title: "Leave this one alone: it won't be matched or listed again", onclick: async () => {
      try { care = await api("POST", "/api/library-care/ignore", { folder: r.folder, ignore: true }); } catch (err) { toast(err.message, "error"); return; }
      closeDialog($("#confirm-dialog")); updateCareSlot(); setTimeout(openCare, 250);
      toast(`Dismissed “${r.folder.split("/").pop() || r.folder}”. It's under Dismissed if you want it back.`, "success");
    } }, "Dismiss"))))
    : null;
  const dismissAll = need > 1 ? h("button", { class: "link-btn", type: "button", onclick: async () => {
    if (!(await ask({ title: `Dismiss all ${need}?`, confirmLabel: "Dismiss all",
      message: "Auto-match will leave these albums alone and stop listing them. You can bring any of them back from Dismissed." }))) { setTimeout(openCare, 250); return; }
    try { care = await api("POST", "/api/library-care/ignore", { all: true }); } catch (err) { toast(err.message, "error"); return; }
    updateCareSlot(); setTimeout(openCare, 250); toast(`Dismissed ${plural(need, "album")}`, "success");
  } }, "Dismiss all") : null;
  const ignored = care.ignored?.length ? h("details", { class: "care-ignored" },
    h("summary", {}, `Dismissed (${care.ignored.length})`),
    h("ul", { class: "care-review" }, care.ignored.map((f) => h("li", {},
      h("span", { class: "care-folder", dir: "auto" }, h("strong", {}, f.split("/").pop() || f), f.includes("/") ? h("span", {}, f.slice(0, f.lastIndexOf("/"))) : null),
      h("button", { class: "link-btn", type: "button", onclick: async () => {
        try { care = await api("POST", "/api/library-care/ignore", { folder: f, ignore: false }); } catch (err) { toast(err.message, "error"); return; }
        closeDialog($("#confirm-dialog")); updateCareSlot(); setTimeout(openCare, 250);
        toast("Codetta will look at it again", "success");
      } }, "Show again")))))
    : null;
  const pause = h("button", { class: "btn small", type: "button", onclick: async () => {
    care = await api("PUT", "/api/library-care", { paused: !care.paused }); closeDialog($("#confirm-dialog")); updateCareSlot();
  } }, care.paused ? "Resume" : "Pause");
  const change = h("button", { class: "btn small", type: "button", onclick: () => { closeDialog($("#confirm-dialog")); openSettings("library", "set-care"); } }, "Change");
  const rerun = h("button", { class: "btn small", type: "button", disabled: st.busy, title: "Go through your whole library again", onclick: async () => {
    closeDialog($("#confirm-dialog"));
    const ok = await ask({ title: "Run Auto-match again?", confirmLabel: "Run again",
      message: "Codetta goes through your whole library again, from the start: albums you've fixed get another look, and new ones are included. Dismissed albums stay dismissed." });
    if (!ok) { setTimeout(openCare, 250); return; }
    try { care = await api("POST", "/api/library-care/rerun"); toast("Auto-match is going through your library again", "success"); }
    catch (err) { toast(err.message, "error"); }
    updateCareSlot();
  } }, "Run again");
  // While it works, the window follows along: the count, the bar and the album it's on, every couple of seconds.
  const follow = async () => {
    if (!live.box.isConnected || !$("#confirm-dialog").open) return;
    const c = await loadCare();
    if (!c || !live.box.isConnected) return;
    const now = careStatus(c);
    live.text.textContent = now.text;
    const bar = careBar(c);
    live.bar.replaceWith(bar); live.bar = bar;
    const at = c.finished && c.done >= c.total ? `Finished ${clock(c.finished)}` : c.current && now.busy ? `Now: ${c.current.split("/").pop()}` : "";
    live.when.textContent = [c.started ? `Started ${clock(c.started)}` : null, at || null].filter(Boolean).join("\u00a0· ");
    live.when.hidden = !live.when.textContent;
    if (now.busy) setTimeout(follow, 2500);
  };
  if (st.busy) setTimeout(follow, 2500);
  await ask({ title: "Auto-match", confirmLabel: "Done", cancelLabel: null,
    details: h("div", { class: "care-sheet" },
      h("p", { class: "care-mode" }, careMode(care.mode).title),
      live.box = h("div", { class: "care-progress" }, live.text, live.bar, live.when = h("span", { class: "care-when", hidden: !when }, when || "")),
      h("div", { class: "care-stats" }, stat(fixed, "fixed"), stat(n.skipped, "already fine"), stat(need, "need you", need ? "warn" : "")),
      h("div", { class: "care-actions" }, pause, rerun, change),
      need ? h("div", { class: "care-need" },
        h("div", { class: "care-need-head" },
          h("h3", { class: "care-need-title" }, "Need you", h("span", { class: "care-need-count" }, String(need))), dismissAll),
        h("p", { class: "care-need-hint" }, "Codetta wasn't sure about these, so it left them alone. Open one to pick the right album, or dismiss it.")) : null,
      list, ignored) });
}

export function invalidateHealth() {
  health.at = 0;
  health.data = null;
  updateHealthSlot(true);
}

let healthRefreshTimer = null;

async function openHealth(view = "issues") {
  health.view = view;
  openDialog($("#health-dialog"));
  if (!health.data) setKids($("#health-body"), h("p", { class: "loading" }, "Checking your library…"));
  await loadHealth();
}

async function loadHealth() {
  clearTimeout(healthRefreshTimer);
  healthRefreshTimer = null;
  try {
    health.data = await api("GET", `/api/library-health?category=${encodeURIComponent(health.filter)}`);
  } catch (err) {
    setKids($("#health-body"), h("div", { class: "error-box" }, err.message));
    return;
  }
  renderHealth();
  if (health.data?.refreshing && $("#health-dialog")?.open) {
    healthRefreshTimer = setTimeout(() => {
      if ($("#health-dialog")?.open) loadHealth();
    }, 1500);
  }
}

function afterHealthChange(data) {
  health.data = data;
  health.summary = { count: data.count, indexing: data.indexing };
  health.at = Date.now();
  updateHealthSlot();
  renderHealth();
}

function fmtLength(sec) {
  if (!sec) return "";
  const t = Math.round(sec);
  const hr = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  return hr ? `${hr}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}

const TIER_RANK = { hires: 3, lossless: 2, lossy: 1 };
const TIER_LABEL = { hires: "Hi-Res", lossless: "Lossless", lossy: "Lossy" };

/** Side-by-side audiophile comparison table for duplicate albums across folders. */
function albumComparator(group) {
  const radios = [];
  const colCells = group.map(() => []);
  const syncSelected = () => {
    radios.forEach((r, idx) => {
      for (const cell of colCells[idx]) cell.classList.toggle("is-picked", r.checked);
    });
  };
  const pickCol = (idx) => {
    radios[idx].checked = true;
    syncSelected();
  };
  const winners = (scores) => {
    const best = Math.max(...scores);
    const worst = Math.min(...scores);
    return best > worst ? scores.map((v) => v === best) : scores.map(() => false);
  };

  const heads = group.map((c, idx) => {
    const input = h("input", { type: "radio", name: "keep-0", value: c.path, checked: c.best });
    input.addEventListener("change", syncSelected);
    radios.push(input);
    const th = h("th", { scope: "col", class: `keep-col${c.best ? " is-picked" : ""}` },
      h("label", { class: "keep-col-head" },
        h("span", { class: "keep-col-top" },
          input,
          c.best ? h("span", { class: "keep-best" }, "Best") : null),
        h("span", { class: "keep-col-path", dir: "auto", title: c.path }, c.path)));
    colCells[idx].push(th);
    return th;
  });

  const makeRow = (label, cells, wins = []) => {
    const tds = cells.map((content, idx) => {
      const td = h("td", {
        class: `keep-cell${group[idx].best ? " is-picked" : ""}${wins[idx] ? " keep-win" : ""}`,
        onclick: () => pickCol(idx),
      }, content);
      colCells[idx].push(td);
      return td;
    });
    return h("tr", {}, h("th", { scope: "row", class: "keep-row-label" }, label), ...tds);
  };

  const audioWins = winners(group.map((c) => (TIER_RANK[c.tier] || 0) * 10 - (c.mixed ? 1 : 0)));
  const trackWins = winners(group.map((c) => c.songs || 0));
  const gainWins = winners(group.map((c) => (c.album_gain ? (c.gain_mixed ? 1 : 2) : 0)));
  const coverWins = winners(group.map((c) => (c.cover_dim ? c.cover_dim : c.cover ? 1 : 0)));
  const matchWins = winners(group.map((c) => (c.matched ? 1 : 0)));
  const tagWins = winners(group.map((c) => c.ntags || 0));

  const rows = [
    makeRow("Audio", group.map((c) => h("div", { class: "keep-audio" },
      c.tier ? h("span", { class: `keep-tier tier-${c.tier}` }, TIER_LABEL[c.tier] || c.tier) : null,
      h("span", { class: "keep-spec" }, c.quality || "—"),
      c.mixed ? h("span", { class: "keep-note" }, "mixed") : null)), audioWins),
    makeRow("Tracks", group.map((c) => {
      const len = fmtLength(c.duration);
      return h("span", { class: "keep-spec" }, len ? `${plural(c.songs, "song")} · ${len}` : plural(c.songs, "song"));
    }), trackWins),
  ];
  if (group.some((c) => c.year)) {
    rows.push(makeRow("Year", group.map((c) => h("span", { class: "keep-spec" }, c.year || "—"))));
  }
  rows.push(
    makeRow("ReplayGain", group.map((c) => (c.album_gain
      ? h("span", { class: "keep-spec" }, c.album_gain, c.gain_mixed ? [" ", h("span", { class: "keep-note" }, "mixed")] : null)
      : h("span", { class: "keep-dim" }, "None"))), gainWins),
    makeRow("Cover", group.map((c) => (c.cover_px
      ? h("span", { class: "keep-spec" }, c.cover_px)
      : c.cover ? h("span", { class: "keep-spec" }, "Folder image")
        : h("span", { class: "keep-dim" }, "None"))), coverWins),
    makeRow("Matched", group.map((c) => (c.matched
      ? h("span", { class: "keep-spec" }, "Yes")
      : h("span", { class: "keep-dim" }, "No"))), matchWins),
    makeRow("Tags", group.map((c) => h("span", { class: "keep-spec" }, plural(c.ntags || 0, "tag"))), tagWins),
  );

  return h("div", { class: "keep-picker keep-compare" },
    h("fieldset", { class: "keep-group" },
      h("legend", { class: "visually-hidden" }, "Which album to keep"),
      h("div", { class: "keep-compare-wrap" },
        h("table", { class: "keep-table" },
          h("thead", {}, h("tr", {}, h("th", { class: "keep-corner", "aria-hidden": "true" }), ...heads)),
          h("tbody", {}, ...rows)))));
}

/** Duplicates: one radio group per song (or album), Codetta's pick ticked, the rest go to Recently deleted. */
function copyPicker(issue) {
  const album = issue.check === "duplicate_album";
  if (album && issue.choices.length === 1 && issue.choices[0].length >= 2) {
    return albumComparator(issue.choices[0]);
  }
  const groups = issue.choices.map((group, g) => h("fieldset", { class: "keep-group" },
    issue.choices.length > 1 ? h("legend", { class: "field-label" }, tr("Song {n}", { n: g + 1 })) : h("legend", { class: "visually-hidden" }, album ? "Which album to keep" : "Which copy to keep"),
    group.map((c) => h("label", { class: "keep-choice" },
      h("input", { type: "radio", name: `keep-${g}`, value: c.path, checked: c.best }),
      h("span", { class: "keep-text" },
        h("span", { class: "keep-name", dir: "auto" }, album ? c.path : c.name,
          c.best ? h("span", { class: "keep-best" }, "Best") : null),
        h("span", { class: "keep-meta" }, album
          ? [plural(c.songs, "song"), c.quality, c.matched ? tr("matched on MusicBrainz") : "", c.cover ? "" : tr("no cover")].filter(Boolean).join(" · ")
          : c.quality))))));
  return h("div", { class: "keep-picker" }, groups);
}

async function healthFix(issue) {
  const keep = issue.fix.kind === "keep";
  const picker = keep ? copyPicker(issue) : null;
  const ok = await ask({ title: `${issue.fix.label}?`,
    message: keep ? (issue.check === "duplicate_album"
      ? "Keep the album you choose. The other folders go to Recently deleted for 30 days, and Activity can undo it."
      : "Keep the copy you choose. The others go to Recently deleted for 30 days, and Activity can undo it.")
      : `${issue.fix.summary} in “${issue.album}”. Activity can undo it.`,
    details: picker, confirmLabel: keep ? "Keep and remove the rest" : "Fix", danger: keep });
  if (!ok) return;
  const body = { id: issue.id };
  if (keep) body.keep = [...picker.querySelectorAll("input:checked")].map((i) => i.value);
  try {
    const res = await api("POST", "/api/library-health/fix", body);
    toast(res.failed ? `Fixed ${res.fixed}, ${res.failed} couldn't be changed` : keep ? "Kept the best copy" : "Fixed", res.failed ? "error" : "success");
    folderCache.clear(); folderCovers.clear();
    refreshActivity();
    afterHealthChange(res.health);
  } catch (err) { toast(err.message, "error"); }
}

async function healthIgnoreAll() {
  const d = health.data;
  const n = d.shown_total ?? d.issues.length;
  const what = health.filter === "all" ? "" : ` ${(d.categories.find((c) => c.id === health.filter)?.label || "").toLowerCase()}`;
  if (!(await ask({ title: `Ignore all ${n.toLocaleString()}${what}?`, confirmLabel: "Ignore all",
    message: "They come off the list and stop counting. You can show any of them again from Ignored." }))) return;
  try {
    afterHealthChange(await api("POST", "/api/library-health/ignore-all", { category: health.filter }));
    toast(`Ignored ${plural(n, "issue")}`, "success");
  } catch (err) { toast(err.message, "error"); }
}

async function healthIgnore(issue, ignore = true) {
  try { afterHealthChange(await api("POST", "/api/library-health/ignore", { id: issue.id, ignore })); } catch (err) { toast(err.message, "error"); }
}

function healthItem(issue, ignored = false) {
  const check = health.data.checks.find((c) => c.id === issue.check);
  const btn = (label, onclick, primary = false) => h("button", { class: `btn small${primary ? " primary" : ""}`, type: "button", onclick }, label);
  const open = (folder) => { closeDialog($("#health-dialog")); navigate(folder); };
  const actions = [];
  if (!ignored) {
    if (issue.fix) actions.push(btn(issue.fix.label, () => healthFix(issue), true));
    const refresh = issue.actions.includes("refresh") && connectionOn("musicbrainz");
    if (refresh) {
      actions.push(btn("Review updates", () => {
        closeDialog($("#health-dialog"));
        openMusicBrainzFor({ body: { folder: issue.folder }, label: `“${issue.album}”` },
          { refresh: true, onWritten: () => { health.at = 0; updateHealthSlot(true); } });
      }, true));
    }
    actions.push(btn("Open", () => open(issue.folder), !issue.fix && !refresh));
    if (issue.actions.includes("musicbrainz") && state.status?.matching) {
      actions.push(btn(matchActionLabel(), () => {
        closeDialog($("#health-dialog"));
        openMusicBrainzFor({ body: { folder: issue.folder }, label: `“${issue.album}”` }, { onWritten: () => { health.at = 0; updateHealthSlot(true); } });
      }));
    }
    if (issue.actions.includes("slskd") && skReady()) {
      actions.push(btn("Find in slskd", () => {
        closeDialog($("#health-dialog"));
        els.filter.value = [issue.artist, issue.album].filter(Boolean).join(" ");
        setBang(true, issue.folder);
        els.filter.focus();
      }));
    }
    actions.push(h("button", { class: "link-btn inbox-skip", type: "button", onclick: () => healthIgnore(issue) }, "Ignore"));
  } else {
    actions.push(btn("Show again", () => healthIgnore(issue, false)));
  }
  const detail = issue.folders
    ? h("div", { class: "health-folders" }, issue.folders.map((f) => h("button", { class: "link-btn", type: "button", dir: "auto", onclick: () => open(f) }, f)))
    : issue.detail.length ? h("details", { class: "sk-files" }, h("summary", {}, "Details"),
      h("ul", {}, issue.detail.map((d) => h("li", { dir: "auto" }, d)), issue.more ? h("li", {}, `and ${issue.more} more`) : null)) : null;
  return h("div", { class: `inbox-item health-item ${issue.category}` },
    h("span", { class: "mb-thumb mb-noart health-thumb", "aria-hidden": "true" }, icon(HEALTH_ICON[issue.category] || "alert")),
    h("div", { class: "inbox-main" },
      h("div", { class: "inbox-title", dir: "auto" }, issue.album, issue.artist ? h("span", { class: "inbox-artist" }, ` · ${issue.artist}`) : null),
      h("div", { class: "mb-cand-meta", dir: "auto" }, issue.folder || "Library"),
      h("div", { class: "inbox-status" },
        h("span", { class: "inbox-chip review" }, check?.label || issue.check),
        h("span", { class: "inbox-note" }, issue.message)),
      detail),
    h("div", { class: "inbox-actions" }, actions));
}

/** Switch the whole of Library health on or off (Account, the Checks view, setup). */
export async function setHealthEnabled(on) {
  const data = await api("PUT", "/api/library-health/settings", { enabled: on });
  health.data = data;
  health.summary = { enabled: on, count: data.count, indexing: data.indexing };
  health.at = Date.now();
  const toggle = $("#health-toggle");
  if (toggle) toggle.checked = on;
  updateHealthSlot();
  return data;
}

function healthMasterSwitch(inSettings = false, on = true, after = () => {}) {
  const input = h("input", { type: "checkbox", role: "switch", checked: on });
  input.addEventListener("change", async () => {
    input.disabled = true;
    try {
      await setHealthEnabled(input.checked);
      if (!inSettings) {
        closeDialog($("#health-dialog"));
        toast("Library health is off. Switch it back on in Settings.");
      } else after();
    } catch (err) { input.checked = !input.checked; toast(err.message, "error"); }
    finally { input.disabled = false; }
  });
  return h("label", { class: "switch-row health-master" },
    h("span", { class: "switch-text" }, h("span", { class: "switch-title" }, "Library health"),
      h("span", { class: "switch-sub" }, "Off: no card on the Library page and nothing is checked. Handy if your library is named exactly the way you want it.")),
    input);
}

function renderHealthSettings(inSettings = false, after = () => {}) {
  const d = health.data;
  if (d.enabled === false) return h("div", { class: "health-settings" }, healthMasterSwitch(inSettings, false, after));
  return h("div", { class: "health-settings" },
    healthMasterSwitch(inSettings, true, after),
    checksFold(d, d.categories.map((cat) => h("section", { class: "health-cat" },
      h("h3", { class: "field-label" }, cat.label),
      d.checks.filter((c) => c.category === cat.id).map((c) => {
        const input = h("input", { type: "checkbox", role: "switch", checked: c.enabled });
        input.addEventListener("change", async () => {
          // From the latest answer, not the one this switch was drawn with (another switch may have changed since).
          const disabled = health.data.checks.filter((x) => (x.id === c.id ? !input.checked : !x.enabled)).map((x) => x.id);
          input.disabled = true;
          try { afterHealthChange(await api("PUT", "/api/library-health/settings", { disabled })); countChecks(); }
          catch (err) { input.checked = !input.checked; toast(err.message, "error"); }
          finally { input.disabled = false; }
        });
        return h("label", { class: "switch-row" },
          h("span", { class: "switch-text" }, h("span", { class: "switch-title" }, c.label), h("span", { class: "switch-sub" }, c.about)),
          input);
      })))));
}

// Most people never change which checks run, so the 17 switches stay folded under one line that
// says how many are on. It remembers being open (the master switch redraws the section), and the
// health window's "Checks" button opens it.
let checksOpen = false;
export function openHealthChecks() { checksOpen = true; }
let countChecks = () => {};

function checksFold(d, sections) {
  const count = h("span", { class: "checks-count" });
  countChecks = () => {
    const on = health.data.checks.filter((c) => c.enabled).length, all = health.data.checks.length;
    count.textContent = on === all ? `All ${all} on` : `${on} of ${all} on`;
  };
  countChecks();
  const fold = h("details", { class: "set-fold health-checks", open: checksOpen || null },
    h("summary", {}, h("span", { class: "set-fold-title" }, "Choose which checks run"), count),
    h("p", { class: "mb-lead" }, "Switched-off checks are skipped; you can switch them back on any time."),
    sections);
  fold.addEventListener("toggle", () => { checksOpen = fold.open; });
  return fold;
}

/** Settings → Library → Library health: on/off and which checks run. */
export async function healthSettings() {
  const box = h("div", { class: "set-pad" });
  const draw = async () => {
    try { health.data = await api("GET", `/api/library-health?category=${encodeURIComponent(health.filter)}`); }
    catch (err) { setKids(box, h("p", { class: "error-box" }, err.message)); return; }
    setKids(box, renderHealthSettings(true, draw));
  };
  await draw();
  return box;
}

function renderHealth() {
  const d = health.data;
  const body = $("#health-body");
  const close = h("button", { class: "btn", type: "button", "data-close": true }, "Close");
  const tab = (view, label) => h("button", { class: `btn small${health.view === view ? " primary" : ""}`, type: "button",
    "aria-pressed": String(health.view === view), onclick: () => { health.view = health.view === view ? "issues" : view; renderHealth(); } }, label);
  setKids($("#health-foot"),
    h("button", { class: "btn small", type: "button", onclick: () => { closeDialog($("#health-dialog")); openHealthChecks(); openSettings("library", "set-health"); } }, "Checks"),
    d.ignored_total || health.view === "ignored" ? tab("ignored", `Ignored (${(d.ignored_total ?? d.ignored.length).toLocaleString()})`) : null,
    h("span", { class: "spacer" }), close);
  if (health.view === "ignored") {
    setKids(body, h("p", { class: "mb-lead" }, d.ignored.length ? "Issues you chose to ignore. Show one again to put it back on the list." : "Nothing ignored."),
      d.ignored.length ? h("div", { class: "inbox-list" }, d.ignored.map((i) => healthItem(i, true))) : null);
    return;
  }
  // The server sends a page of issues for the chosen kind; "Show more" asks for the next.
  const shown = d.issues;
  const chip = (id, label, count) => h("button", { class: `health-chip${health.filter === id ? " on" : ""}`, type: "button",
    "aria-pressed": String(health.filter === id), onclick: () => { health.filter = id; loadHealth(); } }, label, h("span", {}, String(count)));
  const more = shown.length < (d.shown_total ?? shown.length)
    ? h("button", { class: "btn health-more", type: "button", onclick: async (e) => {
      const b = e.currentTarget; b.disabled = true; b.textContent = "Loading…";
      try {
        const have = health.data.issues.length; // counted now: Show more can be pressed again and again
        const next = await api("GET", `/api/library-health?category=${encodeURIComponent(health.filter)}&offset=${have}`);
        health.data.issues = health.data.issues.concat(next.issues);
        const list = $("#health-body .health-list");
        if (list) {
          list.append(...next.issues.map((i) => healthItem(i)));
          const left = d.shown_total - health.data.issues.length;
          if (left > 0) { b.disabled = false; b.textContent = `Show more (${left.toLocaleString()} left)`; } else b.remove();
        } else renderHealth();
      } catch (err) { toast(err.message, "error"); b.disabled = false; b.textContent = "Show more"; }
    } }, `Show more (${(d.shown_total - shown.length).toLocaleString()} left)`) : null;
  const startUnmatchedQueue = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await api("GET", "/api/library-health/unmatched?limit=500");
      if (!res.albums?.length) {
        toast("Every writable album is already matched.");
        loadHealth();
        return;
      }
      closeDialog($("#health-dialog"));
      openMusicBrainzQueue(res.albums, { onDone: () => { health.at = 0; updateHealthSlot(true); } });
    } catch (err) {
      toast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  };
  setKids(body,
    h("p", { class: "mb-lead" },
      d.indexing ? "Codetta is still reading your library, so this list may grow. " : "",
      d.count ? `${plural(d.count, "thing")} to look at across ${plural(d.albums, "album")}.`
        : `Nothing to fix across ${plural(d.albums, "album")}. Your library looks healthy.`,
      d.unmatched ? " " : "",
      d.unmatched ? h("span", {},
        d.unmatched === 1 ? "1 album isn't matched yet."
          : `${plural(d.unmatched, "album")} aren't matched yet.`,
        !isListener() ? h("button", { class: "link-btn health-match-queue", type: "button", onclick: startUnmatchedQueue }, "Match unmatched") : null) : ""),
    d.count ? h("div", { class: "health-chips", role: "group", "aria-label": "Show" },
      chip("all", "All", d.count),
      d.categories.filter((c) => c.count).map((c) => chip(c.id, c.label, c.count))) : null,
    (d.shown_total ?? shown.length) > 1 ? h("div", { class: "health-bulk" }, h("button", { class: "link-btn", type: "button", onclick: healthIgnoreAll },
      health.filter === "all" ? "Ignore all" : `Ignore all ${(d.categories.find((c) => c.id === health.filter)?.label || "").toLowerCase()}`)) : null,
    shown.length ? h("div", { class: "inbox-list health-list" }, shown.map((i) => healthItem(i))) : null,
    more);
}

// ---- Organize: rename and move files from a pattern -------------------------------------------------

const org = { settings: null, pattern: "", custom: false, recursive: false, remember: false, preview: null, body: null, error: null, token: 0, timer: null };
const ORG_TOKENS = [
  ["Album artist", "{albumartist|artist}"], ["Artist", "{artist}"], ["Album", "{album}"], ["Year", "[ ({year})]"],
  ["Disc-track", "{disctrack}"], ["Track", "{track}"], ["Title", "{title}"], ["Genre", "{genre}"],
  ["Release type", "{releasetype}"], ["Label", "{label}"], ["Catalog number", "{catalognumber}"], ["Folder", "/"],
];

function orgTarget() {
  const n = state.selected.size;
  if (n) return { body: { paths: [...state.selected] }, label: plural(n, "selected song"), folder: false };
  return { body: { folder: state.path, recursive: org.recursive }, label: state.path ? "this folder" : "your whole library", folder: true };
}

export async function openOrganize() {
  if (!(await confirmDiscard())) return;
  try {
    org.settings = await api("GET", "/api/organize/settings");
  } catch (err) { toast(err.message, "error"); return; }
  org.pattern = org.settings.pattern;
  org.custom = false;
  org.remember = false; // a pattern typed here is for this once, unless you tick "Save as the main pattern"
  org.recursive = !state.folder?.tracks.length; // a folder of folders: include them
  org.preview = null;
  org.error = null;
  renderOrganize();
  openDialog($("#organize-dialog"));
  orgPreview(0);
}

/** The pattern functions ($left, $swapprefix…), folded away; tapping one inserts its example. Used by
 * the naming pattern here and by "Fill a tag" (filltag.js). */
export function functionList(functions, insert) {
  if (!functions?.length) return null;
  return h("details", { class: "org-funcs" },
    h("summary", {}, "Functions"),
    h("p", { class: "hint" }, "Shape the text with $name(…), like in foobar2000 and Picard. Tap one to add an example, then change it. Inside a function, put text with a comma or bracket in 'quotes'."),
    h("div", { class: "org-func-list" }, functions.map((f) => h("button", { type: "button", class: "org-func", onclick: () => insert(f.example) },
      h("code", { translate: "no" }, f.name), h("span", {}, f.does)))));
}

/** The folder-pattern editor (Organize and Settings): the pattern, ready-made patterns, tokens and
 * functions to insert, and a live example. onChange runs on every edit. */
export function patternField(value, presets, onChange = () => {}, functions = [], opts = {}) {
  const exBox = h("div", { class: "org-example", "aria-live": "polite" });
  let timer = null;
  const showExample = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      if (opts.optional && !input.value.trim()) {
        setKids(exBox, h("span", { class: "hint" }, opts.emptyHint || ""));
        return;
      }
      let ex = null;
      try {
        ex = await api("POST", "/api/organize/example", { pattern: input.value, ...(opts.library ? { library: opts.library } : {}) });
      } catch { /* shown empty */ }
      setKids(exBox, !ex ? null : ex.ok
        ? [h("span", { class: "org-ex-label" }, "Example"), h("code", { dir: "auto" }, ex.single),
          h("code", { dir: "auto" }, ex.multi), h("span", { class: "hint" }, "Second line: a multi-disc album")]
        : h("span", { class: "org-ex-error" }, ex.error));
    }, 120);
  };
  // One line for a pattern, growing to fit a Picard script laid out on many (line breaks are left
  // out of the names, as in Picard).
  const input = h("textarea", { rows: "1", spellcheck: "false", autocomplete: "off", maxlength: "10000",
    autocapitalize: "off", "aria-label": opts.ariaLabel || "Pattern", class: "org-pattern",
    placeholder: opts.optional ? (opts.placeholder || "") : "" });
  input.value = value;
  const fit = () => {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight + 2, 360)}px`;
  };
  requestAnimationFrame(fit);
  const changed = () => { fit(); onChange(input.value); showExample(); };
  input.addEventListener("input", changed);
  const insert = (text) => {
    const [a, b] = [input.selectionStart ?? input.value.length, input.selectionEnd ?? input.value.length];
    input.setRangeText(text, a, b, "end");
    input.focus();
    changed();
  };
  const patterns = h("select", { "aria-label": "Start from a pattern" },
    h("option", { value: "" }, "Patterns…"),
    presets.map((p) => h("option", { value: p.pattern }, p.name)));
  patterns.addEventListener("change", () => {
    if (!patterns.value) return;
    input.value = patterns.value;
    patterns.value = "";
    changed();
  });
  showExample();
  const hasLibraries = (state.status?.music_folders || []).length > 0;
  const tokens = hasLibraries ? [["Library", "{library}"], ...ORG_TOKENS] : ORG_TOKENS;
  const el = h("div", { class: "field" },
    h("span", opts.label ? { class: "field-label", dir: "auto" } : { class: "field-label" }, opts.label || "Pattern"),
    h("div", { class: "org-pattern-row" }, input, patterns),
    h("div", { class: "org-tokens", role: "group", "aria-label": "Insert" },
      tokens.map(([label, text]) => h("button", { type: "button", class: "chip-btn", onclick: () => insert(text) }, label))),
    functionList(functions, insert),
    h("p", { class: "hint org-help" }, "{tag} inserts any tag, like {label} or {catalognumber} · {a|b} uses the first that has a value · [ … ] disappears when a tag in it is empty · / starts a folder. The extension is added for you."),
    hasLibraries ? h("p", { class: "hint org-help" }, "{library} inserts a file's library folder; files already stay inside their own library by default.") : null,
    exBox);
  return { el, input };
}

/** Settings → Library: the pattern Organize, Auto-match and the inbox all use. */
export async function patternSettings() {
  let s;
  try { s = await api("GET", "/api/organize/settings"); } catch (err) { return h("p", { class: "error-box" }, err.message); }
  let saved = s.pattern;
  const savedLibs = Object.fromEntries((s.libraries || []).map((lib) => [lib.name, lib.pattern || ""]));
  const save = h("button", { class: "btn primary", type: "button", disabled: true }, "Save");
  const reset = h("button", { class: "btn", type: "button", hidden: saved === s.default }, "Use the default");
  const libFields = [];
  const dirty = () => (field.input.value.trim() !== saved || !field.input.value.trim()
    || libFields.some(({ name, field: f }) => f.input.value.trim() !== (savedLibs[name] || "")));
  const refreshSave = () => { save.disabled = !dirty(); };
  const field = patternField(saved, s.presets, refreshSave, s.functions);
  const libBox = (s.libraries || []).length ? h("div", { class: "org-libraries" },
    h("h3", { class: "field-label sk-head" }, "Each library can have its own pattern"),
    h("p", { class: "hint" }, "Leave one empty to use the pattern above. Files stay inside their own library unless its pattern names another library or uses {library}."),
    (s.libraries || []).map((lib) => {
      const f = patternField(savedLibs[lib.name] || "", s.presets, refreshSave, s.functions, {
        library: lib.name, label: lib.name, ariaLabel: tr("Pattern for {name}", { name: lib.name }),
        optional: true, emptyHint: "Using the main pattern", placeholder: "Using the main pattern" });
      libFields.push({ name: lib.name, field: f });
      return h("div", { class: "lib-pattern" }, f.el);
    })) : null;
  save.addEventListener("click", async () => {
    save.disabled = true;
    try {
      const res = await api("PUT", "/api/organize/settings", {
        pattern: field.input.value,
        ...(libBox ? { libraries: Object.fromEntries(libFields.map(({ name, field: f }) => [name, f.input.value.trim()])) } : {}),
      });
      saved = res.pattern;
      for (const lib of res.libraries || []) savedLibs[lib.name] = lib.pattern || "";
      refreshSave();
      toast("Saved", "success");
      reset.hidden = saved === s.default;
    } catch (err) { toast(err.message, "error"); save.disabled = false; }
  });
  reset.addEventListener("click", () => { field.input.value = s.default; field.input.dispatchEvent(new Event("input")); });
  return h("div", { class: "set-pad" },
    h("p", { class: "hint set-lead" }, "How Codetta names files and folders when it moves them: Organize, Auto-match (with names and folders on) and the inbox all use this pattern."),
    field.el,
    libBox,
    h("div", { class: "set-actions" }, reset, save));
}

// ---- Artist name rules (issue #70) --------------------------------------------------------------------

const RULE_MODES = [
  ["contains", "Contains"],
  ["starts", "Starts with"],
  ["exact", "Exact"],
  ["regex", "Regex"],
];

const RULE_TARGETS = [
  ["tag", "Tag & folder"],
  ["folder", "Folder only"],
];

/** Settings → Library → Artist name rules: standardize Album Artist names without scripting. */
export async function artistRuleSettings() {
  let rules;
  try { rules = (await api("GET", "/api/artist-rules")).rules; } catch (err) { return h("p", { class: "error-box" }, err.message); }
  const list = h("div", { class: "arule-list" });
  const suggestBox = h("div", { class: "arule-suggest-box", hidden: true });
  const save = h("button", { class: "btn primary", type: "button", disabled: true }, "Save");
  const applyLib = h("button", { class: "btn", type: "button", title: "Preview and apply enabled “Tag & folder” rules across your whole library" }, "Apply to library");
  const syncApply = () => {
    const hasTag = rules.some((r) => r.on && r.target === "tag" && r.match.trim() && r.replace.trim());
    applyLib.disabled = !hasTag || !save.disabled;
  };
  const dirty = () => { save.disabled = false; syncApply(); };

  const ruleKey = (r) => `${r.mode}\0${r.match.trim().toLowerCase()}\0${r.replace.trim().toLowerCase()}\0${r.target}`;
  const addRule = (r) => {
    const existing = new Set(rules.map(ruleKey));
    const item = { match: r.match || "", replace: r.replace || "", mode: r.mode || "contains", target: r.target || "tag", on: r.on !== false };
    if (item.match && existing.has(ruleKey(item))) return false;
    rules.push(item);
    return true;
  };

  const selectOf = (opts, val, label, cls, onChange) => h("select", { class: cls, "aria-label": label, onchange: (e) => onChange(e.target.value) },
    opts.map(([v, text]) => h("option", { value: v, selected: v === val }, text)));

  const draw = () => {
    setKids(list, rules.length ? rules.map((it, i) => {
      const mode = selectOf(RULE_MODES, it.mode, "Match mode", "arule-mode", (v) => { it.mode = v; dirty(); });
      const match = h("input", { type: "text", class: "arule-match", value: it.match, placeholder: "Bob Seger or .38 Special",
        "aria-label": "Match album artist", maxlength: "200", dir: "auto",
        oninput: (e) => { it.match = e.target.value; dirty(); } });
      const rep = h("input", { type: "text", class: "arule-replace", value: it.replace, placeholder: "Standardized name",
        "aria-label": "Replace with", maxlength: "200", dir: "auto",
        oninput: (e) => { it.replace = e.target.value; dirty(); } });
      const target = selectOf(RULE_TARGETS, it.target, "Apply to", "arule-target", (v) => { it.target = v; dirty(); });
      const on = h("input", { type: "checkbox", role: "switch", checked: it.on, "aria-label": `Enable rule ${i + 1}`,
        onchange: (e) => { it.on = e.target.checked; dirty(); } });
      return h("div", { class: "arule-item" },
        h("div", { class: "arule-fields" }, mode, match, h("span", { class: "arule-arrow", "aria-hidden": "true" }, "→"), rep),
        h("div", { class: "arule-controls" }, target, h("label", { class: "tagger-on", title: "On" }, on),
          h("button", { class: "icon-btn", type: "button", "aria-label": "Remove this rule", title: "Remove",
            onclick: () => { rules.splice(i, 1); draw(); dirty(); } }, icon("trash"))));
    }) : h("p", { class: "hint" }, "None yet. Add a rule, find similar artists in your library, or import a Picard script."));
    syncApply();
  };
  draw();

  const add = h("button", { class: "btn", type: "button", onclick: () => {
    rules.push({ match: "", replace: "", mode: "contains", target: "tag", on: true });
    draw(); dirty();
    list.lastChild?.querySelector(".arule-match")?.focus();
  } }, icon("plus"), "Add rule");

  const suggestBtn = h("button", { class: "btn", type: "button" }, icon("spark"), "Find similar artists");
  suggestBtn.addEventListener("click", async () => {
    suggestBtn.disabled = true;
    try {
      const d = await api("GET", "/api/artist-rules/suggest");
      const items = d.suggestions || [];
      if (!items.length) {
        suggestBox.hidden = true;
        toast("No similar album artists found in your library.");
        return;
      }
      const renderSuggestions = () => {
        if (!items.length) { suggestBox.hidden = true; return; }
        setKids(suggestBox,
          h("div", { class: "arule-suggest-head" },
            h("strong", {}, tr("Found {items} to tidy", { items: plural(items.length, "rule") })),
            h("div", { class: "arule-suggest-acts" },
              h("button", { class: "btn small", type: "button", onclick: () => {
                let added = 0;
                for (const s of items) { if (addRule(s)) added++; }
                items.length = 0;
                suggestBox.hidden = true;
                draw();
                if (added) { dirty(); toast(tr("Added {items}. Save to keep them.", { items: plural(added, "rule") }), "success"); }
              } }, "Add all"),
              h("button", { class: "link-btn", type: "button", onclick: () => { suggestBox.hidden = true; } }, "Hide"))),
          h("ul", { class: "arule-suggest-list" }, items.map((s, idx) => h("li", { class: "arule-suggest-row" },
            h("div", { class: "arule-suggest-info" },
              h("span", { class: "arule-suggest-names", dir: "auto" },
                s.matches.slice(0, 3).join(", "), s.matches.length > 3 ? ` +${s.matches.length - 3}` : "",
                " → ", h("strong", {}, s.replace)),
              h("span", { class: "hint" }, `${s.reason === "spelling" ? "Spelling variant" : "Group with base artist"} · ${plural(s.albums, "album")}`)),
            h("button", { class: "btn small", type: "button", onclick: () => {
              const ok = addRule(s);
              items.splice(idx, 1);
              draw();
              if (ok) dirty();
              renderSuggestions();
            } }, "Add")))));
        suggestBox.hidden = false;
      };
      renderSuggestions();
    } catch (err) { toast(err.message, "error"); }
    finally { suggestBtn.disabled = false; }
  });

  const importBtn = h("button", { class: "btn", type: "button" }, icon("code"), "Import Picard script");
  importBtn.addEventListener("click", async () => {
    const area = h("textarea", { class: "tagger-script", rows: "8", spellcheck: "false", autocapitalize: "off",
      placeholder: "$if($rsearch(%albumartist%,.*Bob Seger.*),$set(_folder_artist,Bob Seger))\n$if($rsearch(%albumartist%,^\\.38 Special),$set(albumartist,38 Special))" });
    const ok = await ask({
      title: "Import Picard artist script",
      message: "Paste $if($rsearch(%albumartist%,…),$set(…)) lines from Picard. Simple patterns become Contains / Starts with rules; complex ones stay Regex. $set(_folder_artist,…) imports as Folder only; $set(albumartist,…) imports as Tag & folder.",
      details: area,
      confirmLabel: "Import rules",
    });
    if (!ok || !area.value.trim()) return;
    try {
      const d = await api("POST", "/api/artist-rules/import", { script: area.value });
      if (!d.rules.length) { toast("No $if(...%albumartist%...,$set(...)) rules found in that script.", "error"); return; }
      let added = 0;
      for (const r of d.rules) { if (addRule(r)) added++; }
      draw();
      if (added) dirty();
      const note = d.skipped ? tr("Imported {items} ({skipped} skipped). Save to keep them.", { items: plural(added, "rule"), skipped: d.skipped })
        : tr("Imported {items}. Save to keep them.", { items: plural(added, "rule") });
      toast(added ? note : "All of those rules are already in your list.", added ? "success" : "info");
    } catch (err) { toast(err.message, "error"); }
  });

  applyLib.addEventListener("click", () => runArtistRules({ folder: "", recursive: true }, "your library"));

  save.addEventListener("click", async () => {
    save.disabled = true;
    try {
      rules = (await api("PUT", "/api/artist-rules", { rules })).rules;
      draw();
      toast("Saved", "success");
    } catch (err) { toast(err.message, "error"); save.disabled = false; syncApply(); }
  });

  return h("div", { class: "set-pad" },
    h("p", { class: "hint set-lead" }, "Standardize Album Artist spellings or group solo and band releases together without scripting. First matching rule wins. “Tag & folder” updates the Album Artist tag on every match, Organize and run; “Folder only” groups folders when organizing without changing audio tags."),
    list,
    suggestBox,
    h("div", { class: "set-actions arule-actions" }, add, suggestBtn, importBtn, applyLib, save));
}

/** Run enabled “Tag & folder” artist name rules on a folder, selection or library: preview first, then write (one undo). */
export async function runArtistRules(target, label) {
  let d;
  try { d = await api("POST", "/api/artist-rules/run", { ...target, dry_run: true }); } catch (err) { toast(err.message, "error"); return; }
  if (!d.changes.length) { toast(d.errors.length ? d.errors[0].error : "Your artist name rules change nothing here."); return; }
  const details = h("div", { class: "tagger-preview" }, d.changes.slice(0, 30).map((c) => h("div", { class: "preview-item" },
    h("div", { class: "name", translate: "no" }, c.path.split("/").pop()),
    h("div", { class: "changes" }, h("b", {}, "albumartist"), `: ${c.old.join("; ")} → ${c.new.join("; ")}`))),
  d.changes.length > 30 ? h("p", { class: "hint" }, `…and ${d.changes.length - 30} more`) : null);
  const ok = await ask({
    title: "Run artist rules",
    message: tr("{songs} in {where} will change.", { songs: plural(d.changes.length, "song"), where: label }),
    details,
    confirmLabel: tr("Write to {songs}", { songs: plural(d.changes.length, "song") }),
  });
  if (!ok) return;
  try {
    const r = await api("POST", "/api/artist-rules/run", { ...target, dry_run: false });
    toast(r.errors.length ? `Changed ${plural(r.changed, "song")}; ${r.errors.length} couldn't be: ${r.errors[0].error}`
      : `Changed ${plural(r.changed, "song")}. Activity can undo it.`, r.errors.length ? "error" : "success");
    refreshActivity();
    folderCache.clear();
    await loadFolder(state.path, { keepScroll: true });
  } catch (err) { toast(err.message, "error"); }
}

// ---- Tagger scripts (Picard's, issue #40) -------------------------------------------------------------

/** Settings → Library → Tagger scripts: pasted as they are, each on or off, in the order they run. */
export async function taggerSettings() {
  let scripts;
  try { scripts = (await api("GET", "/api/tagger-scripts")).scripts; } catch (err) { return h("p", { class: "error-box" }, err.message); }
  const list = h("div", { class: "tagger-list" });
  const save = h("button", { class: "btn primary", type: "button", disabled: true }, "Save");
  const dirty = () => { save.disabled = false; };
  const draw = () => setKids(list, scripts.length ? scripts.map((it, i) => {
    const name = h("input", { type: "text", value: it.name, placeholder: `Script ${i + 1}`, "aria-label": "Script name", maxlength: "80",
      oninput: (e) => { it.name = e.target.value; dirty(); } });
    const on = h("input", { type: "checkbox", role: "switch", checked: it.on, "aria-label": `Run ${it.name || `script ${i + 1}`}`,
      onchange: (e) => { it.on = e.target.checked; dirty(); } });
    const text = h("textarea", { class: "tagger-script", rows: "4", spellcheck: "false", autocapitalize: "off", "aria-label": "Script",
      placeholder: "$set(source,$if2(%source%,SLSK))", oninput: (e) => { it.script = e.target.value; dirty(); } }, it.script);
    return h("div", { class: "tagger-item" },
      h("div", { class: "tagger-row" }, name, h("label", { class: "tagger-on", title: "On" }, on),
        h("button", { class: "icon-btn", type: "button", "aria-label": "Remove this script", title: "Remove",
          onclick: () => { scripts.splice(i, 1); draw(); dirty(); } }, icon("trash"))),
      text);
  }) : h("p", { class: "hint" }, "None yet."));
  draw();
  const add = h("button", { class: "btn", type: "button", onclick: () => { scripts.push({ name: "", script: "", on: true }); draw(); list.lastChild.querySelector("textarea")?.focus(); } },
    icon("plus"), "Add a script");
  save.addEventListener("click", async () => {
    save.disabled = true;
    try { scripts = (await api("PUT", "/api/tagger-scripts", { scripts })).scripts; draw(); toast("Saved", "success"); }
    catch (err) { toast(err.message, "error"); save.disabled = false; }
  });
  return h("div", { class: "set-pad" },
    h("p", { class: "hint set-lead" }, "Picard's tagger scripts, pasted as they are. The ones that are on run on each song before your naming pattern, so their %_name% values and $set_a/$get_a work in it. To write what they change into the files, use Run tagger scripts in a folder's ⋯ menu (you see every change first)."),
    list, h("div", { class: "set-actions" }, add, save));
}

/** Settings → Library → After every match: Actions that run by themselves whenever an album is matched
 *  (Match on MusicBrainz, the Inbox, Auto-match), in the same write and the same undo as the match. */
export async function autoActionSettings() {
  let d;
  try { d = await api("GET", "/api/auto-actions"); } catch (err) { return h("p", { class: "error-box" }, err.message); }
  const chosen = new Set(d.chosen);
  const save = async () => {
    try { await api("PUT", "/api/auto-actions", { actions: d.actions.map((a) => a.id).filter((id) => chosen.has(id)) }); }
    catch (err) { toast(err.message, "error"); }
  };
  return h("div", { class: "set-pad" },
    h("p", { class: "hint set-lead" }, "Actions that run by themselves every time an album is matched: Match on MusicBrainz, the Inbox (Import and match too) and Auto-match. What they change shows in the match's review and is undone with it."),
    h("div", { class: "auto-actions" }, d.actions.map((a) => h("label", { class: "check auto-action" },
      h("input", { type: "checkbox", checked: chosen.has(a.id), onchange: (e) => { (e.target.checked ? chosen.add : chosen.delete).call(chosen, a.id); save(); } }),
      h("span", { class: "auto-action-text" }, h("strong", {}, a.label), h("span", { class: "hint" }, a.description))))));
}

/** Run tagger scripts on a folder or songs: what changes first, then written (one undo). */
export async function runTaggerScripts(target, label) {
  let d;
  if (target.recursive) target = { ...target, start: 0 }; // a whole library: the server hands it out in parts
  const looking = jobNote("Looking… {done} of {total} songs");
  try { d = await apiInParts("POST", "/api/tagger-scripts/run", { ...target, dry_run: true }, { progress: looking.progress }); } catch (err) { toast(err.message, "error"); return; } finally { looking.end(); }
  if (!d.changes.length) { toast(d.errors.length ? d.errors[0].error : "The tagger scripts change nothing here."); return; }
  const show = (v) => (v === null ? "(removed)" : v.join("; "));
  const details = h("div", { class: "tagger-preview" }, d.changes.slice(0, 30).map((c) => h("div", { class: "preview-item" },
    h("div", { class: "name", translate: "no" }, c.path.split("/").pop()),
    h("div", { class: "changes" }, Object.entries(c.changes).flatMap(([k, v], i) => [i ? ", " : "", h("b", {}, k), ` → ${show(v)}`])))),
  d.changes.length > 30 ? h("p", { class: "hint" }, `…and ${d.changes.length - 30} more`) : null);
  const ok = await ask({ title: "Run tagger scripts", message: tr("{songs} in {where} will change.", { songs: plural(d.changes.length, "song"), where: label }),
    details, confirmLabel: tr("Write to {songs}", { songs: plural(d.changes.length, "song") }) });
  if (!ok) return;
  const writing = jobNote("Writing… {done} of {total}");
  try {
    const r = await apiInParts("POST", "/api/tagger-scripts/run", { ...target, dry_run: false }, { progress: writing.progress });
    toast(r.errors.length ? `Changed ${plural(r.changed, "song")}; ${r.errors.length} couldn't be: ${r.errors[0].error}`
      : `Changed ${plural(r.changed, "song")}. Activity can undo it.`, r.errors.length ? "error" : "success");
    refreshActivity();
    folderCache.clear();
    await loadFolder(state.path, { keepScroll: true });
  } catch (err) { toast(err.message, "error"); } finally { writing.end(); }
}

function orgPreview(delay = 300) {
  clearTimeout(org.timer);
  const token = ++org.token;
  const body = { ...orgTarget().body, ...(org.custom ? { pattern: org.pattern } : {}) };
  const go = $("#org-go");
  if (go) go.disabled = true;
  org.timer = setTimeout(async () => {
    try {
      const res = await api("POST", "/api/organize/preview", body);
      if (token !== org.token) return;
      org.preview = res;
      org.body = { ...body, ...(res.pattern_revision ? { pattern_revision: res.pattern_revision } : {}) };
      org.error = null;
    } catch (err) {
      if (token !== org.token) return;
      org.preview = null;
      org.error = err.message;
    }
    renderOrganizePreview();
  }, delay);
}

function renderOrganize() {
  const target = orgTarget();
  const field = patternField(org.pattern, org.settings.presets, (v) => { org.pattern = v; orgPreview(); }, org.settings.functions);
  field.input.id = "org-pattern";
  const custom = h("div", { hidden: !org.custom }, field.el,
    h("label", { class: "check" },
      h("input", { type: "checkbox", checked: org.remember, onchange: (e) => { org.remember = e.target.checked; } }),
      "Save as the main pattern"));
  setKids($("#organize-body"),
    h("p", { class: "mb-lead" }, `Rename and move the audio files in ${target.label} into folders from their tags. You'll see every move first, nothing is ever overwritten, and it can all be undone.`),
    h("p", { class: "hint" }, "Organize uses the saved pattern for each library unless you choose a custom pattern."),
    h("label", { class: "check" },
      h("input", { type: "checkbox", checked: org.custom, onchange: (e) => {
        org.custom = e.target.checked;
        custom.hidden = !org.custom;
        if (org.custom) field.input.focus();
        orgPreview(0);
      } }), "Use one custom pattern for this run"),
    custom,
    h("button", { class: "link-btn org-settings-link", type: "button", onclick: () => { closeDialog($("#organize-dialog")); openSettings("library", "set-pattern"); } },
      "Change the pattern Codetta uses by default in Settings"),
    target.folder && state.folder?.folders.length ? h("label", { class: "check" },
      h("input", { type: "checkbox", checked: org.recursive, onchange: (e) => { org.recursive = e.target.checked; orgPreview(0); } }),
      " Include subfolders") : null,
    h("div", { class: "preview", id: "org-preview", "aria-live": "polite" }, h("p", { class: "loading" }, "Working out where everything goes…")));
  setKids($("#organize-foot"),
    h("span", { class: "spacer" }),
    h("button", { class: "btn", type: "button", "data-close": true }, "Cancel"),
    h("button", { class: "btn primary", type: "button", id: "org-go", disabled: true, onclick: orgApply }, "Move"));
}

function renderOrganizePreview() {
  const box = $("#org-preview");
  const go = $("#org-go");
  if (!box) return;
  if (org.error) {
    setKids(box, h("div", { class: "error-box" }, org.error));
    go.disabled = true;
    go.textContent = "Move";
    return;
  }
  const p = org.preview;
  const c = p.counts;
  const moving = p.moves.filter((m) => m.status === "move");
  const problems = p.moves.filter((m) => m.status === "conflict" || m.status === "error");
  const kept = p.moves.filter((m) => m.status === "keep");
  const byLidarr = p.moves.filter((m) => m.status === "lidarr");
  const summary = [];
  if (moving.length) summary.push(moving.length === 1 ? "1 file will move." : `${plural(moving.length, "file")} will move.`);
  if (moving.length && p.extras) summary.push(p.extras === 1 ? "1 other file comes along (cover, lyrics, booklet…)."
    : `${plural(p.extras, "other file")} come along (cover, lyrics, booklet…).`);
  if (!moving.length) summary.push(c.same ? "Everything is already where this pattern puts it." : "Nothing to move.");
  if (c.same && moving.length) summary.push(`${plural(c.same, "file")} already in place.`);
  if (problems.length) summary.push(problems.length === 1 ? "1 file can't move (see below)." : `${plural(problems.length, "file")} can't move (see below).`);
  if (kept.length) summary.push(kept.length === 1 ? "1 file stays where it is: not enough tags to place it (find its details first)."
    : `${plural(kept.length, "file")} stay where they are: not enough tags to place them (find their details first).`);
  if (p.retag) summary.push(p.retag === 1 ? "Your tagger scripts also change 1 song's tags: that's written too."
    : tr("Your tagger scripts also change the tags of {songs}: that's written too.", { songs: plural(p.retag, "song") }));
  if (byLidarr.length) summary.push(byLidarr.length === 1 ? "1 file stays where it is: Lidarr names the files in its folders (Settings → Connections → Lidarr)."
    : `${plural(byLidarr.length, "file")} stay where they are: Lidarr names the files in its folders (Settings → Connections → Lidarr).`);
  const unknown = moving.filter((m) => /(^|\/)Unknown (Artist|Album)\//.test(m.dst)).length;
  const warn = unknown ? h("p", { class: "org-warn" }, unknown === 1
    ? "1 file has no artist or album tag, so it would go to “Unknown Artist” / “Unknown Album”. Tag it first (Match on MusicBrainz can help), or move it anyway."
    : `${plural(unknown, "file")} have no artist or album tag, so they would go to “Unknown Artist” / “Unknown Album”. Tag them first (Match on MusicBrainz can help), or move them anyway.`) : null;
  const row = (m) => h("div", { class: `org-move ${m.status}` },
    h("div", { class: "org-from", dir: "auto" }, m.src),
    h("div", { class: "org-to", dir: "auto" }, ["error", "keep", "lidarr"].includes(m.status) ? "" : ["→ ", m.dst]),
    m.reason ? h("div", { class: "note" }, m.reason) : null,
    m.companions.length ? h("div", { class: "note" }, `+ ${m.companions.map((x) => x.src.split("/").pop()).join(", ")}`) : null);
  const shown = [...problems, ...kept, ...byLidarr, ...moving].slice(0, 300);
  setKids(box,
    h("p", { class: "preview-summary" }, sentences(summary)),
    warn,
    shown.length ? h("div", { class: "org-list" }, shown.map(row)) : null,
    shown.length < problems.length + kept.length + moving.length ? h("p", { class: "hint" }, `…and ${problems.length + kept.length + moving.length - shown.length} more`) : null);
  go.disabled = !moving.length && !p.retag;
  go.textContent = moving.length ? `Move ${plural(moving.length, "file")}` : p.retag ? "Update tags" : "Move";
}

async function orgApply() {
  const go = $("#org-go");
  if (go.disabled) return;
  const body = org.body;
  go.disabled = true;
  go.textContent = "Moving…";
  try {
    if (org.remember && body.pattern !== undefined && body.pattern !== org.settings.pattern) {
      try { await api("PUT", "/api/organize/settings", { pattern: body.pattern }); } catch { /* still organize */ }
    }
    const res = await api("POST", "/api/organize/apply", body);
    closeDialog($("#organize-dialog"));
    const failed = res.results.filter((r) => !r.ok);
    if (failed.length) toast(`Moved ${plural(res.moved, "file")}; ${failed.length} couldn't move: ${failed[0].error}`, "error");
    else if (!res.moved && res.retagged) toast(tr("Updated the tags of {songs}. Undo is in Activity.", { songs: plural(res.retagged, "song") }), "success");
    else toast(`Organized ${plural(res.moved, "file")}. Undo is in Activity.`, "success");
    state.selected.clear();
    renderSelectionBar();
    folderCache.clear(); folderCovers.clear();
    refreshActivity();
    // If this folder was emptied by the move, go to where the music went.
    const first = res.results.find((r) => r.ok);
    try {
      await api("GET", `/api/browse?path=${encodeURIComponent(state.path)}`);
      await loadFolder(state.path, { keepScroll: true });
    } catch {
      navigate(first ? first.dst.split("/").slice(0, -1).join("/") : "");
    }
  } catch (err) {
    toast(err.message, "error");
    orgPreview(0);
  }
}
