// The inbox and Soulseek through slskd.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, closeDialog, dragScroll, h, icon, openDialog, restoreWorking, setKids, working } from "./dom.js";
import { api } from "./api.js";
import { t as tr } from "./i18n.js";
import { plural, toast, isListener } from "./state.js";
import { folderCache, navigate } from "./browse.js";
import { openSoulseek } from "./search.js";
import { folderCovers, openToolsMenu } from "./tools.js";
import { refreshActivity } from "./activity.js";
import { connectionOn, inboxLabel, inboxSettingsFields, readInboxFields } from "./setup.js";
import { mbMeta, mbThumb, openMusicBrainzFor, sourceBadge } from "./musicbrainz.js";
import { pollNotifications } from "./notifications.js";
import { pickImport } from "./files.js";
import { openSettings } from "./settings.js";

// ---- Inbox: new music waiting to be filed -------------------------------------------------------------

const inboxState = { data: null, timer: null, settingsOpen: false, open: new Set(), allSongs: new Set(), allFiled: false, tab: "" }; // open: albums with their details shown; tab: the one group shown ("" = everything)
const TABS_FROM = 6; // fewer albums than this, and you can see them all anyway
const SONGS_SHOWN = 5, FILED_SHOWN = 4;
// The tabs (#61): one for each thing an album can need, in the order the page lists them.
const INBOX_TABS = [
  ["coming", "On the way", ["downloading", "waiting", "matching"]], ["ready", "Ready to file", ["ready"]], ["review", "Check match", ["review"]],
  ["nomatch", "Not found", ["nomatch"]], ["local", "Files by its tags", ["local"]], ["error", "Problem", ["error"]],
  ["filed", "Filed", ["filed"]], ["skipped", "Skipped", ["skipped"]],
];
const inTab = (g, tab) => INBOX_TABS.find(([id]) => id === tab)[2].includes(g.status);
const inboxPending = (d) => (d?.groups || []).filter((g) => !["filed", "skipped"].includes(g.status)).length;

export async function refreshInboxBadge(data = null) {
  if (isListener()) return; // the inbox is the owner's
  try { data = data || await api("GET", "/api/inbox"); } catch { return; }
  inboxState.data = data;
  const n = inboxPending(data);
  $("#inbox-btn").hidden = false; // always reachable: with no folder yet, it opens the setup
  $("#inbox-count").hidden = !n;
  $("#inbox-count").textContent = n > 99 ? "99+" : String(n);
}

export async function openInbox({ keepTab = false } = {}) {
  if (!keepTab) inboxState.tab = "";
  openDialog($("#inbox-dialog"));
  setKids($("#inbox-body"), h("p", { class: "loading" }, "Looking in your inbox…"));
  setKids($("#inbox-foot"));
  await loadInbox();
}

/** Settings → Inbox: the folder, automatic filing, watching and moving, saved with a button. */
export async function inboxSettings() {
  let d, root;
  try { [d, root] = await Promise.all([api("GET", "/api/inbox"), api("GET", "/api/browse?path=").catch(() => ({ folders: [] }))]); }
  catch (err) { return h("p", { class: "error-box" }, err.message); }
  const form = h("form", { class: "inbox-settings set-pad" },
    h("p", { class: "hint set-lead" }, "Where new music lands. Codetta finds each album online and files it into your music folder."),
    inboxSettingsFields(d.settings, root.folders, d.external, d.libraries),
    h("div", { class: "set-actions" }, h("button", { class: "btn primary", type: "submit" }, "Save")));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      inboxState.data = await api("PUT", "/api/inbox/settings", readInboxFields(form));
      refreshInboxBadge(inboxState.data);
      toast("Saved", "success");
    } catch (err) { toast(err.message, "error"); }
  });
  return form;
}

