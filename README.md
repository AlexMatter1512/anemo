# Anemo

Anemo is a demo web studio for reviewing and labeling underwater video.
<img src="docs/screenshot.png" alt="screenshot"/>

# The task

The following is cited directly from the task, chosen solutions are explained right below the citation blocks.

> ## What your app must do
>
> Keep it small, but all three of these must work:
>
> - [x] **A live web app that takes any video.** It's online, and we can upload one of our own videos and see something happen.

currently hosted at [anemo.alexmatter.com](https://anemo.alexmatter.com)

uploaded videos are stored in [Azure blob storage](https://azure.microsoft.com/en-us/products/storage/blobs) and they are accessed using [adlfs](https://github.com/fsspec/adlfs)

> - [x] **One ML model of your choice, interactive from the app.** The user can work with it directly in the browser, not just see its output. Any kind of model counts, from a fish detector to an LLM.

models available in the demo: [opencv KNN and MOG2 background subtractors](https://medium.com/@siromermer/detecting-and-tracking-moving-objects-with-background-subtractors-using-opencv-f2ff7f94586f), [MegaFishDetector](https://huggingface.co/FathomNet/megafishdetector), [CommunityFishDetector](https://github.com/filippovarini/community-fish-detector), [BioCLIP2](https://imageomics.github.io/bioclip-2/), Gemini and OpenAI LLMs via api

> - [x] **Saved data.** Reload the page and the work is still there.

Files are persisted using Azure blob storage, metadata is persisted on a postgres database

> Use any stack and any tools you like.

The frontend is written using [SvelteKit](https://svelte.dev/docs/kit/introduction) and compiled as an installable PWA and served by the backend.
The backend is written in python with [FastAPI](https://fastapi.tiangolo.com/.
The jobs are handled by [Temporal](https://temporal.io/), with workers written in python too.

> ## Be creative
>
> Anything goes, as long as it helps the analysis. A few examples, just to show how wide this can go:
>
> - [x] **Ask the video.** A chat assistant the biologist can ask "when did an octopus show up?" or "which clips are worth checking?"

The project Agent uses Gemini or OpenAI to check saved motion results and inspect sampled frames. Its answers link back to the frames it cites.

> - [x] **Skip the empty water.** Find the moments where something is actually happening.

OpenCV background subtraction scores motion and ranks the busiest intervals so you can jump straight to them on the timeline.

> - [x] **Click instead of draw.** Click on a fish and get a box or mask back.

Click a fish in a paused frame and SAM 2 previews a mask. You can then have it follow that fish across a selected range.

> - [x] **Name it once.** Group similar-looking fish so the biologist labels a group, not every single fish.

Detections of the same fish are linked into a track and multiple tracks can be merged together. BioCLIP 2 suggests a species from selected crops, and one confirmed label covers the whole track.

# The info

The task asked to answer the following:

> which part of the problem you chose, and why

I tried to go through most of the problems proposed. 

The reason is that I wanted to understand the workflow of a researcher having to deal with this kind of long and boring footage analysis and find out what the selling points of a product like this could be.

This project is not meant to be a production-grade piece of software, rather it exists to showcase problem understanding, design decisions and development workflows. 

So i felt like, stopping at a simple "upload and wait" page would not really accomplish any of the goals above.

---

> how the ML or algorithm part works, and where it fails

<img src="docs/labeling_scheme.jpg" alt="drawing" width="50%"/>

### Phase 1 - Motion detection

My assumption was that underwater camera footage would mostly be long and boring. So i started brainstorming about a way to filter out those long boring moments quickly. The solution i came up with is "simple" motion detection.

So [i read about background subtractors](https://medium.com/@siromermer/detecting-and-tracking-moving-objects-with-background-subtractors-using-opencv-f2ff7f94586f) and started validating my idea using a [notebook]([motion_detection.ipynb](https://anemo.alexmatter.com/?project=ee0674db4a74405a96aa8420135ab28b&view=docs)) (javascript is disabled to prevent sxss, it will work if you download it). Inside the notebook you can see I compared `total detected objects`, `avg contour area` and `total contour area` ending up choosing the latter.

Then I applied some simple signal filters, found a "quiet" baseline and ranked the top motion ranges. 

I then let an agent port all of this work to the CPU worker code.

### Phase 2 - Fish detection

I tried SAM 3.1 with "fish" as prompt, but I quickly realized it was overkill and unnecessary implementation overhead, so i ended up just using a (or a user defined) YOLO model with fish detection, but now only on small clips with high movement previously detected.

I've also implemented manual segmentation using sam2 just to overcome some missed detections from the automatic mode

### Phase 3 - Labeling

This could also be a boring and time consuming task. So I decided to try two routes: A CLIP based model for species inference, and an LLM based one. I ended up keeping both.

---

> which parts AI tools wrote, and what you checked or changed yourself

I decided the folder structure, the tools, frameworks and architecture.
I've also set up azure blob storage myself as I don't really like to give agents access to platforms I'm logged in.
The whole hosting infrastructure is also managed by me.

Most of the code was written by GPT-6.2 Sol

---

> what you would do next with another week

I would stop implementing features at first and go through a deep review of what's already written.

That being said these are the features i would think about next:

- an MCP server:

  i think it would be great for researchers to be able to use the same agent they're already familiar with, to interact with their projects.

- create some "write" tools for the integrated LLMs:

  currently the integrated agents can only use "read-only" tools, but it would be nice to let them start jobs and create dashboards

- multi team support:

  The project is currently implemented as a single shared workspace, with one admin and invited members of the team. This could scale to multi-team support

- better video management:

  The videos are just grouped by project. I think grouping them by camera, or geolocation or any arbitrary group could be a nice improvement

## Run locally

The easiest way to run Anemo locally is with Docker and the included [Compose file](compose.yaml). It starts the API with the built UI, PostgreSQL, the Temporal development server, and the control and CPU workers.

Copy the example environment file if `studio/.env` is missing. Set `AZURE_STORAGE_CONNECTION_STRING` and `STUDIO_AZURE_CONTAINER` in `studio/.env` so the API and workers can share uploads and results through a private Azure Blob container.

```sh
cd repo
cp -i studio/example.env studio/.env
```

Start Compose, then look in the Studio logs for the setup token to create your first admin account. [Open Anemo Studio](http://127.0.0.1:8001/)

```sh
docker compose up --build --wait
docker compose logs studio
```

In a second terminal, start the ML worker on your host with `uv`. Keep `TEMPORAL_ADDRESS=127.0.0.1:17233` in `studio/.env` so the worker can reach Temporal. On Apple Silicon, running directly on macOS lets PyTorch use the Apple GPU via Metal. Docker Desktop’s Linux containers have no access to that GPU.

```sh
cd workers
uv run --env-file ../studio/.env --extra ml python -B worker.py ml
```

## Try it

Upload a short MP4 of your own with a visible fish. Once it finishes processing, open it and choose **Create fish dataset**. Name it, select **Create draft**, and choose **Analyze motion** to see the busiest sections.

Choose **Add track manually**, pause on a frame with a fish, and click the fish. Select **Track selected range**, then **Add track** when the result is ready. Reload the page and reopen the draft. The track should still be there.
