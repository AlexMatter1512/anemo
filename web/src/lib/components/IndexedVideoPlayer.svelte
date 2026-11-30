<script lang="ts">
	import { LoaderCircle } from '@lucide/svelte';
	import { untrack } from 'svelte';
	import { classColor, media, type Box, type Manifest, type Video } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { VideoFrameCache } from './video-frame-cache.js';
	import { framePositionAtTime, videoTimestamp } from './video-timing.js';

	let {
		video,
		manifest,
		frame = $bindable(),
		boxes = []
	}: { video: Video; manifest: Manifest | null; frame: number; boxes?: Box[] } = $props();

	let preview = $state<HTMLVideoElement>();
	let playing = $state(false);
	let muted = $state(true);
	let previewUnavailable = $state(false);
	let previewAfterPause = $state(false);
	let holdPreviewFrame = $state(false);
	let playError = $state('');
	let stillLayer = $state<HTMLDivElement>();
	let displayedObjectUrl: string | undefined;
	let loadedFrame = $state<string>();
	let failedFrame = $state<string>();
	let loadingFrame = $state(false);
	let frameRetry = $state(0);
	const frameCache = new VideoFrameCache();

	const mediaUrl = $derived(media(video.id));
	const count = $derived(Math.max(1, manifest?.frames.length ?? video.frame_count ?? 1));
	const current = $derived(manifest?.frames[frame]);
	const width = $derived(manifest?.width || video.width || 16);
	const height = $derived(manifest?.height || video.height || 9);
	const frameUrl = $derived(urlAt(frame));
	const needsStill = $derived(!playing && (manifest !== null || !previewAfterPause || previewUnavailable));
	const showPreview = $derived(!previewUnavailable && (playing || holdPreviewFrame));
	const showBoxes = $derived(showPreview ? Boolean(manifest) && playing : loadedFrame === frameUrl);

	function urlAt(index: number) {
		return `${mediaUrl}/frames/${manifest?.frames[index]?.index ?? index}`;
	}

	$effect(() => () => {
		frameCache.clear();
		if (displayedObjectUrl) URL.revokeObjectURL(displayedObjectUrl);
	});

	$effect(() => {
		const layer = stillLayer;
		if (!layer) return;
		const url = frameUrl;
		const position = frame;
		void frameRetry;
		if (!needsStill) {
			frameCache.cancel();
			loadingFrame = false;
			failedFrame = undefined;
			return;
		}

		const alreadyDisplayed = untrack(() => loadedFrame === url);
		if (alreadyDisplayed) {
			holdPreviewFrame = false;
			loadingFrame = false;
		}
		const neighbors = [1, -1, 2, -2, 3]
			.map((offset) => position + offset)
			.filter((index) => index >= 0 && index < count)
			.map(urlAt);
		let stale = false;
		let pendingObjectUrl: string | undefined;
		failedFrame = undefined;
		const timer = alreadyDisplayed ? undefined : setTimeout(() => (loadingFrame = true), 120);
		const isCurrent = () => !stale && frameUrl === url && needsStill;

		function releasePendingUrl() {
			if (!pendingObjectUrl) return;
			URL.revokeObjectURL(pendingObjectUrl);
			pendingObjectUrl = undefined;
		}

		async function loadStill(layer: HTMLDivElement) {
			try {
				const blob = await frameCache.select(url, neighbors);
				if (alreadyDisplayed || !isCurrent()) return;
				const image = new Image();
				image.alt = `Indexed video frame ${position + 1}`;
				image.className = 'size-full object-contain';
				pendingObjectUrl = URL.createObjectURL(blob);
				image.src = pendingObjectUrl;
				await image.decode();
				if (!isCurrent()) return;

				// Swap only once the next frame is ready to paint.
				layer.replaceChildren(image);
				if (displayedObjectUrl) URL.revokeObjectURL(displayedObjectUrl);
				displayedObjectUrl = pendingObjectUrl;
				pendingObjectUrl = undefined;
				loadedFrame = url;
				holdPreviewFrame = false;
			} catch {
				if (!alreadyDisplayed && isCurrent()) {
					frameCache.forget(url);
					failedFrame = url;
				}
			} finally {
				clearTimeout(timer);
				releasePendingUrl();
				if (!stale) loadingFrame = false;
			}
		}

		void loadStill(layer);
		return () => {
			stale = true;
			clearTimeout(timer);
			releasePendingUrl();
		};
	});

	export function seek(index: number) {
		preview?.pause();
		frame = Math.min(count - 1, Math.max(0, index));
		playing = false;
		previewAfterPause = false;
	}

	function syncFrame(time: number) {
		if (manifest?.frames.length) frame = framePositionAtTime(manifest.frames, time);
	}

	$effect(() => {
		const element = preview;
		if (!element || !playing || !element.requestVideoFrameCallback) return;
		let callback = 0;
		const update: VideoFrameRequestCallback = (_, metadata) => {
			if (element.paused) return;
			syncFrame(metadata.mediaTime);
			callback = element.requestVideoFrameCallback(update);
		};
		callback = element.requestVideoFrameCallback(update);
		return () => element.cancelVideoFrameCallback(callback);
	});

	async function togglePlayback() {
		const element = preview;
		if (!element) return;
		if (!element.paused) {
			element.pause();
			return;
		}
		playError = '';
		try {
			if (current && manifest) {
				element.currentTime = frame === count - 1 && element.ended ? manifest.frames[0].time : current.time;
			}
			await element.play();
		} catch (error) {
			if (!previewUnavailable && !(error instanceof DOMException && error.name === 'AbortError')) {
				playError = 'Couldn’t start preview playback.';
			}
		}
	}

	function playbackError() {
		playing = false;
		previewUnavailable = true;
		playError = 'Preview playback is unavailable. You can still inspect indexed frames.';
	}

	function retryFrame() {
		frameRetry += 1;
	}
