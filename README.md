# PostgreSQL custom image

CI publication blocks fixable HIGH/CRITICAL findings and reports findings without a listed fix as warnings. See the [CI security policy](docs/ci-security-policy.md).

> [!NOTE]
> **Written with AI assistance.** This document was generated with the help of an AI
> assistant and may contain inaccuracies. Verify anything critical against the source code.

This repository publishes hardened `linux/amd64` PostgreSQL images compiled
from the verified upstream source release corresponding to the official
`postgres` image of each supported major: every major from
`POSTGRES_OLDEST_MAJOR` to `POSTGRES_NEWEST_MAJOR` in
`tools/lib/build_inputs.sh`, each built and tagged on its own. Their final runtime base is the Ubuntu LTS release
pinned as `UBUNTU_SERIES` in `tools/lib/build_inputs.sh`. Every resolved
reference, check and label derives from that constant, and the tests keep the
Dockerfile default for direct builds equal to it. A new LTS release is a
reviewed change, listed on the Dependency Dashboard and proposed as a pull
request only once approved.

Its daily GitHub Actions workflow resolves, for each supported major, the official-image manifest digest,
the matching PostgreSQL source tag and commit, the pinned `gosu` and
`docker-library/postgres` entrypoint-script sources, and the Ubuntu runtime
manifest digest. It rebuilds when any of these change, when the active image
lacks an Ubuntu package upgrade that the build would install (`apt-get -s
upgrade` inside it, see `tools/lib/package_upgrades.sh`), or when a file the
build can read changed since the commit of this repository the active image
was built from (anything but documentation, agent instructions, editor
settings and the Renovate configuration), scans the candidate with Trivy, and
publishes it to GHCR only if fixable HIGH and CRITICAL OS or library findings
are absent. Findings without a listed fixed version produce explicit warning
annotations and remain in the retained evidence.

The runtime interface intentionally remains compatible with the official
image and with Ragtime's PostgreSQL deployment:

- PostgreSQL on port `5432`
- `docker-entrypoint.sh` as the image entrypoint, vendored from
  `docker-library/postgres` rather than reimplemented
- starts as root, repairs data-volume ownership, then drops privileges to a
  fixed `postgres` uid/gid (999) via `gosu` — required verbatim because
  Ragtime's healthcheck and AppArmor profile assume this exact sequence
- persistent data at `/var/lib/postgresql` (PostgreSQL 18+ places the actual
  data directory at the major-version-specific `/var/lib/postgresql/<major>/docker`
  subpath within that mount, so an image of another major finds an empty data
  directory there and initializes a new, empty database)
- `initdb --locale-provider=builtin --builtin-locale=C.UTF-8`, decoupling
  collation from OS glibc/ICU packages so that OS patch rebuilds cannot
  silently change collation behavior against existing data
- `pg_stat_statements` available for `shared_preload_libraries`

See `AGENTS.md` for the full compatibility contract and the reasoning behind
each of these constraints.

The image is intentionally amd64-only. It does not publish an arm64 manifest.

## Image tags

Published images use two tags:

- `<postgres-version>-custom.<N>` is immutable and records the custom
  rebuild (for example `18.6-custom.3`). The sequence counts the rebuilds of one
  PostgreSQL version.
- `<major>` (for example `18`) moves to each new rebuild of that major, only
  after the candidate has passed the build, Trivy, and runtime test gates.

A major tag only ever tracks minor releases and OS-patch rebuilds of its own
major. No tag moves from one major to another: PostgreSQL's on-disk format is
not compatible across major versions, so a new major is published under its own
tags beside the previous ones, which keep receiving their rebuilds, and moving
a deployment to it requires `pg_upgrade` (or dump/restore) against its data.
See AGENTS.md "Version and upgrade policy".

`latest` is no longer published: with several majors built side by side, any
automatic choice for it would cross a major. It stays on the last PostgreSQL 18
rebuild it named until retention removes that version.

