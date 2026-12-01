<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { onMount } from 'svelte';
	import { toggleMode } from 'mode-watcher';
	import ArrowLeft from '@lucide/svelte/icons/arrow-left';
	import Boxes from '@lucide/svelte/icons/boxes';
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import Database from '@lucide/svelte/icons/database';
	import Film from '@lucide/svelte/icons/film';
	import FolderOpen from '@lucide/svelte/icons/folder-open';
	import LayoutDashboard from '@lucide/svelte/icons/layout-dashboard';
	import Menu from '@lucide/svelte/icons/menu';
	import MessageCircle from '@lucide/svelte/icons/message-circle';
	import Moon from '@lucide/svelte/icons/moon';
	import Plus from '@lucide/svelte/icons/plus';
	import Sun from '@lucide/svelte/icons/sun';
	import Workflow from '@lucide/svelte/icons/workflow';
	import FishWorkspace from '#lib/components/FishWorkspace.svelte';
	import Resources from '#lib/components/Resources.svelte';
	import VideoDesk from '#lib/components/VideoDesk.svelte';
	import VideoLibrary from '#lib/components/VideoLibrary.svelte';
	import { Badge } from '#lib/components/ui/badge/index.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import * as Select from '#lib/components/ui/select/index.js';
	import { agentHref } from '#lib/agent-chat.svelte.js';
	import { api, ApiError, isActive, jobLabel, projectUrl, readable } from '#lib/domain.js';
	import type { Detail, Job, Project, Route, Video } from '#lib/domain.js';
	import { settingsHref } from '#lib/settings.js';

	let { project, projects, route }: { project: Project; projects: Project[]; route: Route } = $props();
	const sections = [
		{ view: 'overview', label: 'Overview', icon: LayoutDashboard },
		{ view: 'videos', label: 'Video library', icon: Film },
		{ view: 'datasets', label: 'Datasets', icon: Database },
		{ view: 'models', label: 'Model registry', icon: Boxes },
		{ view: 'jobs', label: 'Job queue', icon: Workflow }
	] as const;
	const pageTitles = {
		overview: 'Project overview', videos: 'Video library', video: 'Video workspace',
		datasets: 'Datasets', models: 'Model registry', jobs: 'Job queue'
	};

	let detail = $state.raw<Detail | null>(null);
	let loading = $state(true);
	let issue = $state('');
	let hasProjectDetails = $state(false);
	let connected = $state(true);
	let mobileNavigation = $state(false);
	let disposed = false;
	let polling: ReturnType<typeof setTimeout> | undefined;
	let inFlight: Promise<void> | undefined;
	let controller: AbortController | undefined;

	const pageTitle = $derived(pageTitles[route.view]);
	const activeSection = $derived(route.view === 'video' ? 'videos' : route.view);
	const currentVideo = $derived(detail?.videos.find(({ id }) => id === route.video));
	const activeJobs = $derived(detail?.jobs.some((job) => isActive(job) || job.status === 'processing') ?? false);

	function importJobs(videos: Video[]): Job[] {
		return videos.flatMap((video) => {
			if (!video.job_id) return [];
			const status = video.status === 'ready' ? 'completed' : (video.status ?? 'unknown');
			return [{
				id: video.job_id, video_id: video.id, kind: 'import', status,
				created_at: video.created_at ?? '', error: video.error,
				progress: status === 'completed' ? 1 : 0,
				message: status === 'processing' ? 'Preparing video' : readable(status)
			}];
		});
	}

	async function loadWorkspace(signal: AbortSignal) {
		const path = projectUrl(project.id);
		const requestSignal = AbortSignal.any([signal, AbortSignal.timeout(5000)]);
		const [projectResult, videoResult] = await Promise.allSettled([
			api<Detail>(path, 'GET', undefined, requestSignal),
			api<Video[]>(`${path}/videos`, 'GET', undefined, requestSignal)
		]);
		if (signal.aborted) return;

		const data = projectResult.status === 'fulfilled' ? projectResult.value : null;
		const videos = videoResult.status === 'fulfilled' && Array.isArray(videoResult.value)
			? videoResult.value
			: data?.videos ?? detail?.videos ?? [];
		const detailsMissing = projectResult.status === 'rejected' && projectResult.reason instanceof ApiError
			&& [404, 405, 501].includes(projectResult.reason.status);
		connected = data !== null || videoResult.status === 'fulfilled';
		hasProjectDetails = data !== null;
		issue = connected
			? detailsMissing ? 'Some project features are unavailable from the current API.' : data ? '' : 'Couldn’t refresh the project details.'
			: 'Couldn’t load the workspace.';
		detail = {
			...project,
			...data,
			videos,
			classes: data?.classes ?? detail?.classes ?? [],
			models: data?.models ?? detail?.models ?? [],
			datasets: data?.datasets ?? detail?.datasets ?? [],
			jobs: data?.jobs ?? importJobs(videos),
			runs: data?.runs ?? detail?.runs ?? [],
			fish_builds: data?.fish_builds ?? detail?.fish_builds ?? []
		};
	}

	function refresh(): Promise<void> {
		if (disposed) return Promise.resolve();
		if (inFlight) return inFlight;
		clearTimeout(polling);
		controller = new AbortController();
		inFlight = loadWorkspace(controller.signal).finally(() => {
			inFlight = undefined;
			if (disposed) return;
			loading = false;
			const busyBuild = detail?.fish_builds?.some(({ status }) =>
				['measuring_motion', 'detecting', 'classifying'].includes(status));
			if (activeJobs || busyBuild) polling = setTimeout(refresh, connected ? 1800 : 5000);
		});
		return inFlight;
	}

	async function refreshAfterVideoChange() {
		await inFlight;
		await refresh();
	}

	onMount(() => {
		void refresh();
		return () => {
			disposed = true;
			clearTimeout(polling);
			controller?.abort();
		};
	});

	function href(target: Partial<Route>) {
		const parameters = new URLSearchParams({ project: target.project ?? project.id });
		const view = target.view ?? route.view;
		if (view !== 'videos') parameters.set('view', view);
		if (target.video && (view === 'video' || view === 'datasets')) parameters.set('video', target.video);
		if (target.build && view === 'datasets') parameters.set('build', target.build);
		return `${resolve('/')}?${parameters}`;
	}

	function switchProject(id: string) {
		if (!id || id === project.id) return;
		mobileNavigation = false;
		void goto(href({ project: id, view: 'videos' }));
	}
