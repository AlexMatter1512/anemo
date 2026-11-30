<script lang="ts">
	import { onMount } from 'svelte';
	import { api, errorText, media, projectUrl, type Dataset, type Label } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import ResourceDialog from '#lib/components/ResourceDialog.svelte';

	type Sample = { video_id: string; frame: number; url: string; classes: string[] };
	type Preview = { classes: Label[]; samples: Sample[] };

	let { projectId, dataset }: { projectId: string; dataset: Dataset } = $props();
	let request = $state<Promise<Preview>>();
	let controller: AbortController | undefined;
	let frame = $state<Sample | null>(null);
	let frameError = $state(false);

	function load() {
		controller?.abort();
		controller = new AbortController();
		const path = `${projectUrl(projectId)}/datasets/${encodeURIComponent(dataset.id)}?limit=24`;
		request = api<Preview>(path, 'GET', undefined, controller.signal);
	}

	function openFrame(sample: Sample) {
		frameError = false;
		frame = sample;
	}

	onMount(() => {
		load();
		return () => controller?.abort();
	});
</script>

{#if request}
	{#await request}
		<p role="status" class="text-sm text-muted-foreground">Loading dataset preview…</p>
	{:then preview}
		<div class="grid gap-4">
			<div class="flex flex-wrap items-center gap-2 text-sm">
				<p class="font-medium">Classes</p>
				{#if preview.classes.length}
					<ul aria-label="Dataset classes" class="flex flex-wrap gap-1.5">
						{#each preview.classes as label (label.id)}
							<li class="rounded-full border bg-card px-2.5 py-0.5 text-xs">{label.name}</li>
						{/each}
					</ul>
				{:else}
					<p class="text-muted-foreground">No classes</p>
				{/if}
			</div>
			{#if preview.samples.length}
				<div>
					<p class="mb-2 text-sm font-medium">
						{preview.samples.length === dataset.frame_count
							? 'Frames'
							: `${preview.samples.length} of ${dataset.frame_count.toLocaleString()} frames`}
					</p>
					<ul aria-label="Dataset frames" class="flex max-w-full gap-3 overflow-x-auto pb-2">
						{#each preview.samples as sample (`${sample.video_id}/${sample.frame}`)}
							<li class="w-28 shrink-0">
								<figure>
									<button
										type="button"
										class="block w-full overflow-hidden rounded-md border bg-muted focus-visible:ring-2 focus-visible:ring-sky-500"
										aria-label={`Open full frame ${sample.frame + 1}`}
										onclick={() => openFrame(sample)}
									>
										<img src={sample.url} width="112" height="63" loading="lazy" alt="" class="aspect-video w-full object-cover" />
									</button>
									<figcaption title={sample.classes.join(', ')} class="mt-1 text-xs text-muted-foreground">Frame {sample.frame + 1}</figcaption>
								</figure>
							</li>
						{/each}
					</ul>
				</div>
			{:else}
				<p class="text-sm text-muted-foreground">No preview frames available.</p>
			{/if}
		</div>
	{:catch error}
		<p role="alert" class="text-sm text-destructive">Could not load the dataset preview. {errorText(error)}</p>
		<Button variant="outline" size="sm" class="mt-2" onclick={load}>Retry preview</Button>
	{/await}
{/if}

{#if frame}
	<ResourceDialog title={`Full frame ${frame.frame + 1}`} close={() => (frame = null)} wide>
		{#if frameError}
			<p role="alert" class="text-sm text-destructive">Could not load the full source frame.</p>
		{:else}
			<img src={`${media(frame.video_id)}/frames/${frame.frame}`} alt={`Full source image for frame ${frame.frame + 1}`} onerror={() => (frameError = true)} class="mx-auto max-h-[64vh] max-w-full rounded-md object-contain" />
		{/if}
	</ResourceDialog>
{/if}
