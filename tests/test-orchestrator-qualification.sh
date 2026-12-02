#!/usr/bin/env bash
set -euo pipefail

# Runs the native PostgreSQL qualification that ragtime-rag-orch performs before it deploys
# a store image (NativeImageQualification in
# ../ragtime-rag-orch/src/ragtime_rag_orch/native_image_qualification.py), with the same
# container restrictions, the same command and the same version rule: the accepted majors
# of ../ragtime-rag-orch/src/ragtime_rag_orch/postgresql_majors.py. An image the suite would
# refuse then fails this repository's CI instead of an operator's setup or update, after it
# had already been published. When either module changes, change this script with it.
#
# The suite selects an image by its version tag, reads the version from its
# org.opencontainers.image.version label (`18.7-custom.3`; `18.7-local` for a local or
# pull-request candidate) and qualifies the part before the first hyphen.

IMAGE_REF="${IMAGE_REF:-pgsql-custom:local}"
# The PostgreSQL majors the suite's CloudNativePG profile qualifies, separated by spaces.
# Adding one is a coordinated change with ragtime-rag-orch, which must accept it first;
# see AGENTS.md "Version and upgrade policy".
QUALIFIED_MAJORS="18 19"
# What the suite accepts as qualification output before it stops reading.
OUTPUT_LIMIT=65536

fail() {
  printf '%s\n' "[Orchestrator qualification] $1" >&2
  exit 1
}

if ! docker image inspect "${IMAGE_REF}" >/dev/null 2>&1; then
  fail "Image not found: ${IMAGE_REF}. Run the local build task first."
fi

label="$(docker image inspect "${IMAGE_REF}" --format '{{index .Config.Labels "org.opencontainers.image.version"}}')"
version="${label%%-*}"
if [[ ! "${version}" =~ ^([0-9]+)\.[0-9]+$ ]] || [[ " ${QUALIFIED_MAJORS} " != *" ${BASH_REMATCH[1]} "* ]]; then
  fail "org.opencontainers.image.version is '${label}'; the suite qualifies PostgreSQL majors ${QUALIFIED_MAJORS// /, } only."
fi

# The command is the suite's, verbatim; it expands inside the container, not here.
# shellcheck disable=SC2016
if ! output="$(timeout 300 docker run --rm \
  --network none \
  --read-only \
  --cap-drop=ALL \
  --security-opt=no-new-privileges \
  --pids-limit=128 \
  --memory=256m \
  --entrypoint=/bin/sh \
  "${IMAGE_REF}" \
  -ec 'test "$(id -u postgres):$(id -g postgres)" = 999:999; test -f "$(pg_config --sharedir)/extension/pg_stat_statements.control"; test -f "$(pg_config --pkglibdir)/pg_stat_statements.so"; postgres --version')"; then
  fail "The native checks failed: postgres must be uid/gid 999:999 and pg_stat_statements must be installed where pg_config reports."
fi
if [ "${#output}" -gt "${OUTPUT_LIMIT}" ]; then
  fail "The native checks printed more than ${OUTPUT_LIMIT} characters."
fi
if ! grep -Eq "PostgreSQL\) ${version//./\\.}([[:space:]]|$)" <<<"${output}"; then
  fail "postgres --version reports '${output}', not PostgreSQL ${version} from the image label."
fi

printf '%s\n' "[Orchestrator qualification] ${IMAGE_REF} qualifies as PostgreSQL ${version} for ragtime-rag-orch."
