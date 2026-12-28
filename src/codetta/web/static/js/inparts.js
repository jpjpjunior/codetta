// Big jobs in parts: the server takes 1,000 songs in one request, a library can have many thousands.
// Each part is whole albums (disc numbers and album volume are worked out per album), the answers are
// added up into one, and whoever asked can say how far it is.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { h } from "./dom.js";
import { api } from "./api.js";
import { t as tr } from "./i18n.js";

export const PART = 1000;
const DISC = /^(cd|disc|disk)[\s_.-]*\d+\b/i; // as the server's DISC_FOLDER

/** The album folder a song is in: its folder, or the one above a disc folder ("CD2"). */
function albumOf(path) {
  const up = path.split("/").slice(0, -1);
  if (DISC.test(up.at(-1) || "")) up.pop();
  return up.join("/");
}

/** ``paths`` in parts of at most ``size``, albums kept whole (one with more songs than that is split). */
export function inParts(paths, size = PART) {
  if (paths.length <= size) return [paths];
  const albums = new Map();
  for (const p of paths) {
    const key = albumOf(p);
    if (!albums.has(key)) albums.set(key, []);
    albums.get(key).push(p);
  }
  const parts = [[]];
  for (const songs of albums.values()) {
    if (parts.at(-1).length && parts.at(-1).length + songs.length > size) parts.push([]);
    for (const p of songs) {
      if (parts.at(-1).length >= size) parts.push([]);
      parts.at(-1).push(p);
    }
  }
  return parts;
}

/** Two answers as one: counts added up, lists joined, anything else as the first one said. */
export function addUp(a, b) {
  if (!a) return b;
  if (Array.isArray(a)) return a.concat(b);
  const out = { ...a };
  for (const [k, v] of Object.entries(b)) {
    if (typeof v === "number" && typeof a[k] === "number") out[k] = a[k] + v;
    else if (Array.isArray(v) && Array.isArray(a[k])) out[k] = a[k].concat(v);
    else if (!(k in a)) out[k] = v;
  }
  return out;
}

/** ``api()`` for a job on any number of songs: ``body.paths``, or a folder the server hands out in parts
 *  (it answers ``next``, where to go on). ``progress(done, total)`` before each part of a job that has
 *  several; ``stopped()`` true ends it between parts (the answer is null then); ``carry(body, answer)``
 *  gives the next parts what the first one settled. */
export async function apiInParts(method, url, body, { size = PART, progress = null, stopped = null, carry = null } = {}) {
  const parts = body.paths?.length ? inParts(body.paths, size) : null;
  let sum = null, done = 0, total = parts ? body.paths.length : 0;
  for (let i = 0, start = body.start; ; i++) {
    if (i && stopped?.()) return null;
    if (progress && (parts ? parts.length > 1 : i > 0)) progress(done, total);
    let d;
    try {
      d = await api(method, url, parts ? { ...body, paths: parts[i] } : { ...body, ...(start == null ? {} : { start }) });
    } catch (err) {
      if (!i || body.dry_run) throw err;
      throw new Error(tr("Stopped after {done} of {total} songs: {error} What's done is in Activity.", { done, total, error: err.message }), { cause: err });
    }
    if (carry) body = carry(body, d);
    if (parts) done += parts[i].length;
    else if (d.next != null) { start = done = d.next; total = d.total; }
    sum = addUp(sum, d);
    if (parts ? i + 1 >= parts.length : d.next == null) return sum;
  }
}

/** "Looking… 2000 of 8000 songs", in a preview while it's being worked out. */
export const lookingIn = (box) => (done, total) => {
  const p = box.querySelector(".mbx-wait");
  if (p) p.lastChild.textContent = tr("Looking… {done} of {total} songs", { done, total });
};

/** "Writing… 2000 of 8000", on the button that started it. */
export const writingOn = (button) => (done, total) => { button.textContent = tr("Writing… {done} of {total}", { done, total }); };

/** A note that stays while a long job without a window of its own runs. Returns { progress, end }. */
export function jobNote(text) {
  let el = null;
  const end = () => { el?.remove(); el = null; };
  return {
    end,
    progress: (done, total) => {
      if (!el) {
        el = h("div", { class: "toast", role: "status" }, h("span", { class: "spinner", "aria-hidden": "true" }), h("span", {}, ""));
        document.getElementById("toasts").append(el);
      }
      el.lastChild.textContent = tr(text, { done, total });
    },
  };
}
