<script lang="ts">
	import { goto } from '$app/navigation';
	import { api, readable, type Detail, type Route } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Badge } from '#lib/components/ui/badge/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Progress } from '#lib/components/ui/progress/index.js';
	import * as Table from '#lib/components/ui/table/index.js';
	import FishRangeFields from './FishRangeFields.svelte';
	import FishSamTrack from './FishSamTrack.svelte';
	import FishTimelineReview from './FishTimelineReview.svelte';
	import FishTrackReview from './FishTrackReview.svelte';
	import JobWorkerMessage from './JobWorkerMessage.svelte';
	import { fishError, fishPath, frameBounds, megaFishId, type FishBuildDetail, type FishRange } from './fish-workflow.js';
	import './fish-workspace.css';

	let { detail, buildId, videoId, refresh, href }: {
		detail: Detail;
		buildId: string;
		videoId: string;
		refresh: () => Promise<void>;
		href: (route: Partial<Route>) => string;
	} = $props();

	const stageNames: Record<string, string> = {
		measuring_motion: 'Measuring motion', detecting: 'Finding fish', crop_review: 'Track review',
		classifying: 'Identifying species', species_review: 'Species review', completed: 'Published',
		needs_footage: 'More footage needed', empty: 'No eligible frames', failed: 'Failed', cancelled: 'Cancelled'
	};
	let ready = $derived(detail.videos.filter((video) => video.status === 'ready'));
	let sourceSelection = $state('');
	let source = $derived(ready.find((video) => video.id === (sourceSelection || videoId)) ?? ready[0]);
	let customName = $state<string | null>(null);
	let draftName = $derived(customName ?? (source ? (source.name || 'Video').replace(/\.[^.]+$/, '').slice(0, 100) + ' · fish' : ''));
	let data = $state.raw<FishBuildDetail | null>(null);
	let timeline = $state<ReturnType<typeof FishTimelineReview>>();
	let loadError = $state('');
	let error = $state('');
	let busy = $state(false);
	let reloadToken = $state(0);
	let mode = $state<'detect' | 'sam' | null>(null);
	let range = $state<FishRange>({ scope: 'full' });
	let modelId = $state(megaFishId);
	let confidence = $state<number | undefined>(0.2);
	let sample = $state(false);
	let fps = $state<number | undefined>(5);
	let build = $derived(data?.id === buildId ? data : null);
	let video = $derived(detail.videos.find((candidate) => candidate.id === build?.video_id));
	let frameCount = $derived(video?.frame_count ?? 0);
	let intervals = $derived(build?.intervals ?? []);
	let bounds = $derived(frameBounds(range, intervals, frameCount));
	let isWorking = $derived(['measuring_motion', 'detecting', 'classifying'].includes(build?.status ?? ''));
	let motionSetup = $derived(build?.workflow === 'guided' && build.status === 'crop_review' && build.motion_state === 'pending');
	let editable = $derived(build?.status === 'crop_review' || build?.status === 'empty');
	let job = $derived(detail.jobs.find((item) => item.id === build?.job_id));

	function apply(next: FishBuildDetail) {
		if (next.id !== buildId || (data?.id === next.id && data.revision > next.revision)) return;
		data = next;
	}

	$effect(() => {
		void reloadToken;
		const id = buildId;
		if (!id || id === 'new') return;
		const controller = new AbortController();
		let timer: ReturnType<typeof setTimeout> | undefined;

		async function load() {
			try {
				const next = await api<FishBuildDetail>(fishPath(id), 'GET', undefined, controller.signal);
				if (controller.signal.aborted) return;
				apply(next);
				loadError = '';
				if (
					['measuring_motion', 'detecting', 'classifying'].includes(next.status) ||
					next.tracks.some((track) => ['queued', 'running'].includes(track.identification_status ?? ''))
				) {
					timer = setTimeout(load, 1200);
				}
			} catch (reason) {
				if (!controller.signal.aborted) loadError = fishError(reason);
			}
		}

		void load();
		return () => {
			controller.abort();
			clearTimeout(timer);
		};
	});

	async function create(event: SubmitEvent) {
		event.preventDefault();
		if (!source || !draftName.trim() || busy) return;
		busy = true;
		error = '';
		try {
			const next = await api<FishBuildDetail>('/videos/' + encodeURIComponent(source.id) + '/fish-builds', 'POST', {
				name: draftName.trim(),
				workflow: 'guided'
			});
			void refresh().catch(() => {});
			await goto(href({ view: 'datasets', build: next.id, video: '' }));
		} catch (reason) {
			error = fishError(reason);
		} finally {
			busy = false;
		}
	}

	async function save(path: string, fields: object = {}) {
		if (busy || !build) return false;
		const { id, revision } = build;
		busy = true;
		error = '';
		try {
			const next = await api<FishBuildDetail>(fishPath(id) + path, 'POST', { revision, ...fields });
			apply(next);
			reloadToken += 1;
			void refresh().catch(() => {});
			return true;
		} catch (reason) {
			error = fishError(reason);
			reloadToken += 1;
			return false;
		} finally {
			busy = false;
		}
	}

	function startDetection() {
		range = intervals[0] ? { scope: 'ranked', rank: intervals[0].rank } : { scope: 'full' };
		mode = 'detect';
	}

	async function runMotion() {
		if (await save('/motion')) mode = null;
	}

	async function detect(event: SubmitEvent) {
		event.preventDefault();
		if (!bounds || !confidence || (sample && !fps)) return;
		const started = await save('/detect', { ...range, model_id: modelId, detector_confidence: confidence, sample_fps: sample ? fps : null });
		if (started) mode = null;
	}

	function trackAdded(next: FishBuildDetail) {
		apply(next);
		mode = null;
		reloadToken += 1;
		void refresh().catch(() => {});
	}
