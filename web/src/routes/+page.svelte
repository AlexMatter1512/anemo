<script lang="ts">
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { onMount, untrack } from 'svelte';
	import ArrowUpRight from '@lucide/svelte/icons/arrow-up-right';
	import Film from '@lucide/svelte/icons/film';
	import FolderOpen from '@lucide/svelte/icons/folder-open';
	import Search from '@lucide/svelte/icons/search';
	import ProjectWorkspace from '#lib/components/ProjectWorkspace.svelte';
	import ResourceDialog from '#lib/components/ResourceDialog.svelte';
	import WorkspaceActions from '#lib/components/WorkspaceActions.svelte';
	import { legacyAgentHref } from '#lib/agent-chat.svelte.js';
	import { getAgentSidebar } from '#lib/agent-sidebar.svelte.js';
	import type { Project, Route, View } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { Input } from '#lib/components/ui/input/index.js';

	const createdDate = new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeZone: 'UTC' });
	const sidebar = getAgentSidebar();
	let projects = $state.raw<Project[] | null | undefined>(undefined);
	let query = $state('');
	let creating = $state(false);
	let name = $state('');
	let submitting = $state(false);
	let formError = $state<{ message: string; invalidName: boolean } | null>(null);
	let mounted = $state(false);
	const views: View[] = ['overview', 'videos', 'video', 'datasets', 'models', 'docs', 'jobs'];
	const route = $derived.by((): Route => {
		const query = mounted ? page.url.searchParams : null;
		const view = query?.get('view') as View | null | undefined;
		const frame = query?.get('frame');
		const frameIndex = frame && /^\d+$/.test(frame) ? Number(frame) : NaN;
		return {
			project: query?.get('project') ?? '',
			view: view && views.includes(view) ? view : 'videos',
			video: query?.get('video') ?? '',
			build: query?.get('build') ?? '',
			frame: Number.isSafeInteger(frameIndex) ? frameIndex : undefined
		};
	});
	const selectedProject = $derived(projects?.find((project) => project.id === route.project));
	const matchingProjects = $derived(projects?.filter((project) =>
		project.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())) ?? []);

	function requestProjects(init?: RequestInit) {
		return fetch('/api/projects', {
			...init,
			cache: 'no-store',
			signal: AbortSignal.timeout(5_000)
		});
	}

	async function loadProjects() {
		projects = undefined;
		try {
			const response = await requestProjects();
			const records: Project[] | null = response.ok ? await response.json() : null;
			projects = Array.isArray(records) ? records : null;
		} catch {
			projects = null;
		}
	}

	onMount(() => {
		mounted = true;
		void loadProjects();
		const params = page.url.searchParams;
		const chatId = params.get('chat');
		if (params.get('agent') === '1' && !params.get('project') && chatId) {
			const original = page.url.href;
			void legacyAgentHref('', chatId).then((href) => {
				if (page.url.href === original) void goto(href, { replaceState: true });
			});
		}
	});

	$effect(() => {
		const projectId = selectedProject?.id ?? '';
		const chatId = projectId ? page.url.searchParams.get('chat') ?? '' : '';
		untrack(() => sidebar.setWorkspace(projectId, chatId));
	});

	async function createProject(event: SubmitEvent) {
		event.preventDefault();
		if (submitting || !projects || !name.trim()) return;

		submitting = true;
		formError = null;
		try {
			const response = await requestProjects({
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ name: name.trim() })
			});
			if (response.status === 422) {
				formError = {
					message: 'Enter a project name between 1 and 140 characters.',
					invalidName: true
				};
				return;
			}
			if (!response.ok) throw new Error('Project creation failed');

			const project: Project = await response.json();
			projects = [project, ...projects];
			name = '';
			query = '';
			creating = false;
		} catch {
			formError = {
				message: 'Couldn’t confirm project creation. Reload the list before trying again.',
				invalidName: false
			};
		} finally {
			submitting = false;
		}
	}

	function startProject() {
		formError = null;
		creating = true;
	}
</script>

<svelte:head>
	<title>{selectedProject?.name ?? 'Projects'} | Anemo Studio</title>
</svelte:head>

