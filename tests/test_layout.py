"""The player bar against everything else on screen, in real browsers (#21).

Fixed bars, menus and panels pile up at the bottom of the window: the player, the selection bar,
the phone's tab bar, right-click and ⋯ menus, the editor. A CSS rule meant for one layout can win
in another (that's how #21 happened), and nothing but a browser can tell. So this opens an album,
plays a song, and checks at phone, tablet and desktop sizes, in Chromium, WebKit (every iPhone
browser) and Firefox, that each of them can be seen and clicked: nothing covers anything else,
and the desktop player sits flush with the bottom of the window.

They take a few minutes, so they run in CI (their own job) or with ``CODETTA_LAYOUT_TESTS=1``, and
need Playwright and its browsers (``pip install playwright && playwright install chromium webkit
firefox``). ``LAYOUT_SHOTS=<folder>`` also saves a screenshot of each layout with songs selected.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import socket
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest

if not (os.environ.get("CI") or os.environ.get("CODETTA_LAYOUT_TESTS")):
    pytest.skip("browser layout tests: CI runs them, or set CODETTA_LAYOUT_TESTS=1", allow_module_level=True)
sync_api = pytest.importorskip("playwright.sync_api")

from codetta.core.engine import MetadataEngine  # noqa: E402
from tests.conftest import FIXTURES_DIR  # noqa: E402

ALBUM = "Northern Lights/Quiet Harbour (2019)"
SONGS = 14  # more than fit on a phone, so the list scrolls under the player

LAYOUTS = {
    # name: (viewport, touch, the Home Screen app's listening layout)
    "phone": ({"width": 390, "height": 844}, True, False),
    "phone-app": ({"width": 390, "height": 844}, True, True),
    "tablet": ({"width": 820, "height": 1180}, True, False),
    "desktop-small": ({"width": 1100, "height": 700}, False, False),
    "desktop": ({"width": 1440, "height": 900}, False, False),
}
DESK = {"desktop-small", "desktop"}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    import uvicorn

    from codetta.web.app import Settings, create_app

    root = tmp_path_factory.mktemp("layout")
    album = root / "music" / ALBUM
    album.mkdir(parents=True)
    engine = MetadataEngine()
    for n in range(1, SONGS + 1):
        dest = album / f"{n:02d} Song {n}.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", dest)
        engine.update_tags(dest, {"title": f"Song {n}", "tracknumber": str(n), "artist": "Northern Lights",
                                  "albumartist": "Northern Lights", "album": "Quiet Harbour", "date": "2019"})
    for n in range(45):  # enough artists at the top for the A–Z scrubber
        artist = root / "music" / f"{'ABCDEFGHIJKLMNOPQRSTUVWXYZ'[n % 26]}rtist {n:02d}"
        artist.mkdir()
        shutil.copy2(FIXTURES_DIR / "sample.flac", artist / "01.flac")
    app = create_app(Settings(music_dir=root / "music", config_dir=root / "config", auth=False))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    end = time.time() + 20
    while not srv.started:
        assert time.time() < end, "the test server didn't start"
        time.sleep(0.05)
    url = f"http://127.0.0.1:{port}"
    # First-run setup done, as on any library in use: its screens would cover everything here.
    import json
    import urllib.request

    from codetta.core.onboarding import STEPS

    def send(method, path, body):
        req = urllib.request.Request(url + path, data=json.dumps(body).encode(), method=method,
                                     headers={"Content-Type": "application/json", "Origin": url})
        urllib.request.urlopen(req, timeout=10).read()
    send("PUT", "/api/connections", {"enabled": {"musicbrainz": False}})
    for step in STEPS:
        send("POST", f"/api/onboarding/{step}", {})
    yield url
    srv.should_exit = True
    thread.join(10)


@pytest.fixture(scope="module", params=["chromium", "webkit", "firefox"])
def browser(request):
    with sync_api.sync_playwright() as p:
        try:
            b = getattr(p, request.param).launch()
        except Exception as exc:  # that browser isn't installed here
            pytest.skip(f"{request.param} isn't available: {str(exc).splitlines()[0]}")
        yield b
        b.close()


def _open_layout_page(browser, server, name, *, lang=None, locale=None):
    viewport, touch, app_mode = LAYOUTS[name]
    context_args = {"viewport": viewport, "has_touch": touch}
    if locale:
        context_args["locale"] = locale
    ctx = browser.new_context(**context_args)
    from codetta import __version__  # What's new already seen: it would open over everything
    ctx.add_init_script(f"try {{ localStorage.setItem('codetta-seen-version', '{__version__}') }} catch {{}}")
    if lang:
        ctx.add_init_script(f"try {{ if (!localStorage.getItem('codetta-lang')) localStorage.setItem('codetta-lang', '{lang}') }} catch {{}}")
    if app_mode:
        ctx.add_init_script("try { localStorage.setItem('codetta-layout', 'app') } catch {}")
    if browser.browser_type.name == "firefox":
        # Firefox can't play without a sound device (servers and CI have none), and the player
        # closes on that error. What's on screen is the point here, not the sound.
        ctx.add_init_script("""
          addEventListener("error", (e) => { if (e.target instanceof HTMLMediaElement) e.stopImmediatePropagation(); }, true);
          // Playing as far as the page can tell: "paused" says so too (the page checks it).
          const pause = HTMLMediaElement.prototype.pause;
          Object.defineProperty(HTMLMediaElement.prototype, "paused", { configurable: true, get() { return !this.__playing; } });
          HTMLMediaElement.prototype.play = function () { this.__playing = true; this.dispatchEvent(new Event("play")); this.dispatchEvent(new Event("playing")); return Promise.resolve(); };
          HTMLMediaElement.prototype.pause = function () { const was = this.__playing; this.__playing = false; pause.call(this); if (was) this.dispatchEvent(new Event("pause")); };
        """)
    ctx.set_default_timeout(8000)
    # Settings follow the account (js/prefsync.js); the tests share one server, so each page starts
    # with none, and what one test chooses never carries into the next.
    ctx.route("**/api/account/prefs", lambda route: route.fulfill(json={"prefs": {}}))
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(f"{server}/#/{ALBUM.replace(' ', '%20')}")
    pg.locator(".track-row:not(.head)").first.wait_for()
    if lang:
        # The catalog loads after the page; wait until the language is on screen.
        pg.locator(f"html[lang='{lang}']").wait_for(state="attached")
        if lang == "ar":
            pg.locator("html[dir='rtl']").wait_for(state="attached")
    # First-run screens (welcome, what's new) aren't what this is about.
    pg.evaluate("document.querySelectorAll('dialog[open]').forEach((d) => d.close()); const w = document.getElementById('welcome'); if (w) w.hidden = true")
    # Play the first song, and let the bar finish arriving. The page settles first (its covers and
    # lookups loaded): the first page of a browser just started on a slow CI machine (WebKit, mostly)
    # can still be laying out the album when the click comes, and a click waits for a still button.
    pg.wait_for_load_state("networkidle")
    pg.locator(".track-row:not(.head) .play-btn").first.click(timeout=20000)
    pg.locator(".now-playing:not([hidden])").wait_for()
    pg.wait_for_timeout(900)
    pg.layout = name
    return ctx, pg, errors


@pytest.fixture(params=list(LAYOUTS))
def page(request, browser, server):
    ctx, pg, errors = _open_layout_page(browser, server, request.param)
    yield pg
    assert not errors, errors
    ctx.close()


@pytest.fixture
def rtl_page(request, browser, server):
    """The same album page in Arabic, with the layout direction right to left."""
    ctx, pg, errors = _open_layout_page(browser, server, request.param, lang="ar")
    yield pg
    assert not errors, errors
    ctx.close()


@pytest.fixture
def rtl_locale_page(request, browser, server):
    """Arabic picked from the browser's own language, with nothing saved in localStorage."""
    ctx, pg, errors = _open_layout_page(browser, server, request.param, locale="ar")
    yield pg
    assert not errors, errors
    ctx.close()


# Is the element reachable by a tap (its own bar, menu or row, not something on top)? Samples its middle, both ends and
# just above and below the middle. Returns what covers it instead, or "" when nothing does.
COVERED = """(el) => {
  // A hit on its own bar, menu or row counts (a round button's corners are the bar around it).
  const own = el.closest(".now-playing, .selection-bar, .ctx-menu, .tools-menu, .tabbar, .track-row, .editor") || el;
  const r = el.getBoundingClientRect();
  if (!r.width || !r.height) return "it has no size";
  // The middle, both ends (inside a pill's round ends) and a little above and below the middle.
  const mx = r.left + r.width / 2, my = r.top + r.height / 2, end = Math.min(r.height / 2, r.width / 2);
  const pts = [[mx, my], [r.left + end, my], [r.right - end, my], [mx, r.top + r.height * 0.2], [mx, r.bottom - r.height * 0.2]];
  for (const [x, y] of pts) {
    if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) return `it's outside the window at ${x},${y}`;
    const hit = document.elementFromPoint(x, y);
    if (hit && !own.contains(hit)) {
      const who = hit.closest("[class]") || hit;
      return `${who.tagName.toLowerCase()}.${String(who.className).split(" ").join(".")} covers it at ${Math.round(x)},${Math.round(y)}`;
    }
  }
  return "";
}"""


def covered(locator) -> str:
    return locator.evaluate(COVERED)


def rect(locator) -> dict:
    """Where it is once it has stopped moving: on a slow machine a sheet can still be sliding in after any
    fixed wait. (One that never stops, like a spinner, isn't waited for, and nothing longer than 5 s.)"""
    return locator.evaluate("""async (el) => {
      const moving = [];
      for (let e = el; e; e = e.parentElement)
        moving.push(...e.getAnimations().filter((a) => a.playState !== "paused" && a.effect?.getComputedTiming().endTime < Infinity));
      await Promise.race([Promise.allSettled(moving.map((a) => a.finished)), new Promise((ok) => setTimeout(ok, 5000))]);
      const r = el.getBoundingClientRect();
      return {top: r.top, bottom: r.bottom, left: r.left, right: r.right, h: innerHeight};
    }""")


def overlap(a: dict, b: dict) -> bool:
    return a["top"] < b["bottom"] and b["top"] < a["bottom"] and a["left"] < b["right"] and b["left"] < a["right"]


def center_x(locator) -> float:
    box = locator.bounding_box()
    assert box, "it has no box on screen"
    return box["x"] + box["width"] / 2


def assert_inside_window(locator, pg, margin: float = 0.5) -> None:
    r = rect(locator)
    w = pg.viewport_size["width"]
    assert r["left"] >= -margin and r["right"] <= w + margin, r


def assert_no_horizontal_overflow(pg, where: str = "") -> None:
    assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), where
    assert pg.locator("#browser").evaluate("(el) => el.scrollWidth <= el.clientWidth + 1"), where


def open_settings_section(pg, section=None):
    pg.evaluate("""async (section) => {
      const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/settings.js');
      await (await import(src)).openSettings(section);
    }""", section)
    pg.locator("#settings-dialog[open]").wait_for()


def player(pg):
    return pg.locator(".now-playing")


def check_player(pg):
    """The player is whole, on screen, and (on the desktop layout) flush with the bottom."""
    assert covered(player(pg).locator(".np-play")) == "", "the play button"
    r = rect(player(pg))
    assert r["top"] >= 0 and r["bottom"] <= r["h"] + 0.5, r
    if pg.layout in DESK:
        assert abs(r["bottom"] - r["h"]) < 1, f"a gap under the desktop player: {r}"


def select_a_song(pg):
    # A tap on its round box (phones hide the box until you start selecting: click it from the page).
    pg.locator(".track-row:not(.head)").nth(1).locator("input[type=checkbox]").evaluate("(el) => el.click()")
    pg.locator(".selection-bar:not([hidden])").wait_for()
    pg.wait_for_timeout(600)


def test_the_player_sits_in_the_window(page):
    check_player(page)
    if page.layout == "phone-app":
        tabbar = page.locator(".tabbar")
        assert covered(tabbar) == "" and not overlap(rect(tabbar), rect(player(page)))


def test_the_selection_bar_and_the_player_both_stay_usable(page):
    select_a_song(page)
    check_player(page)
    bar = page.locator(".selection-bar")
    if os.environ.get("LAYOUT_SHOTS"):  # a folder: see what it looked like
        page.screenshot(path=f"{os.environ['LAYOUT_SHOTS']}/selection-{page.layout}.png")
    assert not overlap(rect(bar), rect(player(page))), (rect(bar), rect(player(page)))
    for button in bar.locator("button:visible").all():
        assert covered(button) == "", button.inner_text()


