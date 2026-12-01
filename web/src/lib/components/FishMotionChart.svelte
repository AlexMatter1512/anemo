<script lang="ts">
	import { mode } from 'mode-watcher';
	import { type MotionInterval, type MotionSignal } from './fish-workflow.js';
	import { videoTimestamp } from './video-timing.js';

	let { motion, intervals, count, selected, frameTime, duration, seek, seekTime,
		compact = false, completedDetectionId, frameBounds, timeBounds }: {
		motion: MotionSignal;
		intervals: MotionInterval[];
		count: number;
		selected: number;
		frameTime: number | undefined;
		duration: number;
		seek: (frame: number) => void;
		seekTime: (time: number) => void;
		compact?: boolean;
		completedDetectionId?: string;
		frameBounds?: { first: number; last: number };
		timeBounds?: { start: number; end: number };
	} = $props();

	const id = $props.id();
	const width = 1000;
	const height = 152;
	const padding = 8;
	const whole = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
	let showRaw = $state(false);
	let logScale = $state(false);

	// Each completed detection resets the display defaults. The checkboxes can override them.
	$effect(() => {
		void completedDetectionId;
		showRaw = false;
		logScale = false;
	});
	let totalTime = $derived(Math.max(duration, motion.points.at(-1)?.time ?? 0));
	let firstFrame = $derived(frameBounds?.first ?? 0);
	let lastFrame = $derived(frameBounds?.last ?? count - 1);
	let hasSmoothed = $derived(motion.points.some((point) => point.smoothed != null));
	let thresholds = $derived([
		{ name: 'Start', value: motion.start_threshold, color: '--destructive', dash: [8, 4], swatch: 'border-destructive border-dashed' },
		{ name: 'End', value: motion.end_threshold, color: '--chart-2', dash: [3, 5], swatch: 'border-chart-2 border-dotted' },
		{ name: 'Baseline', value: motion.baseline, color: '--muted-foreground', dash: [10, 4, 2, 4], swatch: 'border-muted-foreground border-dashed' }
	]);
	let maximum = $derived(motion.points.reduce(
		(peak, point) => Math.max(peak, showRaw ? point.raw : 0, point.smoothed ?? 0),
		Math.max(1, ...thresholds.map((row) => row.value ?? 0))
	));
	let scaledMaximum = $derived(logScale ? Math.log1p(maximum) : maximum);
	let ticks = $derived([1, 0.5, 0].map((fraction) => logScale
		? Math.expm1(scaledMaximum * fraction) : scaledMaximum * fraction));
	let marker = $derived(frameTime === undefined ? undefined : x(frameTime) / width * 100);

	function x(time: number) {
		return totalTime ? Math.max(0, Math.min(1, time / totalTime)) * width : 0;
	}

	function y(value: number) {
		return height - padding - (height - padding * 2) * (logScale ? Math.log1p(value) : value) / scaledMaximum;
	}

	function drawSignal(ctx: CanvasRenderingContext2D, metric: 'raw' | 'smoothed') {
		ctx.beginPath();
		let seen = 0;
		let previous = false;
		let px = 0;
		let py = 0;
		for (const point of motion.points) {
			const area = point[metric];
			if (area == null) {
				previous = false;
				continue;
			}
			px = x(point.time);
			py = y(area);
			if (previous) ctx.lineTo(px, py);
			else ctx.moveTo(px, py);
			previous = true;
			seen += 1;
		}
		if (seen === 1) {
			ctx.moveTo(px - 3, py);
			ctx.lineTo(px + 3, py);
		}
		ctx.stroke();
	}

	function draw(canvas: HTMLCanvasElement) {
		$effect(() => {
			const color = getComputedStyle(canvas);
			const dark = mode.current === 'dark';
			const ctx = canvas.getContext('2d');
			if (!ctx) return;
			const line = (at: number) => {
				ctx.beginPath();
				ctx.moveTo(0, at);
				ctx.lineTo(width, at);
				ctx.stroke();
			};
			ctx.clearRect(0, 0, width, height);
			for (const interval of intervals) {
				ctx.fillStyle = color.getPropertyValue(interval.selected || interval.partial ? '--chart-2' : '--muted-foreground');
				ctx.globalAlpha = interval.selected ? 0.23 : interval.partial ? 0.13 : 0.08;
				ctx.fillRect(x(interval.start), 0, Math.max(1, x(interval.end) - x(interval.start)), height);
			}
			ctx.globalAlpha = 1;
			ctx.lineWidth = 1;
			ctx.strokeStyle = color.getPropertyValue('--border');
			ctx.setLineDash([]);
			for (const tick of ticks) line(y(tick));

			if (showRaw) {
				ctx.globalAlpha = 0.65;
				ctx.strokeStyle = color.getPropertyValue('--muted-foreground');
				ctx.lineWidth = 2;
				drawSignal(ctx, 'raw');
			}
			if (hasSmoothed) {
				ctx.globalAlpha = 1;
				ctx.strokeStyle = color.getPropertyValue(dark ? '--chart-1' : '--chart-4');
				ctx.lineWidth = 3;
				drawSignal(ctx, 'smoothed');
			}
			ctx.globalAlpha = 0.9;
			ctx.lineWidth = 1.5;
			for (const threshold of thresholds) {
				if (threshold.value == null) continue;
				ctx.strokeStyle = color.getPropertyValue(threshold.color);
				ctx.setLineDash(threshold.dash);
				line(y(threshold.value));
			}
			if (timeBounds) {
				ctx.fillStyle = color.getPropertyValue('--background');
				ctx.globalAlpha = 0.68;
				const end = x(timeBounds.end);
				ctx.fillRect(0, 0, x(timeBounds.start), height);
				ctx.fillRect(end, 0, width - end, height);
			}
			ctx.globalAlpha = 1;
		});
	}

	function plotClick(event: MouseEvent & { currentTarget: HTMLDivElement }) {
		const bounds = event.currentTarget.getBoundingClientRect();
		const ratio = Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width));
		const time = ratio * totalTime;
		if (timeBounds && time <= timeBounds.start) seek(firstFrame);
		else if (timeBounds && time >= timeBounds.end) seek(lastFrame);
		else seekTime(time);
	}

	function plotKeys(event: KeyboardEvent) {
		const target = { ArrowLeft: selected - 1, ArrowDown: selected - 1, ArrowRight: selected + 1,
			ArrowUp: selected + 1, Home: firstFrame, End: lastFrame }[event.key];
		if (target === undefined) return;
		event.preventDefault();
		seek(Math.max(firstFrame, Math.min(lastFrame, target)));
	}
