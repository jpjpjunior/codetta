// Codetta Wrapped: your year in music, a card at a time (Home → the Wrapped card, or Stats).
// The server works it all out from your own play history (core/wrapped.py); nothing leaves it.
// Tap the right of the screen (or →) for the next card, the left (or ←) to go back.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, h, openDialog, setKids } from "./dom.js";
import { api } from "./api.js";
import { fmtMinutes, state, toast } from "./state.js";
import { playAll } from "./player.js";
import { currentLanguage, t as tr } from "./i18n.js";
import { artistAvatar } from "./artists.js";

const zone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch { return ""; } };
const q = () => `zone=${encodeURIComponent(zone())}`;
const num = (n) => Number(n || 0).toLocaleString(currentLanguage());
const coverUrl = (c, size = 600) => (c ? `/api/art?path=${encodeURIComponent(c.path)}${c.hash ? `&v=${c.hash}` : ""}&size=${size}` : "");
const photoUrl = (a) => `/api/artists/picture?name=${encodeURIComponent(a.name)}${a.folder ? `&folder=${encodeURIComponent(a.folder)}` : ""}`;
const day = (iso, opts = { month: "long", day: "numeric" }) => new Date(`${iso}T12:00:00`).toLocaleDateString(currentLanguage(), opts);
const monthName = (i, style = "long") => new Date(2026, i, 1).toLocaleDateString(currentLanguage(), { month: style });
const own = (text, tag = "span", cls = "") => h(tag, { class: cls || null, translate: "no", dir: "auto" }, text); // a name: never translated

function hourName(hr, minutes = false) {
  return new Date(2026, 0, 1, hr).toLocaleTimeString(currentLanguage(), minutes ? { hour: "numeric", minute: "2-digit" } : { hour: "numeric" });
}

/** Home's card: Wrapped is open (``w``: {year, preview, open_until}). */
export function wrappedCard(w) {
  if (!w) return null;
  const card = h("div", { class: "wr-card" },
    h("button", { class: "wr-card-open", type: "button", onclick: () => openWrapped() },
      h("span", { class: "wr-card-mark", "aria-hidden": "true" }, String(w.year)),
      h("span", { class: "wr-card-text" },
        h("span", { class: "wr-card-title" }, tr("Your {year} Wrapped", { year: w.year }),
          w.preview ? h("span", { class: "wr-chip" }, "Preview") : null),
        h("span", { class: "wr-card-sub" }, tr("Your year in music. Open until {date}.", { date: day(w.open_until) })))),
    h("button", { class: "wr-card-hide", type: "button", "aria-label": "Hide from Home", title: "Hide from Home (it stays on the Stats page)",
      onclick: async () => {
        try { await api("PUT", `/api/wrapped/hidden?hidden=true&${q()}`); } catch (err) { toast(err.message, "error"); return; }
        card.remove();
        toast("Wrapped is hidden from Home. It's still on the Stats page until it closes.");
      } }, "×"));
  return card;
}

/** A small link to Wrapped (on the Stats page), while it's open. */
export function wrappedLink(w) {
  if (!w) return null;
  return h("button", { class: "btn wr-link", type: "button", onclick: () => openWrapped() },
    h("span", { class: "wr-link-year", translate: "no" }, String(w.year)), tr("Your {year} Wrapped", { year: w.year }),
    w.preview ? h("span", { class: "wr-chip" }, "Preview") : null);
}

// ---- The cards ------------------------------------------------------------------------------------

const kicker = (text) => h("p", { class: "wr-kicker" }, text);
const big = (text) => h("p", { class: "wr-big" }, text);
const sub = (text) => h("p", { class: "wr-sub" }, text);
const fine = (text) => h("p", { class: "wr-fine" }, text);
const huge = (text) => h("div", { class: "wr-huge", translate: "no" }, text);

function art(c, round = false) {
  return c ? h("img", { class: `wr-art${round ? " round" : ""}`, src: coverUrl(c), alt: "", decoding: "async" }) : h("div", { class: "wr-art empty" });
}

