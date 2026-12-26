// Stats: your listening in numbers (Your music → Stats). Totals, plays over time, your top artists,
// songs, albums and genres, when you listen, and bringing in a ListenBrainz history from before Codetta.
// The server works it all out from the play history it keeps (core/stats.py); nothing leaves it.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { ask, fitCover, h, icon, setKids, working } from "./dom.js";
import { api } from "./api.js";
import { THUMB, TILE, els, plural, state, toast } from "./state.js";
import { SEARCH, YOURS, folderCache, hashFor, loadFolder } from "./browse.js";
import { togglePlay } from "./player.js";
import { currentLanguage, t as tr } from "./i18n.js";
import { artistAvatar } from "./artists.js";
import { openSettings } from "./settings.js";
import { wrappedLink } from "./wrapped.js";

const statsKey = () => `${YOURS}stats`; // a function: YOURS isn't there yet while modules load
const PERIOD_KEY = "codetta-stats-period";
const PERIODS = [["week", "Week"], ["month", "Month"], ["year", "Year"], ["all", "All time"]];
const BEFORE = { week: "vs the week before", month: "vs the 30 days before", year: "vs the year before" };
const SPAN = { week: "The last 7 days", month: "The last 30 days", year: "The last 12 months, month by month", all: "Since your first play" };

/** Week, month, year or all time: this browser remembers which. */
export function statsPeriod() {
  try {
    const v = localStorage.getItem(PERIOD_KEY);
    if (PERIODS.some(([id]) => id === v)) return v;
  } catch { /* private mode */ }
  return "month";
}

function reload() {
  folderCache.delete(statsKey());
  if (state.path === statsKey()) loadFolder(statsKey(), { keepScroll: true });
}

function setPeriod(v) {
  try { localStorage.setItem(PERIOD_KEY, v); } catch { /* private mode */ }
  reload();
}

/** What the page asks the server: the period, and this browser's clock (so "11 pm" and "Monday" are yours). */
export const statsQuery = () => `/api/stats?period=${statsPeriod()}&tz=${-new Date().getTimezoneOffset()}`;

const num = (n) => Number(n || 0).toLocaleString(currentLanguage());
const fmtDate = (d, opts) => new Intl.DateTimeFormat(currentLanguage(), { timeZone: "UTC", ...opts }).format(d);
const isoDate = (s) => new Date(`${s}T00:00:00Z`);

/** "45 min", "6 h 20 min", "312 h". */
function listened(minutes) {
  if (minutes < 60) return `${minutes} min`;
  const hrs = Math.floor(minutes / 60);
  return hrs >= 100 ? `${num(hrs)} h` : `${hrs} h ${minutes % 60} min`;
}

export function statsHead(f) {
  const now = f.yours.stats.period;
  return h("div", { class: "yours-head st-head" },
    h("h1", {}, "Stats"),
    h("p", {}, "Your listening in numbers. Worked out on your own server, for your eyes only."),
    wrappedLink(f.yours.stats.wrapped),
    h("div", { class: "order-toggle st-periods", role: "group", "aria-label": "Show your listening for" },
      PERIODS.map(([id, label]) => h("button", { type: "button", "aria-pressed": String(now === id),
        onclick: () => { if (now !== id) setPeriod(id); } }, label))));
}

// ---- The four numbers at the top ---------------------------------------------------------------------

function tile(label, value, sub) {
  return h("div", { class: "st-tile" }, h("span", { class: "st-tile-label" }, label),
    h("span", { class: "st-tile-value", translate: "no" }, value), h("span", { class: "st-tile-sub" }, sub));
}

/** Plays against the same stretch of time just before: an arrow and a percentage, never a colour (more
 * music isn't "good", less isn't "bad"). */
function change(s) {
  const prev = s.previous?.plays || 0;
  if (!s.previous) return SPAN.all;
  if (!prev) return s.totals.plays ? "Nothing in the time before" : SPAN[s.period];
  const pct = Math.round(((s.totals.plays - prev) / prev) * 100);
  if (!pct) return [h("span", { class: "st-delta" }, "＝"), " ", h("span", {}, BEFORE[s.period])];
  return [h("span", { class: "st-delta", translate: "no" }, `${pct > 0 ? "▲" : "▼"} ${num(Math.abs(pct))}%`), " ", h("span", {}, BEFORE[s.period])];
}

