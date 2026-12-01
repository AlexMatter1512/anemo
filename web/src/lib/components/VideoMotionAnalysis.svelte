<script lang="ts">
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { Progress } from '#lib/components/ui/progress/index.js';
	import { api, errorText, isActive, type Job, type Manifest, type Video } from '#lib/domain.js';
	import type { MotionInterval, MotionSignal } from './fish-workflow.js';
	import FishMotionChart from './FishMotionChart.svelte';
	import JobWorkerMessage from './JobWorkerMessage.svelte';
	import { framePositionAtTime, videoTimestamp } from './video-timing.js';

	type Analysis = {
		motion: MotionSignal;
		intervals: MotionInterval[];
		interval_count: number;
		frame_count: number;
		duration: number;
	};

	let { video, jobs, manifest, selected, seek, refresh }: {
		video: Video;
		jobs: Job[];
		manifest: Manifest | null;
		selected: number;
		seek: (frame: number) => void;
		refresh: () => Promise<void>;
	} = $props();

	const endpoint = $derived(`/videos/${encodeURIComponent(video.id)}/motion`);
	const runs = $derived(jobs.filter((job) => job.video_id === video.id && job.kind === 'video_motion'));
	const active = $derived(runs.find(isActive));
	const latest = $derived(runs[0]);
	const completedId = $derived(jobs.find((job) => job.video_id === video.id && job.status === 'completed'
		&& (job.kind === 'video_motion' || job.kind === 'fish_motion'))?.id);
	let analysis = $state.raw<Analysis | null>(null);
	let loading = $state(false);
	let submitting = $state(false);
	let loadError = $state('');
	let runError = $state('');
	let retry = $state(0);

	$effect(() => {
		void retry;
		const path = endpoint;
		if (!completedId && !video.has_motion_analysis) {
			analysis = null;
			loading = false;
			loadError = '';
			return;
		}
		const request = new AbortController();
		loading = true;
		loadError = '';
		void api<{ analysis: Analysis | null }>(path, 'GET', undefined, request.signal)
			.then((result) => {
				if (!request.signal.aborted) analysis = result.analysis;
			})
			.catch((error: unknown) => {
				if (!request.signal.aborted) loadError = `Couldn’t load motion analysis. ${errorText(error)}`;
			})
			.finally(() => {
				if (!request.signal.aborted) loading = false;
			});
		return () => request.abort();
	});

	async function runMotion() {
		if (active || submitting) return;
		submitting = true;
		runError = '';
		try {
			await api<Job>(endpoint, 'POST');
			await refresh();
		} catch (error) {
			runError = errorText(error);
		} finally {
			submitting = false;
		}
	}

	function seekTime(time: number) {
		if (manifest?.frames.length) {
			seek(framePositionAtTime(manifest.frames, time));
		} else if (analysis?.motion.points.length) {
			const points = analysis.motion.points;
			seek(points[framePositionAtTime(points, time)].frame);
		}
	}
</script>

<Card.Root class="gap-4 py-4">
	<Card.Header class="px-4 sm:px-5">
		<Card.Title><h2>Motion analysis</h2></Card.Title>
		<Card.Action>
			<Button variant="outline" size="sm" disabled={Boolean(active) || submitting} onclick={runMotion}>
				{analysis ? 'Run again' : 'Run motion analysis'}
			</Button>
		</Card.Action>
	</Card.Header>
	<Card.Content class="grid min-w-0 gap-3 px-4 text-sm sm:px-5">
		{#if active}
			<JobWorkerMessage job={active} />
			<Progress max={1} value={active.progress} aria-label="Motion analysis progress" />
		{/if}
		{#if runError || latest?.status === 'failed'}
			<p role="alert" class="text-destructive">{runError || latest?.error || 'Motion analysis failed.'}</p>
		{/if}
		{#if loading && !analysis}<p role="status" class="text-muted-foreground">Loading saved motion analysis…</p>{/if}
		{#if loadError}
			<p role="alert" class="text-destructive">{loadError}</p>
			<Button variant="outline" size="sm" class="w-fit" onclick={() => (retry += 1)}>Retry results</Button>
		{/if}
		{#if analysis}
			<FishMotionChart motion={analysis.motion} intervals={analysis.intervals} count={analysis.frame_count}
				duration={analysis.duration} {selected} frameTime={manifest?.frames[selected]?.time} {seek} {seekTime} />
			{#if analysis.interval_count}
				<div class="flex flex-wrap gap-2" aria-label="Highest ranked motion intervals">
					{#each analysis.intervals.slice(0, 5) as interval (interval.rank)}
						<Button variant="outline" size="xs" onclick={() => seek(interval.peak_frame ?? interval.start_frame)}>
							Interval {interval.rank} · {videoTimestamp(interval.peak_time ?? interval.start)}
						</Button>
					{/each}
				</div>
			{:else}
				<p class="text-muted-foreground">No ranked motion intervals found.</p>
			{/if}
		{/if}
	</Card.Content>
</Card.Root>