The daily workflow completes successfully after a clean rebuild. Operators
should review workflow summaries and published tags, then pull and redeploy
the new image. Real build, scan, or runtime-check failures still fail the workflow.

For a controlled rollout, use an immutable tag. For example:

```yaml
image: ghcr.io/carvvf/pgsql-docker:18.6-custom.3
```

For a development deployment that tracks verified daily updates of one major:

```yaml
image: ghcr.io/carvvf/pgsql-docker:18
```

The GHCR package must be public or the deployment host must authenticate before
pulling it.

### Tag retention

`retention-cleanup.yml` runs weekly and deletes old GHCR versions. It keeps:

- the version each major tag names;
- the ten newest custom rebuilds of every PostgreSQL major present in the
  registry, supported or not: an installation still on a major needs its
  newest rebuild to upgrade from it, and to roll a failed upgrade back;
- every version updated in the last 60 days;
- the platform and attestation manifests of every kept tag. Each tag names an
  OCI index, and GHCR lists its manifests as separate untagged versions;
  deleting them would make the kept tag unpullable.

The workflow reads every page of the listings and fails without deleting
anything if it cannot read a kept tag's index. Run it with `dry_run: true` to
review its decisions:

```bash
gh workflow run retention-cleanup.yml --repo carvvf/pgsql-docker -f dry_run=true
```

Completed workflow runs older than 60 days are deleted by the same workflow.

## Downstream update

The image is intended to replace the `postgres` service in Ragtime. Retain
the existing `postgres_data` volume while updating:

```bash
docker compose pull postgres
docker compose up -d postgres
```

Do not use `docker compose down -v` for an image update because it removes
the PostgreSQL data volume.

A routine pull/up never changes the major as long as the service names a major
tag. A PostgreSQL major-version update is a separate, explicit operation: it
requires `pg_upgrade` (or dump/restore) against `postgres_data` before the image
of the new major can start on it.

## Local build and validation

Build the release of a supported PostgreSQL major currently identified by its
official image from source on the pinned Ubuntu release, using the same input
resolver as GitHub Actions. `POSTGRES_MAJOR` selects the major and defaults to the
newest:

```bash
POSTGRES_MAJOR=19 bash tools/build_local_image.sh
```

The VS Code `Docker: build local image` task invokes this entrypoint. It pulls
the official `linux/amd64` image as a release signal, reads `PG_VERSION`,
`PG_MAJOR`, and `GOSU_VERSION`, resolves the matching PostgreSQL and gosu source
tags and commits, pins the `docker-library/postgres` master commit for the
entrypoint scripts, resolves the pinned Ubuntu runtime manifest digest, and
selects the Go toolchain used to compile gosu (see below).
The official PostgreSQL image is not used as the runtime base. All resolved
values are passed explicitly to the Dockerfile; every source checkout must
match its expected commit. The entrypoint requires Bash, Docker, Git, curl, jq,
and network access to Docker Hub, GitHub, and go.dev; no Python environment is
needed.

To select a specific release within the supported major version:

```bash
POSTGRES_SOURCE_REF=REL_<major>_<minor> bash tools/build_local_image.sh
```

`tools/lib/build_inputs.sh` owns the shared resolver used by the local build,
the standalone build workflow, daily scan, and publication preflight.
`bash tools/resolve_build_inputs.sh` prints resolved `key=value` outputs without
compiling or publishing an image. Optional environment inputs are
`POSTGRES_MAJOR`, `POSTGRES_UPSTREAM_REF`, `POSTGRES_UPSTREAM_VERSION`, `POSTGRES_UPSTREAM_DIGEST`,
`POSTGRES_SOURCE_REF`, `POSTGRES_SOURCE_REVISION`, `GOSU_SOURCE_REF`,
`GOSU_SOURCE_REVISION`, `GO_TOOLCHAIN_VERSION`, `GO_TOOLCHAIN_SHA256`,
`ENTRYPOINT_SOURCE_COMMIT`, `UBUNTU_BASE_IMAGE`, and `UBUNTU_BASE_DIGEST`.
Version, tag, commit, checksum, or digest mismatches abort resolution.
Gosu defaults to the version recorded in the official PostgreSQL image; an
explicit release override must resolve to its verified upstream commit.
Explicit digest references retain their release signal, and an explicit
entrypoint commit is retained and verified during the Dockerfile checkout.

