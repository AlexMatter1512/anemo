<script lang="ts">
	import { untrack } from 'svelte';
	import { api, errorText, projectUrl, type Detail } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import ResourceDialog from '#lib/components/ResourceDialog.svelte';
	import { frameCount, modelGroups, type ResourceForm } from '#lib/components/resource-ui.js';

	let { detail, form, close, done }: {
		detail: Detail;
		form: ResourceForm;
		close: () => void;
		done: (type: ResourceForm['type']) => void;
	} = $props();

	const labels = {
		merge: { title: 'Merge datasets', submit: 'Merge datasets', pending: 'Merging…' },
		train: { title: 'Fine-tune a detector', submit: 'Start training', pending: 'Submitting…' },
		import: { title: 'Import YOLO model', submit: 'Import model', pending: 'Validating checkpoint…' },
		rename: { title: 'Rename dataset', submit: 'Save name', pending: 'Saving…' },
		delete: { title: 'Delete dataset', submit: 'Delete dataset', pending: 'Deleting…' },
		'delete-build': { title: 'Delete fish dataset build', submit: 'Delete build', pending: 'Deleting…' }
	};
	const label = $derived(labels[form.type]);
	const trainable = $derived(detail.models.filter((model) => model.format === 'pt'));
	let modelId = $state(untrack(() => trainable[0]?.id ?? ''));
	let name = $state(untrack(() => form.type === 'rename' ? form.dataset.name : ''));
	let file = $state<File | null>(null);
	let selected = $state<string[]>([]);
	let epochs = $state<number | undefined>(20);
	let busy = $state(false);
	let error = $state('');
	const deleting = $derived(form.type === 'delete' || form.type === 'delete-build');

	const valid = $derived.by(() => {
		if (deleting) return true;
		if (!name.trim()) return false;
		if (form.type === 'merge') return selected.length >= 2;
		if (form.type === 'rename') return name.trim() !== form.dataset.name;
		if (form.type === 'import') return file !== null;
		return !!modelId && selected.length > 0 && epochs !== undefined && Number.isInteger(epochs) && epochs >= 1 && epochs <= 1000;
	});

	function selectFile(event: Event & { currentTarget: HTMLInputElement }) {
		const basename = (value?: string) => value?.replace(/\.pt$/i, '') ?? '';
		const next = event.currentTarget.files?.[0] ?? null;
		if (!name.trim() || name === basename(file?.name)) name = basename(next?.name);
		file = next;
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!valid || busy) return;
		busy = true;
		error = '';
		const root = projectUrl(detail.id);
		try {
			switch (form.type) {
				case 'merge':
					await api(`${root}/datasets/merge`, 'POST', { name: name.trim(), dataset_ids: selected });
					break;
				case 'train':
					await api(`${root}/train`, 'POST', {
						name: name.trim(), model_id: modelId, dataset_ids: selected, epochs
					});
					break;
				case 'import': {
					if (!file) return;
					const body = new FormData();
					body.set('file', file);
					body.set('name', name.trim());
					await api(`${root}/models/import`, 'POST', body);
					break;
				}
				case 'rename':
					await api(`${root}/datasets/${encodeURIComponent(form.dataset.id)}`, 'PATCH', { name: name.trim() });
					break;
				case 'delete':
					await api(`${root}/datasets/${encodeURIComponent(form.dataset.id)}`, 'DELETE');
					break;
				case 'delete-build':
					await api(`${root}/fish-builds/${encodeURIComponent(form.build.id)}`, 'DELETE');
					break;
			}
		} catch (failure) {
			error = errorText(failure);
			return;
		} finally {
			busy = false;
		}
		done(form.type);
	}
</script>

<ResourceDialog title={label.title} {close} {busy}>
	<form class="grid gap-4" onsubmit={submit}>
		{#if form.type === 'delete-build'}
			<p class="text-sm text-muted-foreground">
				Deleting <strong class="text-foreground">{form.build.name}</strong> permanently removes its review history and cancels its active jobs.
			</p>
		{:else if form.type === 'delete'}
			<p class="text-sm text-muted-foreground">
				Deleting <strong class="text-foreground">{form.dataset.name}</strong> removes this version from the dataset library. Existing merges, training jobs, and models retain their saved data.
			</p>
		{:else}
			{#if form.type === 'import'}
				<label class="grid gap-1.5 text-sm font-medium">
					Ultralytics detection checkpoint (.pt)
					<Input type="file" accept=".pt" required disabled={busy} onchange={selectFile} />
				</label>
			{/if}
			<label class="grid gap-1.5 text-sm font-medium">
				{form.type === 'merge' ? 'Merged dataset name' : form.type === 'rename' ? 'Dataset name' : 'Model name'}
				<Input bind:value={name} required maxlength={140} disabled={busy} />
			</label>
		{/if}
		{#if form.type === 'train'}
			<label class="grid gap-1.5 text-sm font-medium">
				Starting model
				<select bind:value={modelId} disabled={busy || !trainable.length} required class="h-9 w-full rounded-md border border-input bg-background px-2.5 text-sm">
					{#if !trainable.length}<option value="">No eligible YOLO model</option>{/if}
					{#each modelGroups as group (group.id)}
						{@const entries = trainable.filter((model) => model.group === group.id)}
						{#if entries.length}
							<optgroup label={group.name}>
								{#each entries as model (model.id)}
									<option value={model.id}>{model.name}{model.origin === 'imported' ? ' · imported' : model.parent_model_id ? ' · fine-tuned' : ''}</option>
								{/each}
							</optgroup>
						{/if}
					{/each}
				</select>
			</label>
		{/if}
		{#if form.type === 'merge' || form.type === 'train'}
			<fieldset disabled={busy} class="grid min-w-0 gap-2 rounded-md border p-3">
				<legend class="px-1 text-sm font-medium">{form.type === 'merge' ? 'Datasets to merge' : 'Labeled datasets'}</legend>
				{#each detail.datasets as dataset (dataset.id)}
					<label class="flex items-start gap-2 text-sm">
						<input type="checkbox" value={dataset.id} bind:group={selected} class="mt-0.5 size-4 accent-primary dark:accent-sidebar-primary" />
						<span>
							{dataset.name} <span class="text-muted-foreground">· {frameCount(dataset.frame_count)}</span>
							{#if form.type === 'train' && detail.fish_builds?.some((build) => build.dataset_id === dataset.id && build.status === 'needs_footage')}
								<span class="block text-xs text-muted-foreground">Combine with another dataset for training</span>
							{/if}
						</span>
					</label>
				{:else}
					<p class="text-sm text-muted-foreground">Publish a dataset to start training.</p>
				{/each}
			</fieldset>
		{/if}
		{#if form.type === 'train'}
			<label class="grid gap-1.5 text-sm font-medium">
				Epochs
				<Input type="number" bind:value={epochs} min={1} max={1000} step={1} required disabled={busy} />
			</label>
		{/if}
		{#if error}<p role="alert" class="text-sm text-destructive">{error}</p>{/if}
		<div class="flex justify-end gap-2 border-t pt-3">
			<Button variant="outline" onclick={close} disabled={busy}>Cancel</Button>
			<Button type="submit" variant={deleting ? 'destructive' : 'default'} disabled={busy || !valid}>
				{busy ? label.pending : label.submit}
			</Button>
		</div>
	</form>
</ResourceDialog>
