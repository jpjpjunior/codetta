// Settings → Listening → Favourites in sync: link your Navidrome account, and your favourites are the same
// there and here (routes/favsync.py). Each person links their own; the owner sets the address.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, h, icon, setKids, working } from "./dom.js";
import { api } from "./api.js";
import { isPerson, plural, toast } from "./state.js";
import { currentLanguage, t as tr } from "./i18n.js";
import { folderCache } from "./browse.js";

const clock = (s) => new Date(s * 1000).toLocaleTimeString(currentLanguage(), { hour: "numeric", minute: "2-digit" });

/** What the last sync that changed something did: "3 added here, 12 added in Navidrome". */
function whatHappened(r) {
  return [r.here ? tr("{n} added here", { n: r.here }) : "", r.there ? tr("{n} added in Navidrome", { n: r.there }) : "",
    r.gone_here ? tr("{n} removed here", { n: r.gone_here }) : "", r.gone_there ? tr("{n} removed in Navidrome", { n: r.gone_there }) : ""].filter(Boolean).join(", ");
}

export async function favsyncSettings() {
  let d = await api("GET", "/api/navidrome/sync");
  let editing = false;
  let timer = null;
  const redraw = () => { const box = $("#set-favsync"); if (box) setKids(box, draw()); };
  /** While a sync runs, look again until it's done (and Settings is still open). */
  const follow = () => {
    clearTimeout(timer);
    if (!d.running) return;
    timer = setTimeout(async () => {
      if (!$("#set-favsync")?.getClientRects().length || editing) return;
      const last = d.last;
      try { d = await api("GET", "/api/navidrome/sync"); } catch { return; }
      if (d.last !== last) folderCache.clear(); // hearts on pages seen before may have changed
      redraw();
    }, 1500);
  };
  const run = (e, method, path, body, done) => working(e.currentTarget, async () => {
    try { d = await api(method, path, body); editing = false; done?.(); } catch (err) { toast(err.message, "error"); }
    redraw();
  });

  function form() {
    const url = isPerson() ? null : h("input", { type: "url", value: d.url || "", placeholder: "http://navidrome:4533", autocomplete: "off", spellcheck: "false", maxlength: "500", required: true });
    const user = h("input", { type: "text", value: d.username || "", dir: "auto", autocomplete: "off", autocapitalize: "none", spellcheck: "false", maxlength: "200", required: true });
    const pass = h("input", { type: "password", autocomplete: "off", maxlength: "500", placeholder: d.on ? tr("Unchanged") : "", required: !d.on });
    const field = (label, input) => (input ? h("label", { class: "field" }, h("span", { class: "field-label" }, label), input) : null);
    const f = h("form", { class: "fs-form" }, field("Navidrome's address", url), field("Your username there", user), field("Your password there", pass),
      h("div", { class: "set-inline" }, h("button", { class: "btn primary", type: "submit" }, "Start syncing"),
        d.on ? h("button", { class: "btn", type: "button", onclick: () => { editing = false; redraw(); } }, "Cancel") : null));
    f.addEventListener("submit", (e) => {
      e.preventDefault();
      run({ currentTarget: f.querySelector("[type=submit]") }, "PUT", "/api/navidrome/sync",
        { url: url ? url.value.trim() : "", username: user.value.trim(), password: pass.value }, () => toast("Linked: your favourites are syncing", "success"));
    });
    return f;
  }

  const stop = async (e) => {
    const btn = e.currentTarget;
    if (!await ask({ title: "Stop syncing favourites?", message: "Your favourites stay as they are, here and in Navidrome. Codetta forgets your sign-in there.", confirmLabel: "Stop syncing" })) return;
    run({ currentTarget: btn }, "DELETE", "/api/navidrome/sync");
  };

  function held() {
    const here = d.held.side === "here";
    return h("div", { class: "fs-held", role: "alert" },
      h("p", {}, h("strong", {}, here ? tr("{n} of your favourites are gone from Navidrome.", { n: d.held.count }) : tr("{n} of your favourites are gone from Codetta.", { n: d.held.count })), " ",
        "That's a lot at once, so nothing was changed. Did you mean to remove them?"),
      h("div", { class: "set-inline" },
        h("button", { class: "btn primary", type: "button", onclick: (e) => run(e, "POST", "/api/navidrome/sync/answer", { remove: false }) }, "No, put them back"),
        h("button", { class: "btn", type: "button", onclick: (e) => run(e, "POST", "/api/navidrome/sync/answer", { remove: true }) }, here ? "Yes, remove them here too" : "Yes, remove them there too")));
  }

  function draw() {
    const intro = h("p", {}, "Still using Navidrome too? Codetta can keep your favourite songs, albums and artists the same in both: add or remove one in either, and it follows in the other within a few minutes.");
    if (!d.on && !d.server && isPerson()) {
      return h("div", { class: "set-pad" }, intro, h("p", { class: "hint" }, "Ask whoever runs this Codetta to add Navidrome's address here first."));
    }
    if (!d.on || editing) {
      return h("div", { class: "set-pad" }, intro,
        h("p", { class: "hint" }, "The first sync only adds, on both sides. Codetta talks to your own Navidrome and nothing else: it reads your favourites there, and adds or removes them."), form());
    }
    follow();
    const did = whatHappened(d.result || {});
    return h("div", { class: "set-pad" },
      h("p", {}, tr("Linked to Navidrome as {name}.", { name: d.username }), " ",
        d.running ? h("span", {}, h("span", { class: "spinner", "aria-hidden": "true" }), " Syncing…")
          : d.last ? tr("{n} in both. Last synced at {time}.", { n: plural(d.together, "favourite"), time: clock(d.last) }) : null),
      d.error ? h("p", { class: "fs-error", role: "alert" }, d.error) : null,
      d.held ? held() : null,
      did ? h("p", { class: "hint" }, tr("Last change: {what}.", { what: did })) : null,
      d.unmatched ? h("details", { class: "fs-more" }, h("summary", {}, tr("{n} only on one side", { n: plural(d.unmatched, "favourite") })),
        h("p", { class: "hint" }, "Codetta couldn't find these in the other library, so they were left alone. It looks again every hour."),
        h("ul", { class: "fs-missing" }, d.examples.map((x) => h("li", { dir: "auto", translate: "no" }, x)),
          d.unmatched > d.examples.length ? h("li", {}, tr("and {n} more", { n: d.unmatched - d.examples.length })) : null)) : null,
      h("div", { class: "set-inline set-nd-actions" },
        d.held ? null : h("button", { class: "btn", type: "button", disabled: d.running, onclick: (e) => run(e, "POST", "/api/navidrome/sync/now") }, icon("refresh"), "Sync now"),
        h("button", { class: "btn", type: "button", onclick: () => { editing = true; redraw(); } }, "Change…"),
        h("button", { class: "btn", type: "button", onclick: stop }, "Stop syncing")));
  }
  return draw();
}
