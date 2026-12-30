# host/desktop/ — the native window

A pywebview window over the system webview (WebView2 on Windows, WKWebView on macOS); it replaced
the old tkinter wizard. `cli.setup` launches it. Tests: `tests/host/desktop/`.

## Module roles — keep them this way

- `view.py` — **pure** mappings from `host/core` values to what a screen needs. No provider, no
  client, nothing reaching the VM, network or filesystem. This is where real decisions go, because
  it is the one module worth unit-testing.
  `screen_for()` decides what Home draws and the one action the page takes first (`home()` returns
  it as `screen` / `action` / `message`); `refresh()` in `ui/main.js` only dispatches on those. Add a
  screen name to `SCREENS` and its template lands in `test_ui_assets.py`'s check.
- `api/` — `DesktopApi`, the **only** object JavaScript can reach. A thin, fixed list of methods
  taking scalars; push every decision into `view.py`. One class per area of the app, one file each
  (`home`, `account`, `cloud`, `connect`, `install`, `vm`, `updates`, `report`, `settings`), joined
  in `__init__.py`. The constructor and the state it sets up live in `base.py`. A new page-facing
  method goes on the class of the area its screen belongs to; a method name may exist in one area
  only.
- `account` (`core/cloud/`) comes first: `screen_for()` starts from signed-in or not, then the
  account's kitchens, and nothing installs before sign-in. `vm_sign_in.py` signs the local VM in
  during install with one Approve click, through the VM's existing `/account` routes. Screens:
  `account`, `where`, `home`, `kitchen:*`, `connect*`.
- `agents.py` — the bundled agent manifests (`ui/agents/`), validated on load.
- `shell.py` — `Shell` tracks which page is showing; `guarded()` wraps each public `DesktopApi`
  method so it refuses calls (`NotLocalPage`) unless the local UI is the page showing. A new
  public method on any area class is covered automatically.
- `links.py` — `eggie://connect/<kitchen id>` (registered by the Windows installer and the mac
  `Info.plist`), which the browser console's **Open Eggie** opens. Any page can open one, so it only
  sets `DesktopApi.linked`; `screen_for` shows that kitchen's picker if the account owns it (or
  `local` with a VM). Windows hands a second launch's link over the single-instance pipe; macOS
  delivers links as Apple events (`providers/links_mac.py`).
- `jobs.py` — runs **one** slow job at a time on a worker thread (`JobBusy` otherwise):
  `InstallState` is a JSON file and two installs writing it would race.
- Two platform objects reach here, both from `host/providers`: the `VmProvider` (the machine) and
  the `DesktopPlatform` (tray, single instance, login). `run()`, `Controller` and `DesktopApi`
  take both; never reach a desktop method through the provider.
- `controller.py` — the window and tray as one app: close hides, `exit()` really closes, tray
  routes reach the page via `window.eggie.route()` or a `#route` reload when the console shows.
  If the tray cannot start, the app runs as a plain window for that run (close exits) and the
  failure goes to the log.
- `log.py` — the log file (`eggie.log` next to `settings.json`, rotated), set up by `run()` and
  named by the Doctor modal. **Never `print(..., file=sys.stderr)` here**: the Windows build is
  windowed, so `sys.stderr` is `None` and the line is lost. Use `logging.getLogger(__name__)`;
  stderr is mirrored while one exists. Job crashes land here with their traceback.
- `telemetry.py` — when the app sends its anonymous events (launch, setup run, job and uncaught
  errors) through `host/core/events.py`. `start_sender` builds the sender for both front doors,
  `main()` and `cli.setup`; `events=None` everywhere means send nothing.
- `host/core/report.py` and the `<dialog data-report>` in `ui/` — the Send report button beside
  every Copy log. `DesktopApi.report_preview` shows the cleaned text; `send_report` posts it only on
  the press, and the email only when ticked.
- `lifecycle.py` / `settings.py` — pure launch-mode decision and the `settings.json` flags that
  must outlive the VM (`install-state.json` is deleted on reset).
- Settings' address switch lives in the VM (`GET|PUT /local-address`), not in `settings.json`. It is read
  only while the VM runs: dialling a stopped one would start it.
- `ui/` — HTML/CSS/JS and bundled fonts, laid out as described below. Must work fully offline.
  This is **not** the browser console in `runtime/web/`; don't share assets between them.

When the VM is running, the same window shows the projects console (`localhost:<edge>`, entered with
a handoff code). The console's own top bar links back to the local screens and opens itself in the
system browser — there is no native menu.

Connect an agent (3a–3d) is local screens only; the console has no part in it, and its Agents tab
is cloud-only. `agents(kitchen_id)`
draws the picker from the bundled guides (`ui/agents/`, `agents.py`); an agent counts as on this
computer only when its app is found (a CLI on PATH is not enough), and never as connected without it and `view.connect_targets`
(owned kitchens, plus this computer once it has a VM; one not running is listed, not pickable).
`start_connect` runs `flow.Connector.connect_one` as a `connect` job whose `step` events drive 3b
and whose `("agent", "running", "sign_in")` switches to 3d. Every bridge method here takes only an
agent id and a kitchen id, checked against the loaded manifests and the owned targets, so a page
can't name what runs: `open_agent_download` opens the manifest's https `get_url`, `open_agent`
starts the provider's `agent_app(id)`. Guide bodies are HTML
from those files; `stepBody()` in `screens/connect/ready.js` rebuilds only the allowlisted tags as new elements (no `innerHTML`).
A step's picture on 3c is a button that opens it in the screen's `<dialog data-viewer>`
(`openViewer`): fitted to the window first, its full size on a click.

