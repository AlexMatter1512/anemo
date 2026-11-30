# Anemo

Anemo is a web studio for reviewing and labeling underwater video. The current build stores projects in PostgreSQL.

## Run locally

Install Docker with Compose, `uv`, Bun, and Node.js 22.17 or newer. The API and workers have separate Python 3.12 environments and lockfiles. `uv run` sets them up automatically. [uv installation](https://docs.astral.sh/uv/getting-started/installation/) · [Bun installation](https://bun.com/docs/installation)

From the repository root, start PostgreSQL.

```sh
docker compose -f db-compose.yaml up -d --wait
```

PostgreSQL stores its data in `.studio/postgres`. Studio and the control worker connect to the local database by default. To use another database, set the same `DATABASE_URL` for both processes.

From the repository root, build the PWA.

```sh
cd web
bun install --frozen-lockfile
bun run build
```

In the same terminal, start FastAPI to serve both the PWA and the API.

```sh
cd ../studio
uv run python -B -m uvicorn api:app --host 127.0.0.1 --port 8001
```

Open [Anemo Studio](http://127.0.0.1:8001/).

## Temporal workers

I chose Temporal to track long-running video jobs and let their workers run independently. The Temporal CLI binary bundles a local development server for testing workers. Install it as `temporal` on your `PATH`. [Temporal CLI setup](https://docs.temporal.io/cli/setup-cli)

Start the local Temporal server from the repository root.

```sh
temporal server start-dev --headless --ip 127.0.0.1 --port 17233
```

The workers share one `uv` project. Run this setup from the repository root in each worker terminal.

```sh
cd workers
export TEMPORAL_ADDRESS=127.0.0.1:17233
export TEMPORAL_NAMESPACE=default
```

Start the control role in one terminal.

```sh
uv run python -B worker.py control
```

Start the CPU role in another terminal.

```sh
uv run python -B worker.py cpu
```

Check for a workflow poller on `studio-control` and an activity poller on `studio-cpu`.

```sh
temporal task-queue describe --address 127.0.0.1:17233 --namespace default --task-queue studio-control --task-queue-type workflow
temporal task-queue describe --address 127.0.0.1:17233 --namespace default --task-queue studio-cpu --task-queue-type activity
```
