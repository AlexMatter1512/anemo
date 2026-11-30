<script lang="ts">
	import { type Result } from '#lib/domain.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { framePositionAtTime, videoTimestamp } from './video-timing.js';

	let { results, current, select }: {
		results: Result[];
		current: Result | undefined;
		select: (frame: number) => void;
	} = $props();

	const width = 1000;
	const height = 120;
	const maxTime = $derived(results.at(-1)?.time ?? 0);
	const position = $derived(current && maxTime > 0 ? (current.time / maxTime) * 100 : 0);

	function draw(canvas: HTMLCanvasElement) {
		$effect(() => {
			const ctx = canvas.getContext('2d');
			if (!ctx) return;
			const palette = getComputedStyle(canvas);
			const points = new Map<number, { total: number; distinct: number }>();
			let maxCount = 1;
			for (const result of results) {
				const x = maxTime > 0 ? Math.floor((result.time / maxTime) * (width - 1)) : 0;
				const previous = points.get(x);
				points.set(x, {
					total: Math.max(result.total, previous?.total ?? 0),
					distinct: Math.max(result.distinct, previous?.distinct ?? 0)
				});
				maxCount = Math.max(maxCount, result.total);
			}
			ctx.clearRect(0, 0, width, height);
			ctx.strokeStyle = palette.getPropertyValue('--chart-2');
			ctx.globalAlpha = 0.25;
			ctx.lineWidth = 1;
			ctx.setLineDash([4, 5]);
			for (const y of [8, 60, 112]) {
				ctx.beginPath();
				ctx.moveTo(0, y);
				ctx.lineTo(width, y);
				ctx.stroke();
			}
			ctx.globalAlpha = 1;
			ctx.setLineDash([]);
			ctx.lineWidth = 3;
			for (const [metric, color] of [['total', '--chart-2'], ['distinct', '--chart-4']] as const) {
				ctx.beginPath();
				for (const [x, point] of points) {
					const y = 112 - (point[metric] / maxCount) * 104;
					if (points.size === 1) ctx.arc(Math.max(x, 3), y, 3, 0, Math.PI * 2);
					else ctx.lineTo(x, y);
				}
				ctx.strokeStyle = palette.getPropertyValue(color);
				ctx.stroke();
			}
		});
	}

	function selectAt(event: MouseEvent & { currentTarget: HTMLButtonElement }) {
		if (!results.length) return;
		const target = event.currentTarget.getBoundingClientRect();
		const time = event.detail === 0 ? current?.time ?? 0 : (event.clientX - target.left) / target.width * maxTime;
		select(results[framePositionAtTime(results, time)].index);
	}
</script>

<Card.Root class="gap-4 py-4">
	<Card.Header class="gap-2 px-4 sm:px-5">
		<Card.Title><h2>Detection timeline</h2></Card.Title>
		<div class="flex flex-wrap gap-4 text-xs text-muted-foreground" aria-label="Timeline legend">
			<span class="inline-flex items-center gap-1.5"><i class="h-0.5 w-3 bg-chart-2" aria-hidden="true"></i> Objects</span>
			<span class="inline-flex items-center gap-1.5"><i class="h-0.5 w-3 bg-chart-4" aria-hidden="true"></i> Classes</span>
		</div>
	</Card.Header>
	<Card.Content class="px-4 sm:px-5">
		<button
			type="button"
			class="relative block w-full cursor-crosshair rounded border-0 focus-visible:ring-2 focus-visible:ring-ring"
			aria-label="Seek using the detection timeline. Use the frame slider for keyboard navigation."
			onclick={selectAt}
		>
			<canvas {@attach draw} {width} {height} class="block h-24 w-full sm:h-28" aria-hidden="true"></canvas>
			{#if current}<span class="pointer-events-none absolute inset-y-0 border-l-2 border-foreground/60" style:left={`${position}%`} aria-hidden="true"></span>{/if}
		</button>
		<div class="flex justify-between text-xs tabular-nums text-muted-foreground">
			<span>0:00.000</span><span>{videoTimestamp(maxTime)}</span>
		</div>
	</Card.Content>
</Card.Root>
