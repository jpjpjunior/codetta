// A playlist's cover: a picture of your own, the one beside its saved file, or its first song's.
// Server: routes/listening.py (playlists), core/playlistcovers.py.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { ask, h, icon, setKids } from "./dom.js";
import { api } from "./api.js";
import { TILE, toast } from "./state.js";
import { canvasToBlob, decodeImage } from "./account.js";
import { popMenu } from "./tools.js";
import { favouritesChanged } from "./yours.js";

const COVER_SIZE = 1000; // px: what the server keeps

/** A playlist's cover as an image (a note when it has none), for cards, the sidebar and its page.
 *  ``p``: its id, ``cover`` (the key of a cover of its own, or "") and ``first`` (its first song). */
export function playlistCover(p, size) {
  const note = () => icon("note");
  const song = () => (p.first ? h("img", { src: `/api/art?path=${encodeURIComponent(p.first)}&size=${size}`, alt: "", loading: "lazy", decoding: "async",
    onerror: (e) => e.currentTarget.replaceWith(note()) }) : note());
  return p.cover ? h("img", { src: `/api/playlists/${p.id}/cover?size=${size}&v=${encodeURIComponent(p.cover)}`, alt: "", loading: "lazy", decoding: "async",
    onerror: (e) => e.currentTarget.replaceWith(song()) }) : song();
}

/** The cover on the playlist's page: tap it to change it. */
export const coverButton = (f) => h("button", { class: "yours-album-cover pl-cover", type: "button", "aria-haspopup": "menu",
  "aria-label": "Change the cover", title: "Change the cover", onclick: (e) => coverMenu(e.currentTarget, f) },
playlistCover({ id: f.yours.id, cover: f.yours.cover, first: f.tracks[0]?.path }, 1000), h("span", { class: "pl-cover-edit", "aria-hidden": "true" }, icon("pencil")));

async function save(run, said) {
  try { favouritesChanged(await run()); toast(said, "success"); } catch (err) { toast(err.message, "error"); }
}

function coverMenu(anchor, f) {
  const item = (ico, label, run) => h("button", { class: "tools-item", type: "button", role: "menuitem", onclick: () => { menu.remove(); run(); } }, icon(ico), label);
  const menu = h("div", { class: "tools-menu", role: "menu" }, h("div", { class: "tools-head", role: "presentation" }, "Cover"),
    item("upload", "Choose a photo…", () => choosePhoto(f)),
    f.tracks.some((t) => t.art) ? item("note", "Use a song's cover…", () => chooseSong(f)) : null,
    f.yours.own_cover ? item("undo", "Remove this cover", () => save(() => api("DELETE", `/api/playlists/${f.yours.id}/cover`), "Cover removed")) : null);
  popMenu(anchor, menu);
}

/** A photo from this device, cropped to its middle square and shrunk here, so only that is sent. */
function choosePhoto(f) {
  const input = h("input", { type: "file", accept: "image/*", hidden: true });
  input.addEventListener("change", async () => {
    const file = input.files[0];
    input.remove();
    if (!file) return;
    let image;
    try { image = await decodeImage(file); } catch { toast("That file isn't an image Codetta can open. Try JPEG, PNG or WebP.", "error"); return; }
    const w = image.width || image.naturalWidth, tall = image.height || image.naturalHeight, side = Math.min(w, tall);
    const canvas = h("canvas", { width: COVER_SIZE, height: COVER_SIZE });
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(image, (w - side) / 2, (tall - side) / 2, side, side, 0, 0, COVER_SIZE, COVER_SIZE);
    const blob = await canvasToBlob(canvas, "image/jpeg", 0.9);
    await save(() => putPicture(`/api/playlists/${f.yours.id}/cover`, blob), "Cover changed");
  });
  document.body.append(input); // iPhones only open the picker for an input that's in the page
  input.click();
}

async function putPicture(url, blob) {
  const res = await fetch(url, { method: "PUT", body: blob, headers: { "Content-Type": "image/jpeg" } });
  const d = await res.json().catch(() => null);
  if (!res.ok) throw new Error((d && d.detail) || `Upload failed (${res.status})`);
  return d;
}

/** One of its songs' covers, each album once. */
async function chooseSong(f) {
  const seen = new Map();
  for (const t of f.tracks) if (t.art && !seen.has(t.art.hash || t.path)) seen.set(t.art.hash || t.path, t);
  let picked = null;
  const grid = h("div", { class: "pl-pick", role: "radiogroup", "aria-label": "Covers in this playlist" });
  setKids(grid, [...seen.values()].slice(0, 60).map((t) => h("button", { class: "pl-pick-one", type: "button", role: "radio", "aria-checked": "false",
    "aria-label": t.tags?.album?.[0] || t.tags?.title?.[0] || t.name, onclick: (e) => {
      picked = t;
      for (const b of grid.children) b.setAttribute("aria-checked", String(b === e.currentTarget));
    } }, h("img", { src: `/api/art?path=${encodeURIComponent(t.path)}${t.art.hash ? `&v=${t.art.hash}` : ""}&size=${TILE}`, alt: "", loading: "lazy", decoding: "async" }))));
  if (await ask({ title: "Use a song's cover", details: grid, confirmLabel: "Use this cover" }) && picked) {
    await save(() => api("PUT", `/api/playlists/${f.yours.id}/cover?path=${encodeURIComponent(picked.path)}`), "Cover changed");
  }
}
