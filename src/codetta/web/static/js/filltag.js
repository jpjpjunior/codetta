// Fill a tag from a pattern: albumartistsort = $swapprefix({albumartist}), date = $left({date},4)…
// foobar2000's "Format value from other fields", Mp3tag's "Format value". The pattern is the same
// language as Organize's names (core/patterns.py), so the Functions list is shared (library.js).
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, closeDialog, h, openDialog, setKids } from "./dom.js";
import { api } from "./api.js";
import { apiInParts, lookingIn, writingOn } from "./inparts.js";
import { changeLine, plural, state, toast } from "./state.js";
import { folderCache, loadFolder } from "./browse.js";
import { refreshActivity } from "./activity.js";
import { fieldLabel } from "./editor.js";
import { functionList } from "./library.js";
import { t as tr } from "./i18n.js";

const ft = { target: null, label: "", timer: null, token: 0, el: {}, functions: null };
// Tags people fill from others most; any tag name can be typed.
const TAGS = ["albumartistsort", "artistsort", "albumsort", "titlesort", "title", "artist", "album", "albumartist",
  "date", "genre", "comment", "grouping", "composer", "label", "catalognumber"];
const CHIPS = ["{albumartist}", "{artist}", "{album}", "{title}", "{year}", "{track}", "{genre}", "{label}", "{catalognumber}"];
// Ready-made ideas: [what it does, tag, pattern].
const IDEAS = [
  ["Sort names: The Beatles → Beatles, The", "albumartistsort", "$swapprefix({albumartist})"],
  ["Artist sort names the same way", "artistsort", "$swapprefix({artist})"],
  ["Only the year in the date", "date", "$left({date},4)"],
  ["Capitalize each word of titles", "title", "$caps2({title})"],
  ["Label and catalog number in the comment", "comment", "{label}[ {catalognumber}]"],
  ["Plain letters in titles (Björk → Bjork)", "title", "$ascii({title})"],
];

export async function openFillTag(target, label) {
  ft.target = target; ft.label = tr(label);
  if (!ft.functions) {
    try { ft.functions = (await api("GET", "/api/organize/settings")).functions; } catch { ft.functions = []; }
  }
  const el = ft.el;
  el.tag = h("input", { type: "text", maxlength: "64", spellcheck: "false", autocomplete: "off", autocapitalize: "off",
    list: "ft-tags", placeholder: "albumartistsort", "aria-label": "Tag to fill", class: "ft-tag", translate: "no" });
  el.pattern = h("input", { type: "text", maxlength: "2000", spellcheck: "false", autocomplete: "off", autocapitalize: "off",
    placeholder: "$swapprefix({albumartist})", "aria-label": "Pattern", class: "org-pattern" });
  for (const x of [el.tag, el.pattern]) x.addEventListener("input", () => previewSoon());
  const insert = (text) => {
    const [a, b] = [el.pattern.selectionStart ?? el.pattern.value.length, el.pattern.selectionEnd ?? el.pattern.value.length];
    el.pattern.setRangeText(text, a, b, "end");
    el.pattern.focus();
    previewSoon(0);
  };
  const ideas = h("select", { "aria-label": "Ideas" },
    h("option", { value: "" }, "Ideas…"), IDEAS.map(([what], i) => h("option", { value: String(i) }, what)));
  ideas.addEventListener("change", () => {
    const idea = IDEAS[Number(ideas.value)];
    ideas.value = "";
    if (!idea) return;
    el.tag.value = idea[1]; el.pattern.value = idea[2];
    previewSoon(0);
  });
  setKids($("#filltag-body"),
    h("p", { class: "mb-lead" }, `Fill one tag of ${ft.label} from their other tags. You see every change before anything is written, and Activity can undo it.`),
    h("div", { class: "ft-grid" },
      h("label", { class: "field" }, h("span", { class: "field-label" }, "Tag to fill"), el.tag,
        h("datalist", { id: "ft-tags" }, TAGS.map((t) => h("option", { value: t }, fieldLabel(t))))),
      h("label", { class: "field" }, h("span", { class: "field-label" }, "Pattern"), el.pattern)),
    h("div", { class: "org-tokens ft-tokens", role: "group", "aria-label": "Insert" },
      CHIPS.map((c) => h("button", { type: "button", class: "chip-btn", translate: "no", onclick: () => insert(c) }, c)), ideas),
    functionList(ft.functions, insert),
    h("p", { class: "hint" }, "The same tags and functions as Organize's names. A song where the pattern comes out empty keeps its tag as it is. Using the tag you fill, like $caps2({title}) into title, works on each of its values, so a second artist is never lost."),
    h("div", { class: "rep-preview", id: "filltag-preview" }, h("p", { class: "hint" }, "Choose a tag and write a pattern to see the changes.")));
  setKids($("#filltag-foot"), h("span", { class: "spacer" }),
    h("button", { class: "btn", type: "button", "data-close": true }, "Cancel"),
    h("button", { class: "btn primary", type: "button", id: "filltag-apply", disabled: true, onclick: apply }, "Fill"));
  openDialog($("#filltag-dialog"));
  el.tag.focus();
}

