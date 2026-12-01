<script lang="ts">
	import Minus from '@lucide/svelte/icons/minus';
	import Plus from '@lucide/svelte/icons/plus';
	import { classColor, type Frame, type Result } from '#lib/domain.js';
	import { detectionLanes, type DetectionLane } from '#lib/detection-timeline.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { framePositionAtTime, videoTimestamp } from './video-timing.js';

	let { results, frames, currentIndex, duration, classNames, select }: {
		results: Result[];
		frames?: Frame[];
		currentIndex: number;
		duration?: number;
		classNames?: string[];
		select: (position: number) => void;
	} = $props();

	let classVisibility = $state<Record<number, boolean>>({});
	let zoomLevel = $state(0);
	let zoomStart = $state(0);

	const maxZoom = 5;
	const plotWidth = 1000;
	const plotHeight = 16;
	const lanes = $derived(detectionLanes(results, frames, classNames));
	const observedLanes = $derived(lanes.some(({ spans }) => spans.length));
	const visibleLanes = $derived(lanes.filter(isVisible));
	const indexed = $derived(Boolean(frames?.length));
	const timeFrames = $derived(indexed && frames ? frames : results);
	const startTime = $derived(timeFrames[0]?.time ?? 0);
	const lastTime = $derived(timeFrames.at(-1)?.time ?? 0);
	const lastDuration = $derived(frames?.at(-1)?.duration || lastTime - (timeFrames.at(-2)?.time ?? lastTime));
	const endTime = $derived(Math.max(duration ?? 0, lastTime + Math.max(lastDuration, 0.000001)));
	const fullDuration = $derived(endTime - startTime);
	const currentPosition = $derived(indexed
		? clamp(currentIndex, 0, timeFrames.length - 1)
		: Math.max(0, results.findLastIndex(({ index }) => index <= currentIndex)));
	const currentTime = $derived(timeFrames[currentPosition]?.time ?? startTime);
	const span = $derived(fullDuration / 2 ** zoomLevel);
	const windowStart = $derived.by(() => {
		const anchor = clamp(zoomStart, startTime, endTime - span);
		if (currentPosition >= framePositionAtTime(timeFrames, anchor) && currentTime <= anchor + span) return anchor;
		const pages = Math.floor((currentTime - anchor) / span);
		return clamp(anchor + pages * span, startTime, endTime - span);
	});
	const windowEnd = $derived(windowStart + span);
	const playhead = $derived(100 * clamp((currentTime - windowStart) / span, 0, 1));
	const labels = $derived([windowStart, windowStart + span / 2, windowEnd]);

	function clamp(value: number, min: number, max: number) {
		return Math.min(Math.max(value, min), Math.max(min, max));
	}

	function isVisible(lane: DetectionLane) {
		return classVisibility[lane.classId] ?? lane.spans.length > 0;
	}

	function toggleClass(lane: DetectionLane) {
		classVisibility[lane.classId] = !isVisible(lane);
	}

	function zoom(next: number) {
		zoomLevel = clamp(next, 0, maxZoom);
		const nextSpan = fullDuration / 2 ** zoomLevel;
		zoomStart = clamp(currentTime - nextSpan / 2, startTime, endTime - nextSpan);
	}

	function drawLane(lane: DetectionLane) {
		return (canvas: HTMLCanvasElement) => {
			$effect(() => {
				const context = canvas.getContext('2d');
				if (!context) return;
				const start = windowStart;
				const end = windowEnd;
				context.clearRect(0, 0, plotWidth, plotHeight);
				context.fillStyle = classColor(lane.classId);
				for (const interval of lane.spans) {
					if (interval.endTime <= start && interval.startTime < start) continue;
					if (interval.startTime >= end) break;
					const x = (Math.max(interval.startTime, start) - start) / span * plotWidth;
					const right = (Math.min(interval.endTime, end) - start) / span * plotWidth;
					context.fillRect(x, 0, Math.max(2, right - x), plotHeight);
				}
			});
		};
	}

	function seekPosition(position: number) {
		const next = clamp(position, 0, timeFrames.length - 1);
		const target = timeFrames[next];
		if (target) select(indexed ? next : target.index);
	}

	function seekAt(event: MouseEvent & { currentTarget: HTMLDivElement }) {
		const { left, width } = event.currentTarget.getBoundingClientRect();
		const fraction = width > 0 ? clamp((event.clientX - left) / width, 0, 1) : 0;
		const time = windowStart + fraction * span;
		seekPosition(framePositionAtTime(timeFrames, time));
	}

	function seekWithKeys(event: KeyboardEvent) {
		let position = currentPosition;
		switch (event.key) {
			case 'ArrowLeft':
			case 'ArrowDown': position -= 1; break;
			case 'ArrowRight':
			case 'ArrowUp': position += 1; break;
			case 'Home': position = 0; break;
			case 'End': position = timeFrames.length - 1; break;
			default: return;
		}
		event.preventDefault();
		seekPosition(position);
	}