The resolver rejects an unsupported major, `postgres:latest`, references to
other majors, and even an explicitly pinned digest whose image reports a major
other than the selected one. Every build passes `PG_MAJOR` from the selected
major explicitly, and the Dockerfile has no default for it. This preserves the existing data format
contract; a major upgrade remains a separate coordinated operation. Ubuntu
inputs must identify the official image of the pinned release.

Local OCI versions use `<postgres-version>-local`; published images retain
`<postgres-version>-custom.<N>`. Both paths record all three source revisions,
the official-image digest, and the runtime-base digest. The image version label
is set explicitly instead of inheriting Ubuntu's release label. Direct
Dockerfile builds require verified source arguments; there are no static
source-version or entrypoint-commit fallbacks. Input parity and provenance do
not guarantee binary reproducibility across different build times. Publication
still requires the existing vulnerability and runtime gates.

The `gosu` build uses the newest stable patch release of Go 1.27. The resolver
reads Go's release index (`https://go.dev/dl/?mode=json&include=all`), ignores
betas, release candidates, and other minor series, and passes the selected
version with its official Linux amd64 archive SHA-256 to the Dockerfile, which
verifies the archive before extraction. A new Go patch release, which usually
carries standard-library security fixes compiled into `gosu`, therefore reaches
the next build without a repository change; the daily scan also rebuilds when
the active image's `io.github.carvvf.pgsql-docker.gosu.go.version` label differs
from the resolved version. An explicit `GO_TOOLCHAIN_VERSION` must belong to the
1.27 series, and an explicit `GO_TOOLCHAIN_SHA256` must match go.dev's checksum
for it. Moving to another Go minor series is a deliberate edit to
`GO_TOOLCHAIN_SERIES` in `tools/lib/build_inputs.sh`.

After verifying the upstream `gosu` source, the build upgrades the modules
required by `build/gosu-modules/go.mod` (today `github.com/moby/sys/user` and
`golang.org/x/sys`), whose versions in upstream `gosu` carry reported
vulnerabilities. These are explicit dependency updates to the upstream release,
not an unmodified upstream build, and they do not select PostgreSQL's source
version. Renovate proposes newer versions of these modules in its cumulative
pull request, with the checksums regenerated by Go.

`build/gosu-modules/go.sum` records the module archive and `go.mod` checksums
obtained from Go's public checksum database, and `tests/test_gosu_modules.py`
fails when a required version lacks them. They are merged into the upstream
`go.sum` before updating dependencies. `build/gosu-modules/modules.go` only
imports the modules so that `go mod tidy` keeps them; it is never built. Go
checksum authentication remains enabled, `go mod verify` checks the module
cache, and `go build -mod=readonly` prevents the compilation step from
modifying dependency requirements. `GOTOOLCHAIN=local` keeps compilation on the
checksum-verified toolchain. Local and GitHub Actions builds use this same
Dockerfile and dependency policy. Rebuild the image before scanning it;
refreshing Ubuntu packages or rebuilding unchanged module pins cannot update
the module code embedded in `gosu`.

Run resolver regression tests with Python 3's standard library and jq. Docker,
Git, and curl are simulated; these tests require no daemon or network:

```bash
python3 -m unittest discover -s tests -p test_build_inputs.py
```

The three build/scan/publish workflows run this check before resolving inputs.

Run the compatibility smoke test. It applies the relevant Ragtime container
restrictions, runs the real Ragtime bootstrap init flow (vendored as an
unmodified copy with recorded hashes; see `tests/fixtures/README.md`), checks the server version against
its upstream image label, confirms `pg_stat_statements` and the builtin locale
provider, restarts the container, verifies
persistence, and removes the test resources:

