<script lang="ts">
	import ChevronLeft from '@lucide/svelte/icons/chevron-left';
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import { media } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Select from '#lib/components/ui/select/index.js';
	import { type DetectorSample, type TimelineFrame } from './fish-workflow.js';
	import { videoTimestamp } from './video-timing.js';

	let { samples, chosen, additions, sampledTotal, videoId, selected, seek }: {
		samples: DetectorSample[];
		chosen: TimelineFrame[];
		additions: TimelineFrame[];
		sampledTotal: number;
		videoId: string;
		selected: number;
		seek: (frame: number) => void;
	} = $props();

	const id = $props.id();
	const format = new Intl.NumberFormat();
	const tileCount = 5;
	let filter = $state('sampled');
	let sampled = $derived(ordered(samples));
	let groups = $derived([
		{ key: 'sampled', name: 'Sampled frames', frames: sampled },
		{ key: 'detections', name: 'With detections', frames: sampled.filter((frame) => frame.count > 0) },
		{ key: 'crops', name: 'Chosen crops', frames: ordered(chosen) },
		...(additions.length ? [{ key: 'added', name: 'Added with SAM', frames: ordered(additions) }] : [])
	]);
	let group = $derived(groups.find((item) => item.key === filter && item.frames.length) ??
		groups.find((item) => item.frames.length));
	let frames = $derived(group?.frames ?? []);
	let nextIndex = $derived(frames.findIndex((point) => point.frame >= selected));
	let match = $derived(frames[nextIndex]?.frame === selected);
	let previous = $derived(frames[(nextIndex < 0 ? frames.length : nextIndex) - 1]);
	let next = $derived(nextIndex < 0 ? undefined : frames[nextIndex + (match ? 1 : 0)]);
	let browseIndex = $derived(nextIndex < 0 ? Math.max(0, frames.length - 1) : nextIndex);
	let first = $derived(Math.max(0, Math.min(browseIndex - 2, frames.length - tileCount)));
	let strip = $derived(frames.slice(first, first + tileCount));

	function ordered<T extends TimelineFrame>(items: T[]) {
		return items.toSorted((a, b) => a.frame - b.frame);
	}

	function changeGroup(key: string) {
		const choice = groups.find((item) => item.key === key);
		if (!choice?.frames.length || group?.key === key) return;
		filter = key;
		seek(choice.frames[0].frame);
	}
</script>

{#if group}
	<section class="mt-1 grid min-w-0 gap-2 border-t pt-3" aria-labelledby={id}>
		<div class="flex flex-wrap items-center justify-between gap-2">
			<h3 {id} class="text-sm font-medium">Detection evidence</h3>
			<Select.Root type="single" value={group.key} onValueChange={changeGroup}>
				<Select.Trigger aria-label="Evidence type" size="sm">
					{group.name} ({format.format(group.frames.length)})
				</Select.Trigger>
				<Select.Content>
					{#each groups as item (item.key)}
						<Select.Item value={item.key} label={item.name} disabled={!item.frames.length}>
							{item.name} ({format.format(item.frames.length)})
						</Select.Item>
					{/each}
				</Select.Content>
			</Select.Root>
		</div>
		<div class="flex items-center gap-2">
			<Button size="icon-sm" variant="outline" aria-label="Previous evidence frame" disabled={!previous}
				onclick={() => previous && seek(previous.frame)}><ChevronLeft /></Button>
			<input type="range" min="0" max={frames.length - 1} value={browseIndex} disabled={frames.length < 2}
				class="w-full min-w-0 accent-primary dark:accent-sidebar-primary" aria-label="Browse evidence frames"
				aria-valuetext={`Frame ${frames[browseIndex].frame + 1} at ${videoTimestamp(frames[browseIndex].time)}`}
				oninput={(event) => seek(frames[event.currentTarget.valueAsNumber].frame)} />
			<Button size="icon-sm" variant="outline" aria-label="Next evidence frame" disabled={!next}
				onclick={() => next && seek(next.frame)}><ChevronRight /></Button>
		</div>
		<ul class="grid grid-cols-5 gap-1.5">
			{#each strip as point (point.frame)}
				<li class="min-w-0">
					<Button variant={point.frame === selected ? 'secondary' : 'outline'}
						class="grid h-auto w-full min-w-0 grid-cols-1 gap-1 p-1" aria-label={`Inspect evidence frame ${point.frame + 1}`}
						aria-current={point.frame === selected ? 'true' : undefined} onclick={() => seek(point.frame)}>
						<img class="block aspect-video w-full rounded-sm bg-muted object-cover" src={media(videoId) + '/frames/' + point.frame}
							alt="" loading="lazy" />
						<span class="truncate text-[10px] tabular-nums">#{format.format(point.frame + 1)}</span>
					</Button>
				</li>
			{/each}
		</ul>
		{#if sampledTotal > sampled.length}
			<p class="text-xs text-muted-foreground">
				Showing {format.format(sampled.length)} representative samples from {format.format(sampledTotal)} searched frames.
			</p>
		{/if}
	</section>
{/if}