def test_a_right_click_menu_opens_over_the_player(page):
    last = page.locator(".track-row:not(.head)").last
    last.scroll_into_view_if_needed()
    last.click(button="right")
    menu = page.locator(".ctx-menu:visible")
    menu.wait_for()
    for item in menu.locator("[role=menuitem]:visible, button:visible").all():
        assert covered(item) == "", item.inner_text()


def test_two_quick_taps_dont_zoom_the_page(page):
    """Only pinching does; and what you drag by a handle still keeps the page still."""
    assert page.evaluate("getComputedStyle(document.documentElement).touchAction") == "manipulation"
    assert page.evaluate("""() => { const g = document.body.appendChild(Object.assign(document.createElement("button"), { className: "reorder-grip" }));
      const is = getComputedStyle(g).touchAction; g.remove(); return is; }""") == "none"


def test_the_last_song_scrolls_clear_of_the_player(page):
    select_a_song(page)  # the most in the way it gets: player and selection bar
    last = page.locator(".track-row:not(.head)").last
    # Scroll every scrolling box to its very end, then the last song must be reachable.
    last.evaluate("""(el) => {
      for (let e = el; e; e = e.parentElement) e.scrollTop = e.scrollHeight;
      document.scrollingElement.scrollTop = document.scrollingElement.scrollHeight;
    }""")
    page.wait_for_timeout(300)
    assert covered(last.locator(".main-text")) == ""


def test_the_editor_and_the_player_share_the_screen(page):
    if page.layout.startswith("phone"):
        pytest.skip("on a phone the editor is a full sheet over everything")
    page.locator(".track-row:not(.head)").nth(2).locator(".main-text").click()
    editor = page.locator(".editor:not([hidden])")
    editor.wait_for()
    page.wait_for_timeout(500)
    save = editor.locator("button:visible", has_text="Save").last
    assert covered(save) == ""
    check_player(page)
    assert not overlap(rect(editor), rect(player(page))) or page.layout not in DESK, (rect(editor), rect(player(page)))


@pytest.mark.parametrize("order", ["press-first", "contextmenu-first", "closed-first"])
def test_a_long_press_menu_takes_the_next_tap(page, order):
    """A long press opens the song's menu, and the next tap runs what it lands on (AliRazaM, #18).

    Firefox on Android sends its own contextmenu around the same moment as our long-press timer,
    in either order, and sends no click when the finger lifts. Neither may leave the menu closing
    under the next tap, or that tap swallowed."""
    if not page.layout.startswith("phone") and page.layout != "tablet":
        pytest.skip("long presses are for touch screens")
    row = page.locator(".track-row:not(.head)").nth(3).locator(".main-text")
    box = row.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    press = """([x, y, type]) => {
      const el = document.elementFromPoint(x, y);
      const init = {bubbles: true, cancelable: true, composed: true, clientX: x, clientY: y, pointerId: 7, pointerType: "touch", isPrimary: true, button: type === "contextmenu" ? 2 : 0};
      el.dispatchEvent(type === "contextmenu" ? new MouseEvent(type, init) : new PointerEvent(type, init));
    }"""
    page.evaluate(press, [x, y, "pointerdown"])
    if order == "contextmenu-first":
        page.wait_for_timeout(450)
        page.evaluate(press, [x, y, "contextmenu"])
        page.wait_for_timeout(250)
    else:
        page.wait_for_timeout(600)
        page.evaluate(press, [x, y, "contextmenu"])
    page.evaluate(press, [x, y, "pointerup"])  # and no click: Firefox sends none after a long press
    page.wait_for_timeout(1000)
    menu = page.locator(".ctx-menu:visible")
    assert menu.count() == 1
    if order == "closed-first":
        # Put away without a choice: the next tap on a song must still count.
        page.keyboard.press("Escape")
        assert menu.count() == 0
        btn = page.locator(".track-row:not(.head) .play-btn").nth(5)
        btn.evaluate("(el) => el.addEventListener('click', () => { el.dataset.reached = '1'; })")
        btn.tap()
        assert btn.get_attribute("data-reached") == "1", "the tap after the menu was swallowed"
        return
    menu.locator("[role=menuitem]", has_text="Select").tap()
    page.locator(".selection-bar:not([hidden])").wait_for(timeout=3000)


def test_the_cover_expands_into_the_sidebar_and_back(page):
    """Expand on the bar's cover shows it big at the foot of the sidebar, clear of the player; Collapse puts it back."""
    if page.layout not in DESK:
        pytest.skip("the sidebar is the desktop layout's")
    page.locator(".np-art").hover()
    page.locator(".np-expand").click()
    big = page.locator(".side-art.open .side-art-cover")
    big.wait_for()
    page.wait_for_timeout(400)
    assert covered(big) == ""
    assert not overlap(rect(big), rect(player(page))), (rect(big), rect(player(page)))
    check_player(page)
    page.locator(".side-art").hover()
    page.locator(".side-art-collapse").click()
    page.wait_for_function("!document.querySelector('.side-art.open')")
    page.wait_for_timeout(300)
    assert covered(page.locator(".np-art")) == ""


def test_make_a_mix_fits_the_screen_with_its_buttons_in_reach(page):
    """Make a mix is a sheet over everything (the whole screen on a phone): it fits the window, its
    choices scroll, and Save and the mix's length stay in reach at the foot, over the player."""
    page.goto(page.url.split("#")[0] + "#%02")
    card = page.locator(".make-mix").first
    card.wait_for()
    card.scroll_into_view_if_needed()
    card.click()
    save = page.locator("#mm-foot .btn.primary")
    save.wait_for()
    page.locator("#mm-dialog .mm-chip").first.wait_for()
    page.wait_for_timeout(600)
    sheet = rect(page.locator("#mm-dialog"))
    assert sheet["top"] >= -0.5 and sheet["bottom"] <= sheet["h"] + 0.5, sheet
    assert covered(save) == "", "Save"
    assert covered(page.locator("#mm-dialog .sheet-head .icon-btn")) == "", "the close button"
    body = page.locator("#mm-body")
    assert body.evaluate("(el) => el.scrollHeight > el.clientHeight"), "the choices scroll inside the sheet"
    body.evaluate("(el) => { el.scrollTop = el.scrollHeight; }")
    page.wait_for_timeout(200)
    assert covered(save) == "", "Save, scrolled to the end"
    page.keyboard.press("Escape")


def test_page_tools_do_every_song_or_the_ticked_ones(page):
    """The tools in a page's menu work on the songs that are ticked, or else all of them, however many: a
    big job goes in parts with its albums whole, says how far it is, and is one answer in the end."""
    page.goto(page.url.split("#")[0] + "#yours/songs")
    page.locator("#folder-head h1", has_text="Songs").wait_for()
    head = page.locator(".folder-actions button:visible", has_text="More").or_(page.locator(".folder-actions .tool-more:visible")).first

    def lead():
        head.click()
        page.locator(".tools-menu .tools-item", has_text="Fill a tag").click()
        text = page.locator("#filltag-body .mb-lead").inner_text()
        page.locator("#filltag-dialog [data-close]").last.click()
        page.locator("#filltag-dialog[open]").wait_for(state="detached")
        return text

    count = page.evaluate("""async () => {
      const state = performance.getEntriesByType("resource").map((e) => e.name).find((n) => n.includes("/js/state.js"));
      window.stateOf = (await import(state)).state;
      return stateOf.folder.tracks.length;
    }""")
    assert f"{count} songs" in lead()
    page.evaluate("stateOf.folder.tracks.slice(0, 2).forEach((t) => stateOf.selected.add(t.path))")
    assert "2 selected songs" in lead()

    asked = []

    def answer(route):
        body = route.request.post_data_json
        asked.append(body["paths"])
        route.fulfill(json={"tracks": len(body["paths"]), "changing": len(body["paths"]), "empty": 0,
                            "preview": [{"path": p, "changes": [{"key": "title", "old": "a", "new": "b"}]} for p in body["paths"][:200]]})

    page.route("**/api/tracks/format", answer)
    page.evaluate("""() => { stateOf.selected.clear();
      for (let i = 0; i < 2500; i++) stateOf.selected.add(`Artist/Album ${Math.floor(i / 300)}/CD${1 + Math.floor((i % 300) / 150)}/${i}.flac`); }""")
    head.click()
    page.locator(".tools-menu .tools-item", has_text="Fill a tag").click()
    page.locator("#filltag-body .ft-tag").fill("title")
    page.locator("#filltag-body .ft-grid input").last.fill("$caps2({title})")
    page.locator("#filltag-apply", has_text="Fill 2500 songs").wait_for()
    assert sum(map(len, asked)) == 2500 and max(map(len, asked)) <= 1000
    albums = [{p.split("/")[1] for p in part} for part in asked]
    assert not any(a & b for i, a in enumerate(albums) for b in albums[i + 1:]), "an album was split over two parts"
    assert page.locator("#filltag-preview .rep-list li").count() == 200
    assert "2300 more" in page.locator("#filltag-preview").inner_text()


def test_the_strip_behind_the_clock_never_gets_in_the_way(page):
    """Installed on an iPhone, a strip in the page's colour sits under the clock (iOS blurs whatever
    scrolls there). Browsers here have no such inset, so give it an iPhone's height: the top bar's
    buttons under it must still take a tap, and it must stay below the player and the menus."""
    strip = page.locator(".status-strip")
    assert strip.evaluate("(el) => getComputedStyle(el).position") == "fixed"
    assert strip.evaluate("(el) => el.getBoundingClientRect().height") == 0  # no inset, no strip
    strip.evaluate("(el) => { el.style.height = '60px'; }")
    for button in page.locator(".topbar button:visible, .topbar a:visible").all():
        r = rect(button)
        if r["top"] < 60:
            assert covered(button) == "", button.get_attribute("aria-label") or button.inner_text()
    check_player(page)


WRAPPED = {
    "year": 2026, "preview": True, "open_until": "2027-01-31", "through": "2026-12-16", "complete": False, "since": "2026-01-01",
    "short": False, "sources": {"imported": 900, "here": 300}, "hidden": False,
    "totals": {"plays": 1200, "minutes": 4100, "songs": 300, "artists": 40, "albums": 30, "days": 200, "streak": 21,
               "new_songs": 120, "new_artists": 9, "favourites": 12},
    "top_artists": [{"name": f"Artist with a rather long name {i}", "folder": None, "plays": 100 - i, "minutes": 400} for i in range(5)],
    "top_new_artist": {"name": "Someone New", "folder": None, "plays": 30, "minutes": 90},
    "top_songs": [{"path": f"x/{i}.flac", "title": f"A song title that goes on and on {i}", "artist": "Artist", "album": "Album",
                   "plays": 50 - i, "cover": None, "track": {"path": f"x/{i}.flac"}} for i in range(5)],
    "top_albums": [{"id": f"a{i}", "name": f"Album {i}", "artist": "Artist", "plays": 40 - i, "cover": None, "folder": ""} for i in range(5)],
    "top_genres": [{"name": g, "plays": 500 - i * 80, "share": 0.5 - i * 0.08} for i, g in enumerate(["Hip-Hop", "Rap", "Soul", "Jazz", "Pop"])],
    "months": [10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120], "hours": list(range(24)),
    "top_day": {"date": "2026-07-02", "plays": 70}, "night_share": 0.1,
    "session": {"start": 1789080604.0, "minutes": 300, "songs": 80},
    "loyal": {"path": "x/9.flac", "title": "Loyal", "artist": "Artist", "album": "Album", "plays": 20, "cover": None, "months": 9,
              "track": {"path": "x/9.flac"}},
    "repeat": {"path": "x/0.flac", "title": "Again", "artist": "Artist", "album": "Album", "plays": 30, "cover": None,
               "week": "2026-07-27", "week_plays": 12, "track": {"path": "x/0.flac"}},
    "last_year": {"plays": 400, "minutes": 1300, "artists": 20, "songs": 100, "top_artist": "Old Favourite", "top_genre": "Rap",
                  "top_song": "Last Year's Song", "kept_artists": 15},
    "top_tracks": [{"path": "x/0.flac", "format": "flac"}],
}