</script>

{#snippet navigation()}
	<Select.Root type="single" value={project.id} onValueChange={switchProject}>
		<Select.Trigger aria-label="Select project" class="mt-5 h-11 w-full border-sidebar-border bg-sidebar-accent/30 text-sidebar-foreground dark:border-sidebar-border dark:bg-sidebar-accent/30">
			<FolderOpen class="text-sidebar-primary" />
			<span class="min-w-0 flex-1 truncate text-left">{project.name}</span>
		</Select.Trigger>
		<Select.Content>
			{#each projects as item (item.id)}<Select.Item value={item.id} label={item.name}>{item.name}</Select.Item>{/each}
		</Select.Content>
	</Select.Root>

	<nav aria-label="Workspace navigation" class="mt-7 flex flex-col gap-1">
		{#each sections as { view, label, icon: Icon } (view)}
			<Button
				href={href({ view })}
				variant="ghost"
				aria-current={activeSection === view ? 'page' : undefined}
				class="h-10 w-full justify-start gap-2.5 px-3 text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground dark:hover:bg-sidebar-accent aria-[current=page]:bg-sidebar-accent aria-[current=page]:text-sidebar-primary"
				onclick={() => (mobileNavigation = false)}
			>
				<Icon aria-hidden="true" />
				{label}
				{#if view === 'jobs' && activeJobs}<i class="ml-auto size-1.5 rounded-full bg-sidebar-primary" aria-label="Active jobs"></i>{/if}
			</Button>
		{/each}
		<Button
			href={agentHref(project.id)}
			variant="ghost"
			class="h-10 w-full justify-start gap-2.5 px-3 text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground dark:hover:bg-sidebar-accent"
			onclick={() => (mobileNavigation = false)}
		>
			<MessageCircle aria-hidden="true" />
			Agent
		</Button>
	</nav>
{/snippet}

<div class="min-h-dvh bg-muted/30 md:grid md:grid-cols-[14rem_minmax(0,1fr)]">
	<aside class="sticky top-0 hidden h-dvh flex-col border-r border-sidebar-border bg-sidebar px-4 py-6 text-sidebar-foreground md:flex">
		<a href={resolve('/')} class="flex items-center gap-2.5 rounded-md px-2 font-semibold tracking-tight">
			<span class="grid size-7 place-items-center rounded-md bg-sidebar-primary text-sidebar-primary-foreground"><Film class="size-4" /></span>
			Anemo Studio
		</a>
		{@render navigation()}
		<a href={resolve('/')} class="mt-auto flex items-center gap-2 px-3 pt-6 text-sm text-sidebar-foreground/85 hover:text-sidebar-primary">
			<ArrowLeft class="size-3.5" /> All projects
		</a>
	</aside>

	<main class="min-w-0">
		<header class="border-b bg-background">
			<div class="mx-auto flex min-h-15 max-w-7xl items-center justify-between gap-3 px-4 sm:px-7">
				<div class="flex min-w-0 items-center gap-2 text-sm text-muted-foreground">
					<Dialog.Root bind:open={mobileNavigation}>
						<Dialog.Trigger class="grid size-8 shrink-0 place-items-center rounded-md border md:hidden" aria-label="Open navigation"><Menu class="size-4" /></Dialog.Trigger>
						<Dialog.Content class="border-sidebar-border bg-sidebar text-sidebar-foreground">
							<Dialog.Title>Workspace navigation</Dialog.Title>
							{@render navigation()}
							<Button href={resolve('/')} size="sm" variant="ghost" onclick={() => (mobileNavigation = false)}>All projects</Button>
						</Dialog.Content>
					</Dialog.Root>
					<span class="hidden sm:inline">Workspace</span>
					<ChevronRight class="hidden size-3 sm:block" />
					<span class="truncate font-medium text-foreground">{pageTitle}</span>
				</div>
				<div class="flex shrink-0 items-center gap-2">
					<Button href={`${resolve('/')}#project-name`} variant="outline" size="sm" class="hidden sm:inline-flex"><Plus /> New project</Button>
					<Button href={settingsHref()} variant="outline" size="sm">Settings</Button>
					<Button variant="outline" size="icon-sm" aria-label="Toggle color theme" onclick={toggleMode}>
						<Moon class="dark:hidden" /><Sun class="hidden dark:inline" />
					</Button>
				</div>
			</div>
		</header>

		<div class="mx-auto max-w-7xl px-4 py-7 sm:px-7 sm:py-9">
			{#if issue && (route.view !== 'videos' || !connected)}
				<div class="mb-5 flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-card px-4 py-2 text-sm">
					<p role="status" class="text-muted-foreground">{issue}</p>
					{#if !connected}<Button variant="outline" size="sm" onclick={refresh}>Retry</Button>{/if}
				</div>
			{/if}
			{#if route.view === 'videos'}
				<VideoLibrary projectId={project.id} projectName={project.name} {projects} {href} onVideosChanged={refreshAfterVideoChange} />
			{:else if route.view === 'overview'}
				<VideoLibrary projectId={project.id} projectName={project.name} {projects} {href} onVideosChanged={refreshAfterVideoChange}>
					{#snippet overview()}
						<div class="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
							{#each [
									{ title: 'Videos', count: detail?.videos.length, view: 'videos' },
									{ title: 'Datasets', count: hasProjectDetails ? detail?.datasets.length : undefined, view: 'datasets' },
									{ title: 'Models', count: hasProjectDetails ? detail?.models.length : undefined, view: 'models' },
									{ title: 'Jobs', count: detail?.jobs.length, view: 'jobs' }
							] as stat (stat.view)}
								<Card.Root size="sm">
									<Card.Content>
										<a class="block rounded-sm hover:underline" href={href({ view: stat.view as Route['view'] })}>
											<div class="text-sm text-muted-foreground">{stat.title}</div>
											<div class="mt-1 text-2xl font-semibold tabular-nums">{stat.count ?? '—'}</div>
										</a>
									</Card.Content>
								</Card.Root>
							{/each}
						</div>
					{/snippet}
				</VideoLibrary>
				<Card.Root size="sm" class="mt-5">
					<Card.Header>
						<h2 class="text-base font-semibold">Recent jobs</h2>
						<Card.Action><Button href={href({ view: 'jobs' })} variant="ghost" size="sm">Open queue</Button></Card.Action>
					</Card.Header>
					<Card.Content>
						{#each detail?.jobs.slice(0, 4) ?? [] as job (job.id)}
							<div class="flex items-center justify-between gap-3 border-b py-2 last:border-0">
								<span>{jobLabel(job)}</span><Badge variant="secondary">{readable(job.status)}</Badge>
							</div>
						{:else}
							<p class="text-muted-foreground">{loading ? 'Loading jobs…' : 'No recent jobs.'}</p>
						{/each}
					</Card.Content>
				</Card.Root>
			{:else if loading || !detail}
				<p role="status" class="text-sm text-muted-foreground">Loading workspace…</p>
			{:else if route.view === 'video'}
				{#if currentVideo}
					{#key currentVideo.id}
						<VideoDesk {detail} video={currentVideo} citedFrame={route.frame} {refresh} {href} />
					{/key}
				{:else}
					<h1 class="mb-4 text-3xl font-semibold">Video unavailable</h1>
					<Button href={href({ view: 'videos' })} variant="outline">Video library</Button>
				{/if}
			{:else if route.view === 'datasets' && route.build}
				{#key route.build}<FishWorkspace {detail} buildId={route.build} videoId={route.video} {refresh} {href} />{/key}
			{:else}
				<Resources {detail} view={route.view} {refresh} {href} />
			{/if}
		</div>
	</main>
</div>
