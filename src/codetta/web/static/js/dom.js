// Tiny DOM helpers (h, $, icons) and motion helpers.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

// ---- Tiny DOM helpers ----------------------------------------------------------

export const $ = (sel, root = document) => root.querySelector(sel);

/** Create an element: h("div", {class: "x", onclick: fn}, child, "text", ...) */
/** Sentences side by side, each its own text (a translation matches whole sentences). */
export const sentences = (list) => list.flatMap((s, i) => (i ? [" ", h("span", {}, s)] : [h("span", {}, s)]));

/** A quiet line saying what's being looked up online ("Looking for a bio on Wikipedia…"), shown only
 *  if the answer takes a moment, so a quick (already kept) answer never flashes it. */
export function lookingFor(text, delay = 500) {
  const el = h("p", { class: "looking-for", role: "status", hidden: true }, text);
  setTimeout(() => { el.hidden = false; }, delay);
  return el;
}

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (["value", "checked", "disabled", "indeterminate", "open"].includes(k)) el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  // dir="auto" marks the user's own text (titles, artists, folder names): never translated.
  if (attrs?.dir === "auto" && !("translate" in attrs) && tag !== "input" && tag !== "textarea") el.setAttribute("translate", "no");
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : String(c));
  }
  return el;
}

/** Like el.replaceChildren(...), but skips null/false (which would render as "null"). */
// Actions still waiting for an answer, by the button's data-act name (such as "skip:<album>").
const inFlight = new Set();

function markWorking(el) {
  if (el.classList.contains("working")) return;
  el.classList.add("working");
  el.setAttribute("aria-busy", "true");
  el.prepend(h("span", { class: "spinner working-spin", "aria-hidden": "true" }));
}

function unmarkWorking(el) {
  el.classList.remove("working");
  el.removeAttribute("aria-busy");
  el.querySelector(":scope > .working-spin")?.remove();
}

/** While fn runs, show it on the button that started it: a spinner inside, and a second press does nothing.
 *  For actions that wait on the server (or on slskd), so a tap never looks ignored. A button with a
 *  data-act name keeps its spinner when its window redraws: see restoreWorking. */
export async function working(el, fn) {
  if (!el?.classList) return fn();
  const key = el.dataset.act || null;
  if (el.classList.contains("working") || (key && inFlight.has(key))) return undefined;
  if (key) inFlight.add(key);
  markWorking(el);
  try { return await fn(); } finally {
    if (key) {
      inFlight.delete(key);
      for (const b of document.querySelectorAll(`[data-act="${CSS.escape(key)}"]`)) unmarkWorking(b);
    }
    unmarkWorking(el);
  }
}

/** After a window redraws: put the spinner back on buttons whose action is still running. */
export function restoreWorking(...roots) {
  if (!inFlight.size) return;
  for (const root of roots) {
    for (const el of root.querySelectorAll("[data-act]")) if (inFlight.has(el.dataset.act)) markWorking(el);
  }
}

export function setKids(el, ...kids) {
  el.replaceChildren(...kids.flat(Infinity).filter((k) => k != null && k !== false));
}

// ---- Motion helpers ------------------------------------------------------------------

export const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Play an exit animation (CSS class ``cls``), then call ``done``. Instant with reduced motion. */
export function playOut(el, cls, done) {
  if (reducedMotion() || el.hidden) { done(); return; }
  let finished = false;
  const finish = () => {
    if (finished) return;
    finished = true;
    el.classList.remove(cls);
    done();
  };
  el.classList.add(cls);
  el.addEventListener("animationend", finish, { once: true });
  setTimeout(finish, 400); // safety net if the animation doesn't run
}

/** Restart an entrance animation class on an element. */
export function replay(el, cls) {
  el.classList.remove("nav-forward", "nav-back", "nav-fade", cls);
  void el.offsetWidth; // force reflow so the animation starts again
  el.classList.add(cls);
}

/**
 * Codetta's own confirmation sheet. Resolves true (confirmed) or false.
 * ask({ title, message, details, confirmLabel, cancelLabel, danger })
 */
