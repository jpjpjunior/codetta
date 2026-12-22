// Smart playlists: Navidrome's .nsp rules files, worked out by Codetta (core/smartplaylists.py).
// Settings → Listening → Smart playlists lists them, adds your own and edits them; Home shows them on a shelf.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, h, icon, setKids } from "./dom.js";
import { api } from "./api.js";
import { plural, toast } from "./state.js";
import { folderCache } from "./browse.js";
import { t as tr } from "./i18n.js";

const MAX_BYTES = 256 * 1024;

/** Ask for .nsp files and add each one. Resolves with the new list (or null: nothing added). */
export function addSmartFiles() {
  return new Promise((resolve) => {
    const pick = h("input", { type: "file", accept: ".nsp,.json,application/json", multiple: true, hidden: true });
    pick.addEventListener("change", async () => {
      let last = null, added = 0;
      for (const f of pick.files) {
        if (f.size > MAX_BYTES) { toast(tr("“{name}” is too big to be a smart playlist.", { name: f.name }), "error"); continue; }
        try {
          last = await api("POST", "/api/smart-playlists", { text: await f.text(), file: f.name });
          added += 1;
        } catch (err) { toast(err.message, "error"); }
      }
      pick.remove();
      if (added) {
        folderCache.clear(); // Home shows them
        toast(added === 1 ? "Smart playlist added" : tr("{n} smart playlists added", { n: added }), "success");
      }
      resolve(last);
    });
    document.body.append(pick);
    pick.click();
  });
}

// ---- The editor: new, edit (your own), or edit a copy (an .nsp file in your music folder) ---------------

const EXAMPLE = `{
  "all": [
    { "is": { "loved": true } },
    { "inTheLast": { "lastPlayed": 90 } }
  ],
  "sort": "random",
  "limit": 100
}`;
const RULES_HELP = "https://www.navidrome.org/docs/usage/smartplaylists/";

/** Open the editor. ``p``: {id} of one to edit (its rules are fetched), or null for a new one. Resolves
 *  with the new list once saved, or null. */
export async function openSmartEditor(p = null) {
  let start = { name: "", text: EXAMPLE, editable: true, key: "" };
  if (p?.id) {
    try { start = await api("GET", `/api/smart-playlists/${encodeURIComponent(p.id)}/text`); } catch (err) { toast(err.message, "error"); return null; }
  }
  const copy = !!p?.id && !start.editable; // an .nsp file in the music folder: saved as your own copy, the file left alone
  let name = copy ? tr("{name} (copy)", { name: start.name }) : start.name;
  let text = start.text;
  for (;;) {
    const nameBox = h("input", { class: "smart-name", type: "text", value: name, maxlength: 200, placeholder: "Loved lately", "aria-label": "Name" });
    const textBox = h("textarea", { class: "smart-text", rows: 12, spellcheck: "false", autocapitalize: "off", autocomplete: "off", "aria-label": "Rules" });
    textBox.value = text;
    const status = h("p", { class: "smart-status hint", "aria-live": "polite" });
    let timer = 0, asked = 0;
    const check = () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const mine = ++asked;
        let r;
        try { r = await api("POST", "/api/smart-playlists/check", { text: textBox.value, name: nameBox.value }); } catch { return; }
        if (mine !== asked) return;
        status.classList.toggle("smart-bad", !r.ok);
        status.textContent = !r.ok ? r.error : r.count == null ? "These rules read fine." : tr("{songs} right now.", { songs: plural(r.count, "song") });
      }, 350);
    };
    textBox.addEventListener("input", check);
    nameBox.addEventListener("input", check);
    check();
    const ok = await ask({
      title: copy ? "Edit a copy" : p?.id ? "Edit smart playlist" : "New smart playlist", cls: "smart-editor",
      message: copy ? "This one is a file in your music folder, which other apps may read too: your changes are saved as your own copy, and the file stays as it is." : "",
      details: h("div", { class: "smart-form" },
        h("label", { class: "field" }, h("span", { class: "field-label" }, "Name"), nameBox),
        h("label", { class: "field" }, h("span", { class: "field-label" }, "Rules"), textBox),
        status,
        h("p", { class: "hint" }, "Navidrome's smart playlist rules: all or any of is, contains, inTheLast, inTheRange and more, then sort and limit. ",
          h("a", { href: RULES_HELP, target: "_blank", rel: "noopener" }, "How the rules work", h("span", { "aria-hidden": "true" }, " ↗")))),
      confirmLabel: copy ? "Save the copy" : p?.id ? "Save" : "Create",
    });
    clearTimeout(timer);
    name = nameBox.value;
    text = textBox.value;
    if (!ok) return null;
    try {
      const body = { text, name: name.trim() };
      const d = start.editable && p?.id
        ? await api("PUT", `/api/smart-playlists/${encodeURIComponent(start.key)}`, body)
        : await api("POST", "/api/smart-playlists", body);
      folderCache.clear(); // Home shows them
      toast(p?.id && !copy ? "Saved" : "Smart playlist made", "success");
      return d;
    } catch (err) {
      toast(err.message, "error"); // and the editor opens again, with what you wrote
    }
  }
}