def test_wrapped_fills_the_screen_and_every_card_keeps_its_buttons_in_reach(page):
    """Codetta Wrapped is a story over everything (the whole screen on a phone, a phone-shaped story on a
    desktop): Close, Back and Next stay in reach on every card, nothing spills out of the window, and the
    last card's buttons can be tapped."""
    page.route("**/api/wrapped?*", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(WRAPPED)))
    page.evaluate("""async () => {
      const app = [...document.querySelectorAll('script[type=module]')].find((s) => /app\\.js/.test(s.src));
      const m = await import(new URL('js/wrapped.js', app.src));
      await m.openWrapped();
    }""")
    page.locator("#wrapped-dialog .wr-slide.on").wait_for()
    page.wait_for_timeout(600)  # the sheet has finished coming up
    story = page.locator("#wrapped-dialog .wr-story")
    n = page.locator("#wrapped-dialog .wr-slide").count()
    assert n >= 15, n
    for i in range(n):
        page.wait_for_timeout(260)
        r = rect(story)
        assert r["top"] >= -0.5 and r["bottom"] <= r["h"] + 0.5, (i, r)
        assert covered(page.locator("#wrapped-dialog .wr-close")) == "", f"Close, card {i + 1}"
        if i < n - 1:
            nxt = page.locator("#wr-next")
            assert covered(nxt) == "", f"Next, card {i + 1}"
            card = page.locator("#wrapped-dialog .wr-slide.on")
            # The card's own words stay inside the story (a long name is cut, not spilling sideways).
            assert card.evaluate("(el) => el.scrollWidth <= el.clientWidth + 1"), f"card {i + 1} is wider than the story"
            nxt.click()
    for button in page.locator("#wrapped-dialog .wr-actions .btn").all():
        assert covered(button) == "", button.inner_text()
    assert covered(page.locator("#wr-prev")) == "", "Back, on the last card"
    page.keyboard.press("Escape")
    page.wait_for_timeout(400)
    assert not page.locator("#wrapped-dialog").evaluate("(d) => d.open")


def test_long_music_is_told_in_hours_and_minutes(page):
    """99 minutes is "1 hr 39 min", and a whole hour has no "0 min" after it."""
    said = page.evaluate("""async () => {
      const app = document.querySelector('script[type=module]');
      const { fmtMinutes, runtime } = await import(new URL('js/state.js', app.src));
      return [...[0, 45, 59.4, 59.6, 60, 99, 120, 754].map(fmtMinutes), runtime([{ duration: 3000 }, { duration: 2940 }])];
    }""")
    assert said == ["0 min", "45 min", "59 min", "1 hr", "1 hr", "1 hr 39 min", "2 hr", "12 hr 34 min", ", 1 hr 39 min"]


def test_the_sleep_timer_opens_in_reach_and_shows_the_time_left(page):
    """The moon button (the desktop bar, or the big player on a touch screen) opens its menu clear of
    everything, and once set it shows the time left without pushing the player's controls out of reach."""
    if page.layout in DESK:
        moon = page.locator(".np-sleep")
    else:
        page.locator(".np-info").click()
        page.locator("#player-dialog[open] .ps-sleep").wait_for()
        page.wait_for_timeout(500)
        moon = page.locator("#player-dialog .ps-sleep")
    assert covered(moon) == ""
    moon.click()
    menu = page.locator(".tools-menu:visible")
    menu.wait_for()
    for item in menu.locator("[role=menuitem]:visible").all():
        assert covered(item) == "", item.inner_text()
    menu.locator("[role=menuitem]", has_text="30 minutes").click()
    page.wait_for_timeout(400)
    assert moon.locator(".sleep-left").inner_text() == "30 min"
    assert "on" in moon.get_attribute("class").split()
    assert covered(moon) == ""
    if page.layout in DESK:
        check_player(page)
        for b in player(page).locator(".np-right > :visible").all():
            assert covered(b) == "", b.get_attribute("class")
    else:
        for b in page.locator("#player-dialog .ps-foot .ps-btn, #player-dialog .ps-controls .ps-btn").all():
            assert covered(b) == "", b.get_attribute("class")


@pytest.mark.parametrize("page", ["phone"], indirect=True)
def test_player_album_name_opens_its_home_page(page):
    """From <album> in the full player opens the album's Home page, not its Library folder."""
    page.locator(".np-info").click()
    page.locator("#player-dialog .ps-from").wait_for()
    page.locator("#player-dialog .ps-from").click()
    end = time.time() + 6
    while time.time() < end and not page.evaluate("location.hash").startswith("#yours/album/"):
        page.wait_for_timeout(50)
    assert page.evaluate("location.hash").startswith("#yours/album/")


@pytest.mark.parametrize("page", ["phone", "desktop"], indirect=True)
def test_four_choices_or_more_are_a_menu(page):
    """Settings: up to three choices sit side by side, on one line; four or more are a drop-down."""
    page.evaluate("""async () => { const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/settings.js'); (await import(src)).openSettings('general'); }""")
    menu = page.locator("#set-general select[aria-label='Album colours']")
    menu.wait_for()
    page.wait_for_timeout(400)
    for seg in page.locator("#settings-dialog .segmented:visible").all():
        tops = {round(b.bounding_box()["y"]) for b in seg.locator("button").all()}
        assert seg.locator("button").count() <= 3 and len(tops) == 1
    box, body = menu.bounding_box(), page.locator("#set-general").bounding_box()
    assert covered(menu) == "" and box["x"] >= body["x"] and box["x"] + box["width"] <= body["x"] + body["width"]
    assert box["height"] >= (44 if page.layout == "phone" else 30)
    menu.select_option("gradient")
    assert page.evaluate("() => localStorage.getItem('codetta-album-bg')") == "gradient"


def test_album_colours_stay_behind_everything_and_go_when_you_leave(page):
    """Album colours (off by default) put a fixed layer of the cover's colours behind Home's album page,
    and borrow the dark or light theme for it. Nothing on the page may end up under the layer, the
    drifting stops with Reduce Motion, and leaving the album gives the page its own theme back."""
    page.evaluate("localStorage.setItem('codetta-album-bg', 'fluid')")
    folder = ALBUM
    aid = page.evaluate("(f) => fetch(`/api/yours/album-of?path=${encodeURIComponent(f)}`).then((r) => r.json()).then((d) => d.id)", folder)
    assert aid, "the album is in Home"
    page.evaluate("(id) => { location.hash = `#yours/album/${id}`; }", aid)
    page.locator(".yours-album-actions .btn.primary").wait_for()
    # This album has no cover: hand the page a purple one, the way an album with a cover would.
    page.evaluate("""async () => {
      const c = document.createElement("canvas"); c.width = c.height = 64;
      const x = c.getContext("2d"); x.fillStyle = "#2a1650"; x.fillRect(0, 0, 64, 64); x.fillStyle = "#b84f8a"; x.fillRect(0, 32, 32, 32);
      const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, "js/albumbg.js");
      const m = await import(src);
      await m.albumBackdrop(c.toDataURL());
    }""")
    page.wait_for_function("document.documentElement.classList.contains('album-bg')")
    layer = page.locator("#album-bg")
    assert layer.evaluate("(el) => [getComputedStyle(el).position, getComputedStyle(el).pointerEvents]") == ["fixed", "none"]
    assert page.evaluate("document.documentElement.dataset.theme") == "dark"  # white text on a dark cover
    assert covered(page.locator(".yours-album-actions .btn.primary")) == "", "Play on the album page"
    for button in page.locator(".topbar button:visible").all():
        assert covered(button) == "", button.get_attribute("aria-label") or button.inner_text()
    check_player(page)
    page.evaluate(f"location.hash = '#/{folder.replace(' ', '%20')}'")
    page.locator(".track-row:not(.head)").first.wait_for()
    page.wait_for_timeout(300)
    assert page.evaluate("[document.documentElement.classList.contains('album-bg'), document.documentElement.dataset.theme || '']") == [False, ""]
    page.evaluate("localStorage.removeItem('codetta-album-bg')")


def test_a_song_picked_up_from_another_device_waits_in_one_small_pill(page):
    """Music picked up from another device (Narjo, say) waits paused: one slim pill, "Resume playing
    from Narjo", stands where the player sits (no toast as well), never on the tab bar or the songs'
    buttons. A tap plays, and the player is back in its place."""
    page.evaluate("""async () => {
      const a = document.querySelector('audio'); if (a) a.pause();
      const songs = [...document.querySelectorAll('.track-row:not(.head)')].map((r) => r.dataset.path).filter(Boolean);
      const orig = window.fetch;
      window.fetch = (url, opts) => String(url).endsWith('/api/queue') && (!opts || !opts.method || opts.method === 'GET')
        ? orig(String(url)).then(async (r) => { const d = await r.json(); return new Response(JSON.stringify({ ...d, device: 'Narjo', changed: Date.now() / 1000 }), { headers: { 'Content-Type': 'application/json' } }); })
        : orig(url, opts);
    }""")
    # Pause what's playing, so there is a queue saved to pick up. Straight to the player, not its button:
    # where the browser has no sound device (WebKit on CI) a song can sit "starting" forever, not paused
    # yet not showing Pause, and a tap on Play would only start it again.
    page.evaluate("""async () => {
      const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/player.js');
      (await import(src)).pausePlayback();
    }""")
    page.wait_for_timeout(1500)
    page.evaluate("""async () => {
      const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/player.js');
      localStorage.removeItem('codetta-queue-saved'); localStorage.removeItem('codetta-queue-closed');
      const m = await import(src); await m.resumeQueue();
    }""")
    pill = page.locator("#resume-pill")
    pill.wait_for(state="visible")
    page.wait_for_timeout(400)
    assert "Narjo" in pill.inner_text() and pill.get_attribute("aria-label") == "Resume playing from Narjo"
    assert player(page).is_hidden() and page.locator(".toast", has_text="Picked up").count() == 0
    assert covered(pill) == ""
    if page.layout.startswith("phone"):
        tabbar = page.locator(".tabbar")
        if tabbar.is_visible():
            assert not overlap(rect(pill), rect(tabbar))
        assert rect(pill)["right"] - rect(pill)["left"] < 360  # it hugs its words
    # The holiday snow settles on it too, without getting in the way.
    page.evaluate("""async () => { window.fest = await import(document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/festive.js'));
      fest.setFestive(true); fest.setSnow(true); }""")
    page.locator("#resume-pill > .festive-bank path").wait_for(state="attached")
    assert covered(pill) == "" and rect(page.locator("#resume-pill > .festive-bank path"))["top"] < rect(pill)["top"]
    page.evaluate("fest.setSnow(false); fest.setFestive(false)")
    pill.click()
    player(page).wait_for(state="visible")
    page.wait_for_timeout(400)
    assert pill.is_hidden()
    check_player(page)


def test_the_a_to_z_scrubber_stays_clear_of_the_player_and_jumps(page):
    page.evaluate("location.hash = '#/'")
    bar = page.locator(".az-scrubber")
    bar.wait_for(state="visible")
    page.wait_for_timeout(400)
    for letter in ("#", "A", "M", "Z"):
        assert covered(bar.locator(f"button[data-letter='{letter}']")) == "", letter
    assert not overlap(rect(bar), rect(player(page))), (rect(bar), rect(player(page)))
    if page.layout == "phone-app":
        assert not overlap(rect(bar), rect(page.locator(".tabbar")))
    # The list doesn't run under it.
    row = page.locator("#folders .folder").first
    assert rect(row)["right"] <= rect(bar)["left"] + 0.5, (rect(row), rect(bar))
    bar.locator("button[data-letter='Q']").click()
    page.wait_for_timeout(300)
    seen = page.locator("#browser").evaluate("""(el) => { const b = el.getBoundingClientRect();
      const q = [...document.querySelectorAll('#folders .folder')].find((e) => e.querySelector('.folder-name').textContent.startsWith('Q'));
      const r = q.getBoundingClientRect(); return r.top >= b.top - 1 && r.bottom <= b.bottom + 1; }""")
    assert seen, "the first Q artist isn't on screen after tapping Q"


def test_back_from_an_album_goes_up_and_never_loops(page):
    """An album opened straight away (a link, Home's "Show in Library"): its back link goes up to the
    artist, and the artist's goes up to the Library, not back down to the album and round again."""
    if not page.layout.startswith("phone"):
        pytest.skip("a phone shows the back link alone; a computer shows the whole trail")
    page.evaluate("location.hash = '#/Northern%20Lights/Quiet%20Harbour%20(2019)'")
    back = page.locator("#crumbs .crumb-back")
    page.wait_for_function("decodeURIComponent(location.hash).endsWith('Quiet Harbour (2019)')")
    back.wait_for(state="visible")
    seen = []
    for _ in range(3):
        if not back.count() or not back.is_visible():
            break
        seen.append(back.inner_text())
        back.click()
        page.wait_for_timeout(500)
    assert seen == ["Northern Lights", "Library"], seen
    assert page.evaluate("location.hash") in ("#/", "")


def test_a_tap_outside_a_dialog_is_neither_of_its_buttons(page):
    """Import music asks "Quick import" or "Import and match": a tap outside the sheet (or Escape) closes
    it and does neither, instead of counting as the second button (which opened the file picker)."""
    page.evaluate("""() => {
      const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/dom.js');
      window.__asked = import(src).then((m) => m.ask({ title: "Import music", confirmLabel: "Quick import", cancelLabel: "Import and match" }));
    }""")
    page.locator("#confirm-dialog[open]").wait_for()
    page.mouse.click(5, 5)  # the backdrop, outside the sheet
    assert page.evaluate("window.__asked") is None
    page.evaluate("""() => {
      const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/dom.js');
      window.__asked = import(src).then((m) => m.ask({ title: "Import music", confirmLabel: "Quick import", cancelLabel: "Import and match" }));
    }""")
    page.locator("#confirm-dialog[open]").wait_for()
    page.locator("#confirm-cancel").click()
    assert page.evaluate("window.__asked") is False  # the button itself still answers


