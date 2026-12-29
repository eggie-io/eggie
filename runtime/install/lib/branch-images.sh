#!/usr/bin/env bash
# For a VM installed from a branch (the dev channel): the build ghcr holds
# under the branch's name, and whether it is newer than the installed one.
#
#   branch-images.sh build <ref>
#     Prints `<ref> <commit> <eggie-api digest> <eggie-web digest>`. The commit
#     is the one the images were built from, `-` when they do not say (pushed by hand).
#     Prints nothing when ghcr has no pair of images under that name.
#   branch-images.sh check <ref> [eggie dir]
#     Prints `changed`, `same`, or `pushing` while CI has pushed only one of the
#     pair and the other is still building. Compares with runtime.build, which get.sh
#     writes once an install finished. Prints nothing when this VM does not run
#     images ghcr holds under the branch's name (a release's, or its own local
#     build): it has nothing to follow then.
#
# Both exit non-zero when ghcr could not say.
#
# Docker's own copy of the images is not asked: an update pulls them before it
# installs, so after a failed one they are new while the runtime is not.
set -euo pipefail

usage="usage: branch-images.sh build|check <ref> [eggie dir]"
mode=${1:?$usage}
ref=${2:?$usage}
dir=${3:-/opt/eggie}

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# image_build <image>: `<commit or -> <digest>`; nothing when the tag is not there.
image_build() {
  local image=$1 token status commit
  token="$(curl -fsS "https://ghcr.io/token?service=ghcr.io&scope=repository:eggie-io/$image:pull" 2>/dev/null \
           | sed -n 's/.*"token" *: *"\([^"]*\)".*/\1/p')" || token=""
  [[ -n "$token" ]] || return 1
  status="$(curl -sS -o "$tmp/manifest" -w '%{http_code}' \
    -H "Authorization: Bearer $token" \
    -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
    "https://ghcr.io/v2/eggie-io/$image/manifests/$ref" 2>/dev/null)" || return 1
  # A private package answers like a missing one.
  case "$status" in
    200) ;;
    401|403|404) return 0 ;;
    *) return 1 ;;
  esac
  commit="$(tr -d ' \n' < "$tmp/manifest" \
            | sed -n 's/.*"org\.opencontainers\.image\.revision":"\([0-9a-f]\{40\}\)".*/\1/p')"
  # A manifest's digest is the hash of its bytes.
  echo "${commit:--} sha256:$(sha256sum < "$tmp/manifest" | cut -d' ' -f1)"
}

# Only a ref that is a valid image tag (dev, not feature/x) can have its own.
[[ "$ref" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$ ]] || exit 0

if [[ "$mode" == check ]]; then
  running="$(sed -n 's/^EGGIE_VERSION=//p' "$dir/.env" 2>/dev/null | tail -n 1)" || true
  [[ "$running" == "$ref" ]] || exit 0
fi

if ! api="$(image_build eggie-api)" || ! web="$(image_build eggie-web)"; then
  echo "could not ask ghcr.io for the newest images of $ref" >&2
  exit 1
fi

case "$mode" in
  build)
    [[ -z "$api" || -z "$web" ]] || echo "$ref $api ${web#* }"
    ;;
  check)
    [[ -n "$api" || -n "$web" ]] || exit 0
    if [[ -z "$api" || -z "$web" ]]; then
      echo "ghcr.io has only one of the two images of $ref" >&2
      exit 1
    fi
    if [[ "${api%% *}" != "${web%% *}" && "${api%% *}" != - && "${web%% *}" != - ]]; then
      echo pushing
    elif [[ "$(cat "$dir/runtime.build" 2>/dev/null)" == "$ref $api ${web#* }" ]]; then
      echo same
    else
      echo changed
    fi
    ;;
  *) echo "$usage" >&2; exit 2 ;;
esac
