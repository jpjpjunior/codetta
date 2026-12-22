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

import json
import os
import shutil
import socket
import threading
import time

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


@pytest.fixture(params=list(LAYOUTS))
def page(request, browser, server):
    name = request.param
    viewport, touch, app_mode = LAYOUTS[name]
    ctx = browser.new_context(viewport=viewport, has_touch=touch)
    from codetta import __version__  # What's new already seen: it would open over everything
    ctx.add_init_script(f"try {{ localStorage.setItem('codetta-seen-version', '{__version__}') }} catch {{}}")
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
    return locator.evaluate("(el) => { const r = el.getBoundingClientRect(); return {top: r.top, bottom: r.bottom, left: r.left, right: r.right, h: innerHeight}; }")


def overlap(a: dict, b: dict) -> bool:
    return a["top"] < b["bottom"] and b["top"] < a["bottom"] and a["left"] < b["right"] and b["left"] < a["right"]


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