@pytest.mark.parametrize("page", ["phone", "phone-app", "desktop"], indirect=True)
def test_albums_and_songs_can_be_sorted(page):
    """A chip beside the title says how the page is sorted; its menu picks another way and turns it round,
    the page remembers, and it plays in the order shown. Songs and Albums each keep their own."""
    titles = lambda: page.evaluate("[...document.querySelectorAll('#tracks .track-row:not(.head), #folders .yours-song')].slice(0, 60).map((r) => r.dataset.path).filter((p) => p.includes('Quiet Harbour'))")  # noqa: E731
    chip = page.locator(".sort-chip")

    def pick(label):
        chip.click()
        page.locator(".sort-menu .tools-item", has_text=label).click()
        page.wait_for_timeout(700)
    page.evaluate("location.hash = '#yours/songs'")
    chip.wait_for()
    page.wait_for_timeout(500)
    assert chip.inner_text().split() == ["Artist", "↓"] and page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    pick("Title")
    assert [p.rsplit(" ", 1)[1] for p in titles()[:3]] == ["1.flac", "10.flac", "11.flac"]
    pick("Z to A")
    assert chip.inner_text().split() == ["Title", "↑"] and titles()[0].endswith("Song 9.flac")
    page.reload()
    chip.wait_for()
    page.wait_for_timeout(700)
    assert chip.inner_text().split() == ["Title", "↑"] and titles()[0].endswith("Song 9.flac")
    page.evaluate("location.hash = '#yours/albums'")
    page.locator('[data-name="Quiet Harbour"]').first.wait_for()
    page.wait_for_timeout(400)
    assert chip.inner_text().split() == ["Artist", "↓"]  # Albums has its own
    if os.environ.get("LAYOUT_SHOTS"):
        chip.click()
        page.wait_for_timeout(300)
        page.screenshot(path=os.path.join(os.environ["LAYOUT_SHOTS"], f"sort-{page.layout}.png"))
        page.keyboard.press("Escape")


@pytest.mark.parametrize("page", ["phone"], indirect=True)
def test_settings_ask_again_when_an_answer_never_comes(page):
    """A request caught by the server restarting may never be answered, nor fail: settings ask once more."""
    asked = []

    def first_never(route):
        asked.append(1)
        if len(asked) > 1:
            route.continue_()
    page.route("**/api/mixes/settings", first_never)
    page.evaluate("""async () => { const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/settings.js'); (await import(src)).openSettings('listening'); }""")
    page.wait_for_timeout(1500)
    assert page.locator("#set-mixes .loading").count() == 1 and len(asked) == 1
    page.locator("#set-mixes .set-row").first.wait_for(timeout=9000)
    assert len(asked) == 2 and page.locator("#set-mixes .loading").count() == 0


@pytest.mark.parametrize("page", ["phone", "desktop"], indirect=True)
def test_a_playlists_cover_can_be_changed(page):
    """Issue #72: tap the cover, choose a photo or a song's cover; it shows on Home too, and comes off again."""
    pid = page.evaluate("""async () => {
      const songs = (await (await fetch('/api/yours?view=songs')).json()).tracks.map((t) => t.path);
      const r = await fetch('/api/playlists', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Rock', paths: songs }) });
      return (await r.json()).id; }""")
    own = f"img[src^='/api/playlists/{pid}/cover']"
    try:
        page.evaluate(f"location.hash = '#yours/playlist/{pid}'")
        cover = page.locator("#folder-head .pl-cover")
        cover.wait_for()
        box = rect(cover)
        assert box["left"] >= 0 and box["right"] <= page.evaluate("innerWidth") and box["bottom"] - box["top"] >= 100
        for b in page.locator("#folder-head .yours-tools .btn").all():
            assert rect(b)["left"] >= 0 and rect(b)["right"] <= page.evaluate("innerWidth")
        cover.click()
        menu = rect(page.locator(".tools-menu"))
        assert menu["left"] >= 0 and menu["right"] <= page.evaluate("innerWidth") and menu["bottom"] <= menu["h"]
        assert not page.locator(".tools-menu").get_by_text("Remove this cover").count()
        with page.expect_file_chooser() as chosen:
            page.locator(".tools-menu").get_by_text("Choose a photo").click()
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (640, 420), (190, 60, 90)).save(buf, "PNG")
        chosen.value.set_files({"name": "mine.png", "mimeType": "image/png", "buffer": buf.getvalue()})
        page.locator(f"#folder-head .pl-cover {own}").wait_for()
        page.wait_for_timeout(300)
        if os.environ.get("LAYOUT_SHOTS"):
            page.screenshot(path=f"{os.environ['LAYOUT_SHOTS']}/plcover-{page.layout}.png")
        page.evaluate("location.hash = '#yours'")
        page.locator(f".yours-playlists {own}").wait_for()
        page.evaluate(f"location.hash = '#yours/playlist/{pid}'")
        page.locator("#folder-head .pl-cover").click()
        if os.environ.get("LAYOUT_SHOTS"):
            page.wait_for_timeout(300)
            page.screenshot(path=f"{os.environ['LAYOUT_SHOTS']}/plmenu-{page.layout}.png")
        page.locator(".tools-menu").get_by_text("Remove this cover").click()
        page.locator(f"#folder-head .pl-cover {own}").wait_for(state="detached")
        # One of its songs' covers (the test library's songs have none: say one does, and see what's asked for).
        def with_art(route):
            res = route.fetch()
            d = res.json()
            d["tracks"][1]["art"] = {"hash": "abc", "mime": "image/jpeg"}
            route.fulfill(response=res, json=d)

        page.route("**/api/yours?view=playlist*", with_art)
        page.route(f"**/api/playlists/{pid}/cover?path=*", lambda route: route.fulfill(json={}))
        page.reload()
        page.locator("#folder-head .pl-cover").click()
        page.locator(".tools-menu").get_by_text("Use a song").click()
        page.locator(".pl-pick-one").first.click()
        with page.expect_request(lambda r: r.method == "PUT" and "/cover?path=" in r.url):
            page.locator("dialog[open] button", has_text="Use this cover").click()
        page.locator(".toast", has_text="Cover changed").wait_for()
    finally:
        page.unroute_all(behavior="wait")
        page.evaluate("(id) => fetch(`/api/playlists/${id}`, { method: 'DELETE' })", pid)


@pytest.mark.parametrize("page", ["phone", "desktop"], indirect=True)
def test_a_playlists_page_can_be_played(page):
    """Play and Shuffle come first on a playlist's page, and its buttons never run off a phone's screen."""
    paths = [f"{ALBUM}/{n:02d} Song {n}.flac" for n in (4, 5, 6)]
    pid = page.evaluate("""async (paths) => { const r = await fetch('/api/playlists', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Road trip', paths }) }); return (await r.json()).id; }""", paths)
    try:
        page.evaluate(f"location.hash = '#yours/playlist/{pid}'")
        play = page.locator(".yours-pl-page .yours-tools button", has_text="Play")
        play.wait_for()
        page.wait_for_timeout(500)
        assert covered(play) == "" and page.locator(".yours-pl-page .yours-tools button", has_text="Shuffle").is_enabled()
        assert page.evaluate("[...document.querySelectorAll('.yours-tools .btn')].every((b) => b.getBoundingClientRect().right <= innerWidth)")
        play.click()
        page.wait_for_timeout(300)
        queued = page.evaluate("""() => { const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/player.js');
          return import(src).then((m) => Array.from({ length: 50 }, (_, i) => m.queueSong(i)).filter(Boolean).map((t) => t.path)); }""")
        assert paths[2] in queued and set(queued) <= set(paths)  # this playlist, and only it (the first is playing, not waiting)
    finally:
        page.evaluate("(id) => fetch(`/api/playlists/${id}`, { method: 'DELETE' })", pid)


@pytest.mark.parametrize("page", ["phone", "tablet", "desktop"], indirect=True)
def test_the_activity_page(page):
    """Activity: from the sidebar or the account menu; a change unfolds, is undone there, and searches keep the box."""
    path = page.evaluate("document.querySelectorAll('.track-row[data-path]')[4].dataset.path")
    page.evaluate("""(p) => fetch('/api/tracks', { method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paths: [p], changes: { mood: ['Sleepy ' + Date.now()] } }) }).then((r) => r.ok)""", path)
    if page.layout == "desktop":
        page.locator(".side-link", has_text="Activity").click()
        page.locator('.side-link[aria-current="page"]', has_text="Activity").wait_for()
    else:
        page.evaluate("location.hash = '#/'")  # (signed in, it's in the account menu too)
        page.locator("#folder-head h1", has_text="Library").wait_for()
        page.locator(".folder-actions .tool-more:visible, .folder-actions .tool-desktop[aria-label='More']:visible").first.click()
        page.locator(".tools-menu button", has_text="Activity").click()
    page.locator(".al-entry").first.wait_for()
    page.wait_for_timeout(500)
    assert page.url.endswith("#activity")
    first = page.locator(".al-entry").first
    assert first.locator(".al-where").inner_text() == "Northern Lights / Quiet Harbour (2019)"
    first.locator(".al-main").click()
    assert "Sleepy" in first.locator(".al-details").inner_text()
    assert page.evaluate("document.getElementById('browser').scrollWidth <= document.getElementById('browser').clientWidth + 1")
    undo = first.locator(".al-undo").bounding_box()
    assert undo["x"] + undo["width"] <= page.viewport_size["width"] and undo["height"] >= (44 if page.layout == "phone" else 28)
    first.locator(".al-undo").click()
    page.locator(".al-entry:first-child .al-undo[aria-label^='Redo']").first.wait_for()
    box = page.locator(".al-search")
    box.click()
    box.type("sleepy", delay=60)
    page.wait_for_timeout(700)
    assert page.evaluate("document.activeElement.className") == "al-search" and page.locator(".al-entry").count() >= 1
    box.fill("zzz nothing")
    page.locator(".al .empty").wait_for()


@pytest.mark.parametrize("page", ["phone", "desktop"], indirect=True)
def test_favourites_in_sync_in_settings(page):
    """The card: linking, what a sync did, what's only on one side, and the question when many went at once."""
    linked = {"on": True, "username": "gav", "server": True, "url": "http://navidrome:4533", "running": False, "last": time.time(), "error": "",
              "together": 212, "result": {"here": 3, "there": 12, "gone_here": 0, "gone_there": 1}, "held": None, "unmatched": 2, "examples": ["Rain · Band", "Snow · Band"]}
    answers = {"GET": {"on": False, "username": "", "server": False, "url": "", "running": False, "last": 0, "error": "", "together": 0, "result": {}, "held": None, "unmatched": 0, "examples": []}}
    sent = []

    def answer(route):
        req = route.request
        if req.method != "GET":
            sent.append((req.method, req.url.rsplit("/api/", 1)[1], req.post_data_json))
            answers["GET"] = linked | ({"held": {"side": "here", "count": 140}} if req.method == "PUT" else {})
        route.fulfill(json=answers["GET"])
    page.route("**/api/navidrome/sync**", answer)
    page.locator("#account-btn").click()
    page.locator("#settings-dialog[open], dialog[open]").first.wait_for()
    tab = page.locator('[data-goto="listening"], [data-section-link="listening"], button:has-text("Listening")')
    tab.locator("visible=true").first.click()
    card = page.locator("#set-favsync")
    card.locator("form").wait_for()
    card.scroll_into_view_if_needed()
    fields = card.locator("input")
    assert fields.count() == 3
    if page.layout == "phone":
        assert fields.first.evaluate("(e) => parseFloat(getComputedStyle(e).fontSize)") >= 16
    for i, text in enumerate(("http://navidrome:4533", "gav", "pw")):
        fields.nth(i).fill(text)
    card.locator("button", has_text="Start syncing").click()
    card.locator(".fs-held").wait_for()
    assert sent[0] == ("PUT", "navidrome/sync", {"url": "http://navidrome:4533", "username": "gav", "password": "pw"})
    assert "140 of your favourites are gone from Navidrome" in card.inner_text()
    edge = card.evaluate("(c) => { const r = c.getBoundingClientRect().right; return [...c.querySelectorAll('p, button')].filter((e) => e.getBoundingClientRect().right > r).map((e) => e.textContent); }")
    assert edge == []
    if os.environ.get("LAYOUT_SHOTS"):
        card.screenshot(path=os.path.join(os.environ["LAYOUT_SHOTS"], f"favsync-{page.layout}.png"))
    card.locator("button", has_text="No, put them back").click()
    page.wait_for_timeout(500)
    text = card.inner_text()
    assert sent[1] == ("POST", "navidrome/sync/answer", {"remove": False}) and card.locator(".fs-held").count() == 0
    assert "212 favourites in both" in text and "3 added here, 12 added in Navidrome, 1 removed in Navidrome" in text
    card.locator("summary").click()
    assert "Snow · Band" in card.inner_text() and card.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")


