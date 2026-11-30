<script lang="ts">
	import { tick } from 'svelte';
	import { api, media, type Manifest, type Video } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { fishError, fishPath, type ExactFrame, type FishBuildDetail, type Timeline, type TimelineFrame } from './fish-workflow.js';
	import FishEvidenceBrowser from './FishEvidenceBrowser.svelte';
	import FishMotionChart from './FishMotionChart.svelte';
	import { framePositionAtTime, videoTimestamp } from './video-timing.js';

	let { build, video }: { build: FishBuildDetail; video: Video } = $props();
	let timeline = $state.raw<Timeline | null>(null);
	let exact = $state.raw<{ frame: number; result: ExactFrame } | null>(null);
	let manifest = $state.raw<Manifest | null>(null);
	let timelineError = $state('');
	let exactError = $state('');
	let manifestError = $state(false);
	let imageFailedAt = $state(-1);
	let selected = $state(0);
	let inspector = $state<HTMLDivElement>();
	const percent = new Intl.NumberFormat(undefined, { style: 'percent', maximumFractionDigits: 1 });
	let count = $derived(video.frame_count ?? 0);
	let position = $derived(exact?.frame === selected ? exact.result : null);
	let analysis = $derived(timeline?.analysis);
	let samples = $derived(analysis?.samples ?? []);
	let additions = $derived(analysis?.added_frames ?? []);
	let sample = $derived(samples.find((item) => item.frame === selected));
	let addition = $derived(additions.find((item) => item.frame === selected));
	let added = $derived(position?.added_boxes ?? addition?.boxes ?? []);
	let detections = $derived(position?.sampled ? position.boxes : sample?.boxes ?? position?.boxes ?? []);
	let boxes = $derived([...detections, ...added]);
	let detectionCount = $derived(position?.sampled ? position.count ?? detections.length : sample?.count);
	let peakScore = $derived(sample?.peak_score ?? position?.peak_score);
	let chosen = $derived.by(() => {
		const frames = new Map<number, TimelineFrame>();
		if (build.tracks.length) {
			for (const track of build.tracks) {
				for (const crop of track.candidates) {
					if (track.selected.includes(crop.id)) frames.set(crop.frame, crop);
				}
			}
		} else {
			for (const crop of analysis?.chosen ?? []) frames.set(crop.frame, crop);
		}
		return [...frames.values()];
	});
	let chosenFrame = $derived(chosen.find((crop) => crop.frame === selected));
	let excluded = $derived(position?.excluded ?? sample?.excluded);
	let motion = $derived(analysis?.motion);
	let hasMotion = $derived(Boolean(motion?.points.length));
	let intervals = $derived(analysis?.intervals ?? build.intervals ?? []);
	let frameTime = $derived(manifest?.frames[selected]?.time ?? position?.time ?? sample?.time ??
		chosenFrame?.time ?? addition?.time ?? motion?.points.find((point) => point.frame === selected)?.time);

	$effect(() => {
		if (!hasMotion || !count) return;
		const path = '/videos/' + encodeURIComponent(video.id) + '/manifest';
		const controller = new AbortController();
		manifest = null;
		manifestError = false;
		void api<Manifest>(path, 'GET', undefined, controller.signal)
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
		void build.revision;
		const path = fishPath(build.id) + '/timeline';
		const controller = new AbortController();
		void api<Timeline>(path, 'GET', undefined, controller.signal)
			.then((value) => {
				if (controller.signal.aborted) return;
				timeline = value;
				timelineError = '';
			})
			.catch((reason) => {
				if (!controller.signal.aborted) timelineError = fishError(reason);
			});
		return () => controller.abort();
	});

	$effect(() => {
		void build.revision;
		const frame = selected;
		const path = fishPath(build.id) + '/timeline/frames/' + frame;
		if (!count) return;
		const controller = new AbortController();
		void api<ExactFrame>(path, 'GET', undefined, controller.signal)
			.then((result) => {
				if (controller.signal.aborted) return;
				exact = { frame, result };
				exactError = '';
			})
			.catch((reason) => {
				if (controller.signal.aborted) return;
				exact = null;
				exactError = fishError(reason);
			});
		return () => controller.abort();
	});

	function seek(value: number) {
		if (Number.isFinite(value)) selected = Math.min(Math.max(0, Math.round(value)), Math.max(0, count - 1));
	}

	function seekTime(time: number) {
		if (manifest?.frames.length) {
			seek(manifest.frames[framePositionAtTime(manifest.frames, time)].index);
			return;
		}
		const points = motion?.points;
		if (!points?.length) return;
		const previous = framePositionAtTime(points, time);
		const next = points[previous + 1];
		seek(next && next.time - time < time - points[previous].time ? next.frame : points[previous].frame);
	}

	export async function revealFrame(frame: number) {
		seek(frame);
		await tick();
		inspector?.focus({ preventScroll: true });
		inspector?.scrollIntoView({ block: 'center' });
	}
</script>

