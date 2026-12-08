# Catalog service

Go HTTP service that owns the catalog data and the definition of HTTP health
signals. It gives the aggregator, UI, and demo automation one consistent
source for Items, dependencies, actors, contacts, ownership, and checks.
It does **not** determine runtime Product Health.

## Configure catalog data

`catalog/demo/` contains the sample environment, including product
relationships and checks against the dummy services. `catalog/empty/`
contains the minimal alternative. Set `CATALOG_DIR` to a directory with
the complete set of catalog YAML definitions; `CATALOG_SCHEMAS_DIR` points
to the published schemas (default `./schemas`). The server validates required
files and selected field shapes at startup and fails if they are missing or
invalid.

Maintain Item IDs and relation references consistently across definitions.
Use the matching files in `schemas/` as the reference for their shapes.
A schema is published for consumers, but the server's startup checks are
not a full JSON Schema validation pass.

## Run and query

Use `make up` from the repository root for the integrated local demo. Its
catalog API is available at `http://localhost:8084`. For standalone Go
development (Go 1.23 or newer), from this directory:

```sh
go test ./...
go vet ./...
go build -o catalog-service ./cmd/catalog
CATALOG_DIR=./catalog/demo go run ./cmd/catalog
```

Standalone mode listens on port 8080 by default; override with `PORT`.
Useful endpoints (replace the port for Compose):

```sh
curl http://localhost:8080/health
curl http://localhost:8080/api/catalog
curl http://localhost:8080/api/catalog/items
curl http://localhost:8080/api/catalog/dependencies
curl http://localhost:8080/api/signals/http-poll
curl http://localhost:8080/api/signals/<signal-id>
```

The API also serves individual actor/contact collections and raw YAML and
schema files. Changes to signal URLs affect both aggregator polling and
[chaos-maker](../chaos-maker/README.md). The local-demo and public K3s
environments select `catalog/demo`; the minimal local stack uses
`catalog/empty`.

## Source layout and development checks

- `cmd/catalog/` reads environment settings and starts the HTTP server.
- `internal/catalog/load.go` loads the startup snapshot and prepares JSON views.
- `internal/catalog/validation.go` checks YAML syntax and supported field shapes.
- `internal/catalog/handlers.go` serves health, JSON collections, signal details,
  raw YAML, and schemas. Tests live beside the corresponding implementation.
- `catalog/` and `schemas/` remain runtime configuration assets.

Run commands from this directory so the default relative asset paths resolve.
`CATALOG_DIR` defaults to `./catalog/empty`, `CATALOG_SCHEMAS_DIR` to
`./schemas`, and `PORT` to `8080`. Settings are trimmed; blank values use
the defaults. Files are loaded once at startup; restart to pick up edits.
The legacy `actorsContacts` YAML key remains accepted; the combined catalog
response uses `actorContacts`.

Format only the service's Go source and run its direct checks:

```sh
gofmt -w cmd/catalog internal/catalog
go vet ./...
go test ./...
```

Build the existing container image from the repository root:

```sh
docker build -t catalog-service services/catalog
```

Podman can run the same build command in place of Docker. The image keeps
its existing entry point, port, user, and asset paths, so Compose and Kubernetes
configuration do not need to change.