export async function loadInbox() {
  clearTimeout(inboxState.timer);
  try {
    inboxState.data = await api("GET", "/api/inbox");
  } catch (err) {
    setKids($("#inbox-body"), h("div", { class: "error-box" }, err.message));
    return;
  }
  // Only redraw when something changed: a redraw rebuilds the list under your finger.
  const seen = inboxShape(inboxState.data);
  if (seen !== inboxState.drawn || $("#inbox-body .loading")) renderInbox();
  else updateArriving(inboxState.data);
  // Keep it fresh while lookups run (and, more slowly, while downloads arrive) and the sheet is open.
  if ($("#inbox-dialog").open && (inboxState.data.running || inboxState.data.downloading)) {
    const live = inboxState.data.groups.some((g) => g.transfer); // a progress bar to keep moving
    inboxState.timer = setTimeout(loadInbox, inboxState.data.running ? 1500 : live ? 2000 : 15000);
  }
}

async function inboxAction(url, body, done, el = null) {
  try {
    const res = await working(el, () => api("POST", url, body));
    if (!res) return;
    inboxState.data = res.inbox || res;
    if (done) done(res);
    renderInbox();
    folderCache.clear(); folderCovers.clear();
    refreshActivity();
    if (inboxState.data.running) inboxState.timer = setTimeout(loadInbox, 1500);
    setTimeout(pollNotifications, 2000);
  } catch (err) {
    toast(err.message, "error");
  }
}

function reviewInboxGroup(g) {
  const top = $("#inbox-body").scrollTop;
  closeDialog($("#inbox-dialog"));
  openMusicBrainzFor({ body: { paths: g.paths }, label: `“${g.title || g.key.split("/").pop()}”` }, {
    release: g.release?.id, recordings: g.recordings, genres: !!inboxState.data?.settings.genres,
    // Written, or backed out of: the Inbox comes back where you left it, for the next album.
    onClose: async () => { await openInbox({ keepTab: true }); $("#inbox-body").scrollTop = top; },
    onWritten: async (release) => {
      // The Inbox comes back by itself first (onClose): the question goes on top of it.
      for (let i = 0; g.owned?.same && i < 40 && !$("#inbox-dialog").open; i++) await new Promise((r) => setTimeout(r, 50));
      const replace = !!g.owned?.same && await askReplace(g, { keepBoth: true });
      if (replace === null) return; // neither: it stays in the inbox, with its new tags
      inboxAction("/api/inbox/accept", { key: g.key, release, tagged: true, replace }, (res) =>
        (res.moved_to || res.status !== "filed" ? toastOne(res) : toast("Tagged", "success")));
    },
  });
}

const HAVE_IT = "You already have this one. Replace it, or keep both."; // routes/inbox.py's note: the row and its buttons say it

/** Before the new copy takes the place of the one you have: both side by side, and what happens to what's
 *  yours. true: replace it. false: the second button. null: neither. */
function askReplace(g, { keepBoth = false } = {}) {
  const { quality: q, folder, tracks, only_old: gone } = g.owned;
  const row = (label, songs, what) => h("div", { class: "copy-row" }, h("dt", {}, label), h("dd", {}, plural(songs, "song"), what ? h("span", { translate: "no" }, ` · ${what}`) : null));
  return ask({
    title: q?.verdict === "worse" ? "Replace it with a lower quality?" : keepBoth ? "You already have this album" : "Replace the album you have?",
    danger: q?.verdict === "worse",
    details: h("div", { class: "copy-ask" },
      h("dl", {}, row("In your library", tracks, q?.old), row("The new one", g.files, q?.new)),
      gone ? h("p", { class: "copy-gone" }, gone === 1 ? "1 song you have isn't in the new copy. It would go too." : `${gone.toLocaleString()} songs you have aren't in the new copy. They would go too.`) : null,
      h("p", { class: "confirm-msg" }, "Favourites, play counts and playlists move to the new songs, for everyone."),
      h("p", { class: "confirm-msg" }, "The old copy is kept for 30 days. Activity can put it back."),
      h("p", { class: "copy-where", dir: "auto", translate: "no" }, folder)),
    confirmLabel: "Replace", cancelLabel: keepBoth ? "Keep both" : "Cancel",
  });
}

const toastOne = (res) => toast(res.status !== "filed" ? res.note : res.replaced ? tr("Replaced. The new copy is in {folder}.", { folder: res.moved_to })
  : `Filed in ${res.moved_to || "your library"}`, res.status === "filed" ? "success" : "error");

