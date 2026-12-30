"""Host-side constants.

Deliberately separate from `eggie_api/constants.py`: nothing under `host/`
may import `eggie_api/`. Names appearing in both modules are held equal by
`tests/test_constants_agree.py` -- that test, not a shared import, is what stops
the two copies drifting.

Guest paths are derived from GUEST_ROOT rather than spelled out, and the runtime
shell tests compare install.sh's literals against these names, so the host and
the runtime cannot end up pointing at different files.
"""

# The desktop app's own version, shown on the status screen and in the
# diagnostics text. Bumped with pyproject.toml's.
APP_VERSION = "0.3.6"
# "rc.N" in a release candidate build and nowhere else: the release workflow
# stamps it into the checkout it builds (scripts/ci/app_release.py). Always
# empty in the repository, which tests/host/test_app_version.py holds.
APP_CANDIDATE = ""
# The branch whose runtime this app brings: "dev" in a candidate built from dev,
# stamped with the line above. Empty means the newest public release.
APP_RUNTIME_REF = ""
# What the app calls itself: "0.3.6", or "0.3.6-rc.1" for a candidate.
APP_FULL_VERSION = f"{APP_VERSION}-{APP_CANDIDATE}" if APP_CANDIDATE else APP_VERSION

# Desktop app releases are tagged app-vX.Y.Z on this repository, candidates
# app-vX.Y.Z-rc.N. runtime-v* releases share the list and only its first page
# is read, so ask for the max.
HOST_RELEASES_URL = "https://api.github.com/repos/eggie-io/eggie/releases?per_page=100"

GUEST_ROOT = "/opt/eggie"
GUEST_PROJECTS = f"{GUEST_ROOT}/projects"
API_PORT = 39099
# Forwarded by the providers, not used to build URLs on the host: the api
# service's payloads carry every URL the CLI prints.
EDGE_PORT = 39080
# The host only needs the domain to hand the installer's smoke test a value;
# every project URL it prints comes from the api service's own payload.
DEFAULT_DOMAIN = "local.eggie.space"
VERIFY_PROJECT_ID = "eggie-selftest"
# The api service decides what a project must contain; the host only needs the
# name to refuse an empty folder before uploading it. Declared on both sides so
# the constants test fails if the api service ever accepts a second spelling.
COMPOSE_FILE = "docker-compose.yml"

# The host knows only where the runtime's entrypoint lives and which file says
# it finished; what gets installed, and which version, is decided in the VM.
RUNTIME_URL = ("https://raw.githubusercontent.com/eggie-io/"
               "eggie/main/runtime/install/get.sh")
# The branch whose runtime is tried before a release.
DEV_BRANCH = "dev"
RUNTIME_MARKER = f"{GUEST_ROOT}/runtime.version"
# Names the branch an app moved this VM to; get.sh keeps it. Absent when a
# person chose the branch, and then no app may move the VM off it.
RUNTIME_BY_APP = f"{GUEST_ROOT}/runtime.by-app"
# get.sh's exit code when the VM cannot reach a site it installs from.
BOOTSTRAP_NETWORK_EXIT = 75

# Written by the host on every connect; the VM's boot-time updater reads it to
# stay on releases this host can drive.
HOST_JSON = f"{GUEST_ROOT}/host.json"

# Generated in the guest by the runtime installer, never pushed from the host.
# The host reads it fresh per client via provider.exec(root=True) rather than
# caching a copy -- see host/client.py.
GUEST_TOKEN = f"{GUEST_ROOT}/api.token"

# The api service's API numbers this host can drive. A runtime release that
# keeps the routes compatible keeps the number, so it never needs a host
# release.
SUPPORTED_API = frozenset({1})

# The code the api service answers when it has no usable token of its own.
# Declared on both sides so a rename on one side without the other fails
# test_constants_agree instead of silently breaking connect_step's repair path.
API_UNCONFIGURED = "api_unconfigured"

# Base of the Eggie service API that receives anonymous onboarding events.
SERVICE_API_URL = "https://app.eggie.io/api"

# Origin of the Eggie web app, where the sign-in page and checkout live.
WEB_APP_URL = "https://app.eggie.io"