export function ask({ title, message = "", details = null, confirmLabel = "OK", cancelLabel = "Cancel", danger = false, cls = "" }) {
  return new Promise((resolve) => {
    const d = $("#confirm-dialog");
    if (d.extraCls?.length) d.classList.remove(...d.extraCls); // from the last ask()
    d.extraCls = cls ? cls.split(" ") : [];
    if (d.extraCls.length) d.classList.add(...d.extraCls);
    const ok = $("#confirm-ok");
    const cancel = $("#confirm-cancel");
    $("#confirm-title").textContent = title;
    setKids($("#confirm-body"), message ? h("p", { class: "confirm-msg" }, message) : null, details);
    ok.textContent = confirmLabel;
    ok.className = `btn ${danger ? "danger-fill" : "primary"}`;
    cancel.hidden = cancelLabel == null;
    cancel.textContent = cancelLabel ?? "";
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      closeDialog(d);
      resolve(value);
    };
    ok.onclick = () => finish(true);
    cancel.onclick = () => finish(false);
    // Escape or a tap outside: dismissed, not the second button. It answers null (falsy, so "if (!ok)" still
    // reads it as no), and a dialog whose second button does something (Import and match) can tell it apart.
    d.oncancel = (e) => { e.preventDefault(); finish(null); }; // Escape
    d.onclick = (e) => { if (e.target === d) finish(null); }; // backdrop
    openDialog(d);
    setTimeout(() => (danger ? cancel : ok).focus(), 60); // safe default for destructive actions
  });
}

/** Covers come in every shape: CD and vinyl squares, a Japanese CD with its obi (taller), a cassette
 *  J-card, a long soundtrack sleeve. In a square spot, a cover that isn't square keeps its own shape:
 *  it's as wide (or as tall) as the spot, the rest of the spot is left empty, and the rounded corners
 *  and shadow are the cover's own, so it lines up with the squares around it without anything added
 *  or cut. Returns the image (for chaining). */
export function fitCover(img) { // for the square spots: grids, rows, small tiles
  const check = () => {
    const r = img.naturalWidth && img.naturalHeight ? img.naturalWidth / img.naturalHeight : 1;
    const box = img.parentElement;
    if (!box) return;
    if (Math.abs(r - 1) < 0.04) { box.classList.remove("cover-shaped", "cover-wide", "cover-tall"); return; }
    box.style.setProperty("--ar", r.toFixed(4));
    box.classList.add("cover-shaped", r > 1 ? "cover-wide" : "cover-tall");
  };
  if (img.complete && img.naturalWidth) setTimeout(check, 0); else img.addEventListener("load", check, { once: true });
  return img;
}

/** Put a floating menu on the page. Opened from inside a window (a <dialog>, such as the player), it
 *  joins the browser's top layer beside it; left in the page, the window would cover it. */
export function floatMenu(menu, from = null) {
  const win = from?.closest?.("dialog[open]") || null;
  (win || document.body).append(menu); // inside the window: while it's open, the page outside it can't be touched
  if (win && typeof menu.showPopover === "function") {
    menu.popover = "manual"; // and in the top layer, so the window's own edges don't cut it off
    menu.showPopover();
  }
}

/** A big cover in a box of its own (an album's page, the player): the box takes the cover's shape
 *  instead of a square, so the whole cover shows with nothing added around it. ``--ar`` on the box is
 *  width / height; the stylesheet sizes the box from it. Returns the image (for chaining). */
export function ownShape(img) {
  const apply = () => {
    const box = img.parentElement;
    if (!box || !img.naturalWidth || !img.naturalHeight) return;
    box.style.setProperty("--ar", String(coverRatio({ width: img.naturalWidth, height: img.naturalHeight })));
    box.classList.add("cover-shape");
  };
  if (img.complete && img.naturalWidth) queueMicrotask(apply); else img.addEventListener("load", apply, { once: true });
  return img;
}

/** The shape of a cover (width / height) from what the server knows, kept within shapes worth drawing. */
export const coverRatio = (art) => (art?.width && art?.height ? Math.min(3.2, Math.max(0.45, art.width / art.height)) : 1);

/** The open windows, oldest first: one with another over it is blurred like the page is (``under`` in app.css). */
let windows = [];
function stackWindow(dialog, open) {
  windows = windows.filter((d) => d !== dialog && d.open);
  dialog.classList.remove("under");
  if (open) windows.push(dialog);
  windows.forEach((d, i) => d.classList.toggle("under", i < windows.length - 1));
}
document.addEventListener("close", (e) => { if (e.target instanceof HTMLDialogElement) stackWindow(e.target, false); }, true);