function tiles(s) {
  const t = s.totals;
  return h("div", { class: "st-tiles" },
    tile("Plays", num(t.plays), change(s)),
    tile("Time listened", listened(t.minutes), t.days ? tr("Music on {x}", { x: plural(t.days, "day") }) : "No music yet"),
    tile("Songs", num(t.songs), [plural(t.artists, "artist"), plural(t.albums, "album")].join(" · ")),
    tile("Day streak", num(s.streak.current), tr("Longest: {x}", { x: plural(s.streak.longest, "day") })));
}

// ---- Column charts: plays over time, by hour, by day of the week ---------------------------------------

/** A round number at or above ``max`` that halves cleanly (the axis shows it, its half and 0). */
function axisTop(max) {
  for (let scale = 1; scale < 1e9; scale *= 10) {
    for (const step of [2, 4, 6, 10]) if (step * scale >= max) return step * scale;
  }
  return max;
}

/** ``points``: [{ v, tick, tip }]: the value, the label under the column ("" for none) and the
 * tooltip's own words. ``peak`` (an index) is drawn in full colour and the rest quieter. */
function columns(points, { label, peak = -1 }) {
  const top = axisTop(Math.max(1, ...points.map((p) => p.v)));
  const tip = h("div", { class: "st-tip", hidden: true, translate: "no" });
  const cols = h("div", { class: "st-cols" }, points.map((p, i) => {
    const bar = h("span", { class: "st-bar" });
    bar.style.setProperty("--v", String(p.v / top)); // through the CSSOM: the page's CSP refuses style attributes
    return h("div", { class: `st-col${p.v ? "" : " zero"}${peak < 0 || i === peak ? "" : " quiet"}`, dataset: { i: String(i) } }, bar);
  }));
  const plot = h("div", { class: "st-plot" }, h("span", { class: "st-line st-line-top" }), h("span", { class: "st-line st-line-mid" }), cols, tip);
  const grid = `repeat(${points.length}, minmax(0, 1fr))`;
  cols.style.setProperty("grid-template-columns", grid);
  const show = (e) => {
    const col = e.target.closest?.(".st-col");
    if (!col) { tip.hidden = true; return; }
    const p = points[Number(col.dataset.i)];
    setKids(tip, h("strong", {}, plural(p.v, "play")), h("span", {}, p.tip));
    tip.hidden = false;
    const half = tip.offsetWidth / 2;
    const x = Math.min(Math.max(col.offsetLeft + col.offsetWidth / 2, half), plot.clientWidth - half);
    tip.style.setProperty("left", `${x}px`);
    for (const c of cols.children) c.classList.toggle("on", c === col);
  };
  const hide = () => { tip.hidden = true; for (const c of cols.children) c.classList.remove("on"); };
  plot.addEventListener("pointermove", show);
  plot.addEventListener("pointerdown", show);
  plot.addEventListener("pointerleave", hide);
  const last = points.length - 1;
  const edges = points.length > 12; // narrow columns: the first and last labels stay inside the chart
  const x = h("div", { class: "st-x", "aria-hidden": "true" }, points.map((p, i) => h("span",
    { class: `st-tick${!edges ? "" : i === 0 ? " first" : i === last ? " last" : ""}` }, p.tick ? h("span", { translate: "no" }, p.tick) : null)));
  x.style.setProperty("grid-template-columns", grid);
  const y = h("div", { class: "st-y", "aria-hidden": "true", translate: "no" }, h("span", { class: "st-y-size" }, num(top)),
    h("span", { class: "st-y-top" }, num(top)), h("span", { class: "st-y-mid" }, num(top / 2)), h("span", { class: "st-y-zero" }, "0"));
  return h("figure", { class: "st-chart", role: "img", "aria-label": label }, y, plot, x);
}

/** Which columns get a label under them: all of a few, every other one of a dozen, about six of many,
 * counted back from the newest so today is always named. */