function body(dry) {
  return { ...ft.target, tag: ft.el.tag.value.trim(), pattern: ft.el.pattern.value, dry_run: dry };
}

function previewSoon(wait = 300) {
  clearTimeout(ft.timer);
  ft.timer = setTimeout(preview, wait);
}

async function preview() {
  const box = $("#filltag-preview");
  const go = $("#filltag-apply");
  if (!ft.el.tag.value.trim() || !ft.el.pattern.value.trim()) {
    setKids(box, h("p", { class: "hint" }, "Choose a tag and write a pattern to see the changes."));
    go.disabled = true; go.textContent = "Fill";
    return;
  }
  const token = ++ft.token;
  setKids(box, h("p", { class: "hint mbx-wait" }, h("span", { class: "spinner", "aria-hidden": "true" }), "Looking…"));
  try {
    const d = await apiInParts("POST", "/api/tracks/format", body(true), { progress: lookingIn(box), stopped: () => token !== ft.token || !$("#filltag-dialog").open });
    if (!d || token !== ft.token) return;
    go.disabled = !d.changing;
    go.textContent = d.changing ? `Fill ${plural(d.changing, "song")}` : "Fill";
    setKids(box,
      h("p", { class: "rep-count" }, changeLine(d)),
      d.empty ? h("p", { class: "hint" }, d.empty === 1 ? "1 song keeps its tag: the pattern came out empty for it."
        : `${d.empty} songs keep their tag: the pattern came out empty for them.`) : null,
      d.preview.length ? h("ul", { class: "rep-list" }, d.preview.slice(0, 200).map((p) => h("li", {},
        h("span", { class: "rep-file", dir: "auto" }, p.path.split("/").pop()),
        p.changes.map((ch) => h("span", { class: "rep-change" }, h("b", {}, fieldLabel(ch.key)), " ",
          ch.old ? [h("del", { dir: "auto" }, ch.old), " → "] : null, h("ins", { dir: "auto" }, ch.new)))))) : null,
      d.changing > Math.min(200, d.preview.length) ? h("p", { class: "hint" }, `…and ${d.changing - Math.min(200, d.preview.length)} more`) : null);
  } catch (err) {
    if (token !== ft.token) return;
    go.disabled = true;
    setKids(box, h("p", { class: "field-error" }, err.message));
  }
}

async function apply() {
  const go = $("#filltag-apply");
  go.disabled = true; go.textContent = "Writing…";
  try {
    const d = await apiInParts("POST", "/api/tracks/format", body(false), { progress: writingOn(go) });
    closeDialog($("#filltag-dialog"));
    toast(d.failed ? `Changed ${d.changed}, ${d.failed} couldn't be changed` : `Filled in ${plural(d.changed, "song")}. Undo is in Activity.`,
      d.failed ? "error" : "success");
    folderCache.clear();
    refreshActivity();
    loadFolder(state.path, { keepScroll: true });
  } catch (err) {
    toast(err.message, "error");
    go.disabled = false; go.textContent = "Fill";
  }
}