// Pictures load at once: cards wait hidden, and a browser never loads a lazy picture it can't see.
function eager(box) {
  box.querySelector("img")?.setAttribute("loading", "eager");
  return box;
}

function photo(a) {
  const box = eager(artistAvatar({ name: a.name, folder: a.folder }, 220));
  box.classList.add("wr-photo");
  return box;
}

function rankRows(items, row) {
  return h("ol", { class: "wr-rank" }, items.map((x, i) => {
    const [pic, title, line, count] = row(x);
    return h("li", {}, h("span", { class: "wr-rank-n", translate: "no" }, String(i + 1)), pic,
      h("span", { class: "wr-rank-t" }, own(title, "b"), own(line)), h("span", { class: "wr-rank-c", translate: "no" }, count));
  }));
}

function chart(values, labels, peak) {
  const top = Math.max(...values, 1);
  return h("div", { class: "wr-chart-wrap" },
    h("div", { class: "wr-chart", "aria-hidden": "true" }, values.map((v, i) => {
      const bar = h("i", { class: i === peak ? "top" : null });
      bar.style.setProperty("--h", `${Math.max(2, (v / top) * 100)}%`);
      return bar;
    })),
    h("div", { class: "wr-axis", "aria-hidden": "true" }, labels.map((l) => h("span", {}, l))));
}

function persona(w) {
  const peak = w.hours.indexOf(Math.max(...w.hours));
  if (w.night_share >= 0.25) return ["Night owl.", "A quarter of your listening came after 10 pm."];
  if (peak < 12) return ["Early riser.", "Your music starts with the day."];
  if (peak < 17) return ["Daytime listener.", "Most of your music plays while the day is on."];
  return ["Evening listener.", "Most of it comes once the day is done."];
}