/** How "File all" went. Some may be left for another try (MusicBrainz had a hiccup): that's said, with why. */
export function toastFiled(res) {
  const filed = plural(res.filed, "album"), left = res.waiting || 0, look = res.total - res.filed - left;
  if (left) toast(tr("Filed {filed}. {left} left to try again: {why}", { filed, left: left.toLocaleString(), why: res.why }), res.filed ? undefined : "error");
  else toast(look <= 0 ? `Filed ${filed}` : look === 1 ? `Filed ${filed} (1 needs a look)` : `Filed ${filed} (${look} need a look)`, "success");
}

/** "All 40 · Ready to file 12 · Check match 3 · Problem 1": one tab per group that has something in it. The one
 *  you're on stays when its last album leaves, so the list never jumps to another under your finger. */
function inboxTabs(groups) {
  if (groups.length < TABS_FROM && !inboxState.tab) return null;
  const tabs = INBOX_TABS.map(([id, label]) => [id, label, groups.filter((g) => inTab(g, id)).length]).filter(([id, , n]) => n || id === inboxState.tab);
  if (tabs.length < 2 && !inboxState.tab) return null;
  const tab = (id, label, n) => h("button", { type: "button", "aria-pressed": String(inboxState.tab === id), "data-tab": id, onclick: () => {
    if (inboxState.tab === id) return;
    inboxState.tab = id;
    renderInbox();
    $("#inbox-body").scrollTop = 0;
    // Once it's laid out, in the reader's language: the labels change length.
    requestAnimationFrame(() => $("#inbox-body .inbox-tabs [aria-pressed=true]")?.scrollIntoView({ block: "nearest", inline: "center" }));
  } }, h("span", {}, label), " ", h("span", { class: "inbox-tab-n" }, n.toLocaleString()));
  return dragScroll(h("div", { class: "order-toggle inbox-tabs", role: "group", "aria-label": "Show one group at a time" },
    tab("", "All", groups.length), tabs.map((t) => tab(...t))));
}

/** In the header: bringing music in, and what you rarely need behind ⋯. */
function inboxTools() {
  const go = (fn) => () => { closeDialog($("#inbox-dialog")); fn(); };
  const add = (e) => (skReady() ? openToolsMenu(e.currentTarget, [
    { icon: "upload", label: "Import", title: "Songs, folders or a .zip from this device", run: () => pickImport() },
    { icon: "slskd", label: "Soulseek", title: "Search for music there", run: go(() => openSoulseek()) }]) : pickImport());
  const check = async (btn) => { await working(btn, loadInbox); toast("The Inbox is up to date"); };
  return [h("button", { class: "icon-btn", type: "button", "aria-label": "Add music", title: "Add music", onclick: add }, icon("plus")),
    h("button", { class: "icon-btn", type: "button", "aria-label": "More", title: "More", onclick: (e) => {
      const btn = e.currentTarget;
      openToolsMenu(btn, [{ icon: "refresh", label: "Check again", title: "Look in the folder now", run: () => check(btn) },
        { icon: "gear", label: "Inbox settings", run: go(() => openSettings("inbox")) }]);
    } }, icon("more"))];
}

