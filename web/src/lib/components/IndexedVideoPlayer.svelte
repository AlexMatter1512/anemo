<script lang="ts">
	import { classColor, media, type Box, type Manifest, type Video } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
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
	let playError = $state('');
	let loadedFrame = $state<number>();
	let failedFrame = $state<number>();
	let frameRetry = $state(0);

	const mediaUrl = $derived(media(video.id));
	const count = $derived(Math.max(1, manifest?.frames.length ?? video.frame_count ?? 1));
	const current = $derived(manifest?.frames[frame]);
	const width = $derived(manifest?.width || video.width || 16);
	const height = $derived(manifest?.height || video.height || 9);
	const showPreview = $derived(!previewUnavailable && (playing || (!manifest && previewAfterPause)));
	const showBoxes = $derived(showPreview ? Boolean(manifest) && playing : loadedFrame === frame);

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
		failedFrame = undefined;
		loadedFrame = undefined;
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
				onplay={() => {
					playing = true;
					previewAfterPause = true;
					loadedFrame = undefined;
				}}
				onpause={() => (playing = false)}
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
			{#if !showPreview}
				{#key `${frame}-${frameRetry}`}
					{@const imageIndex = current?.index ?? frame}
					<img
						src={`${mediaUrl}/frames/${imageIndex}`}
						alt={`Indexed video frame ${frame + 1}`}
						class="absolute inset-0 size-full object-contain"
						style:visibility={loadedFrame === frame ? 'visible' : 'hidden'}
						onload={() => {
							failedFrame = undefined;
							loadedFrame = frame;
						}}
						onerror={() => {
							loadedFrame = undefined;
							failedFrame = frame;
						}}
					/>
				{/key}
				{#if loadedFrame !== frame}
					<div class="absolute inset-0 grid place-items-center p-4 text-center text-sm text-slate-200">
						{#if failedFrame === frame}
							<div>
								<p role="status">Frame {frame + 1} is unavailable.</p>
								<Button variant="outline" size="sm" class="mt-2 text-foreground" onclick={retryFrame}>Retry frame</Button>
							</div>
						{:else}
							<span role="status">Loading frame {frame + 1}…</span>
						{/if}
					</div>
				{/if}
			{/if}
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
	{#if playError}<p role="status" class="border-t px-4 py-3 text-sm text-muted-foreground">{playError}</p>{/if}
</section>