</script>

<Card.Root class="min-w-0 gap-4 py-4">
	<Card.Header class="gap-3 px-4 sm:px-5">
		<div class="flex flex-wrap items-center justify-between gap-2">
			<Card.Title><h2>Detection timeline</h2></Card.Title>
			<div class="flex items-center gap-1.5" role="group" aria-label="Timeline zoom">
				<span class="mr-0.5 text-xs text-muted-foreground" aria-hidden="true">Zoom</span>
				<Button size="icon-xs" variant="outline" aria-label="Zoom out" title="Zoom out" disabled={!zoomLevel} onclick={() => zoom(zoomLevel - 1)}><Minus aria-hidden="true" /></Button>
				<Button size="icon-xs" variant="outline" aria-label="Zoom in" title="Zoom in" disabled={zoomLevel >= maxZoom || timeFrames.length < 2} onclick={() => zoom(zoomLevel + 1)}><Plus aria-hidden="true" /></Button>
				<Button size="xs" variant="outline" disabled={!zoomLevel} onclick={() => zoom(0)}>Full video</Button>
			</div>
		</div>
		{#if lanes.length}
			<div class="flex flex-wrap items-center gap-1.5" role="group" aria-label="Show detection classes">
				<span class="mr-0.5 text-xs font-medium text-muted-foreground" aria-hidden="true">Show</span>
				{#each lanes as lane (lane.classId)}
					<Button
						size="xs"
						variant="outline"
						aria-pressed={isVisible(lane)}
						class="max-w-full gap-1.5 aria-pressed:border-(--class-color) aria-pressed:bg-(--class-color)/20"
						style={`--class-color: ${classColor(lane.classId)}`}
						title={lane.label}
						onclick={() => toggleClass(lane)}
					>
						<i class="size-2 shrink-0 rounded-full bg-(--class-color)" aria-hidden="true"></i>
						<span class="truncate">{lane.label}</span>
					</Button>
				{/each}
			</div>
		{/if}
	</Card.Header>
	<Card.Content class="min-w-0 px-4 sm:px-5">
		{#if !visibleLanes.length}
			<p class="text-sm text-muted-foreground">
				{observedLanes ? 'Select a class to show it on the timeline.' : 'No classes were detected in this analysis.'}
			</p>
		{:else}
			<div class="timeline-grid">
				<div class="min-w-0 pr-2" aria-hidden="true">
					{#each visibleLanes as lane (lane.classId)}
						<div class="flex h-8 items-center gap-1.5 text-xs font-medium">
							<i class="size-2 shrink-0 rounded-full" style:background={classColor(lane.classId)}></i>
							<span class="truncate" title={lane.label}>{lane.label}</span>
						</div>
					{/each}
				</div>
				<div class="min-w-0">
					<div
						class="relative cursor-crosshair rounded-sm bg-muted/35 outline-none focus-visible:ring-2 focus-visible:ring-ring"
						role="slider"
						tabindex={timeFrames.length ? 0 : -1}
						aria-label="Detection timeline position"
						aria-disabled={!timeFrames.length}
						aria-valuemin={0}
						aria-valuemax={Math.max(0, timeFrames.length - 1)}
						aria-valuenow={currentPosition}
						aria-valuetext={`Frame ${currentIndex + 1} at ${videoTimestamp(currentTime)}`}
						onclick={seekAt}
						onkeydown={seekWithKeys}
					>
						<div class="pointer-events-none absolute inset-y-0 inset-x-0 border-x border-border/70" aria-hidden="true"></div>
						<div class="pointer-events-none absolute inset-y-0 left-1/2 border-l border-dashed border-border/90" aria-hidden="true"></div>
						{#each visibleLanes as lane (lane.classId)}
							<div class="relative h-8 border-b border-border/60" aria-hidden="true">
								<canvas {@attach drawLane(lane)} width={plotWidth} height={plotHeight} class="pointer-events-none absolute inset-x-0 top-[7px] h-4 w-full"></canvas>
							</div>
						{/each}
						{#if timeFrames.length}
							<div class="pointer-events-none absolute inset-y-0 border-l-2 border-foreground/80" style:left={`${playhead}%`} aria-hidden="true"></div>
						{/if}
					</div>
					<div class="mt-1 flex justify-between text-[0.7rem] tabular-nums text-muted-foreground" aria-hidden="true">
						{#each labels as time, index (index)}<span>{videoTimestamp(time)}</span>{/each}
					</div>
				</div>
			</div>
		{/if}
	</Card.Content>
</Card.Root>

<style>
	.timeline-grid {
		display: grid;
		grid-template-columns: clamp(4.5rem, 24%, 9rem) minmax(0, 1fr);
	}
</style>