function renderInbox() {
  const d = inboxState.data;
  inboxState.drawn = inboxShape(d);
  const body = $("#inbox-body");
  refreshInboxBadge(d);
  const settled = d.settings.folder && d.folder_exists && !inboxState.settingsOpen;
  setKids($("#inbox-tools"), settled ? inboxTools() : null);
  $("#inbox-foot").hidden = false;
  if (!d.settings.folder || !d.folder_exists || inboxState.settingsOpen) {
    api("GET", "/api/browse?path=").catch(() => ({ folders: [] })).then((root) => {
      const form = h("form", { class: "inbox-settings" },
        h("p", { class: "mb-lead" }, d.settings.folder && !d.folder_exists
          ? `The inbox folder (${inboxLabel(d.settings.folder)}) isn't there any more${d.settings.folder.startsWith("@") ? ": is it still mounted?" : "."} Choose another.`
          : "Pick the folder new music lands in (downloads, rips). Codetta finds each album and files it into your music folder with your folder pattern."),
        inboxSettingsFields(d.settings, root.folders, d.external, d.libraries),
        h("div", { class: "inbox-settings-actions" },
          d.settings.folder && d.folder_exists ? h("button", { class: "btn", type: "button", onclick: () => { inboxState.settingsOpen = false; renderInbox(); } }, "Cancel") : null,
          h("button", { class: "btn primary", type: "submit", disabled: !d.settings.folder }, "Save")));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          inboxState.data = await api("PUT", "/api/inbox/settings", readInboxFields(form));
          inboxState.settingsOpen = false;
          renderInbox();
          if (inboxState.data.running) inboxState.timer = setTimeout(loadInbox, 1500);
        } catch (err) { toast(err.message, "error"); }
      });
      setKids(body, form);
      setKids($("#inbox-foot"), h("span", { class: "spacer" }), h("button", { class: "btn", type: "button", "data-close": true }, "Close"));
    });
    return;
  }
  const ready = d.groups.filter((g) => g.status === "ready");
  // One entry that can't be drawn must never hide the rest of the inbox (#4): show it plainly instead.
  const safeItem = (g) => {
    try { return inboxItem(g, d); } catch (err) {
      console.error("Inbox: couldn't show", g.key, err);
      return h("div", { class: `inbox-item ${g.status}` }, h("div", { class: "inbox-main" },
        h("div", { class: "inbox-title", dir: "auto" }, g.title || inboxLabel(g.key)),
        h("div", { class: "mb-cand-meta" }, plural(g.files, "file"))));
    }
  };
  const section = (title, list, extra = null, foot = null) => (list.length ? h("section", { class: "inbox-section" },
    h("div", { class: "inbox-section-head" }, h("h3", {}, title, h("span", { class: "inbox-n" }, String(list.length))), extra),
    h("div", { class: "inbox-list" }, (foot ? list.slice(0, FILED_SHOWN) : list).map(safeItem)), foot) : null);
  const is = (...statuses) => d.groups.filter((g) => statuses.includes(g.status));
  const filed = is("filed");
  if (!d.groups.length) inboxState.tab = "";
  const tab = inboxState.tab, shown = tab ? d.groups.filter((g) => inTab(g, tab)) : [];
  const oldTabs = $(".inbox-tabs", body); // a redraw keeps the row where it was swiped to, and the keyboard's place
  const tabsAt = oldTabs?.scrollLeft || 0;
  const tabFocus = oldTabs?.contains(document.activeElement) ? document.activeElement.dataset.tab : null;
  const dismissAll = filed.length > 1 ? h("button", { class: "link-btn", type: "button", "data-act": "dismiss-all",
    onclick: (e) => inboxAction("/api/inbox/dismiss-all", {}, () => toast(`Dismissed ${plural(filed.length, "filed album")}`, "success"), e.currentTarget) }, "Dismiss all") : null;
  setKids(body,
    d.groups.length ? null : h("div", { class: "inbox-empty" },
      h("span", { class: "inbox-empty-icon", "aria-hidden": "true" }, icon("inbox")),
      h("h3", {}, "Nothing new"),
      h("p", { class: "hint" }, `When an album lands in ${inboxLabel(d.settings.folder)}, it shows up here.`),
      h("button", { class: "btn with-icon", type: "button", onclick: () => pickImport() }, icon("upload"), "Import music")),
    inboxTabs(d.groups),
    // On a tab its name says it all: just the list. Everything together comes in three parts.
    ...(tab ? [shown.length ? h("section", { class: "inbox-section one" },
      tab === "filed" && dismissAll ? h("div", { class: "inbox-section-head" }, h("span", { class: "spacer" }), dismissAll) : null,
      h("div", { class: "inbox-list" }, shown.map(safeItem))) : h("p", { class: "inbox-tab-empty" }, "Nothing here right now.")] : [
      section("On the way", is("downloading", "waiting", "matching")),
      section("Needs you", [...ready, ...is("review", "nomatch", "local", "error")]),
      section("Filed", filed, dismissAll, filed.length > FILED_SHOWN && !inboxState.allFiled ? h("button", { class: "link-btn inbox-all", type: "button",
        onclick: () => { inboxState.allFiled = true; renderInbox(); } }, tr("Show all {n}", { n: filed.length.toLocaleString() })) : null),
      section("Skipped", is("skipped"))]));
  const tabs = $(".inbox-tabs", body);
  if (tabs) tabs.scrollLeft = tabsAt;
  if (tabFocus != null) tabs?.querySelector(`[data-tab="${tabFocus}"]`)?.focus({ preventScroll: true });
  // The button for what's in front of you: on its own tab, a problem's is "Try again".
  const retry = tab === "error" && shown.length;
  const file = ready.length && ["", "ready"].includes(tab);
  $("#inbox-foot").hidden = !retry && !file; // only there when there's something to do for all of them
  setKids($("#inbox-foot"), h("span", { class: "spacer" }),
    retry ? h("button", { class: "btn primary", type: "button", "data-act": "retry-problems",
      onclick: (e) => inboxAction("/api/inbox/retry-problems", {}, null, e.currentTarget) }, `Try again on ${plural(shown.length, "problem")}`)
      : file ? h("button", { class: "btn primary", type: "button", "data-act": "accept-ready", onclick: (e) => inboxAction("/api/inbox/accept-ready", {}, (res) =>
        toastFiled(res), e.currentTarget) }, `File ${plural(ready.length, "confident match", "confident matches")}`) : null);
  restoreWorking(body, $("#inbox-foot"));
}

