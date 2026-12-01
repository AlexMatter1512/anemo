<script lang="ts">
	import { untrack } from 'svelte';
	import {
		ApiError, api, classColor, clock, date, errorText, readable,
		type Detail, type Manifest, type Result, type Route, type Run, type Video
	} from '#lib/domain.js';
	import { Badge } from '#lib/components/ui/badge/index.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { Progress } from '#lib/components/ui/progress/index.js';
	import IndexedVideoPlayer from './IndexedVideoPlayer.svelte';
	import DetectionTimeline from './DetectionTimeline.svelte';
	import JobWorkerMessage from './JobWorkerMessage.svelte';
	import VideoMotionAnalysis from './VideoMotionAnalysis.svelte';
	import { resourceStatusClass } from './resource-ui.js';

	let { detail, video, citedFrame, refresh, href }: {
		detail: Detail;
		video: Video;
		citedFrame?: number;
		refresh: () => Promise<void>;
		href: (target: Partial<Route>) => string;
	} = $props();

	const modelGroups = [
		{ id: 'custom', name: 'Project models' },
		{ id: 'base', name: 'Base models' },
		{ id: 'detection', name: 'Specialized detectors' }
	] as const;
	const selectStyle = 'h-9 w-full rounded-md border bg-background px-2.5 text-sm focus-visible:outline-2 focus-visible:outline-ring dark:bg-input/30';

	let frame = $state(0);
	let player = $state<{ seek: (index: number) => void }>();
	let manifest = $state.raw<Manifest | null>(null);
	let manifestError = $state('');
	let manifestRetry = $state(0);
	let selectedRunId = $state('');
	let selectedModelId = $state('');
	let classScope = $state<Run['class_scope']>('dataset');
	let confidence = $state(0.25);
	let results = $state.raw<Result[]>([]);
	let resultsRunId = $state('');
	let resultsBusy = $state(false);
	let resultsError = $state('');
	let resultsRetry = $state(0);
	let analysisError = $state('');
	let submitting = $state(false);

	const videoId = $derived(video.id);
	const ready = $derived(video.status === 'ready');
	const videoName = $derived(video.name?.trim() ? video.name : 'Untitled video');
	const videoPath = $derived(`/videos/${encodeURIComponent(videoId)}`);
	const models = $derived(detail.models ?? []);
	const model = $derived(models.find((entry) => entry.id === selectedModelId) ?? models[0]);
	const runs = $derived((detail.runs ?? []).filter((run) => run.video_id === videoId).toSorted(
		(left, right) => (right.created_at ?? '').localeCompare(left.created_at ?? '')
	));
	const currentRun = $derived(runs.find((run) => run.id === selectedRunId) ?? runs[0]);
	const runClassNames = $derived(models.find((entry) => entry.id === currentRun?.model_id)?.classes ?? []);
	const runId = $derived(currentRun?.id);
	const runJob = $derived((detail.jobs ?? []).find((job) => job.id === runId));
	const importJob = $derived(detail.jobs.find((job) => job.id === video.job_id));
	const runStatus = $derived(runJob?.status ?? currentRun?.status);
	const resultsByFrame = $derived(new Map(results.map((result) => [result.index, result])));
	const current = $derived(resultsByFrame.get(manifest?.frames[frame]?.index ?? frame));
	const info = $derived([
		video.width && video.height ? `${video.width} × ${video.height}` : null,
		video.duration === null ? null : clock(video.duration),
		video.frame_count === null ? null : `${video.frame_count.toLocaleString()} frames`
	].filter(Boolean).join(' · '));

	$effect(() => {
		const target = citedFrame;
		if (!player || target === undefined) return;
		const position = manifest?.frames.findIndex(({ index }) => index === target) ?? target;
		if (position >= 0) untrack(() => player?.seek(position));
	});

	$effect(() => {
		const path = videoPath;
		void manifestRetry;
		if (!ready) return;
		const request = new AbortController();
		manifestError = '';
		void api<Manifest>(`${path}/manifest`, 'GET', undefined, request.signal)
			.then((next) => {
				if (request.signal.aborted) return;
				if (!Array.isArray(next.frames) || next.frames.length === 0) throw new Error('The video has no indexed timestamps.');
				manifest = next;
				frame = Math.min(next.frames.length - 1, frame);
			})
			.catch((error: unknown) => {
				if (request.signal.aborted) return;
				manifest = null;
				manifestError = error instanceof ApiError && error.status === 404
					? 'Frame timestamps are unavailable. You can still step through indexed frames.'
					: `Couldn’t load frame timestamps. ${errorText(error)}`;
			});
		return () => request.abort();
	});

	$effect(() => {
		const id = runId;
		const status = runStatus;
		void resultsRetry;
		results = [];
		resultsRunId = '';
		resultsError = '';
		resultsBusy = Boolean(id && status === 'completed');
		if (!id || status !== 'completed') return;
		const request = new AbortController();
		void api<Result[]>(`/runs/${encodeURIComponent(id)}/results`, 'GET', undefined, request.signal)
			.then((next) => {
				if (request.signal.aborted) return;
				if (!Array.isArray(next)) throw new Error('The analysis returned an invalid result.');
				results = next;
				resultsRunId = id;
			})
			.catch((error: unknown) => {
				if (!request.signal.aborted) resultsError = `Couldn’t load analysis results. ${errorText(error)}`;
			})
			.finally(() => {
				if (!request.signal.aborted) resultsBusy = false;
			});
		return () => request.abort();
	});

	async function analyze(event: SubmitEvent) {
		event.preventDefault();
		if (!ready || !model || submitting) return;
		submitting = true;
		analysisError = '';
		try {
			const job = await api<{ id: string }>(`${videoPath}/runs`, 'POST', {
				model_id: model.id,
				confidence,
				class_scope: model.parent_model_id ? classScope : 'all'
			});
			selectedRunId = job.id;
			try {
				await refresh();
			} catch {
				analysisError = 'The detector run was queued. Reload to see its status.';
			}
		} catch (error) {
			analysisError = error instanceof ApiError && error.status === 404
				? 'Detector runs are unavailable for this video.'
				: errorText(error);
		} finally {
			submitting = false;
		}
	}

	function runLabel(run: Run) {
		const detector = models.find((entry) => entry.id === run.model_id);
		const scope = detector?.parent_model_id ? (run.class_scope === 'all' ? 'All classes' : 'Dataset classes') : '';
		return [detector?.name ?? 'Detector', scope, date(run.created_at), readable(run.status)].filter(Boolean).join(' · ');
	}