<section class="fish-panel grid gap-4">
	<div class="flex flex-wrap items-start justify-between gap-2">
		<div>
			<h2 class="font-semibold">Timeline</h2>
			{#if timeline?.analysis}
				<p class="fish-quiet mt-1">{timeline.analysis.sampled_frames} sampled frames · {timeline.analysis.detection_count} detections · {timeline.analysis.track_count} tracks</p>
			{:else if timeline?.availability === 'legacy'}
				<p class="fish-quiet mt-1">This draft has no recorded timeline.</p>
			{/if}
		</div>
		{#if count}<span class="fish-quiet shrink-0 tabular-nums">Frame {selected + 1} of {count}</span>{/if}
	</div>
	{#if timelineError}<p class="fish-quiet" role="status">Motion timeline unavailable. {timelineError}</p>{/if}

	<div class="grid gap-4 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
		{#if count}
			<div bind:this={inspector} role="region" aria-label={'Timeline frame ' + (selected + 1)} tabindex="-1"
				class="grid content-start gap-2 rounded-lg focus-visible:ring-2 focus-visible:ring-ring">
				{#key selected}
					<div class="relative overflow-hidden rounded-lg border bg-slate-950">
						{#if imageFailedAt === selected}
							<p class="p-5 text-sm text-slate-100" role="status">The indexed image for this frame is unavailable.</p>
						{:else}
							<img class="block w-full" src={media(video.id) + '/frames/' + selected} alt={'Indexed frame ' + (selected + 1)}
								onerror={() => (imageFailedAt = selected)} />
							{#if video.width && video.height}
								{#each boxes as box, index (box.track_id + ':' + index)}
									<span class="pointer-events-none absolute border-2 border-sky-300"
										style:left={(box.box[0] / video.width * 100) + '%'}
										style:top={(box.box[1] / video.height * 100) + '%'}
										style:width={((box.box[2] - box.box[0]) / video.width * 100) + '%'}
										style:height={((box.box[3] - box.box[1]) / video.height * 100) + '%'}>
										<span class="absolute bottom-full left-0 bg-sky-200 px-1 text-xs font-medium text-slate-900">{box.detector_label || 'Track ' + box.track_id}</span>
									</span>
								{/each}
							{/if}
						{/if}
					</div>
				{/key}
				<label class="grid gap-1 text-sm">
					Frame position
					<input type="range" min="0" max={count - 1} class="w-full accent-primary dark:accent-sidebar-primary" value={selected}
						oninput={(event) => seek(event.currentTarget.valueAsNumber)} />
				</label>
				<div class="flex flex-wrap items-center gap-2">
					<Button size="sm" variant="outline" disabled={selected === 0} onclick={() => seek(selected - 1)}>Previous frame</Button>
					<Button size="sm" variant="outline" disabled={selected >= count - 1} onclick={() => seek(selected + 1)}>Next frame</Button>
					{#if frameTime !== undefined}<span class="fish-quiet tabular-nums">{videoTimestamp(frameTime)}</span>{/if}
					{#if detectionCount !== undefined}
						<span class="fish-quiet">{detectionCount === 0 ? 'Sampled · no detections' : `${detectionCount} ${detectionCount === 1 ? 'box' : 'boxes'}`}</span>
					{:else if position}<span class="fish-quiet">Frame not sampled</span>{/if}
					{#if peakScore != null}<span class="fish-quiet">Peak score {percent.format(peakScore)}</span>{/if}
					{#if added.length}<span class="fish-quiet">{added.length} added with SAM</span>{/if}
				</div>
				{#if chosenFrame || excluded}
					<p class="fish-quiet">
						{#if chosenFrame}Chosen for species identification.{/if}
						{#if excluded}Excluded from the dataset.{/if}
					</p>
				{/if}
				{#if exactError && !timelineError}<p class="fish-quiet" role="status">Frame annotations unavailable. {exactError}</p>{/if}
				{#if samples.length || chosen.length || additions.length}
					<FishEvidenceBrowser {samples} {chosen} {additions} videoId={video.id} {selected} {seek}
						sampledTotal={analysis?.sampled_frames ?? samples.length} />
				{/if}
			</div>
		{/if}
		<div class="grid min-w-0 content-start gap-4">
			{#if motion?.points.length && count}
				<FishMotionChart {motion} {intervals} {count} {selected} {frameTime} {seek} {seekTime}
					duration={timeline?.analysis?.duration ?? video.duration ?? 0} />
				{#if manifestError}
					<p class="fish-quiet" role="status">Video timestamps are unavailable. The plot seeks to recorded motion samples.</p>
				{/if}
			{/if}
			{#if intervals.length}
				<div>
					<h3 class="mb-2 text-sm font-medium">Ranked motion intervals</h3>
					<ul class="grid gap-2">
						{#each intervals as interval (interval.rank)}
							<li>
								<Button class="h-auto w-full justify-between whitespace-normal p-2 text-left" size="sm" variant="outline"
									onclick={() => seek(interval.peak_frame ?? interval.start_frame)}>
									<span>#{interval.rank} · {videoTimestamp(interval.start)}–{videoTimestamp(interval.end)}</span>
									<span class="text-right text-xs text-muted-foreground">
										<span class="block">Frames {interval.start_frame + 1}–{interval.stop_frame}</span>
										{#if interval.selected}<span>Searched</span>
										{:else if interval.partial}<span>Partially searched</span>
										{:else if interval.selected === false}<span>Outside search</span>{/if}
									</span>
								</Button>
							</li>
						{/each}
					</ul>
				</div>
			{:else}
				<p class="fish-quiet">No motion intervals recorded.</p>
			{/if}
		</div>
	</div>
</section>
