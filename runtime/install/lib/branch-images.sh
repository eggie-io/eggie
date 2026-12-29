#!/usr/bin/env bash
# branch-images.sh <installed ref> [env file]: for a VM installed from a branch
# (the dev channel), has ghcr newer images under the branch's name than the
# ones this VM runs?
#
# Prints `changed` or `same`. Prints nothing, exit 0, when this VM does not
# run the branch's own images (image-version.sh fell back to a release's): it
# has nothing to follow then. Exits non-zero when ghcr could not say.
#
# The images are the channel, not the branch head: CI pushes them after every
# merge, each build with its own digest, so a VM never moves to a commit whose
# images are still being built.
set -euo pipefail

ref=${1:?usage: branch-images.sh <installed ref> [env file]}
env_file=${2:-/opt/eggie/.env}
registry=ghcr.io/eggie-io

running="$(sed -n 's/^EGGIE_VERSION=//p' "$env_file" 2>/dev/null | tail -n 1)" || true
[[ -n "$running" && "$running" == "$ref" ]] || exit 0

# remote_digest <image> <tag>: the digest ghcr serves the tag under.
remote_digest() {
  local image=$1 tag=$2 token headers digest
  token="$(curl -fsS "https://ghcr.io/token?service=ghcr.io&scope=repository:eggie-io/$image:pull" 2>/dev/null \
           | sed -n 's/.*"token" *: *"\([^"]*\)".*/\1/p')" || token=""
  [[ -n "$token" ]] || return 1
  headers="$(curl -fsSI \
    -H "Authorization: Bearer $token" \
    -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
    "https://ghcr.io/v2/eggie-io/$image/manifests/$tag" 2>/dev/null)" || return 1
  digest="$(tr -d '\r' <<<"$headers" | sed -n 's/^[Dd]ocker-[Cc]ontent-[Dd]igest: *//p' | tail -n 1)"
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || return 1
  echo "$digest"
}

answer=same
for image in eggie-api eggie-web; do
  if ! remote="$(remote_digest "$image" "$ref")"; then
    echo "could not ask ghcr.io for the newest $image:$ref" >&2
    exit 1
  fi
  # An image that is not here at all is as good as an old one: the update pulls it.
  have="$(/usr/bin/docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' \
          "$registry/$image:$ref" 2>/dev/null)" || have=""
  grep -qxF "$registry/$image@$remote" <<<"$have" || answer=changed
done
echo "$answer"
