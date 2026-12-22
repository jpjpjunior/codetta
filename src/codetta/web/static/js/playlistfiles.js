// Playlists as files (saved for other players, imported from the library) and from Spotify.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, h, icon, setKids } from "./dom.js";
import { api } from "./api.js";
import { els, plural, toast } from "./state.js";
import { openToolsMenu } from "./tools.js";
import { copyText } from "./account.js";
import { skReady } from "./inbox.js";
import { setBang } from "./search.js";
import { addSmartFiles, openSmartEditor } from "./smartlists.js";

// ---- Settings → Listening: save playlists as .m3u8 files ------------------------------------------

/** The rows for Settings → Listening → Playlists. */
export async function playlistFileSettings() {
  const s = await api("GET", "/api/playlist-files/settings");
  const redraw = () => setKids($("#set-playlist-files"), draw());
  const draw = () => {
    const sw = h("input", { type: "checkbox", role: "switch", checked: s.on });
    const folder = h("input", { type: "text", value: s.folder ?? "Playlists", maxlength: "500", autocomplete: "off",
      spellcheck: "false", "aria-label": "Folder in your music folder", placeholder: "Playlists" });
    const save = async (value) => {
      try {
        Object.assign(s, await api("PUT", "/api/playlist-files/settings", { folder: value }));
        toast(value === null ? "Playlists are no longer saved as files" : `Playlists are saved in “${value || "your music folder"}”`, "success");
      } catch (err) { toast(err.message, "error"); }
      redraw();
    };
    sw.addEventListener("change", () => save(sw.checked ? folder.value.trim().replace(/^\/+|\/+$/g, "") : null));
    const apply = h("button", { class: "btn small", type: "button", onclick: () => save(folder.value.trim().replace(/^\/+|\/+$/g, "")) }, "Save");
    return [
      h("label", { class: "switch-row set-row", "data-keys": "playlists files m3u m3u8 navidrome jellyfin plex export save" },
        h("span", { class: "switch-text" },
          h("span", { class: "switch-title" }, "Save playlists as files"),
          h("span", { class: "switch-sub" }, "Each playlist becomes an .m3u8 file in your music folder, so Navidrome, Jellyfin, Plex and other players show it too. Codetta keeps the files up to date.")),
        sw),
      s.on ? h("div", { class: "set-row set-pl-folder" },
        h("label", { class: "field" }, h("span", { class: "field-label" }, "Folder in your music folder"),
          h("span", { class: "set-inline" }, folder, apply)),
        h("p", { class: "hint" }, s.files ? `${plural(s.files, "playlist")} saved there. Only files Codetta wrote are ever changed or removed.`
          : "Only files Codetta wrote are ever changed or removed.")) : null];
  };
  return draw();
}

// ---- Your music → Playlists → Import ----------------------------------------------------------------

/** The Import menu next to New playlist. ``done`` reloads Your music. */
export function openPlaylistImport(anchor, done) {
  openToolsMenu(anchor, [
    { icon: "folder", label: "Playlist files in your library…", run: () => importFiles(done),
      title: ".m3u and .m3u8 files from other players" },
    { icon: "upload", label: "From Spotify…", run: () => importSpotify(done),
      title: "From the data export you can ask Spotify for in your account's privacy settings" },
    { icon: "spark", label: "New smart playlist…", run: async () => { if (await openSmartEditor()) done(); },
      title: "Rules that pick the songs, and keep up as you listen (Navidrome's smart playlists)" },
    { icon: "spark", label: "Smart playlist (.nsp)…", run: async () => { if (await addSmartFiles()) done(); },
      title: "Navidrome's rules files: the songs are picked for you, and keep up as you listen" },
  ]);
}

async function importFiles(done) {
  let found;
  try { found = (await api("GET", "/api/playlist-files")).files; } catch (err) { toast(err.message, "error"); return; }
  if (!found.length) {
    await ask({ title: "No playlist files found", message: "Codetta looked for .m3u and .m3u8 files in your music folder and found none.", cancelLabel: null });
    return;
  }
  const picked = new Set(found.filter((f) => !f.imported).map((f) => f.path));
  const rows = found.map((f) => {
    const box = h("input", { type: "checkbox", checked: picked.has(f.path) });
    box.addEventListener("change", () => { box.checked ? picked.add(f.path) : picked.delete(f.path); });
    return h("label", { class: "check pl-import-row" }, box,
      h("span", { class: "pl-import-text" },
        h("span", { class: "pl-import-name", dir: "auto" }, f.name),
        h("span", { class: "hint", dir: "auto" }, [f.path,
          f.entries === f.found ? plural(f.found, "song") : `${f.found} of ${plural(f.entries, "song")} found`,
          f.imported ? "imported before: importing again updates it" : ""].filter(Boolean).join("\u00a0· "))));
  });
  if (!await ask({ title: "Import playlist files", cls: "pl-import",
    message: "Each file becomes a playlist here and in your music apps. Songs that aren't in your library are left out.",
    details: h("div", { class: "pl-import-list" }, rows), confirmLabel: "Import" })) return;
  if (!picked.size) return;
  try {
    const d = await api("POST", "/api/playlist-files/import", { paths: [...picked] });
    toast(d.playlists.length === 1 ? `Imported “${d.playlists[0].name}”` : `Imported ${plural(d.playlists.length, "playlist")}`, "success");
    done();
  } catch (err) { toast(err.message, "error"); }
}

