<script lang="ts">
	import DownloadIcon from '@lucide/svelte/icons/download';
	import { errorText, projectUrl, type Detail, type Model } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import ResourceDialog from '#lib/components/ResourceDialog.svelte';

	let { detail, model, close }: { detail: Detail; model: Model; close: () => void } = $props();
	let downloading = $state(false);
	let downloadError = $state('');
	const type = $derived(model.format === 'onnx' ? 'Specialized fish detector · ONNX'
		: model.origin === 'imported' ? 'Imported YOLO detector'
		: model.parent_model_id ? 'Fine-tuned detector' : 'Pretrained detector');

	async function download() {
		downloading = true;
		downloadError = '';
		try {
			const response = await fetch(`/api${projectUrl(detail.id)}/models/${encodeURIComponent(model.id)}/download`);
			if (!response.ok) {
				const body = await response.json().catch(() => null);
				throw new Error(typeof body?.detail === 'string' ? body.detail : `Request failed (${response.status}).`);
			}
			const url = URL.createObjectURL(await response.blob());
			const link = document.createElement('a');
			link.href = url;
			link.download = `${model.name}.${model.format}`;
			link.click();
			setTimeout(() => URL.revokeObjectURL(url), 1_000);
		} catch (error) {
			downloadError = errorText(error);
		} finally {
			downloading = false;
		}
	}
</script>

<ResourceDialog title={model.name} {close} busy={downloading}>
	<dl class="grid grid-cols-[auto_1fr] gap-x-5 gap-y-2 text-sm">
		<dt class="font-medium">Type</dt><dd class="text-muted-foreground">{type}</dd>
		{#if model.validation}
			<dt class="font-medium">Validation split</dt><dd class="text-muted-foreground">{model.validation}</dd>
		{/if}
		{#if model.parent_model_id}
			<dt class="font-medium">Parent</dt>
			<dd class="text-muted-foreground">{detail.models.find((item) => item.id === model.parent_model_id)?.name ?? model.parent_model_id}</dd>
		{/if}
		{#if model.dataset_ids?.length}
			<dt class="font-medium">Datasets</dt>
			<dd class="text-muted-foreground">{model.dataset_ids.map((id) => detail.datasets.find((dataset) => dataset.id === id)?.name ?? 'Deleted dataset').join(', ')}</dd>
		{/if}
	</dl>
	{#if model.classes.length}
		<div>
			<h3 class="mb-2 text-sm font-medium">Classes</h3>
			<ul aria-label="Model classes" class="flex flex-wrap gap-1.5">
				{#each model.classes as name, index (index)}
					<li class="rounded-full border bg-muted/40 px-2.5 py-0.5 text-xs">{name}</li>
				{/each}
			</ul>
		</div>
	{/if}
	{#if model.metrics && Object.keys(model.metrics).length}
		<div>
			<h3 class="mb-2 text-sm font-medium">Validation metrics</h3>
			<dl class="grid gap-1.5">
				{#each Object.entries(model.metrics) as [key, value] (key)}
					<div class="flex items-start justify-between gap-4 rounded-md border px-3 py-2 text-sm">
						<dt class="text-muted-foreground">{key}</dt>
						<dd class="min-w-0 break-words text-right font-medium">{typeof value === 'number' ? Number(value.toFixed(4)) : JSON.stringify(value)}</dd>
					</div>
				{/each}
			</dl>
		</div>
	{/if}
	{#if downloadError}<p role="alert" class="text-sm text-destructive">Could not download this model. {downloadError}</p>{/if}
	<div class="flex justify-end border-t pt-3">
		<Button variant="outline" onclick={download} disabled={downloading}>
			<DownloadIcon />
			{downloading ? 'Downloading…' : model.format === 'onnx' ? 'Download ONNX weights (.onnx)' : 'Download YOLO weights (.pt)'}
		</Button>
	</div>
</ResourceDialog>
