<script lang="ts">
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { toggleMode } from 'mode-watcher';
	import ProjectWorkspace from '#lib/components/ProjectWorkspace.svelte';
	import type { Project, Route, View } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import * as Table from '#lib/components/ui/table/index.js';

	const createdDate = new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeZone: 'UTC' });
	let projects = $state.raw<Project[] | null | undefined>(undefined);
	let name = $state('');
	let submitting = $state(false);
	let formError = $state<{ message: string; invalidName: boolean } | null>(null);
	let mounted = $state(false);
	const views: View[] = ['overview', 'videos', 'video', 'datasets', 'models', 'jobs'];
	const route = $derived.by((): Route => {
		const query = mounted ? page.url.searchParams : null;
		const view = query?.get('view') as View | null | undefined;
		return {
			project: query?.get('project') ?? '',
			view: view && views.includes(view) ? view : 'videos',
			video: query?.get('video') ?? '',
			build: query?.get('build') ?? ''
		};
	});
	const selectedProject = $derived(projects?.find((project) => project.id === route.project));

	function requestProjects(init?: RequestInit) {
		return fetch('/api/projects', {
			...init,
			cache: 'no-store',
			signal: AbortSignal.timeout(5_000)
		});
	}

	async function loadProjects() {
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
	});

	async function createProject(event: SubmitEvent) {
		event.preventDefault();
		if (submitting || projects === undefined) return;

		submitting = true;
		formError = null;
		try {
			const response = await requestProjects({
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ name })
			});
			if (response.status === 422) {
				formError = {
					message: 'Enter a project name between 1 and 140 characters.',
					invalidName: true
				};
				return;
			}
			if (!response.ok) throw new Error('Project creation failed');

			name = '';
			await loadProjects();
		} catch {
			formError = {
				message: 'Couldn’t confirm project creation. Reload the list before trying again.',
				invalidName: false
			};
		} finally {
			submitting = false;
		}
	}
</script>

<svelte:head>
	<title>{selectedProject?.name ?? 'Projects'} | Anemo Studio</title>
</svelte:head>

{#if selectedProject}
	{#key selectedProject.id}<ProjectWorkspace project={selectedProject} projects={projects ?? []} {route} />{/key}
{:else}
<div class="min-h-screen bg-muted/30">
	<header class="border-b bg-background">
		<div class="mx-auto flex h-16 max-w-4xl items-center justify-between gap-4 px-5 sm:px-8">
			<span class="font-semibold tracking-tight">Anemo Studio</span>
			<Button variant="outline" size="sm" onclick={toggleMode}>
				<span class="dark:hidden">Dark mode</span>
				<span class="hidden dark:inline">Light mode</span>
			</Button>
		</div>
	</header>

	<main class="mx-auto max-w-4xl px-5 py-10 sm:px-8 sm:py-14">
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
			<form onsubmit={createProject} class="mb-6">
				<div class="flex flex-col gap-3 sm:flex-row sm:items-end">
					<div class="grid w-full gap-2 sm:max-w-sm">
						<label for="project-name" class="text-sm font-medium">Project name</label>
						<Input
							id="project-name"
							name="name"
							type="text"
							bind:value={name}
							required
							disabled={submitting}
							aria-invalid={formError?.invalidName || undefined}
							aria-describedby={formError?.invalidName ? 'create-project-error' : undefined}
						/>
					</div>
					<Button
						type="submit"
						size="sm"
						class="self-start sm:self-auto"
						disabled={submitting || projects === undefined}
					>
						{submitting ? 'Creating…' : 'Create project'}
					</Button>
				</div>
				{#if formError}
					<p id="create-project-error" role="alert" class="mt-2 text-sm text-destructive">
						{formError.message}
					</p>
				{/if}
			</form>

			<div class="overflow-hidden rounded-xl border bg-card text-card-foreground shadow-xs">
				<Table.Root class="table-fixed" aria-label="Projects">
					<Table.Header class="bg-muted/50">
						<Table.Row>
							<Table.Head scope="col" class="px-4">Name</Table.Head>
							<Table.Head scope="col" class="w-36 px-4 text-right sm:w-44">Created</Table.Head>
						</Table.Row>
					</Table.Header>
					<Table.Body>
						{#if projects === undefined}
							<Table.Row>
								<Table.Cell colspan={2} class="px-4 py-6 text-muted-foreground">
									<span role="status">Loading projects…</span>
								</Table.Cell>
							</Table.Row>
						{:else if projects === null}
							<Table.Row>
								<Table.Cell colspan={2} class="px-4 py-6 whitespace-normal text-muted-foreground">
									Couldn’t load projects. Check that the API is running and reload.
								</Table.Cell>
							</Table.Row>
						{:else}
							{#each projects as project (project.id)}
								<Table.Row>
									<Table.Cell class="px-4 py-3 whitespace-normal wrap-break-word font-medium">
										<a
											href={`${resolve('/')}?project=${encodeURIComponent(project.id)}`}
											class="rounded-sm text-primary underline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-ring dark:text-sidebar-primary"
										>{project.name}</a>
									</Table.Cell>
									<Table.Cell class="px-4 py-3 text-right text-muted-foreground">
										<time datetime={project.created_at}>{createdDate.format(new Date(project.created_at))}</time>
									</Table.Cell>
								</Table.Row>
							{:else}
								<Table.Row>
									<Table.Cell colspan={2} class="px-4 py-6 text-muted-foreground">No projects yet.</Table.Cell>
								</Table.Row>
							{/each}
						{/if}
					</Table.Body>
				</Table.Root>
			</div>
		{/if}
	</main>
</div>
{/if}