{#if selectedProject}
	{#key selectedProject.id}
		<ProjectWorkspace project={selectedProject} projects={projects ?? []} {route} onNewProject={startProject} />
	{/key}
{:else}
<div class="min-h-screen bg-muted/30">
	<header class="border-b bg-background">
		<div class="mx-auto flex h-16 max-w-6xl items-center justify-between gap-4 px-5 sm:px-8">
			<a href={resolve('/')} class="flex min-w-0 items-center gap-2.5 rounded-md font-semibold tracking-tight">
				<span class="grid size-8 shrink-0 place-items-center rounded-md bg-primary text-primary-foreground"><Film class="size-4" aria-hidden="true" /></span>
				<span class="truncate">Anemo Studio</span>
			</a>
			<WorkspaceActions canCreate={projects != null} onNewProject={startProject} />
		</div>
	</header>

	<main class="mx-auto max-w-6xl px-5 py-8 sm:px-8 sm:py-12">
		{#if route.project}
			<Button href={resolve('/')} size="sm" variant="outline" class="mb-5 gap-2">
				<span aria-hidden="true">←</span> All projects
			</Button>
			{#if projects === undefined}
				<p role="status" class="text-sm text-muted-foreground">Loading project…</p>
			{:else if projects === null}
				<div class="rounded-xl border bg-card p-5 text-sm">
					<p role="alert" class="text-muted-foreground">Couldn’t load the project.</p>
					<Button variant="outline" size="sm" class="mt-3" onclick={loadProjects}>Retry</Button>
				</div>
			{:else}
				<h1 class="text-3xl font-semibold tracking-tight">Project unavailable</h1>
				<p class="mt-2 text-sm text-muted-foreground">Choose a project from the list.</p>
			{/if}
		{:else}
			<h1 class="mb-6 text-3xl font-semibold tracking-tight">Projects</h1>
			{#if projects === undefined}
				<Card.Root size="sm"><Card.Content><p role="status" class="text-sm text-muted-foreground">Loading projects…</p></Card.Content></Card.Root>
			{:else if projects === null}
				<Card.Root size="sm">
					<Card.Content class="flex flex-wrap items-center justify-between gap-3 text-sm">
						<p role="alert">Couldn’t load projects.</p>
						<Button variant="outline" size="sm" onclick={loadProjects}>Retry</Button>
					</Card.Content>
				</Card.Root>
			{:else if projects.length === 0}
				<Card.Root>
					<Card.Content class="grid justify-items-center gap-2 py-8 text-center">
						<FolderOpen class="mb-1 size-7 text-muted-foreground" aria-hidden="true" />
						<h2 class="font-semibold">No projects yet</h2>
						<p class="text-sm text-muted-foreground">Create a project to organize your videos and datasets.</p>
					</Card.Content>
				</Card.Root>
			{:else}
				<div class="relative mb-4 max-w-sm">
					<Search class="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
					<Input type="search" aria-label="Search projects" placeholder="Search projects" class="bg-background pl-9" bind:value={query} />
				</div>
				{#if matchingProjects.length}
					<ul class="grid gap-3 @min-[40rem]/workspace:grid-cols-2 @5xl/workspace:grid-cols-3" aria-label="Projects">
						{#each matchingProjects as project (project.id)}
							<li class="min-w-0">
								<Card.Root class="h-full gap-0 py-0 hover:border-primary/40 focus-within:ring-2 focus-within:ring-ring">
									<a href={`${resolve('/')}?project=${encodeURIComponent(project.id)}`} class="group grid h-full gap-4 rounded-xl p-4 outline-none sm:p-5" aria-label={project.name}>
										<div class="flex items-start justify-between gap-3" aria-hidden="true">
											<span class="grid size-10 place-items-center rounded-lg bg-accent text-accent-foreground"><FolderOpen class="size-5" /></span>
											<ArrowUpRight class="mt-1 size-4 text-muted-foreground group-hover:text-foreground" />
										</div>
										<div class="min-w-0 self-end">
											<h2 class="font-semibold wrap-break-word">{project.name}</h2>
											<p class="mt-1 text-sm text-muted-foreground">Created <time datetime={project.created_at}>{createdDate.format(new Date(project.created_at))}</time></p>
										</div>
									</a>
								</Card.Root>
							</li>
						{/each}
					</ul>
				{:else}
					<Card.Root size="sm"><Card.Content class="flex flex-wrap items-center justify-between gap-3 text-sm">
						<p role="status" class="text-muted-foreground">No matching projects.</p>
						<Button variant="outline" size="sm" onclick={() => (query = '')}>Clear search</Button>
					</Card.Content></Card.Root>
				{/if}
			{/if}
		{/if}
	</main>
</div>
{/if}

{#if creating}
	<ResourceDialog title="New project" busy={submitting} close={() => (creating = false)}>
		<form class="grid gap-4" onsubmit={createProject}>
			<label class="grid gap-1.5 text-sm font-medium">
				Project name
				<Input name="name" bind:value={name} required maxlength={140} disabled={submitting}
					aria-invalid={formError?.invalidName || undefined}
					aria-describedby={formError?.invalidName ? 'create-project-error' : undefined} />
			</label>
			{#if formError}<p id="create-project-error" role="alert" class="text-sm text-destructive">{formError.message}</p>{/if}
			<div class="flex justify-end"><Button type="submit" disabled={submitting || !name.trim()}>
				{submitting ? 'Creating…' : 'Create project'}
			</Button></div>
		</form>
	</ResourceDialog>
{/if}
