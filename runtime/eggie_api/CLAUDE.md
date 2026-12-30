# runtime/eggie_api/ — the in-VM API

FastAPI service shipped as the `eggie-api` Docker image, built from this directory alone (own
`pyproject.toml`: fastapi, uvicorn, pyyaml). Runs as a non-root user in the docker group. Tests:
`tests/runtime/api/` (the root `pyproject.toml` puts `runtime/` on `pythonpath`).

**Never import `host/`** (`tests/runtime/api/test_no_host_import.py`), and no platform branching —
the guest is always Linux (`tests/test_no_platform_leak.py`).

## Shape

One dependency edge: `rest → services → domain | infra`. `tests/runtime/api/test_layering.py`
fails on anything else.

- `domain/` — pure logic, no I/O: compose port helpers (`compose.py`), web-service detection
  (`detect.py`), Traefik overlay generation (`overlay.py`), project identity/slug and failure
  classification (`project.py`), secret rules (`secrets.py`), the sync plan (`sync.py`).
- `infra/` — I/O adapters, no business rules: `runner.py` (`LocalRunner`, the in-VM twin of the
  host's `VmProvider.exec`: same `Completed` contract, never raises; inject a fake in tests),
  `db.py` + `repos/` (one repository per sqlite table over one shared connection), `migrate.py`,
  `docker.py` (compose and label commands), `cloud.py` / `github.py` (HTTP clients), `files.py`,
  `uploads.py` (`UploadStore`), `tunnel.py`, `health.py` (readiness probes), `disk.py`,
  `connect.py`, `reconcile.py`.
- `services/` — one class per feature area, holding state, locks and threads; takes its
  dependencies in the constructor. `loader.py` is the read-only project reader everything else
  may hold; `lifecycle.py` owns start/stop jobs and the per-project lock contract; `jobs.py` is
  the in-process job registry; `locks.py` the non-blocking per-project locks.
- `rest/` — the only tree importing FastAPI (named `rest`, not `http`: see below). `app.py`'s
  `create_app(*, config=None, services=None, **overrides)` is a **factory on purpose**: no
  module-level `app`, so importing it opens no sqlite file and starts no thread; it calls
  `wiring.build()` when not handed services. `auth.py` is the middleware, `errors.py` the one
  class → status map, `schemas.py` the request models, `routers/<feature>.py` one `build(services)`
  per feature. A router parses the request, calls one service method and shapes the response:
  no `try/except`, no locks, no business branching.
- `wiring.py` — `build(config, **fakes) -> Services`, the composition root; `__main__.py` is the
  uvicorn entrypoint (`python -m eggie_api`) and the only place the long-running loops start (sync, project resume);
  services start their own short-lived pollers on demand.
- `errors.py` — `EggieError(code, message)` and its subclasses (`NotFound`, `Conflict`,
  `Invalid`, …). Anything below `rest/` that wants the caller to act raises one with the wire
  code; the status comes from the class. Transport exceptions (`CloudError`, `GitHubError`,
  `NotSignedIn`, `JobFailed`) never reach HTTP — the calling service translates.
- `config.py` — `ApiConfig`, the **only** place the domain and edge port may come from.
- `constants.py` — values shared with the host and the guest CLI, held equal by
  `tests/test_constants_agree.py`. `API_VERSION` here is the wire protocol, not the release
  number (see `runtime/CLAUDE.md`).

### Adding a feature area

1. A table → `infra/migrate.py` migration + `infra/repos/<name>.py`, added to `Repos`.
2. `services/<name>.py` taking the repos and services it needs; raise `errors.*` subclasses.
3. `rest/routers/<name>.py` with `build(services)`; add it to `FEATURES` in `rest/app.py`.
4. Construct it in `wiring.build()` and add the field to `Services`.

## Routing and auth

Every feature router (`FEATURES` in `rest/app.py`) is mounted **twice**:
- at `/` behind the bearer token (`/opt/eggie/api.token`) — the host and the in-VM CLI;
- at `/api` behind the `eggie_session` cookie plus a `Host`/`Origin` allowlist — the browser
  console, reached through Traefik on the edge port.

The desktop gets the browser a session via `POST /sessions/handoff`; a signed-in page gets the
system browser one via `POST /api/sessions/handoff`
(`../eggie-resources/superpowers/specs/2026-09-21-web-ui-agent-prerequisites-design.md`).
Every non-2xx body is `{"error": {"code": ..., "message": ...}}`, produced by one exception
handler — the host's `ApiClient` and the console both depend on that shape.

A change to a route the **host** calls that isn't backward compatible needs an `API_VERSION` bump
and a host release. Prefer additive changes.

## Feature areas

- **Instances** (`services/instances.py`) — `GET /api/instances` (console only) lists the account's
  kitchens from `GET /v1/instances`, trimmed to what the switcher shows; `current` is the row whose
  `console_hostname` equals `site_host`. Health names the web app (`ApiConfig.web_url`, env
  `EGGIE_WEB_URL`) so the console knows where to send the user.
- **Site** (`services/site.py`, `services/certificates.py`) — `ApiConfig.site_host` (from
  `EGGIE_SITE_HOST`) switches it on. `SiteSignIn.redeem` tries local handoff codes first, then
  `POST /v1/instances/handoff/redeem` with the account token. `Certificates.refresh` is a sync pass: the service lists
  certificates by id and each pair is stored in `<edge_dir>/certs/<id>/` (`cert.pem`, `key.pem`,
  `meta.json` with its `names`, staged as `<id>.tmp` and moved with one rename; an id outside
  `[A-Za-z0-9_-]+` is skipped). A renewal has a new id; a dropped pair keeps counting while a listed
  pair sharing one of its names is not installed yet, else stops at once, and leaves disk on the
  next pass. A domain serves by the names installed `domain` pairs cover (`covered_hosts`), not by
  its `certificate_id`, which only says what to fetch. Listed daily, at once when a wanted id is
  missing, and after `recheck()` (Domains calls it on a remove, `forget_project` or queued delete). The site sync pass then runs `services/edge.py`'s `Edge.write`, which
  renders `build_edge` to `<edge_dir>/edge.yml` (the only file Traefik parses; `edge.yml.new` + rename, only
  when the text changed). `Account.seed_from` imports `/opt/eggie/account.json`
  once at start (`__main__`) and rotates the pair at once (user data keeps a copy);
  `Account(managed=True)` refuses sign-in and sign-out on a site. Handoff codes minted locally
  start with `lh_` and are never forwarded to the service. `/health` carries `site`;
  `connect.facts` knows `"site"`; `Public` reports `not_available`. Browser allowlist and `Secure`
  cookie: `rest/auth.py::cookie_options`. `InstanceProjects.report`
  (`services/instance_projects.py`) is a site-only sync pass: it `PUT`s the full project list to
  `/v1/instances/me/projects` on change and every 10 minutes; `public_url` only while
  `started_ok`. Lifecycle status writes wake the loop (`on_status`).
- **Domains** (`domain/hostname.py`, `services/domains.py`, tables `domains` + `domain_deletes`, v10) —
  site only (`Services.domains` is `None` on a local VM). The service decides every status; the API
  mirrors `GET /v1/instances/me/domains` (every pass while a domain is not `active`, else every
  10 min) and relays add / remove / primary / check. A listed domain is never deleted because its
  project is missing; only hostnames queued by `forget_project` are. Rows naming no plain hostname,
  or this site's own names (`routable`), are dropped; a repeated name keeps its last entry; `changed`
  fires only when a field other than the check times moved. `warning` (`warning_json`) is carried
  to the custom rows of `addresses()` and never changes serving. The site's edge pass is
  `domains.sync`, `certificates.refresh(domains.certificate_ids())`, `edge.write`, each step on its own.
  Routes (`rest/routers/addresses.py`, site only): `GET /projects/{id}/addresses` on both mounts;
  add / remove / primary / check at `/api` only. `GET /.well-known/acme-challenge/{token}` is the
  one path open on a custom host (`rest/auth.py`, any Host; containers on the edge network reach
  it too). `Domains.challenge` answers a token the service answered in the last 10 min from a
  64-entry cache; any other token needs the shape `[A-Za-z0-9_-]{20,200}`, 20 a minute per client
  address (`ratelimit.client_address`) and 300 in all, else 404 without calling the service. A
  queued name is let go of by one helper (`_let_go`) for the sync pass and `add`: claimed under the
  lock, deleted on the service outside it, unqueued only after the service let go; a second caller
  skips it (sync) or gets `domain_busy` (`add`). The payload's `domains` comes from the
  mirror; `loader.primary_url` puts the serving primary domain in `urls[0]` (probe keeps `host_for`).
  `DELETE /projects/{id}` forgets the project's domains unless `keep_domains=true` (replace import).
- **Secrets** (`domain/secrets.py`, `services/secrets.py`) — per-project values in `state.db` (`secrets`, v6), outside
  every project folder and never synced; requests (`secret_requests`: name + hint) ask the owner
  for one and vanish once it has a value. The project's `.env` is never read or written. A service
  gets a name unless it sets that name to a non-empty literal in its own `environment:` (`declared`).
  `compose_up` lists bare names in `.eggie/overlay.yml`; values go only into the environment of
  compose commands that load the user's file (`up`, `ps`, `down`, `logs`, `container_id`) — compose
  interpolates the file for each, so `${KEY:?}` breaks any that lacks them. `restart_needed` =
  `started_ok` or `crash_looping` and `secrets_changed_at > last_started_at`; a start is stamped
  before it reads values. Reserved names (`COMPOSE_`/`DOCKER_`/`LD_`/`BUILDX_`/`BUILDKIT_`, `PATH`, `HOME`) are refused.
  Services pulled in through compose `include:` get no names. Purge drops values and requests.
  A secret has a `kind`: `text` or `file` (≤64 KB, any bytes, base64 in `state.db`). At every start the API writes
  files to `<secrets_root>/<project_id>/` (dir 0700, files 0444, `EGGIE_SECRETS_ROOT`), and the overlay mounts them
  read-only at `/run/secrets/NAME` via top-level `secrets:`; env `NAME` is that path. Push manifests are format 2 (carry kind).
- **Files** (`infra/files.py`, `services/files.py`) — `POST/GET /projects/{id}/files`, `PUT/GET/DELETE
  /projects/{id}/files/{path}`; replaces the 32,767-char `wsl.exe` command-line ceiling.
  `extract_archive` **merges** an uploaded tar or tar.gz (the console sends plain tar, the host
  client gzip) into the project dir and rejects absolute paths,
  `..` escapes and escaping links via `tarfile`'s `filter="data"` plus an explicit absolute-path
  check (the filter silently normalizes absolute names instead of refusing).
- **Uploads** (`infra/uploads.py`, `services/uploads.py`) — resumable chunked uploads staged in `/opt/eggie/uploads`,
  outside `projects_root`; the staged file's size is the offset.
- **Reconcile** (`infra/reconcile.py`) — project folders with no state row (made by a coding agent),
  for the console's adopt flow.
- **Delete** — `DELETE /projects/{id}?purge=true` removes volumes and the folder; plain DELETE keeps
  them.
- **Connect** (`infra/connect.py`) — `GET /connect` turns `/opt/eggie/connect.json` into
  `{vm, ssh}`; the SSH port is `host/providers/eggie.yaml`'s `ssh.localPort`, held equal by
  `tests/test_constants_agree.py`.
- **Account / cloud sync** (`infra/cloud.py`, `services/account.py`, `services/sync.py`) — the Eggie service
  (`EGGIE_CLOUD_URL`, default `https://app.eggie.io/api`). Every call sends
  `User-Agent: Eggie/<version> (<host OS from connect.json>)`. Device-code sign-in, tokens in
  `state.db`; `sync.py` gives each local project a service record
  (`client_ref = <device_id>/<local_id>`) on a thread. Only the console is locked until sign-in —
  the CLI and agents never wait on it. Service gaps are **not** worked around here; see
  `../eggie-resources/superpowers/specs/2026-09-23-account-sign-in-sync-design.md` §7.
- **GitHub** (`infra/github.py`, `services/github_link.py`) — Device Flow (`EGGIE_GITHUB_CLIENT_ID`, no
  secret); token in `/opt/eggie/github/token` (0600). The API never touches a user home: it writes
  a token-free `desired.json` with a rising `generation`; a systemd path unit runs
  `install/lib/github-apply.sh` as root, which echoes the generation into `applied.json`. "Ready"
  only when the two match; `applied.json` missing after 30 s means the runtime predates the feature.
  `POST /github/clone` passes the token to git only through the child's environment.
  **Put on GitHub** (`services/github_publish.py`, `domain/github_publish.py`, `/api` only):
  `GET|POST /api/projects/{id}/github` → job kind `github` (`preparing`/`creating`/`uploading`):
  git init, `.gitignore` lines, refuse a `.env` in the index or any commit and files > 100 MB,
  commit as the connected user, private repo, `origin`, push. `origin` is the only record, so a
  retry only uploads. Payload `repo` needs a `refs/remotes/origin/*` ref (`infra.github.uploaded`),
  `remote_elsewhere` marks a non-GitHub origin. Every git call goes through `git_argv`
  (`safe.directory=*`: agents own folders as another uid; hooks off).
- **Public URL** (`services/public.py`, `infra/tunnel.py`) — a project's temporary public URL. The Eggie service owns the
  Cloudflare tunnel and its routing; the VM asks for a URL, keeps the token in
  `/opt/eggie/tunnel/token` (0640, present only while a URL is on; the directory is mounted
  read-only into the client) and starts the profile-gated `tunnel` service in `stack.yml` through
  compose. The service rewrites Host to the project's local hostname, so overlays are unchanged;
  apps that build absolute URLs from Host send public visitors to `*.local.eggie.space`. Only the
  console turns it on or off (POST and DELETE are mounted at `/api` alone); the CLI never shows it.
  Nothing about it is in `state.db`: the service is the record, the API keeps only a memory of it
  and re-reads the account's active URL (`GET /v1/tunnels/url`) on each sync pass. The `tunnel`
  network reaches the VM through its gateway, so every port published on 0.0.0.0 (the api's, a
  project's `ports:`) is reachable from the tunnel client. Design:
  `../eggie-resources/superpowers/specs/2026-09-24-public-url-design.md`.
- **Agents** (`services/agents.py`) — `GET /agents/status` and `POST /agents/{id}/setup`. The API never
  reads a home: it bumps counters in `/opt/eggie/agent-status/` (`check`, `setup/<id>`) and returns
  the root runner's `status.json` (`runtime/install/lib/agents.py`), one poll behind. Setup is only
  requested when the agent isn't connected and its setup isn't `installing`/`ready`, so Retry after
  `failed` is the same call. Manifests are read from `/opt/eggie/runtime/agents`.
- **Local address** (`services/local_address.py`, table `settings`, v11) — local VM only (`None` on a site).
  Every project is routed on its own host and on `<name>.localhost` (a second service on
  `<service>.<name>.localhost`, not `--`: browsers count each `x.localhost` as its own site); `loader.shown_domain` picks which one
  `urls`, `web` and a public address's `local_url` show. A thread looks a name up every 30 s (started in
  `__main__`, so tests never reach DNS) and requests read its last answer. `GET|PUT /local-address`:
  `mode` `auto`/`always` (the desktop app's setting) and `in_use`. The project row's `domain`, the health
  probe and the hostname sent to the service never change.
- **Desktop events** (`domain/desktop_events.py`, `services/desktop_events.py`) — `POST /desktop-events` relays the console's `signup_screen_shown` / `signup_started` to the service's `/v1/desktop-events` on a daemon thread and answers 202 `{}`. Any other event, key or pattern is a 400; failures are only logged.
- **Runtime update** (`services/runtime_update.py`) — `GET|POST /api/runtime/update` (console only). Holds
  no state: `available.json` (written by `install/lib/update-check.sh`) and `status.json` (by
  `update-now.sh`) are read on every call, since the update recreates this container. POST bumps
  `update/request`; a bump nobody picked up in 2 minutes, or a `running` status older than 30, reads
  as `failed`. `available` is shown only when it is a newer `runtime-vX.Y.Z` than `runtime.version`.
  On a branch install it is the branch's own name, dropped once `runtime.build` is newer than the check;
  `installed` is `<branch> (<commit>)` from `runtime.build`, which a rolled back update leaves alone.
- **Recipes** (`services/recipes.py`, `infra/recipe_zip.py`) — `GET /recipes` (published recipes
  with a `summary`) and `POST /recipes/{slug}/get` for `eggie recipe list|get`. `get` downloads the
  bundle from the Eggie service inside the request (no job), checks size and sha256, unpacks into
  `<projects_root>/.recipes/<slug>/<version>/` and returns `RECIPE.md`'s text as `instructions`; a
  version already there is not downloaded again. Caps: zip 100 MB, 10 000 entries, 500 MB unpacked;
  no links, no paths leaving the folder, modes reset to 0664/0775, folders 2775 (group-writable). The API never runs anything from a
  bundle. Design: `../eggie-resources/superpowers/specs/2026-11-13-recipe-bundles-design.md`.
- **Push / Transfers** — local side: `services/push.py` (job kind `push`, console-only routes
  `GET|POST /api/projects/{id}/push` in `rest/routers/push.py`) packs a bundle with `infra/bundle.py`
  (tar: `manifest.json`, `files/`, `volumes/<key>/`; data is every named volume that exists locally, a bind folder is a file)
  in a root helper container, then sends it with `infra/instance.py` (`InstanceClient`, TLS always
  verified, `EGGIE_INSTANCE_CA_FILE` adds trust for staging certs). Kitchen side: `services/transfers.py`
  and `rest/routers/transfers.py` (`POST /api/transfers`, `PUT .../bundle`, `GET .../{push_id}`,
  `GET /api/ready`), site only, with their own auth branch in `rest/auth.py` (ticket and push token in
  `Eggie-Transfer-*` headers, never URL or log). The kitchen unpacks with
  `python -m eggie_api.infra.bundle unpack` (root container, `filter="tar"`; refuses absolute names,
  devices, FIFOs, escaping hard links). Only `volumes/` keeps the sender's numeric owners and modes;
  every project file gets the staging folder's group (the VM's `docker`, via `/opt/eggie`'s setgid)
  and `g+rwX`, directories setgid. A repeat push sends `Eggie-Transfer-Replace: all` only after the
  console's confirmation and replaces files and volumes alike. Opens are limited to 10 a minute per sender address (1024 tracked) and 60
  in all; a compose `name:` that is another kitchen project's is `bad_bundle`. It takes project identity from the grant only (a pushed `project.yml` `id` is rewritten) and drops an opened push with no upload after 10 minutes. `pushed_projects` keeps pushed projects out of the kitchen's
  sync; `instance_pushes` (sender) turns a local delete into `Forget`. Error copy is rendered here;
  the console shows the API's messages. Design: `../eggie-resources/superpowers/specs/2026-10-20-push-to-kitchen-design.md`.

## Testing

- `tests/runtime/api/test_acceptance_detection.py` runs the real-world compose shapes in
  `tests/fixtures/compose/` through `detect_web` — add a fixture when changing detection rules.
- `_slug` is mirrored in the console; both sides read `tests/fixtures/slugify-cases.json`
  (`test_slug_cases.py`). Change the fixture, not just one implementation.
- `fake_cloud.py` / `fake_github.py` stand in for the network.

## Things that will bite you

- The `tunnel` service is behind a compose profile. A plain `docker compose -f stack.yml up -d` or
  `pull` never touches it; the API's own compose calls pass `--profile tunnel`, and so must anything
  else that means to include it.
- A project's `status` in `state.db` is the last start/stop outcome, not a live reading. Projects
  get no restart policy, so after a VM reboot only `LifecycleService.resume_all()` (run from `__main__`)
  brings the `started_ok` ones back; without it Traefik answers 404 under a "running" badge.
- `ran_ok` on the project payload is "ever answered", set once by a start that passes the readiness
  check or by a `recheck` that clears a stale problem; it never goes back to false. A refused start
  stores Docker's last lines as `failed_to_start`; only a good start clears it, `recheck` skips it.
  `origin` is `new`/`github`/`folder`; `POST /projects` accepts only `new` and `folder`, clone sets `github`.
- Anything the API creates inside a project must be group-writable: login users are never the
  API's uid. The API runs under umask 002 (`__main__.UMASK`) for that, and never relies on
  `install.sh`'s default ACL on `/opt/eggie/projects` alone: a VM can lose it, and then every
  project made in the console came out 2755. An explicit `chmod` to 755/644 would undo both.
  The reverse direction:
  files a login user copies in (`cp`, `rsync`) keep 644/755 whatever the ACL, so Start and Put
  on GitHub call `docker.ensure_writable` on the paths they write, which repairs only those, as
  root (`infra/permissions.py`). Never widen it to the whole tree: it would open data folders.
- A database whose data sits in a project folder (`./pgdata:/var/lib/postgresql/data`) travels as
  project files: a push replaces the kitchen's copy and gives it the project files' group and modes,
  which Postgres refuses (it wants its own user and 0700). Data belongs in a named volume, as the
  `eggie-setup` skill says.
- An API restart during a kitchen import's replace step loses `transfers/in/<push>/old` (the sweep
  deletes it); a put-back that fails moves it to `transfers/kept/<project>-<push>` instead; a failed volume restore leaves that volume empty (it is removed before copying).
- A top-level directory or module in `eggie_api/` must not share a name with a stdlib module (`http`,
  `json`, …): the image's working directory is first on `sys.path`, so it would shadow the stdlib.
  `test_layering.py` pins it.