</script>

<section aria-label="Video player" class="overflow-hidden rounded-xl border bg-card shadow-xs">
	<div class="grid place-items-center bg-slate-950">
		<div class="relative w-full overflow-hidden" style:aspect-ratio={`${width} / ${height}`}>
			<video
				bind:this={preview}
				src={`${mediaUrl}/preview`}
				preload="metadata"
				playsinline
				{muted}
				class="absolute inset-0 size-full object-contain"
				style:visibility={showPreview ? 'visible' : 'hidden'}
				onplay={(event) => {
					if (event.currentTarget.paused) return;
					playing = true;
					previewAfterPause = true;
					holdPreviewFrame = true;
				}}
				onpause={(event) => {
					if (event.currentTarget.paused) playing = false;
				}}
				onended={() => {
					playing = false;
					if (manifest) frame = count - 1;
				}}
				ontimeupdate={(event) => {
					const element = event.currentTarget;
					if (playing && !element.requestVideoFrameCallback) syncFrame(element.currentTime);
				}}
				onerror={playbackError}
			></video>
			<div bind:this={stillLayer} class="absolute inset-0" style:visibility={showPreview ? 'hidden' : 'visible'}></div>
			{#if showBoxes}
				{#each boxes as box, index (`${frame}:${index}`)}
					{@const [left, top, right, bottom] = box.xyxy}
					<div
						aria-hidden="true"
						class="pointer-events-none absolute border-2"
						style:left={`${left * 100}%`}
						style:top={`${top * 100}%`}
						style:width={`${(right - left) * 100}%`}
						style:height={`${(bottom - top) * 100}%`}
						style:border-color={classColor(box.class_id)}
					>
						<span class="absolute -left-0.5 -top-0.5 max-w-[min(13rem,80vw)] overflow-hidden text-ellipsis whitespace-nowrap px-1 text-[0.66rem] font-semibold text-slate-950" style:background={classColor(box.class_id)}>
							{box.label} {Math.round(box.confidence * 100)}%
						</span>
					</div>
				{/each}
			{/if}
		</div>
	</div>
	<div class="flex flex-wrap items-center gap-2 px-3 py-3 sm:px-4">
		<Button size="sm" class="min-w-16" disabled={previewUnavailable} onclick={togglePlayback}>{playing ? 'Pause' : 'Play'}</Button>
		<Button variant="outline" size="icon-sm" aria-label="Previous frame" disabled={frame <= 0} onclick={() => seek(frame - 1)}>←</Button>
		<Button variant="outline" size="icon-sm" aria-label="Next frame" disabled={frame >= count - 1} onclick={() => seek(frame + 1)}>→</Button>
		<span class="flex size-4 shrink-0 items-center justify-center text-muted-foreground" role="status">
			{#if loadingFrame && needsStill}
				<LoaderCircle class="size-3.5 motion-safe:animate-spin" aria-hidden="true" />
				<span class="sr-only">Loading frame {frame + 1}…</span>
			{/if}
		</span>
		<input
			type="range"
			min={0}
			max={count - 1}
			value={frame}
			disabled={count < 2}
			aria-label="Seek to frame"
			aria-valuetext={`Frame ${frame + 1} of ${count}`}
			class="min-w-24 flex-1 accent-primary dark:accent-sidebar-primary"
			oninput={(event) => seek(event.currentTarget.valueAsNumber)}
		/>
		<Button variant="ghost" size="sm" disabled={previewUnavailable} onclick={() => (muted = !muted)}>{muted ? 'Unmute' : 'Mute'}</Button>
	</div>
	<div class="flex flex-wrap items-center justify-between gap-2 border-t px-4 py-2 text-xs tabular-nums text-muted-foreground">
		<span>Frame {frame + 1} / {count}</span>
		{#if current}<span>{videoTimestamp(current.time)}</span>{/if}
	</div>
	{#if needsStill && failedFrame === frameUrl}
		<div class="flex items-center gap-2 border-t px-4 py-2 text-sm text-muted-foreground">
			<p role="status">Frame {frame + 1} is unavailable.</p>
			<Button variant="outline" size="sm" onclick={retryFrame}>Retry frame</Button>
		</div>
	{/if}
	{#if playError}<p role="status" class="border-t px-4 py-3 text-sm text-muted-foreground">{playError}</p>{/if}
</section>
