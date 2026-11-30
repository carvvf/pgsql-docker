#!/usr/bin/env bash
set -euo pipefail

# Usage: image_inputs_changed.sh <commit>
#
# Exits 0 when a file the image build can read differs between <commit> -- the commit of
# this repository the active image was built from -- and HEAD, and 1 when the two commits
# differ only in files no image reads: documentation, agent instructions, editor settings
# and the Renovate configuration. An empty, malformed or unreachable commit counts as
# changed, so a doubt rebuilds. Everything not listed below is an input, tests and
# workflows included: they validate the image, and a push to the default branch runs them
# only through a rebuild.
#
# Keep NON_IMAGE_PATHS to files that no Dockerfile, build script, test or build workflow
# reads.
NON_IMAGE_PATHS=(
  README.md
  README.adoc
  AGENTS.md
  CLAUDE.md
  docs
  .vscode
  .claude
  renovate.json5
  .github/workflows/renovate.yml
)

commit="${1:-}"
if [[ ! "${commit}" =~ ^[0-9a-f]{40}$ ]]; then
  exit 0
fi
if [ "${commit}" = "$(git rev-parse HEAD)" ]; then
  exit 1
fi
# A shallow checkout lacks the active image's commit; one commit is enough to compare trees.
if ! git cat-file -e "${commit}^{commit}" 2>/dev/null \
  && ! git fetch --quiet --no-tags --depth=1 origin "${commit}" 2>/dev/null; then
  exit 0
fi

excludes=()
for path in "${NON_IMAGE_PATHS[@]}"; do
  excludes+=(":(exclude)${path}")
done
# 0: no difference outside NON_IMAGE_PATHS. 1 or an error: changed.
if git diff --quiet "${commit}" HEAD -- . "${excludes[@]}"; then
  exit 1
fi
exit 0