export function closeDialog(dialog) {
  if (!dialog.open || dialog.classList.contains("closing")) return;
  stackWindow(dialog, false);
  dialog.cancelClose = false;
  playOut(dialog, "closing", () => { if (!dialog.cancelClose) dialog.close(); });
}

export function openDialog(dialog) {
  if (dialog.open) {
    // Reopened while its close animation was still playing: keep it open.
    dialog.cancelClose = true;
    dialog.classList.remove("closing");
    stackWindow(dialog, true);
    return;
  }
  dialog.showModal();
  stackWindow(dialog, true);
  // The browser focuses the first control, usually the close button, and Safari then draws a
  // focus ring around it even after a tap. Focus the sheet itself instead (Tab still goes
  // straight to the first control); a field meant to get focus (autofocus) keeps it.
  if (document.activeElement?.matches("[data-close], .sheet-head .icon-btn, .cc-toggle")) {
    dialog.tabIndex = -1;
    dialog.focus({ preventScroll: true });
  }
}

const ICONS = {
  discogs: '<svg class="brand-logo" viewBox="0 0 20 20"><path fill-rule="evenodd" d="M10 1a9 9 0 1 1 0 18 9 9 0 0 1 0-18zm0 3.2a5.8 5.8 0 1 0 0 11.6 5.8 5.8 0 0 0 0-11.6zm0 4.3a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3z"/><path d="M10 6.4a3.6 3.6 0 0 0-3.6 3.6" fill="none" stroke="currentColor" stroke-width=".9" opacity=".55"/></svg>',
  volume: '<svg viewBox="0 0 20 20"><path d="M3.5 8v4h3l4 3.5v-11l-4 3.5z"/><path d="M13.5 7.5a3.5 3.5 0 0 1 0 5M15.5 5.5a6.3 6.3 0 0 1 0 9"/></svg>',
  download: '<svg viewBox="0 0 20 20"><path d="M10 3.5V13M6 9l4 4 4-4M3.5 12.5v2A1.5 1.5 0 0 0 5 16h10a1.5 1.5 0 0 0 1.5-1.5v-2"/></svg>',
  upload: '<svg viewBox="0 0 20 20"><path d="M10 13V3.5M6 7.5l4-4 4 4M3.5 12.5v2A1.5 1.5 0 0 0 5 16h10a1.5 1.5 0 0 0 1.5-1.5v-2"/></svg>',
  tag: '<svg viewBox="0 0 20 20"><path d="M3.5 4.5v4.8l7.2 7.2a1.4 1.4 0 0 0 2 0l3.8-3.8a1.4 1.4 0 0 0 0-2L9.3 3.5H4.5a1 1 0 0 0-1 1Z"/><circle cx="6.8" cy="6.8" r="1.1"/></svg>',
  info: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="7.5"/><path d="M10 9v5M10 6.2v.1"/></svg>',
  trash: '<svg viewBox="0 0 20 20"><path d="M3.5 5.5h13M8 5.5V4h4v1.5M5.5 5.5l.8 10.5h7.4l.8-10.5M8.5 8.5v5M11.5 8.5v5"/></svg>',
  move: '<svg viewBox="0 0 20 20"><path d="M2.5 5.5a1.5 1.5 0 0 1 1.5-1.5h3.6l1.8 2H16a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 16 16H4a1.5 1.5 0 0 1-1.5-1.5z"/><path d="M8 11h5m-2-2 2 2-2 2"/></svg>',
  folder: '<svg viewBox="0 0 20 20"><path d="M2.5 5.5a1.5 1.5 0 0 1 1.5-1.5h3.6l1.8 2H16a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 16 16H4a1.5 1.5 0 0 1-1.5-1.5z"/></svg>',
  close: '<svg viewBox="0 0 20 20"><path d="m5 5 10 10M15 5 5 15"/></svg>',
  clear: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="7"/><path d="m7.5 7.5 5 5m0-5-5 5"/></svg>',
  sun: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="3.5"/><path d="M10 2v2m0 12v2M2 10h2m12 0h2M4.3 4.3l1.4 1.4m8.6 8.6 1.4 1.4M4.3 15.7l1.4-1.4m8.6-8.6 1.4-1.4"/></svg>',
  moon: '<svg viewBox="0 0 20 20"><path d="M16 12.5A6.5 6.5 0 0 1 7.5 4a6.5 6.5 0 1 0 8.5 8.5z"/></svg>',
  auto: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="7"/><path d="M10 3a7 7 0 0 1 0 14z" fill="currentColor" stroke="none"/></svg>',
  plus: '<svg viewBox="0 0 20 20"><path d="M10 4v12M4 10h12"/></svg>',
  grip: '<svg viewBox="0 0 20 20"><path d="M4.5 7h11M4.5 10h11M4.5 13h11"/></svg>',
  star: '<svg viewBox="0 0 20 20"><path d="m10 2.8 2.2 4.6 5 .7-3.6 3.5.9 5L10 14.2l-4.5 2.4.9-5L2.8 8.1l5-.7z" stroke-linejoin="round"/></svg>',
  heart: '<svg viewBox="0 0 20 20"><path d="M10 16.5s-6.5-3.9-6.5-8.6A3.6 3.6 0 0 1 10 6a3.6 3.6 0 0 1 6.5 1.9c0 4.7-6.5 8.6-6.5 8.6z"/></svg>',
  pencil: '<svg viewBox="0 0 20 20"><path d="m13.2 3.8 3 3-8.9 8.9-3.8.8.8-3.8z"/><path d="m11.4 5.6 3 3"/></svg>',
  compare: '<svg viewBox="0 0 20 20"><rect x="2.8" y="4" width="6" height="12" rx="1.5"/><rect x="11.2" y="4" width="6" height="12" rx="1.5"/><path d="M5 8h1.6M5 11h1.6M13.4 8h1.6M13.4 11h1.6"/></svg>',
  copy: '<svg viewBox="0 0 20 20"><rect x="7" y="7" width="9.5" height="9.5" rx="2"/><path d="M13 7V5a1.5 1.5 0 0 0-1.5-1.5h-6A1.5 1.5 0 0 0 4 5v6A1.5 1.5 0 0 0 5.5 12.5H7"/></svg>',
  chevron: '<svg viewBox="0 0 20 20"><path d="m8 5 5 5-5 5"/></svg>',
  rows: '<svg viewBox="0 0 20 20"><path d="M4 5.5h12M4 10h12M4 14.5h12"/></svg>',
  grid: '<svg viewBox="0 0 20 20"><rect x="3.5" y="3.5" width="5" height="5" rx="1"/><rect x="11.5" y="3.5" width="5" height="5" rx="1"/><rect x="3.5" y="11.5" width="5" height="5" rx="1"/><rect x="11.5" y="11.5" width="5" height="5" rx="1"/></svg>',
  note: '<svg viewBox="0 0 20 20"><path d="M8 15.5V5l8-1.5v10"/><circle cx="6" cy="15.5" r="2"/><circle cx="14" cy="13.5" r="2"/></svg>',
  search: '<svg viewBox="0 0 20 20"><circle cx="8.5" cy="8.5" r="5.5"/><path d="m13 13 4 4"/></svg>',
  check: '<svg viewBox="0 0 20 20"><path d="m5 10.5 3.2 3.2L15 7"/></svg>',
  alert: '<svg viewBox="0 0 20 20"><path d="M10 5v6.5M10 15v.01"/></svg>',
  user: '<svg viewBox="0 0 20 20"><circle cx="10" cy="7" r="3.2"/><path d="M3.8 16.5a6.2 6.2 0 0 1 12.4 0"/></svg>',
  history: '<svg viewBox="0 0 20 20"><path d="M3.4 8.2A7 7 0 1 1 3 10.5"/><path d="M3 4.2v4.2h4.2"/><path d="M10 6.4V10l2.6 1.6"/></svg>',
  undo: '<svg viewBox="0 0 20 20"><path d="M7.5 5 4 8.5 7.5 12"/><path d="M4.5 8.5h7a4.5 4.5 0 0 1 0 9H9"/></svg>',
  refresh: '<svg viewBox="0 0 20 20"><path d="M16 10a6 6 0 1 1-1.76-4.24"/><path d="M16.2 3.2v3.6h-3.6"/></svg>',
  spark: '<svg viewBox="0 0 20 20"><path d="M10 3.5 11.4 8.6 16.5 10l-5.1 1.4L10 16.5l-1.4-5.1L3.5 10l5.1-1.4z"/></svg>',
  // A disc (drawn for Codetta): rim, label ring, spindle hole and two shine arcs.
  inbox: '<svg viewBox="0 0 20 20"><path d="M3.5 11.5 5.6 5a1.5 1.5 0 0 1 1.4-1h6a1.5 1.5 0 0 1 1.4 1l2.1 6.5v3A1.5 1.5 0 0 1 15 16H5a1.5 1.5 0 0 1-1.5-1.5z"/><path d="M3.5 11.5h3.5l1 2h4l1-2h3.5"/></svg>',
  disc: '<svg class="disc-icon" viewBox="0 0 20 20"><circle cx="10" cy="10" r="7.5"/><circle cx="10" cy="10" r="2.6"/><circle cx="10" cy="10" r=".6" fill="currentColor" stroke="none"/><path d="M5.4 8.05A5 5 0 0 1 7.97 5.43"/><path d="M14.6 11.95a5 5 0 0 1-2.57 2.62"/></svg>',
  play: '<svg viewBox="0 0 20 20"><path d="M7 5.2v9.6a.6.6 0 0 0 .9.5l7.6-4.8a.6.6 0 0 0 0-1L7.9 4.7a.6.6 0 0 0-.9.5z" fill="currentColor" stroke="none"/></svg>',
  pause: '<svg viewBox="0 0 20 20"><rect x="5.5" y="4.5" width="3" height="11" rx="1" fill="currentColor" stroke="none"/><rect x="11.5" y="4.5" width="3" height="11" rx="1" fill="currentColor" stroke="none"/></svg>',
  // MusicBrainz's two-tone mark (drawn here: the page loads nothing from other sites).
  musicbrainz: '<svg class="mb-logo" viewBox="0 0 32 32"><path class="mb-l" d="M15.3 3.2 5.5 8.8v14.4l9.8 5.6z"/><path class="mb-r" d="M16.7 3.2l9.8 5.6v14.4l-9.8 5.6z"/><path class="mb-cut" d="M11.5 11.2c-1.8 0-3.2 1.4-3.2 3.2 0 1.2.7 2.3 1.7 2.8-.2.5-.3 1-.3 1.6 0 2.1 1.7 3.8 3.8 3.8h1.8V11.2z"/><path class="mb-cut" d="M20.5 11.2c1.8 0 3.2 1.4 3.2 3.2 0 1.2-.7 2.3-1.7 2.8.2.5.3 1 .3 1.6 0 2.1-1.7 3.8-3.8 3.8h-1.8V11.2z"/></svg>',
  deezer: '<svg class="brand-logo" viewBox="0 0 20 20"><ellipse cx="1.40" cy="9.20" rx="1.05" ry="2.20"/><ellipse cx="3.55" cy="8.30" rx="1.2" ry="4.70"/><ellipse cx="5.70" cy="8.20" rx="1.2" ry="6.60"/><ellipse cx="7.85" cy="9.80" rx="1.2" ry="6.90"/><ellipse cx="10.00" cy="12.00" rx="1.2" ry="6.60"/><ellipse cx="12.15" cy="9.80" rx="1.2" ry="6.90"/><ellipse cx="14.30" cy="8.20" rx="1.2" ry="6.60"/><ellipse cx="16.45" cy="8.30" rx="1.2" ry="4.70"/><ellipse cx="18.60" cy="9.20" rx="1.05" ry="2.20"/></svg>',
  itunes: '<svg class="brand-logo" viewBox="0 0 20 20"><path fill-rule="evenodd" d="M10 1a9 9 0 1 1 0 18 9 9 0 0 1 0-18zm3.6 3.6-6 1.3c-.3.1-.5.3-.5.6v6.3a2.3 2.3 0 1 0 1.3 2.1V8.6l4.6-1v3.8a2.3 2.3 0 1 0 1.3 2.1V5.2c0-.4-.3-.7-.7-.6z"/></svg>',
  slskd: '<svg class="sk-logo" viewBox="0 0 20 20"><path class="sk-vane" d="M18 2c-6.2.3-10.6 3.8-11.7 9.6l3-.7-1.7 2c3.5.4 6.3-1.2 7.6-4l-2.3.3 2.8-2C16.6 5.5 17.3 3.8 18 2z"/><path class="sk-quill" d="M14.5 5.5 3 17.5"/></svg>',
  gear: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="2.6"/><path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M4.7 15.3l1.4-1.4M13.9 6.1l1.4-1.4"/><circle cx="10" cy="10" r="5.2"/></svg>',
  code: '<svg viewBox="0 0 20 20"><path d="M7 6 3 10l4 4M13 6l4 4-4 4"/></svg>',
  bell: '<svg viewBox="0 0 20 20"><path d="M5.5 13.5V9a4.5 4.5 0 0 1 9 0v4.5l1.5 2h-12z"/><path d="M8.5 17.5a1.6 1.6 0 0 0 3 0"/></svg>',
  // Drawn for Codetta: a sheet of paper with a pencil (Tag Presets), a stack of layers (Organize),
  // a ticked circle (Select) and two of them (Select all).
  preset: '<svg viewBox="0 0 20 20"><path d="M10 17.5H5.5a1 1 0 0 1-1-1v-13a1 1 0 0 1 1-1h6l3 3v3.5"/><path d="M11.5 2.5v3h3"/><path d="M7.5 8.5h4.5M7.5 11.5h3"/><path d="m15.6 10.6 1.8 1.8-5.2 5.2-2.4.6.6-2.4z"/></svg>',
  layers: '<svg viewBox="0 0 20 20"><path d="M10 3 2.5 6.8 10 10.6l7.5-3.8z"/><path d="m2.5 10.2 7.5 3.8 7.5-3.8"/><path d="m2.5 13.6 7.5 3.8 7.5-3.8"/></svg>',
  select: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="7"/><path d="m7 10.2 2.1 2.1L13.2 8"/></svg>',
  selectall: '<svg viewBox="0 0 20 20"><circle cx="8" cy="10" r="5.5"/><path d="M12.6 4.9a5.5 5.5 0 0 1 0 10.2"/><path d="m5.8 10 1.6 1.6 3-3.2"/></svg>',
  next: '<svg viewBox="0 0 20 20"><path d="M4.5 5.2v9.6a.6.6 0 0 0 .9.5l6.8-4.8a.6.6 0 0 0 0-1L5.4 4.7a.6.6 0 0 0-.9.5z" fill="currentColor" stroke="none"/><rect x="13.5" y="4.5" width="2.2" height="11" rx=".9" fill="currentColor" stroke="none"/></svg>',
  prev: '<svg viewBox="0 0 20 20"><path d="M15.5 5.2v9.6a.6.6 0 0 1-.9.5l-6.8-4.8a.6.6 0 0 1 0-1l6.8-4.8a.6.6 0 0 1 .9.5z" fill="currentColor" stroke="none"/><rect x="4.3" y="4.5" width="2.2" height="11" rx=".9" fill="currentColor" stroke="none"/></svg>',
  autoplay: '<svg viewBox="0 0 20 20"><path d="M5.6 13.2c-1.8 0-3.1-1.4-3.1-3.2s1.3-3.2 3.1-3.2c3.1 0 5.7 6.4 8.8 6.4 1.8 0 3.1-1.4 3.1-3.2s-1.3-3.2-3.1-3.2c-3.1 0-5.7 6.4-8.8 6.4z"/></svg>',
  shuffle: '<svg viewBox="0 0 20 20"><path d="M3 6h2.4c2.6 0 3.6 1.6 4.6 4s2 4 4.6 4H17"/><path d="M3 14h2.4c1.2 0 2-.4 2.7-1.1M11.9 7.1c.7-.7 1.5-1.1 2.7-1.1H17"/><path d="m15 4 2 2-2 2M15 12l2 2-2 2"/></svg>',
  repeat: '<svg viewBox="0 0 20 20"><path d="M14.5 3 17 5.5 14.5 8"/><path d="M3.5 10V8a2.5 2.5 0 0 1 2.5-2.5h11"/><path d="M5.5 17 3 14.5 5.5 12"/><path d="M16.5 10v2a2.5 2.5 0 0 1-2.5 2.5H3"/></svg>',
  repeat1: '<svg viewBox="0 0 20 20"><path d="M14.5 3 17 5.5 14.5 8"/><path d="M3.5 10V8a2.5 2.5 0 0 1 2.5-2.5h11"/><path d="M5.5 17 3 14.5 5.5 12"/><path d="M16.5 10v2a2.5 2.5 0 0 1-2.5 2.5H3"/><path d="M9 8.7 10.3 7.8v4.4"/></svg>',
  lyrics: '<svg viewBox="0 0 20 20"><path d="M3.5 5h11M3.5 8.5h11M3.5 12h6"/><circle cx="13" cy="15" r="1.8"/><path d="M14.8 15V10l2.4.8"/></svg>',
  queue: '<svg viewBox="0 0 20 20"><path d="M7.5 5.5h9M7.5 10h9M7.5 14.5h9"/><circle cx="3.9" cy="5.5" r="1.1" fill="currentColor" stroke="none"/><circle cx="3.9" cy="10" r="1.1" fill="currentColor" stroke="none"/><circle cx="3.9" cy="14.5" r="1.1" fill="currentColor" stroke="none"/></svg>',
  home: '<svg viewBox="0 0 20 20"><path d="M3.5 9.2 10 3.6l6.5 5.6v6.3A1.5 1.5 0 0 1 15 17h-2.6v-4.6H7.6V17H5a1.5 1.5 0 0 1-1.5-1.5z"/></svg>',
  wifi: '<svg viewBox="0 0 20 20"><path d="M2.5 8a11 11 0 0 1 15 0M5.2 10.9a7 7 0 0 1 9.6 0M7.9 13.7a3.2 3.2 0 0 1 4.2 0"/><circle cx="10" cy="16" r="1" fill="currentColor" stroke="none"/></svg>',
  replace: '<svg viewBox="0 0 20 20"><circle cx="7.5" cy="7.5" r="4"/><path d="m10.5 10.5 2.5 2.5"/><path d="M12 4.5h5M14.5 2l2.5 2.5-2.5 2.5"/><path d="M9 16.5h8M11.5 14l-2.5 2.5 2.5 2.5"/></svg>',
  rename: '<svg viewBox="0 0 20 20"><path d="M3 6.5A1.5 1.5 0 0 1 4.5 5h3l1.5 1.5H15A1.5 1.5 0 0 1 16.5 8v1.5"/><path d="M3 6.5v8A1.5 1.5 0 0 0 4.5 16H9"/><path d="m15.4 10.6 1.9 1.9-5 5-2.5.6.6-2.5z"/></svg>',
  wand: '<svg viewBox="0 0 20 20"><path d="m3.5 16.5 9-9"/><path d="m11 6 1.5-1.5 3 3L14 9z"/><path d="M15 2.5v2M16 3.5h-2M5.5 3v2.4M6.7 4.2H4.3M17 11v2M18 12h-2"/></svg>',
  more: '<svg viewBox="0 0 20 20"><circle cx="5" cy="10" r="1.3" fill="currentColor" stroke="none"/><circle cx="10" cy="10" r="1.3" fill="currentColor" stroke="none"/><circle cx="15" cy="10" r="1.3" fill="currentColor" stroke="none"/></svg>',
  hash: '<svg viewBox="0 0 20 20"><path d="M8 3.5 6.5 16.5M13.5 3.5 12 16.5M4 7.5h12.5M3.5 12.5H16"/></svg>',
  plays: '<svg viewBox="0 0 20 20"><path d="M3 5h10M3 9.5h10M3 14h5"/><path d="M11.5 12.2v5.1l4.3-2.55z" fill="currentColor"/></svg>',
  swap: '<svg viewBox="0 0 20 20"><path d="M6.5 16V4M3.5 7l3-3 3 3"/><path d="M13.5 4v12M10.5 13l3 3 3-3"/></svg>',
  chart: '<svg viewBox="0 0 20 20"><path d="M4.5 16v-5M10 16V4M15.5 16V8"/></svg>',
  pulse: '<svg viewBox="0 0 20 20"><path d="M2.5 10.5h3.5l2-5 3.5 9 2-4.5h4"/></svg>',
  paste: '<svg viewBox="0 0 20 20"><rect x="4.5" y="4" width="11" height="13" rx="2"/><path d="M8 4V3h4v1"/><path d="M7.5 9h5M7.5 12h3"/></svg>',
  book: '<svg viewBox="0 0 20 20"><path d="M3 4.5h5a2.5 2.5 0 0 1 2 1v10.5a2 2 0 0 0-2-1H3z"/><path d="M17 4.5h-5a2.5 2.5 0 0 0-2 1v10.5a2 2 0 0 1 2-1h5z"/></svg>',
};