/** Each card: {wash: an image to colour it by, body: [elements]}; a card without its data is left out. */
function cards(w) {
  const t = w.totals;
  const name = state.auth?.username || "";
  const [art0, song0, album0] = [w.top_artists[0], w.top_songs[0], w.top_albums[0]];
  const out = [];
  const daysHours = [Math.floor(t.minutes / 1440), Math.floor((t.minutes % 1440) / 60)];

  // 1. Hello
  out.push({ wash: album0?.cover && coverUrl(album0.cover, 120), cls: "wr-intro", body: [
    w.preview ? h("span", { class: "wr-chip big" }, "Preview") : null,
    kicker(name ? tr("Hi, {name}.", { name }) : "Hi."),
    huge(String(w.year)),
    sub(w.short ? tr("Your first weeks with Codetta, since {date}.", { date: day(w.since) })
      : w.complete ? "Your year in music, worked out on your own server." : tr("Your year in music so far, up to {date}. Worked out on your own server.", { date: day(w.through) })),
    w.sources.imported ? fine(tr("From {n} plays: {a} brought in from ListenBrainz, {b} played here.", { n: num(t.plays), a: num(w.sources.imported), b: num(w.sources.here) }))
      : fine(tr("From {n} plays.", { n: num(t.plays) })),
    w.preview ? fine("A first look at Codetta Wrapped. The full one arrives next December.") : null,
  ] });

  // 2. Time
  out.push({ body: [
    kicker("This year you listened for about"),
    huge(num(t.minutes)),
    big("minutes."),
    sub(daysHours[0] ? tr("That's {d} days and {h} hours of music.", { d: num(daysHours[0]), h: daysHours[1] }) : tr("That's {h} hours of music.", { h: daysHours[1] })),
    sub(t.streak >= 3 ? tr("You played something on {n} days, and once {s} days in a row.", { n: num(t.days), s: num(t.streak) })
      : tr("You played something on {n} days.", { n: num(t.days) })),
  ] });

  // 3–4. Artists
  if (art0) {
    out.push({ wash: photoUrl(art0), body: [
      kicker("Your artist of the year"), photo(art0), own(art0.name, "p", "wr-big"),
      sub(tr("{n} plays, about {h} hours. One in every {k} songs you played.", { n: num(art0.plays), h: num(Math.round(art0.minutes / 60)), k: Math.max(1, Math.round(t.plays / art0.plays)) })),
    ] });
    out.push({ body: [
      kicker("Your top artists"),
      rankRows(w.top_artists, (a) => [eager(artistAvatar({ name: a.name, folder: a.folder }, 52)), a.name, tr("{h} hours", { h: num(Math.round(a.minutes / 60)) }), num(a.plays)]),
      fine(tr("{n} artists in all, {k} of them new to you this year.", { n: num(t.artists), k: num(t.new_artists) })),
    ] });
  }
  if (w.top_new_artist && w.top_new_artist.name !== art0?.name) {
    const a = w.top_new_artist;
    out.push({ wash: photoUrl(a), body: [
      kicker("Your find of the year"), photo(a), own(a.name, "p", "wr-big"),
      sub(tr("{n} plays, and you'd never played them before this year.", { n: num(a.plays) })),
    ] });
  }

  // 5–6. Songs
  if (song0) {
    out.push({ wash: song0.cover && coverUrl(song0.cover, 120), body: [
      kicker("Your song of the year"), art(song0.cover), own(song0.title, "p", "wr-big"),
      sub([own(song0.artist), " · ", h("span", {}, tr("{n} plays", { n: num(song0.plays) }))]),
    ] });
    out.push({ body: [
      kicker("Your top songs"),
      rankRows(w.top_songs, (s) => [s.cover ? h("img", { src: coverUrl(s.cover, 120), alt: "" }) : h("span", { class: "wr-noart" }), s.title, s.artist, num(s.plays)]),
      fine(tr("{n} different songs this year.", { n: num(t.songs) })),
    ] });
  }
  if (w.loyal && w.loyal.path !== song0?.path) {
    out.push({ wash: w.loyal.cover && coverUrl(w.loyal.cover, 120), body: [
      kicker("The song you kept coming back to"), art(w.loyal.cover), own(w.loyal.title, "p", "wr-big"),
      sub([own(w.loyal.artist), " · ", h("span", {}, tr("played in {m} different months", { m: w.loyal.months }))]),
    ] });
  }
  if (w.repeat) {
    out.push({ wash: w.repeat.cover && coverUrl(w.repeat.cover, 120), body: [
      kicker("On repeat"), art(w.repeat.cover), own(w.repeat.title, "p", "wr-big"),
      sub(tr("{n} plays in the week of {date}, more than any other.", { n: num(w.repeat.week_plays), date: day(w.repeat.week) })),
    ] });
  }

  // 7. Albums
  if (album0) {
    out.push({ wash: album0.cover && coverUrl(album0.cover, 120), body: [
      kicker("Your album of the year"), art(album0.cover), own(album0.name, "p", "wr-big"),
      sub([own(album0.artist), " · ", h("span", {}, tr("{n} plays", { n: num(album0.plays) }))]),
      w.top_albums.length > 1 ? h("div", { class: "wr-grid" }, w.top_albums.slice(1).map((a) => (a.cover
        ? h("img", { src: coverUrl(a.cover, 200), alt: a.name, title: `${a.name} · ${a.artist}` }) : h("span", { class: "wr-noart" })))) : null,
    ] });
  }

  // 8. Genres
  if (w.top_genres.length) {
    const g0 = w.top_genres[0];
    out.push({ body: [
      kicker("Your sound"), own(g0.name, "p", "wr-big"),
      sub(tr("In {p}% of everything you played.", { p: Math.round(g0.share * 100) })),
      h("div", { class: "wr-genres" }, w.top_genres.map((g) => {
        const bar = h("i");
        bar.style.setProperty("--w", `${Math.round((g.plays / g0.plays) * 100)}%`);
        return h("div", {}, h("span", {}, own(g.name), h("em", { translate: "no" }, num(g.plays))), bar);
      })),
    ] });
  }

  // 9. Months
  const peakM = w.months.indexOf(Math.max(...w.months));
  out.push({ body: [
    kicker("Your year, month by month"),
    big(tr("{month} was your biggest month.", { month: monthName(peakM) })),
    sub(tr("{n} plays. Your biggest day was {date}, with {k} songs.", { n: num(w.months[peakM]), date: day(w.top_day.date), k: num(w.top_day.plays) })),
    chart(w.months, w.months.map((_, i) => monthName(i, "narrow")), peakM),
  ] });

  // 10. Hours
  const peakH = w.hours.indexOf(Math.max(...w.hours));
  const [who, line] = persona(w);
  out.push({ body: [
    kicker("When you listen"), big(who),
    sub(`${tr(line)} ${tr("Your busiest hour: {hour}.", { hour: hourName(peakH, true) })}`),
    chart(w.hours, [hourName(0), hourName(6), hourName(12), hourName(18), hourName(23)], peakH),
  ] });

  // 11. The longest session
  if (w.session && w.session.minutes >= 60) {
    const s = w.session;
    const when = new Date(s.start * 1000);
    out.push({ body: [
      kicker("Your longest session"),
      huge(s.minutes >= 120 ? tr("{h} hours", { h: num(Math.round(s.minutes / 60)) }) : fmtMinutes(s.minutes)),
      sub(tr("On {date} from {time}: {n} songs without a break.", { n: num(s.songs),
        date: when.toLocaleDateString(currentLanguage(), { month: "long", day: "numeric" }),
        time: when.toLocaleTimeString(currentLanguage(), { hour: "numeric", minute: "2-digit" }) })),
    ] });
  }

  // 12. New to you
  out.push({ body: [
    kicker("New to you"), huge(num(t.new_songs)),
    big(t.new_songs === 1 ? "song you'd never played before." : "songs you'd never played before."),
    sub(tr("By {n} artists you hadn't heard yet.", { n: num(t.new_artists) })),
    t.favourites ? sub(tr("And {n} songs became favourites.", { n: num(t.favourites) })) : null,
  ] });

  // 13. Last year
  if (w.last_year) {
    const l = w.last_year;
    const x = l.minutes ? t.minutes / l.minutes : 0;
    const row = (label, a, b) => h("div", { class: "wr-vs-row" }, h("span", {}, label), own(a, "em"), own(b, "b"));
    out.push({ body: [
      kicker(tr("Compared with {a}", { a: w.year - 1 })),
      big(x >= 1.5 ? tr("{x}× more music than last year.", { x: x.toLocaleString(currentLanguage(), { maximumFractionDigits: 1 }) })
        : x >= 1.05 ? "More music than last year." : x > 0.95 ? "About as much music as last year." : "A quieter year than the last."),
      h("div", { class: "wr-vs" },
        h("div", { class: "wr-vs-row head" }, h("span"), own(String(w.year - 1), "em"), own(String(w.year), "b")),
        row("Minutes", num(l.minutes), num(t.minutes)),
        row("Artists", num(l.artists), num(t.artists)),
        row("Songs", num(l.songs), num(t.songs)),
        row("Top artist", l.top_artist, art0?.name || ""),
        row("Top song", l.top_song, song0?.title || ""),
        row("Top genre", l.top_genre, w.top_genres[0]?.name || "")),
      fine(l.kept_artists === l.artists ? tr("Every artist you played in {a} is still with you this year.", { a: w.year - 1 })
        : tr("{k} of the {n} artists you played in {a} are still with you this year.", { k: num(l.kept_artists), n: num(l.artists), a: w.year - 1 })),
    ] });
  }

  // 14. All of it, to keep
  out.push({ wash: art0 ? photoUrl(art0) : null, cls: "wr-end", body: [
    summaryCard(w),
    h("div", { class: "wr-actions" },
      h("button", { class: "btn primary", type: "button", id: "wr-save", onclick: () => saveImage(w) }, "Save image"),
      h("button", { class: "btn", type: "button", disabled: !w.top_tracks.length, onclick: () => { close(); playAll(w.top_tracks); } }, "Play your top songs"),
      h("button", { class: "btn", type: "button", onclick: (e) => savePlaylist(e.currentTarget) }, "Save as a playlist")),
  ] });
  return out;
}