/** Where a smart playlist comes from, in a few words. */
function whence(p) {
  if (p.source === "library") return tr("In your music folder: {path}", { path: p.path });
  if (p.from === "navidrome") return "From Navidrome";
  return p.file ? tr("Added from {file}", { file: p.file }) : "Added here";
}

/** Settings → Listening → Smart playlists. */
export async function smartSettings() {
  let d = await api("GET", "/api/smart-playlists");
  const box = $("#set-smart");
  const redraw = () => setKids(box, draw());
  const remove = async (p) => {
    const yes = await ask({ title: tr("Remove “{name}”?", { name: p.name }), message: "Only the smart playlist goes: no songs are touched.",
      confirmLabel: "Remove", danger: true });
    if (!yes) return;
    try { d = await api("DELETE", `/api/smart-playlists/${encodeURIComponent(p.key)}`); folderCache.clear(); toast("Removed", "success"); }
    catch (err) { toast(err.message, "error"); }
    redraw();
  };
  const item = (p) => h("div", { class: "switch-row set-row smart-row" },
    h("span", { class: "switch-text" },
      h("span", { class: "switch-title", dir: "auto", translate: "no" }, p.name),
      h("span", { class: "switch-sub", dir: "auto" }, [p.error ? "" : plural(p.count, "song"), whence(p)].filter(Boolean).join(" · ")),
      p.error ? h("span", { class: "switch-sub smart-error" }, tr("Can't read its rules: {why}", { why: p.error })) : null),
    h("span", { class: "smart-row-buttons" },
      h("button", { class: "btn small", type: "button", onclick: async () => { const got = await openSmartEditor(p); if (got) { d = got; redraw(); } } },
        p.source === "yours" ? "Edit" : "Edit a copy"),
      p.source === "yours" ? h("button", { class: "btn small", type: "button", onclick: () => remove(p) }, "Remove") : null));
  const draw = () => [
    h("div", { class: "switch-row set-row" },
      h("span", { class: "switch-text" },
        h("span", { class: "switch-title" }, "Smart playlists"),
        h("span", { class: "switch-sub" }, "Navidrome's .nsp files: rules that pick the songs (loved, rated, played lately, a genre, a decade…). Codetta reads the ones in your music folder and any you add here, and keeps them up to date as you listen. They're on Home and in your music apps.")),
      h("span", { class: "smart-row-buttons" },
        h("button", { class: "btn small", type: "button", onclick: async () => { const got = await openSmartEditor(); if (got) { d = got; redraw(); } } },
          icon("plus"), "New"),
        h("button", { class: "btn small", type: "button", onclick: async () => { const got = await addSmartFiles(); if (got) { d = got; redraw(); } } },
          "Add .nsp file"))),
    d.playlists.map(item),
    !d.playlists.length ? h("p", { class: "hint set-pad" }, d.looking ? "Looking for .nsp files in your music folder…"
      : "None yet. Add an .nsp file, put one in your music folder, or bring yours in from Navidrome (below).") : null,
  ];
  return draw();
}