const iconCache = new Map(); // each icon is parsed once, then cloned (a big folder draws thousands)

export function icon(name) {
  let svg = iconCache.get(name);
  if (!svg) {
    const t = document.createElement("template");
    t.innerHTML = ICONS[name].trim();
    svg = t.content.firstChild;
    svg.setAttribute("aria-hidden", "true");
    iconCache.set(name, svg);
  }
  return svg.cloneNode(true);
}

/** Draw a long list without freezing the page: the first screenful at once, the rest a few
 *  milliseconds at a time between frames. A newer draw of the same list cancels the old one.
 *  With ``group``, the rows after the first screenful go into boxes of that many (".row-group"), so
 *  scrolling thousands of songs asks the browser about a few dozen boxes, not every single row. */
export function drawInBatches(container, items, build, { head = [], first = 120, group = 0, done = null } = {}) {
  const gen = (container.drawGen = (container.drawGen || 0) + 1);
  container.replaceChildren(...head, ...items.slice(0, first).map(build));
  let i = first;
  if (i >= items.length) { done?.(); return; }
  const step = () => {
    if (container.drawGen !== gen) return; // the list was redrawn meanwhile
    const frag = document.createDocumentFragment();
    const until = performance.now() + 24;
    do {
      const some = items.slice(i, i + (group || 25));
      i += some.length;
      if (group) {
        const box = h("div", { class: "row-group", role: "rowgroup" }, some.map(build));
        box.style.setProperty("--n", some.length); // its height before it's drawn, for the scrollbar
        frag.append(box);
      } else frag.append(...some.map(build));
    } while (i < items.length && performance.now() < until);
    container.append(frag);
    if (i < items.length) setTimeout(step, 0);
    else done?.();
  };
  setTimeout(step, 0);
}