function summaryCard(w) {
  const t = w.totals;
  const art0 = w.top_artists[0];
  return h("div", { class: "wr-summary" },
    h("div", { class: "wr-summary-head" }, art0 ? photo(art0) : null,
      h("div", {}, h("p", { class: "wr-summary-label" }, tr("Codetta Wrapped {year}", { year: w.year })),
        h("p", { class: "wr-summary-stat", translate: "no" }, num(t.minutes)), h("p", { class: "wr-fine" }, "minutes listened"))),
    h("div", { class: "wr-summary-cols" },
      h("div", {}, h("p", { class: "wr-summary-label" }, "Top artists"), h("ol", { translate: "no" }, w.top_artists.map((a) => h("li", { dir: "auto" }, a.name)))),
      h("div", {}, h("p", { class: "wr-summary-label" }, "Top songs"), h("ol", { translate: "no" }, w.top_songs.map((s) => h("li", { dir: "auto" }, s.title))))),
    h("div", { class: "wr-summary-cols" },
      h("div", {}, h("p", { class: "wr-summary-label" }, "Top genre"), own(w.top_genres[0]?.name || "", "p", "wr-summary-small")),
      h("div", {}, h("p", { class: "wr-summary-label" }, "New songs"), h("p", { class: "wr-summary-small", translate: "no" }, num(t.new_songs)))));
}