## Layout of `ui/`

No build step: the window loads these files as they are.

- `index.html` — the page around the screens (`#screen`, `#notice`, the report dialog, `#busy`) and
  the list of stylesheets and scripts, in load order.
- `main.js` — `refresh()` and `start()`: which screen to draw, and the start of the page.
- `shared/` — what several screens use. JS: the bridge and pushed events, `show()` and `fill()`,
  `ACTIONS` and `wire()`, busy, notice, copy, tray routes. CSS: `tokens.css` (the only file that sets
  colour tokens), icons, then one file per kind of component.
- `screens/<area>/` — one area's code, styles and `<template>`s side by side: `account`, `home` (with
  `where`), `cloud`, `connect`, `install`, `updates`, `settings` (with quit), `vm` (Doctor, repair,
  uninstall), `report`.

**A new screen:** put its template, script and styles in its area's folder. Add a new `.html` to
`TEMPLATE_FILES` in `shared/templates.js`, and a new `.js` or `.css` to `index.html`; a test fails on
a file nobody loads. Styles used by a second area move to `shared/`. A screen's small-window rules go
at the end of its own stylesheet.

## Things that will bite you

- **The scripts in `ui/` are plain scripts sharing one scope, not modules.** A top-level name must be
  unique across all of them, and code that runs at load may use only files listed before it.
- **Templates arrive by `fetch` after the scripts run.** `start()` waits for them and
  `window.eggie.on` queues events until then; don't call `show()` at load.

- **The title bar is recoloured by `DesktopPlatform.style_title_bar` on `events.before_show`.** DWM
  caption/text/border colours need Windows 11; Windows 10 keeps its default bar (the dark-mode
  buttons flag still applies). `title_bar_win.COLORS` is held equal to `ui/shared/tokens.css` by a test: change
  both together. The app often starts hidden at login, so the colours are re-applied whenever the
  Windows theme changes (`theme_win.ThemeWatch`, which also swaps the tray icon).
- **`min_size` and the window size are outer sizes** on Windows (title bar and borders included),
  so at the 800×560 minimum the page is about 784×521. Nothing in `ui/` may demand more;
  `#screen` scrolls instead. Check layouts at the page size, not the window size.
- **pywebview injects `window.pywebview.api` into every page the window loads**, including the
  console served from the VM. Hence the guard. Keep `create_window(js_api=None)` and register
  functions with `window.expose()`: pywebview resolves a dotted call name from `js_api` with plain
  `getattr`, so any object there lets a page walk `home.__func__.__globals__` past the guard. The
  guard checks the page showing, not the sender, and the local UI is plain
  `http://127.0.0.1:<port>`; the spec's "What the guard does not cover" names the residual race.
- Any page can open a new window, which pywebview hands to `webbrowser.open` (`os.startfile` on
  Windows), so `_default_start` wraps it with `web_links_only` — http(s) only.
- `ui/index.html`'s CSP must keep `script-src 'self' 'unsafe-eval'`. pywebview builds every bridge
  method with `new Function(...)`; under a bare `default-src 'self'` WebKit refuses it,
  `window.pywebview.api` stays `{}`, `pywebviewready` never fires, and the window shows only its
  background colour — with nothing on stderr. Invisible on Windows (WebView2 runs injected script
  outside the CSP), fatal on macOS. Pinned by `tests/host/desktop/test_ui_assets.py`.
- **`events.closing` decides closes** — on Windows the title-bar button and `window.destroy()`
  both fire it; on Cocoa only the red button does (`destroy()` is `NSWindow.close`, which skips
  `windowShouldClose_`, and the mac tray re-points Cmd+Q at Quit Eggie and overrides
  `applicationShouldTerminate_`, so neither reaches it). `Controller` lets a close through only after
  `exit()` or `allow_exit()`. A new close path must go through one of them or it becomes a hide.
- **Windows sign-out, restart and installers close the window themselves.** pywebview cancels any
  close our handler refuses, whatever the reason, so `desktop.let_session_end_close` wraps the
  winforms form's `on_closing` before `create()` and calls `Controller.allow_exit()` for
  `WindowsShutDown` / `TaskManagerClosing`.
- **macOS Dock → Quit, logout and restart do not stop the VM.** `tray_mac` overrides
  `applicationShouldTerminate_` to `NSTerminateNow`; otherwise the close-to-hide handler cancels
  termination and blocks logout.
- **macOS tray callbacks run on a daemon thread.** pywebview's Cocoa window methods dispatch to
  the main thread and wait, so calling them from the main thread deadlocks.
- **macOS learns of a login launch only after `webview.start()`.** SMAppService passes no
  `--background`, so `report_launch` holds `app_launch` on a thread until
  `Controller.login_launched` is set or 10 s pass (`login_launch_reported_late`). A resumed or
  tray-less launch never registers the watch, so it times out as `background: false`.
- **Quit is not a job.** `JobRegistry` runs one job; Quit anyway must work while an install holds
  it. Quit exits even when stopping the VM fails.
- **Single instance on Windows is a per-user named pipe without an authkey.** The key
  authenticated nothing and blocked `accept()`.
