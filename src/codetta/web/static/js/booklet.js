// ---- Album booklet, scans & liner notes (Roon-style) ---------------------------------------------------
//
// Full-screen viewer for everything tucked into an album's folder: high-res scans (front, back,
// disc, booklet pages), digital PDF booklets, and .txt/.log/.nfo liner notes.
// Keyboard arrows flip through items; Escape, X, or a click outside closes it.

import { closeDialog, h, icon, openDialog } from "./dom.js";
import { toast } from "./state.js";
import { t as tr } from "./i18n.js";

let dialog = null;
let state = { title: "", items: [], index: 0, zoomed: false };

const extraUrl = (path) => `/api/album/extra?path=${encodeURIComponent(path)}`;

function fmtBytes(n) {
  if (!n) return "";
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}

function make() {
  dialog = h("dialog", { class: "booklet-view", "aria-label": "Booklet and scans" });
  dialog.addEventListener("click", (e) => {
    if (e.target === dialog || e.target.closest("[data-close]") || e.target.classList.contains("booklet-stage")) {
      closeDialog(dialog);
    }
  });
  dialog.addEventListener("cancel", (e) => { e.preventDefault(); closeDialog(dialog); });
  dialog.addEventListener("keydown", (e) => {
    if (!dialog.open || state.items.length < 2) return;
    if (e.key === "ArrowLeft") { e.preventDefault(); show(state.index - 1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); show(state.index + 1); }
  });
  document.body.append(dialog);
}

function show(idx) {
  const items = state.items;
  if (!items.length) return;
  state.index = ((idx % items.length) + items.length) % items.length;
  state.zoomed = false;
  render();
}

function renderStage(item) {
  const url = extraUrl(item.path);
  if (item.kind === "image") {
    const img = h("img", {
      class: "booklet-img",
      src: url,
      alt: item.label || item.name,
      decoding: "async",
      title: tr("Click to zoom"),
      onclick: (e) => {
        e.stopPropagation();
        state.zoomed = !state.zoomed;
        img.classList.toggle("zoomed", state.zoomed);
      },
    });
    const wait = h("span", { class: "spinner cover-view-wait", "aria-hidden": "true" });
    img.addEventListener("load", () => { wait.remove(); img.classList.add("loaded"); }, { once: true });
    img.addEventListener("error", () => { wait.remove(); img.replaceWith(h("p", { class: "cover-view-error" }, "This scan couldn't be loaded.")); }, { once: true });
    return [wait, img];
  }
  if (item.kind === "pdf") {
    return [h("div", { class: "booklet-card", onclick: (e) => e.stopPropagation() },
      h("span", { class: "booklet-card-ico", "aria-hidden": "true" }, icon("book")),
      h("strong", { class: "booklet-card-name", dir: "auto", translate: "no" }, item.name),
      item.size ? h("span", { class: "booklet-card-meta" }, `PDF · ${fmtBytes(item.size)}`) : null,
      h("div", { class: "booklet-card-actions" },
        h("a", { class: "btn primary", href: url, target: "_blank", rel: "noopener noreferrer" }, "Open PDF"),
        h("a", { class: "btn", href: url, download: item.name }, "Download")))];
  }
  const pre = h("pre", { class: "booklet-pre", dir: "auto", translate: "no" }, tr("Loading…"));
  const copyBtn = h("button", { class: "btn small", type: "button", disabled: true, onclick: async () => {
    try { await navigator.clipboard.writeText(pre.textContent); toast("Copied", "success"); }
    catch { toast("Couldn't copy text.", "error"); }
  } }, "Copy");
  const card = h("div", { class: "booklet-text-wrap", onclick: (e) => e.stopPropagation() },
    h("div", { class: "booklet-text-head" },
      h("span", { class: "booklet-text-name", dir: "auto", translate: "no" }, item.label || item.name),
      copyBtn),
    pre);
  fetch(url).then((r) => (r.ok ? r.text() : Promise.reject(new Error("failed"))))
    .then((txt) => { pre.textContent = txt || tr("(Empty file)"); copyBtn.disabled = false; })
    .catch(() => { pre.textContent = tr("This file couldn't be loaded."); });
  return [card];
}

function render() {
  const { title, items, index } = state;
  const item = items[index];
  const url = extraUrl(item.path);
  const head = h("div", { class: "booklet-head", onclick: (e) => e.stopPropagation() },
    h("div", { class: "booklet-title-group" },
      h("strong", { class: "booklet-title", dir: "auto", translate: "no" }, title || tr("Booklet & scans")),
      h("span", { class: "booklet-sub", dir: "auto", translate: "no" },
        `${item.label || item.name}${items.length > 1 ? ` · ${index + 1} / ${items.length}` : ""}`)),
    h("div", { class: "booklet-head-actions" },
      h("a", { class: "btn small booklet-open", href: url, target: "_blank", rel: "noopener noreferrer" }, "Open"),
      h("button", { class: "icon-btn booklet-close", type: "button", "data-close": true, "aria-label": "Close" }, icon("close"))));

  const prev = items.length > 1
    ? h("button", { class: "icon-btn booklet-nav prev", type: "button", "aria-label": "Previous",
      onclick: (e) => { e.stopPropagation(); show(index - 1); } }, icon("chevron"))
    : null;
  const next = items.length > 1
    ? h("button", { class: "icon-btn booklet-nav next", type: "button", "aria-label": "Next",
      onclick: (e) => { e.stopPropagation(); show(index + 1); } }, icon("chevron"))
    : null;

  const stage = h("div", { class: "booklet-stage" }, prev, ...renderStage(item), next);

  const strip = items.length > 1
    ? h("div", { class: "booklet-strip", role: "tablist", "aria-label": "Booklet and scans", onclick: (e) => e.stopPropagation() },
      items.map((it, i) => h("button", {
        class: `booklet-thumb${i === index ? " active" : ""}`,
        type: "button",
        role: "tab",
        "aria-selected": String(i === index),
        title: it.label || it.name,
        onclick: () => show(i),
      },
      it.kind === "image"
        ? h("img", { src: extraUrl(it.path), alt: "", loading: "lazy", decoding: "async" })
        : h("span", { class: "booklet-thumb-badge" }, it.kind === "pdf" ? "PDF" : it.name.split(".").pop().toUpperCase()),
      h("span", { class: "booklet-thumb-label", dir: "auto", translate: "no" }, it.label || it.name))))
    : null;

  dialog.replaceChildren(head, stage, strip);
}

/** Open the fullscreen Booklet & scans viewer for ``items`` (from /api/album/extras). */
export function openBooklet(title, items, startAt = 0) {
  if (!items?.length) return;
  if (!dialog) make();
  state = { title, items, index: Math.max(0, Math.min(startAt, items.length - 1)), zoomed: false };
  render();
  openDialog(dialog);
}