// ---- The story --------------------------------------------------------------------------------------

const story = { w: null, at: 0, list: [], els: [], bars: [], image: null };

function close() {
  const d = $("#wrapped-dialog");
  if (d?.open) d.close();
}

// Each card's colour: the average of its picture, darkened in CSS like the player's. Kept per picture.
const washes = new Map();
function washOf(src) {
  if (!src) return Promise.resolve(null);
  if (!washes.has(src)) {
    washes.set(src, new Promise((done) => {
      const img = new Image();
      img.onload = () => {
        try {
          const c = document.createElement("canvas");
          c.width = c.height = 12;
          const x = c.getContext("2d");
          x.drawImage(img, 0, 0, 12, 12);
          const p = x.getImageData(0, 0, 12, 12).data;
          let r = 0, g = 0, b = 0;
          for (let i = 0; i < p.length; i += 4) { r += p[i]; g += p[i + 1]; b += p[i + 2]; }
          const k = p.length / 4;
          done(`rgb(${Math.round(r / k)}, ${Math.round(g / k)}, ${Math.round(b / k)})`);
        } catch { done(null); }
      };
      img.onerror = () => done(null);
      img.src = src;
    }));
  }
  return washes.get(src);
}

function show(i) {
  story.at = Math.max(0, Math.min(story.list.length - 1, i));
  story.els.forEach((el, j) => {
    el.classList.toggle("on", j === story.at);
    el.setAttribute("aria-hidden", String(j !== story.at));
    el.inert = j !== story.at;
  });
  story.bars.forEach((b, j) => b.classList.toggle("on", j <= story.at));
  const box = $("#wrapped-dialog .wr-story");
  const at = story.at;
  washOf(story.list[at].wash).then((c) => { if (c && story.at === at) box.style.setProperty("--wash", c); });
  $("#wr-prev").disabled = story.at === 0;
  $("#wr-next").disabled = story.at === story.list.length - 1;
  if (story.at === story.list.length - 1 && !story.image) story.image = renderImage(story.w).catch(() => null);
}