```bash
IMAGE_REF=pgsql-custom:local bash tests/test-postgres-image.sh
```

To instead validate against the live Ragtime contract (catches drift between
the vendored fixture and the real bootstrap script), point `RAGTIME_REPO` at
a checked-out `ragtime-rag-orch`:

```bash
IMAGE_REF=pgsql-custom:local RAGTIME_REPO=../ragtime-rag-orch bash tests/test-postgres-image.sh
```

Without a local checkout, `RAGTIME_REPO=gh:<owner>/<repo>` downloads the
top-level `docker/services/postgres-init` files from the repository's `master`
branch with an authenticated GitHub CLI (`gh auth login`). The test prints the
resolved commit, and each file keeps its executable bit, because the entrypoint
executes executable `*.sh` scripts and sources the others. If the download
fails in an interactive terminal, the test asks for a local checkout path, or
an empty answer to use the vendored fixture; without a terminal it fails:

```bash
IMAGE_REF=pgsql-custom:local RAGTIME_REPO=gh:carvvf/ragtime-rag-orch bash tests/test-postgres-image.sh
```

Run the native qualification `ragtime-rag-orch` performs before it deploys a
store image. It repeats the suite's checks with the suite's container
restrictions: a major of `QUALIFIED_MAJORS` in the
`org.opencontainers.image.version` label, the `postgres` user and group as `999:999`, the `pg_stat_statements`
files where `pg_config` reports, and `postgres --version` matching the label.
The pull-request and publication workflows run it after the smoke test, so an
image the suite would refuse is never published:

```bash
IMAGE_REF=pgsql-custom:local bash tests/test-orchestrator-qualification.sh
```

Local and CI scans use the newest patch release of Trivy 0.76, at or above
0.76.1, published as an `aquasec/trivy` image. `scripts/trivy/resolve-version.sh`
resolves it from the image's Docker Hub tags, ignoring release candidates and
other minor series, so scanner fixes arrive without a repository change and the
resolved version always has a pullable scanner image. Moving to another minor
series or raising the minimum patch release is a deliberate edit to
`TRIVY_SERIES` or `TRIVY_FLOOR` in that script. Each workflow scan records the
resolved version in its job summary. `TRIVY_VERSION` selects an explicit 0.76
release at or above the floor. The resolver requires curl and jq.

Workflows run the scanner from that image rather than through `trivy-action`,
whose installer downloads the binary through `get.trivy.dev`; scans therefore
do not depend on that host.

For a local Trivy filesystem, Dockerfile, and image scan, use the same
Trivy container as CI; no host Trivy installation is required:

```bash
IMAGE_REF=pgsql-custom:local bash tools/dev_trivy_scan.sh
```

Alternatively, install Trivy 0.76.1 or later 0.76.x on the host and run
`IMAGE_REF=pgsql-custom:local scripts/trivy/scan-image.sh`.
This entrypoint rejects other minor series to keep scans aligned with CI.

## Telemetry policy

The `gosu` builder runs `go telemetry off` before compilation, disabling
both local toolchain counters and uploads through Go's documented control.
The same Dockerfile is used locally and in GitHub Actions. The Go toolchain
is confined to the builder stage. No vendor reporting mechanism was identified
in the PostgreSQL runtime assembled here; `pg_stat_statements` remains enabled
and records local database statistics.

All repository Trivy entrypoints disable anonymous usage reporting with
`TRIVY_DISABLE_TELEMETRY=true` and announcement/version requests with
`TRIVY_SKIP_VERSION_CHECK=true`. Workflow and local Docker scans run the
`aquasec/trivy` image and pass both settings explicitly into the scanner
container. The native local script exports both settings before invoking
Trivy. Scans use the newest Trivy 0.76.x by default.
Vulnerability database downloads, security checks, JSON reports, and the
HIGH/CRITICAL publication gate remain active. These opt-outs do not make
builds or scans network-free.

The Go opt-out applies to subsequent builds; existing runtime containers do not
contain the Go toolchain.