def test_a_search_for_a_match_can_be_stopped(page):
    """Match opens with a search. Listen and Stop both work while it's under way, on screen and not covered."""
    asked = []
    page.route("**/api/musicbrainz/search", lambda r: asked.append(("search", r)))  # never answered
    page.route("**/api/musicbrainz/identify", lambda r: asked.append(("identify", r)))
    page.route("**/api/musicbrainz/stop", lambda r: (asked.append(("stop", r)), r.fulfill(status=204)))
    page.evaluate("""async (folder) => {
        const at = (file) => new URL(file, document.querySelector('script[type=module]').src).href;
        const { state } = await import(at('js/state.js'));
        for (const c of state.connections.connections) if (['musicbrainz', 'acoustid'].includes(c.id)) c.enabled = true;
        const { openMusicBrainzFor } = await import(at('js/musicbrainz.js'));
        openMusicBrainzFor({ body: { folder }, label: 'this folder' });
    }""", ALBUM)
    stop, listen = page.locator(".mb-waiting .btn"), page.locator(".mb-sound .btn")
    stop.wait_for()
    listen.click()  # straight past the search
    page.get_by_text("Listening to your songs").wait_for()
    assert listen.is_disabled()
    if os.environ.get("LAYOUT_SHOTS"):
        page.screenshot(path=f"{os.environ['LAYOUT_SHOTS']}/stop-{page.context.browser.browser_type.name}-{page.layout}.png")
    stop.click()
    page.get_by_text("Stopped. Search again").wait_for()
    assert listen.is_enabled() and not stop.count()
    page.wait_for_timeout(100)
    assert sorted(a for a, _ in asked) == ["identify", "search", "stop", "stop"]
    tickets = {r.request.post_data_json["ticket"] for a, r in asked if a != "stop"}
    assert tickets == {t for a, r in asked if a == "stop" for t in r.request.post_data_json["tickets"]} and len(tickets) == 2


@pytest.mark.parametrize("quick", [True, False], ids=["quick", "match"])
def test_a_whole_folder_can_be_imported(page, tmp_path, quick):
    """Phones too (iOS 18.4 and later): the folder and the folders inside it arrive as they are."""
    for name in ("New Album/CD1/01 One.flac", "New Album/CD2/01 Two.flac"):
        (tmp_path / name).parent.mkdir(parents=True)
        shutil.copy2(FIXTURES_DIR / "sample.flac", tmp_path / name)
    sent = []
    page.route("**/api/import?*", lambda r: (sent.append(parse_qs(urlsplit(r.request.url).query)), r.fulfill(json={"path": "x", "audio": True})))
    page.route("**/api/import/done", lambda r: r.fulfill(json={"files": 2, "audio": 2, "where": "here", "folder": ALBUM}))
    page.evaluate("""async (quick) => {
        const { pickImport } = await import(new URL('js/files.js', document.querySelector('script[type=module]').src).href);
        pickImport({ quick });
    }""", quick)
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Choose a folder").click()
    with page.expect_response("**/api/import/done"):
        chooser.value.set_files(tmp_path / "New Album")
    assert sorted(q["path"][0] for q in sent) == ["New Album/CD1/01 One.flac", "New Album/CD2/01 Two.flac"]
    assert [q.get("to") for q in sent] == ([[ALBUM]] * 2 if quick else [None] * 2)


def test_searching_settings_on_a_phone_keeps_the_box_in_sight(page):
    """The results come under the search box, best first; Back from one finds them again."""
    if page.layout not in {"phone", "phone-app"}:
        pytest.skip("a computer has the box beside the results")
    page.evaluate("document.querySelector('#open-settings').click()")
    box = page.locator("#set-search")
    box.wait_for()
    page.wait_for_timeout(500)
    box.tap()
    box.fill("album")
    first = page.locator(".set-result").first
    first.wait_for()
    page.wait_for_timeout(500)
    assert covered(page.locator(".set-search")) == "" and rect(first)["top"] >= rect(box)["bottom"]
    assert first.locator(".switch-title").inner_text().lower().startswith("album")
    box.fill("albmu")  # a slip of the finger
    page.wait_for_timeout(300)
    assert first.locator(".switch-title").inner_text().lower().startswith("album")
    first.tap()
    page.wait_for_timeout(700)
    assert covered(page.locator("#set-title")) == ""
    page.locator("#set-back").tap()
    page.wait_for_timeout(700)
    assert box.input_value() == "albmu" and covered(first) == ""
    page.locator("#set-clear").tap()
    page.wait_for_timeout(300)
    assert page.locator(".set-result").count() == 0 and covered(page.locator(".set-nav-item").first) == ""


@pytest.mark.parametrize("page", ["phone", "desktop"], indirect=True)
def test_the_dashboard_setup_scrolls_inside_its_card(page):
    """Settings → Music apps → Dashboard shows a setup with long lines: they scroll in their own box, and
    the card stays as wide as the others."""
    page.evaluate("""async () => { await fetch('/api/dashboard', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on: true }) });
      const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/settings.js'); (await import(src)).openSettings('apps'); }""")
    card = page.locator("#set-dashboard")
    card.locator(".dash-yaml").wait_for()
    page.wait_for_timeout(500)
    wide = card.evaluate("(c) => ({ card: c.getBoundingClientRect().right, inner: c.scrollWidth - c.clientWidth, window: innerWidth })")
    assert wide["card"] <= wide["window"] and wide["inner"] <= 0, wide
    assert "••••••" in card.locator(".dash-yaml").inner_text()  # the key itself isn't on screen


INBOX = [("Arriving", "downloading"), ("Unsure", "review"), ("Ready one", "ready"), ("Ready two", "ready"), ("Broken", "error"), ("Done", "filed")]


def _inbox(statuses):
    groups = [{"key": f"@inbox/{name}", "title": name, "artist": "Someone", "status": status, "files": 9, "paths": [], "note": "",
               "score": 90, "release": {"id": f"itunes:{i}", "source": "itunes", "title": name}, "dest": "A/B"} for i, (name, status) in enumerate(statuses)]
    return {"external": {"available": True, "path": "/inbox"}, "downloading": 0, "running": False, "folder_exists": True, "online": True, "counts": {},
            "settings": {"folder": "@inbox", "auto": False, "organize": True, "watch": False, "genres": False}, "groups": groups}


def test_the_inbox_shows_one_group_at_a_time(page):
    """#61: a tab for each group that has something in it, with how many, and the button that goes with it."""
    now = {"d": _inbox(INBOX)}
    page.route("**/api/inbox", lambda route: route.fulfill(json=now["d"]))
    page.route("**/api/inbox/retry-problems", lambda route: route.fulfill(json=now["d"]))
    page.evaluate("""async () => {
      const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/inbox.js');
      await (await import(src)).openInbox();
    }""")
    tabs = page.locator(".inbox-tabs button")
    assert tabs.all_inner_texts() == ["All 6", "On the way 1", "Ready to file 2", "Check match 1", "Problem 1", "Filed 1"]
    assert page.locator(".inbox-item").count() == 6
    foot = page.locator("#inbox-foot .btn.primary")
    assert page.locator(".inbox-section h3").count() == 3  # together: On the way, Needs you, Filed
    tabs.nth(2).click()
    assert page.locator(".inbox-section h3").count() == 0
    assert page.locator(".inbox-item").count() == 2 and foot.inner_text() == "File 2 confident matches"
    tabs.nth(4).click()
    assert page.locator(".inbox-title").all_inner_texts() == ["Broken"] and foot.inner_text() == "Try again on 1 problem"
    page.wait_for_timeout(400)
    assert covered(tabs.nth(4)) == ""  # swiped into sight on a phone
    now["d"] = _inbox([g for g in INBOX if g[1] != "error"])
    foot.click()
    page.locator(".inbox-tab-empty").wait_for()  # it stays on the tab, and says it's empty
    assert page.locator(".inbox-tabs [aria-pressed=true]").inner_text() == "Problem 0"
    assert page.evaluate("document.querySelector('#inbox-body').scrollWidth <= document.querySelector('#inbox-body').clientWidth")


def test_an_inbox_row_says_one_thing_and_the_rest_is_a_tap_away(page):
    """A worse copy of an album you have filled a phone's screen with four labels. Now: one line, and your choices."""
    d = _inbox([("Slime Season 2", "review")])
    note = "You already have this one. Replace it, or keep both."
    d["groups"][0].update(artist="Young Thug", score=100, files=22, note=note, paths=[f"{ALBUM}/{i:02} Song {i}.flac" for i in range(1, 23)],
        release={"id": "itunes:9", "source": "itunes", "title": "Slime Season 2", "date": "2024", "country": "XW", "formats": "Digital Media", "track_count": 22,
                 "labels": ["YSL Records"], "type": "Album"},
        owned={"folder": "A/B", "tracks": 21, "same": 21, "only_old": 0, "quality": {"old": "Hi-Res FLAC", "new": "FLAC", "verdict": "worse"}})
    page.route("**/api/inbox", lambda route: route.fulfill(json=d))
    sent = []
    page.route("**/api/inbox/accept", lambda route: (sent.append(route.request.post_data_json), route.fulfill(json={
        "status": "filed", "moved_to": "A/B", "note": "", "inbox": d})))
    page.evaluate("""async () => (await import(new URL('js/inbox.js', document.querySelector('script[type=module]').src).href)).openInbox()""")
    row = page.locator(".inbox-item")
    row.wait_for()
    page.wait_for_timeout(500)
    if os.environ.get("SHOTS"):
        page.evaluate("document.documentElement.dataset.theme = 'dark'")
    shot = lambda n: os.environ.get("SHOTS") and page.screenshot(path=f"{os.environ['SHOTS']}/ibx-{page.layout}-{n}.png")  # noqa: E731
    shot("row")
    assert row.locator(".ibx-says").inner_text() == "Your copy is better" and row.bounding_box()["height"] < 100
    row.locator(".inbox-actions .btn").click()
    more = row.locator(".ibx-more")
    more.wait_for()
    page.wait_for_timeout(300)
    shot("open")
    text = more.inner_text()
    for part in ("100%", "YSL Records", "21 songs", "Hi-Res FLAC", "22 songs", "Show all 22"):
        assert part in text, part
    assert note not in text and more.locator("li").count() == 5
    assert page.evaluate("document.querySelector('#inbox-body').scrollWidth <= document.querySelector('#inbox-body').clientWidth")
    more.get_by_role("button", name="Show all 22").click()
    assert more.locator("li").count() == 22
    assert [b.strip() for b in more.locator(".ibx-choice .btn").all_inner_texts()] == ["Keep mine", "Keep both", "Replace…"]
    more.get_by_role("button", name="Keep mine").click()
    page.get_by_text("Recently deleted for 30 days").wait_for()  # it asks first
    page.locator("#confirm-dialog").get_by_role("button", name="Cancel").click()
    page.wait_for_timeout(400)
    more.get_by_role("button", name="Keep both").click()
    page.wait_for_function("() => document.querySelector('.toast')")
    assert sent == [{"key": "@inbox/Slime Season 2"}]
    assert row.locator(".ibx-more").is_visible()  # still open after the redraw
    row.locator(".inbox-toggle").click()
    assert not row.locator(".ibx-more").is_visible()