// iPhone Safari only shows :active (the pressed look) on a tap when the page listens for touches.
document.addEventListener("touchstart", () => {}, { passive: true });

/** A row that scrolls sideways (tags, shelves, similar artists) works the same everywhere: a finger
 *  swipes it (the browser's own scrolling), and with a mouse you drag it, or turn the wheel. A drag
 *  doesn't count as a click on what it started on; a plain click still does. Returns ``el``. */
export function dragScroll(el) {
  let start = null, moved = false;
  el.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "mouse" || e.button !== 0 || el.scrollWidth <= el.clientWidth) return;
    start = { x: e.clientX, left: el.scrollLeft, id: e.pointerId };
    moved = false;
  });
  el.addEventListener("pointermove", (e) => {
    if (!start || e.pointerId !== start.id) return;
    const dx = e.clientX - start.x;
    if (!moved && Math.abs(dx) < 6) return; // a click wobbles a little: not a drag yet
    if (!moved) { moved = true; el.setPointerCapture(e.pointerId); el.classList.add("dragging"); }
    el.scrollLeft = start.left - dx;
  });
  const end = (e) => {
    if (!start || e.pointerId !== start.id) return;
    start = null;
    el.classList.remove("dragging");
  };
  el.addEventListener("pointerup", end);
  el.addEventListener("pointercancel", end);
  // The click that ends a drag isn't one: the chip or card it started on doesn't open.
  el.addEventListener("click", (e) => { if (moved) { e.preventDefault(); e.stopPropagation(); moved = false; } }, true);
  el.addEventListener("dragstart", (e) => { if (start) e.preventDefault(); }); // links and pictures don't get picked up
  // A mouse wheel turns up and down: over a row with more to the side, it goes sideways.
  el.addEventListener("wheel", (e) => {
    if (e.ctrlKey || Math.abs(e.deltaX) > Math.abs(e.deltaY) || el.scrollWidth <= el.clientWidth) return;
    const before = el.scrollLeft;
    el.scrollLeft += e.deltaY;
    if (el.scrollLeft !== before) e.preventDefault(); // at either end, the page scrolls on as usual
  }, { passive: false });
  return el;
}
