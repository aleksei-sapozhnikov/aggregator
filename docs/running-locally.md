# Running Locally

This repository is designed to run through Docker Compose. The default local
environment is `local-demo`: core services, demo services, Prometheus, Grafana,
and chaos-maker.

## Prerequisites

- Docker or Podman with Compose support.
- Optional: `make`. On Windows it can be installed through tools such as
  [GnuWin](https://sourceforge.net/projects/gnuwin32/).

The first startup can take a while because images are downloaded and local
service images are built.

## Recommended path

From the repository root:

```shell
make up
```

Open the UI:

```text
http://localhost:3000
```

Stop the stack:

```shell
make down
```

Show available targets:

```shell
make help
```

## Compose environments

`Makefile` supports two local environments:

- `local-demo` (default): full local demo with dummy services and chaos-maker.
- `local`: core stack without demo service overlay.

Examples:

```shell
make up ENV=local
make rebuild-recreate ENV=local-demo
```

## Reproduce a product failure and recovery

This walkthrough uses `local-demo` to follow one service signal from
`UP` to `DOWN` and back to `UP`, including its impact on Commerce Platform.
Run the commands from the repository root. Use `curl.exe` instead of `curl`
if your PowerShell session aliases `curl` to `Invoke-WebRequest`.

The demo YAML defines `Availability heartbeat responds` (`sg_dc0a314b`) on
Order Capture Service (`it_5a9ca947`) in
[`signals-http-poll.yaml`](../services/catalog/catalog/demo/signals-http-poll.yaml).
The item names and dependency edges are defined in
[`catalog-items.yaml`](../services/catalog/catalog/demo/catalog-items.yaml) and
[`catalog-dependencies.yaml`](../services/catalog/catalog/demo/catalog-dependencies.yaml).
One dependency path is shown below; each item depends on the next:

```text
Commerce Platform (it_e7f7ec2d)
  -> Commerce Line Core (it_6307a2a8)
  -> Commerce Core (it_8be9ba4f)
  -> Order Domain (it_144bbdb0)
  -> Order Intake Hub (it_008a7af7)
  -> Order Capture Service (it_5a9ca947)
```

Commerce Platform also reaches Order Domain through Commerce Extensions
(`it_5b917d99`). A `DOWN` signal on Order Capture Service propagates up both
paths to Commerce Platform.

1. Start the demo if it is not already running:

   ```shell
   make up ENV=local-demo
   ```

2. Remove chaos-maker from the running demo, then reset any failures it left
   behind by restarting all three dummy services:

   ```shell
   make down-svc ENV=local-demo chaos-maker
   make restart-svc ENV=local-demo dummy-java dummy-python dummy-javascript
   ```

   `down-svc` runs Compose `rm --stop --force` for the selected service.
   Removing chaos-maker stops new random failures, but does not reset health
   points already marked `DOWN`. The dummy services store health points in
   memory and default to `UP` after restart. Keep chaos-maker removed until
   step 6; running `make up ENV=local-demo` again would start it again.

3. Open `http://localhost:3000` and select **Commerce Platform**. Wait until
   Commerce Platform and Order Capture Service show `UP`, with
   `Unhealthy signals (0)` on Commerce Platform. Do not inject the failure
   until this baseline is visible. The signal polling interval defaults to
   30 seconds, and the UI refreshes health every 10 seconds, so allow at
   least one full polling cycle plus a UI refresh after each change.
   You can also check the dummy signal directly:

   ```shell
   curl -fsS http://localhost:8081/health/sg_dc0a314b
   ```

   Expect JSON containing `"status": "UP"`. This direct check confirms the
   dummy state; the UI confirms Aggregator has observed it.

4. Fail the signal:

   ```shell
   curl -fsS http://localhost:8081/set-health/sg_dc0a314b/down
   ```

   Expect JSON containing `"status": "DOWN"`. After Aggregator's next signal
   poll and the next UI refresh, Order Capture Service and Commerce Platform
   should show `DOWN`. On Commerce Platform, expand **Unhealthy signals (1)**:
   find **Order Capture Service**, labeled **Dependency**, with
   **Availability heartbeat responds** beneath it. This identifies the
   failing check behind the product status even though the service is several
   levels below the product. Select the signal to inspect its catalog
   definition, or select the dependency name to open Order Capture Service.

5. Restore the same signal:

   ```shell
   curl -fsS http://localhost:8081/set-health/sg_dc0a314b/up
   ```

   Expect JSON containing `"status": "UP"`. Wait for the next signal poll
   and UI refresh. Confirm the signal is `UP` under Order Capture Service's
   **Healthy signals**, both the service and Commerce Platform are `UP`, and
   Commerce Platform has `Unhealthy signals (0)` again.

6. Resume automatic demo failures when finished:

   ```shell
   make up-svc ENV=local-demo chaos-maker
   ```

   Random failures and recoveries will resume, so the demo may become
   unhealthy again.

## Local ports

The default local demo exposes:

- UI: `http://localhost:3000`
- Aggregator API and actuator endpoints: `http://localhost:8080`
- Aggregator debug port: `localhost:5005`
- AI agent API: `http://localhost:8085`
- Grafana: `http://localhost:3001`
- Prometheus: `http://localhost:9090`
- Catalog API: `http://localhost:8084`
- Dummy Java service: `http://localhost:8081`
- Dummy Python service: `http://localhost:8082`
- Dummy JavaScript service: `http://localhost:8083`

## Manual Compose commands

Examples below use Docker. If you use Podman, replace `docker compose` with
`podman compose`.

To start the default local demo, run this command from the repository root:

```shell
docker compose --project-name aggregator-local-demo --project-directory . -f deploy/compose/compose.yaml -f deploy/compose/compose.local-demo.yaml -f deploy/compose/compose.overlay.demo-services.yaml -f deploy/compose/compose.build.core.yaml -f deploy/compose/compose.build.demo-services.yaml -f deploy/compose/compose.overlay.local-ports.yaml -f deploy/compose/compose.overlay.demo-services-local-ports.yaml up --detach --wait --remove-orphans
```

To stop it, run this command from the repository root:

```shell
docker compose --project-name aggregator-local-demo --project-directory . -f deploy/compose/compose.yaml -f deploy/compose/compose.local-demo.yaml -f deploy/compose/compose.overlay.demo-services.yaml -f deploy/compose/compose.build.core.yaml -f deploy/compose/compose.build.demo-services.yaml -f deploy/compose/compose.overlay.local-ports.yaml -f deploy/compose/compose.overlay.demo-services-local-ports.yaml down --remove-orphans
```

The compose files live under `deploy/compose/`. Keep `--project-directory .` in manual
commands so relative paths and the root `.env` file resolve from the repository
root. The `Makefile` is the source of truth for supported compose combinations
and service-scoped commands.

## Optional AI agent

The base Compose stack leaves AI disabled unless explicitly configured. Local
Compose environments (`local` and `local-demo`) enable Bedrock automatically
and keep the non-secret model settings in
`deploy/compose/compose.overlay.local-ports.yaml`.

Authentication still requires temporary AWS credentials. The
`aggregator-admin` IAM user gets restricted Nova Lite invocation permissions
through the `AggregatorBedrockDevelopers` group, so no long-lived Bedrock API
key or IAM access key is needed.

From PowerShell in the repository root:

```powershell
aws login --profile aggregator-admin
aws sts get-caller-identity --profile aggregator-admin

# Export temporary AWS credentials for the local AI agent container.
Invoke-Expression ((aws configure export-credentials --profile aggregator-admin --format powershell) -join "`n")

make up
```

With no overrides, local Compose uses the included Bedrock model settings.
To change the model or region, set `AGENT_AI_CONFIG` in the same shell
before running `make up`. For example, PowerShell:

```powershell
$agentConfig = @{
    provider = "bedrock"
    max_tool_rounds = 2
    bedrock = @{
        model_id = "eu.amazon.nova-lite-v1:0"
        aws_region = "eu-central-1"
        temperature = 0.00001
        max_tokens = 300
    }
}
$env:AGENT_AI_CONFIG = $agentConfig | ConvertTo-Json -Compress -Depth 5
```

Use your own AWS profile in the login and credential-export commands above
instead of `aggregator-admin`. Your AWS identity must have permission to invoke
the selected Bedrock model in the selected region. You do not need the project's
IAM users or groups. The current AI agent supports the Bedrock provider only.

Set `AGENT_AI_ENABLED=false` in the shell to disable local AI without
modifying Compose files. Only `ai-agent` receives the temporary credentials.
The project-root `.env` file is tracked by Git: do not put credentials there.
Keep personal setup scripts in the ignored `.private/` directory.
Docker stores the temporary credentials in the running container's configuration;
do not share `docker inspect` output or run untrusted code inside that container.

The AWS session expires. After refreshing the login and exporting new
credentials, recreate the agent so it receives the new session:

```powershell
aws login --profile aggregator-admin
Invoke-Expression ((aws configure export-credentials --profile aggregator-admin --format powershell) -join "`n")
make recreate-svc ai-agent
```

When finished, stop the stack with `make down` and clear
`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and `AWS_SESSION_TOKEN`
from the current PowerShell session.

For deployment on EC2, the Bedrock provider uses the instance IAM role
when `api_key` and explicit AWS credentials are omitted from
`AGENT_AI_CONFIG`.

## UI runtime settings

The same UI image works in Docker Compose and K3s. At container startup,
`APP_TITLE` and `TIMELINE_DEFAULT_RANGE` become public `/config.json`
settings. The local-demo title contains `PROJECT_VERSION`, and its range is
`15m`; the public K3s demo uses `1d`.

For standalone `npm run dev` in `services/aggregator-ui`, Vite serves
the same JSON endpoint using the dev server process environment.

`local` and `local-demo` build from local Dockerfiles. The hosted K3s
environment uses published GHCR images and Argo CD; see
[demo environment](../environments/demo/README.md).
