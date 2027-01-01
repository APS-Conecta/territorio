#!/usr/bin/env python3
"""Drive the running app the way a person would, and say what actually happened.

    make instance-up && make build && python3 tools/browser-check.py

This exists because nothing else in the repo touches the app. Three suites, a
webpack build and a two-axis review on every slice all passed for eight slices
while `Guardar` did nothing at all: `native-type` is the @nextcloud/vue 8 prop
name, so under 9 the button stayed a `type="button"` and never submitted its
form. No unit test loads a component, and webpack emits whatever it is given.

So this checks the two things only a browser can: that a Place typed into the
form reaches the database, and that a Sector drawn on the map does. It asserts
on the Registry, not on the DOM — a green screen with an empty table is exactly
the failure this is here to catch.

Runs headless against the throwaway dev instance (compose.dev.yaml, loopback
only, admin/dev). Screenshots land in tools/.browser-check/ for a human to look
at afterwards.

ponytail: one script, no framework, no page objects. It grows a function per
slice that has a screen; when that stops fitting, it wants a real suite.

A note on clicking. Positioned clicks on a map canvas are the least reliable
thing here: once a comuna's cadastre is loaded the whole view is polygons, and
what sits under a given pixel changes with the data. So anything that needs a
record to EXIST types its coordinate, and the behaviour of a click is checked on
its own, where it is the subject rather than a step on the way to something
else. That took this from passing two runs in three to nine of nine.
"""

import base64
import datetime
import html
import io
import itertools
import json
import math
import re
import struct
import subprocess
import sys
import time
import unicodedata
import uuid
import zipfile
import zlib
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

BASE = "http://localhost:8083"
USER, PASSWORD = "admin", "dev"
# A command in the instance's Nextcloud container, as the web server's user.
NEXTCLOUD_EXEC = [
    "docker",
    "compose",
    "-f",
    "compose.dev.yaml",
    "exec",
    "-T",
    "-u",
    "www-data",
    "nextcloud",
]
OCC = [*NEXTCLOUD_EXEC, "php", "occ"]
# Where the app keeps a user's last extent in the browser, followed by the user id (#308).
LAST_EXTENT_KEY = "territorio.lastExtent."
# Where the app sends a person's last extent (#440).
LAST_EXTENT_WRITE = "**/apps/territorio/last-extent"
SHOTS = Path(__file__).parent / ".browser-check"

# Every run leaves its records behind — ADR-0005 means nothing here can be
# deleted, only retired — so each run tags its own. That is what lets the
# assertions be exact counts instead of "more than before".
#
# ponytail: two undeletable records per run, forever. Fine on a throwaway
# instance you can `make instance-clean`; if this ever runs somewhere that must
# persist, it needs to retire what it made on the way out.
RUN = uuid.uuid4().hex[:6]
# The redesign check's own token, so what it seeds is not found by the later checks
# that search the list for RUN and count exactly this run's records.
REDESIGN = uuid.uuid4().hex[:6]
# The in-view checks' own token, for the same reason (#313).
IN_VIEW = uuid.uuid4().hex[:6]

# `--only redesign` runs the topbar check alone, which is the quick one, and
# `--only extent` the opening-view checks alone and `--only tiles` the basemap checks
# (the topbar check seeds the records they search for). The rest
# drives the navigation: `to_list()` puts every check back on the list, and the
# helpers above it (`open_row`, `edit`, `open_capas`, `toggle_division`)
# are the new layout's way to what the old sidebar and Capas column showed at once.
ONLY = None
if "--only" in sys.argv:
    ONLY = (
        sys.argv[sys.argv.index("--only") + 1 :][:1]
        and sys.argv[sys.argv.index("--only") + 1]
    )
    if ONLY not in ("redesign", "extent", "tiles", "analytics"):
        sys.exit("usage: browser-check.py [--only redesign|extent|tiles|analytics]")

# What a GeoJSON written WITHOUT contact fields is marked with, so the check can
# tell a partial export from a complete one. Kept in step with
# lib/Service/ContactFields.php by the test that reads it there.
ContactFieldsPartial = "territorio_sin_contactos"

# Checks that could not run, for the summary. A skip is not a pass: this gate
# exists because three green suites hid a save button that did nothing, and a
# green line hiding "the Limit checks never ran" would be the same mistake
# in a smaller way.
SKIPPED = []


def skip(reason):
    SKIPPED.append(reason)
    print(f"SKIP  {reason}")


# Where this run clicks, nudged so it never lands on what the last run left.
# Clicking a marker selects that record and clicking inside a polygon selects
# that Sector — both replace the open draft, so a fixed spot means every run
# after the first silently edits the previous run's record instead of creating
# its own. That is the app behaving correctly and the check being naive.
NUDGE = int(RUN, 16) % 120

# Our own list, not Nextcloud's: the header carries a "Buscar contactos" field
# and a menu full of list items, and unscoped selectors find those first.
ROWS = ".app-content-list .list-item"
MARKERS = ".leaflet-marker-icon"
# One record's own pin; MARKERS matches the cluster bubbles too.
PIN = ".territorio-pin__dot"
# The one search box, floating at the top left of the map (#311). Typing there narrows
# nothing (#468); it offers records to jump to.
SEARCH = ".territorio-omnibox__input"
# Análisis's own search, behind «Más filtros»: _search_analysis() types there.
ANALYSIS_SEARCH = ".territorio-analisis__search input"
# The button of «Más filtros», and one bar of Análisis (#474).
MORE = ".territorio-analisis__more"
BARS = ".territorio-analisis__bar"
# The topbar covers the map's top ~60px and the navigation's toggle its top-left
# corner, so a click placed there lands on them. Canvas positions below start clear of both.
MAP_CLEAR = {"x": 480, "y": 160}
# Geoman's snapDistance (TerritorioMap.vue's setUpDrawing): a click this close to a
# pin or a cluster bubble puts the vertex on it, not where the click was.
SNAP_DISTANCE = 20
# markercluster's maxClusterRadius, its own default: a Place further off, in px, joins no bubble.
CLUSTER_RADIUS = 80
# A drawn Sector's corners, as offsets from its first one in canvas pixels.
DRAW_CORNERS = ((0, 0), (110, 0), (110, 90), (0, 90))

# The Tabla (#105): a view, and its own table. Addressed by
# `data-key` rather than by column position, because the whole point of the pane
# is that columns can be taken away.
TABLA = '[data-testid="tabla-table"]'
# The navigation's Mapa · Tabla · Análisis (#310), and the one showing.
PANE_LINKS = ".territorio-navigation__panes .app-navigation-entry-link"
PANE_NAMES = f"{PANE_LINKS} .app-navigation-entry__name"
NAVIGATION_CLOSED = ".territorio-navigation.app-navigation--closed"
# ☰, which opens the navigation on a phone (#324): in the search box on Mapa, in the
# header of Tabla and Análisis (#468).
MENU = ".territorio-menu:visible"
PANE_ACTIVE = f'{PANE_LINKS}[aria-current="page"]'
TABLA_COLUMNS = ".territorio-tabla__columns"
# Its own search box and Sector list, and how many records they leave (#469).
TABLA_FILTERS = ".territorio-tabla__filters"
TABLA_COUNT = ".territorio-tabla__count"
# NcAppSidebar, where a record's details and forms open (#314), its close button,
# and the map pane it takes its width from.
SIDEBAR = ".app-sidebar"
SIDEBAR_CLOSE = ".app-sidebar__close"
# The record form's one folded section, «Coordenadas y fuente» (#472).
FOLDED = f"{SIDEBAR} details.territorio-detail__section"
# The open record's name and its Category · Subcategory, at the top of its card (#470).
CARD_NAME = f"{SIDEBAR} .app-sidebar-header__mainname"
CARD_ABOUT = f"{SIDEBAR} .app-sidebar-header__subname"
# «Último cambio», the last line of the card's Detalles (#471).
LAST_CHANGE = f"{SIDEBAR} .territorio-detail__last-change"
# A box Leaflet opens over the map.
POPUP = ".leaflet-popup"
# The pin «Mover» lets drag.
MOVING_PIN = ".leaflet-marker-draggable"
# Nextcloud's own buttons, in the person's language: a dialog's or a toast's close, and
# the undo on a toast (@nextcloud/dialogs).
CLOSE = re.compile("Cerrar|Close")
UNDO = re.compile(r"^(Deshacer|Undo)$")
# Geoman's handles on the vertices of an editable Zone.
VERTEX_HANDLES = ".leaflet-marker-pane .marker-icon"
# The hint bar of a drawing (#319).
DRAWING_BAR = ".territorio-drawing"
MAP_PANE = ".territorio-map-container"
# The read of the Boundary features in view, as page.route and page.unroute match it.
BOUNDARIES_READ = re.compile(r"/apps/territorio/boundaries\?")
# The read of what changed since the page's Revision, every few seconds.
CHANGES_READ = "**/apps/territorio/changes**"

# The Capas panel's own rename affordance (#41): the pencil per row, and the
# field it turns the label into.
CAPAS_RENAME = ".territorio-capas__rename"
CAPAS_REMOVE = ".territorio-capas__remove"
CAPAS_INPUT = ".territorio-capas__input"


def occ(*args):
    """Run occ in the instance's Nextcloud container; the caller reads what it answered."""
    return subprocess.run([*OCC, *args], capture_output=True, timeout=120, check=False)


def dismiss_first_run_wizard():
    """Nextcloud's welcome modal intercepts every click, so nothing below works.

    This gate could not pass on a FRESH instance at all: the wizard opens a modal
    whose overlay swallows pointer events, so Playwright retried the very first
    click 55 times and the run died in a wall of pointer-event noise naming the
    wizard rather than the app. It was only ever green on an instance somebody had
    already clicked through by hand, which is the worst shape a gate can have.

    `make instance-up` disables the app before its restart, which is what a fresh
    instance needs: disabled here, after it, the web workers still serve the wizard's
    script and its 404 fails the gate. This stays so the gate establishes its own
    precondition on an instance that is already up.

    Disabling the app is not enough on its own — the per-user flag is what the
    modal reads — and neither call is fatal: a Nextcloud without the app, or a
    container that is not running, both fail later and more honestly than here.
    """
    for args in (
        ["app:disable", "firstrunwizard"],
        ["user:setting", USER, "firstrunwizard", "show", "0"],
    ):
        try:
            occ(*args)
        except (subprocess.SubprocessError, OSError):
            return


def log_in(page, user=USER, password=PASSWORD):
    dismiss_first_run_wizard()
    page.goto(f"{BASE}/apps/territorio/", wait_until="domcontentloaded")
    if "/login" not in page.url:
        return
    # Nextcloud's login form is Vue-rendered, so wait for the field rather than
    # the load event.
    page.wait_for_selector("#user", timeout=30_000)
    page.fill("#user", user)
    page.fill("#password", password)
    page.click('button[type="submit"]')
    page.wait_for_url(f"{BASE}/apps/territorio/**", timeout=30_000)


def _reload_map(page):
    """Reload the page and wait until the map canvas is drawn."""
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector('[data-testid="map-canvas"]', timeout=30_000)


def _web_write(page, method, path, data):
    """Send `data` as JSON to `path` as the signed-in admin, through the web process.

    `occ` cannot stand in for this: APCu is per-process, so a value occ writes
    stays invisible to the web workers until they restart.
    """
    token = page.evaluate("() => document.head.dataset.requesttoken")
    return page.request.fetch(
        f"{BASE}{path}",
        method=method,
        data=json.dumps(data),
        headers={"requesttoken": token, "content-type": "application/json"},
    )


def console_errors(page):
    """Anything the app logged that a person would never see.

    Stacks, not just messages: "Cannot read properties of null" names a symptom
    and could come from anywhere, and a gate that reports only that sends
    somebody guessing. The URL the error came from rides along, because a 401
    from a request the old session had in flight is a different finding than
    one from the page that is failing (#360).
    """
    found = []

    def console(message):
        source = f"{message.text} [{message.location.get('url', '')}]"
        if message.type == "error" and not any(n in source for n in CORE_NOISE):
            found.append(source if message.location.get("url") else message.text)

    page.on("console", console)
    page.on("pageerror", lambda e: found.append((e.stack or str(e))[:2000]))
    return found


# Nextcloud's own noise, not the app's: on a user's first visit the header asks for
# the user status before one exists, gets a 404 and logs it twice. Matched by where it
# came from, so a 404 of the app's own still fails the check.
CORE_NOISE = ("/ocs/v2.php/apps/user_status/api/", "Failed to load user status")


# OpenStreetMap's tile service. Its Tile Usage Policy forbids scraping, and a gate that
# loads real tiles is an automated client of that service on every run, so the gate never
# reaches it: every request to the host is answered here, and anything else addressed to
# openstreetmap.org is refused.
OSM_HOST = re.compile(r"openstreetmap\.org")
OSM_TILE = re.compile(r"^https://tile\.openstreetmap\.org/\d+/\d+/\d+\.png$")

# OSM's land colour and a one-pixel grid in a slightly darker one, so a tile that painted
# has more than one colour and the seams between tiles are visible in a screenshot.
OSM_LAND = (0xF2, 0xEF, 0xE9)
OSM_GRID = (0xD9, 0xD4, 0xCC)


def osm_tile_png():
    """A 256 x 256 PNG tile in OpenStreetMap's land colour, encoded with the standard library."""

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(
        b"\x00"
        + b"".join(
            bytes(OSM_GRID if x == 0 or y == 0 else OSM_LAND) for x in range(256)
        )
        for y in range(256)
    )
    header = struct.pack(">IIBBBBB", 256, 256, 8, 2, 0, 0, 0)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


class OsmTiles(list):
    """The tile requests the mock has answered, oldest first, and how it answers the next.

    `mode` is "ok" (a tile), "down" (503, the way an overloaded or firewalled host fails) or
    "blocked" (403 carrying a tile-shaped image, which is how OpenStreetMap answers a blocked
    client: a browser loads it without an error, so the app cannot tell).
    """

    mode = "ok"
    # URLs addressed to openstreetmap.org that were NOT a bare tile request (a query string,
    # plain http, another path). The app must never send one, and a check that only looked at
    # the answered requests could not see it: the refusal drops them before they are counted.
    refused = None

    def __init__(self):
        super().__init__()
        self.refused = []


def mock_osm(context):
    """Answer OpenStreetMap's tile requests with a generated tile; return the requests seen.

    Playwright runs the LAST registered route that matches, so the refusal goes first and
    the tile answer second. Refusing everything else on the host means a link to the
    copyright page, or a tile URL that stopped matching, fails loudly instead of leaving
    the machine.
    """
    tiles = OsmTiles()
    png = osm_tile_png()

    def answer(route):
        tiles.append(route.request)
        if tiles.mode == "down":
            route.fulfill(status=503, body="")
        else:
            route.fulfill(
                status=403 if tiles.mode == "blocked" else 200,
                content_type="image/png",
                body=png,
                headers={"cache-control": "max-age=3600"},
            )

    def refuse(route):
        tiles.refused.append(route.request.url)
        route.abort()

    context.route(OSM_HOST, refuse)
    context.route(OSM_TILE, answer)

    return tiles


# True once one tile OpenStreetMap's service answered has loaded: a raster tile is an <img>,
# and Leaflet creates the element before the request has come back, so paint is a tile with
# width and not a tile element.
TILE_PAINTED = """() => [...document.querySelectorAll('img.leaflet-tile')].some((tile) =>
    tile.src.startsWith('https://tile.openstreetmap.org/') && tile.complete && tile.naturalWidth > 0)"""


def the_basemap_is_painted(page, failures):
    """OpenStreetMap's tiles draw, credited as the policy asks (ADR-0021).

    A raster tile is an <img> that has loaded, so paint is a tile with width, not a tile
    element: Leaflet creates the element before the request has come back. The basemap is
    one constant in the bundle, so there is no served state to compare it with; what is
    asserted is what a person sees.

    The page asks for tiles from a mock of OpenStreetMap's service, never the real one.
    """
    try:
        page.wait_for_function(TILE_PAINTED, timeout=10_000, polling=500)
    except PlaywrightTimeout:
        failures.append(
            "no tile painted within 10 s — the page asked for tiles the gate's mock did not "
            "answer, or its CSP refused them",
        )

    attribution = page.locator(".leaflet-control-attribution")
    painted = attribution.first.inner_text() if attribution.count() > 0 else ""
    if "OpenStreetMap" not in painted:
        failures.append(
            f"the map credits {painted!r}, which does not name OpenStreetMap"
        )

    if page.get_by_text("No se pudo cargar el fondo de mapa").count() > 0:
        failures.append(
            "the map says «No se pudo cargar el fondo de mapa» over a basemap that painted",
        )

    page.screenshot(path=str(SHOTS / "basemap.png"), full_page=False)


OSM_TILE_PREFIX = "https://tile.openstreetmap.org/"
OSM_BANNER = "No se pudo cargar el fondo de mapa"


def _settled_tile_requests(page, tiles):
    """Reload, wait for a tile to paint and the view to settle, and return the requests since."""
    first = len(tiles)
    _reload_map(page)
    page.wait_for_function(TILE_PAINTED, timeout=10_000, polling=500)
    page.wait_for_timeout(1500)

    return list(tiles[first:])


def the_tiles_follow_the_policy(page, tiles, failures):
    """OpenStreetMap's Tile Usage Policy, asserted on what the browser actually sent (ADR-0021).

    https://operations.osmfoundation.org/policies/tiles/ — the clauses a browser can break:
    the exact HTTPS URL with nothing appended (a cache-busting parameter turns every request
    into an origin hit), a valid Referer (Nextcloud sends `Referrer-Policy: no-referrer`, and
    without an override the tile requests carry none, which is the profile OpenStreetMap
    blocks), and no scan: one screen is at most 54 tiles, so a settled load asking for far
    more is fetching what nobody is looking at. The page may also only be allowed to load
    images from the tile host, and not from `*`.

    The Cache-Control a request carries is NOT asserted: Playwright's routing makes Chromium
    add `no-cache` to every request it intercepts, so that check would fail by construction.
    """
    refused_before = len(tiles.refused)
    try:
        requests = _settled_tile_requests(page, tiles)
    except PlaywrightTimeout:
        failures.append(
            "no tile painted after a reload, so the tile policy could not be checked"
        )
        return

    refused = tiles.refused[refused_before:]
    if refused:
        failures.append(
            f"{len(refused)} request(s) to openstreetmap.org were not a bare https tile request, "
            f"e.g. {refused[0]!r}",
        )

    if not requests:
        failures.append(
            "a settled load asked for no tile, so the tile policy could not be checked"
        )
        return

    odd = [
        r.url for r in requests if "?" in r.url or not r.url.startswith(OSM_TILE_PREFIX)
    ]
    if odd:
        failures.append(
            f"{len(odd)} tile request(s) were not the bare https tile URL, e.g. {odd[0]!r}"
        )

    origin = BASE + "/"
    no_referer = [r.url for r in requests if r.headers.get("referer") != origin]
    if no_referer:
        failures.append(
            f"{len(no_referer)} of {len(requests)} tile requests did not carry Referer {origin!r}, "
            f"e.g. {no_referer[0]!r}",
        )

    if len(requests) > 80:
        failures.append(
            f"a settled load asked for {len(requests)} tiles: one screen needs at most 54, and the "
            f"limit here is 80 to allow for the view settling",
        )

    policy = page.request.get(f"{BASE}/apps/territorio/").headers.get(
        "content-security-policy", ""
    )
    images = re.search(r"img-src ([^;]*)", policy)
    sources = images.group(1).split() if images else []
    if "https://tile.openstreetmap.org" not in sources:
        failures.append(f"the page's img-src {sources} does not name the tile host")
    if {"*", "http:", "https:"} & set(sources):
        failures.append(f"the page's img-src {sources} lets images load from anywhere")


# Where the attribution has to stay readable: the widest desktop, the breakpoint, the width at
# which the navigation and the credit meet, and the two phones. Each with the navigation open and
# collapsed, in both themes. The surfaces are OpenStreetMap's land, water and park colours,
# which are what the credit sits on.
ATTRIBUTION_VIEWPORTS = [(1400, 900), (810, 900), (640, 900), (360, 740), (320, 568)]
OSM_SURFACES = {
    "land": (0xF2, 0xEF, 0xE9),
    "water": (0xAA, 0xD3, 0xDF),
    "park": (0xCD, 0xEB, 0xB0),
}
ATTRIBUTION_LINK = (
    '.leaflet-control-attribution a[href="https://www.openstreetmap.org/copyright"]'
)
ATTRIBUTION_READING = (
    """() => {
    const link = document.querySelector('"""
    + ATTRIBUTION_LINK
    + """')
    if (link === null) return null
    const control = link.closest('.leaflet-control-attribution')
    const r = link.getBoundingClientRect()
    const points = [[r.left + r.width / 2, r.top + r.height / 2], [r.left + 1, r.top + 1],
                    [r.right - 1, r.top + 1], [r.left + 1, r.bottom - 1], [r.right - 1, r.bottom - 1]]
    const covered = points.filter(([x, y]) => {
        const hit = document.elementFromPoint(x, y)
        return !(hit && control.contains(hit))
    }).length
    const filtered = []
    for (let e = link; e && e !== document.documentElement; e = e.parentElement) {
        const c = getComputedStyle(e)
        if (c.filter !== 'none' || Number(c.opacity) < 1 || c.mixBlendMode !== 'normal') {
            filtered.push(e.className || e.tagName)
        }
    }
    const text = getComputedStyle(link)
    return {
        left: r.left, top: r.top, right: r.right, bottom: r.bottom, height: r.height,
        width: innerWidth, viewportHeight: innerHeight, covered, filtered,
        fontSize: parseFloat(text.fontSize), colour: text.color,
        background: getComputedStyle(control).backgroundColor,
        hidden: text.visibility !== 'visible' || text.display === 'none',
    }
}"""
)


def _composite(background, surface):
    """`rgba(r, g, b, a)` laid over an (r, g, b) surface, as an `rgb(r, g, b)` string."""
    numbers = [float(n) for n in re.findall(r"[\d.]+", background)]
    alpha = numbers[3] if len(numbers) > 3 else 1.0
    mixed = [round(alpha * numbers[i] + (1 - alpha) * surface[i]) for i in range(3)]

    return f"rgb({mixed[0]}, {mixed[1]}, {mixed[2]})"


def the_attribution_is_visible(page, failures):
    """The OpenStreetMap credit is on screen, uncovered and readable (Tile Usage Policy).

    The policy: attribution shown clearly, "not hidden beneath UI, behind toggles, or
    off-screen". Below 1024px the navigation is a left-hand overlay and the credit sits
    bottom-right, so on a narrow screen the navigation can cover most of it. Measured on what is rendered: the
    link is inside the viewport, nothing sits over any of five points of it, no ancestor
    dims or filters it, its text is at least 11 px, and it keeps a 4.5:1 contrast over each
    of OpenStreetMap's land, water and park colours. Light and dark theme, five viewports,
    navigation open and collapsed.
    """
    toggle = page.locator(".app-navigation-toggle")
    problems = []
    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        for width, height in ATTRIBUTION_VIEWPORTS:
            page.set_viewport_size({"width": width, "height": height})
            for navigation_state in ("open", "collapsed"):
                if (toggle.get_attribute("aria-expanded") == "true") != (
                    navigation_state == "open"
                ):
                    toggle_navigation(page)
                    page.wait_for_timeout(450)

                where = (
                    f"{width}x{height}, navigation {navigation_state}, {scheme} theme"
                )
                reading = page.evaluate(ATTRIBUTION_READING)
                if reading is None:
                    problems.append(f"{where}: no link to openstreetmap.org/copyright")
                    continue
                if (
                    reading["hidden"]
                    or reading["left"] < 0
                    or reading["top"] < 0
                    or reading["right"] > reading["width"]
                    or reading["bottom"] > reading["viewportHeight"]
                ):
                    problems.append(f"{where}: the credit is hidden or off screen")
                if reading["covered"]:
                    problems.append(
                        f"{where}: something sits over {reading['covered']} of 5 points of the credit"
                    )
                if reading["filtered"]:
                    problems.append(
                        f"{where}: an ancestor filters or dims it: {reading['filtered']}"
                    )
                if reading["fontSize"] < 11:
                    problems.append(
                        f"{where}: the credit is {reading['fontSize']}px, under 11px"
                    )
                for surface, rgb in OSM_SURFACES.items():
                    ratio = _contrast(
                        reading["colour"], _composite(reading["background"], rgb)
                    )
                    if ratio < 4.5:
                        problems.append(
                            f"{where}: contrast {ratio:.2f}:1 over {surface}, under 4.5:1"
                        )
                if width == 360 and navigation_state == "open" and scheme == "light":
                    page.screenshot(
                        path=str(SHOTS / "attribution-360.png"), full_page=False
                    )

    page.emulate_media(color_scheme="no-override")
    page.set_viewport_size({"width": 1400, "height": 900})
    if (toggle.get_attribute("aria-expanded") == "true") is False:
        toggle.click()
        page.wait_for_timeout(450)
    for line in problems[:6]:
        failures.append(line)
    if len(problems) > 6:
        failures.append(f"...and {len(problems) - 6} more attribution problems")


def the_search_flies_without_a_tile_storm(page, tiles, failures):
    """Picking a search result flies the map there without asking for tiles on the way.

    `flyTo` ignores `zoomAnimation: false`, and with Leaflet's defaults it asked for tiles at
    every zoom it passed through: measured 255 requests for a jump from zoom 12 to 17, the
    shape of a scan to anyone watching the tile service. With `updateWhenZooming: false` it
    asks for the destination only (65).
    """
    place = f"Cesfam Rediseño {REDESIGN}"
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector(SEARCH, timeout=15_000)
    page.wait_for_function(TILE_PAINTED, timeout=10_000, polling=500)
    page.wait_for_timeout(1000)
    first = len(tiles)
    titles, problem = _omnibox_pick(page, f"Rediseño {REDESIGN}", place)
    if problem:
        failures.append(f"flying to a search result: {problem} (rows: {titles})")
        return

    page.wait_for_timeout(3500)
    asked = [
        corners
        for corners in (_tile_corners(r.url) for r in tiles[first:])
        if corners is not None
    ]
    if not asked:
        failures.append(
            "flying to a search result asked for no tile, so no flight was measured"
        )
        return

    zooms = sorted({corners[0] for corners in asked})
    if len(asked) > 90:
        failures.append(
            f"flying to a search result asked for {len(asked)} tiles: it needs about one screen "
            f"(at most 54), and the limit here is 90 to allow for the view settling",
        )
    if len(zooms) > 2:
        failures.append(
            f"flying to a search result asked for tiles at zooms {zooms}, not only where it landed"
        )


@contextmanager
def expected_console_errors(errors, status):
    """Forgive the console errors a check causes ON PURPOSE by making a request answer `status`.

    Chromium logs «Failed to load resource: the server responded with a status of 503» for every
    request refused, an axios call the app logs says «status code 503», and this gate fails a run
    on any console error. Only that status, only while the check refuses it, is dropped.
    """
    mark = len(errors)
    try:
        yield
    finally:
        errors[mark:] = [
            line
            for line in errors[mark:]
            if not re.search(rf"status (of|code) {status}", line)
        ]


@contextmanager
def refused_requests(page, errors, url, status, **answer):
    """Answer every request to `url` with `status` (and `answer`) while the block runs."""
    with expected_console_errors(errors, status):
        page.route(url, lambda route: route.fulfill(status=status, **answer))
        try:
            yield
        finally:
            page.unroute(url)


def the_map_survives_its_tiles_failing_and_recovers(page, tiles, errors, failures):
    with expected_console_errors(errors, 503):
        _the_map_survives_its_tiles_failing_and_recovers(page, tiles, failures)


def _the_map_survives_its_tiles_failing_and_recovers(page, tiles, failures):
    """With the tile service down the app still works, asks politely, and recovers on its own.

    ADR-0004: a basemap that fails is a note, never a broken map. Down means 503 to every
    tile. The banner appears, the search still moves the map, and the retries stay inside the
    page's budget of 16 (measured before the budget: 170 requests in 24 seconds from a
    clinic's page against a host that was already refusing it). When the host comes back a
    pan asks for new tiles and the banner clears without a reload.
    """
    banner = page.get_by_text(OSM_BANNER)
    tiles.mode = "down"
    try:
        first = len(tiles)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector(SEARCH, timeout=15_000)
        banner.first.wait_for(timeout=20_000)
    except PlaywrightTimeout:
        failures.append(
            "with the tile service down, the page showed no note that the basemap could not load"
        )
        tiles.mode = "ok"
        return

    # The ladder is 1 s, 4 s and 12 s: wait it out, then count what it cost.
    page.wait_for_timeout(18_000)
    sent = [r.url for r in tiles[first:]]
    retries = len(sent) - len(set(sent))
    if retries > 16:
        failures.append(
            f"with the tile service down the page repeated {retries} tile requests; its budget is 16"
        )

    place = f"Cesfam Rediseño {REDESIGN}"
    titles, problem = _omnibox_pick(page, f"Rediseño {REDESIGN}", place)
    if problem:
        failures.append(
            f"with the tile service down the search stopped working: {problem} (rows: {titles})"
        )

    tiles.mode = "ok"
    page.mouse.move(700, 450)
    page.mouse.down()
    page.mouse.move(300, 450, steps=12)
    page.mouse.up()
    try:
        page.wait_for_function(TILE_PAINTED, timeout=10_000, polling=500)
        banner.first.wait_for(state="hidden", timeout=10_000)
    except PlaywrightTimeout:
        failures.append(
            "when the tile service came back, a pan did not bring the basemap back"
        )

    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector(SEARCH, timeout=15_000)


def the_blocked_basemap_is_invisible_to_the_app(page, tiles, errors, failures):
    with expected_console_errors(errors, 403):
        _the_blocked_basemap_is_invisible_to_the_app(page, tiles, failures)


def _the_blocked_basemap_is_invisible_to_the_app(page, tiles, failures):
    """A block by OpenStreetMap looks like a working map to the app, and this pins that.

    OpenStreetMap answers a blocked client with a 403 that carries an image. A browser loads
    an <img> whatever the status says, so Leaflet fires `tileload`, never `tileerror`: no
    banner, no retry, and a basemap that shows an 'access blocked' picture. The runbook says
    so (ADR-0021); this fails the day that stops being true, which would be the day the app
    could be taught to notice.
    """
    tiles.mode = "blocked"
    try:
        _settled_tile_requests(page, tiles)
    except PlaywrightTimeout:
        failures.append("a 403 that carries an image did not load as a tile")
        tiles.mode = "ok"
        return

    if page.get_by_text(OSM_BANNER).count() > 0:
        failures.append(
            "the app noticed a 403 that carries an image, which the runbook says it cannot: "
            "update the ADR-0021 runbook note before this assertion",
        )

    tiles.mode = "ok"
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector(SEARCH, timeout=15_000)


def the_instance_starts_without_a_comuna(page, failures):
    """Whether the instance is the unprovisioned one the gate assumes; says so when it is not.

    A chosen Comuna opens the map on its extent while the live records' bounds are empty or
    zero-size (ADR-0021), and every check below was written for the map opening on the records
    it seeds. Nothing in the app can unchoose a Comuna, and
    the extent check leaves one chosen, so a second run on the same instance would fail
    somewhere far from the cause. Better to stop here and name it.
    """
    chosen = page.evaluate(
        """() => {
            const element = document.getElementById('initial-state-territorio-comuna')
            return element === null ? null : JSON.parse(atob(element.value)).chosen
        }""",
    )
    if chosen is None:
        failures.append(
            "the page carries no comuna at #initial-state-territorio-comuna"
        )
    elif chosen:
        failures.append(
            "the instance already has a Comuna chosen, which opens the map on its extent while the "
            "live records' bounds are empty or zero-size: start from a clean one with "
            "`make instance-clean && make instance-up`",
        )

    return chosen is False


# Concepción (CUT 08101) and the Comuna extent the app's table holds for it, as
# [[south, west], [north, east]]. Chosen because it is far from Santiago: a map that still
# opened on the old hard-coded view, or on the imported Unidades Vecinales, would be
# looking at the wrong city, and so the check could not pass by luck. The table is
# outward-rounded to 3 decimals, so the check asks only that the view CONTAINS this box's
# centre, never that it equals it.
CONCEPCION = ("08101", "Concepción", (-36.928, -73.092), (-36.764, -72.844))


def _tile_corners(url):
    """The (zoom, west, south, east, north) of an OSM tile URL, or None for any other URL."""
    found = re.search(r"/(\d+)/(\d+)/(\d+)\.png$", url)
    if found is None:
        return None
    z, x, y = (int(group) for group in found.groups())
    n = 2**z

    def lat(row):
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * row / n))))

    return z, x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y)


def _serve_records(route, rewrite):
    """Serve the app's page with its records, base64 JSON in initial state, rewritten."""
    response = route.fetch()
    features = r'(id="initial-state-territorio-features" value=")([^"]*)'
    body = re.sub(
        features,
        lambda found: (
            found[1]
            + base64.b64encode(
                json.dumps(rewrite(json.loads(base64.b64decode(found[2])))).encode()
            ).decode()
        ),
        response.text(),
    )
    route.fulfill(response=response, body=body)


def _serves_no_records(route):
    """The app's page as an install with no live records serves it: `[]`."""
    _serve_records(route, lambda records: [])


def the_map_opens_on_the_comuna_extent(page, tiles, failures):
    """With a Comuna chosen, the map opens on the live records served, else on its extent.

    Asserted on what the browser asked the tile service for, because that is the one
    thing a map that opened in the right place and one that merely looks right cannot
    fake: the tiles at the opening zoom must cover the extent's centre, and that zoom
    must be one that frames a comuna (a view of the whole country, or of one block,
    would both be wrong).

    The comuna is chosen the way an administrator chooses it, through the settings
    endpoint, because that write lands in the web process itself. `occ config:app:set`
    would not: APCu is per-process, so the page would keep
    serving the old value. Nothing can unchoose a Comuna, so this is last in the full run
    and the next run must start from a clean instance, which
    `the_instance_starts_without_a_comuna` insists on.
    """
    cut, name, (south, west), (north, east) = CONCEPCION
    saved = _web_write(
        page, "PUT", "/apps/territorio/settings/comuna", {"cut": cut, "name": name}
    )
    if not saved.ok:
        failures.append(
            f"choosing the comuna {cut} through the settings endpoint answered {saved.status}"
        )
        return

    first = len(tiles)
    page.route("**/apps/territorio/", _serves_no_records, times=1)
    _reload_map(page)
    try:
        page.wait_for_function(TILE_PAINTED, timeout=10_000, polling=500)
    except PlaywrightTimeout:
        failures.append("no tile painted after the page opened with a comuna chosen")
        return
    page.wait_for_timeout(1500)

    opened = [
        corners
        for corners in (_tile_corners(request.url) for request in tiles[first:])
        if corners is not None
    ]
    if not opened:
        failures.append("the page opened with a comuna chosen and asked for no tile")
        return

    zoom = max(corners[0] for corners in opened)
    at_zoom = [corners for corners in opened if corners[0] == zoom]
    covered = (
        min(c[1] for c in at_zoom),
        min(c[2] for c in at_zoom),
        max(c[3] for c in at_zoom),
        max(c[4] for c in at_zoom),
    )
    centre = ((south + north) / 2, (west + east) / 2)

    if not 11 <= zoom <= 15:
        failures.append(
            f"the map opened at zoom {zoom} on {name}, whose extent is "
            f"{north - south:.2f} x {east - west:.2f} degrees: a comuna frames at zoom 11 to 15",
        )
    if not (
        covered[0] <= centre[1] <= covered[2] and covered[1] <= centre[0] <= covered[3]
    ):
        failures.append(
            f"the tiles the map opened on cover lon {covered[0]:.3f}..{covered[2]:.3f}, "
            f"lat {covered[1]:.3f}..{covered[3]:.3f}, which does not contain {name}'s "
            f"centre {centre[1]:.3f}, {centre[0]:.3f}",
        )

    # Served, live records outrank it (#308): read off Leaflet after a zoom in and out.
    create_a_place(page, f"Apertura Sur {RUN}", failures, "-33.54", "-70.59")
    create_a_place(page, f"Apertura Norte {RUN}", failures, "-33.51", "-70.57")
    page.reload(wait_until="domcontentloaded")
    view = _opening_view(page)
    served = _served_bounds(page)
    if not _opens_on(view, served):
        failures.append(f"the map opened on {view}, not on the live records {served}")


# A browser that refuses the app's storage: reading or writing a last extent throws.
STORAGE_REFUSES = f"""
(() => {{
    for (const name of ['getItem', 'setItem']) {{
        const original = Storage.prototype[name]
        Storage.prototype[name] = function (key, ...rest) {{
            if (String(key).startsWith({json.dumps(LAST_EXTENT_KEY)})) {{
                throw new DOMException('refused', 'SecurityError')
            }}
            return original.call(this, key, ...rest)
        }}
    }}
}})()
"""


# A page that sends no last extent and forgets the browser's, so every opening is USER's first.
KEEPS_NO_EXTENT = f"""
(() => {{
    const send = window.fetch
    window.fetch = (url, ...rest) => String(url).endsWith('/last-extent')
        ? Promise.resolve(new Response())
        : send.call(window, url, ...rest)
    localStorage.removeItem({json.dumps(LAST_EXTENT_KEY + USER)})
}})()
"""


def _last_extent_writes(page):
    """The views the server takes as the person's last extent, filled as it answers."""
    kept = []

    def answered(response):
        if response.url.endswith("/last-extent") and response.ok:
            sent = json.loads(response.request.post_data)
            lat, lng = sent["lat"], sent["lng"]
            kept.append(
                {"zoom": sent["zoom"], "south": lat, "north": lat}
                | {"west": lng, "east": lng}
            )

    page.on("response", answered)
    return kept


def _sign_out(page, errors):
    """Sign out through Nextcloud's own menu.

    What the page logs meanwhile is dropped: its change poll may answer 401 as the
    session ends, and Nextcloud's core logs that.
    """
    known = len(errors)
    page.locator("#user-menu button").first.click()
    page.locator('#user-menu a[href*="/logout"]').click()
    page.wait_for_selector("#user", timeout=30_000)
    del errors[known:]


def _change_user(page, user, password):
    """Drop the session and log in as another user, on the same browser's storage.

    The page leaves the app first. Left open without its cookies, its change poll answers
    401, and Nextcloud's core then clears localStorage, every last extent included (#360).
    """
    page.goto("about:blank")
    page.context.clear_cookies()
    log_in(page, user, password)


def _reload_at_once(page, arrow, failures):
    """Move the map and reload while the server still waits for the write; the view left."""
    held = []
    page.route(LAST_EXTENT_WRITE, lambda route: held.append(route))
    left = _move_the_map(page, arrow)
    page.reload(wait_until="domcontentloaded")
    if not _same_view(reopened := _opening_view(page), left):
        failures.append(
            f"reloaded right after a move, the map opened on {reopened}, not on {left}"
        )
    if not held:
        failures.append("the move before the reload was not sent as the page left")
    for route in held:
        route.continue_()
    page.unroute(LAST_EXTENT_WRITE)
    return left


def the_map_reopens_where_each_person_left_it(browser, failures):
    """#308, #440: the map reopens where each person left it, on any computer.

    Two accounts of this run's own take turns on one browser, signing out between them, so
    admin, whom every other check signs in as, keeps no last extent. The other browser
    refuses the app's storage, and at the end the server refuses its write.
    """
    people = {f"vista{n}{RUN}": f"Vista-{RUN}-{uuid.uuid4().hex}" for n in (1, 2)}
    for name, password in people.items():
        added = subprocess.run(
            [*NEXTCLOUD_EXEC, "env", f"OC_PASS={password}", "php", "occ", "user:add"]
            + ["--password-from-env", name],
            capture_output=True,
            timeout=120,
            check=False,
        )
        if added.returncode != 0:
            failures.append(f"occ user:add {name} exited {added.returncode}")
            return
    (one, one_password), (two, two_password) = people.items()

    context = browser.new_context(viewport={"width": 1400, "height": 900})
    mock_osm(context)
    page = context.new_page()
    errors = console_errors(page)
    kept = _last_extent_writes(page)

    log_in(page, one, one_password)
    view, served = _opening_view(page), _served_bounds(page)
    if not _opens_on(view, served):
        failures.append(
            f"{one} first opened on {view}, not on the live records {served}"
        )
    left = _move_the_map(page, "ArrowRight")
    if not settles(page, lambda: kept and _same_view(kept[-1], left)):
        failures.append(f"{one} stopped on {left} and the server was sent {kept}")
    moves = len(_views(page))
    if len(kept) >= moves:
        failures.append(f"{moves} moves of the map sent {len(kept)} writes")
    page.reload(wait_until="domcontentloaded")
    if not _same_view(reopened := _opening_view(page), left):
        failures.append(f"after a reload the map opened on {reopened}, not on {left}")

    _reload_at_once(page, "ArrowLeft", failures)

    # Signed out at once, before the wait after a movement has passed.
    left = _move_the_map(page, "ArrowRight")
    _sign_out(page, errors)

    log_in(page, two, two_password)
    view, served = _opening_view(page), _served_bounds(page)
    if not _opens_on(view, served):
        failures.append(f"{two}, after {one}, opened on {view}, not on {served}")
    # Nothing of this person's is on the server yet.
    _reload_at_once(page, "ArrowRight", failures)
    right = _move_the_map(page, "ArrowRight")
    # Hidden, the page sends at once: sooner than the 3 s a resting map waits.
    try:
        with page.expect_request(LAST_EXTENT_WRITE, timeout=2_000):
            page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
    except PlaywrightTimeout:
        failures.append("a hidden page sent no last extent")
    _sign_out(page, errors)

    log_in(page, one, one_password)
    if not _same_view(reopened := _opening_view(page), left):
        failures.append(
            f"{one}, signed out and in after {two}, opened on {reopened}, not on {left}"
        )
    # The browser keeps a copy of this view while the map moves on another one.
    if not settles(page, lambda: _same_view(kept[-1], left)):
        failures.append(f"{one}, back on {left}, sent {kept[-1]}")

    elsewhere = browser.new_context(viewport={"width": 1400, "height": 900})
    elsewhere.add_init_script(STORAGE_REFUSES)
    mock_osm(elsewhere)
    other = elsewhere.new_page()
    crashes = []
    other.on("pageerror", lambda error: crashes.append(str(error)))
    kept_elsewhere = _last_extent_writes(other)
    log_in(other, one, one_password)
    if not _same_view(reopened := _opening_view(other), left):
        failures.append(f"on another browser {one} opened on {reopened}, not on {left}")
    newer = _move_the_map(other, "ArrowLeft", zoom="out")
    if not settles(
        other, lambda: kept_elsewhere and _same_view(kept_elsewhere[-1], newer)
    ):
        failures.append(f"another browser stopped on {newer} and sent {kept_elsewhere}")

    page.reload(wait_until="domcontentloaded")
    if not _same_view(reopened := _opening_view(page), newer):
        failures.append(
            f"{one}, back from another browser, opened on {reopened}, not on {newer}"
        )

    _change_user(page, two, two_password)
    if not _same_view(reopened := _opening_view(page), right):
        failures.append(
            f"{two}, on the browser {one} left, opened on {reopened}, not on {right}"
        )
    if errors:
        failures.append(f"console errors: {errors[:5]}")
    context.close()

    other.route(LAST_EXTENT_WRITE, lambda route: route.fulfill(status=500, json={}))
    with other.expect_response(LAST_EXTENT_WRITE):
        after = _move_the_map(other, "ArrowRight")
    if (
        not after
        or _same_view(after, newer)
        or crashes
        or other.get_by_role("alert").count()
    ):
        failures.append(
            f"a refused last extent showed: the map went from {newer} to {after}, "
            f"errors {crashes}, {other.get_by_role('alert').count()} notices"
        )
    elsewhere.close()


# What the gate wraps to count the GPS. `navigator.geolocation` is what Leaflet's
# `locate({ watch: true })` subscribes to, and a watch nobody clears is a
# subscription the browser keeps. Installed on the page once, before the app is
# re-entered, so every document from then on carries the counters.
GEOLOCATION_COUNTER = """
(() => {
    const geolocation = navigator.geolocation
    const watch = geolocation.watchPosition.bind(geolocation)
    const clear = geolocation.clearWatch.bind(geolocation)
    window.__territorioGeolocation = { watch: 0, clear: 0, codes: [] }
    geolocation.watchPosition = (onFix, onError, options) => {
        window.__territorioGeolocation.watch += 1
        return watch(onFix, (error) => {
            window.__territorioGeolocation.codes.push(error.code)
            if (onError) onError(error)
        }, options)
    }
    geolocation.clearWatch = (id) => {
        window.__territorioGeolocation.clear += 1
        return clear(id)
    }
})()
"""

# La Florida, inside the comuna the install serves, 30 m: a fix the accuracy
# gate trusts (src/locate.js ACCURACY_LIMIT_M), so a notice after it is a fault.
LOCATION_FIX = {"latitude": -33.5226, "longitude": -70.5985, "accuracy": 30}
# About 4 km south-east: off-screen at zoom 16, with the same trusted 30 m accuracy.
LOCATION_FIX_ELSEWHERE = {**LOCATION_FIX, "latitude": -33.5500, "longitude": -70.5700}
LOCATE_BUTTON = ".territorio-locate a"
LOCATE_NOTICE = '[data-testid="locate-notice"]'
OVERLAY_PATHS = ".leaflet-overlay-pane path"

# What the gate installs to read where the map really went. Leaflet fires
# `moveend` once a move has landed, so the bounds and the zoom at that moment
# are the map's state — not what the control meant to ask for, which is all a
# DOM or a source text can say. On the prototype, because the map is
# TerritorioMap's non-reactive handle and nothing outside the component holds
# it. Evaluated once the page has loaded rather than installed before it like
# GEOLOCATION_COUNTER, because `window.L` only exists once Leaflet's bundle has
# run — and it is the app's own Leaflet, which sets `window.L` to itself.
# Installing it empties the list, so what it holds is every move since. It
# answers whether it could: without `window.L` there is nothing to wrap, and a
# ReferenceError out of page.evaluate would end the whole run rather than fail
# one check.
VIEW_RECORDER = """
(() => {
    if (typeof window.L === 'undefined') {
        return false
    }
    const fire = L.Map.prototype.fire
    window.__territorioViews = []
    L.Map.prototype.fire = function (type, data, propagate) {
        if (type === 'moveend') {
            const bounds = this.getBounds()
            window.__territorioViews.push({
                south: bounds.getSouth(),
                west: bounds.getWest(),
                north: bounds.getNorth(),
                east: bounds.getEast(),
                zoom: this.getZoom(),
            })
        }
        return fire.call(this, type, data, propagate)
    }
    return true
})()
"""


def the_locate_control_can_ask_where_the_person_is(page, errors, failures):
    """«¿Dónde estoy?» is allowed to ask, and lets go when it is refused (FR-2).

    Dead on every Nextcloud 34 page until the fix this measures: core attaches a
    bare FeaturePolicy to every TemplateResponse, and a bare one says
    `geolocation 'none'`, so every click failed with code 1 — permission granted
    or not — before the browser ever asked. Three green suites and this gate
    never saw it: nothing in them rendered a page and read its headers. So the
    header is read HERE, off the document response, after the middleware has had
    its say. The PHPUnit test proves the factory, not the header, and a policy
    value can read correct and block silently (78a94e3) — which is why the
    string is not the end of it.

    Then the effect. Refused: the Spanish notice, and the watch Leaflet started
    is cleared — measured before the fix, two refused clicks left
    `watchPosition` ×2 and `clearWatch` ×0, one live GPS subscription per retry.
    Granted, with a 30 m fix emulated: the button is pressed, the circle and the
    dot are painted (paint, not the button: c8837c7), no notice; and a second
    click stops it cleanly. A second press from kilometres away recentres on
    that watch's first fix (#212). Console errors are read around the clicks,
    so a permissions-policy violation is attributed to this check and not only
    to the blanket line at the end of the run.

    Failed, not skipped, whatever is missing (#141): a `'none'` header, no
    control, no notice — each one is the finding. Runs first, before anything
    pans or draws: each press recentres to zoom 16, and this ends on a
    reload that puts the view back on the live records, the way main() does before
    the cluster checks.
    """
    page.add_init_script(GEOLOCATION_COUNTER)
    response = page.goto(f"{BASE}/apps/territorio/", wait_until="domcontentloaded")
    policy = (
        response.all_headers().get("feature-policy", "") if response is not None else ""
    )
    if "geolocation 'self'" not in policy:
        failures.append(
            f"the app page's Feature-Policy is {policy!r}, not geolocation 'self' — every "
            f"«¿Dónde estoy?» click fails with code 1 before the browser is asked "
            f"(maps-compare research, FR-2)",
        )
        return

    page.wait_for_selector('[data-testid="map-canvas"]', timeout=30_000)
    button = page.locator(LOCATE_BUTTON)
    if not settles(page, lambda: button.count() > 0, timeout=10_000):
        failures.append("the map has no «¿Dónde estoy?» control under the zoom control")
        return

    def gps():
        return page.evaluate("() => window.__territorioGeolocation")

    notice = page.locator(LOCATE_NOTICE)
    paths = page.locator(OVERLAY_PATHS)
    drawn_before = paths.count()
    logged_before = len(errors)

    # Refused first. Nothing has been granted to this context, and Playwright
    # answers an ungranted request the way a person pressing «Bloquear» does:
    # code 1, PERMISSION_DENIED.
    page.context.clear_permissions()
    button.click()
    if not settles(page, lambda: notice.count() > 0, timeout=6_000):
        failures.append("refusing the permission showed no notice at all")
    else:
        text = notice.first.inner_text().strip()
        if "No tenemos permiso para usar tu ubicación" not in text:
            failures.append(
                f"refusing the permission showed {text!r}, not the notice that says where "
                f"the switch is (src/locate.js locateErrorMessage, code 1)",
            )
    if button.get_attribute("aria-pressed") != "false":
        failures.append("the button stays pressed after the permission was refused")

    refused = gps()
    if (refused["watch"], refused["clear"]) != (1, 1):
        failures.append(
            f"after a refused click the GPS is watch {refused['watch']} / clear "
            f"{refused['clear']} (codes {refused['codes']}), not 1 / 1 — the error handler "
            f"left Leaflet's watch alive, and the next click starts a second one on top of it "
            f"(maps-compare research, FR-2)",
        )

    # Granted, with a fix the browser hands over at once.
    page.context.grant_permissions(["geolocation"])
    page.context.set_geolocation(LOCATION_FIX)
    button.click()
    if not settles(page, lambda: paths.count() >= drawn_before + 2, timeout=6_000):
        failures.append(
            f"with the permission granted and a 30 m fix, the overlay pane went from "
            f"{drawn_before} to {paths.count()} paths, not +2 — no accuracy circle and no dot "
            f"were painted",
        )
    if button.get_attribute("aria-pressed") != "true":
        failures.append(
            "the button is not pressed while the map is following a granted fix"
        )
    if notice.count() > 0:
        failures.append(
            f"a 30 m fix, which the accuracy gate trusts, still showed "
            f"{notice.first.inner_text().strip()!r}",
        )
    page.screenshot(path=str(SHOTS / "locate.png"), full_page=False)

    # And off again: the second click is the stop, so the GPS goes quiet.
    button.click()
    if not settles(page, lambda: paths.count() == drawn_before, timeout=6_000):
        failures.append(
            f"stopping left {paths.count() - drawn_before} location path(s) on the map",
        )
    if button.get_attribute("aria-pressed") != "false":
        failures.append(
            "the button stays pressed after the second click, which is the stop"
        )
    stopped = gps()
    if (stopped["watch"], stopped["clear"]) != (2, 2):
        failures.append(
            f"after refuse, follow and stop the GPS is watch {stopped['watch']} / clear "
            f"{stopped['clear']}, not 2 / 2 — a watch survived the stop",
        )

    # Pressed again from kilometres away: the new watch recentres on its own
    # first fix, read off Leaflet's moveend (#212). No `return` on a missing
    # recorder — the reload below must still put the view back.
    if not page.evaluate(VIEW_RECORDER):
        failures.append(
            "the page has no window.L, so nothing could read where a second «¿Dónde estoy?» took the map",
        )
    else:
        page.context.set_geolocation(LOCATION_FIX_ELSEWHERE)
        button.click()

        def recentred():
            view = _last_view(page)
            if view is None:
                return False
            lat, lon = _centre(view)
            return (
                abs(lat - LOCATION_FIX_ELSEWHERE["latitude"]) <= 0.0001
                and abs(lon - LOCATION_FIX_ELSEWHERE["longitude"]) <= 0.0001
            )

        if not settles(page, recentred, timeout=6_000):
            failures.append(
                f"a second «¿Dónde estoy?» from kilometres away left the map on {_last_view(page)}, "
                f"not on {LOCATION_FIX_ELSEWHERE} — only the page's first watch recentres (#212)",
            )
        button.click()
        if not settles(
            page, lambda: button.get_attribute("aria-pressed") == "false", timeout=6_000
        ):
            failures.append("the button stays pressed after stopping the second watch")

    violations = [
        line for line in errors[logged_before:] if "ermissions policy" in line
    ]
    if violations:
        failures.append(
            f"the header grants geolocation 'self' but the browser still refused it: "
            f"{violations[:1]} — the policy value reads correct and blocks (78a94e3)",
        )

    # Back to the neutral context and the comuna view: each press recentred
    # the map to zoom 16, and every check below clicks canvas pixels where the
    # install's own view puts things.
    page.context.clear_permissions()
    _reload_map(page)
    page.wait_for_timeout(1000)


def _views(page):
    return page.evaluate("() => window.__territorioViews")


def _last_view(page):
    views = _views(page)
    return views[-1] if views else None


def _opening_view(page):
    """The view the page opened on, read off Leaflet after a zoom in and out."""
    page.wait_for_selector('[data-testid="map-canvas"]', timeout=30_000)
    if not page.evaluate(VIEW_RECORDER):
        return None
    page.locator(".leaflet-control-zoom-in").click()
    page.locator(".leaflet-control-zoom-out").click()
    settles(page, lambda: len(_views(page)) == 2)
    return _last_view(page)


def _move_the_map(page, arrow, zoom="in"):
    """Zoom, then pan a long keyboard step; the view left. After `_opening_view`."""
    _moved(page, lambda: page.locator(f".leaflet-control-zoom-{zoom}").click())
    page.locator(".leaflet-container").focus()
    _moved(page, lambda: page.keyboard.press(f"Shift+{arrow}"))
    return _last_view(page)


def _same_view(view, left):
    """The same zoom, and a centre within 1 % of the view's width."""
    if not view or not left or view["zoom"] != left["zoom"]:
        return False
    slack = (left["east"] - left["west"]) / 100
    return all(abs(a - b) <= slack for a, b in zip(_centre(view), _centre(left)))


def _opens_on(view, served):
    """Whether a view holds the whole of the live records' bounds."""
    return bool(view and served) and _contains(view, served)


def _bounds_of(geometries):
    """The box around GeoJSON geometries, keyed like a view; None without a position."""
    positions = re.findall(r"\[(-?[\d.]+), (-?[\d.]+)", json.dumps(geometries))
    if not positions:
        return None
    return _extent({"coordinates": [[[float(n) for n in p] for p in positions]]})


def _served_bounds(page):
    """The bounds of the live records the Registry serves, keyed like a view."""
    return _bounds_of(
        [f["geometry"] for f in registry_features(page) if not f["retired"]]
    )


def _centre(view):
    return (view["south"] + view["north"]) / 2, (view["west"] + view["east"]) / 2


def save(page, failures, what):
    """Press Guardar and report what the app said if it refused.

    Without this the gate could only say a record was missing afterwards, which
    is the symptom rather than the reason — and the app already puts the reason
    on screen.
    """
    page.get_by_role("button", name="Guardar").click()
    page.wait_for_timeout(800)

    # In the sidebar only: the map's own notice about an unreachable basemap is a
    # warning too, and it is not the app refusing the record.
    refusal = page.locator(SIDEBAR).locator(
        ".notecard--error, .notecard--warning",
    )
    if refusal.count() > 0:
        failures.append(
            f"saving {what} was refused: {refusal.first.inner_text().strip()}"
        )


def save_a_new_place(page, name, failures, lat=None, lon=None):
    """Type a new Place's name and coordinate and save it; its form and its
    «Guardado» toast stay open. `lat` and `lon` as in create_a_place()."""
    to_list(page)
    start_a_place(page)
    form_field(page, "Nombre").fill(name)
    open_optional_fields(page)
    page.get_by_label("Latitud").fill(lat or f"-33.5{300 + NUDGE}")
    page.get_by_label("Longitud").fill(lon or f"-70.5{300 + NUDGE}")
    save(page, failures, "the Place")


def create_a_place(page, name, failures, lat=None, lon=None):
    """The #2 criterion nobody ever exercised: create a record end to end.

    The coordinate is typed, not clicked. A new Place takes both, a click on the
    map and the fields under «Coordenadas y fuente», and typing is the half that
    does not depend on what happens to be drawn under the cursor. What a click
    does is checked on its own in clicking_places_the_coordinate(), where it is
    the subject rather than a step on the way to something else.

    `lat` and `lon` are typed as given; left out, they are the run's NUDGE spot.
    """
    save_a_new_place(page, name, failures, lat, lon)
    # Closed, so the next check starts with the map at its full width.
    dismiss(page)
    page.wait_for_timeout(400)


LAYERS_BUTTON = ".territorio-capas-control__button"
LAYERS_PANEL = ".territorio-capas-control__panel"


def layer_row(page, label):
    """The «Capas» panel's toggle for one division or Category; the panel has to be open."""
    return (
        page.locator(f"{LAYERS_PANEL} .checkbox-radio-switch")
        .filter(has_text=label)
        .first
    )


def click_layer(page, label):
    """Click a «Capas» toggle's words, as a person does: the row is wider than its label, and its blank end toggles nothing."""
    layer_row(page, label).locator(".checkbox-radio-switch__text").click()


# For `evaluate_all`: each element's [left, top, right, bottom] on the page.
BOXES = "els => els.map((el) => { const b = el.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom] })"


def close_each(page, close):
    """Click `close` until nothing it matches is left. What it closes may also
    leave on its own between the count and the click, so a click that finds
    nothing to press is no failure."""

    def none_left():
        if close.count() == 0:
            return True
        try:
            close.first.click(timeout=1_000)
        except PlaywrightTimeout:
            pass
        return close.count() == 0

    settles(page, none_left, timeout=6_000)


def held_still(page, look):
    """What `look()` returns once two looks in a row agree: a move or an animation has ended."""
    seen = []

    def holds_still():
        seen.append(look())
        return len(seen) > 1 and seen[-1] == seen[-2]

    settles(page, holds_still, timeout=2_000)
    return seen[-1]


def dismiss(page):
    """Leave whatever is open: Escape for a dropdown or a mode, the toasts' close
    buttons (#316), then the sidebar's close button for a record (#314). Esc on its own
    closes a new Place's form while placing (#315)."""
    opened = page.locator(SIDEBAR).count() > 0
    page.keyboard.press("Escape")
    # A toast leaves the page as its close button is clicked, so the next one is first;
    # an undo toast also leaves on its own timer.
    close_each(page, page.get_by_role("alert").get_by_role("button", name=CLOSE))
    close = page.locator(SIDEBAR_CLOSE)
    if close.count() > 0 and close.is_visible():
        # The app also removes the sidebar itself, at once, when its record is
        # Retired (#354): a button that leaves under the click is no failure, and
        # one that stays on the page and takes no click is.
        def clicked_or_gone():
            try:
                close.click(timeout=1_000)
                return True
            except PlaywrightTimeout:
                return close.count() == 0

        if not settles(page, clicked_or_gone, timeout=6_000):
            raise PlaywrightTimeout(
                f"{SIDEBAR_CLOSE} stayed on the page and took no click"
            )
    if opened:
        settles(page, lambda: page.locator(SIDEBAR).count() == 0, timeout=2_000)
        map_holds_still(page)


def map_holds_still(page):
    """The map takes or gives back the sidebar's width on a later frame and keeps
    its centre, so what it draws moves: wait until it is where the last look saw it."""
    drawn = page.locator(f".leaflet-map-pane, {OVERLAY_PATHS}")
    held_still(page, lambda: drawn.evaluate_all(BOXES))


def form_field(page, label):
    """A field of the record form, in the sidebar: the list's «Ordenar» beside it offers «Nombre (A-Z)»."""
    return page.locator(SIDEBAR).get_by_label(label)


def _form_state(page):
    """What the record form held when a step found it missing (#361): the
    sidebar's presence, each section's openness, and what had focus, with the
    alerts and dialogs that could have taken the form away.

    The «Latitud» read timed out twice in CI and never on this box, and the
    timeout crashed the run before _report could record why. The state the
    check could not show now rides in the failure line, so the next occurrence
    names its own cause — the ticket's two hypotheses are already measured
    dead: a closed «Coordenadas y fuente» does not block the read (the wait
    is for attachment, not visibility), and Esc in «Nombre» does not drop the
    form, not even with a focus steal landing inside the press."""
    try:
        return page.evaluate(
            """() => ({
                sidebar: document.querySelectorAll('.app-sidebar').length,
                sections: [...document.querySelectorAll('details.territorio-detail__section')].map(
                    (section) => (section.querySelector('summary')?.textContent || '').slice(0, 24)
                        + (section.hasAttribute('open') ? ' open' : ' closed')
                ),
                active: document.activeElement && document.activeElement.tagName
                    + '.' + String(document.activeElement.className).slice(0, 30),
                alerts: document.querySelectorAll('[role="alert"]').length,
                dialogs: document.querySelectorAll('[role="dialog"]').length,
                hint: [...document.querySelectorAll('span')].some(
                    (span) => span.textContent.includes('ubicar el lugar')),
                draftPins: document.querySelectorAll('.territorio-draft-pin').length,
            })"""
        )
    except PlaywrightError:
        # The page is exactly what failed; a measurement that cannot reach it
        # says so instead of replacing the failure it was measuring.
        return "unmeasured"


def sidebar_retire(page):
    """The open card's «Retirar»: one click retires, with no confirm step (#316)."""
    return page.locator(SIDEBAR).get_by_role("button", name="Retirar", exact=True)


def card_name(page):
    """The open card's name, in the sidebar."""
    return page.locator(CARD_NAME)


def card_names(page, name):
    """Whether the open card is `name`'s."""
    return card_name(page).count() == 1 and card_name(page).inner_text().strip() == name


def card_lines(page):
    """What the open card's Detalles shows of the record, top to bottom: each line's
    icon by its accessible name, and the text beside it (#471)."""
    return page.locator(f"{SIDEBAR} .territorio-detail__place-row").evaluate_all(
        """(rows) => rows.filter((row) => row.checkVisibility()).map((row) => [
            row.querySelector('[role="img"]')?.ariaLabel, row.innerText.trim()])"""
    )


def card_links(page):
    """Where the open card's links go."""
    return page.locator(f"{SIDEBAR} .territorio-detail__place-row a").evaluate_all(
        "(links) => links.map((link) => link.href)"
    )


def _pin_click_state(page):
    """What the map held when a pin click opened no card (#364): each mode's own
    DOM mark, the popups then on the map, and the map container's classes — or
    why they could not be read, because a measurement that throws must not
    replace the failure it was measuring.

    A click that opens no card has two shapes, and the measurement tells them
    apart: the map is in a mode, where the click belongs to the map and not to
    the pin (#196); or the card opened and something closed it. No one DOM mark
    covers the modes, so each is read from what only it draws — placing its hint,
    measuring its line, drawing its hint bar, moving its draggable pin.
    The moving mark is the one that can lie: a redraw that replaces the marker
    leaves its replacement undragged while «Mover» is still armed, so a False
    there does not clear the mode — only an Esc-and-retry does."""
    try:
        return page.evaluate(
            """() => ({
                placing: document.querySelector('.territorio-placing') !== null,
                measuring: document.querySelector('.territorio-measure__line') !== null,
                drawing: document.querySelector('.territorio-drawing') !== null,
                moving: document.querySelector('.leaflet-marker-draggable') !== null,
                popups: [...document.querySelectorAll('.leaflet-popup')].map(
                    (popup) => popup.className
                ),
                card: [...document.querySelectorAll('.app-sidebar-header__mainname')].map((name) =>
                    name.textContent.trim()
                ),
                pins: document.querySelectorAll('.territorio-pin__dot').length,
                container: document.querySelector('.leaflet-container')?.className ?? null,
            })"""
        )
    except PlaywrightError:
        # The page is exactly what failed; a measurement that cannot reach it
        # says so instead of replacing the failure it was measuring.
        return "unmeasured"


def open_card(page, name, when, failures):
    """Click `name`'s pin, the one pin drawn, and wait for its card; whether it
    opened. A click that opens none says what the map held right after it and at
    the deadline (#364) — the popups say whether anything ever opened, the mode
    marks whether the click could ever have opened one — and, when the marks stay
    silent, an Esc-and-retry says whether a mode was on after all."""
    if not _click_a_pin(page, page.locator(PIN), f"{name!r}'s pin {when}", failures):
        return False
    after_click = _pin_click_state(page)
    if not settles(page, lambda: card_names(page, name), timeout=6_000):
        failures.append(
            f"a click on {name!r}'s pin {when} opened no card (#470): "
            f"right after the click {after_click!r}, at the deadline {_pin_click_state(page)!r}"
        )
        _say_whether_a_mode_was_on(page, name, failures)
        return False
    return True


def _say_whether_a_mode_was_on(page, name, failures):
    """Name the moving mode the passive measurement cannot see (#364): a redraw
    can replace the dragged pin while «Mover» is still armed, so the mark reads
    False with the mode on. Leave any mode with Esc and click the same pin again
    — the card opening now says a mode was what the first click hit."""
    page.keyboard.press("Escape")
    if not _click_a_pin(page, page.locator(PIN), f"{name!r}'s pin after Esc", failures):
        return
    opened = settles(page, lambda: card_names(page, name), timeout=6_000)
    failures.append(
        f"the same click after Esc {'opened' if opened else 'did not open'} "
        f"{name!r}'s card: a map mode {'was' if opened else 'was not'} on (#364)"
    )


def _disarm_mover(page):
    """Esc, when a step that gave up left «Mover» armed: a drag that never dropped
    does not end the move, and a pin click while a mode is on belongs to the map,
    not to the pin (#196). Left on, every later pin click of the check reports
    «opened no card» for a cause that step knows (#364); leave it, as a
    person does. The failure that made the step give up is already recorded."""
    page.keyboard.press("Escape")


def toast(page, text):
    """Nextcloud's toasts that say `text` (@nextcloud/dialogs)."""
    return page.get_by_role("alert").filter(has_text=text)


def retired(page, name):
    """Whether the Registry holds `name` Retired; None if it holds no such record."""
    return (registry_feature(page, name) or {}).get("retired")


def open_tab(page, name):
    """The open record's Detalles or Historial tab in the sidebar (#314)."""
    page.locator(SIDEBAR).get_by_role("tab", name=name).click()


def served_history(page, feature_id):
    """One record's Revisions as the Registry serves them, newest first."""
    return page.evaluate(
        """async (id) => {
            const response = await fetch(
                `/index.php/apps/territorio/features/${id}/history`,
                { headers: { requesttoken: window.OC.requestToken } },
            )
            return await response.json()
        }""",
        feature_id,
    )


def to_list(page):
    """The state a check starts from: the map pane, the list in the navigation,
    and no record open in the sidebar."""
    # A dialog left open (an import that was only read, say) swallows every click.
    dialog = page.get_by_role("dialog")
    if dialog.count() > 0:
        dialog.first.get_by_role("button", name=CLOSE).first.click()
        page.wait_for_timeout(300)
    if page.locator(".territorio-fullscreen-view").count() > 0:
        _pane(page, "Mapa")
    dismiss(page)
    if page.locator(NAVIGATION_CLOSED).count() > 0:
        toggle_navigation(page)


# True once the app's layout matches the viewport: the phone layout (#324) follows
# @nextcloud/vue's useIsSmallMobile, set below 512 px on the window's resize event,
# so it lags a resize the page has not handled yet.
PHONE_LAYOUT_MATCHES = (
    "() => !!document.querySelector('.territorio-phone')"
    " === document.documentElement.clientWidth < 512"
)


def toggle_navigation(page):
    """Open or close the navigation with its own toggle, or with ☰ where a
    phone hides the toggle of a closed navigation (#324). Picks the control only once
    the layout matches a viewport just resized."""
    page.wait_for_function(PHONE_LAYOUT_MATCHES)
    toggle = page.locator(".app-navigation-toggle")
    (toggle if toggle.is_visible() else page.locator(MENU)).click()


def _more(page, action, menu="Más"):
    """Choose `action` in one of the map's menus: «Más ⋯» (#311), where Importar, Exportar and
    Imprimir live, or «Agregar ▾» (#315)."""
    page.get_by_role("button", name=menu, exact=True).click()
    page.get_by_role("menuitem", name=action, exact=True).click()


def start_a_place(page):
    """«Agregar ▾» → «Lugar» (#315): placing, with the new Place's form in the sidebar.

    A sidebar that opens takes focus once it has slid in, after the menu hands
    focus back to «Agregar»: wait for that, so no later key or click races it."""
    opened = page.locator(SIDEBAR).count() > 0
    _more(page, "Lugar", menu="Agregar")
    if not opened:
        page.locator(f"{SIDEBAR}:focus-within").wait_for()


def start_drawing(page, kind="Área"):
    """«Agregar ▾» → «Área» or «Línea» (#319): drawing, with its hint bar up."""
    # A menu still fading out swallows the next click on «Agregar»: wait for it to leave.
    items = page.get_by_role("menuitem")
    settles(page, lambda: items.count() == 0)
    _more(page, kind, menu="Agregar")
    page.locator(DRAWING_BAR).wait_for()
    settles(page, lambda: items.count() == 0)


def drawing(page):
    """Whether the map is drawing: the hint bar is up."""
    return page.locator(DRAWING_BAR).count() > 0


def draw_button(page, name):
    """One of the hint bar's buttons."""
    return page.locator(DRAWING_BAR).get_by_role("button", name=name, exact=True)


def run(check, page, *args, **kwargs):
    """One check, from the list."""
    to_list(page)
    return check(page, *args, **kwargs)


def open_optional_fields(page):
    """Unfold the form's «Coordenadas y fuente», for the checks that type a coordinate."""
    section = page.locator(FOLDED)
    if section.count() and section.get_attribute("open") is None:
        section.locator("summary").click()


def edit(page):
    """Open the open record's form: the sidebar's «Editar», if that is what is shown."""
    button = page.locator(SIDEBAR).get_by_role("button", name="Editar", exact=True)
    if button.count() > 0 and button.first.is_visible():
        button.first.click()
        page.wait_for_timeout(300)


def largest(shapes):
    """The biggest of several matching shapes: a stroke colour can also be a 5px vertex mark."""
    areas = shapes.evaluate_all(
        "els => els.map((el) => { const b = el.getBoundingClientRect(); return b.width * b.height })",
    )

    return shapes.nth(areas.index(max(areas)))


def rows_holding(page, text):
    """The list's rows that hold `text`. The search box leaves the list alone (#303),
    so a check finds its record among the Features in view (#313) that Capas lets through."""
    return page.locator(ROWS).filter(has_text=text)


def open_row(page, text):
    """Open the first list row holding `text` as a form."""
    bring_into_the_list(page, text)
    rows_holding(page, text).first.click()
    settles(page, lambda: page.locator(SIDEBAR).count() > 0)
    edit(page)


def open_capas(page):
    """The taxonomy editor, in the drawer «Capas» › «Editar categorías» opens: open the drawer, then the editor."""
    if page.locator(".territorio-taxonomy-drawer").count() == 0:
        if page.locator(LAYERS_BUTTON).count() == 0:
            _pane(page, "Mapa")
        page.locator(LAYERS_BUTTON).click()
        page.get_by_role("button", name="Editar categorías").click()
        page.wait_for_selector(".territorio-capas", timeout=5_000)
    if not page.locator(".territorio-capas").evaluate("node => node.open"):
        page.locator(".territorio-capas__summary").click()
        page.wait_for_timeout(300)
    # Renaming, adding and removing are behind «Editar capas»; the checks below do all three.
    edit_layers = page.locator(".territorio-capas__edit")
    if edit_layers.get_attribute("aria-pressed") != "true":
        edit_layers.click()
        page.wait_for_timeout(300)


def capas_shot(page, path):
    """A picture of the Capas panel, which is only on the page while its drawer is open."""
    open_capas(page)
    page.locator(".territorio-capas").screenshot(path=path)


def run_in_capas(check, page, *args):
    """One check of the Capas panel, from the list, with the panel open."""
    to_list(page)
    open_capas(page)
    return check(page, *args)


@contextmanager
def map_pane(page):
    """The map pane for the duration: «Capas» exists nowhere else. Puts the pane back."""
    active = page.locator(PANE_ACTIVE).inner_text().strip()
    if active != "Mapa":
        _pane(page, "Mapa")
    try:
        yield
    finally:
        if active != "Mapa":
            _pane(page, active)


def toggle_layer(page, label):
    """Tick or untick one of the «Capas» toggles, then close the panel."""
    with map_pane(page):
        page.locator(LAYERS_BUTTON).click()
        click_layer(page, label)
        page.locator(LAYERS_BUTTON).click()
        page.wait_for_timeout(400)


def division_is_shown(page, label):
    """Whether «Capas» has a toggle for the division and it is ticked."""
    with map_pane(page):
        page.locator(LAYERS_BUTTON).click()
        row = layer_row(page, label).locator("input[type=checkbox]")
        shown = row.count() > 0 and row.is_checked()
        page.locator(LAYERS_BUTTON).click()

    return shown


def hide_divisions(page):
    """Take the drawn boundaries off the map, and say which ones were on.

    Geoman snaps new vertices to what is already drawn, and a click that misses
    selects whatever is under it — so with a comuna's Unidades Vecinales and a
    run's Sectores on screen, drawing is a coin toss. Hiding them is what a
    person drawing a boundary does anyway, through the app's own Capas toggles.

    This has to happen per draw, not once at start-up. A View is per-session and
    nothing persists it, so every one of this file's ten reloads brings the
    cadastre straight back — which is why hiding once protected only the first
    draw and every later one was drawing into a full map (issue #56).
    """
    hidden = []
    for label in ("Sector", "Unidad Vecinal"):
        if division_is_shown(page, label):
            toggle_layer(page, label)
            hidden.append(label)

    return hidden


def show_divisions(page, labels):
    """Put back exactly what hide_divisions took away."""
    for label in labels:
        if not division_is_shown(page, label):
            toggle_layer(page, label)


def draw_a_sector(page, name, failures, colour="#16a34a", save_it=True):
    """The #10 criterion: draw a polygon, name it, colour it, save it.

    `save_it=False` leaves the draft open. That is the only way to reach a Sector
    before its first save, and every other check here opens an already-saved one —
    which is exactly why #48 survived eight slices.

    Returns whether a Sector was actually drawn. A caller that goes on regardless
    operates on whatever the sidebar happens to hold, which is the mistake #53
    was: say so in the return value rather than only in `failures`.
    """
    # Drawn on empty ground: see hide_divisions() for why, and why once at
    # start-up was not enough. Restored in the `finally` below, because every
    # check after this one reads a list that Capas filters.
    centre_on_the_runs_places(page, failures)
    hidden = hide_divisions(page)
    try:
        return _draw(page, name, failures, colour, save_it)
    finally:
        show_divisions(page, hidden)


def centre_on_the_runs_places(page, failures):
    """Fly the map to this run's Places through the search box, as a person would.

    The list holds the Features in view (#313): a record placed by clicking away from
    the run's Places would leave the list at every zoom that shows them.
    """
    place = f"Plaza del Navegador {RUN}"
    titles, problem = _omnibox_pick(page, place, place)
    if problem:
        failures.append(
            f"the map could not fly to {place!r}: {problem} (offered {titles})"
        )
    dismiss(page)
    page.locator(SEARCH).fill("")


def clear_ground(page, canvas):
    """Where the ring's first corner goes: the first spot, from NUDGE's, with every corner clear.

    The run's own pins sit at NUDGE-derived coordinates too, so a ring at a fixed
    offset from NUDGE can put a corner on their cluster bubble, and a click on a
    cluster bubble zooms the map instead of placing a vertex (#294). A corner is
    clear when it is more than SNAP_DISTANCE from every pin, cluster bubble and
    map control. Spots further right, then further down, are tried in 30 px
    steps; with none clear, the NUDGE spot is returned.
    """
    box = canvas.bounding_box()
    blockers = page.locator(f"{MARKERS}, .leaflet-control").evaluate_all(
        BOXES,
    )

    def clear(x, y):
        x, y = box["x"] + x, box["y"] + y
        return all(
            x < left - SNAP_DISTANCE
            or x > right + SNAP_DISTANCE
            or y < top - SNAP_DISTANCE
            or y > bottom + SNAP_DISTANCE
            for left, top, right, bottom in blockers
        )

    start = (MAP_CLEAR["x"] + NUDGE, MAP_CLEAR["y"] + (NUDGE % 60))
    width, height = max(dx for dx, _ in DRAW_CORNERS), max(dy for _, dy in DRAW_CORNERS)
    spots = (
        (left, top)
        for top in range(start[1], int(box["height"]) - height, 30)
        for left in range(start[0], int(box["width"]) - width, 30)
    )
    return next(
        (
            (left, top)
            for left, top in spots
            if all(clear(left + dx, top + dy) for dx, dy in DRAW_CORNERS)
        ),
        start,
    )


def clear_ground_returns_the_nudge_spot_when_no_spot_is_clear(page, failures):
    """With no clear spot on the scanned grid, clear_ground() returns the NUDGE spot.

    A fixed `.leaflet-control` over the whole map canvas puts every corner of
    every scanned spot inside a blocker.
    """
    canvas = page.locator('[data-testid="map-canvas"]')
    cover = page.evaluate_handle(
        """(box) => {
            const cover = document.createElement('div')
            cover.className = 'leaflet-control'
            cover.style.position = 'fixed'
            cover.style.left = `${box.x}px`
            cover.style.top = `${box.y}px`
            cover.style.width = `${box.width}px`
            cover.style.height = `${box.height}px`
            return document.body.appendChild(cover)
        }""",
        canvas.bounding_box(),
    )
    try:
        spot = clear_ground(page, canvas)
    finally:
        cover.evaluate("(cover) => cover.remove()")
    nudge_spot = (MAP_CLEAR["x"] + NUDGE, MAP_CLEAR["y"] + (NUDGE % 60))
    if spot != nudge_spot:
        failures.append(
            f"with a .leaflet-control over the whole map canvas, clear_ground() returned "
            f"{spot}, not the NUDGE spot {nudge_spot}",
        )


def _draw(page, name, failures, colour, save_it):
    """The draw itself, with the boundaries already off the map."""
    canvas = page.locator('[data-testid="map-canvas"]')
    # Read before the draw is armed: Geoman's cursor icon matches MARKERS too.
    left, top = clear_ground(page, canvas)
    start_drawing(page)

    # The first vertex again closes the ring: with no Geoman toolbar there is no
    # Finalizar. The same pixel hits the same marker, so it is no coin toss.
    for dx, dy in DRAW_CORNERS + DRAW_CORNERS[:1]:
        canvas.click(position={"x": left + dx, "y": top + dy})

    # The sidebar for a Sector carries a colour input and no coordinate fields.
    # Waiting for it here turns "the polygon never became a draft" into a sentence
    # instead of a timeout thirty seconds later on an unrelated locator.
    #
    # Measured 2026-08-11, before the boundaries were taken off the map: the
    # draw missed three runs in five, and then every run once the map filled up.
    # It is the clicks that are fragile, not the app.
    try:
        page.locator(SIDEBAR).get_by_label("Subcategoría", exact=True).wait_for(
            timeout=5_000
        )
    except PlaywrightTimeout:
        failures.append("drawing the polygon did not open a draft")
        return False
    if not _pick(page, "Subcategoría", "Sector", failures, "the drawn Area"):
        return False
    try:
        page.wait_for_selector('input[type="color"]', timeout=5_000)
    except PlaywrightTimeout:
        failures.append("filing the drawn Area under «Sector» offered no colour")
        return False

    # The colour input does NOT prove a Sector was drawn. A Unidad Vecinal is a
    # territorial division and carries one too, so when the draw did not take, a
    # canvas click selected a cadastre boundary and this typed a name and colour
    # straight into it — three were renamed that way before anyone noticed
    # (issue #53). A history section is the tell: it renders only for a record
    # that already exists, and a Sector drawn a moment ago has none.
    if page.locator(".territorio-history").count() > 0:
        failures.append(
            "the draw did not take: the sidebar holds an existing record, not a new Sector — "
            f"refusing to rename {form_field(page, 'Nombre').input_value().strip()!r}",
        )
        dismiss(page)
        page.wait_for_timeout(400)
        return False

    # A new record is editable without «Editar»: the map has only App's word for
    # it, so a Sector drawn a moment ago must already have its handles (#195).
    if page.locator(VERTEX_HANDLES).count() == 0:
        failures.append("a Sector drawn a moment ago has no draggable vertices (#195)")

    form_field(page, "Nombre").fill(name)
    # The colour input is native, so set it directly — a colour picker cannot be
    # driven by clicking.
    page.locator('input[type="color"]').fill(colour)
    if save_it:
        save(page, failures, "the Sector")
    return True


def a_sector_takes_its_limit_as_text(page, errors, failures):
    """#306: a Sector's form offers «Límite» as a text field and no picker.
    #320: it takes the registered population and its date, which the card and Análisis show.
    #472: with its colour, they come right after «Nombre».

    A refused save keeps what was typed; the Registry, not the screen, says what was stored.
    """
    name, limit = f"Sector a mano {RUN}", "Av. Santa Amalia, Perú, José Miguel Carrera"
    if not draw_a_sector(page, name, failures, save_it=False):
        return

    field = page.get_by_label("Límite")
    if not settles(page, lambda: field.count() > 0, timeout=5_000):
        failures.append("a new Sector's form has no «Límite» field (#306)")
        return
    for picker in ("Buscar una calle", "Generar el polígono"):
        if page.get_by_text(picker).count() > 0:
            failures.append(f"a new Sector's form still offers {picker!r} (#306)")
    field.fill(limit)
    population = form_field(page, "Población inscrita")
    counted_on = page.locator(SIDEBAR).get_by_label("Al", exact=True)
    if not settles(page, lambda: population.count() > 0, timeout=5_000):
        failures.append("a new Sector's form has no «Población inscrita» field (#320)")
        return
    _fields_in_order(
        page,
        (
            "Subcategoría",
            "Nombre",
            "Color",
            "Límite",
            "Población inscrita",
            "Al",
            *EVERYDAY_FIELDS,
        ),
        failures,
    )
    if page.locator(SIDEBAR).get_by_text("Arrastra un punto medio").count() > 0:
        failures.append("a new Sector's form still explains reshaping (#472)")
    population.fill("12430")
    counted_on.fill("2026-08-31")

    refused = "Rechazado por la prueba."
    with refused_requests(
        page, errors, "**/apps/territorio/features", 422, json={"message": refused}
    ):
        page.get_by_role("button", name="Guardar").click()
        if not settles(
            page, lambda: page.get_by_text(refused).count() > 0, timeout=5_000
        ):
            failures.append("a refused save of a Sector said nothing (#306)")
    if field.input_value() != limit:
        failures.append(
            f"a refused save left «Límite» at {field.input_value()!r} (#306)"
        )

    if (population.input_value(), counted_on.input_value()) != ("12430", "2026-08-31"):
        failures.append("a refused save lost the population or its date (#320)")

    save(page, failures, "the hand-drawn Sector")
    if not settles(
        page, lambda: (registry_feature(page, name) or {}).get("limit") == limit
    ):
        stored = (registry_feature(page, name) or {}).get("limit")
        failures.append(f"the Registry holds {name!r}'s Limit as {stored!r} (#306)")
    stored = registry_feature(page, name) or {}
    if (stored.get("population"), stored.get("populationDate")) != (
        12430,
        "2026-08-31",
    ):
        failures.append(
            f"the Registry holds {name!r}'s population as {stored!r} (#320)"
        )
    if stored.get("colour") != "#16a34a":
        failures.append(
            f"the Registry holds {name!r}'s colour as {stored.get('colour')!r} (#472)"
        )
    people = "12.430 personas inscritas · al 31-08-2026"

    def sector_lines():
        # The ring is drawn in pixels, so the map's zoom decides its surface and unit.
        return [
            [label, bool(_measured(f"{label}: {text}", label, AREA_UNITS))]
            if label == "Superficie"
            else [label, text]
            for label, text in card_lines(page)
        ]

    wanted = [["Superficie", True], ["Límite", limit], ["Población inscrita", people]]
    if not settles(page, lambda: sector_lines() == wanted, timeout=5_000):
        failures.append(
            f"the saved Sector's card shows {card_lines(page)}, not {wanted} (#471)"
        )

    dismiss(page)
    _pane(page, "Análisis")
    if not settles(
        page, lambda: _compared_sectors(page).get(name, [None])[0] == "12.430"
    ):
        failures.append(
            f"Análisis does not show {name!r}'s 12.430 people: {_compared_sectors(page)} (#320)"
        )
    _pane(page, "Mapa")

    dismiss(page)


def a_save_that_lands_after_leaving_the_record_still_lists_it(page, failures):
    """#198: a new record left for the list while its POST is in flight is listed.

    `save()` applied the response to whichever draft was open when it arrived, and
    after the sidebar closes none is. Reading its picks threw, the catch called a
    save the server had accepted «No se pudo guardar», and the record stayed out of
    the list until the next poll, so people saved it again and made a duplicate.

    The change feed is held too: a poll is the only other path that lists the
    record, and one landing in the window would turn the bug green on some runs.
    """
    name = f"Guardado tardío {RUN}"
    start_a_place(page)
    form_field(page, "Nombre").fill(name)
    # Clear of this run's other typed records: create_a_place and the Cúmulo
    # pins sit at 300, the export pair at 600 and 700.
    open_optional_fields(page)
    page.get_by_label("Latitud").fill(f"-33.5{800 + NUDGE}")
    page.get_by_label("Longitud").fill(f"-70.5{800 + NUDGE}")

    with (
        hold(page, CHANGES_READ, "GET"),
        hold(page, "**/apps/territorio/features", "POST") as (posts, release),
    ):
        page.get_by_role("button", name="Guardar").click()
        if not settles(page, lambda: len(posts) == 1, timeout=5_000):
            failures.append("«Guardar» on a new record sent no POST to hold (#198)")
            dismiss(page)
            return

        dismiss(page)
        # Absent first, or the row read below proves nothing about the response.
        if not settles(
            page, lambda: rows_holding(page, name).count() == 0, timeout=2_000
        ):
            failures.append(f"{name!r} was listed before its POST was answered (#198)")
        with page.expect_response(
            lambda response: (
                response.request.method == "POST"
                and response.url.endswith("/apps/territorio/features")
            ),
        ):
            release()

        # The change feed is still held, so only the POST's answer can list it.
        if not bring_into_the_list(page, name):
            failures.append(
                f"{name!r} saved after its record was left is not in the list (#198)"
            )
        if page.get_by_text("No se pudo guardar").count() > 0:
            failures.append(
                "a save that succeeded after its record was left reported an error (#198)"
            )

    saved = [
        feature for feature in registry_features(page) if feature.get("name") == name
    ]
    if len(saved) != 1:
        failures.append(
            f"the Registry holds {len(saved)} records named {name!r}, expected 1 (#198)"
        )


def a_save_that_lands_on_another_record_leaves_it_alone(page, failures):
    """#198: Sector A's PUT landing while Sector B is open leaves B on screen.

    The response rebuilt the open draft from A whatever was open: the panel jumped
    back to A. Misses: the Registry assertion is green on the old code too; the
    jump back to A is what was red.
    """
    a, b = f"Sector a mano {RUN}", f"Sector Navegador {RUN}"
    sector_a, sector_b = registry_feature(page, a), registry_feature(page, b)
    if sector_a is None or sector_b is None:
        failures.append(
            f"{a!r} or {b!r} is not in the Registry, so #198's second check did not run"
        )
        return

    open_row(page, a)
    page.wait_for_timeout(800)

    with hold(page, feature_route(sector_a["id"]), "PUT") as (
        puts,
        release,
    ):
        page.get_by_role("button", name="Guardar").click()
        if not settles(page, lambda: len(puts) == 1, timeout=5_000):
            failures.append(f"«Guardar» on {a!r} sent no PUT to hold (#198)")
            dismiss(page)
            return

        dismiss(page)
        open_row(page, b)
        page.wait_for_timeout(1200)

        with page.expect_response(
            lambda response: (
                response.request.method == "PUT"
                and response.url.endswith(f"/apps/territorio/features/{sector_a['id']}")
            ),
        ):
            release()
        page.wait_for_timeout(600)

    field = form_field(page, "Nombre")
    shown = field.input_value() if field.count() > 0 else None
    if shown != b:
        failures.append(
            f"{a!r}'s save landing while {b!r} was open left «Nombre» at {shown!r} (#198)"
        )

    stored = (registry_feature(page, a) or {}).get("limit")
    if stored != sector_a.get("limit"):
        failures.append(
            f"{a!r}'s Limit is not its own after the late save: {stored} (#198)"
        )

    dismiss(page)


def clicking_places_the_coordinate(page, failures):
    """A click on the map belongs to the draft that is waiting for a coordinate.

    The regression this exists for: once a comuna's Unidades Vecinales are
    imported they tile the whole view, so a click landed on a boundary and
    selected it — the draft was replaced and the next save edited the cadastre.
    One Unidad Vecinal was renamed that way before this was fixed.
    """
    start_a_place(page)
    form_field(page, "Nombre").fill(f"Prueba de clic {RUN}")

    page.locator('[data-testid="map-canvas"]').click(
        position={"x": MAP_CLEAR["x"] + 100, "y": 300}
    )
    page.wait_for_timeout(400)

    if page.get_by_label("Latitud").input_value().strip() == "":
        failures.append("clicking the map did not fill the open draft's coordinate")
    if form_field(page, "Nombre").input_value() != f"Prueba de clic {RUN}":
        failures.append("clicking the map replaced the open draft with another record")

    # Nothing is saved: this is about where the click went, and leaving a record
    # behind for it would only be more to tidy.
    dismiss(page)
    page.wait_for_timeout(400)

    _a_pin_click_is_a_map_click_while_placing(page, failures)

    # And only a draft that IS waiting (#194). A saved Place has no geometry in
    # its draft either — its coordinate is in lat/lon — so with its read-only card
    # open every map click quietly rewrote that coordinate, and the next «Editar»
    # + «Guardar» moved the record and had its Sector and Unidad Vecinal
    # re-derived (ADR-0008). Asserted on the Registry, which is where that lands.
    name = f"Prueba lectura {RUN}"
    create_a_place(page, name, failures)
    before = registry_feature(page, name)
    if before is None:
        failures.append(
            f"{name!r} was not saved, so the read-only card click check could not run"
        )
        return

    def read_only():
        editar = page.get_by_role("button", name="Editar", exact=True)
        return (
            editar.count() > 0
            and editar.first.is_visible()
            and page.get_by_label("Latitud").count() == 0
        )

    def coordinate():
        return float(page.get_by_label("Latitud").input_value()), float(
            page.get_by_label("Longitud").input_value()
        )

    def reopen():
        """Open the Place from the search box."""
        return _omnibox_pick(page, name, name)

    lon0, lat0 = before["geometry"]["coordinates"]
    canvas = page.locator('[data-testid="map-canvas"]')
    # Before any record is open: only the pins are left under the click.
    hidden = hide_divisions(page)
    try:
        # From the search box, not the list: a row opens the form.
        titles, problem = reopen()
        if problem:
            failures.append(
                f"{name!r} could not be reopened: {problem} (offered {titles})"
            )
            return
        if not read_only():
            failures.append(
                f"{name!r} reopened from the search box did not show its read-only card"
            )
            return

        canvas.click(position=MAP_CLEAR)
        page.wait_for_timeout(400)
        edit(page)
        lat, lon = coordinate()
        if abs(lat - lat0) > 1e-7 or abs(lon - lon0) > 1e-7:
            failures.append(
                f"a map click with {name!r}'s read-only card open moved its form from "
                f"{lat0}, {lon0} to {lat}, {lon} (#194)",
            )

        save(page, failures, f"{name!r} with no change typed")
        after = registry_feature(page, name) or {}
        for what, was, now in (
            (
                "coordinate",
                before["geometry"]["coordinates"],
                (after.get("geometry") or {}).get("coordinates"),
            ),
            ("Sector", before["sectorId"], after.get("sectorId")),
            ("Unidad Vecinal", before["unidadVecinalId"], after.get("unidadVecinalId")),
        ):
            if now != was:
                failures.append(
                    f"«Editar» + «Guardar» with no change typed moved {name!r}'s {what} "
                    f"from {was!r} to {now!r} (#194)",
                )

        # Under «Editar» again a click places it, and with the divisions back on the
        # map: no Sector or Unidad Vecinal may take the click.
        edit(page)
        show_divisions(page, hidden)
        canvas.click(position={"x": MAP_CLEAR["x"] + 100, "y": 300})
        page.wait_for_timeout(400)
        field = form_field(page, "Nombre")
        if field.count() == 0 or field.input_value() != name:
            failures.append(
                f"a map click after «Editar» on {name!r} did not stay with its form"
            )
        else:
            lat, lon = coordinate()
            if abs(lat - lat0) <= 1e-7 or abs(lon - lon0) <= 1e-7:
                failures.append(
                    f"a map click after «Editar» on {name!r} did not fill «Latitud»/«Longitud»"
                )
        dismiss(page)

        # Closed and reopened, the card is read-only again, and a click on a Sector
        # opens it exactly as with no record open.
        titles, problem = reopen()
        if problem:
            failures.append(
                f"{name!r} could not be reopened: {problem} (offered {titles})"
            )
            return
        if not read_only():
            failures.append(f"{name!r} reopened after an edit still showed its form")
            return

        # The search box flew to the Place at zoom 17, where this run's Sector is off
        # screen (Leaflet leaves it an empty path). Zoomed out far enough to show it,
        # the run's pins cluster on it, so a person zooms out until it shows, then
        # zooms in on it with the wheel, which keeps it under the pointer, until a
        # point of it is clear of what is drawn over it.
        shape = page.locator('.leaflet-overlay-pane path[stroke="#16a34a"]')

        def middle_on_the_map():
            """The Sector's middle, while it is on the pane clear of the topbar
            (MAP_CLEAR), the zoom buttons and the credit; else None."""
            box = largest(shape).bounding_box() if shape.count() > 0 else None
            if not box or box["width"] < 1:
                return None
            pane = page.locator(MAP_PANE).bounding_box()
            x, y = middle_of(box)
            if (
                pane["x"] <= x <= pane["x"] + pane["width"] - 60
                and MAP_CLEAR["y"] <= y <= pane["y"] + pane["height"] - 40
            ):
                return x, y
            return None

        def clear_spot():
            """A point the Sector itself receives, not a pin or a control drawn over it."""
            if shape.count() == 0:
                return None
            return largest(shape).evaluate(
                """(el) => {
                const b = el.getBoundingClientRect()
                for (let i = 1; i < 8; i++) for (let j = 1; j < 8; j++) {
                    const x = b.left + (b.width * i) / 8, y = b.top + (b.height * j) / 8
                    if (document.elementFromPoint(x, y) === el) return { x, y }
                }
                return null
            }"""
            )

        spot = clear_spot()
        for _ in range(15):
            if spot is not None:
                break
            middle = middle_on_the_map()
            if middle is None:
                page.locator(".leaflet-control-zoom-out").click()
            else:
                page.mouse.move(*middle)
                page.mouse.wheel(0, -100)
            page.wait_for_timeout(600)
            spot = clear_spot()
        if spot is None:
            failures.append(
                f"no point of Sector Navegador {RUN} is clear of what is drawn over it"
            )
            page.screenshot(
                path=str(SHOTS / "read-only-card-sector-click.png"), full_page=False
            )
            return
        page.mouse.click(spot["x"], spot["y"])
        title = card_name(page)

        def shown():
            return title.first.inner_text().strip() if title.count() > 0 else None

        if not settles(page, lambda: shown() not in (None, name), timeout=6_000):
            failures.append(
                f"a click inside Sector Navegador {RUN} with {name!r}'s read-only card open "
                f"did not open it: the sidebar shows {shown()!r} (#194)",
            )
        dismiss(page)
    finally:
        show_divisions(page, hidden)
        retire_the_runs_record(page, name)


def _a_click_opens(page, point, name, when, failures):
    """Click a point on the map and say whether it opened the named record, with
    «Editar» and «Retirar» on its card (#316)."""
    page.mouse.click(*point)
    for label in ("Editar", "Retirar"):
        button = page.locator(SIDEBAR).get_by_role("button", name=label, exact=True)
        if not settles(page, lambda button=button: button.count() == 1, timeout=6_000):
            failures.append(f"the card of {name!r} {when} lacks «{label}» (#316)")
    if not settles(
        page, lambda: page.locator(".territorio-history").count() > 0, timeout=6_000
    ):
        failures.append(f"a click on {name!r} {when} opened nothing")
        return

    edit(page)
    opened = form_field(page, "Nombre").input_value().strip()
    if opened != name:
        failures.append(f"a click on {name!r} {when} opened {opened!r}")
    dismiss(page)


def a_click_inside_a_sector_while_drawing_is_a_vertex(page, failures):
    """#197: while «Área» is drawing, a click inside another Sector is a vertex.

    Snapping draws the cursor on the shared edge while the pointer is still inside
    the neighbour's fill, so that is where a person clicks. The Sector's own click
    handler stopped that click and opened the neighbour, and no vertex was placed.

    A is the only shape on the map: `_draw` draws every Sector of this run in the
    same rectangle, and the search box filters out those, the pins and the
    Unidades Vecinales together. Both Sectores are retired on the way out, as
    every Sector a run draws is (`retire_the_runs_record`).
    """
    a = f"Sector Arce {RUN}"
    b = f"Sector Boldo {RUN}"
    if not draw_a_sector(page, a, failures):
        return
    dismiss(page)

    handles = page.locator(f"{VERTEX_HANDLES}:not(.cursor-marker)")
    try:
        # Read before arming: Geoman adds its own working path to the overlay pane.
        path = _only_shape(page, a).first
        box = path.bounding_box()
        stroke = path.evaluate(
            "(element) => parseFloat(getComputedStyle(element).strokeWidth)"
        )
        edge_x = box["x"] + box["width"] - stroke / 2
        mid_y = box["y"] + box["height"] / 2

        start_drawing(page)
        page.wait_for_timeout(300)
        if handles.count() != 0:
            failures.append(
                f"{handles.count()} vertices on the map before drawing began, so none could be counted"
            )
            return

        # Inside A's fill, 10 px in from its right edge and clear of its corners:
        # within the snap distance, so the vertex lands ON the edge.
        page.mouse.click(edge_x - 10, mid_y)
        page.wait_for_timeout(400)
        found = []
        if handles.count() != 1:
            found.append(
                f"a click inside {a!r} while drawing left {handles.count()} vertex handles on the map, not 1"
            )
        else:
            handle = handles.first.bounding_box()
            x, y = middle_of(handle)
            if abs(x - edge_x) > 2 or not box["y"] <= y <= box["y"] + box["height"]:
                found.append(
                    f"the vertex is at ({x:.0f}, {y:.0f}), not snapped onto {a!r}'s edge at x={edge_x:.0f}"
                )
        if (
            page.locator(".territorio-history").count() > 0
            or page.locator(SIDEBAR).count() > 0
        ):
            found.append(f"a click inside {a!r} while drawing opened a record")
        if not drawing(page):
            found.append(f"a click inside {a!r} while drawing left drawing mode")
        if found:
            failures.extend(found)
            page.screenshot(
                path=str(SHOTS / "draw-inside-a-sector.png"), full_page=False
            )
            return

        # Out on clear map, more than the snap distance from A, then the first vertex closes the ring.
        page.mouse.click(edge_x + 60, mid_y - 35)
        page.mouse.click(edge_x + 60, mid_y + 35)
        handles.first.click()
        try:
            page.locator(SIDEBAR).get_by_label("Subcategoría", exact=True).wait_for(
                timeout=5_000
            )
        except PlaywrightTimeout:
            failures.append(f"a ring begun on {a!r}'s edge did not become a draft")
            return
        if not _pick(page, "Subcategoría", "Sector", failures, f"the ring on {a!r}"):
            return
        if page.locator(".territorio-history").count() > 0:
            failures.append(
                f"closing a ring begun on {a!r}'s edge opened an existing record"
            )
            return

        form_field(page, "Nombre").fill(b)
        save(page, failures, "the Sector begun on another Sector's edge")
        drawn = registry_feature(page, b)
        if drawn is None or (drawn.get("geometry") or {}).get("type") != "Polygon":
            failures.append(
                f"{b!r}, begun on {a!r}'s edge, is not a Polygon in the Registry"
            )
        dismiss(page)

        # Drawing ended, finished or cancelled: a click on A opens it again.
        box = _only_shape(page, a).first.bounding_box()
        centre = middle_of(box)
        _a_click_opens(page, centre, a, "after a finished drawing", failures)

        start_drawing(page)
        draw_button(page, "Cancelar").click()
        page.wait_for_timeout(300)
        _a_click_opens(page, centre, a, "after a cancelled drawing", failures)
    finally:
        if drawing(page):
            draw_button(page, "Cancelar").click()
        retire_the_runs_record(page, a)
        retire_the_runs_record(page, b)


DRAFT_PIN = ".territorio-draft-pin"
PLACING_HINT = "Haz clic en el mapa para ubicar el lugar."


def agregar_places_a_place_on_the_map(page, errors, failures):
    """#315: «Agregar ▾» → «Lugar» enters placing, and a map click drops a pin
    before anything is saved; the coordinate the dragged pin is dropped on is what
    the Registry holds; Esc or «Cancelar» after the click creates nothing; a new
    Place's «Guardado» toast offers «Deshacer», which leaves it Retired; typed
    coordinates still add a Place.

    Centred on the run's Places first, so the records stay in «En esta vista».
    """
    centre_on_the_runs_places(page, failures)
    canvas = page.locator('[data-testid="map-canvas"]')
    sidebar, pin = page.locator(SIDEBAR), page.locator(DRAFT_PIN)
    hint = page.get_by_text(PLACING_HINT, exact=True)
    hint_cancel = page.locator(".territorio-placing").get_by_role(
        "button", name="Cancelar", exact=True
    )
    undo = page.get_by_role("button", name=UNDO)
    # An earlier check's toast goes first, so each count below is this check's own.
    settles(page, lambda: undo.count() == 0, timeout=15_000)
    _esc_right_after_the_menu(page, failures)

    def cursor():
        return canvas.evaluate("(el) => getComputedStyle(el).cursor")

    def offers_one_undo(saved):
        # One «Deshacer», so the click after this acts on this save's toast alone.
        if not settles(
            page,
            lambda: (
                page.get_by_text("Guardado", exact=True).count() > 0
                and undo.count() == 1
            ),
            timeout=5_000,
        ):
            failures.append(
                f"saving {saved} showed «Guardado» and {undo.count()} «Deshacer», not one (#315)"
            )

    def place(name):
        start_a_place(page)
        form_field(page, "Nombre").fill(name)
        # Where clicking_places_the_coordinate clicks: below the controls with the form open.
        map_holds_still(page)
        canvas.click(position={"x": MAP_CLEAR["x"] + 100, "y": 300})
        if settles(page, lambda: pin.count() == 1, timeout=5_000):
            return True
        failures.append("a map click after «Agregar» → «Lugar» drew no pin (#315)")
        dismiss(page)
        return False

    for way, leave in (
        ("Esc", lambda: page.keyboard.press("Escape")),
        ("«Cancelar»", hint_cancel.click),
        (
            "the form's «Cancelar»",
            sidebar.get_by_role("button", name="Cancelar", exact=True).click,
        ),
        # Outside the sidebar, the topbar's search box does not keep Esc.
        ("Esc in the search box", lambda: page.locator(SEARCH).press("Escape")),
    ):
        name = f"Lugar descartado {RUN}"
        if not place(name):
            return
        if hint.count() != 1 or cursor() != "crosshair":
            failures.append(
                f"placing shows {hint.count()} «{PLACING_HINT}» and a {cursor()!r} cursor (#315)"
            )
        if registry_feature(page, name) is not None:
            failures.append(f"{name!r} reached the Registry before «Guardar» (#315)")
        leave()
        if not settles(page, lambda: sidebar.count() == 0, timeout=5_000):
            failures.append(
                f"{way} after the click left the new Place's form open (#315)"
            )
            dismiss(page)
            # Closing the form keeps placing on; the hint's «Cancelar» ends it before the next Place.
            close_each(page, hint_cancel)
        if pin.count() or hint.count() or cursor() == "crosshair":
            failures.append(
                f"{way} after the click left the pin, the hint or the crosshair (#315)"
            )
        if registry_feature(page, name) is not None:
            failures.append(f"{way} after the click created {name!r} (#315)")

    name = f"Lugar arrastrado {RUN}"
    if not place(name):
        return
    # Esc in the record form belongs to its field: the new Place stays, placing too.
    # The keydown is dispatched on the field itself, not pressed: a press focuses the
    # field and then dispatches, and the «Agregar» menu's late focus return (#356's
    # mechanism) can land in that gap on a slow runner — measured in CI (run
    # 50146073396): the Esc then targeted the button, leaveMapMode read it as
    # outside the form, and the draft closed. Dispatched, the event reaches the
    # app's own handler with the field as its target, which is what the step means.
    form_field(page, "Nombre").evaluate(
        "el => el.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))"
    )
    painted(page)
    if sidebar.count() == 0 or hint.count() == 0:
        failures.append(
            "Esc in «Nombre» dropped the new Place or left placing (#315): "
            f"{_form_state(page)!r}"
        )
        if sidebar.count() == 0:
            # Nothing after this step can run, and waiting for its «Latitud» would
            # crash the run before _report could record this (#361). Closing the
            # form keeps placing on: the hint's «Cancelar» ends it before the next
            # check, the same cleanup the discard loop below does.
            dismiss(page)
            close_each(page, hint_cancel)
            return
    open_optional_fields(page)
    lat, lon = form_field(page, "Latitud"), form_field(page, "Longitud")
    try:
        lat.wait_for(state="attached", timeout=3_000)
    except PlaywrightTimeout:
        failures.append(
            f"the new Place's form holds no «Latitud» to read (#361): {_form_state(page)!r}"
        )
        dismiss(page)
        close_each(page, hint_cancel)
        return
    try:
        clicked = float(lat.input_value()), float(lon.input_value())
        box = pin.bounding_box()
        centre = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.move(*centre)
        page.mouse.down()
        page.mouse.move(centre[0] + 40, centre[1] + 30, steps=8)
        page.mouse.up()
        if not settles(
            page, lambda: float(lat.input_value()) != clicked[0], timeout=5_000
        ):
            failures.append(
                "dragging the new Place's pin left «Latitud» where the click put it (#315)"
            )
        dropped = float(lat.input_value()), float(lon.input_value())
    except (PlaywrightTimeout, TypeError):
        # The same form loss, one step later: a field wait answers with a timeout,
        # a pin that left with it with a None box. Name it instead of dying (#361).
        failures.append(
            f"the new Place's form was lost mid-drag (#361): {_form_state(page)!r}"
        )
        dismiss(page)
        close_each(page, hint_cancel)
        return
    # Dragged right and down: east and south of the click.
    if not (dropped[1] > clicked[1] and dropped[0] < clicked[0]):
        failures.append(
            f"the pin dragged right and down went from {clicked} to {dropped} (#315)"
        )

    with refused_requests(page, errors, "**/apps/territorio/features", 500):
        page.get_by_role("button", name="Guardar").click()
        said = settles(
            page,
            lambda: sidebar.get_by_text("No se pudo guardar").count() > 0,
            timeout=5_000,
        )
    if not said or undo.count() > 0:
        failures.append(
            f"a refused save said {said} and showed {undo.count()} «Deshacer» (#315)"
        )

    save(page, failures, "the dragged Place")
    stored = registry_feature(page, name)
    if stored is None:
        failures.append(f"{name!r} is not in the Registry after «Guardar» (#315)")
        return
    lon_stored, lat_stored = stored["geometry"]["coordinates"]
    if abs(lat_stored - dropped[0]) > 1e-7 or abs(lon_stored - dropped[1]) > 1e-7:
        failures.append(
            f"the Registry holds {name!r} at {(lat_stored, lon_stored)}, not where its pin was dropped, {dropped} (#315)"
        )
    offers_one_undo(repr(name))

    url = f"**/apps/territorio/features/{stored['id']}"
    with refused_requests(page, errors, url, 500):
        undo.click()
        said = settles(
            page,
            lambda: page.get_by_text("No se pudo retirar el registro.").count() > 0,
            timeout=5_000,
        )
    if not said or (registry_feature(page, name) or {}).get("retired", True):
        failures.append(
            f"a refused «Deshacer» said {said} or retired {name!r} anyway (#315)"
        )

    # «Editar» places the saved Place: the hint's «Cancelar» keeps it open, and an edit's save has no toast.
    sidebar.get_by_role("button", name="Editar", exact=True).click()
    if not settles(page, lambda: hint.count() == 1, timeout=5_000) or pin.count() > 0:
        failures.append(
            f"«Editar» on {name!r} did not place it, or drew a new Place's pin (#315)"
        )
    hint_cancel.click()
    if (
        not settles(page, lambda: hint.count() == 0, timeout=5_000)
        or sidebar.count() == 0
    ):
        failures.append(
            f"the hint's «Cancelar» while editing {name!r} closed it or stayed placing (#315)"
        )
    with page.expect_response(
        lambda response: response.url.endswith(f"/features/{stored['id']}/history")
    ):
        page.get_by_role("button", name="Guardar").click()
    painted(page)
    if undo.count() > 0:
        failures.append(
            "saving an edit showed «Deshacer»: only a new Feature's save offers it (#315)"
        )
    sidebar_retire(page).click()
    settles(page, lambda: retired(page, name) is True, timeout=6_000)
    dismiss(page)

    typed_name, typed = (
        f"Lugar tecleado {RUN}",
        (f"-33.5{310 + NUDGE}", f"-70.5{310 + NUDGE}"),
    )
    settles(page, lambda: undo.count() == 0, timeout=15_000)
    save_a_new_place(page, typed_name, failures, *typed)
    offers_one_undo(repr(typed_name))
    with page.expect_response(lambda response: response.request.method == "DELETE"):
        undo.click()
    dismiss(page)
    stored = registry_feature(page, typed_name) or {
        "geometry": {"coordinates": []},
        "retired": False,
    }
    if [round(value, 7) for value in stored["geometry"]["coordinates"]] != [
        float(typed[1]),
        float(typed[0]),
    ]:
        failures.append(
            f"{typed_name!r} typed at {typed} is stored at {stored['geometry']['coordinates']} (#315)"
        )
    if not stored["retired"]:
        failures.append(
            f"«Deshacer» after saving left {typed_name!r} live, not Retired (#315)"
        )


def a_cancelled_drawing_leaves_the_place_coordinate(page, failures):
    """#197: a vertex click is the drawing's, never the open Place's coordinate.

    Every map click reached App's `placeDraft` as `map-click`, vertex clicks
    included, so drawing a Sector with a Place open moved the Place, and
    cancelling took the drawing away and left the move behind.

    #309: the map has one mode at a time. Starting a draw leaves placing, so a
    click after the cancel places nothing; «Agregar» leaves drawing; Esc leaves
    either.
    """
    hidden = hide_divisions(page)
    try:
        start_a_place(page)
        form_field(page, "Nombre").fill(f"Prueba de dibujo {RUN}")
        open_optional_fields(page)
        page.get_by_label("Latitud").fill(f"-33.5{300 + NUDGE}")
        page.get_by_label("Longitud").fill(f"-70.5{300 + NUDGE}")
        fields = ("Nombre", "Latitud", "Longitud")
        typed = {label: form_field(page, label).input_value() for label in fields}

        start_drawing(page)
        canvas = page.locator('[data-testid="map-canvas"]')
        canvas.click(position={"x": MAP_CLEAR["x"] + 100, "y": 300})
        canvas.click(position={"x": MAP_CLEAR["x"] + 160, "y": 300})
        page.wait_for_timeout(400)
        draw_button(page, "Cancelar").click()
        page.wait_for_timeout(300)

        for label in fields:
            kept = form_field(page, label).input_value()
            if kept != typed[label]:
                failures.append(
                    f"drawing a Sector and cancelling it changed the open Place's «{label}» "
                    f"from {typed[label]!r} to {kept!r}",
                )

        def placed_by_a_click():
            canvas.click(position={"x": MAP_CLEAR["x"] + 220, "y": 300})
            painted(page)
            return page.get_by_label("Latitud").input_value() != typed["Latitud"]

        if placed_by_a_click():
            failures.append(
                "a map click after a cancelled drawing placed the Place: drawing did not leave placing"
            )

        dismiss(page)
        start_drawing(page)
        start_a_place(page)
        if not settles(page, lambda: not drawing(page)):
            failures.append("«Agregar» while drawing left the drawing on")
        typed["Latitud"] = page.get_by_label("Latitud").input_value()

        start_drawing(page)
        page.keyboard.press("Escape")
        if not settles(page, lambda: not drawing(page)):
            failures.append("Esc did not leave drawing")

        # Esc while placing drops the new Place's form with the mode (#315).
        dismiss(page)
        start_a_place(page)
        page.keyboard.press("Escape")
        if not settles(page, lambda: page.locator(SIDEBAR).count() == 0, timeout=5_000):
            failures.append("Esc while placing left the new Place's form open (#315)")
        dismiss(page)
    finally:
        if drawing(page):
            draw_button(page, "Cancelar").click()
        show_divisions(page, hidden)


# Keeps the page's Leaflet map on `window.__territorioMap`, or answers false.
# Leaflet's Keyboard handler fires `focus` through the map's own `fire` when its
# container takes focus, so one focus is enough to see the map.
LEAFLET_MAP_FINDER = """
() => {
    const container = document.querySelector('.leaflet-container')
    const fire = L.Map.prototype.fire
    L.Map.prototype.fire = function (...args) {
        window.__territorioMap = this
        return fire.apply(this, args)
    }
    container.blur()
    container.focus()
    L.Map.prototype.fire = fire
    return window.__territorioMap !== undefined
}
"""


def _lat_lng_at(page, point):
    """The latitude and longitude Leaflet puts at `point`, in the map's own pixels.
    LEAFLET_MAP_FINDER has run first."""
    return page.evaluate(
        "([x, y]) => { const p = window.__territorioMap.containerPointToLatLng([x, y]);"
        " return [p.lat, p.lng] }",
        list(point),
    )


# The mean Earth radius: one degree of latitude is 111.2 km on it.
EARTH_RADIUS_M = 6_371_000
DISTANCE_UNITS = {"km": 1000, "m": 1}
AREA_UNITS = {"ha": 10_000, "m²": 1}


def _measured(line, label, units):
    """The figure after `label` in «Medir»'s line, in metres or m², or None.

    es-CL writes a dot between thousands and a comma before decimals.
    """
    found = re.search(rf"{label}: ([\d.]+(?:,\d+)?) ({'|'.join(units)})\b", line)
    if found is None:
        return None
    return float(found[1].replace(".", "").replace(",", ".")) * units[found[2]]


def _shown_whole(shown):
    """Whether `shown` can be read whole: nothing covers its first line, its middle or its last."""
    return shown.evaluate(
        """(node) => {
            const box = node.getBoundingClientRect()
            return [box.top + 2, box.top + box.height / 2, box.bottom - 2].every(
                (y) => node.contains(document.elementFromPoint(box.left + box.width / 2, y)))
        }"""
    )


def _guardar_stays_in_sight(page, errors, failures):
    """#472: on the open form at PHONE, «Guardar» and what a refused save says stay in
    sight, at the form's start and once it has scrolled to its end."""
    tab = page.locator(f"{SIDEBAR} .app-sidebar__tab--active")
    guardar = page.locator(SIDEBAR).get_by_role("button", name="Guardar", exact=True)
    refused = "Rechazado por la prueba."
    said = page.locator(f"{SIDEBAR} .notecard--error", has_text=refused)
    with refused_requests(
        page, errors, "**/apps/territorio/features", 422, json={"message": refused}
    ):
        guardar.click()
        if not settles(page, lambda: said.count() == 1, timeout=5_000):
            failures.append("a refused save said nothing at 390x844 (#472)")
            return
    for where, top in (("start", 0), ("end", 10_000)):
        reached = tab.evaluate(
            "(node, top) => { node.scrollTop = top; return node.scrollTop }", top
        )
        painted(page)
        for what, shown in (("«Guardar»", guardar), ("the refusal", said)):
            if not _shown_whole(shown):
                failures.append(
                    f"{what} is out of sight at the form's {where} at 390x844 (#472)"
                )
    # Less, and both would be in sight without sticking.
    if reached < tab.bounding_box()["height"] / 2:
        failures.append(f"at 390x844 the form scrolled only {reached} px (#472)")


def lugar_aqui_places_the_place_by_gps(page, errors, failures):
    """#325: on a phone, «Agregar ▾» also offers «Lugar aquí», which drops the draft
    Place at the device's own position and opens the form with one line naming the
    accuracy and the Exactitud it chose — exacta at 30 m or better, aproximada
    beyond — and the Registry agrees once saved. A denied location says one line
    and creates nothing."""
    to_list(page)

    # Wide, the menu offers no «Lugar aquí»: a phone's alone.
    page.get_by_role("button", name="Agregar", exact=True).click()
    page.get_by_role("menuitem", name="Lugar", exact=True).first.wait_for()
    if page.get_by_role("menuitem", name="Lugar aquí").count() > 0:
        failures.append(
            "«Agregar» offers «Lugar aquí» off a phone, where it is a phone's alone (#325)"
        )
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)

    page.set_viewport_size(PHONE)
    _reload_map(page)
    try:
        page.context.grant_permissions(["geolocation"])
        for accuracy, quality in ((12, "exacta"), (30, "exacta"), (80, "aproximada")):
            page.context.set_geolocation({**LOCATION_FIX, "accuracy": accuracy})
            _more(page, "Lugar aquí", menu="Agregar")
            if not settles(
                page, lambda: page.locator(SIDEBAR).count() > 0, timeout=6_000
            ):
                failures.append(f"a ±{accuracy} m fix did not open the form (#325)")
                continue
            line = page.get_by_text(
                f"Ubicación por GPS (±{accuracy} m): {quality}.", exact=True
            )
            if line.count() != 1:
                failures.append(
                    f"a ±{accuracy} m fix showed {line.count()} GPS lines, not the one "
                    f"naming the Exactitud {quality} (#325)"
                )
            elif not settles(page, lambda line=line: _shown_whole(line), timeout=5_000):
                failures.append(
                    f"the ±{accuracy} m GPS line is not in sight as the form opens (#472)"
                )
            form_field(page, "Nombre").fill(f"Lugar aquí {RUN} {accuracy} m")
            _guardar_stays_in_sight(page, errors, failures)
            page.get_by_role("button", name="Guardar", exact=True).click()
            # Settled on the Registry, not the «Guardado» toast: an earlier save's
            # toast can still be fading and would answer for this one's POST.
            if not settles(
                page,
                lambda a=accuracy: (
                    registry_feature(page, f"Lugar aquí {RUN} {a} m") is not None
                ),
                timeout=6_000,
            ):
                failures.append(
                    f"the ±{accuracy} m Place never reached the Registry (#325)"
                )
                dismiss(page)
                continue
            stored = registry_feature(page, f"Lugar aquí {RUN} {accuracy} m")
            if stored["locationQuality"] != quality:
                failures.append(
                    f"a ±{accuracy} m fix filed {stored['locationQuality']!r}, not {quality!r} (#325)"
                )
            lon, lat = stored["geometry"]["coordinates"]
            if (
                abs(lat - LOCATION_FIX["latitude"]) > 1e-6
                or abs(lon - LOCATION_FIX["longitude"]) > 1e-6
            ):
                failures.append(
                    f"the ±{accuracy} m Place was stored at [{lon}, {lat}], not the fix "
                    f"[{LOCATION_FIX['longitude']}, {LOCATION_FIX['latitude']}] (#325)"
                )
            dismiss(page)

        # Denied: one line, and nothing created — the Registry the judge, not the
        # screen alone.
        before = len(registry_features(page))
        page.context.clear_permissions()
        _more(page, "Lugar aquí", menu="Agregar")
        if not settles(
            page,
            lambda: toast(page, "No se pudo obtener tu ubicación.").count() > 0,
            timeout=6_000,
        ):
            failures.append("a denied location said nothing (#325)")
        if page.locator(SIDEBAR).count() > 0:
            failures.append("a denied location opened the form anyway (#325)")
        if len(registry_features(page)) != before:
            failures.append("a denied location created a record anyway (#325)")
    finally:
        page.set_viewport_size({"width": 1400, "height": 900})
        _reload_map(page)
        for accuracy in (12, 30, 80):
            if registry_feature(page, f"Lugar aquí {RUN} {accuracy} m") is not None:
                run(retire_the_runs_record, page, f"Lugar aquí {RUN} {accuracy} m")


def medir_measures_in_the_browser(page, failures):
    """#322: «Medir» gives two clicks' distance and a triangle's area within 1 %
    of the known geometry's, asks the server nothing, keeps its line and «Cancelar»
    clear of the other controls at LAYOUT_SIZES and on a phone (#324), and Esc or
    «Cancelar» ends it.

    The triangle's legs run along a meridian and a parallel, so its sides come
    from the sphere alone: R·Δφ and R·Δλ·cos φ. Leaflet gives the coordinates of
    the pixels clicked; the figures on screen come from the app.
    """
    hidden = hide_divisions(page)
    measure = page.locator(".territorio-measure")
    medir = measure.get_by_role("button", name="Medir", exact=True)
    line = measure.locator(".territorio-measure__line")
    canvas = page.locator(".leaflet-container")
    paths = page.locator(".leaflet-overlay-pane path")
    sent, polls = [], []

    def record(request):
        polled = request.method == "GET" and "/apps/territorio/changes" in request.url
        if polled:
            polls.append(request.url)
        elif "/apps/territorio/" in request.url:
            sent.append(f"{request.method} {request.url}")

    def click(*points):
        for x, y in points:
            canvas.click(position={"x": x, "y": y})

    def shows(label, units, expected):
        got = _measured(line.inner_text(), label, units)
        return got is not None and abs(got - expected) <= expected / 100

    def cancelar():
        measure.get_by_role("button", name="Cancelar", exact=True).click()

    def esc():
        page.keyboard.press("Escape")

    def ends_by(leave):
        medir.click()
        click(a)
        settles(page, lambda: "Distancia" in line.inner_text())
        leave()
        if not settles(page, medir.is_visible):
            failures.append(f"{leave.__name__} did not end «Medir»")
        drawing = "(c) => c.classList.contains('geoman-draw-cursor')"
        if not settles(
            page, lambda: paths.count() <= drawn and not canvas.evaluate(drawing)
        ):
            failures.append(f"{leave.__name__} left «Medir»'s drawing on the map")

    page.on("request", record)
    try:
        dismiss(page)
        if not settles(page, medir.is_visible, timeout=5_000):
            failures.append("the map has no «Medir»")
            return
        if not page.evaluate(LEAFLET_MAP_FINDER):
            failures.append("«Medir»: the check could not reach the page's Leaflet map")
            return
        drawn = paths.count()
        a = (MAP_CLEAR["x"] + 100, 400)
        b, c = (a[0], a[1] - 150), (a[0] + 150, a[1])
        (lat_a, lon_a), (lat_b, _), (_, lon_c) = (
            _lat_lng_at(page, point) for point in (a, b, c)
        )
        side = EARTH_RADIUS_M * math.radians(lat_b - lat_a)
        base = (
            EARTH_RADIUS_M * math.radians(lon_c - lon_a) * math.cos(math.radians(lat_a))
        )

        sent.clear()
        polls.clear()
        medir.click()
        if not settles(
            page, lambda: line.inner_text() == "Haz clic en el mapa para medir."
        ):
            failures.append(f"«Medir» opened with {line.inner_text()!r}")
        click(a, b)
        if not settles(page, lambda: shows("Distancia", DISTANCE_UNITS, side)):
            failures.append(f"«Medir» showed {line.inner_text()!r} for {side:.0f} m")
        click(c, a)
        if not settles(page, lambda: shows("Área", AREA_UNITS, side * base / 2)):
            failures.append(
                f"«Medir» showed {line.inner_text()!r} for {side * base / 2:.0f} m²"
            )
        # The line and «Cancelar» take more room than «Medir»; spec #303 holds them too.
        shown = page.viewport_size
        for width, height in LAYOUT_SIZES:
            page.set_viewport_size({"width": width, "height": height})
            _parts_fit(
                page,
                f"at {width}x{height} while measuring",
                (*SHARED_PARTS, *LAYOUT_PARTS["Mapa"]),
                failures,
            )
        page.set_viewport_size(PHONE)
        _phone_fits(page, "at 390x844 while measuring", failures)
        _bar_fits(page, ".territorio-measure", failures)
        page.set_viewport_size(shown)
        # A poll while measuring shows the recorder sees the app's requests.
        if not settles(page, lambda: polls):
            failures.append(
                "«Medir»: no poll reached the recorder, so it proves nothing"
            )
        if sent:
            failures.append(f"«Medir» sent the server {sent}")
        cancelar()

        ends_by(esc)
        ends_by(cancelar)

        # «Área» while measuring starts drawing, which ends «Medir».
        medir.click()
        click(a)
        start_drawing(page)
        if not settles(page, lambda: medir.is_visible() and drawing(page)):
            failures.append("«Área» while measuring did not take over from «Medir»")
    finally:
        page.remove_listener("request", record)
        if line.count():
            cancelar()
        if drawing(page):
            draw_button(page, "Cancelar").click()
        show_divisions(page, hidden)


def _near(got, wanted):
    """Whether a drawing's [lon, lat] positions are the [lat, lon] points clicked."""
    return len(got) == len(wanted) and all(
        abs(lat - wanted_lat) < 2e-5 and abs(lon - wanted_lon) < 2e-5
        for (lon, lat), (wanted_lat, wanted_lon) in zip(got, wanted)
    )


def _geometry(page, name):
    return (registry_feature(page, name) or {}).get("geometry") or {}


def _file_the_drawing(page, name, subcategory, failures):
    """The finished drawing's form: file it under `subcategory`, name it, save it,
    and see «Guardado · Deshacer»; whether it was filed."""
    try:
        page.locator(SIDEBAR).get_by_label("Subcategoría", exact=True).wait_for(
            timeout=5_000
        )
    except PlaywrightTimeout:
        failures.append(f"finishing {name!r} opened no form in the sidebar")
        return False
    if not _pick(page, "Subcategoría", subcategory, failures, name):
        return False
    form_field(page, "Nombre").fill(name)
    save(page, failures, name)
    if not settles(
        page,
        lambda: toast(page, "Guardado").get_by_role("button", name=UNDO).count() > 0,
    ):
        failures.append(f"saving {name!r} showed no «Guardado · Deshacer» (#319)")
    return True


def a_route_is_drawn_filed_and_reshaped(page, failures):
    """#319: «Agregar ▾» → «Línea» draws a Route point by point, its length on the
    hint bar; «Deshacer último punto» and «Cancelar» take back; «Terminar» opens the
    form, where it is filed under a Category; «Editar» adds a point by dragging a
    midpoint and removes one by clicking it.
    """
    name = f"Ruta Navegador {RUN}"
    hidden = hide_divisions(page)
    canvas = page.locator(".leaflet-container")
    line = page.locator(f"{DRAWING_BAR}__line")
    handles = page.locator(
        f"{VERTEX_HANDLES}:not(.marker-icon-middle):not(.cursor-marker)"
    )
    a = (MAP_CLEAR["x"] + 40, 420)
    b, c = (a[0], a[1] - 180), (a[0] + 130, a[1] - 180)

    def click(point):
        canvas.click(position={"x": point[0], "y": point[1]})

    def shows(metres):
        got = _measured(line.inner_text(), "Longitud", DISTANCE_UNITS)
        return got is not None and abs(got - metres) <= metres / 100

    def points():
        return _geometry(page, name).get("coordinates", [])

    try:
        dismiss(page)
        if not page.evaluate(LEAFLET_MAP_FINDER):
            failures.append("«Línea»: the check could not reach the page's Leaflet map")
            return
        at = [_lat_lng_at(page, point) for point in (a, b, c)]
        side = EARTH_RADIUS_M * math.radians(at[1][0] - at[0][0])

        before = len(registry_features(page))
        start_drawing(page, "Línea")
        click(a)
        click(b)
        draw_button(page, "Cancelar").click()
        if not settles(page, lambda: not drawing(page)):
            failures.append("«Cancelar» did not leave drawing")
        if page.locator(SIDEBAR).count() or len(registry_features(page)) != before:
            failures.append("«Cancelar» left a form or a record behind (#319)")

        start_drawing(page, "Línea")
        terminar = draw_button(page, "Terminar")
        undo = draw_button(page, "Deshacer último punto")
        click(a)
        if terminar.is_enabled():
            failures.append("«Terminar» is offered for a Route of one point")
        undo.click()
        if not settles(page, undo.is_disabled) or not drawing(page):
            failures.append("undoing the only point did not start the drawing over")
        click(a)
        click(b)
        if not settles(page, lambda: shows(side)):
            failures.append(f"drawing showed {line.inner_text()!r} for {side:.0f} m")
        # «Línea» picked again mid-drawing leaves the drawing as it is.
        start_drawing(page, "Línea")
        if not shows(side) or not terminar.is_enabled():
            failures.append(f"picking «Línea» again left {line.inner_text()!r} (#319)")
        # The hint bar takes more room than «Agregar»: it fits, and a finger takes it.
        shown = page.viewport_size
        for width, height in LAYOUT_SIZES:
            page.set_viewport_size({"width": width, "height": height})
            _parts_fit(
                page,
                f"at {width}x{height} while drawing",
                (*SHARED_PARTS, *LAYOUT_PARTS["Mapa"], DRAWING_BAR),
                failures,
            )
        page.set_viewport_size(PHONE)
        _phone_fits(page, "at 390x844 while drawing", failures)
        _bar_fits(page, DRAWING_BAR, failures)
        page.set_viewport_size(shown)
        click(c)
        undo.click()
        if not settles(page, lambda: shows(side)):
            failures.append(
                f"«Deshacer último punto» left {line.inner_text()!r}, not {side:.0f} m"
            )
        terminar.click()
        if not _file_the_drawing(page, name, "Salud · CESFAM", failures):
            return
        if _geometry(page, name).get("type") != "LineString" or not _near(
            points(), at[:2]
        ):
            failures.append(
                f"the Registry holds {_geometry(page, name)!r} for {name!r}, not a Route through {at[:2]!r}"
            )
        if "Longitud" not in dict(card_lines(page)):
            failures.append("a drawn Route's record shows no length (#319)")

        edit(page)
        close_each(page, page.get_by_role("alert").get_by_role("button", name=CLOSE))
        middle = page.locator(f"{VERTEX_HANDLES}.marker-icon-middle")
        if not settles(page, lambda: middle.count() == 1):
            failures.append(f"«Editar» drew {middle.count()} midpoints, not 1 (#319)")
            return
        x, y = middle_of(middle.bounding_box())
        drag_by(page, middle.bounding_box(), 60, 0)
        if not settles(page, lambda: handles.count() == 3):
            failures.append(f"dragging a midpoint left {handles.count()} points, not 3")
            return
        save(page, failures, "the reshaped Route")
        if not settles(page, lambda: len(points()) == 3):
            failures.append(f"the Registry holds {points()!r} after a midpoint drag")
        edit(page)
        settles(page, lambda: handles.count() == 3)
        page.mouse.click(x + 60, y)
        if not settles(page, lambda: handles.count() == 2):
            failures.append(f"clicking a point left {handles.count()} points, not 2")
        handles.first.click()
        painted(page)
        if handles.count() != 2:
            failures.append(f"a click took a Route below 2 points: {handles.count()}")
        save(page, failures, "the Route with a point removed")
        if not settles(page, lambda: _near(points(), at[:2])):
            failures.append(f"the Registry holds {points()!r} after removing a point")
    finally:
        if drawing(page):
            draw_button(page, "Cancelar").click()
        dismiss(page)
        # Before retiring: a record Capas hides is not in the list to open.
        show_divisions(page, hidden)
        retire_the_runs_record(page, name)
        if retired(page, name) is False:
            failures.append(f"{name!r} was left live for the later counts")


def an_area_is_drawn_and_filed_as_a_sector(page, errors, failures):
    """#319: «Área» shows the surface while drawing and once drawn, snaps to the
    Boundary features in view, which show while drawing, and its form files it under
    «Sector», which offers «Límite». A refused or late read of them draws none."""
    name = f"Sector Dibujado {RUN}"
    hidden = hide_divisions(page)
    canvas = page.locator(".leaflet-container")
    line = page.locator(f"{DRAWING_BAR}__line")
    boundary = page.locator(".territorio-map__boundary")
    a = (MAP_CLEAR["x"] + 40, 420)
    b, c, d = (a[0], a[1] - 200), (a[0] + 200, a[1] - 200), (a[0] + 200, a[1])

    def click(x, y):
        canvas.click(position={"x": x, "y": y})

    try:
        dismiss(page)
        if not page.evaluate(LEAFLET_MAP_FINDER):
            failures.append("«Área»: the check could not reach the page's Leaflet map")
            return
        at = [_lat_lng_at(page, point) for point in (a, b, c, d)]
        side = EARTH_RADIUS_M * math.radians(at[1][0] - at[0][0])
        base = (
            EARTH_RADIUS_M
            * math.radians(at[3][1] - at[0][1])
            * math.cos(math.radians(at[0][0]))
        )
        # One Boundary feature, west to east, through `a`'s latitude.
        along_a = {
            "type": "LineString",
            "coordinates": [
                [at[0][1] - 0.002, at[0][0]],
                [at[3][1] + 0.002, at[0][0]],
            ],
        }
        lines = {"features": [{"id": 1, "name": "Calle", "geometry": along_a}]}

        # A refused read: drawing goes on without them.
        before = len(errors)
        page.route(BOUNDARIES_READ, lambda route: route.fulfill(status=500, json={}))
        with page.expect_response(BOUNDARIES_READ):
            start_drawing(page)
        click(*a)
        if not settles(page, draw_button(page, "Deshacer último punto").is_enabled):
            failures.append("drawing stopped when the Boundary features were refused")
        draw_button(page, "Cancelar").click()
        page.unroute(BOUNDARIES_READ)
        errors[before:] = [
            message
            for message in errors[before:]
            if "status of 500" not in message and "Boundary features" not in message
        ]

        # A read answered after its drawing ended draws nothing.
        held = []
        page.route(BOUNDARIES_READ, lambda route: held.append(route))
        start_drawing(page)
        settles(page, lambda: held)
        draw_button(page, "Cancelar").click()
        with page.expect_response(BOUNDARIES_READ):
            held[0].fulfill(json=lines)
        painted(page)
        if boundary.count():
            failures.append("a late answer drew Boundary features after drawing ended")
        page.unroute(BOUNDARIES_READ)

        page.route(BOUNDARIES_READ, lambda route: route.fulfill(json=lines))
        start_drawing(page)
        if not settles(page, lambda: boundary.count() == 1):
            failures.append(
                f"drawing showed {boundary.count()} Boundary features, not 1"
            )
        # A pan while drawing reads them again, for the new view.
        for dx in (40, -40):
            try:
                with page.expect_response(BOUNDARIES_READ, timeout=5_000):
                    page.evaluate(
                        "(dx) => window.__territorioMap.panBy([dx, 0], {animate: false})",
                        dx,
                    )
            except PlaywrightTimeout:
                failures.append("a pan while drawing read no Boundary features")
        # 10 px off the Boundary feature, inside the snap distance.
        click(a[0], a[1] - 10)
        for point in (b, c, d):
            click(*point)

        def shows():
            got = _measured(line.inner_text(), "Superficie", AREA_UNITS)
            return got is not None and abs(got - side * base) <= side * base / 50

        if not settles(page, shows):
            failures.append(
                f"drawing showed {line.inner_text()!r} for {side * base:.0f} m²"
            )
        draw_button(page, "Terminar").click()
        if not settles(page, lambda: boundary.count() == 0):
            failures.append("the Boundary features stayed after drawing ended")
        # A tint tried on «Sector» does not follow the record to another Subcategory.
        if not _pick(page, "Subcategoría", "Sector", failures, name):
            return
        page.locator(SIDEBAR).locator('input[type="color"]').fill("#3366cc")
        if not _pick(page, "Subcategoría", "Salud · CESFAM", failures, name):
            return
        if not _file_the_drawing(page, name, "Sector", failures):
            return
        stored = _geometry(page, name)
        ring = stored.get("coordinates", [[]])[0]
        if stored.get("type") != "Polygon" or len(ring) != 5:
            failures.append(f"the Registry holds {stored!r} for {name!r}")
        elif abs(ring[0][1] - at[0][0]) > 2e-6:
            failures.append(
                f"a vertex 10 px off a Boundary feature was not snapped to it: {ring[0]!r}"
            )
        taxonomy = page.evaluate(
            "() => JSON.parse(atob(document.querySelector('#initial-state-territorio-taxonomy').value))"
        )
        sector = next(
            s["id"]
            for category in taxonomy
            for s in category["subcategories"]
            if s["slug"] == "sector"
        )
        if (registry_feature(page, name) or {}).get("subcategoryId") != sector:
            failures.append(f"{name!r} was not filed under «Sector» (#319)")
        if (colour := (registry_feature(page, name) or {}).get("colour")) is not None:
            failures.append(f"{name!r} kept the colour {colour!r} of a dropped tint")
        if "Superficie" not in dict(card_lines(page)):
            failures.append("a drawn Zone's record shows no surface (#319)")
        edit(page)
        if not settles(page, lambda: page.get_by_label("Límite").count() > 0):
            failures.append("a drawn Sector's form offers no «Límite» (#319)")
    finally:
        page.unroute(BOUNDARIES_READ)
        if drawing(page):
            draw_button(page, "Cancelar").click()
        dismiss(page)
        # Before retiring: a record Capas hides is not in the list to open.
        show_divisions(page, hidden)
        retire_the_runs_record(page, name)
        if retired(page, name) is False:
            failures.append(f"{name!r} was left live for the later counts")


def pan_off_places(places, left, right, y):
    """How far east the map pans, in px, so that none of `places`, [x, y] in the map's own
    pixels, is within CLUSTER_RADIUS of the line from `left` to `right` at `y`."""
    return next(
        dx
        for dx in itertools.count(0, CLUSTER_RADIUS)
        if not any(
            left + dx - CLUSTER_RADIUS <= x <= right + dx + CLUSTER_RADIUS
            and abs(place_y - y) <= CLUSTER_RADIUS
            for x, place_y in places
        )
    )


def no_place_joins_the_cluster_at_any_nudge(failures):
    """#461: wherever NUDGE puts the run's Places, pan_off_places() leaves them all further than
    CLUSTER_RADIUS from the line, and pans only when one is near."""
    left, right, y = 0, 360, 0
    for nudge in range(120):
        # Zoom 15's px per 0.0001 degrees, on the diagonal create_a_place() types; the
        # offsets are those other checks add to it.
        places = [
            (right - 2.33 * (nudge + more - 60), 2.79 * (nudge + more - 60))
            for more in (0, 10, 40, 50)
        ]
        dx = pan_off_places(places, left, right, y)
        nearest = min(
            math.dist((x - dx, place_y), (min(max(x - dx, left), right), y))
            for x, place_y in places
        )
        if nearest <= CLUSTER_RADIUS:
            failures.append(f"at NUDGE {nudge} a pan of {dx} px leaves a Place near")
    if pan_off_places([(right + 81, y), (right, y - 81)], left, right, y) != 0:
        failures.append("the map pans off Places that join no bubble")
    if pan_off_places([(right + 80, y)], left, right, y) == 0:
        failures.append("the map does not pan off a Place 80 px from the line")


def a_cluster_click_while_drawing_is_a_point(page, failures):
    """#319, #386, #387: while drawing or measuring, a click on a cluster bubble or on a
    pin adds a point instead of zooming or opening a card; afterwards a bubble zooms.
    #411: the pin's point is the Place's even beside a snap target, and a closed
    «Medir» ring gives the bubble its zoom back.
    #414: beside the ring's first point, or double-clicked, a pin adds its one point and
    the shape stays open.
    #442: so does a bubble, which still snaps to a target; no double-click zooms the map
    until the drawing ends.
    #461: a live Place beside the usual spot, as another check may leave, joins no bubble here.
    """
    names = [f"Racimo dibujado {RUN} {n}" for n in (1, 2, 3)]
    neighbour = f"Racimo vecino {RUN}"
    hidden = hide_divisions(page)
    canvas = page.locator(".leaflet-container")
    line = page.locator(f"{DRAWING_BAR}__line")
    try:
        dismiss(page)
        if not page.evaluate(LEAFLET_MAP_FINDER):
            failures.append("cluster: the check could not reach the page's Leaflet map")
            return
        # Earlier scenarios leave their own zoom, and the spacing below depends on it.
        page.evaluate("() => window.__territorioMap.setZoom(15, { animate: false })")
        start, spot = (MAP_CLEAR["x"] + 40, 460), (MAP_CLEAR["x"] + 200, 460)
        lat, lon = _lat_lng_at(page, spot)
        subcategory = registry_feature(page, f"Plaza del Navegador {RUN}")[
            "subcategoryId"
        ]
        lone_spot = (spot[0] + 200, spot[1])
        near = [lon + 0.001, lat + 0.0008]
        if store_a_place(page, neighbour, subcategory, near) not in (200, 201):
            failures.append(f"could not store {neighbour!r}")
            return
        places = page.evaluate(
            """(places) => places.map(([lng, lat]) => {
                const { x, y } = window.__territorioMap.latLngToContainerPoint([lat, lng])
                return [x, y]
            })""",
            [
                f["geometry"]["coordinates"]
                for f in registry_features(page)
                if not f["retired"] and f["geometry"]["type"] == "Point"
            ],
        )
        page.evaluate(
            "(dx) => window.__territorioMap.panBy([dx, 0], { animate: false })",
            pan_off_places(places, start[0], lone_spot[0], spot[1]),
        )
        lat, lon = _lat_lng_at(page, spot)
        lone_lat, lone_lon = _lat_lng_at(page, lone_spot)
        # Two about 200 m apart, one bubble at zoom 15 and two pins once the map zooms
        # to them; the third far enough to stay a pin of its own.
        for name, coordinates in zip(
            names, ([lon, lat], [lon + 0.002, lat], [lone_lon, lone_lat])
        ):
            if store_a_place(page, name, subcategory, coordinates) not in (200, 201):
                failures.append(f"could not store {name!r}")
                return
        box = canvas.bounding_box()
        on_page = (box["x"] + spot[0], box["y"] + spot[1])

        def drawn_at(selector, where):
            """The middle of the `selector` element drawn around `where`, or None."""
            for found in page.locator(selector).all():
                around = found.bounding_box()
                if around and math.dist(middle_of(around), where) < 40:
                    return middle_of(around)
            return None

        def bubble():
            """The middle of the cluster bubble the two Places drew, or None."""
            return drawn_at(CLUSTER, on_page)

        def lone_pin():
            """The middle of the third Place's pin, or None."""
            return drawn_at(PIN, (box["x"] + lone_spot[0], box["y"] + lone_spot[1]))

        def drawn_points(tool):
            """The points Geoman's `tool` holds."""
            return page.evaluate(
                f"() => window.__territorioMap.pm.Draw.{tool}._layer.getLatLngs()"
            )

        def adds_a_point(on, middle, tool, nth, at, clicks=1):
            """A click `at` px off `middle`, or a double-click, is the `nth` point of `tool`:
            the shape stays open and the map does not zoom. That point, or None."""
            page.mouse.click(middle[0] + at[0], middle[1] + at[1], click_count=clicks)
            if not settles(page, lambda: len(drawn_points(tool)) == nth, 6_000):
                failures.append(
                    f"a click on {on} did not add one point: "
                    f"{len(drawn_points(tool))} points, not {nth}"
                )
                return None
            if not page.evaluate(
                f"() => window.__territorioMap.pm.Draw.{tool}.enabled()"
            ):
                failures.append(f"a click on {on} closed the shape")
            if zoom_now() != zoom:
                failures.append(f"a click on {on} zoomed the map")
            return drawn_points(tool)[-1]

        def pin_adds_a_point(tool, during, nth=3, at=(3, 3), clicks=1):
            """The lone pin's point is at the stored coordinate, and it opens no card."""
            # Off the pin's middle, so the point under the mouse is not the Place's.
            last = adds_a_point(f"a pin {during}", lone_pin(), tool, nth, at, clicks)
            if last is None:
                return
            off = max(abs(last["lat"] - lone_lat), abs(last["lng"] - lone_lon))
            if off > 1e-7:
                failures.append(
                    f"a click on a pin {during} put the point {off} degrees off the Place"
                )
            if page.locator(SIDEBAR).count() > 0:
                failures.append(f"a click on a pin {during} opened its card")

        if not settles(page, lambda: bubble() and lone_pin(), timeout=12_000):
            failures.append("three Places drew no cluster bubble beside a lone pin")
            return

        def zoom_now():
            return page.evaluate("() => window.__territorioMap.getZoom()")

        zoom = zoom_now()
        centre = page.evaluate(SCREEN_CENTRE)

        def back():
            page.evaluate(
                "([centre, zoom]) => window.__territorioMap.setView(centre, zoom)",
                [centre, zoom],
            )

        measure = page.locator(".territorio-measure")
        measure.get_by_role("button", name="Medir", exact=True).click()
        canvas.click(position={"x": start[0], "y": start[1]})
        page.mouse.click(*bubble())
        measured = measure.locator(".territorio-measure__line")
        if not settles(page, lambda: "Distancia: " in measured.inner_text()):
            failures.append(
                f"a click on a cluster during «Medir» added no point: {measured.inner_text()!r}"
            )
        elif (points := len(drawn_points("Measure"))) != 2:
            failures.append(f"«Medir» holds {points} points after two clicks")
        else:
            pin_adds_a_point("Measure", "during «Medir»")
        if zoom_now() != zoom:
            failures.append("a click on a cluster during «Medir» zoomed the map")
        # #411: a fourth point off the other three's line, then the first one closes the ring.
        canvas.click(position={"x": start[0], "y": start[1] + 60})
        canvas.click(position={"x": start[0], "y": start[1]})
        armed = "() => window.__territorioMap.pm.Draw.Measure.enabled()"
        if not settles(page, lambda: not page.evaluate(armed)):
            failures.append("a click on the first point did not close the «Medir» ring")
        else:
            paths = page.locator(".leaflet-overlay-pane path")
            ring, total = paths.count(), measured.inner_text()
            page.mouse.click(*bubble())
            if not settles(page, lambda: zoom_now() > zoom):
                failures.append(
                    "a click on a cluster after the «Medir» ring closed did not zoom the map"
                )
            if (paths.count(), measured.inner_text()) != (ring, total):
                failures.append(
                    f"the closed «Medir» ring did not stay: {measured.inner_text()!r}"
                )
        measure.get_by_role("button", name="Cancelar", exact=True).click()
        back()
        if not settles(page, bubble):
            failures.append(
                "the cluster bubble did not come back after the «Medir» ring"
            )
            return
        measure.get_by_role("button", name="Medir", exact=True).click()
        # #414: off the bubble and the pin's line, or Geoman would not close the shape.
        canvas.click(position={"x": start[0], "y": start[1] + 60})
        page.mouse.click(*bubble())
        if not settles(page, lambda: "Distancia: " in measured.inner_text()):
            failures.append("a new «Medir» took no point from a cluster")
        else:
            pin_adds_a_point(
                "Measure", "double-clicked during «Medir»", at=(10, 0), clicks=2
            )
        measure.get_by_role("button", name="Cancelar", exact=True).click()
        # A red run above may have zoomed: the drawing steps need the bubble where it was.
        back()
        if not settles(page, bubble):
            failures.append("the cluster bubble did not come back after «Medir»")
            return
        # #414: the ring's first point 22 px off the pin's middle, clear of the pin, and
        # the click between them, 14 px off that point.
        x, y = lone_pin()
        measure.get_by_role("button", name="Medir", exact=True).click()
        for point in ((x + 22, y), (x + 22, y + 80), (x - 60, y + 80)):
            page.mouse.click(*point)
        pin_adds_a_point(
            "Measure", "beside the «Medir» ring's first point", nth=4, at=(8, 0)
        )
        measure.get_by_role("button", name="Cancelar", exact=True).click()
        # #442: the same for the bubble, whose point is the middle of its two Places.
        x, y = bubble()
        measure.get_by_role("button", name="Medir", exact=True).click()
        for point in ((x + 24, y), (x + 24, y + 80), (x - 60, y + 80)):
            page.mouse.click(*point)
        beside = "a cluster double-clicked beside the «Medir» ring's first point"
        last = adds_a_point(beside, (x, y), "Measure", 4, (10, 0), clicks=2)
        if last and math.dist((last["lat"], last["lng"]), (lat, lon + 0.001)) > 1e-6:
            failures.append(f"a click on {beside} put the point off the cluster")
        measure.get_by_role("button", name="Cancelar", exact=True).click()
        back()
        if not settles(page, bubble):
            failures.append("the cluster bubble did not come back after its «Medir»")
            return
        # #411: a Boundary feature 10 px under the point a click on the lone pin hits,
        # long enough to pass under the bubble too.
        x, y = lone_pin()
        x, y = x + 3 - box["x"], y + 3 - box["y"]
        target_lat, west = _lat_lng_at(page, (x - 240, y + 10))
        east = _lat_lng_at(page, (x + 60, y + 10))[1]
        target = {
            "type": "LineString",
            "coordinates": [[west, target_lat], [east, target_lat]],
        }
        page.route(
            BOUNDARIES_READ,
            lambda route: route.fulfill(
                json={"features": [{"id": 1, "name": "Calle", "geometry": target}]}
            ),
        )
        boundary = page.locator(".territorio-map__boundary")

        def bubble_snaps(tool, nth):
            """#442: a double-click on the bubble is one point, on the snap target."""
            if not settles(page, lambda: boundary.count() == 1):
                failures.append(
                    f"drawing showed {boundary.count()} snap targets, not 1"
                )
            on = f"a cluster double-clicked beside a snap target ({tool}, point {nth})"
            last = adds_a_point(on, bubble(), tool, nth, (10, 0), clicks=2)
            if last and abs(last["lat"] - target_lat) > 1e-7:
                failures.append(f"a click on {on} did not snap to it")

        start_drawing(page, "Línea")
        canvas.click(position={"x": start[0], "y": start[1]})
        bubble_snaps("Line", nth=2)
        # A closed shape, reported above, leaves no hint bar to read.
        if not drawing(page):
            return
        if not settles(page, lambda: "Longitud: " in line.inner_text()):
            failures.append(
                f"a click on a cluster while drawing added no point: {line.inner_text()!r}"
            )
        else:
            pin_adds_a_point("Line", "while drawing")
            # 8 px under the snap target: a click on the map still snaps to it.
            canvas.click(position={"x": x - 45, "y": y + 18})
            if not settles(page, lambda: len(drawn_points("Line")) == 4):
                failures.append("a click beside a snap target added no point")
            elif abs(drawn_points("Line")[-1]["lat"] - target_lat) > 1e-7:
                failures.append("a click beside a snap target did not snap to it")
        if zoom_now() != zoom:
            failures.append("a click on a cluster while drawing zoomed the map")
        draw_button(page, "Cancelar").click()
        back()
        if not settles(page, lambda: not drawing(page) and bubble()):
            failures.append("the cluster bubble did not come back after drawing")
            return
        # #414: the bubble gives the shape its first point, with no last one to repeat.
        start_drawing(page)
        bubble_snaps("Polygon", nth=1)
        canvas.click(position={"x": start[0], "y": start[1] + 60})
        pin_adds_a_point(
            "Polygon", "double-clicked while drawing", at=(10, 0), clicks=2
        )
        if drawing(page):
            draw_button(page, "Cancelar").click()
        # The double-click may have zoomed the map.
        back()
        if not settles(page, lambda: not drawing(page) and bubble()):
            failures.append("the cluster bubble did not come back after the «Área»")
            return
        page.mouse.click(*bubble())
        if not settles(page, lambda: zoom_now() > zoom):
            failures.append("a click on a cluster after drawing did not zoom the map")
        back()
        canvas.dblclick(position={"x": start[0], "y": start[1]})
        if not settles(page, lambda: zoom_now() > zoom):
            failures.append("a double-click after drawing did not zoom the map")
        back()
    finally:
        if drawing(page):
            draw_button(page, "Cancelar").click()
        page.unroute(BOUNDARIES_READ)
        show_divisions(page, hidden)
        for name in (*names, neighbour):
            retire_the_runs_record(page, name)
            if retired(page, name) is False:
                failures.append(f"{name!r} was left live for the later counts")


# The papers «Imprimir» offers (#323), portrait, in PostScript points: Carta and Legal
# are ANSI 8.5 × 11 in and 8.5 × 14 in, A4 is ISO 216's 210 × 297 mm.
PRINT_PAPERS = {"Carta": (612, 792), "Legal": (612, 1008), "A4": (595.28, 841.89)}
# What of the sheet takes print: the paper less the 10 mm margin PrintForm's `@page` sets.
PRINT_MARGIN_PT = 10 / 25.4 * 72
# What «Imprimir» prints on paper, each of which must fit inside the margin.
PRINT_PARTS = {
    "title": ".territorio-print__title",
    "establishment": ".territorio-print__establishment",
    "legend": ".territorio-print__legend",
    "scale bar": ".leaflet-control-scale",
    "north arrow": ".territorio-print__north",
    "date": ".territorio-print__date",
    "OpenStreetMap credit": ".leaflet-control-attribution",
}
# What paper must not show: Nextcloud's header, the floating controls, the navigation
# and the sidebar.
PRINT_HIDDEN = (
    "#header",
    ".territorio-topbar",
    ".leaflet-control-zoom",
    ".territorio-locate",
    ".territorio-capas-control",
    ".app-navigation",
    SIDEBAR,
)
# Stands in for the browser's print dialog, which a headless browser cannot show.
PRINT_RECORDER = "window.print = () => { window.__territorioPrinted = (window.__territorioPrinted || 0) + 1 }"
# A browser's print layout runs no ResizeObserver and fires no window resize, which
# Leaflet's own `trackResize` answers: while `window.__territorioPrintLayout` is set,
# neither reaches the page.
PRINT_LAYOUT_ONLY = """
window.ResizeObserver = class extends window.ResizeObserver {
    constructor(callback) {
        super((...args) => {
            if (!window.__territorioPrintLayout) {
                callback(...args)
            }
        })
    }
}
window.addEventListener('resize', (event) => {
    if (window.__territorioPrintLayout) {
        event.stopImmediatePropagation()
    }
}, true)
"""
# The [lat, lng] at the centre of the map on screen.
SCREEN_CENTRE = """() => {
    const map = document.querySelector('.leaflet-container')
    const centre = window.__territorioMap.containerPointToLatLng([map.clientWidth / 2, map.clientHeight / 2])
    return [centre.lat, centre.lng]
}"""
# Whether a `.leaflet-tile-loaded` box holds each corner of the map, 2 px in, and how
# far in px [lat, lng] lies from the map's centre, to a hundredth of a px: Leaflet pans
# by whole px, and the projection's round trip adds floating-point noise below that.
VIEW_ON_THE_MAP = """([lat, lng]) => {
    const map = document.querySelector('.leaflet-container')
    const box = map.getBoundingClientRect()
    const tiles = [...document.querySelectorAll('.leaflet-tile-loaded')].map((tile) => tile.getBoundingClientRect())
    const corners = [[box.left + 2, box.top + 2], [box.right - 2, box.top + 2], [box.left + 2, box.bottom - 2], [box.right - 2, box.bottom - 2]]
    const at = window.__territorioMap.latLngToContainerPoint([lat, lng])
    return {
        covered: corners.map(([x, y]) => tiles.some((tile) => tile.left <= x && x <= tile.right && tile.top <= y && y <= tile.bottom)),
        off: Math.round(100 * Math.max(Math.abs(at.x - map.clientWidth / 2), Math.abs(at.y - map.clientHeight / 2))) / 100,
    }
}"""

# What a PDF's first page shows, read with the pdf.js that Nextcloud's own PDF viewer
# ships: its text without spaces, which a ligature splits, and how many px of it, at the
# screen's 96 per inch, lie within 4 of each `#rrggbb` on every channel.
PDF_SHOWS = """async ([pdf, colours]) => {
    const build = '/apps/files_pdfviewer/js/pdfjs/build'
    const { getDocument, GlobalWorkerOptions } = await import(`${build}/pdf.mjs`)
    GlobalWorkerOptions.workerSrc = `${build}/pdf.worker.mjs`
    const sheet = await (await getDocument({ data: Uint8Array.fromBase64(pdf) }).promise).getPage(1)
    const viewport = sheet.getViewport({ scale: 96 / 72 })
    const canvas = new OffscreenCanvas(viewport.width, viewport.height)
    const canvasContext = canvas.getContext('2d')
    await sheet.render({ canvas, canvasContext, viewport }).promise
    const { data } = canvasContext.getImageData(0, 0, canvas.width, canvas.height)
    const near = (colour) => {
        const wanted = [1, 3, 5].map((at) => parseInt(colour.slice(at, at + 2), 16))
        let count = 0
        for (let i = 0; i < data.length; i += 4) {
            count += wanted.every((value, channel) => Math.abs(data[i + channel] - value) <= 4)
        }
        return count
    }
    return {
        text: (await sheet.getTextContent()).items.map((item) => item.str).join('').replace(/\\s/g, ''),
        pixels: Object.fromEntries(colours.map((colour) => [colour, near(colour)])),
    }
}"""


def _pdf_sheets(pdf):
    """How many pages a PDF Chromium wrote holds, and its first page's (width, height) in points."""
    box = re.search(rb"/MediaBox\s*\[\s*0 0 ([\d.]+) ([\d.]+)\s*\]", pdf)
    return len(re.findall(rb"/Type\s*/Page\b", pdf)), box and (
        float(box[1]),
        float(box[2]),
    )


def _fits(page, selector, failures, what):
    """Whether the one element `selector` matches shows inside the viewport."""
    shown = page.locator(selector)
    if shown.count() != 1 or not shown.is_visible():
        failures.append(f"«Imprimir» on {what}: {selector} is not shown once")
        return
    left, top, right, bottom = shown.evaluate_all(BOXES)[0]
    size = page.viewport_size
    # The emulated window is the sheet rounded to whole pixels; the sheet itself is
    # fractional (calc(11in - 2 * 10mm)), so a part at the sheet's own edge can lie
    # a fraction of a pixel past the window. One pixel of room measures the sheet,
    # not the window.
    if left < 0 or top < 0 or right > size["width"] + 1 or bottom > size["height"] + 1:
        failures.append(f"«Imprimir» on {what}: {selector} lies outside the sheet")


def _pdf_shows_the_sheet(page, pdf, size, wanted, what, failures):
    """Whether the PDF of `size` points shows the title, the legend's names and colours and
    the map, not only holds a page of that size (#447)."""
    land = "#" + bytes(OSM_LAND).hex()
    # A page of its own, which no content security policy keeps from loading pdf.js.
    reader = page.context.new_page()
    try:
        reader.goto(f"{BASE}/robots.txt")
        shown = reader.evaluate(
            PDF_SHOWS,
            [
                base64.b64encode(pdf).decode(),
                [land, *(colour for _, colour in wanted["legend"])],
            ],
        )
    finally:
        reader.close()
    texts = [wanted["title"], *(label for label, _ in wanted["legend"])]
    missing = [text for text in texts if "".join(text.split()) not in shown["text"]]
    # A swatch is a circle of 12 px, 113 px in all.
    missing += [
        f"{label}'s {colour}"
        for label, colour in wanted["legend"]
        if shown["pixels"][colour] < 50
    ]
    # The map's tiles are all OSM_LAND but for their grid and what lies on them.
    if shown["pixels"][land] < size[0] * size[1] * (96 / 72) ** 2 / 4:
        missing.append("the map")
    if missing:
        failures.append(f"«Imprimir» on {what}: its PDF does not show {missing}")


def _on_paper(page):
    """What «Imprimir» puts on paper, read under print media emulation."""
    return {
        "title": page.locator(PRINT_PARTS["title"]).inner_text().strip(),
        # The ARIA snapshot reads a name CSS writes too, which inner_text() leaves out.
        "establishment": page.locator(PRINT_PARTS["establishment"])
        .aria_snapshot()
        .removeprefix("- paragraph: "),
        "date": page.locator(PRINT_PARTS["date"]).inner_text().strip(),
        "legend": [
            (
                row.inner_text().strip(),
                _hex_of(
                    row.locator(".territorio-print__swatch").evaluate(
                        "(el) => getComputedStyle(el).backgroundColor"
                    )
                ),
            )
            for row in page.locator(f"{PRINT_PARTS['legend']} li").all()
        ],
    }


def _shows_the_view(page, centre, what, failures, tiled=True):
    """Whether the map lies around `centre`, the [lat, lng] the screen centred: at its
    centre within 1 px and, when `tiled`, each corner on a loaded tile."""
    view = page.evaluate(VIEW_ON_THE_MAP, centre)
    if tiled and not all(view["covered"]):
        failures.append(
            f"{what}: a corner of the map has no .leaflet-tile-loaded under it ({view['covered']})"
        )
    if view["off"] > 1:
        failures.append(
            f"{what}: the screen's centre lies {view['off']:.1f} px from the map's centre"
        )


def _press_imprimir(page, presses, failures):
    """Press the form's «Imprimir» as a browser's print layout meets it: no
    ResizeObserver or window resize from just before the press until the print
    pass ends. Answers the [lat, lng] the screen centred, or None."""
    page.evaluate("window.__territorioPrintLayout = true")
    centre = page.evaluate(SCREEN_CENTRE)
    page.locator(SIDEBAR).get_by_role("button", name="Imprimir", exact=True).click()
    if not settles(
        page, lambda: page.evaluate("window.__territorioPrinted") == presses
    ):
        failures.append("the form's «Imprimir» did not ask the browser to print")
        page.evaluate("window.__territorioPrintLayout = false")
        return None
    return centre


def _a_sheet_of(page, what, size, wanted, failures, centre=None):
    """One paper and orientation: one sheet of `size` points, each part on it and
    printing `wanted`, and nothing of PRINT_HIDDEN. With `centre`, the press
    _press_imprimir answered for: the sheet shows the screen's view around it, and
    `afterprint` fits the screen around it again."""
    width, height = size
    shown = page.viewport_size
    page.set_viewport_size(
        {
            "width": round((width - 2 * PRINT_MARGIN_PT) * 96 / 72),
            "height": round((height - 2 * PRINT_MARGIN_PT) * 96 / 72),
        }
    )
    page.emulate_media(media="print")
    try:
        for selector in PRINT_PARTS.values():
            _fits(page, selector, failures, what)
        if _on_paper(page) != wanted:
            failures.append(
                f"«Imprimir» on {what} printed {_on_paper(page)}, not {wanted}"
            )
        for selector in PRINT_HIDDEN:
            found = page.locator(selector)
            if found.count() == 0:
                failures.append(
                    f"«Imprimir»: {selector} matched nothing, so its absence proves nothing"
                )
            elif any(found.nth(i).is_visible() for i in range(found.count())):
                failures.append(f"«Imprimir» on {what}: {selector} shows on paper")
        if centre is not None:
            _shows_the_view(page, centre, f"«Imprimir» on {what}", failures)
    finally:
        # Under "screen" Chromium's PDF would leave the print styles out.
        page.emulate_media(media="null")
        page.set_viewport_size(shown)
    # Before `afterprint`, so the map still has the size «Imprimir» fitted it to.
    pdf = page.pdf(prefer_css_page_size=True)
    if centre is not None:
        page.evaluate(
            "window.dispatchEvent(new Event('afterprint')); window.__territorioPrintLayout = false"
        )
        # The screen's tiles load after `afterprint`, so only the centre is read.
        _shows_the_view(
            page, centre, f"the screen after printing {what}", failures, tiled=False
        )
    sheets, box = _pdf_sheets(pdf)
    if sheets != 1 or box is None or max(abs(box[0] - width), abs(box[1] - height)) > 1:
        failures.append(
            f"«Imprimir» on {what}: {sheets} sheets of {box}, not one of {size}"
        )
    _pdf_shows_the_sheet(page, pdf, size, wanted, what, failures)


def imprimir_fits_one_sheet(page, failures):
    """#323: «Más ⋯» › «Imprimir» opens its form in the sidebar, from Tabla onto the
    map and over an open record, which comes back when it closes. On Carta, Legal and
    A4, in both orientations, the title, the instance's theming name, the legend of
    the territorial divisions and Categories «Capas» shows, the scale bar, the north
    arrow and the date fit one sheet of that size, and no floating control,
    navigation or sidebar prints; the form's `@page` size leaves with it. Over a card, a click on a
    pin puts that record's card in the form's place (#500). The
    form's «Imprimir», on Carta horizontal and on A4 vertical, prints the screen's
    view: the map fills the sheet around the screen's centre, with no
    ResizeObserver run, as in a browser's print layout. Under the suite's theme the
    sheet carries the centre's name in place of the theming name (#424).

    The sheet count and size come from Chromium's own PDF of the page (its `@page`
    size), and so do the title, the legend and the map it shows, with Nextcloud's blur
    on the app's frame, as in Firefox (#447); where each part lies, from print media emulation in a viewport the size
    of the sheet less its margin. The legend's expected entries and their colours
    come from the taxonomy the page was served, less what «Capas» hid.
    """
    establishment = f"Cesfam de Ensayo de Impresión {RUN}"
    centre_name = f"Cesfam del Tema de la Suite {RUN}"
    title, place = f"Plano de prueba {RUN}", f"Plaza del Navegador {RUN}"
    sidebar = page.locator(SIDEBAR)
    note = sidebar.get_by_text("Incluye leyenda, escala, norte y fecha.", exact=True)
    furniture = page.locator(".territorio-print")
    paper_only = page.locator(f".territorio-print, {PRINT_PARTS['scale bar']}")
    left_out = None
    named = _web_write(
        page,
        "POST",
        "/apps/theming/ajax/updateStylesheet",
        {"setting": "name", "value": establishment},
    )
    if not named.ok:
        failures.append(f"setting the theming name answered {named.status}")
        return
    page.add_init_script(PRINT_RECORDER)
    page.add_init_script(PRINT_LAYOUT_ONLY)
    try:
        _reload_map(page)
        taxonomy = _served_taxonomy(page)
        divisions = [
            s["label"]
            for c in taxonomy
            if c["slug"] == DIVISIONS_SLUG
            for s in c["subcategories"]
        ]
        tree = [c for c in taxonomy if c["slug"] != DIVISIONS_SLUG]
        neutral = _frontend_colour("DEFAULT_SECTOR_COLOUR")
        left_out = next((c["label"] for c in tree if c["subcategories"]), None)
        if left_out is None:
            failures.append(
                "«Imprimir»: the page was served no Category «Capas» can hide"
            )
            return
        toggle_layer(page, "Sector")
        toggle_layer(page, left_out)
        wanted = {
            "title": title,
            "establishment": establishment,
            "date": datetime.date.today().strftime("%d-%m-%Y"),
            "legend": [(label, neutral) for label in divisions if label != "Sector"]
            + [
                (c["label"], c["color"].lower()) for c in tree if c["label"] != left_out
            ],
        }
        centre_on_the_runs_places(page, failures)
        # Nextcloud blurs the frame for this browser because it does not take its user agent
        # for Chrome's.
        if (
            page.locator("#content-vue").evaluate(
                "(el) => getComputedStyle(el).backdropFilter"
            )
            == "none"
        ):
            failures.append(
                "«Imprimir»: #content-vue has no backdrop-filter, so its sheet proves nothing for Firefox"
            )
        page.evaluate(LEAFLET_MAP_FINDER)
        page.evaluate(VIEW_RECORDER)
        open_row(page, place)
        # «Editar» on a Place enters placing (its draft waits for a coordinate), and
        # there a click belongs to the map (#196). The hint's «Cancelar» leaves the
        # mode and keeps a saved record's «Editar» open (App.vue's leaveMapMode): the
        # form the closing step brings back is the one «Editar» left.
        page.locator(".territorio-placing").get_by_role(
            "button", name="Cancelar", exact=True
        ).click()
        canvas = page.locator('[data-testid="map-canvas"]')
        pin = page.locator(f"{PIN}.territorio-pin__dot--selected")

        def landed():
            area, box = canvas.bounding_box(), pin.bounding_box()
            # Leaflet's panBy does not stop a running flyTo, whose next frame would put
            # the pin back: the flight has landed once the map sits at its last moveend.
            return (
                box is not None
                and abs(box["x"] + box["width"] / 2 - area["x"] - area["width"] / 2) < 2
                and page.evaluate(
                    """view => {
                        if (view === null) {
                            return false
                        }
                        const map = window.__territorioMap
                        const middle = map.latLngToContainerPoint([
                            (view.south + view.north) / 2,
                            (view.west + view.east) / 2,
                        ])
                        return view.zoom === map.getZoom()
                            && middle.distanceTo(map.getSize().divideBy(2)) < 2
                    }""",
                    _last_view(page),
                )
            )

        if not settles(page, landed, timeout=6_000):
            failures.append(f"opening {place!r}'s row did not land the map on its pin")
            return
        try:
            _more(page, "Imprimir")
        except PlaywrightTimeout:
            failures.append("«Más ⋯» offers no «Imprimir»")
            return
        if not settles(page, note.is_visible):
            failures.append(
                "«Imprimir» opened no form with «Incluye leyenda, escala, norte y fecha.»"
            )
            return
        if any(paper_only.nth(i).is_visible() for i in range(paper_only.count())):
            failures.append(
                "«Imprimir»'s header, footer, north arrow or scale bar shows on screen"
            )
        if not page.evaluate(LEAFLET_MAP_FINDER):
            failures.append(
                "«Imprimir»: the check could not reach the page's Leaflet map"
            )
            return
        sidebar.get_by_label("Título").fill(title)
        presses = 0
        for paper, (short, long) in PRINT_PAPERS.items():
            for orientation, size in (
                ("Horizontal", (long, short)),
                ("Vertical", (short, long)),
            ):
                for label in (paper, orientation):
                    sidebar.locator(".checkbox-radio-switch").filter(
                        has_text=label
                    ).locator(".checkbox-radio-switch__text").click()
                    settles(page, sidebar.get_by_role("radio", name=label).is_checked)
                centre = None
                if (paper, orientation) in (
                    ("Carta", "Horizontal"),
                    ("A4", "Vertical"),
                ):
                    presses += 1
                    centre = _press_imprimir(page, presses, failures)
                _a_sheet_of(
                    page,
                    f"{paper} {orientation.lower()}",
                    size,
                    wanted,
                    failures,
                    centre,
                )
        # The suite's theme names the centre in this variable, which its top bar shows
        # (gestion-aio's aps/provisionador/steps/theme.py writes it in site.css).
        suite = page.add_style_tag(
            content=f':root {{ --aps-establishment: "{centre_name}"; }}'
        )
        _a_sheet_of(
            page,
            "A4 vertical under the suite's theme",
            PRINT_PAPERS["A4"],
            wanted | {"establishment": centre_name},
            failures,
        )
        suite.evaluate("(style) => style.remove()")
        page.locator(SIDEBAR_CLOSE).first.click()
        if not settles(
            page,
            lambda: form_field(page, "Nombre").count() == 1 and furniture.count() == 0,
        ):
            failures.append(
                f"closing «Imprimir» did not bring back {place!r} or left its header and footer"
            )
        elif form_field(page, "Nombre").input_value() != place:
            failures.append(
                f"closing «Imprimir» brought back {form_field(page, 'Nombre').input_value()!r}, not {place!r}"
            )
        # The last sheet was A4 vertical; with the form closed its `@page` goes, and
        # Chromium prints on its own default, Carta vertical.
        _, box = _pdf_sheets(page.pdf(prefer_css_page_size=True))
        if box != PRINT_PAPERS["Carta"]:
            failures.append(f"closing «Imprimir» left its `@page` size: {box}")
        # The card, since an open form keeps a click on the map from opening a record (#516).
        page.locator(".territorio-detail__actions").get_by_role(
            "button", name="Cancelar", exact=True
        ).click()
        _more(page, "Imprimir")
        note.wait_for()
        if _click_a_pin(page, pin, f"{place!r}'s pin under «Imprimir»", failures) and (
            not settles(page, lambda: card_names(page, place), timeout=6_000)
            or furniture.count() > 0
        ):
            failures.append(
                f"with «Imprimir» open, a click on {place!r}'s pin left "
                f"{card_name(page).all_inner_texts()} open, not its card (#500)"
            )
    finally:
        dismiss(page)
        if left_out is not None:
            toggle_layer(page, left_out)
        show_divisions(page, ["Sector"])
        _web_write(page, "POST", "/apps/theming/ajax/undoChanges", {"setting": "name"})


def _click_a_pin(page, pin, what, failures):
    """Click `pin` once it is one pin of its own where a click reaches it.

    Waited for first, so a red is the answer to what a pin click does and not a pin
    hidden in a bubble, under the topbar or off the canvas, nor a thirty-
    second Playwright timeout. Says why in `failures` and returns False if not.
    Other pins in view do not matter: `pin` alone has to be unambiguous.
    """
    canvas = page.locator('[data-testid="map-canvas"]')

    def reachable():
        if pin.count() != 1:
            return False
        area, box = canvas.bounding_box(), pin.bounding_box()
        # Below the topbar and the navigation's toggle (MAP_CLEAR's y), and inside the
        # canvas: with a form in the sidebar, the pin a row click centred sits left of
        # MAP_CLEAR's x, and the click itself still refuses a pin something covers.
        return box is not None and (
            area["x"] <= box["x"]
            and area["y"] + MAP_CLEAR["y"] <= box["y"]
            and box["x"] + box["width"] <= area["x"] + area["width"]
            and box["y"] + box["height"] <= area["y"] + area["height"]
        )

    if not settles(page, reachable, timeout=6_000):
        drawn = pin.count()
        failures.append(
            f"{what}: {drawn} pins match, "
            + (
                f"the one at {pin.bounding_box()} is not on the map canvas "
                f"{canvas.bounding_box()} beside the navigation"
                if drawn == 1
                else "expected exactly one unclustered pin"
            ),
        )
        return False

    try:
        pin.click(timeout=5_000)
    except PlaywrightTimeout:
        failures.append(f"{what}: the pin is on the canvas but cannot be clicked")
        return False
    page.wait_for_timeout(600)
    return True


def _a_pin_click_is_a_map_click_while_placing(page, failures):
    """#196: while a draft waits for its coordinate, a pin is the map at that pin.

    A Leaflet Marker does not bubble its click to the map, so a pin opened its own
    record instead and the typed draft was replaced with no word said. The same pin
    with no record open opens its card (#470).
    """
    plaza, typed = f"Plaza del Navegador {RUN}", f"Prueba de clic {RUN}"
    stored = registry_feature(page, plaza)
    if stored is None:
        failures.append(
            f"{plaza!r} is not in the Registry, so the pin click checks could not run"
        )
        return
    lon0, lat0 = stored["geometry"]["coordinates"]
    title = card_name(page)

    _only_on_the_map(page, plaza)
    try:
        # Its row flies the map to it (selectAndPan), and the list's search leaves it the only pin.
        rows_holding(page, plaza).first.click()
        page.wait_for_timeout(1500)
        dismiss(page)

        start_a_place(page)
        form_field(page, "Nombre").fill(typed)
        if not _click_a_pin(
            page,
            page.locator(PIN),
            f"{plaza!r}'s pin with a new record's form open",
            failures,
        ):
            return

        open_optional_fields(page)
        name, lat, lon = (
            form_field(page, label) for label in ("Nombre", "Latitud", "Longitud")
        )
        if name.count() == 0 or name.input_value() != typed:
            failures.append(
                f"a click on {plaza!r}'s pin replaced the new record's form with "
                f"{title.first.inner_text().strip() if title.count() > 0 else 'nothing'!r} (#196)",
            )
        else:
            try:
                placed = float(lat.input_value()), float(lon.input_value())
                off = abs(placed[0] - lat0) > 1e-7 or abs(placed[1] - lon0) > 1e-7
            except ValueError:
                placed, off = (lat.input_value(), lon.input_value()), True
            if off:
                failures.append(
                    f"a click on {plaza!r}'s pin filled «Latitud»/«Longitud» with {placed}, "
                    f"expected its coordinate {lat0}, {lon0} (#196)",
                )
        if (
            page.get_by_role("button", name="Editar", exact=True).count() > 0
            or page.locator(".territorio-detail__inspection").count() > 0
        ):
            failures.append(
                f"a click on {plaza!r}'s pin with a new record's form open showed a read-only card (#196)"
            )
        # Cancelled, never saved: closing the sidebar drops the new record's draft.
        dismiss(page)

        # With no record open, the same pin opens its card (#470).
        if _click_a_pin(
            page, page.locator(PIN), f"{plaza!r}'s pin with no record open", failures
        ) and not settles(page, lambda: card_names(page, plaza), timeout=6_000):
            failures.append(
                f"a click on {plaza!r}'s pin with no record open did not open its card"
            )
    finally:
        dismiss(page)
        _whole_map(page)
        page.wait_for_timeout(400)


def a_pin_opens_its_record_while_a_place_card_is_open(page, failures):
    """#196 next to #194: with a saved Place's read-only card open, a pin opens its own record.

    That card waits for no coordinate, so a pin click there is «open this
    record», never a placement; were it one, every pin click made with a card
    open would move the Place behind it.

    Two Places of its own 167 m apart, off
    the diagonal the run's other Places sit on: at the zoom 17 a row flies to,
    that is two pins and never one bubble.
    """
    names = (f"Pin {RUN} A", f"Pin {RUN} B")
    typed = {
        names[0]: ("-33.5600000", "-70.5200000"),
        names[1]: ("-33.5600000", "-70.5182000"),
    }
    for name, (lat, lon) in typed.items():
        create_a_place(page, name, failures, lat=lat, lon=lon)

    try:
        page.locator(SEARCH).fill(f"Pin {RUN}")
        row = page.locator(ROWS).filter(has=page.get_by_text(names[0], exact=True))
        zoom_out_until(page, lambda: row.count() == 1)
        if row.count() != 1:
            failures.append(
                f"{names[0]!r} is not in the list, so the read-only card pin check could not run"
            )
            return
        row.click()
        page.wait_for_timeout(1500)

        selected = page.locator(f"{PIN}.territorio-pin__dot--selected")
        if not settles(page, lambda: selected.count() == 1, timeout=6_000):
            failures.append(f"{names[0]!r} opened from its row did not select its pin")
            return
        if not _click_a_pin(
            page,
            page.locator(f"{PIN}:not(.territorio-pin__dot--selected)"),
            f"{names[1]!r}'s pin with {names[0]!r}'s read-only card open",
            failures,
        ):
            return

        if not settles(page, lambda: card_names(page, names[1]), timeout=6_000):
            failures.append(
                f"a click on {names[1]!r}'s pin with {names[0]!r}'s read-only card open did not open it: "
                f"the sidebar shows {card_name(page).all_inner_texts()} (#196, #194)",
            )

        lat, lon = typed[names[0]]
        coordinates = (
            (registry_feature(page, names[0]) or {}).get("geometry") or {}
        ).get("coordinates")
        if (
            coordinates is None
            or abs(coordinates[0] - float(lon)) > 1e-7
            or abs(coordinates[1] - float(lat)) > 1e-7
        ):
            failures.append(
                f"{names[0]!r} is stored at {coordinates}, not where it was typed: {lon}, {lat}"
            )
    finally:
        for name in names:
            retire_the_runs_record(page, name)
        page.locator(SEARCH).fill("")
        page.wait_for_timeout(400)


def the_assignment_is_shown_and_not_editable(page, failures):
    """#11: Sector and Unidad Vecinal are shown, never typed (ADR-0008)."""
    name = f"Plaza del Navegador {RUN}"
    bring_into_the_list(page, name)
    rows_holding(page, name).first.click()
    chips = page.locator(".territorio-detail__place-chip")
    for said in ("Sector:", "UV:"):
        if not settles(
            page,
            lambda said=said: chips.filter(has_text=said).count() == 1,
            timeout=5_000,
        ):
            failures.append(f"the card shows no «{said}» of the record")

    # The form leaves both to the card (#472).
    edit(page)
    form_field(page, "Nombre").wait_for()
    form = page.locator(".territorio-detail")
    for said in ("Sector:", "Unidad Vecinal:"):
        if form.get_by_text(said).count() > 0:
            failures.append(f"the form still shows «{said}» (#472)")

    # The criterion is that there is nowhere to type one. Any input carrying the
    # word would be exactly the promise ADR-0008 says the app cannot keep.
    for label in ("Sector", "Unidad Vecinal"):
        if page.get_by_role("textbox", name=label, exact=True).count() > 0:
            failures.append(f"{label} is an editable field, which ADR-0008 forbids")

    dismiss(page)


def _card_about(page, stored):
    """What a card's second line says of `stored`, read from the served taxonomy:
    Category · Subcategory."""
    return next(
        f"{category['label']} · {subcategory['label']}"
        for category in served_taxonomy(page)
        for subcategory in category["subcategories"]
        if subcategory["id"] == stored["subcategoryId"]
    )


def _retirar_retires_and_deshacer_restores(page, name, failures):
    """After «Retirar»: a «Retirado» toast, `name` Retired in the Registry, its pin and its card gone, with no second click; then «Deshacer» brings both back (#316)."""
    said = toast(page, "Retirado").filter(has=page.get_by_role("button", name=UNDO))
    if not settles(page, lambda: said.count() == 1, timeout=6_000):
        failures.append(
            f"«Retirar» showed {said.count()} «Retirado» toasts with «Deshacer», not 1 (#316)"
        )
        return False
    if not settles(
        page,
        lambda: (
            retired(page, name) is True
            and page.locator(PIN).count() == 0
            and page.locator(SIDEBAR).count() == 0
        ),
        timeout=6_000,
    ):
        failures.append(
            f"«Retirar» did not retire {name!r} at once: the Registry says "
            f"retired={retired(page, name)!r}, {page.locator(PIN).count()} pins and "
            f"{page.locator(SIDEBAR).count()} cards are open (#316)"
        )
        return False

    said.get_by_role("button", name=UNDO).click()
    if not settles(
        page,
        lambda: retired(page, name) is False and page.locator(PIN).count() == 1,
        timeout=6_000,
    ):
        failures.append(
            f"«Deshacer» after «Retirar» did not bring {name!r} back: the Registry "
            f"says retired={retired(page, name)!r} and {page.locator(PIN).count()} pins are drawn (#316)"
        )
        return False
    return True


def _a_retired_record_shows_nowhere(page, name, failures):
    """#318: with the map narrowed to `name` and the Registry saying it is Retired, no
    pin, no list row and no Tabla row show it, and the list offers no Retirados toggle."""
    to_list(page)
    in_view = page.locator(".territorio-list__in-view")
    if not settles(
        page,
        lambda: (
            retired(page, name) is True
            and page.locator(PIN).count() == 0
            and in_view.count() == 1
        ),
        timeout=6_000,
    ):
        failures.append(
            f"{name!r} is not Retired with its pin gone, or the list is not drawn (#318)"
        )
        return
    toggles = page.get_by_role(
        "button", name=re.compile("^Ver (retirados|activos)$")
    ).count()
    rows = rows_holding(page, name).count()
    if toggles > 0 or rows > 0:
        failures.append(
            f"the list shows the Retired {name!r} in {rows} rows and offers {toggles} "
            "buttons that switch to the retired records (#318)"
        )
    _pane(page, "Tabla")
    live = _live_names(page)
    if name in live or not settles(
        page, lambda: _tabla_names(page) == live, timeout=5_000
    ):
        failures.append(
            f"with {name!r} Retired the Tabla does not draw the {len(live)} live records (#318)"
        )
    _pane(page, "Mapa")


def a_pin_card_retires_and_deshacer_restores(page, errors, failures):
    """#316, #470: a Place's card says what it is, over its actions and its tabs, its
    «Editar» opens the Place's form, and its «Retirar» retires at once, with «Deshacer»
    to bring it back. Each step is read back from the Registry.

    A refused retire leaves the Place live and a refused restore leaves it
    Retired, each saying so in a toast. The Place ends Retired, and shows nowhere.
    """
    name = f"Tarjeta {RUN}"
    create_a_place(page, name, failures, lon=f"-70.5{340 + NUDGE}")
    stored = registry_feature(page, name)
    if stored is None:
        failures.append(
            f"{name!r} is not in the Registry, so the card checks could not run"
        )
        return

    url = feature_route(stored["id"])
    card = page.locator(SIDEBAR)
    retire = sidebar_retire(page)

    def refused(route, button, said, what):
        with refused_requests(page, errors, route, 500, body="{}"):
            button.click()
            if not settles(page, lambda: toast(page, said).count() > 0, timeout=6_000):
                failures.append(f"a refused {what} said nothing (#316)")

    _only_on_the_map(page, name)
    try:
        if not open_card(page, name, "with nothing open", failures):
            return
        about = page.locator(CARD_ABOUT)
        expected = _card_about(page, stored)
        if about.inner_text().strip() != expected:
            failures.append(
                f"{name!r}'s card says {about.inner_text().strip()!r}, not {expected!r} (#316)"
            )
        if (
            page.locator(CARD_NAME)
            .locator("xpath=ancestor::header")
            .locator(".territorio-list__swatch--dot svg")
            .count()
            != 1
        ):
            failures.append(f"{name!r}'s card shows no Category icon (#470)")
        lines = (
            card_name(page),
            about,
            card.get_by_role("button", name="Editar", exact=True),
            card.get_by_role("tab", name="Detalles"),
        )
        tops = [line.bounding_box()["y"] for line in lines]
        if tops != sorted(set(tops)):
            failures.append(
                f"{name!r}'s card does not read name, Category, actions, tabs from top to bottom: {tops} (#470)"
            )

        retire.click()
        if not _retirar_retires_and_deshacer_restores(page, name, failures):
            return

        if not open_card(page, name, "after «Deshacer»", failures):
            return
        card.get_by_role("button", name="Editar", exact=True).click()
        # Latitud first: the read-only sidebar has no field, and a field read waits for one.
        if not settles(
            page,
            lambda: (
                page.get_by_label("Latitud").count() > 0
                and form_field(page, "Nombre").input_value().strip() == name
            ),
            timeout=6_000,
        ):
            failures.append(f"«Editar» on {name!r}'s card did not open its form (#316)")
            return
        dismiss(page)

        if not open_card(page, name, "with deleting refused", failures):
            return
        refused(url, retire, "No se pudo retirar el registro.", "«Retirar»")
        if retired(page, name) is not False or page.locator(PIN).count() != 1:
            failures.append(f"a refused «Retirar» took {name!r} off the map (#316)")
            return

        retire.click()
        undo = toast(page, "Retirado").get_by_role("button", name=UNDO)
        if not settles(page, lambda: undo.count() == 1, timeout=6_000):
            failures.append(
                f"«Retirar» on {name!r}'s card showed {undo.count()} «Deshacer», not 1 (#316)"
            )
            return
        refused(
            f"{url}/restore",
            undo,
            "No se pudo restaurar el registro.",
            "«Deshacer»",
        )
        if retired(page, name) is not True:
            failures.append(f"a refused «Deshacer» brought {name!r} back (#316)")
            return
        _a_retired_record_shows_nowhere(page, name, failures)
    finally:
        dismiss(page)
        _whole_map(page)


# How far a check drags a pin: right and down, so a moved Place lies east and south.
DRAG = (60, 40)


def _pane_offset(page):
    """How far Leaflet has panned the map: its map pane's translation, in pixels."""
    return page.locator(".leaflet-map-pane").evaluate(
        "(pane) => { const m = new DOMMatrix(getComputedStyle(pane).transform); return [m.m41, m.m42] }"
    )


def _middle(locator):
    """The middle of the one element `locator` matches; None while it matches another count."""
    box = locator.bounding_box() if locator.count() == 1 else None
    return box and middle_of(box)


def _at(locator, spot):
    """Whether the one element `locator` matches has its middle within 3 px of `spot`."""
    middle = _middle(locator)
    return bool(middle) and abs(middle[0] - spot[0]) + abs(middle[1] - spot[1]) < 4


def a_place_moves_from_its_pin_card(page, errors, failures):
    """#317: «Mover» on a Place's card lets that pin drag. The drop is stored at once as
    a Revision, says «Movido» with «Deshacer», and «Deshacer» writes the earlier coordinate
    back as another Revision. The card follows: its Unidad Vecinal, Historial and «Latitud».

    With no «Mover», and after Esc, dragging the pin pans the map and writes nothing;
    closing the card ends «Mover» too. From the Tabla, «Mover» shows Mapa first. «Mover»
    brings a pin in a cluster bubble back into sight, and meanwhile a click on another pin
    opens nothing. A
    refused move says so and draws the pin back where the Registry holds it. Of two moves
    in flight, an earlier answer that lands last changes nothing. A pin that sits in a
    cluster bubble when «Mover» ends pans the map after it. The records end Retired.
    """
    name = f"Movible {RUN}"
    # Its name holds «Movible»'s, so the map narrowed to «Movible» draws it too.
    nearby = f"{name} contiguo"
    # Its east edge lies 0.0003° east of the Place, about 28 px at zoom 17: DRAG crosses it.
    unidad = f"UV de mover {RUN}"
    lon0, lat0 = -70.5 - (350 + NUDGE) / 10_000, -33.5 - (300 + NUDGE) / 10_000
    if not import_dataset(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {
                            "id": f"movible-{RUN}",
                            "name": unidad,
                            "category": "division_territorial",
                            "subcategory": "unidad_vecinal",
                        },
                        "geometry": _a_boundary_box(lat0 - 0.005, lon0 - 0.0097),
                    }
                ],
            }
        ),
        f"movible-{RUN}",
        boundary=False,
    ):
        failures.append(f"could not import {unidad!r} for «Mover» to leave (#470)")
        return
    create_a_place(page, name, failures, lon=f"-70.5{350 + NUDGE}")
    stored = registry_feature(page, name)
    if stored is None:
        failures.append(
            f"{name!r} is not in the Registry, so «Mover» could not be checked"
        )
        return

    pin = page.locator(PIN)
    mover = page.locator(SIDEBAR).get_by_role("button", name="Mover", exact=True)
    moving = page.locator(MOVING_PIN)
    chip = page.locator(".territorio-detail__place-chip", has_text="UV:")
    entries = page.locator(f"{SIDEBAR} .territorio-history__entry")
    said = toast(page, "Movido").filter(has=page.get_by_role("button", name=UNDO))
    latitud = form_field(page, "Latitud")

    def where():
        return registry_feature(page, name)["geometry"]["coordinates"]

    def revisions():
        return len(served_history(page, stored["id"]))

    def still():
        return held_still(page, lambda: _pane_offset(page))

    def in_unidad(said, when):
        if not settles(
            page,
            lambda: chip.count() == 1 and chip.inner_text().strip() == f"UV: {said}",
            timeout=6_000,
        ):
            failures.append(
                f"{name!r}'s card says {chip.all_inner_texts()} {when}, not «UV: {said}» (#470)"
            )

    def says_latitud(lat):
        return settles(
            page,
            lambda: (
                latitud.count() == 1 and abs(float(latitud.input_value()) - lat) < 1e-7
            ),
            timeout=6_000,
        )

    def lists_revisions(when):
        if not settles(page, lambda: entries.count() == revisions(), timeout=6_000):
            failures.append(
                f"Historial lists {entries.count()} Revisions {when}, "
                f"the Registry served {revisions()} (#317)"
            )

    def pans(when, sign, drawn=1):
        """Drag the easternmost of `drawn` pins, the Place's, `sign` times DRAG: the map
        pans, and the Registry keeps the Place."""
        if not settles(page, lambda: pin.count() == drawn, timeout=6_000):
            failures.append(f"{pin.count()} pins are drawn, not {drawn} {when} (#317)")
            return
        start, kept, count = still(), where(), revisions()
        east = max(
            (each.bounding_box() for each in pin.all()), key=lambda box: box["x"]
        )
        drag_by(page, east, sign * DRAG[0], sign * DRAG[1], lambda: _pane_offset(page))
        if not settles(
            page,
            lambda: all(
                (now - then) * sign >= step / 2
                for now, then, step in zip(_pane_offset(page), start, DRAG)
            ),
            timeout=6_000,
        ):
            failures.append(
                f"dragging {name!r}'s pin {when} did not pan the map (#317)"
            )
        elif (where(), revisions()) != (kept, count):
            failures.append(
                f"dragging {name!r}'s pin {when} moved it in the Registry (#317)"
            )

    def armed(when):
        """«Mover» on the card, opened if it is not; the map pane's translation once it
        holds still, or None."""
        if not card_names(page, name) and not open_card(page, name, when, failures):
            return None
        if not settles(page, lambda: mover.count() == 1, timeout=6_000):
            failures.append(f"{name!r}'s card {when} offers no «Mover» (#317)")
            return None
        mover.click()
        return still()

    def drop(when):
        """«Mover», then drag: stored east and south with «Movido», the map unpanned."""
        # An earlier drop's toast stays up for seconds.
        close_each(page, said.get_by_role("button", name=CLOSE))
        start = armed(when)
        if start is None:
            return None
        kept, count, (x, y) = where(), revisions(), _middle(pin)
        drag_by(page, pin.bounding_box(), *DRAG)
        if not settles(
            page, lambda: said.count() == 1 and where() != kept, timeout=6_000
        ):
            failures.append(
                f"dropping {name!r}'s pin {when} showed {said.count()} «Movido» with "
                f"«Deshacer» and left it at {where()} in the Registry (#317)"
            )
            return None
        moved = where()
        if moved[0] <= kept[0] or moved[1] >= kept[1] or revisions() != count + 1:
            failures.append(
                f"dropping {name!r}'s pin {when} east and south stored {moved} from {kept}, "
                f"with {revisions() - count} Revisions, not 1 (#317)"
            )
        if _pane_offset(page) != start or not settles(
            page, lambda: _at(pin, (x + DRAG[0], y + DRAG[1])), timeout=6_000
        ):
            failures.append(
                f"{name!r}'s pin is not drawn where it was dropped {when} (#317)"
            )
        return moved

    def overtaken(sign, status):
        """Two moves in flight, `sign` times DRAG each: the second is stored, then the first is
        answered `status` with the record as it was. The pin stays at the second drop, with 1
        new Revision."""
        before, count = registry_feature(page, name), revisions()
        when = f"of two moves, the first answered {status} last"
        with (
            expected_console_errors(errors, status),
            hold(page, feature_route(stored["id"]), "PUT") as (held, _),
        ):
            for _move in range(2):
                if armed(f"for each {when}") is None:
                    _disarm_mover(page)
                    return
                x, y = _middle(pin)
                drag_by(page, pin.bounding_box(), sign * DRAG[0], sign * DRAG[1])
            if not settles(page, lambda: len(held) == 2, timeout=6_000):
                failures.append(f"{len(held)} PUTs held, not 2, {when} (#317)")
                # The drag that never dropped left «Mover» armed.
                _disarm_mover(page)
                return
            held.pop().continue_()
            if not settles(
                page,
                lambda: where() != before["geometry"]["coordinates"],
                timeout=6_000,
            ):
                failures.append(f"the second {when} is not in the Registry (#317)")
                return
            with page.expect_response(
                lambda response: (
                    response.request.method == "PUT" and response.status == status
                )
            ):
                held.pop().fulfill(status=status, json=before)
            painted(page)
            if revisions() != count + 1 or not _at(
                pin, (x + sign * DRAG[0], y + sign * DRAG[1])
            ):
                failures.append(
                    f"the first {when} left {revisions() - count} new Revisions and the pin "
                    f"at {_middle(pin)}, not 1 and the second drop (#317)"
                )

    _only_on_the_map(page, name)
    try:
        pans("with no «Mover»", 1)
        if armed("before Esc") is None:
            return
        page.keyboard.press("Escape")
        pans("after «Mover» and Esc", -1)
        _pane(page, "Tabla")
        if armed("from the Tabla") is None:
            return
        canvas = page.locator('[data-testid="map-canvas"]')
        if not settles(
            page, lambda: canvas.is_visible() and moving.count() == 1, timeout=6_000
        ):
            failures.append(
                f"«Mover» from the Tabla left Mapa {'shown' if canvas.is_visible() else 'hidden'} "
                f"with {moving.count()} pins to drag, not 1 (#470)"
            )
        page.keyboard.press("Escape")
        if armed("before its card closes") is None:
            return
        if moving.count() != 1:
            failures.append(f"«Mover» left {moving.count()} pins to drag, not 1 (#317)")
        page.locator(SIDEBAR_CLOSE).click()
        if not settles(page, lambda: moving.count() == 0, timeout=5_000):
            failures.append(f"closing {name!r}'s card left «Mover» on (#470)")
        map_holds_still(page)

        if not open_card(page, name, "after «Mover» ended", failures):
            return
        in_unidad(unidad, "before «Mover»")
        if drop("out of its Unidad Vecinal") is None:
            return
        in_unidad("sin asignar", "after «Mover»")
        open_tab(page, "Historial")
        lists_revisions("after «Mover»")
        # The open record narrows the canvas: pan the pin clear of MAP_CLEAR.
        pans("with Historial open", 2)

        before = where()
        moved = drop("with Historial open")
        if moved is None:
            return
        lists_revisions("after «Mover» with Historial open")
        open_tab(page, "Detalles")
        edit(page)
        if not says_latitud(moved[1]):
            failures.append(f"«Latitud» does not follow «Mover» to {moved[1]} (#317)")
        count = revisions()
        said.get_by_role("button", name=UNDO).click()
        if not settles(
            page, lambda: where() == before and revisions() == count + 1, timeout=6_000
        ):
            failures.append(
                f"«Deshacer» after «Mover» left {name!r} at {where()} with "
                f"{revisions() - count} new Revisions, not at {before} with 1 (#317)"
            )
        elif not says_latitud(before[1]):
            failures.append(
                f"«Latitud» does not follow «Deshacer» to {before[1]} (#317)"
            )
        dismiss(page)

        if armed("with moving refused") is None:
            return
        kept, count, start = where(), revisions(), _middle(pin)
        refusal = "No se pudo mover el registro."
        url = feature_route(stored["id"])
        with refused_requests(page, errors, url, 500, body="{}"):
            drag_by(page, pin.bounding_box(), *DRAG)
            if not settles(
                page, lambda: toast(page, refusal).count() > 0, timeout=6_000
            ):
                failures.append("a refused «Mover» said nothing (#317)")
        if said.count() > 0:
            failures.append(f"a refused «Mover» showed {said.count()} «Movido» (#317)")
        if (where(), revisions()) != (kept, count) or not settles(
            page, lambda: _at(pin, start), timeout=6_000
        ):
            failures.append(
                f"a refused «Mover» left {name!r} at {where()} in the Registry and its pin at "
                f"{_middle(pin)}, not at {kept} and {start} (#317)"
            )

        overtaken(1, 500)
        overtaken(-1, 200)

        # A pin inside a cluster bubble when «Mover» ends: Leaflet adds it back undraggable.
        lon, lat = where()
        if armed("before its pin joins a cluster bubble") is None:
            return
        # 0.0012° west: 112 px off at zoom 17, past markercluster's 80 px; 56 px at zoom 16.
        status = store_a_place(
            page, nearby, stored["subcategoryId"], [lon - 0.0012, lat]
        )
        if status // 100 != 2:
            failures.append(f"storing {nearby!r} answered {status} (#317)")
            return
        if not zoom_out_until(page, lambda: pin.count() == 0):
            failures.append(f"{name!r}'s pin never joined a cluster bubble (#317)")
            return
        page.keyboard.press("Escape")
        mover.click()
        if not settles(
            page, lambda: moving.count() == 1 and pin.count() == 2, timeout=6_000
        ):
            failures.append(
                f"«Mover» did not bring {name!r}'s pin out of its cluster bubble (#470)"
            )
            return
        other = page.locator(f"{MARKERS}:not({MOVING_PIN}) {PIN}")
        if not _click_a_pin(page, other, f"{nearby!r}'s pin during «Mover»", failures):
            return
        if not card_names(page, name) or moving.count() != 1:
            failures.append(
                f"a click on {nearby!r}'s pin during «Mover» opened {card_name(page).all_inner_texts()} (#470)"
            )
        if not zoom_out_until(page, lambda: pin.count() == 0):
            failures.append(f"{name!r}'s pin did not go back to its bubble (#317)")
            return
        dismiss(page)
        zoom_until(page, lambda: pin.count() == 2, ".leaflet-control-zoom-in")
        pans("after «Mover» ended in a cluster bubble", 1, drawn=2)
    finally:
        dismiss(page)
        _whole_map(page)
        retire_in_the_registry(page, unidad)
        # The nearby Place first: rows holding «Movible»'s name hold its name too.
        if retired(page, nearby) is False:
            retire_the_runs_record(page, nearby)
        retire_the_runs_record(page, name)


def the_card_shows_what_is_recorded(page, failures):
    """#471: a card shows every field the record has, in one order and with nothing to
    unfold, then its Sector and Unidad Vecinal, then «Último cambio». A phone and an email
    are links, and a stored text that is neither stays text."""
    west, south = -70.93, -33.93
    everything = {
        "address": "Pasaje Ficha 471",
        "opening_hours": "Lunes a viernes, 9 a 18 h",
        "phone": "+56 (63) 200-0111",
        "email": "ficha.471+cesfam@example.org",
        "contact_person": "Persona de Prueba",
        "contact_role": "Encargada de prueba",
        "notes": "Entrada por el costado",
        "source": "Catastro de prueba",
    }
    source = ["Fuente", everything["source"]]
    lines = [
        ["Dirección", everything["address"]],
        ["Horario", everything["opening_hours"]],
        ["Teléfono", everything["phone"]],
        ["Correo", everything["email"]],
        [
            "Persona de contacto",
            f"{everything['contact_person']}\n{everything['contact_role']}",
        ],
        ["Notas", everything["notes"]],
        source,
    ]
    links = ["tel:+56632000111", "mailto:ficha.471+cesfam@example.org"]
    # 0.01° along a meridian, and a square of 0.01° at 33.93° S, on a sphere of 6,371 km.
    route = {"type": "LineString", "coordinates": [[west, south], [west, south + 0.01]]}
    drawn = {
        "completa": ("salud", "farmacia", everything, lines, links),
        "línea": (
            "movilidad_transporte",
            "ciclovia",
            {"contact_role": everything["contact_role"], "source": source[1]},
            [
                ["Persona de contacto", everything["contact_role"]],
                source,
                ["Longitud", "1,11 km"],
            ],
            [],
        ),
        "superficie": (
            "deporte_recreacion",
            "plaza",
            {"source": source[1]},
            [source, ["Superficie", "102,6 ha"]],
            [],
        ),
    } | {
        f"rechazo {n}": (
            "salud",
            "farmacia",
            {"phone": phone, "email": email, "source": source[1]},
            [["Teléfono", phone], ["Correo", email], source],
            [],
        )
        for n, (phone, email) in enumerate(
            (
                ("javascript:alert(1)", "javascript:alert(1)@example.org"),
                ("63 2 000 111 63 2 000 112", "a@example.org?bcc=b@example.org"),
                ("-", "-"),
                ("2345678 2345679", "-"),
                ("63 2000111 - 131", "-"),
                ("+56 63 2000111 - 131", "-"),
            )
        )
    }
    drawn |= {
        f"llamada {n}": (
            "salud",
            "farmacia",
            {"phone": phone, "source": source[1]},
            [["Teléfono", phone], source],
            [href],
        )
        for n, (phone, href) in enumerate(
            (
                ("600 360 7777", "tel:6003607777"),
                ("+54 9 11 2345 6789", "tel:+5491123456789"),
            )
        )
    }
    shapes = {"línea": route, "superficie": _a_boundary_box(south, west)}
    names = {what: f"Ficha {RUN} {what}" for what in drawn}
    seeded = import_dataset(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {
                            "id": f"ficha-{n}-{RUN}",
                            "name": names[what],
                            "category": category,
                            "subcategory": subcategory,
                            **fields,
                        },
                        "geometry": shapes.get(
                            what,
                            {"type": "Point", "coordinates": [west, south - n / 1000]},
                        ),
                    }
                    for n, (what, (category, subcategory, fields, *_)) in enumerate(
                        drawn.items()
                    )
                ],
            }
        ),
        f"ficha-{RUN}",
        boundary=False,
    )
    if not seeded:
        failures.append("could not import the records whose cards are read (#471)")
        return
    _reload_map(page)
    try:
        for what, (_, _, _, wanted, hrefs) in drawn.items():
            name = names[what]
            bring_into_the_list(page, name)
            rows_holding(page, name).first.click()
            if not settles(
                page,
                lambda name=name, wanted=wanted: (
                    card_names(page, name) and card_lines(page) == wanted
                ),
                timeout=6_000,
            ):
                failures.append(
                    f"{name!r}'s card shows {card_lines(page)}, not {wanted} (#471)"
                )
            if card_links(page) != hrefs:
                failures.append(
                    f"{name!r}'s card links to {card_links(page)}, not {hrefs} (#471)"
                )
            if what != "completa":
                continue
            if not settles(
                page, lambda: page.locator(LAST_CHANGE).count() == 1, timeout=6_000
            ):
                failures.append(f"{name!r}'s card names no last change (#471)")
                continue
            page.screenshot(path=str(SHOTS / "card.png"), full_page=False)
            tops = [
                page.locator(part).bounding_box()["y"]
                for part in (
                    f"{SIDEBAR} .territorio-detail__place-fields",
                    f"{SIDEBAR} .territorio-detail__place-chips",
                    LAST_CHANGE,
                )
            ]
            if tops != sorted(tops):
                failures.append(
                    f"the card's fields, Sector and last change start at {tops} (#471)"
                )
    finally:
        dismiss(page)
        for name in names.values():
            retire_in_the_registry(page, name)


def _a_unidad_vecinal_card_offers_no_edits(page, uv, failures):
    """#316, #470: a Unidad Vecinal's card offers no «Editar», «Mover» or «Retirar», and
    its Zone has no vertex to drag.

    Opened with Enter, the keyboard's way in (makeOperable): drawn with no fill, the
    Zone is a hairline a pointer barely hits. Its second line, in the same header, is
    what says the card was drawn before the actions are counted.
    """
    to_list(page)
    path = _only_shape(page, uv)
    if path.count() == 0:
        failures.append(f"{uv!r} is not drawn, so its card could not be opened (#316)")
        return
    path.first.focus()
    page.keyboard.press("Enter")
    if not settles(
        page,
        lambda: card_names(page, uv) and page.locator(CARD_ABOUT).count() == 1,
        timeout=6_000,
    ):
        failures.append(f"Enter on {uv!r} opened no card (#316)")
        return
    offered = [
        label
        for label in ("Editar", "Mover", "Retirar")
        if page.locator(SIDEBAR).get_by_role("button", name=label, exact=True).count()
        > 0
    ]
    if offered:
        failures.append(
            f"{uv!r}'s card offers {offered}: the clinic only reads a Unidad Vecinal (#316)"
        )
    if page.locator(VERTEX_HANDLES).count() > 0:
        failures.append(f"{uv!r}'s Zone has vertices to drag (#316)")
    dismiss(page)


def one_click_opens_the_card(page, failures):
    """#470: one click on a pin, a line or an area, or Enter on a focused one, opens its
    card in the sidebar, and no box opens over the map. One click opens the line and the area
    inside a Sector whose card is open too (#500). None of them opens over a form (#516)."""
    place, route, area, sector, beside = (
        f"Clic {RUN} {what}"
        for what in ("punto", "línea", "superficie", "sector", "sector vecino")
    )
    west, south = -70.95, -33.95
    seeded = import_dataset(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {
                            "id": f"clic-{subcategory}-{RUN}",
                            "name": name,
                            "category": category,
                            "subcategory": subcategory,
                        },
                        "geometry": geometry,
                    }
                    for name, category, subcategory, geometry in (
                        (
                            place,
                            "salud",
                            "cesfam",
                            {"type": "Point", "coordinates": [west - 0.005, south]},
                        ),
                        # Flat, so the middle of its box is on the line.
                        (
                            route,
                            "movilidad_transporte",
                            "ciclovia",
                            {
                                "type": "LineString",
                                "coordinates": [
                                    [west - 0.005, south + 0.005],
                                    [west, south + 0.005],
                                ],
                            },
                        ),
                        # Not a division: «Ver en el mapa» draws assets alone.
                        (
                            area,
                            "deporte_recreacion",
                            "plaza",
                            _a_boundary_box(south, west + 0.002),
                        ),
                        (
                            sector,
                            "division_territorial",
                            "sector",
                            _a_boundary_box(south - 0.005, west - 0.01, 0.03),
                        ),
                        (
                            beside,
                            "division_territorial",
                            "sector",
                            _a_boundary_box(south, west - 0.021, 0.008),
                        ),
                    )
                ],
            }
        ),
        f"clic-{RUN}",
        boundary=False,
    )
    if not seeded:
        failures.append("could not import the five records one click opens (#470)")
        return
    _reload_map(page)
    _only_on_the_map(page, f"Clic {RUN}")
    try:
        for name, drawn in (
            (place, page.locator(MARKERS).filter(has=page.locator(PIN))),
            (route, _only_shape(page, route)),
            (area, _only_shape(page, area)),
        ):

            def click(drawn=drawn):
                page.mouse.click(*middle_of(drawn.bounding_box()))

            def enter(drawn=drawn):
                drawn.focus()
                page.keyboard.press("Enter")

            for way, opens in (("a click", click), ("Enter", enter)):
                if not settles(page, lambda drawn=drawn: drawn.count() == 1):
                    failures.append(f"{name!r} is drawn {drawn.count()} times (#470)")
                    break
                map_holds_still(page)
                opens()
                if not settles(page, lambda name=name: card_names(page, name), 6_000):
                    failures.append(
                        f"{way} on {name!r} opened {card_name(page).all_inner_texts()}, not its card (#470)"
                    )
                if page.locator(POPUP).count() > 0:
                    failures.append(f"{way} on {name!r} opened a box on the map (#470)")
                dismiss(page)

        # The map stays where it is, and draws the Sector with every other record.
        _whole_map(page)
        for name in (route, area):
            _only_shape(page, sector).focus()
            page.keyboard.press("Enter")
            if not settles(page, lambda: card_names(page, sector), 6_000):
                failures.append(f"Enter on {sector!r} did not open its card (#500)")
                break
            map_holds_still(page)
            page.mouse.click(*middle_of(_only_shape(page, name).bounding_box()))
            if not settles(page, lambda name=name: card_names(page, name), 6_000):
                failures.append(
                    f"with {sector!r}'s card open, a click on {name!r} left "
                    f"{card_name(page).all_inner_texts()} open, not its card (#500)"
                )
            dismiss(page)
        _an_open_form_stays(page, (west, south), place, sector, beside, failures)
    finally:
        dismiss(page)
        _whole_map(page)
        for name in (place, route, area, sector, beside):
            retire_the_runs_record(page, name)


def _an_open_form_stays(page, corner, place, sector, beside, failures):
    """#516: with a Zone just drawn and its form open, or `sector` under «Editar» with a corner moved,
    a click or Enter on a pin or on a Sector leaves the form and the drawing as they were. «Cancelar»
    and «Guardar» close the form, and then one click opens the other record."""
    west, south = corner
    pin = page.locator(MARKERS).filter(has=page.locator(PIN))
    drawn = page.locator(".leaflet-overlay-pane path:not([aria-label])")
    form = page.locator(".territorio-detail__actions")
    canvas = page.locator(".leaflet-container")

    def at(lat, lon):
        """Where a coordinate is on the page."""
        frame = canvas.bounding_box()
        x, y = page.evaluate(ON_THE_MAP, [lat, lon])
        return frame["x"] + x, frame["y"] + y

    def held():
        fields = page.locator(f"{SIDEBAR} input").evaluate_all(
            "(all) => all.map((field) => field.value)"
        )
        return card_name(page).all_inner_texts(), fields, drawn.get_attribute("d")

    def stays(what, other, inside):
        """Whether a click and Enter on the pin and on the Sector `other`, which is at `inside`, change nothing."""
        map_holds_still(page)
        before = held()
        for name, shape, spot in (
            (place, pin, lambda: middle_of(pin.bounding_box())),
            (other, _only_shape(page, other), lambda: at(*inside)),
        ):
            for way in ("a click", "Enter"):
                if way == "Enter":
                    shape.focus()
                    page.keyboard.press("Enter")
                else:
                    page.mouse.click(*spot())
                painted(page)
                if form.count() != 1 or held() != before:
                    failures.append(
                        f"with {what}, {way} on {name!r} changed the form or the drawing (#516)"
                    )
                    return False
        return True

    def opens_again(after):
        if not settles(page, lambda: form.count() == 0, 6_000):
            failures.append(f"{after} left the form open (#516)")
        map_holds_still(page)
        page.mouse.click(*middle_of(pin.bounding_box()))
        if not settles(page, lambda: card_names(page, place), 6_000):
            failures.append(
                f"after {after} a click on {place!r} did not open it (#516)"
            )
        dismiss(page)

    if not page.evaluate(LEAFLET_MAP_FINDER):
        failures.append("the check could not reach the page's Leaflet map (#516)")
        return
    page.evaluate(
        "(at) => window.__territorioMap.setView(at, 14, { animate: false })",
        [south + 0.01, west],
    )
    map_holds_still(page)

    # A Zone in the Sector's empty upper half.
    start_drawing(page)
    for lat, lon in ((0.013, 0), (0.019, 0), (0.019, 0.015), (0.013, 0.015)):
        page.mouse.click(*at(south + lat, west + lon))
    draw_button(page, "Terminar").click()
    form.wait_for(timeout=5_000)
    form_field(page, "Nombre").fill(f"Zona {RUN}")
    if stays("a Zone just drawn", sector, (south + 0.022, west - 0.007)):
        form.get_by_role("button", name="Cancelar", exact=True).click()
        opens_again("«Cancelar»")
    dismiss(page)

    before = _geometry(page, sector)
    _only_shape(page, sector).focus()
    page.keyboard.press("Enter")
    settles(page, lambda: card_names(page, sector), 6_000)
    edit(page)
    map_holds_still(page)
    x, y = at(south + 0.025, west + 0.02)
    drag_by(page, {"x": x, "y": y, "width": 0, "height": 0}, 30, -20)
    if stays("a Sector's corner moved", beside, (south + 0.004, west - 0.017)):
        save(page, failures, "the Sector whose corner was moved")
        if _geometry(page, sector) == before:
            failures.append("the Sector's corner was not moved, or not saved (#516)")
        opens_again("«Guardar»")


def settles(page, predicate, timeout=15_000):
    """Wait for something to become true, rather than sleeping and hoping.

    A fixed wait is a bet on how long a round trip takes, and this app answers a
    click by posting, re-polling the change feed and re-reading the queue. The
    bet is usually right, which is worse than usually wrong: the check passes
    most runs and fails a few, and a gate that gets re-run is a gate nobody
    believes.
    """
    waited = 0
    while waited < timeout:
        if predicate():
            return True
        page.wait_for_timeout(250)
        waited += 250

    return predicate()


def _listed_names(page):
    """The names on the list's rows, top to bottom."""
    return [row.inner_text().splitlines()[0] for row in page.locator(ROWS).all()]


def zoom_until(page, wanted, control):
    """Click the map's zoom `control`, as a person would, until `wanted` holds; whether it does."""
    button = page.locator(control)
    while not settles(page, wanted, timeout=1_500):
        # At its last zoom Leaflet disables the control: wait there instead of clicking it.
        if button.get_attribute("aria-disabled") == "true":
            return settles(page, wanted)
        button.click()
    return True


def zoom_out_until(page, listed):
    """The list holds the Features in view (#313): zoom out, as a person would, until it holds what is wanted."""
    # Down to the least zoom if need be: a record opened at zoom 17 can sit more
    # than six steps out from the one wanted.
    return zoom_until(page, listed, ".leaflet-control-zoom-out")


def bring_into_the_list(page, text):
    """Zoom out until a list row holds `text`; whether one does."""
    return zoom_out_until(page, lambda: rows_holding(page, text).count() > 0)


def painted(page):
    """Wait two frames: whatever a click set off has rendered by then."""
    page.evaluate(
        "() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))"
    )


@contextmanager
def hold(page, url_glob, method):
    """Leave every `method` request to `url_glob` unanswered until `release()` (#198).

    A response that lands after the person has moved on is a race, and holding the
    request is what makes it happen on every run instead of on a slow day. Other
    methods to the same URL go on as usual. Whatever is still held is let through
    on the way out, so a check that stops half-way leaves no request hanging.
    """
    held = []

    def handler(route):
        if route.request.method == method:
            held.append(route)
        else:
            route.fallback()

    def release():
        for route in held:
            route.continue_()
        held.clear()

    page.route(url_glob, handler)
    try:
        yield held, release
    finally:
        release()
        page.unroute(url_glob, handler)


def an_import_keeps_lookalikes_apart(page, failures):
    """#304: two records at one coordinate import as two, and nothing asks about them.

    No «Posibles duplicados» view, and a new Place typed at their coordinate
    under one of their names gets no warning.
    """
    token = f"Gemelo{RUN}"
    twin = f"Balneario {token}"
    partner = f"Piscina {token}"
    lat, lon = -33.47 - NUDGE / 200, -70.47 - NUDGE / 200
    geojson = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"id": f"nav-{RUN}-a", "name": twin},
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                },
                {
                    "type": "Feature",
                    "properties": {"id": f"nav-{RUN}-b", "name": partner},
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                },
            ],
        }
    ).encode()

    _more(page, "Importar")
    page.wait_for_timeout(600)
    # A Dataset of this run's own, so re-running does not update the last run's
    # rows: matching is on (Dataset, external id), and an import into the same
    # Dataset would find the twins already there and change nothing.
    page.get_by_label("Conjunto de datos").fill(f"navegador-{RUN}")
    page.locator('input[type="file"]').set_input_files(
        {
            "name": f"navegador-{RUN}.geojson",
            "mimeType": "application/geo+json",
            "buffer": geojson,
        }
    )
    page.wait_for_timeout(500)
    page.get_by_role("button", name="Importar", exact=True).click()
    page.wait_for_timeout(2500)
    dismiss(page)
    page.wait_for_timeout(800)

    if not zoom_out_until(page, lambda: rows_holding(page, token).count() == 2):
        failures.append(
            f"importing two records at one coordinate left {rows_holding(page, token).count()} in the list, expected 2",
        )
    live = [
        f for f in registry_features(page) if token in f["name"] and not f["retired"]
    ]
    if len(live) != 2:
        failures.append(
            f"the Registry holds {len(live)} live records of the import, expected 2"
        )
    links = page.locator(PANE_LINKS)
    links.filter(has_text="Mapa").wait_for()
    if links.filter(has_text="Posibles duplicados").count():
        failures.append("the «Posibles duplicados» view is still offered")

    to_list(page)
    start_a_place(page)
    form_field(page, "Nombre").fill(twin)
    open_optional_fields(page)
    page.get_by_label("Latitud").fill(str(lat))
    page.get_by_label("Longitud").fill(str(lon))
    page.locator(DRAFT_PIN).wait_for()
    if page.get_by_text("Existe un registro similar").count():
        failures.append("the Place form warns of a similar record")
    to_list(page)


def exports_ask_for_a_password_only_when_earned(page, failures):
    """#17: three formats, and the prompt appears only when contacts are in.

    The criterion this checks is a NEGATIVE one as much as a positive one —
    "exports without contact fields need no confirmation" (ADR-0006) — because a
    prompt that appears every time teaches people to type their password without
    reading why, which is the failure the rule exists to avoid.
    """

    def open_dialog():
        _more(page, "Exportar")
        page.wait_for_timeout(600)

    # A record with a telephone number in it, because the criterion is about
    # contact fields and the Places the other checks make have none — asserting
    # "the file carries the phone" against a record without one would pass or
    # fail for reasons that have nothing to do with exporting.
    contact = f"Contacto Navegador {RUN}"
    start_a_place(page)
    form_field(page, "Nombre").fill(contact)
    open_optional_fields(page)
    page.get_by_label("Latitud").fill(f"-33.5{400 + NUDGE}")
    page.get_by_label("Longitud").fill(f"-70.5{400 + NUDGE}")
    open_optional_fields(page)
    page.get_by_label("Teléfono").fill("+56 9 8765 4321")
    save(page, failures, "the record with contact details")
    dismiss(page)
    page.wait_for_timeout(400)

    # A filtered set, so what comes back is checkable rather than the whole
    # comuna: this is also the "current filtered set" half of the criterion.
    _only_on_the_map(page, contact)
    open_dialog()

    if "1 registro" not in page.locator(".territorio-export__count").inner_text():
        failures.append(
            "the export dialog does not say it will export the filtered set: "
            + page.locator(".territorio-export__count").inner_text(),
        )

    # GeoJSON without contacts: no prompt, and a file arrives.
    with page.expect_download(timeout=20_000) as download:
        page.get_by_role("button", name="Exportar", exact=True).last.click()
    geojson = download.value
    if not geojson.suggested_filename.endswith(".geojson"):
        failures.append(f"the GeoJSON export arrived as {geojson.suggested_filename!r}")
    else:
        written = json.loads(Path(geojson.path()).read_text())
        if len(written.get("features", [])) != 1:
            failures.append(
                f"the export carried {len(written.get('features', []))} records, expected the 1 on screen",
            )
        elif "phone" in written["features"][0]["properties"]:
            failures.append("an export without contacts carried a phone number")
        elif "license" in written:
            # #28: the record on screen was typed into this instance, so an ODbL
            # notice here would be a false claim about the clinic's own catastro
            # — and a notice on every file is read as boilerplate, which is how
            # the real one stops being seen.
            failures.append(
                "an export of local records claimed OpenStreetMap's licence"
            )

    # Turning contacts on says so before anything is downloaded.
    open_dialog()
    page.get_by_text("Incluir datos de contacto").click()
    page.wait_for_timeout(300)
    if page.get_by_text("Se te pedirá tu contraseña").count() == 0:
        failures.append(
            "turning on contact details did not say a password would be asked for"
        )

    # And it does ask. Nextcloud's own dialog, not one of ours — so this looks
    # for a password field rather than for anything this app renders.
    page.get_by_role("button", name="Exportar", exact=True).last.click()
    page.wait_for_timeout(2500)
    password = page.locator('input[type="password"]')
    if password.count() == 0:
        failures.append(
            "a contact-bearing export did not ask for the password (ADR-0006)"
        )
        _reload_map(page)
    else:
        # Answered rather than dismissed, so the rest of the criterion — the file
        # carries the contacts, and the export is recorded — can be checked at
        # all. Nothing downstream of the prompt is reachable without going
        # through it.
        password.first.fill(PASSWORD)
        with page.expect_download(timeout=30_000) as download:
            page.keyboard.press("Enter")
        confirmed = download.value
        written = json.loads(Path(confirmed.path()).read_text())
        if written["features"][0]["properties"].get("phone") != "+56 9 8765 4321":
            failures.append(
                "the confirmed export did not carry the contact fields: "
                + repr(written["features"][0]["properties"]),
            )
        if ContactFieldsPartial in Path(confirmed.path()).read_text():
            failures.append("a confirmed export was marked as written without contacts")

    # Reloaded before carrying on. Nextcloud's confirmation dialog belongs to the
    # server, not to this app, and whatever it leaves behind — an overlay, a
    # focus trap — is not this check's to unpick by guessing at its markup.
    _reload_map(page)
    page.wait_for_timeout(1000)
    _only_on_the_map(page, contact)

    # KML says what it cannot carry, before the export runs.
    open_dialog()
    page.get_by_text("KML —").click()
    page.wait_for_timeout(300)
    if page.get_by_text("No lleva teléfono").count() == 0:
        failures.append("choosing KML did not say what it cannot carry")

    with page.expect_download(timeout=20_000) as download:
        page.get_by_role("button", name="Exportar", exact=True).last.click()
    kml = download.value
    if not kml.suggested_filename.endswith(".kml"):
        failures.append(f"the KML export arrived as {kml.suggested_filename!r}")

    a_kmz_is_that_kml_in_an_archive(page, Path(kml.path()).read_bytes(), failures)

    dismiss(page)
    _whole_map(page)

    the_server_refuses_an_unconfirmed_export(page, failures)
    the_administrator_can_read_the_export_log(page, failures)


def a_kmz_is_that_kml_in_an_archive(page, kml_bytes, failures):
    """#102: a KMZ is the KML in a ZIP, and the dialog treats it as the KML it is.

    Driven straight after the KML download, on the same filtered set, and given
    that download's bytes: the criterion is that the two are IDENTICAL, so
    anything less than comparing them against each other would be checking a
    weaker thing. This is also the one criterion no PHP test can reach — the
    file has to come down the wire, through the route the dialog chose.
    """
    _more(page, "Exportar")
    page.wait_for_timeout(600)
    page.get_by_text("KMZ —").click()
    page.wait_for_timeout(300)

    # The same sentence a KML gets, naming the format the person chose: a KMZ
    # cannot carry a telephone number either.
    if page.get_by_text("No lleva teléfono").count() == 0:
        failures.append("choosing KMZ did not say what it cannot carry")

    # And no contacts switch, which is the half that matters: offering it would
    # ask for the person's password over a file with nothing personal in it
    # (ADR-0006) and the server would refuse the export afterwards anyway.
    if page.get_by_text("Incluir datos de contacto").count() != 0:
        failures.append("the KMZ format offered the contacts switch")

    # Kept, because two of #102's criteria are about what the dialog shows and a
    # count of zero is not something a person can read back later.
    page.screenshot(path=str(SHOTS / "kmz-dialog.png"), full_page=False)

    with page.expect_download(timeout=20_000) as download:
        page.get_by_role("button", name="Exportar", exact=True).last.click()
    kmz = download.value
    if not kmz.suggested_filename.endswith(".kmz"):
        failures.append(f"the KMZ export arrived as {kmz.suggested_filename!r}")
        return

    path = Path(kmz.path())
    if not zipfile.is_zipfile(path):
        failures.append("the KMZ did not arrive as an archive")
        return

    with zipfile.ZipFile(path) as archive:
        if "doc.kml" not in archive.namelist():
            failures.append(f"the KMZ holds {archive.namelist()} and no doc.kml")
            return
        inside = archive.read("doc.kml")

    if inside != kml_bytes:
        failures.append(
            "the doc.kml inside the KMZ is not what the KML export wrote "
            f"({len(inside)} bytes against {len(kml_bytes)})",
        )


def an_export_of_osm_data_names_the_licence(page, failures):
    """#28: a file holding OpenStreetMap's data names ODbL, through the real door.

    The unit tests pin what each writer emits from a row. This is the half only
    the running app can answer: that a record which arrived from an OSM-derived
    Dataset still looks OSM-derived by the time the browser has downloaded it —
    through the controller, the filter the browser sends, and the download.

    The Dataset is imported through `occ` and NOT as a Boundary one: boundary
    features are left out of every ordinary read, so an export can never contain
    them, and keying this check on one would check nothing. It is stamped the way
    `tools/boundary-features.php` stamps what it produces (ADR-0004), because
    that stamp is the whole signal.
    """
    name = f"Calle del Navegador {RUN}"
    geojson = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {
                        "id": f"osm-{RUN}",
                        "name": name,
                        "source_es": "OpenStreetMap",
                        "source_url": "https://www.openstreetmap.org/way/101",
                    },
                    "geometry": {"type": "Point", "coordinates": [-70.585, -33.525]},
                }
            ],
        }
    )

    if not import_dataset(geojson, f"osm-{RUN}", boundary=False):
        skip(
            "could not import an OSM-derived Dataset through occ; the ODbL notice is unchecked"
        )
        return

    _reload_map(page)
    page.wait_for_timeout(1500)

    # Assert the record reached the Registry before asking what an export of it
    # says: a notice missing from a file that holds nothing would look identical
    # to a notice the writer failed to emit.
    if registry_feature(page, name) is None:
        failures.append(
            f"{name!r} did not reach the Registry, so the ODbL notice was not checked"
        )
        return

    _its_export_names_the_licence(page, name, failures)


def _its_export_names_the_licence(page, name, failures):
    """The GeoJSON of the one record named `name`, OpenStreetMap's, names the ODbL licence (#28)."""
    _only_on_the_map(page, name)
    _more(page, "Exportar")
    page.wait_for_timeout(600)

    with page.expect_download(timeout=20_000) as download:
        page.get_by_role("button", name="Exportar", exact=True).last.click()
    written = json.loads(Path(download.value.path()).read_text())

    if len(written.get("features", [])) != 1:
        failures.append(
            f"the export carried {len(written.get('features', []))} records, expected the 1 on screen",
        )
    licence = written.get("license", "")
    if "ODbL" not in licence or "OpenStreetMap" not in licence:
        failures.append(
            f"an export of OSM-derived records did not name the licence: {licence!r}"
        )

    dismiss(page)
    _whole_map(page)


def the_administrator_can_read_the_export_log(page, failures):
    """ADR-0006: "An administrator can read that list as a report."

    On the page an administrator actually opens, not as a route somebody would
    have to curl. The export above is the entry this expects to find, which is
    also why that one is carried through the password prompt rather than
    cancelled at it.
    """
    page.goto(
        "http://localhost:8083/settings/admin/territorio", wait_until="domcontentloaded"
    )
    page.wait_for_timeout(2500)

    table = page.locator(".territorio-admin__exports")
    if table.count() == 0:
        failures.append("the admin settings page shows no export log")
        return

    if table.get_by_text("admin").count() == 0:
        failures.append("the export log does not name who exported")
    if table.get_by_text("selección de Análisis", exact=False).count() == 0:
        failures.append(
            "the export log does not say what the export was of (ADR-0006 asks for scope)"
        )

    # Back to the app. This is the only check that leaves it, and everything
    # after it assumes the Registry is on screen.
    page.goto("http://localhost:8083/apps/territorio/", wait_until="domcontentloaded")
    page.wait_for_selector('[data-testid="map-canvas"]', timeout=30_000)
    page.wait_for_timeout(1000)


def the_server_refuses_an_unconfirmed_export(page, failures):
    """The protection itself, rather than the prompt in front of it.

    Everything above checks that the dialog ASKS. That is client-side: delete
    `#[PasswordConfirmationRequired]` from the controller and every check above
    still passes, because the browser would go on prompting and the server would
    go on accepting. Nothing about a rule that guards personal data should live
    only in the code that draws the button.

    So this posts the same request with the session's own cookies and no
    confirmation at all, the way anything but this app's dialog would, and asks
    the server what it does about it (ADR-0006).
    """
    token = page.evaluate(
        "() => document.head.querySelector('meta[name=csp-nonce]') && window.OC?.requestToken"
    )
    if not token:
        failures.append(
            "could not read the request token; the unconfirmed-export check did not run"
        )
        return

    for path, expected in (
        ("/apps/territorio/export/contacts", 403),
        # The unconfirmed route must keep working, or "the prompt appears only
        # when it is earned" would be satisfied by refusing everything.
        ("/apps/territorio/export", 200),
    ):
        response = page.request.post(
            f"http://localhost:8083{path}",
            headers={"requesttoken": token, "OCS-APIRequest": "true"},
            data={"ids": [], "format": "geojson"},
        )
        if response.status != expected:
            failures.append(
                f"POST {path} without a password confirmation answered "
                f"{response.status}, expected {expected}",
            )


def retire_the_runs_record(page, name):
    """Take one of the run's own records off the map again (ADR-0005: retire,
    not delete).

    Called for every Sector a run draws, at the end. A Sector left behind claims
    every Place it covers on the dev instance — which is what a Sector is FOR,
    and exactly why a run must not leave one lying about. A Place left behind is
    harmless; a boundary is not.
    """
    to_list(page)
    if not bring_into_the_list(page, name):
        return

    # The row alone: «Retirar» is on the card, not on the form open_row() goes on to.
    rows_holding(page, name).first.click()
    page.wait_for_timeout(1200)

    # One click: «Deshacer» on the toast is the way back, not a confirm step (#316).
    retire = sidebar_retire(page)
    if retire.count() > 0:
        retire.first.click()
        settles(page, lambda: retired(page, name) is True, timeout=6_000)
    else:
        retire_in_the_registry(page, name)

    dismiss(page)


def retire_in_the_registry(page, name):
    """Retire one of the run's records without its card: a Unidad Vecinal's offers no
    «Retirar» (#470)."""
    record = registry_feature(page, name)
    if record is not None:
        _web_write(page, "DELETE", f"/apps/territorio/features/{record['id']}", {})


def park_the_runs_record(page, name):
    """Reclassify one of the run's live records to «Sin clasificar · Otro», then
    retire it (ADR-0005: retire, not delete), so it no longer holds its Category.

    Reclassified through the door the refusal sentence itself names
    («Reclasifícalos y vuelve a intentarlo»). «Sin clasificar» is structural
    (#47) — it can never itself be removed — so a record parked there can never
    orphan a Category again. A record not in the list is Retired, with no way
    back once its «Deshacer» is gone (ADR-0005), or gone with a crashed run: it
    is left, with its Category, for `make instance-clean`. A pick that never
    offered its option retires the record where it is. Both stay silent, like
    `retire_the_runs_record`.
    """
    to_list(page)
    if not bring_into_the_list(page, name):
        return

    open_row(page, name)
    settles(page, lambda: form_field(page, "Subcategoría").count() > 0, timeout=6_000)
    if _pick(page, "Subcategoría", "Sin clasificar · Otro", [], f"{name!r}"):
        save(page, [], f"{name!r}")  # a throwaway list: teardown stays silent
    dismiss(page)
    retire_the_runs_record(page, name)


def reclaim_the_runs_category(page, category, *names):
    """Take one of the run's Categories off the instance again (#131).

    The other half of `retire_the_runs_record`: a retired record still counts
    under its Category (ADR-0016), so retiring the run's records alone leaves
    the Category behind — one per run, each spending a spare colour, until the
    instance walks into the neutral branch and `TaxonomyColourTest` can no
    longer see a walk to measure (#134). This walks the refusal sentence's own
    route: park each record (`park_the_runs_record`), then remove the now-empty
    Category through the Capas bin two-step.

    App doors only — the same doors a person has. A fetch or an occ call here
    would tidy the instance while proving nothing about the doors, and a
    teardown that bypassed them could hide a broken one for good.

    Best-effort and silent like `retire_the_runs_record`: a teardown stumble
    must not fail a passing run, and a Category stranded by a crashed run must
    not make every later run fail at the same removal. Anything that cannot be
    found is left for `make instance-clean`, the way RUN's own note says.
    """
    for name in names:
        park_the_runs_record(page, name)

    # Empty now when every record was live and is parked under «Sin clasificar».
    # The bin two-step is the door #47 asserts; the throwaway failures list keeps
    # a refused removal from failing a passing run.
    row = _capas_category(page, category)
    if row.count() > 0:
        _remove_in_capas(page, row, f"«{category}»", [])


def open_the_runs_sector(page, failures):
    """Open this run's own Sector."""
    if not bring_into_the_list(page, f"Sector Navegador {RUN}"):
        failures.append(f"'Sector Navegador {RUN}' is not in the list to edit")
        return False

    open_row(page, f"Sector Navegador {RUN}")
    page.wait_for_timeout(1500)
    return True


def import_dataset(geojson, dataset, boundary):
    """Load a GeoJSON as a Dataset through occ, the only way there is.

    `boundary` decides which kind. A Boundary Dataset is left out of every
    ordinary read — including an export — so a check about what an export
    carries has to ask for an ordinary one.
    """
    written = subprocess.run(
        [*NEXTCLOUD_EXEC, "sh", "-c", f"cat > /tmp/{dataset}.geojson"],
        input=geojson.encode(),
        capture_output=True,
        timeout=120,
        check=False,
    )
    if written.returncode != 0:
        return False

    done = subprocess.run(
        [
            *OCC,
            "territorio:import",
            f"/tmp/{dataset}.geojson",
            f"--dataset={dataset}",
            *(["--boundary"] if boundary else []),
        ],
        capture_output=True,
        timeout=300,
        check=False,
    )

    return done.returncode == 0


def local_time(page, moment):
    """An instant the API sends, as the page itself writes it in the viewer's time."""
    return page.evaluate("(moment) => new Date(moment).toLocaleString()", moment)


def stored_times_are_shown_in_local_time(page, failures):
    """#211: a Revision's and an Import batch's time is the viewer's local time.

    Both columns hold UTC wall-clock time with no zone. The API now sends each
    with its offset, and the screen must say what the page itself makes of that
    instant, not the string as sent. Read off the API rather than typed in here,
    so the check stands whatever zone the instance and the browser are in.
    """

    def says(where, shown, sent):
        local = local_time(page, sent)
        if local not in shown or sent in shown:
            failures.append(
                f"{where} shows {shown!r} for {sent!r}, not the local {local!r} (#211)"
            )

    name = f"Sector Navegador {RUN}"
    feature = registry_feature(page, name)
    if feature is None:
        failures.append(
            f"{name!r} is not in the Registry, so there is no history to read (#211)"
        )
    elif open_the_runs_sector(page, failures):
        open_tab(page, "Historial")
        entries = page.locator(".territorio-history__entry")
        if not settles(page, lambda: entries.count() > 0, timeout=10_000):
            failures.append(
                "the Sector's history shows no entry to read a time off (#211)"
            )
        else:
            history = served_history(page, feature["id"])
            says("the history", entries.first.inner_text(), history[0]["changedAt"])
        dismiss(page)

    _more(page, "Importar")
    rows = page.locator(".territorio-import__batch")
    if not settles(page, lambda: rows.count() > 0, timeout=10_000):
        failures.append("the Importar dialog lists no batch to read a time off (#211)")
    else:
        says(
            "the newest Import batch",
            rows.first.inner_text(),
            _import_batches(page)[0]["startedAt"],
        )
    dismiss(page)
    page.wait_for_timeout(400)
    a_sweep_is_not_listed_as_an_import(page, failures)


def a_sweep_is_not_listed_as_an_import(page, failures):
    """A redraw's batch has no Dataset, and its row does not call it an import (#426)."""
    batches = [
        {
            "id": batch,
            "datasetId": dataset,
            "dataset": label,
            "startedAt": "2026-01-01T12:00:00+00:00",
            "isRevert": False,
            "undone": False,
        }
        for batch, dataset, label in (
            (2, None, "reasignación de límite"),
            (1, 1, "Sedes"),
        )
    ]
    url = "**/apps/territorio/import/batches"
    page.route(url, lambda route: route.fulfill(json=batches))
    _more(page, "Importar")
    titles = page.locator(".territorio-import__batch strong")
    expected = ["Reasignación automática #2", "Importación #1"]
    if not settles(page, lambda: titles.all_inner_texts() == expected, timeout=10_000):
        failures.append(
            f"the Importar dialog titles its rows {titles.all_inner_texts()}, not {expected} (#426)"
        )
    dismiss(page)
    page.unroute(url)
    settles(page, lambda: titles.count() == 0)


def _import_batches(page):
    """The Import batches the Importar dialog lists, newest first."""
    return page.evaluate(
        """async () => {
            const response = await fetch(
                '/index.php/apps/territorio/import/batches',
                { headers: { requesttoken: window.OC.requestToken } },
            )
            return await response.json()
        }""",
    )


def an_imported_sector_reaches_the_registry(page, failures):
    """A Sector filed by a real import, for the division check after it.

    The polygon is small and deliberately nowhere near this instance's data. An
    imported Sector claims every Place it covers (ADR-0008).
    """
    name = f"Sector Catastro {RUN}"
    south, west, north, east = -33.71, -70.41, -33.70, -70.40
    geojson = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {
                        "id": f"catastro-{RUN}",
                        "name": name,
                        # The taxonomy an import files a Sector under — the same pair an
                        # export writes for one, so this is a round trip of real data.
                        "category": "division_territorial",
                        "subcategory": "sector",
                    },
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [west, south],
                                [east, south],
                                [east, north],
                                [west, north],
                                [west, south],
                            ]
                        ],
                    },
                }
            ],
        }
    )

    if not import_dataset(geojson, f"catastro-{RUN}", boundary=False):
        skip("could not import a Sector through occ; the division check has no Sector")
        return

    _reload_map(page)
    page.wait_for_timeout(1500)

    stored = registry_feature(page, name)
    if stored is None or stored.get("datasetId") is None:
        failures.append(f"{name!r} is not in the Registry as an imported record")


def the_map_survives_churn(page, errors, failures):
    """Zoom and pan with the Limit picker open, which is when groups get swapped.

    The null-map error this catches — "Cannot read properties of null (reading
    'latLngToLayerPoint')" — appears intermittently, because it needs a redraw
    to land inside a view change. But the broken handler it leaves behind is
    permanent: once one exists, EVERY later zoom throws and the map stops
    drawing. So churning first and zooming after turns a fault you see one run
    in three into one you see every run it is present.

    Run with a Sector open on purpose: the picker reloads its lines on every
    move, which is the redraw most likely to collide with one.
    """
    open_row(page, f"Sector Navegador {RUN}")
    page.wait_for_timeout(1000)

    before = len(errors)
    canvas = page.locator('[data-testid="map-canvas"]')
    zoom_in = page.locator(".leaflet-control-zoom-in")
    zoom_out = page.locator(".leaflet-control-zoom-out")

    for _ in range(4):
        zoom_in.click()
        page.wait_for_timeout(250)
        canvas.hover()
        page.mouse.down()
        page.mouse.move(700, 400, steps=6)
        page.mouse.up()
        page.wait_for_timeout(250)
        zoom_out.click()
        page.wait_for_timeout(250)

    # The zoom that a broken handler cannot survive.
    zoom_in.click()
    page.wait_for_timeout(600)

    if len(errors) > before:
        failures.append(
            f"the map threw while being zoomed and panned: {errors[before:][:2]}"
        )

    # And it is still a map: a handler that threw mid-view-change leaves the
    # layers where they were, so this asks whether anything is drawn at all.
    if (
        page.locator(MARKERS).count() == 0
        and page.locator(".leaflet-tile").count() == 0
    ):
        failures.append("nothing is drawn on the map after zooming and panning")

    dismiss(page)


def _folded(value):
    """Lower-cased and stripped of accents, exactly as `filters.js` folds.

    The Tabla sorts with aps-common's `compareText`, which ignores case and accent
    too but keeps «ñ» its own letter and reads digits as numbers, so a name with
    either can sort differently here. Written out rather than reached for through
    a locale, because the names this run makes are the ones being ordered and
    this says in four lines what is being claimed about them.
    """
    return "".join(
        character
        for character in unicodedata.normalize("NFD", value)
        if not unicodedata.combining(character)
    ).lower()


def _tabla_table(page):
    """The table as it is drawn: the column keys, and a dict per row.

    By `data-key` and not by position — a hidden column shifts every index, and a
    check that read column 6 would quietly start asserting about the next one.
    """
    return page.evaluate(
        """() => {
            const table = document.querySelector('[data-testid="tabla-table"]')
            if (table === null) {
                return { columns: [], rows: [] }
            }
            return {
                columns: [...table.querySelectorAll('thead th')].map((th) => th.dataset.key),
                rows: [...table.querySelectorAll('tbody tr')].map((tr) => Object.fromEntries(
                    [...tr.querySelectorAll('td')].map((td) => [td.dataset.key, td.innerText.trim()]),
                )),
            }
        }""",
    )


def _tabla_names(page):
    """The names in the Tabla's rows, sorted."""
    return sorted(row["name"] for row in _tabla_table(page)["rows"])


def _live_names(page):
    """The name of every live record the Registry serves, as the Tabla draws it, sorted."""
    return sorted(
        " ".join(f["name"].split()) for f in registry_features(page) if not f["retired"]
    )


def tabla_columns(page):
    """The Tabla's column checkboxes, folded behind the «Columnas» disclosure: open it."""
    details = page.locator(".territorio-tabla__columns-details")
    if not details.evaluate("node => node.open"):
        details.locator("summary").click()
    return page.locator(TABLA_COLUMNS)


def _pane(page, name):
    """Switch the main area to one pane through the navigation."""
    page.locator(PANE_LINKS, has_text=name).click()
    page.wait_for_timeout(300)


# What `locationQuality` is called on screen, kept in step with QUALITY_LABELS in
# src/tabla.js — the criterion is that the Exactitud column says a word, and a
# check that read the stored value back off the screen would pass on either.
QUALITIES = {
    "exacta": "Exacta",
    "aproximada": "Aproximada",
    "sin_coordenada": "Sin coordenada",
}


def the_tabla_reads_the_registry(page, failures):
    """#105: a view showing the Registry as rows, sorted by its headers.

    The pane draws every live record, whatever Capas hides (#469).

    Asserted against the Registry as the change feed hands it back, not against
    the screen: a Sector column is the whole criterion when it holds a name and
    worthless when it holds the id that was stored, and both look like a table.

    Readability at comuna scale rides here too: every cell says its full text
    through a native `title`, the first SHOWN column stays pinned under
    horizontal scroll, and hiding «Nombre» moves that pin — and the open
    button — to the next shown column.
    """
    # Whatever ran before this may have left a record open, and the check below
    # that clicking a row OPENS one would then be true before it clicked: the
    # sidebar is already there, holding somebody else's name.
    dismiss(page)

    # Datos holds the Features in view (#313): a Sector among them, or unticking
    # Sector below leaves Datos as it was.
    bring_into_the_list(page, f"Sector Navegador {RUN}")

    listed = page.locator(ROWS).count()
    _pane(page, "Tabla")

    # This run's records and nothing else, so what follows is exact rather than
    # "whatever the instance has accumulated".
    def ours():
        return [row for row in _tabla_table(page)["rows"] if RUN in row["name"]]

    drawn = _tabla_table(page)
    names = [row["name"] for row in ours()]

    # A sort over one row is true whatever the sort does. Fail rather than pass
    # quietly: this whole file exists because a green line hid an empty screen.
    if len(names) < 3:
        failures.append(
            f"the Tabla drew {len(names)} rows for this run — too few to prove a sort, so "
            f"nothing below was really checked",
        )
        page.screenshot(path=str(SHOTS / "tabla-empty.png"), full_page=False)

    if drawn["columns"][:3] != ["name", "category", "subcategory"]:
        failures.append(f"the Tabla opened with columns {drawn['columns']}")

    # Every row is a record the Registry actually holds, by name. A table can
    # invent a row as easily as it can drop one.
    registry = {feature["name"]: feature for feature in registry_features(page)}
    for name in names:
        if name not in registry:
            failures.append(
                f"the Tabla drew a row for {name!r}, which the Registry does not hold"
            )
        elif registry[name]["retired"]:
            failures.append(
                f"the Tabla drew {name!r}, which is retired — the map would not"
            )

    # The criterion: the rendered order IS the order those names sort into.
    if names != sorted(names, key=_folded):
        failures.append(f"the Tabla did not open sorted by Nombre: {names}")

    page.locator(f'{TABLA} th[data-key="name"] button').click()
    page.wait_for_timeout(200)
    flipped = [row["name"] for row in ours()]
    if flipped != sorted(names, key=_folded, reverse=True):
        failures.append(f"clicking Nombre again did not reverse the order: {flipped}")

    page.locator(f'{TABLA} th[data-key="name"] button').click()
    page.wait_for_timeout(200)
    if [row["name"] for row in ours()] != sorted(names, key=_folded):
        failures.append("a third click on Nombre did not come back to ascending")

    # Never an id (the criterion). Checked against what the Registry stored: the
    # Sector cell must be the NAME of the boundary whose id is on the record, or
    # «sin asignar» — and a cell holding the bare id would pass any check that
    # only looked at the screen.
    for row in ours():
        stored = registry.get(row["name"])
        if stored is None:
            continue

        expected = "sin asignar"
        if stored["sectorId"] is not None:
            boundary = next(
                (f for f in registry.values() if f["id"] == stored["sectorId"]),
                None,
            )
            expected = boundary["name"] if boundary is not None else "sin asignar"
        if row["sector"] != expected:
            failures.append(
                f"{row['name']!r} shows Sector {row['sector']!r}; the Registry stores "
                f"{stored['sectorId']!r}, which is {expected!r}",
            )

        if row["category"].isdigit() or row["subcategory"].isdigit():
            failures.append(
                f"{row['name']!r} shows its classification as an id: "
                f"{row['category']!r} / {row['subcategory']!r}",
            )

        if row["quality"] != QUALITIES.get(stored["locationQuality"], ""):
            failures.append(
                f"{row['name']!r} shows Exactitud {row['quality']!r} for a record the Registry "
                f"stores as {stored['locationQuality']!r}",
            )

    # Hiding a column, and the criterion that the choice survives a pane switch.
    # The pane is rebuilt on every switch (v-if), so this is the whole of it.
    tabla_columns(page).get_by_text("Teléfono", exact=True).click()
    page.wait_for_timeout(200)
    if "phone" in _tabla_table(page)["columns"]:
        failures.append("unticking «Teléfono» left the column on screen")

    _pane(page, "Análisis")
    _pane(page, "Tabla")
    if "phone" in _tabla_table(page)["columns"]:
        failures.append("the hidden column came back on the way through Análisis")
    if "name" not in _tabla_table(page)["columns"]:
        failures.append("switching panes lost the columns that were on")

    tabla_columns(page).get_by_text("Teléfono", exact=True).click()
    page.wait_for_timeout(200)
    if "phone" not in _tabla_table(page)["columns"]:
        failures.append("ticking «Teléfono» back did not bring the column back")

    # A clipped cell still says everything it holds: the native `title` carries
    # the full text, and an empty cell carries no attribute at all — a tooltip
    # on nothing is noise on a table where most cells ARE nothing.
    cells = (
        page.evaluate(
            """() => {
            const table = document.querySelector('[data-testid="tabla-table"]')
            if (table === null) {
                return []
            }
            return [...table.querySelectorAll('tbody tr')].map((tr) => Object.fromEntries(
                [...tr.querySelectorAll('td')].map((td) => [
                    td.dataset.key,
                    { text: td.innerText.trim(), title: td.getAttribute('title') },
                ]),
            ))
        }"""
        )
        or []
    )
    for row in cells:
        name = row["name"]["text"] if "name" in row else "?"
        for key, cell in row.items():
            if cell["text"] != "" and cell["title"] != cell["text"]:
                failures.append(
                    f"{name!r} shows {key} {cell['text']!r} under title {cell['title']!r}",
                )
            if cell["text"] == "" and cell["title"] is not None:
                failures.append(f"{name!r} carries a title on its empty {key} cell")

    # The first shown column stays at the pane's left edge under horizontal
    # scroll: a comuna's table is wider than the pane, and a row whose first
    # cell scrolled away is a row nobody can name. The viewport is narrowed
    # first because a pin nothing scrolled past proves nothing — at 1400px
    # every column can fit.
    page.set_viewport_size({"width": 800, "height": 900})
    page.wait_for_timeout(400)
    pinned = page.evaluate(
        """() => {
            const table = document.querySelector('[data-testid="tabla-table"]')
            if (table === null) {
                return null
            }
            const pane = document.querySelector('.territorio-tabla')
            pane.scrollLeft = pane.scrollWidth
            const corner = table.querySelector('thead th')
            const second = table.querySelector('tbody td:nth-child(2)')
            return {
                scrolled: pane.scrollLeft,
                paneLeft: pane.getBoundingClientRect().left,
                corner: corner === null ? null : corner.getBoundingClientRect().left,
                firsts: [...table.querySelectorAll('tbody td:first-child')]
                    .map((td) => td.getBoundingClientRect().left),
                second: second === null ? null : second.getBoundingClientRect().left,
            }
        }"""
    ) or {"scrolled": 0}
    if pinned["scrolled"] <= 0:
        failures.append(
            "the Tabla pane would not scroll sideways at 800px — the pin went unproved",
        )
    else:
        if pinned["corner"] is None or pinned["corner"] < pinned["paneLeft"] - 1:
            failures.append("the pinned header scrolled off the pane's left edge")
        loose = [left for left in pinned["firsts"] if abs(left - pinned["corner"]) > 1]
        if loose:
            failures.append(
                f"{len(loose)} rows let their first cell off the pinned column"
            )
        if pinned["second"] is not None and pinned["second"] >= pinned["corner"] - 1:
            failures.append("scrolling sideways moved nothing under the pinned column")
    page.evaluate(
        "() => { document.querySelector('.territorio-tabla').scrollLeft = 0 }"
    )
    page.set_viewport_size({"width": 1400, "height": 900})
    page.wait_for_timeout(400)

    # Hiding «Nombre» moves the pin — and the open button — to the next shown
    # column: a row must stay named and openable whatever columns a person
    # keeps, not because one fixed column is special.
    tabla_columns(page).get_by_text("Nombre", exact=True).click()
    page.wait_for_timeout(200)
    if _tabla_table(page)["columns"][0] != "category":
        failures.append(
            "hiding «Nombre» did not make «Categoría» the first shown column"
        )
    moved = page.evaluate(
        """() => {
            const table = document.querySelector('[data-testid="tabla-table"]')
            if (table === null) {
                return null
            }
            const corner = table.querySelector('thead th')
            return {
                key: corner === null ? null : corner.dataset.key,
                pinned: corner !== null
                    && corner.classList.contains('territorio-tabla__cell--first'),
                buttons: table.querySelectorAll(
                    'tbody td:first-child .territorio-tabla__open',
                ).length,
                rows: table.querySelectorAll('tbody tr').length,
            }
        }"""
    ) or {"key": None, "pinned": False, "buttons": -1, "rows": 0}
    if moved["key"] != "category" or not moved["pinned"]:
        failures.append(f"hiding «Nombre» left the pin on {moved['key']!r}")
    if moved["buttons"] != moved["rows"]:
        failures.append("the open button did not follow the first shown column")
    tabla_columns(page).get_by_text("Nombre", exact=True).click()
    page.wait_for_timeout(200)
    if _tabla_table(page)["columns"][0] != "name":
        failures.append("ticking «Nombre» back did not bring the column back")

    # Capas narrows Datos alone: the Tabla (#469) and Analytics (#250) are independent.
    toggle_layer(page, "Sector")
    if not settles(
        page, lambda: _tabla_names(page) == _live_names(page), timeout=5_000
    ):
        failures.append(
            f"with Sector hidden in «Capas» the Tabla drew {len(_tabla_names(page))} rows, "
            f"the Registry serves {len(_live_names(page))} (#469)",
        )
    if page.locator(ROWS).count() >= listed:
        failures.append(
            f"unticking Sector left Datos at {page.locator(ROWS).count()} of {listed} rows",
        )

    _pane(page, "Análisis")
    counted = int(
        page.locator(".territorio-analisis__result-count strong").inner_text()
    )
    expected_assets = len(registered_assets(page))
    _pane(page, "Tabla")
    if counted != expected_assets:
        failures.append(
            f"Análisis inherited the map filter: counted {counted}, expected {expected_assets}"
        )

    toggle_layer(page, "Sector")

    # Clicking a row opens that record. Scoped to the sidebar's own form: the
    # Tabla draws a «Nombre» header and a «Nombre» checkbox, and an unscoped
    # label lookup would find three things.
    remaining = ours()
    if not remaining:
        failures.append(
            "the Tabla had no row left to open, so opening a record was not checked"
        )
        _pane(page, "Mapa")
        return

    opening = remaining[0]["name"]
    # The record opens in the navigation, so a row click reopens a navigation
    # the person closed.
    closed = page.locator(NAVIGATION_CLOSED)
    page.locator(".app-navigation-toggle").click()
    if not settles(page, lambda: closed.count() == 1):
        failures.append("the navigation toggle left the navigation open")
    # By its button: a Sector's name is also in the row of each record it holds.
    page.locator(TABLA).get_by_role(
        "button", name=f"Abrir registro «{opening}»", exact=True
    ).click()
    if not settles(page, lambda: closed.count() == 0, timeout=6_000):
        failures.append(f"clicking the row for {opening!r} left the navigation closed")
    if not settles(
        page, lambda: page.locator(".territorio-detail").count() > 0, timeout=6_000
    ):
        failures.append(f"clicking the row for {opening!r} opened nothing")
    else:
        edit(page)
        opened = (
            page.locator(".territorio-detail")
            .get_by_label("Nombre")
            .input_value()
            .strip()
        )
        if opened != opening:
            failures.append(f"clicking the row for {opening!r} opened {opened!r}")
        page.screenshot(path=str(SHOTS / "tabla.png"), full_page=False)
        dismiss(page)
        page.wait_for_timeout(300)

    _pane(page, "Mapa")


def the_tabla_has_its_own_filters(page, failures):
    """#469: the Tabla's search finds a record by name, address or contact, its Sector
    list leaves the records the Registry stored there, and both together narrow further.
    The count says how many of how many. They outlast a visit to Mapa, whose list, pins
    and export they leave alone; «Ver todos» clears them once nothing is left."""
    token = uuid.uuid4().hex[:8]
    sector, pharmacy, junta, school = (
        f"{kind} {token}" for kind in ("Sector Ulmo", "Farmacia", "Junta", "Colegio")
    )
    street, person = f"Pasaje Canelo {token}", f"Rosa Ñanco {token}"
    subcategories = {
        f"{category['slug']}/{subcategory['slug']}": subcategory["id"]
        for category in _served_taxonomy(page)
        for subcategory in category["subcategories"]
    }
    west, south, side = -70.95, -33.95, 0.01
    ring = [
        [west + x * side, south + y * side]
        for x, y in ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0))
    ]
    inside = {"type": "Point", "coordinates": [west + side / 2, south + side / 2]}
    outside = {"type": "Point", "coordinates": [west + 3 * side, south]}
    # The Sector first: a Place takes its Sector as it is saved (ADR-0008).
    for record in (
        {
            "name": sector,
            "subcategoryId": subcategories[f"{DIVISIONS_SLUG}/sector"],
            "geometry": {"type": "Polygon", "coordinates": [ring]},
        },
        {
            "name": pharmacy,
            "subcategoryId": subcategories["salud/farmacia"],
            "geometry": inside,
            "address": street,
        },
        {
            "name": junta,
            "subcategoryId": subcategories["organizacion_social/junta_de_vecinos"],
            "geometry": inside,
            "contactPerson": person,
        },
        {
            "name": school,
            "subcategoryId": subcategories["educacion/colegio"],
            "geometry": outside,
            "address": street,
        },
    ):
        answer = _web_write(page, "POST", "/apps/territorio/features", record)
        if not answer.ok:
            failures.append(f"storing {record['name']!r} answered {answer.status}")
    _reload_map(page)
    live = [f for f in registry_features(page) if not f["retired"]]
    ours = {f["name"]: f for f in live if token in f["name"]}
    try:
        if len(ours) != 4:
            failures.append(f"the Registry holds {sorted(ours)}, not this check's four")
            return
        in_sector = sorted(
            f["name"] for f in live if f["sectorId"] == ours[sector]["id"]
        )
        if not {pharmacy, junta} <= set(in_sector) or school in in_sector:
            failures.append(f"the Registry stored {in_sector} in {sector!r}")
        on_the_map = _list_and_pins(page)

        filters, count = page.locator(TABLA_FILTERS), page.locator(TABLA_COUNT)
        search = filters.get_by_label("Buscar en la tabla", exact=True)

        def leaves(what, names, said):
            if not settles(
                page,
                lambda: (
                    _tabla_names(page) == sorted(names) and count.inner_text() == said
                ),
                timeout=5_000,
            ):
                failures.append(
                    f"{what} left {len(_tabla_names(page))} rows under «{count.inner_text()}», "
                    f"not {len(names)} under «{said}» (#469)"
                )

        everything = [" ".join(f["name"].split()) for f in live]
        total = len(live)
        _pane(page, "Tabla")
        leaves("the Tabla as it opens", everything, f"{total} registros")
        toggle_layer(page, "Salud")
        if _list_and_pins(page) == on_the_map:
            failures.append("hiding «Salud» in «Capas» changed nothing on Mapa")
        leaves("«Salud» hidden in «Capas»", everything, f"{total} registros")
        toggle_layer(page, "Salud")
        for typed, names in (
            (pharmacy.lower(), [pharmacy]),
            (person.replace("Ñ", "n"), [junta]),
            (street, [pharmacy, school]),
        ):
            search.fill(typed)
            noun = "registro" if len(names) == 1 else "registros"
            leaves(f"typing {typed!r}", names, f"{len(names)} {noun} de {total}")
        _pick(page, "Sector", sector, failures, "the Tabla's Sector list", filters)
        leaves(f"{street!r} in {sector!r}", [pharmacy], f"1 registro de {total}")
        page.screenshot(path=str(SHOTS / "tabla-filters.png"), full_page=False)

        _pane(page, "Mapa")
        if not settles(page, lambda: _list_and_pins(page) == on_the_map, timeout=5_000):
            failures.append(
                f"the Tabla's filters moved Mapa's rows and pins from {on_the_map} "
                f"to {_list_and_pins(page)} (#469)"
            )
        written, scope = _exported(page)
        if len(written) != total or scope != "todo el Registro":
            failures.append(
                f"with the Tabla narrowed the export carried {len(written)} of {total} "
                f"records as {scope!r} (#469)"
            )
        _pane(page, "Tabla")
        leaves("back from Mapa, the Tabla", [pharmacy], f"1 registro de {total}")
        if search.input_value() != street:
            failures.append(
                f"back from Mapa the Tabla's search held {search.input_value()!r} (#469)"
            )

        search.fill("")
        leaves(
            f"the Sector list at {sector!r}",
            in_sector,
            f"{len(in_sector)} registros de {total}",
        )
        search.fill(school)
        leaves(f"{school!r} in {sector!r}", [], f"0 registros de {total}")
        if page.get_by_text("Nada coincide.", exact=True).count() != 1:
            failures.append(
                "with no match the Tabla does not say «Nada coincide.» (#469)"
            )
        page.screenshot(path=str(SHOTS / "tabla-no-match.png"), full_page=False)
        page.get_by_role("button", name="Ver todos", exact=True).click()
        leaves("«Ver todos»", everything, f"{total} registros")
        if search.input_value() != "" or filters.get_by_text("Todos").count() != 1:
            failures.append("«Ver todos» left the Tabla's search or Sector set (#469)")
        search.fill("   ")
        leaves("a search of spaces alone", everything, f"{total} registros")
        search.fill("")
        _a_hidden_row_is_on_the_map_while_open(page, school, failures)
    finally:
        for record in ours.values():
            _web_write(page, "DELETE", f"/apps/territorio/features/{record['id']}", {})
        _reload_map(page)


def _a_hidden_row_is_on_the_map_while_open(page, name, failures):
    """#475: with «Educación» hidden in «Capas», a Place of it opened from the Tabla has its
    pin on the map and «Mover» on its card, while Mapa's list and export leave it out;
    closing the card takes the pin away. On a phone «Mover» closes the card and the pin
    stays to be dragged. `name` stands alone, so the map brought to it holds its pin only."""
    pin, sidebar = page.locator(PIN), page.locator(SIDEBAR)
    row = page.locator(TABLA).get_by_role(
        "button", name=f"Abrir registro «{name}»", exact=True
    )
    mover = sidebar.get_by_role("button", name="Mover", exact=True)

    def draws(pins, when):
        if not settles(page, lambda: pin.count() == pins, timeout=6_000):
            failures.append(
                f"{when} the map drew {pin.count()} pins, not {pins} (#475)"
            )

    shown = page.viewport_size
    toggle_layer(page, "Educación")
    try:
        _pane(page, "Tabla")
        row.click()
        draws(1, f"with {name!r} hidden and open")
        if not settles(page, lambda: mover.count() == 1, timeout=5_000):
            failures.append(f"the card of {name!r}, hidden and open, has no «Mover»")
        page.screenshot(path=str(SHOTS / "tabla-hidden-row.png"), full_page=False)
        if page.locator(ROWS).filter(has_text=name).count() != 0:
            failures.append(f"opening {name!r} brought it back to Mapa's list (#475)")
        written, _ = _exported(page)
        if name in {feature["properties"]["name"] for feature in written}:
            failures.append(f"opening {name!r} brought it back to the export (#475)")
        dismiss(page)
        draws(0, f"with {name!r} hidden and closed")

        _pane(page, "Tabla")
        page.set_viewport_size(PHONE)
        row.click()
        draws(1, f"at 390x844 with {name!r} hidden and open")
        mover.click()
        if not settles(
            page,
            lambda: sidebar.count() == 0 and page.locator(MOVING_PIN).count() == 1,
            timeout=5_000,
        ):
            failures.append(
                f"at 390x844 «Mover» on {name!r}, hidden, left no pin to drag (#475)"
            )
        page.keyboard.press("Escape")
        draws(0, f"at 390x844 with «Mover» on {name!r} left")
    finally:
        page.set_viewport_size(shown)
        toggle_layer(page, "Educación")
    draws(1, f"with {name!r} shown again")


def a_csv_imports_and_says_what_does_not_come_back_in(page, failures):
    """#101: a spreadsheet goes in through the dialog, and the records are there.

    The file is the one a Chilean clinic actually sends — saved by Excel in
    es-CL, so `;` between the cells and a decimal comma inside the coordinates,
    with accents in the names. Nothing below the browser exercises that path
    end to end: the unit tests read the bytes, the integration test calls the
    service, and this is the only check that goes through the upload the person
    actually uses.

    Asserted on the REGISTRY, not on the dialog's own success line. That line is
    the response to the POST and would read "1 creados" even if nothing had been
    written; `registry_feature` is the read a second browser would do.

    The notice is checked the way the KML one is, including the two negatives —
    not before a file is chosen, and not for a GeoJSON — because a notice that is
    always on the screen says nothing about the file in the box.
    """
    name = f"CESFAM Ñuñoa {RUN}"
    # Away from the cadastre and from the other checks' coordinates, nudged per
    # run: every record this gate makes stays (ADR-0005), and a fixed spot would
    # put this run's import on top of the last one's.
    lat, lon = round(-33.46 - NUDGE / 200, 4), round(-70.46 - NUDGE / 200, 4)
    # `;` between the cells and a comma inside the coordinates: in es-CL the
    # comma is the decimal separator, so Excel uses the semicolon to separate.
    # The address cell carries a comma too, which is the other half of the same
    # file — a reader that split on commas would shift every column after it.
    # The classification cells say what the Capas panel says — «Salud», «CESFAM»
    # — because that is what a person copies off the screen. `classify()` matches
    # on the SLUG, so a file typed this way is the one that used to land in Sin
    # clasificar without a count to explain it.
    csv = (
        "Nombre;Categoría;Subcategoría;Latitud;Longitud;Dirección;Teléfono\n"
        f"{name};Salud;CESFAM;{lat};{lon};Avenida Uno 123, local 4;229112233\n"
    ).replace(".", ",")

    # The KML check runs immediately before this one and leaves the dialog OPEN:
    # measured, not assumed — after `set_input_files` its closing Escape does not
    # reach the NcDialog, and the picture that check saves afterwards is a
    # picture of an open dialog. Nothing noticed because it used to be the last
    # thing to run before `browser.close()`. So this check closes what it finds
    # and opens its own: the first assertion below is about a dialog with no file
    # chosen, and a dialog still holding `mymaps.kml` would make it a lie.
    closer = page.get_by_role("dialog").get_by_role("button", name="Close")
    if closer.count() != 0:
        closer.first.click()
        page.wait_for_timeout(600)

    _more(page, "Importar")
    page.wait_for_timeout(600)

    notice = page.get_by_text("no vuelve a entrar")
    if notice.count() != 0:
        failures.append("the CSV notice is shown before a file is even chosen")

    page.locator('input[type="file"]').set_input_files(
        {
            "name": "algo.geojson",
            "mimeType": "application/geo+json",
            "buffer": b'{"type":"FeatureCollection","features":[]}',
        }
    )
    page.wait_for_timeout(400)
    if notice.count() != 0:
        failures.append("the CSV notice is shown for a GeoJSON file")

    page.get_by_label("Conjunto de datos").fill(f"planilla-{RUN}")
    page.locator('input[type="file"]').set_input_files(
        {
            "name": f"planilla-{RUN}.csv",
            "mimeType": "text/csv",
            # UTF-8, as a spreadsheet saving for a Spanish locale writes it.
            "buffer": csv.encode("utf-8"),
        }
    )
    page.wait_for_timeout(500)
    if notice.count() == 0:
        failures.append(
            "choosing a CSV said nothing about the export not coming back in"
        )

    page.get_by_role("button", name="Importar", exact=True).click()
    page.wait_for_timeout(2500)
    page.screenshot(path=str(SHOTS / "csv-import.png"), full_page=False)
    dismiss(page)
    page.wait_for_timeout(800)

    stored = registry_feature(page, name)
    if stored is None:
        failures.append(
            f"{name!r} is not in the Registry, so the CSV imported nothing (#101)"
        )
        return

    if stored.get("datasetId") is None:
        failures.append(
            f"{name!r} carries no datasetId, so it is not an imported record (#101)"
        )

    # The decimal comma survived as a coordinate rather than as a shifted column:
    # geometry here is what the Registry stores, not what the file said.
    position = (stored.get("geometry") or {}).get("coordinates")
    if not position or abs(position[1] - lat) > 1e-6 or abs(position[0] - lon) > 1e-6:
        failures.append(
            f"the imported record sits at {position!r}, not at the [{lon}, {lat}] "
            "the decimal-comma cells described (#101)",
        )

    # Filed where the typed cells say, not in Sin clasificar. Read off the
    # taxonomy the app serves rather than off a number written here, because the
    # seeded ids are the instance's and not this file's.
    salud = next(
        (entry for entry in served_taxonomy(page) or [] if entry["slug"] == "salud"),
        None,
    )
    cesfam = next(
        (
            sub
            for sub in (salud or {}).get("subcategories", [])
            if sub["slug"] == "cesfam"
        ),
        None,
    )
    if cesfam is None:
        failures.append(
            "the app served no «Salud · CESFAM», so nothing could check where the CSV filed"
        )
    elif stored.get("subcategoryId") != cesfam["id"]:
        failures.append(
            f"{name!r} was filed under Subcategory {stored.get('subcategoryId')!r} and not under "
            f"the {cesfam['id']!r} «Salud · CESFAM» the «Salud»/«CESFAM» cells named — a person "
            "typing what the app shows them lands in Sin clasificar (#101)",
        )


def a_kmz_imports_like_the_kml_inside_it(page, errors, failures):
    """#103: the dialog takes a KMZ, warns as it does for a KML, and imports it.

    The PHP tests pin the unzipping — the first `.kml` entry whatever it is
    called, the refusals, the temporary file. What only the running app can
    answer is that a person who picks a `.kmz` in the file dialog sees the
    lossiness notice before committing to it, and that the record comes out the
    other end. Both halves are asserted here: the notice on the screen, and the
    record in the REGISTRY rather than in the dialog's own summary, which is the
    server's own reply and would say "1 creado" whether or not anything was
    written.

    The archive is awkward in the two ways real ones are, because those are the
    criteria: named `.KMZ` in capitals, and holding an icon ahead of a document
    that nobody called `doc.kml`.

    The Place it imports is left behind, sited at this run's nudge like every
    other record these checks create. A leftover Place is inert — unlike a
    leftover Sector, which would claim every Place it covers, run after run.
    """
    name = f"Junta del KMZ {RUN}"
    lat, lon = -33.49 - NUDGE / 200, -70.49 - NUDGE / 200
    kml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Folder><name>Salud</name>'
        f"<Placemark><name>{name}</name>"
        f"<Point><coordinates>{lon},{lat},0</coordinates></Point>"
        "</Placemark></Folder></Document></kml>"
    ).encode()

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        # Ahead of the KML on purpose: "the first entry" and "the first .kml
        # entry" are different rules, and only the second one is the format's.
        archive.writestr("images/icono.png", "no soy kml")
        archive.writestr("capa principal.kml", kml)
    kmz = buffer.getvalue()

    # The CSV check runs immediately before this one and leaves its dialog OPEN,
    # for the reason that check documents: after `set_input_files` an Escape does
    # not reach the NcDialog. Clicking the toolbar button behind an open modal
    # does not open a second one, so this check closes what it finds first.
    closer = page.get_by_role("dialog").get_by_role("button", name="Close")
    if closer.count() != 0:
        closer.first.click()
        page.wait_for_timeout(600)

    _more(page, "Importar")
    page.wait_for_timeout(600)

    # The file picker offers it. Asserted on the attribute because Playwright
    # sets the file straight onto the input and would sail past an `accept` that
    # no longer listed the format — a person choosing the file by hand would not.
    accept = page.locator('input[type="file"]').get_attribute("accept") or ""
    if ".kmz" not in accept:
        failures.append(
            f"the import dialog does not offer .kmz in the file picker: {accept!r}"
        )

    page.locator('input[type="file"]').set_input_files(
        {
            "name": f"catastro-{RUN}.KMZ",
            "mimeType": "application/vnd.google-earth.kmz",
            "buffer": kmz,
        }
    )
    page.wait_for_timeout(400)
    if page.get_by_text("No trae teléfono").count() == 0:
        failures.append("choosing a KMZ said nothing about what it cannot carry")

    # Kept: the notice is a sentence a person reads, and a count of zero is not
    # something anybody can check back on afterwards.
    page.screenshot(path=str(SHOTS / "kmz-import.png"), full_page=False)

    # A Dataset of this run's own, so re-running updates nothing from last time:
    # matching is on (Dataset, external id).
    page.get_by_label("Conjunto de datos").fill(f"kmz-{RUN}")
    page.get_by_role("button", name="Importar", exact=True).click()
    page.wait_for_timeout(2500)

    imported = registry_feature(page, name)
    if imported is None:
        failures.append(f"the KMZ import left no {name!r} in the Registry")
    elif (imported.get("geometry") or {}).get("type") != "Point":
        failures.append(
            f"the record from the KMZ arrived as {imported.get('geometry')!r}"
        )

    # And a `.kmz` that is not an archive is answered with the sentence, not with
    # a stack trace or a silent nothing. Same dialog, still open.
    before = len(errors)
    page.locator('input[type="file"]').set_input_files(
        {
            "name": f"roto-{RUN}.kmz",
            "mimeType": "application/vnd.google-earth.kmz",
            "buffer": b"no soy un zip",
        }
    )
    page.wait_for_timeout(400)
    page.get_by_role("button", name="Importar", exact=True).click()
    page.wait_for_timeout(2000)
    if page.get_by_text("no es un KMZ").count() == 0:
        failures.append("a .kmz that is not an archive was not refused in words")

    # The refusal IS an HTTP 422 and the browser logs every failed response as a
    # console error, which main()'s run-wide gate would then report. Exactly the
    # entries this refusal added are dropped, and only the 422 among them — the
    # same scoping the Capas refusals use.
    errors[before:] = [
        message
        for message in errors[before:]
        if "422" not in message.rsplit(" [", 1)[0]
    ]

    dismiss(page)
    page.wait_for_timeout(400)


def a_file_already_in_files_imports_without_being_uploaded(page, errors, failures):
    """#104: the file is already in Nextcloud Files, and is imported from there.

    The whole point of the slice is the half no PHP test can reach: the request
    carries a PATH, and the bytes are read by the server from the caller's own
    tree. So the file is put into Files over WebDAV first — the way a person
    would have got it there — and then picked with the platform's own file
    picker, which is what `OC.dialogs.filepicker` opens.

    Asserted on the REGISTRY, like every other import check here: the dialog's
    success line is the server's own reply and would read "1 creados" whether or
    not a record was written.

    The picker is core's, not this app's, so its markup is the one thing in this
    function that can change under us. It is driven by the file's own name and a
    Choose/Elegir button, and it leaves a screenshot either way — if this fails
    on a selector rather than on the app, `files-picker.png` is what says so.

    A KML is picked BEFORE the GeoJSON that gets imported, because the reader is
    chosen from the name in both directions and the only place that can be seen
    is the browser: `chosenName` reads the suffix off the PATH when one is
    chosen and off the uploaded File when one is not, and nothing else in the
    repo loads a component. #103 added the lossiness notice precisely so a
    person is warned before importing, and a file reached through Files must
    warn them the same way. The same pass checks that choosing from Files clears
    the upload control — otherwise the control names one file while the hint
    names another, and only the hint is true.
    """
    name = f"Plaza de Archivos {RUN}"
    lat, lon = round(-33.47 - NUDGE / 200, 4), round(-70.47 - NUDGE / 200, 4)
    filename = f"catastro-{RUN}.geojson"
    geojson = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                    "properties": {
                        "uid": f"files:{RUN}",
                        "name": name,
                        "category": "salud",
                        "subcategory": "cesfam",
                        "source": "prueba",
                    },
                }
            ],
        }
    )

    # Into the user's own Files tree, over WebDAV, with the session this browser
    # already has. Not through the app: the criterion is that a file somebody
    # else put there imports, so nothing this app wrote may be involved.
    kml_name = f"catastro-{RUN}.kml"

    def into_files(path, body):
        return page.evaluate(
            """async ([path, body]) => {
                const response = await fetch(`/remote.php/dav/files/admin/${path}`, {
                    method: 'PUT',
                    headers: { requesttoken: window.OC.requestToken },
                    body,
                })
                return response.status
            }""",
            [path, body],
        )

    for path, body in ((filename, geojson), (kml_name, '<?xml version="1.0"?><kml/>')):
        written = into_files(path, body)
        if written not in (201, 204):
            failures.append(
                f"could not put {path!r} into Files over WebDAV: HTTP {written}"
            )
            return

    closer = page.get_by_role("dialog").get_by_role("button", name="Close")
    if closer.count() != 0:
        closer.first.click()
        page.wait_for_timeout(600)

    _more(page, "Importar")
    page.wait_for_timeout(600)
    page.get_by_label("Conjunto de datos").fill(f"archivos-{RUN}")

    # An upload chosen first, so that picking from Files has something stale to
    # clear. Without it the next assertion would pass on an input nobody filled.
    page.locator('input[type="file"]').set_input_files(
        {
            "name": f"subido-{RUN}.geojson",
            "mimeType": "application/geo+json",
            "buffer": b'{"type":"FeatureCollection","features":[]}',
        }
    )
    page.wait_for_timeout(400)
    if page.locator('input[type="file"]').evaluate("input => input.files.length") != 1:
        failures.append(
            "the upload control did not take the file this check gave it (#104)"
        )

    def choose_from_files(wanted):
        """Open core's picker and choose `wanted`; False if the picker is what moved."""
        page.get_by_role("button", name="Desde archivos de Nextcloud").click()

        # The picker is core's own dialog, opened on top of this app's.
        picker = page.get_by_role("dialog").last
        try:
            picker.get_by_text(wanted, exact=False).first.wait_for(timeout=20_000)
        except PlaywrightTimeout:
            page.screenshot(path=str(SHOTS / "files-picker.png"), full_page=False)
            failures.append(
                f"the Nextcloud file picker never listed {wanted!r} — see files-picker.png "
                "(the button opened nothing, or core's picker moved)",
            )
            return False

        picker.get_by_text(wanted, exact=False).first.click()
        page.screenshot(path=str(SHOTS / "files-picker.png"), full_page=False)
        choose = picker.get_by_role(
            "button",
            name=re.compile(r"^(choose|elegir|select|seleccionar)", re.IGNORECASE),
        )
        if choose.count() == 0:
            failures.append(
                "core's file picker offered no Choose button — see files-picker.png"
            )
            return False
        choose.first.click()
        page.wait_for_timeout(600)
        return True

    # The KML first: the reader is chosen from the name, and a person reaching a
    # KML through Files must get the same warning an uploaded KML raises (#103).
    if not choose_from_files(kml_name):
        return
    if page.get_by_text("No trae teléfono").count() == 0:
        failures.append(
            "a KML chosen from Files said nothing about what it cannot carry (#104)"
        )
    if page.locator('input[type="file"]').evaluate("input => input.files.length") != 0:
        failures.append(
            "choosing from Files left the upload control naming another file, so the "
            "control and the hint below it disagree (#104)",
        )

    # Then the GeoJSON that is actually imported. The warning going away is the
    # other half of the same branch: the suffix is read off the new path.
    if not choose_from_files(filename):
        return
    if page.get_by_text("No trae teléfono").count() != 0:
        failures.append(
            "a GeoJSON chosen from Files still raised the KML warning (#104)"
        )

    # The dialog says which file it is about to import, and says it as a PATH:
    # that sentence is the difference between a second upload and this slice.
    if not settles(
        page, lambda: page.get_by_text("ya está en tus archivos").count() != 0
    ):
        failures.append(
            "the import dialog never said the chosen file is already in Files"
        )

    page.get_by_role("button", name="Importar", exact=True).click()
    page.wait_for_timeout(2500)
    page.screenshot(path=str(SHOTS / "files-import.png"), full_page=False)

    stored = registry_feature(page, name)
    if stored is None:
        failures.append(
            f"{name!r} is not in the Registry: importing from Files wrote nothing (#104)"
        )
    elif stored.get("datasetId") is None:
        failures.append(
            f"{name!r} carries no datasetId, so it is not an imported record (#104)"
        )

    # And a path nobody can reach is the Spanish 422 the dialog shows, never a
    # 500. Posted directly because no picker will offer another user's file.
    before = len(errors)
    refusal = page.evaluate(
        """async () => {
            const body = new FormData()
            body.append('path', '/no-existe-en-ninguna-parte.geojson')
            body.append('dataset', 'archivos-refusal')
            const response = await fetch('/index.php/apps/territorio/import', {
                method: 'POST',
                headers: { requesttoken: window.OC.requestToken },
                body,
            })
            return { status: response.status, body: await response.json() }
        }""",
    )
    if refusal["status"] != 422:
        failures.append(
            f"an unreachable path answered HTTP {refusal['status']}, not 422 (#104)"
        )
    elif "Nextcloud" not in (refusal["body"].get("message") or ""):
        failures.append(
            f"the refusal for an unreachable path reads {refusal['body']!r} (#104)"
        )

    # The refusal IS an HTTP 422 and the browser logs every failed response as a
    # console error, which main()'s run-wide gate would then report. Exactly the
    # entries this refusal added are dropped, and only the 422 among them — the
    # same scoping the KMZ refusal uses.
    errors[before:] = [
        message
        for message in errors[before:]
        if "422" not in message.rsplit(" [", 1)[0]
    ]

    dismiss(page)
    page.wait_for_timeout(400)

    # The file itself is not left in Files: it is not a Registry record and
    # nothing here retires it, so it would pile up one per run.
    page.evaluate(
        """async (paths) => {
            for (const path of paths) {
                await fetch(`/remote.php/dav/files/admin/${path}`, {
                    method: 'DELETE',
                    headers: { requesttoken: window.OC.requestToken },
                })
            }
        }""",
        [filename, kml_name],
    )


def occ_import_names_the_formats_it_takes(failures):
    """#103: `occ territorio:import` says KMZ is one of the formats it takes.

    Read off the running command rather than off the source, because the source
    is what it was written from: the criterion is that a person typing `--help`
    is told, and only the command can say what it prints.
    """
    printed = occ("territorio:import", "--help")
    if printed.returncode != 0:
        skip(
            "occ territorio:import --help did not run, so the formats it names are unchecked"
        )
        return

    if "KMZ" not in printed.stdout.decode(errors="replace"):
        failures.append(
            "occ territorio:import does not name KMZ among the formats it takes"
        )


def kml_says_what_it_cannot_carry(page, failures):
    """#8: "The import preview states plainly which fields KML cannot carry."

    Before the import runs, not after — the point is that someone expecting
    their phone numbers can still choose a different file.
    """
    _more(page, "Importar")
    page.wait_for_timeout(600)

    warning = page.get_by_text("No trae teléfono")
    if warning.count() != 0:
        failures.append("the KML warning is shown before a file is even chosen")

    # A GeoJSON must not raise it either, or the warning means nothing.
    page.locator('input[type="file"]').set_input_files(
        {
            "name": "algo.geojson",
            "mimeType": "application/geo+json",
            "buffer": b'{"type":"FeatureCollection","features":[]}',
        }
    )
    page.wait_for_timeout(400)
    if warning.count() != 0:
        failures.append("the KML warning is shown for a GeoJSON file")

    page.locator('input[type="file"]').set_input_files(
        {
            "name": "mymaps.kml",
            "mimeType": "application/vnd.google-earth.kml+xml",
            "buffer": b'<?xml version="1.0"?><kml/>',
        }
    )
    page.wait_for_timeout(400)
    if warning.count() == 0:
        failures.append("choosing a KML said nothing about what it cannot carry")

    dismiss(page)
    page.wait_for_timeout(400)


# What #37 settled the map pin at, and what the Datos list and the Capas legend
# deliberately stayed at. Named here rather than inlined because the point of
# the decision is that the three do NOT move together: the pin is the only mark
# with no label beside it, and "scale them all up" is the change this guards.
PIN_DOT, PIN_GLYPH = 26, 19
LIST_SWATCH, LIST_GLYPH = 18, 12
CAPAS_SWATCH, CAPAS_GLYPH = 16, 11


def a_pin_says_what_kind_of_place_it_is(page, failures):
    """#20: the pictogram, where it has to work — a pin with no label beside it.

    Hue only groups Categories into six families (ADR-0013), so this glyph is
    what tells a colegio from a farmacia, and it is the half a dichromacy cannot
    take away. On the map there is no text to fall back on.

    Since #37 it also measures the pin, because "26px with a 19px glyph" is not
    visible anywhere else: the size lives in a `divIcon` option and a stylesheet,
    and no unit test renders either. The anchor is measured with it — Leaflet
    centres a divIcon by writing negative margins from `iconAnchor`, so a dot
    resized without its anchor draws every pin off the coordinate it belongs to,
    silently and everywhere.

    Creates its own Salud record rather than trusting the instance to hold one:
    a check that cannot set up its own data has nothing to say. The expected fill
    is read out of the taxonomy the app serves for the same reason the Capas
    check reads it — a copy here could agree with itself while the app disagreed
    with both.
    """
    salud = _served_categories(page).get("salud")
    if salud is None:
        failures.append(
            "the app serves no 'salud' Category, so the glyph check could not run"
        )
        return

    name = f"CESFAM del Navegador {RUN}"

    start_a_place(page)
    form_field(page, "Nombre").fill(name)
    open_optional_fields(page)
    page.get_by_label("Latitud").fill(f"-33.5{340 + NUDGE}")
    page.get_by_label("Longitud").fill(f"-70.5{340 + NUDGE}")

    # NcSelect labels its options "Category · Subcategory", because "Otro"
    # appears in nearly every Category and means something different in each.
    # The exact-matching of the locator itself is _pick's, for the «+» reason it
    # states.
    if not _pick(page, "Subcategoría", "Salud · CESFAM", failures, "the Salud place"):
        dismiss(page)
        return

    save(page, failures, "the Salud place")
    dismiss(page)
    page.wait_for_timeout(400)

    stored = registry_feature(page, name)
    if stored is None:
        failures.append(
            f"{name!r} did not reach the Registry, so its pin was not checked"
        )
        return

    # Narrow the map to this one record: a pin inside a cluster is not rendered.
    _only_on_the_map(page, name)

    pin = page.locator(".territorio-pin__dot").first
    if pin.count() == 0:
        failures.append(f"{name!r} is in the Registry but drew no pin")
        _whole_map(page)
        return

    painted = pin.evaluate(
        """(dot) => {
            const svg = dot.querySelector('svg')
            const path = dot.querySelector('svg path')
            const rgb = getComputedStyle(dot).backgroundColor.match(/\\d+/g) || []
            const marker = dot.parentElement
            const box = dot.getBoundingClientRect()
            const glyphBox = svg ? svg.getBoundingClientRect() : null
            const margins = getComputedStyle(marker)
            return {
                fill: '#' + rgb.slice(0, 3).map((n) => (+n).toString(16).padStart(2, '0')).join(''),
                glyph: svg ? svg.id : null,
                glyphFill: path ? getComputedStyle(path).fill : null,
                dot: [Math.round(box.width), Math.round(box.height)],
                mark: glyphBox ? [Math.round(glyphBox.width), Math.round(glyphBox.height)] : null,
                anchor: [parseFloat(margins.marginLeft), parseFloat(margins.marginTop)],
            }
        }""",
    )

    if painted["glyph"] != "hospital":
        failures.append(
            f"a Salud pin carries the {painted['glyph']!r} glyph, expected 'hospital' — the "
            f"pictogram is what identifies a Category on the map",
        )
    if painted["fill"] != salud:
        failures.append(
            f"a Salud pin is filled {painted['fill']}, but the taxonomy the app serves says "
            f"{salud}",
        )
    if painted["glyphFill"] != "rgb(255, 255, 255)":
        failures.append(
            f"the glyph is drawn {painted['glyphFill']}, not white — the ramp clears 3:1 "
            f"against white and was never checked against anything else",
        )

    if painted["dot"] != [PIN_DOT, PIN_DOT]:
        failures.append(
            f"a pin draws {painted['dot']}px, not {PIN_DOT}px — #37 raised it because 22/14 was "
            f"reported as not easily visualised on a real basemap",
        )
    if painted["mark"] != [PIN_GLYPH, PIN_GLYPH]:
        failures.append(
            f"a pin's glyph draws {painted['mark']}px, not {PIN_GLYPH}px — the mark is what the "
            f"size was raised for, and a bigger dot around the same mark buys nothing",
        )

    # Derived from the dot that was just measured, not from PIN_DOT: this is
    # asking whether the anchor followed the size, and pinning both to the same
    # constant would make it agree with itself while every pin sat off its
    # coordinate.
    centred = [-painted["dot"][0] / 2, -painted["dot"][1] / 2]
    if painted["anchor"] != centred:
        failures.append(
            f"a {painted['dot']}px pin is anchored at {painted['anchor']}px, not {centred}px — "
            f"iconAnchor did not follow iconSize, so the pin no longer sits on its coordinate",
        )

    # "Comfortably readable on a real basemap" is the criterion #37 is judged on
    # and no assertion settles it. Saved over live OSM tiles, with the map
    # narrowed to this one record, so whoever lands it can look and say what they
    # saw — per the slice contract, and per #37's own "confirmed by a person".
    page.locator('[data-testid="map-canvas"]').screenshot(
        path=str(SHOTS / "pin-legibility.png")
    )
    _whole_map(page)

    # Retired again, so this run still leaves behind exactly the Place and the
    # Sector that the later count assertions are written against. Retiring rather
    # than deleting because ADR-0005 has no delete — and it is the app's own way
    # of taking something off the map, so it costs nothing to exercise it.
    retire_the_runs_record(page, name)


CLUSTER = ".territorio-cluster"
RING = ".territorio-cluster__ring"

# The bubble, and the count disc inside it. Each is written twice — `iconSize`
# in the component and `width`/`height` in its stylesheet — and #37 is the
# slice that learned what an unmeasured copy costs: a mark resized without its
# anchor draws every marker off the coordinate it belongs to, silently. So the
# numbers live here and the check below measures what the browser actually drew
# against them, rather than anybody keeping four copies in step by eye.
CLUSTER_DISC, CLUSTER_COUNT, CLUSTER_BAND = 36, 24, 4

# What markercluster's own stylesheet paints a bubble, by child count. Named
# here so the check can say "this is a count hue" rather than "this is not the
# colour I expected" — the whole of #22 is that these ever reached the map.
COUNT_HUES = {"#b5e28c", "#6ecc39", "#f1d357", "#f0c20c", "#fd9c73", "#f08017"}


def _a_clustered_place(page, name, subcategory, offset, failures, quality=None):
    """One Place, typed, a few metres from its neighbours, with its Exactitud.

    Metres apart on purpose: three records inside markercluster's 80px radius
    are one bubble at the zoom the map opens on, which is the only way to get a
    cluster to look at. The coordinate is typed rather than clicked for the
    reason create_a_place() gives — what is under a given pixel is not this
    check's subject.

    «Exactitud» is only offered once there is a coordinate to describe
    (`FeatureDetail.vue`, `v-if="hasCoordinates"`), so it is set last.
    """
    to_list(page)
    start_a_place(page)
    form_field(page, "Nombre").fill(name)
    open_optional_fields(page)
    page.get_by_label("Latitud").fill(f"-33.5{300 + NUDGE + offset}")
    page.get_by_label("Longitud").fill(f"-70.5{300 + NUDGE + offset}")

    for label, option in (("Subcategoría", subcategory), ("Exactitud", quality)):
        if option is None:
            continue
        if not _pick(page, label, option, failures, f"{name!r}"):
            # Not saved: a record the pick never filed would land under «Sin
            # clasificar» and fail the map checks far from this cause.
            dismiss(page)
            page.wait_for_timeout(400)
            return

    save(page, failures, f"{name!r}")
    dismiss(page)
    page.wait_for_timeout(400)


def _more_filters(page):
    """Open «Más filtros», where Buscar, Tipo and Ubicación are (#474), unless it is open."""
    more = page.locator(MORE)
    if more.get_attribute("aria-expanded") == "false":
        more.click()


def _search_analysis(page, query):
    """Type `query` in Análisis's own search."""
    _more_filters(page)
    page.locator(ANALYSIS_SEARCH).fill(query)


def _only_on_the_map(page, query):
    """Narrow the map to the assets holding `query`: Análisis's own search, then «Ver en
    el mapa». The search box narrows nothing (#468); _whole_map() undoes this."""
    _pane(page, "Análisis")
    _search_analysis(page, query)
    show = page.get_by_role("button", name="Ver en el mapa", exact=True)
    if settles(page, lambda: show.is_enabled(), timeout=3_000):
        show.click()
    else:
        _pane(page, "Mapa")
    page.wait_for_timeout(1200)


def _whole_map(page):
    """Leave _only_on_the_map(): «Ver todo el mapa» brings every record back, and
    Análisis's own search is emptied, or Análisis keeps counting that one query."""
    back = page.get_by_role("button", name="Ver todo el mapa", exact=True)
    if back.count() > 0:
        back.click()
    _pane(page, "Análisis")
    _search_analysis(page, "")
    _pane(page, "Mapa")


def _pick(page, label, option, failures, what, within=None):
    """Commit an NcSelect choice through the keyboard, once its option is offered.

    The fill-and-Enter this replaces committed nothing whenever the dropdown
    had not rendered its options yet, and the record then filed under «Sin
    clasificar» with no refusal — the race that drew a grey marker in run
    6a57c7's cluster bubble, whose bands said one Salud record that the
    Registry held as «Sin clasificar · Otro».

    The offer is read out of the rendered rows by textContent — the same idiom
    `_picker_options()` states the wrap reason for — and NOT by accessible
    name: NcSelect paints option labels as `name-parts` spans, and the
    accessibility tree's name for those is not the label's text (probed:
    "Salud · Prueba 20f1af" offered verbatim, role-name match count 0 — while
    "Salud · CESFAM" matched, which is why only the just-added-subcategory
    filings failed). Enter on the FIELD rather than a click on the option, for
    the same reason: the drawer re-renders under the map's churn and vue-select
    rebuilds its menu between frames, so an option that is present can be
    forever unclickable, but the keyboard is not an element. The commitment is
    verified in `.vs__selected` and retried, so a pick that never lands fails
    loudly at the cause instead of misfiling the record.

    `exact=True` on the field for the reason the checks below state: the label
    "Subcategoría" is a substring of the accessible name of each of #44's
    twelve «+» buttons. `within` scopes the field where another control wears
    the same label (the Tabla's «Sector» column toggle and the list's «Sector»).
    """
    field = (within or page).get_by_label(label, exact=True)
    rows = page.locator(".vs__dropdown-option")

    def offered():
        return any(option in said for said in rows.all_text_contents())

    for _ in range(3):
        field.click()
        field.fill(option)
        if settles(page, offered, timeout=5_000):
            field.press("Enter")
            page.wait_for_timeout(300)
            if any(
                option in said
                for said in (within or page)
                .locator(".vs__selected")
                .all_text_contents()
            ):
                return True
        # The dropdown's state is unknown here (a failed Enter may have closed
        # it), and an Escape pressed on a closed select bubbles into the
        # caller's draft — so close it only while it is really open.
        if rows.count() > 0:
            field.press("Escape")
            page.wait_for_timeout(300)
    failures.append(f"«{label}» never offered {option!r}, so {what} could not be filed")
    return False


def _ring_segments(gradient):
    """The bands of a computed `conic-gradient()`, as [(hex, from%, to%)].

    Read positionally rather than by splitting on commas: a colour stop IS
    commas, and browsers disagree about whether `#99564e 0% 66.67%` comes back
    as one double-position stop or as two single ones — and Chrome serialises
    the position in `deg` while the stylesheet wrote `%`. Every position is
    therefore attached to the nearest colour before it, normalised, and runs of
    the same colour are merged into one band.

    Returns None for a unit nothing here knows, so an unreadable gradient fails
    loudly instead of measuring as zero.
    """
    text = gradient or ""
    colours = [
        (m.start(), _as_hex(m.group(0))) for m in re.finditer(r"rgba?\([^)]*\)", text)
    ]
    positions = []
    for match in re.finditer(r"(-?[\d.]+)(deg|%|turn)", text):
        value, unit = float(match.group(1)), match.group(2)
        positions.append(
            (match.start(), {"%": value, "deg": value / 3.6, "turn": value * 100}[unit])
        )

    if not colours or re.search(r"[\d.]+(grad|rad)\b", text):
        return None

    bands = []
    for index, (at, colour) in enumerate(colours):
        until = colours[index + 1][0] if index + 1 < len(colours) else len(text)
        mine = [value for start, value in positions if at < start < until]
        if not mine:
            return None
        if bands and bands[-1][0] == colour:
            bands[-1] = (colour, bands[-1][1], max(mine))
        else:
            bands.append((colour, min(mine), max(mine)))

    return bands


# The ring every pin and cluster bubble wears: one fixed dark ink, not a theme
# variable. The basemap tiles are light in both themes, and this ink measures
# >= 10.6:1 over every surface and >= 3:1 over every legal fill
# (tools/ramp-check.py, map-legibility.md §2.2) — which is why the colour is
# asserted identical across both themes below.
PIN_RING_INK = "#171717"


def the_exactitud_is_drawn_on_the_pin(page, failures):
    """#23: an `aproximada` coordinate wears a dashed ring, an `exacta` one does not.

    `locationQuality` was stored, validated, imported, exported and historicised,
    and drawn nowhere — so the map asserted a precision the Registry never
    claimed, and a team deciding where to visit had no way to tell a street from
    a guess.

    Measured as computed style rather than as a screenshot, because remote OSM
    tiles under every picture would flake this into being ignored
    (`docs/design/map-legibility.md` § 6). Run in both themes because the
    treatment must not depend on which one is on — the tiles the ring sits on
    are light in both, so the border COLOUR is one fixed ink, asserted
    identical across both themes (§2.2): a dash is a pattern, and if the ink
    ever became a theme hue it would be joining the one channel this map
    already overloads (ADR-0013).

    The quality is read back out of the Registry first. That the sidebar can
    show «Aproximada» proves nothing about what was written, which is this
    gate's whole reason for existing.
    """
    expected = {
        f"Cúmulo {RUN} aproximado": "aproximada",
        f"Cúmulo {RUN} exacto": "exacta",
    }

    for name, quality in expected.items():
        stored = registry_feature(page, name)
        if stored is None:
            failures.append(
                f"{name!r} did not reach the Registry, so its ring was not checked"
            )
            return
        if stored.get("locationQuality") != quality:
            failures.append(
                f"{name!r} is stored as {stored.get('locationQuality')!r}, not {quality!r} — "
                f"the form did not write the Exactitud, so the ring below would prove nothing",
            )
            return

    backgrounds = {}

    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        page.wait_for_timeout(300)
        backgrounds[scheme] = _as_hex(
            page.evaluate(
                "() => getComputedStyle(document.body).getPropertyValue('--color-main-background')",
            )
        )

        for name, quality in expected.items():
            _only_on_the_map(page, name)
            pin = page.locator(".territorio-pin__dot").first
            if pin.count() == 0:
                failures.append(f"{name!r} drew no pin in the {scheme} theme (#23)")
                continue

            ring = pin.evaluate(
                """(dot) => {
                    const style = getComputedStyle(dot)
                    return { style: style.borderTopStyle, colour: style.borderTopColor }
                }""",
            )
            wanted = "dashed" if quality == "aproximada" else "solid"

            if ring["style"] != wanted:
                failures.append(
                    f"an «{quality}» pin draws a {ring['style']} ring in the {scheme} theme, "
                    f"expected {wanted} — #23 is that the two look identical",
                )
            if _as_hex(ring["colour"]) != PIN_RING_INK:
                failures.append(
                    f"the {scheme}-theme ring on {name!r} is {ring['colour']}, not the fixed "
                    f"{PIN_RING_INK} both themes share — the tiles are light in both "
                    f"(map-legibility.md §2.2), and a theme variable here would be the "
                    f"channel ADR-0013 says a treatment must not use",
                )

            if quality == "aproximada":
                page.locator('[data-testid="map-canvas"]').screenshot(
                    path=str(SHOTS / f"approximate-pin-{scheme}.png")
                )

    page.emulate_media(color_scheme="no-override")
    _whole_map(page)
    page.wait_for_timeout(400)

    # A silent half-run, the way the app-icon check meets it: with a theme pinned
    # on the instance, `prefers-color-scheme` switches nothing and the loop above
    # checked one theme twice.
    if backgrounds["light"] == backgrounds["dark"]:
        skip(
            "the dashed ring was only checked in one theme: this instance pins a theme, so "
            "prefers-color-scheme does not switch it"
        )


def a_cluster_says_what_is_under_it(page, failures):
    """#22: a cluster is coloured by the Categories it holds, never by its size.

    markercluster buckets on `getChildCount()` alone, so green meant «Deporte y
    recreación» at one zoom and "more than 100 records" at the next — one channel
    carrying two unrelated meanings, on the same map.

    Three records a few metres apart, two Salud and one Educación, one of the
    Salud ones approximate. That is every criterion in one bubble: proportional
    bands rather than a count hue, a mix that cannot be confused with a single
    Category, a readable count, and #23's dashed ring inherited by a cluster.

    `getAllChildMarkers()` itself is not reachable from the page — Leaflet under
    webpack exports no global, and the map handle is deliberately a non-reactive
    instance property — so the children are established twice over instead: the
    count the bubble writes IS `getChildCount()`, and clicking the bubble expands
    it into the very markers `getAllChildMarkers()` returns, whose fills are then
    compared with the bands. A ring agreeing with both is a ring agreeing with
    its children.
    """
    served = _served_categories(page)
    salud, educacion = served.get("salud"), served.get("educacion")
    if salud is None or educacion is None:
        failures.append(
            "the app serves no 'salud'/'educacion' Category, so the cluster check "
            "could not run"
        )
        return

    _only_on_the_map(page, f"Cúmulo {RUN}")

    bubbles = page.locator(RING)
    if not settles(page, lambda: bubbles.count() == 1, timeout=5_000):
        failures.append(
            f"three records a few metres apart drew {bubbles.count()} cluster bubbles, not one — "
            f"nothing measured the cluster icon (#22)",
        )
        _whole_map(page)
        return

    painted = bubbles.first.evaluate(
        """(ring) => {
            const style = getComputedStyle(ring)
            const count = ring.querySelector('.territorio-cluster__count')
            const inside = count ? getComputedStyle(count) : null
            const box = ring.getBoundingClientRect()
            const countBox = count ? count.getBoundingClientRect() : null
            const margins = getComputedStyle(ring.parentElement)
            return {
                gradient: style.backgroundImage,
                border: style.borderTopStyle,
                count: count ? count.textContent.trim() : null,
                name: ring.parentElement.getAttribute('aria-label'),
                ink: inside ? inside.color : null,
                paper: inside ? inside.backgroundColor : null,
                disc: [Math.round(box.width), Math.round(box.height)],
                countDisc: countBox
                    ? [Math.round(countBox.width), Math.round(countBox.height)]
                    : null,
                rim: parseFloat(style.borderTopWidth),
                anchor: [parseFloat(margins.marginLeft), parseFloat(margins.marginTop)],
            }
        }""",
    )

    if painted["disc"] != [CLUSTER_DISC, CLUSTER_DISC]:
        failures.append(
            f"a cluster bubble draws {painted['disc']}px, not {CLUSTER_DISC}px — a bubble is "
            f"sized above the pin's {PIN_DOT}px so that it reads as more than one record "
            f"before the count inside it is read at all (#22)",
        )

    # Derived from the disc that was just measured, not from CLUSTER_DISC: what
    # is being asked is whether `iconAnchor` followed `iconSize`, and pinning
    # both to the same constant would make the check agree with itself while
    # every bubble sat off the records it covers. Exactly the pin's reasoning
    # above, for the same defect.
    centred = [-painted["disc"][0] / 2, -painted["disc"][1] / 2]
    if painted["anchor"] != centred:
        failures.append(
            f"a {painted['disc']}px cluster is anchored at {painted['anchor']}px, not "
            f"{centred}px — iconAnchor did not follow iconSize, so the bubble no longer sits "
            f"over the records it stands for",
        )

    if painted["countDisc"] != [CLUSTER_COUNT, CLUSTER_COUNT]:
        failures.append(
            f"the count disc draws {painted['countDisc']}px, not {CLUSTER_COUNT}px — it covers "
            f"the middle of the gradient, so its size is what is left of the Category bands",
        )
    else:
        # The stylesheet claims a 4px band of Category is left over: (36 - 2·rim
        # - 24) / 2. Measured rather than restated, because the band is what the
        # ring says a cluster's Categories with, and any of the three sizes
        # drifting eats it without anything going red.
        band = (painted["disc"][0] - 2 * painted["rim"] - painted["countDisc"][0]) / 2
        if band != CLUSTER_BAND:
            failures.append(
                f"the Category band around the count measures {band}px, not {CLUSTER_BAND}px — "
                f"a {painted['disc'][0]}px disc with a {painted['rim']}px rim and a "
                f"{painted['countDisc'][0]}px count leaves nothing of the gradient to read",
            )

    if painted["count"] != "3":
        failures.append(
            f"the bubble over three records reads {painted['count']!r} — the count is the one "
            f"thing hue was duplicating, and it has to stay readable (#22)",
        )

    if painted["name"] != "3 lugares":
        failures.append(
            f"a screen reader names the bubble over three Places {painted['name']!r}, "
            f"not '3 lugares' (#435)",
        )

    bands = _ring_segments(painted["gradient"])
    expected = [(salud, 0.0, 66.67), (educacion, 66.67, 100.0)]

    if bands is None:
        failures.append(
            f"the cluster's ring is {painted['gradient']!r}, which holds no readable colour "
            f"stops — the bubble is not segmented by Category at all (#22)",
        )
    elif [band[0] for band in bands] != [colour for colour, _, _ in expected] or any(
        abs(band[index] - want[index]) > 0.6
        for band, want in zip(bands, expected)
        for index in (1, 2)
    ):
        failures.append(
            f"a cluster of two Salud and one Educación draws {bands}, expected {expected} — "
            f"the bands are what say which Categories are under it, in what proportion",
        )

    # No hue that means a COUNT, read off the pixels the bubble really paints.
    # This used to read the ring's `backgroundColor`, which the stylesheet never
    # sets — only `background-image` — so it was always transparent and the
    # assertion could not fail, not even against the regression it names. The
    # bands are where a count hue would have to reappear to be seen.
    if bands is not None:
        reused = sorted({colour for colour, _, _ in bands if colour in COUNT_HUES})
        if reused:
            failures.append(
                f"the cluster's ring paints {reused}, which markercluster uses for its own "
                f"count buckets — a hue that means a number is back on the map (#22)",
            )
    for bucket in (
        "marker-cluster-small",
        "marker-cluster-medium",
        "marker-cluster-large",
    ):
        if page.locator(f".{bucket}").count() > 0:
            failures.append(
                f"the map still draws a {bucket} bubble: hue is carrying the count again"
            )

    if painted["border"] != "dashed":
        failures.append(
            f"a cluster holding an «aproximada» record draws a {painted['border']} ring, not a "
            f"dashed one — #22's last criterion is that it inherits #23's treatment",
        )

    # The count in ink on the theme's own paper: the pair that is legible in both
    # themes by construction, and that no Category colour can be mistaken for.
    if painted["ink"] == painted["paper"]:
        failures.append(
            f"the cluster's count is {painted['ink']} on {painted['paper']} — invisible"
        )

    page.locator('[data-testid="map-canvas"]').screenshot(
        path=str(SHOTS / "cluster-ring.png")
    )

    # Now open it: what falls out is `getAllChildMarkers()`, drawn.
    pins = page.locator(".territorio-pin__dot")
    for _ in range(4):
        if pins.count() == 3:
            break
        if page.locator(CLUSTER).count() == 0:
            break
        page.locator(CLUSTER).first.click()
        page.wait_for_timeout(1200)

    if pins.count() != 3:
        failures.append(
            f"expanding the cluster revealed {pins.count()} pins, not 3 — its children could "
            f"not be compared with the ring (#22)",
        )
    else:
        children = sorted(
            _as_hex(
                pins.nth(index).evaluate("dot => getComputedStyle(dot).backgroundColor")
            )
            for index in range(3)
        )
        wanted = sorted([salud.lower(), salud.lower(), educacion.lower()])
        if children != wanted:
            failures.append(
                f"the cluster's own markers are filled {children}, while its ring claimed "
                f"{wanted} — the bubble is not drawn from the records under it (#22)",
            )

    # Back to the view every later check was written against: this one zoomed in
    # to open the cluster, and a reload is what restores the comuna fit.
    _whole_map(page)
    _reload_map(page)
    page.wait_for_timeout(1000)

    for name in (
        f"Cúmulo {RUN} aproximado",
        f"Cúmulo {RUN} exacto",
        f"Cúmulo {RUN} colegio",
    ):
        retire_the_runs_record(page, name)


def _focused(page):
    """What the keyboard is on right now, and how it is drawn.

    Read in one evaluate rather than through a locator: the thing being checked
    is precisely *which* element has focus, and a locator would ask about an
    element chosen beforehand.
    """
    return page.evaluate(
        """() => {
            const active = document.activeElement
            if (active === null) {
                return null
            }
            const style = getComputedStyle(active)
            return {
                tag: active.tagName.toLowerCase(),
                stroke: active.getAttribute('stroke'),
                role: active.getAttribute('role'),
                tabindex: active.getAttribute('tabindex'),
                label: active.getAttribute('aria-label'),
                outline: `${style.outlineStyle} ${style.outlineWidth} ${style.outlineColor}`,
            }
        }""",
    )


def _tab_to_the_shape(page, colour, presses=60):
    """Press Tab until the keyboard lands on the shape drawn in `colour`.

    Bounded, because the honest answer to "it never arrives" is a failure and not
    a loop. The list is filtered to one record first, so this is a handful of
    stops and not a comuna's worth.
    """
    for _ in range(presses):
        page.keyboard.press("Tab")
        focused = _focused(page)
        if focused is not None and focused["stroke"] == colour:
            return focused

    return None


def a_sector_can_be_reached_and_opened_with_the_keyboard(page, failures):
    """#25: a Sector could be clicked and reached by no other means.

    `L.Marker` defaults to `keyboard: true`, so a Place pin has always been
    tab-focusable; `L.Path` has no keyboard option at all, so every Zone and
    every Route in the Registry was mouse-only (docs/design/map-legibility.md
    D6). Only a browser can say whether a real Tab now lands on a polygon and a
    real Enter opens the record — the unit suite runs in node and loads no
    component, and the element does not even exist until the layer joins the map.

    Draws its own Sector, in a colour of its own, for the reason every other
    check here does: `path[stroke="…"]` is what identifies it among whatever
    else the instance holds, and a check that writes may only write to a record
    it made.
    """
    name = f"Sector Teclado {RUN}"
    colour = "#7c3aed"
    if not draw_a_sector(page, name, failures, colour=colour):
        return

    # A reload, and not Escape: nothing in this app closes a record on Escape
    # (there is no such handler — NcAppSidebar's own button is the way out), and
    # while a record is open its shape on the map is the geoman DRAFT layer.
    # `drawShapes` deliberately skips the feature being edited so nobody drags
    # the vertices of one polygon while looking at another on top of it — and
    # the draft layer is not the Registry's shape and gets no tab stop. Tabbing
    # to it would prove nothing about the map a person actually reads.
    #
    # A reload also starts this check from stored data rather than from the draw
    # that just happened, which is the state every other visit to the map is in.
    _reload_map(page)
    page.wait_for_timeout(1500)

    # From the Registry, so the name this check compares against is the one the
    # server stored and not the one this file typed: an aria-label built from a
    # local literal would agree with itself while the map announced something
    # else entirely.
    stored = registry_feature(page, name)
    if stored is None:
        failures.append(
            f"{name!r} did not reach the Registry, so the keyboard check could not run"
        )
        retire_the_runs_record(page, name)
        return

    # Narrow everything to this one record. That leaves one shape on the map and
    # one row in the list, which is what makes "Tab reaches it" a handful of
    # presses instead of a walk through a comuna.
    page.locator(SEARCH).fill(name)
    page.wait_for_timeout(1200)

    shape = page.locator(f'.leaflet-overlay-pane path[stroke="{colour}"]')
    if not settles(page, lambda: shape.count() > 0, timeout=6_000):
        failures.append(
            f"{name!r} is in the Registry but drew no shape, so it could not be tabbed to"
        )
        page.locator(SEARCH).fill("")
        retire_the_runs_record(page, name)
        return

    page.focus(SEARCH)
    reached = _tab_to_the_shape(page, colour)
    if reached is None:
        failures.append(
            f"Tab never reaches {stored['name']!r}: a Sector is selectable with a mouse and by "
            f"no other means (#25)",
        )
        page.screenshot(path=str(SHOTS / "keyboard-unreachable.png"), full_page=False)
        page.locator(SEARCH).fill("")
        retire_the_runs_record(page, name)
        return

    if reached["label"] != stored["name"]:
        failures.append(
            f"the focused Sector announces {reached['label']!r}, but the Registry holds "
            f"{stored['name']!r} — a screen reader would name the wrong record",
        )
    if reached["role"] != "button":
        failures.append(
            f"the focused Sector carries role={reached['role']!r}, not 'button'"
        )

    # Reaching it is not the same as having a tab stop, measured here: Chromium
    # gives sequential focus to a bare SVG `<path>` in a Leaflet pane with no
    # `tabindex` at all — the 119 unpicked Limit lines walk past in the same Tab
    # order, and dropping the `tabindex` line from src/a11y.js still lets the
    # loop above arrive. Firefox and Safari do not, so the attribute is what the
    # criterion actually rests on and it is asserted rather than inferred from
    # this browser's generosity.
    if reached["tabindex"] != "0":
        failures.append(
            f"the Sector carries tabindex={reached['tabindex']!r}: Chromium focused it anyway, but "
            f"a browser that follows the spec would not (#25)",
        )

    # In both themes, because the ring is drawn in the theme's own primary
    # element colour and a fixed one would disappear into one of them.
    backgrounds = {}
    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        page.wait_for_timeout(300)
        backgrounds[scheme] = page.evaluate(
            "() => getComputedStyle(document.body).getPropertyValue('--color-main-background')",
        )
        outline = _focused(page)["outline"]
        if outline.startswith("none") or " 0px " in outline:
            failures.append(
                f"the focused Sector has no visible focus ring in the {scheme} theme "
                f"(outline: {outline!r})",
            )
        page.screenshot(
            path=str(SHOTS / f"keyboard-focus-{scheme}.png"), full_page=False
        )

    page.emulate_media(color_scheme="no-override")
    page.wait_for_timeout(300)
    if backgrounds["light"] == backgrounds["dark"]:
        skip(
            "the focus ring was only seen in one theme: this instance pins a theme, so "
            "prefers-color-scheme does not switch it"
        )

    # Tab has to keep going. A shape that swallowed the key would strand a
    # keyboard user on the map with the rest of the app behind it.
    page.keyboard.press("Tab")
    after = _focused(page)
    if (
        after is not None
        and after["stroke"] == colour
        and after["label"] == stored["name"]
    ):
        failures.append(
            "Tab does not move on from a focused Sector — the map traps the keyboard"
        )
    page.keyboard.press("Shift+Tab")
    if (_focused(page) or {}).get("label") != stored["name"]:
        failures.append(
            "Shift+Tab does not come back to the Sector: the shapes are one-way"
        )

    page.keyboard.press("Enter")
    # A Sector's card offers «Editar» and no «Mover»: only a Place moves (#317).
    editar = page.locator(SIDEBAR).get_by_role("button", name="Editar", exact=True)
    mover = page.locator(SIDEBAR).get_by_role("button", name="Mover", exact=True)
    if not settles(page, lambda: editar.count() == 1, timeout=6_000):
        failures.append(f"{stored['name']!r}'s card offers no «Editar» (#317)")
    elif mover.count() > 0:
        failures.append(f"{stored['name']!r}'s card offers «Mover» (#317)")
    if not settles(
        page, lambda: page.locator(".territorio-detail").count() > 0, timeout=6_000
    ):
        failures.append(
            f"Enter on {stored['name']!r} opened nothing — the shape is focusable and inert (#25)"
        )
        page.screenshot(path=str(SHOTS / "keyboard-enter-dead.png"), full_page=False)
        page.locator(SEARCH).fill("")
        retire_the_runs_record(page, name)
        return

    edit(page)
    opened = form_field(page, "Nombre").input_value().strip()
    if opened != stored["name"]:
        failures.append(
            f"Enter opened {opened!r} while the keyboard was on {stored['name']!r} — the wrong record",
        )

    # With the record open the shape on the map is the draft layer, drawn in the
    # selected style. All this says is that the map and the sidebar agree about
    # which record is open — the tab stop is asserted after it closes, below,
    # because the draft layer is not the shape that carries one.
    if not shape.first.get_attribute("stroke-dasharray"):
        failures.append(
            f"Enter opened {opened!r} but the shape on the map is not drawn as selected — the "
            f"sidebar and the map disagree about what is open",
        )

    # Closing rebuilds the whole layer group: the element tabbed to a moment ago
    # is gone and this is a NEW path. That it carries the tab stop is the
    # criterion about surviving a rebuild — a poll-driven redraw swaps the group
    # the same way, and an attribute set once at start-up would be lost on the
    # first merge that arrived.
    dismiss(page)
    if not settles(
        page, lambda: page.locator(".territorio-detail").count() == 0, timeout=6_000
    ):
        failures.append(
            "the sidebar did not close, so the redraw after closing was not checked"
        )
    else:
        redrawn = shape.first.evaluate(
            "(path) => ({ tabindex: path.getAttribute('tabindex'), label: path.getAttribute('aria-label') })",
        )
        if redrawn["tabindex"] != "0" or redrawn["label"] != stored["name"]:
            failures.append(
                "a redrawn Sector has no tab stop: the keyboard reaches the shapes only until the "
                f"first rebuild (#25) — tabindex={redrawn['tabindex']!r}, "
                f"aria-label={redrawn['label']!r}",
            )

    page.locator(SEARCH).fill("")
    page.wait_for_timeout(400)
    retire_the_runs_record(page, name)


def the_zoom_controls_are_in_spanish(page, failures):
    """#25: the zoom buttons' titles were Leaflet's English defaults.

    They are the only text on the map a screen reader reads out of a control
    rather than out of a record, in an app whose every other word is Spanish.
    `L.control.zoom` takes `zoomInTitle` / `zoomOutTitle`; nothing else does.
    """
    for selector, expected in (
        (".leaflet-control-zoom-in", "Acercar"),
        (".leaflet-control-zoom-out", "Alejar"),
    ):
        button = page.locator(selector)
        if button.count() == 0:
            failures.append(
                f"there is no {selector} on the map, so its title was not checked"
            )
            continue

        title = button.first.get_attribute("title")
        if title != expected:
            failures.append(
                f"the zoom control {selector} is titled {title!r}, expected {expected!r}"
            )


def feature_route(feature_id):
    """The glob for one record's own route, the one its save, «Mover» and «Retirar» call."""
    return f"**/apps/territorio/features/{feature_id}"


def store_a_place(page, name, subcategory_id, coordinates):
    """Store a Place through the route a new record's «Guardar» calls, with no form open; the HTTP status."""
    return page.evaluate(
        """async ([name, subcategoryId, coordinates]) => (await fetch('/index.php/apps/territorio/features', {
            method: 'POST',
            headers: { requesttoken: window.OC.requestToken, 'content-type': 'application/json' },
            body: JSON.stringify({ name, subcategoryId, geometry: { type: 'Point', coordinates } }),
        })).status""",
        [name, subcategory_id, coordinates],
    )


def registry_features(page):
    """Every record the Registry holds, through the app's own change feed.

    Rather than the screen or the database: it is the read a second browser
    would do, so what comes back proves what was written rather than what a form
    still has values in it.
    """
    return page.evaluate(
        """async () => {
            const response = await fetch(
                '/index.php/apps/territorio/changes?since=0',
                { headers: { requesttoken: window.OC.requestToken } },
            )
            const body = await response.json()
            return body.features || []
        }""",
    )


def registry_feature(page, name):
    """One record as the Registry holds it, by name. None if it is not there."""
    return next(
        (feature for feature in registry_features(page) if feature.get("name") == name),
        None,
    )


def middle_of(box):
    """The middle of a Playwright bounding box, as (x, y)."""
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def drag_by(page, box, dx, dy, still=None):
    """Press on the middle of `box` and drag it `dx`, `dy` pixels, as a hand does.

    With `still`, the hand lets go once that look holds still: Leaflet adds inertia to a
    map pan let go within 50 ms of its last move, so the map would pan on by a distance
    that depends on the runner's speed.
    """
    x, y = middle_of(box)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx, y + dy, steps=6)
    if still is not None:
        held_still(page, still)
    page.mouse.up()


def a_dragged_vertex_stays_with_its_own_record(page, failures):
    """#31: closing an edited Sector must not hand its shape to the next record.

    Geoman binds `remove` to `disable()`, and `disable()` fires `pm:update` when a
    vertex has been dragged. So tearing down the draft layer used to run the
    still-bound handler, emit `reshape` carrying the OLD polygon, and let App.vue
    write it onto the draft that had already become a different record — which
    then saved with somebody else's geometry, because a drawn shape wins over
    typed coordinates.

    Nothing caught it: no unit test loads a component, and the map's own checks
    never switch records mid-edit. It is the same shape of bug as `Guardar` doing
    nothing for eight slices, and it is why this gate exists.

    Asserted on the Registry, not the form. The screen would look right either
    way — the sidebar re-reads from the draft it was just handed.
    """
    place = f"Plaza del Navegador {RUN}"
    sector = f"Sector Navegador {RUN}"

    before = registry_feature(page, place)
    if before is None or (before.get("geometry") or {}).get("type") != "Point":
        skip(
            f"{place!r} is not a Point in the Registry, so the vertex-drag check did not run"
        )
        return

    if not bring_into_the_list(page, sector):
        skip(
            "this run's Sector was not in the list, so the vertex-drag check did not run"
        )
        return

    open_row(page, sector)
    page.wait_for_timeout(1200)

    handles = page.locator(VERTEX_HANDLES)
    if handles.count() == 0:
        failures.append(
            "the open Sector had no draggable vertex, so nothing was dragged"
        )
        dismiss(page)
        return

    drag_by(page, handles.first.bounding_box(), 40, 40)
    page.wait_for_timeout(400)

    # Switch records WITHOUT saving the Sector. This is the whole point: the
    # teardown happens because the draft is being replaced.
    # The list is behind the open record, so the way to another one is the search
    # box, which is also how a person would leave this Sector half-edited.
    titles, problem = _omnibox_pick(page, place, place)
    if problem:
        failures.append(
            f"{place!r} could not be reached while switching records: {problem} (offered {titles})"
        )
        return

    edit(page)
    save(page, failures, "the Place after leaving an edited Sector")

    after = registry_feature(page, place)
    kind = (after.get("geometry") or {}).get("type") if after else None
    if kind != "Point":
        failures.append(
            f"{place!r} was saved with a {kind} after an edited Sector was closed — it took "
            f"the Sector's shape",
        )
    elif after["geometry"]["coordinates"] != before["geometry"]["coordinates"]:
        failures.append(
            f"{place!r} moved from {before['geometry']['coordinates']} to "
            f"{after['geometry']['coordinates']} without anybody editing it",
        )

    dismiss(page)


def cancelling_an_edit_restores_the_stored_place(page, failures):
    """#195: «Cancelar» on a saved record discards the edit.

    The form edits the draft box in place, and «Cancelar» used to flip only the
    form's own flag. The read-only card went on showing the cancelled name, and
    the next «Guardar» saved it along with the edit that followed.

    Asserted on the Registry as well as the card: the card re-reads the draft,
    so only the Registry says what «Guardar» wrote. Each half returns on its
    failure, so a red run never presses «Guardar» on the cancelled name.
    """
    name = f"Plaza del Navegador {RUN}"
    if not bring_into_the_list(page, name):
        failures.append(f"{name!r} is not in the list to edit (#195)")
        return

    open_row(page, name)
    form_field(page, "Nombre").fill(f"Nombre cancelado {RUN}")
    page.locator(".territorio-detail__actions").get_by_role(
        "button", name="Cancelar", exact=True
    ).click()
    page.wait_for_timeout(400)

    shown = card_name(page).inner_text().strip()
    if shown != name:
        failures.append(
            f"«Cancelar» kept the edit: the card says {shown!r}, the Registry {name!r} (#195)"
        )
        dismiss(page)
        return

    edit(page)
    notes = f"Notas tras cancelar {RUN}"
    page.get_by_label("Notas").fill(notes)
    save(page, failures, "the Place after a cancelled edit")

    stored = registry_feature(page, name)
    if stored is None:
        failures.append(
            f"{name!r} is not in the Registry after «Guardar»: the cancelled name was saved (#195)"
        )
    elif stored.get("notes") != notes:
        failures.append(
            f"{name!r} was saved with Notas {stored.get('notes')!r}, not {notes!r} (#195)"
        )

    dismiss(page)


# A Place's fields after «Subcategoría» and «Nombre», in the form's order (#472).
EVERYDAY_FIELDS = (
    "Dirección",
    "Teléfono",
    "Correo",
    "Horario",
    "Persona de contacto",
    "Cargo",
    "Notas",
)


def _fields_in_order(page, labels, failures):
    """#472: the open form shows `labels` in that order, line by line, with
    «Coordenadas y fuente» folded after the last one."""
    sidebar, folded = page.locator(SIDEBAR), page.locator(FOLDED)
    said = [text.strip() for text in folded.locator("summary").all_inner_texts()]
    if said != ["Coordenadas y fuente"] or folded.get_attribute("open") is not None:
        failures.append(
            f"the form folds {said}, not a closed «Coordenadas y fuente» alone (#472)"
        )
        return
    hidden = [
        label
        for label in labels
        if not sidebar.get_by_label(label, exact=True).is_visible()
    ]
    if hidden:
        failures.append(f"the form does not show {hidden} unfolded (#472)")
        return
    # The middle of each: a colour swatch and a text box differ in height.
    places = [
        middle_of(sidebar.get_by_label(label, exact=True).bounding_box())[::-1]
        for label in labels
    ] + [middle_of(folded.bounding_box())[::-1]]
    if places != sorted(places):
        failures.append(f"the form does not show {labels} in order: {places} (#472)")


def the_form_shows_the_everyday_fields(page, errors, failures):
    """#472: a new Place takes every everyday field with nothing unfolded, and the
    Registry holds each one. The folded section takes the coordinate, the Exactitud,
    «Quitar coordenadas» and the Fuente, and unfolds when the server refuses a save."""
    token = uuid.uuid4().hex[:6]
    name = f"Ficha completa {token}"
    typed = {
        "address": f"Pasaje Completo {token}",
        "phone": "+56 9 1111 2222",
        "email": "ficha@example.org",
        "openingHours": "Lunes a viernes, 9 a 18 h",
        "contactPerson": "Persona de Prueba",
        "contactRole": "Encargada de prueba",
        "notes": f"Notas {token}",
    }
    sidebar, folded = page.locator(SIDEBAR), page.locator(FOLDED)
    guardar = sidebar.get_by_role("button", name="Guardar", exact=True)
    quitar = folded.get_by_role("button", name="Quitar coordenadas", exact=True)
    quality = folded.get_by_label("Exactitud", exact=True)

    start_a_place(page)
    before = len(failures)
    _fields_in_order(page, ("Subcategoría", "Nombre", *EVERYDAY_FIELDS), failures)
    if len(failures) > before:
        dismiss(page)
        return
    for hint in ("para colocar el pin", "Sin ubicación", "Se deducen"):
        if sidebar.get_by_text(hint).count() > 0:
            failures.append(f"the form still says «{hint}» (#472)")
    form_field(page, "Nombre").fill(name)
    for label, value in zip(EVERYDAY_FIELDS, typed.values(), strict=True):
        sidebar.get_by_label(label, exact=True).fill(value)

    open_optional_fields(page)
    if quality.count() > 0 or quitar.count() > 0:
        failures.append("a Place with no coordinate offers to rate or drop it (#472)")
    lat, lon = f"-33.5{510 + NUDGE}", f"-70.5{510 + NUDGE}"
    form_field(page, "Latitud").fill(lat)
    form_field(page, "Longitud").fill(lon)
    if not _pick(page, "Exactitud", "Aproximada", failures, name):
        dismiss(page)
        return

    # One character over the column's width, from the server itself, with the field folded away.
    refusal = "La fuente no puede pasar de 255 caracteres."
    said = sidebar.locator(".notecard--error", has_text=refusal)
    source = folded.get_by_label("Fuente", exact=True)
    source.fill("x" * 256)
    folded.locator("summary").click()
    with expected_console_errors(errors, 422):
        guardar.click()
        if not settles(
            page, lambda: said.count() == 1 and source.is_visible(), timeout=5_000
        ):
            failures.append(
                f"a refused «Fuente» shows {said.count()} refusals, and its field is "
                f"{'shown' if source.is_visible() else 'folded away'} (#472)"
            )
            dismiss(page)
            return

    source.fill(f"Catastro {token}")
    save(page, failures, name)
    stored = registry_feature(page, name) or {}
    typed |= {"sourceRef": f"Catastro {token}", "locationQuality": "aproximada"}
    wrong = {key: stored.get(key) for key in typed if stored.get(key) != typed[key]}
    if wrong:
        failures.append(f"the Registry holds {name!r} with {wrong}, not {typed} (#472)")
    at = (stored.get("geometry") or {}).get("coordinates")
    if at != [float(lon), float(lat)]:
        failures.append(f"{name!r} typed at {lat}, {lon} is stored at {at} (#472)")

    edit(page)
    open_optional_fields(page)
    quitar.click()
    if not settles(page, lambda: quality.count() == 0, timeout=5_000):
        failures.append("«Quitar coordenadas» left «Exactitud» in the form (#472)")
    save(page, failures, name)
    stored = registry_feature(page, name) or {}
    if (
        stored.get("geometry") is not None
        or stored.get("sourceRef") != typed["sourceRef"]
    ):
        failures.append(
            f"«Quitar coordenadas» left {name!r} at {stored.get('geometry')!r} "
            f"with the Fuente {stored.get('sourceRef')!r} (#472)"
        )
    sidebar_retire(page).click()
    settles(page, lambda: retired(page, name) is True, timeout=6_000)
    dismiss(page)


def a_late_refusal_leaves_the_open_card_alone(page, errors, failures):
    """#472: a refusal that lands once another record's card is open finds no form to
    unfold, and the card stays."""
    plaza = f"Plaza del Navegador {RUN}"
    title = card_name(page).filter(has_text=plaza)
    centre_on_the_runs_places(page, failures)
    start_a_place(page)
    form_field(page, "Nombre").fill(f"Rechazo tardío {RUN}")
    open_optional_fields(page)
    form_field(page, "Fuente").fill("x" * 256)
    with (
        expected_console_errors(errors, 422),
        hold(page, "**/apps/territorio/features", "POST") as (posts, release),
    ):
        page.get_by_role("button", name="Guardar", exact=True).click()
        if not settles(page, lambda: len(posts) == 1, timeout=5_000):
            failures.append("«Guardar» on a new Place sent no POST to hold (#472)")
            dismiss(page)
            return
        dismiss(page)
        rows_holding(page, plaza).first.click()
        title.wait_for()
        with page.expect_response(lambda response: response.status == 422):
            release()
        painted(page)
    if title.count() != 1:
        failures.append(f"a late refusal closed {plaza!r}'s card (#472)")
    dismiss(page)


def a_record_opens_in_the_sidebar(page, errors, failures):
    """#314: a record opens in the sidebar on Detalles, a save there reaches the
    Registry, Historial lists the Revisions the Registry served, and closing the
    sidebar gives the map the full width.
    #471: the card's «Último cambio» is the newest of them, whatever became of another
    record's history."""
    token = uuid.uuid4().hex[:6]
    first, second = f"Ficha lateral {token}", f"Ficha vecina {token}"
    address = f"Pasaje Lateral {token}"
    rows, sidebar = rows_holding(page, token), page.locator(SIDEBAR)
    note, refusal = page.locator(".territorio-main__error"), "No se pudo guardar"

    def refused(url, what):
        """Guardar answered 500: the refusal shows in the sidebar, not above the view."""
        with refused_requests(page, errors, url, 500, body="{}"):
            page.get_by_role("button", name="Guardar").click()
            if not settles(
                page, lambda: sidebar.get_by_text(refusal).count() > 0, timeout=5_000
            ):
                failures.append(
                    f"a refused {what} shows no «{refusal}» in the sidebar (#314)"
                )
            elif note.count() > 0:
                failures.append(
                    f"a refused {what} shows «{refusal}» above the view too (#314)"
                )

    def says_why(where, parts):
        """The refusal is read above the view, clear of its controls (#468)."""
        if not settles(
            page, lambda: note.is_visible() and refusal in note.inner_text(), 5_000
        ):
            failures.append(f"{where}, «{refusal}» is not read once its record closes")
        _parts_fit(page, where, (".territorio-main__error", *parts), failures)

    # A new record: refused, it has no Historial, and once closed every view says why.
    start_a_place(page)
    form_field(page, "Nombre").fill(first)
    refused("**/apps/territorio/features", "new Place")
    if sidebar.locator(".territorio-history").count() > 0:
        failures.append("a new record's sidebar has a Historial (#314)")
    dismiss(page)
    for view, part in (
        ("Tabla", ".territorio-fullscreen-view"),
        ("Análisis", ".territorio-fullscreen-view"),
        ("Mapa", ".territorio-omnibox"),
    ):
        _pane(page, view)
        says_why(f"on {view}", (".app-navigation-toggle", part))
    page.set_viewport_size(PHONE)
    page.wait_for_function(PHONE_LAYOUT_MATCHES)
    for view in ("Tabla", "Análisis", "Mapa"):
        _phone_view(page, view, failures)
        says_why(f"at 390x844 on {view}", (MENU,))
    page.set_viewport_size({"width": 1400, "height": 900})
    page.wait_for_function(PHONE_LAYOUT_MATCHES)
    to_list(page)
    if registry_feature(page, first) is not None:
        failures.append(f"a refused save of {first!r} reached the Registry (#314)")

    # Spots no other check types a record at, a few metres apart: selecting one
    # flies the map to it at zoom 17 or closer, and the other must stay in that
    # View's list.
    for name, spot in ((first, 500), (second, 503)):
        create_a_place(
            page, name, failures, f"-33.5{spot + NUDGE}", f"-70.5{spot + NUDGE}"
        )
    full = page.locator(MAP_PANE).bounding_box()["width"]

    # Whatever View the earlier checks left may hold neither spot.
    if not zoom_out_until(page, lambda: rows.count() == 2):
        failures.append(
            f"the list shows {rows.count()} rows for {token!r}, not 2 (#314)"
        )
        return

    def on_detalles(name):
        return sidebar.get_by_role(
            "tab", name="Detalles", selected=True
        ).count() == 1 and card_names(page, name)

    rows.filter(has_text=first).click()
    if not settles(page, lambda: on_detalles(first), timeout=5_000):
        failures.append(
            f"selecting {first!r} did not open the sidebar on Detalles (#314)"
        )
        return
    pane = page.locator(MAP_PANE)
    if not settles(
        page,
        lambda: (
            pane.bounding_box()["x"] + pane.bounding_box()["width"]
            <= sidebar.bounding_box()["x"] + 1
        ),
        timeout=2_000,
    ):
        failures.append(
            "the open sidebar covers the map instead of taking its width (#314)"
        )

    # Saved in the sidebar: refused first, then accepted.
    feature = registry_feature(page, first)
    if feature is None:
        failures.append(
            f"{first!r} is not in the Registry to edit in the sidebar (#314)"
        )
        return
    feature_id = feature["id"]
    edit(page)
    form_field(page, "Dirección").fill(address)
    refused(feature_route(feature_id), "save")
    if registry_feature(page, first)["address"]:
        failures.append(
            "a refused save in the sidebar still changed the Registry (#314)"
        )
    save(page, failures, f"{first!r} in the sidebar")
    if not settles(
        page, lambda: registry_feature(page, first)["address"] == address, timeout=5_000
    ):
        failures.append(
            f"saving {first!r} in the sidebar did not reach the Registry (#314)"
        )

    served = served_history(page, feature_id)
    by, last = (
        f"{served[0]['actor']} · {local_time(page, served[0]['changedAt'])}",
        page.locator(LAST_CHANGE),
    )
    if not settles(
        page,
        lambda: last.all_inner_texts() == [f"Último cambio: {by}"],
        timeout=5_000,
    ):
        failures.append(
            f"after an edit the card says {last.all_inner_texts()}, not «Último cambio: {by}» (#471)"
        )
    if card_lines(page) != [["Dirección", address]]:
        failures.append(
            f"{first!r} with only a Dirección shows {card_lines(page)} (#471)"
        )

    open_tab(page, "Historial")
    entries = sidebar.locator(".territorio-history__entry")
    if len(served) < 2 or not settles(
        page,
        lambda: entries.count() == len(served) and entries.first.is_visible(),
        timeout=5_000,
    ):
        failures.append(
            f"Historial lists {entries.count()} Revisions, the Registry served {len(served)} (#314)"
        )
    elif address not in sidebar.locator(".territorio-history").inner_text():
        failures.append(
            f"Historial does not show the saved Dirección {address!r} (#314)"
        )
    elif by not in entries.first.inner_text():
        failures.append(f"Historial's newest entry does not say {by!r} (#471)")

    # Another Feature, selected from Historial, opens on Detalles too.
    rows.filter(has_text=second).click()
    if not settles(page, lambda: on_detalles(second), timeout=5_000):
        failures.append(
            f"selecting {second!r} from Historial did not open it on Detalles (#314)"
        )

    # The first record's history fails once the second, with only a name, is open.
    with (
        expected_console_errors(errors, 500),
        hold(page, f"{feature_route(feature_id)}/history", "GET") as (reads, _),
    ):
        rows.filter(has_text=first).click()
        settles(page, lambda: len(reads) == 1, timeout=5_000)
        rows.filter(has_text=second).click()
        shown = settles(
            page, lambda: on_detalles(second) and last.count() == 1, timeout=5_000
        )
        with page.expect_response(lambda response: response.status == 500):
            reads.pop().fulfill(status=500, body="{}")
        painted(page)
    if not shown or last.count() != 1:
        failures.append(
            f"{second!r}'s card lost its «Último cambio» to {first!r}'s history (#471)"
        )
    if card_lines(page):
        failures.append(
            f"{second!r}, with only a name, shows {card_lines(page)} (#471)"
        )

    page.locator(SIDEBAR_CLOSE).click()
    if not settles(
        page,
        lambda: sidebar.count() == 0 and abs(pane.bounding_box()["width"] - full) <= 1,
        timeout=5_000,
    ):
        failures.append(
            f"closing the sidebar left the map {pane.bounding_box()['width']:.0f}px wide, "
            f"not its full {full:.0f}px (#314)"
        )


def cancelling_a_dragged_sector_restores_its_shape(page, failures):
    """#195: a vertex dragged and then cancelled must not reach a later «Guardar».

    The drag writes straight into the draft's geometry, and «Cancelar» used to
    leave it there with the vertices still draggable in the read-only card. The
    next «Editar» + «Guardar» then saved the cancelled shape.
    """
    if not open_the_runs_sector(page, failures):
        return

    name = f"Sector Navegador {RUN}"
    before = (registry_feature(page, name) or {}).get("geometry")
    # A vertex the pointer can reach. The Sector is fitted to the whole map, so a
    # corner can sit under a control, and a drag that lands on the control
    # moves nothing: the Registry comparison below would then pass on no drag.
    vertex = page.evaluate_handle(
        """() => [...document.querySelectorAll('.leaflet-marker-pane .marker-icon')].find((el) => {
            const box = el.getBoundingClientRect()
            return document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2) === el
        }) ?? null""",
    ).as_element()
    if before is None or vertex is None:
        failures.append(
            f"{name!r} has no stored geometry or no reachable vertex, so nothing was dragged (#195)"
        )
        dismiss(page)
        return

    start = vertex.bounding_box()
    drag_by(page, start, 40, 40)
    page.wait_for_timeout(500)
    end = vertex.bounding_box()
    if end is None or abs(end["x"] - start["x"]) + abs(end["y"] - start["y"]) < 10:
        failures.append(
            "the drag moved no vertex, so «Cancelar» had nothing to discard (#195)"
        )
        dismiss(page)
        return

    handles = page.locator(VERTEX_HANDLES)
    page.locator(".territorio-detail__actions").get_by_role(
        "button", name="Cancelar", exact=True
    ).click()
    page.wait_for_timeout(600)
    if handles.count() > 0:
        failures.append(
            "the Sector still has draggable vertices after «Cancelar» (#195)"
        )
        dismiss(page)
        return

    edit(page)
    save(page, failures, "the Sector after a cancelled drag")
    after = (registry_feature(page, name) or {}).get("geometry")
    if after != before:
        failures.append(
            "«Guardar» after «Cancelar» saved the cancelled vertex drag (#195)"
        )

    dismiss(page)


def a_read_only_sector_has_no_vertex_handles(page, failures):
    """#195: a Sector shown in the read-only card cannot be reshaped; after «Editar» it can.

    Opened by its row alone, because open_row() presses «Editar», which is
    the second half. That half catches a map that never redraws when the record
    becomes editable.
    """
    name = f"Sector Navegador {RUN}"
    if not bring_into_the_list(page, name):
        failures.append(f"{name!r} is not in the list to open (#195)")
        return

    rows_holding(page, name).first.click()
    page.wait_for_timeout(1200)
    handles = page.locator(VERTEX_HANDLES)
    if handles.count() > 0:
        failures.append(
            "a Sector shown in the read-only card has draggable vertices (#195)"
        )
        dismiss(page)
        return

    edit(page)
    if not settles(page, lambda: handles.count() > 0, timeout=5_000):
        failures.append("«Editar» did not make the Sector's vertices draggable (#195)")

    dismiss(page)


# The neutral a Sector with no colour of its own is washed in, and the grey the
# Unidad Vecinal hairline is drawn in. Read from src/ rather than copied, for
# the reason the Category colours are read from the taxonomy the app serves
# (#42): a copy here would agree with itself while the app disagreed with both.
def _frontend_colour(name):
    source = (Path(__file__).resolve().parent.parent / "src" / "taxonomy.js").read_text(
        "utf-8"
    )
    match = re.search(name + r"\s*=\s*'(#[0-9a-fA-F]{6})'", source)

    return match.group(1).lower() if match else None


def _only_shape(page, name):
    """Hand back one record's path on the map, by the name it is announced by.

    Every shape carries its record's name as its accessible name (makeOperable,
    #25), which is what makes "the path" a thing this check can point at without
    guessing which of a comuna's polygons it has.
    """
    shape = page.locator(f'.leaflet-overlay-pane path[aria-label="{name}"]')
    settles(page, lambda: shape.count() > 0, timeout=3_000)
    return shape


def a_division_renders_as_a_division(page, failures):
    """#21, #24 and #29 together: figure, ground, and the affordances that follow.

    One function because they are one rule. A Unidad Vecinal is read from the
    national cadastre and never drawn by the clinic (CONTEXT.md) — enormous
    operational weight and, until this slice, zero visual weight: both divisions
    were drawn with the same fill, the same outline and the same hover tooltip,
    differing only in hue. Measured, that hue carried nothing: composited over
    OSM land at the shipped `fillOpacity: 0.15` all 55 Category pairs collapse
    (docs/design/map-legibility.md § 2).

    Asserted on COMPUTED STYLE and never on a screenshot, per § 6: remote OSM
    tiles under every picture would flake this into being ignored.

    The Unidad Vecinal is imported through occ, because there is no other way to
    make one — the sidebar files a drawn polygon as a Sector, and the
    Subcategoría picker is hidden for a division precisely so nothing is
    reclassified into the cadastre by hand. It is sited away from this
    instance's data and retired on the way out: a live Unidad Vecinal claims
    every Place it covers (ADR-0008) AND, as a live record, stretches the view
    the map opens on.
    """
    uv = f"UV Navegador {RUN}"
    sector = f"Sector Catastro {RUN}"
    neutral = _frontend_colour("DEFAULT_SECTOR_COLOUR")
    south, west, north, east = -33.73, -70.44, -33.72, -70.43
    geojson = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {
                        "id": f"uv-{RUN}",
                        "name": uv,
                        "category": "division_territorial",
                        "subcategory": "unidad_vecinal",
                    },
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [west, south],
                                [east, south],
                                [east, north],
                                [west, north],
                                [west, south],
                            ]
                        ],
                    },
                }
            ],
        }
    )

    if not import_dataset(geojson, f"uv-{RUN}", boundary=False):
        skip(
            "could not import a Unidad Vecinal through occ; figure and ground is unchecked (#21)"
        )
        return

    _reload_map(page)
    page.wait_for_timeout(1500)

    # The Registry first: a shape drawn correctly for a record that is not there
    # proves nothing, which is the whole reason this file reads the change feed.
    if registry_feature(page, uv) is None:
        failures.append(
            f"{uv!r} did not reach the Registry, so nothing was drawn to check (#21)"
        )
        return

    # Not an assertion — the computed-style checks below are. «A Unidad Vecinal
    # recedes and a Sector reads as figure» is the one criterion in #21 that is a
    # judgement rather than a number, and § 6 forbids asserting it on a picture
    # because remote OSM tiles sit under every one. So the run leaves a picture
    # for a person (or the agent landing it) to look at and say what they saw,
    # in both themes. Taken here, before anything filters or zooms: the reload
    # above put the Unidad Vecinal toggle on screen for the first time — main()
    # could not have turned it off, there being no such toggle until this import
    # made one — so the cadastre is drawn and nothing is filtered.
    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        page.wait_for_timeout(1200)
        page.screenshot(
            path=str(SHOTS / f"figure-and-ground-{scheme}.png"), full_page=False
        )
    page.emulate_media(color_scheme="no-override")
    page.wait_for_timeout(400)

    _ground_is_drawn_as_ground(page, uv, failures)
    _the_ground_label_waits_for_its_zoom(page, uv, failures)
    _figure_is_drawn_as_figure(page, sector, neutral, failures)
    _the_list_draws_a_ring_and_the_form_offers_a_colour(page, uv, sector, failures)
    _ground_stays_ground_while_it_is_open(page, uv, failures)
    _the_chart_excludes_territorial_divisions(page, failures)
    _a_unidad_vecinal_card_offers_no_edits(page, uv, failures)

    retire_the_runs_record(page, uv)

    # Reload rather than click back out. The label check above zooms the map
    # several levels in to cross the threshold, and every later check that
    # clicks the canvas is written against the view the app opens on — which is
    # measured from the live records, one of which just went away.
    _reload_map(page)
    page.wait_for_timeout(1200)


def _ground_is_drawn_as_ground(page, uv, failures):
    """A Unidad Vecinal: no fill, a dashed hairline, and its name above a zoom."""
    shapes = _only_shape(page, uv)
    if shapes.count() == 0:
        failures.append(f"{uv!r} is in the Registry but drew no shape on the map (#21)")
        return

    drawn = shapes.first.evaluate(
        """(path) => {
            const style = getComputedStyle(path)
            return {
                fill: style.fill,
                dashes: style.strokeDasharray,
                weight: style.strokeWidth,
                opacity: style.strokeOpacity,
            }
        }""",
    )

    if drawn["fill"] != "none":
        failures.append(
            f"a Unidad Vecinal is filled {drawn['fill']!r}, not 'none' — it is read from the "
            f"cadastre and never drawn by the clinic, so it is ground (#21)",
        )
    # '2px, 3px' in Chromium, '2, 3' elsewhere: the numbers are the assertion.
    if re.findall(r"\d+", drawn["dashes"] or "")[:2] != ["2", "3"]:
        failures.append(
            f"a Unidad Vecinal's outline is {drawn['dashes']!r}, not the '2 3' dashed "
            f"hairline map-legibility § 2 specifies (#21)",
        )
    if float(re.findall(r"[\d.]+", drawn["weight"])[0]) > 1:
        failures.append(
            f"a Unidad Vecinal's outline is {drawn['weight']} wide, not a hairline (#21)"
        )


def _the_ground_label_waits_for_its_zoom(page, uv, failures):
    """Fifty Unidad Vecinal labels at comuna zoom are a sheet of text, not a map."""
    label = page.locator(".leaflet-tooltip.territorio-label--ground")
    if label.count() == 0:
        failures.append(f"{uv!r} carries no permanent label at all, at any zoom (#21)")
        return

    out, into = (
        page.locator(".leaflet-control-zoom-out"),
        page.locator(".leaflet-control-zoom-in"),
    )
    # Forced: the live records' bounds can open the map at its minimum zoom, where
    # Leaflet disables «Alejar» and ignores the click.
    for _ in range(4):
        out.click(force=True)
        page.wait_for_timeout(250)

    if label.first.is_visible():
        failures.append(
            "a Unidad Vecinal is labelled at a zoom where the whole comuna is on screen — "
            "the threshold is what stands in for a collision library (#21)",
        )

    # Up to the threshold and no further than it takes to cross it.
    crossed = False
    for _ in range(12):
        into.click()
        page.wait_for_timeout(250)
        if label.first.is_visible():
            crossed = True
            break

    if not crossed:
        failures.append(
            "a Unidad Vecinal never shows its label, however far in the map is zoomed — "
            "the threshold hides it rather than delaying it (#21)",
        )
    elif label.first.inner_text().strip() != uv:
        failures.append(
            f"the ground label reads {label.first.inner_text().strip()!r} rather than {uv!r}",
        )
    else:
        # Here and not beside the Sector's: this is the only moment in the run
        # when a ground label is on screen, the zoom loop above having just put
        # it there.
        _label_colour_follows_the_tile(
            page, label.first, "a Unidad Vecinal's label", failures
        )


def _label_colour_follows_the_tile(page, label, what, failures):
    """A map label's colour is the tile's, never a Nextcloud variable (#21).

    The basemap is raster OpenStreetMap under BOTH themes, so a label that
    follows the theme is illegible in one of them: a dark-theme #ebebeb over OSM
    land #f2efe9 renders at 1.04:1. Measured rather than read off the
    stylesheet, because swapping the ink for `var(--color-main-text)` is a one-
    character edit that no unit test in this repo can see.

    Both labels go through it. They are two CSS blocks with two inks of TILE_INKS —
    `.territorio-label` sits on a white plate and `--ground` sits directly on
    the tile with nothing behind it, which makes the ground label the one with
    more to lose — so checking the Sector's alone would leave the other free to
    drift to a variable and still pass.
    """
    painted = {}
    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        page.wait_for_timeout(300)
        painted[scheme] = label.evaluate("(node) => getComputedStyle(node).color")
    page.emulate_media(color_scheme="no-override")
    page.wait_for_timeout(200)

    if painted["light"] != painted["dark"]:
        failures.append(
            f"{what} is drawn {painted['light']} on light and {painted['dark']} on dark — "
            f"it sits on a raster OSM tile in both, so its colour follows the TILE (#21)",
        )


def _figure_is_drawn_as_figure(page, sector, neutral, failures):
    """A Sector: a subordinate wash, and a permanent label that is its identity."""
    shapes = _only_shape(page, sector)
    if shapes.count() == 0:
        skip(f"{sector!r} is not on the map, so the Sector half of #21 is unchecked")
        return

    drawn = shapes.first.evaluate(
        """(path) => {
            const style = getComputedStyle(path)
            return { fill: style.fill, alpha: style.fillOpacity }
        }""",
    )

    if _hex_of(drawn["fill"]) != neutral:
        failures.append(
            f"a Sector nobody tinted is washed {drawn['fill']!r}, not the neutral {neutral} — "
            f"CONTEXT.md says a clinic names its sectores words, numbers OR colours, so an "
            f"unset colour has to be neutral rather than a Category's (#21, #29)",
        )
    if abs(float(drawn["alpha"]) - 0.10) > 0.001:
        failures.append(
            f"a Sector's wash is at alpha {drawn['alpha']}, not 0.10 — at 0.15 the worst "
            f"dot-on-tint pair measures 2.90:1, under WCAG 1.4.11's 3:1 (#21)",
        )

    label = (
        page.locator(".leaflet-tooltip.territorio-label").filter(has_text=sector).first
    )
    if label.count() == 0 or not label.is_visible():
        failures.append(
            f"{sector!r} carries no permanent label — the label is what identifies a Sector "
            f"now that its colour is only a wash (#21)",
        )
        return

    if label.inner_text().strip() != sector:
        failures.append(
            f"the Sector label reads {label.inner_text().strip()!r}, not {sector!r}"
        )

    # `direction: center` is what makes Leaflet 1.9 fall through to
    # PolyUtil.polygonCenter, a true area-weighted centroid — no plugin.
    classes = label.get_attribute("class") or ""
    if "leaflet-tooltip-center" not in classes:
        failures.append(
            f"the Sector label is placed {classes!r} rather than at the centroid (#21)",
        )

    _label_colour_follows_the_tile(page, label, "a Sector's label", failures)


def _the_list_draws_a_ring_and_the_form_offers_a_colour(page, uv, sector, failures):
    """#29 in the Datos list, and #24 in the sidebar, for both divisions."""
    contrast = _ramp_check().contrast

    for name, expected, wants_colour in (
        (uv, "dashed", False),
        (sector, "solid", True),
    ):
        if not bring_into_the_list(page, name):
            failures.append(
                f"{name!r} is not in the list, so its swatch was not checked (#29)"
            )
            continue

        swatch = rows_holding(page, name).locator(".territorio-list__swatch").first
        for scheme in ("light", "dark"):
            page.emulate_media(color_scheme=scheme)
            page.wait_for_timeout(300)
            mark = swatch.evaluate(
                """(node) => {
                    const style = getComputedStyle(node)
                    return {
                        style: style.borderTopStyle,
                        border: style.borderTopColor,
                        fill: style.backgroundColor,
                        // Territorio keeps its own light palette when the host theme changes.
                        page: style.getPropertyValue('--color-main-background').trim(),
                    }
                }""",
            )

            if mark["style"] != expected:
                failures.append(
                    f"the list draws {name!r} with a {mark['style']!r} border, not a "
                    f"{expected!r} ring echoing the map ({scheme} theme, #29)",
                )
            if _opaque(mark["fill"]):
                failures.append(
                    f"the list still fills {name!r} with {mark['fill']!r} — a division is a "
                    f"ring, not a dot, and its `#334155` renders nowhere (#29)",
                )

            ring, behind = (
                _hex_of(mark["border"]),
                _hex_of(mark["page"]) or mark["page"],
            )
            if ring is None or not re.fullmatch(r"#[0-9a-fA-F]{6}", behind or ""):
                skip(f"could not measure {name!r}'s ring against the {scheme} page")
            elif contrast(ring, behind) < 3.0:
                failures.append(
                    f"{name!r}'s ring is {contrast(ring, behind):.2f}:1 against the {scheme} "
                    f"page — WCAG 1.4.11 asks 3:1 of non-text UI, which is the bar the "
                    f"`#334155` dot failed at 1.73:1 (#29)",
                )
        page.emulate_media(color_scheme="no-override")

        open_row(page, name)
        page.wait_for_timeout(1200)
        offered = page.locator('input[type="color"]').count() > 0
        if offered and not wants_colour:
            failures.append(
                f"{name!r} is offered a colour. A Unidad Vecinal is read from the cadastre and "
                f"never drawn by the clinic, and one edit puts a cadastre boundary back into "
                f"the figure — `colourOf` honours a Feature's own colour (#24)",
            )
        if wants_colour and not offered:
            failures.append(
                f"{name!r} is offered no colour, and a Sector still carries one (#24)"
            )
        dismiss(page)
        page.wait_for_timeout(400)


def _ground_stays_ground_while_it_is_open(page, uv, failures):
    """The same Unidad Vecinal, measured AFTER its row is opened.

    A different code path entirely, and the reason this function exists rather
    than one more assertion above. Opening any shape record copies its geometry
    onto the draft (`draftFrom`, App.vue), so `drawShapes` stops drawing the
    Unidad Vecinal and the draft layer starts — and the draft layer used to
    style everything on it as figure, reasoning that a draft is something the
    clinic is drawing right now. True of a new polygon; false of a cadastre
    boundary somebody merely clicked. The checks above measure the path before
    any row is clicked, so they cannot see this.

    The LABEL is re-measured with the fill and the dashes, and for the same
    reason: `drawShapes` binds it and the draft layer has to reproduce
    everything `drawShapes` would have drawn. The style was carried across when
    this was first fixed and the label was not, so an open division was the one
    division on the map with no name on it — «a Sector carries a permanent label
    at its centroid» (#21) being false for precisely the record being worked on.
    """
    shapes = _only_shape(page, uv)
    if shapes.count() == 0:
        failures.append(f"{uv!r} drew no shape to open (#21)")
        return

    open_row(page, uv)
    page.wait_for_timeout(1200)

    # The draft layer joins the map after every other shape, so it is the last path.
    reopened = page.locator(".leaflet-overlay-pane path").last
    if reopened.count() == 0:
        failures.append(f"opening {uv!r} left nothing drawn on the map at all (#21)")
    else:
        drawn = reopened.evaluate(
            """(path) => {
                const style = getComputedStyle(path)
                return { fill: style.fill, dashes: style.strokeDasharray }
            }""",
        )
        if drawn["fill"] != "none":
            failures.append(
                f"an OPEN Unidad Vecinal is filled {drawn['fill']!r} — it is read from the "
                f"cadastre and never drawn by the clinic, and being looked at does not turn "
                f"ground into figure (#21)",
            )
        if re.findall(r"\d+", drawn["dashes"] or "")[:2] != ["2", "3"]:
            failures.append(
                f"an OPEN Unidad Vecinal's outline is {drawn['dashes']!r}, not the '2 3' "
                f"dashed hairline it is drawn with when nothing is open (#21)",
            )

        # The zoom loop in _the_ground_label_waits_for_its_zoom left the map past
        # the threshold, so a ground label is due here — which is what makes its
        # absence an assertion rather than a coin toss.
        labels = page.locator(".leaflet-tooltip.territorio-label").filter(has_text=uv)
        if labels.count() == 0 or not labels.first.is_visible():
            failures.append(
                f"opening {uv!r} took its permanent label off the map — the draft layer draws "
                f"the record in place of drawShapes and has to say the same things about it, "
                f"the name included (#21)",
            )
        elif labels.first.inner_text().strip() != uv:
            failures.append(
                f"an OPEN Unidad Vecinal is labelled {labels.first.inner_text().strip()!r} "
                f"rather than {uv!r} (#21)",
            )
        elif "territorio-label--ground" not in (
            labels.first.get_attribute("class") or ""
        ):
            failures.append(
                "an OPEN Unidad Vecinal's label is drawn as a Sector's — being looked at "
                "does not turn ground into figure, for the label any more than for the "
                "fill (#21)",
            )

    dismiss(page)
    page.wait_for_timeout(400)


def _the_chart_excludes_territorial_divisions(page, failures):
    """Territorial boundaries describe geography, not community asset counts."""
    _pane(page, "Análisis")
    bars = page.locator(BARS)
    if not settles(page, lambda: bars.count() > 0, timeout=5_000):
        failures.append(f"Análisis draws no {BARS}, so no Category was checked")
    if bars.filter(has_text="División territorial").count():
        failures.append("Análisis counted territorial divisions as community assets")
    _pane(page, "Mapa")
    page.wait_for_timeout(400)


def _ramp_check():
    """tools/ramp-check.py as a module, for its arithmetic.

    Imported rather than re-implemented. The hyphen in the filename keeps it off
    the normal import path, and a second copy of the contrast formula here is
    exactly the drift this whole check exists to catch.

    What a Category IS coloured is never read from here: that comes from what the
    app serves (#42). What the seed reader still answers is the two things no
    surface serves at all — the spare list a new Category draws from and the
    neutral it falls back to (#45) — so `seeded_spares()` is called again, while
    the TAKEN set beside it is still the served one.
    """
    import importlib.util

    path = Path(__file__).resolve().parent / "ramp-check.py"
    spec = importlib.util.spec_from_file_location("ramp_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module


# The Category holding the territorial divisions, as src/taxonomy.js names it.
# Copied rather than read out of src/ the way _frontend_colour() reads a colour,
# because a divergence here cannot pass quietly: rename the slug in the app and
# its inert #334155 stays in the expected set while nothing paints it, so the
# "served but never painted" half goes red naming the colour.
DIVISIONS_SLUG = "division_territorial"


def _served_categories(page):
    """slug -> hex for the Categories the app is serving this browser.

    Read out of the initial state the page was rendered with — the element
    `@nextcloud/initial-state` reads, base64 JSON — because that IS the taxonomy
    Vue received. `PageController` provides it and nothing serves it over HTTP,
    and a route invented for a check would be a path the app never takes.

    Not out of the seed any more (#42). The seed was the right source only while
    the seed was the only source of Categories: a clinic may already recolour one
    (tests/integration/RampRepaintTest.php is the guard that a repaint stops at a
    colour it chose) and will soon be able to add one, and either turns every
    check below permanently red on a fact that has stopped being true. What the
    SEEDED ramp is worth — contrast against white and the dark theme, separation
    from its neighbours — is measured by tools/ramp-check.py, which is the only
    thing here that can and which this does not touch.

    The territorial divisions Category is dropped. Its `#334155` is inert (#29):
    a division draws a boundary on the map and a ring in the list, never a filled
    swatch, so its colour reaches no surface and would be reported missing on
    every run. `treeOf()` in src/taxonomy.js leaves it out of the tree for the
    same reason.

    Lower-cased once, here, because `getComputedStyle` always answers in lower
    case and a clinic typing `#B3261E` into the colour input is the same colour.
    """
    return {
        category["slug"]: category["color"].lower()
        for category in _served_taxonomy(page)
        if category["slug"] != DIVISIONS_SLUG
    }


def _served_taxonomy(page):
    """The taxonomy the page was rendered with, or [] (see `_served_categories`)."""
    return (
        page.evaluate(
            """() => {
            const element = document.getElementById('initial-state-territorio-taxonomy')
            return element === null ? null : JSON.parse(atob(element.value))
        }""",
        )
        or []
    )


def _hex_of(painted):
    """`rgb(148, 148, 148)` as `#949494`. Returns None for `none` and for blanks."""
    numbers = re.findall(r"\d+", painted or "")
    if len(numbers) < 3:
        return None

    return "#" + "".join(f"{int(n):02x}" for n in numbers[:3])


def _opaque(painted):
    """Whether a computed colour paints anything at all.

    `rgba(0, 0, 0, 0)` is what an unset background computes to, and reading only
    its first three numbers would report a transparent element as filled black —
    which is the exact assertion #29 turns on.
    """
    parts = re.findall(r"[\d.]+", painted or "")

    return len(parts) >= 3 and (len(parts) < 4 or float(parts[3]) > 0)


def _as_hex(painted):
    """A colour as #rrggbb, whatever notation it was read in.

    Both notations turn up: `getComputedStyle().backgroundColor` is always
    `rgb()`, while a CSS variable read with `getPropertyValue` comes back exactly
    as the theme wrote it, which for Nextcloud is a hex. A hex is returned as it
    stands rather than run through the digit regex — `#0b6bcb` holds three
    "numbers" that have nothing to do with its channels.
    """
    value = (painted or "").strip().lower()
    if value.startswith("#"):
        return value if len(value) != 4 else "#" + "".join(c * 2 for c in value[1:])

    numbers = re.findall(r"[\d.]+", value)
    if len(numbers) < 3:
        return value

    return "#" + "".join(f"{int(float(n)):02x}" for n in numbers[:3])


def every_category_reaches_the_browser_with_its_colour(page, failures):
    """The colours the app serves are the colours on the screen.

    Compares against the served values, not against an invariant. The first
    version of this check asserted only "non-blank and all different", and a
    review pointed out that the old palette satisfies both — eleven distinct,
    non-blank colours — so the check could not fail for the exact reason its own
    docstring gave for existing. It was theatre.

    The failure it catches: a Category the app serves that never becomes a
    swatch, or becomes one in somebody else's colour. Both halves are asserted —
    a served colour nobody painted, and a painted colour nobody serves — because
    a Category silently dropped on the way into Vue and a swatch drawing the
    wrong row are the same defect seen from either end, and only one of the two
    comparisons sees each.

    It no longer compares against the seed (#42). It could, while the seed was
    the only source of Categories; a clinic that recolours one — or adds one —
    is not drift, so a check reading the seed would go red on a correct install
    and stay red. What the seeded ramp is worth is measured by
    tools/ramp-check.py, and that a seed change reaches an existing install is
    proved by tests/integration/RampRepaintTest.php. Neither is this check's job
    any more, and saying so is the point of the slice.

    Asserts on what the Registry served: these colours come out
    of the database, through initial state, into Vue. Nothing else here reads
    that path end to end.
    """
    served = _served_categories(page)

    # Named separately from "no swatches", rather than left to the comparison
    # below, because the comparison would blame the wrong half: eleven correct
    # swatches against an empty expected set reads as "the browser painted
    # eleven colours nobody serves". `loadState` leaves the element in the DOM
    # in the version this app ships — checked, not assumed — and this is what
    # says so out loud on the day a version stops doing that.
    if not served:
        failures.append(
            "the page carries no served taxonomy at #initial-state-territorio-taxonomy, so "
            "nothing could be compared with what the Capas panel painted",
        )
        return

    swatches = page.locator(".territorio-capas__swatch")
    count = swatches.count()
    if count == 0:
        failures.append("the Capas panel drew no Category swatches at all")
        return

    painted = {
        _as_hex(swatches.nth(i).evaluate("e => getComputedStyle(e).backgroundColor"))
        for i in range(count)
    }
    expected = set(served.values())

    stale = expected - painted
    if stale:
        failures.append(
            f"the app serves {sorted(stale)} but the browser never painted them — a Category in "
            f"the taxonomy the Registry served reached no swatch",
        )

    unexpected = painted - expected
    if unexpected:
        failures.append(
            f"the browser painted {sorted(unexpected)}, which no Category the app serves carries",
        )

    # Whether the Sector default is far enough from a Category is NOT checked
    # here. It is a question about perceptual distance — the first attempt at
    # that fix shipped a grey sitting dE 0.026 from `sin_clasificar`, which no
    # equality test can see — and `tools/ramp-check.py` owns it, because it is
    # the only thing here that can measure OKLab. This gate proves the round
    # trip; that check proves the colour.


def _swatch_glyphs(page, selector, swatch_px, glyph_px, where, failures):
    """One swatch surface: the glyph is white, and it is still the smaller size.

    White is asserted on the `<path>`'s computed fill rather than on any rule,
    because the defect #37 found is invisible in the source: `NcIconSvgWrapper`
    ships `.icon-vue[data-v-…] svg { fill: currentColor }` at specificity
    (0,2,1), a scoped `:deep(svg) { fill: #fff }` compiles to (0,2,1) as well,
    and the tie went to whichever stylesheet loaded last. Both files carried a
    comment saying these glyphs were white while they rendered in the theme's
    dark text colour. Only the browser can tell those two apart.

    The size is asserted with it for the opposite reason: #37 raised the pin
    alone, on purpose, and "make them match" is the tidy-looking change that
    would undo it.
    """
    swatches = page.locator(selector)
    if swatches.count() == 0:
        failures.append(f"{where}: no swatches are on screen, so nothing was checked")
        return

    measured = swatches.first.evaluate(
        """(swatch) => {
            const svg = swatch.querySelector('svg')
            const path = swatch.querySelector('svg path')
            const box = swatch.getBoundingClientRect()
            const glyphBox = svg ? svg.getBoundingClientRect() : null
            return {
                glyphFill: path ? getComputedStyle(path).fill : null,
                swatch: [Math.round(box.width), Math.round(box.height)],
                mark: glyphBox ? [Math.round(glyphBox.width), Math.round(glyphBox.height)] : null,
            }
        }""",
    )

    if measured["mark"] is None:
        failures.append(f"{where}: a swatch holds no glyph at all")
        return

    if measured["glyphFill"] != "rgb(255, 255, 255)":
        failures.append(
            f"{where}: the glyph is drawn {measured['glyphFill']}, not white — it is sitting on a "
            f"data colour that does not follow the theme, and the ramp clears 3:1 against white "
            f"and against nothing else",
        )
    if measured["swatch"] != [swatch_px, swatch_px]:
        failures.append(
            f"{where}: the swatch draws {measured['swatch']}px, not {swatch_px}px — #37 raised "
            f"the map pin alone, because only the pin has no label beside it",
        )
    if measured["mark"] != [glyph_px, glyph_px]:
        failures.append(
            f"{where}: the glyph draws {measured['mark']}px, not {glyph_px}px",
        )


def the_glyphs_beside_a_label_are_white_too(page, failures):
    """#37: the Datos list and the Capas legend, which rendered dark for months.

    `--dot`, not any swatch. Since #29 a territorial division draws a RING with
    no pictogram inside it — a division has no glyph of its own and would fall
    back to `circle-stroked`, an outlined circle inside an outlined ring. So
    "the first swatch on screen" is only sometimes a thing with a glyph in it,
    and this check measured [0, 0]px the first time a Sector sorted to the top.
    Narrowing it keeps #37's assertion exactly as strong — the class is emitted
    by `markFor`, so a swatch with no dots on screen still fails as "nothing was
    checked" rather than passing quietly.
    """
    _swatch_glyphs(
        page,
        ".territorio-list__swatch--dot",
        LIST_SWATCH,
        LIST_GLYPH,
        "the Datos list",
        failures,
    )
    _swatch_glyphs(
        page,
        ".territorio-capas__swatch",
        CAPAS_SWATCH,
        CAPAS_GLYPH,
        "the Capas legend",
        failures,
    )


# The one file the header, the app menu and the favicon all draw (#26). Named
# here so a fallback to core's generic icon, or a slip to the dark variant, is a
# failure with a name rather than a picture nobody looks at. Matched as a suffix:
# the served path starts with `/custom_apps/` on this instance and `/apps/` on one
# where the app was installed from the store, and neither is the point.
APP_ICON = "/territorio/img/app.svg"


def _the_icon_paints_the_right_colour(page, selector, contrast_var, where, failures):
    """One icon surface: the right file, the white bytes, the right painted colour.

    The painted colour is derived rather than sampled. Core draws the app icon
    through `filter: var(--primary-invert-if-bright)` (AppItem) or
    `var(--background-image-invert-if-bright)` (AppMenu), and both resolve to
    `invert(100%)` exactly when the theme's own text colour for that surface is
    black — `Util::getTextColor()` and `Util::invertTextColor()` are the same
    predicate. So: the source glyph is white, the computed filter says whether it
    is flipped, and the result has to equal the colour the theme says foreground
    is on that surface. A sampled pixel would say the same thing less reliably,
    through a mask that fades the glyph's alpha to 45%.
    """
    icon = page.locator(selector).first
    if icon.count() == 0:
        failures.append(f"{where}: no app icon is rendered at all ({selector})")
        return

    source = icon.get_attribute("src") or ""
    if APP_ICON not in source:
        failures.append(
            f"{where}: the icon served is {source!r}, not {APP_ICON} — either the app ships no "
            f"icon and core substituted its own, or the dark variant reached a surface that "
            f"asks for the light one",
        )
        return

    served = page.evaluate("async url => (await fetch(url)).text()", source)
    if 'fill="#fff"' not in served:
        failures.append(
            f"{where}: the server served {source} without a white fill, so the glyph is black "
            f"on a coloured surface. The file in img/ is not what the app is serving.",
        )

    painted, expected = icon.evaluate(
        """(element, variable) => {
            const style = getComputedStyle(element)
            const inverted = style.filter.includes('invert')
            return [inverted ? '#000000' : '#ffffff',
                    style.getPropertyValue(variable).trim().toLowerCase()]
        }""",
        contrast_var,
    )

    if expected not in ("#ffffff", "#000000"):
        failures.append(
            f"{where}: {contrast_var} is {expected!r}, which is neither black nor white"
        )
    elif painted != expected:
        failures.append(
            f"{where}: the glyph paints {painted} while the theme puts {expected} text on that "
            f"surface — the icon is the colour of its own background",
        )


def the_app_icon_is_legible_in_both_themes(page, failures):
    """#26: the app's own icon, on the two surfaces that draw it, in both themes.

    Both files existed and were byte-identical, which meant one of them was
    always wrong and nothing said which. `img/app.svg` is the white one — the
    header's current-app button and the waffle grid both ask
    `AppManager::getAppIcon()` without `$dark` — and this is the half no unit
    test can reach: that those bytes are what the running server serves and what
    core actually paints.

    The theme is flipped with `prefers-color-scheme` rather than with
    `occ user:setting … enabled-themes`, because the default theme ships its dark
    half under exactly that media query (`DarkTheme::getMediaQuery()`) and the
    emulation leaves no state behind on the instance to restore.
    """
    backgrounds = {}

    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        page.wait_for_timeout(300)
        backgrounds[scheme] = page.evaluate(
            "() => getComputedStyle(document.body).getPropertyValue('--color-main-background')",
        )

        _the_icon_paints_the_right_colour(
            page,
            ".app-menu__current-app-icon",
            "--color-background-plain-text",
            f"the header's current-app button ({scheme} theme)",
            failures,
        )

        page.locator(".app-menu__waffle").click()
        page.wait_for_selector(".app-menu__popover", timeout=10_000)
        _the_icon_paints_the_right_colour(
            page,
            '.app-item[href*="/apps/territorio"] .app-item__icon',
            "--color-primary-element-text",
            f"the app menu's Territorio tile ({scheme} theme)",
            failures,
        )
        page.screenshot(path=str(SHOTS / f"app-icon-{scheme}.png"), full_page=False)
        dismiss(page)
        page.wait_for_timeout(300)

    page.emulate_media(color_scheme="no-override")

    # A silent half-run is the failure this project keeps meeting: if the admin
    # has pinned a theme, the dark CSS is served unconditionally and emulating
    # the media query changes nothing, so the loop above checked one theme twice.
    if backgrounds["light"] == backgrounds["dark"]:
        skip(
            "the app icon was only checked in one theme: this instance pins a theme, so "
            "prefers-color-scheme does not switch it"
        )


def _a_boundary_box(south, west, side=0.01):
    """A small square, `side` degrees on a side, sited where nothing is.

    An imported division claims every Place it covers (ADR-0008), so a check
    that needs one has to put it somewhere it can claim nothing.
    """
    north, east = south + side, west + side
    return {
        "type": "Polygon",
        "coordinates": [
            [[west, south], [east, south], [east, north], [west, north], [west, south]]
        ],
    }


def _imported(name, category, subcategory, geometry):
    """One record under a given Subcategory, through the import occ already offers.

    Through an import rather than a POST because `ImportService::classify()`
    files a row under any Subcategory by name, so this needs no id out of the
    taxonomy and no second way of writing a Feature. A Route and a Unidad
    Vecinal are two of the four shapes the sidebar has to handle and neither
    exists on this instance for a check to open.
    """
    return import_dataset(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {
                            "id": f"{subcategory}-{RUN}",
                            "name": name,
                            "category": category,
                            "subcategory": subcategory,
                        },
                        "geometry": geometry,
                    }
                ],
            }
        ),
        f"{subcategory}-{RUN}",
        boundary=False,
    )


def _extent(polygon):
    """A Polygon's bounding box, keyed the way VIEW_RECORDER keys a view."""
    lons, lats = zip(*polygon["coordinates"][0])
    return {
        "south": min(lats),
        "west": min(lons),
        "north": max(lats),
        "east": max(lons),
    }


def _overlaps(view, box):
    """Whether any of a box (a point is a box with no area) is inside a view."""
    return (
        view["south"] <= box["north"]
        and box["south"] <= view["north"]
        and view["west"] <= box["east"]
        and box["west"] <= view["east"]
    )


def _contains(view, box):
    """Whether the whole of a box is inside a view."""
    return (
        view["south"] <= box["south"]
        and box["north"] <= view["north"]
        and view["west"] <= box["west"]
        and box["east"] <= view["east"]
    )


def opening_a_record_brings_it_into_view(page, failures):
    """#199, #470: the map moves to a record opened from the list, and again to the same
    record opened from the search box, which is why its card needs no button for it.

    Each record is opened from its row in the list, the map is dragged until the record
    is out of view, and picking it in the search box must bring it back: a Zone's whole
    box in the view, a Place at the view's centre at zoom 17. Where the map went is read
    off Leaflet (VIEW_RECORDER).

    Seeded through occ at a spot no other check in this file uses, and the two
    divisions are retired on the way out: a live Unidad Vecinal widens the
    extent the map opens on (ADR-0021), and a division claims every Place it
    covers (ADR-0008).
    """
    sector, unidad, place = (
        f"Sector a la vista {RUN}",
        f"UV a la vista {RUN}",
        f"Cesfam a la vista {RUN}",
    )
    sector_box, unidad_box = (
        _a_boundary_box(-33.84, -70.92),
        _a_boundary_box(-33.86, -70.92),
    )
    point = (-33.875, -70.915)  # latitude, longitude: outside both boxes
    seeded = import_dataset(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {
                            "id": f"vista-{subcategory}-{RUN}",
                            "name": name,
                            "category": category,
                            "subcategory": subcategory,
                        },
                        "geometry": geometry,
                    }
                    for name, category, subcategory, geometry in (
                        (sector, "division_territorial", "sector", sector_box),
                        (unidad, "division_territorial", "unidad_vecinal", unidad_box),
                        (
                            place,
                            "salud",
                            "cesfam",
                            {"type": "Point", "coordinates": [point[1], point[0]]},
                        ),
                    )
                ],
            }
        ),
        f"vista-{RUN}",
        boundary=False,
    )
    if not seeded:
        failures.append(
            "could not import the Sector, Unidad Vecinal and Place to open (#199)"
        )
        return

    def views():
        return _views(page)

    def last_view():
        return (views() or [None])[-1]

    def on_the_point(view):
        lat, lon = (
            (view["south"] + view["north"]) / 2,
            (view["west"] + view["east"]) / 2,
        )
        return (
            abs(lat - point[0]) <= 1e-4
            and abs(lon - point[1]) <= 1e-4
            and view["zoom"] >= 17
        )

    sector_extent, unidad_extent = _extent(sector_box), _extent(unidad_box)
    records = (
        (sector, sector_extent, lambda view: _contains(view, sector_extent)),
        (unidad, unidad_extent, lambda view: _contains(view, unidad_extent)),
        (
            place,
            {"south": point[0], "west": point[1], "north": point[0], "east": point[1]},
            on_the_point,
        ),
    )

    try:
        _reload_map(page)
        if not page.evaluate(VIEW_RECORDER):
            failures.append(
                "the page has no window.L, so nothing could read where the map went"
            )
            return
        show_divisions(page, ["Sector", "Unidad Vecinal"])

        for name, box, landed in records:
            to_list(page)
            rows = rows_holding(page, name)
            if not zoom_out_until(
                page,
                lambda rows=rows, name=name: (
                    rows.count() > 0 and name in rows.first.inner_text()
                ),
            ):
                failures.append(
                    f"{name}: not in the list, so opening it was not checked"
                )
                continue

            rows.first.click()
            if not settles(page, lambda name=name: card_names(page, name), 5_000):
                failures.append(f"{name}: its row opened no card")
                continue
            # Let the map land: a drag cuts the flight short, and its moveend never comes.
            if not settles(
                page, lambda landed=landed: landed(last_view()), timeout=5_000
            ):
                failures.append(
                    f"{name}: its row left the map on {last_view()}, the record is at {box} (#199)"
                )
            # The sidebar slides in, narrowing the map as it goes: measured once in place.
            settles(
                page,
                lambda: (
                    page.locator(f"{SIDEBAR}.slide-right-enter-active").count() == 0
                ),
                timeout=2_000,
            )

            # Pressed right of the record, which opens centred, and of the
            # navigation's toggle, which is on the left; dragged left, so the record leaves west.
            canvas = page.locator('[data-testid="map-canvas"]').bounding_box()
            x, y = (
                canvas["x"] + canvas["width"] - 150,
                canvas["y"] + canvas["height"] / 2,
            )
            for _ in range(6):
                count = len(views())
                page.mouse.move(x, y)
                page.mouse.down()
                page.mouse.move(x - 400, y, steps=12)
                # Held before letting go, as a person ends a pan: released mid-move,
                # Leaflet's inertia flings the map on, for seconds, past the 400 px.
                page.wait_for_timeout(150)
                page.mouse.up()
                settles(page, lambda count=count: len(views()) > count, timeout=5_000)
                view = last_view()
                if view is not None and not _overlaps(view, box):
                    break
            else:
                failures.append(f"{name}: the drag did not take the record out of view")
                continue

            # Only a move made after this pick can bring the record back.
            titles, problem = _omnibox_pick(page, name, name)
            if problem:
                failures.append(f"{name}: {problem} (offered {titles})")
            elif not settles(
                page, lambda landed=landed: landed(last_view()), timeout=5_000
            ):
                failures.append(
                    f"{name}: the search left the map on {last_view()}, the record is at {box} (#199)"
                )
    finally:
        retire_the_runs_record(page, sector)
        retire_the_runs_record(page, unidad)
        # The reload also resets the search and the Capas toggles: a View is per session.
        _reload_map(page)


def _contrast(front, back):
    """WCAG 2 contrast ratio between two `rgb(r, g, b)` strings.

    The gate had nothing that could see a colour it could not name, and the one
    thing it could not name was a destructive control painted in a colour that
    is not a foreground colour: Nextcloud's `--color-error` is #FFE7E7, the pale
    tint an error BANNER is filled with, and `--color-error-text` (#8A0000) is
    the readable one. Written as `--color-error`, «Retirar» came out
    near-white on white — a ratio of 1.06 — and every assertion in this file
    passed, because they all ask where the button is and none what it looks like.
    """

    def channels(value):
        numbers = [float(n) for n in re.findall(r"[\d.]+", value)[:3]]
        return [n / 255 for n in numbers]

    def luminance(rgb):
        linear = [
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    light, dark = sorted(
        (luminance(channels(front)), luminance(channels(back))), reverse=True
    )
    return (light + 0.05) / (dark + 0.05)


def _the_destructive_action_is_legible(page, failures):
    """#35 criterion 2: «Retirar» reads as a destructive outline.

    Measured rather than looked at, because looking at it is what nearly did not
    happen. Both the text and the border are asserted against the bar's own
    background at the 4.5:1 WCAG AA text threshold — a border painted in an
    invisible colour is no outline at all — and the filled Editar beside it is
    asserted too, so "destructive outline" cannot be satisfied by making both of
    them the same thing.
    """
    painted = page.evaluate(
        """() => {
            const bar = document.querySelector('.app-sidebar')
            const retire = bar && bar.querySelector('.territorio-card__retire')
            const edit = bar && bar.querySelector('.territorio-card__actions button')
            if (!bar || !retire || !edit) return null
            const read = el => getComputedStyle(el)
            return {
                bar: read(bar).backgroundColor,
                retireText: read(retire).color,
                retireBorder: read(retire).borderTopColor,
                retireFill: read(retire).backgroundColor,
                editFill: read(edit).backgroundColor,
            }
        }""",
    )
    if painted is None:
        failures.append("no action group to judge the destructive styling of (#35)")
        return

    for what, colour in (
        ("text", painted["retireText"]),
        ("outline", painted["retireBorder"]),
    ):
        ratio = _contrast(colour, painted["bar"])
        if ratio < 4.5:
            failures.append(
                f"«Retirar»'s {what} is {colour} on {painted['bar']} — a contrast of "
                f"{ratio:.2f}:1, under the 4.5:1 it needs to be seen at all (#35)",
            )

    # Filled beside outlined: Editar is painted, the retire button is not.
    if _contrast(painted["editFill"], painted["bar"]) < 1.5:
        failures.append(
            f"Editar is {painted['editFill']} on {painted['bar']} — it does not read as the "
            "filled primary action beside the destructive one (#35)",
        )
    if "rgba(0, 0, 0, 0)" not in painted["retireFill"]:
        failures.append(
            f"«Retirar» is filled with {painted['retireFill']} — it is meant to be an "
            "outline beside the filled Editar, not a second filled button (#35)",
        )


def the_retire_control_is_reachable_without_scrolling(page, failures):
    """#35: «Retirar» is inside the viewport, whatever the sidebar holds, and so is
    «Guardar» however long the form.

    Reported as "there is no button that allows deletion". The button was there
    the whole time, 721px below the bottom of a 620px screen — which is the one
    kind of failure nothing in this file could see, because every other check
    asks whether a thing EXISTS and Playwright happily clicks what a person
    would have to scroll to find.

    So this one measures. `bounding_box()` against the viewport height, at the
    two sizes the issue names, for one record of each shape the sidebar draws and
    a person may retire: a Sector (the tall one), a Place and a Route.

    Then it scrolls the Sector's form, with its folded section open, to its end:
    at scroll 0 «Guardar» is on screen with or without `position: sticky`, and the
    end is the only position from which the two can be told apart.
    """
    route = f"Ciclovía Navegador {RUN}"
    made = _imported(
        route,
        "movilidad_transporte",
        "ciclovia",
        {
            "type": "LineString",
            "coordinates": [[-70.43, -33.73], [-70.42, -33.73], [-70.42, -33.72]],
        },
    )
    if not made:
        skip(
            f"could not import {route!r}; that shape's above-the-fold measurement is unchecked"
        )

    _reload_map(page)
    page.wait_for_timeout(1200)
    show_divisions(page, ["Sector"])

    opened = [f"Sector Navegador {RUN}", f"Plaza del Navegador {RUN}"]
    if made:
        opened.append(route)

    # 1366x768 is the smallest desktop this app is used on; 1362x620 is the
    # viewport the issue was measured in.
    for width, height in ((1366, 768), (1362, 620)):
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(400)

        for name in opened:
            if not bring_into_the_list(page, name):
                failures.append(
                    f"{name!r} is not in the list to open at {width}x{height} (#35)"
                )
                continue

            rows_holding(page, name).first.click()

            control = sidebar_retire(page)
            if not settles(
                page, lambda control=control: control.count() > 0, timeout=5_000
            ):
                failures.append(
                    f"{name!r} offers no way to retire it at {width}x{height} (#35)"
                )
                dismiss(page)
                continue

            # Once it has stopped sliding in with the sidebar.
            box = held_still(page, control.first.bounding_box)
            if box is None:
                failures.append(f"«Retirar» is not rendered for {name!r} (#35)")
            elif box["y"] + box["height"] > height:
                failures.append(
                    f"«Retirar» ends {round(box['y'] + box['height'])}px down a "
                    f"{height}px screen for {name!r} — below the fold (#35)",
                )

            # The picture the criterion is judged on, taken where it is hardest:
            # the tall sidebar, on the smallest screen, with the control in it.
            # Saved for whoever lands this to look at.
            if (width, height) == (1362, 620) and name.startswith("Sector "):
                page.screenshot(
                    path=str(SHOTS / "retire-above-the-fold.png"), full_page=False
                )
                _the_destructive_action_is_legible(page, failures)

            # At scroll 0 the form's action group is its first child and is on screen
            # whether or not it is sticky. What only `position: sticky` can do is keep the
            # group there once the form scrolls, so the Sector's form is measured again at
            # the bottom of its Detalles tab. Without this the sticky half of the fix
            # is guarded by nothing that can observe it.
            if name.startswith("Sector "):
                edit(page)
                saving = page.locator(SIDEBAR).get_by_role(
                    "button", name="Guardar", exact=True
                )
                if not settles(page, lambda saving=saving: saving.count() == 1):
                    failures.append(f"{name!r}'s form has no «Guardar» (#35)")
                    dismiss(page)
                    continue
                box = saving.bounding_box()
                if box["y"] + box["height"] > height:
                    failures.append(
                        f"«Guardar» ends {round(box['y'] + box['height'])}px down a "
                        f"{height}px screen for {name!r} — below the fold (#35)",
                    )
                # The active tab is the element that scrolls. If it stops being
                # the scroller the branch below says so.
                sidebar = page.locator(f"{SIDEBAR} .app-sidebar__tab--active")
                if sidebar.count() == 0:
                    failures.append(
                        f"no Detalles tab to scroll for {name!r} at {width}x{height}, so "
                        "nothing measured whether «Guardar» stays put (#35)",
                    )
                    dismiss(page)
                    continue

                open_optional_fields(page)
                frame = sidebar.first.bounding_box()
                scrolled = sidebar.first.evaluate(
                    "el => { el.scrollTop = el.scrollHeight; return el.scrollTop }",
                )
                page.wait_for_timeout(400)
                # What makes the pair of measurements a test of sticky rather
                # than of luck: a group that merely sat at the top of the form
                # leaves the tab once the tab scrolls further than the group's
                # bottom. So too short a scroll is a failure, not a pass — it is
                # the one way this check could report green having observed nothing.
                reach = box["y"] + box["height"] - frame["y"]
                if scrolled <= reach:
                    failures.append(
                        f"the Detalles tab scrolled only {round(scrolled)}px for {name!r}, "
                        f"not past the action group's {round(reach)}px, so the measurement "
                        "below cannot tell a stuck group from one in view (#35)",
                    )
                else:
                    stuck = saving.bounding_box()
                    if stuck is None:
                        where = "not rendered any more"
                    else:
                        top, bottom = (
                            round(stuck["y"]),
                            round(stuck["y"] + stuck["height"]),
                        )
                        where = f"y={top}..{bottom}px on a {height}px screen"
                    if (
                        stuck is None
                        or stuck["y"] < frame["y"] - 1
                        or stuck["y"] + stuck["height"] > frame["y"] + frame["height"]
                    ):
                        failures.append(
                            f"«Guardar» scrolled away with the form for {name!r} at "
                            f"{width}x{height} ({where}) — the action group is not stuck (#35)",
                        )
                    elif (width, height) == (1362, 620):
                        # The picture for criterion 3: the bar still at the top
                        # of the Detalles tab with the form scrolled to its end.
                        page.screenshot(
                            path=str(SHOTS / "save-still-stuck.png"), full_page=False
                        )

            dismiss(page)
            page.wait_for_timeout(300)

    page.set_viewport_size({"width": 1400, "height": 900})
    page.wait_for_timeout(400)


def served_taxonomy(page):
    """The Category tree as a browser opening the app fresh would receive it.

    Through the app's own page rather than through the screen: initial state is
    what every surface in this app reads the taxonomy from, so this is the read
    a colleague who loads the app next does. It is the taxonomy's equivalent of
    registry_feature() above, and it exists for the same reason — a label that
    is only on screen looks exactly like one that was saved.

    Decoded the way `loadState` decodes it (`JSON.parse(atob(value))`), which is
    safe for accented labels because PHP escapes non-ASCII as \\uXXXX.
    """
    return page.evaluate(
        """async () => {
            const response = await fetch('/index.php/apps/territorio/', {
                headers: { requesttoken: window.OC.requestToken },
            })
            const html = await response.text()
            const node = new DOMParser()
                .parseFromString(html, 'text/html')
                .getElementById('initial-state-territorio-taxonomy')
            return node === null ? null : JSON.parse(atob(node.getAttribute('value')))
        }""",
    )


def _capas_category(page, label):
    """One Category branch of the Capas panel, by the label it currently shows.

    `:text-is` and not a substring: «Salud» is the start of «Salud mental», and
    the Subcategory rows carry no `__name` class precisely so this cannot pick
    one of them up.
    """
    open_capas(page)

    return page.locator(
        f'.territorio-capas__category:has(.territorio-capas__name:text-is("{label}"))',
    )


def _rename_in_capas(page, row, label, what, failures):
    """Press the pencil on one Capas row, type a name and press Enter.

    `.first` is the row's own control: a Category's pencil sits in its
    `<summary>`, before the Subcategory rows the open branch adds below it.
    """
    pencil = row.locator(CAPAS_RENAME).first
    if pencil.count() == 0:
        failures.append(f"the Capas panel offers no way to rename {what}")
        return False

    pencil.click()
    field = page.locator(CAPAS_INPUT)
    if not settles(page, lambda: field.count() > 0, timeout=4_000):
        failures.append(f"the rename control on {what} opened no field to type in")
        return False

    field.fill(label)
    field.press("Enter")
    page.wait_for_timeout(700)

    return True


SEEDED_CATEGORY, SEEDED_SUB = "Salud", "CESFAM"


def _open_capas_branch(page, row):
    """Open one Category branch of the Capas panel, and only if it is closed.

    Clicking a `<summary>` toggles it, so a branch another check left open would
    be folded shut here, and every locator below would then wait for a row that
    is in the DOM and not on the screen.
    """
    if not row.evaluate("node => node.open"):
        row.locator(".territorio-capas__name").click()
        page.wait_for_timeout(400)


def _seeded_pair(page):
    """What the Registry calls «salud» and its «cesfam» right now, or None.

    By slug, because the label is the thing in doubt: a run that stopped part
    way through the rename below left this instance under a name no variable
    here remembers, and the slug is the one thing a rename does not move (#40).
    """
    served = served_taxonomy(page)
    if served is None:
        return None

    category = next((entry for entry in served if entry["slug"] == "salud"), None)
    if category is None:
        return None

    sub = next(
        (entry for entry in category["subcategories"] if entry["slug"] == "cesfam"),
        None,
    )

    return category["label"], None if sub is None else sub["label"]


def _the_seeded_names_are_put_back(page, failures):
    """Rename «salud» and «cesfam» back to the labels the seed gave them.

    Nothing on the instance does this by itself — `testARenameSurvivesAnUpgrade`
    proves exactly that an upgrade leaves a renamed Category renamed — so a name
    left changed here stays changed for every later run: the check below would
    find no «Salud» to press the pencil on, for ever, and every other check that
    picks "Salud · CESFAM" out of the picker by name would lose its option.

    So this runs at both ends of the rename. On the way out it runs from a
    `finally`, and addresses the rows by what the Registry calls the slugs NOW
    rather than by a name a path that returned early never set. On the way in it
    heals what an earlier run left behind — a slow patch, a flaky `settles`, a
    Ctrl-C — instead of the check failing identically for ever.
    """
    names = _seeded_pair(page)
    if names is None:
        failures.append(
            "the app served no taxonomy for «salud», so nothing could tell whether the seeded "
            "names need putting back",
        )
        return

    category_label, sub_label = names
    # A missing «cesfam» is not something a rename can cause — it is reported
    # against the Registry — and here it only means there is no name to put back.
    wanted = (SEEDED_CATEGORY, None if sub_label is None else SEEDED_SUB)
    if names == wanted:
        return

    # The Subcategory first: it is addressed inside its Category's branch, and
    # renaming the Category would move the branch out from under this locator.
    if sub_label is not None and sub_label != SEEDED_SUB:
        row = _capas_category(page, category_label)
        if row.count() == 0:
            failures.append(
                f"the Capas panel shows no «{category_label}» Category, so «{sub_label}» cannot "
                f"be renamed back",
            )
        else:
            _open_capas_branch(page, row)
            child = row.locator(".territorio-capas__child").filter(has_text=sub_label)
            if child.count() == 0:
                failures.append(
                    f"«{sub_label}» is not in the Capas panel to be renamed back",
                )
            else:
                _rename_in_capas(
                    page, child.first, SEEDED_SUB, "the Subcategory back", failures
                )

    if category_label != SEEDED_CATEGORY:
        row = _capas_category(page, category_label)
        if row.count() == 0:
            failures.append(
                f"the Capas panel shows no «{category_label}» Category to rename back",
            )
        else:
            _rename_in_capas(page, row, SEEDED_CATEGORY, "the Category back", failures)

    if not settles(page, lambda: _seeded_pair(page) == wanted, timeout=6_000):
        failures.append(
            f"the seeded taxonomy is left changed on this shared instance: the Registry calls "
            f"«salud» and «cesfam» {_seeded_pair(page)}, not «{SEEDED_CATEGORY}» and "
            f"«{SEEDED_SUB}», and no seed or upgrade puts them back — every later run will find "
            f"no «{SEEDED_CATEGORY}» Category to rename",
        )


def a_category_can_be_renamed_without_a_reload(page, errors, failures):
    """#41: rename a Category and a Subcategory, and see it everywhere at once.

    "Without a reload" is the criterion, and it is the one thing no other suite
    can see: the integration suite proves the write and the served tree, but
    only a browser can show that the Capas panel, the Subcategoría picker and
    Análisis all moved without the page being loaded again. So nothing here
    reloads — if a reload turned out to be needed, these assertions fail.

    What was WRITTEN is still asserted against the Registry:
    served_taxonomy() re-reads the app's initial state, which is the read a
    second browser does, and the slugs are checked there rather than the labels
    on screen — a rename that moved a slug would take every Feature filed under
    it with it (#40), and no screen shows a slug.

    Renames «Salud» and its «CESFAM», because this run's clustered records are
    filed there, and Análisis names no Subcategory of a Category holding nothing.
    This instance is shared and several checks here pick "Salud · CESFAM" out of
    the picker by name, so the names are put back by
    `_the_seeded_names_are_put_back` — from a `finally`, because a rename that
    fails halfway has changed the instance just as much as one that succeeds.
    """
    renamed_category = f"{SEEDED_CATEGORY} {RUN}"
    renamed_sub = f"{SEEDED_SUB} {RUN}"

    # Análisis counts the filtered set, and an earlier check may have left a
    # query in the box.

    # Before anything looks for «Salud» by name: an earlier run that died mid
    # rename left it called something else, and only this puts it back.
    _the_seeded_names_are_put_back(page, failures)

    # Análisis names the Subcategories only of a Category holding something, and the
    # cluster check immediately above retires the three records it filed under
    # «Salud» on its way out — so by the time this runs, «Salud» holds nothing
    # live and Análisis has nothing to name. This check therefore files its own
    # record and retires it again in the `finally`, rather than borrowing
    # another check's leftovers and going red the day that check tidies up.
    filed_here = f"Cúmulo {RUN} análisis"
    _a_clustered_place(
        page, filed_here, f"{SEEDED_CATEGORY} · {SEEDED_SUB}", 4, failures
    )

    try:
        row = _capas_category(page, SEEDED_CATEGORY)
        if not settles(page, lambda: row.count() > 0, timeout=4_000):
            failures.append(
                f"the Capas panel shows no «{SEEDED_CATEGORY}» Category to rename"
            )
            return
        if not _rename_in_capas(
            page, row, renamed_category, f"«{SEEDED_CATEGORY}»", failures
        ):
            return

        renamed_row = _capas_category(page, renamed_category)
        if not settles(page, lambda: renamed_row.count() > 0, timeout=6_000):
            failures.append(
                f"the Capas panel still reads «{SEEDED_CATEGORY}» after a rename — it did not "
                f"update without a reload",
            )
            return

        # Open the branch, so the Subcategory rows are on screen to rename.
        _open_capas_branch(page, renamed_row)
        child = renamed_row.locator(".territorio-capas__child").filter(
            has_text=SEEDED_SUB
        )
        if child.count() == 0:
            failures.append(
                f"«{SEEDED_SUB}» is not under «{renamed_category}» in the Capas panel"
            )
            return
        if not _rename_in_capas(
            page, child.first, renamed_sub, f"«{SEEDED_SUB}»", failures
        ):
            return

        if not settles(
            page,
            lambda: (
                _capas_category(page, renamed_category)
                .locator(".territorio-capas__child")
                .filter(has_text=renamed_sub)
                .count()
                > 0
            ),
            timeout=6_000,
        ):
            failures.append(
                f"the Capas panel still reads «{SEEDED_SUB}» after a rename — it did not update "
                f"without a reload",
            )

        _the_picker_offers_the_new_name(
            page, f"{renamed_category} · {renamed_sub}", failures
        )
        _analisis_reads_the_new_name(page, renamed_category, renamed_sub, failures)

        served = served_taxonomy(page)
        _the_registry_kept_the_slugs(served, renamed_category, renamed_sub, failures)

        _a_blank_name_is_refused_in_the_panel(page, renamed_category, errors, failures)
    finally:
        # Every exit above has already renamed something, or may have: the write
        # can land and the panel still not settle. So the restore runs on all of
        # them, and reports if a name would not go back.
        _the_seeded_names_are_put_back(page, failures)
        # And the record this check filed so Análisis had a Subcategory to name:
        # left behind it is one more live Place under «Salud» per run, on an
        # instance the integration suite counts.
        retire_the_runs_record(page, filed_here)


def _add_in_capas(page, category_label, label, failures):
    """Press the «+» on one Category row, type a name and press Enter.

    By its accessible name and not by a class: the control's `aria-label` names
    the Category it belongs to, so this cannot pick up the pencil beside it or
    the same control on another branch — and it is the string a screen reader
    reads, which is a better thing to pin than a class nobody sees.
    """
    add = page.get_by_role(
        "button",
        name=f"Agregar subcategoría en «{category_label}»",
        exact=True,
    )
    if add.count() == 0:
        failures.append(
            f"the Capas panel offers no way to add a Subcategory under «{category_label}»",
        )
        return False

    add.first.click()
    field = page.locator(CAPAS_INPUT)
    if not settles(page, lambda: field.count() > 0, timeout=4_000):
        failures.append(
            f"the add control on «{category_label}» opened no field to type in",
        )
        return False

    field.fill(label)
    field.press("Enter")
    page.wait_for_timeout(900)

    return True


def _capas_child(page, category_label, label):
    """One Subcategory row of one open Category branch, by the label it shows."""
    return (
        _capas_category(page, category_label)
        .locator(".territorio-capas__child")
        .filter(has_text=label)
    )


def a_subcategory_can_be_added_without_a_reload(page, errors, failures):
    """#44: add a Subcategory from the Capas panel and file a record under it.

    The criteria this is the only seam for are the ones about *appearing*: in the
    panel, in the Subcategoría picker and in Análisis, with nothing reloaded. The
    integration suite proves the write, the derived slug and the unique index
    against the real schema; it cannot prove that a person sees any of it.

    What was written is still asserted against the Registry:
    `served_taxonomy()` is the read a second browser does, and the slug is
    checked there, since no screen shows one and the slug is the thing every
    record filed under this Subcategory will be keyed on.

    Named per run, because this one cannot take itself away again: it files a
    record and retires it at the end, and #47 counts retired records, so the
    removal path is correctly refused for it. A fixed name would be added by the
    first run and refused as a duplicate by every run after it — and a check that
    only works once is not a check. The cost is one extra Subcategory under
    «Salud» per run on the dev instance, which `make instance-clean` resets.
    """
    # ponytail: the Subcategory this adds is left behind — one per run on the dev
    # instance. #47 gave the app a removal path, but not one this check can use:
    # the retired record it files below still counts (ADR-0016), so emptying it
    # would mean reclassifying that record through the sidebar first.
    added = f"Prueba {RUN}"
    slug = f"prueba_{RUN}"
    filed = f"Registro {RUN} en Prueba"

    row = _capas_category(page, SEEDED_CATEGORY)
    if not settles(page, lambda: row.count() > 0, timeout=4_000):
        failures.append(
            f"the Capas panel shows no «{SEEDED_CATEGORY}» Category to add a Subcategory under",
        )
        return

    if not _add_in_capas(page, SEEDED_CATEGORY, added, failures):
        return

    try:
        if not settles(
            page,
            lambda: _capas_child(page, SEEDED_CATEGORY, added).count() > 0,
            timeout=6_000,
        ):
            failures.append(
                f"«{added}» is not in the Capas panel under «{SEEDED_CATEGORY}» after being "
                f"added — it did not appear without a reload",
            )
            return

        if not _capas_child(page, SEEDED_CATEGORY, added).first.is_visible():
            failures.append(
                f"«{added}» is in the Capas panel's markup but not on the screen: the branch it "
                f"was added to was left folded shut",
            )

        # The assertions above are the gate; this is so a person can see what
        # the gate approved. Scrolled to first: the panel is
        # a scrolling column and an element screenshot of it captures what is
        # in view, so without this the picture shows the branch and not the row
        # it is supposed to be evidence of.
        _capas_child(page, SEEDED_CATEGORY, added).first.scroll_into_view_if_needed()
        page.wait_for_timeout(200)
        capas_shot(page, str(SHOTS / "44-capas-panel.png"))

        served = served_taxonomy(page)
        stored = (
            None
            if served is None
            else next(
                (entry for entry in served if entry["slug"] == "salud"),
                None,
            )
        )
        if stored is None:
            failures.append(
                "the app served no «salud» in initial state, so nothing confirmed the Subcategory "
                "was written rather than only painted",
            )
            return

        written = next(
            (entry for entry in stored["subcategories"] if entry["label"] == added),
            None,
        )
        if written is None:
            failures.append(
                f"the Capas panel shows «{added}» but the Registry does not: it was painted and "
                f"not written",
            )
            return
        if written["slug"] != slug:
            failures.append(
                f"the Registry filed «{added}» under the slug {written['slug']!r} and not "
                f"{slug!r}: the slug is not being derived from the name (#40)",
            )

        _a_clustered_place(page, filed, f"{SEEDED_CATEGORY} · {added}", 6, failures)
        record = registry_feature(page, filed)
        if record is None:
            failures.append(
                f"{filed!r} is not in the Registry: a record could not be filed under a "
                f"Subcategory that had just been added",
            )
        elif record.get("subcategoryId") != written["id"]:
            failures.append(
                f"{filed!r} was filed under Subcategory {record.get('subcategoryId')!r} and not "
                f"under the {written['id']!r} that was just added",
            )

        _analisis_reads_the_new_name(
            page, SEEDED_CATEGORY, added, failures, shot="44-analisis.png"
        )
        _the_same_name_twice_is_refused(page, added, errors, failures)
    finally:
        # The record, not the Subcategory: removing it would be refused while
        # this record is filed under it, retired or not (ADR-0016), and the
        # docstring above says why this one stays.
        retire_the_runs_record(page, filed)


def _add_a_category_in_capas(page, label, failures):
    """Press «Agregar categoría» under the tree, type a name and press Enter.

    By its accessible name, like `_add_in_capas()`: «Agregar categoría» is the
    string a screen reader reads, and `exact=True` keeps it clear of the Datos
    column's «Agregar» and of #44's «Agregar subcategoría en «X»».
    """
    open_capas(page)
    add = page.get_by_role("button", name="Agregar categoría", exact=True)
    if add.count() == 0:
        failures.append("the Capas panel offers no way to add a Category")
        return False

    add.first.click()
    field = page.locator(CAPAS_INPUT)
    if not settles(page, lambda: field.count() > 0, timeout=4_000):
        failures.append("«Agregar categoría» opened no field to type in")
        return False

    field.fill(label)
    field.press("Enter")
    page.wait_for_timeout(900)

    return True


def _colour_owed_to_a_new_category(page):
    """What the app owes the next Category it is asked to create (ADR-0017).

    The first spare the seed ships that no Category already holds, and the
    neutral once they are gone. Derived here rather than hard-coded to a spare,
    because this check adds a Category per run it cannot take away again (the
    ponytail note below says why) — so the instance walks down the list over
    time, and a fixed expectation would go red on an install doing exactly what
    it should. Deriving it also means the
    exhaustion branch below starts being exercised for real on a long-lived
    instance rather than only in the integration suite.

    The spares and the neutral are read out of the repo's own two sources, the
    way `_ramp_check()` reads everything else here: a third copy of either in
    this file would be the drift the whole arrangement exists to prevent.
    """
    ramp = _ramp_check()
    taken = {category["color"].lower() for category in served_taxonomy(page) or []}

    return next(
        (spare for spare in ramp.seeded_spares() if spare.lower() not in taken),
        ramp.javascript_colours()["DEFAULT_SECTOR_COLOUR"],
    )


def a_category_can_be_added_without_a_reload(page, errors, failures):
    """#45: add a Category from the Capas panel and use it straight away.

    The criteria only a browser can prove are the ones about *appearing* — in
    the panel, in the Subcategoría picker and in Análisis, with nothing reloaded
    — and the one about the neutral not reading as a failure, which is a question
    about which note card it lands in. The integration suite proves the write,
    the derived slug and the unique index against the real schema; none of that
    says a person can see any of it. The walk down the spare list moved to
    `TaxonomyColourTest` in #134 — and #131 put every spare back within reach:
    the Category is taken away again at the end of
    `a_category_can_be_given_a_pictogram` (see the note below), so a run spends
    one spare and returns it rather than holding every spare before long.

    What was written is asserted against the Registry, through
    `served_taxonomy()` — the read a second browser does. The colour is pinned to
    the exact one the app OWED, which is the whole of ADR-0017's rule: an
    assertion that merely checked "some spare" would pass against an
    implementation that hands out the first one every time.

    Named per run for the reason #44's check gives: this Category cannot take
    itself away, so a fixed name would be added by the first run and refused as a
    duplicate by every run after it.
    """
    # The Category cannot be taken away here: `a_category_can_be_given_a_pictogram`
    # runs on it next, so this finally parks the record only (`park_the_runs_record`)
    # and that check's teardown reclaims the Category itself
    # (`reclaim_the_runs_category`, #131).
    # A run killed between the two still spends the spare — `make instance-clean`
    # remains the reset for that.
    added = f"Comité {RUN}"
    slug = f"comite_{RUN}"
    filed = f"Registro {RUN} en Comité"

    owed = _colour_owed_to_a_new_category(page)
    neutral = _ramp_check().javascript_colours()["DEFAULT_SECTOR_COLOUR"]

    if not _add_a_category_in_capas(page, added, failures):
        return

    try:
        row = _capas_category(page, added)
        if not settles(page, lambda: row.count() > 0, timeout=6_000):
            failures.append(
                f"«{added}» is not in the Capas panel after being added — it did not appear "
                f"without a reload",
            )
            return
        if not row.first.is_visible():
            failures.append(
                f"«{added}» is in the Capas panel's markup but not on the screen",
            )

        # «It renders a pictogram rather than a blank». The glyph lookup has no
        # mark for a slug it has never seen and falls back to the neutral one —
        # a blank would read as a rendering failure, which is the thing #45 says
        # must not happen. `a_category_can_be_given_a_pictogram` below picks a
        # mark for this same Category, so the pair reads as one story: the
        # fallback first, and then the choice that replaces it.
        mark = row.locator(".territorio-capas__swatch").first.evaluate(
            """(swatch) => {
                const box = swatch.querySelector('svg path')?.getBoundingClientRect()
                return box ? [Math.round(box.width), Math.round(box.height)] : null
            }""",
        )
        if mark is None or min(mark) == 0:
            failures.append(
                f"the swatch for «{added}» draws no pictogram ({mark}): a clinic-added Category "
                f"is showing a blank, which reads as a rendering failure rather than as "
                f"unclassified",
            )

        row.first.scroll_into_view_if_needed()
        page.wait_for_timeout(200)
        capas_shot(page, str(SHOTS / "45-capas-panel.png"))

        written = next(
            (entry for entry in served_taxonomy(page) or [] if entry["slug"] == slug),
            None,
        )
        if written is None:
            failures.append(
                f"the Capas panel shows «{added}» but the Registry serves no Category under "
                f"{slug!r}: it was painted and not written, or the slug was not derived from "
                f"the name (#40)",
            )
            return
        if written["label"] != added:
            failures.append(
                f"the Registry filed the new Category as {written['label']!r}"
            )
        if written["color"].lower() != owed.lower():
            failures.append(
                f"«{added}» took {written['color']!r} where the next unused spare was "
                f"{owed!r} — a colour is not being assigned as ADR-0017 says it is",
            )
        if [sub["slug"] for sub in written["subcategories"]] != ["otro"]:
            failures.append(
                f"«{added}» arrived with {[sub['slug'] for sub in written['subcategories']]} "
                f"rather than the «Otro» that makes it usable: nothing can be filed under it, "
                f"so it can reach neither the picker nor Análisis",
            )
            return

        # Created correctly, so nothing about it may be dressed as a refusal —
        # including the exhausted-spares case, which ADR-0017 says in as many
        # words must not read as an error.
        if page.locator(".territorio-capas .notecard--error").count() > 0:
            failures.append(
                f"adding «{added}» succeeded and the Capas panel answered with an error note "
                f"card: a Category that was created correctly is being announced as a refusal",
            )
        said = page.locator(".territorio-capas .notecard")
        if written["color"].lower() == neutral.lower():
            if said.count() == 0 or "pictograma" not in (
                said.first.text_content() or ""
            ):
                failures.append(
                    f"«{added}» took the neutral because no spare was left and the panel said "
                    f"nothing about it — a person is left assuming the grey means something "
                    f"broke (ADR-0017)",
                )
        elif said.count() > 0:
            failures.append(
                f"«{added}» took the spare {written['color']!r} and the panel explained itself "
                f"anyway: {said.first.text_content()!r}",
            )

        _the_picker_offers_the_new_name(page, f"{added} · Otro", failures)

        _a_clustered_place(page, filed, f"{added} · Otro", 7, failures)
        record = registry_feature(page, filed)
        if record is None:
            failures.append(
                f"{filed!r} is not in the Registry: a record could not be filed under a Category "
                f"that had just been added",
            )
        elif record.get("subcategoryId") != written["subcategories"][0]["id"]:
            failures.append(
                f"{filed!r} was filed under Subcategory {record.get('subcategoryId')!r} and not "
                f"under the {written['subcategories'][0]['id']!r} the new Category arrived with",
            )

        _analisis_reads_the_new_name(
            page, added, "Otro", failures, shot="45-analisis.png"
        )
        _the_same_category_name_twice_is_refused(page, added, slug, errors, failures)
    finally:
        # The record, not the Category: removing that would be refused while this
        # record is filed under it, retired or not, and the ponytail note above
        # says why this one stays. Parked rather than only retired: a Retired
        # record has no way back to be reclassified later (ADR-0005).
        park_the_runs_record(page, filed)


# Not one of the eleven the seed ships, so nothing below can pass by accident —
# and one whose meaning is unmistakable at 19px, which is what the preview is for.
PICKED_MARK = "bakery"


def _mark_named(locator):
    """The Maki name of the mark inside one element, or None.

    Off the rendered `<svg>`'s own id, which Maki writes into every icon — and
    which survives ONLY where this app inlines the markup itself, which is the
    map pin's `divIcon`. Everywhere else the mark goes through
    `NcIconSvgWrapper`, and that component removes the root id on purpose
    (`svgDocument.documentElement.removeAttribute('id')`), so use `_mark_shape`
    there. A check that read the id off a swatch would compare '' with '' and
    pass on any mark at all.
    """
    return locator.evaluate("(node) => node.querySelector('svg')?.id || null")


def _mark_shape(locator):
    """The geometry of the mark inside one element, or None.

    Every `<path d>` under it, joined. This is what identifies a pictogram
    wherever `NcIconSvgWrapper` has taken the name off it, and it is the right
    comparison for «the same mark on the map, in the list and in the legend»:
    two surfaces drawing one record have to draw the same SHAPE, which is the
    thing a person sees, not the same attribute.
    """
    return locator.evaluate(
        """(node) => {
            const paths = [...node.querySelectorAll('svg path')]
            return paths.length === 0
                ? null
                : paths.map((path) => path.getAttribute('d')).join('|')
        }""",
    )


def a_pictogram_can_be_picked_while_a_category_is_named(page, failures):
    """#46, the half of «chosen when adding» that only a browser can answer.

    The control sits beside the field the name is typed into, and reaching for it
    must not throw the name away: the field commits on Enter and CANCELS on blur
    (#45), so without `@mousedown.prevent` on the picker, picking a mark would
    close the add and discard what was typed. Nothing but a browser has a focus
    to lose.

    It clicks the picker's TITLE as well as a cell, because the guard is about
    the whole picker and not about the cells: the title, the picker's padding
    and the gaps between the wrapped 26px circles are most of what a hand lands
    on, and a check that only clicks a cell dead centre cannot tell a root guard
    from a per-cell one.

    It stops short of committing, and that is deliberate rather than an omission:
    a Category cannot be removed until #47, so a second one per run would spend a
    second vetted spare (ADR-0017) that nothing hands back. That the picked mark
    actually travels on the POST is settled in `CategoryCrudTest` against the real
    schema, and the body key is pinned in `CategoryControllerTest`.
    """
    open_capas(page)
    add = page.get_by_role("button", name="Agregar categoría", exact=True)
    if add.count() == 0:
        failures.append("the Capas panel offers no way to add a Category")
        return

    add.first.click()
    field = page.locator(CAPAS_INPUT)
    if not settles(page, lambda: field.count() > 0, timeout=4_000):
        failures.append("«Agregar categoría» opened no field to type in")
        return

    typed = f"Comité en borrador {RUN}"
    field.fill(typed)

    swatch = page.locator(".territorio-capas__new .territorio-capas__swatch")
    if swatch.count() == 0:
        failures.append(
            "a Category being named offers no pictogram control, so a mark can only be "
            "chosen after the Category exists — #46 asks for both",
        )
        dismiss(page)
        return

    swatch.first.click()
    mark = page.locator(f'.territorio-capas__glyph[title="{PICKED_MARK}"]')
    if not settles(page, lambda: mark.count() > 0, timeout=4_000):
        failures.append(
            f"the pictogram control beside the new Category's name opened no grid holding "
            f"{PICKED_MARK!r}",
        )
        dismiss(page)
        return

    # The title first, and the gap between two cells after it: the hazard is
    # not the cell, it is everything around it. A cell click is the one path a
    # per-cell `@mousedown.prevent` protects, so a check that only clicks a cell
    # passes over the cell-only version of this guard — which is how the first
    # cut of #46 shipped with the title, the padding and the 4px gaps live.
    # Clicking the title is the seeded violation.
    page.locator(".territorio-capas__picker-title").click()
    page.wait_for_timeout(200)
    surviving = page.locator(CAPAS_INPUT)
    if surviving.count() == 0 or surviving.first.input_value() != typed:
        failures.append(
            "a mousedown on the picker's own title threw the new Category away — the guard "
            "has to sit on the picker root, where it also covers the padding and the gaps "
            "between the cells",
        )
        dismiss(page)
        return

    # Before the click, for the reason the other check gives: choosing closes
    # the grid and the cell is gone.
    chosen_shape = _mark_shape(mark.first)
    mark.first.click()
    page.wait_for_timeout(300)

    still = page.locator(CAPAS_INPUT)
    if still.count() == 0 or still.first.input_value() != typed:
        failures.append(
            "picking a pictogram while naming a Category threw the typed name away — the "
            "field cancels on blur, so the picker has to keep the focus where it is",
        )
        dismiss(page)
        return

    # By shape and not by name: this swatch is an `NcIconSvgWrapper`, which
    # removes the root id, so there is no name left on it to read. Compared
    # against the cell that was clicked, which is the only honest question —
    # does the swatch now draw the mark that was picked.
    if _mark_shape(swatch.first) != chosen_shape:
        failures.append(
            f"the new Category's swatch does not draw {PICKED_MARK!r} after it was picked: "
            f"nothing says what is about to be created",
        )

    capas_shot(page, str(SHOTS / "46-picking.png"))
    # Escape, not Enter: nothing is created here. See the docstring.
    dismiss(page)
    page.wait_for_timeout(400)
    if page.locator(CAPAS_INPUT).count() > 0:
        failures.append("Escape left the new-Category field open")


def a_category_can_be_given_a_pictogram(page, failures):
    """#46: the chosen mark reaches the Registry, the map, the list and the legend.

    Runs on the Category `a_category_can_be_added_without_a_reload` just added,
    which arrives with no mark of its own — so this check watches it go from the
    neutral fallback to a pictogram somebody chose, which is the whole of the
    slice. Reusing that Category rather than adding one is what keeps this run
    spending one vetted spare instead of two (ADR-0017) — and this check's
    teardown is what gives the spare back: it reclaims the Category (#131), so
    neither check leaves anything behind.

    What was chosen is asserted against the REGISTRY through `served_taxonomy()`,
    before anything is said about the screen: a mark that is
    only painted looks exactly like one that was stored.

    The preview is measured, not looked at. ADR-0017 asks for it «at the size the
    map pin actually draws», amended by #37 from 12px to 19px — and the amendment
    is the reason: three of the seeded eleven had to be re-picked because a mark
    judged at desk size failed on a basemap. So the grid's own box is compared
    against the same PIN_DOT/PIN_GLYPH that `a_pin_says_what_kind_of_place_it_is`
    measures the real pin against, and the two would have to be wrong together.
    """
    added = f"Comité {RUN}"
    slug = f"comite_{RUN}"
    filed = f"Registro {RUN} con pictograma"

    row = _capas_category(page, added)
    if row.count() == 0:
        failures.append(
            f"«{added}» is not in the Capas panel, so #46 had no Category to pick a mark for "
            f"— the add check above did not leave one",
        )
        return

    before = _mark_shape(row.locator(".territorio-capas__swatch").first)
    if before is None:
        failures.append(f"the Capas swatch for «{added}» holds no mark at all")

    row.locator(".territorio-capas__swatch").first.click()
    picker = page.locator(".territorio-capas__picker")
    if not settles(page, lambda: picker.count() > 0, timeout=4_000):
        failures.append(f"the swatch on «{added}» opened no pictogram picker")
        return

    offered = page.locator(".territorio-capas__glyph")
    if offered.count() <= 11:
        failures.append(
            f"the picker offers {offered.count()} marks: eleven imports is the seeded set, not "
            f"the catalogue #46 asks a Category to be chosen from",
        )

    mark = page.locator(f'.territorio-capas__glyph[title="{PICKED_MARK}"]')
    if mark.count() == 0:
        failures.append(
            f"the picker does not offer {PICKED_MARK!r}, so #46 could not pick one"
        )
        return

    # «A Category with no chosen mark still draws the neutral fallback rather than
    # a blank». The grid's own «Sin pictograma» cell IS that fallback — it draws
    # what choosing it produces — so the two are compared rather than a third copy
    # of `circle-stroked` being named here.
    neutral = _mark_shape(
        page.locator('.territorio-capas__glyph[title="Sin pictograma"]').first
    )
    if neutral is None:
        failures.append("the picker offers no way back to no pictogram at all")
    elif before != neutral:
        failures.append(
            f"«{added}» was not drawing the neutral fallback before anything was picked — "
            f"ADR-0017 promises exactly that for a Category nobody has chosen for, and #45's "
            f"check passes on any non-empty mark",
        )

    # The criterion in as many words: previewed at the size the map pin draws.
    # Measured off the rendered boxes, because the size lives in a custom
    # property the divIcon writes and a stylesheet that reads it — neither of
    # which any unit test renders.
    preview = mark.first.evaluate(
        """(cell) => {
            const box = cell.getBoundingClientRect()
            const svg = cell.querySelector('svg')
            const glyph = svg ? svg.getBoundingClientRect() : null
            return {
                dot: [Math.round(box.width), Math.round(box.height)],
                mark: glyph ? [Math.round(glyph.width), Math.round(glyph.height)] : null,
            }
        }""",
    )
    if preview["dot"] != [PIN_DOT, PIN_DOT]:
        failures.append(
            f"a mark is previewed on a {preview['dot']}px dot, not the {PIN_DOT}px the map pin "
            f"draws — ADR-0017 asks for the pin's size and #37 is what happens when a mark is "
            f"judged at any other",
        )
    if preview["mark"] != [PIN_GLYPH, PIN_GLYPH]:
        failures.append(
            f"a mark is previewed at {preview['mark']}px, not the {PIN_GLYPH}px the map pin "
            f"draws it at — a choice judged at list size can dissolve at the size it is used",
        )

    capas_shot(page, str(SHOTS / "46-picker.png"))

    # Before the click: choosing closes the grid, so the cell is gone afterwards.
    chosen_shape = _mark_shape(mark.first)
    mark.first.click()
    page.wait_for_timeout(900)

    try:
        written = next(
            (entry for entry in served_taxonomy(page) or [] if entry["slug"] == slug),
            None,
        )
        if written is None:
            failures.append(
                f"the Registry serves no Category under {slug!r} after a pick"
            )
            return
        if written.get("glyph") != PICKED_MARK:
            failures.append(
                f"«{added}» was given {PICKED_MARK!r} and the Registry serves "
                f"{written.get('glyph')!r}: the mark was painted and not written, so a colleague "
                f"loading the app sees the neutral",
            )
            return

        # The Capas legend, without a reload: the served tree is swapped in, and
        # every surface reads the mark out of it.
        legend = _mark_shape(
            _capas_category(page, added).locator(".territorio-capas__swatch").first
        )
        if legend != chosen_shape:
            failures.append(
                f"the Capas legend does not draw {PICKED_MARK!r} for «{added}» after it was "
                f"chosen — it still draws what it drew before, so nothing followed without a "
                f"reload",
            )

        _a_clustered_place(page, filed, f"{added} · Otro", 9, failures)
        if registry_feature(page, filed) is None:
            failures.append(
                f"{filed!r} is not in the Registry, so no pin was drawn to check"
            )
            return

        # The map. A pin inside a cluster is not rendered, so the Registry is
        # narrowed to this one record first — the same thing the #37 pin check does.
        _only_on_the_map(page, filed)
        pin = page.locator(".territorio-pin__dot").first
        on_pin = None
        if pin.count() == 0:
            failures.append(
                f"{filed!r} drew no pin, so the chosen mark did not reach the map"
            )
        else:
            # The pin is the one place the Maki name survives: this app builds
            # that markup itself, so nothing has stripped the svg's id.
            named = _mark_named(pin)
            on_pin = _mark_shape(pin)
            if named != PICKED_MARK:
                failures.append(
                    f"the map pin for {filed!r} draws {named!r}, not the {PICKED_MARK!r} its "
                    f"Category was given — the chosen mark does not reach the map, which is the "
                    f"one surface with no label beside it (ADR-0013)",
                )
            if chosen_shape is not None and on_pin != chosen_shape:
                failures.append(
                    f"the map pin for {filed!r} draws a different shape from the cell that was "
                    f"clicked: the preview and the pin are not the same pictogram",
                )
            page.locator('[data-testid="map-canvas"]').screenshot(
                path=str(SHOTS / "46-pin.png"),
            )

        # The Datos list, filtered to the same record. By shape against the pin
        # rather than by name: the list's mark goes through NcIconSvgWrapper,
        # which takes the name off it — and «the same mark in both places» is the
        # criterion anyway.
        swatch = page.locator(".territorio-list__swatch").first
        if swatch.count() == 0:
            failures.append(f"{filed!r} has no row in the Datos list")
        elif on_pin is not None and _mark_shape(swatch) != on_pin:
            failures.append(
                f"the Datos list and the map draw different pictograms for {filed!r}: the same "
                f"record is two different things depending on where it is read",
            )
        _whole_map(page)
        page.wait_for_timeout(600)
    finally:
        # Both records and then the Category itself: this is the teardown that
        # takes «Comité {RUN}» off the instance, because this check is the last
        # to need it — the add check above parks its own record only, for this
        # check's sake (#131).
        reclaim_the_runs_category(page, added, filed)


def _the_same_category_name_twice_is_refused(page, label, slug, errors, failures):
    """The refusal reaches the person who typed, and nothing is written twice.

    `terr_cat_slug_idx` is unique on the slug alone and the integration suite
    proves that; what only a browser can show is that the refusal arrives in the
    panel as a sentence rather than as a 500, and that the Registry did not
    quietly grow a second row while the panel looked unchanged.
    """
    before = len(errors)

    if not _add_a_category_in_capas(page, f"  {label.upper()}  ", failures):
        return

    if page.locator(".territorio-capas .notecard--error").count() == 0:
        failures.append(
            f"adding «{label}» a second time said nothing: a duplicate was either accepted or "
            f"refused somewhere the person cannot see",
        )
    carrying = [entry for entry in served_taxonomy(page) or [] if entry["slug"] == slug]
    if len(carrying) != 1:
        failures.append(
            f"{len(carrying)} Categories now carry the slug {slug!r}: the refusal wrote one anyway",
        )

    # The refusal IS an HTTP 422 and the browser logs every failed response as a
    # console error, which main()'s run-wide gate would then report. Exactly the
    # entries this refusal added are dropped, and only the 422 among them.
    errors[before:] = [
        message
        for message in errors[before:]
        if "422" not in message.rsplit(" [", 1)[0]
    ]

    # Leave the panel as it was found: the note card names no row, so one left
    # behind reads as a refusal of whatever the next check does.
    page.get_by_role("button", name="Agregar categoría", exact=True).first.click()
    page.wait_for_timeout(300)
    page.locator(CAPAS_INPUT).press("Escape")
    page.wait_for_timeout(500)


def _the_same_name_twice_is_refused(page, label, errors, failures):
    """The duplicate refusal, where the person typed it — and nothing written.

    The unique index is `(category_id, slug)` and the integration suite proves
    that; what only a browser can show is that the refusal reaches the panel
    instead of arriving as a 500 nobody can act on, and that the row does not
    quietly double.
    """
    before_rows = _capas_child(page, SEEDED_CATEGORY, label).count()
    before = len(errors)

    if not _add_in_capas(page, SEEDED_CATEGORY, label, failures):
        return

    if page.locator(".territorio-capas .notecard--error").count() == 0:
        failures.append(
            f"adding «{label}» a second time under «{SEEDED_CATEGORY}» said nothing: a duplicate "
            f"was either accepted or refused somewhere the person cannot see",
        )
    if _capas_child(page, SEEDED_CATEGORY, label).count() != before_rows:
        failures.append(
            f"«{label}» now appears a different number of times under «{SEEDED_CATEGORY}»: the "
            f"refusal wrote a row anyway",
        )

    # The refusal IS an HTTP 422 and the browser logs every failed response as a
    # console error, which main()'s run-wide gate would then report. Exactly the
    # entries this refusal added are dropped, and only the 422 among them.
    errors[before:] = [
        message
        for message in errors[before:]
        if "422" not in message.rsplit(" [", 1)[0]
    ]

    # Leave the panel as it was found: the note card names no row, so one left
    # behind reads as a refusal of whatever the next check does.
    page.get_by_role(
        "button",
        name=f"Agregar subcategoría en «{SEEDED_CATEGORY}»",
        exact=True,
    ).first.click()
    page.wait_for_timeout(300)
    page.locator(CAPAS_INPUT).press("Escape")
    page.wait_for_timeout(500)


def _picker_options(page, typed):
    """Open a draft, type into the Subcategoría picker, and read what it offers.

    The mechanical half of the two checks that assert on the picker — the
    positive one after a rename (#41) and the negative one after a removal
    (#47). Only the assertion differs, so only the assertion is at the call
    sites; the two were a line-for-line copy of each other and could drift.

    The picker exists only inside a record's form, so this opens a draft and
    throws it away. It returns TWO lists: what is offered with `typed` in the
    box, and what is offered with the box cleared. The second is the fixture —
    a "no longer offers X" assertion over an empty list is true for every reason
    including a renamed `.vs__dropdown-option` class or a picker that never
    opened, which is this repo's own lesson about asserting over an empty
    fixture.
    """
    to_list(page)
    start_a_place(page)
    # exact=True for the reason given in a_pin_says_what_kind_of_place_it_is():
    # #44's twelve «+» buttons are all named "Agregar subcategoría en «X»".
    field = page.get_by_label("Subcategoría", exact=True)

    def read(box_text):
        """What the picker offers with `box_text` in the box, the dropdown open.

        The «Agregar» menu's focus return lands as late as half a second after
        the menu item that opened the sidebar — after the sidebar's own focus
        grab, which is what start_a_place waits for — and closes the picker's
        dropdown on its way past (#356). So a dropdown that reads closed is
        clicked open again before its options are read (an open one would only
        toggle shut), the read is polled for to a deadline rather than trusted
        to a fixed 700 ms wait, and a read counts only while the dropdown stays
        open past it — the return can close the dropdown between a read and the
        look that accepts it."""
        field.fill(box_text)
        offered = []

        def open_and_read():
            if page.locator(".vs__dropdown-menu").count() == 0:
                field.click()
            # `all_text_contents()` and not `all_inner_texts()`: innerText is
            # the RENDERED text, and an option as long as "Salud X · CESFAM X"
            # wraps inside the narrow dropdown, so the browser handed back
            # "Salud X · CES\nFAM X" and no comparison against the name that was
            # typed could ever have matched.
            texts = page.locator(".vs__dropdown-option").all_text_contents()
            if page.locator(".vs__dropdown-menu").count() == 0:
                return False
            offered[:] = texts
            return True

        settles(page, open_and_read, timeout=6_000)
        return offered

    offered = read(typed)
    everything = read("")

    # Twice: the first closes the open dropdown, the second the draft itself.
    dismiss(page)
    page.wait_for_timeout(200)
    dismiss(page)
    page.wait_for_timeout(400)
    return offered, everything


def _the_picker_offers_the_new_name(page, expected, failures):
    """The Subcategoría picker, which is the other surface #41 names."""
    offered, _ = _picker_options(page, expected)
    if not any(expected in text for text in offered):
        failures.append(
            f"the Subcategoría picker does not offer {expected!r} — it is still showing the "
            f"names from before the rename (offered: {offered[:5]})",
        )


def _analisis_reads_the_new_name(page, category, subcategory, failures, shot=None):
    """Análisis: the report somebody is about to show a colleague (#40, story 9).

    `shot` names a screenshot to save of the bars, for a criterion whose
    wording is about what a person sees; the assertions do not depend on it.
    """
    _pane(page, "Análisis")
    analysis = page.locator(".territorio-analisis")

    def bar(label):
        return analysis.get_by_role("button", name=re.compile(f"^{re.escape(label)}: "))

    if not settles(page, lambda: bar(category).count() == 1, timeout=5_000):
        failures.append(
            f"Análisis has no bar «{category}»: it is still drawing the old name"
        )
    else:
        bar(category).click()
        if not settles(page, lambda: bar(subcategory).count() == 1, timeout=5_000):
            failures.append(
                f"Análisis draws «{category}» but not its Subcategory «{subcategory}»: either it is "
                f"still drawing the old name, or this run's records are not filed under it",
            )
        if shot is not None:
            analysis.locator(".territorio-analisis__charts").screenshot(
                path=str(SHOTS / shot)
            )
        analysis.get_by_role("button", name="Limpiar", exact=True).click()

    _pane(page, "Mapa")


def _the_registry_kept_the_slugs(served, category, subcategory, failures):
    """The half no screen can show: the labels moved and the slugs did not."""
    if served is None:
        failures.append(
            "the app served no taxonomy in initial state, so nothing confirmed the rename was "
            "written rather than only painted",
        )
        return

    stored = next((entry for entry in served if entry["slug"] == "salud"), None)
    if stored is None:
        failures.append(
            "no Category carries the slug «salud» any more — a rename moved the slug, and every "
            "Feature, glyph and colour keyed on it is now adrift (#40)",
        )
        return

    if stored["label"] != category:
        failures.append(
            f"the served taxonomy still calls «salud» {stored['label']!r}: the panel changed and "
            f"the Registry did not",
        )

    sub = next(
        (entry for entry in stored["subcategories"] if entry["slug"] == "cesfam"), None
    )
    if sub is None:
        failures.append(
            "no Subcategory under «salud» carries the slug «cesfam» any more"
        )
    elif sub["label"] != subcategory:
        failures.append(
            f"the served taxonomy still calls «cesfam» {sub['label']!r}",
        )


def _a_blank_name_is_refused_in_the_panel(page, label, errors, failures):
    """A refusal has to reach the person who typed, where they typed it."""
    row = _capas_category(page, label)
    pencil = row.locator(CAPAS_RENAME).first
    if pencil.count() == 0:
        failures.append("the renamed Category lost its rename control")
        return

    pencil.click()
    field = page.locator(CAPAS_INPUT)
    if not settles(page, lambda: field.count() > 0, timeout=4_000):
        failures.append("the rename control opened no field for the blank-name check")
        return

    before = len(errors)
    field.fill("   ")
    field.press("Enter")
    page.wait_for_timeout(800)

    refusal = page.locator(".territorio-capas .notecard--error")
    if refusal.count() == 0:
        failures.append(
            "a name of spaces was not refused where it was typed: the Capas panel showed no "
            "reason at all",
        )
    if _capas_category(page, label).count() == 0:
        failures.append("a refused rename changed the name in the panel anyway")

    # The refusal IS an HTTP 422, and the browser logs every failed response as
    # a console error — so main()'s run-wide console-error gate would fail on
    # the one refusal this check exists to provoke. Exactly the entries this
    # refusal added are dropped, and only the 422 among them: anything else it
    # logged is a real fault and stays for that gate to report.
    errors[before:] = [
        message
        for message in errors[before:]
        if "422" not in message.rsplit(" [", 1)[0]
    ]

    # A refusal that outlives the rename it came from reads as a refusal of
    # whatever is on screen now — and this panel holds eleven Categories and
    # some fifty Subcategories, so the note names no row. Abandoning the rename
    # has to take it away.
    _capas_category(page, label).locator(CAPAS_RENAME).first.click()
    page.wait_for_timeout(300)
    page.locator(CAPAS_INPUT).press("Escape")
    page.wait_for_timeout(500)
    if page.locator(".territorio-capas .notecard--error").count() > 0:
        failures.append(
            "the Capas panel still shows the last refusal after the rename was abandoned: a "
            "stale reason reads as a current one",
        )


def _remove_in_capas(page, row, what, failures, confirm=True):
    """Press the bin on one Capas row, then answer the question it asks (#47).

    `.first` is the row's own control, for the reason `_rename_in_capas()` gives:
    a Category's bin sits in its `<summary>`, before the Subcategory rows an open
    branch adds below it.

    The two-step is not incidental here — it IS a criterion. ADR-0016 says
    removing asks first, in two inline steps and
    never a `confirm()`, so a panel that acted on the first click is a failure
    even when it removes the right thing. `confirm=False` answers «Cancelar»
    instead, which is how the other half of that criterion gets proved: asking
    and then doing it anyway is not asking.

    Returns False when a control is missing, so the caller stops rather than
    asserting against a panel that never did anything.
    """
    bin_ = row.locator(CAPAS_REMOVE).first
    if bin_.count() == 0:
        failures.append(f"the Capas panel offers no way to remove {what}")
        return False

    bin_.click()
    question = row.locator(".territorio-capas__confirm").first
    if not settles(page, lambda: question.count() > 0, timeout=4_000):
        failures.append(
            f"the remove control on {what} acted on the first click without asking — ADR-0016 "
            f"says removing asks first, in two inline steps",
        )
        return False

    question.get_by_role(
        "button",
        name="Quitar" if confirm else "Cancelar",
        exact=True,
    ).click()
    page.wait_for_timeout(900)

    return True


def _served_category(page, slug):
    """One Category as a browser opening the app fresh would receive it, or None."""
    return next(
        (entry for entry in served_taxonomy(page) or [] if entry["slug"] == slug),
        None,
    )


def _the_picker_no_longer_offers(page, gone, failures):
    """The Subcategoría picker, the second surface a removal has to leave (#47).

    The mirror of `_the_picker_offers_the_new_name()`, sharing its mechanics
    through `_picker_options()`. Not a vacuous assertion: a Category with no
    records still appears here, because the picker is a flat list of «Categoría ·
    Subcategoría» read straight off the taxonomy, which is exactly what Análisis
    is not (see the check below).

    The fixture is asserted before the absence is. `offered` being empty is the
    EXPECTED shape here — nothing matches what was typed, which is the point —
    so the non-empty assertion goes on `everything`, the same picker with the
    box cleared. Without it, a renamed `.vs__dropdown-option` class or a picker
    that never opened reads exactly like a successful removal.
    """
    offered, everything = _picker_options(page, gone)
    if not everything:
        failures.append(
            f"the Subcategoría picker offered nothing at all with an empty box, so it never "
            f"opened or its options are no longer «.vs__dropdown-option» — this check cannot "
            f"tell that {gone!r} is absent from a list it could not read",
        )
        return
    if any(gone in text for text in offered):
        failures.append(
            f"the Subcategoría picker still offers {gone!r} after the Category was removed — a "
            f"record could be filed under a Subcategory id nothing answers to (offered: "
            f"{offered[:5]})",
        )


def the_territorial_division_says_it_cannot_be_removed(page, failures):
    """#47: «División territorial» is visibly unremovable, and says why.

    The criterion is worded as an experience — "I do not spend time trying and
    then wonder whether I did it wrong" — so the assertion is about the panel,
    not about the server. The server refuses these too, and the integration suite
    proves that; a refusal at save time is the backstop for a request the panel
    did not make, and it is exactly what this criterion says must not be how a
    person finds out.

    "Where the control would otherwise be" is the toggles block: `treeOf` leaves
    the division out of the Category tree, because CONTEXT.md puts one toggle per
    territorial division BESIDE the tree rather than inside it. So there is no
    Category row for it — which this also checks, because a division drawn as a
    branch would be #15's regression and would carry a bin like every other row.

    The label is read out of the Registry rather than typed here: a clinic may
    rename it, and a hard-coded «División territorial» would silently look for a
    row nobody has and pass.
    """
    division = _served_category(page, "division_territorial")
    if division is None:
        failures.append(
            "the app serves no «division_territorial» Category: the seed did not run, and this "
            "check would assert nothing",
        )
        return

    divisions = page.locator(".territorio-capas__divisions")
    if divisions.count() == 0:
        failures.append("the Capas panel draws no territorial-division block at all")
        return

    hint = divisions.locator(".territorio-capas__hint").first
    if hint.count() == 0 or not hint.is_visible():
        failures.append(
            "the territorial-division block says nothing about why it has no «quitar»: every "
            "other row in the panel has one, so a person tries and then wonders whether they "
            "did it wrong (#47)",
        )
    elif "no se puede quitar" not in (hint.text_content() or "").lower():
        failures.append(
            f"the territorial-division block shows {hint.text_content()!r}, which does not say "
            f"it cannot be removed",
        )

    if divisions.locator(CAPAS_REMOVE).count() > 0:
        failures.append(
            "the territorial-division block offers a remove control: a Sector and a Unidad "
            "Vecinal cannot be saved without these Subcategories and the seed restores them on "
            "every upgrade (ADR-0016)",
        )

    if _capas_category(page, division["label"]).count() > 0:
        failures.append(
            f"«{division['label']}» is drawn as a Category branch in the Capas panel — it is the "
            f"territorial division and belongs beside the tree (ADR-0015, CONTEXT.md), and as a "
            f"branch it carries a «quitar» like every other row",
        )

    # The BLOCK and not the whole panel: this criterion is judged by a person
    # looking at the shot, and the panel is taller than its own scroll box, so a
    # whole-panel capture framed the Category tree and left the hint this check
    # is about outside the image.
    divisions.screenshot(path=str(SHOTS / "47-divisiones.png"))


def a_category_can_be_removed_without_a_reload(page, errors, failures):
    """#47: a Category the clinic does not use leaves, and it asks first.

    Adds its own Category and takes it away again, so this check leaves the
    instance as it found it — the first of the taxonomy checks that can.

    Three things only a browser can show: that the panel ASKS before acting and
    that «Cancelar» really cancels; that the row leaves the Capas panel without a
    reload; and that it leaves the Subcategoría picker with it, which is the
    surface that would otherwise let somebody file a record under a Subcategory
    id nothing answers to. Each is also checked against the Registry through
    `served_taxonomy()`, because a row that merely left the
    screen looks identical to one that was never written.

    **Análisis is deliberately not asserted here:** it reads the same `taxonomy`
    prop the panel and the picker do, and those two are proved here.
    """
    added = f"Efímera {RUN}"
    slug = f"efimera_{RUN}"
    before = len(errors)

    if not _add_a_category_in_capas(page, added, failures):
        return

    row = _capas_category(page, added)
    if not settles(page, lambda: row.count() > 0, timeout=6_000):
        failures.append(
            f"«{added}» was added but is not in the Capas panel, so nothing can "
            f"be removed from it"
        )
        return

    # Asking and then doing it anyway is not asking.
    if not _remove_in_capas(page, row, f"«{added}»", failures, confirm=False):
        return
    if (
        _capas_category(page, added).count() == 0
        or _served_category(page, slug) is None
    ):
        failures.append(
            f"«{added}» was removed after «Cancelar»: the question the panel asks is decoration, "
            f"and a click meant as tidying takes a Category away",
        )
        return

    if not _remove_in_capas(page, _capas_category(page, added), f"«{added}»", failures):
        return

    if not settles(
        page, lambda: _capas_category(page, added).count() == 0, timeout=6_000
    ):
        failures.append(
            f"«{added}» is still in the Capas panel after being removed — it did not leave "
            f"without a reload",
        )
    if page.locator(".territorio-capas .notecard--error").count() > 0:
        said = page.locator(".territorio-capas .notecard--error").first.text_content()
        failures.append(
            f"removing «{added}» was refused although nothing is filed under it: {said!r}",
        )
        return
    if _served_category(page, slug) is not None:
        failures.append(
            f"the Capas panel dropped «{added}» but the Registry still serves {slug!r}: the "
            f"panel repainted and nothing was written",
        )
        return

    _the_picker_no_longer_offers(page, f"{added} · Otro", failures)

    # Nothing here is a refused request: «Cancelar» sends none and the removal is
    # a 200, so unlike the refusal check below this one scrubs nothing and every
    # console error it added is a real one. An unused `errors` parameter is what
    # hid the missing scrub in the refusal check, so this one spends it.
    if len(errors) > before:
        failures.append(
            f"removing «{added}» logged console errors the panel did not show: "
            f"{errors[before:][:3]}",
        )
    capas_shot(page, str(SHOTS / "47-capas-panel.png"))


def a_category_in_use_is_refused_and_says_where_to_look(page, errors, failures):
    """#47 and ADR-0016: refused while records are filed under it, retired ones
    included — and the refusal is a next step rather than a dead end.

    Run twice against the same Category, with the record live and then retired.
    The second half is the criterion the issue calls out and the obvious way to
    get it wrong: a retired record is not in the count Análisis shows, it is not
    in the Datos list, and «Deshacer» restores it — so an implementation that reused
    the display count destroys it here while every screen looks right. The
    integration suite proves the same thing against the real schema; this proves
    a person is told.

    What the refusal SAYS is asserted, not merely that there was one: the number,
    and the pointer to where those records can be seen. "84 records" without
    saying where they are leaves a person stuck with a number, which is the half
    of ADR-0016 that is easiest to drop.

    The run ends with that record Retired, so «En uso <run>» stays on the
    instance until `make instance-clean`: kept by design (ADR-0016).
    """
    # The two refusals are the behaviour under test, so the Category cannot be
    # removed mid-check: ADR-0016 counts the retired record too, and both
    # removals are correctly refused.
    before = len(errors)
    added = f"En uso {RUN}"
    filed = f"Registro {RUN} en uso"

    if not _add_a_category_in_capas(page, added, failures):
        return
    if not settles(
        page, lambda: _capas_category(page, added).count() > 0, timeout=6_000
    ):
        failures.append(f"«{added}» was added but is not in the Capas panel")
        return

    _a_clustered_place(page, filed, f"{added} · Otro", 8, failures)
    if registry_feature(page, filed) is None:
        failures.append(
            f"{filed!r} is not in the Registry, so nothing is filed under «{added}» and this "
            f"check would prove that an EMPTY Category is refused",
        )
        return

    try:
        for state in ("live", "retired"):
            if state == "retired":
                retire_the_runs_record(page, filed)

            if not _remove_in_capas(
                page, _capas_category(page, added), f"«{added}»", failures
            ):
                return

            said = page.locator(".territorio-capas .notecard--error")
            if said.count() == 0 or not said.first.is_visible():
                failures.append(
                    f"removing «{added}» with a {state} record filed under it said nothing: either "
                    f"it was allowed and the record is orphaned, or the refusal never reached the "
                    f"panel",
                )
                return

            text = said.first.text_content() or ""
            if "1 registro" not in text:
                failures.append(
                    f"the refusal for «{added}» ({state} record) does not say how many records are "
                    f"filed under it: {text!r}",
                )
            if "Capas" not in text:
                failures.append(
                    f"the refusal for «{added}» ({state} record) says a number and not where to go "
                    f"and see them, so it is a dead end (ADR-0016): {text!r}",
                )
            if (
                _capas_category(page, added).count() == 0
                or _served_category(
                    page,
                    f"en_uso_{RUN}",
                )
                is None
            ):
                failures.append(
                    f"«{added}» was removed anyway with a {state} record filed under it — the "
                    f"record now points at a Subcategory nothing answers to, and no foreign key "
                    f"would have caught it",
                )
                return

            if state == "live":
                # Scrolled to, for the same reason as the divisions shot above: the
                # note card is asserted visible in Playwright's sense (it has a box),
                # which does not put it inside the panel's scroll box, and the shot
                # is what a person reads this refusal off.
                said.first.scroll_into_view_if_needed()
                page.wait_for_timeout(300)
                page.locator(".territorio-capas").screenshot(
                    path=str(SHOTS / "47-refusal.png"),
                )
    finally:
        # On the early returns above the record is still live, and the reclaim
        # walks the refusal sentence's own route to take the Category away.
        reclaim_the_runs_category(page, added, filed)

    # The refusal IS an HTTP 422 and the browser logs every failed response as a
    # console error, which main()'s run-wide gate would then report. Exactly the
    # entries these two refusals added are dropped, and only the 422 among them.
    errors[before:] = [
        message
        for message in errors[before:]
        if "422" not in message.rsplit(" [", 1)[0]
    ]

    # Not `is not None and …`: the record was filed and asserted present above, so
    # its absence now is not a reason to skip the assertion — it is the ADR-0005
    # violation (nothing hard-deletes a record) worth shouting about, and it is
    # also the only state in which "a retired record still counts" was measured
    # against nothing at all.
    record = registry_feature(page, filed)
    if record is None:
        failures.append(
            f"{filed!r} is gone from the Registry after the two refusals: it was filed and "
            f"asserted present before them, so either the refused removal took it or something "
            f"hard-deleted it (ADR-0005) — and this check measured nothing about retired records",
        )
    elif not record.get("retired"):
        failures.append(
            f"{filed!r} is not retired, so the second half of this check measured a LIVE record "
            f"and proved nothing about retired ones",
        )

    # Leave the panel as it was found, the way
    # _the_same_category_name_twice_is_refused() does: the note card names no
    # row, so one left behind reads as a refusal of whatever the next check
    # does. Without this the check is only safe because of where it sits in
    # main()'s call order, which is a fact about the caller.
    page.get_by_role(
        "button",
        name=f"Agregar subcategoría en «{SEEDED_CATEGORY}»",
        exact=True,
    ).first.click()
    page.wait_for_timeout(300)
    page.locator(CAPAS_INPUT).press("Escape")
    page.wait_for_timeout(500)


OMNIBOX_ITEM = ".territorio-omnibox__item"
# Every row the arrows go through: the records, and what asks or answers under OpenStreetMap.
OMNIBOX_OPTION = '.territorio-omnibox__dropdown [role="option"]'
# Whether a row is inside the part of the list that shows.
OMNIBOX_IN_VIEW = """(row) => {
    const [at, list] = [row, row.closest('[role=listbox]')].map((part) => part.getBoundingClientRect())
    return at.top >= list.top - 1 && at.bottom <= list.bottom + 1
}"""


def _omnibox_pick(page, typed, title):
    """Type into the search box the way a person does, and click the row titled `title`.

    Typed key by key, because the box must hand back what was typed: bound to a
    value that lags the keystroke, it re-rendered with the old text and ate
    characters. Returns the rows it offered, so the caller can say what was there.
    """
    box = page.locator(SEARCH)
    box.fill("")
    box.press_sequentially(typed, delay=40)
    shown = box.input_value()
    page.wait_for_timeout(400)
    rows = page.locator(OMNIBOX_ITEM)
    titles = [
        row.locator(".territorio-omnibox__item-title").inner_text().strip()
        for row in rows.all()
    ]
    if shown != typed:
        return titles, f"typed {typed!r} but the box shows {shown!r}"
    row = rows.filter(
        has=page.locator(".territorio-omnibox__item-title", has_text=title)
    )
    if row.count() == 0:
        return titles, f"no row titled {title!r}"
    try:
        row.first.click(timeout=5_000)
    except PlaywrightTimeout:
        return titles, f"the row {title!r} is there but cannot be clicked"
    page.wait_for_timeout(1200)
    return titles, None


# Two of the sizes at which spec #303 has the map's controls never cover each other.
LAYOUT_SIZES = ((1440, 900), (1280, 800))

# The third, a phone's (#324), where the map's controls are these, the credit among them.
PHONE = {"width": 390, "height": 844}
# The map's corner controls, which a hint bar never covers (#427).
CORNER_CONTROLS = (".leaflet-control-zoom", ".territorio-locate", LAYERS_BUTTON)
PHONE_PARTS = (
    ".territorio-omnibox",
    ".territorio-topbar > .action-item",
    ".territorio-topbar__actions > .action-item",
    ".territorio-measure",
    *CORNER_CONTROLS,
    ".leaflet-control-attribution",
)
# What a finger presses on a phone's map, each at least FINGER px each way (#324).
PHONE_BUTTONS = (
    ":is(.territorio-topbar, .leaflet-control-container, .app-sidebar-header)"
    " :is(button, [role=button], summary)"
)
FINGER = 44
# The phone sizes a hint bar (placing, drawing, measuring) fits (#425).
BAR_SIZES = (PHONE, {"width": 320, "height": 568})

# The texts of the labels among a locator's elements that their own box cuts off.
CUT_LABELS = (
    "(labels) => labels.filter((s) => s.scrollWidth > s.clientWidth)"
    ".map((s) => s.textContent.trim())"
)

# On screen in every view: the navigation and its toggle.
SHARED_PARTS = (".territorio-navigation", ".app-navigation-toggle")

# What each view puts on screen beside SHARED_PARTS.
LAYOUT_PARTS = {
    "Mapa": (".territorio-omnibox", LAYERS_BUTTON, ".territorio-measure"),
    "Tabla": (".territorio-fullscreen-view",),
    "Análisis": (".territorio-fullscreen-view",),
}

# The controls inside a view's own part, which fit beside each other too (#326):
# Análisis's two filters in sight and «Más filtros», then the three behind it (#474).
FILTER_GRID = ".territorio-analisis__filter-grid"
ANALYSIS_FILTERS = tuple(f"{FILTER_GRID} > :nth-child({n})" for n in (1, 2, 3))
MORE_FILTERS = tuple(f"{FILTER_GRID}--more > :nth-child({n})" for n in (1, 2, 3))
LAYOUT_CONTROLS = {"Análisis": ANALYSIS_FILTERS}
# What the header of a view without the search box holds beside ☰ on a phone (#468).
PHONE_HEADERS = {
    "Tabla": (
        ".territorio-tabla__head h2",
        ".territorio-tabla__search",
        ".territorio-tabla__columns-toggle",
        TABLA_COUNT,
    ),
    "Análisis": (
        ".territorio-analisis__header h2",
        ".territorio-analisis__actions",
    ),
}


def _meet(one, two):
    """Whether two bounding boxes overlap; boxes that only touch do not."""
    return (
        one["x"] < two["x"] + two["width"]
        and two["x"] < one["x"] + one["width"]
        and one["y"] < two["y"] + two["height"]
        and two["y"] < one["y"] + one["height"]
    )


def _parts_fit(page, where, parts, failures):
    """Each of `parts` is wholly on screen and meets no other one; each failure
    starts with `where`."""
    size = page.viewport_size
    boxes = {}
    for selector in parts:
        part = page.locator(selector).first
        if not settles(page, part.is_visible, timeout=5_000):
            failures.append(f"{where}, {selector} is not on the page")
            continue
        box = boxes[selector] = part.bounding_box()
        if (
            min(box["x"], box["y"]) < 0
            or box["x"] + box["width"] > size["width"] + 1
            or box["y"] + box["height"] > size["height"] + 1
        ):
            failures.append(f"{where}, {selector} is cut off: {box}")
    for one, two in itertools.combinations(boxes, 2):
        if _meet(boxes[one], boxes[two]):
            failures.append(f"{where}, {one} overlaps {two}")


def _within(inner, outer):
    """Whether one bounding box lies wholly inside another."""
    return (
        outer["x"] <= inner["x"]
        and inner["x"] + inner["width"] <= outer["x"] + outer["width"]
        and outer["y"] <= inner["y"]
        and inner["y"] + inner["height"] <= outer["y"] + outer["height"]
    )


def _phone_fits(page, where, failures):
    """#324: each of PHONE_PARTS is wholly on screen and meets no other one, and
    each of PHONE_BUTTONS on screen is at least FINGER px each way. Measured once ☰
    shows, which the app draws with the rest of the phone's layout."""
    if not settles(page, page.locator(MENU).is_visible, timeout=5_000):
        failures.append(f"{where}, {MENU} is not on screen")
    _parts_fit(page, where, PHONE_PARTS, failures)
    buttons = page.locator(PHONE_BUTTONS).evaluate_all(
        """(buttons) => buttons.filter((button) => button.checkVisibility()).map((button) => {
            const box = button.getBoundingClientRect()
            return [button.getAttribute('aria-label') || button.textContent.trim(), box.width, box.height]
        })"""
    )
    if not buttons:
        failures.append(f"{where}, {PHONE_BUTTONS} matches no button on screen")
    small = [button for button in buttons if min(button[1], button[2]) < FINGER]
    if small:
        failures.append(f"{where}, buttons under {FINGER} px: {small}")


def _bar_fits(page, bar, failures):
    """#425: at each of BAR_SIZES the hint bar `bar` is wholly on screen and clear of
    CORNER_CONTROLS (#427), no label of its buttons is cut off, and «Cancelar» takes a
    press. The page's size goes back after."""
    shown = page.viewport_size
    for size in BAR_SIZES:
        page.set_viewport_size(size)
        where = f"at {size['width']}x{size['height']}"
        if not settles(page, page.locator(MENU).is_visible, timeout=5_000):
            failures.append(f"{where}, {MENU} is not on screen (#425)")
        _parts_fit(page, where, (bar, *CORNER_CONTROLS), failures)
        labels = page.locator(f"{bar} .button-vue__text")
        if not labels.count():
            failures.append(f"{where}, {bar} has no button label (#425)")
        clipped = labels.evaluate_all(CUT_LABELS)
        if clipped:
            failures.append(f"{where}, {bar} cuts off {clipped} (#425)")
        cancelar = page.locator(bar).get_by_role("button", name="Cancelar", exact=True)
        try:
            # A trial waits until the button would take the click, and does not click.
            cancelar.click(trial=True, timeout=5_000)
        except PlaywrightTimeout:
            failures.append(f"{where}, «Cancelar» in {bar} takes no press (#425)")
    page.set_viewport_size(shown)


def _a_bottom_sheet(page, selector, where, failures):
    """#324: `selector` comes to span the map's width along its foot, below the map's
    middle, once it has slid in."""
    canvas, sheet = page.locator('[data-testid="map-canvas"]'), page.locator(selector)

    def along_the_foot():
        map_box, box = canvas.bounding_box(), sheet.bounding_box()
        return box is not None and (
            abs(box["x"] - map_box["x"]) <= 1
            and abs(box["width"] - map_box["width"]) <= 1
            and abs(box["y"] + box["height"] - map_box["y"] - map_box["height"]) <= 1
            and box["y"] >= map_box["y"] + map_box["height"] / 2 - 1
        )

    if not settles(page, along_the_foot, timeout=5_000):
        failures.append(
            f"{where}, {selector} is no bottom sheet: {sheet.bounding_box()} on {canvas.bounding_box()}"
        )

    # Open, the sheet covers the map's foot, which is where OpenStreetMap's credit
    # lives on a wide screen: nothing hides the credit (ADR-0021), not even the
    # sheet, so the two must not meet — the fit row that runs at rest cannot see it.
    credit = page.locator(".leaflet-control-attribution")
    credit_box, sheet_box = credit.bounding_box(), sheet.bounding_box()
    if credit_box is None or sheet_box is None or _meet(credit_box, sheet_box):
        failures.append(
            f"{where}, the sheet covers OpenStreetMap's credit: {credit_box} on {sheet_box}"
        )


def _phone_view(page, view, failures):
    """On a phone, pick `view` in the navigation, opened from the ☰ of the view on
    screen; the pick closes it over the view (#324)."""
    closed = page.locator(NAVIGATION_CLOSED)
    link = page.locator(PANE_LINKS, has_text=view)
    if closed.count() == 1:
        page.locator(MENU).click()
        if not settles(
            page,
            lambda: (
                closed.count() == 0 and _on_top(page, PANE_LINKS, link.bounding_box())
            ),
        ):
            failures.append(f"☰ did not open the navigation to pick «{view}» (#468)")
    link.click()
    shown = {"Tabla": TABLA, "Análisis": ".territorio-analisis"}.get(
        view, '[data-testid="map-canvas"]'
    )
    if not settles(
        page,
        lambda: closed.count() == 1 and page.locator(shown).first.is_visible(),
    ):
        failures.append(
            f"at 390x844 «{view}» in the navigation left it over the view (#324)"
        )


def _on_top(page, selector, box):
    """Whether what `selector` matches is what a press on the middle of `box` meets."""
    return page.evaluate(
        "([selector, x, y]) => !!document.elementFromPoint(x, y)?.closest(selector)",
        [selector, box["x"] + box["width"] / 2, box["y"] + box["height"] / 2],
    )


def _on_a_phone(page, place, failures):
    """#324 at PHONE: the map shows first; ☰ opens the navigation from every view (#468);
    a view or a row picked there closes it; a record opened from its row or its pin is a
    bottom sheet; the controls fit PHONE_PARTS and FINGER; and a tap on the map adds a Place.

    Loaded at that size, since the navigation picks its open state as the page loads.
    The page goes back to 1400x900 and reloads after, whatever failed.
    """
    page.set_viewport_size(PHONE)
    _reload_map(page)
    try:
        canvas = page.locator('[data-testid="map-canvas"]')
        menu, sidebar = page.locator(MENU), page.locator(SIDEBAR)

        def closed():
            return page.locator(NAVIGATION_CLOSED).count() == 1

        middle = {"x": 0, "y": 0, **PHONE}
        if not settles(
            page,
            lambda: closed() and _on_top(page, '[data-testid="map-canvas"]', middle),
        ):
            failures.append(
                "at 390x844 the page opens with something over the map (#324)"
            )
        if (
            menu.count() != 1
            or not _within(
                menu.bounding_box(), page.locator(".territorio-omnibox").bounding_box()
            )
            or page.locator(".app-navigation-toggle").is_visible()
        ):
            failures.append(
                "at 390x844 ☰ is not in the search box, or the navigation's own toggle shows (#324)"
            )
            return
        _phone_fits(page, "at 390x844 on Mapa", failures)
        # Locate and «Capas» in the map's bottom right, Leaflet's 10 px from its edge.
        map_box = canvas.bounding_box()
        for corner in (".territorio-locate", LAYERS_BUTTON):
            box = page.locator(corner).bounding_box()
            if (
                box["y"] < map_box["y"] + map_box["height"] / 2
                or map_box["x"] + map_box["width"] - box["x"] - box["width"] > 12
            ):
                failures.append(
                    f"at 390x844 {corner} is not at the map's bottom right: {box} (#324)"
                )

        for view, header in PHONE_HEADERS.items():
            _phone_view(page, view, failures)
            _parts_fit(page, f"at 390x844 on {view}", (MENU, *header), failures)
            box = menu.bounding_box()
            if min(box["width"], box["height"]) < FINGER:
                failures.append(f"at 390x844 on {view}, ☰ is under {FINGER} px: {box}")
        _phone_view(page, "Mapa", failures)

        # Zoomed out while the navigation is closed: a click outside it closes it on a phone.
        stored = registry_feature(page, place)
        if stored is None or not bring_into_the_list(page, place):
            failures.append(f"at 390x844 the list never held {place!r} (#324)")
            return
        menu.click()
        row = rows_holding(page, place).first
        # Pressed while the navigation slides in, only the row's edge is on screen, which is
        # outside its link, and no record opens (#435).
        settles(page, lambda: row.bounding_box()["x"] >= 0)
        row.click()
        if not settles(
            page,
            lambda: (
                closed() and sidebar.get_by_text(stored["name"], exact=True).count() > 0
            ),
        ):
            failures.append(
                f"at 390x844 a row of {place!r} did not close the navigation on its record (#324)"
            )
        _a_bottom_sheet(page, SIDEBAR, "at 390x844 with a record open", failures)

        # The record's pin, where the Registry has it, opens the same sheet (#470).
        page.locator(SIDEBAR_CLOSE).click()
        settles(page, lambda: sidebar.count() == 0, timeout=5_000)
        if not page.evaluate(LEAFLET_MAP_FINDER):
            failures.append(
                "at 390x844 the check could not reach the page's Leaflet map"
            )
            return
        lon, lat = stored["geometry"]["coordinates"]

        def pin():
            """Where the Registry has the record, in the map's own pixels."""
            return page.evaluate(
                "([lat, lon]) => { const p = window.__territorioMap.latLngToContainerPoint([lat, lon]);"
                " return {x: p.x, y: p.y} }",
                [lat, lon],
            )

        def tap_the_pin():
            canvas.click(position=pin())
            return settles(page, lambda: card_names(page, stored["name"]))

        if not tap_the_pin():
            failures.append(
                f"at 390x844 a tap on {place!r}'s pin opened no card (#470)"
            )
            return
        _a_bottom_sheet(page, SIDEBAR, "at 390x844 with a pin's card open", failures)
        _phone_fits(page, "at 390x844 with a pin's card open", failures)
        for label in ("Editar", "Mover", "Retirar"):
            button = sidebar.get_by_role("button", name=label, exact=True)
            try:
                # A trial scrolls and waits until the button would take the tap, and does not tap.
                button.click(trial=True, timeout=5_000)
            except PlaywrightTimeout:
                failures.append(f"at 390x844 «{label}» on the card takes no tap (#470)")
                continue
            if not _within(button.bounding_box(), {"x": 0, "y": 0, **PHONE}):
                failures.append(f"at 390x844 «{label}» is off the screen (#470)")
        covered = sidebar.bounding_box()
        page.locator(SIDEBAR_CLOSE).click()
        if not settles(
            page,
            lambda: (
                sidebar.count() == 0
                and _on_top(page, '[data-testid="map-canvas"]', covered)
            ),
            timeout=5_000,
        ):
            failures.append(
                "at 390x844 closing the card did not give the map back (#470)"
            )

        # «Mover» gives the map back too: the pin may lie under the sheet.
        tap_the_pin()
        sidebar.get_by_role("button", name="Mover", exact=True).click()
        if not settles(
            page,
            lambda: sidebar.count() == 0 and page.locator(MOVING_PIN).count() == 1,
            timeout=5_000,
        ):
            failures.append(
                "at 390x844 «Mover» left the card over the map, or no pin to drag (#470)"
            )
        page.keyboard.press("Escape")

        _a_place_by_tap(page, canvas, failures)
    finally:
        dismiss(page)
        page.set_viewport_size({"width": 1400, "height": 900})
        _reload_map(page)


def _a_place_by_tap(page, canvas, failures):
    """#324: «Agregar ▾» → «Lugar», a tap on the map between the topbar and the form's
    sheet, and «Guardar» store the Place where Leaflet puts the tapped spot. The placing
    bar fits a phone meanwhile (#425). «Deshacer» then retires it, so it leaves no live
    record to later checks."""
    name = f"Lugar tocado {RUN}"
    start_a_place(page)
    form_field(page, "Nombre").fill(name)
    _bar_fits(page, ".territorio-placing", failures)
    map_holds_still(page)
    top = page.locator(".territorio-topbar").bounding_box()
    sheet = page.locator(SIDEBAR).bounding_box()
    map_box = canvas.bounding_box()
    tap = (
        round(map_box["width"] / 2),
        round((top["y"] + top["height"] + sheet["y"]) / 2 - map_box["y"]),
    )
    if sheet["y"] - top["y"] - top["height"] < FINGER:
        failures.append(
            f"at 390x844 placing leaves no map to tap between {top} and {sheet} (#324)"
        )
        return
    lat, lon = _lat_lng_at(page, tap)
    canvas.click(position={"x": tap[0], "y": tap[1]})
    if not settles(page, lambda: page.locator(DRAFT_PIN).count() == 1, timeout=5_000):
        failures.append("at 390x844 a tap after «Agregar» → «Lugar» drew no pin (#324)")
        return
    save(page, failures, "the tapped Place")
    stored = registry_feature(page, name)
    if stored is None:
        failures.append(
            f"at 390x844 {name!r} is not in the Registry after «Guardar» (#324)"
        )
        return
    lon_stored, lat_stored = stored["geometry"]["coordinates"]
    if abs(lat_stored - lat) > 2e-5 or abs(lon_stored - lon) > 2e-5:
        failures.append(
            f"at 390x844 the Registry holds {name!r} at {(lat_stored, lon_stored)}, not at the tap's {(lat, lon)} (#324)"
        )
    with page.expect_response(lambda response: response.request.method == "DELETE"):
        page.get_by_role("button", name=UNDO).click()


def _esc_right_after_the_menu(page, failures):
    """#427: Esc pressed as soon as «Lugar» or «Línea» is chosen in «Agregar ▾», by mouse
    or by keyboard, leaves that map mode and creates nothing. With a mode on, Esc in the
    open menu closes the menu alone."""
    agregar = page.get_by_role("button", name="Agregar", exact=True)
    items = page.get_by_role("menuitem")
    item_in_focus = page.locator("[role=menuitem]:focus")
    placing = ".territorio-placing"

    def by_mouse(choice):
        _more(page, choice, menu="Agregar")

    def by_keyboard(choice):
        agregar.press("Enter")
        item_in_focus.wait_for()
        item = page.get_by_role("menuitem", name=choice, exact=True)
        # A trial waits until the menu has opened, as a person does, and does not click.
        item.click(trial=True)
        item.press("Enter")

    before = len(registry_features(page))
    # Read as the key arrives: a wait for the bar would let the menu finish closing.
    page.evaluate(
        """(bars) => window.addEventListener('keydown', () => {
            window.barAtKey = document.querySelector(bars) !== null
        }, { capture: true })""",
        f"{placing}, {DRAWING_BAR}",
    )
    # Several tries, since the key meets a menu that is still closing on some only.
    for choice, bar, way, choose in (
        ("Lugar", placing, "mouse", by_mouse),
        ("Lugar", placing, "keyboard", by_keyboard),
        ("Línea", DRAWING_BAR, "keyboard", by_keyboard),
    ) * 4:
        choose(choice)
        page.keyboard.press("Escape")
        if not page.evaluate("() => window.barAtKey"):
            failures.append(f"{bar} was not up as Esc followed «{choice}» (#427)")
        if not settles(
            page,
            lambda bar=bar: page.locator(f"{bar}, {SIDEBAR}").count() == 0,
            timeout=3_000,
        ):
            failures.append(
                f"Esc right after «{choice}» by {way} did not leave its map mode (#427)"
            )
            page.locator(bar).get_by_role("button", name="Cancelar").click()
        settles(page, lambda: items.count() == 0)
    if len(registry_features(page)) != before:
        failures.append("Esc right after «Agregar ▾» changed the Registry (#427)")

    start_a_place(page)
    agregar.click()
    item_in_focus.wait_for()
    page.keyboard.press("Escape")
    if not settles(page, lambda: items.count() == 0):
        failures.append("Esc left «Agregar ▾» open while placing (#427)")
    if page.locator(placing).count() == 0:
        failures.append("Esc in the open «Agregar ▾» left placing too (#427)")
    dismiss(page)


def _nothing_cut_off_or_overlapping(page, width, height, failures):
    """#310: at width x height, on each view, every part is on screen, no two
    parts overlap, and each navigation link shows its whole name."""
    page.set_viewport_size({"width": width, "height": height})
    at = f"at {width}x{height}"
    for view, own in LAYOUT_PARTS.items():
        page.locator(PANE_LINKS, has_text=view).click()
        _parts_fit(page, f"{at} on {view}", (*SHARED_PARTS, *own), failures)
        if view in LAYOUT_CONTROLS:
            _parts_fit(page, f"{at} on {view}", LAYOUT_CONTROLS[view], failures)
        # Beside the navigation's own toggle, shown above, ☰ is a phone's alone (#324).
        if page.locator(MENU).count():
            failures.append(
                f"{at} on {view}, {MENU} shows beside the navigation's toggle"
            )
        names = page.locator(PANE_NAMES)
        if not names.count():
            failures.append(f"{at} on {view}, {PANE_NAMES} matches nothing")
        clipped = names.evaluate_all(CUT_LABELS)
        if clipped:
            failures.append(f"{at} on {view}, the navigation cuts off {clipped}")


def _an_area_sticks_to_the_boundary_feature(page, line, failures):
    """#476: «Área» puts a point drawn 10 px off an imported Boundary feature on it.
    `line` is that feature, west to east: (latitude, west, east)."""
    latitude, west, east = line
    name = f"Área {REDESIGN}"
    dismiss(page)
    if not page.evaluate(LEAFLET_MAP_FINDER):
        failures.append("«Área»: the check could not reach the page's Leaflet map")
        return
    page.evaluate(
        "(centre) => window.__territorioMap.setView(centre, 17, {animate: false})",
        [latitude, (west + east) / 2],
    )
    start_drawing(page)
    boundary = page.locator(".territorio-map__boundary")
    if not settles(page, lambda: boundary.count() == 1):
        failures.append(f"drawing showed {boundary.count()} Boundary features, not 1")
    canvas = page.locator(".leaflet-container")
    x, y = canvas.evaluate("(map) => [map.clientWidth / 2, map.clientHeight / 2]")
    for dx, dy in ((-100, -10), (-100, -150), (100, -150)):
        canvas.click(position={"x": x + dx, "y": y + dy})
    draw_button(page, "Terminar").click()
    if not _file_the_drawing(page, name, "Salud · CESFAM", failures):
        return
    ring = _geometry(page, name).get("coordinates", [[]])[0]
    if len(ring) != 4 or abs(ring[0][1] - latitude) > 2e-6:
        failures.append(
            f"a point 10 px off a Boundary feature was not stored on it: {ring!r}"
        )
    sidebar_retire(page).click()
    if not settles(page, lambda: retired(page, name) is True):
        failures.append(f"{name!r} was left live for the later counts")
    dismiss(page)


def the_redesigned_controls_work(page, errors, failures):
    """The topbar of the Google-Maps layout, driven the way a person drives it.

    Why this exists: the redesign (#171) wired App.vue to events and props its
    children never declared. Vue drops both silently, so the search box, the
    view tabs, the draw button and the taxonomy drawer all did nothing, and every other check here still passed, because they measure the
    layout that was replaced. tests/js/appWiring.test.js now fails the build on
    that mismatch; this measures what it cannot — that each control, once
    wired, does the thing.

    The records are seeded through occ, named for the run, and sited away from
    anything else: a Place, a Polygon, and a Boundary feature, which the box never
    offers and a drawing sticks to (#476). Where the map went is read off Leaflet
    (VIEW_RECORDER), not off the control.
    """
    # The Boundary feature's whole name is in the other two, so typing it finds those alone.
    street = f"Rediseño {REDESIGN}"
    place, polygon = f"Cesfam {street}", f"Colegio {street}"
    point = (-33.70, -70.70)  # latitude, longitude
    line = (-33.90, -70.60, -70.59)  # latitude, west, east
    square = _a_boundary_box(-33.80, -70.80)
    seeded = (
        _imported(
            place,
            "salud",
            "cesfam",
            {"type": "Point", "coordinates": [point[1], point[0]]},
        ),
        _imported(polygon, "educacion", "colegio", square),
        import_dataset(
            json.dumps(
                {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "properties": {
                                "id": f"rediseno-{REDESIGN}",
                                "name": street,
                            },
                            "geometry": {
                                "type": "LineString",
                                "coordinates": [[line[1], line[0]], [line[2], line[0]]],
                            },
                        }
                    ],
                }
            ),
            f"rediseno-{REDESIGN}",
            boundary=True,
        ),
    )
    if not all(seeded):
        failures.append(
            "the redesign check could not import its Place, Polygon and Boundary feature through occ"
        )
        return

    _reload_map(page)
    page.wait_for_selector(SEARCH, timeout=10_000)
    if not page.evaluate(VIEW_RECORDER):
        failures.append(
            "the page has no window.L, so nothing could read where the search took the map"
        )
        return

    # A taxonomy drawer that is "closed" but mounted covers the whole screen.
    if page.locator(".territorio-taxonomy-drawer").count() != 0:
        failures.append("the taxonomy drawer is on the page before anyone opened it")

    # --- the search box: an asset and a polygon ---
    # First by the keyboard, because that is where #213 bit: the arrows move a
    # highlight that focus never follows — it stays in the input — so what a
    # screen reader hears about the rows is aria-activedescendant, and Enter was
    # taking a row the person never heard named. Three arrows land on the
    # second row, one comes back, and the pointer must follow and be named well.
    box = page.locator(SEARCH)
    box.click()
    box.press_sequentially(street, delay=40)
    page.wait_for_timeout(400)
    named = box.get_attribute("aria-activedescendant")
    if named is not None:
        failures.append(
            f"before any arrow, aria-activedescendant already names {named!r}"
        )
    box.press("ArrowDown")
    box.press("ArrowDown")
    named = box.get_attribute("aria-activedescendant")
    list_id = page.locator(".territorio-omnibox__dropdown").get_attribute("id")
    if box.get_attribute("aria-controls") != list_id:
        failures.append(
            f"the input's aria-controls is {box.get_attribute('aria-controls')!r}, "
            f"not the list's id {list_id!r}"
        )
    highlighted = page.locator(".territorio-omnibox__item--highlighted")
    if named is None:
        failures.append(
            "ArrowDown highlighted a row a screen reader is never told about"
        )
    elif highlighted.count() != 1:
        failures.append(f"{highlighted.count()} rows are highlighted, not one")
    elif highlighted.first.get_attribute("id") != named:
        failures.append(
            f"aria-activedescendant names {named!r}, not the highlighted row"
        )
    box.press("ArrowUp")
    up = box.get_attribute("aria-activedescendant")
    if named is not None and up == named:
        failures.append(f"ArrowUp did not move aria-activedescendant, still {up!r}")
    box.press("Escape")

    titles, problem = _omnibox_pick(page, street, place)
    if problem:
        failures.append(f"Omnibox, picking the Place: {problem} (rows: {titles})")
    elif sorted(titles) != [place, polygon]:
        failures.append(
            f"typing the Boundary feature's name offered {titles}, not the Place and the Polygon alone (#476)"
        )
    else:
        view = _last_view(page)
        lat, lon = _centre(view) if view else (None, None)
        if view is None or abs(lat - point[0]) > 0.005 or abs(lon - point[1]) > 0.005:
            failures.append(f"picking the Place left the map on {view}, not on {point}")
        if not page.locator(SIDEBAR).get_by_text(place).first.is_visible():
            failures.append("picking the Place did not open its record in the sidebar")

    # An opened record closes from the sidebar.
    close = page.locator(SIDEBAR_CLOSE)
    if close.count() == 0:
        failures.append("an opened record has no close button in the sidebar")
    else:
        close.click()
        if not settles(page, lambda: page.locator(SIDEBAR).count() == 0, timeout=5_000):
            failures.append("the sidebar's close button left the record open")

    _, problem = _omnibox_pick(page, polygon, polygon)
    view = _last_view(page)
    if problem:
        failures.append(f"Omnibox, picking the Polygon: {problem}")
    elif view is None or not (
        view["south"] <= -33.80
        and view["north"] >= -33.79
        and view["west"] <= -70.80
        and view["east"] >= -70.79
    ):
        failures.append(
            f"picking the Polygon left the map on {view}, which does not hold {square['coordinates'][0]}"
        )

    # Focus stays in the box while the arrows move the highlight, so a screen reader hears
    # the highlighted row only through the box's aria-activedescendant (#213). Down, Up,
    # Down, Down wraps backward and then forward whatever the number of rows.
    box = page.locator(SEARCH)
    box.fill("")
    box.press_sequentially(street, delay=40)
    if not settles(page, lambda: page.locator(OMNIBOX_ITEM).count() >= 2):
        failures.append(
            f"typing {street!r} offered {page.locator(OMNIBOX_ITEM).count()} rows, "
            "so what a screen reader is told went unchecked"
        )
    else:
        total = page.locator(OMNIBOX_OPTION).count()

        def announced():
            return page.evaluate(
                """([input, item]) => {
                const box = document.querySelector(input)
                const rows = [...document.querySelectorAll(item)]
                const id = box.getAttribute('aria-activedescendant')
                const option = id && document.getElementById(id)
                const controls = box.getAttribute('aria-controls')
                const list = controls && document.getElementById(controls)
                return {
                    id,
                    option: option ? {role: option.getAttribute('role'),
                                      selected: option.getAttribute('aria-selected'),
                                      row: rows.indexOf(option)} : null,
                    highlighted: rows.findIndex((row) => row.matches('.territorio-omnibox__item--highlighted')),
                    list: list ? {role: list.getAttribute('role'), name: list.getAttribute('aria-label')} : null,
                }
            }""",
                [SEARCH, OMNIBOX_OPTION],
            )

        if announced()["id"] is not None:
            failures.append(
                f"with no row highlighted the search box names {announced()['id']!r} as active"
            )

        heard, row = [], -1
        for key, delta in (
            ("ArrowDown", 1),
            ("ArrowUp", -1),
            ("ArrowDown", 1),
            ("ArrowDown", 1),
        ):
            box.press(key)
            row = (row + delta + total) % total
            settles(
                page,
                lambda expected=row: announced()["highlighted"] == expected,
                timeout=2_000,
            )
            state = announced()
            if state["highlighted"] != row or state["option"] != {
                "role": "option",
                "selected": "true",
                "row": row,
            }:
                heard.append(
                    f"{key} to row {row + 1} of {total}: row {state['highlighted'] + 1} is highlighted "
                    f"and aria-activedescendant {state['id']!r} names {state['option']}"
                )
        if heard:
            failures.append(
                f"the search box does not announce the highlighted row: {'; '.join(heard)}"
            )

        listbox = announced()["list"]
        if (
            not listbox
            or listbox["role"] != "listbox"
            or not (listbox["name"] or "").strip()
        ):
            failures.append(
                f"the search box's aria-controls names no named listbox: {listbox}"
            )

        chosen = highlighted.locator(".territorio-omnibox__item-title").inner_text()
        box.press("Enter")
        if not settles(
            page, lambda: page.locator(OMNIBOX_ITEM).count() == 0, timeout=5_000
        ):
            failures.append("Enter on a highlighted row did not close the list")
        elif announced()["id"] is not None:
            failures.append(
                f"with the list closed the search box still names {announced()['id']!r} as active"
            )
        opened = page.locator(SIDEBAR).get_by_text(chosen.strip()).first
        if not settles(page, opened.is_visible, timeout=5_000):
            failures.append(f"Enter on the row {chosen!r} did not open its record")

    _an_area_sticks_to_the_boundary_feature(page, line, failures)

    # --- the navigation's views (#310) ---
    # Mapa · Tabla · Análisis from the navigation, and no Índice anywhere. The
    # links are `href="#"`: a click that let the browser follow one would write
    # the address bar, so the address is read after each.
    page.locator(SEARCH).fill("")
    address = page.evaluate("() => location.href")
    views = {
        "Tabla": TABLA,
        "Análisis": ".territorio-fullscreen-view--analysis",
        "Mapa": '[data-testid="map-canvas"]',
    }
    for name, shown in views.items():
        page.locator(PANE_LINKS, has_text=name).click()
        if not settles(
            page,
            lambda shown=shown: page.locator(shown).first.is_visible(),
            timeout=5_000,
        ):
            failures.append(f"«{name}» in the navigation did not bring up {shown}")
        selected = page.locator(PANE_ACTIVE).inner_text().strip()
        if selected != name:
            failures.append(
                f"after clicking «{name}» the navigation marks «{selected}»"
            )
        if page.evaluate("() => location.href") != address:
            failures.append(f"«{name}» in the navigation changed the address bar")
    if page.get_by_text("Índice").count():
        failures.append("«Índice» is still on the page")
    for width, height in LAYOUT_SIZES:
        _nothing_cut_off_or_overlapping(page, width, height, failures)
    page.set_viewport_size({"width": 1400, "height": 900})

    # Tabla holds the live Features, and a row click shows that Feature on the map,
    # read off Leaflet and the Registry.
    dismiss(page)
    page.locator(PANE_LINKS, has_text="Tabla").click()
    stored = registry_feature(page, place)
    row = page.locator(f"{TABLA} tbody tr").filter(has_text=place)
    if not settles(page, lambda: row.count() == 1, timeout=5_000):
        failures.append(f"the Tabla drew {row.count()} rows for {place!r}, not one")
    elif stored is None:
        failures.append(f"the Registry does not hold {place!r}")
    else:
        lon, lat = stored["geometry"]["coordinates"]

        def on_place():
            view = _last_view(page)
            if view is None:
                return False
            centre = _centre(view)
            return abs(centre[0] - lat) <= 0.005 and abs(centre[1] - lon) <= 0.005

        if on_place():
            failures.append(
                f"the map already showed {place!r}, so a row click proves nothing"
            )
        row.click()
        if not settles(page, on_place, timeout=6_000):
            failures.append(
                f"a Tabla row click left the map on {_last_view(page)}, not on {place!r}"
            )

    # --- «Capas» ---
    # On a fresh page: an open record keeps its handles, and they are no pin.
    _reload_map(page)
    page.wait_for_selector(LAYERS_BUTTON, timeout=10_000)
    corner = page.locator(".leaflet-top.leaflet-right > .leaflet-control").evaluate_all(
        "(controls) => controls.map((control) => control.className)"
    )
    order = [
        next((i for i, name in enumerate(corner) if part in name), -1)
        for part in (
            "leaflet-control-zoom",
            "territorio-locate",
            "territorio-capas-control",
        )
    ]
    if -1 in order or order != sorted(order):
        failures.append(
            f"«Capas» is not under zoom and locate at the top right: {corner}"
        )
    # Its pin alone in view, unclustered and not open, so hiding Salud takes one away.
    titles, problem = _omnibox_pick(page, place, place)
    if problem:
        failures.append(
            f"{place!r} could not be reached for «Capas»: {problem} (offered {titles})"
        )
    dismiss(page)
    pins = f"{MARKERS}:not(.marker-icon)"
    if not settles(page, lambda: page.locator(pins).count() > 0, timeout=5_000):
        failures.append(f"no pin in view around {place!r} to hide through «Capas»")
    before = page.locator(pins).count()
    page.locator(LAYERS_BUTTON).click()
    panel = page.locator(LAYERS_PANEL)
    if not settles(page, panel.is_visible, timeout=5_000):
        failures.append("«Capas» did not open its panel")
    else:
        rows = panel.locator(".checkbox-radio-switch").all_inner_texts()
        health = _served_category(page, "salud") or {}
        salud = health.get("label", "Salud")
        at = {
            label: next((i for i, row in enumerate(rows) if row.startswith(label)), -1)
            for label in ("Sector", salud)
        }
        # The divisions, in the taxonomy's own labels, then the Categories at the bottom.
        if -1 in at.values() or at[salud] < at["Sector"] or "CESFAM" in " ".join(rows):
            failures.append(
                f"«Capas» should list the divisions, then the Categories: {rows}"
            )
        # Each count against the Registry's live records, read apart from the screen.
        live = [f for f in registry_features(page) if not f.get("retired")]
        division = _served_category(page, "division_territorial") or {}
        filed_under = {
            salud: {sub["id"] for sub in health.get("subcategories", [])},
            "Sector": {
                sub["id"]
                for sub in division.get("subcategories", [])
                if sub["label"] == "Sector"
            },
        }
        for label, ids in filed_under.items():
            expected = sum(1 for f in live if f.get("subcategoryId") in ids)
            count = layer_row(page, label).locator(".territorio-capas-control__count")
            shown = (count.text_content() or "").strip()
            if shown != str(expected):
                failures.append(
                    f"«{label}» in «Capas» shows {shown!r}, not the Registry's {expected}"
                )
        click_layer(page, salud)
        if not settles(
            page, lambda: page.locator(pins).count() < before, timeout=5_000
        ):
            failures.append(f"turning «{salud}» off left its pins on the map")
        click_layer(page, salud)
        if not settles(
            page, lambda: page.locator(pins).count() == before, timeout=5_000
        ):
            failures.append(f"turning «{salud}» on did not bring its pins back")

        # --- «Editar categorías» ---
        panel.get_by_role("button", name="Editar categorías").click()
        drawer = page.locator(".territorio-taxonomy-drawer")
        if not settles(
            page,
            lambda: drawer.locator(".territorio-capas").count() == 1,
            timeout=5_000,
        ):
            failures.append("«Editar categorías» did not open the taxonomy editor")
        else:
            # What the map shows is toggled in «Capas» only: the editor has no toggle of its own.
            toggles = drawer.locator('input[type="checkbox"]').count()
            if toggles != 0:
                failures.append(
                    f"the taxonomy editor still has toggles: {toggles} checkboxes"
                )
            drawer.get_by_role("button", name="Cerrar").click()
            if not settles(page, lambda: drawer.count() == 0, timeout=5_000):
                failures.append("the taxonomy drawer did not close")

    # --- «Agregar ▾» → «Área» ---
    start_drawing(page)
    draw_button(page, "Cancelar").click()
    if not settles(page, lambda: not drawing(page)):
        failures.append("«Cancelar» did not leave drawing mode")

    page.screenshot(path=str(SHOTS / "redesign.png"), full_page=False)
    _on_a_phone(page, place, failures)


# A theme no Nextcloud ships, laid over the app's own light palette: a map control that
# wears these values took them from the theme's variables, not from literals of its own.
STAND_IN_THEME = {
    "--color-main-background": "rgb(255, 248, 231)",
    "--color-main-text": "rgb(61, 12, 41)",
    "--color-primary-element-light": "rgb(214, 240, 200)",
    "--color-primary-element-light-text": "rgb(20, 70, 10)",
    "--color-error": "rgb(170, 20, 60)",
    "--default-font-size": "17px",
    "--font-size-small": "11px",
}


def the_map_has_one_search_box_and_a_more_menu(page, failures):
    """One search box on the map, and «Más ⋯» opens the Importar and Exportar dialogs and
    the «Imprimir» form (#311). Tabla and Análisis have none of Mapa's own controls (#468).

    Counted inside the app: Nextcloud's header has a "Buscar contactos" field of its own,
    and each NcSelect's combobox input, inside its `.vs__search` field, is a search input too.
    """
    _pane(page, "Mapa")
    boxes = '.territorio-light-theme input[type="search"]:visible'
    count = page.locator(boxes).evaluate_all(
        "(inputs) => inputs.filter((input) => !input.closest('.vs__search')).length"
    )
    if count != 1:
        failures.append(
            f"{count} boxes outside an NcSelect match {boxes!r} on the map, not one"
        )
    mapa_alone = {
        "the search box": page.locator(SEARCH),
        **{
            f"«{name}»": page.get_by_role("button", name=name, exact=True)
            for name in ("Más", "Agregar", "Medir")
        },
        "Ordenar and Sector": page.locator(".territorio-list__sort-bar"),
        "«En esta vista»": page.get_by_text("En esta vista"),
    }

    def on_screen():
        return [name for name, part in mapa_alone.items() if part.first.is_visible()]

    for view, shown in (("Tabla", TABLA), ("Análisis", ".territorio-analisis")):
        _pane(page, view)
        page.locator(shown).wait_for(timeout=10_000)
        if on_screen():
            failures.append(f"{view} shows Mapa's own {on_screen()} (#468)")
    _pane(page, "Mapa")
    if not settles(page, lambda: len(on_screen()) == len(mapa_alone), timeout=5_000):
        failures.append(f"back on Mapa only {on_screen()} are on screen (#468)")

    for action, name in (("Importar", "Importar y deshacer"), ("Exportar", "Exportar")):
        try:
            _more(page, action)
        except PlaywrightTimeout:
            failures.append(
                f"«Más ⋯» → {action}: no «Más» button or no {action} entry to click"
            )
            continue
        dialog = page.get_by_role("dialog", name=name)
        try:
            dialog.wait_for(timeout=10_000)
        except PlaywrightTimeout:
            failures.append(f"«Más ⋯» → {action} opened no dialog named {name!r}")
            continue
        page.keyboard.press("Escape")
        dialog.wait_for(state="hidden", timeout=10_000)
    _more(page, "Imprimir")
    form = page.locator(SIDEBAR).get_by_role("button", name="Imprimir", exact=True)
    if not settles(page, lambda: form.count() == 1, timeout=5_000):
        failures.append("«Más ⋯» → Imprimir opened no form")
    dismiss(page)


def typing_on_the_map_narrows_nothing(page, failures):
    """#468: with text typed in Mapa's search box, the list and the pins stay as they
    were, the Tabla holds every live record the Registry serves, and Exportar carries
    them all, naming no search in what it sends to the Export log."""
    live = [f for f in registry_features(page) if not f["retired"]]
    before = _list_and_pins(page)
    typed = f"Cesfam Rediseño {REDESIGN}"
    page.locator(SEARCH).fill(typed)
    # The box has taken the text once it offers the record that holds it.
    if not settles(page, lambda: page.locator(OMNIBOX_ITEM).count() > 0):
        failures.append(f"typing {typed!r} did not offer its record")
    if len(live) < 2:
        failures.append(f"{len(live)} live records cannot show a narrowing")

    _pane(page, "Tabla")
    served = _live_names(page)
    if not settles(page, lambda: _tabla_names(page) == served, timeout=5_000):
        failures.append(
            f"with {typed!r} typed on Mapa the Tabla drew {len(_tabla_names(page))} rows, "
            f"the Registry serves {len(served)}"
        )
    _pane(page, "Mapa")
    if not settles(page, lambda: _list_and_pins(page) == before, timeout=5_000):
        failures.append(
            f"typing {typed!r} moved the list's rows and the map's pins from {before} "
            f"to {_list_and_pins(page)}"
        )

    written, scope = _exported(page)
    if len(written) != len(live):
        failures.append(
            f"with {typed!r} typed the export carried {len(written)} records, not {len(live)}"
        )
    if scope != "todo el Registro":
        failures.append(f"with {typed!r} typed the Export log is told {scope!r}")
    page.locator(SEARCH).fill("")


def _exported(page):
    """What Mapa's «Más» → Exportar carries: the file's records and the scope the Export
    log is told."""
    _more(page, "Exportar")
    dialog = page.get_by_role("dialog", name="Exportar")
    with (
        page.expect_request("**/apps/territorio/export") as sent,
        page.expect_download(timeout=20_000) as download,
    ):
        dialog.get_by_role("button", name="Exportar", exact=True).click()
    written = json.loads(Path(download.value.path()).read_text())["features"]
    page.keyboard.press("Escape")
    dialog.wait_for(state="hidden", timeout=10_000)
    return written, sent.value.post_data_json["scope"]


OSM_SEARCH_URL = "**/apps/territorio/osm-search"
PLACE_SEARCH_URL = "**/apps/territorio/place-search"
WHOLE_STREET_URL = "**/apps/territorio/place-search/street"
# The mark of an OpenStreetMap street gone to.
FOUND_STREET = ".territorio-found-street"
# The titles of `_osm_rows`: a house number with no name goes by its address.
OSM_TITLES = ["Farmacia Popular", "Avenida Ramón Picarte", "General Lagos 1107"]


def _osm_titles(group):
    """The titles listed in one of the search box's groups."""
    return group.locator(".territorio-omnibox__item-title").all_inner_texts()


def _osm_lists(page, titles, when, failures):
    """Wait until the rows under «© OpenStreetMap» are titled `titles`."""
    osm = page.locator(".territorio-omnibox__osm")
    if not settles(page, lambda: _osm_titles(osm) == titles, timeout=5_000):
        failures.append(f"{when} listed {_osm_titles(osm)}, not {titles}")


def _subcategory_ids(page):
    """Each Subcategory's id, by its Category's slug and its own."""
    return {
        (category["slug"], subcategory["slug"]): subcategory["id"]
        for category in _served_taxonomy(page)
        for subcategory in category["subcategories"]
    }


# Three results of tests/fixtures/osm-valdivia.json (© OpenStreetMap contributors, ODbL), as the
# server answers them: a place, a street and a house number with no name.
def _osm_rows(page):
    ids = _subcategory_ids(page)
    pharmacy, other = ids["salud", "farmacia"], ids["sin_clasificar", "otro"]

    def place(name, address, subcategory, lat, lon):
        return {
            "street": False,
            "name": name,
            "address": address,
            "city": "Valdivia",
            "subcategoryId": subcategory,
            "lat": lat,
            "lon": lon,
            "bounds": [[lat, lon], [lat, lon]],
            "line": [],
        }

    return [
        place("Farmacia Popular", "Chacabuco 445", pharmacy, -39.8128443, -73.2469367),
        {
            "street": True,
            "name": "Avenida Ramón Picarte",
            "address": "",
            "city": "Valdivia",
            "subcategoryId": None,
            "lat": -39.836756,
            "lon": -73.2115971,
            "bounds": [[-39.8381007, -73.213264], [-39.8354113, -73.2099302]],
            "line": [[[-39.8354113, -73.213264], [-39.8381007, -73.2099302]]],
        },
        place("", "General Lagos 1107", other, -39.8209719, -73.2494498),
    ]


def _ask_openstreetmap(page, text):
    """Type `text` afresh in the search box and click the row that asks OpenStreetMap for it."""
    box = page.locator(SEARCH)
    box.fill("")
    box.fill(text)
    page.get_by_role("option", name=f"Buscar «{text}» en OpenStreetMap").click()


def openstreetmap_is_asked_only_when_told(page, errors, failures):
    """#477: typing asks it nothing; its row asks once, over the shared spinner; the answer is
    listed under its linked credit, every row within the keyboard's reach. A place gets a pin
    and a card, a street is fitted, and the Registry gains nothing. A failure says so in one
    line, and «Reintentar» asks again, with «En tu mapa» still there. The answers are this
    check's own: no run asks OpenStreetMap."""
    typed = f"Rediseño {REDESIGN}"
    before = registry_features(page)
    rows = _osm_rows(page)
    asked = []
    page.route(OSM_SEARCH_URL, lambda route: asked.append(route))
    box = page.locator(SEARCH)
    osm = page.locator(".territorio-omnibox__osm")
    own = page.locator(".territorio-omnibox__own").locator(OMNIBOX_ITEM)
    ask = osm.get_by_role("option", name=f"Buscar «{typed}» en OpenStreetMap")
    pin, card = (
        page.locator(".territorio-found-pin"),
        page.locator(".territorio-found-card"),
    )

    try:
        page.evaluate(VIEW_RECORDER)
        box.fill("")
        box.press_sequentially(typed, delay=40)
        if not settles(page, ask.is_visible, timeout=5_000):
            failures.append(f"typing {typed!r} offered no row to ask OpenStreetMap")
            return
        if asked:
            failures.append(f"typing asked OpenStreetMap {len(asked)} times")
        records = own.count()
        if (said := ask.inner_text().strip()) != f"Buscar «{typed}» en OpenStreetMap":
            failures.append(f"the row that asks OpenStreetMap says {said!r} (#507)")

        ask.click()
        spinner = osm.get_by_role("img", name="Buscando en OpenStreetMap…", exact=True)
        if not settles(page, lambda: spinner.is_visible() and asked, timeout=5_000):
            failures.append(
                "the row that asks OpenStreetMap showed no spinner, or asked nothing"
            )
            return
        width = spinner.locator("svg").get_attribute("width")
        if width != "38":
            failures.append(f"the OpenStreetMap search's spinner is {width} px, not 38")
        asked[0].fulfill(json={"rows": rows})
        if not settles(page, lambda: _osm_titles(osm) == OSM_TITLES, timeout=5_000):
            failures.append(f"the answer listed {_osm_titles(osm)}, not {OSM_TITLES}")
            return
        if len(asked) != 1:
            failures.append(f"one search sent {len(asked)} requests")
        sent = asked[0].request.post_data_json
        if sent.pop("text") != typed or sorted(sent) != [
            "east",
            "north",
            "south",
            "west",
        ]:
            failures.append(f"the search sent {asked[0].request.post_data}")
        kinds = osm.locator(".territorio-omnibox__item-subtitle").all_inner_texts()
        if kinds != [
            "Farmacia · Chacabuco 445, Valdivia",
            "Calle · Valdivia",
            "Otro · Valdivia",
        ]:
            failures.append(f"the answer's rows are described as {kinds}")
        credit = osm.get_by_role("link", name="© OpenStreetMap", exact=True)
        if credit.get_attribute("href") != "https://www.openstreetmap.org/copyright":
            failures.append(
                "the answer has no credit linked to OpenStreetMap's copyright page"
            )
        if own.count() != records:
            failures.append(f"the answer left {own.count()} records, not {records}")

        # Every row, records first, is reached by the arrow and brought into view.
        reached = []
        for _ in range(records + len(rows)):
            box.press("ArrowDown")
            active = page.locator(f"#{box.get_attribute('aria-activedescendant')}")
            if not settles(
                page, lambda row=active: row.evaluate(OMNIBOX_IN_VIEW), timeout=2_000
            ):
                failures.append(
                    f"the arrow went to {active.inner_text()!r}, out of view"
                )
            reached.append(
                active.locator(".territorio-omnibox__item-title").inner_text()
            )
        if reached[records:] != OSM_TITLES or len(set(reached)) != records + len(rows):
            failures.append(f"the arrows went through {reached}")

        # Up from the last row to the first of OpenStreetMap's: the place.
        for _ in rows[1:]:
            box.press("ArrowUp")
        box.press("Enter")
        if not settles(
            page, lambda: pin.count() == 1 and card.is_visible(), timeout=5_000
        ):
            failures.append("choosing a place showed no pin with its card")
            return
        said = card.inner_text().split("\n")
        if [line for line in said if line.strip()] != [
            "Farmacia Popular",
            "Farmacia · Chacabuco 445, Valdivia",
            "Agregar al mapa",
        ]:
            failures.append(f"the place's card says {said}")
        if page.locator(OMNIBOX_OPTION).count():
            failures.append("choosing a place left the list open over the map")

        def is_at(lat, lon):
            view = _last_view(page)
            return view and all(
                abs(a - b) < 0.001 for a, b in zip(_centre(view), (lat, lon))
            )

        if not settles(
            page, lambda: is_at(rows[0]["lat"], rows[0]["lon"]), timeout=5_000
        ):
            failures.append(f"choosing a place left the map on {_last_view(page)}")
        page.screenshot(path=str(SHOTS / "osm-place.png"), full_page=False)
        page.emulate_media(media="print")
        if pin.is_visible() or card.is_visible():
            failures.append(
                "the place's pin or card is on paper, which is the Registry's"
            )
        page.emulate_media(media="screen")
        card.get_by_role("button", name="Cerrar", exact=True).click()
        if not settles(page, lambda: pin.count() + card.count() == 0, timeout=5_000):
            failures.append("«Cerrar» left the place's pin or card on the map")

        # The arrow opens the list again, with the answer still in it.
        box.press("ArrowDown")
        osm.get_by_role("option", name="Avenida Ramón Picarte").click()
        if not settles(
            page, lambda: is_at(rows[1]["lat"], rows[1]["lon"]), timeout=5_000
        ):
            failures.append(f"choosing a street left the map on {_last_view(page)}")
        if pin.count():
            failures.append("choosing a street put a pin on the map")
        if registry_features(page) != before:
            failures.append("searching OpenStreetMap changed the Registry")

        # A failure: one line, the records still offered, and «Reintentar».
        del asked[:]
        box.fill(f"{typed} ")
        ask.click()
        with expected_console_errors(errors, 500):
            settles(page, lambda: len(asked) == 1, timeout=5_000)
            asked[0].fulfill(
                status=500, json={"message": "OpenStreetMap no respondió."}
            )
            failed = osm.get_by_text("OpenStreetMap no respondió.")
            if not settles(page, failed.is_visible, timeout=5_000):
                failures.append("a failed search did not say so")
        page.screenshot(path=str(SHOTS / "osm-failed.png"), full_page=False)
        if own.count() != records:
            failures.append(
                f"a failed search left {own.count()} records, not {records}"
            )
        retry = osm.get_by_role("button", name="Reintentar", exact=True)
        retry.focus()
        retry.press("Enter")
        if not settles(page, lambda: len(asked) == 2, timeout=5_000):
            failures.append("«Reintentar» asked nothing")
            return
        asked[1].fulfill(json={"rows": []})
        if not settles(
            page, osm.get_by_text("Sin resultados.").is_visible, timeout=5_000
        ):
            failures.append("an answer with no rows did not say «Sin resultados.»")
        if not box.evaluate("(input) => input === document.activeElement"):
            failures.append("«Reintentar» left the focus outside the search box")
        own.first.click()
        if not settles(page, page.locator(SIDEBAR).is_visible, timeout=5_000):
            failures.append(
                "after a failed search a record of «En tu mapa» did not open"
            )
        dismiss(page)
    finally:
        page.unroute(OSM_SEARCH_URL)
        box.fill("")


def a_found_place_is_added_with_its_form_filled_in(page, failures):
    """#482: «Agregar al mapa» on a found place's card opens the new Place's form with what
    OpenStreetMap says of it, and the Registry gains nothing before «Guardar» nor with
    «Cancelar». Saved as it comes, it is in the Registry whole, under «En tu mapa» by its name,
    and its export names the licence. A place with no name brings its address, and its pin,
    dragged, is where it is saved. «Agregar al mapa» shows its form over «Imprimir», and a click on
    the card's «Cerrar» only closes the card, while a form waits for a point or a Route is drawn
    (#500); so does «Editar categorías» with the panel of «Capas». The answers are this check's own:
    no run asks OpenStreetMap."""
    url = OSM_SEARCH_URL
    rows = _osm_rows(page)
    pharmacy, number = rows[0], rows[2]
    pharmacy["name"] = f"Farmacia Popular {RUN}"
    named = f"Lugar sin nombre {RUN}"
    page.route(url, lambda route: route.fulfill(json={"rows": rows}))
    box, sidebar = page.locator(SEARCH), page.locator(SIDEBAR)
    osm = page.locator(".territorio-omnibox__osm")
    card, pin = page.locator(".territorio-found-card"), page.locator(DRAFT_PIN)
    offer = card.get_by_role("button", name="Agregar al mapa", exact=True)

    def go_to(title):
        """From the search box to the card of the result titled `title`; whether it opened."""
        _ask_openstreetmap(page, "farmacia")
        osm.get_by_role("option", name=title).click()
        if settles(page, offer.is_visible, timeout=5_000):
            return True
        failures.append(f"the card of {title!r} has no «Agregar al mapa» (#482)")
        return False

    def add(title, printing=False):
        """From the search box to the form of the result titled `title`, with «Imprimir» open
        when `printing`; whether it opened."""
        if not go_to(title):
            return False
        if printing:
            _more(page, "Imprimir")
            sidebar.get_by_label("Título").wait_for()
        offer.click()
        if settles(
            page,
            lambda: pin.count() == 1 and form_field(page, "Nombre").count() == 1,
            timeout=5_000,
        ):
            return True
        failures.append(
            f"«Agregar al mapa» on {title!r} opened {sidebar.count()} forms and {pin.count()} pins (#482)"
        )
        return False

    def only_closes(name, closed, what, read):
        """A click on the button `name` takes `closed` away and leaves `what`, which `read` reads, as it was."""
        before = read()
        closed.get_by_role("button", name=name, exact=True).click()
        if not settles(page, lambda: closed.count() == 0, timeout=5_000):
            failures.append(f"«{name}» did not close what it is on (#500)")
        painted(page)
        if (after := read()) != before:
            failures.append(
                f"a click on «{name}» turned {what} from {before} into {after} (#500)"
            )

    def coordinates():
        return [
            form_field(page, label).input_value() for label in ("Latitud", "Longitud")
        ]

    def says(row):
        """What the form holds that `row` does not say, field by field."""
        wanted = {
            "Nombre": row["name"],
            "Dirección": row["address"],
            "Latitud": f"{row['lat']:.7f}",
            "Longitud": f"{row['lon']:.7f}",
            "Fuente": "OpenStreetMap",
            "Teléfono": "",
            "Notas": "",
        }
        held = {label: form_field(page, label).input_value() for label in wanted}
        return {label: held[label] for label in wanted if held[label] != wanted[label]}

    try:
        before = registry_features(page)
        if not add(pharmacy["name"]):
            return
        if not settles(page, lambda: card.count() == 0):
            failures.append("the found place's card stayed beside its form (#482)")
        if wrong := says(pharmacy):
            failures.append(f"the found place's form holds {wrong} (#482)")
        filed = " ".join(sidebar.locator(".vs__selected").first.inner_text().split())
        if filed != "Salud · Farmacia":
            failures.append(f"the found pharmacy is filed under {filed!r} (#482)")
        page.screenshot(path=str(SHOTS / "osm-add.png"), full_page=False)
        sidebar.get_by_role("button", name="Cancelar", exact=True).click()
        if not settles(page, lambda: sidebar.count() + pin.count() + card.count() == 0):
            failures.append(
                "«Cancelar» left the found place's form, pin or card (#482)"
            )
        if registry_features(page) != before:
            failures.append(
                "the Registry changed before «Guardar», or with «Cancelar» (#482)"
            )

        # Again, and saved with nothing typed.
        if not add(pharmacy["name"]):
            return
        save(page, failures, "the found place")
        stored = registry_feature(page, pharmacy["name"]) or {}
        wanted = {
            "name": pharmacy["name"],
            "subcategoryId": pharmacy["subcategoryId"],
            "address": pharmacy["address"],
            "sourceRef": "OpenStreetMap",
            "geometry": {
                "type": "Point",
                "coordinates": [pharmacy["lon"], pharmacy["lat"]],
            },
        }
        kept = {key: stored.get(key) for key in wanted}
        if kept != wanted:
            failures.append(f"the found place is stored as {kept}, not {wanted} (#482)")
            return
        # The answer that offered it is gone: the box offers to ask again.
        box.focus()
        ask = osm.get_by_role("option", name="Buscar «farmacia» en OpenStreetMap")
        if not settles(page, ask.is_visible, timeout=5_000):
            failures.append("the place just added is still offered as a result (#482)")
        box.fill(pharmacy["name"].lower())
        own = page.locator(".territorio-omnibox__own").locator(OMNIBOX_ITEM)
        if not settles(
            page, lambda: own.filter(has_text=pharmacy["name"]).count() == 1
        ):
            failures.append(
                "the place just added is not found by its name under «En tu mapa» (#482)"
            )
        dismiss(page)
        _its_export_names_the_licence(page, pharmacy["name"], failures)

        # The one with no name, dragged before it is saved.
        if not add(number["address"]):
            return
        if wrong := says(number):
            failures.append(f"the nameless place's form holds {wrong} (#482)")
        form_field(page, "Nombre").fill(named)
        map_holds_still(page)
        latitude = form_field(page, "Latitud")
        drag_by(page, pin.bounding_box(), 40, 30)
        if not settles(
            page,
            lambda: latitude.input_value() != f"{number['lat']:.7f}",
            timeout=5_000,
        ):
            failures.append("dragging the found place's pin moved nothing (#482)")
        dropped = [
            float(form_field(page, label).input_value())
            for label in ("Longitud", "Latitud")
        ]
        save(page, failures, "the dragged place")
        stored = registry_feature(page, named) or {"geometry": None}
        if stored["geometry"] != {"type": "Point", "coordinates": dropped}:
            failures.append(
                f"the place dropped at {dropped} is stored at {stored['geometry']} (#482)"
            )

        # Its form open again, waiting for a point, and then a Route with its first point drawn.
        edit(page)
        if not go_to(pharmacy["name"]):
            return
        only_closes("Cerrar", card, "the open Place's coordinates", coordinates)
        page.locator(LAYERS_BUTTON).click()
        panel = page.locator(".territorio-capas-control__panel")
        only_closes(
            "Editar categorías", panel, "the open Place's coordinates", coordinates
        )
        dismiss(page)
        page.locator(".territorio-taxonomy-drawer__close").click()
        if not go_to(pharmacy["name"]):
            return
        start_drawing(page, "Línea")
        map_holds_still(page)
        x, y = middle_of(page.locator(".leaflet-container").bounding_box())
        page.mouse.click(x + 150, y + 100)
        if not settles(page, draw_button(page, "Deshacer último punto").is_enabled):
            failures.append("a click on the map added no point to the Route (#500)")
        line = page.locator(".territorio-drawing__line")
        only_closes("Cerrar", card, "the Route drawn", line.inner_text)
        draw_button(page, "Cancelar").click()

        # Its form is what shows, not the «Imprimir» that was open.
        add(pharmacy["name"], printing=True)
    finally:
        page.unroute(url)
        box.fill("")
        dismiss(page)
        # They stand far from the run's other records, whose bounds later checks read.
        for name in (pharmacy["name"], named):
            retire_in_the_registry(page, name)


# Where the page's Leaflet map, found before, draws a coordinate.
ON_THE_MAP = "(at) => { const p = window.__territorioMap.latLngToContainerPoint(at); return [p.x, p.y] }"


def _whole_avenue(avenue):
    """`avenue`, the street of `_osm_rows`, with the ends of two of its pieces, a kilometre apart, from
    tests/fixtures/osm-picarte.json (© OpenStreetMap contributors, ODbL)."""
    return {
        **avenue,
        "bounds": [[-39.8381007, -73.2347836], [-39.8168651, -73.2099302]],
        "line": [
            [[-39.8354113, -73.213264], [-39.8381007, -73.2099302]],
            [[-39.8168651, -73.2347836], [-39.8184123, -73.232114]],
        ],
    }


def _is_marked_whole(page, street):
    """Whether the mark reaches from corner to corner of the street's box, all of it on screen."""
    frame = page.locator(".leaflet-container").bounding_box()
    (south, west), (north, east) = street["bounds"]
    left, top = page.evaluate(ON_THE_MAP, [north, west])
    right, bottom = page.evaluate(ON_THE_MAP, [south, east])
    drawn = page.locator(FOUND_STREET).bounding_box()
    x, y = drawn["x"] - frame["x"], drawn["y"] - frame["y"]
    sides = (x, y, x + drawn["width"], y + drawn["height"])
    return (
        left > 0
        and top > 0
        and right < frame["width"]
        and bottom < frame["height"]
        and all(abs(a - b) <= 10 for a, b in zip(sides, (left, top, right, bottom)))
    )


def a_street_is_marked_until_the_next_thing_is_shown(page, failures):
    """#478: choosing a street of OpenStreetMap's marks its whole length, each piece a line of
    its own. A drawing doesn't stick to the mark and paper leaves it out. The next search, the
    next record opened, the search cleared and a place chosen each take it off the map."""
    url = "**/apps/territorio/osm-search"
    typed = f"Rediseño {REDESIGN}"
    place, avenue, _ = _osm_rows(page)
    avenue = _whole_avenue(avenue)
    pieces = avenue["line"]
    box = page.locator(SEARCH)
    osm = page.locator(".territorio-omnibox__osm")
    street = osm.get_by_role("option", name=avenue["name"])
    mark = page.locator(FOUND_STREET)

    def choose_the_street():
        _ask_openstreetmap(page, typed)
        street.click()
        if settles(page, lambda: mark.count() == 1, timeout=5_000):
            return True
        failures.append(f"choosing a street put {mark.count()} marks on the map, not 1")
        return False

    def search_again():
        box.fill(f"{typed} ")
        osm.get_by_role("option", name=f"Buscar «{typed}» en OpenStreetMap").click()

    def open_a_record():
        box.press("ArrowDown")
        page.locator(".territorio-omnibox__own").locator(OMNIBOX_ITEM).first.click()

    def choose_a_place():
        box.press("ArrowDown")
        osm.get_by_role("option", name=place["name"]).click()

    page.route(url, lambda route: route.fulfill(json={"rows": [place, avenue]}))
    try:
        if not page.evaluate(LEAFLET_MAP_FINDER):
            failures.append("the check could not reach the page's Leaflet map")
            return
        if not choose_the_street():
            return
        canvas = page.locator(".leaflet-container")
        if not settles(page, lambda: _is_marked_whole(page, avenue), timeout=5_000):
            failures.append(
                f"the mark is at {mark.bounding_box()}, not the street's whole length"
            )
        if mark.get_attribute("d").count("M") != len(pieces):
            failures.append(
                "the mark joins the street's pieces across what lies between"
            )
        page.screenshot(path=str(SHOTS / "osm-street.png"), full_page=False)
        page.emulate_media(media="print")
        if mark.is_visible():
            failures.append("the street's mark is on paper, which is the Registry's")
        page.emulate_media(media="screen")

        start_drawing(page, "Línea")
        x, y = page.evaluate(ON_THE_MAP, pieces[0][0])
        canvas.click(position={"x": x + 10, "y": y - 10})
        points = "() => window.__territorioMap.pm.Draw.Line._layer.getLatLngs()"
        if not settles(page, lambda: len(page.evaluate(points)) == 1, timeout=5_000):
            failures.append("a click beside the street's mark added no point")
        elif math.dist(page.evaluate(ON_THE_MAP, page.evaluate(points)[0]), (x, y)) < 5:
            failures.append("a line drawn beside the street's mark stuck to it")
        draw_button(page, "Cancelar").click()

        for way, leave in (
            ("the next search", search_again),
            ("the next record opened", open_a_record),
            (
                "the search cleared",
                page.get_by_role("button", name="Limpiar búsqueda", exact=True).click,
            ),
            ("a place chosen", choose_a_place),
        ):
            if mark.count() == 0 and not choose_the_street():
                return
            leave()
            if not settles(page, lambda: mark.count() == 0, timeout=5_000):
                failures.append(f"{way} left the street marked")
        dismiss(page)
    finally:
        page.unroute(url)
        box.fill("")


def _save_search_address(page, address):
    """Save `address` in «Búsqueda en OpenStreetMap» on the administration page, and give the
    address it held and what the section said."""
    page.goto(f"{BASE}/settings/admin/territorio", wait_until="domcontentloaded")
    section = page.locator(".settings-section").filter(
        has=page.get_by_role("heading", name="Búsqueda en OpenStreetMap")
    )
    field = section.get_by_label("Dirección del servicio")
    field.wait_for(timeout=30_000)
    held = field.input_value()
    if section.locator(".notecard").count():
        return held, "a note before anything was saved"
    field.fill(address)
    section.get_by_role("button", name="Guardar", exact=True).click()
    note = section.locator(".notecard")
    note.wait_for(timeout=10_000)
    page.screenshot(path=str(SHOTS / "admin-osm-search.png"), full_page=False)
    return held, note.inner_text().strip()


def the_search_in_openstreetmap_can_be_switched_off(page, errors, failures):
    """#480: the administration page saves the service's address and says so, and says why it
    keeps a bad one out. With it empty, typing offers no row to ask OpenStreetMap; with the address
    back, the row is there."""
    typed = f"Rediseño {REDESIGN}"
    box = page.locator(SEARCH)
    own = page.locator(".territorio-omnibox__own")
    osm = page.locator(".territorio-omnibox__osm")

    def type_on_the_map():
        page.goto(f"{BASE}/apps/territorio/", wait_until="domcontentloaded")
        page.wait_for_selector('[data-testid="map-canvas"]', timeout=30_000)
        box.fill(typed)
        own.locator(OMNIBOX_ITEM).first.wait_for(timeout=10_000)

    with expected_console_errors(errors, 422):
        address, said = _save_search_address(page, "ftp://nominatim.invalid")
    if not said.startswith("La dirección debe empezar con http:// o https://"):
        failures.append(f"saving a bad address said {said!r}")
    try:
        held, said = _save_search_address(page, "")
        if held != address or said != "Guardado.":
            failures.append(
                f"after a bad address the section held {held!r}, not {address!r}, and "
                f"emptying it said {said!r}"
            )
        type_on_the_map()
        if osm.count():
            failures.append("with no service address, typing offers OpenStreetMap")
        page.screenshot(path=str(SHOTS / "osm-off.png"), full_page=False)
        # Up goes to the last row there is.
        box.press("ArrowUp")
        last = own.locator(OMNIBOX_ITEM).last
        if not settles(
            page, lambda: last.get_attribute("aria-selected") == "true", timeout=5_000
        ):
            failures.append("with no service address, the arrow missed the last record")
    finally:
        _, said = _save_search_address(page, address)
    if said != "Guardado.":
        failures.append(f"saving the address back said {said!r}")
    type_on_the_map()
    ask = osm.get_by_role("option", name=f"Buscar «{typed}» en OpenStreetMap")
    if not settles(page, ask.is_visible, timeout=5_000):
        failures.append("with the address back, typing offers no OpenStreetMap row")
    box.fill("")


def openstreetmap_answers_in_one_list(page, errors, failures):
    """#508: one click asks once, and the rows of the Comuna and of the rest of Chile are one list
    under «© OpenStreetMap», each with its city. When only the rest of Chile failed, the rows found
    stay and open beside the failure, and «Reintentar» asks for everything again. A place of
    another city is added with its address alone, and the answer goes. Another text drops an
    answer still on its way."""
    typed = f"Rediseño {REDESIGN}"
    rows = _osm_rows(page)
    # One of the results saved for all of Chile (© OpenStreetMap contributors, ODbL).
    hospital = {
        **rows[0],
        "subcategoryId": _subcategory_ids(page)["salud", "establecimiento"],
        "name": f"Hospital de Paillaco {RUN}",
        "address": "Gabriela Mistral 715",
        "city": "Paillaco",
        "lat": -40.0715751,
        "lon": -72.8663657,
    }
    asked = []
    page.route(OSM_SEARCH_URL, lambda route: asked.append(route))
    box = page.locator(SEARCH)
    osm = page.locator(".territorio-omnibox__osm")
    failed = osm.get_by_text("OpenStreetMap no respondió.")
    card = page.locator(".territorio-found-card")

    def asks(count):
        if settles(page, lambda: len(asked) == count, timeout=5_000):
            return True
        failures.append(f"{len(asked)} searches were sent, not {count} (#508)")
        return False

    try:
        _ask_openstreetmap(page, typed)
        if not asks(1):
            return
        asked[0].fulfill(json={"rows": rows, "failed": True})
        _osm_lists(page, OSM_TITLES, "the answer with a failure", failures)
        if not failed.is_visible():
            failures.append("a failure of the rest of Chile did not say so (#508)")
        page.screenshot(path=str(SHOTS / "osm-chile-failed.png"), full_page=False)
        osm.get_by_role("option", name="Farmacia Popular").click()
        if not settles(page, card.is_visible, timeout=5_000):
            failures.append("a row beside the failure did not open (#508)")

        # The arrow opens the list again.
        box.press("ArrowDown")
        osm.get_by_role("button", name="Reintentar", exact=True).click()
        if not asks(2):
            return
        asked[1].fulfill(json={"rows": [*rows, hospital], "failed": False})
        _osm_lists(page, [*OSM_TITLES, hospital["name"]], "«Reintentar»", failures)
        if failed.count():
            failures.append("a whole answer still says it failed (#508)")
        headings = page.locator(".territorio-omnibox__heading").all_inner_texts()
        if headings != ["En tu mapa", "© OpenStreetMap"]:
            failures.append(f"the search box's headings are {headings} (#508)")
        page.screenshot(path=str(SHOTS / "osm-chile.png"), full_page=False)

        # Up from no row goes to the last one.
        box.press("ArrowUp")
        box.press("Enter")
        said = "Establecimiento de salud · Gabriela Mistral 715, Paillaco"
        if not settles(page, card.get_by_text(said).is_visible, timeout=5_000):
            failures.append(f"the last row did not open {said!r} (#508)")
            return
        card.get_by_role("button", name="Agregar al mapa", exact=True).click()
        address = form_field(page, "Dirección").input_value()
        if address != hospital["address"]:
            failures.append(f"a place is added with the address {address!r} (#508)")
        save(page, failures, "a place of another city")
        box.focus()
        ask = osm.get_by_role("option", name=f"Buscar «{typed}» en OpenStreetMap")
        if not settles(page, ask.is_visible, timeout=5_000) or _osm_titles(osm):
            failures.append("adding a place left the answer listed (#508)")
        dismiss(page)

        # An answer on its way when the text changes is dropped: the last row is back.
        _ask_openstreetmap(page, typed)
        if not asks(3):
            return
        box.fill(f"{typed} ")
        with page.expect_response(OSM_SEARCH_URL):
            asked[2].fulfill(json={"rows": rows, "failed": False})
        ask.click()
        if not asks(4):
            return
        if _osm_titles(osm):
            failures.append("the answer to an earlier text was listed (#508)")
        asked[3].fulfill(json={"rows": [hospital], "failed": False})
        _osm_lists(page, [hospital["name"]], "the next text", failures)
    finally:
        page.unroute(OSM_SEARCH_URL)
        box.fill("")
        dismiss(page)
        retire_in_the_registry(page, hospital["name"])


def _open_map_with_place_search(page, address):
    """Set the Place search's address, or take it away when empty, and reload the map until its page
    says so: the web workers keep the settings they read for some seconds."""
    if address:
        occ("config:app:set", "territorio", "place_search_url", "--value", address)
    else:
        occ("config:app:delete", "territorio", "place_search_url")

    def says_so():
        page.goto(f"{BASE}/apps/territorio/", wait_until="domcontentloaded")
        state = page.locator("#initial-state-territorio-placeSearch")
        return json.loads(base64.b64decode(state.input_value())) == bool(address)

    said = settles(page, says_so, timeout=5_000)
    page.wait_for_selector('[data-testid="map-canvas"]', timeout=30_000)
    return said


# Every title the search box lists under «© OpenStreetMap», from here on.
OSM_TITLES_SEEN = """() => {
    window.osmTitlesSeen = new Set()
    new MutationObserver(() => {
        for (const title of document.querySelectorAll('.territorio-omnibox__osm .territorio-omnibox__item-title')) {
            window.osmTitlesSeen.add(title.textContent.trim())
        }
    }).observe(document.body, { childList: true, characterData: true, subtree: true })
}"""


def _enter_opens_the_first_row(page, asks, lists, live, rows, failures):
    """#507: Enter opens the first record, or with none the first street or place, and asks
    OpenStreetMap nothing. Pressed before the answer, it opens that text's first row when it comes,
    never a row of the text before, unless the person types on, marks a row or leaves the box. With
    no rows, or the list closed, it does nothing. The arrows reach every row in order, Enter on the
    last one asks OpenStreetMap, and Esc closes the list. A mark goes with its row: when its Category is
    hidden in «Capas», Enter opens the first row (#513). `asks` and `lists` are the caller's."""
    place, street, number = rows
    recorded = f"Rediseño {REDESIGN}"
    box, options = page.locator(SEARCH), page.locator(OMNIBOX_OPTION)
    own = page.locator(".territorio-omnibox__own").locator(OMNIBOX_ITEM)
    osm = page.locator(".territorio-omnibox__osm")
    card = page.locator(".territorio-found-card")
    mark = page.locator(FOUND_STREET)

    def titles(answer):
        return [row["name"] or row["address"] for row in answer]

    def opens(row, when):
        """Whether the card of `row` opens; it is closed again."""
        [title] = titles([row])
        if not settles(
            page, card.get_by_text(title, exact=True).is_visible, timeout=5_000
        ):
            failures.append(f"{when} did not open {title!r} (#507)")
            return
        card.get_by_role("button", name="Cerrar", exact=True).click()

    def opened_nothing(when):
        if card.count() + mark.count():
            failures.append(f"{when} opened a street or place (#507)")

    # A record is this text's own from the first key: Enter opens it with the answer still out.
    if (route := asks(recorded)) is None:
        return
    first = own.first.locator(".territorio-omnibox__item-title").inner_text().strip()
    box.press("Enter")
    record = page.locator(SIDEBAR).get_by_text(first).first
    if not settles(page, record.is_visible, timeout=5_000):
        failures.append(f"Enter did not open the first record, {first!r} (#507)")
    route.fulfill(json={"rows": rows})
    dismiss(page)
    opened_nothing("Enter on a record")

    # With none recorded, the first of OpenStreetMap's.
    if (route := asks("sin registro")) is None:
        return
    route.fulfill(json={"rows": [street, place]})
    lists(titles([street, place]), "a text with no record")
    if own.count():
        failures.append(f"«sin registro» has {own.count()} records (#507)")
    box.press("Enter")
    if not settles(page, lambda: mark.count() == 1, timeout=5_000):
        failures.append("Enter did not open the first street (#507)")
        return

    # Choosing a row closes the list, and Enter leaves what was chosen. The arrow opens it again.
    box.press("ArrowDown")
    osm.get_by_role("option", name=place["name"]).click()
    box.press("Enter")
    box.press("ArrowDown")
    if not settles(page, options.first.is_visible, timeout=5_000):
        failures.append("the arrow did not open the list again (#507)")
    opens(place, "a click and then Enter")

    for step, (when, key, then, answer, opened) in enumerate(
        (
            ("Enter before the request left", "Enter", [], [number], number),
            ("Enter and then an arrow", "Enter", ["ArrowDown"], rows, None),
            (
                "Enter on a row of the text before",
                None,
                ["ArrowDown", "Enter"],
                [number],
                number,
            ),
            ("Enter and then leaving the box", "Enter", None, rows, None),
            ("Enter before an answer with no rows", "Enter", [], [], None),
        )
    ):
        if (route := asks(f"sin registro {step}", key)) is None:
            return
        if then is None:
            box.blur()
            if not settles(page, lambda: options.count() == 0, timeout=5_000):
                failures.append("leaving the box left its list open (#507)")
        for pressed in then or []:
            box.press(pressed)
        opened_nothing(f"{when}, with the answer on its way,")
        route.fulfill(json={"rows": answer})
        if opened:
            opens(opened, when)
            continue
        box.focus()
        lists(titles(answer), when)
        opened_nothing(when)

    # Typing on takes the first Enter back.
    if (late := asks("sin registro y", "Enter")) is None:
        return
    if (route := asks("sin registro y más")) is None:
        return
    late.fulfill(json={"rows": [number]})
    route.fulfill(json={"rows": rows})
    lists(titles(rows), "Enter and then another text")
    opened_nothing("Enter and then another text")

    # So does the row that asks OpenStreetMap, whose answer is there to choose from.
    if (late := asks("sin registro ni nada", "Enter")) is None:
        return
    options.last.click()
    if not settles(page, lambda: len(live) == 1, timeout=5_000):
        failures.append("a click on the last row asked OpenStreetMap nothing (#507)")
        return
    late.fulfill(json={"rows": [number]})
    live.pop().fulfill(json={"rows": rows})
    lists(titles(rows), "Enter and then the last row")
    opened_nothing("Enter and then the last row")

    # With no rows Enter does nothing. The arrow reaches the last row, the only one, where it asks;
    # pressed once more, it opens the first row OpenStreetMap answers.
    if (route := asks("sin registro alguno")) is None:
        return
    route.fulfill(json={"rows": []})
    lists([], "a text nothing is found for")
    box.press("Enter")
    box.press("ArrowDown")
    if not settles(
        page,
        lambda: options.last.get_attribute("aria-selected") == "true",
        timeout=5_000,
    ):
        failures.append("the arrow did not reach the last row (#507)")
    opened_nothing("Enter with no rows")
    if live:
        failures.append(f"Enter asked OpenStreetMap {len(live)} times (#507)")
    box.press("Enter")
    if not settles(page, lambda: len(live) == 1, timeout=5_000):
        failures.append("Enter on the last row asked OpenStreetMap nothing (#507)")
        return
    box.press("Enter")
    live.pop().fulfill(json={"rows": rows})
    opens(place, "Enter before OpenStreetMap's answer")

    if (route := asks(recorded)) is None:
        return
    route.fulfill(json={"rows": rows})
    lists(titles(rows), "a text with records")
    every = options.evaluate_all("(all) => all.map((option) => option.id)")
    reached = []
    for _ in every:
        box.press("ArrowDown")
        reached.append(box.get_attribute("aria-activedescendant"))
    if reached != every or len(every) != own.count() + len(rows) + 1:
        failures.append(f"the arrows went through {reached}, not {every} (#507)")
    box.press("Escape")
    if not settles(page, lambda: options.count() == 0, timeout=5_000):
        failures.append("Esc left the list open (#507)")

    # Three records of one Category, the last marked, and fewer rows left once it is hidden.
    text = f"marcado {REDESIGN}"
    salud = _served_category(page, "salud") or {"label": "Salud"}
    for nth in range(3):
        _web_write(
            page,
            "POST",
            "/apps/territorio/features",
            {
                "name": f"{text} {nth}",
                "subcategoryId": place["subcategoryId"],
                "geometry": {"type": "Point", "coordinates": [-70.95, -33.95]},
            },
        )
    try:
        if (route := asks(text)) is None:
            return
        route.fulfill(json={"rows": [place]})
        lists(titles([place]), "a text with three records")
        # The page hears of them with its next look at what changed.
        if not settles(page, lambda: own.count() == 3):
            failures.append(f"{own.count()} of the three records are listed (#513)")
            return
        for _ in range(3):
            box.press("ArrowDown")
        if own.last.get_attribute("aria-selected") != "true":
            failures.append("three arrows did not mark the third record (#513)")
        page.locator(LAYERS_BUTTON).click()
        click_layer(page, salud["label"])
        page.locator(LAYERS_BUTTON).click()
        box.click()
        if not settles(
            page, lambda: options.count() == 2 and own.count() == 0, timeout=5_000
        ):
            failures.append(
                f"with its Category hidden {options.all_inner_texts()} is listed (#513)"
            )
        if (marked := box.get_attribute("aria-activedescendant")) is not None:
            failures.append(
                f"with the marked record hidden {marked!r} is marked (#513)"
            )
        box.press("Enter")
        opens(place, "Enter with the marked record hidden")
        if not page.locator('[data-testid="map-canvas"]').is_visible():
            failures.append(
                "Enter with the marked record hidden took the map away (#513)"
            )
            return
        page.locator(LAYERS_BUTTON).click()
        click_layer(page, salud["label"])
        page.locator(LAYERS_BUTTON).click()
    finally:
        for nth in range(3):
            retire_in_the_registry(page, f"{text} {nth}")


def streets_and_places_are_found_while_typing(browser, failures):
    """#505: from the third letter, once the keys rest, the centre's own Place search is asked, and
    its rows show under «© OpenStreetMap» with their city, before the row that asks OpenStreetMap.
    They stay until the next text's arrive, and an answer that comes late is never listed. A row
    opens as any other, and leaves once it is recorded; undone, it is offered again, and restored it is
    under «En tu mapa» alone (#513). A failure says nothing: the records and the last row are there.
    Enter opens the first row (#507), and a street is marked whole (#516). The answers are this check's own."""
    page = _own_page(browser)
    page.clock.install()
    typed, found = f"Rediseño {REDESIGN}", f"Farmacia Prat {RUN}"
    asked, live, whole = [], [], []
    page.route(PLACE_SEARCH_URL, lambda route: asked.append(route))
    page.route(WHOLE_STREET_URL, lambda route: whole.append(route))
    page.route(OSM_SEARCH_URL, lambda route: live.append(route))
    box = page.locator(SEARCH)
    osm = page.locator(".territorio-omnibox__osm")
    own = page.locator(".territorio-omnibox__own").locator(OMNIBOX_ITEM)
    card = page.locator(".territorio-found-card")

    def texts():
        return [route.request.post_data_json["text"] for route in asked]

    def last_row(text):
        return osm.get_by_role("option", name=f"Buscar «{text}» en OpenStreetMap")

    def asks(text, key=None):
        """Type `text` at once, and `key` right after it; the request it sends, or None."""
        sent = len(asked)
        box.fill(text)
        if key:
            box.press(key)
        if settles(page, lambda: texts()[sent:] == [text], timeout=5_000):
            return asked[-1]
        failures.append(f"typing {text!r} asked for {texts()[sent:]} (#505)")
        return None

    def lists(titles, when):
        _osm_lists(page, titles, when, failures)

    try:
        if not _open_map_with_place_search(page, "http://places.invalid:2322/"):
            failures.append("the map does not say there is a Place search (#505)")
            return
        rows = _osm_rows(page)
        rows[0]["name"] = found
        titles = [rows[0]["name"], *OSM_TITLES[1:]]

        # The page's clock moves only when told, so that no slow key looks like a rest.
        page.clock.pause_at(page.evaluate("() => Date.now() + 1000"))
        box.press_sequentially(typed[:2])
        page.clock.run_for(2_000)
        box.press_sequentially(typed[2:8])
        page.clock.run_for(250)
        settles(page, lambda: len(asked) > 0, timeout=5_000)
        box.press_sequentially(typed[8:])
        page.clock.run_for(250)
        settles(page, lambda: len(asked) > 1, timeout=5_000)
        page.clock.resume()
        if texts() != [typed[:8], typed]:
            failures.append(
                f"typing {typed!r} with one rest asked for {texts()} (#505)"
            )
            return
        sent = sorted(asked[-1].request.post_data_json)
        if sent != ["east", "north", "south", "text", "west"]:
            failures.append(f"typing sent {sent} (#505)")

        # The first text's answer comes last.
        page.evaluate(OSM_TITLES_SEEN)
        asked[1].fulfill(json={"rows": rows})
        lists(titles, "the Place search's answer")
        late = f"Respuesta tardía {RUN}"
        asked[0].fulfill(json={"rows": [{**rows[0], "name": late}]})
        kinds = osm.locator(".territorio-omnibox__item-subtitle").all_inner_texts()
        if kinds != [
            "Farmacia · Chacabuco 445, Valdivia",
            "Calle · Valdivia",
            "Otro · Valdivia",
        ]:
            failures.append(
                f"the rows found while typing are described as {kinds} (#505)"
            )
        options = osm.get_by_role("option").all_inner_texts()
        if len(options) != 4 or f"Buscar «{typed}»" not in options[-1]:
            failures.append(f"OpenStreetMap's group holds {options} (#505)")
        if not osm.get_by_role("link", name="© OpenStreetMap", exact=True).is_visible():
            failures.append("the rows found while typing have no credit (#505)")
        page.screenshot(path=str(SHOTS / "osm-typing.png"), full_page=False)

        # The next text's answer is on its way: the rows stay. When it comes, a marked street or place
        # is let go, since another may stand there; a record and the last row are not.
        for text, arrows, answer, kept in (
            (typed[:-1], ["ArrowUp"], rows[:2], last_row(typed[:-1])),
            (typed[:-2], ["ArrowUp", "ArrowUp"], rows, None),
            (typed[:-3], ["ArrowDown"], rows[:2], own.first),
        ):
            before = _osm_titles(osm)
            if (route := asks(text)) is None:
                return
            if _osm_titles(osm) != before or not last_row(text).is_visible():
                failures.append(
                    f"while the next answer came, {_osm_titles(osm)} was listed, not {before} (#505)"
                )
            for arrow in arrows:
                box.press(arrow)
            route.fulfill(json={"rows": answer})
            lists([row["name"] or row["address"] for row in answer], "the next answer")
            marked = box.get_attribute("aria-activedescendant")
            if marked != (kept and kept.get_attribute("id")):
                failures.append(
                    f"after {arrows} and a new answer, {marked} is marked (#507)"
                )
        if late in page.evaluate("() => [...window.osmTitlesSeen]"):
            failures.append("the answer to an earlier text was listed (#505)")
        _enter_opens_the_first_row(page, asks, lists, live, rows, failures)
        if not box.is_visible():
            return
        _a_street_is_marked_whole(page, asks, live, whole, rows, failures)

        # A failure is no news: the records, and the row that asks OpenStreetMap, which works.
        text = typed[:-4]
        if (route := asks(text)) is None:
            return
        route.fulfill(status=503, json={"message": "unavailable"})
        lists([], "a failed Place search")
        if (said := osm.inner_text().split("\n"))[
            0
        ] != f"Buscar «{text}» en OpenStreetMap":
            failures.append(f"after a failure OpenStreetMap's group says {said} (#505)")
        if own.count() == 0:
            failures.append("a failed Place search took the records away (#505)")
        page.screenshot(path=str(SHOTS / "osm-typing-failed.png"), full_page=False)
        last_row(text).click()
        if not settles(page, lambda: len(live) == 1, timeout=5_000):
            failures.append("after a failure the last row asked nothing (#505)")
            return
        live[0].fulfill(json={"rows": rows})
        lists(titles, "OpenStreetMap, asked after a failure,")

        # A row opens its card. Recorded, it leaves the list with the next answer.
        text = f"prat {RUN}"
        if (route := asks(text)) is None:
            return
        route.fulfill(json={"rows": rows})
        osm.get_by_role("option", name=rows[0]["name"]).click()
        if not settles(page, card.get_by_text(kinds[0]).is_visible, timeout=5_000):
            failures.append("a row found while typing opened no card (#505)")
            return
        card.get_by_role("button", name="Agregar al mapa", exact=True).click()
        save(page, failures, "the place found while typing")
        if not settles(page, lambda: texts()[-2:] == [text, text], timeout=5_000):
            failures.append("a place just recorded is not asked about again (#505)")
            return
        asked[-1].fulfill(json={"rows": rows[1:]})
        box.focus()
        lists(titles[1:], "the answer after recording a place")

        # «Deshacer» takes it out of the Registry, and then brings it back: each asks again, and what
        # OpenStreetMap answered in between goes.
        for times, says, answer, listed, recorded in (
            (3, "Guardado", rows, titles, 0),
            (4, "Retirado", rows[1:], titles[1:], 1),
        ):
            toast(page, says).get_by_role("button", name=UNDO).click()
            if not settles(
                page, lambda n=times: texts()[-n:] == [text] * n, timeout=5_000
            ):
                failures.append(f"«Deshacer» on «{says}» asked nothing again (#513)")
                return
            asked[-1].fulfill(json={"rows": answer})
            box.focus()
            lists(listed, f"«Deshacer» on «{says}»")
            if not settles(page, lambda n=recorded: own.count() == n, timeout=5_000):
                failures.append(
                    f"after «Deshacer» on «{says}» «En tu mapa» holds {own.count()} records, not {recorded} (#513)"
                )
            if says == "Guardado":
                last_row(text).click()
                if not settles(page, lambda: len(live) == 2, timeout=5_000):
                    failures.append(
                        "the last row asked nothing after «Deshacer» (#513)"
                    )
                    return
                live[1].fulfill(json={"rows": rows})
                lists(titles, "OpenStreetMap, asked after «Deshacer»,")
    finally:
        retire_in_the_registry(page, found)
        _open_map_with_place_search(page, "")
        page.context.close()


def _list_and_pins(page):
    """The list's rows and the map's pins."""
    return page.locator(ROWS).count(), page.locator(PIN).count()


def wear_the_stand_in_theme(page):
    """Lay STAND_IN_THEME over the app until the next reload."""
    rules = "; ".join(
        f"{name}: {value} !important" for name, value in STAND_IN_THEME.items()
    )
    page.add_style_tag(
        content=f".territorio-light-theme[data-theme-light] {{ {rules} }}"
    )


# What the stand-in theme is read through: per selector, whether the element is an
# NcButton, the colour painted behind it (its own or the nearest ancestor's), its
# text colour and its font size.
CONTROL_READING = """(selectors) => Object.fromEntries(selectors.map((selector) => {
    const element = document.querySelector(selector)
    if (element === null) return [selector, null]
    let painted = element
    while (painted && /^rgba\\(.*, 0\\)$|^transparent$/.test(getComputedStyle(painted).backgroundColor)) {
        painted = painted.parentElement
    }
    const style = getComputedStyle(element)
    return [selector, {
        button: element.classList.contains('button-vue'),
        background: painted ? getComputedStyle(painted).backgroundColor : null,
        colour: style.color,
        font: style.fontSize,
    }]
}))"""


def _wears(page, wanted, failures):
    """Read each selector through CONTROL_READING and say where it differs from `wanted`.

    Read until it settles: NcButton eases its colours in when its variant changes.
    """

    def differences():
        readings, found = page.evaluate(CONTROL_READING, list(wanted)), []
        for selector, expected in wanted.items():
            reading = readings[selector]
            if reading is None:
                found.append(f"under the stand-in theme {selector} is not on the page")
                continue
            got = (
                reading["button"],
                reading["background"],
                reading["colour"],
                reading["font"],
            )
            for what, want, have in zip(
                ("an NcButton", "painted on", "text", "font size"), expected, got
            ):
                if want is not None and want != have:
                    found.append(
                        f"under the stand-in theme {selector}: {what} is {have}, not {want}"
                    )
        return found

    settles(page, lambda: not differences(), timeout=2_000)
    failures.extend(differences())


def the_map_controls_wear_the_theme(page, failures):
    """#265: the search box, «Capas», the drawing's hint bar, the navigation's toggle.

    Under a stand-in theme, every one of their buttons is an NcButton, and their
    surfaces, text and sizes are the theme's. The pin ring keeps its own colour:
    it follows the tile (map-legibility.md §2.2).
    """
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector(SEARCH, timeout=30_000)
    page.wait_for_selector(f"{PIN}, .territorio-cluster__ring", timeout=15_000)
    wear_the_stand_in_theme(page)
    theme = STAND_IN_THEME
    surface, ink = theme["--color-main-background"], theme["--color-main-text"]
    primary = (
        theme["--color-primary-element-light"],
        theme["--color-primary-element-light-text"],
    )
    font = theme["--default-font-size"]

    # Each stage opens one control, because opening the next one closes it.
    box = page.locator(SEARCH)
    box.click()
    box.press_sequentially(f"Rediseño {REDESIGN}", delay=40)
    if not settles(page, lambda: page.locator(OMNIBOX_ITEM).count() > 0, timeout=5_000):
        failures.append(
            "the stand-in theme check typed into the search box and got no rows"
        )
    # selector -> (an NcButton, painted behind it, text colour, font size); None is not checked.
    _wears(
        page,
        {
            ".territorio-omnibox__input": (None, surface, ink, font),
            ".territorio-omnibox__clear": (True, surface, None, None),
            f"{OMNIBOX_ITEM} .territorio-omnibox__item-title": (
                None,
                surface,
                ink,
                None,
            ),
            ".app-navigation-toggle": (True, surface, None, None),
        },
        failures,
    )
    page.screenshot(path=str(SHOTS / "map-controls-search.png"), full_page=False)
    box.press("Escape")

    # Read off the hover, which NcButton paints in its own hover colours.
    page.locator(LAYERS_BUTTON).click()
    page.mouse.move(MAP_CLEAR["x"], MAP_CLEAR["y"])
    _wears(
        page,
        {
            LAYERS_BUTTON: (True, *primary, font),
            LAYERS_PANEL: (None, surface, ink, None),
            ".territorio-capas-control__edit": (True, surface, ink, None),
        },
        failures,
    )

    # The tile, not the theme: the pin ring is its ink.
    ring = page.locator(f"{PIN}, .territorio-cluster__ring").first.evaluate(
        "(mark) => getComputedStyle(mark).borderTopColor"
    )
    if _as_hex(ring) != PIN_RING_INK:
        failures.append(
            f"under the stand-in theme the pin ring is {ring}, not the tile's {PIN_RING_INK}"
        )
    page.screenshot(path=str(SHOTS / "map-controls-layers.png"), full_page=False)

    start_drawing(page)
    page.mouse.move(MAP_CLEAR["x"], MAP_CLEAR["y"])
    _wears(
        page,
        {
            f"{DRAWING_BAR}__line": (None, surface, ink, None),
            f"{DRAWING_BAR} button": (True, surface, None, font),
        },
        failures,
    )
    page.screenshot(path=str(SHOTS / "map-controls-draw.png"), full_page=False)
    draw_button(page, "Cancelar").click()
    _reload_map(page)


# The live sheet of the ODS template, by its header cells (OdsAssets::COLUMNS).
ODS_COLUMNS = [
    "ID (no modificar)",
    "Revisión (no modificar)",
    "Nombre",
    "Categoría",
    "Subcategoría",
    "Latitud",
    "Longitud",
    "Dirección",
    "Teléfono",
    "Correo",
    "Persona de contacto",
    "Cargo",
    "Horario",
    "Notas",
    "Fuente",
    "Ubicación",
]


def ods_workbook(rows):
    """An .ods holding one «Activos» sheet: ODS_COLUMNS, then `rows`, every cell a string."""

    def cell(value):
        return f'<table:table-cell office:value-type="string"><text:p>{html.escape(value)}</text:p></table:table-cell>'

    table = "".join(
        f"<table:table-row>{''.join(cell(value) for value in row)}</table:table-row>"
        for row in [ODS_COLUMNS, *rows]
    )
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
        ' xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
        ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.3">'
        f'<office:body><office:spreadsheet><table:table table:name="Activos">{table}'
        "</table:table></office:spreadsheet></office:body></office:document-content>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("mimetype"),
            "application/vnd.oasis.opendocument.spreadsheet",
        )
        archive.writestr("content.xml", content, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def the_panels_and_views_wear_the_theme(page, errors, failures):
    """#266: the record, its history, the Tabla, Análisis and the taxonomy drawer.

    Under the stand-in theme, every button they draw is an NcButton, and their
    surfaces, text and sizes are the theme's. The Category colours keep their own:
    they are data (ADR-0013, ADR-0017), and so is the white the glyph wears on them.
    Each stage also drives the flow its buttons serve.
    """
    name = f"Junta Vecinal Tema {REDESIGN}"
    seeded = import_dataset(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [-70.71, -33.71]},
                        "properties": {
                            "id": f"tema-{REDESIGN}",
                            "name": name,
                            "category": "salud",
                            "subcategory": "cesfam",
                            "phone": "+56 2 2345 6789",
                            "email": "junta@example.org",
                            "address": "Pasaje Tema 12",
                        },
                    }
                ],
            }
        ),
        f"tema-{REDESIGN}",
        boundary=False,
    )
    if not seeded:
        failures.append(
            "the panels' theme check could not import its record through occ"
        )
        return
    _reload_map(page)
    wear_the_stand_in_theme(page)
    theme = STAND_IN_THEME
    surface, ink = theme["--color-main-background"], theme["--color-main-text"]
    primary = (
        theme["--color-primary-element-light"],
        theme["--color-primary-element-light-text"],
    )
    font, small = theme["--default-font-size"], theme["--font-size-small"]
    glyph = "rgb(255, 255, 255)"

    # The record and its history, whose first load fails so «Reintentar» is on screen.
    history = re.compile(r"/apps/territorio/features/\d+/history")
    with refused_requests(page, errors, history, 500, body="{}"):
        zoom_out_until(page, lambda: rows_holding(page, name).count() == 1)
        _wears(
            page,
            {
                ".territorio-list__sort-bar": (None, None, None, small),
                ".territorio-list__swatch--dot": (None, None, glyph, None),
            },
            failures,
        )
        rows_holding(page, name).first.click()
        open_tab(page, "Historial")
        retry = page.locator(".territorio-history").get_by_role(
            "button", name="Reintentar"
        )
        settles(page, lambda: retry.count() > 0, timeout=5_000)
    _wears(
        page,
        {
            CARD_NAME: (None, None, ink, None),
            ".territorio-detail__place-row a": (None, None, ink, font),
            ".territorio-detail__place-fields": (None, None, ink, font),
            ".territorio-history__retry": (True, None, None, font),
        },
        failures,
    )
    # «Reintentar» is on screen, so the history could not be read: the rest still shows.
    open_tab(page, "Detalles")
    lines = [
        ["Dirección", "Pasaje Tema 12"],
        ["Teléfono", "+56 2 2345 6789"],
        ["Correo", "junta@example.org"],
        ["Fuente", f"tema-{REDESIGN}"],
    ]
    if not settles(page, lambda: card_lines(page) == lines, timeout=5_000):
        failures.append(
            f"with no history to read the card shows {card_lines(page)}, not {lines} (#471)"
        )
    if page.locator(LAST_CHANGE).count() > 0:
        failures.append("the card names a last change it could not read (#471)")
    open_tab(page, "Historial")
    page.screenshot(path=str(SHOTS / "panels-record.png"), full_page=False)
    if retry.count() == 0:
        failures.append("a history that failed to load offered no «Reintentar»")
    else:
        retry.click()
        if not settles(
            page,
            lambda: page.locator(".territorio-history__entry").count() > 0,
            timeout=5_000,
        ):
            failures.append("«Reintentar» did not load the record's history")
    dismiss(page)

    # The Tabla: a column sorts, a row opens its record.
    _pane(page, "Tabla")
    page.wait_for_selector(TABLA, timeout=5_000)
    _wears(
        page,
        {
            ".territorio-tabla": (None, surface, None, None),
            ".territorio-tabla__head h2": (None, None, ink, None),
            TABLA_COUNT: (None, None, ink, font),
            ".territorio-tabla__sort": (True, surface, None, font),
            f"{TABLA} td:not(.territorio-tabla__cell--first)": (
                None,
                surface,
                ink,
                font,
            ),
            ".territorio-tabla__open": (True, None, None, font),
        },
        failures,
    )
    sort = page.locator(".territorio-tabla__sort").first
    sort.click()
    if not settles(
        page,
        lambda: page.locator(f"{TABLA} th").first.get_attribute("aria-sort") != "none",
        timeout=2_000,
    ):
        failures.append(
            "under the stand-in theme the Tabla's first column did not sort"
        )
    page.locator(".territorio-tabla__open", has_text=name).click()
    if not settles(
        page,
        lambda: card_names(page, name),
        timeout=5_000,
    ):
        failures.append(
            "under the stand-in theme the Tabla's row did not open its record"
        )
    # Back in the Tabla, the open record's row is the theme's selection.
    _pane(page, "Tabla")
    page.wait_for_selector(TABLA, timeout=5_000)
    page.locator(".territorio-tabla__head h2").hover()
    _wears(
        page,
        {
            ".territorio-tabla__row--selected td:not(.territorio-tabla__cell--first)": (
                None,
                primary[0],
                None,
                None,
            )
        },
        failures,
    )
    page.screenshot(path=str(SHOTS / "panels-tabla.png"), full_page=False)
    dismiss(page)

    # Análisis: a bar filters, a chip and «Limpiar» clear it, the navigation's Mapa leaves.
    _pane(page, "Análisis")
    analysis = page.locator(".territorio-analisis")
    analysis.wait_for(timeout=5_000)
    _search_analysis(page, name)
    _wears(
        page,
        {
            ".territorio-analisis__actions > :first-child": (True, None, None, font),
            ".territorio-analisis__metric": (True, None, None, font),
            BARS: (True, None, None, font),
            MORE: (True, None, None, font),
            ".territorio-analisis h2": (None, surface, ink, None),
        },
        failures,
    )
    page.screenshot(path=str(SHOTS / "panels-analisis.png"), full_page=False)
    analysis.get_by_role("button", name="Salud: 1", exact=True).click()
    bar = analysis.get_by_role("button", name="CESFAM: 1", exact=True)
    bar.click()
    chips = analysis.locator(".territorio-analisis__chip")
    if not settles(
        page,
        lambda: chips.count() == 2 and bar.get_attribute("aria-pressed") == "true",
        timeout=2_000,
    ):
        failures.append(
            f"under the stand-in theme a Subcategory's bar left {chips.count()} chips, not the search's and its own"
        )
    else:
        _wears(page, {".territorio-analisis__chip": (True, None, None, font)}, failures)
        chips.last.click()
        if not settles(page, lambda: chips.count() == 1, timeout=2_000):
            failures.append(
                "under the stand-in theme a chip's «Quitar» did not take its filter off"
            )
    analysis.get_by_role("button", name="Limpiar", exact=True).click()
    if not settles(page, lambda: chips.count() == 0, timeout=2_000):
        failures.append("under the stand-in theme «Limpiar» left filters on")
    _pane(page, "Mapa")
    if not settles(
        page, lambda: page.locator(".territorio-analisis").count() == 0, timeout=5_000
    ):
        failures.append("the navigation's Mapa did not leave Análisis")

    # The taxonomy drawer and the Capas panel in it, editing: each Category's swatch is an
    # NcButton painted in its own colour, the glyphs it offers too, and «Cerrar» closes it.
    open_capas(page)
    _wears(
        page,
        {
            ".territorio-taxonomy-drawer__panel": (None, surface, None, None),
            ".territorio-taxonomy-drawer__title h3": (None, None, ink, None),
            ".territorio-taxonomy-drawer__close": (True, None, None, None),
            ".territorio-capas__category .territorio-capas__swatch": (
                True,
                None,
                glyph,
                None,
            ),
            CAPAS_RENAME: (True, None, None, None),
            ".territorio-capas__add": (True, None, None, None),
            CAPAS_REMOVE: (True, None, None, None),
        },
        failures,
    )
    served = sorted(_served_categories(page).values())
    swatches = page.locator(".territorio-capas__category .territorio-capas__swatch")
    painted = sorted(
        {
            _as_hex(colour)
            for colour in swatches.evaluate_all(
                "(swatches) => swatches.map((swatch) => getComputedStyle(swatch).backgroundColor)"
            )
        }
    )
    if not set(painted) <= set(served):
        failures.append(
            f"under the stand-in theme the Capas swatches are {painted}, not the Categories' {served}"
        )
    swatches.first.click()
    cells = page.locator(".territorio-capas__glyph")
    if not settles(page, lambda: cells.count() > 1, timeout=10_000):
        failures.append(
            "under the stand-in theme a Category's swatch opened no pictograms"
        )
    else:
        _wears(
            page,
            {
                ".territorio-capas__glyph:not([title='Sin pictograma'])": (
                    True,
                    None,
                    glyph,
                    None,
                )
            },
            failures,
        )
        if (
            _as_hex(
                cells.nth(1).evaluate(
                    "(cell) => getComputedStyle(cell).backgroundColor"
                )
            )
            not in served
        ):
            failures.append(
                "under the stand-in theme the pictograms are not drawn on their Category's colour"
            )
    page.screenshot(path=str(SHOTS / "panels-taxonomy.png"), full_page=False)
    page.locator(".territorio-taxonomy-drawer__close").click()
    if not settles(
        page,
        lambda: page.locator(".territorio-taxonomy-drawer").count() == 0,
        timeout=5_000,
    ):
        failures.append("«Cerrar» did not close the taxonomy drawer")
    _reload_map(page)


def an_ods_import_is_reviewed_before_it_writes(page, failures):
    """#266: the ODS review's buttons are NcButtons under the stand-in theme, and they work.

    A three-row sheet: one row ready, one new row under a Subcategory the taxonomy
    does not hold, and one that updates an exported Sector under a mistyped one.
    «Omitir todos» unselects all, «Seleccionar válidos» selects the ready one, and
    «Aplicar clasificación» corrects each of the others: the new row is offered
    CESFAM and never Sector, the Sector row Sector alone (#405).
    «Confirmar importación» writes the two selected: one coordinate, and no
    duplicate checkbox (#304).
    """
    ready, corrected = f"Sede Planilla {REDESIGN}", f"Club Planilla {REDESIGN}"
    south = round(-33.72 - NUDGE / 200, 4)
    lat = f"{south:.4f}"
    sector = f"Sector Planilla {REDESIGN}"
    # East of this sheet's Places and small: an imported Sector claims every Place
    # it covers (ADR-0008).
    west, east, north = -70.69, -70.685, south + 0.005
    seeded = import_dataset(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {
                            "id": f"sector-planilla-{REDESIGN}",
                            "name": sector,
                            "category": "division_territorial",
                            "subcategory": "sector",
                        },
                        "geometry": {
                            "type": "Polygon",
                            "coordinates": [
                                [
                                    [west, south],
                                    [east, south],
                                    [east, north],
                                    [west, north],
                                    [west, south],
                                ]
                            ],
                        },
                    }
                ],
            }
        ),
        f"sector-planilla-{REDESIGN}",
        boundary=False,
    )
    exported = registry_feature(page, sector) if seeded else None
    if exported is None:
        failures.append("the ODS review's Sector could not be imported through occ")
        return
    instance = occ("config:system:get", "instanceid").stdout.decode().strip()
    workbook = ods_workbook(
        [
            ["", "", ready, "salud", "cesfam", lat, "-70.72", *[""] * 9],
            [
                "",
                "",
                corrected,
                "salud",
                f"inexistente-{REDESIGN}",
                lat,
                "-70.72",
                *[""] * 9,
            ],
            [
                f"{instance}:{exported['id']}",
                str(exported["revision"]),
                sector,
                "division_territorial",
                f"sectro-{REDESIGN}",
                *[""] * 11,
            ],
        ]
    )
    wear_the_stand_in_theme(page)
    font = STAND_IN_THEME["--default-font-size"]
    _more(page, "Importar")
    page.get_by_label("Conjunto de datos").fill(f"planilla-tema-{REDESIGN}")
    page.locator('input[type="file"]').set_input_files(
        {
            "name": f"planilla-tema-{REDESIGN}.ods",
            "mimeType": "application/vnd.oasis.opendocument.spreadsheet",
            "buffer": workbook,
        }
    )
    page.get_by_role("button", name="Revisar planilla", exact=True).click()
    review = page.locator(".territorio-ods-review")
    if not settles(page, lambda: review.count() == 1, timeout=10_000):
        failures.append("the ODS sheet opened no review")
        to_list(page)
        return
    tally = review.locator("p[aria-live] strong")
    _wears(
        page,
        {
            ".territorio-ods-review__actions > :first-child": (True, None, None, font),
            ".territorio-ods-review__actions > :last-child": (True, None, None, font),
            ".territorio-ods-review__classification > button": (True, None, None, font),
        },
        failures,
    )
    review.get_by_role("button", name="Omitir todos", exact=True).click()
    if not settles(
        page, lambda: tally.inner_text().startswith("0 por añadir"), timeout=2_000
    ):
        failures.append(f"«Omitir todos» left «{tally.inner_text()}»")
    review.get_by_role("button", name="Seleccionar válidos", exact=True).click()
    if not settles(
        page, lambda: tally.inner_text().startswith("1 por añadir"), timeout=2_000
    ):
        failures.append(f"«Seleccionar válidos» left «{tally.inner_text()}»")
    place_choice, sector_choice = "Salud · CESFAM", "División territorial · Sector"

    def offered():
        texts = page.locator(".vs__dropdown-option").all_text_contents()
        return [" ".join(text.split()) for text in texts]

    for number, name, choice, as_wanted in (
        (
            3,
            corrected,
            place_choice,
            lambda: {place_choice, sector_choice} & set(offered()) == {place_choice},
        ),
        (4, sector, sector_choice, lambda: offered() == [sector_choice]),
    ):
        row = review.get_by_role("article").filter(has_text=f"Fila {number} · {name}")
        label = f"Corregir clasificación de fila {number}"
        row.get_by_label(label, exact=True).click()
        if not settles(page, as_wanted, timeout=5_000):
            failures.append(f"«{label}» offers {offered()} for the {name!r} row (#405)")
        _pick(page, label, choice, failures, f"the {name!r} row", within=row)
        row.get_by_role("button", name="Aplicar clasificación", exact=True).click()
        invalid = row.locator(".territorio-ods-review__classification")
        if not settles(
            page, lambda invalid=invalid: invalid.count() == 0, timeout=10_000
        ):
            failures.append(
                f"«Aplicar clasificación» did not correct the {name!r} row's classification"
            )
    review.get_by_text(f"Fila 3 · {corrected}").click()
    settles(page, lambda: tally.inner_text().startswith("2 por añadir"), timeout=2_000)
    if review.locator('input[type="checkbox"]').count() != 3:
        failures.append("the ODS review shows a checkbox beyond each row's own")
    page.screenshot(path=str(SHOTS / "panels-ods-review.png"), full_page=False)
    page.get_by_role("button", name="Confirmar importación", exact=True).click()
    settles(page, lambda: review.count() == 0, timeout=10_000)
    to_list(page)
    stored = {record.get("name") for record in registry_features(page)}
    missing = [record for record in (ready, corrected) if record not in stored]
    if missing:
        failures.append(f"the reviewed ODS import did not write {missing}")
    # Through the route, not the list: opening its row would move the map.
    gone = _web_write(page, "DELETE", f"/apps/territorio/features/{exported['id']}", {})
    if gone.status != 200:
        failures.append(f"{sector!r} was not retired: HTTP {gone.status}")
    _reload_map(page)


def registered_assets(page):
    """The persisted inventory, excluding retired records and geographic boundaries."""
    division_ids = page.evaluate("""() => {
        const categories = JSON.parse(atob(document.getElementById('initial-state-territorio-taxonomy').value))
        return categories.filter(category => category.slug === 'division_territorial')
            .flatMap(category => category.subcategories.map(subcategory => subcategory.id))
    }""")
    return [
        feature
        for feature in registry_features(page)
        if not feature.get("retired")
        and feature.get("subcategoryId") not in division_ids
    ]


def _fixture(stored, token, suffix):
    """The served record of one of this run's fixtures, by the name it was given."""
    return next(record for record in stored if record["name"] == f"{token} {suffix}")


def _retire_fixtures(page, stored, failures):
    """Take an Análisis check's records out of the live Registry again."""
    for record in stored:
        status = _web_write(
            page, "DELETE", f"/index.php/apps/territorio/features/{record['id']}", {}
        ).status
        if status != 200:
            failures.append(
                f"Analytics fixture retirement failed: {record['id']} HTTP {status}"
            )


def _dropdown_rows(page, field):
    """[text, whether it only names a group] of each row the NcSelect `field` offers."""
    field.click()
    menu = page.locator(".vs__dropdown-menu").first
    if not settles(page, menu.is_visible, timeout=5_000):
        return []
    # An indent is part of the text: only the template's own spaces and line ends go.
    rows = menu.locator(".vs__dropdown-option").evaluate_all(
        """(rows) => rows.map((row) => [
            row.textContent.replace(/^[ \\n\\t]+|[ \\n\\t]+$/g, ''),
            row.classList.contains('vs__dropdown-option--disabled'),
        ])"""
    )
    field.press("Escape")
    return rows


def analytics_has_its_own_filters(page, failures):
    """#250: exercise real Registry records, independent filters and explicit transfer."""
    token = f"Analitica-{uuid.uuid4().hex[:8]}"
    square = {
        "type": "Polygon",
        "coordinates": [
            [
                [-70.8, -33.8],
                [-70.7, -33.8],
                [-70.7, -33.7],
                [-70.8, -33.7],
                [-70.8, -33.8],
            ]
        ],
    }
    point = {"type": "Point", "coordinates": [-70.75, -33.75]}
    definitions = [
        ("Farmacia", "salud", "farmacia", point),
        ("Sin ubicación", "salud", "cesfam", None),
        ("Zona", "educacion", "colegio", square),
        ("Sector A", "division_territorial", "sector", square),
        ("Sector B", "division_territorial", "sector", square),
        ("Área", "division_territorial", "custom_area", square),
        ("Unidad", "division_territorial", "unidad_vecinal", square),
    ]
    seeded = import_dataset(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {
                            "id": f"{token}-{index}",
                            "name": f"{token} {name}",
                            "category": category,
                            "subcategory": subcategory,
                        },
                        "geometry": geometry,
                    }
                    for index, (name, category, subcategory, geometry) in enumerate(
                        definitions
                    )
                ],
            }
        ),
        token,
        boundary=False,
    )
    if not seeded:
        failures.append("Analytics fixtures could not be saved to the Registry")
        return

    _reload_map(page)
    page.wait_for_timeout(500)
    stored = [
        record
        for record in registry_features(page)
        if record.get("name", "").startswith(token)
    ]
    if len(stored) != len(definitions):
        failures.append(
            f"Analytics seeded {len(stored)} records, not the {len(definitions)} defined"
        )
        return

    def total():
        return int(
            page.locator(".territorio-analisis__result-count strong").inner_text()
        )

    try:
        page.locator(SEARCH).fill("no-map-matches-this-query")
        page.wait_for_timeout(300)
        _pane(page, "Análisis")
        if total() != len(registered_assets(page)):
            failures.append(
                "Analytics inherited map search or counted geographic boundaries"
            )
        analysis = page.locator(".territorio-analisis")
        to_the_map, to_the_tabla = (
            analysis.get_by_role("button", name=name, exact=True)
            for name in ("Ver en el mapa", "Ver en la tabla")
        )
        filters = page.locator(TABLA_FILTERS)
        search = filters.get_by_label("Buscar en la tabla", exact=True)
        chip = page.get_by_role(
            "button", name="Quitar Resultados de Análisis", exact=True
        )

        def lists(what, names):
            """The Tabla holds `names` under the chip, or with None every live record
            and no chip (#475)."""
            live = _live_names(page)
            wanted = live if names is None else sorted(names)
            noun = "registro" if len(wanted) == 1 else "registros"
            said = f"{len(wanted)} {noun}" + (
                "" if names is None else f" de {len(live)}"
            )
            count = page.locator(TABLA_COUNT)
            if not settles(
                page,
                lambda: (
                    _tabla_names(page) == wanted
                    and count.inner_text() == said
                    and chip.count() == (0 if names is None else 1)
                ),
                timeout=5_000,
            ):
                failures.append(
                    f"{what} left {len(_tabla_names(page))} rows and {chip.count()} chips "
                    f"in the Tabla, not {len(wanted)} rows as «{said}» (#475)"
                )

        _search_analysis(page, token)
        if total() != 3:
            failures.append(
                f"Analytics query counted {total()}, expected three assets and no boundaries"
            )
        within = analysis.get_by_label("Dentro de", exact=True)

        def groups_offering(zone):
            """[index, label] of each «Dentro de» group whose rows offer the Zone.

            NcSelect has no option groups: a group's name is a row that cannot be
            picked, and the rows after it, up to the next such row, are its options.
            """
            held, group = [], None
            for index, (said, is_group) in enumerate(_dropdown_rows(page, within)):
                if is_group:
                    group = [index, said]
                elif group and said == zone["name"]:
                    held.append(group)
            return held

        # #321: one option group per Subcategory, named as the served taxonomy names it.
        labels = {
            subcategory["id"]: f"{category['label']} · {subcategory['label']}"
            for category in served_taxonomy(page)
            for subcategory in category["subcategories"]
        }
        zones = {
            suffix: _fixture(stored, token, suffix)
            for suffix in ("Zona", "Sector A", "Sector B", "Área")
        }
        for zone in zones.values():
            held = groups_offering(zone)
            if [label for _, label in held] != [labels[zone["subcategoryId"]]]:
                failures.append(
                    f"«Dentro de» offered {zone['name']} under {held}, "
                    f"not once under {labels[zone['subcategoryId']]!r}"
                )
        sector_a = groups_offering(zones["Sector A"])
        if len(sector_a) != 1 or sector_a != groups_offering(zones["Sector B"]):
            failures.append("«Dentro de» did not list both Sectors under one group")
        _pick(
            page,
            "Dentro de",
            _fixture(stored, token, "Sector A")["name"],
            failures,
            "the «Dentro de» filter",
        )
        if total() != 2:
            failures.append(
                "Sector filtering omitted the polygon asset or kept the location-less record"
            )
        analysis.get_by_role(
            "button", name=f"Quitar filtro {token} Sector A", exact=True
        ).click()
        # #321: an ordinary drawn Zone is a «Dentro de» area too. Of the fixtures, only
        # the Farmacia lies inside the Zona, which is not counted inside itself.
        zone, inside = _fixture(stored, token, "Zona"), [f"{token} Farmacia"]
        _pick(page, "Dentro de", zone["name"], failures, "the «Dentro de» filter")
        salud = analysis.get_by_role("button", name=f"Salud: {len(inside)}", exact=True)
        if not settles(
            page, lambda: total() == len(inside) and salud.count() == 1, timeout=5_000
        ):
            failures.append(
                f"«Dentro de» {zone['name']} counted {total()}, not the {len(inside)} Feature inside it"
            )
        to_the_map.click()
        drawn = [zone["name"], *inside]

        def shows_the_zone_and_its_features():
            texts = page.locator(ROWS).all_inner_texts()
            return len(texts) == len(drawn) and all(
                any(name in text for text in texts) for name in drawn
            )

        if not settles(page, shows_the_zone_and_its_features, timeout=5_000):
            failures.append(
                f"«Ver en el mapa» from {zone['name']} did not show {drawn}: "
                f"{page.locator(ROWS).count()} rows"
            )
        _pane(page, "Análisis")
        to_the_tabla.click()
        lists(f"«Ver en la tabla» inside {zone['name']}", inside)
        _pane(page, "Análisis")
        analysis.get_by_role(
            "button", name=f"Quitar filtro {zone['name']}", exact=True
        ).click()
        analysis.get_by_role("button", name="Salud: 2", exact=True).click()
        if total() != 2:
            failures.append("clicking a category bar did not filter Analytics")
        analysis.get_by_role("button", name="Quitar filtro Salud", exact=True).click()
        # #475: the three, the one with no location included, whatever the Tabla was
        # narrowed to before.
        counted = [f"{token} {name}" for name in ("Farmacia", "Sin ubicación", "Zona")]
        _pane(page, "Tabla")
        search.fill("nada-de-esto")
        sector = zones["Sector A"]["name"]
        _pick(page, "Sector", sector, failures, "the Tabla's Sector list", filters)
        _pane(page, "Análisis")
        to_the_tabla.click()
        lists("«Ver en la tabla»", counted)
        if search.input_value() != "" or filters.get_by_text("Todos").count() != 1:
            failures.append("«Ver en la tabla» left the Tabla's search or Sector set")
        page.screenshot(path=str(SHOTS / "tabla-selection.png"), full_page=False)
        search.fill("farmacia")
        lists("«farmacia» typed over the selection", inside)
        search.fill("")
        # Mapa still holds the selection it was given before, and the Tabla its own.
        _pane(page, "Mapa")
        if not settles(page, shows_the_zone_and_its_features, timeout=5_000):
            failures.append("«Ver en la tabla» changed the selection on Mapa (#475)")
        _pane(page, "Tabla")
        lists("back from Mapa, the Tabla", counted)
        chip.click()
        lists("removing «Resultados de Análisis»", None)
        _pane(page, "Análisis")
        to_the_tabla.click()
        search.fill("nada-de-esto")
        page.get_by_role("button", name="Ver todos", exact=True).click()
        lists("«Ver todos» over a selection", None)
        _pane(page, "Análisis")
        analysis.get_by_role("button", name="Sin ubicación", exact=False).click()
        if total() != 1:
            failures.append(
                "the missing-location action did not select the unlocated asset"
            )
        to_the_map.click()
        page.wait_for_timeout(500)
        if not settles(page, lambda: page.locator(SEARCH).input_value() == "", 5_000):
            failures.append(
                "«Ver en el mapa» left a query in the search box that the list does not apply"
            )
        # The selection is Mapa's: the Tabla is narrowed only by what is on it (#469).
        if not page.locator(".territorio-analysis-selection").is_visible():
            failures.append("«Ver en el mapa» brought no selection to Mapa")
        _pane(page, "Tabla")
        live = _live_names(page)
        if not settles(page, lambda: _tabla_names(page) == live, timeout=5_000):
            failures.append(
                f"with a selection from Análisis on Mapa the Tabla drew {len(_tabla_names(page))} "
                f"rows, the Registry serves {len(live)} (#469)"
            )
        _pane(page, "Análisis")
        if total() != 1:
            failures.append("Analytics lost its filter when visiting the map")
        if analysis.get_by_role("button", name="Exportar", exact=True).count() != 0:
            failures.append("Análisis has an «Exportar» of its own (#475)")
        _pane(page, "Mapa")
        written, scope = _exported(page)
        names = [feature["properties"]["name"] for feature in written]
        if names != [f"{token} Sin ubicación"]:
            failures.append(f"Mapa exported another selection than Análisis's: {names}")
        said = f"selección de Análisis, «{token}», Sin ubicación"
        if scope != said:
            failures.append(f"the Export log is told {scope!r}, not {said!r} (#475)")
        _the_zone_around_is_not_exported(page, token, failures)
        _pane(page, "Análisis")
        _search_analysis(page, "nada-de-esto")
        if not settles(
            page,
            lambda: (
                total() == 0 and to_the_map.is_disabled() and to_the_tabla.is_disabled()
            ),
            timeout=5_000,
        ):
            failures.append(
                f"with {total()} places counted «Ver en la tabla» or «Ver en el mapa» is on"
            )
        _search_analysis(page, token)
        analysis.get_by_role("button", name="Limpiar", exact=True).click()
        _search_analysis(page, token)
        page.screenshot(path=str(SHOTS / "analytics-desktop.png"), full_page=False)
        original_size = page.viewport_size
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(400)
        _more_filters(page)
        if analysis.evaluate("node => node.scrollWidth > node.clientWidth + 1"):
            failures.append("Analytics overflows horizontally on a 390px screen")
        _parts_fit(
            page, "at 390x844 on Análisis", (*ANALYSIS_FILTERS, *MORE_FILTERS), failures
        )
        _pick(
            page,
            "Dentro de",
            _fixture(stored, token, "Área")["name"],
            failures,
            "the «Dentro de» filter",
        )
        if total() != 2:
            failures.append(
                "the mobile «Dentro de» a Custom area did not include both overlapping assets"
            )
        page.screenshot(path=str(SHOTS / "analytics-mobile.png"), full_page=False)
        page.set_viewport_size(original_size)
        analysis.get_by_role("button", name="Limpiar", exact=True).click()
        _pane(page, "Mapa")
        page.get_by_role("button", name="Ver todo el mapa", exact=True).click()
        # #321: a Zone whose Subcategory the taxonomy lacks is still offered, under an
        # empty label; two such Subcategories stay two groups.
        missing = 1 + max(labels)
        orphans = {zones["Zona"]["id"]: missing, zones["Área"]["id"]: missing + 1}

        def orphan(records):
            for record in records:
                if record["id"] in orphans:
                    record["subcategoryId"] = orphans[record["id"]]
            return records

        page.route(
            "**/apps/territorio/",
            lambda route: _serve_records(route, orphan),
            times=1,
        )
        _reload_map(page)
        _pane(page, "Análisis")
        offered = {}

        def orphans_offered():
            offered.update(
                (suffix, groups_offering(zones[suffix])) for suffix in ("Zona", "Área")
            )
            return all(len(groups) == 1 for groups in offered.values())

        settles(page, orphans_offered, timeout=5_000)
        unclassified = f"{len(orphans)} sin clasificación reconocible."
        if analysis.get_by_text(unclassified, exact=True).count() != 1:
            failures.append(f"Análisis does not say «{unclassified}» (#474)")
        if [label for _, label in offered["Zona"]] != [""]:
            failures.append(
                f"«Dentro de» offered {zones['Zona']['name']}, filed under a Subcategory "
                f"the taxonomy lacks, under {offered['Zona']}, not once under an empty label"
            )
        elif offered["Zona"] == offered["Área"]:
            failures.append(
                "«Dentro de» put two Zones of two Subcategories the taxonomy lacks in one group"
            )
        _reload_map(page)
        _pane(page, "Mapa")
        _a_places_sector_is_its_stored_assignment(page, token, stored, failures)
        page.locator(SEARCH).fill("")
    finally:
        _retire_fixtures(page, stored, failures)
        _reload_map(page)


def _the_zone_around_is_not_exported(page, token, failures):
    """#500: inside a Unidad Vecinal, which an ODS file cannot hold, «Ver en el mapa» draws it
    around the places counted, and «Exportar» says that count and downloads the ODS."""
    analysis = page.locator(".territorio-analisis")
    unidad, inside = f"{token} Unidad", f"{token} Farmacia"
    _pane(page, "Análisis")
    analysis.get_by_role("button", name="Limpiar", exact=True).click()
    _search_analysis(page, inside)
    _pick(page, "Dentro de", unidad, failures, "the «Dentro de» filter")
    counted = analysis.locator(".territorio-analisis__result-count strong").inner_text()
    if counted != "1":
        failures.append(f"Análisis counted {counted} places inside {unidad}, not 1")
    analysis.get_by_role("button", name="Ver en el mapa", exact=True).click()
    for name in (unidad, inside):
        if not settles(page, lambda name=name: rows_holding(page, name).count() == 1):
            failures.append(f"«Ver en el mapa» did not bring {name!r} to Mapa")
    _more(page, "Exportar")
    dialog = page.get_by_role("dialog", name="Exportar")
    said = dialog.locator(".territorio-export__count strong").inner_text()
    if said != counted:
        failures.append(
            f"«Exportar» says {said} records, Análisis counted {counted} (#500)"
        )
    dialog.get_by_text("ODS — planilla").click()
    try:
        with page.expect_download(timeout=10_000) as download:
            dialog.get_by_role("button", name="Exportar", exact=True).click()
        if not download.value.suggested_filename.endswith(".ods"):
            failures.append(
                f"the ODS export arrived as {download.value.suggested_filename!r} (#500)"
            )
    except PlaywrightTimeout:
        refusal = dialog.locator(".notecard").all_inner_texts()
        failures.append(f"the ODS export downloaded nothing: {refusal} (#500)")
        dialog.get_by_role("button", name="Cancelar", exact=True).click()
    dialog.wait_for(state="hidden", timeout=10_000)


def _compared_sectors(page):
    """Análisis's table of the Sectores: {row's name: [people, places, rate]}, its total included."""
    return page.locator(".territorio-analisis__sectors").evaluate_all(
        """(tables) => Object.fromEntries(tables.flatMap((table) => [...table.querySelectorAll(
            'tbody tr, tfoot tr'
        )]).map((row) => {
            const [name, ...figures] = [...row.cells].map((cell) => cell.innerText.trim().replace(/\\s+/g, ' '))
            return [name, figures]
        }))"""
    )


def _square(west, east):
    ring = [[west, -33.8], [east, -33.8], [east, -33.7], [west, -33.7]]
    return {"type": "Polygon", "coordinates": [[*ring, ring[0]]]}


def _point(east):
    return {"type": "Point", "coordinates": [east, -33.75]}


def _store_fixtures(page, token, definitions, stored, failures):
    """Write each (name, (Category, Subcategory) slugs, geometry, fields) through the web,
    adding its record to `stored`; whether the Registry took every one."""
    subcategories = {
        (category["slug"], subcategory["slug"]): subcategory["id"]
        for category in served_taxonomy(page)
        for subcategory in category["subcategories"]
    }
    for name, slugs, geometry, fields in definitions:
        answer = _web_write(
            page,
            "POST",
            "/index.php/apps/territorio/features",
            {
                "name": f"{token} {name}",
                "subcategoryId": subcategories[slugs],
                "geometry": geometry,
                **fields,
            },
        )
        if not answer.ok:
            failures.append(f"the Registry refused {name!r} with HTTP {answer.status}")
            return False
        stored.append(answer.json())
    return True


def _analysis_of(page, records):
    """Open Análisis on a page served only the given records, until CHANGES_READ is unrouted.

    The change feed is cut to them too: a Sector drawn or retired reassigns the records
    other checks left inside it, and the feed would add those to the page.
    """
    ids = {record["id"] for record in records}

    def serve_changes(route):
        response = route.fetch()
        data = response.json()
        data["features"] = [
            record for record in data["features"] if record["id"] in ids
        ]
        route.fulfill(response=response, json=data)

    page.route(CHANGES_READ, serve_changes)
    page.route(
        "**/apps/territorio/",
        lambda route: _serve_records(
            route,
            lambda served: [record for record in served if record["id"] in ids],
        ),
        times=1,
    )
    _reload_map(page)
    _pane(page, "Análisis")


def analytics_compares_the_sectors(page, failures):
    """#473: people, places and places per 1,000 people, Sector beside Sector.

    The page is served this check's own records alone, so the total row is known. The
    expected figures are worked out by hand from the definitions below: Norte holds 3
    places for 1.200 people (2,5), Sur 2 for 3.000 (0,7), and «Ambos» lies in both.
    """
    token = f"Compara-{uuid.uuid4().hex[:8]}"
    sector = "division_territorial", "sector"
    farmacia = "salud", "farmacia"
    colegio = "educacion", "colegio"
    definitions = [
        ("Norte", sector, _square(-70.8, -70.7), {"population": 1200}),
        ("Sur", sector, _square(-70.75, -70.65), {"population": 3000}),
        ("Cero", sector, _square(-70.6, -70.55), {"population": 0}),
        ("Nuevo", sector, _square(-70.5, -70.45), {}),
        (
            "Oeste",
            ("division_territorial", "custom_area"),
            _square(-70.79, -70.76),
            {},
        ),
        ("Uno", farmacia, _point(-70.78), {}),
        ("Dos", farmacia, _point(-70.77), {}),
        ("Ambos", colegio, _point(-70.72), {}),
        ("Tres", colegio, _point(-70.67), {}),
        ("Cuatro", farmacia, _point(-70.57), {}),
        ("Cinco", colegio, _point(-70.47), {}),
        ("Fuera", colegio, _point(-70.3), {}),
    ]
    stored = []
    try:
        if _store_fixtures(page, token, definitions, stored, failures):
            _the_sectors_are_compared(page, token, stored, failures)
    finally:
        page.unroute(CHANGES_READ)
        _retire_fixtures(page, stored, failures)
        _reload_map(page)


def _the_sectors_are_compared(page, token, stored, failures):
    """The steps of analytics_compares_the_sectors(), on the records it stored."""
    norte, sur, cero, nuevo = (
        f"{token} {name}" for name in ("Norte", "Sur", "Cero", "Nuevo")
    )
    total = "Todos los sectores"
    analysis = page.locator(".territorio-analisis")
    search = page.locator(ANALYSIS_SEARCH)

    def opens_with(names):
        """Open Análisis on a page served only the named records."""
        _analysis_of(page, [_fixture(stored, token, name) for name in names])

    def shows(expected, when):
        if not settles(
            page, lambda: _compared_sectors(page) == expected, timeout=5_000
        ):
            failures.append(
                f"{when}, Análisis compares {_compared_sectors(page)}, not {expected} (#473)"
            )

    def counted(count, when):
        shown = page.locator(".territorio-analisis__result-count strong")
        if not settles(page, lambda: shown.inner_text() == str(count), timeout=5_000):
            failures.append(
                f"{when}, Análisis counts {shown.inner_text()}, not {count} (#473)"
            )

    def marks(names, when):
        rows = analysis.locator(".territorio-analisis__sector--chosen")
        pressed = analysis.locator(
            '.territorio-analisis__sectors [aria-pressed="true"]'
        )
        if not settles(
            page,
            lambda: (
                rows.locator("th").all_inner_texts()
                == pressed.all_inner_texts()
                == names
            ),
            timeout=5_000,
        ):
            failures.append(
                f"{when}, the marked rows are {rows.locator('th').all_inner_texts()} and the pressed "
                f"buttons {pressed.all_inner_texts()}, not {names} (#473)"
            )

    def fits(when):
        """The table lies inside its section, which lies inside Análisis."""
        table = analysis.locator(".territorio-analisis__sectors")
        if not settles(
            page,
            lambda: table.evaluate(
                """(table) => {
                    const right = (element) => element.getBoundingClientRect().right
                    return right(table) <= right(table.parentElement)
                        && right(table.parentElement) <= right(table.closest('.territorio-analisis'))
                }"""
            ),
            timeout=5_000,
        ):
            failures.append(f"{when}, the Sectores table is cut off (#473)")

    opens_with([record["name"].removeprefix(f"{token} ") for record in stored])
    without = "— Agregar"
    known = {
        norte: ["1.200", "3", "2,5"],
        sur: ["3.000", "2", "0,7"],
        cero: ["0", "1", "—"],
        nuevo: [without, "1", "—"],
        total: ["—", "6", "—"],
    }
    shows(known, "with no filter")
    bars = analysis.locator(
        ".territorio-analisis__sectors .territorio-analisis__track"
    ).evaluate_all(
        "(tracks) => tracks.map((track) => Math.round(100 * track.firstElementChild"
        ".getBoundingClientRect().width / track.getBoundingClientRect().width))"
    )
    if sorted(bars) != [27, 100]:
        failures.append(
            f"the bars of the two rates fill {bars} %, not 27 and 100 (#473)"
        )
    for sentence in ("sectores superpuestos", "necesidades de la población"):
        if analysis.get_by_text(sentence).count() > 0:
            failures.append(f"Análisis still explains «{sentence}» (#473)")

    salud = analysis.get_by_role("button", name="Salud: ", exact=False)
    salud.click()
    in_salud = {
        norte: ["1.200", "2", "1,7"],
        sur: ["3.000", "0", "0,0"],
        cero: ["0", "1", "—"],
        nuevo: [without, "0", "—"],
        total: ["—", "3", "—"],
    }
    shows(in_salud, "under the Category Salud")
    counted(3, "under the Category Salud")
    row = analysis.get_by_role("button", name=norte, exact=True)
    row.click()
    marks([norte], "after a click on Norte")
    counted(2, "after a click on Norte")
    shows(in_salud, "with Norte chosen under Salud")
    row.click()
    marks([], "after a second click on Norte")
    counted(3, "after a second click on Norte")
    analysis.get_by_role("cell", name="3.000", exact=True).click()
    marks([sur], "after a click on Sur's people")
    analysis.get_by_role("button", name="Limpiar", exact=True).click()
    marks([], "with the filters cleared")

    _more_filters(page)
    search.fill("ambos")
    shows(
        {
            norte: ["1.200", "1", "0,8"],
            sur: ["3.000", "1", "0,3"],
            cero: ["0", "0", "—"],
            nuevo: [without, "0", "—"],
            total: ["—", "1", "—"],
        },
        "searching the place two Sectors share",
    )
    search.fill("nada-se-llama-asi")
    shows(
        {
            norte: ["1.200", "0", "0,0"],
            sur: ["3.000", "0", "0,0"],
            cero: ["0", "0", "—"],
            nuevo: [without, "0", "—"],
            total: ["—", "0", "—"],
        },
        "with no place that matches",
    )
    search.fill("")
    _pick(page, "Dentro de", f"{token} Oeste", failures, "the «Dentro de» filter")
    shows(
        {
            norte: ["1.200", "2", "1,7"],
            sur: ["3.000", "0", "0,0"],
            cero: ["0", "0", "—"],
            nuevo: [without, "0", "—"],
            total: ["—", "2", "—"],
        },
        "inside a Custom area",
    )
    marks([], "with a Custom area chosen")
    analysis.get_by_role("button", name="Limpiar", exact=True).click()

    shown = page.viewport_size
    page.set_viewport_size({"width": 390, "height": 844})
    fits("at 390x844")
    page.set_viewport_size(shown)

    analysis.get_by_role(
        "button", name=f"Agregar la población inscrita de {nuevo}", exact=True
    ).click()
    population = form_field(page, "Población inscrita")
    if not settles(page, lambda: population.count() == 1, timeout=5_000):
        failures.append("«Agregar» did not open the Sector's form (#473)")
        return
    if form_field(page, "Nombre").input_value() != nuevo:
        failures.append("«Agregar» opened another record's form (#473)")
    marks([], "after «Agregar»")
    fits("beside the open form")
    population.fill("900")
    save(page, failures, "the Sector's population")
    shows(
        {**known, nuevo: ["900", "1", "1,1"], total: ["5.100", "6", "1,2"]},
        "with every population known",
    )
    served = (registry_feature(page, nuevo) or {}).get("population")
    if served != 900:
        failures.append(f"the Registry holds {served!r} people, not 900 (#473)")
    page.screenshot(path=str(SHOTS / "analytics-sectors.png"), full_page=False)
    dismiss(page)

    opens_with(["Cero", "Cuatro"])
    shows(
        {cero: ["0", "1", "—"], total: ["0", "1", "—"]}, "when the people add up to 0"
    )
    wear_the_stand_in_theme(page)
    analysis.get_by_role("button", name=cero, exact=True).click()
    # The filter's chip moves the row from under the pointer, so point at it again.
    marks([cero], "under the stand-in theme")
    analysis.locator(".territorio-analisis__sectors tbody td").first.hover()
    theme = STAND_IN_THEME
    surface, ink = theme["--color-main-background"], theme["--color-main-text"]
    chosen = theme["--color-primary-element-light"]
    font, small = theme["--default-font-size"], theme["--font-size-small"]
    _wears(
        page,
        {
            ".territorio-analisis__sectors thead th": (None, surface, None, small),
            ".territorio-analisis__sectors tbody td": (None, chosen, ink, font),
            ".territorio-analisis__sector": (True, chosen, None, font),
            ".territorio-analisis__sectors tfoot td": (None, surface, ink, font),
        },
        failures,
    )
    opens_with(["Cuatro"])
    if not settles(
        page,
        lambda: analysis.get_by_text("Sin sectores.", exact=True).count() == 1,
        timeout=5_000,
    ):
        failures.append("Análisis does not say «Sin sectores.» without one (#473)")


def analytics_narrows_by_every_filter(page, failures):
    """#474: each filter of Análisis changes the count, the Sectores table and the bars.

    The page is served this check's own records alone. By the definitions below, Norte
    holds the Farmacia, the Cesfam and the Ciclovía; the Colegio and the Plaza lie outside
    it; the Taller has no location.
    """
    token = f"Filtra-{uuid.uuid4().hex[:8]}"
    route = {"type": "LineString", "coordinates": [[-70.75, -33.75], [-70.72, -33.75]]}
    colegio = "educacion", "colegio"
    definitions = [
        (
            "Norte",
            ("division_territorial", "sector"),
            _square(-70.8, -70.7),
            {"population": 1000},
        ),
        ("Farmacia", ("salud", "farmacia"), _point(-70.78), {}),
        ("Cesfam", ("salud", "cesfam"), _point(-70.77), {}),
        ("Ciclovía", ("movilidad_transporte", "ciclovia"), route, {}),
        ("Colegio", colegio, _point(-70.3), {}),
        ("Plaza", ("deporte_recreacion", "plaza"), _square(-70.4, -70.35), {}),
        ("Taller", colegio, None, {}),
    ]
    stored, shown = [], page.viewport_size
    try:
        if _store_fixtures(page, token, definitions, stored, failures):
            _the_filters_narrow(page, token, stored, failures)
    finally:
        page.unroute(CHANGES_READ)
        page.set_viewport_size(shown)
        _retire_fixtures(page, stored, failures)
        _reload_map(page)


def _the_filters_narrow(page, token, stored, failures):
    """The steps of analytics_narrows_by_every_filter(), on the records it stored."""
    norte = f"{token} Norte"
    analysis = page.locator(".territorio-analisis")
    more, search = page.locator(MORE), page.locator(ANALYSIS_SEARCH)
    location = analysis.get_by_label("Ubicación", exact=True)
    taxonomy = [
        category
        for category in served_taxonomy(page)
        if category["slug"] != "division_territorial"
    ]
    # What the Registry calls each Category and Subcategory filed here, by slug.
    called = {
        entry["slug"]: entry["label"]
        for category in taxonomy
        for entry in (*category["subcategories"], category)
    }
    salud, educacion = called["salud"], called["educacion"]
    farmacia, cesfam = called["farmacia"], called["cesfam"]

    def press(name):
        analysis.get_by_role("button", name=name, exact=True).click()

    def reads():
        """The count, the chips, Norte's places, the bars that hold a place, and what is to review."""
        return analysis.evaluate(
            """(analysis, norte) => {
                const text = (element) => element.innerText.trim().replace(/\\s+/g, ' ')
                const all = (selector) => [...analysis.querySelectorAll(selector)]
                const counts = (selector, name) => Object.fromEntries(all(selector)
                    .map((button) => [text(button.querySelector(name)), Number(text(button.querySelector('strong')))]))
                const row = all('.territorio-analisis__sectors tbody tr').find((row) => text(row).startsWith(norte))
                return {
                    count: all('.territorio-analisis__result-count').map(text)[0],
                    chips: all('.territorio-analisis__chip').map(text),
                    norte: row && text(row.cells[2]),
                    heading: all('#analysis-categories').map(text)[0],
                    bars: Object.fromEntries(Object.entries(
                        counts('.territorio-analisis__bar', '.territorio-analisis__bar-label')
                    ).filter(([, total]) => total > 0)),
                    review: counts('.territorio-analisis__metric', '.territorio-analisis__metric-label'),
                }
            }""",
            norte,
        )

    def shows(when, **expected):
        def differs():
            got = reads()
            return {key: got[key] for key in expected if got[key] != expected[key]}

        if not settles(page, lambda: not differs(), timeout=5_000):
            failures.append(
                f"{when}, Análisis shows {differs()}, not {expected} (#474)"
            )

    def says(text, when):
        if not settles(page, lambda: more.inner_text().strip() == text, timeout=5_000):
            failures.append(
                f"{when}, the button says {more.inner_text()!r}, not {text!r} (#474)"
            )

    def picks(label, option):
        _pick(page, label, option, failures, f"the «{label}» filter", analysis)

    def offers(expected, when):
        rows = [said for said, _ in _dropdown_rows(page, location)]
        if rows != expected:
            failures.append(f"{when}, «Ubicación» offers {rows}, not {expected} (#474)")

    _analysis_of(page, stored)
    everything = {
        "count": "6 de 6 lugares",
        "chips": [],
        "norte": "3",
        "heading": "Categorías",
        "bars": {
            salud: 2,
            educacion: 2,
            called["deporte_recreacion"]: 1,
            called["movilidad_transporte"]: 1,
        },
        "review": {"Sin ubicación": 1, "Fuera de los sectores": 2},
    }
    shows("with no filter", **everything)
    drawn = analysis.locator(".territorio-analisis__bar-label").all_inner_texts()
    if drawn != [category["label"] for category in taxonomy]:
        failures.append(f"«Categorías» draws {drawn}, not a bar per Category (#474)")
    for gone in (
        "Explore los activos",
        "Selecciona una barra",
        "Inventario del centro",
    ):
        if analysis.get_by_text(gone).count() > 0:
            failures.append(f"Análisis still says «{gone}» (#474)")

    # «Categoría»: every Category, its Subcategories indented under it.
    rows = _dropdown_rows(page, analysis.get_by_label("Categoría", exact=True))
    tree = [["Todas", False]]
    for category in taxonomy:
        tree.append([category["label"], False])
        tree += [
            ["\u00a0\u00a0\u00a0" + subcategory["label"], False]
            for subcategory in category["subcategories"]
        ]
    if rows != tree:
        failures.append(f"«Categoría» offers {rows}, not {tree} (#474)")
    picks("Categoría", farmacia)
    only_farmacia = {
        "count": "1 de 6 lugares",
        "chips": [f"{salud} · {farmacia}"],
        "norte": "1",
        "heading": "Subcategorías",
        "bars": {farmacia: 1},
    }
    shows("under a Subcategory picked in «Categoría»", **only_farmacia)
    press(f"{farmacia}: 1")
    in_salud = {
        "count": "2 de 6 lugares",
        "chips": [salud],
        "norte": "2",
        "heading": "Subcategorías",
        "bars": {farmacia: 1, cesfam: 1},
    }
    shows("after a second click on the Subcategory's bar", **in_salud)
    press(f"Quitar filtro {salud}")
    shows("with the Category's chip removed", **everything)
    press(f"{salud}: 2")
    shows("after a click on the Category's bar", **in_salud)
    press(f"{farmacia}: 1")
    shows("after a click on the Subcategory's bar", **only_farmacia)
    press("Limpiar")
    shows("after «Limpiar»", **everything)

    # Tipo, Ubicación and Buscar, behind «Más filtros».
    says("Más filtros", "with no filter")
    if search.count() > 0:
        failures.append("Buscar shows before «Más filtros» is opened (#474)")
    more.click()
    says("Menos filtros", "once opened")
    for kind, count, inside in (("Lugar", 4, "2"), ("Línea", 1, "1"), ("Área", 1, "0")):
        picks("Tipo", kind)
        shows(
            f"with Tipo «{kind}»",
            count=f"{count} de 6 lugares",
            chips=[kind],
            norte=inside,
        )
    says("Menos filtros (1)", "with one filter behind it")
    press("Quitar filtro Área")
    bounded = [
        "Con ubicación",
        "En un sector",
        "Fuera de los sectores",
        "Sin ubicación",
    ]
    offers(["Todas", *bounded], "with a Sector drawn")
    for where, count, inside in zip(bounded, (5, 3, 2, 1), ("3", "3", "0", "0")):
        picks("Ubicación", where)
        shows(
            f"with Ubicación «{where}»",
            count=f"{count} de 6 lugares",
            chips=[where],
            norte=inside,
            review=everything["review"],
        )

    # One chip per filter, in the order of the filters, and each goes on its own.
    picks("Categoría", farmacia)
    picks("Dentro de", norte)
    picks("Tipo", "Lugar")
    picks("Ubicación", "En un sector")
    search.fill(token)
    chips = [
        f"{salud} · {farmacia}",
        norte,
        f"«{token}»",
        "Lugar",
        "En un sector",
    ]
    shows("with the five filters", count="1 de 6 lugares", chips=chips)
    says("Menos filtros (3)", "with the five filters")
    more.click()
    says("Más filtros (3)", "closed over three filters")
    press(f"Quitar filtro {chips[0]}")
    shows("without «Categoría»", count="2 de 6 lugares", chips=chips[1:])
    press("Quitar filtro Lugar")
    shows("without Tipo", count="3 de 6 lugares", chips=[*chips[1:3], chips[4]])
    says("Más filtros (2)", "without Tipo")
    press("Limpiar")
    shows("after «Limpiar» over the rest", **everything)
    says("Más filtros", "after «Limpiar» over the rest")

    # «Por revisar» counts under the other filters, and a click sets Ubicación.
    press("2 Fuera de los sectores")
    outside = {"chips": ["Fuera de los sectores"], "review": everything["review"]}
    shows("after a click on «Fuera de los sectores»", count="2 de 6 lugares", **outside)
    says("Menos filtros (1)", "after a click in «Por revisar»")
    press("2 Fuera de los sectores")
    shows("after a second click on it", **everything)
    press("1 Sin ubicación")
    shows(
        "after a click on «Sin ubicación»", count="1 de 6 lugares", bars={educacion: 1}
    )
    press("Limpiar")
    press(f"{educacion}: 2")
    one_each = {"Sin ubicación": 1, "Fuera de los sectores": 1}
    shows("under the Category Educación", count="2 de 6 lugares", review=one_each)
    press("Limpiar")

    search.fill("nada-se-llama-asi")
    shows("with no place that matches", count="0 de 6 lugares", norte="0", bars={})
    if analysis.get_by_text("Nada coincide.", exact=True).count() != 1:
        failures.append("Análisis does not say «Nada coincide.» (#474)")
    if analysis.locator(BARS).count() > 0:
        failures.append("the bars stay beside «Nada coincide.» (#474)")
    press("Limpiar")
    page.screenshot(path=str(SHOTS / "analytics-filters.png"), full_page=False)

    # On a phone every filter, the table and the bars are used where they are.
    page.set_viewport_size(PHONE)
    if not settles(page, page.locator(MENU).is_visible, timeout=5_000):
        failures.append(f"at 390x844 on Análisis, {MENU} is not on screen")
    _parts_fit(
        page, "at 390x844 on Análisis", (*ANALYSIS_FILTERS, *MORE_FILTERS), failures
    )
    page.screenshot(path=str(SHOTS / "analytics-filters-mobile.png"), full_page=False)
    picks("Categoría", salud)
    picks("Ubicación", "En un sector")
    analysis.get_by_role("button", name=norte, exact=True).click()
    press(f"{farmacia}: 1")
    shows(
        "on a phone",
        count="1 de 6 lugares",
        chips=[f"{salud} · {farmacia}", norte, "En un sector"],
        bars={farmacia: 1},
    )
    cut = analysis.evaluate(
        """(analysis) => [...analysis.querySelectorAll('*')].filter((element) => {
            const box = element.getBoundingClientRect()
            return box.width > 0 && (box.right > innerWidth || box.left < 0)
        }).map((element) => element.className)"""
    )
    if cut:
        failures.append(f"at 390x844 Análisis cuts off {cut} (#474)")
    analysis.locator(".territorio-analisis__charts").screenshot(
        path=str(SHOTS / "analytics-bars-mobile.png")
    )

    # The one Sector is retired by someone else while two filters rest on it.
    retired = _fixture(stored, token, "Norte")
    _retire_fixtures(page, [retired], failures)
    stored.remove(retired)
    press(f"Quitar filtro {salud} · {farmacia}")
    if not settles(page, lambda: reads()["norte"] is None):
        failures.append("the retired Sector stayed in Análisis (#474)")
    shows(
        "with its Sector retired",
        count="0 de 6 lugares",
        chips=["Dentro de: No disponible", "En un sector"],
    )
    chosen = analysis.locator(".vs__selected").all_text_contents()
    if [said.strip() for said in chosen].count("No disponible") != 2:
        failures.append(f"with its Sector retired, the filters read {chosen} (#474)")
    press("Limpiar")
    shows("with no Sector drawn", review={"Sin ubicación": 1})
    limitless = "Sin límites para comparar"
    offers(
        ["Todas", "Con ubicación", "Sin ubicación", limitless], "with no Sector drawn"
    )
    picks("Ubicación", limitless)
    shows("with no Sector drawn", count="5 de 6 lugares", chips=[limitless])

    page.set_viewport_size({"width": 1400, "height": 900})
    _analysis_of(page, [])
    shows("with no place", count="0 de 0 lugares", review={"Sin ubicación": 0})
    if analysis.get_by_text("Todavía no hay lugares.", exact=True).count() != 1:
        failures.append("Análisis does not say «Todavía no hay lugares.» (#474)")


def _a_places_sector_is_its_stored_assignment(page, token, stored, failures):
    """#321, one Sector rule: outside Análisis a Sector is the stored one (ADR-0008).

    Sector A and Sector B cover the same square, so geometry alone cannot say
    which of them the Registry stored for the Farmacia inside both; the
    Registry's own answer is the expected value.
    """
    farmacia = _fixture(stored, token, "Farmacia")
    sectors = {
        r["id"]: r["name"] for r in stored if r["name"].startswith(f"{token} Sector ")
    }
    own = farmacia.get("sectorId")
    if own not in sectors:
        failures.append(
            f"the Registry stored {own!r} as the Farmacia's Sector, not A or B"
        )
        return
    other = next(sector for sector in sectors if sector != own)
    # Mapa and the Tabla each have a Sector list of their own (#469), under this one rule.
    sort_bar = page.locator(".territorio-list__sort-bar")
    filters = page.locator(TABLA_FILTERS)
    row = rows_holding(page, farmacia["name"])
    if not bring_into_the_list(page, farmacia["name"]):
        failures.append("Mapa's list never held the Farmacia")

    def tabla_shows(sector):
        names = sorted(
            r["name"]
            for r in registry_features(page)
            if not r["retired"] and r.get("sectorId") == sector
        )
        if not names:
            return page.get_by_text("Nada coincide.", exact=True).count() == 1
        return _tabla_names(page) == names

    for sector in (other, own):
        name = sectors[sector]
        _pane(page, "Mapa")
        _pick(page, "Sector", name, failures, "Mapa's Sector filter", sort_bar)
        if not settles(
            page,
            lambda sector=sector: row.count() == (1 if sector == own else 0),
            timeout=5_000,
        ):
            failures.append(
                f"with Mapa's Sector filter at {name} the list held the Farmacia {row.count()} times"
            )
        _pane(page, "Tabla")
        _pick(page, "Sector", "Todos", failures, "the Tabla's Sector list", filters)
        live = _live_names(page)
        if not settles(
            page, lambda live=live: _tabla_names(page) == live, timeout=5_000
        ):
            failures.append(
                f"with Mapa's Sector filter at {name} the Tabla drew "
                f"{len(_tabla_names(page))} rows, the Registry serves {len(live)} (#469)"
            )
        _pick(page, "Sector", name, failures, "the Tabla's Sector list", filters)
        if not settles(page, lambda sector=sector: tabla_shows(sector), timeout=5_000):
            failures.append(
                f"with its own Sector list at {name} the Tabla did not list the records stored there"
            )
    cells = [
        r.get("sector")
        for r in _tabla_table(page)["rows"]
        if r.get("name") == farmacia["name"]
    ]
    if cells != [sectors[own]]:
        failures.append(
            f"Tabla's Sector for the Farmacia read {cells}, not {sectors[own]!r}"
        )
    page.locator(f"{TABLA} tbody tr").filter(has_text=farmacia["name"]).click()
    chip = page.locator(".territorio-detail__place-chip", has_text="Sector:")
    if not settles(
        page,
        lambda: chip.count() == 1 and chip.inner_text() == f"Sector: {sectors[own]}",
        timeout=5_000,
    ):
        failures.append("the Farmacia's details did not name its stored Sector")
    dismiss(page)
    _pick(page, "Sector", "Todos", failures, "Mapa's Sector filter", sort_bar)


def _seed_places(page, dataset, places):
    """Import (name, lon, lat, category) Places as one Import batch through occ; its id, or None."""
    geojson = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {
                        "id": f"{dataset}-{n}",
                        "name": name,
                        "category": category and category[0],
                        "subcategory": category and category[1],
                    },
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                }
                for n, (name, lon, lat, category) in enumerate(places)
            ],
        }
    )
    if not import_dataset(geojson, dataset, boundary=False):
        return None
    newest = _import_batches(page)[0]
    return newest["id"] if newest["created"] == len(places) else None


def _undo_batch(page, batch, failures):
    """Undo an Import batch through the route «Deshacer» calls: its Places are Retired."""
    status = page.evaluate(
        """async (id) => (await fetch(`/index.php/apps/territorio/import/${id}/revert`, {
            method: 'POST',
            headers: { requesttoken: window.OC.requestToken },
        })).status""",
        batch,
    )
    if status != 200:
        failures.append(
            f"undoing Import batch {batch} answered {status}: its Places stay live"
        )


@contextmanager
def _at_seeded_places(page, dataset, places, failures):
    """Import `places`, reload and fly to the first from the search box; undo the batch after.

    Yields whether the map got there, with VIEW_RECORDER reading every View since.
    """
    batch = _seed_places(page, dataset, places)
    if batch is None:
        failures.append(f"could not import the Dataset {dataset!r} through occ (#313)")
        yield False
        return
    try:
        _reload_map(page)
        name = places[0][0]
        problem = "the page has no window.L, so nothing could read the View"
        if page.evaluate(VIEW_RECORDER):
            _, problem = _omnibox_pick(page, name, name)
            dismiss(page)
        if problem:
            failures.append(
                f"{name!r} could not be reached from the search box: {problem}"
            )
        yield problem is None
    finally:
        _undo_batch(page, batch, failures)


def _moved(page, act):
    """Do `act`, then wait for the map's next moveend."""
    seen = len(_views(page))
    act()
    settles(page, lambda: len(_views(page)) > seen)


def _listed_in_view(page):
    """What the list says: its «En esta vista» line, each Category's count, its row names."""
    headings = page.locator(".territorio-list__category").all_inner_texts()
    counts = dict(text.strip().rsplit(" · ", 1) for text in headings)
    return (
        page.locator(".territorio-list__in-view").inner_text().strip(),
        {label: int(count) for label, count in counts.items()},
        sorted(_listed_names(page)),
    )


def _served_in_view(page):
    """The same three readings, from what the Registry served inside the map's last View."""
    view = _last_view(page)
    labels = {
        subcategory["id"]: category["label"]
        for category in served_taxonomy(page)
        for subcategory in category["subcategories"]
    }
    inside = [
        feature
        for feature in registry_features(page)
        if not feature["retired"]
        and (box := _bounds_of(feature["geometry"])) is not None
        and _overlaps(view, box)
    ]
    counts = Counter(
        labels.get(f["subcategoryId"], "Clasificación desconocida") for f in inside
    )
    said = f"En esta vista · {len(inside)} {'lugar' if len(inside) == 1 else 'lugares'}"
    return said, dict(counts), sorted(feature["name"] for feature in inside)


def the_list_holds_what_is_in_view(page, failures):
    """#313: the list holds the live Features in the View, under a heading per Category.

    Three Places far from every other record: «Centro» and «Norte», in two Categories, share the
    first View; «Este» is a pan east. Each View's list is held against what the Registry served
    inside the bounds VIEW_RECORDER read off Leaflet: the count, each Category's count and the rows.
    Back from Tabla, where the map is hidden, the list keeps the last View.
    """
    centre, north, east = (
        f"Vista {place} {IN_VIEW}" for place in ("Centro", "Norte", "Este")
    )
    lat, lon = -33.66, -70.30
    places = [
        (centre, lon, lat, None),
        (north, lon, lat + 0.0003, (SEEDED_CATEGORY, SEEDED_SUB)),
        (east, lon + 0.009, lat, None),
    ]
    with _at_seeded_places(page, f"vista-{IN_VIEW}", places, failures) as there:
        if not there:
            return
        first = _served_in_view(page)
        if not settles(page, lambda: _listed_in_view(page) == first, timeout=5_000):
            failures.append(
                f"the list said {_listed_in_view(page)}, the Registry served {first} in the View"
            )

        _moved(page, lambda: _pane(page, "Tabla"))
        _moved(page, lambda: _pane(page, "Mapa"))
        if not settles(page, lambda: _listed_in_view(page) == first, timeout=5_000):
            failures.append(
                f"back from Tabla the list said {_listed_in_view(page)}, not {first}"
            )

        # Shift+arrow pans a long keyboard step east, until «Centro» is out of the View.
        page.locator(".leaflet-container").focus()
        for _ in range(12):
            if _last_view(page)["west"] > lon:
                break
            _moved(page, lambda: page.keyboard.press("Shift+ArrowRight"))
        then = _served_in_view(page)
        if then == first or east not in then[2]:
            failures.append(f"the pan east served {then}, so the pan was not checked")
            return
        if not settles(page, lambda: _listed_in_view(page) == then, timeout=5_000):
            failures.append(
                f"after a pan the list said {_listed_in_view(page)}, the Registry served {then}"
            )

        category = page.locator(".territorio-list__category").first
        said = category.inner_text()
        category.click()
        settles(page, lambda: category.get_attribute("aria-expanded") == "false")
        if (
            page.locator(ROWS).filter(has_text=east).count()
            or category.inner_text() != said
        ):
            failures.append(f"folding «{said}» left its rows or changed its count")
        category.click()
        if not settles(
            page, lambda: page.locator(ROWS).filter(has_text=east).count() == 1
        ):
            failures.append(f"unfolding «{said}» did not bring {east!r} back")

        page.locator(ROWS).filter(has_text=east).click()
        selected = page.locator(f"{PIN}.territorio-pin__dot--selected")
        if not settles(
            page,
            lambda: selected.count() == 1 and card_names(page, east),
        ):
            failures.append(
                f"a click on {east!r} in the list did not select it on the map"
            )
        dismiss(page)


def a_long_list_renders_as_it_scrolls(page, failures):
    """#313: with 2,000 Places in the View the list draws a page of rows, and more as it scrolls."""
    lat, lon = -33.68, -70.30
    places = [
        (
            f"Lote {IN_VIEW} {n:04d}",
            lon + n % 50 * 0.00006,
            lat + n // 50 * 0.00006,
            None,
        )
        for n in range(2000)
    ]
    with _at_seeded_places(page, f"lote-{IN_VIEW}", places, failures) as there:
        if not there:
            return
        served = _served_in_view(page)
        if len(served[2]) < len(places):
            failures.append(
                f"the View holds {len(served[2])} of the 2,000 Places, so nothing was checked"
            )
            return
        line = page.locator(".territorio-list__in-view")
        if not settles(
            page, lambda: line.inner_text().strip() == served[0], timeout=5_000
        ):
            failures.append(
                f"the list said {line.inner_text()!r}, the Registry served {served[0]!r}"
            )
        drawn = page.locator(ROWS).count()
        if not 0 < drawn <= len(places) // 10:
            failures.append(f"with 2,000 Places in view the list drew {drawn} rows")
        page.locator(".territorio-list__more").evaluate("node => node.scrollIntoView()")
        if not settles(page, lambda: drawn < page.locator(ROWS).count() < len(places)):
            failures.append(
                f"scrolling to the end of the list drew {page.locator(ROWS).count()} rows, after {drawn}"
            )


def _a_street_is_marked_whole(page, asks, live, whole, rows, failures):
    """#516: a street found while typing is marked with its row's line at once, and then with the whole
    one, which the view holds. An answer that comes after another choice, or after the mark is closed,
    changes nothing; a failure, or an answer with no piece, leaves the row's line. What OpenStreetMap
    itself found is asked no more about. `asks` is the caller's, and `whole` the requests it holds."""
    place, street, _ = rows
    avenue = _whole_avenue(street)
    box, mark = page.locator(SEARCH), page.locator(FOUND_STREET)
    osm = page.locator(".territorio-omnibox__osm")
    card = page.locator(".territorio-found-card")

    def marks(row, when):
        """Whether the mark is the line of `row`, each of its pieces, and the view holds it."""
        pieces = len(row["line"])
        if settles(
            page,
            lambda: (
                mark.count() == 1
                and mark.get_attribute("d").count("M") == pieces
                and _is_marked_whole(page, row)
            ),
            timeout=5_000,
        ):
            return True
        failures.append(f"{when} did not mark the street's {pieces} pieces (#516)")
        return False

    def choose(text):
        """Choose the street that `text` finds; the request for the whole of it, or None."""
        sent = len(whole)
        if (route := asks(text)) is None:
            return None
        route.fulfill(json={"rows": [street, place]})
        osm.get_by_role("option", name=street["name"]).click()
        if not settles(page, lambda: len(whole) == sent + 1, timeout=5_000):
            failures.append(
                f"choosing a street sent {len(whole) - sent} requests for the whole of it, not 1 (#516)"
            )
            return None
        return whole[-1] if marks(street, "choosing a street") else None

    def answer(route, **said):
        with page.expect_response(WHOLE_STREET_URL):
            route.fulfill(**said)
        painted(page)

    if not page.evaluate(LEAFLET_MAP_FINDER):
        failures.append("the check could not reach the page's Leaflet map (#516)")
        return
    for route in whole:
        route.fulfill(json={"row": None})
    if (route := choose("calle entera")) is None:
        return
    asked = route.request.post_data_json
    area = [asked.pop(side, None) for side in ("south", "west", "north", "east")]
    row = {"text": street["name"], "city": street["city"], "bounds": street["bounds"]}
    if asked != row or not all(isinstance(side, (int, float)) for side in area):
        failures.append(f"choosing a street asked {asked} in {area} (#516)")
    answer(route, json={"row": avenue})
    marks(avenue, "the whole street's answer")
    page.screenshot(path=str(SHOTS / "osm-street-whole.png"), full_page=False)

    if (route := choose("calle tardía")) is None:
        return
    box.press("ArrowDown")
    osm.get_by_role("option", name=place["name"]).click()
    settles(page, lambda: card.count() == 1, timeout=5_000)
    answer(route, json={"row": avenue})
    if mark.count() or card.count() != 1:
        failures.append("a whole street that came late took another choice away (#516)")
        return
    card.get_by_role("button", name="Cerrar", exact=True).click()

    if (route := choose("calle cerrada")) is None:
        return
    box.fill("")
    settles(page, lambda: mark.count() == 0, timeout=5_000)
    answer(route, json={"row": avenue})
    if mark.count():
        failures.append("a whole street that came late was marked once closed (#516)")

    for text, said in (
        ("calle sin respuesta", {"status": 503, "json": {"message": "unavailable"}}),
        ("calle sin tramos", {"json": {"row": None}}),
    ):
        if (route := choose(text)) is None:
            return
        answer(route, **said)
        marks(street, f"after {said} the map")
        if page.get_by_role("alert").count():
            failures.append(f"after {said} the page says something (#516)")

    sent = len(whole)
    if (route := asks("calle en vivo")) is None:
        return
    route.fulfill(json={"rows": []})
    osm.get_by_role("option").last.click()
    if not settles(page, lambda: len(live) == 1, timeout=5_000):
        failures.append("the last row asked OpenStreetMap nothing (#516)")
        return
    live.pop().fulfill(json={"rows": [avenue]})
    osm.get_by_role("option", name=avenue["name"]).click()
    marks(avenue, "choosing a street OpenStreetMap itself found")
    # A request sent by that choice comes before this text's.
    if (route := asks("calle al final")) is None:
        return
    route.fulfill(json={"rows": []})
    if len(whole) != sent:
        failures.append("a street OpenStreetMap itself found was asked about (#516)")


# The app's scripts, as page.route matches them: its bundles and their chunks.
APP_SCRIPTS = "**/territorio/js/**"
# aps-common's StartupScreen: the line it reveals once this long has passed without the app starting.
STARTUP_FAILURE = "«Territorio» no se pudo cargar. Recarga la página y, si sigue igual, avisa al administrador."
STARTUP_FAILURE_S = 20


def _own_page(browser):
    """A signed-in page of its own, for a check whose blocked or refused requests the console logs."""
    context = browser.new_context(viewport={"width": 1400, "height": 900})
    context.add_init_script(KEEPS_NO_EXTENT)
    mock_osm(context)
    page = context.new_page()
    log_in(page)
    return page


def startup_screen(browser, failures):
    """The app page and the admin section start on aps-common's startup screen (#453): with the app's
    scripts blocked, the spinner shows at once and the failure line only after STARTUP_FAILURE_S;
    with them, the app replaces the screen and the line is not on the page."""
    page = _own_page(browser)
    for path, mount, started_on in (
        ("/apps/territorio/", "#territorio", '[data-testid="map-canvas"]'),
        ("/settings/admin/territorio", "#territorio-admin", ".settings-section"),
    ):
        screen = page.locator(f"{mount} > .aps-startup")
        line = screen.locator('[role="alert"]')
        page.route(APP_SCRIPTS, lambda route: route.abort())
        opened = time.monotonic()
        page.goto(f"{BASE}{path}", wait_until="domcontentloaded")
        try:
            screen.get_by_role("status").wait_for(timeout=5_000)
        except PlaywrightTimeout:
            failures.append(f"{path} shows no startup spinner at once (#453)")
            page.unroute(APP_SCRIPTS)
            continue
        if line.is_visible():
            failures.append(f"{path} shows the failure line at once (#453)")
        if (said := line.text_content().strip()) != STARTUP_FAILURE:
            failures.append(f"{path}'s failure line reads {said!r} (#453)")
        try:
            line.wait_for(state="visible", timeout=(STARTUP_FAILURE_S + 10) * 1000)
            if (after := time.monotonic() - opened) < STARTUP_FAILURE_S:
                failures.append(
                    f"{path}'s failure line shows after {after:.1f} s (#453)"
                )
        except PlaywrightTimeout:
            failures.append(f"{path}'s failure line never shows (#453)")
        page.screenshot(path=str(SHOTS / f"startup-{mount[1:]}.png"))
        page.unroute(APP_SCRIPTS)

        page.goto(f"{BASE}{path}", wait_until="domcontentloaded")
        page.locator(f"{mount} {started_on}").first.wait_for(timeout=30_000)
        if screen.count() or page.get_by_text(STARTUP_FAILURE).count():
            failures.append(
                f"{path} keeps the startup screen once the app started (#453)"
            )
    page.context.close()


def _is_busy_until_answered(page, path, button, label, failures):
    """Click `button`, whose POST to `path` is held and then refused: until the answer it is disabled
    under its `label`, with the 20 px spinner as its icon, and after it, it takes a click again."""
    text = button.locator(".button-vue__text")
    spinner = button.locator(".button-vue__icon svg[width='20']")
    with hold(page, f"**/apps/territorio{path}", "POST") as (held, _release):
        button.click()
        if not settles(
            page, lambda: held and button.is_disabled() and spinner.is_visible()
        ):
            failures.append(
                f"«{label}» is not disabled with the 20 px spinner while it works (#453)"
            )
        if (said := text.inner_text().strip()) != label:
            failures.append(f"«{label}» reads {said!r} while it works (#453)")
        page.screenshot(path=str(SHOTS / f"busy-{label.lower()}.png"))
        for route in held:
            route.fulfill(status=503, json={})
        held.clear()
    if not settles(page, lambda: button.is_enabled() and spinner.count() == 0):
        failures.append(f"«{label}» stays busy after its answer (#453)")


def waits_show_the_spinner(browser, failures):
    """Guardar, Importar and Exportar are busy buttons while they work (#453). After
    the_redesigned_controls_work, whose records Exportar carries."""
    page = _own_page(browser)
    run(start_a_place, page)
    form_field(page, "Nombre").fill(f"Espera {RUN}")
    guardar = page.locator('.territorio-detail__actions button[type="submit"]')
    _is_busy_until_answered(page, "/features", guardar, "Guardar", failures)

    run(_more, page, "Importar")
    dialog = page.get_by_role("dialog", name="Importar y deshacer")
    dialog.get_by_label("Conjunto de datos").fill(f"espera-{RUN}")
    dialog.locator('input[type="file"]').set_input_files(
        {
            "name": "espera.geojson",
            "mimeType": "application/geo+json",
            "buffer": b'{"type": "FeatureCollection", "features": []}',
        }
    )
    confirm = dialog.locator(".dialog__actions button").last
    _is_busy_until_answered(page, "/import", confirm, "Importar", failures)

    run(_more, page, "Exportar")
    dialog = page.get_by_role("dialog", name="Exportar")
    send = dialog.locator(".dialog__actions button").last
    _is_busy_until_answered(page, "/export", send, "Exportar", failures)
    page.context.close()


def main():
    SHOTS.mkdir(exist_ok=True)
    failures = []

    with sync_playwright() as p:
        # The resolver rule is the second layer behind the routes: if a request ever slipped
        # past them it would fail to resolve, not reach OpenStreetMap.
        browser = p.chromium.launch(
            args=[
                "--host-resolver-rules=MAP openstreetmap.org ~NOTFOUND, MAP *.openstreetmap.org ~NOTFOUND"
            ]
        )
        context = browser.new_context(viewport={"width": 1400, "height": 900})
        # Every navigation here opens on the first-visit view these checks expect.
        context.add_init_script(KEEPS_NO_EXTENT)
        tiles = mock_osm(context)
        page = context.new_page()
        errors = console_errors(page)

        log_in(page)
        page.wait_for_selector('[data-testid="map-canvas"]', timeout=30_000)
        if not the_instance_starts_without_a_comuna(page, failures):
            browser.close()
            return _report(errors, failures)

        # `--only extent` is the quick check of where the map opens on a chosen Comuna.
        if ONLY == "extent":
            run(the_map_opens_on_the_comuna_extent, page, tiles, failures)
            the_map_reopens_where_each_person_left_it(browser, failures)
            browser.close()
            return _report(errors, failures)

        if ONLY == "analytics":
            run(analytics_has_its_own_filters, page, failures)
            run(analytics_compares_the_sectors, page, failures)
            run(analytics_narrows_by_every_filter, page, failures)
            browser.close()
            return _report(errors, failures)

        # The redesigned topbar first: it seeds three records of its own and ends
        # with the page reloaded and the filter reset. `--only redesign` stops here.
        run(the_redesigned_controls_work, page, errors, failures)
        run(the_map_has_one_search_box_and_a_more_menu, page, failures)
        run(typing_on_the_map_narrows_nothing, page, failures)
        run(openstreetmap_is_asked_only_when_told, page, errors, failures)
        run(a_found_place_is_added_with_its_form_filled_in, page, failures)
        run(a_street_is_marked_until_the_next_thing_is_shown, page, failures)
        run(the_search_in_openstreetmap_can_be_switched_off, page, errors, failures)
        run(openstreetmap_answers_in_one_list, page, errors, failures)
        streets_and_places_are_found_while_typing(browser, failures)
        run(the_map_controls_wear_the_theme, page, failures)
        run(the_panels_and_views_wear_the_theme, page, errors, failures)
        run(an_ods_import_is_reviewed_before_it_writes, page, failures)
        startup_screen(browser, failures)
        waits_show_the_spinner(browser, failures)
        if ONLY == "redesign":
            browser.close()
            return _report(errors, failures)

        # Before anything pans or draws: the basemap is what every later check stands on.
        run(the_basemap_is_painted, page, failures)
        run(the_tiles_follow_the_policy, page, tiles, failures)
        run(the_attribution_is_visible, page, failures)
        run(the_search_flies_without_a_tile_storm, page, tiles, failures)
        run(
            the_map_survives_its_tiles_failing_and_recovers,
            page,
            tiles,
            errors,
            failures,
        )
        run(the_blocked_basemap_is_invisible_to_the_app, page, tiles, errors, failures)
        if ONLY == "tiles":
            browser.close()
            return _report(errors, failures)
        # Right after it, before anything pans or draws: the first fix recentres
        # the map to zoom 16, and the check puts the view back with a reload.
        run(the_locate_control_can_ask_where_the_person_is, page, errors, failures)

        # Hide the cadastre first, which is what a person drawing a boundary does
        # anyway. With a comuna's Unidades Vecinales on screen the whole map is
        # polygons: clicks land on them and geoman snaps new vertices to their
        # edges, so the drawing step becomes a coin toss for reasons that have
        # nothing to do with what is being checked.
        if division_is_shown(page, "Unidad Vecinal"):
            toggle_layer(page, "Unidad Vecinal")

        # Before any check that names «Salud» or «Salud · CESFAM»: a run killed
        # between the rename below and its restore left those names changed, and
        # no seed or upgrade puts them back. Healing here rather than only inside
        # the rename check means one poisoned run costs one run, not every run.
        run_in_capas(_the_seeded_names_are_put_back, page, failures)

        run_in_capas(every_category_reaches_the_browser_with_its_colour, page, failures)
        run(the_app_icon_is_legible_in_both_themes, page, failures)

        run(create_a_place, page, f"Plaza del Navegador {RUN}", failures)
        run(a_record_opens_in_the_sidebar, page, errors, failures)
        run(the_form_shows_the_everyday_fields, page, errors, failures)
        run(a_late_refusal_leaves_the_open_card_alone, page, errors, failures)
        run(clear_ground_returns_the_nudge_spot_when_no_spot_is_clear, page, failures)
        run(draw_a_sector, page, f"Sector Navegador {RUN}", failures)

        # Reload rather than trust the screen: a record that only exists in the
        # browser's memory looks identical to one that was saved.
        _reload_map(page)

        for name in (f"Plaza del Navegador {RUN}", f"Sector Navegador {RUN}"):
            if page.get_by_text(name).count() == 0:
                failures.append(f"{name!r} is not in the list after a reload")

        page.screenshot(path=str(SHOTS / "after-reload.png"), full_page=False)

        # Here, and not at the top: the Datos list needs a record in it, and this
        # run has just made one and proved it survived a reload.
        run_in_capas(the_glyphs_beside_a_label_are_white_too, page, failures)

        # A vertex of the small drawn Sector is on screen and draggable, which is
        # what this needs.
        run(a_dragged_vertex_stays_with_its_own_record, page, failures)
        run(a_pin_says_what_kind_of_place_it_is, page, failures)

        run(a_sector_can_be_reached_and_opened_with_the_keyboard, page, failures)
        run(the_zoom_controls_are_in_spanish, page, failures)

        run(clicking_places_the_coordinate, page, failures)
        run(agregar_places_a_place_on_the_map, page, errors, failures)
        run(lugar_aqui_places_the_place_by_gps, page, errors, failures)
        run(a_click_inside_a_sector_while_drawing_is_a_vertex, page, failures)
        run(a_cancelled_drawing_leaves_the_place_coordinate, page, failures)
        run(medir_measures_in_the_browser, page, failures)
        run(a_route_is_drawn_filed_and_reshaped, page, failures)
        run(an_area_is_drawn_and_filed_as_a_sector, page, errors, failures)
        no_place_joins_the_cluster_at_any_nudge(failures)
        run(a_cluster_click_while_drawing_is_a_point, page, failures)
        run(a_pin_opens_its_record_while_a_place_card_is_open, page, failures)
        run(one_click_opens_the_card, page, failures)
        run(the_card_shows_what_is_recorded, page, failures)
        run(a_pin_card_retires_and_deshacer_restores, page, errors, failures)
        run(a_place_moves_from_its_pin_card, page, errors, failures)
        run(the_assignment_is_shown_and_not_editable, page, failures)
        run(an_import_keeps_lookalikes_apart, page, failures)
        # After it, which imports through the dialog: the batch list needs one to
        # show, and this run's Sector already has a history.
        run(stored_times_are_shown_in_local_time, page, failures)
        run(exports_ask_for_a_password_only_when_earned, page, failures)
        run(an_export_of_osm_data_names_the_licence, page, failures)
        run(cancelling_an_edit_restores_the_stored_place, page, failures)
        run(cancelling_a_dragged_sector_restores_its_shape, page, failures)
        run(a_read_only_sector_has_no_vertex_handles, page, failures)
        run(an_imported_sector_reaches_the_registry, page, failures)
        # After it, and reusing the Sector it just imported: this one needs a
        # SAVED Sector nobody tinted, to read the neutral wash off, and it
        # imports the Unidad Vecinal beside it.
        run(a_division_renders_as_a_division, page, failures)
        run(opening_a_record_brings_it_into_view, page, failures)
        # After the checks that need this run's Sector: this one draws its own
        # and leaves the list filtered while it works.
        run(a_sector_takes_its_limit_as_text, page, errors, failures)
        # Right after it: the second opens the Sector it just saved, and both come
        # after every check that clicks this run's pins.
        run(a_save_that_lands_after_leaving_the_record_still_lists_it, page, failures)
        run(a_save_that_lands_on_another_record_leaves_it_alone, page, failures)

        run(the_map_survives_churn, page, errors, failures)
        page.screenshot(path=str(SHOTS / "search.png"), full_page=False)

        # Here, and not earlier: the Tabla is worth checking over several records
        # with different names, and by now this run has made a Place and three
        # Sectores. Before the cluster records below, which sit eleven metres apart
        # and add nothing a table can show.
        run(the_tabla_reads_the_registry, page, failures)
        run(the_tabla_has_its_own_filters, page, failures)
        run(analytics_has_its_own_filters, page, failures)
        run(analytics_compares_the_sectors, page, failures)
        run(analytics_narrows_by_every_filter, page, failures)

        # Three records a few metres apart, made once and read by both checks
        # below: one bubble to measure the ring on, and two pins to measure the
        # dashed treatment on their own.
        run(
            _a_clustered_place,
            page,
            f"Cúmulo {RUN} aproximado",
            "Salud · CESFAM",
            1,
            failures,
            quality="Aproximada",
        )
        run(
            _a_clustered_place,
            page,
            f"Cúmulo {RUN} exacto",
            "Salud · CESFAM",
            2,
            failures,
        )
        run(
            _a_clustered_place,
            page,
            f"Cúmulo {RUN} colegio",
            "Educación · Colegio",
            3,
            failures,
        )
        # Reloaded first, which is what puts the view back on the live records'
        # bounds: eleven metres is under a pixel there, so the three
        # records are one bubble. Left zoomed in by an earlier check they would
        # each draw their own pin, and the cluster check would measure nothing.
        _reload_map(page)
        page.wait_for_timeout(1000)
        run(the_exactitud_is_drawn_on_the_pin, page, failures)
        run(a_cluster_says_what_is_under_it, page, failures)

        # After the cluster records above, because it renames the Category they
        # are filed under and Análisis names no Subcategory of a Category holding
        # nothing. It puts both names back when it is done.
        run_in_capas(a_category_can_be_renamed_without_a_reload, page, errors, failures)
        # After it, and not before: that check renames «Salud» and puts it back,
        # and this one addresses the Category by that name throughout.
        run_in_capas(
            a_subcategory_can_be_added_without_a_reload, page, errors, failures
        )
        # After both: this one adds a Category it cannot take away again, and
        # every check above that
        # addresses «Salud» by name would otherwise have one more branch in the
        # panel to scroll past. It files its own record, so Análisis has a
        # Subcategory to name.
        run_in_capas(a_category_can_be_added_without_a_reload, page, errors, failures)
        # After it, and on the Category it just added: #46 watches that Category
        # go from the neutral fallback to a pictogram somebody chose, and reusing
        # it is what keeps this run spending one vetted spare instead of two.
        # Before the #47 block below rather than after it: neither of these adds
        # a Category — the add-time one stops at Escape — so they leave the
        # taxonomy exactly as «Agregar categoría» left it, which is what the #47
        # comment asks for.
        run_in_capas(a_category_can_be_given_a_pictogram, page, failures)
        run_in_capas(
            a_pictogram_can_be_picked_while_a_category_is_named, page, failures
        )
        # #47, after every check that ADDS to the taxonomy: this one reads the
        # panel with the divisions block on screen, and the two below add
        # Categories of their own: the first takes its own away again through the
        # empty removal (#47), and the second leaves «En uso <run>» on the
        # instance by design (ADR-0016).
        run_in_capas(the_territorial_division_says_it_cannot_be_removed, page, failures)
        run_in_capas(a_category_can_be_removed_without_a_reload, page, errors, failures)
        run_in_capas(
            a_category_in_use_is_refused_and_says_where_to_look, page, errors, failures
        )

        # Before the retires below, because it needs the Sector open one last
        # time; it adds 30 rows to the Sector's history.
        run(the_retire_control_is_reachable_without_scrolling, page, failures)

        # Last, and after every check that needs this run's Sector.
        run(retire_the_runs_record, page, f"Sector Navegador {RUN}")
        run(retire_the_runs_record, page, f"Sector a mano {RUN}")
        # Imported, not drawn, but a Sector all the same: left behind it claims
        # every Place it covers, run after run, on the instance the integration
        # suite reads. Siting it away from the data limits today's damage and does
        # not make the record go away.
        run(retire_the_runs_record, page, f"Sector Catastro {RUN}")

        run(kml_says_what_it_cannot_carry, page, failures)
        page.screenshot(path=str(SHOTS / "kml-notice.png"), full_page=False)
        run(a_csv_imports_and_says_what_does_not_come_back_in, page, failures)
        run(a_kmz_imports_like_the_kml_inside_it, page, errors, failures)
        run(
            a_file_already_in_files_imports_without_being_uploaded,
            page,
            errors,
            failures,
        )
        occ_import_names_the_formats_it_takes(failures)
        run(the_list_holds_what_is_in_view, page, failures)
        run(a_long_list_renders_as_it_scrolls, page, failures)
        run(imprimir_fits_one_sheet, page, failures)
        # Last of all: it leaves the Comuna chosen, which nothing in the app can unchoose,
        # and its two live Places join the bounds the map opens on.
        run(the_map_opens_on_the_comuna_extent, page, tiles, failures)
        the_map_reopens_where_each_person_left_it(browser, failures)
        browser.close()

    return _report(errors, failures)


def _report(errors, failures):
    if errors:
        failures.append(f"console errors: {errors[:5]}")

    for line in failures:
        print(f"FAIL  {line}")
    if failures:
        return 1

    if ONLY == "analytics":
        print(
            "OK    independent Analytics filters, overlap, export, map transfer and mobile layout"
        )
        return 0

    if ONLY == "redesign":
        print(
            "OK    the redesigned topbar works: search, tabs, «Capas», drawer, drawing"
        )
        print(f"      screenshot: {SHOTS / 'redesign.png'}")
        return 0

    if ONLY == "extent":
        print(
            "OK    the map opens on the chosen Comuna's extent and reopens where you left it"
        )
        return 0

    if ONLY == "tiles":
        print(
            "OK    the tiles follow OpenStreetMap's policy and the credit stays readable"
        )
        return 0

    print(
        "OK    a Place and a Sector were created in the browser and survived a reload"
    )
    print(f"      screenshot: {SHOTS / 'after-reload.png'}")
    for reason in SKIPPED:
        print(f"      NOT CHECKED: {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
