<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { onMount } from 'svelte';
	import ArrowLeft from '@lucide/svelte/icons/arrow-left';
	import Boxes from '@lucide/svelte/icons/boxes';
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import Database from '@lucide/svelte/icons/database';
	import FileText from '@lucide/svelte/icons/file-text';
	import Film from '@lucide/svelte/icons/film';
	import FolderOpen from '@lucide/svelte/icons/folder-open';
	import LayoutDashboard from '@lucide/svelte/icons/layout-dashboard';
	import Menu from '@lucide/svelte/icons/menu';
	import PanelLeftClose from '@lucide/svelte/icons/panel-left-close';
	import PanelLeftOpen from '@lucide/svelte/icons/panel-left-open';
	import Workflow from '@lucide/svelte/icons/workflow';
	import FishWorkspace from '#lib/components/FishWorkspace.svelte';
	import ProjectDocs from '#lib/components/ProjectDocs.svelte';
	import Resources from '#lib/components/Resources.svelte';
	import VideoDesk from '#lib/components/VideoDesk.svelte';
	import VideoLibrary from '#lib/components/VideoLibrary.svelte';
	import WorkspaceActions from '#lib/components/WorkspaceActions.svelte';
	import { Badge } from '#lib/components/ui/badge/index.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import * as Select from '#lib/components/ui/select/index.js';
	import { api, ApiError, isActive, jobLabel, projectUrl, readable } from '#lib/domain.js';
	import type { Detail, Job, Project, Route, Video } from '#lib/domain.js';
	import { provideWorkerAvailability } from '#lib/worker-availability.svelte.js';

	provideWorkerAvailability();

	let { project, projects, route, onNewProject }: {
		project: Project; projects: Project[]; route: Route; onNewProject: () => void;
	} = $props();
	const sections = [
		{ view: 'overview', label: 'Overview', icon: LayoutDashboard },
		{ view: 'videos', label: 'Video library', icon: Film },
		{ view: 'datasets', label: 'Datasets', icon: Database },
		{ view: 'models', label: 'Model registry', icon: Boxes },
		{ view: 'docs', label: 'Docs', icon: FileText },
		{ view: 'jobs', label: 'Job queue', icon: Workflow }
	] as const;
	const pageTitles = {
		overview: 'Project overview', videos: 'Video library', video: 'Video workspace',
		datasets: 'Datasets', models: 'Model registry', docs: 'Docs', jobs: 'Job queue'
	};
	const sidebarPreference = 'anemo:workspace:sidebar-collapsed';
	const navButton = 'relative h-10 w-full gap-2.5 text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground dark:hover:bg-sidebar-accent aria-[current=page]:bg-sidebar-accent aria-[current=page]:text-sidebar-primary';

	let detail = $state.raw<Detail | null>(null);
	let loading = $state(true);
	let issue = $state('');
	let hasProjectDetails = $state(false);
	let connected = $state(true);
	let mobileNavigation = $state(false);
	let sidebarCollapsed = $state(false);
	let disposed = false;
	let polling: ReturnType<typeof setTimeout> | undefined;
	let inFlight: Promise<void> | undefined;
	let controller: AbortController | undefined;

	const pageTitle = $derived(pageTitles[route.view]);
	const activeSection = $derived(route.view === 'video' ? 'videos' : route.view);
	const currentVideo = $derived(detail?.videos.find(({ id }) => id === route.video));
	const activeJobs = $derived(detail?.jobs.some((job) => isActive(job) || job.status === 'processing') ?? false);
	const sidebarAction = $derived(sidebarCollapsed ? 'Expand workspace sidebar' : 'Collapse workspace sidebar');

	function toggleSidebar() {
		sidebarCollapsed = !sidebarCollapsed;
		try {
			localStorage.setItem(sidebarPreference, String(sidebarCollapsed));
		} catch {
			// The current workspace still supports the preference when storage is disabled.
		}
	}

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
		try {
			sidebarCollapsed = localStorage.getItem(sidebarPreference) === 'true';
		} catch {
			// Use the default when storage is disabled.
		}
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

