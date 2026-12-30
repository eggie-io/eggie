#!/usr/bin/env bash
# Builds the two images a VM runs from runtime/stack.yml: eggie-api and
# eggie-web. They release as a pair under the runtime tag's number, which is
# the only place that number lives; .github/workflows/release-runtime.yml
# passes it here.
#
#   packaging/images/build.sh                              # native arch, loaded into local docker
#   packaging/images/build.sh --push --version 0.4.0       # amd64 + arm64, pushed to ghcr
#   packaging/images/build.sh --push --version 0.4.0 --skills <eggie-skills commit>
#                                                          # a release: its skills frozen
#   packaging/images/build.sh --push --tag try-x           # what EGGIE_RUNTIME_REF=try-x runs
#   packaging/images/build.sh --push --tag try-x --only web  # one of the pair; a VM only picks
#                                                          # the tag up once both carry it
#   packaging/images/build.sh --push --tag dev --revision <commit>
#                                                          # the dev channel's build. Only
#                                                          # .github/workflows/dev-runtime.yml
#                                                          # pushes `dev`: every VM on the
#                                                          # channel follows that tag.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
registry="ghcr.io/eggie-io"
platforms="linux/amd64,linux/arm64"

usage() {
  echo "usage: $0 [--push] [--version X.Y.Z] [--tag <tag>] [--revision <commit>] [--skills <commit>] [--only api|web]" >&2
  exit 2
}

push=0
version=""
tag=""
only=""
revision=""
skills=""
while (( $# )); do
  case "$1" in
    --push) push=1 ;;
    --version) version="${2:?--version needs a value}"; shift ;;
    --tag) tag="${2:?--tag needs a value}"; shift ;;
    --revision) revision="${2:?--revision needs a commit}"; shift ;;
    --skills) skills="${2:?--skills needs an eggie-skills commit}"; shift ;;
    --only)
      only="${2:?--only needs api or web}"; shift
      [[ "$only" == api || "$only" == web ]] || usage
      ;;
    -h|--help) usage ;;
    *) usage ;;
  esac
  shift
done

if [[ -n "$version" && ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "--version must be X.Y.Z, not '$version'" >&2
  exit 2
fi
if [[ -n "$revision" && ! "$revision" =~ ^[0-9a-f]{40}$ ]]; then
  echo "--revision must be a full commit, not '$revision'" >&2
  exit 2
fi
# install.sh takes nothing but a full commit as a pin (lib/skills-source.sh).
if [[ -n "$skills" && ! "$skills" =~ ^[0-9a-f]{40}$ ]]; then
  echo "--skills must be a full eggie-skills commit, not '$skills'" >&2
  exit 2
fi
# A pushed image needs a name a runtime ref or a VM override will ask for.
if (( push )) && [[ -z "$version" && -z "$tag" ]]; then
  echo "--push needs --version (a release) or --tag (a throwaway image)" >&2
  exit 2
fi
# A dev tag still bakes a release number into the api service's /version.
version="${version:-0.0.0}"
tag="${tag:-$version}"

build() {
  local name=$1 context=$2
  shift 2
  local image="$registry/$name:$tag"
  local args=("$@" -t "$image")
  # A VM on a branch reads the commit from the index and installs that
  # commit's scripts with these images (runtime/install/lib/branch-images.sh).
  # It also gives every build its own digest, even one whose layers did not
  # change. Only a multi-arch push has an index to annotate.
  if [[ -n "$revision" ]] && (( push )); then
    args+=(--annotation "index:org.opencontainers.image.revision=$revision")
  fi
  args+=("$context")
  echo "==> $image"
  if (( push )); then
    # --push, not --load: the local image store cannot hold a multi-arch image.
    docker buildx build --platform "$platforms" --push "${args[@]}"
  else
    docker buildx build --load "${args[@]}"
  fi
}

api_args=(--build-arg "SERVICE_VERSION=$version")
# The eggie-skills commit this release installs, on every machine.
if [[ -n "$skills" ]]; then
  api_args+=(--label "io.eggie.skills=$skills")
fi
[[ "$only" == web ]] || build eggie-api "$repo/runtime/eggie_api" "${api_args[@]}"
[[ "$only" == api ]] || build eggie-web "$repo/runtime/web" --build-context "fixtures=$repo/tests/fixtures" --build-context "agents=$repo/runtime/agents"

if (( push )); then
  echo
  echo "Pushed $tag. A package pushed for the first time is private on ghcr:"
  echo "make it public, or every VM install fails pulling it."
fi
