# runtime/web/ — the browser console

React + Vite + TypeScript npm workspace, shipped as the `eggie-web` nginx image. Traefik routes
`localhost:<edge>/` here and `/api` to the API. A sibling of the API inside `runtime/` — never nest
it in the Python package. Not to be confused with `host/desktop/ui/` (the native window's local
screens); don't share code or assets with it.

## Commands (Node ≥ 24)

```bash
npm install
npm run dev          # Vite + in-browser mock API; ?scenario=<name> picks a state —
                     # the list is SCENARIOS in apps/console/src/mocks/handlers.ts
npm test             # Vitest (all workspaces)
npx vitest run apps/console/src/projects/view.test.ts   # one file
npm run typecheck
npm run build && npm run check-offline
```

The image build needs `--build-context fixtures=tests/fixtures` and
`--build-context agents=runtime/agents` (use `packaging/images/build.sh`);
a bare `docker build runtime/web` fails. Release versioning is in `runtime/CLAUDE.md`.

## Structure

- `packages/ui` — the kit: tokens, fonts, components, drawn from the Eggie design system
  (claude.ai/design project "Omelet: Linux VM Setup UI": `Eggie Host + Console v3.dc.html` and
  `_ds/eggie-console-design-system-…`), never from `host/desktop/ui`.
  Imports are held to React and its fonts by `packages/ui/test/boundary.test.ts`.
  - Every icon is `<Icon name=…>`; the glyphs (the design system's 24px stroke set) are paths in
    `src/icons.ts`, so a new one is added there, not drawn inline. `Button`, `IconButton`, `Badge`
    and `Notice` take an icon by name.
  - `src/tokens.css` holds every colour, type, space and shape token, light on `:root` and dark
    twice (OS setting and the `.om-theme-dark` gallery wrapper). `packages/ui/test/tokens.test.ts`
    fails on a `var(--x)` that no CSS declares, so a renamed token can't silently resolve to nothing.
    No hex colours in TSX or module CSS (the QR code's black-on-white is the one exception).
- `apps/console` — the app. `/kit` is the component gallery in both themes.
  - `/p/:id/*` pages render inside `screens/project/ProjectLayout.tsx`: it owns the project menu
    (`ProjectMenu.tsx`; its Secrets and Public address notes come from `menu.ts`'s `menuNotes`) and
    the Public address and Delete dialogs (Analyze is its own page, `AnalyzePage.tsx`,
    `/p/:id/analyze`). Overview, Files and Secrets render content only, starting with `TitleRow.tsx`: its actions share the title's line and the title is cut short instead; below 600px of row width Restart and Stop show only their icons. An unknown or deleted id still gets the layout, with a
    bare menu. `projects/color.ts`'s `projectColor` gives a project its tile colour, stable per id.
  - `/p/:id/secrets` — the Secrets page; `projects/secrets.ts`'s `nameProblem` mirrors the API's
    name rule. Sections: Requested (name with its hint, value), Your secrets (write-only, typed values visible), Not used by the latest push, Add. While `start_when_ready` is set a notice offers "Start without them" (the ordinary `up`). Start on a project with `secrets_requested > 0` calls `start-when-ready` and lands here. Mock: `?scenario=secrets`, `instance-waiting-secrets`.
  - `/p/:id/domain` — the Custom domain page, on a site only (the menu item hides and the route redirects to the overview on a local VM). It lists `GET /projects/{id}/addresses` (custom rows, then the Eggie row) and sends add / remove / make primary / check now; the service decides every status, problem, DNS record and message, and the page shows them as they come. `domains/domains.ts` decides labels, tones, when the DNS box (also on an active row whose `warning` is `dns_moved`; any warning shows like a problem) and the address hint show, the Eggie row's note and the poll rate (5 s until every domain is active and serving here); the Overview shows the project's domains under "Your own domain" on a site (`DomainBlock`, with an Attach or Manage link to this page); the hint's dismissal is per browser (`eggie.domainHint.<id>.<hostname>`). Mock: `?scenario=domains-none`, `domains-waiting`, `domains-active`, `domains-problem`, `domains-unavailable` (project `shop`).
  - `/p/:id/docs/:page?` — pages an agent wrote in the project's `.eggie/docs/*.md`, read through the
    files API (no API of their own); the menu item shows only when one exists. `docs/markdown.ts` maps
    `marked`'s lexer tokens to a tree `DocView.tsx` draws (never `marked`'s HTML; raw HTML stays text),
    `docs/pages.ts` resolves links and images. A ```` ```qr ```` block draws a QR code. A ```` ```secret ```` block (`name: NAME`, optional `file: true`) draws a write-only field that saves into the project's secrets; values are never shown.
    The Secrets page shows a file picker for file secrets (requested with `--file` or by a `file: true` block); its Add form is text-only. `eggie secret request NAME "hint" --file` asks for one. Mock: `?scenario=docs`.
  - `push/push.ts` decides the Push dialog (kitchen rows, the repeat-push confirmation, floating-tag warnings, menu state, secrets link) with no React; `screens/project/PushModal.tsx` renders it and shows the API's messages as they come (the server renders the error copy). Mock: `?scenario=push-no-account`, `push-offline`, `push-no-instances`, `push-instances`, `push-running`, `push-done-secrets`, `push-rate-limited`, `instance-waiting-secrets`.
  - GitHub on a project: `github/publish.ts`'s `repoLine` decides badge / **Put on GitHub** button / phase / last failure; `screens/project/RepoLine.tsx` sits under the title's status line (the Overview passes it to every state's `TitleRow` through `TitleExtra`) and `screens/github/PutOnGitHubModal.tsx` runs the connect steps (`ConnectSteps.tsx`, shared with the Bring-in dialog) and then the name form. The list row shows only the badge (`RepoBadge.tsx`). The API writes every error message. Mock: `?scenario=github-put-fails` (first upload fails; the name `taken` is refused).
  - Instance switcher: `instances/instances.ts` decides the rows (`switcherEntries`: owner check, then status, then signed-out; "This computer" only on the local VM, never clickable), `shell/InstanceSwitcher.tsx` is the top-bar popover (fetches `GET /api/instances` when opened; a pick navigates to `openInstanceUrl`, through `openExternal` in the desktop window; "New cloud kitchen" at the bottom opens `<web_app>/kitchens/new`). On a site the shell's back arrow links `<web_app>/kitchens/<id>` (the `current` row of the same query; `/kitchens` until it loads). The account menu's "Account settings" opens `<web_app>/account`. Mock: `?scenario=instances`, `no-instances`, `instances-down`.
  - `boot/boot.ts` carries `site` from `/api/health` on its result (App keeps the last one) into `SiteContext` (`useSite()`, and `webApp` likewise into `WebAppContext`/`useWebApp()`; the initial state comes from the page address via `isLocalHost`, so `undefined` occurs only on a non-local address before the first boot answer); on a site the signed-out screen redirects (`window.location.replace`) to `<web_app>/kitchens/open?host=…` via `site/signIn.ts`, or shows a Sign in button after a refused code (`handoff_spent`, so a failing redeem cannot loop), the sign-in screen says the server lost its sign-in (no button), the project menu's Public address item and sign-out are hidden, and the agents card drops rows for facts that do not exist (`key_file: null`). Mock: `?scenario=site`, `?scenario=site-signed-out`.
  - `screens/list/LocalAddressNotice.tsx` tells once (dismissed per browser) why projects open at `.localhost`; not shown when the person chose it in the desktop app. Mock: `?scenario=no-dns`.
  - Runtime update: `update/update.ts`'s `updateView` decides the header pill (`shell/UpdateButton.tsx`, shown only when `GET /api/runtime/update` has an `available` release), the full-page `screens/UpdatingOverlay.tsx` while `state` is running, and a one-time reload once `installed` moves from where this tab started. Fetch errors keep the last data, since the API restarts mid-update. Mock: `?scenario=update-available`, `update-failed`, `updating`.
  - Sign-in (`screens/account/SignIn.tsx`, shown for boot's `needsAccount`): `account/account.ts`'s `signInView` decides the choice (Create free account / I already have an account) or "Finish in your browser", and the address each opens (`createAccountLink`: the web app's `/signup?redirect=` back to the device page). The code is asked for when the screen shows, so a press only opens a link; a press that comes before the code opens nothing, and the waiting view then offers "Open <host>" instead of saying "We opened". The decisions between answers (`afterPoll`, `afterQuietCode`, `afterPress`) live there too. Mock: `?scenario=account-needed`, `account-denied`, `account-revoked`, `account-unreachable`; the mock approves 6 s after a click. When the desktop link carries `sid/app/os/osv/arch`, `desktop/events.ts` reports `signup_screen_shown` (once per mount, choice view) and `signup_started` (`method`) to `POST /api/desktop-events`; context is memory-only, the `managed` branch sends nothing.
  - `boot/boot.ts` decides signed-in / signed-out / needs-update / starting / not-answering from `/api/health`
    and `/api/session`; `createBoot` keeps the handoff code through a start and turns "starting" into
    "not answering" after 30 s of silence. Mock: `?scenario=starting`, `down`. `api/version.ts`'s `SUPPORTED_API` is held to the API's `API_VERSION` by
    `tests/test_constants_agree.py`.
  - `projects/view.ts` maps the API's `status`/`problem`/`job`/`empty` to one screen state for both
    the list and the project page (`waiting`/`setup` drive `HandoffCard.tsx`; mock `?scenario=handoff-new`,
    `-github`, `-folder`). `projects/slugify.ts` mirrors the API's `_slug`; both read
    `tests/fixtures/slugify-cases.json`.
    `screens/ProjectNameField.tsx` is the name field for a new project (New project, Bring in from
    GitHub): it previews the slug and says when `projects/nameFit.ts` finds letters it would lose.
  - `uploads/queue.ts` owns the chunked-upload protocol (resume at the API's offset, busy retry on
    the last chunk, hold on `disk_full`) with no React in it. One instance lives above the router in
    `uploads/QueueProvider.tsx`, so uploads continue across screens but stop when the page closes.
  - `imports/` — "From a folder" on the projects page: `plan.ts` drops `.git`/`node_modules`/… and
    names the project after the folder, `tar.ts` builds an uncompressed ustar+PAX Blob around
    references to the picked files, `send.ts` orders delete/create/upload per merge or replace
    mode with no React in it. One `POST /projects/{id}/files` request, no resume; the API unpacks
    it with Python's `tarfile`.
  - `desktop/desktop.ts` reads the `home=` address the desktop window adds to the handoff link (only
    `http://127.0.0.1:<port>`), which enables the shell's Home button and "open in browser". The
    window has its own agent picker, so the link carries no `connect=`/`added=`. The header shows a
    green "Running" `Badge`.
  - `/welcome` and `/welcome/:id` — first-run onboarding on a cloud kitchen only, the same picker and guide with a "Check the
    connection" last step. `onboarding/onboarding.ts` decides: shown only on a site, when no agent is connected,
    the counter is empty and this browser's localStorage has no done/skipped mark. On this computer it never shows. Mock: `?scenario=fresh` (a site with nothing yet).
  - `/agents` and `/agents/:id` — the agent guide (the "Agents" tab), on a site only: on this computer the
    tab, the routes (they redirect to `/`) and the handoff card's "Switch agent" are gone. The picker
    leads with **Open Eggie** (`eggie://connect/<current instance id>`, handled by the desktop app) and a
    link to the web app (`<web_app>`, via `openExternal`) to get it; beside it, after an "or", **Onboard your
    agent** copies the landing's prompt (`eggie.io/agent-ready.md`, which has the agent sign in and pick the
    kitchen); the guides sit below another "or" as compact "Connect by hand" rows. Inside the desktop window both ways and the "or"s are gone and the guides are cards. All content is in
    `runtime/agents/` (served at `/agent-guides/`; the Dockerfile copies it, a Vite plugin serves it in dev): `index.json` for order,
    `<id>/agent.json` with a `cloud` block (the only one read), an optional `card` of fields to copy, steps with an HTML
    `body` and a `media` list (screenshots and videos; more than one makes a slider). A slide opens
    large in `MediaViewer.tsx` (a click on a picture, or the Enlarge button): a picture then toggles
    between fitting the window and its full size, a video carries on from where it was.
    `src/agents/catalog.ts` validates it; `content.test.ts` fails on a file that doesn't parse or
    names a missing media file. `screens/agents/AgentMark.tsx` shows an agent's icon, or its
    initials when the image fails to load. `src/agents/rich.ts` parses the body into a tree of allowed
    tags that `RichText.tsx` renders as elements — no `innerHTML`.

## Hard rules

- **Works offline.** `scripts/check-offline.mjs` fails the image build on any load from another host.
- **Assets ship as files.** The CSP refuses `data:` fonts, hence `build.assetsInlineLimit: 0` in
  `apps/console/vite.config.ts`.
- **Open external addresses with `desktop.ts`'s `openExternal`** (an anchor click), never
  `window.open` — WKWebView hands only link activations to the system browser.

## Things that will bite you

- `apps/console/src/projects/slugify.test.ts` reaches `tests/fixtures/slugify-cases.json` by
  counting `../` segments from its own location, and that count must agree with `Dockerfile`'s
  `WORKDIR` (and the `COPY --from=fixtures` destination). Changing one without the other passes
  `npm test` in the checkout and fails only inside the image build.
- `runtime/agents/` is outside this workspace: the image needs `--build-context agents=runtime/agents`
  (use `packaging/images/build.sh`), and `content.test.ts` reaches it with five `../`, which
  matches `/runtime/agents` in the image only because `WORKDIR` is `/runtime/web`.
- In a `.module.css` file, CSS Modules renames animation names to local ones, and the shared
  `om-*` keyframes in `tokens.css` have no local twin. Write `animation: global(om-spin) …`
  (no colon). A bare name silently never runs; `packages/ui/test/animations.test.ts` checks.
- The first `file.size` of each picked file is a blocking disk stat (about half a millisecond in
  Chrome): 40k files freeze the page for 15 s. `imports/plan.ts` reads sizes in batches that yield.
- Don't read a picked folder into the page to build an upload. Gzipping 1.8 GB in the page took
  36 s and held the whole archive in the browser process; a Blob with the `File`s as parts is
  built at once and streamed from disk (180 MB peak, 5 s).
- Upload memory and progress can't be measured in the dev app: MSW's service worker reads every
  request body itself (7 GB for a 1.8 GB upload) and no upload progress or `load` event fires.
  Measure from a page that never booted the app. Playwright's `setInputFiles(directory)` and
  `fileChooser.setFiles()` also hand the page in-memory copies; only `setInputFiles(path)` of a
  single file is disk-backed like a real pick.
- A file input's `cancel` event bubbles, and `Modal`'s `<dialog>` closes itself on `cancel`.
  Stop it at the input, or dismissing the folder picker closes the whole dialog.
- A file input's `files` is a live list: resetting `value` to let the same pick fire again empties
  it, so copy the files out first. The folder picker in `ImportFolderModal` once lost every pick to this.
- nginx's `/agent-guides/` location has no SPA fallback, so its path must never be a console route
  prefix: `/agents/` once turned every guide reload into a bare 404. `content.test.ts` checks.
- `runtime/agents/claude-code/icon.webp` is 6 bytes shorter than its RIFF header says (likely cut by
  an old `text eol=lf` rule before images were marked binary), so browsers can't decode it and the
  picker shows "CC". Re-export it from the source image; patching the bytes won't bring it back.
