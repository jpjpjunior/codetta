// Save covers as files: each album's embedded cover as cover.jpg (or folder.jpg / front.jpg) next to
// the music, for players that look for a file, and if you like taken out of the songs so they're
// smaller (Codetta and music apps then show the file). Part of Codetta's page; app.js is the entry point.

import { $, closeDialog, h, openDialog, setKids } from "./dom.js";
import { api } from "./api.js";
import { apiInParts, lookingIn, writingOn } from "./inparts.js";
import { plural, state, toast } from "./state.js";
import { folderCache, loadFolder } from "./browse.js";
import { refreshActivity } from "./activity.js";
import { folderCovers } from "./tools.js";
import { t as tr } from "./i18n.js";

const ce = { target: null, label: "", token: 0, el: {} };

export function openCoverExport(target, label) {
  ce.target = target; ce.label = tr(label);
  const el = ce.el;
  el.name = h("select", { "aria-label": "File name" },
    [["cover", "cover.jpg"], ["folder", "folder.jpg"], ["front", "front.jpg"]].map(([v, l]) => h("option", { value: v, translate: "no" }, l)));
  el.replace = h("input", { type: "checkbox" });
  el.strip = h("input", { type: "checkbox" });
  el.name.addEventListener("change", preview);
  el.replace.addEventListener("change", preview);
  el.strip.addEventListener("change", preview);
  setKids($("#ce-body"),
    h("p", { class: "mb-lead" }, `Save the cover inside each album of ${ce.label} as an image file in its folder, for players and apps that look for one (Plex, Jellyfin, Kodi, file browsers).`),
    h("div", { class: "rep-grid" }, h("label", { class: "field" }, h("span", { class: "field-label" }, "File name"), el.name)),
    h("p", { class: "hint" }, "A PNG cover is saved as .png. Disc folders count as part of their album."),
    h("div", { class: "rep-options" },
      h("label", { class: "rep-check" }, el.replace, "Replace image files of that name already there"),
      h("label", { class: "rep-check" }, el.strip, "Take the covers out of the songs")),
    h("p", { class: "hint" }, "Each song gets smaller, which helps when phones keep music offline. Codetta, music apps, Navidrome, Plex and Jellyfin show the cover file instead; a few car stereos and simple players only show covers inside the song. Undo in Activity puts them back."),
    h("div", { class: "rep-preview", id: "ce-preview" }));
  setKids($("#ce-foot"), h("span", { class: "spacer" }),
    h("button", { class: "btn", type: "button", "data-close": true }, "Cancel"),
    h("button", { class: "btn primary", type: "button", id: "ce-apply", disabled: true, onclick: apply }, "Save covers"));
  openDialog($("#ce-dialog"));
  preview();
}

const body = (dry) => ({ ...ce.target, name: ce.el.name.value, replace: ce.el.replace.checked, strip: ce.el.strip.checked, dry_run: dry });
const kb = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`);
const folderName = (f) => f.split("/").pop() || tr("Library");

/** What happens to the covers inside the songs, when taking them out is ticked. */
function stripText(p) {
  if (!ce.el.strip.checked || p.status === "no_cover") return "";
  if (p.strip_blocked) return ` · songs keep their covers (${p.strip_blocked} there would show instead)`;
  if (p.status === "exists") return " · songs keep their covers";
  return p.strip ? ` · out of ${plural(p.strip, "song")}, ${kb(p.strip_bytes)} smaller` : "";
}

function statusText(p) {
  if (p.status === "write") return `Saves ${p.file} (${p.width && p.height ? `${p.width} × ${p.height}, ` : ""}${kb(p.size)})`;
  if (p.status === "replace") return `Replaces ${p.file} (${p.width && p.height ? `${p.width} × ${p.height}, ` : ""}${kb(p.size)})`;
  if (p.status === "exists") return `Keeps its own ${p.existing}`;
  if (p.status === "same") return `${p.file} is already this cover`;
  return "No embedded cover";
}

async function preview() {
  const box = $("#ce-preview");
  const go = $("#ce-apply");
  const token = ++ce.token;
  setKids(box, h("p", { class: "hint mbx-wait" }, h("span", { class: "spinner", "aria-hidden": "true" }), "Looking…"));
  try {
    const d = await apiInParts("POST", "/api/covers/export", body(true), { progress: lookingIn(box), stopped: () => token !== ce.token || !$("#ce-dialog").open });
    if (!d || token !== ce.token) return;
    const stripping = ce.el.strip.checked ? d.stripping : 0;
    go.disabled = !d.writing && !stripping;
    go.textContent = d.writing && stripping ? "Save and take out" : d.writing ? `Save ${plural(d.writing, "cover")}`
      : stripping ? `Take out of ${plural(stripping, "song")}` : "Save covers";
    const count = d.writing === 1 ? `1 album of ${d.albums} would get a cover file` : d.writing ? `${plural(d.writing, "album")} of ${d.albums} would get a cover file`
      : stripping ? "" : `Nothing to save in ${plural(d.albums, "album")}.`;
    setKids(box,
      count ? h("p", { class: "rep-count" }, count) : null,
      stripping ? h("p", { class: "rep-count" }, `Covers come out of ${plural(stripping, "song")}: ${kb(d.strip_bytes)} smaller in all`) : null,
      h("ul", { class: "rep-list" }, d.preview.slice(0, 300).map((p) => h("li", { class: ["write", "replace"].includes(p.status) || (ce.el.strip.checked && p.strip) ? null : "ce-skip" },
        h("span", { class: "rep-file", dir: "auto" }, folderName(p.folder)),
        h("span", { class: "rep-change" }, statusText(p) + stripText(p))))));
  } catch (err) {
    if (token !== ce.token) return;
    go.disabled = true;
    setKids(box, h("p", { class: "field-error" }, err.message));
  }
}

async function apply() {
  const go = $("#ce-apply");
  go.disabled = true; go.textContent = "Saving…";
  try {
    const d = await apiInParts("POST", "/api/covers/export", body(false), { progress: writingOn(go) });
    closeDialog($("#ce-dialog"));
    const saved = `Saved ${plural(d.written, "cover")}`;
    const out = `taken out of ${plural(d.stripped, "song")}`;
    const done = !d.stripped ? saved : d.written ? `${saved}, ${out}` : `Covers ${out}`;
    toast(d.failed ? `${done}. ${d.failed} couldn't be changed` : `${done}. Undo is in Activity.`, d.failed ? "error" : "success");
    folderCache.clear(); folderCovers.clear();
    refreshActivity();
    loadFolder(state.path, { keepScroll: true });
  } catch (err) {
    toast(err.message, "error");
    go.disabled = false; go.textContent = "Save covers";
  }
}
