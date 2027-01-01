// People: listeners the owner adds (Settings → People), and a listener's own music-app sign-in
// (Settings → Music apps, when a listener is signed in).
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, h, setKids } from "./dom.js";
import { api } from "./api.js";
import { toast } from "./state.js";
import { APPS, copyField } from "./subsonic.js";

const when = (t) => {
  if (!t) return "Hasn't signed in yet";
  const s = Math.max(0, Date.now() / 1000 - t);
  return s < 3600 ? "Active in the last hour" : s < 86400 ? `Active ${Math.round(s / 3600)} h ago`
    : `Active ${Math.round(s / 86400)} d ago`;
};

function passwordInput(label, autocomplete = "new-password") {
  return h("input", { type: "password", minlength: "8", maxlength: "1024", required: true, autocomplete, "aria-label": label });
}

function personRow(p, redraw) {
  const reset = async () => {
    const input = passwordInput(`New password for ${p.username}`);
    if (!await ask({ title: `New password for ${p.username}`, message: "They're signed out everywhere and sign in again with this one. Their favourites and playlists stay.",
      details: h("label", { class: "field" }, h("span", { class: "field-label" }, "New password"), input), confirmLabel: "Set password" })) return;
    try {
      await api("POST", `/api/people/${p.id}/password`, { password: input.value });
      toast(`New password set for ${p.username}`, "success");
    } catch (err) { toast(err.message, "error"); }
  };
  const remove = async () => {
    if (!await ask({ title: `Remove ${p.username}?`, danger: true, confirmLabel: "Remove",
      message: `${p.username} is signed out everywhere, and their favourites, playlists, play history, music-app password and ListenBrainz token are deleted. This can't be undone.` })) return;
    try {
      await api("DELETE", `/api/people/${p.id}`);
      toast(`${p.username} was removed`, "success");
      redraw();
    } catch (err) { toast(err.message, "error"); }
  };
  // A library manager keeps their own account and listening, and may also change the music.
  const manager = h("input", { type: "checkbox", role: "switch", checked: !!p.manager, "aria-label": `${p.username} manages the library` });
  manager.addEventListener("change", async () => {
    manager.disabled = true;
    try {
      const d = await api("PUT", `/api/people/${p.id}`, { manager: manager.checked });
      p.manager = d.manager;
      toast(d.manager ? `${p.username} can manage the library now` : `${p.username} can listen, not change the library`, "success");
    } catch (err) { manager.checked = !!p.manager; toast(err.message, "error"); }
    manager.disabled = false;
  });
  return h("div", { class: "people-person" },
    h("div", { class: "people-top" },
      h("span", { class: "people-avatar", "aria-hidden": "true" }, (Array.from(p.username)[0] || "?").toUpperCase()),
      h("span", { class: "switch-text" }, h("span", { class: "switch-title", dir: "auto", translate: "no" }, p.username),
        h("span", { class: "switch-sub" }, when(p.last_seen))),
      h("span", { class: "people-actions" },
        h("button", { class: "btn small", type: "button", onclick: reset }, "New password"),
        h("button", { class: "btn small danger", type: "button", onclick: remove }, "Remove"))),
    h("label", { class: "switch-row people-role" },
      h("span", { class: "switch-text" }, h("span", { class: "switch-title" }, "Manages the library")),
      manager));
}

function addForm(redraw) {
  const name = h("input", { type: "text", maxlength: "64", required: true, dir: "auto", autocomplete: "off", autocapitalize: "off", spellcheck: "false", "aria-label": "Name" });
  const pass = passwordInput("First password");
  const err = h("div", { class: "error-box", role: "alert", hidden: true });
  const form = h("form", { class: "set-card people-add" },
    h("div", { class: "people-add-row" },
      h("label", { class: "field" }, h("span", { class: "field-label" }, "Name (they sign in with it)"), name),
      h("label", { class: "field" }, h("span", { class: "field-label" }, "First password"), pass)),
    err,
    h("div", { class: "people-add-foot" },
      h("p", { class: "hint" }, "Tell them the password; they can change it in their own Settings."),
      h("button", { class: "btn primary", type: "submit" }, "Add")));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.hidden = true;
    try {
      const p = await api("POST", "/api/people", { username: name.value, password: pass.value });
      toast(`${p.username} can sign in now`, "success");
      redraw();
    } catch (error) { err.textContent = error.message; err.hidden = false; }
  });
  return form;
}

/** Settings → People (the owner's). */
export async function peopleSettings() {
  const box = h("div", { class: "people-box" });
  const redraw = async () => {
    let d;
    try { d = await api("GET", "/api/people"); } catch (err) { setKids(box, h("p", { class: "set-card hint set-pad" }, err.message)); return; }
    if (!d.available) {
      setKids(box, h("p", { class: "set-card hint set-pad" }, "Adding people needs sign-in, which is off on this Codetta (or this is the desktop app)."));
      return;
    }
    setKids(box,
      d.damaged ? h("div", { class: "error-box set-pad" }, d.damaged) : null,
      h("div", { class: "set-card people-list" },
        d.people.length ? d.people.map((p) => personRow(p, redraw)) : h("p", { class: "hint set-pad" }, "Nobody else yet.")),
      d.damaged ? null : [h("h3", { class: "set-group" }, "Add someone"), addForm(redraw)]);
  };
  await redraw();
  return box;
}

/** Settings → Music apps, for a listener: their own sign-in for music apps. */
export async function myMusicApps() {
  const box = $("#set-my-apps");
  if (!box) return;
  let d;
  try { d = await api("GET", "/api/me/music-apps"); } catch (err) { setKids(box, h("p", { class: "hint set-lead" }, err.message)); return; }
  const remake = async () => {
    try { await api("POST", "/api/me/music-apps/password"); toast("New app password: sign in again in your apps", "success"); myMusicApps(); }
    catch (err) { toast(err.message, "error"); }
  };
  setKids(box,
    h("p", { class: "hint set-lead" }, `Play the library in ${APPS}. Your favourites, playlists and plays there are your own.`),
    d.enabled ? h("div", { class: "set-card my-apps" },
      h("p", { class: "hint" }, "In your app, add a Subsonic (or Navidrome) server with these details:"),
      copyField("Server address", location.origin),
      copyField("Username", d.username),
      copyField("App password", d.password, true),
      h("p", { class: "hint" }, "This password only works in music apps, never for signing in here."),
      h("button", { class: "link-btn", type: "button", onclick: remake }, "Make a new password (signs your apps out)"))
      : h("p", { class: "hint set-lead" }, "Music apps are switched off on this Codetta. Ask whoever runs it to turn them on."));
}