{#snippet navigation(compact = false)}
	<Select.Root type="single" value={project.id} onValueChange={switchProject}>
		<Select.Trigger
			aria-label={compact ? `Select project (${project.name})` : 'Select project'}
			title={compact ? project.name : undefined}
			class={['mt-5 h-10 w-full border-sidebar-border bg-sidebar-accent/30 text-sidebar-foreground dark:border-sidebar-border dark:bg-sidebar-accent/30', compact && 'justify-center px-0 [&>svg:last-child]:hidden']}
		>
			<FolderOpen class="text-sidebar-primary" aria-hidden="true" />
			{#if !compact}<span class="min-w-0 flex-1 truncate text-left">{project.name}</span>{/if}
		</Select.Trigger>
		<Select.Content>
			{#each projects as item (item.id)}<Select.Item value={item.id} label={item.name}>{item.name}</Select.Item>{/each}
		</Select.Content>
	</Select.Root>

	<nav aria-label="Workspace navigation" class="mt-5 flex flex-col gap-1">
		{#each sections as { view, label, icon: Icon } (view)}
			<Button
				href={href({ view })}
				variant="ghost"
				aria-current={activeSection === view ? 'page' : undefined}
				aria-label={compact ? (view === 'jobs' && activeJobs ? `${label}, active jobs` : label) : undefined}
				title={compact ? label : undefined}
				class={`${navButton} ${compact ? 'px-0' : 'justify-start px-3'}`}
				onclick={() => (mobileNavigation = false)}
			>
				<Icon aria-hidden="true" />
				{#if !compact}{label}{/if}
				{#if view === 'jobs' && activeJobs}
					<span class={['size-1.5 rounded-full bg-sidebar-primary', compact ? 'absolute top-2 right-2' : 'ml-auto']} aria-hidden="true"></span>
					{#if !compact}<span class="sr-only">Active jobs</span>{/if}
				{/if}
			</Button>
		{/each}
	</nav>
{/snippet}

<div class={['min-h-dvh bg-muted/30', sidebarCollapsed
	? '@min-[40rem]/workspace:grid @min-[40rem]/workspace:grid-cols-[4rem_minmax(0,1fr)]'
	: '@3xl/workspace:grid @3xl/workspace:grid-cols-[14rem_minmax(0,1fr)]']}>
	<aside
		id="workspace-sidebar"
		aria-label="Project sidebar"
		class={['sticky top-0 hidden h-dvh flex-col border-r border-sidebar-border bg-sidebar text-sidebar-foreground', sidebarCollapsed ? '@min-[40rem]/workspace:flex' : '@3xl/workspace:flex']}
	>
		<div class={['flex h-16 shrink-0 items-center border-b border-sidebar-border', sidebarCollapsed ? 'justify-center' : 'px-4']}>
			<a href={resolve('/')} aria-label="Anemo Studio" title={sidebarCollapsed ? 'Anemo Studio' : undefined} class="flex items-center gap-2.5 rounded-md font-semibold tracking-tight focus-visible:outline-2 focus-visible:outline-ring">
				<span class="grid size-8 shrink-0 place-items-center rounded-md bg-sidebar-primary text-sidebar-primary-foreground"><Film class="size-4" aria-hidden="true" /></span>
				{#if !sidebarCollapsed}Anemo Studio{/if}
			</a>
		</div>
		<div class={['flex min-h-0 flex-1 flex-col overflow-y-auto pb-5', sidebarCollapsed ? 'px-2.5' : 'px-4']}>
			{@render navigation(sidebarCollapsed)}
			<div class="mt-auto pt-5">
				<Button href={resolve('/')} variant="ghost" aria-label="All projects" title={sidebarCollapsed ? 'All projects' : undefined} class={`${navButton} ${sidebarCollapsed ? 'px-0' : 'justify-start px-3'}`}>
					<ArrowLeft aria-hidden="true" />
					{#if !sidebarCollapsed}All projects{/if}
				</Button>
			</div>
		</div>
	</aside>

	<main class="min-w-0">
		<header class="flex h-16 items-center border-b bg-background">
			<div class="mx-auto flex w-full max-w-7xl items-center justify-between gap-3 px-4 sm:px-7">
				<div class="flex min-w-0 items-center gap-2 text-sm text-muted-foreground">
					<Dialog.Root bind:open={mobileNavigation}>
						<Dialog.Trigger class={['grid size-8 shrink-0 place-items-center rounded-md border', sidebarCollapsed ? '@min-[40rem]/workspace:hidden' : '@3xl/workspace:hidden']} aria-label="Open navigation"><Menu class="size-4" /></Dialog.Trigger>
						<Dialog.Content class="border-sidebar-border bg-sidebar text-sidebar-foreground">
							<Dialog.Title>Workspace navigation</Dialog.Title>
							{@render navigation()}
							<Button href={resolve('/')} size="sm" variant="ghost" onclick={() => (mobileNavigation = false)}>All projects</Button>
						</Dialog.Content>
					</Dialog.Root>
					<Button
						variant="ghost"
						size="icon-sm"
						class={['hidden', sidebarCollapsed ? '@min-[40rem]/workspace:inline-flex' : '@3xl/workspace:inline-flex']}
						aria-label={sidebarAction}
						title={sidebarAction}
						aria-expanded={!sidebarCollapsed}
						aria-controls="workspace-sidebar"
						onclick={toggleSidebar}
					>
						{#if sidebarCollapsed}<PanelLeftOpen aria-hidden="true" />{:else}<PanelLeftClose aria-hidden="true" />{/if}
					</Button>
					<span class="hidden sm:inline">Workspace</span>
					<ChevronRight class="hidden size-3 sm:block" />
					<span class="truncate font-medium text-foreground">{pageTitle}</span>
				</div>
				<WorkspaceActions projectId={project.id} {onNewProject} />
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
				<VideoLibrary projectId={project.id} projectName={project.name} {projects} jobs={detail?.jobs} {href} onVideosChanged={refreshAfterVideoChange} />
			{:else if route.view === 'overview'}
				<VideoLibrary projectId={project.id} projectName={project.name} {projects} jobs={detail?.jobs} {href} onVideosChanged={refreshAfterVideoChange}>
					{#snippet overview()}
						<div class="mb-5 grid grid-cols-2 gap-3 @5xl/workspace:grid-cols-4">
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
			{:else if route.view === 'docs'}
				<ProjectDocs projectId={project.id} />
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
