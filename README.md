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

## Assignment notes

---
title: AnemoRobotics_assignedTask
folder: JOBS/Anemo
---

# AnemoRobotics_assignedTask

- This is how AnemoHUB works today: a biologist uploads raw video, labels it, trains a model and runs it to get results. What they usually care about is which species were there, how many fish of each, and how they interact with each other. Getting there can take a lot of manual work.

- # What your app must do
   Keep it small, but all three of these must work:
  - - [ ] **A live web app that takes any video.**
    - It's online, and we can upload one of our own videos and see something happen.
  - - [ ] **One ML model of your choice, interactive from the app.**
    - The user can work with it directly in the browser, not just see its output. Any kind of model counts, from a fish detector to an LLM.
  - - [ ] **Saved data.**
    - Reload the page and the work is still there.
  
- # Other
  - - [ ] **Ask the video.**
    - A chat assistant the biologist can ask "when did an octopus show up?" or "which clips are worth checking?"
  - - [x] **Skip the empty water.**
    - Find the moments where something is actually happening.
  - - [x] **Click instead of draw.**
    - Click on a fish and get a box or mask back.
  - - [x] **Name it once.**
    - Group similar-looking fish so the biologist labels a group, not every single fish.
  
- # Workflow phases
  
  there are two main phases of the researcher workflow, the training and the detection.
  - ## Common flow
    - - Project creation:
      - a project is the container for uploaded videos, generated datasets, model checkpoints and generated visualizations.
      - any of those assets can be moved/copied across projects. while making sure that avoiding wasted memory for duplicated assets is a priority, I should be careful with shared cached analysis because different projects might have different requirements (the same video could be used into 2 projects but with different goals). So it should be ok to store original or filtered videos only once and reference them inside projects. but their analysis artifacts should not be shared
    - - Video upload:
      - the uploaded videos will be available in the project both for training and for detection
      - > [!question] should the color filtering be implemented in this phase?
    - upon project creation a user is instantly prompted with the video upload workflow or with asset import from other projects
  - ## Training phase
    - ### manual
      - not implemented in this demo as it is probably already part of AnemoHub
    - ### automatic
      - 1. motion detection.
        - https://medium.com/@siromermer/detecting-and-tracking-moving-objects-with-background-subtractors-using-opencv-f2ff7f94586f
        - It's quite important to know the parts of the video with almost no movement because those are probably parts that can be ignored for future steps
        - ### my idea
        - create a plot with time and motion activity and extract "local maximum" frames
      - ~~2. SAM 3.1 automatic segmentation for "fish"~~
      - 2. YOLO based fish detector for cropping samples
        - https://github.com/filippovarini/community-fish-detector
  - ## Detection and Insights phase
  
- # Architecture
  - [Temporal](https://www.youtube.com/watch?v=FwcvrWEldKI)
  
- # Notes
  - best filter inference:
    - since the camera is mostly static you can assume that one uploaded video has mostly the same conditions (unless it's a very long video that contains daylight/nightlight changes but it is not my focus at the moment)
    - thus, you can get a frame an use features like the average color to guess the best filter to apply in order to facilitate detection