function ticked(n, i) {
  const step = n <= 8 ? 1 : n <= 14 ? 2 : n <= 31 ? 5 : Math.ceil(n / 6);
  return (n - 1 - i) % step === 0;
}

function timelineChart(s) {
  let pts = s.timeline.points.map((p) => ({ d: isoDate(p.date), v: p.plays }));
  let unit = s.timeline.unit;
  if (unit === "month" && pts.length > 36) { // many years: a column a year
    const years = new Map();
    for (const p of pts) years.set(p.d.getUTCFullYear(), (years.get(p.d.getUTCFullYear()) || 0) + p.v);
    pts = [...years].map(([year, v]) => ({ d: new Date(Date.UTC(year, 0, 1)), v }));
    unit = "year";
  }
  const n = pts.length;
  const short = (d) => (unit === "year" ? String(d.getUTCFullYear())
    : unit === "month" ? fmtDate(d, { month: "short" })
    : s.period === "week" ? fmtDate(d, { weekday: "short" }) : fmtDate(d, { day: "numeric", month: "short" }));
  const long = (d) => (unit === "year" ? String(d.getUTCFullYear())
    : unit === "month" ? fmtDate(d, { month: "long", year: "numeric" })
    : fmtDate(d, { weekday: "long", day: "numeric", month: "long" }));
  const best = pts.reduce((a, p) => (p.v > a.v ? p : a), pts[0]);
  return columns(pts.map((p, i) => ({ v: p.v, tick: ticked(n, i) ? short(p.d) : "", tip: long(p.d) })),
    { label: best?.v ? tr("Plays over time. The most: {x}, {y}.", { x: plural(best.v, "play"), y: long(best.d) }) : tr("Plays over time") });
}

const hourName = (hr) => fmtDate(new Date(Date.UTC(2024, 0, 1, hr)), { hour: "numeric" });
const dayName = (i, weekday = "long") => fmtDate(new Date(Date.UTC(2024, 0, 1 + i)), { weekday }); // 1 January 2024 was a Monday

function clock(s) {
  const hours = columns(s.hours.map((v, hr) => ({ v, tick: hr % 6 === 0 ? hourName(hr) : "", tip: `${hourName(hr)} – ${hourName((hr + 1) % 24)}` })),
    { peak: s.peak_hour ?? -1, label: tr("Plays by hour of the day") });
  const days = columns(s.weekdays.map((v, i) => ({ v, tick: dayName(i, "short"), tip: dayName(i) })),
    { peak: s.peak_day ?? -1, label: tr("Plays by day of the week") });
  const part = (title, busiest, chart) => h("div", { class: "st-part" },
    h("h3", {}, title), h("p", { class: "yours-sec-sub" }, busiest == null ? " " : tr("Busiest: {x}", { x: busiest })), chart);
  return h("section", { class: "yours-sec" },
    h("div", { class: "yours-sec-head" }, h("h2", {}, "When you listen")),
    h("div", { class: "st-two" },
      part("By hour", s.peak_hour == null ? null : hourName(s.peak_hour), hours),
      part("By day of the week", s.peak_day == null ? null : dayName(s.peak_day), days)));
}

// ---- Top artists, songs, albums and genres ------------------------------------------------------------

const art = (cover, size = THUMB) => (cover ? fitCover(h("img", { alt: "", loading: "lazy", decoding: "async",
  src: `/api/art?path=${encodeURIComponent(cover.path)}${cover.hash ? `&v=${cover.hash}` : ""}&size=${size}`,
  onerror: (e) => e.currentTarget.replaceWith(icon("note")) })) : icon("note"));

/** A thin line along the bottom of a row: this one's plays against the list's first. */
function meter(plays, most) {
  const m = h("span", { class: "st-meter", "aria-hidden": "true" });
  m.style.setProperty("--v", String(most ? plays / most : 0));
  return m;
}

const rank = (i) => h("span", { class: "st-rank", translate: "no", "aria-hidden": "true" }, String(i + 1));
const count = (n) => h("span", { class: "st-count" }, plural(n, "play"));

