#!/usr/bin/env bash
# Pulls the active image of the daily scan and tells a missing image apart from a
# registry that cannot be read.
#
# A missing active image starts a bootstrap publication. A pull also fails while GHCR is
# briefly unavailable (EOF, 5xx answers, closed connections): on 2026-12-02 such a failure
# was taken for a missing image and started the rebuild of an image that existed, which
# then failed to publish for the same reason. Only the registry's answer that the
# reference does not exist counts as missing; Docker reports it as
#   failed to resolve reference "<ref>": <ref>: not found   (containerd image store)
#   manifest for <ref> not found: manifest unknown           (classic image store)
# and gives the first for a missing tag and for a package that does not exist yet alike.
# Any other failure is retried with growing pauses, as build/retry.sh does, and fails
# once it outlasts every attempt: an unreadable image never passes as a missing one.
#
# usage: pull_active_image.sh IMAGE_REF
# Exits 0 once the image is pulled, 2 when the registry reports that it does not exist,
# 1 when it still cannot be read after every attempt, and 64 on a usage error.
# RETRY_ATTEMPTS (default 5) sets the number of attempts and RETRY_DELAY (default 30) the
# pause in seconds after the first failure; the pause after failure N is N times it.
set -u

if [ "$#" -ne 1 ] || [ -z "$1" ]; then
  echo "usage: pull_active_image.sh IMAGE_REF" >&2
  exit 64
fi
image_ref="$1"
attempts="${RETRY_ATTEMPTS:-5}"
delay="${RETRY_DELAY:-30}"
case "${attempts}:${delay}" in
  *[!0-9:]* | :* | *:) echo "pull_active_image.sh: RETRY_ATTEMPTS and RETRY_DELAY must be whole numbers." >&2; exit 64 ;;
esac

attempt=1
while :; do
  output="$(docker pull "${image_ref}" 2>&1)"
  status=$?
  if [ "${status}" -eq 0 ]; then
    printf '%s\n' "${output}"
    exit 0
  fi
  printf '%s\n' "${output}" >&2
  case "${output}" in
    *"failed to resolve reference \"${image_ref}\": ${image_ref}: not found"* | \
      *"manifest for ${image_ref} not found: manifest unknown"*)
      echo "pull_active_image.sh: the registry reports that ${image_ref} does not exist." >&2
      exit 2
      ;;
  esac
  if [ "${attempt}" -ge "${attempts}" ]; then
    echo "pull_active_image.sh: cannot read ${image_ref}: docker pull failed ${attempt} times (exit ${status}); giving up." >&2
    exit 1
  fi
  pause=$((delay * attempt))
  echo "pull_active_image.sh: docker pull ${image_ref} failed (exit ${status}, attempt ${attempt} of ${attempts}); retrying in ${pause} seconds." >&2
  sleep "${pause}"
  attempt=$((attempt + 1))
done