/** What to call an album: its title, a lone song's file name, or when it was imported. Never "Import 20261223102957-f3ni". */
function inboxName(g) {
  if (g.title) return g.title;
  if (g.paths.length === 1 && !(g.transfer?.files > 1)) return g.paths[0].split("/").pop().replace(/\.[^.]+$/, "");
  const leaf = g.key.split("/").pop();
  const m = leaf.match(/^Import (\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)-\w+$/);
  if (!m) return leaf;
  if (g.status === "downloading") return tr("New music");
  const when = new Date(Date.UTC(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +m[6]));
  return tr("Imported {when}", { when: when.toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) });
}

const SONG_STATES = { done: "Done", waiting: "Waiting", failed: "Didn't arrive" };

/** What's in the album, song by song (with how far each is, while it arrives). */
function inboxSongs(g) {
  const songs = g.transfer?.songs || g.paths.map((p) => ({ name: p.split("/").pop() }));
  const all = inboxState.allSongs.has(g.key) || songs.length <= SONGS_SHOWN + 1;
  const flip = (e) => {
    inboxState.allSongs[all ? "delete" : "add"](g.key);
    setKids(e.currentTarget.closest(".inbox-songs"), inboxSongs(inboxState.data.groups.find((x) => x.key === g.key) || g));
  };
  return [h("ul", {}, (all ? songs : songs.slice(0, SONGS_SHOWN)).map((s) => h("li", { class: s.state || "" },
    h("span", { class: "inbox-song", dir: "auto" }, s.name.replace(/\.[^.]+$/, "")),
    s.state ? h("span", { class: "inbox-song-state" }, SONG_STATES[s.state] || `${Math.round(s.progress * 100)}%`) : null))),
  songs.length > SONGS_SHOWN + 1 ? h("button", { class: "link-btn", type: "button", onclick: flip }, all ? tr("Show less") : tr("Show all {n}", { n: songs.length.toLocaleString() })) : null];
}

const arrivingText = (t) => [`${t.finished} of ${plural(t.files, "song")}`, etaText(t.eta)].filter(Boolean).join("\u00a0· ");
const arrivingHint = (t) => (t.kind !== "import" ? "" : t.paused
  ? "Paused: nothing is coming in. Open Codetta on the device that's sending it."
  : "Keep Codetta open on the device that's sending it.");