function artistRow(a, i, most) {
  const href = a.folder ? hashFor(a.folder) : hashFor(`${SEARCH}artist: ${a.name.replace(/[,;]/g, " ").replace(/\s+/g, " ").trim()}`);
  return h("a", { class: "yours-row st-row", href }, rank(i),
    h("span", { class: "yours-thumb st-round" }, artistAvatar({ name: a.name, folder: a.folder }, 44)),
    h("span", { class: "yours-row-text" }, h("span", { class: "yours-row-name", dir: "auto", translate: "no" }, a.name),
      h("span", { class: "yours-row-meta" }, a.new ? h("span", { class: "st-new" }, "New to you") : listened(a.minutes))),
    count(a.plays), meter(a.plays, most));
}

function songRow(x, i, most, list) {
  return h("button", { class: "yours-row yours-song st-row", type: "button", "data-path": x.path, onclick: () => togglePlay(x.track, list) }, rank(i),
    h("span", { class: "yours-thumb" }, art(x.cover), h("span", { class: "yours-play" }, icon("play"))),
    h("span", { class: "yours-row-text" }, h("span", { class: "yours-row-name", dir: "auto", translate: "no" }, x.title),
      h("span", { class: "yours-row-meta", dir: "auto", translate: "no" }, [x.artist, x.album].filter(Boolean).join(" · "))),
    count(x.plays), meter(x.plays, most));
}

const albumCard = (a) => h("a", { class: "folder yours-card", href: a.id ? hashFor(`${YOURS}album:${a.id}`) : hashFor(a.folder), "data-path": a.folder,
  title: [a.name, a.artist].filter(Boolean).join(" · ") },
  h("span", { class: "folder-cover" }, art(a.cover, TILE)),
  h("span", { class: "folder-text" }, h("span", { class: "folder-name", dir: "auto", translate: "no" }, a.name),
    h("span", { class: "folder-meta" }, plural(a.plays, "play"))));

/** Names with a bar each, the longest first: genres, and the apps you played with. */
function bars(items, link) {
  const most = Math.max(1, ...items.map((x) => x.plays));
  return h("div", { class: "st-bars" }, items.map((x) => {
    const fill = h("span", { class: "st-hbar-fill" });
    fill.style.setProperty("--v", String(x.plays / most));
    const name = link ? h("a", { class: "st-hbar-name", href: link(x), dir: "auto", translate: "no" }, x.name)
      : h("span", { class: "st-hbar-name", dir: "auto", translate: "no" }, x.name);
    return h("div", { class: "st-hbar" }, name, h("span", { class: "st-hbar-track", "aria-hidden": "true" }, fill), count(x.plays));
  }));
}

const sec = (title, sub, ...body) => h("section", { class: "yours-sec" },
  h("div", { class: "yours-sec-head" }, h("h2", {}, title)), sub ? h("p", { class: "yours-sec-sub" }, sub) : null, body);

function tops(s) {
  const songs = s.top_songs.map((x) => x.track);
  const newcomers = s.totals.new_artists;
  return [
    h("div", { class: "st-two" },
      sec("Top artists", newcomers ? tr("{x} new to you", { x: plural(newcomers, "artist") }) : "Everyone on a song counts",
        h("div", { class: "yours-rows" }, s.top_artists.map((a, i) => artistRow(a, i, s.top_artists[0].plays)))),
      sec("Top songs", "Tap one to play it",
        h("div", { class: "yours-rows" }, s.top_songs.map((x, i) => songRow(x, i, s.top_songs[0].plays, songs))))),
    s.top_albums.length ? sec("Top albums", null, h("div", { class: "yours-shelf" }, s.top_albums.map(albumCard))) : null,
  ];
}

function tastes(s) {
  const genres = s.top_genres.length ? sec("Top genres", null, bars(s.top_genres, (g) => hashFor(`${YOURS}genre:${g.name}`))) : null;
  const apps = s.clients.length > 1 ? sec("Played with", "Codetta's own player, and the music apps connected to it", bars(s.clients)) : null;
  return genres && apps ? h("div", { class: "st-two" }, genres, apps) : genres || apps;
}

// ---- Bringing in a ListenBrainz or Last.fm history ------------------------------------------------------