def test_a_copy_you_have_asks_which_one_stays(page):
    """#62: better, and Replace is the button; worse, and it's behind the dots with a warning."""
    d = _inbox([("Better", "review"), ("Worse", "review")])
    note = "You already have this one. Replace it, or keep both."
    for g, verdict, old, new in zip(d["groups"], ("better", "worse"), ("MP3 320", "FLAC"), ("FLAC", "MP3 192"), strict=True):
        g.update(note=note, owned={"folder": "A/B", "tracks": 9, "same": 8, "only_old": 1, "quality": {"old": old, "new": new, "verdict": verdict}})
    sent = []
    page.route("**/api/inbox", lambda route: route.fulfill(json=d))
    page.route("**/api/inbox/accept", lambda route: (sent.append(route.request.post_data_json), route.fulfill(json={
        "status": "filed", "moved_to": "A/B", "note": "", "replaced": True, "inbox": d})))
    page.evaluate("""async () => (await import(new URL('js/inbox.js', document.querySelector('script[type=module]').src).href)).openInbox()""")
    better, worse = page.locator(".inbox-item").all()
    assert "MP3 320 → FLAC" in better.inner_text() and note not in better.inner_text() and "check match" not in better.inner_text().lower()
    assert better.locator(".inbox-actions .btn").inner_text() == "Replace…" and worse.locator(".inbox-actions .btn").inner_text() == "Choose"
    assert page.evaluate("document.querySelector('#inbox-body').scrollWidth <= document.querySelector('#inbox-body').clientWidth")
    better.locator(".btn").click()
    box = page.locator(".copy-ask")
    box.wait_for()
    assert "1 song you have isn't in the new copy" in box.inner_text()
    page.get_by_role("button", name="Replace", exact=True).click()
    box.wait_for(state="hidden")
    assert sent == [{"key": "@inbox/Better", "replace": True}]
    worse.locator(".inbox-more").click()
    menu = page.get_by_role("menuitem")
    assert [x.split("\n")[0] for x in menu.all_inner_texts()][:2] == ["Keep both", "Replace…"]
    menu.nth(1).click()
    page.get_by_text("Replace it with a lower quality?").wait_for()


def test_a_long_list_is_drawn_in_boxes(page):
    """Thousands of rows side by side made a phone stutter. After the first screenful they come in boxes,
    each song once and in order, and choosing them all still counts every one."""
    page.evaluate("""async () => {
      const js = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/');
      const { state } = await import(js + 'state.js'), { renderTracks } = await import(js + 'tools.js');
      const one = state.folder.tracks[0];
      state.folder.tracks = Array.from({ length: 500 }, (_, i) => ({ ...one, path: `x/${i}.flac`, name: `${i}.flac` }));
      renderTracks();
    }""")
    page.locator('.track-row[data-path="x/499.flac"]').wait_for(state="attached")
    assert page.locator(".row-group").count() == 23  # 40 on their own, then 20 to a box
    assert page.evaluate("[...document.querySelectorAll('.track-row:not(.head)')].every((r, i) => r.dataset.path === `x/${i}.flac`)")
    page.evaluate("document.querySelector('.track-row.head input').click()")
    assert page.locator(".track-row.selected").count() == 500


def test_the_tag_filters_buttons_fit(page):
    page.set_viewport_size({"width": 320, "height": 640})
    page.evaluate("document.querySelector('#filter-dialog').showModal()")
    page.wait_for_timeout(500)
    for button in page.locator("#filter-dialog .sheet-foot .btn").all():
        r = button.bounding_box()
        assert r["x"] >= 0 and r["x"] + r["width"] <= 320, r


def test_a_soulseek_download_can_be_looked_at_first(page):
    """#64: "Have a look" opens the songs that came, and stays open when the window redraws."""
    cand = {"username": "seller", "folder": "f", "name": "Quiet Harbour", "tracks": 2, "size": 5e7, "quality": "FLAC", "lossless": True, "free_slot": True,
            "speed": 1, "queue": 0, "score": 1, "index": 0, "tried": True}
    job = {"id": "j1", "query": "q", "status": "arrived", "note": "Downloaded: have a look", "progress": 1, "eta": None, "created": 1, "updated": 1, "upgrade": "A/B",
           "current": {**cand, "files": ["1.flac", "2.flac"]}, "candidates": [cand],
           "inbox": {"key": "@inbox/x", "status": "ready", "title": "Quiet Harbour", "artist": "Someone", "release": None, "score": 97, "note": "",
                     "paths": ["@inbox/x/1.flac", "@inbox/x/2.flac"], "recordings": {}, "dest": ""}}
    page.route("**/api/slskd", lambda r: r.fulfill(json={"enabled": True, "configured": True, "url": "", "has_key": True, "locked": {}, "settings": {}, "inbox": {"folder": "@inbox"},
        "blocked": 0, "check": None, "jobs": [job]}))
    page.route("**/api/slskd/jobs/j1/look", lambda r: r.fulfill(json={"songs": [
        {"name": "1.flac", "title": "A Rather Long Title That Has To Wrap On A Phone (Remastered)", "length": 201, "size": 3e7, "quality": "Hi-Res FLAC", "broken": False},
        {"name": "2.flac", "title": "", "length": None, "size": 10, "quality": "", "broken": True}],
        "have": {"songs": 3, "quality": {"old": "MP3 192", "new": "FLAC", "verdict": "better"}, "missing": ["Lost Song"]}}))
    page.evaluate("""async () => { (await import(new URL('js/search.js', document.querySelector('script[type=module]').src).href)).openSoulseek(); }""")
    row = page.locator(".sk-item")
    row.locator(".ibx-says", has_text="1 file can't be read").wait_for()  # read by itself: it decides whether to replace yours
    page.wait_for_timeout(400)
    assert row.bounding_box()["height"] < 130
    shot = lambda n: os.environ.get("SHOTS") and page.screenshot(path=f"{os.environ['SHOTS']}/skx-{page.layout}-{n}.png")  # noqa: E731
    shot("row")
    row.locator(".inbox-toggle").click()
    look = page.locator(".sk-look")
    look.locator(".sk-look-songs li").first.wait_for()
    page.wait_for_timeout(200)
    shot("open")
    text = row.inner_text()
    for part in ("seller", "A/B", "MP3 192 → FLAC", "Lost Song", "3:21", "Hi-Res FLAC", "30 MB", "Can't be read"):
        assert part in text, (part, text)
    body = page.locator("#soulseek-body")
    assert body.evaluate("(b) => b.scrollWidth <= b.clientWidth")
    # One button, whole, and the rest in a menu: five of them once squeezed "Replace album" down to "ce a".
    buttons = row.locator(".inbox-actions .btn")
    assert buttons.all_inner_texts() == ["Replace…"] and buttons.evaluate("(b) => b.scrollWidth <= b.clientWidth")
    row.locator(".inbox-more").click()
    assert [x.split("\n")[0] for x in page.get_by_role("menuitem").all_inner_texts()] == ["Try the next copy", "Check tags", "Remove"]


def test_soulseek_rows_fit_whatever_they_are_doing(page):
    """Searching, picking, downloading, failed, filed: each a short row, and a request that waits for you is open."""
    cand = {"username": "a-very-long-user-name-from-soulseek", "folder": "f", "name": "Slime Season 2 (2015) [24B-48kHz] Young Thug", "tracks": 22, "size": 5e8,
            "quality": "FLAC 16-bit/44.1 kHz", "lossless": True, "free_slot": True, "speed": 1e6, "queue": 0, "score": 1, "tried": False, "files": ["1.flac"]}
    base = {"query": "Young Thug Slime Season 2", "note": "", "progress": 0, "eta": None, "created": 1, "updated": 1, "upgrade": "", "current": None, "candidates": [], "inbox": None}
    now = {**cand, "index": 0}
    jobs = [{**base, "id": "a", "status": "searching"}, {**base, "id": "b", "status": "choosing", "candidates": [now, {**cand, "index": 1}]},
            {**base, "id": "c", "status": "downloading", "progress": 0.4, "eta": 200, "current": now, "candidates": [now, {**cand, "index": 1}]},
            {**base, "id": "d", "status": "failed", "note": "The sender went offline.", "current": now},
            {**base, "id": "e", "status": "imported", "current": now, "inbox": {"key": "k", "status": "filed", "title": "Slime Season 2", "artist": "Young Thug",
                "release": None, "score": 99, "note": "", "paths": [], "recordings": {}, "dest": "Young Thug/Slime Season 2"}}]
    page.route("**/api/slskd", lambda r: r.fulfill(json={"enabled": True, "configured": True, "url": "", "has_key": True, "locked": {}, "settings": {}, "inbox": {"folder": "@inbox"},
        "blocked": 0, "check": None, "jobs": jobs}))
    page.evaluate("""async () => { (await import(new URL('js/search.js', document.querySelector('script[type=module]').src).href)).openSoulseek(); }""")
    rows = page.locator(".sk-item")
    rows.first.wait_for()
    page.wait_for_timeout(400)
    if os.environ.get("SHOTS"):
        page.screenshot(path=f"{os.environ['SHOTS']}/skx-{page.layout}-mix.png")
    assert rows.count() == 5 and page.locator(".sk-item .ibx-more").count() == 1 and page.locator(".sk-item.choosing .sk-cands > li").count() == 2
    assert "40%" in rows.nth(2).inner_text() and "The sender went offline." in rows.nth(3).inner_text()
    assert page.evaluate("""() => { const b = document.querySelector('#soulseek-body'); return b.scrollWidth <= b.clientWidth
        && [...b.querySelectorAll('.inbox-actions .btn, .sk-cands .btn')].every((x) => x.scrollWidth <= x.clientWidth); }""")
    rows.nth(2).locator(".inbox-more").click()
    page.get_by_role("menuitem", name="Pick another copy (1)").click()
    assert rows.nth(2).locator(".sk-cands > li").count() == 2
    rows.nth(1).locator(".inbox-toggle").click()
    assert not rows.nth(1).locator(".ibx-more").count()  # closed stays closed, though it still waits
    assert rows.nth(1).locator(".inbox-actions .btn").inner_text() == "Pick"


@pytest.mark.parametrize("page", ["phone"], indirect=True)
def test_a_long_greeting_leaves_stats_beside_it(page):
    """"Merry Christmas, gavin" pushed the Stats button onto a row of its own, looking lost."""
    page.evaluate("localStorage.setItem('codetta-layout', 'app'); location.hash = '#yours'")
    page.reload()
    page.locator(".yours-hello-stats").wait_for()
    for hello in ("Hi", "Merry Christmas, gavin", "Merry Christmas, somebody with a long name"):
        page.locator(".yours-hello h1").evaluate("(h, t) => { h.textContent = t; }", hello)
        h1, stats = rect(page.locator(".yours-hello h1")), rect(page.locator(".yours-hello-stats"))
        assert overlap({**h1, "left": 0, "right": 9999}, stats) and stats["left"] >= h1["right"], hello
        assert abs(stats["right"] - rect(page.locator(".yours-hello"))["right"]) < 1
        if os.environ.get("SHOTS"):
            page.screenshot(path=f"{os.environ['SHOTS']}/hello.png")


def test_snow_settles_on_the_player_and_stays_thin(page):
    """The holiday snow gathers on top of the player: on its edge, out of the way of taps, never deep, and it can be shovelled off."""
    page.evaluate("""async () => { window.fest = await import(document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/festive.js'));
      const now = Date.now; window.later = (s) => { Date.now = () => now() + s * 1000; }; fest.setFestive(true); fest.setSnow(true); }""")
    bank = page.locator("#now-playing > .festive-bank path")
    if page.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches"):
        assert bank.count() == 0
        return
    bank.wait_for(state="attached")
    tall = lambda: rect(player(page))["top"] - rect(bank)["top"]  # noqa: E731
    first = tall()
    page.evaluate("() => { later(3600); dispatchEvent(new Event('resize')); document.querySelector('#now-playing').append(document.createComment('')); }")
    page.wait_for_timeout(300)
    if os.environ.get("LAYOUT_SHOTS"):
        page.evaluate("document.documentElement.dataset.theme = 'dark'")
        page.screenshot(path=f"{os.environ['LAYOUT_SHOTS']}/snow-{page.layout}.png")
    assert 0 < first < tall() < 9, (first, tall())
    box, bar = rect(bank), rect(player(page))
    assert box["left"] >= bar["left"] - 2 and box["right"] <= bar["right"] + 2
    check_player(page)
    page.evaluate("fest.setBank(false)")
    assert bank.count() == 0 and page.locator(".festive-snow").count() == 1
    page.evaluate("fest.setBank(true)")
    assert bank.count() == 1
    page.evaluate("fest.setFestive(false)")
    assert bank.count() == 0


def test_a_page_stays_when_only_its_refresh_fails(page):
    """Opening a page you've been to shows it straight away and asks for it again. When that went wrong (a
    phone between two networks, a server restarting) the good page was wiped for an error."""
    rows = page.locator(".track-row:not(.head)")
    count, album = rows.count(), page.evaluate("location.hash")
    page.evaluate("location.hash = '#/'")
    page.wait_for_function("(n) => document.querySelectorAll('.track-row:not(.head)').length !== n", arg=count)
    asked, this = [], "**/api/browse?path=Northern*"  # (the page looks ahead at other folders by itself)

    def broken(route):
        asked.append(route.request.url)
        route.abort() if len(asked) == 1 else route.fulfill(status=503, body="")
    page.route(this, broken)
    for turn in (1, 2):  # no answer at all, then a server that isn't ready
        page.evaluate("(to) => { location.hash = to; }", album)
        page.wait_for_function("(n) => document.querySelectorAll('.toast.error').length >= n", arg=turn)
        assert len(asked) == turn and rows.count() == count and page.locator(".empty-back").count() == 0
        if turn == 1:
            page.unroute(this)
            page.evaluate("location.hash = '#/'")
            page.wait_for_function("(n) => document.querySelectorAll('.track-row:not(.head)').length !== n", arg=count)
            page.wait_for_timeout(1700)  # (an answer is shared for a moment by whoever asks next)
            page.route(this, broken)
    # A folder that's really gone still says so.
    page.unroute(this)
    page.evaluate("location.hash = '#/'")
    page.wait_for_function("(n) => document.querySelectorAll('.track-row:not(.head)').length !== n", arg=count)
    page.wait_for_timeout(1700)
    page.route(this, lambda route: route.fulfill(status=404, json={"detail": "No such folder"}))
    page.evaluate("(to) => { location.hash = to; }", album)
    page.locator(".empty-back").wait_for()


