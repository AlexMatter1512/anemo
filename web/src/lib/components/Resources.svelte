<script lang="ts">
	import { goto } from '$app/navigation';
	import ArrowUpRightIcon from '@lucide/svelte/icons/arrow-up-right';
	import BoxesIcon from '@lucide/svelte/icons/boxes';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import DatabaseIcon from '@lucide/svelte/icons/database';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import UploadIcon from '@lucide/svelte/icons/upload';
	import WorkflowIcon from '@lucide/svelte/icons/workflow';
	import { api, date, errorText, isActive, jobLabel, readable, type Detail, type Job, type Model, type Route } from '#lib/domain.js';
	import { Badge } from '#lib/components/ui/badge/index.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Progress } from '#lib/components/ui/progress/index.js';
	import * as Table from '#lib/components/ui/table/index.js';
	import DatasetPreview from '#lib/components/DatasetPreview.svelte';
	import JobWorkerMessage from '#lib/components/JobWorkerMessage.svelte';
	import ModelDetails from '#lib/components/ModelDetails.svelte';
	import ResourceFormDialog from '#lib/components/ResourceForm.svelte';
	import WorkerAvailabilityCard from '#lib/components/WorkerAvailabilityCard.svelte';
	import { modelGroups, resourceStatusClass, type ResourceForm } from '#lib/components/resource-ui.js';

	let { detail, view, refresh, href }: {
		detail: Detail;
		view: 'datasets' | 'models' | 'jobs';
		refresh: () => Promise<void>;
		href: (route: Partial<Route>) => string;
	} = $props();

	let expanded = $state<string | null>(null);
	let form = $state<ResourceForm | null>(null);
	let selectedModel = $state<Model | null>(null);
	let pendingJob = $state<string | null>(null);
	let error = $state('');
	const titles = { datasets: 'Datasets', models: 'Model registry', jobs: 'Job queue' };
	const builds = $derived(detail.fish_builds ?? []);
	const jobs = $derived([...detail.jobs].sort((a, b) => b.created_at.localeCompare(a.created_at)));

	async function afterForm(type: ResourceForm['type']) {
		form = null;
		error = '';
		try {
			await refresh();
			if (type === 'train') await goto(href({ view: 'jobs' }));
		} catch (failure) {
			error = `The request was accepted. Could not refresh the project. ${errorText(failure)}`;
		}
	}

	async function act(job: Job, command: 'cancel' | 'retry') {
		if (pendingJob !== null) return;
		pendingJob = job.id;
		error = '';
		try {
			await api(`/jobs/${encodeURIComponent(job.id)}/${command}`, 'POST');
			await refresh();
		} catch (failure) {
			error = errorText(failure);
		} finally {
			pendingJob = null;
		}
	}
</script>