/** Open Wrapped: ask the server for this person's year, then the first card. */
export async function openWrapped() {
  const d = $("#wrapped-dialog");
  const box = h("div", { class: "wr-story" });
  setKids(d, box);
  openDialog(d);
  setKids(box, h("p", { class: "wr-loading" }, "Wrapping up your year…"));
  let w;
  try {
    w = await api("GET", `/api/wrapped?${q()}`);
  } catch (err) {
    setKids(box, h("div", { class: "wr-slide on" }, big("Not yet."), sub(err.message),
      h("div", { class: "wr-actions" }, h("button", { class: "btn", type: "button", "data-close": "" }, "Close"))));
    return;
  }
  Object.assign(story, { w, at: 0, list: cards(w), image: null });
  story.els = story.list.map((c) => h("section", { class: `wr-slide${c.cls ? ` ${c.cls}` : ""}` }, c.body));
  story.bars = story.list.map(() => h("i"));
  setKids(box,
    h("div", { class: "wr-bars", "aria-hidden": "true" }, story.bars),
    h("header", { class: "wr-head" },
      h("span", { class: "wr-mark", "aria-hidden": "true" }, "codetta", h("i")),
      h("span", { class: "wr-tag" }, tr("Wrapped {year}", { year: w.year })),
      h("button", { class: "icon-btn wr-close", type: "button", "data-close": "", "aria-label": "Close" },
        h("span", { "aria-hidden": "true" }, "×"))),
    h("div", { class: "wr-slides", "aria-live": "polite" }, story.els),
    h("div", { class: "wr-nav" },
      h("button", { class: "icon-btn", id: "wr-prev", type: "button", "aria-label": "Back", onclick: () => show(story.at - 1) }, h("span", { "aria-hidden": "true" }, "‹")),
      h("button", { class: "icon-btn", id: "wr-next", type: "button", "aria-label": "Next", onclick: () => show(story.at + 1) }, h("span", { "aria-hidden": "true" }, "›"))));
  // A tap on the left third goes back, anywhere else forward (but never a tap on a button or link).
  box.addEventListener("click", (e) => {
    if (e.target.closest("button, a, input, .wr-head, .wr-nav")) return;
    const r = box.getBoundingClientRect();
    show(story.at + (e.clientX - r.left < r.width / 3 ? -1 : 1));
  });
  show(0);
}

// Arrows (and Space) step through it while it's open.
document.addEventListener("keydown", (e) => {
  if (!$("#wrapped-dialog")?.open || !story.list.length || e.target.closest?.("input, textarea")) return;
  if (e.key === "ArrowRight" || (e.key === " " && !e.target.closest?.("button"))) { e.preventDefault(); show(story.at + 1); }
  if (e.key === "ArrowLeft") { e.preventDefault(); show(story.at - 1); }
});