def test_every_window_blurs_the_page_the_same(page):
    """One light blur behind all of them, notifications and the account panel too, made by blurring the page:
    a blurred backdrop is worked out again for every frame that scrolls over it (#15)."""
    blur = "() => getComputedStyle(document.querySelector('.app')).filter"
    page.add_style_tag(content=".app { transition: none !important; }")
    assert page.evaluate(blur) == "none"
    page.evaluate("""async () => { const at = document.querySelector('script[type=module]').src;
      (await import(new URL('js/coverview.js', at).href)).openCoverView('/api/art?path=x', { title: 'x' }); }""")
    page.evaluate("() => document.querySelectorAll('dialog[open]').forEach((d) => d.close())")
    seen = page.evaluate("""() => [...document.querySelectorAll('dialog')].map((d) => { d.showModal();
      const got = [d.id || d.className, getComputedStyle(document.querySelector('.app')).filter, getComputedStyle(d, '::backdrop').backdropFilter || 'none'];
      d.close(); return got; })""")
    assert len(seen) > 20
    for name, behind, backdrop in seen:
        assert (behind, backdrop) == ("none" if name == "player-dialog" else "blur(3px)", "none"), name
    page.evaluate("document.querySelector('#notif-btn').click()")
    page.locator("#notif-panel").wait_for()
    assert page.evaluate(blur) == "blur(3px)"
    page.keyboard.press("Escape")
    page.wait_for_function("() => getComputedStyle(document.querySelector('.app')).filter === 'none'")
    # A question over a window: the window goes back a step too, and comes forward again after.
    page.evaluate("""async () => { const at = document.querySelector('script[type=module]').src, dom = await import(new URL('js/dom.js', at).href);
      dom.openDialog(document.querySelector('#settings-dialog')); dom.openDialog(document.querySelector('#confirm-dialog')); }""")
    window = "() => getComputedStyle(document.querySelector('#settings-dialog')).filter"
    assert page.evaluate(window) == "blur(3px)"
    page.evaluate("document.querySelector('#confirm-dialog').close()")
    page.wait_for_function("() => getComputedStyle(document.querySelector('#settings-dialog')).filter === 'none'")


# ---- Right-to-left layouts (Arabic) -----------------------------------------------------------------------------

@pytest.mark.parametrize("rtl_page", ["phone", "desktop"], indirect=True)
def test_rtl_language_sets_direction_and_persists(rtl_page):
    """Arabic sets the page right to left, keeps the user's own text untouched, and survives a reload."""
    pg = rtl_page
    assert pg.evaluate("document.documentElement.dir") == "rtl"
    assert pg.evaluate("document.documentElement.lang") == "ar"
    assert pg.evaluate("getComputedStyle(document.documentElement).direction") == "rtl"
    assert pg.locator("#tab-library span").first.text_content() == "المكتبة"
    row = pg.locator(".track-row:not(.head)").first
    assert row.locator(".main-text").first.text_content() == "Song 1"
    assert row.locator(".main").first.get_attribute("translate") == "no"
    assert row.locator(".col-artist").first.text_content() == "Northern Lights"
    assert row.locator(".col-album").first.text_content() == "Quiet Harbour"
    pg.reload()
    pg.locator(".track-row:not(.head)").first.wait_for()
    pg.locator("html[lang='ar'][dir='rtl']").wait_for(state="attached")
    assert pg.locator("#tab-library span").first.text_content() == "المكتبة"


@pytest.mark.parametrize("rtl_locale_page", ["phone"], indirect=True)
def test_rtl_follows_the_browser_language(rtl_locale_page):
    """With nothing saved, an Arabic browser gets Arabic and right-to-left from the start."""
    pg = rtl_locale_page
    assert pg.evaluate("document.documentElement.dir") == "rtl"
    assert pg.evaluate("document.documentElement.lang") == "ar"
    assert pg.evaluate("getComputedStyle(document.documentElement).direction") == "rtl"


@pytest.mark.parametrize("rtl_page", ["phone", "desktop"], indirect=True)
def test_rtl_language_picker_switches_direction(rtl_page):
    """Choosing English in Settings switches the page back to left-to-right; Arabic switches it to right-to-left."""
    pg = rtl_page
    open_settings_section(pg, "general")
    select = pg.locator("#set-lang-card select")
    select.wait_for()
    assert select.input_value() == "ar"
    with pg.expect_navigation():
        select.select_option("en")
    pg.locator(".track-row:not(.head)").first.wait_for()
    pg.wait_for_load_state("networkidle")
    pg.locator("html[lang='en']").wait_for(state="attached")
    assert pg.evaluate("getComputedStyle(document.documentElement).direction") == "ltr"
    assert pg.locator("#tab-library span").first.text_content() == "Library"
    open_settings_section(pg, "general")
    pg.locator("#set-lang-card select").wait_for()
    with pg.expect_navigation():
        pg.locator("#set-lang-card select").select_option("ar")
    pg.locator(".track-row:not(.head)").first.wait_for()
    pg.wait_for_load_state("networkidle")
    pg.locator("html[lang='ar'][dir='rtl']").wait_for(state="attached")
    assert pg.evaluate("getComputedStyle(document.documentElement).direction") == "rtl"


@pytest.mark.parametrize("rtl_page", ["phone", "phone-app", "tablet", "desktop"], indirect=True)
def test_rtl_player_and_selection_bar_stay_usable(rtl_page):
    """In right-to-left the player, selection bar and their buttons stay in the window and out of each other's way."""
    pg = rtl_page
    check_player(pg)
    assert_no_horizontal_overflow(pg, "album")
    assert_inside_window(player(pg), pg)
    select_a_song(pg)
    check_player(pg)
    bar = pg.locator(".selection-bar")
    assert not overlap(rect(bar), rect(player(pg))), (rect(bar), rect(player(pg)))
    assert_inside_window(bar, pg)
    for button in bar.locator("button:visible").all():
        assert covered(button) == "", button.inner_text()
    assert_no_horizontal_overflow(pg, "selection")
    if os.environ.get("LAYOUT_SHOTS"):
        pg.screenshot(path=os.path.join(os.environ["LAYOUT_SHOTS"], f"rtl-selection-{pg.layout}.png"))


@pytest.mark.parametrize("rtl_page", ["tablet", "desktop-small", "desktop"], indirect=True)
def test_rtl_track_rows_and_desktop_chrome_are_mirrored(rtl_page):
    """Track columns run right to left; on a computer the sidebar is on the right with its border on the inside."""
    pg = rtl_page
    row = pg.locator(".track-row:not(.head)").first
    num, title, dur = center_x(row.locator(".col-num")), center_x(row.locator(".col-title")), center_x(row.locator(".col-dur"))
    assert num > title > dur, (num, title, dur)
    assert row.locator(".col-title").evaluate("(el) => getComputedStyle(el).textAlign") == "right"
    assert row.locator(".col-title").evaluate("""(el) => { const r = document.createRange(); r.selectNodeContents(el); return Math.abs(el.getBoundingClientRect().right - r.getBoundingClientRect().right - parseFloat(getComputedStyle(el).paddingRight)); }""") < 2
    if pg.layout in DESK:
        side = pg.locator("#side")
        side_box = side.bounding_box()
        assert side_box and side_box["x"] + side_box["width"] / 2 > pg.viewport_size["width"] / 2
        layout_box = pg.locator(".layout").bounding_box()
        assert layout_box and layout_box["x"] + layout_box["width"] <= side_box["x"] + 1
        borders = side.evaluate("(el) => [getComputedStyle(el).borderLeftWidth, getComputedStyle(el).borderRightWidth]")
        assert borders[0] != "0px" and borders[1] == "0px", borders
        assert covered(side.locator(".side-brand")) == "" and covered(side.locator(".side-link").first) == ""
        rpanel = pg.locator("#rpanel")
        if rpanel.is_visible():
            panel_box = rpanel.bounding_box()
            assert panel_box and panel_box["x"] + panel_box["width"] / 2 < pg.viewport_size["width"] / 2


@pytest.mark.parametrize("rtl_page", ["phone", "tablet", "desktop"], indirect=True)
def test_rtl_pages_do_not_overflow_horizontally(rtl_page):
    """Arabic labels on the main pages and in Settings do not push controls past the window's edges."""
    pg = rtl_page
    assert_no_horizontal_overflow(pg, "album")
    pg.evaluate("location.hash = '#/'")
    pg.locator("#folders .folder").first.wait_for()
    pg.wait_for_timeout(300)
    assert pg.locator("#folders .folder .folder-name").first.evaluate("(el) => getComputedStyle(el).textAlign") == "right"
    assert_no_horizontal_overflow(pg, "library")
    pg.evaluate("location.hash = '#yours/songs'")
    pg.locator("#tracks .track-row:not(.head)").first.wait_for()
    pg.wait_for_timeout(300)
    assert_no_horizontal_overflow(pg, "songs")
    pg.evaluate("location.hash = '#yours/albums'")
    pg.locator('[data-name="Quiet Harbour"]').first.wait_for()
    pg.wait_for_timeout(300)
    assert_no_horizontal_overflow(pg, "albums")
    pg.evaluate("location.hash = '#activity'")
    pg.locator(".al-search").wait_for()
    pg.wait_for_timeout(300)
    assert_no_horizontal_overflow(pg, "activity")
    open_settings_section(pg, "general")
    pg.locator("#set-lang-card").wait_for(state="visible")
    pg.wait_for_timeout(400)
    assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    assert_inside_window(pg.locator("#set-main"), pg)
    assert pg.locator("#set-body").evaluate("(el) => el.scrollWidth <= el.clientWidth + 1")
    for card in pg.locator("#set-main .set-card:visible").all():
        assert_inside_window(card, pg)
    pg.keyboard.press("Escape")


@pytest.mark.parametrize("rtl_page", ["phone", "desktop"], indirect=True)
def test_rtl_menus_and_tooltips_stay_on_screen(rtl_page):
    """Context menus and the "Favourited!" pill open in the window, not past the edge they used to point to."""
    pg = rtl_page
    last = pg.locator(".track-row:not(.head)").last
    last.scroll_into_view_if_needed()
    last.click(button="right")
    menu = pg.locator(".ctx-menu:visible")
    menu.wait_for()
    assert_inside_window(menu, pg, margin=1)
    for item in menu.locator("[role=menuitem]:visible, button:visible").all():
        assert covered(item) == "", item.inner_text()
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(200)
    pg.evaluate("location.hash = '#yours/songs'")
    pg.locator("#tracks .track-row:not(.head)").first.wait_for()
    pg.evaluate("""async () => {
      const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/yours.js');
      (await import(src)).setMarkPlace('heart', 'right');
    }""")
    heart = pg.locator("#tracks .track-row:not(.head) .mark-slot.mark-heart .heart-btn.in-row").first
    heart.wait_for()
    heart.evaluate("(el) => el.classList.add('say')")
    say = heart.locator(".heart-say")
    say.wait_for(state="visible")
    assert_inside_window(say, pg, margin=1)
    assert covered(heart) == ""


