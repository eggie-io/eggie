"""Invariants of the bundled UI, not its rendering.

There is no JS test runner in this repo and one is not being added to assert
that a template renders. What is worth pinning is the boundary: a desktop app
whose fonts come from a CDN is broken on a train, and one that can reach any
remote origin has a bridge worth attacking.
"""
from __future__ import annotations

import re
from pathlib import Path

UI = Path(__file__).resolve().parents[3] / "host" / "desktop" / "ui"

# Matches a remote origin in markup, CSS or JS. Deliberately not anchored to
# src=/href=: a fetch() or an @import is the same problem.
REMOTE = re.compile(r"https?://(?!localhost|127\.0\.0\.1)", re.IGNORECASE)


def _assets() -> list[Path]:
    files = [p for p in UI.rglob("*") if p.suffix in {".html", ".css", ".js"}]
    # A relative Path() would pass vacuously from another directory; this has
    # bitten the repo three times, so assert we scanned something.
    assert files, f"no UI assets found under {UI}"
    return files


def _joined(suffix: str) -> str:
    # index.html first; qr.js is someone else's code.
    files = sorted((p for p in _assets() if p.suffix == suffix and p.name != "qr.js"),
                   key=lambda p: (p.name != "index.html", p))
    return "\n".join(p.read_text(encoding="utf-8") for p in files)


def _markup() -> str:
    return _joined(".html")


def _css() -> str:
    return _joined(".css")


def _script() -> str:
    return _joined(".js")


def test_the_page_loads_every_file_it_ships():
    """A file nobody links is a screen without styles, or a button that does
    nothing; a link to no file is the same on the other side."""
    page = (UI / "index.html").read_text(encoding="utf-8")
    listed = (UI / "shared" / "templates.js").read_text(encoding="utf-8")
    loaded = re.findall(r'<(?:link rel="stylesheet" href|script src)="([^"]+)"', page)
    loaded += re.findall(r"^  '([^']+\.html)',$", listed, re.MULTILINE)
    shipped = {p.relative_to(UI).as_posix() for p in _assets()} - {"index.html"}
    assert sorted(loaded) == sorted(shipped)


def test_only_tokens_css_sets_a_colour_token():
    """The title-bar and dark-palette checks read tokens.css; a colour token set
    in a later stylesheet would win on screen without them noticing."""
    offenders = [p.relative_to(UI).as_posix() for p in _assets()
                 if p.suffix == ".css" and p.name != "tokens.css"
                 and re.search(r"--[\w-]+:\s*#[0-9a-fA-F]{3,8}\b", p.read_text(encoding="utf-8"))]
    assert not offenders


def test_no_asset_reaches_a_remote_origin():
    offenders = []
    for path in _assets():
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if REMOTE.search(line):
                offenders.append(f"{path.relative_to(UI)}:{number}: {line.strip()}")
    assert not offenders, "UI assets must work offline:\n" + "\n".join(offenders)


def test_the_design_system_typefaces_are_bundled():
    names = {p.name for p in (UI / "fonts").glob("*.woff2")}
    for family in ("archivo", "jetbrains-mono"):
        assert any(n.startswith(family) for n in names), f"missing {family}"
    assert not any(n.startswith(("bricolage", "hanken", "ibm-plex")) for n in names)


def test_the_font_licenses_ship_with_them():
    # Both are SIL OFL 1.1, which requires the license to travel with
    # the binary.
    assert (UI / "fonts" / "OFL.txt").is_file()


def test_the_page_forbids_remote_origins_at_runtime():
    head = (UI / "index.html").read_text()
    assert "Content-Security-Policy" in head
    assert "default-src 'self'" in head


def _home() -> str:
    markup = _markup()
    start = markup.index('data-screen="home"')
    return markup[start:markup.index("</template>", start)]


def test_home_can_offer_the_app_update():
    assert 'data-when="app_update"' in _home()


def test_no_template_renders_a_separator_with_nothing_after_it():
    """runtime_version is "" on every machine where the runtime never
    installed, so a hard-coded separator between two fields renders as
    "0.1.0 · "."""
    markup = _markup()
    occurrences = [m.start() for m in re.finditer(r'data-field="runtime_version"', markup)]
    assert occurrences, 'no data-field="runtime_version" found'
    # Every runtime_version field must sit inside a section gated on it: the
    # nearest data-when before each occurrence must be the same field, or an
    # unconditional separator renders as "0.1.0 · " with nothing after it.
    for pos in occurrences:
        gates = re.findall(r'data-when="([^"]*)"', markup[:pos])
        assert gates, f'no data-when gate precedes data-field="runtime_version" at offset {pos}'
        assert gates[-1] == "runtime_version", (
            f'data-field="runtime_version" at offset {pos} is gated by '
            f'data-when="{gates[-1]}", not "runtime_version"')
    assert '</span> &middot; <span data-field="runtime_version">' not in markup
    assert '</span> · <span data-field="runtime_version">' not in markup