</script>

<Button href={href({ view: 'videos', video: '', build: '' })} variant="ghost" size="sm" class="mb-4 -ml-2 gap-2">
	<span aria-hidden="true">←</span> Video library
</Button>

<div class="mb-6 flex flex-wrap items-start justify-between gap-3">
	<div class="min-w-0">
		<h1 class="text-3xl font-semibold tracking-tight wrap-break-word">{videoName}</h1>
		{#if info || video.created_at}<p class="mt-1 text-sm text-muted-foreground">{info || `Imported ${date(video.created_at)}`}</p>{/if}
	</div>
	<div class="flex flex-wrap items-center gap-2">
		{#if ready}
			<Button href={href({ view: 'datasets', build: 'new', video: videoId })} variant="outline" size="sm">Create fish dataset</Button>
		{/if}
		<Badge variant="secondary" class={resourceStatusClass(video.status ?? '')}>{readable(video.status || 'unknown')}</Badge>
	</div>
</div>

{#if !ready}
	<Card.Root class="gap-3 p-5">
		<h2 class="text-base font-semibold">{video.status === 'failed' ? 'Video import failed' : video.status === 'processing' ? 'Preparing your video' : 'Video unavailable'}</h2>
		{#if video.error}<p role="alert" class="text-sm text-destructive">{video.error}</p>{/if}
		{#if importJob?.status === 'queued'}<JobWorkerMessage job={importJob} />{/if}
		<Button href={href({ view: 'jobs', video: '', build: '' })} variant="outline" size="sm" class="w-fit">View jobs</Button>
	</Card.Root>
{:else}
	<div class="grid items-start gap-5 @min-[64rem]/workspace:grid-cols-[minmax(0,1fr)_19rem]">
		<div class="grid min-w-0 gap-5">
			<IndexedVideoPlayer {video} {manifest} bind:frame boxes={current?.boxes} bind:this={player} />
			{#if manifestError}
				<div class="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
					<p role="status">{manifestError}</p>
					<Button size="xs" variant="outline" onclick={() => (manifestRetry += 1)}>Retry timestamps</Button>
				</div>
			{/if}
			{#if runStatus === 'completed' && resultsRunId && resultsRunId === runId}
				{#key resultsRunId}
					<DetectionTimeline {results} frames={manifest?.frames} currentIndex={frame}
						duration={video.duration ?? undefined} classNames={runClassNames} select={(position) => player?.seek(position)} />
				{/key}
			{/if}
			<VideoMotionAnalysis {video} jobs={detail.jobs} {manifest} selected={frame}
				seek={(index) => player?.seek(index)} {refresh} />
			{#if currentRun}
				<Card.Root class="gap-4 py-4">
					<Card.Header class="px-4 sm:px-5">
						<Card.Title><h2>Analysis results</h2></Card.Title>
						<Card.Action><Badge variant="secondary" class={resourceStatusClass(runStatus ?? '')}>{readable(runStatus || 'unknown')}</Badge></Card.Action>
					</Card.Header>
					<Card.Content class="grid gap-3 px-4 text-sm sm:px-5">
						<label class="grid gap-1.5">
							<span class="font-medium">Analysis run</span>
							<select class={selectStyle} value={currentRun.id} onchange={(event) => (selectedRunId = event.currentTarget.value)}>
								{#each runs as run (run.id)}<option value={run.id}>{runLabel(run)}</option>{/each}
							</select>
						</label>
						{#if runStatus === 'queued' && runJob}
							<JobWorkerMessage job={runJob} />
						{:else if runStatus === 'running' && runJob}
							<Progress max={1} value={runJob.progress} aria-label="Detector progress" />
						{/if}
						{#if runStatus === 'failed' && runJob}<p role="alert" class="text-destructive">{runJob.error || runJob.message}</p>{/if}
						{#if resultsBusy}<p role="status" class="text-muted-foreground">Loading analysis results…</p>{/if}
						{#if resultsError}
							<p role="alert" class="text-destructive">{resultsError}</p>
							<Button size="sm" variant="outline" class="w-fit" onclick={() => (resultsRetry += 1)}>Retry results</Button>
						{/if}
						{#if current}
							<dl class="grid grid-cols-2 gap-3">
								<div class="rounded-lg border p-3"><dt class="text-muted-foreground">Total objects</dt><dd class="mt-1 text-lg font-semibold">{current.total}</dd></div>
								<div class="rounded-lg border p-3"><dt class="text-muted-foreground">Distinct classes</dt><dd class="mt-1 text-lg font-semibold">{current.distinct}</dd></div>
							</dl>
						{/if}
					</Card.Content>
				</Card.Root>
			{/if}
		</div>

		<aside class="grid min-w-0 gap-5" aria-label="Detection controls">
			<Card.Root class="gap-4 py-4">
				<Card.Header class="px-4 sm:px-5"><Card.Title><h2>Run analysis</h2></Card.Title></Card.Header>
				<Card.Content class="px-4 sm:px-5">
					{#if models.length}
						<form class="grid gap-4 text-sm" onsubmit={analyze}>
							<label class="grid gap-1.5">
								<span class="font-medium">Detection model</span>
								<select class={selectStyle} value={model?.id ?? ''} onchange={(event) => (selectedModelId = event.currentTarget.value)}>
									{#each modelGroups as group (group.id)}
										{@const entries = models.filter((entry) => entry.group === group.id)}
										{#if entries.length}
											<optgroup label={group.name}>
												{#each entries as entry (entry.id)}<option value={entry.id}>{entry.name}</option>{/each}
											</optgroup>
										{/if}
									{/each}
								</select>
							</label>
							{#if model?.parent_model_id}
								<label class="grid gap-1.5">
									<span class="font-medium">Classes to detect</span>
									<select class={selectStyle} bind:value={classScope}>
										<option value="dataset">Dataset classes only</option>
										<option value="all">All classes</option>
									</select>
								</label>
							{/if}
							<label class="grid gap-2">
								<span class="flex justify-between gap-2 font-medium">Confidence threshold <span class="tabular-nums text-muted-foreground">{Math.round(confidence * 100)}%</span></span>
								<input type="range" min={0.01} max={1} step={0.01} bind:value={confidence} class="w-full accent-primary dark:accent-sidebar-primary" aria-label="Confidence threshold" />
							</label>
							<Button type="submit" disabled={submitting || !model}>
								{submitting ? 'Queuing…' : 'Run detector'}
							</Button>
							{#if analysisError}<p role="alert" class="text-destructive">{analysisError}</p>{/if}
						</form>
					{:else}
						<p class="text-sm text-muted-foreground">No detection models are available.</p>
					{/if}
				</Card.Content>
			</Card.Root>

			<Card.Root class="gap-4 py-4">
				<Card.Header class="px-4 sm:px-5">
					<Card.Title><h2>Frame detections</h2></Card.Title>
					{#if current}<Card.Action><Badge variant="secondary">{current.total}</Badge></Card.Action>{/if}
				</Card.Header>
				<Card.Content class="px-4 sm:px-5">
					{#if current?.boxes.length}
						<ul class="divide-y text-sm">
							{#each current.boxes as box, index (index)}
								<li class="flex items-center justify-between gap-2 py-2 first:pt-0 last:pb-0">
									<span class="flex min-w-0 items-center gap-2"><i class="size-2 shrink-0 rounded-full" style:background={classColor(box.class_id)} aria-hidden="true"></i><span class="wrap-break-word">{box.label}</span></span>
									<span class="tabular-nums text-muted-foreground">{Math.round(box.confidence * 100)}%</span>
								</li>
							{/each}
						</ul>
					{:else}
						<p class="text-sm text-muted-foreground">{current ? 'No objects in this frame.' : 'No frame results.'}</p>
					{/if}
				</Card.Content>
			</Card.Root>
		</aside>
	</div>
{/if}