function inboxItem(g, d) {
  const name = inboxName(g);
  const t = g.transfer;
  const btn = (label, onclick, primary = false, act = null) => h("button", { class: `btn small${primary ? " primary" : ""}`, type: "button", onclick,
    "data-act": act ? `${act}:${g.key}` : null }, label);
  const accept = (el) => inboxAction("/api/inbox/accept", { key: g.key }, toastOne, el);
  const again = (el) => inboxAction("/api/inbox/rematch", { key: g.key }, null, el);
  const review = () => reviewInboxGroup(g);
  // You have it already: which one stays? Replacing it is the obvious thing only when the new one sounds better.
  const copy = !!g.owned?.same && ["ready", "review", "nomatch", "local"].includes(g.status);
  const better = copy && g.owned.quality?.verdict === "better";
  const choose = copy && !better && ["ready", "review"].includes(g.status); // your call: the choices are in its details
  const replace = async (el) => { if (await askReplace(g)) inboxAction("/api/inbox/accept", { key: g.key, replace: true }, toastOne, el); };
  const openYours = () => { closeDialog($("#inbox-dialog")); navigate(g.owned.folder); };
  // One clear thing to do, and the rest behind ⋯.
  const main = better ? btn("Replace…", (e) => replace(e.currentTarget), true, "replace") : choose ? btn("Choose", () => show(), true) : {
    ready: () => btn("File", (e) => accept(e.currentTarget), true, "accept"),
    local: () => btn(copy ? "Keep both" : "File", (e) => accept(e.currentTarget), true, "accept"),
    review: () => btn("Review", review, true),
    nomatch: () => btn("Search", review, true),
    error: () => btn("Try again", (e) => again(e.currentTarget), true, "rematch"),
    skipped: () => btn("Look again", (e) => again(e.currentTarget), false, "rematch"),
    filed: () => (g.dest ? btn("Open", () => { closeDialog($("#inbox-dialog")); navigate(g.dest); }) : null),
  }[g.status]?.();
  const remove = async (el) => {
    if (await ask({ title: `Remove “${name}” from the inbox?`, danger: true, confirmLabel: "Move to Recently deleted",
      message: g.files === 1 ? "Its 1 file goes to Recently deleted for 30 days. Activity can put it back."
        : `Its ${plural(g.files, "file")} go to Recently deleted for 30 days. Activity can put them back.` })) {
      inboxAction("/api/inbox/remove", { key: g.key }, () => toast(`Removed “${name}”. Undo is in Activity.`, "success"), el);
    }
  };
  const more = (el) => [
    (copy ? better && g.status !== "local" : g.status === "ready" || (g.status === "error" && d.online))
      ? { icon: "search", label: g.status === "nomatch" ? "Search" : "Review", run: review } : null,
    copy && !(g.status === "local" && !better) ? { icon: "check", label: "Keep both", title: "File it next to the one you have", run: () => accept(el) } : null,
    copy && !better ? { icon: "swap", label: "Replace…", title: "Put this copy in place of the one you have", run: () => replace(el) } : null,
    g.status === "review" && !copy ? { icon: "check", label: "Use this match", run: () => accept(el) } : null,
    g.status === "nomatch" && !copy ? { icon: "tag", label: "Keep its own tags", run: () => accept(el) } : null,
    choose ? { icon: "search", label: "Review", run: review } : null,
    g.owned ? { icon: "folder", label: "Open the one in your library", run: openYours } : null,
    ["ready", "review", "nomatch", "local", "error"].includes(g.status)
      ? { icon: "next", label: "Skip", title: "Leave it where it is", run: () => inboxAction("/api/inbox/skip", { key: g.key }, null, el) } : null,
    g.status === "filed" ? { icon: "close", label: "Dismiss", title: "Take it off this list (the album stays in your library)",
      run: () => inboxAction("/api/inbox/dismiss", { key: g.key }, null, el) } : null,
    // Not while its songs are still being sent: they'd go on arriving.
    !["filed", "matching"].includes(g.status) && g.files && !(t?.kind === "import" && !t.paused)
      ? { icon: "trash", label: "Remove", danger: true, run: () => remove(el) } : null,
  ].filter(Boolean);
  const extras = more(null).length;
  const rel = g.release, n = t?.files || g.files, id = `ibx-${g.key}`;
  // The release's cover, or (still in the inbox) the one in the files themselves.
  const own = g.status !== "filed" && g.paths.length ? `/api/art?path=${encodeURIComponent(g.paths[0])}&size=250` : null; // a thumbnail, not the original
  const filed = g.status === "filed";
  const [tone, says] = inboxSays(g, copy);
  const songs = h("div", { class: "inbox-songs" });
  const details = h("div", { class: "ibx-more", id, hidden: true });
  const row = (label, ...what) => h("div", { class: "ibx-fact" }, h("dt", {}, label), h("dd", {}, ...what));
  const fill = () => {
    setKids(songs, inboxSongs(inboxState.data.groups.find((x) => x.key === g.key) || g));
    setKids(details, h("dl", {},
      rel ? row("Match", g.score != null ? h("strong", {}, `${g.score}%`) : null, g.score != null ? "\u00a0· " : null, mbMeta(rel), " ", sourceBadge(rel)) : null,
      g.owned ? row("You have", [plural(g.owned.tracks, "song"), g.owned.quality?.old].filter(Boolean).join("\u00a0· "), "  ", h("button", { class: "link-btn", type: "button", onclick: openYours }, "Open")) : null,
      g.owned ? row("This one", [plural(n, "song"), g.owned.quality?.new].filter(Boolean).join("\u00a0· ")) : null,
      g.note && ![HAVE_IT, says].includes(g.note) && !t ? row("Note", g.note) : null,
      row("Folder", h("span", { dir: "auto" }, inboxLabel(g.key)))),
    choose ? h("div", { class: "ibx-choice" },
      h("button", { class: "btn", type: "button", "data-act": `keep-mine:${g.key}`, onclick: (e) => remove(e.currentTarget) }, "Keep mine"),
      h("button", { class: "btn", type: "button", "data-act": `keep-both:${g.key}`, onclick: (e) => accept(e.currentTarget) }, "Keep both"),
      h("button", { class: "btn", type: "button", "data-act": `replace:${g.key}`, onclick: (e) => replace(e.currentTarget) }, "Replace…")) : null,
    songs);
  };
  const show = (on = details.hidden) => {
    inboxState.open[on ? "add" : "delete"](g.key);
    if (on) fill(); else setKids(details);
    details.hidden = !on;
    head.setAttribute("aria-expanded", String(on));
  };
  const words = [h("span", { class: "inbox-title", dir: "auto" }, name),
    h("span", { class: "ibx-sub" }, g.artist ? h("span", { dir: "auto", translate: "no" }, g.artist) : null, t || filed ? null : h("span", { class: "ibx-n" }, g.artist ? "·\u00a0" : null, plural(n, "song"))),
    t ? null : h("span", { class: `ibx-says ${tone}`, dir: filed ? "auto" : null }, h("span", {}, says), filed ? null : icon("chevron"))];
  const head = filed ? h("div", { class: "ibx-open" }, words)
    : h("button", { class: "ibx-open inbox-toggle", type: "button", "aria-expanded": "false", "aria-controls": id, onclick: () => show() }, words);
  const thumb = rel?.id && d.online ? mbThumb(rel.id, 250, own) : mbThumb(null, 250, own);
  const el = h("div", { class: `inbox-item ibx ${g.status}`, "data-key": g.key },
    h("div", { class: "ibx-cover", onclick: filed ? null : () => show() }, thumb),
    h("div", { class: "inbox-main" }, head,
      t ? h("div", { class: "inbox-arriving" }, progressBar(t.progress, arrivingText(t)), h("p", { class: "hint inbox-hint" }, arrivingHint(t))) : null),
    h("div", { class: "inbox-actions" }, main, extras ? h("button", { class: "icon-btn inbox-more", type: "button", "aria-label": tr("More for {name}", { name }), "data-act": `more:${g.key}`,
      onclick: (e) => openToolsMenu(e.currentTarget, more(e.currentTarget)) }, icon("more")) : null),
    details);
  if (!filed && inboxState.open.has(g.key)) show(true);
  return el;
}

