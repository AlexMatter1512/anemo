<script lang="ts">
	import { api, media, type Job, type Label, type Manifest, type Mask } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Progress } from '#lib/components/ui/progress/index.js';
	import FishMotionChart from './FishMotionChart.svelte';
	import FishRangeFields from './FishRangeFields.svelte';
	import JobWorkerMessage from './JobWorkerMessage.svelte';
	import { fishError, fishPath, frameBounds, type FishBuildDetail, type FishRange, type Timeline } from './fish-workflow.js';
	import { VideoScrubSeek } from './video-scrub.js';
	import { framePositionAtTime, videoTimestamp } from './video-timing.js';

	type Prompt = { frame: number; x: number; y: number; positive: boolean };
	type SamMode = 'preview' | 'propagate';
	type Tracking = { mode: SamMode; frame: number; revision: number; job: Job };
	type Result = { mask: Mask | null; observed_frames: number };

	let { build, frameCount: savedFrameCount, classes, onAdded, onClose }: {
		build: FishBuildDetail;
		frameCount: number;
		classes: Label[];
		onAdded: (next: FishBuildDetail) => void;
		onClose: () => void;
	} = $props();

	const promptHelpId = $props.id();
	let rangeChoice = $state<FishRange>();
	let selected = $state(0);
	let prompts = $state<Prompt[]>([]);
	let include = $state(true);
	let tracking = $state.raw<Tracking | null>(null);
	let overlay = $state.raw<{ id: string; frame: number; result: Result } | null>(null);
	let observed = $state<number | null>(null);
	let error = $state('');
	let busy = $state(false);
	let species = $state('');
	let manifest = $state.raw<Manifest | null>(null);
	let manifestError = $state(false);
	let analysis = $state.raw<Timeline['analysis']>(null);
	let motionError = $state('');
	let preview = $state<HTMLVideoElement>();
	let playing = $state(false);
	let holdPreviewFrame = $state(false);
	let scrubTarget = $state<number>();
	let sliderPointer: number | undefined;
	let previewUnavailable = $state(false);
	let playError = $state('');
	let loadedFrame = $state(-1);
	let failedFrame = $state(-1);
	let base = $derived(fishPath(build.id) + '/sam');
	let source = $derived(media(build.video_id));
	let frameCount = $derived(manifest?.frames.length || savedFrameCount);
	let intervals = $derived(build.intervals ?? []);
	let range = $derived<FishRange>(rangeChoice ?? (intervals[0] ? { scope: 'ranked', rank: intervals[0].rank } : { scope: 'full' }));
	let completedDetectionId = $derived(build.detection_runs?.at(-1)?.job_id ?? (build.workflow !== 'guided'
		&& ['crop_review', 'classifying', 'species_review', 'completed', 'needs_footage', 'empty'].includes(build.status)
		? build.id : undefined));
	let bounds = $derived(frameBounds(range, intervals, frameCount));
	let frame = $derived(bounds ? Math.min(bounds.last, Math.max(bounds.first, selected)) : 0);
	let timestamp = $derived(manifest?.frames[frame]?.time);
	let scrubbing = $derived(scrubTarget !== undefined);
	let sliderFrame = $derived(scrubTarget ?? frame);
	let showPreview = $derived(!previewUnavailable && (playing || holdPreviewFrame));
	let timeBounds = $derived.by(() => {
		if (range.scope === 'full' || !bounds || !manifest) return;
		const first = manifest.frames[bounds.first];
		const last = manifest.frames[bounds.last];
		if (first && last) return { start: first.time, end: last.time + last.duration };
	});
	let points = $derived(prompts.filter((point) => bounds && point.frame >= bounds.first && point.frame <= bounds.last));
	let framePoints = $derived(points.filter((point) => point.frame === frame));
	let anchors = $derived([...new Set(points.filter((point) => point.positive).map((point) => point.frame))].sort((a, b) => a - b));
	let seeded = $derived(points.some((point) => point.positive));
	let addingInclude = $derived(!seeded || include);
	let runningId = $derived(tracking && ['queued', 'running'].includes(tracking.job.status) ? tracking.job.id : '');
	let completedId = $derived(tracking?.job.status === 'completed' ? tracking.job.id : '');
	let locked = $derived(busy || !!runningId);
	let mask = $derived(overlay && overlay.id === completedId && overlay.frame === frame ? overlay.result.mask : null);
	const scrubSeek = new VideoScrubSeek(showScrubFrame);

	$effect(() => () => scrubSeek.cancel());

	$effect(() => {
		const id = build.video_id;
		const controller = new AbortController();
		void api<Manifest>('/videos/' + encodeURIComponent(id) + '/manifest', 'GET', undefined, controller.signal)
			.then((value) => {
				if (controller.signal.aborted) return;
				if (value.frames.length) manifest = value;
				else manifestError = true;
			})
			.catch(() => {
				if (!controller.signal.aborted) manifestError = true;
			});
		return () => controller.abort();
	});

	$effect(() => {
		if (build.workflow === 'guided' && build.motion_state !== 'completed') return;
		const path = fishPath(build.id) + '/timeline';
		const controller = new AbortController();
		void api<Timeline>(path, 'GET', undefined, controller.signal)
			.then((value) => {
				if (controller.signal.aborted) return;
				analysis = value.analysis;
				motionError = '';
			})
			.catch((reason) => {
				if (!controller.signal.aborted) motionError = fishError(reason);
			});
		return () => controller.abort();
	});

	$effect(() => {
		const element = preview;
		if (!element?.requestVideoFrameCallback || (!playing && !scrubbing)) return;
		let callback = element.requestVideoFrameCallback(update);
		function update(_: number, metadata: VideoFrameCallbackMetadata) {
			if (!element) return;
			if (scrubbing) showScrubFrame(element, metadata.mediaTime);
			else playbackFrame(element, metadata.mediaTime);
			if (playing || scrubbing) callback = element.requestVideoFrameCallback(update);
		}
		return () => element.cancelVideoFrameCallback(callback);
	});

	$effect(() => {
		const id = runningId;
		if (!id) return;
		const controller = new AbortController();
		let timer: ReturnType<typeof setTimeout> | undefined;
		async function poll() {
			try {
				const job = await api<Job>('/jobs/' + encodeURIComponent(id), 'GET', undefined, controller.signal);
				if (controller.signal.aborted || tracking?.job.id !== id) return;
				tracking = { ...tracking, job };
				if (job.status === 'failed') error = job.error || job.message;
				if (!['queued', 'running'].includes(job.status)) return;
			} catch (reason) {
				if (controller.signal.aborted) return;
				error = fishError(reason);
			}
			timer = setTimeout(poll, 1000);
		}
		void poll();
		return () => {
			controller.abort();
			clearTimeout(timer);
		};
	});

	$effect(() => {
		const id = completedId;
		const index = frame;
		const path = base;
		if (!id || playing || scrubbing || (tracking?.mode === 'preview' && tracking.frame !== index)) return;
		const controller = new AbortController();
		void api<Result>(path + '/' + encodeURIComponent(id) + '/frames/' + index, 'GET', undefined, controller.signal)
			.then((result) => {
				if (controller.signal.aborted) return;
				overlay = { id, frame: index, result };
				observed = result.observed_frames;
			})
			.catch((reason) => {
				if (!controller.signal.aborted) error = fishError(reason);
			});
		return () => controller.abort();
	});

	function pausePlayback() {
		preview?.pause();
		playing = false;
	}

	function seek(index: number) {
		scrubTarget = undefined;
		scrubSeek.cancel();
		pausePlayback();
		if (!bounds) return;
		const next = Math.min(bounds.last, Math.max(bounds.first, index));
		if (next !== frame) {
			loadedFrame = -1;
			failedFrame = -1;
		}
		selected = next;
	}

	function showScrubFrame(element: HTMLVideoElement, time: number) {
		if (!scrubbing || !manifest || !bounds || element.seeking || element.readyState < element.HAVE_CURRENT_DATA) return;
		const index = framePositionAtTime(manifest.frames, time);
		if (index < bounds.first || index > bounds.last) return;
		selected = index;
		loadedFrame = -1;
		failedFrame = -1;
		holdPreviewFrame = true;
	}

	function beginSliderDrag(event: PointerEvent) {
		if (event.isPrimary && event.button === 0) sliderPointer = event.pointerId;
	}

	function changeSlider(index: number) {
		const element = preview;
		const time = manifest?.frames[index]?.time;
		if (sliderPointer === undefined || !element || time === undefined || previewUnavailable
			|| element.readyState < element.HAVE_METADATA) {
			seek(index);
			return;
		}

		if (!scrubbing) pausePlayback();
		scrubTarget = index;
		scrubSeek.move(element, time);
	}

	function finishScrub() {
		sliderPointer = undefined;
		if (scrubTarget !== undefined) seek(scrubTarget);
	}

	function endSliderDrag(event: PointerEvent) {
		if (event.pointerId === sliderPointer) finishScrub();
	}

	async function settleStill(index: number, image: Element, available: boolean) {
		if (!(image instanceof HTMLImageElement)) return;
		if (available) {
			try {
				await image.decode();
			} catch {
				available = false;
			}
		}
		if (frame !== index || !image.isConnected) return;
		if (available) loadedFrame = index;
		else failedFrame = index;
		holdPreviewFrame = false;
	}

	function playbackError() {
		pausePlayback();
		previewUnavailable = true;
		holdPreviewFrame = false;
		finishScrub();
		playError = 'Preview playback is unavailable. You can still step through the indexed frames.';
	}

	function seekTime(time: number) {
		if (manifest) seek(framePositionAtTime(manifest.frames, time));
	}

	function changeRange(next: FishRange) {
		const previous = frame;
		rangeChoice = next;
		seek(previous);
		if (frame !== previous) {
			loadedFrame = -1;
			failedFrame = -1;
		}
		resetResult();
	}

	function playbackFrame(element: HTMLVideoElement, time: number) {
		if (!playing || !manifest || !bounds || element.paused || element.seeking) return;
		const index = framePositionAtTime(manifest.frames, time);
		if (index >= bounds.last && bounds.last < manifest.frames.length - 1) seek(bounds.last);
		else selected = Math.min(bounds.last, Math.max(bounds.first, index));
	}

	async function togglePlayback() {
		const element = preview;
		if (!element || !manifest || !bounds) return;
		if (!element.paused) {
			playbackFrame(element, element.currentTime);
			pausePlayback();
			return;
		}
		finishScrub();
		playError = '';
		const start = frame === bounds.last ? bounds.first : frame;
		try {
			element.currentTime = manifest.frames[start].time;
			selected = start;
			await element.play();
		} catch (reason) {
			if (!previewUnavailable && !(reason instanceof DOMException && reason.name === 'AbortError')) {
				playError = 'Could not start preview playback. You can still step through the indexed frames.';
			}
		}
	}

	function paintOverlay(element: HTMLCanvasElement) {
		const current = mask;
		if (!current) return;
		const [height, width] = current.size;
		const context = element.getContext('2d');
		if (!width || !height || !context) return;
		element.width = width;
		element.height = height;
		context.fillStyle = 'rgba(56, 189, 248, .48)';
		let offset = 0;
		for (const [index, length] of current.counts.entries()) {
			const end = offset + length;
			if (index % 2) {
				while (offset < end) {
					const x = offset % width;
					const span = Math.min(width - x, end - offset);
					context.fillRect(x, Math.floor(offset / width), span, 1);
					offset += span;
				}
			}
			offset = end;
		}
	}

	function resetResult() {
		tracking = null;
		overlay = null;
		observed = null;
		error = '';
	}

	function place(event: MouseEvent & { currentTarget: HTMLButtonElement }) {
		if (showPreview || scrubbing || loadedFrame !== frame) return;
		const box = event.currentTarget.getBoundingClientRect();
		const x = event.detail ? (event.clientX - box.left) / box.width : 0.5;
		const y = event.detail ? (event.clientY - box.top) / box.height : 0.5;
		prompts.push({ frame, x: Math.min(1, Math.max(0, x)), y: Math.min(1, Math.max(0, y)), positive: addingInclude });
		resetResult();
	}

	function undo() {
		const index = prompts.findLastIndex((point) => point.frame === frame);
		if (index !== -1) prompts.splice(index, 1);
		resetResult();
	}

	async function request(operation: () => Promise<void>) {
		if (busy) return;
		busy = true;
		error = '';
		try {
			await operation();
		} catch (reason) {
			error = fishError(reason);
		} finally {
			busy = false;
		}
	}

	function run(mode: SamMode) {
		if (!bounds || !seeded || locked || scrubbing) return;
		pausePlayback();
		const revision = build.revision;
		const index = frame;
		void request(async () => {
			const job = await api<Job>(base, 'POST', { revision, mode, frame: index, prompts: points, ...range });
			resetResult();
			tracking = { mode, frame: index, revision, job };
		});
	}

	function cancel() {
		if (!runningId) return;
		void request(async () => {
			await api('/jobs/' + encodeURIComponent(runningId) + '/cancel', 'POST');
			resetResult();
		});
	}

	function add() {
		if (!completedId || !observed || tracking?.mode !== 'propagate') return;
		const { revision } = tracking;
		void request(async () => {
			const label = species.trim();
			const next = await api<FishBuildDetail>(base + '/' + encodeURIComponent(completedId) + '/add', 'POST',
				{ revision, ...(label ? { species: label } : {}) });
			onAdded(next);
		});
	}