</script>

<section class="grid min-w-0 gap-2" aria-labelledby={id}>
	<div class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
		<h3 {id} class="text-sm font-medium">Motion signal <span class="font-normal text-muted-foreground">(px²)</span></h3>
		<fieldset class="flex gap-3 text-xs text-muted-foreground" aria-label="Motion display options">
			<label class="flex items-center gap-1.5">
				<input type="checkbox" bind:checked={showRaw} class="accent-primary dark:accent-sidebar-primary" /> Raw area
			</label>
			<label class="flex items-center gap-1.5">
				<input type="checkbox" bind:checked={logScale} class="accent-primary dark:accent-sidebar-primary" /> Log scale
			</label>
		</fieldset>
	</div>
	<div class="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-x-2 gap-y-1">
		<div class="flex flex-col justify-between py-1 text-right text-[10px] tabular-nums text-muted-foreground" aria-hidden="true">
			{#each ticks as tick (tick)}<span>{whole.format(tick)}</span>{/each}
		</div>
		<div role="slider" tabindex="0" aria-label="Motion timeline frame" aria-valuemin={firstFrame + 1} aria-valuemax={lastFrame + 1}
			aria-valuenow={selected + 1} aria-valuetext={`Frame ${selected + 1}${frameTime === undefined ? '' : ` at ${videoTimestamp(frameTime)}`}`}
			class="relative cursor-crosshair touch-pan-y overflow-hidden rounded-md border bg-background focus-visible:ring-2 focus-visible:ring-ring"
			onclick={plotClick} onkeydown={plotKeys}>
			<canvas {@attach draw} {width} {height} class={compact ? 'block h-20 w-full' : 'block h-36 w-full'} aria-hidden="true"></canvas>
			{#if marker !== undefined}
				<span class="pointer-events-none absolute inset-y-0 border-l-2 border-foreground"
					style:left={`clamp(0px, ${marker}%, calc(100% - 2px))`} aria-hidden="true"></span>
			{/if}
		</div>
		<div class="col-start-2 flex justify-between text-[10px] tabular-nums text-muted-foreground" aria-hidden="true">
			{#each [0, 0.5, 1] as fraction (fraction)}<span>{videoTimestamp(totalTime * fraction)}</span>{/each}
		</div>
	</div>
	<ul class="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground" aria-label="Motion plot legend">
		{#if showRaw}<li class="inline-flex items-center gap-1.5"><i class="h-0.5 w-3 bg-muted-foreground/65" aria-hidden="true"></i>Raw contour area</li>{/if}
		{#if hasSmoothed}<li class="inline-flex items-center gap-1.5"><i class="h-0.5 w-3 bg-chart-4 dark:bg-chart-1" aria-hidden="true"></i>Rolling median</li>{/if}
		{#if !compact}
			{#each thresholds as threshold (threshold.name)}
				{#if threshold.value != null}
					<li class="inline-flex items-center gap-1.5"><i class={'w-3 border-t-2 ' + threshold.swatch} aria-hidden="true"></i>{threshold.name} {whole.format(threshold.value)}</li>
				{/if}
			{/each}
		{/if}
		{#if intervals.length}
			<li class="inline-flex items-center gap-1.5"><i class="size-2.5 bg-muted-foreground/10" aria-hidden="true"></i>Ranked interval</li>
			{#if intervals.some((item) => item.selected)}<li class="inline-flex items-center gap-1.5"><i class="size-2.5 bg-chart-2/25" aria-hidden="true"></i>Searched</li>{/if}
			{#if intervals.some((item) => item.partial)}<li class="inline-flex items-center gap-1.5"><i class="size-2.5 bg-chart-2/15" aria-hidden="true"></i>Partially searched</li>{/if}
		{/if}
	</ul>
	{#if !compact && motion.quiet_start != null && motion.quiet_end != null}
		<p class="text-xs text-muted-foreground">Quiet baseline window · {videoTimestamp(motion.quiet_start)}–{videoTimestamp(motion.quiet_end)}</p>
	{/if}
</section>