def test_the_version_tiles_bind_fields_desktop_api_home_actually_returns():
    """The markup and DesktopApi.home() agree on field names only by two
    people copying the same string correctly -- nothing pins them together.
    A diff that renamed Readiness.runtime_version (or home()'s key) but left
    the markup saying data-field="engine_version" would pass every other test
    here and render the version tile permanently blank."""
    from host.core.install import InstallState
    from host.core.status import Readiness
    from host.desktop.api import DesktopApi

    class FakeProvider:
        pass

    readiness = Readiness(vm_exists=True, vm_reachable=True,
                          runtime_version="runtime-v0.1.0", api_version=1)
    state = InstallState(UI / "does-not-exist" / "install-state.json")
    home = DesktopApi(FakeProvider(), state, push=lambda event: None,
                      probe_fn=lambda provider: readiness).home()

    markup = _markup()
    lines = [l for l in markup.splitlines() if 'data-field="app_version"' in l]
    assert lines, "no version tile found"
    gated = [l for l in lines if 'data-when="runtime_version"' in l]
    # The updates screen shows app_version alone, so only the tiles gated on
    # the runtime being present are required to bind a data-field for it.
    assert gated, "no version tile is gated on runtime_version"
    for line in lines:
        fields = re.findall(r'data-field="([a-zA-Z_]+)"', line)
        for field in fields:
            assert field in home, (
                f"{field!r} is not a key DesktopApi.home() returns; a version "
                f"tile bound to it renders permanently blank: {line.strip()}")
    for line in gated:
        fields = re.findall(r'data-field="([a-zA-Z_]+)"', line)
        assert "runtime_version" in fields, \
            f"version tile has no data-field for the runtime version: {line.strip()}"


def test_nothing_installed_offers_no_uninstall():
    """With no VM the button could only error or no-op; Settings gates it on vm_exists."""
    markup = _markup()
    start = markup.index('data-screen="settings"')
    screen = markup[start:markup.index("</template>", start)]
    button = screen.index('data-action="uninstall"')
    gates = re.findall(r'data-when="([^"]*)"', screen[:button])
    assert gates and gates[-1] == "vm_exists"
    for name in ("home", "kitchen:setup", "where"):
        start = markup.index(f'data-screen="{name}"')
        assert 'data-action="uninstall"' not in markup[start:markup.index("</template>", start)]


def test_no_user_facing_copy_names_one_platform():
    """The app ships on Windows and macOS and may not branch on platform, so a
    sentence naming either one is false on the other."""
    import re
    markup = _markup()
    assert not re.search(r"\b(Mac|macOS|Windows|PC)\b", markup), \
        "platform-specific copy in a cross-platform UI"


def test_every_install_state_has_a_template():
    markup = _markup()
    for screen in ("install:running", "install:reboot", "install:failed",
                   "install:dead-end"):
        assert f'data-screen="{screen}"' in markup, f"no template for {screen}"


def test_the_install_failed_screen_shows_the_error_it_points_to():
    # Every install action says "open the log"; the screen must have one,
    # bound to the event's message (the guest's own text).
    markup = _markup()
    start = markup.index('data-screen="install:failed"')
    screen = markup[start:markup.index("</template>", start)]
    assert re.search(r'<details class="log"[^>]*data-when="message"', screen)
    assert 'data-field="message"' in screen


def test_the_install_panel_has_no_hard_coded_step_count():
    # "Step 4 of 7" is a macOS fact. Windows runs nine.
    markup = _markup()
    assert "of 7" not in markup


def test_the_resume_notice_is_the_exact_sentence_from_install_py():
    """The old tkinter UI's RESUME_NOTICE is copied character for character
    into the HTML, gated so it only shows on a resumed launch."""
    install_py = (Path(__file__).resolve().parents[3] / "host" / "core"
                  / "install.py").read_text()
    match = re.search(r'RESUME_NOTICE = "(.+)"', install_py)
    assert match, "RESUME_NOTICE not found in host/core/install.py"
    notice = match.group(1)

    markup = _markup()
    start = markup.index('data-screen="install:running"')
    end = markup.index("</template>", start)
    screen = markup[start:end]
    assert notice in screen
    notice_line = next(line for line in screen.splitlines() if notice in line)
    assert 'data-when="resumed"' in notice_line


