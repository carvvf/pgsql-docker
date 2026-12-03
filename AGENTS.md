# AGENTS.md

## Purpose and scope

This repository builds and publishes custom, hardened PostgreSQL container
images from the upstream PostgreSQL source release corresponding to the official
`postgres` Docker Hub tag of each supported major, every major from
`POSTGRES_OLDEST_MAJOR` to `POSTGRES_NEWEST_MAJOR` in
`tools/lib/build_inputs.sh`. Its final runtime base is the Ubuntu LTS release
pinned as `UBUNTU_SERIES` in `tools/lib/build_inputs.sh`, and it is published
to GitHub Container Registry (GHCR) for `linux/amd64`.

The primary purpose is to reduce the exposure window when the official
`postgres` image (Debian- or Alpine-based, maintained by `docker-library`, not
by the PostgreSQL project) contains fixable operating-system vulnerabilities
that have not yet been addressed upstream. Daily GitHub Actions workflows
build a candidate with current operating-system packages, scan it, and
publish it only when it meets the configured security policy.

This is **not** a fork of the PostgreSQL source repository. Source is fetched
at the version and immutable revision resolved by CI; do not introduce a
tracked PostgreSQL source checkout, upstream-alignment branch, or
source-fork assumption.

## Language policy

- Chat and discussion with the user: Italian.
- Repository content: English only, including code, comments, documentation,
  configuration, workflow summaries, operator-facing errors, test names, and
  suggested commit messages.

Translate Italian requirements before writing repository content. Before
finalizing a change, check that no Italian text was introduced outside
fixtures or test data where it is the subject of the test.

## Image and downstream compatibility contract

The image replaces the `postgres` service used by
`../ragtime-rag-orch/docker/services/docker-compose.yml`. Compatibility with
that deployment, with its init bootstrap script
(`../ragtime-rag-orch/docker/services/postgres-init/10-ragtime-bootstrap.sh`),
and with its AppArmor profile
(`../ragtime-rag-orch/security/apparmor/docker-postgres`) is mandatory.

Unless a coordinated downstream change has been requested and validated, keep
the upstream `docker-library/postgres` runtime contract unchanged:

- Configuration through `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`,
  and `POSTGRES_INITDB_ARGS` environment variables, processed on first run
  exactly like the official image (first-run detection on an empty `PGDATA`,
  then never again).
- Automatic execution, on first initialization only, of every `*.sh`, `*.sql`,
  and `*.sql.gz` file mounted at `/docker-entrypoint-initdb.d`, in
  lexical order, aborting the container start on any script failure.
- `PGDATA`-resident configuration (`postgresql.conf`, `pg_hba.conf`,
  `pg_ident.conf` written inside the data directory by `initdb`). Do not adopt
  the Debian package layout (`/etc/postgresql/<version>/...`,
  `pg_ctlcluster`, multi-cluster tooling): the downstream AppArmor profile
  denies writes to `/etc/**`, so configuration cannot live there.