/** The one thing to know about an album, in a few plain words, and how it feels: [tone, words]. The rest is a tap away. */
function inboxSays(g, copy) {
  if (g.status === "filed") return ["", g.dest ? tr("In {folder}", { folder: g.dest }) : g.note];
  if (copy) {
    const q = g.owned.quality?.verdict;
    if (q === "worse") return ["warn", "Your copy is better"];
    if (q === "better") return ["good", tr("Better than yours: {old} → {new}", g.owned.quality)];
    return ["warn", "You already have this"];
  }
  if (g.owned && ["ready", "review", "nomatch", "local"].includes(g.status)) return ["warn", "You may have this"];
  return {
    downloading: ["", "Still arriving"], waiting: ["", "Next to be looked up"], matching: ["", "Looking it up…"],
    ready: ["good", "Ready to file"], review: ["warn", g.score != null ? tr("Check the match: {n}%", { n: g.score }) : "Check the match"],
    nomatch: ["warn", "Not found online"], local: ["", "Files by its own tags"], error: ["bad", g.note || "Something went wrong"], skipped: ["", "Skipped"],
  }[g.status] || ["", g.note || ""];
}

/** Only the progress moved: move the bars, and leave the rest (an open menu, where you've scrolled) alone. */
function updateArriving(d) {
  for (const g of d.groups.filter((x) => x.transfer)) {
    const el = $("#inbox-body").querySelector(`.inbox-item[data-key="${CSS.escape(g.key)}"]`);
    if (!el) continue;
    const pct = Math.round(g.transfer.progress * 100), bar = el.querySelector(".sk-progress");
    bar.setAttribute("aria-valuenow", String(pct));
    bar.firstChild.style.width = `${Math.max(2, pct)}%`;
    el.querySelector(".dl-progress-text").textContent = [`${pct}%`, arrivingText(g.transfer)].join("\u00a0· ");
    el.querySelector(".inbox-hint").textContent = arrivingHint(g.transfer);
    const songs = el.querySelector(".inbox-songs");
    if (songs) setKids(songs, inboxSongs(g));
  }
}
// The inbox without what moves while an album arrives: the same as before means only the bars moved.
const inboxShape = (d) => JSON.stringify(d, (k, v) => (k === "transfer" && v ? true : v));

