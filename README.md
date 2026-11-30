# Anemo

Anemo is a web studio for reviewing and labeling underwater video. The current build lets you create and list projects, with SQLite for storage.

## Run locally

Install `uv`, Bun, and Node.js 22.17 or newer. `uv` runs the Python components with Python 3.12 and their pinned dependencies. [uv installation](https://docs.astral.sh/uv/getting-started/installation/) · [Bun installation](https://bun.com/docs/installation)

From the repository root, build the PWA.

```sh
cd web
bun install --frozen-lockfile
bun run build
```

In the same terminal, start FastAPI to serve both the PWA and the API.

```sh
cd ../studio
uv run --python 3.12 --with-requirements requirements.txt python -B -m uvicorn api:app --host 127.0.0.1 --port 8001
```

Open [Anemo Studio](http://127.0.0.1:8001/).

## Temporal control worker

I chose Temporal to track long-running video jobs and let their workers run independently. The Temporal CLI binary bundles a local development server for testing workers. Install it as `temporal` on your `PATH`. [Temporal CLI setup](https://docs.temporal.io/cli/setup-cli)

Start the server and worker in separate terminals from the repository root.

```sh
temporal server start-dev --headless --ip 127.0.0.1 --port 17233
```

```sh
cd workers/control
export TEMPORAL_ADDRESS=127.0.0.1:17233
export TEMPORAL_NAMESPACE=default
uv run --python 3.12 --with-requirements requirements.txt python -B worker.py
```

Check for an `anemo-control@…` workflow poller on `studio-control`.

```sh
temporal task-queue describe --address 127.0.0.1:17233 --namespace default --task-queue studio-control --task-queue-type workflow
```
