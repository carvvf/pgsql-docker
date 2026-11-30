# Test fixtures

## `postgres-init/`

A byte-for-byte copy of the Ragtime PostgreSQL bootstrap scripts from
`ragtime-rag-orch`, `docker/services/postgres-init/`, at commit
`4619fc9c934bc48927284c1a78c5681f90297c98` (`master`).

`tests/test-postgres-image.sh` mounts this directory at
`/docker-entrypoint-initdb.d` by default, so CI validates the real Ragtime
bootstrap contract without a cross-repository checkout or secret. The
entrypoint executes `10-ragtime-bootstrap.sh` and ignores the `*.sql.inc`
files, which the script includes itself with `\i`.

This directory holds only the copied files, unmodified, so that their hashes
can be compared with the source. `postgres-init.sha256` records those hashes.

The copy is a point in time: when the scripts in `ragtime-rag-orch` change,
copy all of them again, update the commit above, and regenerate the hashes:

```bash
cp ../ragtime-rag-orch/docker/services/postgres-init/* tests/fixtures/postgres-init/
(cd tests/fixtures && sha256sum postgres-init/* > postgres-init.sha256)
```

To check a `ragtime-rag-orch` checkout against this copy:

```bash
(cd ../ragtime-rag-orch/docker/services && sha256sum -c /path/to/pgsql-docker/tests/fixtures/postgres-init.sha256)
```

`RAGTIME_REPO` runs the test against the live scripts instead; see the README.