- The container starts as root, repairs ownership/permissions on a persisted
  data volume, then drops privileges to a dedicated, stable `postgres`
  uid/gid via `gosu` before executing the `postgres` server process. The
  image must ship a `gosu` binary on `PATH`: Ragtime's Compose healthcheck
  invokes `gosu postgres psql ...` directly, and its AppArmor profile grants
  exactly the capability set this sequence needs
  (`CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `SETGID`, `SETUID`) and nothing else.
  Do not switch to a non-root entry user, remove `gosu`, or change the
  bootstrap uid/gid without a coordinated change to that AppArmor profile and
  the Compose healthcheck.
- Writable runtime paths limited to `/var/lib/postgresql/**`,
  `/var/run/postgresql/**`, `/run/postgresql/**`, `/dev/shm/**`, and
  `/tmp/**`. Do not require write access anywhere else at runtime (no writes
  under `/usr`, `/etc`, `/bin`, `/lib`, `/opt`, `/root`, `/sbin`, `/srv`,
  `/var/cache`, `/var/log`, `/var/spool`): the downstream AppArmor profile
  denies it.
- SSL/TLS support compiled in (OpenSSL). The AppArmor profile grants read
  access to `/etc/ragtime/tls/**` for a TLS transport overlay; do not build
  PostgreSQL with `--without-openssl` or drop libssl from the runtime image.
- Support for `initdb --locale-provider=builtin --builtin-locale=C.UTF-8`
  (the builtin C.UTF-8 collation provider, PostgreSQL 17+). Ragtime pins
  collation this way specifically to avoid collation-version drift tied to
  the operating system's glibc or ICU packages. Preserve builtin-provider
  support; do not build in a way that silently falls back to a libc/ICU
  collation for this locale.
- `pg_stat_statements` available for `shared_preload_libraries`. This is a
  PostgreSQL contrib module built from the same source tree; no external
  extension dependency is required for the current contract.
- Port `5432`.

Ragtime runs PostgreSQL with `cap_drop: ALL` plus the narrow bootstrap
capability set above, an AppArmor profile, `no-new-privileges`, noexec tmpfs
mounts for `/tmp` and `/var/run/postgresql`, and named volumes for
`postgres_data`. Do not change the working directory, entry user/privilege-drop
sequence, capability requirements, writable paths, or extension surface
without changing and validating Ragtime's Compose file, bootstrap script, and
AppArmor profile in the same coordinated work.

Do not add runtime packages merely to implement a health check. Ragtime's
healthcheck already relies only on `gosu` and `psql`, both required by the
contract above for other reasons.

pgvector or other extensions are not currently part of the Ragtime contract
(the vector store is a separate Qdrant service). Do not add extensions
speculatively; if a future requirement needs one, treat it as a coordinated,
explicitly requested change, not a default.

## Version and upgrade policy

PostgreSQL's on-disk format is compatible within a major version but not
across major versions: unlike Qdrant, no mutable tag may ever cross a
major-version boundary, because doing so against an existing data volume
breaks the running database without an explicit `pg_upgrade` (or
dump/restore) step. With the image's `PGDATA` under
`/var/lib/postgresql/<major>/docker`, an image of another major even finds an
empty data directory and silently initializes a new, empty database.

- Build every supported major, from `POSTGRES_OLDEST_MAJOR` to
  `POSTGRES_NEWEST_MAJOR` in `tools/lib/build_inputs.sh`, side by side: a build
  selects one as `POSTGRES_MAJOR`, the source every reference, check, label and
  build argument of that build derives from. The daily scan, the publication
  and the pull-request build run once per major.
- Track the official `postgres` tag of each major as its version-parity
  signal, the same way `qdrant-docker` tracks `qdrant/qdrant:latest` — to
  resolve the current upstream minor version and its manifest digest, not to
  reuse its layers.
- Automatic daily rebuilds apply only within each major: a new minor release
  of that major, or a changed Ubuntu runtime-base digest, or HIGH/CRITICAL
  findings in that major's active image.
- Each major has its own tags: the immutable `<postgres-version>-custom.<N>`
  and the mutable `<major>`. `latest` is not published: with several majors,
  any automatic choice for it would cross a major.
- Adding a major is never automatic. It is an explicit, user-authorized raise
  of `POSTGRES_NEWEST_MAJOR`, which Renovate lists on the Dependency Dashboard
  and proposes as a pull request only once approved. It requires that
  `ragtime-rag-orch` accepts the new major first, and adds it to
  `QUALIFIED_MAJORS` in `tests/test-orchestrator-qualification.sh` in the same
  pull request. `ragtime-rag-orch` moves its installations to it through its own
  major upgrade.
- Dropping a major, at its end of life or once `ragtime-rag-orch` no longer
  accepts it, is an explicit raise of `POSTGRES_OLDEST_MAJOR` and its removal
  from `QUALIFIED_MAJORS`. Retention still keeps the newest rebuilds of every
  major present in the registry, which an installation still on it needs to
  upgrade from it.
- Build every major on the one Ubuntu release of `UBUNTU_SERIES`: a
  CloudNativePG major upgrade requires source and target images of the same
  distribution, so a new Ubuntu release moves every major together.

## Security and update policy

- Resolve the official PostgreSQL minor version and the official image's
  manifest digest during CI (from the official tag of the selected major), then
  resolve and verify the
  matching upstream PostgreSQL source tag and commit. Record all immutable
  identifiers in OCI labels and workflow output.
- Resolve and pin an immutable commit for `gosu` (tianon/gosu) source, built
  from source in the same image, verified the same way as the PostgreSQL
  source. Resolve and pin an immutable commit for the `docker-entrypoint.sh`
  and `docker-ensure-initdb.sh` scripts vendored from
  `docker-library/postgres` (which has no release tags; pin its resolved
  `master` commit directly). These are the second and third upstream sources
  the release process must track, distinct from the PostgreSQL release
  itself and from each other.
- Build `gosu` with the newest stable patch release of the pinned Go minor
  series (currently 1.27), resolved during CI from Go's release index together
  with its official linux/amd64 archive SHA-256, which the build verifies.
  Record the version in OCI labels and workflow output. Moving to another Go
  minor series is an explicit change.
- Use the Ubuntu LTS release pinned as `UBUNTU_SERIES` in
  `tools/lib/build_inputs.sh` as the final runtime base. Derive every
  reference, check and label from it, keep the Dockerfile default equal to it
  under test, and treat a move to a new LTS release as an explicit,
  reviewed change with its own tests. Resolve the runtime-base manifest digest
  during CI. Keep the Dockerfile small, avoid unnecessary runtime packages,
  clean package metadata, and do not embed credentials.
- Force the runtime `apt-get update/upgrade/install` layer to actually re-run
  on every CI build, even when the PostgreSQL source revision and the Ubuntu
  base digest are both unchanged from the previous build. Do this with a
  build arg tied to a per-run value (for example `CACHEBUST=<GitHub run ID>`)
  consumed just before that `RUN` instruction. Without this, Docker/GHA layer
  caching reuses the previous apt layer unchanged, and the rebuild silently
  stops picking up new OS security patches — defeating the daily-rebuild
  security model, since apt mirrors publish patches far more often than the
  Ubuntu tag digest changes. (`qdrant-docker` shipped without this at
  first and had to add it back; carry the fix forward from the start here.)
- A source rebuild can remediate fixable Ubuntu CVEs and upstream PostgreSQL
  dependencies only when their respective upstream releases contain a fix. It
  does not remediate findings without an available fix. Never conceal such
  findings or publish a candidate that violates the security policy.
- Scan image vulnerabilities with Trivy. Fixable HIGH and CRITICAL findings
  block publication. Findings without a listed fixed version are retained and
  produce explanatory GitHub warnings without blocking publication.
- Produce and retain JSON scan reports as GitHub Actions artifacts. A report
  is evidence, not a reason to weaken the gate.
- Use immutable release tags in the form
  `<postgres-version>-custom.<N>` and update the mutable `<major>` tag only
  after the candidate has passed build, scan, and runtime checks, and only
  within its own major version (see "Version and upgrade policy").
- The daily workflow succeeds after a successful rebuild and clean final scan.
  Operators remain responsible for pulling and redeploying the new image of
  their major; do not introduce intentional failures as update notifications.
- Serialize scan runs with a shared GitHub Actions concurrency group, and
  publish runs with one group per major. This prevents competing runs from
  racing on a major tag or a custom sequence number, while a publication of one
  major can never replace the pending publication of another.
- GHCR retention must keep every kept tag pullable: keep the platform and
  attestation manifests of every kept tag, which GHCR lists as untagged
  versions, read them from the registry and fail without deleting anything if
  it cannot be read, and read every page of the package and workflow-run
  listings, since the oldest entries are on the last pages.

## CI expectations

Use the workflow structure in `../qdrant-docker` and `../unoserver-docker` as
a reference, adapting resolution, build, and test steps to PostgreSQL rather
than copying Qdrant- or Unoserver-specific logic.

The expected checks are:

1. Resolve the official PostgreSQL minor version and source tag/commit, the
   official image digest of the selected major, the Ubuntu runtime-base digest,
   the pinned `gosu` source commit, and the Go toolchain used to build it.
2. Scan the active GHCR image of each major (its `<major>` tag) and retain the
   report, unless a build-input signal in item 3 (or a manual request) already
   requires a rebuild; the candidate and the republished major tag are scanned
   anyway. Only the registry's answer that the major tag does not exist is a
   bootstrap; an active image that cannot be read (GHCR unavailable) fails the
   run after retries instead of starting a rebuild.
3. Build a custom candidate when the PostgreSQL source revision, Ubuntu runtime
   digest, or gosu Go toolchain version has changed, the active image lacks an
   Ubuntu package upgrade the build would install (simulated with `apt-get -s
   upgrade` inside it), a file the build can read changed since the commit of
   this repository the active image was built from (anything but documentation,
   agent instructions, editor settings and the Renovate configuration; checked
   daily and after every push to `master`), the active image has findings, or a
   manual workflow explicitly requests a rebuild.
4. Build and scan the `linux/amd64` candidate with Trivy. Scope the scan with
   `scanners: vuln` and `severity: HIGH,CRITICAL`. If the image bakes in an
   SBOM or other dependency-manifest file (for example an SPDX/CycloneDX
   document listing build-time or upstream-project dependencies that are not
   themselves present or executed in the runtime image), exclude it with
   `skip-files`, or Trivy's language-package scanners can misread it as
   installed packages and produce findings that block publication for
   dependencies that were never actually shipped. `qdrant-docker` hit exactly
   this with its bundled `cargo-sbom` and web-UI build-manifest output; check
   for the same risk here before adding any SBOM file to the image.
5. Start the `linux/amd64` candidate using constraints equivalent to the
   Ragtime Compose service (capability set, AppArmor profile, tmpfs mounts,
   resource limits), run the Ragtime bootstrap init flow (or an equivalent
   owner/app-role smoke script) against `POSTGRES_INITDB_ARGS`, confirm
   `pg_stat_statements` loads, confirm the `gosu postgres psql ... select 1`
   healthcheck command succeeds, then verify persistence across a restart
   using the `postgres_data` volume.
6. Publish the versioned tag and the major tag only after every required check
   passes; inspect the published manifest to confirm `linux/amd64`. If the
   publish step sets `provenance: mode=max` and/or `sbom: true`, buildx
   attaches a non-platform attestation manifest to the same OCI index. Filter
   by platform before asserting a single match, for example
   `[.manifests[] | select(.platform.os == "linux" and .platform.architecture
   == "amd64")] | length == 1` — an unfiltered `.manifests | length == 1`
   check breaks the moment that attestation manifest is added.
   `qdrant-docker` shipped the unfiltered version first and had to fix it;
   start with the filtered form here.
7. Re-scan the published mutable major tag and fail if fixable HIGH or CRITICAL
   vulnerabilities remain. Findings without a listed fix produce warnings; a
   clean rebuild completes successfully without a vulnerability warning.

Local developer tooling may provide filesystem, Dockerfile configuration, and
image scans. Keep generated reports out of image build contexts and version
control unless the user explicitly requests otherwise.

Use `hadolint` for Dockerfiles and `shellcheck` for shell scripts when those
files are introduced or changed. Consider SBOM generation, provenance, and
keyless signing when their operational ownership is defined; do not add
signing requirements that would prevent emergency vulnerability remediation.

## Licensing and documentation

This repository's own original content (Dockerfile, CI workflows, scripts,
documentation) has its own license (`LICENSE`), scoped to that original
content only. It is separate from, and must not be conflated with, the
licenses of anything compiled or vendored into the image:

- PostgreSQL's own license (the PostgreSQL License, a permissive
  MIT-style license) covers PostgreSQL itself. If the image ships a copy of
  it, copy it from the resolved PostgreSQL source tree at build time (a
  `COPY --from=<build stage>` of the file the checked-out source actually
  contains), not a static copy committed to this repository — the text must
  track whatever revision CI actually resolved and built, not a snapshot
  taken once by hand.
- `gosu` has its own license (MIT, tianon/gosu) and needs the same treatment
  if its binary is vendored into the image: copy its license text from its
  own resolved source revision, do not hand-copy it once and let it drift.
- `qdrant-docker` originally shipped a single `LICENSE` file with the
  upstream project's copyright holder in it, conflating its own repository
  license with Qdrant's — this was wrong and had to be fixed (commit
  `26f1e26`). Do not reproduce that mistake here: check which license text is
  being attributed to whom before committing a `LICENSE` file or a `COPY`
  instruction that embeds one.

Document any AI assistance used to write repository documentation (a note at
the top of `README.md`, matching the convention `qdrant-docker` adopted),
since these documents may otherwise read as fully human-authored and
unverified claims in them should be checked against the actual source before
being trusted.

## Downstream delivery and operations

The GHCR package must either be public or the Ragtime hosts must receive and
manage pull credentials. Do not silently turn a public Docker Hub dependency
into an inaccessible private GHCR dependency.

The downstream update procedure, for a minor-version or OS-patch update
within the same PostgreSQL major version, is:

```bash
docker compose pull postgres
docker compose up -d postgres
```

The existing `postgres_data` named volume must be retained. Do not recommend
`docker compose down -v` for an image update because it deletes PostgreSQL
data.

A PostgreSQL major-version update is a separate, explicit operation and must
never be performed with a routine `pull`/`up -d`: it requires `pg_upgrade` (or
dump/restore) against `postgres_data` before the new image can start
correctly. State this distinction whenever recommending an update.

For development, the major tag (`19`) is acceptable: it never crosses a major.
For controlled production rollouts,
prefer an explicit immutable `-custom.N` tag so rollback and provenance are
unambiguous.

## Working principles

- Prefer small, additive, clearly documented changes.
- Explain security, runtime, and downstream operational impact whenever a
  change affects them.
- Do not disable, suppress, or downgrade security checks to make a workflow
  pass. State the root cause and whether a finding is fixable.
- Do not add extensions, change the PostgreSQL role/database bootstrap
  behavior, or alter the Ragtime deployment as a side effect of image
  hardening.
- Do not change the entry-user/privilege-drop sequence, the capability set,
  the writable-path surface, or the collation/locale provider without
  coordinating the matching change in Ragtime's Compose file, bootstrap
  script, and AppArmor profile in the same piece of work.
- Before commits or remote changes, inspect the working tree and current
  branch. Use a dedicated feature branch and obtain explicit user
  authorization before committing, pushing, merging, or changing remote
  state.

## Deliverables

For each meaningful change, report:

1. What changed.
2. Why it supports the image's security and update goal.
3. How to validate it locally or in GitHub Actions.
4. Downstream compatibility and rollout implications.
5. Any remaining vulnerabilities, limitations, or required operator action.

## CI Vulnerability Publication Policy

1. A clean security-triggered rebuild completes successfully without an intentional
   notification failure or a residual-vulnerability warning.
2. HIGH/CRITICAL OS and library findings with a fixed version listed by Trivy block
   publication and fail the workflow, including when pins or compatibility prevent
   adopting that fix automatically.
3. Findings without a listed fixed version do not block publication. Emit explicit
   GitHub warning annotations with CVE, package, installed version, and target;
   preserve the details in the job summary and retained scan evidence.
4. Apply the same decision to candidates, all published architectures, and final
   scans. Do not emit initial-scan warnings that can survive a successful remediation.
5. Scanner failures and missing, malformed, or incomplete reports remain errors.
   Never use ignored failures or discard unfixed findings to make the gate pass.
6. Keep build, runtime, unit-test, provenance, and publication checks active. Manual
   workflow entrypoints must use the same security gate.