@pytest.mark.parametrize("rtl_page", ["phone", "desktop"], indirect=True)
def test_rtl_settings_navigation_and_layout(rtl_page):
    """Settings follows the reading direction: nav on the right, phone Back works, arrows and borders flip."""
    pg = rtl_page
    open_settings_section(pg)
    if pg.layout.startswith("phone"):
        nav = pg.locator(".set-nav")
        item = pg.locator(".set-nav-list .set-nav-item").first
        item.wait_for()
        assert_inside_window(nav, pg)
        assert covered(item) == ""
        arrow = pg.locator("#set-lang-card select")
        arrow.wait_for(state="attached")
        style = arrow.evaluate("(el) => { const s = getComputedStyle(el); return { image: s.backgroundImage, pos: s.backgroundPosition, padLeft: s.paddingLeft }; }")
        assert style["image"].find("315deg") != -1 and style["image"].find("225deg") != -1
        assert style["image"].find("315deg") < style["image"].find("225deg")
        assert "10px 50%" in style["pos"] and "5px 50%" in style["pos"]
        assert style["padLeft"] != "0px"
        item.click()
        pg.locator("#settings-dialog.in-section").wait_for(state="attached")
        assert_inside_window(pg.locator("#set-main"), pg)
        nav_tx = pg.locator(".set-nav").evaluate("(el) => new DOMMatrixReadOnly(getComputedStyle(el).transform).m41")
        assert nav_tx > 0, nav_tx
        back = pg.locator("#set-back")
        assert covered(back) == "" and rect(back)["left"] >= 0 and rect(back)["right"] <= pg.viewport_size["width"]
        flip = back.locator("svg").evaluate("(el) => getComputedStyle(el).transform")
        assert flip != "none" and float(flip.split("(")[1].split(",")[0]) < 0, flip
        back.click()
        pg.locator("#settings-dialog:not(.in-section)").wait_for(state="attached")
        rect(pg.locator(".set-nav"))
        assert covered(pg.locator(".set-nav-list .set-nav-item").first) == ""
        hidden_tx = pg.locator("#set-main").evaluate("(el) => new DOMMatrixReadOnly(getComputedStyle(el).transform).m41")
        assert hidden_tx < -50, hidden_tx
    else:
        pg.locator("#set-lang-card").wait_for(state="visible")
        pg.wait_for_timeout(400)
        arrow = pg.locator("#set-lang-card select")
        style = arrow.evaluate("(el) => { const s = getComputedStyle(el); return { image: s.backgroundImage, pos: s.backgroundPosition, padLeft: s.paddingLeft }; }")
        assert style["image"].find("315deg") != -1 and style["image"].find("225deg") != -1
        assert style["image"].find("315deg") < style["image"].find("225deg")
        assert "10px 50%" in style["pos"] and "5px 50%" in style["pos"]
        assert style["padLeft"] != "0px"
        account_name = pg.locator("#account-name")
        assert account_name.get_attribute("dir") == "auto" and account_name.get_attribute("translate") == "no"
        nav = pg.locator(".set-nav")
        nav_box = nav.bounding_box()
        assert nav_box and nav_box["x"] + nav_box["width"] / 2 > pg.viewport_size["width"] / 2
        assert_inside_window(pg.locator(".set-main"), pg)
        borders = nav.evaluate("(el) => [getComputedStyle(el).borderLeftWidth, getComputedStyle(el).borderRightWidth]")
        assert borders[0] != "0px" and borders[1] == "0px", borders
        assert pg.locator("#set-body").evaluate("(el) => el.scrollWidth <= el.clientWidth + 1")
    pg.keyboard.press("Escape")


@pytest.mark.parametrize("rtl_page", ["phone", "desktop"], indirect=True)
def test_rtl_account_menu_stays_in_the_window(rtl_page):
    """The account quick-switch panel opens under the picture, inside the window, right to left."""
    pg = rtl_page
    pg.evaluate("""async () => {
      const js = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/');
      const { state } = await import(js + 'state.js');
      state.auth = { auth_enabled: true, username: 'Gavin', desktop: false, role: 'owner' };
      const account = await import(js + 'account.js');
      account.openAccount();
    }""")
    panel = pg.locator("#account-dialog[open] .cc-panel")
    panel.wait_for()
    pg.wait_for_timeout(650)
    name = pg.locator("#cc-name")
    assert name.get_attribute("dir") == "auto" and name.get_attribute("translate") == "no"
    assert name.evaluate("(el) => [getComputedStyle(el).direction, getComputedStyle(el).textAlign]") == ["ltr", "right"]
    assert name.evaluate("""(el) => { const r = document.createRange(); r.selectNodeContents(el); return el.getBoundingClientRect().right - r.getBoundingClientRect().right; }""") < 2
    if os.environ.get("LAYOUT_SHOTS"):
        pg.screenshot(path=os.path.join(os.environ["LAYOUT_SHOTS"], f"rtl-account-{pg.layout}.png"))
    assert_inside_window(panel, pg, margin=1)
    assert pg.locator("#account-dialog .cc-toggle:visible").count() >= 1
    chevrons = pg.locator("#account-dialog .conn-toggle:visible > svg:last-child").evaluate_all(
        "(els) => els.map((el) => getComputedStyle(el).transform)")
    assert chevrons
    for transform in chevrons:
        assert transform != "none" and float(transform.split("(")[1].split(",")[0]) < 0, transform
    for el in pg.locator("#account-dialog .cc-toggle:visible, #account-dialog .cc-row:visible, #account-dialog .cc-foot:visible").all():
        assert_inside_window(el, pg, margin=1)
    if pg.layout in DESK:
        btn_box = pg.locator("#account-btn").bounding_box()
        panel_box = panel.bounding_box()
        assert panel_box and btn_box and abs(panel_box["x"] - btn_box["x"]) <= 12, (panel_box, btn_box)


@pytest.mark.parametrize("rtl_page", ["phone", "desktop"], indirect=True)
def test_rtl_make_a_mix_sheet_fits(rtl_page):
    """The Make a mix sheet fits the window and keeps Save and Close reachable right to left."""
    pg = rtl_page
    pg.goto(pg.url.split("#")[0] + "#%02")
    card = pg.locator(".make-mix").first
    card.wait_for()
    card.scroll_into_view_if_needed()
    card.click()
    save = pg.locator("#mm-foot .btn.primary")
    save.wait_for()
    pg.locator("#mm-dialog .mm-chip").first.wait_for()
    pg.wait_for_timeout(600)
    sheet = rect(pg.locator("#mm-dialog"))
    assert sheet["top"] >= -0.5 and sheet["bottom"] <= sheet["h"] + 0.5, sheet
    assert_inside_window(pg.locator("#mm-dialog"), pg)
    assert covered(save) == "", "Save"
    assert covered(pg.locator("#mm-dialog .sheet-head .icon-btn")) == "", "Close"
    body = pg.locator("#mm-body")
    assert body.evaluate("(el) => el.scrollHeight > el.clientHeight")
    body.evaluate("(el) => { el.scrollTop = el.scrollHeight; }")
    pg.wait_for_timeout(200)
    assert covered(save) == ""
    assert pg.locator("#mm-dialog").evaluate("(el) => el.scrollWidth <= el.clientWidth + 1")
    pg.keyboard.press("Escape")


@pytest.mark.parametrize("rtl_page", ["phone"], indirect=True)
def test_rtl_back_from_an_album_goes_up_and_never_loops(rtl_page):
    """Back links keep pointing up the folder trail in Arabic, with the arrow flipped to point right."""
    pg = rtl_page
    pg.evaluate("location.hash = '#/Northern%20Lights/Quiet%20Harbour%20(2019)'")
    back = pg.locator("#crumbs .crumb-back")
    pg.wait_for_function("decodeURIComponent(location.hash).endsWith('Quiet Harbour (2019)')")
    back.wait_for(state="visible")
    arrow = back.evaluate("(el) => getComputedStyle(el, '::before').transform")
    assert arrow != "none" and float(arrow.split("(")[1].split(",")[0]) < 0, arrow
    seen = []
    for _ in range(3):
        if not back.count() or not back.is_visible():
            break
        seen.append(back.inner_text())
        back.click()
        pg.wait_for_timeout(500)
    assert seen == ["Northern Lights", "المكتبة"], seen
    assert pg.evaluate("location.hash") in ("#/", "")


@pytest.mark.parametrize("rtl_page", ["phone", "desktop"], indirect=True)
def test_rtl_a_to_z_scrubber_stays_clear_and_jumps(rtl_page):
    """The A–Z scrubber stays in the window, clear of the player and the folder rows, and still jumps."""
    pg = rtl_page
    pg.evaluate("location.hash = '#/'")
    bar = pg.locator(".az-scrubber")
    bar.wait_for(state="visible")
    pg.wait_for_timeout(400)
    assert_inside_window(bar, pg)
    for letter in ("#", "A", "M", "Z"):
        assert covered(bar.locator(f"button[data-letter='{letter}']")) == "", letter
    assert not overlap(rect(bar), rect(player(pg))), (rect(bar), rect(player(pg)))
    row = pg.locator("#folders .folder").first
    assert not overlap(rect(row), rect(bar)), (rect(row), rect(bar))
    bar.locator("button[data-letter='Q']").click()
    pg.wait_for_timeout(300)
    seen = pg.locator("#browser").evaluate("""(el) => { const b = el.getBoundingClientRect();
      const q = [...document.querySelectorAll('#folders .folder')].find((e) => e.querySelector('.folder-name').textContent.startsWith('Q'));
      const r = q.getBoundingClientRect(); return r.top >= b.top - 1 && r.bottom <= b.bottom + 1; }""")
    assert seen, "the first Q artist isn't on screen after tapping Q"


@pytest.mark.parametrize("rtl_page", ["phone", "tablet"], indirect=True)
def test_rtl_a_long_press_menu_takes_the_next_tap(rtl_page):
    """A long press opens the song's menu in Arabic and its Select item still starts selection."""
    pg = rtl_page
    row = pg.locator(".track-row:not(.head)").nth(3).locator(".main-text")
    box = row.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    press = """([x, y, type]) => {
      const el = document.elementFromPoint(x, y);
      const init = {bubbles: true, cancelable: true, composed: true, clientX: x, clientY: y, pointerId: 7, pointerType: "touch", isPrimary: true, button: type === "contextmenu" ? 2 : 0};
      el.dispatchEvent(type === "contextmenu" ? new MouseEvent(type, init) : new PointerEvent(type, init));
    }"""
    pg.evaluate(press, [x, y, "pointerdown"])
    pg.wait_for_timeout(600)
    pg.evaluate(press, [x, y, "contextmenu"])
    pg.evaluate(press, [x, y, "pointerup"])
    pg.wait_for_timeout(1000)
    menu = pg.locator(".ctx-menu:visible")
    assert menu.count() == 1
    assert_inside_window(menu, pg, margin=1)
    item = menu.locator("[role=menuitem]", has_text="تحديد")
    item.wait_for()
    item.tap()
    pg.locator(".selection-bar:not([hidden])").wait_for(timeout=3000)


@pytest.mark.parametrize("page", ["desktop"], indirect=True)
def test_track_number_suggestion_counts_each_disc(page):
    """On a multi-disc album in one folder, Track suggests the song's place on its own disc."""
    page.evaluate("""async () => {
      const at = (file) => new URL(file, document.querySelector('script[type=module]').src).href;
      const { state } = await import(at('js/state.js'));
      state.folder.tracks.forEach((t, i) => { t.partial = false; t.tags = { ...t.tags, discnumber: [String(i < 7 ? 1 : 2)] }; });
      await (await import(at('js/editor.js'))).openEditor([state.folder.tracks[7].path]);
    }""")
    track = page.locator("#f-tracknumber")
    track.wait_for()
    track.focus()
    page.locator(".suggest-item").first.wait_for()
    assert page.locator(".suggest-item .suggest-value").first.text_content() == "1/7"
    assert page.locator(".suggest-item .suggest-note").first.text_content() == "Position on disc 2"


@pytest.mark.parametrize("page", ["phone", "desktop"], indirect=True)
def test_organize_previews_and_applies_saved_patterns_by_default(page):
    applied = []

    def preview(route):
        custom = route.request.post_data_json.get("pattern")
        dst = "One-time/Song.flac" if custom == "One-time/{title}" else "Saved/Song.flac"
        route.fulfill(json={"counts": {"move": 1, "same": 0}, "extras": 0, "retag": 0,
                            "pattern_revision": None if custom else "saved-patterns",
                            "moves": [{"src": f"{ALBUM}/song.flac", "dst": dst, "status": "move", "companions": []}]})

    def apply(route):
        applied.append(route.request.post_data_json)
        route.fulfill(json={"moved": 1, "retagged": 0, "results": []})

    page.route("**/api/organize/preview", preview)
    page.route("**/api/organize/apply", apply)
    page.evaluate("""async () => {
      const src = document.querySelector('script[type=module]').src.replace(/app\\.js.*/, 'js/library.js');
      await (await import(src)).openOrganize();
    }""")
    box = page.locator("#organize-dialog")
    assert box.locator("#org-pattern").is_hidden()
    box.get_by_text("Saved/Song.flac", exact=False).wait_for()
    custom = box.get_by_role("checkbox", name="Use one custom pattern for this run")
    custom.check()
    box.locator("#org-pattern").fill("One-time/{title}")
    box.get_by_text("One-time/Song.flac", exact=False).wait_for()
    custom.uncheck()
    box.get_by_text("Saved/Song.flac", exact=False).wait_for()
    box.locator("#org-go").click()
    box.wait_for(state="hidden")
    assert applied == [{"folder": ALBUM, "recursive": False, "pattern_revision": "saved-patterns"}]