def test_the_step_counter_is_clamped_to_the_total():
    """A 7-step run must not end by announcing "Step 8 of 7"."""
    js = _script()
    assert "Math.min(" in js, "step counter must be clamped to the total"


def test_the_progress_bar_tracks_completed_steps_not_the_download():
    """The old code bound the bar to event.fraction, which is non-null only on
    the download step, so the bar sat full through the several minutes after
    it. Assert the specific expression, not tokens that predate the fix."""
    js = _script()
    assert "window.eggie.done / window.eggie.total" in js, \
        "the overall bar must be driven by completed steps"


def test_a_dead_end_offers_check_again_and_never_start_over():
    """Start over and Try this step again fail the same way on a computer
    that needs a change; Check again is the move once it is made."""
    markup = _markup()
    start = markup.index('data-screen="install:dead-end"')
    screen = markup[start:markup.index("</template>", start)]
    assert 'data-action="start-install"' in screen
    assert 'data-action="open-help"' in screen
    assert 'data-action="start-over"' not in screen and "data-retry" not in screen
    assert 'data-action="go-home"' in screen, "a user who picks a cloud kitchen instead needs a way out"
    assert re.search(r'<details class="log"[^>]*data-when="message"', screen)
    assert "data-rows" in screen
    js = _script()
    assert "swap('install:dead-end'" in js


def test_the_utility_screens_have_templates():
    markup = _markup()
    for screen in ("doctor", "uninstall-confirm", "unresponsive", "recover-confirm", "updates"):
        assert f'data-screen="{screen}"' in markup, f"no template for {screen}"


def test_purge_is_not_preselected():
    # Uninstall removes the VM; purge additionally deletes everything on disk.
    markup = _markup()
    purge = markup.index('name="purge"')
    assert "checked" not in markup[purge:purge + 120]


def test_a_crashed_job_tells_the_user_something_went_wrong():
    """vm/repair/uninstall crashes used to bounce the user Home with the
    reason discarded."""
    js = _script()
    assert js.count("showNotice(") >= 4, "every job kind must surface a crash"
    markup = _markup()
    assert 'id="notice"' in markup


def test_the_notice_survives_a_screen_change():
    """It must sit outside the templates: show() replaces #screen wholesale."""
    page = (UI / "index.html").read_text()
    assert 'id="notice"' in page
    assert "<template" not in page, "templates belong in screens/"


def test_hidden_beats_any_display_rule():
    """#notice is display:flex, which outranks the UA's [hidden] rule: the
    notice showed on every launch with no detail, and Dismiss did nothing."""
    css = _css()
    assert re.search(r"\[hidden\]\s*\{\s*display:\s*none\s*!important", css)


def test_every_bridge_call_in_the_ui_names_a_real_method():
    """A misspelled api().method() only rejects at runtime, inside a window
    no test opens."""
    from host.desktop.api import DesktopApi
    from host.desktop.shell import public_methods

    script = _script()
    called = set(re.findall(r"api\(\)\.([a-zA-Z_]+)\(", script))
    assert "enter_console" in called
    assert called <= set(public_methods(DesktopApi)), called - set(public_methods(DesktopApi))


def test_every_screen_the_bridge_can_name_has_a_template():
    """home() tells the page which template to draw; a name with no template
    is a blank window with an error only the devtools would show."""
    from host.desktop.view import SCREENS

    markup = _markup()
    assert SCREENS, "view.SCREENS names nothing"
    for screen in SCREENS:
        assert f'data-screen="{screen}"' in markup, f"no template for {screen}"


