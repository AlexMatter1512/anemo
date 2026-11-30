<script lang="ts">
	import { tick } from 'svelte';
	import { api, clock, media, type Video } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { fishError, fishPath, type ExactFrame, type FishBuildDetail, type Timeline } from './fish-workflow.js';

	let { build, video }: { build: FishBuildDetail; video: Video } = $props();
	let timeline = $state.raw<Timeline | null>(null);
	let exact = $state.raw<{ frame: number; result: ExactFrame } | null>(null);
	let timelineError = $state('');
	let exactError = $state('');
	let imageFailedAt = $state(-1);
	let selected = $state(0);
	let inspector = $state<HTMLDivElement>();
	let count = $derived(video.frame_count ?? 0);
	let position = $derived(exact?.frame === selected ? exact.result : null);
	let boxes = $derived(position ? [...position.boxes, ...position.added_boxes] : []);
	let bars = $derived.by(() => {
		const source = timeline?.analysis?.motion?.points ?? [];
		const bucketSize = Math.max(1, Math.ceil(source.length / 72));
		const buckets: { magnitude: number; frame: number }[] = [];
		for (let cursor = 0; cursor < source.length; cursor += bucketSize) {
			const window = source.slice(cursor, cursor + bucketSize);
			const peak = window.reduce((max, point) => (point.smoothed ?? point.raw) > (max.smoothed ?? max.raw) ? point : max);
			buckets.push({ magnitude: peak.smoothed ?? peak.raw, frame: peak.frame });
		}
		const peak = Math.max(Number.EPSILON, ...buckets.map((item) => item.magnitude));
		return buckets.map((item) => ({ ...item, height: Math.max(3, item.magnitude / peak * 100) }));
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
					{#if position}<span class="fish-quiet">{position.sampled ? boxes.length + ' boxes' : 'Frame not sampled'}</span>{/if}
				</div>
				{#if exactError && !timelineError}<p class="fish-quiet" role="status">Frame annotations unavailable. {exactError}</p>{/if}
			</div>
		{/if}
		<div class="grid content-start gap-3">
			{#if bars.length}
				<div>
					<h3 class="mb-2 text-sm font-medium">Motion signal</h3>
					<div class="flex h-20 items-end gap-px overflow-hidden rounded-md border bg-muted px-1" role="img" aria-label="Motion intensity over the video">
						{#each bars as bar (bar.frame)}
							<span class="flex-1 bg-chart-2" style:height={bar.height + '%'}></span>
						{/each}
					</div>
				</div>
			{/if}
			{#if build.intervals?.length}
				<div>
					<h3 class="mb-2 text-sm font-medium">Ranked motion intervals</h3>
					<ul class="grid gap-2">
						{#each build.intervals as interval (interval.rank)}
							<li>
								<Button class="h-auto w-full justify-between whitespace-normal p-2 text-left" size="sm" variant="outline"
									onclick={() => seek(interval.peak_frame ?? interval.start_frame)}>
									<span>#{interval.rank} · {clock(interval.start)}–{clock(interval.end)}</span>
									<span class="fish-quiet">Frames {interval.start_frame + 1}–{interval.stop_frame}</span>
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
