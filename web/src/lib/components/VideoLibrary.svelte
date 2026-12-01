<script lang="ts">
	import { onMount, type Snippet } from 'svelte';
	import FileVideo from '@lucide/svelte/icons/file-video';
	import FolderInput from '@lucide/svelte/icons/folder-input';
	import Upload from '@lucide/svelte/icons/upload';
	import AddProjectVideo from './AddProjectVideo.svelte';
	import JobWorkerMessage from './JobWorkerMessage.svelte';
	import { Badge } from '#lib/components/ui/badge/index.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import * as Table from '#lib/components/ui/table/index.js';
	import { media, type Job, type Project, type Route, type Video } from '#lib/domain.js';

	type Props = {
		projectId: string;
		projectName: string;
		projects: Project[];
		jobs?: Job[];
		href: (route: Partial<Route>) => string;
		overview?: Snippet;
		onVideosChanged: () => Promise<void>;
	};

	let { projectId, projectName, projects, jobs = [], href, overview, onVideosChanged }: Props = $props();
	const endpoint = $derived(`/api/projects/${encodeURIComponent(projectId)}/videos`);
	const addedDate = new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeZone: 'UTC' });
	const statusName = { processing: 'Processing', ready: 'Ready', failed: 'Failed', unknown: 'Unknown' };
	const statusColor = {
		processing: 'bg-accent text-accent-foreground',
		ready: 'bg-primary text-primary-foreground',
		failed: 'bg-destructive/10 text-destructive',
		unknown: 'bg-muted text-muted-foreground'
	};

	let videos = $state.raw<Video[]>();
	let query = $state('');
	let refreshing = $state(false);
	let loadError = $state('');
	let uploadError = $state('');
	let uploadingName = $state<string | null>(null);
	let addProjectVideoOpen = $state(false);
	let addedNotice = $state('');
	let dragging = $state(false);
	let fileInput: HTMLInputElement;
	let refreshRequest: AbortController | undefined;
	let pollTimer: ReturnType<typeof setTimeout> | undefined;
	let disposed = false;

	const visibleVideos = $derived.by(() => {
		const filter = query.trim().toLowerCase();
		const filtered = (videos ?? []).filter((video) => displayName(video).toLowerCase().includes(filter));
		return overview ? filtered.slice(0, 4) : filtered;
	});

	onMount(() => {
		void refreshVideos();
		return () => {
			disposed = true;
			clearTimeout(pollTimer);
			refreshRequest?.abort();
		};
	});

	async function refreshVideos() {
		if (disposed) return;
		clearTimeout(pollTimer);
		refreshRequest?.abort();
		const request = new AbortController();
		refreshRequest = request;
		refreshing = true;
		try {
			const response = await fetch(endpoint, {
				cache: 'no-store',
				signal: AbortSignal.any([request.signal, AbortSignal.timeout(5_000)])
			});
			if (!response.ok) throw new Error('Could not load videos');
			const records: Video[] = await response.json();
			if (!Array.isArray(records)) throw new Error('Invalid video list');
			if (!request.signal.aborted) {
				videos = records;
				loadError = '';
			}
		} catch {
			if (!request.signal.aborted) loadError = 'Couldn’t refresh the video library.';
		} finally {
			if (!request.signal.aborted) {
				refreshing = false;
				if (videos?.some((video) => video.status === 'processing')) {
					pollTimer = setTimeout(refreshVideos, loadError ? 5_000 : 1_500);
				}
			}
		}
	}

	async function uploadVideo(files: FileList | null) {
		if (uploadingName !== null || !files?.length) return;
		if (files.length > 1) {
			uploadError = 'Choose one video at a time.';
			return;
		}
		const file = files[0];
		if (file.size === 0) {
			uploadError = 'The selected file is empty.';
			return;
		}

		uploadError = '';
		addedNotice = '';
		uploadingName = file.name;
		const body = new FormData();
		body.append('file', file);
		try {
			const response = await fetch(endpoint, { method: 'POST', body });
			if (disposed) return;
			if (!response.ok) {
				const problem = await response.json().catch(() => null);
				uploadError = typeof problem?.detail === 'string' ? problem.detail : 'Couldn’t upload the video.';
				void refreshVideos();
				return;
			}
			updateLibrary(await response.json() as Video);
		} catch {
			uploadError = 'Couldn’t confirm the upload. Check the library before trying again.';
			void refreshVideos();
		} finally {
			uploadingName = null;
		}
	}

	function updateLibrary(video: Video) {
		if (disposed) return;
		if (!videos?.some((item) => item.id === video.id)) videos = [video, ...(videos ?? [])];
		query = '';
		void refreshVideos();
		void onVideosChanged();
	}

	function addedProjectVideo(video: Video) {
		addProjectVideoOpen = false;
		uploadError = '';
		addedNotice = `${displayName(video)} is in this project’s video library.`;
		updateLibrary(video);
	}

	function chooseFile(input: HTMLInputElement) {
		void uploadVideo(input.files);
		input.value = '';
	}

	function dragOver(event: DragEvent) {
		if (!event.dataTransfer?.types.includes('Files')) return;
		event.preventDefault();
		event.dataTransfer.dropEffect = uploadingName === null ? 'copy' : 'none';
		dragging = uploadingName === null;
	}

	function dragLeave(event: DragEvent) {
		const target = event.currentTarget;
		if (target instanceof Node && event.relatedTarget instanceof Node && target.contains(event.relatedTarget)) return;
		dragging = false;
	}

	function drop(event: DragEvent) {
		event.preventDefault();
		dragging = false;
		void uploadVideo(event.dataTransfer?.files ?? null);
	}

	function durationLabel(seconds: number) {
		const rounded = Math.floor(seconds);
		return `${Math.floor(rounded / 60)}:${String(rounded % 60).padStart(2, '0')}`;
	}

	function displayName(video: Video) {
		return video.name?.trim() ? video.name : 'Untitled video';
	}

	function hideThumbnail(event: Event) {
		if (event.currentTarget instanceof HTMLImageElement) event.currentTarget.style.visibility = 'hidden';
	}

	function displayStatus(status: Video['status']) {
		return status === 'processing' || status === 'ready' || status === 'failed' ? status : 'unknown';
	}

	function displayDate(date: string | null) {
		const timestamp = date ? Date.parse(date) : NaN;
		return Number.isFinite(timestamp) ? addedDate.format(timestamp) : null;
	}

	function videoDetails(video: Video) {
		if (video.status !== 'ready') return '';
		const details = [];
		if (video.duration !== null) details.push(durationLabel(video.duration));
		if (video.frame_count !== null) details.push(`${video.frame_count.toLocaleString('en')} frames`);
		return details.join(' · ');
	}
