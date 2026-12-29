#!/usr/bin/env bash
# skills-source.sh <repository> <api image>: what `skills add` installs from.
#
# A runtime release ships one known version of Eggie's skills: the release
# workflow freezes the eggie-skills commit of that moment into the api image
# as the label io.eggie.skills, and every install of that release, on every
# machine, installs that commit. A merge into eggie-skills reaches users with
# the next runtime release, not before.
#
# An image without the label installs the newest skills: a branch's images
# (the dev channel, where skills are tried before a release), a local build,
# and every release cut before the label existed.
set -euo pipefail

repository=${1:?usage: skills-source.sh <repository> <api image>}
image=${2:?usage: skills-source.sh <repository> <api image>}

pin="$(/usr/bin/docker image inspect --format '{{index .Config.Labels "io.eggie.skills"}}' "$image" 2>/dev/null)" || pin=""
# A full commit, the one form the skills CLI fetches exactly; anything else
# in the label is not a pin.
if [[ "$pin" =~ ^[0-9a-f]{40}$ ]]; then
  echo "$repository#$pin"
else
  echo "$repository"
fi