</script>

<svelte:window onpointerup={endSliderDrag} onpointercancel={endSliderDrag} />

<section class="grid gap-4 border-t pt-4" aria-label="Add fish track with SAM 2">
	<div class="flex flex-wrap items-center justify-between gap-2">
		<h3 class="font-semibold">Add track manually</h3>
		<Button size="sm" variant="outline" disabled={locked} onclick={onClose}>Close</Button>
	</div>
	<fieldset class="grid gap-3" disabled={locked}>
		<legend class="sr-only">Tracking range</legend>
		<FishRangeFields {intervals} {frameCount} {range} onRange={changeRange} />
	</fieldset>
	{#if bounds}
		<div class="grid gap-4 lg:grid-cols-[minmax(0,1.45fr)_minmax(0,1fr)]">
			<div class="grid min-w-0 content-start gap-2">
				{#if analysis?.motion?.points.length && timestamp !== undefined}
					<FishMotionChart motion={analysis.motion} intervals={analysis.intervals} count={frameCount}
						selected={frame} frameTime={timestamp} duration={analysis.duration} {seek} {seekTime}
						compact frameBounds={bounds} {timeBounds} {completedDetectionId} />
				{/if}
				{#if motionError}
					<p class="fish-quiet" role="status">Could not load the motion plot. {motionError}</p>
				{/if}
				<div class="grid gap-2 py-1">
					<div class="flex flex-wrap gap-2" role="group" aria-label="Point tool">
						<Button size="sm" variant={addingInclude ? 'secondary' : 'outline'} aria-pressed={addingInclude} disabled={locked} onclick={() => (include = true)}>Include point</Button>
						<Button size="sm" variant={addingInclude ? 'outline' : 'secondary'} aria-pressed={!addingInclude} disabled={!seeded || locked} onclick={() => (include = false)}>Exclude point</Button>
						<Button size="sm" variant="ghost" disabled={!framePoints.length || locked || playing || scrubbing} onclick={undo}>Undo last point</Button>
					</div>
					<p id={promptHelpId} class="text-sm font-medium">
						{addingInclude
							? 'Click or tap the fish in the paused image to place an Include point.'
							: 'Click or tap near the fish in the paused image to place an Exclude point.'}
					</p>
				</div>
				<div class="relative overflow-hidden rounded-md ring-1 ring-border" class:video-frame={manifest !== null}
					style:--video-aspect-ratio={manifest ? manifest.width / manifest.height : undefined}>
					{#if manifest}
						<video bind:this={preview} src={source + '/preview'} preload="metadata" muted playsinline aria-hidden="true"
							class="absolute inset-0 size-full object-contain" style:visibility={showPreview ? 'visible' : 'hidden'}
							onplay={(event) => {
								if (event.currentTarget.paused) return;
								playing = true;
								holdPreviewFrame = true;
								loadedFrame = -1;
								failedFrame = -1;
							}}
							onpause={(event) => { if (event.currentTarget.paused) playing = false; }}
							onended={() => seek(bounds.last)}
							ontimeupdate={(event) => {
								const element = event.currentTarget;
								if (!element.requestVideoFrameCallback || (bounds.last < frameCount - 1 &&
									element.currentTime >= (manifest?.frames[bounds.last]?.time ?? Infinity))) playbackFrame(element, element.currentTime);
							}}
							onloadeddata={(event) => showScrubFrame(event.currentTarget, event.currentTarget.currentTime)}
							onseeked={(event) => scrubSeek.seeked(event.currentTarget)}
							onerror={playbackError}></video>
					{/if}
					{#if !playing && (!scrubbing || !showPreview)}
						{#if failedFrame === frame}
							<p class="p-3 text-sm" role="status">The indexed image for this frame is unavailable.</p>
						{:else}
							{#key frame}
								{@const index = frame}
								<button type="button" class="relative block w-full cursor-crosshair text-left focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed"
									style:visibility={showPreview ? 'hidden' : 'visible'}
									disabled={locked || scrubbing || showPreview || loadedFrame !== index}
									aria-label={'Place ' + (addingInclude ? 'include' : 'exclude') + ' point on frame ' + (index + 1)}
									aria-describedby={promptHelpId}
									onclick={place}>
									<img class="block w-full" src={source + '/frames/' + index} alt={'Video frame ' + (index + 1)}
										onload={(event) => settleStill(index, event.currentTarget, true)}
										onerror={(event) => settleStill(index, event.currentTarget, false)} />
									{#if loadedFrame === index && !scrubbing}
										{#if mask}
											<canvas {@attach paintOverlay} class="pointer-events-none absolute inset-0 size-full" aria-hidden="true"></canvas>
										{/if}
										{#each framePoints as point (point)}
											<span class={'pointer-events-none absolute size-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white shadow ' + (point.positive ? 'bg-sky-500' : 'bg-rose-500')}
												style:left={(point.x * 100) + '%'} style:top={(point.y * 100) + '%'}></span>
										{/each}
									{/if}
								</button>
							{/key}
						{/if}
					{/if}
				</div>
				<label class="grid gap-1 text-sm">
					<span class="flex items-center justify-between gap-2 tabular-nums">
						<span>Frame {frame + 1} of {frameCount}</span>
						{#if timestamp !== undefined}<span class="fish-quiet">{videoTimestamp(timestamp)}</span>{/if}
					</span>
					<input type="range" class="w-full accent-primary dark:accent-sidebar-primary" min={bounds.first} max={bounds.last}
						value={sliderFrame} aria-label="Seek to frame" aria-valuetext={`Frame ${sliderFrame + 1} of ${frameCount}`}
						onpointerdown={beginSliderDrag} oninput={(event) => changeSlider(event.currentTarget.valueAsNumber)}
						onchange={finishScrub} onblur={finishScrub} />
				</label>
				<div class="flex flex-wrap gap-2">
					<Button size="sm" variant="outline" disabled={!manifest || previewUnavailable || bounds.first === bounds.last}
						onclick={togglePlayback}>{playing ? 'Pause' : 'Play'}</Button>
					<Button size="sm" variant="outline" disabled={frame <= bounds.first} onclick={() => seek(frame - 1)}>Previous frame</Button>
					<Button size="sm" variant="outline" disabled={frame >= bounds.last} onclick={() => seek(frame + 1)}>Next frame</Button>
				</div>
				{#if playError || manifestError}
					<p class="fish-quiet" role="status">{playError || 'Playback timing is unavailable. You can still step through the indexed frames.'}</p>
				{/if}
				{#if anchors.length}
					<div class="flex flex-wrap items-center gap-2" role="group" aria-label="Prompt frames">
						<span class="fish-quiet">Prompt frames</span>
						{#each anchors as anchor (anchor)}
							<Button size="sm" variant={anchor === frame ? 'secondary' : 'outline'} aria-pressed={anchor === frame}
								aria-label={'Go to prompt frame ' + (anchor + 1)} onclick={() => seek(anchor)}>{anchor + 1}</Button>
						{/each}
					</div>
				{/if}
			</div>
			<div class="grid content-start gap-4">
				<div class="grid gap-2">
					<h4 class="text-sm font-semibold">Track the fish</h4>
					<div class="flex flex-wrap gap-2">
						<Button variant="outline" disabled={!seeded || locked || scrubbing} onclick={() => run('preview')}>Preview this frame</Button>
						<Button disabled={!seeded || locked || scrubbing} onclick={() => run('propagate')}>Track selected range</Button>
					</div>
				</div>
				{#if runningId && tracking}
					<div class="grid gap-1">
						<JobWorkerMessage job={tracking.job} />
						<Progress max={1} value={tracking.job.progress} aria-label="SAM tracking progress" />
						<div><Button size="sm" variant="outline" disabled={busy} onclick={cancel}>Cancel tracking</Button></div>
					</div>
				{/if}
				{#if completedId && observed !== null}
					<p class="fish-quiet" role="status">{observed ? 'Mask found on ' + observed + (observed === 1 ? ' frame.' : ' frames.') : 'No fish mask found. Adjust the points and try again.'}</p>
				{/if}
				<div class="grid gap-3 border-t pt-4">
					<label class="grid gap-1.5 text-sm font-medium">
						Species name (optional)
						<Input maxlength={140} list="fish-sam-classes" bind:value={species} disabled={locked} />
					</label>
					<datalist id="fish-sam-classes">
						{#each classes as label (label.id)}<option value={label.name}></option>{/each}
					</datalist>
					<div><Button disabled={locked || !completedId || !observed || tracking?.mode !== 'propagate'} onclick={add}>Add track</Button></div>
				</div>
			</div>
		</div>
	{/if}
	{#if error}<p class="text-sm text-destructive" role="alert">{error}</p>{/if}
</section>