async function savePlaylist(btn) {
  btn.disabled = true;
  try {
    const p = await api("POST", `/api/wrapped/playlist?${q()}`);
    toast(tr("Saved to your playlists as “{name}”: {n} songs, in your music apps too.", { name: p.name, n: p.songs }));
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
}

// ---- The picture to keep or share ---------------------------------------------------------------------
// Drawn on this device (1080 × 1920, a phone's story), from the same pictures the page shows.

function loadImage(src) {
  return new Promise((done) => {
    if (!src) { done(null); return; }
    const img = new Image();
    img.onload = () => done(img);
    img.onerror = () => done(null);
    img.src = src;
  });
}

function fitText(x, text, max) {
  if (x.measureText(text).width <= max) return text;
  let s = text;
  while (s.length > 1 && x.measureText(`${s}…`).width > max) s = s.slice(0, -1);
  return `${s.trimEnd()}…`;
}

async function renderImage(w) {
  await document.fonts?.ready;
  const W = 1080, H = 1920, P = 90;
  const c = document.createElement("canvas");
  c.width = W; c.height = H;
  const x = c.getContext("2d");
  const art0 = w.top_artists[0];
  const wash = (await washOf(art0 ? photoUrl(art0) : null)) || "rgb(70, 74, 86)";
  const g = x.createLinearGradient(0, 0, W * 0.3, H);
  g.addColorStop(0, wash);
  g.addColorStop(0.55, "#101012");
  g.addColorStop(1, "#08080a");
  x.fillStyle = g;
  x.fillRect(0, 0, W, H);
  x.fillStyle = "rgba(0, 0, 0, 0.35)";
  x.fillRect(0, 0, W, H);
  const font = (size, weight = 700) => `${weight} ${size}px "Schibsted Grotesk", -apple-system, system-ui, sans-serif`;
  x.textBaseline = "alphabetic";
  x.fillStyle = "#fff";
  x.font = font(54, 800);
  x.fillText("codetta", P, 170);
  const mw = x.measureText("codetta").width;
  x.fillStyle = "#1fb3a5";
  x.fillRect(P + mw + 6, 150, 16, 16);
  x.fillStyle = "rgba(255,255,255,0.75)";
  x.font = font(40, 600);
  x.fillText(`${tr("Wrapped {year}", { year: w.year })}${w.preview ? ` · ${tr("Preview")}` : ""}`, P, 232);

  // The artist of the year, round, and the minutes beside it.
  const pic = art0 ? await loadImage(photoUrl(art0)) : null;
  const top = 320, size = 300;
  if (pic) {
    x.save();
    x.beginPath();
    x.arc(P + size / 2, top + size / 2, size / 2, 0, Math.PI * 2);
    x.clip();
    const s = Math.min(pic.width, pic.height);
    x.drawImage(pic, (pic.width - s) / 2, (pic.height - s) / 2, s, s, P, top, size, size);
    x.restore();
  }
  const tx = pic ? P + size + 60 : P;
  x.fillStyle = "rgba(255,255,255,0.7)";
  x.font = font(34, 650);
  x.fillText(tr("Minutes listened"), tx, top + 110);
  x.fillStyle = "#fff";
  x.font = font(124, 850);
  x.fillText(num(w.totals.minutes), tx - 6, top + 240);

  // Top artists and songs, side by side.
  const colW = (W - P * 2 - 60) / 2;
  const list = (label, items, left, y) => {
    x.fillStyle = "rgba(255,255,255,0.6)";
    x.font = font(30, 750);
    x.fillText(tr(label).toUpperCase(), left, y);
    items.forEach((s, i) => {
      x.fillStyle = "rgba(255,255,255,0.55)";
      x.font = font(42, 750);
      x.fillText(String(i + 1), left, y + 90 + i * 76);
      x.fillStyle = "#fff";
      x.font = font(42, 650);
      x.fillText(fitText(x, s, colW - 56), left + 52, y + 90 + i * 76);
    });
  };
  const y0 = 820;
  list("Top artists", w.top_artists.map((a) => a.name), P, y0);
  list("Top songs", w.top_songs.map((s) => s.title), P + colW + 60, y0);

  // The top genre and the new songs.
  const y1 = 1340;
  const stat = (label, value, left) => {
    x.fillStyle = "rgba(255,255,255,0.6)";
    x.font = font(30, 750);
    x.fillText(tr(label).toUpperCase(), left, y1);
    x.fillStyle = "#fff";
    x.font = font(64, 820);
    x.fillText(fitText(x, value, colW), left, y1 + 84);
  };
  stat("Top genre", w.top_genres[0]?.name || "", P);
  stat("New songs", num(w.totals.new_songs), P + colW + 60);

  // The covers of the albums of the year, along the foot.
  const covers = (await Promise.all(w.top_albums.slice(0, 5).map((a) => loadImage(a.cover ? coverUrl(a.cover, 300) : "")))).filter(Boolean);
  const cs = (W - P * 2 - 4 * 24) / 5;
  covers.forEach((img, i) => {
    const s = Math.min(img.width, img.height);
    x.drawImage(img, (img.width - s) / 2, (img.height - s) / 2, s, s, P + i * (cs + 24), 1560, cs, cs);
  });
  x.fillStyle = "rgba(255,255,255,0.5)";
  x.font = font(30, 500);
  x.fillText(tr("Worked out on my own server with Codetta."), P, 1840);
  return new Promise((done) => c.toBlob((b) => done(b), "image/png"));
}

async function saveImage(w) {
  const btn = $("#wr-save");
  btn.disabled = true;
  try {
    const blob = await (story.image || (story.image = renderImage(w)));
    if (!blob) throw new Error(tr("Couldn't draw the picture on this device."));
    const name = `codetta-wrapped-${w.year}.png`;
    const file = new File([blob], name, { type: "image/png" });
    if (navigator.canShare?.({ files: [file] })) {
      try {
        await navigator.share({ files: [file] });
        return;
      } catch (err) {
        if (err?.name === "AbortError") return; // closed the share sheet
      }
    }
    const a = h("a", { href: URL.createObjectURL(blob), download: name });
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
}