</script>

<div class="mb-6 min-w-0">
	<p class="mb-1 text-sm text-muted-foreground wrap-break-word">{projectName}</p>
	<h1 class="text-3xl font-semibold tracking-tight">{overview ? 'Project overview' : 'Video library'}</h1>
</div>

<section
	aria-labelledby="import-heading"
	class={['import-hero relative isolate mb-6 overflow-hidden rounded-xl px-6 py-8 sm:px-8 sm:py-9', { dragging }]}
	ondragover={dragOver}
	ondragleave={dragLeave}
	ondrop={drop}
>
	<div class="relative z-10 max-w-lg">
		<h2 id="import-heading" class="text-2xl font-semibold tracking-tight sm:text-3xl">
			{dragging ? 'Drop your video' : 'Import a video'}
		</h2>
		<p class="mt-2 text-sm leading-relaxed">
			Drop a video here or add one from your projects.
		</p>
		<input
			bind:this={fileInput}
			type="file"
			accept="video/*,.mkv,.m4v,.ts,.mts,.m2ts,.flv,.asf,.ogv,.h264,.hevc"
			onchange={(event) => chooseFile(event.currentTarget)}
			hidden
		/>
		<div class="mt-5 flex flex-wrap gap-2">
			<Button disabled={uploadingName !== null} onclick={() => fileInput.click()}>
				<Upload aria-hidden="true" />
				{uploadingName === null ? 'Upload video' : 'Uploading…'}
			</Button>
			<Button variant="outline" aria-haspopup="dialog" disabled={uploadingName !== null}
				onclick={() => (addProjectVideoOpen = true)}>
				<FolderInput aria-hidden="true" /> Add video from another project
			</Button>
		</div>
		<div role="status" class="text-sm wrap-break-word">
			{#if uploadingName !== null}<p class="mt-3">Uploading {uploadingName}</p>{/if}
			{#if addedNotice}<p class="mt-3">{addedNotice}</p>{/if}
		</div>
	</div>
	<div class="hero-art" aria-hidden="true">
		<span class="film film-back"></span>
		<span class="film film-front"><span></span></span>
	</div>
</section>

{#if addProjectVideoOpen}
	<AddProjectVideo {projectId} {projects} close={() => (addProjectVideoOpen = false)} onAdded={addedProjectVideo} />
{/if}

{#if uploadError}
	<p role="alert" class="mb-4 rounded-lg border border-destructive/25 bg-destructive/5 px-4 py-3 text-sm text-destructive">
		{uploadError}
	</p>
{/if}

{@render overview?.()}

<Card.Root aria-labelledby="videos-heading" class="gap-0 py-0">
	<div class="flex flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-5">
		<h2 id="videos-heading" class="text-base font-semibold">{overview ? 'Recent videos' : 'All videos'}</h2>
		{#if overview}
			<Button href={href({ view: 'videos' })} variant="ghost" size="sm">View library</Button>
		{:else if videos?.length}
			<Input
				type="search"
				aria-label="Search videos"
				placeholder="Search videos"
				class="w-full min-w-32 max-w-48"
				bind:value={query}
			/>
		{/if}
	</div>
	{#if loadError}
		<div class="flex flex-wrap items-center justify-between gap-2 border-t px-4 py-3 text-sm sm:px-5">
			<p role="alert" class="text-destructive">{loadError}</p>
			<Button variant="outline" size="sm" disabled={refreshing} onclick={refreshVideos}>Retry</Button>
		</div>
	{/if}
	{#if videos === undefined}
		{#if !loadError}<p role="status" class="border-t px-5 py-6 text-sm text-muted-foreground">Loading videos…</p>{/if}
	{:else if videos.length === 0}
		<div class="border-t px-5 py-8 text-center">
			<p class="text-sm font-medium">No videos yet</p>
			<p class="mt-1 text-sm text-muted-foreground">Upload a clip or add a video from another project.</p>
		</div>
	{:else if !visibleVideos.length}
		<p class="border-t px-5 py-6 text-sm text-muted-foreground">No matching videos.</p>
	{:else}
		<Table.Root class="table-fixed border-t" aria-labelledby="videos-heading">
			<Table.Header class="bg-muted/50">
				<Table.Row>
					<Table.Head scope="col" class="px-4 sm:px-5">Video</Table.Head>
					<Table.Head scope="col" class="w-28 px-4 sm:w-32 sm:px-5">Status</Table.Head>
					<Table.Head scope="col" class="hidden w-36 px-5 text-right sm:table-cell">Added</Table.Head>
				</Table.Row>
			</Table.Header>
			<Table.Body>
				{#each visibleVideos as video (video.id)}
					{@const details = videoDetails(video)}
					{@const status = displayStatus(video.status)}
					{@const date = displayDate(video.created_at)}
					{@const importJob = video.status === 'processing' ? jobs.find((job) => job.id === video.job_id) : undefined}
					<Table.Row>
						<Table.Cell class="px-4 py-3 whitespace-normal wrap-break-word sm:px-5">
							<div class="flex min-w-0 items-center gap-3">
								<div class="relative grid h-10 w-14 shrink-0 place-items-center overflow-hidden rounded-md border bg-muted text-muted-foreground" aria-hidden="true">
									<FileVideo class="size-4" />
									{#if status === 'ready'}
									<img src={`${media(video.id)}/frames/0`} alt="" loading="lazy" class="absolute inset-0 size-full object-cover" onerror={hideThumbnail} />
									{/if}
								</div>
								<div class="min-w-0">
									{#if status === 'ready'}
										<a class="font-medium underline-offset-4 hover:underline" href={href({ view: 'video', video: video.id })}>{displayName(video)}</a>
									{:else}
										<p class="font-medium">{displayName(video)}</p>
									{/if}
									{#if video.status === 'failed' && video.error}
										<p class="mt-1 text-xs text-destructive">{video.error}</p>
									{:else if details}
										<p class="mt-1 text-xs text-muted-foreground">{details}</p>
									{/if}
									{#if importJob?.status === 'queued'}<JobWorkerMessage job={importJob} class="mt-1 text-xs" />{/if}
									{#if video.has_motion_analysis || video.has_detection}
										<div class="mt-2 flex flex-wrap gap-1">
											{#if video.has_motion_analysis}<Badge variant="outline">Motion analysis</Badge>{/if}
											{#if video.has_detection}<Badge variant="outline">Detection</Badge>{/if}
										</div>
									{/if}
								</div>
							</div>
						</Table.Cell>
						<Table.Cell class="px-4 py-3 sm:px-5">
							<Badge variant="secondary"
								aria-live="polite"
								class={`inline-flex items-center gap-1.5 rounded-full px-2 py-1 text-xs font-medium ${statusColor[status]}`}
							>
								<span class="size-1.5 rounded-full bg-current" aria-hidden="true"></span>
								{statusName[status]}
							</Badge>
						</Table.Cell>
						<Table.Cell class="hidden px-5 py-3 text-right text-muted-foreground sm:table-cell">
							{#if date && video.created_at}<time datetime={video.created_at}>{date}</time>{/if}
						</Table.Cell>
					</Table.Row>
				{/each}
			</Table.Body>
		</Table.Root>
	{/if}
</Card.Root>

<style>
	.import-hero {
		background: linear-gradient(115deg, var(--accent) 45%, color-mix(in oklab, var(--accent) 82%, var(--primary)));
		color: var(--accent-foreground);
	}

	.dragging {
		outline: 2px solid var(--ring);
		outline-offset: 3px;
	}

	.hero-art {
		--grid-color: color-mix(in oklab, var(--accent-foreground) 12%, transparent);
		--film-outline: color-mix(in oklab, var(--accent-foreground) 34%, transparent);
		position: absolute;
		inset: 0 0 0 auto;
		width: 43%;
		background-image: linear-gradient(var(--grid-color) 1px, transparent 1px), linear-gradient(90deg, var(--grid-color) 1px, transparent 1px);
		background-size: 24px 24px;
		mask-image: linear-gradient(90deg, transparent, #000 28%);
		pointer-events: none;
	}

	.film {
		position: absolute;
		width: 56%;
		height: 58%;
		border: 1px solid var(--film-outline);
		border-radius: 8px;
		background: color-mix(in oklab, var(--accent) 76%, var(--primary));
		box-shadow: 6px 8px 0 color-mix(in oklab, var(--accent-foreground) 12%, transparent);
	}

	.film::before,
	.film::after {
		position: absolute;
		inset-inline: 7%;
		height: 7%;
		border-radius: 2px;
		background: repeating-linear-gradient(90deg, var(--film-outline) 0 9%, transparent 9% 15%);
		content: '';
	}

	.film::before { top: 6%; }
	.film::after { bottom: 6%; }
	.film-back { left: 31%; top: 20%; transform: rotate(9deg); }
	.film-front {
		left: 21%;
		top: 23%;
		transform: rotate(-9deg);
		background: color-mix(in oklab, var(--accent) 62%, var(--primary));
	}

	.film-front > span {
		position: absolute;
		inset: 19% 8%;
		border: 1px solid var(--film-outline);
		border-radius: 3px;
		background: linear-gradient(145deg,
			color-mix(in oklab, var(--accent) 80%, var(--primary)),
			color-mix(in oklab, var(--primary) 75%, var(--accent-foreground)));
	}

	@media (max-width: 639px) {
		.hero-art { width: 38%; opacity: 0.65; }
		.film { width: 70%; height: 35%; top: 34%; }
		.film-back { left: 24%; }
		.film-front { left: 13%; }
	}
</style>
