# Anemo

Anemo is a web studio for reviewing and labeling underwater video.

## Assignment checklist

- [x] **Pick one part of the workflow.** I focused on finding fish in raw footage and turning those sightings into labeled tracks. The idea is to skip stretches of empty water and let one label cover the whole track.
- [ ] **Hosted app with video upload.** You can upload your own clip in the local build. The hosted demo link is pending.
- [x] **Interactive ML.** The app uses OpenCV to measure motion against the background and ranks the busiest sections. Click a fish in the browser and SAM 2 can preview a mask or follow it across a selected range. Moving water can look like activity, and the model can lose a fish when it swims behind something.
- [x] **Saved work.** Projects, draft tracks, and labels are there when you reload. The repo uses PostgreSQL for project and review data and private Azure Blob Storage for videos and generated files.
- [x] **What AI helped with.** I used Codex to write parts of the fish-review UI and the Docker setup. I walked through how uploads reach the workers and caught a timeline that kept duplicating while I tried the review flow in the prototype.

## Run locally

Install Docker with Compose, `uv`, Bun, Node.js 22.17 or newer, and FFmpeg. `uv run` sets up the Python 3.12 environments for the API and workers. [uv installation](https://docs.astral.sh/uv/getting-started/installation/) · [Bun installation](https://bun.com/docs/installation)

From the repository root, copy `studio/example.env` to `studio/.env` if needed. Fill in the private Azure Blob connection string and container for uploads. Keep the example's Temporal address for the local server below. Then start PostgreSQL.

```sh
docker compose -f db-compose.yaml up -d --wait
```

Build the web app.

```sh
cd web
bun install --frozen-lockfile
bun run build
```

In the same terminal, start FastAPI to serve the web app and API.

```sh
cd ../studio
uv run --env-file .env python -B -m uvicorn api:app --host 127.0.0.1 --port 8001
```

On first launch, use the setup token from the Studio startup log to create an admin account. [Open Anemo Studio](http://127.0.0.1:8001/)

## Temporal workers

I chose Temporal to track long-running video jobs and let their workers run independently. The Temporal CLI binary bundles a local development server for testing workers. Install it as `temporal` on your `PATH`. [Temporal CLI setup](https://docs.temporal.io/cli/setup-cli)

Start the local Temporal server in its own terminal.

```sh
temporal server start-dev --headless --ip 127.0.0.1 --port 17233
```

The workers share one `uv` project. Run this setup from the repository root in each worker terminal.

```sh
cd workers
```

Start the control role in one terminal.

```sh
uv run --env-file ../studio/.env python -B worker.py control
```

Start the CPU role in another terminal.

```sh
uv run --env-file ../studio/.env --extra cpu python -B worker.py cpu
```

Start the ML role in a third terminal.

```sh
uv run --env-file ../studio/.env --extra ml python -B worker.py ml
```

To check that the control and CPU workers are connected, look for a workflow poller on `studio-control` and an activity poller on `studio-cpu`.

```sh
temporal task-queue describe --address 127.0.0.1:17233 --namespace default --task-queue studio-control --task-queue-type workflow
temporal task-queue describe --address 127.0.0.1:17233 --namespace default --task-queue studio-cpu --task-queue-type activity
```

## Try it

Upload a short MP4 of your own with a visible fish. Once it finishes processing, open it and choose **Create fish dataset**. Name it, select **Create draft**, and choose **Analyze motion** to see the busiest sections.

Choose **Add track manually**, pause on a frame with a fish, and click the fish. Select **Track selected range**, then **Add track** when the result is ready. Reload the page and reopen the draft. The track should still be there.