// What differs between the two: the API's own part of the answer, and the words.
const SOURCES = {
  listenbrainz: {
    title: "ListenBrainz history",
    part: (d) => d,
    askTitle: "Take your ListenBrainz history back out?",
    askText: "{x} brought in from ListenBrainz leave Stats and your mixes. Plays Codetta counted itself stay, and nothing changes on ListenBrainz.",
    inHistory: "{x} from ListenBrainz are in your history.",
    firstTime: "Your listens from before Codetta kept count can come in from ListenBrainz. Codetta reads them, keeps the ones it finds in your library, and sends nothing.",
    nothingYet: "Nothing brought in from ListenBrainz yet. Codetta reads your listens, keeps the ones it finds in your library, and sends nothing.",
  },
  lastfm: {
    title: "Last.fm history",
    part: (d) => d.lastfm,
    askTitle: "Take your Last.fm history back out?",
    askText: "{x} brought in from Last.fm leave Stats and your mixes. Plays Codetta counted itself stay, and nothing changes on Last.fm.",
    inHistory: "{x} from Last.fm are in your history.",
    firstTime: "Your scrobbles from before Codetta kept count can come in from Last.fm. Codetta reads them, keeps the ones it finds in your library, and sends nothing.",
    nothingYet: "Nothing brought in from Last.fm yet. Codetta reads your scrobbles, keeps the ones it finds in your library, and sends nothing.",
  },
};

function importCard(whole, source = "listenbrainz") {
  const src = SOURCES[source];
  const card = h("section", { class: "st-import" });
  const first = !src.part(whole).imported;
  const url = source === "listenbrainz" ? "/api/stats/import" : `/api/stats/import?source=${source}`;
  let timer = 0;
  const call = async (method) => {
    try { draw(src.part(await api(method, url))); } catch (err) { toast(err.message, "error"); }
  };
  const start = (e) => working(e.currentTarget, () => call("POST"));
  const remove = async (e, n) => {
    const btn = e.currentTarget;
    if (!await ask({ title: src.askTitle, message: tr(src.askText, { x: plural(n, "play") }),
      confirmLabel: "Take them out", danger: true })) return;
    await working(btn, async () => {
      try { await api("DELETE", url); toast("Taken out", "success"); reload(); } catch (err) { toast(err.message, "error"); }
    });
  };
  function draw(d) {
    clearTimeout(timer);
    const job = d.job;
    const running = job?.state === "running";
    const say = (...lines) => lines.filter(Boolean).map((l) => h("p", { class: "st-import-line" }, l));
    let lines, actions = [];
    if (running) {
      const back = job.oldest ? tr("back to {x}", { x: new Date(job.oldest * 1000).toLocaleDateString(currentLanguage(), { month: "long", year: "numeric" }) }) : null;
      lines = say([h("span", { class: "spinner", "aria-hidden": "true" }), " ", h("span", {}, tr("Reading your listens: {x} so far", { x: num(job.read) })), back ? ", " : null, back ? h("span", {}, back) : null],
        tr("{x} found in your library. You can leave this page; it carries on.", { x: num(job.matched) }));
      timer = setTimeout(async () => {
        if (!card.isConnected) return;
        let next;
        try { next = src.part(await api("GET", "/api/stats/import")); } catch { next = d; }
        if (!card.isConnected) return;
        if (next.job?.state === "running" || !next.job) draw(next); else reload(); // finished: the numbers changed
      }, 1500);
    } else if (source === "listenbrainz" && !d.has_token) {
      lines = say("Used ListenBrainz before Codetta? Add your ListenBrainz token and Codetta can bring your old listens in, so Stats and your mixes know your listening from the start.");
      actions = [h("button", { class: "btn", type: "button", onclick: () => openSettings("listening") }, icon("gear"), "Open Settings")];
    } else if (source === "listenbrainz" && !d.available) {
      lines = say("ListenBrainz is switched off, so your history can't be brought in. Switch it on in Settings → Connections.");
      actions = [h("button", { class: "btn", type: "button", onclick: () => openSettings("connections") }, icon("gear"), "Open Settings")];
    } else if (source === "lastfm" && !d.available) {
      lines = say(d.imported ? tr(src.inHistory, { x: plural(d.imported, "play") }) : null,
        "Connect your Last.fm account in Settings → Listening to bring in your scrobbles.");
      actions = [h("button", { class: "btn", type: "button", onclick: () => openSettings("listening") }, icon("gear"), "Open Settings"),
        d.imported ? h("button", { class: "btn", type: "button", onclick: (e) => remove(e, d.imported) }, icon("undo"), "Take them out") : null];
    } else {
      const failed = job?.state === "failed" ? h("span", { class: "st-import-error" }, job.error) : null;
      const done = job?.state === "done" ? tr("Read {x}, found {y} in your library, added {z}.", { x: plural(job.read, "listen"), y: num(job.matched), z: plural(job.added, "play") }) : null;
      lines = d.imported
        ? say(tr(src.inHistory, { x: plural(d.imported, "play") }), done, failed)
        : say(first ? src.firstTime : src.nothingYet, done, failed);
      actions = [h("button", { class: `btn${d.imported ? "" : " primary"}`, type: "button", onclick: start }, icon("download"),
        failed ? "Try again" : d.imported ? "Check for newer listens" : "Bring in my history"),
      d.imported ? h("button", { class: "btn", type: "button", onclick: (e) => remove(e, d.imported) }, icon("undo"), "Take them out") : null];
    }
    setKids(card, h("div", { class: "st-import-text" },
      h("h2", {}, src.title, d.user_name && (d.has_token || d.connected) ? h("span", { class: "st-import-user", dir: "auto", translate: "no" }, d.user_name) : null), lines),
    actions.filter(Boolean).length ? h("div", { class: "st-import-actions" }, actions) : null);
  }
  draw(src.part(whole));
  return card;
}

