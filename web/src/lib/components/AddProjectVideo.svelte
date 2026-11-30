<script lang="ts">
	import { api, ApiError, media, projectUrl, type Project, type Video } from '#lib/domain.js';
	import ResourceDialog from './ResourceDialog.svelte';
	import { Button } from './ui/button/index.js';
	import * as Select from './ui/select/index.js';

	let { projectId, projects, close, onAdded }: {
		projectId: string;
		projects: Project[];
		close: () => void;
		onAdded: (video: Video) => void;
	} = $props();

	let sourceChoice = $state('');
	let videoChoice = $state('');
	let retry = $state(0);
	let result = $state.raw<{ projectId: string; videos: Video[] | null }>();
	let busy = $state(false);
	let error = $state('');
	const sources = $derived(projects.filter((project) => project.id !== projectId));
	const sourceId = $derived(sourceChoice || (sources.length === 1 ? sources[0].id : ''));
	const source = $derived(sources.find((project) => project.id === sourceId));
	const videos = $derived(result?.projectId === source?.id ? result?.videos : undefined);
	const video = $derived(videos?.find((item) => item.id === videoChoice));

	$effect(() => {
		const id = source?.id;
		void retry;
		if (!id) return;
		const request = new AbortController();
		void api<Video[]>(projectUrl(id) + '/videos', 'GET', undefined,
			AbortSignal.any([request.signal, AbortSignal.timeout(5_000)]))
			.then((records) => {
				if (!request.signal.aborted) result = { projectId: id, videos: records.filter((item) => item.status === 'ready') };
			})
			.catch(() => {
				if (!request.signal.aborted) result = { projectId: id, videos: null };
			});
		return () => request.abort();
	});

	function selectSource(id: string) {
		sourceChoice = id;
		videoChoice = '';
		error = '';
	}

	function retryVideos() {
		result = undefined;
		retry += 1;
	}

	function videoName(item: Video) {
		return item.name?.trim() || 'Untitled video';
	}

	async function add(event: SubmitEvent) {
		event.preventDefault();
		if (!source || !video || busy) return;
		busy = true;
		error = '';
		try {
			const added = await api<Video>(projectUrl(projectId) + '/videos/from-project', 'POST', {
				source_project_id: source.id,
				video_id: video.id
			}, AbortSignal.timeout(10_000));
			onAdded(added);
		} catch (reason) {
			error = reason instanceof ApiError ? reason.message : 'Couldn’t confirm the video was added. Try again.';
		} finally {
			busy = false;
		}
	}
</script>

<ResourceDialog title="Add video from another project" {close} {busy}>
	{#if sources.length}
		<form class="grid gap-4" onsubmit={add}>
			<div class="grid gap-1.5">
				<span class="text-sm font-medium">Source project</span>
				<Select.Root type="single" value={sourceId} onValueChange={selectSource} disabled={busy}>
					<Select.Trigger aria-label="Source project" class="w-full">{source?.name ?? 'Choose a project'}</Select.Trigger>
					<Select.Content>
						{#each sources as project (project.id)}
							<Select.Item value={project.id} label={project.name}>{project.name}</Select.Item>
						{/each}
					</Select.Content>
				</Select.Root>
			</div>
			{#if source && videos === undefined}
				<p role="status" class="text-sm text-muted-foreground">Loading videos…</p>
			{:else if videos === null}
				<div class="flex flex-wrap items-center justify-between gap-2">
					<p role="alert" class="text-sm text-destructive">Couldn’t load videos in this project.</p>
					<Button size="sm" variant="outline" onclick={retryVideos}>Retry</Button>
				</div>
			{:else if videos?.length}
				<div class="grid gap-1.5">
					<span class="text-sm font-medium">Video</span>
					<Select.Root type="single" bind:value={videoChoice} disabled={busy}>
						<Select.Trigger aria-label="Video" class="w-full">{video ? videoName(video) : 'Choose a ready video'}</Select.Trigger>
						<Select.Content>
							{#each videos as item (item.id)}
								<Select.Item value={item.id} label={videoName(item)}>
									{videoName(item)}
									{#if item.frame_count != null}
										<span class="text-muted-foreground">{item.frame_count.toLocaleString()} frames</span>
									{/if}
								</Select.Item>
							{/each}
						</Select.Content>
					</Select.Root>
				</div>
				{#if video}
					<img class="max-h-40 w-full rounded-md bg-muted object-contain" src={media(video.id) + '/frames/0'} alt="First frame of selected video" />
					<p class="text-sm text-muted-foreground">This project will have its own annotations for the video.</p>
				{/if}
			{:else if source}
				<p class="text-sm text-muted-foreground">This project has no ready videos.</p>
			{/if}
			{#if error}<p role="alert" class="text-sm text-destructive">{error}</p>{/if}
			<div class="flex justify-end">
				<Button type="submit" disabled={busy || !video}>{busy ? 'Adding…' : 'Add video'}</Button>
			</div>
		</form>
	{:else}
		<p class="text-sm text-muted-foreground">Create another project and prepare a video there to add it here.</p>
	{/if}
</ResourceDialog>
