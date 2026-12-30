#!/usr/bin/env bash
# The runtime's entrypoint: choose a runtime ref, unpack that ref's runtime/
# into /opt/eggie/runtime and run its install/install.sh. Fetched on its own
# (the host's bootstrap, or `curl -fsSL <url> | sudo bash` on a cloud VM), so
# it can rely on nothing beside it. Run as root.
set -euo pipefail
# A private or misspelled repo must fail outright, not hang on a credential
# prompt nobody is watching.
export GIT_TERMINAL_PROMPT=0

REPO="${EGGIE_RUNTIME_REPO:-https://github.com/eggie-io/eggie}"
MARKER=/opt/eggie/runtime.version
# Which build of a branch is installed; absent for a release.
BUILD=/opt/eggie/runtime.build
# The branch an app moved this VM to (EGGIE_RUNTIME_BY_APP=1); absent when a
# person chose it. The app takes only the former back to a release.
BY_APP=/opt/eggie/runtime.by-app
RUNTIME_DIR=/opt/eggie/runtime
# Script-scoped, not local to main: the EXIT trap below runs after main
# returns, once main's own locals are already out of scope.
tmp=
# The host tells "blocked network" from any other failure by this code; equal
# to BOOTSTRAP_NETWORK_EXIT in host/core/constants.py.
NETWORK_EXIT=75

# site_problem <url>: "<what went wrong><tab><host>", or nothing when any HTTP
# answer comes back.
site_problem() {
  local rc=0 problem status
  # A dead resolver takes 10 s to say so; a shorter limit would hide it as "no answer".
  status="$(curl -sS "$1" -o /dev/null --connect-timeout 12 --max-time 15 -w '%{http_code}' 2>/dev/null)" || rc=$?
  # A slow line can time out after the site has answered.
  if (( rc == 0 )) || [[ -n "$status" && "$status" != 000 ]]; then
    return 0
  fi
  case "$rc" in
    6) problem="name not found" ;;
    7|28) problem="no answer" ;;
    60) problem="certificate not trusted" ;;
    *) problem="curl error $rc" ;;
  esac
  printf '%s\t%s\n' "$problem" "${1#*://}"
}