// ---- Soulseek through slskd ---------------------------------------------------------------------------
//
// "!slskd" in the search bar turns into a chip; Enter then asks the user's own slskd.
// Codetta downloads the best copy into the inbox, and the Soulseek sheet asks
// whether to keep it (or blocklist it and try the next one).

export const sk = { data: null, timer: null, focus: null, picking: null, form: null, shown: {}, sel: {},
  open: new Set(), asked: new Set(), allSongs: new Set() }; // open: requests with their details shown
export const SK_LABELS = {
  searching: "Searching", choosing: "Pick a source", downloading: "Downloading", fetched: "Downloaded", arrived: "Matching", imported: "Imported",
  nothing: "Nothing found", failed: "Couldn't get it", cancelled: "Cancelled",
};
export const SK_ACTIVE = ["searching", "choosing", "downloading", "fetched"];
export const skReady = () => connectionOn("slskd") && !!sk.data?.configured;
/** "about 3 min left" from seconds (null: not known yet). */
export const etaText = (s) => {
  if (s == null) return "";
  if (s < 60) return "less than a minute left";
  const m = Math.round(s / 60); // whole minutes first: never "1 h 60 min"
  if (m < 60) return `about ${m} min left`;
  return m % 60 ? `about ${Math.floor(m / 60)} h ${m % 60} min left` : `about ${m / 60} h left`;
};

/** A thin download bar with "62% · about 3 min left" under it. */
export function progressBar(fraction, extra = "") {
  const pct = Math.round(fraction * 100);
  const bar = h("div", { class: "sk-progress", role: "progressbar", "aria-label": "Download progress",
    "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(pct) }, h("span", {}));
  bar.firstChild.style.width = `${Math.max(2, pct)}%`;
  return h("div", { class: "dl-progress" }, bar, h("span", { class: "dl-progress-text" }, [`${pct}%`, extra].filter(Boolean).join("\u00a0· ")));
}

export const skSize = (b) => (b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(b / 1e6))} MB`);

export async function loadSlskd() {
  try { sk.data = await api("GET", "/api/slskd"); } catch { sk.data = null; }
  return sk.data;
}