def test_the_page_lets_pywebview_build_its_bridge():
    """The CSP must allow dynamic code evaluation for scripts, or the window
    opens empty.

    pywebview builds every bridge method with `new Function(params, body)` in
    its own api.js, which it injects into the page after load. `new Function`
    is governed by script-src, and with only `default-src 'self'` WebKit
    refuses it: `_createApi` throws on the first method, `window.pywebview.api`
    stays `{}`, and the `pywebviewready` event at the end of pywebview's
    finish.js never fires -- so main.js's listener never calls refresh() and
    `#screen` is never filled. The window shows the background colour and
    nothing else, with no error anywhere: the injection is fire-and-forget on
    the Python side.

    WebView2 runs host-injected script outside the page's CSP, so Windows
    never showed this; WKWebView runs it in the page's world, so macOS did.
    Remote script stays blocked either way -- 'self' is still the only origin.
    """
    head = _markup()
    match = re.search(r"script-src ([^;\"]*)", head)
    assert match, "CSP names no script-src, so scripts fall back to " \
                  "default-src and pywebview's bridge cannot be built"
    sources = match.group(1).split()
    assert "'unsafe-eval'" in sources, \
        f"script-src must allow 'unsafe-eval' for pywebview's api.js: {sources}"
    assert "'self'" in sources, f"script-src must still pin 'self': {sources}"


def test_the_tray_screens_have_templates():
    markup = _markup()
    for screen in ("settings", "quit-confirm", "quitting"):
        assert f'data-screen="{screen}"' in markup, f"no template for {screen}"


def test_home_can_open_settings():
    assert 'data-action="settings"' in _home()


def test_the_page_answers_the_routes_the_tray_sends():
    # controller.open_route() sends exactly these names, by call or by #fragment.
    script = _script()
    assert "window.eggie.route =" in script
    routes = script[script.index("const ROUTES"):].split("};")[0]
    for route in ("settings", "quit"):
        assert f"'{route}'" in routes, f"ROUTES does not handle {route}"


def test_the_page_handles_the_events_the_controller_pushes():
    from host.desktop.controller import BACKGROUND_DONE, WINDOW_SHOWN
    script = _script()
    for event in (BACKGROUND_DONE, WINDOW_SHOWN):
        assert f"window.eggie.handlers.{event['kind']} =" in script, event



def test_every_home_tile_has_an_icon():
    # A tile without an --icon rule renders its ::before mask as a solid square.
    home = _home()
    css = _css()
    tiles = home.index('class="tiles"')
    actions = set(re.findall(r'data-action="([^"]+)"', home[tiles:home.index("</div>", tiles)]))
    assert actions, "no tiles found on Home"
    missing = [a for a in sorted(actions)
               if f'.tiles [data-action="{a}"] {{ --icon:' not in css]
    assert not missing, f"home tiles without an icon: {missing}"


def test_the_page_never_parses_markup_into_itself():
    """Manifest bodies and job messages are data; the page builds elements from
    them. One innerHTML is a hole a bad guide or a VM's error text walks through."""
    script = _script()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert sink not in script, sink
    # The app's own template files, and guide bodies rebuilt from allowed tags.
    parsers = {p.name for p in _assets() if "DOMParser" in p.read_text(encoding="utf-8")}
    assert parsers == {"templates.js", "ready.js"}


def test_every_button_in_the_markup_has_an_action():
    """wire() calls ACTIONS[name] on click; a name with no entry throws, and
    the button does nothing at all."""
    markup = _markup()
    script = _script()
    used = set(re.findall(r'data-action="([^"]+)"', markup))
    defined = set(re.findall(r"ACTIONS\['([^']+)'\]\s*=", script))
    assert used and defined
    assert used <= defined, sorted(used - defined)


def test_the_vendored_code_licence_ships_with_it():
    # qr.js is MIT, which requires its notice to travel with the binary.
    assert (UI / "qr.js").is_file()
    assert "qr.js" in (UI / "LICENSES.txt").read_text()


def test_every_copy_log_has_a_send_report_for_a_report_screen():
    from html.parser import HTMLParser

    from host.desktop.view import REPORT_SCREENS

    class Buttons(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parents = []  # one dict of actions per open element
            self.pairs = []

        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if tag in {"meta", "link", "input", "img", "br", "hr"}:
                return
            self.parents.append({})
            if "data-action" in a and len(self.parents) > 1:
                self.parents[-2][a["data-action"]] = a.get("data-screen")
                self.pairs.append(self.parents[-2])

        def handle_endtag(self, tag):
            if self.parents:
                self.parents.pop()

    parser = Buttons()
    parser.feed(_markup())
    siblings = {id(p): p for p in parser.pairs if "copy-log" in p}.values()
    assert siblings, "no Copy log buttons found"
    used = set()
    for group in siblings:
        assert group.get("send-report") in REPORT_SCREENS, group
        used.add(group["send-report"])
    assert used == REPORT_SCREENS