Every push to `master` starts `rebuild-on-push.yml`, which runs the daily
workflow with the same gates. The image records the commit of this repository it
was built from (`io.github.carvvf.pgsql-docker.repository.revision`), and both
workflows rebuild when a file the build can read differs between that commit and
the current one (`tools/image_inputs_changed.sh`), also when the upstream version
and runtime base are unchanged. A commit that changes only documentation, agent
instructions, editor settings and the Renovate configuration leaves the active
image current; tests and workflows count as inputs, because a push to `master`
runs them only through a rebuild. Daily, manual and push-triggered runs of
`scan-active-image.yml` are serialized, so two of them never both rebuild the
same commit: a run started while another is in progress waits, and GitHub keeps
only the most recent waiting run. A waiting manual `force_rebuild` replaced this
way must be requested again. A `publish-custom.yml` run started directly is
serialized only with other publications. To rebuild without a new commit, request
one manually:

```bash
gh workflow run scan-active-image.yml --repo carvvf/pgsql-docker -f force_rebuild=true
```

The workflow runs the existing build, scan, runtime-test, and publication gates.
After publication, follow the downstream update procedure above, retaining the
data volumes. A clean rebuild completes successfully; operators remain
responsible for deploying the published image.

Every pull request to `master` starts `pull-request.yml`, which runs
`build-custom.yml` with the current verified build inputs: build, Trivy scan under the
publication vulnerability policy, and the runtime test of the `linux/amd64` candidate.
It also validates `renovate.json5` with the Renovate release `renovate.yml` runs. It
publishes nothing; review its result before merging.

Package download retries: every `apt-get update`, `apt-get upgrade` and `apt-get
install` of the Dockerfile, and the `apt-get update` of the daily package-upgrade check,
runs through `build/retry.sh`, which retries a failed command up to five times with
pauses of 30, 60, 90 and 120 seconds. Index updates use `--error-on=any`, so that an
unreachable source fails them as well: apt only warns about one and exits 0. A mirror
that is mid-sync (`Hash Sum mismatch`, `File has unexpected size`) or an archive that is
unreachable for a few minutes (`Connection timed out`) therefore no longer fails the
build or the check at once; a failure that outlasts every attempt still fails it. apt
downloads every package before it unpacks any, so a repeated upgrade or install starts
from a clean state and fetches only what is still missing. The Dockerfile mounts the script for the command only, so it is not
part of the image.

Registry retries: the daily scan pulls each major's active image through
`tools/pull_active_image.sh`. Only the registry's answer that the major tag does not
exist starts a bootstrap publication; any other pull failure (GHCR unavailable: EOF, 5xx
answers) is retried up to five times with pauses of 30, 60, 90 and 120 seconds and then
fails the run, rather than rebuilding an image that exists. The promotion runs `skopeo
login` and both `skopeo copy` commands through `build/retry.sh` with pauses of 60, 120,
180 and 240 seconds, on top of skopeo's own `--retry-times`, whose pauses last only
seconds. A repeated copy pushes the same manifest again and skips the blobs already
uploaded.
The manifest check after the promotion and the final Trivy scan of the published
image read GHCR through `build/retry.sh` as well, with pauses of 30, 60, 90 and 120
seconds, so a GHCR failure right after publication no longer fails a run whose image
is already published. Trivy writes its report only once a scan completes, and the
policy check rejects a report that is not one valid document.

Dependency updates: `renovate.yml` runs Renovate weekly (Monday night, Europe/Rome)
and on demand as the `ragtime-renovate` GitHub App, whose client ID is the repository
variable `RENOVATE_APP_CLIENT_ID` and private key the secret
`RENOVATE_APP_PRIVATE_KEY`. It proposes only what the daily workflow does not take on
its own:

- in one cumulative pull request: a new Go minor series
  (`GO_TOOLCHAIN_SERIES`), a new Trivy line (`TRIVY_SERIES`), new versions of
  the modules the gosu build upgrades to (`build/gosu-modules`), and new
  versions of the GitHub Actions and of the Renovate release the workflow runs;