{#snippet status(value: string)}
	<Badge variant="outline" class={`border-transparent ${resourceStatusClass(value)}`}>{readable(value)}</Badge>
{/snippet}

<header class="mb-5 flex flex-wrap items-center justify-between gap-3">
	<h1 class="text-2xl font-semibold tracking-tight sm:text-3xl">{titles[view]}</h1>
	{#if view === 'models'}
		<div class="flex flex-wrap gap-2">
			<Button variant="outline" size="sm" onclick={() => (form = { type: 'train' })}>Fine-tune model</Button>
			<Button size="sm" onclick={() => (form = { type: 'import' })}><UploadIcon /> Import YOLO model</Button>
		</div>
	{:else if view === 'jobs' && jobs.length}
		<p class="text-sm tabular-nums text-muted-foreground">{jobs.length} {jobs.length === 1 ? 'job' : 'jobs'}</p>
	{/if}
</header>

{#if error}
	<p role="alert" class="mb-4 rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">{error}</p>
{/if}

{#if view === 'datasets'}
	<div class="grid gap-6">
		<section aria-label="Fish dataset builds" class="overflow-hidden rounded-xl border bg-card">
			<div class="flex flex-wrap items-center justify-between gap-3 px-5 py-4 sm:px-6">
				<h2 class="font-semibold">Fish dataset builds</h2>
				<Button href={href({view: 'datasets', build: 'new'})} size="sm" class="gap-2"><PlusIcon /> Create fish dataset</Button>
			</div>
			{#if builds.length}
				<ul class="divide-y border-t">
					{#each builds as build (build.id)}
						<li class="flex items-center gap-1 px-3 sm:gap-2 sm:px-4">
							<a href={href({view: 'datasets', build: build.id})} class="flex min-h-11 min-w-0 flex-1 items-center justify-between gap-2 rounded-md px-2 py-3 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset">
								<div class="min-w-0">
									<p class="truncate text-sm font-medium">{build.name}</p>
									<p class="truncate text-xs text-muted-foreground">{detail.videos.find((video) => video.id === build.video_id)?.name ?? 'Source video'}</p>
								</div>
								<span class="flex shrink-0 items-center gap-2">{@render status(build.status)} <ArrowUpRightIcon class="hidden size-4 text-primary sm:block dark:text-sidebar-primary" /></span>
							</a>
							<Button
								variant="ghost"
								size="icon"
								class="size-11 text-muted-foreground hover:text-destructive sm:size-9"
								aria-label={`Delete build ${build.name}`}
								title={`Delete build ${build.name}`}
								onclick={() => (form = { type: 'delete-build', build })}
							><Trash2Icon /></Button>
						</li>
					{/each}
				</ul>
			{:else}
				<p class="border-t px-5 py-6 text-sm text-muted-foreground sm:px-6">Create a fish dataset from a video to review tracks and publish labeled frames.</p>
			{/if}
		</section>

		<section aria-label="Published datasets" class="min-w-0 overflow-hidden rounded-xl border bg-card">
			<div class="flex flex-wrap items-center justify-between gap-3 px-5 py-4 sm:px-6">
				<h2 class="font-semibold">Published datasets</h2>
				{#if detail.datasets.length}
					<div class="flex flex-wrap gap-2">
						{#if detail.datasets.length > 1}
							<Button variant="outline" size="sm" onclick={() => (form = { type: 'merge' })}>Merge datasets</Button>
						{/if}
						<Button variant="outline" size="sm" onclick={() => (form = { type: 'train' })}>Fine-tune model</Button>
					</div>
				{/if}
			</div>
			{#if detail.datasets.length}
				<div class="border-t">
					<Table.Root class="min-w-[36rem]" aria-label="Published datasets">
						<Table.Header class="bg-muted/35">
							<Table.Row>
								<Table.Head scope="col" class="pl-5 sm:pl-6">Dataset</Table.Head>
								<Table.Head scope="col">Source</Table.Head>
								<Table.Head scope="col">Frames</Table.Head>
								<Table.Head scope="col">Published</Table.Head>
								<Table.Head scope="col" class="pr-5 text-right sm:pr-6">Actions</Table.Head>
							</Table.Row>
						</Table.Header>
						<Table.Body>
							{#each detail.datasets as dataset (dataset.id)}
								{@const open = expanded === dataset.id}
								{@const panel = `dataset-preview-${dataset.id}`}
								{@const video = detail.videos.find((item) => item.id === dataset.video_id)}
								{@const build = builds.find((item) => item.dataset_id === dataset.id)}
								{@const sources = (dataset.dataset_ids ?? []).map((id) => detail.datasets.find((item) => item.id === id)?.name ?? 'Deleted dataset')}
								<Table.Row>
									<Table.Cell class="pl-5 sm:pl-6">
									<button type="button" aria-expanded={open} aria-controls={open ? panel : undefined} onclick={() => (expanded = open ? null : dataset.id)} class="flex items-center gap-1.5 rounded p-1 text-left text-sm font-medium hover:text-primary focus-visible:ring-2 focus-visible:ring-ring dark:hover:text-foreground">
											<ChevronRightIcon class={['size-4 shrink-0 transition-transform', open && 'rotate-90']} />
											<span>
												{dataset.name}
												{#if build?.status === 'needs_footage'}<small class="block font-normal text-muted-foreground">More footage needed for training</small>{/if}
											</span>
										</button>
									</Table.Cell>
									<Table.Cell class="max-w-44 truncate text-muted-foreground">{video?.name ?? (sources.length ? 'Merged dataset' : '—')}</Table.Cell>
									<Table.Cell class="tabular-nums">{dataset.frame_count.toLocaleString()}</Table.Cell>
									<Table.Cell class="text-muted-foreground"><time datetime={dataset.created_at}>{date(dataset.created_at)}</time></Table.Cell>
									<Table.Cell class="pr-5 text-right sm:pr-6">
										<Button variant="ghost" size="sm" onclick={() => (form = { type: 'rename', dataset })} aria-label={`Rename dataset ${dataset.name}`}>Rename</Button>
										<Button variant="ghost" size="sm" onclick={() => (form = { type: 'delete', dataset })} aria-label={`Delete dataset ${dataset.name}`}>Delete</Button>
									</Table.Cell>
								</Table.Row>
								{#if open}
									<Table.Row class="bg-muted/25 hover:bg-muted/25">
										<Table.Cell colspan={5} class="p-0 whitespace-normal">
											<div id={panel} class="grid gap-3 p-5 sm:px-6">
												<DatasetPreview projectId={detail.id} {dataset} />
												{#if sources.length}<p class="text-sm text-muted-foreground"><strong class="text-foreground">Source datasets</strong> {sources.join(', ')}</p>{/if}
												{#if video || build}
													<div class="flex flex-wrap gap-2">
														{#if video}<Button href={href({view: 'video', video: video.id})} variant="outline" size="sm">Open source video <ArrowUpRightIcon /></Button>{/if}
														{#if build}<Button href={href({view: 'datasets', build: build.id})} variant="outline" size="sm">Open build <ArrowUpRightIcon /></Button>{/if}
													</div>
												{/if}
											</div>
										</Table.Cell>
									</Table.Row>
								{/if}
							{/each}
						</Table.Body>
					</Table.Root>
				</div>
			{:else}
				<div class="grid justify-items-center gap-2 border-t p-9 text-center">
				<DatabaseIcon class="mb-1 size-6 text-primary dark:text-sidebar-primary" />
					<h3 class="text-sm font-medium">No published datasets</h3>
					<Button href={href({view: 'videos'})} variant="outline" size="sm" class="mt-2">Open video library</Button>
				</div>
			{/if}
		</section>
	</div>
{:else if view === 'models'}
	<section aria-label="Model registry" class="rounded-xl border bg-card">
		{#if detail.models.length}
			<div class="grid gap-6 p-5 sm:px-6">
				{#each modelGroups as group (group.id)}
					{@const entries = detail.models.filter((model) => model.group === group.id)}
					{#if entries.length}
						<section aria-label={group.name}>
							<h2 class="mb-3 text-sm font-medium">{group.name}</h2>
								<div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
									{#each entries as model (model.id)}
									<button type="button" onclick={() => (selectedModel = model)} class="grid min-w-0 gap-2 rounded-lg border bg-background p-4 text-left transition-colors hover:border-ring/40 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring">
										<span class="flex size-8 items-center justify-center rounded-md bg-accent text-accent-foreground"><BoxesIcon class="size-4" /></span>
											<strong class="break-words text-sm font-semibold">{model.name}</strong>
											<span class="flex items-center justify-between gap-2 text-xs text-muted-foreground">
												<span>{model.origin === 'imported' ? 'Imported · ' : ''}{model.classes.length} {model.classes.length === 1 ? 'class' : 'classes'}</span>
											<ArrowUpRightIcon class="size-4 shrink-0 text-primary dark:text-sidebar-primary" />
											</span>
										</button>
									{/each}
								</div>
						</section>
					{/if}
				{/each}
			</div>
		{:else}
			<div class="grid justify-items-center gap-2 p-9 text-center">
				<BoxesIcon class="mb-1 size-6 text-primary dark:text-sidebar-primary" />
				<h2 class="text-sm font-medium">No detectors available</h2>
				<p class="text-sm text-muted-foreground">Imported and fine-tuned detectors appear here.</p>
			</div>
		{/if}
	</section>
{:else}
	<WorkerAvailabilityCard />
	<section aria-label="Jobs" class="rounded-xl border bg-card">
		{#if jobs.length}
			<ul class="divide-y">
				{#each jobs as job (job.id)}
					<li class="flex flex-wrap items-start gap-3 px-5 py-4 sm:flex-nowrap sm:px-6">
						<span class="flex size-8 shrink-0 items-center justify-center rounded-md bg-accent text-accent-foreground"><WorkflowIcon class="size-4" /></span>
						<div class="grid min-w-36 flex-1 gap-1">
							<p class="text-sm font-medium">{jobLabel(job)}</p>
							<p class="text-xs text-muted-foreground">
								<time datetime={job.created_at}>{date(job.created_at)}</time>
								{#if job.video_id} · {detail.videos.find((video) => video.id === job.video_id)?.name ?? 'Video'}{/if}
							</p>
							<JobWorkerMessage {job} />
							{#if job.error}<p class="text-sm text-destructive">{job.error}</p>{/if}
							{#if job.build_id}
								<a href={href({view: 'datasets', build: job.build_id})} class="w-fit text-sm text-primary underline-offset-4 hover:underline dark:text-sidebar-primary">Open dataset build</a>
							{/if}
							{#if job.status === 'running'}
								<Progress value={job.progress} max={1} aria-label={`${jobLabel(job)} progress`} class="mt-1 max-w-64 dark:[&_[data-slot=progress-indicator]]:bg-sidebar-primary" />
							{/if}
						</div>
						<div class="flex shrink-0 items-center gap-2">
							{@render status(job.status)}
							{#if isActive(job)}
								<Button variant="outline" size="sm" aria-label={`Cancel ${jobLabel(job)} job`} onclick={() => act(job, 'cancel')} disabled={pendingJob !== null}>Cancel</Button>
							{:else if job.status === 'failed' || job.status === 'cancelled'}
								<Button variant="outline" size="sm" aria-label={`Retry ${jobLabel(job)} job`} onclick={() => act(job, 'retry')} disabled={pendingJob !== null}>Retry</Button>
							{/if}
						</div>
					</li>
				{/each}
			</ul>
		{:else}
			<div class="grid justify-items-center gap-2 p-9 text-center">
				<WorkflowIcon class="mb-1 size-6 text-primary dark:text-sidebar-primary" />
				<h2 class="text-sm font-medium">No jobs yet</h2>
				<p class="text-sm text-muted-foreground">Video imports, analysis, and training appear here.</p>
			</div>
		{/if}
	</section>
{/if}

{#if form}
	<ResourceFormDialog {detail} {form} close={() => (form = null)} done={afterForm} />
{/if}

{#if selectedModel}
	<ModelDetails {detail} model={selectedModel} close={() => (selectedModel = null)} />
{/if}