/** Last.fm's card shows once there's something to do with it: an account connected, plays brought in, or an import going. */
const lastfmCard = (d) => (d.lastfm && (d.lastfm.connected || d.lastfm.imported || d.lastfm.job) ? importCard(d, "lastfm") : null);

// ---- Audiophile library breakdown & release-year timeline (Roon-style) ---------------------------------

function fmtBytes(bytes) {
  const n = Number(bytes || 0);
  if (!n) return "";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0, v = n;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
  return `${v >= 100 || i < 2 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}

function pctLabel(part, total) {
  if (!total || !part) return "0%";
  const p = (part / total) * 100;
  return p < 1 ? "<1%" : `${Math.round(p)}%`;
}

function searchHref(q) {
  return hashFor(`${SEARCH}${q}`);
}

function audiophileSection(lib) {
  if (!lib || !lib.totals?.songs) return null;
  const total = lib.totals.songs;
  const tiers = lib.tiers || {};
  const tierDefs = [
    ["hires", "Hi-Res", "bits>=24"],
    ["lossless", "Lossless", ""],
    ["lossy", "Lossy", ""],
  ].filter(([k]) => (tiers[k] || 0) > 0);

  const bar = h("div", { class: "st-qbar", role: "img",
    "aria-label": tierDefs.map(([k, lbl]) => `${tr(lbl)}: ${num(tiers[k])} (${pctLabel(tiers[k], total)})`).join(", ") },
    tierDefs.map(([k, lbl]) => {
      const seg = h("span", { class: `st-qseg st-q-${k}`, title: `${tr(lbl)}: ${num(tiers[k])} (${pctLabel(tiers[k], total)})` });
      seg.style.setProperty("flex-grow", String(tiers[k]));
      return seg;
    }));

  const legend = h("div", { class: "st-qlegend" }, tierDefs.map(([k, lbl, q]) => {
    const inner = [
      h("span", { class: `st-qdot st-q-${k}`, "aria-hidden": "true" }),
      h("span", { class: "st-qname" }, lbl),
      h("span", { class: "st-qval", translate: "no" }, `${num(tiers[k])} · ${pctLabel(tiers[k], total)}`),
    ];
    return q ? h("a", { class: "st-qitem st-qlink", href: searchHref(q) }, inner) : h("span", { class: "st-qitem" }, inner);
  }));

  const fmtMost = Math.max(1, ...(lib.formats || []).map((f) => f.count));
  const fmtBars = h("div", { class: "st-part" },
    h("h3", {}, "Formats"),
    h("div", { class: "st-bars" }, (lib.formats || []).slice(0, 8).map((f) => {
      const fill = h("span", { class: `st-hbar-fill st-q-${f.tier || "lossless"}` });
      fill.style.setProperty("--v", String(f.count / fmtMost));
      const label = f.query ? h("a", { class: "st-hbar-name", href: searchHref(f.query), translate: "no" }, f.name)
        : h("span", { class: "st-hbar-name", translate: "no" }, f.name);
      return h("div", { class: "st-hbar" }, label, h("span", { class: "st-hbar-track", "aria-hidden": "true" }, fill),
        h("span", { class: "st-count", translate: "no" }, num(f.count)));
    })));

  const depthChips = (lib.bit_depths || []).map((b) => {
    const body = [h("span", { class: "st-chip-k", translate: "no" }, b.label), h("span", { class: "st-chip-v", translate: "no" }, num(b.count))];
    return b.query ? h("a", { class: "st-chip st-chip-link", href: searchHref(b.query) }, body)
      : h("span", { class: "st-chip" }, body);
  });
  const rateChips = (lib.sample_rates || []).map((r) => h("span", { class: "st-chip" },
    h("span", { class: "st-chip-k", translate: "no" }, r.label), h("span", { class: "st-chip-v", translate: "no" }, num(r.count))));

  const specs = h("div", { class: "st-part" },
    h("h3", {}, "Bit depth & sample rate"),
    depthChips.length ? h("div", { class: "st-chips" }, depthChips) : null,
    rateChips.length ? h("div", { class: "st-chips st-chips-sub" }, rateChips) : null);

  const c = lib.curation || {};
  const curationItems = [
    { label: "Hi-Res audio", count: c.hires || 0, query: "bits>=24", positive: true },
    { label: "Missing ReplayGain", count: c.missing_replaygain || 0, query: "missing:replaygain" },
    { label: "Missing lyrics", count: c.missing_lyrics || 0, query: "missing:lyrics" },
    { label: "Missing cover art", count: c.missing_art || 0, query: "missing:art" },
    { label: "Unmatched", count: c.unmatched || 0, query: "unmatched:true" },
  ];
  const curationStrip = h("div", { class: "st-curation" }, curationItems.map((it) => {
    const ok = !it.positive && it.count === 0;
    return h("a", { class: `st-cur-card${ok ? " is-ok" : ""}${it.positive ? " is-hi" : ""}`, href: searchHref(it.query),
      title: tr("Search {q}", { q: it.query }) },
      h("span", { class: "st-cur-label" }, it.label),
      h("span", { class: "st-cur-val", translate: "no" }, ok ? tr("All set") : num(it.count)),
      h("span", { class: "st-cur-q", translate: "no" }, it.query));
  }));

  const durMins = Math.round((lib.totals.duration || 0) / 60);
  const meta = [plural(total, "song"), plural(lib.totals.albums, "album"), durMins ? listened(durMins) : "", fmtBytes(lib.totals.bytes)]
    .filter(Boolean).join("\u00a0· ");
  return sec("Audiophile breakdown", meta, bar, legend, h("div", { class: "st-two st-audio-two" }, fmtBars, specs), curationStrip);
}

function libraryTimelineSection(lib) {
  const tl = lib?.timeline;
  if (!tl || !tl.years?.length) return null;
  const years = tl.years;
  const decades = tl.decades || [];
  const firstY = years[0].year;
  const lastY = years[years.length - 1].year;
  const sub = firstY === lastY
    ? tr("From {a}. Click a decade or year to browse and shuffle.", { a: String(firstY) })
    : tr("{a} – {b}. Click any decade or year to browse and shuffle.", { a: String(firstY), b: String(lastY) });

  const decadeRow = h("div", { class: "st-decades" }, decades.map((d) => h("a", {
    class: "st-decade", href: hashFor(`${YOURS}era:${d.label}`),
    title: `${d.label} · ${plural(d.albums, "album")} · ${plural(d.songs, "song")}`,
  }, h("span", { class: "st-decade-lbl", translate: "no" }, d.label),
    h("span", { class: "st-decade-n", translate: "no" }, num(d.albums || d.songs)))));

  const metric = years.some((y) => y.albums > 0) ? "albums" : "songs";
  const top = axisTop(Math.max(1, ...years.map((y) => y[metric])));
  const tip = h("div", { class: "st-tip", hidden: true, translate: "no" });
  const cols = h("div", { class: "st-cols st-tl-cols" }, years.map((y, i) => {
    const bar = h("span", { class: "st-bar" });
    bar.style.setProperty("--v", String(y[metric] / top));
    return h("a", {
      class: `st-col st-tl-col${y[metric] ? "" : " zero"}`,
      href: hashFor(`${YOURS}era:${y.year}`),
      dataset: { i: String(i) },
      "aria-label": `${y.year}: ${plural(y.albums, "album")}, ${plural(y.songs, "song")}`,
    }, bar);
  }));
  const plot = h("div", { class: "st-plot" }, h("span", { class: "st-line st-line-top" }), h("span", { class: "st-line st-line-mid" }), cols, tip);
  const grid = `repeat(${years.length}, minmax(0, 1fr))`;
  cols.style.setProperty("grid-template-columns", grid);
  const show = (e) => {
    const col = e.target.closest?.(".st-col");
    if (!col) { tip.hidden = true; return; }
    const y = years[Number(col.dataset.i)];
    setKids(tip, h("strong", {}, String(y.year)), h("span", {}, [plural(y.albums, "album"), plural(y.songs, "song")].join(" · ")));
    tip.hidden = false;
    const half = tip.offsetWidth / 2;
    const x = Math.min(Math.max(col.offsetLeft + col.offsetWidth / 2, half), plot.clientWidth - half);
    tip.style.setProperty("left", `${x}px`);
    for (const c of cols.children) c.classList.toggle("on", c === col);
  };
  const hide = () => { tip.hidden = true; for (const c of cols.children) c.classList.remove("on"); };
  plot.addEventListener("pointermove", show);
  plot.addEventListener("pointerleave", hide);

  const last = years.length - 1;
  const edges = years.length > 12;
  const x = h("div", { class: "st-x", "aria-hidden": "true" }, years.map((y, i) => h("span",
    { class: `st-tick${!edges ? "" : i === 0 ? " first" : i === last ? " last" : ""}` },
    ticked(years.length, i) ? h("span", { translate: "no" }, String(y.year)) : null)));
  x.style.setProperty("grid-template-columns", grid);
  const yAxis = h("div", { class: "st-y", "aria-hidden": "true", translate: "no" }, h("span", { class: "st-y-size" }, num(top)),
    h("span", { class: "st-y-top" }, num(top)), h("span", { class: "st-y-mid" }, num(top / 2)), h("span", { class: "st-y-zero" }, "0"));
  const chart = h("figure", { class: "st-chart", role: "img", "aria-label": tr("Albums by release year") }, yAxis, plot, x);
  const undated = tl.undated_albums ? h("p", { class: "hint st-undated" }, tr("{x} without a release year.", { x: plural(tl.undated_albums, "album") })) : null;
  return sec("Library timeline", sub, decadeRow, chart, undated);
}

// ---- The page ------------------------------------------------------------------------------------------

export function renderYoursStats(f) {
  const s = f.yours.stats;
  const nothingEver = s.first_play == null;
  const quiet = !s.totals.plays;
  setKids(els.folders,
    nothingEver ? h("div", { class: "st-empty" }, h("span", { class: "st-empty-ico" }, icon("chart")),
      h("h2", {}, "Nothing to count yet"),
      h("p", {}, "Play something here or in a music app connected to Codetta, and your numbers start showing up."))
      : [tiles(s),
        sec("Plays over time", SPAN[s.period], timelineChart(s)),
        quiet ? h("p", { class: "hint yours-empty st-quiet" }, "Nothing played in this time. Try a longer one above.") : [tops(s), clock(s), tastes(s)]],
    audiophileSection(s.library),
    libraryTimelineSection(s.library),
    importCard(s.import), lastfmCard(s.import));
}