/** Songs from Spotify's export files: Playlist1.json ("playlists") and YourLibrary.json (liked "tracks"). */
export function spotifyPlaylists(files) {
  const out = [];
  for (const data of files) {
    for (const p of data?.playlists || []) {
      const tracks = (p.items || []).map((i) => i?.track).filter((t) => t?.trackName)
        .map((t) => ({ title: String(t.trackName), artist: String(t.artistName || ""), album: String(t.albumName || "") }));
      if (tracks.length) out.push({ name: String(p.name || "Spotify playlist").slice(0, 200), tracks: tracks.slice(0, 10000) });
    }
    const liked = (data?.tracks || []).filter((t) => t?.track)
      .map((t) => ({ title: String(t.track), artist: String(t.artist || ""), album: String(t.album || "") }));
    if (liked.length) out.push({ name: "Liked Songs", tracks: liked.slice(0, 10000) });
  }
  return out.slice(0, 500);
}

function pickFiles() {
  return new Promise((resolve) => {
    const input = h("input", { type: "file", accept: ".json,application/json", multiple: true, hidden: true });
    input.addEventListener("change", () => { resolve([...input.files]); input.remove(); });
    input.addEventListener("cancel", () => { resolve([]); input.remove(); });
    document.body.append(input);
    input.click();
  });
}

async function importSpotify(done) {
  if (!await ask({ title: "Import from Spotify",
    message: "Ask Spotify for your data (Account → Privacy settings → Download your data). When the email comes, choose Playlist1.json and YourLibrary.json from the download. Codetta matches each song with your library by artist and title.",
    confirmLabel: "Choose files" })) return;
  const files = await pickFiles();
  if (!files.length) return;
  let lists;
  try {
    lists = spotifyPlaylists(await Promise.all(files.map(async (f) => JSON.parse(await f.text()))));
  } catch {
    toast("Those don't look like Spotify's export files (Playlist1.json, YourLibrary.json).", "error");
    return;
  }
  if (!lists.length) { toast("No playlists or liked songs in those files.", "error"); return; }
  let preview;
  try { preview = (await api("POST", "/api/playlists/spotify", { playlists: lists, preview: true })).playlists; } catch (err) { toast(err.message, "error"); return; }
  const picked = new Set(preview.map((p, i) => (p.found ? i : -1)).filter((i) => i >= 0));
  const missingText = (p) => p.missing.map((m) => `${m.artist} - ${m.title}`).join("\n");
  const rows = preview.map((p, i) => {
    const box = h("input", { type: "checkbox", checked: picked.has(i), disabled: !p.found });
    box.addEventListener("change", () => { box.checked ? picked.add(i) : picked.delete(i); });
    const missing = p.missing.length ? h("details", { class: "pl-missing" },
      h("summary", {}, p.missing.length === 1 ? "1 song isn't in your library" : `${p.missing.length} songs aren't in your library`),
      h("button", { class: "link-btn", type: "button", onclick: async () => { await copyText(missingText(p)); toast("Copied the list", "success"); } },
        icon("copy"), "Copy the list"),
      h("ul", {}, p.missing.slice(0, 200).map((m) => h("li", { dir: "auto" }, `${m.artist} – ${m.title}`,
        skReady() ? h("button", { class: "link-btn", type: "button",
          onclick: () => { $("#confirm-cancel").click(); els.filter.value = `${m.artist} ${m.title}`; setBang(true); els.filter.focus(); } },
        "Find in slskd") : null)),
      p.missing.length > 200 ? h("li", {}, `and ${p.missing.length - 200} more (in the copied list)`) : null)) : null;
    return h("div", { class: "pl-import-row" },
      h("label", { class: "check" }, box, h("span", { class: "pl-import-text" },
        h("span", { class: "pl-import-name", dir: "auto" }, p.name),
        h("span", { class: "hint" }, `${p.found} of ${plural(p.songs, "song")} found`))),
      missing);
  });
  if (!await ask({ title: "Import from Spotify", cls: "pl-import",
    message: "Each playlist is made with the songs found in your library.",
    details: h("div", { class: "pl-import-list" }, rows), confirmLabel: "Import" })) return;
  const chosen = preview.map((_, i) => i).filter((i) => picked.has(i)).map((i) => lists[i]);
  if (!chosen.length) return;
  try {
    const d = await api("POST", "/api/playlists/spotify", { playlists: chosen, preview: false });
    const made = d.playlists.filter((p) => p.id);
    toast(made.length === 1 ? `Imported “${made[0].name}”` : `Imported ${plural(made.length, "playlist")}`, "success");
    done();
  } catch (err) { toast(err.message, "error"); }
}