- on the Dependency Dashboard issue, awaiting approval, as separate items: a
  new Ubuntu LTS release (`UBUNTU_SERIES` and the Dockerfile default that
  mirrors it) and a new PostgreSQL major (`POSTGRES_NEWEST_MAJOR`), which adds
  that major beside the previous ones. Approving an item opens its own pull
  request, where the change is built and tested. A new PostgreSQL major also
  needs `ragtime-rag-orch` to accept it, and `QUALIFIED_MAJORS` to gain it in the
  same pull request, before it is merged. Dropping a major at its end of life is
  a deliberate raise of `POSTGRES_OLDEST_MAJOR`.

Ticking a box on the Dependency Dashboard issue (an approval, a retry) starts a
run at once instead of at the weekly one; Renovate's own edits of the issue
start none. Merging one of Renovate's pull requests also starts a run, so the
dashboard and the next cumulative pull request follow the merge instead of the
weekly run.

Nothing is merged automatically. Run it on demand with
`gh workflow run renovate.yml --repo carvvf/pgsql-docker`.

## VS Code tasks

The workspace provides these tasks without requiring locally installed lint or
scanner binaries:

- `Docker: build local image` compiles `pgsql-custom:local` from the
  verified official release signal of the newest supported PostgreSQL major on
  the pinned Ubuntu release.
- `Test: PostgreSQL runtime` builds the image and runs the Ragtime-compatible
  smoke test against the bootstrap scripts of `carvvf/ragtime-rag-orch`'s
  `master` branch, downloaded with the GitHub CLI. Only when that download
  fails does it ask, in the task terminal, for a local checkout path or an
  empty answer to use the vendored fixture.
- `Trivy: scan CVE` builds the image, runs a pinned Trivy container against
  the repository and local image, writes reports under `reports/trivy`, and
  fails on HIGH or CRITICAL findings.
- `Test: build inputs` checks release resolution, provenance, and major-version
  guards using simulated infrastructure.
- `Test: all` runs resolver regression tests, Dockerfile, shell, and workflow
  linting, and the runtime test in sequence. Run `Trivy: scan CVE` separately.

The first Trivy run downloads the vulnerability database into
`reports/trivy/cache`; later runs reuse it. Delete that directory to force a
fresh database download.

## Security scope and limitations

Rebuilding on Ubuntu can remediate fixable Ubuntu packages before an official
PostgreSQL image is refreshed. It does not make PostgreSQL or its upstream
dependencies safe by itself. The build also deliberately narrows PostgreSQL's
own feature set relative to the official image (ICU, LLVM JIT, libxml/libxslt,
LDAP, GSSAPI, PAM, systemd notify, PL/Perl, PL/Python, and PL/Tcl are all
disabled) because Ragtime's contract does not use them: each is one fewer
optional dependency this image has to carry, patch, and scan. A candidate
with fixable HIGH or CRITICAL findings is not published. Findings without a
listed fix are retained and reported as warnings.

## License and third-party components

This repository's own original content (the Dockerfile, CI workflows,
scripts, and documentation) has its own license; see `LICENSE`. That license
is separate from the licenses of what the image actually ships:

- PostgreSQL's own license (the PostgreSQL License), embedded at
  `/licenses/PostgreSQL-COPYRIGHT.txt`, copied from the resolved source
  revision at build time.
- `gosu`'s license (Apache-2.0), embedded at
  `/licenses/gosu-Apache-2.0.txt`, copied from its resolved source revision.
- The vendored `docker-library/postgres` entrypoint scripts' license (MIT),
  embedded at `/licenses/docker-library-postgres-MIT.txt`, copied from its
  resolved source revision.

The image also contains operating-system packages with their own licensing
and attribution requirements. BuildKit publishes an SBOM attestation for each
release; do not represent the complete container as exclusively covered by
this repository's own license without reviewing that SBOM.
