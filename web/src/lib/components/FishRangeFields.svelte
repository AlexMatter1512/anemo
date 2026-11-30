<script lang="ts">
	import { clock } from '#lib/domain.js';
	import type { FishRange, MotionInterval } from './fish-workflow.js';

	let { range, intervals, frameCount, onRange }: {
		range: FishRange;
		intervals: MotionInterval[];
		frameCount: number;
		onRange: (next: FishRange) => void;
	} = $props();

	function changeScope(event: Event) {
		const scope = (event.currentTarget as HTMLSelectElement).value;
		if (scope === 'ranked' && intervals[0]) onRange({ scope, rank: intervals[0].rank });
		else if (scope === 'range') onRange({ scope, start_frame: 0, end_frame: frameCount - 1 });
		else onRange({ scope: 'full' });
	}
</script>

<div class="grid gap-3 sm:grid-cols-2">
	<label class="grid gap-1.5 text-sm font-medium">
		Video range
		<select class="fish-field" value={range.scope} onchange={changeScope}>
			<option value="full">Entire video</option>
			{#if intervals.length}<option value="ranked">Ranked motion interval</option>{/if}
			<option value="range">Custom frame range</option>
		</select>
	</label>
	{#if range.scope === 'ranked'}
		<label class="grid gap-1.5 text-sm font-medium">
			Motion interval
			<select class="fish-field" value={range.rank} onchange={(event) => onRange({ scope: 'ranked', rank: Number(event.currentTarget.value) })}>
				{#each intervals as interval (interval.rank)}
					<option value={interval.rank}>#{interval.rank} · {clock(interval.start)}–{clock(interval.end)} · frames {interval.start_frame + 1}–{interval.stop_frame}</option>
				{/each}
			</select>
		</label>
	{:else if range.scope === 'range'}
		<div class="grid grid-cols-2 gap-3">
			<label class="grid gap-1.5 text-sm font-medium">
				Start frame
				<input class="fish-field" type="number" min="1" max={frameCount} required
					value={range.start_frame + 1} onchange={(event) => {
						if (range.scope === 'range') onRange({ ...range, start_frame: event.currentTarget.valueAsNumber - 1 });
					}} />
			</label>
			<label class="grid gap-1.5 text-sm font-medium">
				End frame
				<input class="fish-field" type="number" min="1" max={frameCount} required
					value={range.end_frame + 1} onchange={(event) => {
						if (range.scope === 'range') onRange({ ...range, end_frame: event.currentTarget.valueAsNumber - 1 });
					}} />
			</label>
		</div>
	{/if}
</div>