# unreachable_sites: the sites an install downloads from that do not answer,
# on one line grouped by problem. Docker Hub's file host is left out: it changes,
# and a retired name here would blame every failure on the network.
unreachable_sites() {
  command -v curl >/dev/null 2>&1 || return 0
  local site mirrors=(http://archive.ubuntu.com http://security.ubuntu.com)
  [[ "$(uname -m)" == x86_64 ]] || mirrors=(http://ports.ubuntu.com)
  {
    for site in https://github.com https://codeload.github.com \
        https://raw.githubusercontent.com https://ghcr.io \
        https://pkg-containers.githubusercontent.com https://registry-1.docker.io \
        https://auth.docker.io https://download.docker.com https://cli.github.com \
        https://deb.nodesource.com https://registry.npmjs.org "${mirrors[@]}"; do
      site_problem "$site" &
    done
    wait
  } | sort | awk -F '\t' '
    $1 != problem { if (problem) printf " (%s); ", problem; problem = $1; printf "%s", $2; next }
    { printf ", %s", $2 }
    END { if (problem) printf " (%s)\n", problem }'
}

# Asked only after a failure: a wrong answer must never stop an install that
# would have worked.
on_exit() {
  local rc=$? blocked
  trap - EXIT
  # tmp is set under the update lock; before that stack.next.yml is another run's.
  if [[ -n "$tmp" ]]; then
    rm -rf "$tmp"
    rm -f /opt/eggie/stack.next.yml
  fi
  if (( rc )); then
    blocked="$(unreachable_sites)" || blocked=""
    if [[ -n "$blocked" ]]; then
      echo "could not reach $blocked" >&2
      rc=$NETWORK_EXIT
    fi
  fi
  exit "$rc"
}

# release_api <repo> <tag>: the api number a release declares; empty when it
# declares none (every release cut before release.json existed).
release_api() {
  curl -fsSL "$1/raw/$2/runtime/release.json" 2>/dev/null \
    | tr -d ' \n' | sed -n 's/.*"api":\([0-9][0-9]*\).*/\1/p'
}

# resolve_ref <repo> <marker>: an explicit ref wins, a repair keeps what is
# installed, anything else takes the highest runtime-v* tag -- the highest one
# speaking an api in EGGIE_RUNTIME_API when that is set.
resolve_ref() {
  local repo=$1 marker=$2 tags candidates tag api
  if [[ -n "${EGGIE_RUNTIME_REF:-}" ]]; then
    echo "$EGGIE_RUNTIME_REF"
    return
  fi
  if [[ "${EGGIE_RUNTIME_REPAIR:-}" == 1 && -s "$marker" ]]; then
    cat "$marker"
    return
  fi
  if [[ -n "${EGGIE_RUNTIME_API:-}" && ! "$EGGIE_RUNTIME_API" =~ ^[0-9]+(,[0-9]+)*$ ]]; then
    echo "EGGIE_RUNTIME_API must be a comma-separated list of numbers, not '$EGGIE_RUNTIME_API'" >&2
    return 1
  fi
  if ! tags="$(git ls-remote --tags --refs "$repo" 'runtime-v*')"; then
    echo "could not reach $repo to find the latest Eggie runtime" >&2
    return 1
  fi
  # grep exits 1 when no tag matches; the empty result is handled below.
  candidates="$(sed -n 's#.*refs/tags/##p' <<<"$tags" | grep -E '^runtime-v[0-9]+\.[0-9]+\.[0-9]+$' | sort -rV)" || true
  if [[ -z "$candidates" ]]; then
    echo "$repo has no runtime-v* release to install" >&2
    return 1
  fi
  if [[ -z "${EGGIE_RUNTIME_API:-}" ]]; then
    head -n 1 <<<"$candidates"
    return
  fi
  while read -r tag; do
    api="$(release_api "$repo" "$tag")" || true
    if [[ -n "$api" && ",$EGGIE_RUNTIME_API," == *",$api,"* ]]; then
      echo "$tag"
      return
    fi
  done <<<"$candidates"
  echo "no runtime-v* release in $repo speaks api $EGGIE_RUNTIME_API" >&2
  return 1
}

# fetch_runtime <ref or commit>: its runtime/ directory, into $tmp/runtime.
fetch_runtime() {
  rm -rf "$tmp/runtime"
  if ! curl -fsSL "$REPO/archive/$1.tar.gz" -o "$tmp/runtime.tar.gz"; then
    echo "could not download Eggie runtime $1 from $REPO" >&2
    exit 1
  fi
  if ! tar -xzf "$tmp/runtime.tar.gz" -C "$tmp" --strip-components=1 --wildcards '*/runtime/' 2>/dev/null; then
    echo "$1 of $REPO is not a readable archive or has no runtime/ directory" >&2
    exit 1
  fi
  if [[ ! -f "$tmp/runtime/install/install.sh" ]]; then
    echo "$1 of $REPO has no runtime/install/install.sh" >&2
    exit 1
  fi
}

# record_source: where boot-update.sh fetches the next update from.
record_source() {
  printf 'EGGIE_RUNTIME_URL=%q\nEGGIE_RUNTIME_REPO=%q\n' \
    "${EGGIE_RUNTIME_URL:-$REPO/raw/main/runtime/install/get.sh}" "$REPO" > /opt/eggie/runtime.env
}

main() {
  trap on_exit EXIT
  export DEBIAN_FRONTEND=noninteractive
  local missing=() pkg
  for pkg in ca-certificates curl git; do
    dpkg -s "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
  done
  if (( ${#missing[@]} )); then
    if ! apt-get update || ! apt-get install -y "${missing[@]}"; then
      echo "could not install ${missing[@]}: the Ubuntu package mirrors may be unreachable" >&2
      exit 1
    fi
  fi

  mkdir -p /opt/eggie
  # The boot unit and a host-started update may run at the same moment.
  exec 9>/opt/eggie/update.lock
  flock 9
  # Site mode: a server with its own hostnames. Both names or neither; a run
  # with neither (a repair, the boot update) keeps the site.env an earlier run
  # wrote. Bare lowercase hostnames only -- these land in a Traefik Host rule.
  if [[ -n "${EGGIE_SITE_HOST:-}" || -n "${EGGIE_SITE_DOMAIN:-}" ]]; then
    local site_name
    for site_name in "${EGGIE_SITE_HOST:-}" "${EGGIE_SITE_DOMAIN:-}"; do
      if [[ ! "$site_name" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]]; then
        echo "EGGIE_SITE_HOST and EGGIE_SITE_DOMAIN must both be set, as bare hostnames" \
             "(got '${EGGIE_SITE_HOST:-}' and '${EGGIE_SITE_DOMAIN:-}')" >&2
        exit 1
      fi
    done
    # The service that created the server, when it is not production. They
    # carry its tokens and land in compose's .env: https, no quotes or spaces.
    local url_name
    for url_name in EGGIE_CLOUD_URL EGGIE_WEB_URL; do
      if [[ -n "${!url_name:-}" \
            && ! "${!url_name}" =~ ^https://[a-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/-]*)?$ ]]; then
        echo "$url_name must be an https URL (got '${!url_name}')" >&2
        exit 1
      fi
    done
    {
      printf 'EGGIE_SITE_HOST=%q\nEGGIE_SITE_DOMAIN=%q\n' "$EGGIE_SITE_HOST" "$EGGIE_SITE_DOMAIN"
      if [[ -n "${EGGIE_CLOUD_URL:-}" ]]; then printf 'EGGIE_CLOUD_URL=%q\n' "$EGGIE_CLOUD_URL"; fi
      if [[ -n "${EGGIE_WEB_URL:-}" ]]; then printf 'EGGIE_WEB_URL=%q\n' "$EGGIE_WEB_URL"; fi
    } > /opt/eggie/site.env
  fi
  # An update killed after the swap but before install.sh wrote its marker
  # leaves no marker; the working release is runtime.prev. Put it back first.
  if [[ -d "$RUNTIME_DIR.prev" && ! -s "$MARKER" && -s "$RUNTIME_DIR.prev.version" ]]; then
    local previous
    previous="$(cat "$RUNTIME_DIR.prev.version")"
    echo "an earlier update did not finish; going back to Eggie runtime $previous" >&2
    rm -rf "$RUNTIME_DIR"
    mv "$RUNTIME_DIR.prev" "$RUNTIME_DIR"
    if ! bash "$RUNTIME_DIR/install/install.sh" "$previous"; then
      echo "reinstalling Eggie runtime $previous failed" >&2
      exit 1
    fi
    rm -f "$RUNTIME_DIR.prev.version"
  fi
  # A crash between the two moves of an update leaves only runtime.prev.
  if [[ -d "$RUNTIME_DIR.prev" && ! -d "$RUNTIME_DIR" ]]; then
    mv "$RUNTIME_DIR.prev" "$RUNTIME_DIR"
  fi

  local ref installed="" update=0
  [[ "${EGGIE_RUNTIME_UPDATE:-}" == 1 ]] && update=1
  [[ -s "$MARKER" ]] && installed="$(cat "$MARKER")"
  # The VM's own updater decided before it got the lock. An app that moved the
  # VM in between has the last word.
  if (( update )) && [[ -n "${EGGIE_RUNTIME_FROM:-}" && -n "$installed" \
        && "$installed" != "$EGGIE_RUNTIME_FROM" ]]; then
    echo "Eggie runtime $installed replaced $EGGIE_RUNTIME_FROM meanwhile; keeping it"
    return 0
  fi
  ref="$(resolve_ref "$REPO" "$MARKER")"
  # A release never changes under its name. A branch does: an update that
  # names the installed branch (boot-update.sh, once its images moved) installs
  # it again.
  if (( update )) && [[ "$ref" == "$installed" ]] \
      && [[ -z "${EGGIE_RUNTIME_REF:-}" || "$ref" =~ ^runtime-v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "Eggie runtime $ref is already installed"
    return 0
  fi
  # A failed fetch of the newest release.json lands resolve_ref on an older tag.
  if (( update )) && [[ -z "${EGGIE_RUNTIME_REF:-}" \
        && "$installed" =~ ^runtime-v[0-9]+\.[0-9]+\.[0-9]+$ \
        && "$(printf '%s\n' "$installed" "$ref" | sort -V | head -n 1)" == "$ref" ]]; then
    echo "Eggie runtime $installed is newer than $ref, the newest release this machine accepts; keeping it" >&2
    return 0
  fi
  echo "installing Eggie runtime $ref"

  tmp="$(mktemp -d)"
  fetch_runtime "$ref"
  # A branch that has images of its own is installed at the commit they were
  # built from: its head may be ahead of them while CI is still building.
  local build="" commit
  if [[ ! "$ref" =~ ^runtime-v[0-9]+\.[0-9]+\.[0-9]+$ \
        && "${EGGIE_IMAGE_VERSION:-$ref}" == "$ref" \
        && -f "$tmp/runtime/install/lib/branch-images.sh" ]]; then
    build="$(bash "$tmp/runtime/install/lib/branch-images.sh" build "$ref")" || exit 1
    read -r _ commit _ <<<"$build" || true
    if [[ "${commit:-}" =~ ^[0-9a-f]{40}$ ]]; then
      echo "the images of $ref were built from $commit"
      fetch_runtime "$commit"
    fi
  fi
  # A named ref skips resolve_ref's API check. An update nobody watches must
  # not move a VM to an API its host cannot talk to.
  if (( update )) && [[ -n "${EGGIE_RUNTIME_REF:-}" && -n "${EGGIE_RUNTIME_API:-}" ]]; then
    local api
    api="$(cat "$tmp/runtime/release.json" 2>/dev/null | tr -d ' \n' \
           | sed -n 's/.*"api":\([0-9][0-9]*\).*/\1/p')" || true
    if [[ -z "$api" || ",$EGGIE_RUNTIME_API," != *",$api,"* ]]; then
      echo "the newest $ref speaks API ${api:-unknown}, but this machine accepts $EGGIE_RUNTIME_API;" \
           "staying on ${installed:-what is installed}. Update the Eggie app first, or on a server" \
           "run the install command again" >&2
      exit 1
    fi
  fi
  # A failed update leaves the old runtime, which must keep updating from where
  # it came: its source is replaced only once the new one is in.
  if (( ! update )) || [[ ! -s /opt/eggie/runtime.env ]]; then
    record_source
  fi

  # Next to /opt/eggie/.env so compose reads the docker GID the stack needs.
  # .env still names the installed release's images, so the new release's
  # version is passed explicitly; it takes precedence over .env.
  if (( update )) && [[ -n "$installed" ]]; then
    install -m 644 "$tmp/runtime/stack.yml" /opt/eggie/stack.next.yml
    local next_version=""
    if [[ -f "$tmp/runtime/install/lib/image-version.sh" ]] \
        && ! next_version="$(bash "$tmp/runtime/install/lib/image-version.sh" "$ref" "$REPO")"; then
      exit 1
    fi
    if ! EGGIE_VERSION="$next_version" /usr/bin/docker compose -f /opt/eggie/stack.next.yml --profile tunnel pull; then
      echo "could not download the images for Eggie runtime $ref; staying on $installed" >&2
      exit 1
    fi
  fi

  rm -rf "$RUNTIME_DIR.prev" "$RUNTIME_DIR.prev.version"
  if (( update )) && [[ -n "$installed" && -d "$RUNTIME_DIR" ]]; then
    printf '%s\n' "$installed" > "$RUNTIME_DIR.prev.version"
    mv "$RUNTIME_DIR" "$RUNTIME_DIR.prev"
  else
    # Replaced, not merged: a file dropped from the runtime must not linger.
    rm -rf "$RUNTIME_DIR"
  fi
  mv "$tmp/runtime" "$RUNTIME_DIR"
  chmod 755 "$RUNTIME_DIR"

  # Before install.sh: cut short after it, the VM would pass for one a person
  # put on the branch. On a VM still on its release the note means nothing.
  # A VM already on the branch keeps whoever put it there.
  local release=0
  [[ "$ref" =~ ^runtime-v[0-9]+\.[0-9]+\.[0-9]+$ ]] && release=1
  if [[ "${EGGIE_RUNTIME_BY_APP:-}" == 1 && "$installed" != "$ref" ]] && (( ! release )); then
    printf '%s\n' "$ref" > "$BY_APP"
    chmod 644 "$BY_APP"
  fi

  local args=("$ref")
  if [[ "${EGGIE_RUNTIME_REPAIR:-}" == 1 ]]; then
    args+=(--repair)
  fi
  local rc=0
  bash "$RUNTIME_DIR/install/install.sh" "${args[@]}" || rc=$?
  if (( rc )); then
    if [[ -d "$RUNTIME_DIR.prev" ]]; then
      echo "Eggie runtime $ref did not install; going back to $installed" >&2
      rm -rf "$RUNTIME_DIR"
      mv "$RUNTIME_DIR.prev" "$RUNTIME_DIR"
      if bash "$RUNTIME_DIR/install/install.sh" "$installed"; then
        rm -f "$RUNTIME_DIR.prev.version"
      else
        echo "reinstalling Eggie runtime $installed failed too" >&2
      fi
    fi
    exit "$rc"
  fi
  # After install.sh, never before: branch-images.sh takes this for the build
  # that is installed, so a failed or interrupted update is tried again.
  if [[ -n "$build" ]]; then
    printf '%s\n' "$build" > "$BUILD.next"
    chmod 644 "$BUILD.next"
    mv "$BUILD.next" "$BUILD"
  else
    rm -f "$BUILD"
  fi
  record_source
  # A ref named outside update mode is a person's choice, even of the branch an
  # app had already picked.
  if (( release )) \
      || [[ -n "${EGGIE_RUNTIME_REF:-}" && "${EGGIE_RUNTIME_BY_APP:-}" != 1 && "$update" == 0 ]]; then
    rm -f "$BY_APP"
  fi
  rm -rf "$RUNTIME_DIR.prev" "$RUNTIME_DIR.prev.version"
}

# `return` only succeeds when sourced (the tests); under `bash -c` or a pipe it
# fails and the install runs.
(return 0 2>/dev/null) || main "$@"
