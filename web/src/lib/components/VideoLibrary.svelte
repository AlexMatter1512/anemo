<script lang="ts">
	import { onMount } from 'svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import * as Table from '#lib/components/ui/table/index.js';

	type Video = {
		id: string;
		name: string | null;
		status: string | null;
		duration: number | null;
		frame_count: number | null;
		created_at: string | null;
		error: string | null;
	};

	let { projectId, projectName }: { projectId: string; projectName: string } = $props();
	const endpoint = $derived(`/api/projects/${encodeURIComponent(projectId)}/videos`);
	const addedDate = new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeZone: 'UTC' });
	const statusName = { processing: 'Processing', ready: 'Ready', failed: 'Failed', unknown: 'Unknown' };
	const statusColor = {
		processing: 'bg-sky-50 text-sky-800 dark:bg-sky-950 dark:text-sky-200',
		ready: 'bg-emerald-50 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200',
		failed: 'bg-destructive/10 text-destructive',
		unknown: 'bg-muted text-muted-foreground'
	};

	let videos = $state.raw<Video[]>();
	let query = $state('');
	let refreshing = $state(false);
	let loadError = $state('');
	let uploadError = $state('');
	let uploadingName = $state<string | null>(null);
	let dragging = $state(false);
	let fileInput: HTMLInputElement;
	let refreshRequest: AbortController | undefined;
	let pollTimer: ReturnType<typeof setTimeout> | undefined;
	let disposed = false;

	const visibleVideos = $derived.by(() => {
		const filter = query.trim().toLowerCase();
		return (videos ?? []).filter((video) => displayName(video).toLowerCase().includes(filter));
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
			const uploaded: Video = await response.json();
			videos = [uploaded, ...(videos ?? []).filter((video) => video.id !== uploaded.id)];
			query = '';
			void refreshVideos();
		} catch {
			uploadError = 'Couldn’t confirm the upload. Check the library before trying again.';
			void refreshVideos();
		} finally {
			uploadingName = null;
		}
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
	<h1 class="text-3xl font-semibold tracking-tight">Video library</h1>
</div>

<section
	aria-labelledby="import-heading"
	class={['import-hero relative isolate mb-6 overflow-hidden rounded-xl px-6 py-8 sm:px-8 sm:py-9', { dragging }]}
	ondragover={dragOver}
	ondragleave={dragLeave}
	ondrop={drop}
>
	<div class="relative z-10 max-w-xs">
		<h2 id="import-heading" class="text-2xl font-semibold tracking-tight sm:text-3xl">
			{dragging ? 'Drop your video' : 'Import a video'}
		</h2>
		<p class="mt-2 max-w-56 text-sm leading-relaxed text-[#dce8d8] sm:max-w-none">
			Drop a video here or choose one to add to this project.
		</p>
		<input
			bind:this={fileInput}
			type="file"
			accept="video/*,.mkv,.m4v,.ts,.mts,.m2ts,.flv,.asf,.ogv,.h264,.hevc"
			onchange={(event) => chooseFile(event.currentTarget)}
			hidden
		/>
		<Button
			class="mt-5 bg-[#d2edba] px-4 text-[#1b352b] hover:bg-[#e0f6cf] focus-visible:ring-[#d2edba]/60"
			disabled={uploadingName !== null}
			onclick={() => fileInput.click()}
		>
			{uploadingName === null ? 'Upload video' : 'Uploading…'}
		</Button>
		<div role="status" class="text-sm text-[#dce8d8] wrap-break-word">
			{#if uploadingName !== null}<p class="mt-3">Uploading {uploadingName}</p>{/if}
		</div>
	</div>
	<div class="hero-art" aria-hidden="true">
		<span class="film film-back"></span>
		<span class="film film-front"><span></span></span>
	</div>
</section>

{#if uploadError}
	<p role="alert" class="mb-4 rounded-lg border border-destructive/25 bg-destructive/5 px-4 py-3 text-sm text-destructive">
		{uploadError}
	</p>
{/if}

<section aria-labelledby="videos-heading" class="overflow-hidden rounded-xl border bg-card text-card-foreground shadow-xs">
	<div class="flex flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-5">
		<h2 id="videos-heading" class="text-base font-semibold">All videos</h2>
		{#if videos?.length}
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
			<p class="mt-1 text-sm text-muted-foreground">Your uploaded clips will appear here.</p>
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
					<Table.Row>
						<Table.Cell class="px-4 py-3 whitespace-normal wrap-break-word sm:px-5">
							<p class="font-medium">{displayName(video)}</p>
							{#if video.status === 'failed' && video.error}
								<p class="mt-1 text-xs text-destructive">{video.error}</p>
							{:else if details}
								<p class="mt-1 text-xs text-muted-foreground">{details}</p>
							{/if}
						</Table.Cell>
						<Table.Cell class="px-4 py-3 sm:px-5">
							<span
								aria-live="polite"
								class={`inline-flex items-center gap-1.5 rounded-full px-2 py-1 text-xs font-medium ${statusColor[status]}`}
							>
								<span class="size-1.5 rounded-full bg-current" aria-hidden="true"></span>
								{statusName[status]}
							</span>
						</Table.Cell>
						<Table.Cell class="hidden px-5 py-3 text-right text-muted-foreground sm:table-cell">
							{#if date && video.created_at}<time datetime={video.created_at}>{date}</time>{/if}
						</Table.Cell>
					</Table.Row>
				{/each}
			</Table.Body>
		</Table.Root>
	{/if}
</section>

<style>
	.import-hero {
		background: linear-gradient(115deg, #203c32 10%, #31564a 70%, #396456);
		color: #f5faef;
	}

	.dragging {
		outline: 2px solid #89b87a;
		outline-offset: 3px;
	}

	.hero-art {
		position: absolute;
		inset: 0 0 0 auto;
		width: 43%;
		background-image: linear-gradient(#c7e6c51f 1px, transparent 1px), linear-gradient(90deg, #c7e6c51f 1px, transparent 1px);
		background-size: 24px 24px;
		mask-image: linear-gradient(90deg, transparent, #000 28%);
		pointer-events: none;
	}

	.film {
		position: absolute;
		width: 56%;
		height: 58%;
		border: 1px solid #c3dfb97a;
		border-radius: 8px;
		background: #6b9d8266;
		box-shadow: 6px 8px 0 #152e2652;
	}

	.film::before,
	.film::after {
		position: absolute;
		inset-inline: 7%;
		height: 7%;
		border-radius: 2px;
		background: repeating-linear-gradient(90deg, #cee5b88c 0 9%, transparent 9% 15%);
		content: '';
	}

	.film::before { top: 6%; }
	.film::after { bottom: 6%; }
	.film-back { left: 31%; top: 20%; transform: rotate(9deg); }
	.film-front { left: 21%; top: 23%; transform: rotate(-9deg); background: #5a8873; }

	.film-front > span {
		position: absolute;
		inset: 19% 8%;
		border: 1px solid #cee5b84d;
		border-radius: 3px;
		background: linear-gradient(145deg, #a7caa354, #244a40);
	}

	@media (max-width: 639px) {
		.hero-art { width: 38%; opacity: 0.65; }
		.film { width: 70%; height: 35%; top: 34%; }
		.film-back { left: 24%; }
		.film-front { left: 13%; }
	}
</style>