</script>

<div class="mx-auto grid w-full max-w-6xl gap-5">
	<div>
		<Button variant="ghost" size="sm" href={href({ view: 'datasets', build: '', video: '' })}>← Datasets</Button>
	</div>

	{#if buildId === 'new'}
		<header class="grid gap-1">
			<h1 class="text-2xl font-semibold tracking-tight">Create fish dataset</h1>
			<p class="fish-quiet">Find and label fish tracks from an indexed video.</p>
		</header>
		{#if source}
			<form class="fish-panel grid max-w-xl gap-4" onsubmit={create}>
				<h2 class="text-base font-semibold">Dataset details</h2>
				<label class="grid gap-1.5 text-sm font-medium">
					Dataset name
					<Input value={draftName} required maxlength={140} disabled={busy}
						oninput={(event) => (customName = event.currentTarget.value)} />
				</label>
				<label class="grid gap-1.5 text-sm font-medium">
					Source video
					<select class="fish-field" value={source.id} onchange={(event) => (sourceSelection = event.currentTarget.value)} disabled={busy}>
						{#each ready as candidate (candidate.id)}<option value={candidate.id}>{candidate.name || 'Untitled video'}</option>{/each}
					</select>
				</label>
				{#if error}<p role="alert" class="text-sm text-destructive">{error}</p>{/if}
				<div><Button type="submit" disabled={busy || !draftName.trim()}>{busy ? 'Creating…' : 'Create draft'}</Button></div>
			</form>
		{:else}
			<section class="fish-panel grid max-w-xl gap-3">
				<h2 class="font-semibold">Choose an indexed video</h2>
				<p class="fish-quiet">Upload a source video and wait for its frames to be indexed.</p>
				<div><Button variant="outline" href={href({ view: 'videos', build: '', video: '' })}>Open video library</Button></div>
			</section>
		{/if}
	{:else if loadError && !build}
		<section class="fish-panel grid gap-3">
			<h1 class="text-lg font-semibold">Could not load the dataset build</h1>
			<p role="alert" class="text-sm text-destructive">{loadError}</p>
			<div><Button variant="outline" onclick={() => (reloadToken += 1)}>Retry</Button></div>
		</section>
	{:else if !build}
		<p class="fish-quiet" role="status">Loading dataset build…</p>
	{:else if !video}
		<section class="fish-panel">This dataset’s source video is unavailable in this project.</section>
	{:else}
		<header class="flex flex-wrap items-start justify-between gap-3">
			<div class="grid gap-1">
				<h1 class="text-2xl font-semibold tracking-tight">{build.name}</h1>
				<p class="fish-quiet">{video.name || 'Untitled video'}</p>
			</div>
			<Badge variant="secondary" class="px-3 py-1 text-sm">
				{motionSetup ? 'Dataset setup' : stageNames[build.status] ?? readable(build.status)}
			</Badge>
		</header>

		{#if error || loadError}
			<div class="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-destructive/30 p-3">
				<p class="text-sm text-destructive" role="alert">{error || loadError}</p>
				{#if loadError}<Button size="sm" variant="outline" onclick={() => (reloadToken += 1)}>Refresh build</Button>{/if}
			</div>
		{/if}
		{#if isWorking || job?.error || build.status === 'failed' || build.status === 'cancelled'}
			<section class="fish-panel grid gap-2" aria-label="Build status">
				{#if job?.message || job?.status === 'queued'}
					<JobWorkerMessage {job} />
				{:else}
					<p role="status">{build.message || stageNames[build.status]}</p>
				{/if}
				{#if isWorking && job}<Progress aria-label="Job progress" max={1} value={job.progress} />{/if}
				{#if job?.error}<p class="text-sm text-destructive">{job.error}</p>{/if}
			</section>
		{/if}
		{#if motionSetup}
			<section class="fish-panel grid gap-3">
				<h2 class="font-semibold">Analyze motion</h2>
				<p class="fish-quiet">Rank the busiest parts of this video to choose where to look for fish.</p>
				<div class="flex flex-wrap gap-2">
					<Button disabled={busy} onclick={runMotion}>Analyze motion</Button>
					<Button variant="outline" disabled={busy} onclick={() => save('/motion', { skip: true })}>Skip motion analysis</Button>
				</div>
			</section>
		{:else}
			{#key build.id}
				<FishTimelineReview bind:this={timeline} {build} {video} />
			{/key}
			{#if editable}
				<section class="fish-panel grid gap-3">
					<div class="flex flex-wrap items-start justify-between gap-3">
						<div>
							<h2 class="font-semibold">Add fish tracks</h2>
							<p class="fish-quiet mt-1">Search a frame range or mark a fish for SAM 2 to follow.</p>
						</div>
						<div class="flex flex-wrap gap-2">
							<Button disabled={busy || !frameCount} onclick={startDetection}>Run fish detection</Button>
							<Button variant="outline" disabled={busy || !frameCount} onclick={() => (mode = 'sam')}>Add track manually</Button>
							{#if build.motion_state === 'skipped'}
								<Button variant="ghost" disabled={busy} onclick={runMotion}>Analyze motion</Button>
							{:else if build.workflow === 'guided' && build.motion_state === 'completed'}
								<Button variant="ghost" disabled={busy} onclick={runMotion}>Run motion analysis again</Button>
							{/if}
						</div>
					</div>
					{#if mode === 'detect'}
						<form class="grid gap-3 border-t pt-4" onsubmit={detect}>
							<label class="grid max-w-lg gap-1.5 text-sm font-medium">
								Detector
								<select class="fish-field" bind:value={modelId}>
									{#if !detail.models.some((model) => model.id === megaFishId)}<option value={megaFishId}>FathomNet MegaFishDetector</option>{/if}
									{#each detail.models as model (model.id)}<option value={model.id}>{model.name}</option>{/each}
								</select>
							</label>
							<FishRangeFields {range} {intervals} {frameCount} onRange={(next) => (range = next)} />
							<div class="grid gap-3 sm:grid-cols-2">
								<label class="grid gap-1.5 text-sm font-medium">
									Minimum confidence
									<input class="fish-field" type="number" min="0.001" max="1" step="any" required bind:value={confidence} />
								</label>
								<label class="flex items-center gap-2 text-sm"><input type="checkbox" bind:checked={sample} /> Set a sample rate</label>
								{#if sample}
									<label class="grid gap-1.5 text-sm font-medium">
										Samples per second
										<input class="fish-field" type="number" min="0.001" max="60" step="any" required bind:value={fps} />
									</label>
								{/if}
							</div>
							<div class="flex gap-2">
								<Button type="submit" disabled={busy || !bounds || !confidence || (sample && !fps)}>Start detection</Button>
								<Button variant="outline" disabled={busy} onclick={() => (mode = null)}>Close</Button>
							</div>
						</form>
					{:else if mode === 'sam'}
						{#key build.id}
							<FishSamTrack {build} {frameCount} classes={detail.classes} onAdded={trackAdded} onClose={() => (mode = null)} />
						{/key}
					{/if}
				</section>
			{/if}
			{#if build.detection_runs?.length}
				<details class="fish-panel">
					<summary class="cursor-pointer font-semibold">Detection runs ({build.detection_runs.length})</summary>
					<Table.Root class="mt-3">
						<Table.Header><Table.Row><Table.Head>Detector</Table.Head><Table.Head>Source frames</Table.Head><Table.Head>Samples</Table.Head><Table.Head>New tracks</Table.Head></Table.Row></Table.Header>
						<Table.Body>
							{#each build.detection_runs as run (run.job_id)}
								<Table.Row>
									<Table.Cell>{run.model_name || 'Fish detector'}</Table.Cell>
									<Table.Cell>{run.start_frame + 1}–{run.end_frame + 1}</Table.Cell>
									<Table.Cell>{run.sampled_frames}</Table.Cell>
									<Table.Cell>{run.new_tracks}</Table.Cell>
								</Table.Row>
							{/each}
						</Table.Body>
					</Table.Root>
				</details>
			{/if}
			{#if build.dataset_id}
				<section class="fish-panel flex flex-wrap items-center justify-between gap-2">
					<p><strong>Dataset published</strong>{#if detail.datasets.find((dataset) => dataset.id === build?.dataset_id)} · {detail.datasets.find((dataset) => dataset.id === build?.dataset_id)?.frame_count} training frames{/if}</p>
					<Button variant="outline" href={href({ view: 'datasets', build: '', video: '' })}>View datasets</Button>
				</section>
			{/if}
			{#if build.tracks.length}
				{#key build.id}
					<FishTrackReview {build} classes={detail.classes} {busy} {save}
						jumpToFrame={frameCount ? timeline?.revealFrame : undefined} />
				{/key}
			{/if}
		{/if}
	{/if}
</div>
