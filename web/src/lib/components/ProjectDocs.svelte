<script lang="ts">
	import { onMount } from 'svelte';
	import Download from '@lucide/svelte/icons/download';
	import ExternalLink from '@lucide/svelte/icons/external-link';
	import Link from '@lucide/svelte/icons/link';
	import Upload from '@lucide/svelte/icons/upload';
	import ResourceDialog from '#lib/components/ResourceDialog.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import * as Table from '#lib/components/ui/table/index.js';
	import { api, errorText, projectUrl } from '#lib/domain.js';

	type DocumentRecord = {
		id: string;
		name: string;
		kind: 'html' | 'pdf' | 'ipynb';
		uploaded_at: string;
	};

	let { projectId }: { projectId: string } = $props();
	const uploadedDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });
	const documentsPath = $derived(`${projectUrl(projectId)}/documents`);
	let documents = $state.raw<DocumentRecord[] | undefined>();
	let loadError = $state('');
	let uploadOpen = $state(false);
	let uploading = $state(false);
	let uploadError = $state('');
	let files = $state<FileList | null>();
	let copyResult = $state<{ name: string; fallback?: string } | null>(null);

	const sharePath = (doc: DocumentRecord) =>
		`/documents/${encodeURIComponent(projectId)}/${encodeURIComponent(doc.id)}`;
	const downloadPath = (doc: DocumentRecord) =>
		`/api${documentsPath}/${encodeURIComponent(doc.id)}/download`;

	async function loadDocuments() {
		loadError = '';
		try {
			documents = await api<DocumentRecord[]>(documentsPath);
		} catch (error) {
			loadError = errorText(error);
		}
	}

	onMount(() => { void loadDocuments(); });

	async function copyDocumentLink(doc: DocumentRecord) {
		const url = new URL(sharePath(doc), window.location.origin).href;
		try {
			await navigator.clipboard.writeText(url);
			copyResult = { name: doc.name };
		} catch {
			copyResult = { name: doc.name, fallback: url };
		}
	}

	function openUpload() {
		files = null;
		uploadError = '';
		uploadOpen = true;
	}

	async function uploadDocument(event: SubmitEvent) {
		event.preventDefault();
		const file = files?.[0];
		if (uploading || !file) return;
		if (!/\.(html|pdf|ipynb)$/i.test(file.name)) {
			uploadError = 'Choose an .html, .pdf, or .ipynb file.';
			return;
		}

		uploading = true;
		uploadError = '';
		try {
			const body = new FormData();
			body.append('file', file);
			const doc = await api<DocumentRecord>(documentsPath, 'POST', body);
			documents = [doc, ...(documents ?? [])];
			uploadOpen = false;
		} catch (error) {
			uploadError = errorText(error);
		} finally {
			uploading = false;
		}
	}
</script>

<section aria-labelledby="project-docs-heading">
	<div class="mb-6 flex items-center justify-between gap-3">
		<h1 id="project-docs-heading" class="text-3xl font-semibold tracking-tight">Docs</h1>
		<Button size="sm" aria-haspopup="dialog" disabled={documents === undefined} onclick={openUpload}>
			<Upload aria-hidden="true" /> Upload document
		</Button>
	</div>

	{#if loadError}
		<div class="flex flex-wrap items-center justify-between gap-3 rounded-xl border bg-card p-4 text-sm">
			<p role="alert" class="text-destructive">{loadError}</p>
			<Button size="sm" variant="outline" onclick={loadDocuments}>Retry</Button>
		</div>
	{:else if documents === undefined}
		<p role="status" class="text-sm text-muted-foreground">Loading documents…</p>
	{:else if documents.length === 0}
		<p class="rounded-xl border bg-card p-4 text-sm text-muted-foreground">No documents yet.</p>
	{:else}
		<div class="rounded-xl border bg-card">
			<Table.Root>
				<Table.Header>
					<Table.Row>
						<Table.Head scope="col" class="pl-4">Name</Table.Head>
						<Table.Head scope="col">Uploaded</Table.Head>
						<Table.Head scope="col"><span class="sr-only">Actions</span></Table.Head>
					</Table.Row>
				</Table.Header>
				<Table.Body>
					{#each documents as doc (doc.id)}
						<Table.Row>
							<Table.Cell class="w-full pl-4 font-medium whitespace-normal wrap-anywhere">{doc.name}</Table.Cell>
							<Table.Cell class="text-muted-foreground">
								<time datetime={doc.uploaded_at}>{uploadedDate.format(new Date(doc.uploaded_at))}</time>
							</Table.Cell>
							<Table.Cell class="pr-4 text-right">
								<div class="inline-flex flex-col items-end gap-1 @min-[40rem]/workspace:flex-row">
									{#if doc.kind === 'html'}
										<Button href={sharePath(doc)} target="_blank" rel="noopener" size="sm" variant="ghost" aria-label={`Open ${doc.name} in a new tab`}>
											<ExternalLink aria-hidden="true" /> Open
										</Button>
									{/if}
									<Button size="sm" variant="ghost" aria-label={`Copy link to ${doc.name}`} onclick={() => copyDocumentLink(doc)}>
										<Link aria-hidden="true" /> Copy link
									</Button>
									<Button href={downloadPath(doc)} download={doc.name} size="sm" variant="outline" aria-label={`Download ${doc.name}`}>
										<Download aria-hidden="true" /> Download
									</Button>
								</div>
							</Table.Cell>
						</Table.Row>
					{/each}
				</Table.Body>
			</Table.Root>
		</div>
	{/if}
	{#if copyResult?.fallback}
		<div class="mt-3 grid max-w-xl gap-1.5">
			<p role="status" class="text-sm text-muted-foreground">Couldn’t copy the link for {copyResult.name}. Copy it from the field below.</p>
			<Input readonly aria-label={`Link to ${copyResult.name}`} value={copyResult.fallback} onfocus={(event) => event.currentTarget.select()} />
		</div>
	{:else if copyResult}
		<p role="status" class="mt-3 text-sm text-muted-foreground">Link copied for {copyResult.name}.</p>
	{/if}
</section>

{#if uploadOpen}
	<ResourceDialog title="Upload document" busy={uploading} close={() => (uploadOpen = false)}>
		<form class="grid gap-4" onsubmit={uploadDocument}>
			<label class="grid gap-1.5 text-sm font-medium">
				File
				<Input type="file" accept=".html,.pdf,.ipynb" required disabled={uploading} bind:files aria-describedby="document-types" />
				<span id="document-types" class="text-muted-foreground">.html, .pdf, or .ipynb</span>
			</label>
			{#if uploadError}<p role="alert" class="text-sm text-destructive">{uploadError}</p>{/if}
			<div class="flex justify-end gap-2">
				<Button variant="outline" disabled={uploading} onclick={() => (uploadOpen = false)}>Cancel</Button>
				<Button type="submit" disabled={uploading || !files?.length}>{uploading ? 'Uploading…' : 'Upload'}</Button>
			</div>
		</form>
	</ResourceDialog>
{/if}
